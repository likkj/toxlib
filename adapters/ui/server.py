"""toxlib 本地服务：标准库 ``http.server`` + JSON API + 静态页（``13`` §1）。

只绑回环地址。API 只做参数解析与调用 ``core/`` / ``adapters/``，不重算、不另绘：
板图走 ``render_svg.render_plate_svg``，耗材走 ``core.calculators.count.compute_count``，
存储走 ``DirManifestStore`` / ``DirManifestCompoundRepository``。

统一信封 ``{ok,data,error,warnings}``，错误码沿用 ``11`` §5。
"""

from __future__ import annotations

import base64
import copy
import hashlib
import hmac
import io
import json
import math
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import zipfile
from calendar import monthrange
from contextlib import contextmanager
from datetime import date, datetime, timezone
from html import escape as html_escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath
from statistics import fmean
from typing import Any, Callable, Iterator, Optional
from urllib.parse import parse_qs, quote, unquote, urlparse, urlsplit

from adapters import minimd
from adapters import project_registry
from adapters.json_safe import json_safe
import adapters.platform as _platform  # noqa: F401  # 导入即注册默认宿主实现
from adapters.run_publish import RunPublishError, publish_run
from adapters.services import ensure_builtin_services
from adapters.services.record_rows import (
    filter_disabled_rows as _filter_disabled_rows,
    flatten_table_rows as _flatten_table_rows,
    merge_group_display_name as _merge_group_display_name,
    record_display_name as _record_display_name,
    record_exclusions as _record_exclusions,
    record_table_map as _record_table_map,
)
from adapters.resource_paths import resource_path
from adapters.external import cleanup_workspace, make_workspace, run_external
from adapters.importers import (
    ImportParseError,
    PubChemImporterError,
    parse_pubchem_html,
)
from adapters.storage.dir_manifest import (
    NotFound,
    PathEscape,
    ProjectLocked,
    RunImmutable,
    SchemaMajorMismatch,
    StorageError,
)
from adapters.storage.dir_manifest.atomic import (
    backup_before_overwrite,
    sha256_bytes,
    utc_iso,
    utc_stamp,
    write_atomic,
    write_json_atomic,
)
from adapters.storage.dir_manifest import undo as design_undo_store
from adapters.storage.dir_manifest import plate_undo as plate_undo_store
from adapters.storage.dir_manifest import package as project_package
from adapters.storage.dir_manifest import trash as trash_store
from adapters.storage.dir_manifest.lock import ProjectLock
from adapters.storage.dir_manifest.paths import resolve_inside
from adapters.storage.dir_manifest.compounds import ENTITY_RAW_DIR
from adapters.storage.dir_manifest.photos import (
    MAX_PHOTO_BYTES,
    PHOTO_SUFFIXES,
    copy_photo,
    sniff_photo_suffix,
)
from adapters.storage.dir_manifest.schema import check_major
from adapters.storage.dir_manifest.store import PLATE_ID_RE
from adapters.storage.task_status import TaskTracker
from adapters.ui import event_stream
from adapters.ui import plugin_http
from adapters.ui import plugin_view_state
from adapters.ui import theme_store
from adapters.ui import ui_events
from adapters.ui import workbench_views
from adapters.plugins import manager as plugin_manager
from adapters.export.record_xlsx import XLSX_MEDIA_TYPE, build_record_workbook
from core.plugins.manifest import PLUGIN_ID_RE
from core.themes.manifest import is_valid_theme_entry
from core.design import events as design_events
from core.design.services import (
    COMPOUND_LIBRARY,
    DESIGN_READ,
    RECORD_QUERY,
    REAGENT_LIBRARY,
    ServiceDataError,
    ServiceError,
    get_service,
    snapshot as services_snapshot,
)
from core.plugins.keybindings import RESERVED_CHORDS, valid_chord
from core.calculators import CALC_VERSION, CountInput, compute_count
from core.calculators.plate.adapters import export_plate, get_exporter, register_exporter
from core.calculators.plate.adapters.feyond_a300 import (
    InstrumentFileError,
    join_block as join_instrument_block,
    parse as parse_instrument_file,
)
from core.calculators.plate.adapters.quantstudio_xls import (
    parse as parse_quantstudio_xls,
    read_amplification,
)
from core.calculators.plate.adapters.registry import ExportFormat
from core.calculators.plate.model import PlateBoard
from core.calculators.plate.place import (
    AutoFillSpec,
    RepeatConflictError,
    assign_group,
    auto_fill,
)
from core.calculators.qpcr import (
    PlateResult,
    QpcrSpec,
    RnaMeasurement,
    aggregate as aggregate_qpcr,
    design_from_csv as qpcr_design_from_csv,
    design_from_plate as qpcr_design_from_plate,
    join_plate as join_qpcr_plate,
    plan_master_mix,
    plan_primer_dilution,
    plan_rna_dilution,
    read_normalized_csv,
    rna_qc_warnings,
)
from core.calculators.qpcr.prep import PREP_CALC_VERSION
from core.calculators.qpcr.record_rows import (
    result_summary_text as qpcr_result_summary_text,
    result_to_rows as qpcr_result_to_rows,
    rows_to_result as qpcr_rows_to_result,
)
from core.calculators.qpcr.rna_rows import (
    measurement_group,
    rna_batch_to_rows,
    rna_measurement_to_rows,
    rows_to_rna_measurements,
)
from core.calculators.qpcr.projections import (
    project_amplification,
    project_plate_matrix,
    project_standard_curve,
    render_csv as render_projection_csv,
)
from core.calculators.solution import (
    SolutionInput,
    calculate_dilution,
    calculate_dilution_series,
    convert_concentration,
    parse_dilution_steps,
    prepare_solution,
)
from core.calculators.exposure import (
    DEFAULT_MULTIPLIERS,
    SOLID_MEDIA,
    equilibrium_partitioning,
    estimate_koc,
    get_koc_method,
    registered_koc_methods,
    suggested_levels,
)
from core.calculators.acute import (
    CALC_VERSION as ACUTE_CALC_VERSION,
    DEFAULT_NOT_APPLICABLE,
    build_acute_design,
    check_design,
    collect_overrides,
    effective_not_applicable,
    migrate_rule_ids,
    summarize as summarize_acute,
)
from core.design.environment import (
    Citation,
    EnvironmentalBaseline,
    get_baseline_repository,
    get_doi_checker,
    is_valid_doi,
    make_baseline_ref,
    normalize_doi,
)
from core.design.assays import (
    allowed_assays,
    effective_assays,
    is_legacy_type,
    purposes,
    required_assays,
    resolve_input,
)
from core.design.assay_registry import assays_with, ensure_builtin_assays, get_assay
from core.design.experiment_types import (
    UnknownExperimentType,
    assay_picker_for,
    default_assays_for,
    design_fields_for,
    display_name_for,
    file_types_for,
    reagent_plan_for,
    required_design_fields_for,
    resolve_calculator,
    result_views_for,
    tree_steps_for,
)
from core.calculators.registry import UnknownCalculator
from core.design.objects import (
    AUTO_SEGMENT_NAMES,
    AssetRef,
    Design,
    DesignEndpoint,
    DesignGroup,
    Experiment,
    ExperimentIndex,
    Plate,
    Reagent,
    ReagentRef,
    Replicates,
    Study,
    Vehicle,
    alias_errors,
    apply_study_changes,
    display_label,
    group_roles,
    plate_assays,
    split_segments,
)
from core.design.entity import (
    CompoundRepository,
    ReagentRepository,
    get_compound_repository,
    get_reagent_repository,
)
from core.design.experiment_record import normalize_meta, normalize_rows
from core.design.preprocess import (
    FormulaError,
    compute_derived_rows,
    normalize_formulas,
    normalize_table_map,
    normalize_variables,
)
from core.design.host import DialogUnavailable, get_host, get_trash_port
from core.design.ports import ProjectStore, get_project_initializer, get_project_store
from core.design.run_outputs import artifact_for_filename, get_run_artifact
from core.design.record_channels import get_record_channel
from core.design.experiment_copy import (
    SEVERITY_BLOCKING,
    CopyConflict,
    CopySource,
    plan_copy,
    referenced_compound_ids,
    referenced_reagent_ids,
)
from core.design.project_package import summarize as summarize_package
from core.design import registry_sources
from core.design.external_call import (
    E_EXTERNAL_TOOL_UNKNOWN,
    STATUS_OK as EXTERNAL_OK,
    CancelToken,
    ExternalRequestInvalid,
    UnknownExternalTool,
    error_code_for_status,
    get_external_tool,
    registered_external_tools,
    validate_request,
)
from core.design.validation import (
    design_warnings,
    duplicate_alias_blocker,
    duplicate_alias_regressions,
    validate_experiment,
    validate_plate,
    validate_study,
)
from core.presentation.reagent_export import (
    glossary_entries,
    render_plan_html as render_plan_html_core,
    render_plan_md as render_plan_md_core,
)
from core.presentation.assay_types import purpose_assay_sets

from adapters import reference as reference_docs
import adapters.citation.doi  # noqa: F401  # 导入即注册默认 DoiChecker（b-503）
from adapters.plugins import (
    PluginError,
    PluginNotFound,
    PluginUninstallDenied,
    bundled_plugins_root,
    install_zip,
    is_enabled,
    load_plugins,
    plugin_records,
    set_enabled,
    uninstall_plugin,
    user_plugins_root,
)
from adapters.ui.plugin_actions import (
    PluginActionError,
    UnknownPluginAction,
    get_plugin_action,
    registered_plugin_actions,
)
from adapters.plate_labels import build_label_map
from adapters.reagent_view import (
    REAGENT_TYPES,
    build_plan_payload,
    normalize_reagent_unit,
    reagent_view,
)
from adapters.solution_view import (
    build_convert_payload,
    build_dilute_payload,
    build_prepare_payload,
    quantity,
)
from adapters.exposure_view import (
    baseline_payload,
    conversion_payload,
    method_payload,
)
from . import settings as settings_store
from . import app_icon as app_icon_store
from .render_svg import render_plate_svg

from core.version import TOOL_VERSION, TOOL_VERSION_NUMBER

PROJECT_FILE = "study.toxproj"
# 冻结感知：开发态为仓库根，PyInstaller onedir 下为 ``_MEIPASS``（``_internal/``）。
REPO_ROOT = resource_path()
RULES_DIR = resource_path("core", "rules")
WEB_DIR = resource_path("adapters", "ui", "web")
LABELS_PATH = resource_path("adapters", "ui", "labels.json")
#: 界面长句 / 插值消息目录（b-904）：与术语表物理分开，避免把 1062 条术语撑成消息表。
MESSAGES_PATH = resource_path("adapters", "ui", "messages", "messages.json")
#: 选项 / 映射数据（b-906）：以「表 id / 父 code」为键，值为 ``{code: 显示名}``。
OPTIONS_PATH = resource_path("adapters", "ui", "options.json")
COMMANDS_PATH = resource_path("adapters", "ui", "commands.json")
#: 对外规范《插件制作指南》（b-610）：开发态在仓库 ``docs/``，冻结态由
#: ``--add-data "docs;docs"`` 落到 ``_MEIPASS/docs/``。只读、原样下载，不做渲染。
PLUGIN_GUIDE_PATH = resource_path("docs", "插件制作指南.md")
PLUGIN_GUIDE_FILENAME = "插件制作指南.md"
#: 《化合物库 PubChem 导入引导》（b-695）：原文与两张截图与插件指南同一形态，
#: 只读、原样下载 / 内联显示，不做渲染。
PUBGUIDE_PATH = resource_path("docs", "architecture", "化合物库PubChem导入引导.md")
PUBGUIDE_FILENAME = "化合物库PubChem导入引导.md"
PUBGUIDE_IMAGES = {
    "page": resource_path("docs", "architecture", "images", "pubchem-dmso-page.png"),
    "save": resource_path("docs", "architecture", "images", "pubchem-save-dialog.png"),
}
#: 正文里的 ``images/<文件名>`` → 图片端点参数（``name``）。只认这两张。
PUBGUIDE_IMAGE_KEYS = {path.name: key for key, path in PUBGUIDE_IMAGES.items()}
#: 《网络代理与本地版本包说明》（b-1065）：设置 → 网络页可读入口，形态同 PubChem 引导。
NETWORK_GUIDE_PATH = resource_path("docs", "architecture", "网络代理与本地版本包说明.md")
NETWORK_GUIDE_FILENAME = "网络代理与本地版本包说明.md"
NETWORK_GUIDE_IMAGES = {
    "port": resource_path("docs", "architecture", "images", "clash-verge-port.png"),
}
NETWORK_GUIDE_IMAGE_KEYS = {path.name: key for key, path in NETWORK_GUIDE_IMAGES.items()}
ROWS = "ABCDEFGH"
COLS = 12


class _SvgExporter:
    """板布局 SVG 导出器（复用 ``render_plate_svg``，屏幕与导出一份实现）。"""

    format = ExportFormat(
        name="svg", suffix=".svg", media_type="image/svg+xml; charset=utf-8"
    )

    def render(self, subject) -> bytes:
        if isinstance(subject, str):
            return subject.encode("utf-8")
        return render_plate_svg(subject).encode("utf-8")


register_exporter(_SvgExporter())

#: 导出 URL → 注册表格式名（b-397：分发只查表，不再 if/elif）。
_EXPORT_ROUTES = {
    "/api/board.svg": "svg",
    "/api/plate/export.csv": "seven_column",
}

#: 导出格式名 → subject 取用器（HTTP 查询 → 导出器 ``render(subject)`` 的入参）。
#: 新增格式 = ``register_exporter`` + ``_EXPORT_ROUTES`` / 本表各加一行；
#: ``_handle_export`` 的分发代码不用动（b-501）。
_EXPORT_SUBJECTS = {
    "svg": lambda query: board_svg(
        _param(query, "path"),
        _param(query, "exp"),
        _param(query, "plate"),
        _param(query, "mode"),
        _param(query, "paper"),
        _param(query, "orientation"),
        _param(query, "font_pt"),
    ),
    "seven_column": lambda query: plate_export_subject(
        _param(query, "path"), _param(query, "plate")
    ),
}

#: 错误码 → 中文修复动作（WCAG 3.3.3 / GOV.UK）。前端在字段旁与顶部汇总显示。
ERROR_ACTIONS: dict[str, str] = {
    "E_USAGE": "检查请求参数",
    "E_PROJECT_NOT_FOUND": "打开项目",
    "E_PROJECT_EXISTS": "打开项目",
    "E_PROJECT_LOCKED": "关闭另一个实例",
    "E_EXP_NOT_FOUND": "新建实验",
    "E_EXP_EXISTS": "换一个实验编号",
    # b-978：整条实验复制遇到同名实验 / 无法安全写入的目标对象。
    "E_COPY_CONFLICT": "换一个实验编号或先处理冲突项",
    "E_PLATE_NOT_FOUND": "新建板",
    "E_PLATE_EXISTS": "换一个板编号",
    "E_DUPLICATE": "检查已有挂接",
    "E_GROUP_OVERLAP": "覆盖 / 跳过 / 取消",
    "E_BOARD_INTEGRITY": "检查孔位和组设置",
    "E_ALIAS_DUPLICATE": "检查组别名：同板组别名不能重复",
    "E_ALIAS_FORMAT": "检查组别前缀：用 “-” 分隔各位，只用字母 / 数字 / 下划线 / 点",
    "E_SEGMENT_COUNT": "检查位数：统一本板各组前缀位数",
    "E_CALC_INVALID": "检查输入数值",
    "E_SCHEMA_INVALID": "检查文件内容",
    "E_SCHEMA_MAJOR": "重新打开旧版本项目",
    "E_RUN_IMMUTABLE": "新建一次运行",
    "E_STALE_REVISION": "检查当前版本，基于它修订",
    # b-836：变量 / 公式非法或求值失败。
    "E_FORMULA": "检查变量与公式",
    "E_TYPE_UNKNOWN": "换一个实验类型",
    "E_IMPORT_PARSE": "检查导入文件",
    "E_IO": "检查文件路径",
    "E_NOT_FOUND": "检查文件路径",
    "E_UNSUPPORTED": "换一个操作",
    "E_RUN_NOT_FOUND": "打开运行记录",
    "E_DIALOG_UNAVAILABLE": "手动填写路径",
    "E_FORBIDDEN": "检查请求来源",
    # b-693：只读层（共享 / 内置）的试剂不能覆盖写。
    "E_READ_ONLY": "换一个可修改的试剂",
    "E_SHARED_LIBRARY_UNSET": "打开设置",
    "E_KEYBINDING_CONFLICT": "换一个按键组合",
    "E_KEYBINDING_INVALID": "换一个按键组合",
    "E_EXTERNAL_EXIT": "检查外部工具输出",
    "E_EXTERNAL_TIMEOUT": "检查外部工具是否卡住，或加大超时",
    "E_EXTERNAL_CANCELLED": "重试外部调用",
    "E_EXTERNAL_ARTIFACT_MISSING": "检查外部工具是否写对产物路径",
    "E_EXTERNAL_SPAWN": "检查外部工具是否安装、路径是否正确",
    "E_EXTERNAL_TOOL_UNKNOWN": "换一个外部工具，或安装提供它的插件",
    "E_ANALYSIS_UNKNOWN": "换一种已注册的分析方法",
    "E_ANALYSIS_UNAVAILABLE": "检查分析组件是否安装、R 是否可定位",
    "E_ANALYSIS_FAILED": "检查分析输入或外部工具输出",
    "E_ANALYSIS_STORAGE": "检查项目目录写入权限",
    "E_ANALYSIS_INTEGRITY": "检查产物是否被改动，然后重新运行分析",
    # b-1493：主题选择 / 外观选择（ui-state.json 的 theme / appearance 两键）。
    "E_THEME_NOT_FOUND": "检查主题名称，换一个已安装主题",
    "E_THEME_INVALID": "检查主题包清单与样式",
    "E_THEME_EXISTS": "换一个主题 id，或先卸载同名主题",
    "E_THEME_DENIED": "检查主题来源：内置主题不可卸载",
    "E_NO_DATA": "检查板上是否已给孔分组，或换一个测量块",
    "E_CONFLICT": "换一个分析 id",
    # b-647：使用体验反馈（帮助 → 使用体验反馈…）
    "E_FEEDBACK_EMPTY": "检查输入",
    "E_FEEDBACK_IMAGE": "换一张图片",
    # b-663：程序更新（设置 → 关于 → 检查更新）
    "E_UPDATE_MANIFEST": "检查网络与发布源",
    "E_UPDATE_ASSET": "检查发布源是否提供 mac/arm64 包",
    "E_UPDATE_DOWNLOAD": "检查网络后重试",
    "E_UPDATE_CHECKSUM": "重试（先删下载缓存）",
    "E_UPDATE_ARCHIVE": "换一个安装包或联系发布者",
    "E_UPDATE_INSTALL": "重试；失败时看输出面板",
    "E_UPDATE_ROLLBACK": "手动从 <安装根>/.toxlib-update/backup/ 恢复旧文件",
    "E_UPDATE_NOT_INSTALLED": "打开安装器完成首次安装",
    "E_UPDATE_STAGED": "打开「关于」点「立即更新」准备新版本",
    # b-672：CLI 在 app 运行时拒绝就地换目录。
    "E_UPDATE_APP_RUNNING": "关闭 toxlib 界面后重试",
    # b-1065：代理连接 / 认证失败与本地版本包路径错误。
    "E_UPDATE_PROXY": "检查代理设置或关闭代理",
    "E_UPDATE_LOCAL_PATH": "检查或重新选择本地版本包路径",
    # b-1023 P3：关于页外链只放行 toxlib 的 GitHub 地址。
    "E_URL_NOT_ALLOWED": "检查链接地址",
    # b-1187：ui-inspector 插件（UI 状态 / 截图）错误码。
    "E_WINDOW_NOT_FOUND": "打开 toxlib 界面并确认窗口可见后重试",
    "E_CAPTURE_DENIED": "检查桌面会话 / 屏幕录制权限",
    "E_BROWSER_UNAVAILABLE": "换用已安装的 Chrome/Edge 或设置 TOXLIB_BROWSER",
    "E_SCREENSHOT_FAILED": "检查错误详情后重试，或换 --method",
    "E_OUTPUT_DIR_NOT_FOUND": "新建输出目录或换已存在目录",
    "E_PLUGIN": "打开插件设置并启用对应插件后重试",
    # b-1611：CLI 打开工作台标签（方案 B：/api/ui/* + SSE）。
    "E_UI_AUTH": "重新打开界面后重试（界面重启会更新令牌）",
    "E_NO_WINDOW": "打开 toxlib 界面并等页面加载完成后重试",
    "E_VIEW_UNKNOWN": "换一个已注册的视图名（toxlib ui open --help）",
    "E_PROJECT_MISMATCH": "打开 GUI 中的目标项目后再重试（不会自动切换项目）",
    "E_LAUNCH_FAILED": "手动打开 toxlib 界面后重试，或检查 pywebview 是否已安装",
    "E_OPEN_FAILED": "检查界面状态后重试",
    "E_APPLY_TIMEOUT": "检查界面是否正忙或断开后重试",
    # b-1657：CLI 关闭 / 重开工作台标签（/api/ui/open-tab 的 action=close-tab / reopen-tab）。
    "E_UNSAVED_DRAFT": "关闭前先保存草稿或离开草稿表单；确认放弃请加 --force 强制关闭",
    "E_TAB_NOT_FOUND": "检查当前标签：运行 toxlib ui state --json 查看后重试",
    "E_NO_ACTIVE_TAB": "打开界面中要操作的标签页后重试",
    "E_NO_CLOSED_TAB": "重新打开需要已关闭标签：先关闭一个标签再重试（关闭历史仅在当前界面会话内保留）",
    "E_CLOSE_FAILED": "检查界面状态后重试",
    "E_REOPEN_FAILED": "检查界面状态后重试",
}

def countable_assays() -> tuple[str, ...]:
    """试剂口径支持的检测指标（按注册表能力位动态取；qPCR 不进 count）。

    不存 import 时快照——运行期新注册的检测项只要 ``countable=True`` 就会被
    试剂计划接受（P6 插件加载用）。
    """
    ensure_builtin_assays()
    return tuple(assays_with(countable=True))

#: qPCR 分析页板图的状态配色（b-469；只在这里定义，渲染层按传入色填充）。
QPCR_STATUS_COLORS: dict[str, str] = {
    "有效": "#59A14F",
    "零扩增": "#BAB0AC",
    "Ct伪值": "#F28E2B",
    "未检出": "#E15759",
}
#: 结果里没有该孔时的填充色（与板编辑器的空孔一致）。
QPCR_NO_DATA_COLOR = "#f4f4f4"
#: b-1554：抗氧化酶活性结果板（第二张 96 孔板）的孔状态配色 / 短标 / 中文名。
ANTIOX_WELL_STATUS_COLORS: dict[str, str] = {
    "sample": "#59A14F",
    "sc": "#4E79A7",
    "blank": "#BAB0AC",
    "unmatched": "#F28E2B",
    "unmapped": "#E15759",
    "missing": "#F7C96B",
}
ANTIOX_WELL_STATUS_LABELS: dict[str, str] = {
    "sample": "样品",
    "sc": "标准曲线",
    "blank": "空白",
    "unmatched": "未对应",
    "unmapped": "未分组",
    "missing": "缺孔",
}
ANTIOX_WELL_STATUS_SHORT: dict[str, str] = {
    "sample": "样",
    "sc": "标",
    "blank": "空",
    "unmatched": "外",
    "unmapped": "未",
    "missing": "缺",
}
ANTIOX_NO_DATA_COLOR = "#f4f4f4"
#: 可选的 qPCR 数据文件类型（由实验目的注册项派生；``dialog_files`` 的 purpose=qpcr）。
QPCR_FILETYPES = [tuple(item) for item in file_types_for("qpcr")]

_STATIC_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    # b-1023 P5：关于页应用图标（adapters/ui/web/app-icon.png）。
    ".png": "image/png",
}

#: 插件目录（包外 ``<state_home>/plugins`` / 包内 ``<repo>/plugins``）可暴露的
#: 前端资源后缀。**显式白名单**：插件目录里还有 ``.py`` / ``installed.json`` /
#: 安装日志等，只放行前端真正需要读取的类型，绝不整目录端出（b-536）。
_PLUGIN_STATIC_TYPES = {
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".map": "application/json; charset=utf-8",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".woff2": "font/woff2",
}

def _inject_theme_into_index(body: bytes) -> bytes:
    """b-1493：把当前主题 / 外观与主题样式表无闪注入宿主 index.html。

    - ``<html lang="zh-CN">`` → 追加 ``data-theme`` / ``data-appearance``（首屏即生效，
      不依赖 JS 异步读取 ui-state）；
    - 紧跟 ``/style.css`` 注入 ``<link rel="stylesheet" href="/themes/<id>/<entry>"
      data-theme-link="<id>" />``，``<entry>`` 取自 manifest.entry；
      entry 合法性由 core.themes.manifest.is_valid_theme_entry 判定（与 manifest 校验 /
      静态路由同一 ASCII 安全真源），无效 entry 的主题在校验阶段已判无效并回退 classic，
      这里不再静默回落写死的 theme.css。
    - 解析失败时回退 classic / system，绝不把宿主页打挂。
    """
    try:
        state = theme_store.theme_state()
        theme_id = state["theme"] or theme_store.FALLBACK_THEME
        appearance = state["appearance"] or theme_store.DEFAULT_APPEARANCE
        entry = str(state.get("entry") or "")
    except Exception:  # noqa: BLE001 - 首屏注入失败回落内置默认
        theme_id = theme_store.FALLBACK_THEME
        appearance = theme_store.DEFAULT_APPEARANCE
        entry = ""
    safe_theme = theme_id if re.fullmatch(r"[a-z0-9][a-z0-9_-]*", theme_id) else theme_store.FALLBACK_THEME
    safe_appearance = appearance if appearance in theme_store.APPEARANCES else theme_store.DEFAULT_APPEARANCE
    if safe_theme != theme_id or not is_valid_theme_entry(entry):
        # 无效 entry / theme id 不做主题级静默回落：整个主题回退 fallback 的合法 entry。
        safe_theme = theme_store.FALLBACK_THEME
        entry = theme_store.fallback_entry()
    # b-1573：字号倍率首屏注入（<html style="--tox-ui-font-scale: ...">），刷新无闪；
    # ui-state 读失败 / 非法值回落 1。
    try:
        font_scale = normalize_font_scale(ui_state()[0].get("font_scale"))
    except Exception:  # noqa: BLE001 - 首屏注入失败回落默认 1
        font_scale = FONT_SCALE_DEFAULT
    font_scale_text = f"{font_scale:g}"
    html = body.decode("utf-8", errors="replace")

    def _html_open_tag(match: re.Match[str]) -> str:
        attrs = re.sub(r'\s+style="[^"]*"', "", match.group(1) or "")
        return (
            f"<html{attrs}{' ' if attrs else ''}"
            f'data-theme="{safe_theme}"'
            f' data-appearance="{safe_appearance}"'
            f' style="--tox-ui-font-scale: {font_scale_text}">'
        )

    html = re.sub(r"<html(\s[^>]*)?>", _html_open_tag, html, count=1)
    link = (
        f'\n  <link rel="stylesheet" href="{theme_store.theme_entry_url(safe_theme, entry)}" '
        f'data-theme-link="{safe_theme}" />'
        if entry
        else ""
    )
    html = html.replace(
        '<link rel="stylesheet" href="/style.css" />',
        '<link rel="stylesheet" href="/style.css" />' + link,
        1,
    )
    return html.encode("utf-8")


#: 插件前端资源的 URL 前缀：``/plugins/<plugin_id>/<包内相对路径>``。
PLUGIN_URL_PREFIX = "/plugins/"
#: 主题静态资源的 URL 前缀：``/themes/<theme_id>/<包内相对路径>``（b-1493）。
THEME_URL_PREFIX = theme_store.THEME_URL_PREFIX
#: ``index.html`` 里的版本戳占位符；服务端出页时替换成版本号 + 安装时间（见 ``_build_stamp`` 的 ``display``）。
#: 用占位符而非写死：即使前端脚本加载失败，用户也能从静态页看到服务端版本，判断是不是旧版。
BUILD_TOKEN = "__TOXLIB_BUILD__"


def _resolve_static(name: str) -> Optional[Path]:
    """把请求名解析成 ``WEB_DIR`` 下真实存在的文件。

    白名单**按请求现算**，不冻结在进程启动时——历史 bug：旧进程内存里的
    ``_STATIC_FILES`` 缺少后来新增的 ``shell.js`` / ``tree.js``，页面于是 404、点不动。
    只允许裸文件名（拒绝子目录 / ``..`` / 隐藏文件），后缀必须在 ``_STATIC_TYPES`` 内。
    """
    if not name or name.startswith(".") or name != Path(name).name:
        return None
    target = (WEB_DIR / name).resolve()
    try:
        target.relative_to(WEB_DIR.resolve())
    except ValueError:
        return None
    if not target.is_file() or target.suffix not in _STATIC_TYPES:
        return None
    return target


def _plugin_static_roots() -> list[Path]:
    """插件目录根（用户目录在前，同 id 用户覆盖内置——与加载器一致）。"""
    return [user_plugins_root(), bundled_plugins_root()]


def _resolve_plugin_static(rest: str) -> Optional[Path]:
    """把 ``/plugins/<plugin_id>/<rel>`` 的 ``rest`` 解析成插件目录内真实文件。

    多根（用户 / 包内）+ 显式白名单 + 穿越防护，任何一条不满足都返回 ``None``：

    - ``plugin_id`` 必须是 manifest 合法 id（同时挡住 ``..`` / ``.`` / 绝对路径）；
    - ``rel`` 复用 :func:`resolve_inside`（拒绝空 / 绝对 / ``..`` / 反斜杠 / 符号链接逃逸）；
    - 路径任一段以 ``.`` 开头一律拒绝（隐藏文件）；
    - 后缀（小写）必须在 :data:`_PLUGIN_STATIC_TYPES` 内。
    """
    plugin_id, sep, rel = rest.partition("/")
    if (
        not sep
        or len(plugin_id) > 64
        or not PLUGIN_ID_RE.fullmatch(plugin_id)
    ):
        return None
    if not rel or "\\" in rel or "\x00" in rel or ":" in rel:
        # ``:`` 同时挡 Windows 盘符（C:）与 NTFS 备用数据流（file:stream）。
        return None
    if any(part.startswith(".") for part in rel.split("/")):
        return None
    if PurePosixPath(rel).suffix.lower() not in _PLUGIN_STATIC_TYPES:
        return None
    for root in _plugin_static_roots():
        plugin_dir = root / plugin_id
        if not plugin_dir.is_dir():
            continue
        # 停用的插件不再端出前端文件（b-537 低影响项 ①）；只读清单，不做目录哈希。
        # 用户目录同 id 覆盖内置项：命中第一个存在的目录就按它的启停态决定，不再往下找。
        if not is_enabled(plugin_id):
            return None
        try:
            target = resolve_inside(plugin_dir, rel)
        except PathEscape:
            continue
        if target.is_file():
            return target
    return None


def _parse_iso_moment(text: Any) -> Optional[datetime]:
    """ISO8601 串 → 带时区的 ``datetime``；空串 / 坏格式返回 ``None``。"""
    if not isinstance(text, str) or not text.strip():
        return None
    try:
        moment = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment


def _install_moment() -> Optional[datetime]:
    """安装 / 更新时间；读不到返回 ``None``。

    两个真实时间源，按优先级：

    1. ``<state_home>/update-state.json`` 的 ``last_applied.applied_at``
       （``adapters/updater.py`` 每次切换版本成功后写）；
    2. ``~/.toxlib/installer.json`` 的 ``installed_at``（Mac 安装器**首次安装**
       完成时写，见 ``tools/mac/installer/ToxlibInstaller.swift``）。

    **不拿文件 mtime**：打包把 mtime 固定成 2000-01-01（``tools/pack_dist.py`` 的
    ``FIXED_MTIME``，可重复构建的硬约束），按 mtime 推算只会得到假时间。
    Windows 端没有安装器，也就没有第二时间源，只显示版本号。
    """
    moments: list[datetime] = []
    try:
        from adapters.updater import load_update_state

        applied = load_update_state().get("last_applied")
        raw = applied.get("applied_at") if isinstance(applied, dict) else None
        moment = _parse_iso_moment(raw)
        if moment is not None:
            moments.append(moment)
    except (OSError, ValueError, TypeError, ImportError):
        pass
    try:
        from adapters.updater import load_config

        moment = _parse_iso_moment(load_config().get("installed_at"))
        if moment is not None:
            moments.append(moment)
    except (OSError, ValueError, TypeError, ImportError):
        pass
    if not moments:
        return None
    # b-1177：两个合法时间源取较新者（旧 last_applied 0.2.0 的陈年时间不应盖住真实安装时间）。
    return max(moments)


def _install_time_raw() -> str:
    """安装 / 更新时间戳（UTC ISO8601）；读不到返回空串。"""
    moment = _install_moment()
    if moment is None:
        return ""
    return moment.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _install_time_text() -> str:
    """安装 / 更新时间（本地时区人话）；读不到返回空串。"""
    moment = _install_moment()
    if moment is None:
        return ""
    return moment.astimezone().strftime("%Y-%m-%d %H:%M")


def _build_stamp() -> dict[str, str]:
    """界面版本戳：结构化数据 + 一条拼好的展示串。

    - ``version``：版本号（展示串，带 ``toxlib`` 前缀）；
    - ``version_number``：纯版本号（``core.version.TOOL_VERSION_NUMBER``，b-1272），
      门控按它比较，不受展示串前缀影响；
    - ``installed_at``：真实安装 / 更新时间戳（UTC ISO8601），没有则空串；
    - ``display``：给界面直接渲染的展示串（``<版本> · 安装 <本地时间>``，
      没有时间时就是版本号）。

    ``built`` 已删除：它曾承载整条展示串，名字与语义不符（b-697）。
    """
    installed_at = _install_time_raw()
    shown_at = _install_time_text()
    display = f"{TOOL_VERSION} · 安装 {shown_at}" if shown_at else TOOL_VERSION
    return {
        "name": "toxlib",
        "version": TOOL_VERSION,
        "version_number": TOOL_VERSION_NUMBER,
        "installed_at": installed_at,
        "display": display,
    }

#: 本机 UI 态目录（最近项目 / 上次打开的编辑器 / 面板高度）。
#: 不在项目内，故按「本机」存放：``TOXLIB_UI_HOME`` 或 ``~/.toxlocal``。
UI_HOME_ENV = "TOXLIB_UI_HOME"
RECENT_LIMIT = 10
UI_STATE_DEFAULTS: dict[str, Any] = {
    "last_editor": None,
    "last_board": None,
    "panel_height": 0,
    "sidebar_width": 260,
    "tree_expanded": {},
    # b-481：左栏收起 / 右栏开合、宽度、页签（与 web/shell.js 的 DEFAULT_UI_STATE 同名）
    "explorer_collapsed": False,
    "right_panel_open": False,
    "right_panel_width": 320,
    # b-1512：右栏只保留「本页信息 + Agent」两个页签，默认本页信息
    "right_panel_tab": "terms",
    # b-1512：设置页左栏宽度（与 web/shell.js 的 DEFAULT_UI_STATE 同名成对）
    "settings_nav_width": 168,
    # b-490：命令面板的最近使用（最多 8 个条目 id，面板自己裁剪）
    "recent_palette": [],
    # b-967：新手教程是否看过（每机器一次；与 web/shell.js 的 DEFAULT_UI_STATE 同名成对）
    "tutorial_seen": False,
    # b-1272：新手指引已读版本列表（按机器记录，上限 10 条；门控以它为准，
    # tutorial_seen 保留为兼容别名。与 web/shell.js 的 DEFAULT_UI_STATE 同名成对）
    "tutorial_seen_versions": [],
    # b-1023 P4：关于页 Star 横幅是否被关闭（每机器一次，存 ui-state.json）。
    "about_star_dismissed": False,
    # b-1493：风格包与外观（与 web/shell.js 的 DEFAULT_UI_STATE 同名成对；
    # 缺包 / 无效包由 theme_store 回退内置 classic）。
    "theme": theme_store.DEFAULT_THEME,
    "appearance": theme_store.DEFAULT_APPEARANCE,
    # b-1573：宿主界面字号倍率（0.85–1.25，步进 0.05；全局单值不按主题分别记忆；
    # 与 web/shell.js 的 DEFAULT_UI_STATE 同名成对；非法值回落 1）。
    "font_scale": 1.0,
}

#: b-1573：界面字号缩放范围与步进（百分比整数判定；非法值回落到 1.0）。
FONT_SCALE_MIN = 0.85
FONT_SCALE_MAX = 1.25
FONT_SCALE_STEP = 0.05
FONT_SCALE_DEFAULT = 1.0


def normalize_font_scale(value: Any) -> float:
    """把字号倍率归一到 0.85–1.25（步进 0.05）；非法 / 缺省回落 1.0。

    - 只接受数值（或可解析为数值的字符串），拒绝 bool / NaN / inf；
    - 按百分比整数判定步进（85..125 %，5 的倍数），避免浮点误差；
    - 未知 / 越界 / 非步进值一律回落 ``FONT_SCALE_DEFAULT``（不夹取到边界）。
    """
    if isinstance(value, bool):
        return FONT_SCALE_DEFAULT
    try:
        num = float(value)
    except (TypeError, ValueError):
        return FONT_SCALE_DEFAULT
    if not math.isfinite(num):
        return FONT_SCALE_DEFAULT
    percent = round(num * 100)
    if abs(num * 100 - percent) > 1e-6:
        return FONT_SCALE_DEFAULT
    if percent < 85 or percent > 125 or (percent - 85) % 5 != 0:
        return FONT_SCALE_DEFAULT
    return round(percent / 100.0, 2)

#: 服务端持有的当前项目（13 §3：打开后由服务端记住，``GET /api/project`` 不带 path 时用它）。
_CURRENT_PROJECT: Optional[Path] = None
_CURRENT_LOCK = threading.Lock()


# --------------------------------------------------------------------------- #
# 错误与信封（11 §3 / §5）
# --------------------------------------------------------------------------- #
class ApiError(Exception):
    """带稳定 ``code`` 的 API 错误。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        hint: str = "",
        action: str = "",
        details: Optional[dict[str, Any]] = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.action = action
        self.details = details or {}


def _warn(code: str, message: str, details: Optional[dict[str, Any]] = None) -> dict:
    return {"code": code, "message": message, "details": details or {}}


def _success(data: Any, warnings: Optional[list] = None) -> dict:
    return {"ok": True, "data": data, "error": None, "warnings": list(warnings or [])}


def _failure(err: ApiError, warnings: Optional[list] = None) -> dict:
    return {
        "ok": False,
        "data": None,
        "error": {
            "code": err.code,
            "message": err.message,
            "hint": err.hint,
            "action": err.action or ERROR_ACTIONS.get(err.code, "检查输入"),
            "details": err.details,
        },
        "warnings": list(warnings or []),
    }


def _translate(exc: BaseException) -> ApiError:
    """把 core / storage 异常翻成 11 §5 的错误码。"""
    if isinstance(exc, ApiError):
        return exc
    if isinstance(exc, plugin_http.PluginRouteError):
        return ApiError(
            exc.code,
            exc.message,
            hint=exc.hint,
            action=exc.action,
            details=exc.details,
        )
    if isinstance(exc, plugin_view_state.PluginViewStateError):
        return ApiError(exc.code, exc.message, details=exc.details)
    if isinstance(exc, theme_store.ThemeError):
        return ApiError(exc.code, str(exc))
    if isinstance(exc, RunPublishError):
        return ApiError(exc.code, exc.message, hint=exc.hint, details=exc.details)
    if isinstance(exc, ProjectLocked):
        return ApiError(
            "E_PROJECT_LOCKED",
            exc.message or "项目被另一实例锁定",
            hint="改为只读打开，或等持有者释放锁",
            details={"holder": exc.holder},
        )
    if isinstance(exc, SchemaMajorMismatch):
        return ApiError("E_SCHEMA_MAJOR", exc.message)
    if isinstance(exc, PathEscape):
        return ApiError("E_SCHEMA_INVALID", exc.message)
    if isinstance(exc, RunImmutable):
        return ApiError("E_RUN_IMMUTABLE", exc.message)
    if isinstance(exc, NotFound):
        return ApiError("E_PROJECT_NOT_FOUND", exc.message)
    if isinstance(exc, UnknownExperimentType):
        return ApiError(
            "E_TYPE_UNKNOWN", str(exc), details={"registered": exc.registered}
        )
    if isinstance(exc, UnknownCalculator):
        return ApiError(
            "E_TYPE_UNKNOWN", str(exc), details={"registered": exc.registered}
        )
    if isinstance(exc, json.JSONDecodeError):
        return ApiError("E_SCHEMA_INVALID", f"JSON 不合法：{exc}")
    if isinstance(exc, ImportParseError):
        return ApiError("E_IMPORT_PARSE", str(exc))
    if isinstance(exc, PubChemImporterError):
        return ApiError("E_IO", str(exc))
    if isinstance(exc, FileNotFoundError):
        return ApiError("E_IO", f"文件不存在：{exc.filename}")
    if isinstance(exc, OSError):
        return ApiError("E_IO", str(exc))
    if isinstance(exc, StorageError):
        return ApiError(exc.code, exc.message)
    if isinstance(exc, ValueError):
        return ApiError("E_CALC_INVALID", str(exc))
    return ApiError("E_IO", f"未预期错误：{type(exc).__name__}: {exc}")


# --------------------------------------------------------------------------- #
# 读侧
# --------------------------------------------------------------------------- #
def _root(path: Optional[str]) -> Path:
    if not path:
        raise ApiError("E_USAGE", "缺少 path 参数（项目根）")
    root = Path(path).expanduser().resolve()
    if not (root / PROJECT_FILE).is_file():
        raise ApiError(
            "E_PROJECT_NOT_FOUND",
            f"未在 {root} 找到 {PROJECT_FILE}",
            hint="用 --project 指向项目根，或先 project init",
        )
    return root


def _find_experiment(root: Path, project: Any, exp_id: str) -> tuple[Experiment, Any, Path]:
    entry = next((e for e in project.study.experiments if e.exp_id == exp_id), None)
    if entry is None:
        raise ApiError("E_EXP_NOT_FOUND", f"实验不存在：{exp_id}")
    path = resolve_inside(root, entry.file)
    if not path.is_file():
        raise ApiError("E_EXP_NOT_FOUND", f"实验文件不存在：{entry.file}")
    data = json.loads(path.read_text(encoding="utf-8"))
    check_major(data, entry.file)
    return Experiment.from_dict(data), entry, path


def current_project() -> Optional[Path]:
    with _CURRENT_LOCK:
        return _CURRENT_PROJECT


def set_current_project(root: Optional[Path]) -> None:
    global _CURRENT_PROJECT
    with _CURRENT_LOCK:
        _CURRENT_PROJECT = root


def _project_data(root: Path, study: Study, *, locked: bool) -> dict[str, Any]:
    """项目信息读侧的统一形状（``project_info`` 与 ``project_update`` 共用）。"""
    return {
        "root": str(root),
        "schema_version": study.schema_version,
        "study_id": study.study_id,
        "title": study.title,
        "purpose": study.purpose,
        "background": study.background,
        "rationale": study.rationale,
        # 另一种形态的暂存槽（b-759 A1）：不在契约字段里，只供界面切回来还原。
        "background_alt": study.extras.get("background_alt"),
        "rationale_alt": study.extras.get("rationale_alt"),
        "compound": study.compound,
        "subject": study.subject,
        "ethics_approval": study.ethics_approval,
        "site": study.site,
        "period": study.period,
        "experiments": [entry.to_dict() for entry in study.experiments],
        "reagents": list(study.reagents or []),
        "assets": [asset.path for asset in (study.assets or [])],
        "exposure_baselines": [
            baseline.to_dict() for baseline in (study.exposure_baselines or [])
        ],
        "latest_run_id": study.latest_run_id,
        "locked": locked,
    }


def project_info(path: Optional[str]) -> tuple[Any, list]:
    if not path:
        current = current_project()
        path = str(current) if current is not None else None
    if not path:
        return None, []
    root = _root(path)
    store = get_project_store(root)
    warnings: list = []
    lock = ProjectLock(root)
    holder = lock.read()
    locked = holder is not None and not lock.is_stale(holder)
    if locked:
        warnings.append(
            _warn("W_PROJECT_LOCKED", "项目被另一实例锁定，已只读打开", {"holder": holder})
        )
    study = store.load().study
    return _project_data(root, study, locked=locked), warnings


def project_update(payload: dict) -> tuple[Any, list]:
    """项目信息页保存（b-759）：白名单字段 + 备份 + 校验 + 锁。

    只接受 ``PROJECT_EDITABLE_FIELDS`` 里出现的字段，逐项写入；未出现的保持原值。
    落盘走 ``store.save()``（内含 ``backup_before_overwrite`` + 原子写），不裸写。
    化合物未关联只给 warning，不阻断保存。
    """
    changes = {key: value for key, value in payload.items() if key != "path"}
    with _write_session(payload.get("path")) as (root, store):
        project = store.load()
        study = project.study
        try:
            changed = apply_study_changes(study, changes)
        except ValueError as exc:
            raise ApiError(
                "E_USAGE", str(exc), details={"fields": sorted(changes)}
            ) from None
        issues = validate_study(study)
        if issues:
            raise ApiError(
                "E_SCHEMA_INVALID",
                "; ".join(issue.message for issue in issues),
                details={"issues": [issue.to_dict() for issue in issues]},
            )
        store.save(project)
        warnings: list = []
        if not (study.compound or {}).get("entity_id"):
            warnings.append(
                _warn(
                    "W_COMPOUND_UNLINKED",
                    "受试物尚未关联化合物库条目（可选）",
                    {"compound": study.compound},
                )
            )
        data = _project_data(root, study, locked=False)
        data["changed"] = changed
        data["written"] = True
        return data, warnings


def _has_calculator(purpose: Optional[str]) -> bool:
    """该目的是否有可解析的计算器（b-388：菜单「计算试剂」按此启用）。

    经 ``resolve_calculator`` 查注册表：未注册的目的 → ``False``；
    目的声明了 ``calculator_ref`` 但该计算器未注册 → 抛 ``UnknownCalculator``，
    不静默当作「没有计算器」。
    """
    try:
        return resolve_calculator(str(purpose)) is not None
    except UnknownExperimentType:
        return False


def _reagent_plan_kind(purpose: Optional[str]) -> Optional[str]:
    """该目的的试剂计划路径；未注册目的按「无计划」处理。"""
    try:
        return reagent_plan_for(str(purpose))
    except UnknownExperimentType:
        return None


def _result_views(purpose: Optional[str]) -> tuple[str, ...]:
    """该目的的结果页归属；未注册目的按「无」处理。"""
    try:
        return result_views_for(str(purpose))
    except UnknownExperimentType:
        return ()


def experiments(path: Optional[str]) -> tuple[Any, list]:
    with _read_session(path) as (_root_path, store):
        items = []
        for entry in store.load().study.experiments:
            data = entry.to_dict()
            data["has_calculator"] = _has_calculator(data.get("type"))
            items.append(data)
        return items, []


def _design_treatnum(design: Optional[Design]) -> Optional[int]:
    """处理数 = 设计组个数（b-384）。"""
    if design is None:
        return None
    count = len(design.groups or [])
    return count if count > 0 else None


def _design_bio(design: Optional[Design]) -> Optional[int]:
    replicates = design.replicates if design is not None else None
    return int(replicates.biological) if replicates is not None else None


def _design_units(design: Optional[Design]) -> Optional[int]:
    """实验单元数 = 处理数 × 生物学重复数（b-384；与 reference count.py 同口径）。"""
    treatnum = _design_treatnum(design)
    bio = _design_bio(design)
    if treatnum is None or bio is None:
        return None
    return treatnum * bio


def _units_warnings(design: Optional[Design]) -> list:
    """实验单元数口径告警（b-627 后口径固定）。

    单元数 = 处理数 × 生物学重复数；各组「组内动物数」是另一指标，不再参与
    单元数推导，所以这里没有「各组 n 与重复数不一致」的告警。
    仅当设计组数与处理数对不上时提示（正常写入路径不会出现）。
    """
    if design is None:
        return []
    treatnum = _design_treatnum(design)
    count = len(design.groups or [])
    if treatnum is not None and count > 0 and count != treatnum:
        return [
            _warn(
                "W_UNITS_MISMATCH",
                f"设计组数 {count} 与处理数 {treatnum} 不一致；实验单元数仍按"
                "「处理数 × 生物学重复数」计算",
                {"groups": count, "treatnum": treatnum},
            )
        ]
    return []


def _experiment_assays(experiment: Experiment) -> list[str]:
    """实验的检测指标 = 用户勾选 ∪ 目的派生必测（b-387）。"""
    return effective_assays(experiment.purpose, experiment.assays)


def _file_sha256(path: Path) -> Optional[str]:
    try:
        return sha256_bytes(path.read_bytes())
    except OSError:
        return None


def experiment_detail(path: Optional[str], exp_id: Optional[str]) -> tuple[Any, list]:
    """实验概览上半部：设计摘要 + 板列表 + 设计来源的试剂输入。"""
    if not exp_id:
        raise ApiError("E_USAGE", "缺少 exp 参数")
    with _read_session(path) as (root, store):
        project = store.load()
        experiment, _entry, exp_path = _find_experiment(root, project, exp_id)
        plates: list[dict] = []
        for plate_id in experiment.plate_ids:
            try:
                plates.append(_plate_summary(store.load_plate(plate_id), linked=True))
            except NotFound:
                continue
        design = experiment.design
        # b-1092：实验设计读侧经 design.read 服务取快照；响应形状逐字段保持兼容。
        design_service = get_service(DESIGN_READ)
        snapshot = design_service.snapshot_from_experiment(experiment)
        snapshot_replicates = snapshot.get("replicates") or {}
        snapshot_groups = snapshot.get("groups") or []
        treatnum = len(snapshot_groups) if snapshot_groups else None
        try:
            biological = (
                int(snapshot_replicates["biological"])
                if snapshot_replicates.get("biological") is not None
                else None
            )
        except (TypeError, ValueError):
            biological = None
        try:
            technical = (
                int(snapshot_replicates["technical"])
                if snapshot_replicates.get("technical") is not None
                else None
            )
        except (TypeError, ValueError):
            technical = None
        units = treatnum * biological if treatnum is not None and biological is not None else None
        assays = _experiment_assays(experiment)
        warnings = _units_warnings(design)
        data = {
            "exp_id": experiment.exp_id,
            "purpose": experiment.purpose,
            "assays": assays,
            # 供 GUI 使用的别名（与 purpose/assays 同义；界面层不出现代码词）
            "goal": experiment.purpose,
            "selected": assays,
            "allowed": list(allowed_assays(experiment.purpose)),
            "required": list(required_assays(experiment.purpose)),
            # R15（b-770）：试剂页也照注册表声明决定是否显示指标勾选块。
            "assay_picker": assay_picker_for(experiment.purpose),
            # deprecated 别名：一个主版本内保留
            "type": experiment.purpose,
            "title": experiment.title,
            "design": snapshot.get("design"),
            "treatnum": treatnum,
            "units": units,
            "technical": technical,
            "biological": biological,
            "plates": plates,
            "plate_ids": list(experiment.plate_ids),
            "design_sha256": _file_sha256(exp_path),
            "units_source": "design" if units is not None else "missing",
            "has_calculator": _has_calculator(experiment.purpose),
        }
        return data, warnings


def _plate_for(store: ProjectStore, experiment: Experiment, plate_id: Optional[str] = None):
    """选实验的板：指定 id > ``plate_ids[0]`` > 空板；旧内联板作兜底。"""
    target = plate_id or (experiment.plate_ids[0] if experiment.plate_ids else None)
    if target is None:
        return Plate(), None
    try:
        return store.load_plate(target), target
    except NotFound:
        legacy = getattr(experiment, "legacy_plate", None)
        if legacy is not None and legacy.id == target:
            return legacy, target
        return Plate(id=target), target


def board_data(path: Optional[str], exp_id: Optional[str], plate_id: Optional[str] = None) -> tuple[Any, list]:
    if not exp_id:
        raise ApiError("E_USAGE", "缺少 exp 参数")
    with _read_session(path) as (root, store):
        experiment, _entry, _file = _find_experiment(root, store.load(), exp_id)
        plate, _target = _plate_for(store, experiment, plate_id)
        board = PlateBoard(plate)
        groups = []
        by_id = {group.id: group for group in board.groups()}
        # b-1643：GroupView.alias 对单层组恒为 None；/api/board 以源组真实 alias 为准
        # （无 alias 的旧组保持 None，不回退 name），两层组行为不变。
        source_alias_by_id: dict[str, Optional[str]] = {}
        for group in board.groups():
            roles = group_roles(group) if getattr(group, "bio_repeats", None) is not None else None
            source_group = plate.group_by_id(group.id)
            raw_alias = getattr(source_group, "alias", None) if source_group is not None else None
            source_alias_by_id[group.id] = raw_alias
            alias_value = raw_alias if raw_alias is not None else (group.alias if roles is not None else None)
            full_labels = plate.group_labels(source_group) if source_group is not None else {}
            ordered_labels = list(full_labels.values())
            item = {
                "id": group.id,
                "name": group.name,
                "type": group.type,
                "replicate_count": group.replicate_count,
                "direction": group.direction,
                "members": list(group.members),
                "color": group.color,
                "design_group_id": group.design_group_id,
                "alias": alias_value,
                "bio": group.bio_repeats,
                "tech": group.tech_repeats,
                "order": group.order_within_group,
                "dilution": source_group.dilution if source_group is not None else None,
                "two_level": roles is not None,
                "prefix_segments": split_segments(alias_value) if alias_value else [],
                "full_labels": full_labels,
                "label_range": (
                    [ordered_labels[0], ordered_labels[-1]] if ordered_labels else []
                ),
                "replicate_index": {
                    well: board.replicate_index(well) for well in group.members
                },
            }
            groups.append(item)
        # 固定返回全部 96 孔（空孔 group_id=null），供前端渲染选区与空孔状态。
        wells = []
        for row in range(board.rows()):
            for col in range(board.cols()):
                well = f"{ROWS[row]}{col + 1}"
                cell = board.well(row, col)
                group = by_id.get(cell.group_id) if cell is not None else None
                roles = (
                    board.replicate_roles(well)
                    if cell is not None and hasattr(board, "replicate_roles")
                    else None
                )
                wells.append(
                    {
                        "well": well,
                        "group_id": cell.group_id if cell is not None else None,
                        "group_name": group.name if group is not None else None,
                        "group_type": group.type if group is not None else None,
                        "group_alias": (
                            (source_alias_by_id.get(group.id) or group.name)
                            if group is not None
                            else None
                        ),
                        "gene": cell.gene if cell is not None else None,
                        "dilution": cell.dilution if cell is not None else None,
                        "well_type": cell.well_type if cell is not None else None,
                        "note": cell.note if cell is not None else None,
                        "replicate_index": board.replicate_index(well),
                        "replicate_bio": roles[0] if roles is not None else None,
                        "replicate_tech": roles[1] if roles is not None else None,
                        "group_label": (
                            f"{group.alias or group.name}-{roles[0]}"
                            if roles is not None and group is not None
                            else None
                        ),
                        "full_label": plate.full_label_of(well),
                    }
                )
        data = {
            "exp_id": experiment.exp_id,
            "type": experiment.purpose,
            "plate": plate.id or None,
            "plate_name": plate.name,
            "plate_assay": plate.assay,
            "plate_ids": list(experiment.plate_ids),
            "format": plate.format,
            "segment_count": plate.prefix_segment_count(),
            "segment_notes": plate.effective_segment_notes(),
            "auto_segment_names": list(AUTO_SEGMENT_NAMES),
            "groups": groups,
            "wells": wells,
            "computed": False,
        }
        return data, []


def board_svg(
    path: Optional[str],
    exp_id: Optional[str],
    plate_id: Optional[str] = None,
    mode: Optional[str] = None,
    paper: Optional[str] = None,
    orientation: Optional[str] = None,
    font_pt: Optional[str] = None,
) -> str:
    """板 SVG；``mode=export`` 走导出尺寸 profile，其余用屏幕 profile。

    b-402：``paper`` / ``orientation`` / ``font_pt`` 直接交给渲染层的参数化入口，
    不在这里做格式分支（G-9：屏幕与导出仍同一份 ``render_plate_svg``）。
    """
    if not exp_id:
        raise ApiError("E_USAGE", "缺少 exp 参数")
    with _read_session(path) as (root, store):
        experiment, _entry, _file = _find_experiment(root, store.load(), exp_id)
        plate, _target = _plate_for(store, experiment, plate_id)
        return render_plate_svg(
            plate,
            mode=mode or "screen",
            paper=paper,
            orientation=orientation,
            font_pt=font_pt,
        )


def plate_export_subject(path: Optional[str], plate_id: Optional[str]) -> Any:
    """加载并校验一块板，作为导出器的 subject（与 CLI 导出同源）。"""
    if not plate_id:
        raise ApiError("E_USAGE", "缺少 plate 参数")
    with _read_session(path) as (_root, store):
        try:
            plate = store.load_plate(plate_id)
        except NotFound:
            raise ApiError(
                "E_PLATE_NOT_FOUND", f"板不存在：{plate_id}", hint="先新建板，或从板列表里选一块"
            ) from None
        issues = validate_plate(plate)
        if issues:
            raise ApiError(
                "E_BOARD_INTEGRITY",
                "; ".join(issue.message for issue in issues),
                details={"issues": [issue.to_dict() for issue in issues]},
            )
        # b-900：导出是把板变成交付物的动作，重名组在这里阻断（只读显示不拦）。
        _check_duplicate_aliases_or_raise(
            plate, action="导出", hint="先给重名的组改名，再导出"
        )
        return plate


def _registry_assay_display_names(*, plate: bool) -> dict[str, str]:
    """注册表派生「检测项显示名」：按能力位筛选，保持注册顺序。

    ``plate=True`` 取板可标注能力位（``plate.assay``），否则取目的可勾选能力位
    （``assay``）。qPCR / 「无关」不是注册表项，仍由 ``labels.json`` 静态提供。
    """
    ensure_builtin_assays()
    keys = (
        assays_with(plate_annotatable=True)
        if plate
        else assays_with(goal_selectable=True)
    )
    return {key: get_assay(key).display_name for key in keys}


def _registry_assay_calculations(*, plate: bool) -> dict[str, str]:
    """注册表派生「检测项计算公式」：与显示名同一批 key，空文案不收录。

    b-743：公式属于「这个检测项是什么」，放描述符（``AssaySpec.calculation``）
    这一层；随 ``/api/labels`` 的 assay 清单一起给 UI，结果落盘后也能查到。
    """
    ensure_builtin_assays()
    keys = (
        assays_with(plate_annotatable=True)
        if plate
        else assays_with(goal_selectable=True)
    )
    out: dict[str, str] = {}
    for key in keys:
        text = str(getattr(get_assay(key), "calculation", "") or "")
        if text:
            out[key] = text
    return out


def _merge_registry_assay_labels(
    data: list, code: str, *, plate: bool
) -> None:
    """把 code=assay / plate.assay 的静态比色法名单替换为注册表派生（b-517）。

    静态 ``labels.json`` 只留非注册表项（qPCR、无关）；派生项插到它们前面，
    保证既有 5 项的 values 顺序与内容逐字节不变。b-743 另带一份
    ``calculations``（key → 公式文案），供结果页/试剂计划显示。
    """
    derived = _registry_assay_display_names(plate=plate)
    for entry in data:
        if entry.get("code") != code:
            continue
        values = dict(derived)
        values.update(entry.get("values") or {})
        entry["values"] = values
        entry["calculations"] = _registry_assay_calculations(plate=plate)
        return


def _merge_registry_goal_labels(data: list) -> None:
    """把 code=experiment.goal 的静态名单用注册表派生的显示名覆盖（b-528）。

    注册表项优先（运行期新注册的目的自动出现在「新建实验」下拉与概览）；
    ``labels.json`` 里未注册的键保留为 fallback（非注册表目的）。静态键的插入
    位置不变，内置 4 个目的的 values 顺序与文本仍与改动前逐字节一致。
    """
    derived = {purpose: display_name_for(purpose) for purpose in purposes()}
    for entry in data:
        if entry.get("code") != "experiment.goal":
            continue
        values = dict(entry.get("values") or {})
        values.update(derived)
        entry["values"] = values
        return


def labels() -> tuple[Any, list]:
    """术语表：界面中文名的唯一来源（b-377；assay / experiment.goal 显示名由注册表派生）。"""
    data = json.loads(LABELS_PATH.read_text(encoding="utf-8"))
    _merge_registry_assay_labels(data, "assay", plate=False)
    _merge_registry_assay_labels(data, "plate.assay", plate=True)
    _merge_registry_goal_labels(data)
    return data, []


def messages() -> tuple[Any, list]:
    """界面消息目录（b-904）：长句与插值句，键 → 模板（``{name}`` 占位）。

    与 ``labels.json`` 的分工：术语表放名词 / 短标签（需要 zh / help / definition），
    这里放完整提示句。前端用 ``msg(code, params)`` 取模板并替换占位符。
    """
    return json.loads(MESSAGES_PATH.read_text(encoding="utf-8")), []


def options() -> tuple[Any, list]:
    """选项 / 映射目录（b-906）：表 id → ``{code: 显示名}``。

    放「机器码 → 显示名」的映射（介质 / 基准 / 核验状态等），机器码不动，
    前端用 ``opt(table_id, code)`` 取显示名。
    """
    return json.loads(OPTIONS_PATH.read_text(encoding="utf-8")), []


def experiment_type_sets() -> tuple[Any, list]:
    """实验目的 → 可选 / 必测指标 + 路由事实（前端新建实验与试剂计划用；b-517 / b-519）。

    直接读 assay 注册表与实验目的注册表派生，运行期新注册的目的 / 检测项自动出现；
    与 ``core/design/assays.py`` 的兼容快照对内置项一致。
    """
    allowed, required = purpose_assay_sets()
    types: dict[str, dict[str, Any]] = {}
    for purpose in purposes():
        calculator = resolve_calculator(purpose)
        types[purpose] = {
            "display_name": display_name_for(purpose),
            "allowed": list(allowed.get(purpose, [])),
            "required": list(required.get(purpose, [])),
            "default": list(default_assays_for(purpose)),
            # R15（b-770）：该目的是否提供「检测指标」选择器——注册表声明，前端照它
            # 显隐，不判 purpose 字面串。
            "assay_picker": assay_picker_for(purpose),
            "reagent_plan": reagent_plan_for(purpose),
            "file_types": [list(item) for item in file_types_for(purpose)],
            "result_views": list(result_views_for(purpose)),
            # b-542 / b-769：实验节点下的有序树步骤。host 指明挂在哪一层——
            # "top" 顶层 / "design" 设计下 / "records" 实验记录下 / "analysis" 分析下；
            # 前端按 host 路由，不按 kind 硬编码分组。
            "tree_steps": [
                {"kind": kind, "label_code": label_code, "host": host}
                for kind, label_code, host in tree_steps_for(purpose)
            ],
            # b-762（B-2）：该目的的设计字段声明——前端按这份清单决定显隐，
            # 校验按同一份声明的必填子集执行；前端不判断 purpose 字面串。
            "design_fields": list(design_fields_for(purpose)),
            "required_design_fields": list(required_design_fields_for(purpose)),
            "calculator": (
                None
                if calculator is None
                else {"key": calculator.key, "version": calculator.version}
            ),
        }
    return ({"types": types}, [])


# --------------------------------------------------------------------------- #
# 设置 / 命令注册表（b-386）
# --------------------------------------------------------------------------- #
#: /api/commands 对外字段（b-524）：``action`` 只进内部注册表与 /api/command-meta，
#: 不随 /api/commands 下发，保证该接口与 P5b 之前逐字节一致。
_COMMAND_PUBLIC_FIELDS = ("id", "title", "category", "default", "scope", "description")


def _builtin_command_rows() -> list[Any]:
    return json.loads(COMMANDS_PATH.read_text(encoding="utf-8"))


def _plugin_command_rows() -> list[dict[str, Any]]:
    """已启用且 manifest 合法的插件 contributions.commands（b-1085）。

    未启用 / manifest 非法的插件不贡献命令；命令子项已由 manifest 校验器归一化
    （scope / action / category / description / default 都有默认值）。
    """
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for record in plugin_records():
        if not record.get("enabled") or record.get("manifest_error"):
            continue
        contributions = record.get("contributions") or {}
        commands = contributions.get("commands") or []
        if not isinstance(commands, list):
            continue
        for item in commands:
            if not isinstance(item, dict):
                continue
            command_id = str(item.get("id") or "").strip()
            if not command_id or command_id in seen:
                continue
            seen.add(command_id)
            rows.append(
                {
                    "id": command_id,
                    "title": str(item.get("title") or command_id),
                    "category": str(item.get("category") or ""),
                    "default": item.get("default"),
                    "scope": str(item.get("scope") or "global"),
                    "description": str(item.get("description") or ""),
                    "action": str(item.get("action") or command_id),
                }
            )
    return rows


def _command_rows() -> list[Any]:
    """内置 commands.json 行 + 已启用合法插件的 contributions.commands（追加在后）。"""
    rows = list(_builtin_command_rows())
    seen = {
        str(item.get("id"))
        for item in rows
        if isinstance(item, dict) and item.get("id")
    }
    for item in _plugin_command_rows():
        if item["id"] in seen:
            continue  # 同 id 内置优先；跨插件重复按 plugin_id 排序保留首个
        seen.add(item["id"])
        rows.append(item)
    return rows


def commands() -> tuple[Any, list]:
    """命令注册表：快捷键编辑与 keydown 分发的唯一数据源。"""
    data = [
        {field: item[field] for field in _COMMAND_PUBLIC_FIELDS if field in item}
        for item in _command_rows()
        if isinstance(item, dict)
    ]
    return data, []


#: 键位语法 / 保留键的唯一真源在 core/plugins/keybindings.py（b-1090：manifest 校验
#: contributions.commands[].default 与这里共用同一套规则；RESERVED_CHORDS 直接导入）。
def _valid_chord(chord: str) -> bool:
    """兼容旧引用；规则实现见 core.plugins.keybindings.valid_chord。"""
    return valid_chord(chord)


def _registry() -> dict[str, dict]:
    data = _command_rows()
    return {str(item["id"]): item for item in data if isinstance(item, dict) and item.get("id")}


def _scopes(registry: dict[str, dict]) -> list[str]:
    """注册表里出现过的 scope，按首次出现顺序（与 commands.json 同序）。"""
    scopes: list[str] = []
    for item in registry.values():
        scope = str(item.get("scope") or "")
        if scope and scope not in scopes:
            scopes.append(scope)
    return scopes


def command_meta() -> tuple[Any, list]:
    """命令描述符的附加元数据（b-524）：动作、保留键、scope 集合。

    ``/api/commands`` 保持既有字段不变；前端另取本接口合并成完整描述符。
    保留键与 scope 都从注册表 / 常量派生，前端不再自己抄一份。
    """
    registry = _registry()
    actions = {
        command_id: str(item["action"])
        for command_id, item in registry.items()
        if item.get("action")
    }
    return (
        {
            "actions": actions,
            "reserved": sorted(RESERVED_CHORDS),
            "scopes": _scopes(registry),
        },
        [],
    )


def _validate_keybindings(overrides: dict[str, Any]) -> dict[str, str]:
    """校验用户覆盖并返回规范化后的覆盖表。

    - 只允许注册表里存在的命令 id；
    - 组合必须合法，且不得是系统保留键；
    - **同一作用域内** chord 不得重复（用户拍板：冲突禁止保存，不覆盖）。
    """
    registry = _registry()
    clean: dict[str, str] = {}
    for raw_id, raw_chord in overrides.items():
        command_id = str(raw_id)
        if command_id not in registry:
            raise ApiError("E_USAGE", f"未知命令：{command_id}")
        chord = "" if raw_chord is None else str(raw_chord).strip()
        if chord and not _valid_chord(chord):
            raise ApiError(
                "E_KEYBINDING_INVALID",
                f"按键组合不合法：{chord}",
                hint="用 Ctrl / Alt / Shift 加一个按键，例如 Ctrl+Shift+E",
            )
        if chord in RESERVED_CHORDS:
            raise ApiError(
                "E_KEYBINDING_INVALID",
                f"「{chord}」是系统保留键，不能绑定",
                hint="换一个组合",
            )
        clean[command_id] = chord

    effective: dict[str, str] = {}
    for command_id, item in registry.items():
        if command_id in clean:
            chord = clean[command_id]
        else:
            chord = str(item.get("default") or "")
        if chord:
            effective[command_id] = chord

    conflicts: list[dict[str, Any]] = []
    for scope in _scopes(registry):
        by_chord: dict[str, list[str]] = {}
        for command_id, chord in effective.items():
            if registry[command_id].get("scope") != scope:
                continue
            by_chord.setdefault(chord, []).append(command_id)
        for chord, ids in by_chord.items():
            if len(ids) < 2:
                continue
            titles = [str(registry[command_id].get("title") or command_id) for command_id in ids]
            conflicts.append(
                {
                    "chord": chord,
                    "scope": scope,
                    "commands": ids,
                    "titles": titles,
                    "message": f"「{chord}」与 {'、'.join(titles)} 冲突",
                }
            )
    if conflicts:
        first = conflicts[0]
        raise ApiError(
            "E_KEYBINDING_CONFLICT",
            first["message"],
            hint="同一个作用域内一个按键只能绑一个命令",
            details={"conflicts": conflicts},
        )
    return clean


def settings_get() -> tuple[Any, list]:
    data = settings_store.load_settings()
    data.pop("raw", None)
    data["defaults"] = settings_store.DEFAULTS
    return data, []


def settings_effective() -> tuple[Any, list]:
    return settings_store.effective_paths(current_project()), []


def settings_save(payload: dict, *, dry_run: bool = False) -> tuple[Any, list]:
    updates: dict[str, Any] = {}
    for section in ("general", "paths", "server", "acute", "update", "network", "dependencies"):
        value = payload.get(section)
        if value is not None:
            if not isinstance(value, dict):
                raise ApiError("E_USAGE", f"{section} 必须是对象")
            updates[section] = value
    if payload.get("keybindings") is not None:
        if not isinstance(payload["keybindings"], dict):
            raise ApiError("E_USAGE", "快捷键覆盖必须是对象")
        updates["keybindings"] = _validate_keybindings(payload["keybindings"])
    if payload.get("registry_choices") is not None:
        if not isinstance(payload["registry_choices"], dict):
            raise ApiError("E_USAGE", "实现选择必须是对象")
        updates["registry_choices"] = payload["registry_choices"]
    updates["migrate"] = bool(payload.get("migrate")) and not dry_run
    try:
        saved = settings_store.save_settings(updates, dry_run=dry_run)
    except ValueError as exc:
        raise ApiError("E_USAGE", str(exc)) from None
    saved.pop("raw", None)
    saved["effective"] = settings_store.effective_paths(current_project())
    if dry_run:
        saved["written"] = False
    return saved, []


#: 依赖扫描结果进程内缓存（GET 复用；POST /api/settings/dependencies/scan 清空）。
_DEPENDENCY_SCAN_CACHE: dict[str, Any] = {"result": None}


def _current_dependency(kind: str) -> dict[str, Any] | None:
    from adapters import dependency_probe

    settings = settings_store.load_settings()["settings"]
    deps = settings.get("dependencies") or {}
    key = "python" if kind == "python" else "r"
    selected = deps.get(key)
    if selected:
        try:
            return dependency_probe.inspect_dependency(kind, str(selected), source="selected")
        except Exception:
            return None
    if kind == "python":
        version = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
        applicable, reason = dependency_probe.classify_python_version(version)
        exe = str(Path(sys.executable))
        return {
            "kind": "python",
            "path": exe,
            "executable": exe,
            "version": version,
            "source": "current",
            "applicable": applicable,
            "reason": reason,
        }
    try:
        from adapters.analysis import r_engine

        rscript = r_engine.locate_rscript()
    except Exception:
        rscript = None
    if rscript is None:
        return None
    try:
        return dependency_probe.inspect_dependency("r", str(rscript), source="auto")
    except Exception:
        return None


def settings_dependencies(refresh: bool = False) -> tuple[Any, list]:
    """设置页依赖/环境区：当前选择 + 本机候选清单 + 来源分组信息。"""
    from adapters import dependency_probe

    if refresh or _DEPENDENCY_SCAN_CACHE.get("result") is None:
        _DEPENDENCY_SCAN_CACHE["result"] = dependency_probe.scan_dependencies()
    scanned = _DEPENDENCY_SCAN_CACHE["result"]
    settings = settings_store.load_settings()["settings"]
    deps = settings.get("dependencies") or {}
    python_candidates = dependency_probe.dedupe_candidates(
        scanned.get("python", []), kind=dependency_probe.KIND_PYTHON
    )
    r_candidates = dependency_probe.dedupe_candidates(
        scanned.get("r", []), kind=dependency_probe.KIND_R
    )
    result = {
        "selected": {
            "python": deps.get("python"),
            "r": deps.get("r"),
        },
        "current": {
            "python": _current_dependency("python"),
            "r": _current_dependency("r"),
        },
        "python": python_candidates,
        "r": r_candidates,
        "candidates": scanned.get("candidates", []),
        # b-1192：与下载器共用的纯函数分组 / 选择解析（同一 dependency_probe 契约）。
        "groups": {
            "python": dependency_probe.group_by_source(python_candidates),
            "r": dependency_probe.group_by_source(r_candidates),
        },
        "resolved": {
            "python": dependency_probe.resolve_selection(
                dependency_probe.KIND_PYTHON, deps.get("python") or "auto", python_candidates
            ),
            "r": dependency_probe.resolve_selection(
                dependency_probe.KIND_R, deps.get("r") or "auto", r_candidates
            ),
        },
        "scan_error": scanned.get("error"),
        "module_missing": bool(scanned.get("module_missing")),
        "effective": {
            "python": "Python 选择用于创建隔离 .venv：下次安装 / 重建虚拟环境时生效（不热切换当前进程）。",
            "r": "R 选择在下一次分析调用时重新读取设置即生效（无需重启）；当前运行进程不热替换已启动的外部调用。",
        },
        "settings_file": str(settings_store.settings_path()),
    }
    return result, []


def settings_scan_dependencies(payload: Any = None) -> tuple[Any, list]:
    _DEPENDENCY_SCAN_CACHE["result"] = None
    return settings_dependencies(refresh=True)


def settings_reset_ui_state() -> tuple[Any, list]:
    """只重置本机界面状态，不碰项目数据。"""
    home = _ui_home()
    removed: list[str] = []
    for name in ("ui-state.json",):
        target = home / name
        if target.is_file():
            try:
                target.unlink()
                removed.append(name)
            except OSError:
                pass
    return {"removed": removed, "state_home": str(home)}, []


def settings_open_state() -> tuple[Any, list]:
    home = _ui_home()
    home.mkdir(parents=True, exist_ok=True)
    _dialog, reveal_port = get_host()
    try:
        opened = reveal_port.open_path(str(home))
    except Exception:
        opened = False
    if not opened:
        raise ApiError("E_IO", "无法打开状态目录")
    return {"path": str(home)}, []


def _compound_repository(root: Path) -> CompoundRepository:
    """项目内 + （已配置的）跨项目共享库。"""
    return get_compound_repository(root, shared_root=settings_store.shared_library_path())


def _reagent_repository(root: Path) -> ReagentRepository:
    """项目内 + （已配置的）跨项目共享库；试剂写入只落项目层。"""
    return get_reagent_repository(root, shared_root=settings_store.shared_library_path())


# --------------------------------------------------------------------------- #
# 本机 UI 态：最近项目 / 上次打开的编辑器（13 §3 · b-379）
# --------------------------------------------------------------------------- #
def _ui_home() -> Path:
    """本机 UI 态目录：环境变量 > 设置里的状态目录 > ``~/.toxlocal``。"""
    return settings_store.state_home()


def _read_json_file(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        return default


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def recent() -> tuple[Any, list]:
    """最近打开的项目（``recent.json``，最多 ``RECENT_LIMIT`` 条）。"""
    raw = _read_json_file(_ui_home() / "recent.json", [])
    if not isinstance(raw, list):
        return [], []
    items, seen = [], set()
    for entry in raw:
        if not isinstance(entry, dict) or not entry.get("path"):
            continue
        value = str(entry["path"])
        if value in seen:
            continue
        seen.add(value)
        path = Path(value)
        items.append(
            {
                "path": value,
                "name": entry.get("name") or path.name,
                "last_opened_at": entry.get("last_opened_at"),
                "exists": path.is_dir() and (path / PROJECT_FILE).is_file(),
            }
        )
        if len(items) >= RECENT_LIMIT:
            break
    return items, []


def _remember_project(root: Path) -> None:
    home = _ui_home()
    home.mkdir(parents=True, exist_ok=True)
    raw = _read_json_file(home / "recent.json", [])
    entries = raw if isinstance(raw, list) else []
    value = str(root)
    entries = [
        entry
        for entry in entries
        if isinstance(entry, dict) and str(entry.get("path")) != value
    ]
    entries.insert(0, {"path": value, "name": root.name, "last_opened_at": _utc_now()})
    write_json_atomic(home / "recent.json", entries[:RECENT_LIMIT])


# --------------------------------------------------------------------------- #
# 项目注册表（b-976）：projects.json 是多项目树的数据源
# --------------------------------------------------------------------------- #
def _project_summary(root: Path) -> dict:
    """轻量摘要：直接读 study.toxproj，不取锁（树只展示，不做写前校验）。"""
    return project_registry.project_summary(root)


def _project_path_key(value: Any) -> str:
    """注册表里的路径键：统一 expanduser + resolve，避免同一项目两种写法各存一条。"""
    return project_registry.project_path_key(value)


def _read_projects() -> list[dict]:
    return project_registry.read_projects()


def _write_projects(entries: list[dict]) -> None:
    project_registry.write_projects(entries)


def _register_project(root: Path, *, sample: bool = False) -> None:
    project_registry.register_project(root, sample=sample)


def _unregister_project(root: Path) -> bool:
    return project_registry.unregister_project(root)


def projects_list() -> tuple[Any, list]:
    """注册项 + exists / 摘要；服务端当前项目若不在注册表则临时补进返回。"""
    current = current_project()
    items: list[dict] = []
    seen: set[str] = set()
    for entry in _read_projects():
        path = Path(entry["path"])
        item = dict(entry)
        item["exists"] = path.is_dir() and (path / PROJECT_FILE).is_file()
        item["active"] = current is not None and str(current) == entry["path"]
        if item["exists"]:
            item.update(_project_summary(path))
        seen.add(entry["path"])
        items.append(item)
    if current is not None and str(current) not in seen:
        item = {
            "path": str(current),
            "name": current.name,
            "added_at": None,
            "last_opened_at": None,
            "sample": _project_path_key(current) == _project_path_key(_sample_project_path()),
            "exists": (current / PROJECT_FILE).is_file(),
            "active": True,
        }
        if item["exists"]:
            item.update(_project_summary(current))
        items.insert(0, item)
    return items, []


def projects_add(payload: dict) -> tuple[Any, list]:
    raw = payload.get("path")
    if not raw:
        raise ApiError("E_USAGE", "注册项目需要 path")
    data, warnings = project_info(str(raw))
    _register_project(Path(data["root"]))
    return projects_list()[0], warnings


def projects_remove(payload: dict) -> tuple[Any, list]:
    raw = payload.get("path")
    if not raw:
        raise ApiError("E_USAGE", "移除项目需要 path")
    root = Path(str(raw)).expanduser().resolve()
    if current_project() is not None and root == current_project():
        raise ApiError("E_USAGE", "不能从项目列表移除当前打开的项目")
    removed = _unregister_project(root)
    return {"removed": removed, "path": str(root), "projects": projects_list()[0]}, []


# --------------------------------------------------------------------------- #
# 示例项目（b-976）：随包目录 → state_home/projects/sample
# --------------------------------------------------------------------------- #
def _sample_source() -> Path:
    return project_registry.sample_source()


def _sample_project_path() -> Path:
    return project_registry.sample_project_path()


def _copy_sample_tree(source: Path, target: Path) -> None:
    """复制示例项目；``.toxlocal`` / ``__pycache__`` 是本机锁与缓存，不随复制。"""
    try:
        project_registry.copy_sample_tree(source, target)
    except FileExistsError as exc:
        raise ApiError("E_PROJECT_EXISTS", str(exc)) from None


def ensure_sample_project() -> dict:
    """首启把随包示例复制到可写目录并注册；已存在则只补注册（可重复调用）。"""
    try:
        return project_registry.ensure_sample_project()
    except FileExistsError as exc:
        raise ApiError("E_PROJECT_EXISTS", str(exc)) from None


def reset_sample_project() -> tuple[Any, list]:
    """重置示例：旧示例整体移进 state_home/trash，再复制一份干净示例。"""
    try:
        result = project_registry.reset_sample()
    except FileNotFoundError:
        raise ApiError("E_IO", "随包示例项目缺失") from None
    if result["trashed"] and current_project() == Path(result["path"]):
        set_current_project(None)
    result["projects"] = projects_list()[0]
    return result, []


# --------------------------------------------------------------------------- #
# 整条实验复制（b-978）：源实验闭包 → core 分配/重映射 → 目标项目落盘
# --------------------------------------------------------------------------- #
def _remove_tree_force(path: Path) -> None:
    """记录目录写完置只读；Windows 删除前先恢复写权限。"""
    if not path.exists():
        return
    for base, _dirs, files in os.walk(path):
        for name in files:
            try:
                os.chmod(os.path.join(base, name), 0o666)
            except OSError:
                pass
    shutil.rmtree(path, ignore_errors=True)


def _target_project_ids(root: Path) -> dict[str, set[str]]:
    """目标项目里已占用的 实验 / 板 / 记录 / 分析 ID。"""
    from adapters.analysis.storage import list_analyses

    store = get_project_store(root, read_only=True)
    project = store.load()
    # b-1092：记录 id 集合经 record.query 服务读取（实验 / 板 / 分析仍走存储层）。
    record_items = get_service(RECORD_QUERY).list(root)
    return {
        "experiments": {entry.exp_id for entry in project.study.experiments},
        "plates": {plate.id for plate in store.list_plates()},
        "records": {item["record_id"] for item in record_items},
        "analyses": {
            str(item.get("analysis_id"))
            for item in list_analyses(root)
            if item.get("analysis_id")
        },
    }


def _read_experiment_closure(source_root: Path, exp_id: str) -> CopySource:
    """读源实验的完整闭包（实验 + 板 + 记录 + 分析），只读、不加锁。"""
    from adapters.analysis.storage import list_analyses

    store = get_project_store(source_root, read_only=True)
    project = store.load()
    experiment, _entry, _path = _find_experiment(source_root, project, exp_id)
    experiment_dict = experiment.to_dict()

    plates = []
    for plate_id in experiment_dict.get("plate_ids") or []:
        try:
            plates.append(store.load_plate(plate_id).to_dict())
        except NotFound:
            continue

    # b-1092：复制闭包里的记录 / 试剂 / 化合物读取统一经服务接口。
    record_service = get_service(RECORD_QUERY)
    reagent_service = get_service(REAGENT_LIBRARY)
    compound_service = get_service(COMPOUND_LIBRARY)
    records = []
    for item in record_service.list(source_root, exp=exp_id):
        detail = record_service.get(source_root, item["record_id"]) or {}
        records.append(
            {
                "record_id": item["record_id"],
                "payload": detail.get("payload") or {},
                "tables": [
                    {"name": table.get("name"), "rows": list(table.get("rows") or [])}
                    for table in detail.get("tables") or []
                ],
            }
        )

    payloads = [record.get("payload") or {} for record in records]
    reagents: list[dict] = []
    for reagent_id in referenced_reagent_ids(experiment_dict, payloads):
        reagent = reagent_service.get_stored(source_root, reagent_id)
        if reagent is not None:
            reagents.append(reagent)
    compounds: list[dict] = []
    for compound_id in referenced_compound_ids(experiment_dict, payloads, reagents):
        compound = compound_service.get_stored(source_root, compound_id)
        if compound is not None:
            compounds.append(compound)

    return CopySource(
        exp_id=exp_id,
        experiment=experiment_dict,
        plates=plates,
        records=records,
        analyses=list_analyses(source_root, experiment=exp_id),
        reagents=reagents,
        compounds=compounds,
    )


def _copy_analysis_directory(
    source_root: Path,
    target_root: Path,
    source_id: str,
    manifest: dict,
) -> None:
    """把一份分析目录原样复制到目标项目；只重写 manifest 的身份字段。

    产物字节不动 → ``adapters.analysis.storage.read_analysis`` 的 sha256 校验
    仍然成立。先写 ``.staging-<id>`` 再整目录 rename，失败不留半份。
    """
    analysis_dir = target_root / "analysis"
    destination = analysis_dir / str(manifest["analysis_id"])
    if destination.exists():
        raise ApiError("E_COPY_CONFLICT", f"分析目录已存在：{manifest['analysis_id']}")
    staging = analysis_dir / f".staging-{manifest['analysis_id']}"
    _remove_tree_force(staging)
    staging.mkdir(parents=True, exist_ok=True)
    try:
        for item in manifest.get("artifacts") or []:
            name = str(item.get("name") or "")
            relative = PurePosixPath(name)
            if (
                not name
                or relative.is_absolute()
                or ".." in relative.parts
                or ":" in relative.parts[0]
            ):
                raise ApiError("E_COPY_CONFLICT", f"分析产物路径非法：{name!r}")
            target = staging.joinpath(*relative.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(
                (source_root / "analysis" / source_id).joinpath(*relative.parts).read_bytes()
            )
        write_json_atomic(staging / "manifest.json", manifest)
        os.rename(staging, destination)
    except BaseException:
        _remove_tree_force(staging)
        raise


def _annotate_raw_files(plan: Any, source_root: Path, target_root: Path) -> None:
    """把记录 ``refs.raw`` 的文件存在性 / 内容冲突逐项记进计划。

    - 源文件缺失：警告（记录层本就允许悬空 raw）；
    - 目标已有同名文件且内容不同：阻塞（不能拿源文件覆盖目标里另一份原始数据）；
    - 目标已有同名同内容：警告并复用。
    """
    for relative in plan.raw_files:
        try:
            source_file = resolve_inside(source_root, relative)
        except (StorageError, PathEscape):
            plan.conflicts.append(
                CopyConflict("raw", relative, f"原始文件路径越界：{relative}", SEVERITY_BLOCKING)
            )
            continue
        if not source_file.is_file():
            plan.conflicts.append(
                CopyConflict(
                    "raw",
                    relative,
                    f"源项目里缺少记录引用的原始文件 {relative}，复制后该引用会悬空",
                )
            )
            continue
        try:
            target_file = resolve_inside(target_root, relative)
        except (StorageError, PathEscape):
            plan.conflicts.append(
                CopyConflict("raw", relative, f"目标项目路径越界：{relative}", SEVERITY_BLOCKING)
            )
            continue
        if not target_file.is_file():
            continue
        if sha256_bytes(target_file.read_bytes()) != sha256_bytes(source_file.read_bytes()):
            plan.conflicts.append(
                CopyConflict(
                    "raw",
                    relative,
                    f"目标项目已存在同名但内容不同的原始文件 {relative}，不覆盖",
                    SEVERITY_BLOCKING,
                )
            )
        else:
            plan.conflicts.append(
                CopyConflict("raw", relative, f"目标项目已有相同原始文件 {relative}，复用")
            )


def _annotate_photo_files(plan: Any, source_root: Path, target_root: Path) -> None:
    """把记录 ``photos``（``[{path, sha256}]``）的文件存在性 / 内容冲突逐项记进计划。

    口径与 :func:`_annotate_raw_files` 一致，只是冲突 ``kind`` 记 ``photo``：

    - 源文件缺失：警告（记录层本就允许悬空照片）；
    - 目标已有同路径同内容：警告并复用；
    - 目标已有同路径不同内容：阻塞（不覆盖目标里另一份照片）。
    """
    for photo in plan.photo_files:
        relative = str(photo.get("path") or "")
        try:
            source_file = resolve_inside(source_root, relative)
        except (StorageError, PathEscape):
            plan.conflicts.append(
                CopyConflict("photo", relative, f"照片路径越界：{relative}", SEVERITY_BLOCKING)
            )
            continue
        if not source_file.is_file():
            plan.conflicts.append(
                CopyConflict(
                    "photo",
                    relative,
                    f"源项目里缺少记录引用的照片 {relative}，复制后该引用会悬空",
                )
            )
            continue
        try:
            target_file = resolve_inside(target_root, relative)
        except (StorageError, PathEscape):
            plan.conflicts.append(
                CopyConflict("photo", relative, f"目标项目路径越界：{relative}", SEVERITY_BLOCKING)
            )
            continue
        if not target_file.is_file():
            continue
        if sha256_bytes(target_file.read_bytes()) != sha256_bytes(source_file.read_bytes()):
            plan.conflicts.append(
                CopyConflict(
                    "photo",
                    relative,
                    f"目标项目已存在同名但内容不同的照片 {relative}，不覆盖",
                    SEVERITY_BLOCKING,
                )
            )
        else:
            plan.conflicts.append(
                CopyConflict("photo", relative, f"目标项目已有相同照片 {relative}，复用")
            )


def _experiment_copy_plan(
    payload: dict,
) -> tuple[Path, Path, CopySource, Any]:
    """解析复制入参并生成计划；返回 ``(source_root, target_root, source, plan)``。"""
    target_raw = payload.get("path")
    source_raw = payload.get("source_path")
    if payload.get("sample") and not source_raw:
        info = ensure_sample_project()
        if not info.get("available"):
            raise ApiError("E_NOT_FOUND", "示例项目不可用", hint="帮助 → 重置示例项目")
        source_raw = info["path"]
    source_exp = str(
        payload.get("source_exp") or payload.get("source") or payload.get("source_exp_id") or ""
    ).strip()
    new_exp = str(payload.get("exp") or payload.get("exp_id") or "").strip()
    if not target_raw or not source_raw or not source_exp or not new_exp:
        raise ApiError(
            "E_USAGE",
            "复制实验需要 path（目标项目）、source_path / sample、source_exp 与 exp（新编号）",
        )
    target_root = _root(str(target_raw))
    source_root = Path(str(source_raw)).expanduser().resolve()
    if not (source_root / PROJECT_FILE).is_file():
        raise ApiError("E_PROJECT_NOT_FOUND", f"源项目不存在：{source_root}")
    source = _read_experiment_closure(source_root, source_exp)

    taken = _target_project_ids(target_root)
    # b-1092：目标库存量经 reagent.library / compound.library 服务读取（复制计划输入）。
    existing_reagents = get_service(REAGENT_LIBRARY).stored_dicts(target_root)
    existing_compounds = get_service(COMPOUND_LIBRARY).stored_dicts(target_root)
    plan = plan_copy(
        source,
        new_exp_id=new_exp,
        title=payload.get("title"),
        taken_experiments=taken["experiments"],
        taken_plates=taken["plates"],
        taken_records=taken["records"],
        taken_analyses=taken["analyses"],
        available_reagents=set(existing_reagents),
        available_entities=set(existing_compounds),
        existing_reagents=existing_reagents,
        existing_compounds=existing_compounds,
    )
    _annotate_raw_files(plan, source_root, target_root)
    _annotate_photo_files(plan, source_root, target_root)
    return source_root, target_root, source, plan


def experiment_copy(payload: dict) -> tuple[Any, list]:
    """从另一项目的一条实验整条复制到目标项目（b-978）。

    ``dry_run=true`` 只返回计划与逐项冲突（供弹窗预览）；否则在同一请求里
    取目标项目写锁、重算一次计划再落盘，避免预览与写入之间的竞态。
    """
    source_root, target_root, source, plan = _experiment_copy_plan(payload)
    dry_run = bool(payload.get("dry_run"))

    if dry_run or plan.blocking:
        data = plan.summary()
        data.update(
            {
                "source_path": str(source_root),
                "source_exp": source.exp_id,
                "dry_run": dry_run,
                "written": False,
            }
        )
        if plan.blocking and not dry_run:
            raise ApiError(
                "E_COPY_CONFLICT",
                "; ".join(item.message for item in plan.blocking),
                details={"plan": data},
            )
        return data, []

    new_exp = plan.new_exp_id
    created_plates: list[str] = []
    created_records: list[str] = []
    created_analyses: list[str] = []
    created_raw: list[Path] = []
    created_photos: list[Path] = []
    created_library: list[Path] = []
    created_reagent_ids: list[str] = []
    experiment_path: Optional[Path] = None
    experiment_created = False
    try:
        with _write_session(str(target_root)) as (root, store):
            # 锁内重算一次目标 ID 集合：预览与写入之间目标项目可能新增对象。
            taken = _target_project_ids(root)
            existing_reagents = get_service(REAGENT_LIBRARY).stored_dicts(root)
            existing_compounds = get_service(COMPOUND_LIBRARY).stored_dicts(root)
            fresh = plan_copy(
                source,
                new_exp_id=new_exp,
                title=payload.get("title"),
                taken_experiments=taken["experiments"],
                taken_plates=taken["plates"],
                taken_records=taken["records"],
                taken_analyses=taken["analyses"],
                available_reagents=set(existing_reagents),
                available_entities=set(existing_compounds),
                existing_reagents=existing_reagents,
                existing_compounds=existing_compounds,
            )
            _annotate_raw_files(fresh, source_root, root)
            _annotate_photo_files(fresh, source_root, root)
            if fresh.blocking:
                raise ApiError(
                    "E_COPY_CONFLICT",
                    "; ".join(item.message for item in fresh.blocking),
                    details={"plan": fresh.summary()},
                )
            plan = fresh
            project = store.load()
            for plate_dict in plan.plates:
                store.save_plate(Plate.from_dict(plate_dict))
                created_plates.append(plate_dict["id"])
            experiment_path = resolve_inside(root, f"experiments/{new_exp}.toxj")
            if experiment_path.exists():
                raise ApiError("E_EXP_EXISTS", f"实验文件已存在：{new_exp}.toxj")
            experiment = Experiment.from_dict(plan.experiment)
            issues = validate_experiment(experiment, filename=experiment_path.name)
            if issues:
                raise ApiError(
                    "E_SCHEMA_INVALID",
                    "; ".join(issue.message for issue in issues),
                    details={"issues": [issue.to_dict() for issue in issues]},
                )
            write_json_atomic(experiment_path, experiment.to_dict())
            experiment_created = True
            project.study.experiments.append(
                ExperimentIndex(
                    exp_id=new_exp,
                    type=experiment.purpose or experiment.type,
                    file=f"experiments/{new_exp}.toxj",
                    title=experiment.title,
                )
            )
            for item in plan.compounds:
                compound_id = str(item.get("id") or "").strip()
                if not compound_id:
                    raise ApiError("E_COPY_CONFLICT", "复制计划里的化合物缺少 id")
                destination = resolve_inside(root, f"library/compounds/{compound_id}.json")
                if destination.exists():
                    raise ApiError(
                        "E_COPY_CONFLICT", f"目标项目里已有同 ID 的化合物文件：{compound_id}"
                    )
                write_json_atomic(destination, dict(item))
                created_library.append(destination)
            reagent_refs = list(project.study.reagents or [])
            for item in plan.reagents:
                reagent_id = str(item.get("id") or "").strip()
                if not reagent_id:
                    raise ApiError("E_COPY_CONFLICT", "复制计划里的试剂缺少 id")
                destination = resolve_inside(root, f"library/reagents/{reagent_id}.json")
                if destination.exists():
                    raise ApiError(
                        "E_COPY_CONFLICT", f"目标项目里已有同 ID 的试剂文件：{reagent_id}"
                    )
                write_json_atomic(destination, dict(item))
                created_library.append(destination)
                created_reagent_ids.append(reagent_id)
                if reagent_id not in reagent_refs:
                    reagent_refs.append(reagent_id)
            project.study.reagents = reagent_refs or None
            store.save(project)
            for record in plan.records:
                from adapters.storage.dir_manifest.experiment_records import (
                    write_experiment_record,
                )

                record_id = write_experiment_record(
                    root,
                    record["meta"],
                    record["tables"][0]["rows"] if len(record["tables"]) == 1 else None,
                    record_id=record["record_id"],
                    variables=record.get("variables"),
                    formulas=record.get("formulas"),
                    tables=record["tables"] if len(record["tables"]) > 1 else None,
                    exclusions=record.get("exclusions"),
                )
                created_records.append(record_id)
            for analysis in plan.analyses:
                manifest = analysis["manifest"]
                _copy_analysis_directory(
                    source_root,
                    root,
                    str(analysis["source_analysis_id"]),
                    manifest,
                )
                created_analyses.append(str(manifest["analysis_id"]))
            for relative in plan.raw_files:
                source_file = resolve_inside(source_root, relative)
                target_file = resolve_inside(root, relative)
                if target_file.is_file():
                    continue
                target_file.parent.mkdir(parents=True, exist_ok=True)
                write_atomic(target_file, source_file.read_bytes())
                created_raw.append(target_file)
            # 记录照片：复制字节（同路径同内容复用）并在目标项目登记 AssetRef。
            photos_added = False
            for photo in plan.photo_files:
                relative = str(photo.get("path") or "")
                source_file = resolve_inside(source_root, relative)
                if not source_file.is_file():
                    continue  # 已由 _annotate_photo_files 记为警告
                data = source_file.read_bytes()
                target_file = resolve_inside(root, relative)
                if not target_file.is_file():
                    target_file.parent.mkdir(parents=True, exist_ok=True)
                    write_atomic(target_file, data)
                    created_photos.append(target_file)
                assets = list(project.study.assets or [])
                if not any(getattr(item, "path", None) == relative for item in assets):
                    assets.append(
                        AssetRef(
                            path=relative,
                            sha256=sha256_bytes(data),
                            kind="record_photo",
                            added_at=utc_iso(),
                        )
                    )
                    project.study.assets = assets
                    photos_added = True
            if photos_added:
                store.save(project)
    except BaseException:
        # 任一对象失败 → 清掉本次已写出的东西，不把半条实验留在项目里。
        for plate_id in created_plates:
            try:
                (target_root / "plates" / f"{plate_id}.json").unlink(missing_ok=True)
            except OSError:
                pass
        for record_id in created_records:
            _remove_tree_force(target_root / "records" / record_id)
        for analysis_id in created_analyses:
            _remove_tree_force(target_root / "analysis" / analysis_id)
        for raw_path in created_raw:
            try:
                raw_path.unlink(missing_ok=True)
            except OSError:
                pass
        for photo_path in created_photos:
            try:
                photo_path.unlink(missing_ok=True)
            except OSError:
                pass
        for library_path in created_library:
            try:
                library_path.unlink(missing_ok=True)
            except OSError:
                pass
        if experiment_created and experiment_path is not None:
            try:
                experiment_path.unlink(missing_ok=True)
            except OSError:
                pass
        # 索引可能已经写进去：重读项目、移除本次实验后保存。
        try:
            store = get_project_store(target_root)
            project = store.load()
            before = len(project.study.experiments)
            project.study.experiments = [
                entry for entry in project.study.experiments if entry.exp_id != new_exp
            ]
            prior_reagents = list(project.study.reagents or [])
            done_reagents = set(created_reagent_ids)
            project.study.reagents = [
                item for item in prior_reagents if str(item) not in done_reagents
            ] or None
            changed = (
                len(project.study.experiments) != before
                or len(project.study.reagents or []) != len(prior_reagents)
            )
            if changed:
                store.save(project)
        except Exception:
            pass
        raise

    data = plan.summary()
    data.update(
        {
            "source_path": str(source_root),
            "source_exp": source.exp_id,
            "dry_run": False,
            "written": True,
            "written_counts": {
                "plates": len(created_plates),
                "records": len(created_records),
                "analyses": len(created_analyses),
                "reagents": len(plan.reagents),
                "compounds": len(plan.compounds),
            },
        }
    )
    return data, []


def sample_experiments() -> tuple[Any, list]:
    """``GET /api/sample/experiments``：弹窗「从示例开始」的数据源。"""
    info = ensure_sample_project()
    if not info.get("available"):
        return {"available": False, "path": info.get("path"), "experiments": []}, []
    root = Path(info["path"])
    manifest_path = root / "sample_manifest.json"
    experiments: list[dict] = []
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            manifest = {}
        for item in manifest.get("experiments") or []:
            experiments.append(
                {
                    "exp_id": item.get("exp_id"),
                    "purpose": item.get("purpose"),
                    "title": item.get("title"),
                    "plates": list(item.get("plates") or []),
                    "records": list(item.get("records") or []),
                    "analyses": list(item.get("analyses") or []),
                    "counts": {
                        "plates": len(item.get("plates") or []),
                        "records": len(item.get("records") or []),
                        "analyses": len(item.get("analyses") or []),
                    },
                }
            )
    return {"available": True, "path": str(root), "experiments": experiments}, []


# --------------------------------------------------------------------------- #
# 项目包导出 / 导入（b-981）
# --------------------------------------------------------------------------- #
#: 导入包上传（raw application/zip）；解包到隔离临时目录，按 token 复用一份会话。
_IMPORT_SCAN_PATH = "/api/project/import/scan"
_IMPORT_SESSIONS: dict[str, dict[str, Any]] = {}
_IMPORT_SESSION_LIMIT = 6


def _prune_import_sessions() -> None:
    while len(_IMPORT_SESSIONS) > _IMPORT_SESSION_LIMIT:
        token = next(iter(_IMPORT_SESSIONS))
        _drop_import_session(token)


def _drop_import_session(token: str) -> None:
    session = _IMPORT_SESSIONS.pop(token, None)
    if not session:
        return
    shutil.rmtree(session.get("work") or "", ignore_errors=True)
    try:
        Path(session.get("zip") or "").unlink(missing_ok=True)
    except OSError:
        pass


def project_export_preview(payload: dict) -> tuple[Any, list]:
    """``POST /api/project/export/preview``：列出可勾选的成员（含依赖）。"""
    root = _root(payload.get("path"))
    doc, _files, warnings = project_package.collect_package(root)
    data = summarize_package(doc)
    data["path"] = str(root)
    return data, warnings


def project_export_save(payload: dict) -> tuple[Any, list]:
    """``POST /api/project/export-save``：打包后弹「另存为」写 zip。

    目标路径只来自宿主对话框（与反馈导出同一套令牌口径），调用方不能指定写到哪。
    """
    root = _root(payload.get("path"))
    selection = payload.get("selection")
    if selection is not None and not isinstance(selection, list):
        raise ApiError("E_USAGE", "selection 必须是成员键数组")
    if isinstance(selection, list) and not selection:
        raise ApiError("E_USAGE", "没有勾选任何内容")
    include_assets = payload.get("include_assets", True)
    fd, tmp = tempfile.mkstemp(prefix="toxlib-package-", suffix=".zip")
    os.close(fd)
    try:
        summary = project_package.build_package(
            root,
            tmp,
            keys=selection,
            include_assets=bool(include_assets),
        )
        if os.environ.get("TOXLIB_NO_DIALOG"):
            raise ApiError("E_DIALOG_UNAVAILABLE", "另存为对话框已被禁用（TOXLIB_NO_DIALOG）")
        dialog, _reveal = get_host()
        try:
            selected = dialog.save_file(
                suggested_name=f"{root.name}-export.zip",
                filetypes=[("ZIP 压缩包", "*.zip")],
                title="导出项目包",
            )
        except DialogUnavailable as exc:
            raise ApiError("E_DIALOG_UNAVAILABLE", str(exc)) from None
        except Exception as exc:
            raise ApiError("E_DIALOG_UNAVAILABLE", f"另存为对话框不可用：{exc}") from None
        if not selected:
            return {"path": None, "cancelled": True, "summary": summary}, []
        target = Path(selected).expanduser()
        if not target.is_absolute():
            raise ApiError("E_USAGE", "另存为返回的路径必须是绝对路径")
        write_atomic(target, Path(tmp).read_bytes())
        return {"path": str(target), "cancelled": False, "summary": summary}, []
    finally:
        try:
            Path(tmp).unlink(missing_ok=True)
        except OSError:
            pass


def _project_import_scan_data(data: bytes, target: Path) -> tuple[Any, list]:
    """raw zip 字节 → 解包 / 计划 / 导入会话（raw 上传与素材库相对路径共用）。"""
    if not data:
        raise ApiError("E_SCHEMA_INVALID", "上传内容为空")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ApiError(
            "E_USAGE", f"上传包超过上限（{len(data)} > {MAX_UPLOAD_BYTES} 字节）"
        )
    fd, zip_path = tempfile.mkstemp(prefix="toxlib-import-", suffix=".zip")
    os.close(fd)
    work = Path(tempfile.mkdtemp(prefix="toxlib-import-work-"))
    try:
        Path(zip_path).write_bytes(data)
        manifest = project_package.scan_package(zip_path, work)
        preview = project_package.plan_import(manifest, work / "unpacked", target)
        token = uuid.uuid4().hex
        _prune_import_sessions()
        _IMPORT_SESSIONS[token] = {
            "work": work,
            "zip": zip_path,
            "manifest": manifest,
            "target": str(target),
        }
        data_out = summarize_package(manifest)
        data_out.update(
            {
                "token": token,
                "target": str(target),
                "conflicts": preview["conflicts"],
                "blocking": preview["blocking"],
                "required_by": preview["required_by"],
                "closure": preview["closure"],
            }
        )
        return data_out, []
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        try:
            Path(zip_path).unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _project_import_scan(data: bytes, query: dict[str, list[str]]) -> tuple[Any, list]:
    """``POST /api/project/import/scan``（raw zip）：解包到隔离临时目录并返回清单。

    只解包到临时目录、只读目标项目；真正写入在 ``/api/project/import/commit``。
    """
    if not data:
        raise ApiError("E_SCHEMA_INVALID", "上传内容为空")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ApiError(
            "E_USAGE", f"上传包超过上限（{len(data)} > {MAX_UPLOAD_BYTES} 字节）"
        )
    target = _root(_param(query, "path"))
    return _project_import_scan_data(data, target)


def project_import_scan_library(payload: dict) -> tuple[Any, list]:
    """``POST /api/project/import/scan-library``：按目标项目内相对路径扫描素材库 zip。

    b-1549：只接受项目内相对路径，经 ``resolve_inside`` 防越界，拒绝符号链接 /
    目录 / 空文件 / 超过上传上限；扫描 / 计划 / 会话逻辑与 raw 上传完全同源。
    """
    if not isinstance(payload, dict):
        raise ApiError("E_USAGE", "请求体必须是对象")
    target = _root(payload.get("path"))
    value = payload.get("file")
    if not isinstance(value, str) or not value.strip():
        raise ApiError("E_USAGE", "缺少 file（目标项目素材库内的 zip 相对路径）")
    rel = value.strip()
    if (
        rel.startswith("/")
        or "\\" in rel
        or (len(rel) >= 2 and rel[1] == ":" and rel[0].isalpha())
    ):
        raise ApiError(
            "E_SCHEMA_INVALID",
            f"file 越出项目根：{rel}",
            hint="只接受项目内相对路径",
        )
    try:
        source = resolve_inside(target, rel)
    except PathEscape:
        raise ApiError(
            "E_SCHEMA_INVALID",
            f"file 越出项目根：{rel}",
            hint="只接受项目内相对路径",
        ) from None
    probe = target
    for part in rel.split("/"):
        probe = probe / part
        if probe.is_symlink():
            raise ApiError("E_USAGE", f"不接受符号链接：{rel}")
    if not source.is_file():
        raise ApiError("E_IO", f"文件不存在或不是普通文件：{rel}")
    size = source.stat().st_size
    if size == 0:
        raise ApiError("E_USAGE", f"不接受空文件：{rel}")
    if size > MAX_UPLOAD_BYTES:
        raise ApiError(
            "E_USAGE", f"文件超过大小上限：{size} 字节 > {MAX_UPLOAD_BYTES} 字节"
        )
    return _project_import_scan_data(source.read_bytes(), target)


def _import_session(token: Any) -> dict[str, Any]:
    key = str(token or "").strip()
    session = _IMPORT_SESSIONS.get(key)
    if session is None:
        raise ApiError(
            "E_USAGE",
            "导入会话已失效，请重新选择 zip 包",
            action="重新选择包",
        )
    return session


def project_import_commit(payload: dict) -> tuple[Any, list]:
    """``POST /api/project/import/commit``：按勾选落盘；``dry_run`` 只预览。

    同名实验冲突：``on_conflict=ask`` 返回 plan 的 blocking 列表；``skip`` 跳过；
    ``rename`` 自动加 ``-2``。板 / 记录 / 分析一律重新分配 ID（warning）。
    """
    session = _import_session(payload.get("token"))
    target = _root(payload.get("path") or session.get("target"))
    manifest = session["manifest"]
    unpacked = Path(session["work"]) / "unpacked"
    selection = payload.get("selection")
    exp_id_map = payload.get("exp_id_map") or {}
    skip = payload.get("skip") or []
    on_conflict = str(payload.get("on_conflict") or "ask")
    asset_actions = payload.get("asset_actions") or {}
    dry_run = bool(payload.get("dry_run"))
    if selection is not None and not isinstance(selection, list):
        raise ApiError("E_USAGE", "selection 必须是成员键数组")
    if not isinstance(exp_id_map, dict) or not isinstance(skip, list):
        raise ApiError("E_USAGE", "exp_id_map 必须是对象、skip 必须是数组")
    if not isinstance(asset_actions, dict):
        raise ApiError("E_USAGE", "asset_actions 必须是对象（附件相对路径 → skip/rename）")

    if dry_run:
        preview = project_package.plan_import(
            manifest,
            unpacked,
            target,
            selection=selection,
            exp_id_map=exp_id_map,
            on_conflict=on_conflict,
            skip=skip,
            asset_actions=asset_actions,
        )
        preview["dry_run"] = True
        preview["target"] = str(target)
        return preview, []

    with _write_session(str(target)) as (root, _store):
        result = project_package.commit_import(
            manifest,
            unpacked,
            root,
            selection=selection,
            exp_id_map=exp_id_map,
            on_conflict=on_conflict,
            skip=skip,
            asset_actions=asset_actions,
        )
    _drop_import_session(str(payload.get("token") or "").strip())
    result["target"] = str(target)
    return result, []


#: ui-state.json 读写串行锁（b-1331）：与 settings.json 同类——Windows 上
#: ``os.replace`` 不能覆盖仍被 GET /api/ui-state 并发打开的 ui-state.json
#: （PermissionError WinError 5），写入会偶发失败（教程已读版本 / 最近使用写回）。
_UI_STATE_IO_LOCK = threading.RLock()
_UI_STATE_IO_RETRIES = 5


def _read_ui_state_json(path: Path) -> dict[str, Any]:
    with _UI_STATE_IO_LOCK:
        for attempt in range(_UI_STATE_IO_RETRIES):
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                return raw if isinstance(raw, dict) else {}
            except PermissionError:
                if attempt == _UI_STATE_IO_RETRIES - 1:
                    return {}
                time.sleep(0.02 * (attempt + 1))
            except (FileNotFoundError, OSError, json.JSONDecodeError):
                return {}
    return {}


def _write_ui_state_json(path: Path, state: dict[str, Any]) -> None:
    with _UI_STATE_IO_LOCK:
        for attempt in range(_UI_STATE_IO_RETRIES):
            try:
                write_json_atomic(path, state)
                return
            except PermissionError:
                if attempt == _UI_STATE_IO_RETRIES - 1:
                    raise
                time.sleep(0.02 * (attempt + 1))


def ui_state() -> tuple[Any, list]:
    raw = _read_ui_state_json(_ui_home() / "ui-state.json")
    state = dict(UI_STATE_DEFAULTS)
    if isinstance(raw, dict):
        for key in UI_STATE_DEFAULTS:
            if key in raw:
                state[key] = raw[key]
    # b-1573：ui-state.json 里的非法 / 越界字号倍率回落 1（不只信写入侧校验）。
    state["font_scale"] = normalize_font_scale(state.get("font_scale"))
    return state, []


def ui_state_write(payload: dict) -> tuple[Any, list]:
    with _UI_STATE_IO_LOCK:
        state, _warnings = ui_state()
        for key in UI_STATE_DEFAULTS:
            if key in payload:
                if key == "font_scale":
                    state[key] = normalize_font_scale(payload[key])
                else:
                    state[key] = payload[key]
        home = _ui_home()
        home.mkdir(parents=True, exist_ok=True)
        _write_ui_state_json(home / "ui-state.json", state)
    return state, []


def _plate_summary(plate: Plate, linked: bool = False) -> dict:
    return {
        "id": plate.id,
        "name": plate.name,
        "assay": plate.assay,
        "format": plate.format,
        "groups": len(plate.groups),
        "wells": len(plate.wells),
        "file": f"plates/{plate.id}.json",
        "linked": linked,
    }


def _persist_legacy(store: ProjectStore, experiment: Experiment) -> Optional[Plate]:
    """把旧版内联板落成 ``plates/<id>.json`` 并清空内存引用（b-375 high 风险）。

    创建 / 挂接 / 赋组 / 移出前都要先跑，否则 ``plate_ids`` 会指向不存在的文件。
    """
    legacy = getattr(experiment, "legacy_plate", None)
    if legacy is None:
        return None
    store.save_plate(legacy)
    experiment.legacy_plate = None
    return legacy


def plates(path: Optional[str], exp_id: Optional[str] = None) -> tuple[Any, list]:
    with _read_session(path) as (root, store):
        experiment = None
        linked_ids: list[str] = []
        linked: set[str] = set()
        if exp_id:
            experiment, _entry, _file = _find_experiment(root, store.load(), exp_id)
            linked_ids = list(experiment.plate_ids)
            linked = set(linked_ids)
        items = [
            _plate_summary(plate, linked=plate.id in linked)
            for plate in store.list_plates()
        ]
        if experiment is not None:
            legacy = getattr(experiment, "legacy_plate", None)
            if legacy is not None and legacy.id not in {item["id"] for item in items}:
                items.append(_plate_summary(legacy, linked=legacy.id in linked))
        data = {
            "exp_id": exp_id,
            "plate_ids": linked_ids,
            "plates": items,
        }
        return data, []


def entities(
    path: Optional[str], query: Optional[str], include_archived: bool = False
) -> tuple[Any, list]:
    """实体库列表（b-380：搜索 + 13 字段 + 来源，供详情面板）。"""
    if not path:
        current = current_project()
        path = str(current) if current is not None else None
    if not path:
        return [], [_warn("W_NO_PROJECT", "未打开项目；化合物库按项目内 library/compounds 读取")]
    root = _root(path)
    # b-1092：化合物库列表经正式服务 compound.library 读取。
    items = get_service(COMPOUND_LIBRARY).list(
        root, query or "", include_archived=include_archived
    )
    return items, []


def entity_archive(payload: dict) -> tuple[Any, list]:
    """归档 / 取消归档实体（软删除，14 §8）。"""
    compound_id = payload.get("id")
    if not compound_id:
        raise ApiError("E_USAGE", "归档化合物需要 id")
    archived = payload.get("archived", True)
    if isinstance(archived, str):
        archived = archived.lower() not in ("0", "false", "no", "off", "")
    with _write_session(payload.get("path")) as (root, _store):
        repository = _compound_repository(root)
        compound = repository.get(str(compound_id))
        if compound is None:
            raise ApiError("E_NOT_FOUND", f"化合物不存在：{compound_id}")
        compound.archived = bool(archived)
        repository.save(compound)
        design_events.emit(
            design_events.COMPOUNDS_CHANGED,
            {
                "project": str(root),
                "id": compound.id,
                "archived": compound.archived,
                "action": "archive",
            },
        )
        return {
            "id": compound.id,
            "archived": compound.archived,
            "written": True,
        }, []


def entity_open(payload: dict) -> tuple[Any, list]:
    """用系统默认程序打开实体留档的源文件（b-794）。

    路径**只从库内 provenance 取**，前端不传绝对路径；``source_path`` **恒相对共享库根**
    （副本物理所在处），与实体所在层（project / shared）无关。旧实体没有
    ``source_path`` 时报「源文件未留档」。
    """
    compound_id = str(payload.get("id") or "").strip()
    if not compound_id:
        raise ApiError("E_USAGE", "打开原始记录需要 id")
    shared = settings_store.shared_library_path()
    with _read_session(payload.get("path")) as (root, _store):
        repository = get_compound_repository(root, shared_root=shared)
        compound = repository.get(compound_id)
        if compound is None:
            raise ApiError("E_NOT_FOUND", f"化合物不存在：{compound_id}")
        provenance = compound.provenance or {}
        rel = str(provenance.get("source_path") or "").strip()
        if not rel:
            raise ApiError(
                "E_NOT_FOUND",
                "源文件未留档：这条实体的导入记录里没有库内副本",
                hint="重新导入同一份 PubChem 导出文件可补上副本",
            )
        # b-795：副本始终由 ``_archive_entity_source`` 复制到共享库，所以解析根恒为
        # 共享库根，不能按实体所在层选根——否则项目层实体（JSON 里存的是共享库
        # 相对路径）会拿项目根解析，报告 E_NOT_FOUND。
        if shared is None:
            raise ApiError("E_NOT_FOUND", "共享库未配置，找不到库内副本")
        base = shared
        layer = repository.layer_of(compound_id) or "project"
        try:
            full = resolve_inside(base, rel)
        except PathEscape as exc:
            raise ApiError("E_SCHEMA_INVALID", f"源文件路径越界：{exc}") from None
        if not full.is_file():
            raise ApiError("E_NOT_FOUND", f"库内副本不存在：{rel}")
    _dialog, reveal_port = get_host()
    try:
        opened = reveal_port.open_path(str(full))
    except Exception:
        opened = False
    if not opened:
        raise ApiError("E_IO", f"无法用默认程序打开：{full}")
    return {"path": str(full), "layer": layer}, []


def _entity_display_name(
    repository: CompoundRepository, entity_id: Optional[str]
) -> Optional[str]:
    if not entity_id:
        return None
    entity = repository.get(entity_id)
    if entity is None:
        return None
    name = entity.name or {}
    return name.get("zh") or name.get("en")


def reagents(path: Optional[str], query: Optional[str]) -> tuple[Any, list]:
    """项目试剂库列表（b-408）：项目层 + ``study.reagents`` 里的旧名称记录。"""
    if not path:
        current = current_project()
        path = str(current) if current is not None else None
    if not path:
        return [], [_warn("W_NO_PROJECT", "未打开项目；试剂库按项目内 library/reagents 读取")]
    root = _root(path)
    # b-1092：试剂库列表经正式服务 reagent.library 读取（兼容项目层 + study.reagents
    # 旧名称记录、修订记录与来源 id 形状）。
    items = get_service(REAGENT_LIBRARY).list(root, query or "", project_only=True)
    return items, []


def _reagent_date(value: Any, label: str) -> Optional[str]:
    if value is None or str(value).strip() == "":
        return None
    text = str(value).strip()
    try:
        return datetime.strptime(text, "%Y-%m-%d").date().isoformat()
    except ValueError:
        raise ApiError("E_USAGE", f"{label}需要 YYYY-MM-DD：{text}") from None


def _solvent_field(payload: dict) -> dict[str, Any]:
    """溶剂 / 助溶剂字段（b-885）：名称必填，浓度与单位可选。

    不填浓度时**绝不**补 ``concentration`` / ``unit`` 键——老试剂对象照读照写、
    不长新键（b-886 已验证的兼容口径）。填了浓度就必须同时给单位；浓度必须
    大于 0、单位必须落在 ``target_unit`` 同一套枚举内，非法值明确报错。
    """
    raw = payload.get("solvent")
    if isinstance(raw, dict):  # 调用方直接传对象时，扁平字段优先
        name = str(raw.get("name") or "").strip()
        payload = {
            **payload,
            "solvent_conc": payload.get("solvent_conc", raw.get("concentration")),
            "solvent_unit": payload.get("solvent_unit", raw.get("unit")),
        }
    else:
        name = str(raw or "").strip()
    if not name:
        raise ApiError("E_USAGE", "缺少溶剂名称")
    text_conc = "" if payload.get("solvent_conc") is None else str(payload.get("solvent_conc")).strip()
    text_unit = "" if payload.get("solvent_unit") is None else str(payload.get("solvent_unit")).strip()
    if not text_conc:
        if text_unit:
            raise ApiError(
                "E_USAGE",
                "填了助溶剂浓度单位但没有浓度",
                hint="要填单位就同时填浓度；两者都留空表示不记录助溶剂浓度",
            )
        return {"name": name}
    try:
        concentration = float(text_conc)
    except (TypeError, ValueError):
        raise ApiError("E_CALC_INVALID", f"助溶剂浓度不是数字：{text_conc}") from None
    if not (concentration > 0) or not math.isfinite(concentration):
        raise ApiError("E_CALC_INVALID", f"助溶剂浓度必须大于 0：{text_conc}")
    if not text_unit:
        raise ApiError(
            "E_USAGE",
            "助溶剂浓度需要单位",
            hint="可用单位同试剂浓度：mg/ml、mM、w/v% 等",
        )
    try:
        unit = normalize_reagent_unit(text_unit)
    except ValueError as exc:
        raise ApiError("E_CALC_INVALID", str(exc)) from None
    return {"name": name, "concentration": concentration, "unit": unit}


#: 试剂新增 / 编辑共用的字段校验（b-693）：口径只有这一份，不许 UI 与 CLI 各写一套。
def _reagent_form(payload: dict) -> dict[str, Any]:
    kind = str(payload.get("kind") or "").strip()
    if kind not in REAGENT_TYPES:
        raise ApiError(
            "E_USAGE",
            f"未知试剂种类：{kind or '（空）'}",
            hint="可用：母液 / 工作液 / 试剂盒 / 缓冲液",
        )
    conc = _required_float(payload, "conc", "浓度")
    volume_ml = _required_float(payload, "volume_ml", "体积")
    if conc <= 0:
        raise ApiError("E_CALC_INVALID", f"浓度必须大于 0：{conc:g}")
    if volume_ml <= 0:
        raise ApiError("E_CALC_INVALID", f"体积必须大于 0：{volume_ml:g}")
    try:
        unit = normalize_reagent_unit(str(payload.get("unit") or ""))
    except ValueError as exc:
        raise ApiError("E_CALC_INVALID", str(exc)) from None
    solvent = _solvent_field(payload)
    batch = str(payload.get("batch") or "")
    prepared_on = _reagent_date(payload.get("prepared_on"), "配制日期") or datetime.now().date().isoformat()
    expires_on = _reagent_date(payload.get("expires_on"), "有效期")
    entity_id = str(payload.get("entity_id") or "").strip() or None
    return {
        "reagent_type": kind,
        "target_conc": conc,
        "target_unit": unit,
        "solvent": solvent,
        "volume_ml": volume_ml,
        "batch": batch,
        "prepared_on": prepared_on,
        "expires_on": expires_on,
        "entity_id": entity_id,
    }


def _reagent_entity(root: Path, entity_id: Optional[str]) -> None:
    """关联化合物必须存在（新增 / 编辑共用）。"""
    if entity_id is not None and _compound_repository(root).get(entity_id) is None:
        raise ApiError("E_NOT_FOUND", f"关联化合物不存在：{entity_id}")


def reagent_add(payload: dict) -> tuple[Any, list]:
    """新增试剂（b-408）：只写项目内 ``library/reagents``，并把 id 登记进 study.reagents。"""
    reagent_id = str(payload.get("id") or "").strip()
    if not reagent_id:
        raise ApiError("E_USAGE", "缺少试剂编号")
    fields = _reagent_form(payload)

    with _write_session(payload.get("path")) as (root, store):
        repository = _reagent_repository(root)
        if repository.layer_of(reagent_id) is not None:
            raise ApiError("E_DUPLICATE", f"试剂已存在：{reagent_id}")
        _reagent_entity(root, fields["entity_id"])
        # b-867：从溶液配制产物导入时记录来源，条目可追溯回 baselines/<record_id>。
        source_record_id = str(payload.get("source_record_id") or "").strip()
        extras: dict[str, Any] = {}
        if source_record_id:
            record = _read_solution_record(root, source_record_id)
            if record is None:
                raise ApiError(
                    "E_NOT_FOUND", f"溶液配制产物不存在：{source_record_id}"
                )
            # b-872：写边界补 mode 校验——只有配制结果（mode=prepare）可导入；
            # 稀释 / 换算产物即使手工放进 baselines/ 也不收。
            if (record.get("payload") or {}).get("mode") != "prepare":
                raise ApiError(
                    "E_NOT_FOUND",
                    f"溶液配制产物不是配制结果，不能导入：{source_record_id}",
                    hint="只有配制面板保存的产物（mode=prepare）可导入",
                )
            extras["source_record_id"] = source_record_id
        reagent = Reagent(id=reagent_id, **fields, extras=extras)
        repository.save(reagent)
        project = store.load()
        refs = list(project.study.reagents or [])
        if reagent_id not in refs:
            refs.append(reagent_id)
            project.study.reagents = refs
            store.save(project)
        data = {
            "id": reagent_id,
            "path": f"library/reagents/{reagent_id}.json",
            "written": True,
            "source": "project",
            "reagent": {**reagent.to_dict(), "source": "project"},
        }
        design_events.emit(
            design_events.REAGENTS_CHANGED,
            {"project": str(root), "id": reagent_id, "action": "add"},
        )
        return data, []


_REAGENT_LAYER_LABELS = {"project": "项目", "shared": "共享", "builtin": "内置"}
#: 编辑时纳入「改了哪些字段」比对的字段（solvent 比整个对象）。
_REAGENT_EDIT_FIELDS = (
    "reagent_type",
    "target_conc",
    "target_unit",
    "solvent",
    "volume_ml",
    "batch",
    "prepared_on",
    "expires_on",
    "entity_id",
)


def _reagent_same(field: str, old: Any, new: Any) -> bool:
    if field in ("target_conc", "volume_ml"):
        try:
            return abs(float(old) - float(new)) < 1e-12
        except (TypeError, ValueError):
            return old == new
    return old == new


def reagent_update(payload: dict) -> tuple[Any, list]:
    """编辑历史试剂（b-693）：覆盖写项目层，旧的字段值 / 理由写进 ``revisions[]``。

    共享 / 内置层只读（给 ``E_READ_ONLY``）；**不允许改名**——``study.reagents``、
    ``Run.reagents_used`` 与实验记录 ``refs.reagents`` 都存 id，改名会留下悬空引用。
    """
    reagent_id = str(payload.get("id") or "").strip()
    if not reagent_id:
        raise ApiError("E_USAGE", "缺少试剂编号")
    new_id = str(payload.get("new_id") or "").strip()
    if new_id and new_id != reagent_id:
        raise ApiError(
            "E_USAGE",
            f"不允许修改试剂编号：{reagent_id} → {new_id}",
            hint="旧编号被 study.reagents / 运行记录 / 实验记录引用；要换编号请新建一条",
        )
    reason = str(payload.get("reason") or "").strip()
    if not reason:
        raise ApiError(
            "E_USAGE",
            "修改试剂必须填写理由",
            hint="ALCOA：任何编辑都要注明日期与理由（GIVIMP Table 10.1 Accurate）",
        )
    fields = _reagent_form(payload)

    with _write_session(payload.get("path")) as (root, _store):
        repository = _reagent_repository(root)
        layer = repository.layer_of(reagent_id)
        if layer is None:
            raise ApiError("E_NOT_FOUND", f"试剂不存在：{reagent_id}", hint="先在项目层新增这条试剂")
        if layer in ("shared", "builtin"):
            raise ApiError(
                "E_READ_ONLY",
                f"{_REAGENT_LAYER_LABELS[layer]}层试剂只读，不能修改：{reagent_id}",
                hint="共享 / 内置层由其它来源提供；复制到项目层后再改",
            )
        old = repository.get(reagent_id)
        if old is None:
            raise ApiError("E_NOT_FOUND", f"试剂不存在：{reagent_id}")
        # b-885：调用方完全没提助溶剂浓度时（不是老前端，而是省略字段的 API 调用），
        # 保留已落库的 concentration / unit——避免一次无关编辑把浓度清空。
        if "solvent_conc" not in payload and "solvent_unit" not in payload:
            old_solvent = old.solvent if isinstance(old.solvent, dict) else {}
            for key in ("concentration", "unit"):
                if key in old_solvent:
                    fields["solvent"][key] = old_solvent[key]
        _reagent_entity(root, fields["entity_id"])
        changes: dict[str, dict[str, Any]] = {}
        for name in _REAGENT_EDIT_FIELDS:
            old_value = getattr(old, name)
            new_value = fields[name]
            if name == "solvent" and not isinstance(old_value, dict):
                old_value = {"name": old_value}
            if not _reagent_same(name, old_value, new_value):
                changes[name] = {"old": old_value, "new": new_value}
        if not changes:
            raise ApiError("E_USAGE", "没有需要保存的改动", hint="改一个字段后再保存，或取消")
        revisions = list(old.extras.get("revisions") or [])
        revisions.append(
            {
                "revised_at": _utc_now(),
                "reason": reason,
                "changes": changes,
            }
        )
        updated = Reagent(
            id=reagent_id,
            schema_version=old.schema_version,
            notes=old.notes,
            extras={**old.extras, "revisions": revisions},
            **fields,
        )
        repository.save(updated)
        data = {
            "id": reagent_id,
            "path": f"library/reagents/{reagent_id}.json",
            "written": True,
            "source": "project",
            "changed": sorted(changes),
            "revision_count": len(revisions),
            "revisions": revisions,
            "reagent": {**updated.to_dict(), "source": "project"},
        }
        design_events.emit(
            design_events.REAGENTS_CHANGED,
            {"project": str(root), "id": reagent_id, "action": "update"},
        )
        return data, []


#: qPCR 聚合结果的固定文件名。``qpcr-results`` 已不是 run 产物（b-605），读侧**按文件名**
#: 兜底，兼容仍带该文件的旧 run，不依赖 ``run_outputs`` 注册表。
QPCR_RESULTS_FILENAME = "qpcr-results.json"


def _qpcr_results_blob(outputs: Any) -> Optional[bytes]:
    """在 run 的 ``outputs`` 里按文件名找 qpcr-results（根目录或任意子目录）。"""
    if not isinstance(outputs, dict):
        return None
    blob = outputs.get(QPCR_RESULTS_FILENAME)
    if blob is not None:
        return blob
    for name, data in outputs.items():
        if str(name).replace("\\", "/").rsplit("/", 1)[-1] == QPCR_RESULTS_FILENAME:
            return data
    return None


def _has_qpcr_results_file(manifest: Any) -> bool:
    return any(
        str(output.path).replace("\\", "/").rsplit("/", 1)[-1] == QPCR_RESULTS_FILENAME
        for output in manifest.outputs
    )


def _run_summary(manifest: Any) -> str:
    kinds = [output.kind for output in manifest.outputs]
    if not kinds:
        return manifest.command or "无产物"
    labels = {
        "reagent-plan": "试剂计划",
        "payload": "运行记录",
        "acute-design": "急性设计",
        "qpcr-results": "qPCR 分析",
        "qpcr-prep": "qPCR 配液",
    }
    names = {labels.get(kind, kind) for kind in kinds}
    # 旧 run / ``run record --output qpcr-results.json`` 的 kind 可能是 payload，
    # 摘要按文件名再认一次（b-605）。
    if _has_qpcr_results_file(manifest):
        names.add("qPCR 分析")
    return f"{' / '.join(sorted(names))} · {len(kinds)} 个产物"


def _design_consistency(
    root: Path,
    project: Any,
    manifest: Any,
) -> tuple[Optional[bool], Optional[str], Optional[str]]:
    """run 的输入设计 vs 当前实验文件：``(一致?, 运行时 sha, 当前 sha)``。"""
    entry = next(
        (item for item in project.study.experiments if item.exp_id == manifest.exp_id),
        None,
    )
    if entry is None:
        return None, None, None
    try:
        target = resolve_inside(root, entry.file)
    except (PathEscape, ValueError):
        return None, None, None
    current_sha = _file_sha256(target)
    design_input = next(
        (item for item in manifest.inputs if item.path == entry.file), None
    )
    consistent: Optional[bool] = None
    if design_input is not None and current_sha and design_input.sha256:
        consistent = design_input.sha256 == current_sha
    return consistent, design_input.sha256 if design_input else None, current_sha


def runs(path: Optional[str], exp_id: Optional[str]) -> tuple[Any, list]:
    """运行记录（b-380：列表列 = 时间 / 状态 / 摘要 / 计算器版本 / 与当前设计一致）。"""
    with _read_session(path) as (root, store):
        project = store.load()
        runs_dir = root / "runs"
        items, warnings = [], []
        if runs_dir.is_dir():
            for entry in runs_dir.iterdir():
                if not entry.is_dir() or entry.name.startswith(".staging-"):
                    continue
                try:
                    bundle = store.read_run(entry.name)
                except Exception as exc:  # 损坏的 run 只提示，不阻断列表
                    warnings.append(_warn("W_RUN_UNREADABLE", f"{entry.name}: {exc}"))
                    continue
                if bundle is None:
                    continue
                manifest = bundle.manifest
                if exp_id and manifest.exp_id != exp_id:
                    continue
                consistent, run_sha, current_sha = _design_consistency(
                    root, project, manifest
                )
                items.append(
                    {
                        "run_id": manifest.run_id,
                        "exp_id": manifest.exp_id,
                        "status": manifest.status,
                        "created_at": manifest.created_at,
                        "command": manifest.command,
                        "tool_version": manifest.tool_version,
                        "calc_version": manifest.calc_version,
                        "summary": _run_summary(manifest),
                        "outputs": [output.kind for output in manifest.outputs],
                        "output_entries": [output.to_dict() for output in manifest.outputs],
                        "inputs": [item.to_dict() for item in manifest.inputs],
                        "error": manifest.error,
                        "design_consistent": consistent,
                        "design_sha256": run_sha,
                        "current_design_sha256": current_sha,
                    }
                )
        items.sort(key=lambda item: item.get("created_at") or "", reverse=True)
        return items, warnings


def run_detail(path: Optional[str], run_id: Optional[str]) -> tuple[Any, list]:
    """一次历史运行的详情：manifest + 产物清单 + 试剂计划（若该 run 的产物是计划）。"""
    if not run_id:
        raise ApiError("E_USAGE", "查看运行详情需要 run_id")
    with _read_session(path) as (root, store):
        project = store.load()
        bundle = store.read_run(run_id)
        if bundle is None:
            raise ApiError("E_RUN_NOT_FOUND", f"run 不存在：{run_id}")
        manifest = bundle.manifest
        consistent, run_sha, current_sha = _design_consistency(root, project, manifest)
        plan = None
        artifact = get_run_artifact("reagent-plan")
        blob = bundle.outputs.get(artifact.filename)
        if blob is not None:
            try:
                plan = json.loads(blob.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                plan = None
        acute = None
        acute_artifact = get_run_artifact("acute-design")
        acute_blob = bundle.outputs.get(acute_artifact.filename)
        if acute_blob is not None:
            try:
                acute = json.loads(acute_blob.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                acute = None
        qpcr = None
        qpcr_blob = _qpcr_results_blob(bundle.outputs)
        if qpcr_blob is not None:
            try:
                qpcr = json.loads(qpcr_blob.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                qpcr = None
        qpcr_prep = None
        qpcr_prep_blob = bundle.outputs.get("qpcr-prep.json")
        if qpcr_prep_blob is not None:
            try:
                qpcr_prep = json.loads(qpcr_prep_blob.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                qpcr_prep = None
        data = manifest.to_dict()
        data.update(
            {
                "outputs_available": sorted(bundle.outputs),
                "damaged_outputs": list(
                    (manifest.extras or {}).get("damaged_outputs") or []
                ),
                "design_consistent": consistent,
                "design_sha256": run_sha,
                "current_design_sha256": current_sha,
                "plan": plan,
                "acute": acute,
                "qpcr": qpcr,
                "qpcr_prep": qpcr_prep,
                "summary": _run_summary(manifest),
            }
        )
        details = []
        for output in manifest.outputs:
            found = artifact_for_filename(output.path)
            details.append(
                {
                    "path": output.path,
                    "kind": output.kind,
                    "sha256": output.sha256,
                    "available": output.path in bundle.outputs,
                    "media_type": (
                        found.media_type if found else "application/octet-stream"
                    ),
                }
            )
        data["output_details"] = details
        return data, []


def run_artifact(
    path: Optional[str], run_id: Optional[str], name: Optional[str]
) -> tuple[bytes, str]:
    """读一次 run 的某个产物的原始字节（下载 / 查看用）。"""
    if not run_id or not name:
        raise ApiError("E_USAGE", "读取运行产物需要 run_id 与 name")
    with _read_session(path) as (_root, store):
        bundle = store.read_run(run_id)
        if bundle is None:
            raise ApiError("E_RUN_NOT_FOUND", f"run 不存在：{run_id}")
        blob = bundle.outputs.get(name)
        if blob is None:
            raise ApiError("E_NOT_FOUND", f"该运行没有产物：{name}")
    found = artifact_for_filename(name)
    media = found.media_type if found else "application/octet-stream"
    return blob, media


# --------------------------------------------------------------------------- #
# 外部 CLI 调用（b-594 阶段 3）
# --------------------------------------------------------------------------- #
_EXTERNAL_JOBS: dict[str, dict[str, Any]] = {}
_EXTERNAL_JOBS_LOCK = threading.Lock()
_EXTERNAL_JOB_LIMIT = 32


def _external_job_register(job_id: str, token: CancelToken) -> None:
    with _EXTERNAL_JOBS_LOCK:
        if str((_EXTERNAL_JOBS.get(job_id) or {}).get("state")) == "running":
            raise ApiError("E_USAGE", f"外部调用 job_id 正在运行：{job_id}")
        if len(_EXTERNAL_JOBS) >= _EXTERNAL_JOB_LIMIT:
            finished = [
                key
                for key, record in _EXTERNAL_JOBS.items()
                if record.get("state") != "running"
            ]
            for old in finished[: len(_EXTERNAL_JOBS) - _EXTERNAL_JOB_LIMIT + 1]:
                _EXTERNAL_JOBS.pop(old, None)
        _EXTERNAL_JOBS[job_id] = {
            "job_id": job_id,
            "state": "running",
            "cancel": token,
            "result": None,
            "started_at": _utc_now(),
        }


def _external_job_finish(job_id: str, state: str, result: dict[str, Any]) -> None:
    with _EXTERNAL_JOBS_LOCK:
        record = _EXTERNAL_JOBS.get(job_id)
        if record is not None:
            record["state"] = state
            record["result"] = result
            record["finished_at"] = _utc_now()


def external_run(payload: dict) -> tuple[Any, list]:
    """按**已注册工具**跑一次外部 CLI（b-594）。

    payload = ``{tool, subject?, job_id?}``。HTTP 层不接收任意 argv：具体命令由
    插件 / 内置工具实现 ``build_request(subject, workdir)`` 给出（``core.design.
    external_call`` 的 ``external_tool`` 扩展点）。取消走
    ``POST /api/external/cancel {job_id}``，进度走 ``GET /api/external/job``。

    成功时保留工作目录并把产物绝对路径返回给调用方；失败时清理工作目录。
    外部产物**不自动进 run**（见 ``12_存储与run`` §8.6）。
    """
    tool_key = payload.get("tool")
    if not isinstance(tool_key, str) or not tool_key:
        raise ApiError("E_USAGE", "external run 需要 tool（已注册的外部工具 key）")
    try:
        tool = get_external_tool(tool_key)
    except UnknownExternalTool as exc:
        raise ApiError(
            E_EXTERNAL_TOOL_UNKNOWN,
            str(exc),
            details={"registered": registered_external_tools()},
        ) from None

    job_id = str(payload.get("job_id") or os.urandom(6).hex())
    token = CancelToken()
    _external_job_register(job_id, token)
    workdir = make_workspace()
    keep_workdir = False
    try:
        try:
            request = tool.build_request(payload.get("subject") or {}, str(workdir))
            validate_request(request)
        except ExternalRequestInvalid as exc:
            _external_job_finish(
                job_id, "error", {"status": "error", "message": str(exc)}
            )
            raise ApiError("E_SCHEMA_INVALID", str(exc)) from None

        result = run_external(request, cancel=token)
        data = result.to_dict()
        data["job_id"] = job_id
        data["workdir_kept"] = result.status == EXTERNAL_OK
        keep_workdir = result.status == EXTERNAL_OK
        _external_job_finish(
            job_id, "done" if result.status == EXTERNAL_OK else "failed", data
        )
        if result.status != EXTERNAL_OK:
            raise ApiError(
                error_code_for_status(result.status) or "E_EXTERNAL_EXIT",
                result.message,
                details=data,
            )
        return data, []
    finally:
        if not keep_workdir:
            cleanup_workspace(workdir)
        # 任何没走到 finish 的路径（插件 build_request 抛错等）都不许留 running。
        with _EXTERNAL_JOBS_LOCK:
            record = _EXTERNAL_JOBS.get(job_id)
            if record is not None and record.get("state") == "running":
                record["state"] = "error"
                record["result"] = {
                    "status": "error",
                    "message": "外部调用异常结束（未产出结果）",
                }
                record["finished_at"] = _utc_now()


def external_cancel(payload: dict) -> tuple[Any, list]:
    """请求取消一个正在跑的外部调用（与超时是不同状态）。"""
    job_id = payload.get("job_id")
    if not isinstance(job_id, str) or not job_id:
        raise ApiError("E_USAGE", "取消外部调用需要 job_id")
    with _EXTERNAL_JOBS_LOCK:
        record = _EXTERNAL_JOBS.get(job_id)
        if record is None:
            raise ApiError("E_NOT_FOUND", f"没有这个外部调用任务：{job_id}")
        token = record["cancel"]
        state = record.get("state")
    token.cancel()
    return {"job_id": job_id, "cancel_requested": True, "state": state}, []


def external_job(query: dict[str, list[str]]) -> tuple[Any, list]:
    """查询外部调用的进度：``running`` / ``done`` / ``failed`` / ``error``。"""
    job_id = _param(query, "job_id")
    if not job_id:
        raise ApiError("E_USAGE", "查询外部调用需要 job_id")
    with _EXTERNAL_JOBS_LOCK:
        record = _EXTERNAL_JOBS.get(job_id)
        if record is None:
            raise ApiError("E_NOT_FOUND", f"没有这个外部调用任务：{job_id}")
        data = {
            "job_id": job_id,
            "state": record.get("state"),
            "cancel_requested": record["cancel"].cancelled,
            "started_at": record.get("started_at"),
            "finished_at": record.get("finished_at"),
            "result": record.get("result"),
        }
    return data, []


# --------------------------------------------------------------------------- #
# 分析后端（b-596 阶段 2b）
# --------------------------------------------------------------------------- #
_ANALYSIS_JOBS: dict[str, dict[str, Any]] = {}
_ANALYSIS_JOBS_LOCK = threading.Lock()
_ANALYSIS_JOB_LIMIT = 32


def _analysis_job_register(job_id: str, method: str) -> None:
    with _ANALYSIS_JOBS_LOCK:
        if str((_ANALYSIS_JOBS.get(job_id) or {}).get("state")) == "running":
            raise ApiError("E_USAGE", f"分析任务 job_id 正在运行：{job_id}")
        if len(_ANALYSIS_JOBS) >= _ANALYSIS_JOB_LIMIT:
            finished = [
                key
                for key, record in _ANALYSIS_JOBS.items()
                if record.get("state") != "running"
            ]
            for old in finished[: len(_ANALYSIS_JOBS) - _ANALYSIS_JOB_LIMIT + 1]:
                _ANALYSIS_JOBS.pop(old, None)
        _ANALYSIS_JOBS[job_id] = {
            "job_id": job_id,
            "state": "running",
            "method": method,
            "result": None,
            "started_at": _utc_now(),
        }


def _analysis_job_finish(job_id: str, state: str, result: dict[str, Any]) -> None:
    with _ANALYSIS_JOBS_LOCK:
        record = _ANALYSIS_JOBS.get(job_id)
        if record is not None:
            record["state"] = state
            record["result"] = result
            record["finished_at"] = _utc_now()


def analysis_job(query: dict[str, list[str]]) -> tuple[Any, list]:
    """查询一次分析的进度：``running`` / ``done`` / ``failed`` / ``error``。

    分析是**同步**跑完的（Python 统计毫秒级；R 走外部通道有自己的超时），所以
    POST 返回时通常已是 ``done``。这个端点用于「只知道 job_id、晚一点再来取结果」
    的客户端；**没有取消**——进程内统计没有安全的取消点，R 那一路的取消属于
    external 通道，不在这里做假取消按钮。
    """
    job_id = _param(query, "job_id")
    if not job_id:
        raise ApiError("E_USAGE", "查询分析任务需要 job_id")
    with _ANALYSIS_JOBS_LOCK:
        record = _ANALYSIS_JOBS.get(job_id)
        if record is None:
            raise ApiError("E_NOT_FOUND", f"没有这个分析任务：{job_id}")
        data = {
            "job_id": job_id,
            "state": record.get("state"),
            "started_at": record.get("started_at"),
            "finished_at": record.get("finished_at"),
            "result": record.get("result"),
        }
    return data, []


def analysis_methods_endpoint() -> tuple[Any, list]:
    """可用分析后端清单；依赖没装时如实返回 ``available=false``。"""
    try:
        from adapters.analysis import AnalysisUnavailable, analysis_methods
    except ImportError as exc:
        return (
            {"methods": [], "available": False, "message": str(exc)},
            [_warn("W_ANALYSIS_UNAVAILABLE", f"分析依赖不可用：{exc}")],
        )
    try:
        methods = analysis_methods()
    except AnalysisUnavailable as exc:
        return (
            {"methods": [], "available": False, "message": str(exc)},
            [_warn("W_ANALYSIS_UNAVAILABLE", str(exc))],
        )
    return {"methods": methods, "available": True}, []


def _allocate_analysis_id(root: Path, requested: Optional[str]) -> str:
    from adapters.analysis.storage import new_analysis_id, validate_analysis_id

    analysis_dir = root / "analysis"
    if requested:
        validate_analysis_id(str(requested))
        if (analysis_dir / str(requested)).exists():
            raise ApiError("E_USAGE", f"分析 id 已存在：{requested}")
        return str(requested)
    for _ in range(8):
        candidate = new_analysis_id()
        if not (analysis_dir / candidate).exists():
            return candidate
    raise ApiError("E_CONFLICT", "无法分配唯一的分析 id")


def _analysis_record_ids(payload: dict) -> tuple[list[str], Optional[str]]:
    """校验并归一 analysis 系列端点的 ``record_ids`` / ``exp``（b-613 抽公共）。"""
    record_ids = payload.get("record_ids") or []
    if isinstance(record_ids, str):
        record_ids = [record_ids]
    if not isinstance(record_ids, list) or not record_ids:
        raise ApiError("E_USAGE", "analysis 需要 record_ids（至少一条记录）")
    wanted_exp = str(payload.get("exp") or "").strip() or None
    return [str(item) for item in record_ids], wanted_exp


def _design_group_display_name(group: Any) -> str:
    """设计组的显示名，与前端 ``record_grid.designGroupColumnName`` 同口径：
    组编号 + 空格 + 组标签；缺一个用另一个；两者相同只写一次。"""
    group_id = str(getattr(group, "id", "") or "").strip()
    label = str(getattr(group, "label", "") or "").strip()
    if not group_id:
        return label
    if not label or label == group_id:
        return group_id
    return f"{group_id} {label}"


def _derived_by_table(
    derived_rows: list[dict], formulas: Any
) -> dict[str, list[dict]]:
    """把派生行按公式所属表分组（只用于预览 / 详情展示，不进分析）。"""
    by_name: dict[str, int] = {}
    for item in formulas if isinstance(formulas, (list, tuple)) else []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        try:
            by_name[name] = int(item.get("table") or 1)
        except (TypeError, ValueError):
            by_name[name] = 1
    grouped: dict[str, list[dict]] = {}
    for row in derived_rows:
        table = by_name.get(str(row.get("series") or ""), 1)
        grouped.setdefault(str(table), []).append(row)
    return {key: grouped[key] for key in sorted(grouped, key=int)}


def _series_names(rows: list[dict]) -> list[str]:
    names: list[str] = []
    for row in rows:
        name = str(row.get("series") or "").strip()
        if name and name not in names:
            names.append(name)
    return names


def _analysis_record_rows_split(
    path: Optional[str],
    record_ids: list[str],
    wanted_exp: Optional[str],
    warnings: Optional[list[str]] = None,
) -> tuple[list[dict], list[dict], set[str]]:
    """b-1092：经正式服务 ``record.query`` 展开分析行（实现见
    ``adapters/services/record_rows.py``）；服务层错误码翻译回既有 ApiError。"""
    try:
        result = get_service(RECORD_QUERY).rows(
            path, list(record_ids), wanted_exp, warnings
        )
    except ServiceDataError as exc:
        hint = ""
        if exc.code == "E_FORMULA":
            hint = "回到实验记录检查变量与公式"
        elif exc.code == "E_PROJECT_NOT_FOUND":
            hint = "用 --project 指向项目根，或先 project init"
        raise ApiError(
            exc.code or "E_USAGE",
            exc.message,
            hint=hint,
            details=exc.details or None,
        ) from None
    return (
        list(result.get("measured") or []),
        list(result.get("derived") or []),
        set(result.get("exps") or []),
    )


def _analysis_record_rows_and_exps(
    path: Optional[str],
    record_ids: list[str],
    wanted_exp: Optional[str],
    warnings: Optional[list[str]] = None,
) -> tuple[list[dict], set[str]]:
    """实测 + 派生拼成一张长表（旧调用方用；新代码优先 ``_rows_split``）。"""
    measured, derived, exps = _analysis_record_rows_split(
        path, record_ids, wanted_exp, warnings
    )
    return measured + derived, exps


def _analysis_record_raw_files(
    path: Optional[str], record_ids: list[str], wanted_exp: Optional[str]
) -> list[Path]:
    """把选中记录的 ``refs.raw`` 安全解析成绝对路径（b-754）。

    只认项目内相对路径（``core.design.experiment_record.normalize_raw_refs`` 已归一），
    每个都走 ``_qpcr_source`` 的 ``resolve_inside``：越出项目根 / 文件不存在抛 ApiError，
    不拼字符串、不给 ``..`` 留口子。
    """
    rels: list[str] = []
    with _read_session(path) as (read_root, _store):
        record_service = get_service(RECORD_QUERY)
        for record_id in record_ids:
            record = record_service.get(read_root, record_id)
            if record is None:
                raise ApiError("E_NOT_FOUND", f"实验记录不存在：{record_id}")
            record_exp = (record.get("payload") or {}).get("experiment")
            if wanted_exp and record_exp != wanted_exp:
                raise ApiError(
                    "E_USAGE",
                    f"记录 {record_id} 属于 {record_exp!r}，不是 {wanted_exp!r}",
                )
            refs = (record.get("payload") or {}).get("refs") or {}
            for item in refs.get("raw") or []:
                text = str(item).strip()
                if text and text not in rels:
                    rels.append(text)
    return [_qpcr_source({"path": path}, rel, "refs.raw") for rel in rels]


def analysis_table(payload: dict) -> tuple[Any, list]:
    """分析页数据表（b-613 / b-868）：实测与派生**各投一张表**。

    payload::

        {"path": "<项目根>", "exp": "exp-...", "record_ids": ["rec-..."],
         "shape": "wide|xy|grouped",
         "series": "可选指标名（旧字段，仅作用于实测表）",
         "series_by_kind": {"measured": "可选", "derived": "可选"}}

    返回 ``{shape, available, reason, header, subheader, rows, unit,
    shapes[], suggested, tables[]}``：

    - ``tables[]`` 每项是 ``{kind: measured|derived, series[], selected,
      available, reason, header, subheader, rows, unit}``，实测与派生**不再拼进
      同一份 rows**（b-868）；
    - 顶层 ``header/rows/unit/available/reason`` 仍给（取第一张能投的表），
      旧调用方逐字不变。

    表型不可用时**不报错**：``available=false`` + 中文 ``reason``（前端据此说明
    为什么这类表用不了，而不是静默隐藏）。
    """
    from core.presentation.adapters.stats_inputs import (
        analysis_table_options,
        project_analysis_table,
    )

    root = _root(payload.get("path"))
    record_ids, wanted_exp = _analysis_record_ids(payload)
    shape = str(payload.get("shape") or "wide").strip()
    legacy_series = payload.get("series")
    legacy_series = (
        str(legacy_series).strip() or None if legacy_series is not None else None
    )
    by_kind = payload.get("series_by_kind")
    if not isinstance(by_kind, dict):
        by_kind = {}

    def chosen_series(kind: str) -> Optional[str]:
        raw = by_kind.get(kind, legacy_series)
        text = str(raw).strip() if raw is not None else ""
        return text or None

    def project_kind(kind: str, rows: list[dict]) -> dict:
        picked = chosen_series(kind)
        entry: dict[str, Any] = {
            "kind": kind,
            "series": _series_names(rows),
            "selected": picked,
            "available": False,
            "reason": "",
            "header": [],
            "subheader": [],
            "rows": [],
            "unit": "",
        }
        if not rows:
            entry["reason"] = (
                "没有派生值：这条记录没有公式，或公式还没算出结果"
                if kind == "derived"
                else "没有实测值：勾选的记录没有数据行"
            )
            return entry
        try:
            table = project_analysis_table(rows, shape=shape, series=picked)
        except ValueError as exc:
            entry["reason"] = str(exc)
            return entry
        table.update({"available": True, "reason": ""})
        entry.update(table)
        return entry

    preprocess_warnings: list[str] = []
    measured, derived, _exps = _analysis_record_rows_split(
        str(root), record_ids, wanted_exp, preprocess_warnings
    )
    tables = [project_kind("measured", measured)]
    if derived:
        tables.append(project_kind("derived", derived))
    primary = next((item for item in tables if item["available"]), tables[0])
    option_rows = measured or derived
    options = analysis_table_options(
        option_rows,
        series=chosen_series("measured") if measured else chosen_series("derived"),
    )
    response = {
        "shape": shape,
        "available": primary["available"],
        "reason": primary["reason"],
        "header": primary["header"],
        "subheader": primary["subheader"],
        "rows": primary["rows"],
        "unit": primary["unit"],
        "tables": tables,
        "shapes": options["shapes"],
        "suggested": options["suggested"],
    }
    return response, [
        _warn("W_PREPROCESS_ALIGN", message) for message in preprocess_warnings
    ]


def analysis_tables_export(query: dict[str, list[str]]) -> tuple[bytes, str]:
    """GET /api/analysis/export：实测 / 派生各写一张 sheet 的 xlsx（b-868）。

    一张表一个 sheet（各自表头），不再把派生值编进实测表的列名，也不再混成
    ``<series>_<重复>`` 的同表列。查询参数：

    ``path`` / ``record_ids``（逗号分隔）/ ``exp`` / ``shape`` /
    ``series_measured`` / ``series_derived``（各自可选，按表型投一张表）。
    """
    from core.presentation.adapters.stats_inputs import project_analysis_table

    root = _root(_param(query, "path"))
    raw_ids = _param(query, "record_ids") or ""
    record_ids = [item.strip() for item in raw_ids.split(",") if item.strip()]
    if not record_ids:
        raise ApiError("E_USAGE", "导出需要 record_ids（至少一条记录）")
    wanted_exp = str(_param(query, "exp") or "").strip() or None
    shape = str(_param(query, "shape") or "wide").strip()
    series_by_kind = {
        "measured": _param(query, "series_measured") or _param(query, "series"),
        "derived": _param(query, "series_derived"),
    }
    measured, derived, _exps = _analysis_record_rows_split(
        str(root), record_ids, wanted_exp
    )
    sheets: list[tuple[str, dict]] = []
    for kind, label, rows in (
        ("measured", "实测", measured),
        ("derived", "派生", derived),
    ):
        if not rows:
            continue
        picked = str(series_by_kind.get(kind) or "").strip() or None
        try:
            sheets.append(
                (label, project_analysis_table(rows, shape=shape, series=picked))
            )
        except ValueError as exc:
            raise ApiError("E_USAGE", f"{label}表导出失败：{exc}") from None
    if not sheets:
        raise ApiError("E_USAGE", "选中的记录没有可导出的数据行")

    from openpyxl import Workbook  # 依赖已在 pyproject；延迟导入

    def _cell(value: Any) -> Any:
        if value is None or value == "":
            return None
        if isinstance(value, bool):
            return int(value)
        if isinstance(value, (int, float)):
            return value
        return str(value)

    workbook = Workbook()
    first = True
    for label, table in sheets:
        sheet = workbook.active if first else workbook.create_sheet()
        first = False
        sheet.title = label
        for line in (table.get("header") or [], table.get("subheader") or []):
            if line:
                sheet.append([_cell(cell) for cell in line])
        for row in table.get("rows") or []:
            sheet.append([_cell(cell) for cell in row])
    buffer = io.BytesIO()
    workbook.save(buffer)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    exp_part = re.sub(r"[^0-9A-Za-z._-]+", "-", wanted_exp or "analysis").strip("-")
    name = f"analysis-{exp_part or 'analysis'}-{stamp}.xlsx"
    return buffer.getvalue(), XLSX_MEDIA_TYPE


def analysis_run(payload: dict) -> tuple[Any, list]:
    """选记录 → 跑一种分析 → 写 ``analysis/<id>/``（b-1185 外包任务状态）。"""
    try:
        root = _root(payload.get("path"))
    except ApiError:
        return _analysis_run_body(payload)
    method = str(payload.get("method") or "analysis").strip() or "analysis"
    tracker = TaskTracker(
        root,
        kind="analysis.run",
        label=f"analysis run · {method}",
        source="ui",
    )
    tracker.start()
    try:
        data, warnings = _analysis_run_body(payload, tracker)
    except BaseException as exc:  # noqa: BLE001 - 任何失败都落 failed 终态后照常抛出
        tracker.fail(f"{type(exc).__name__}: {exc}")
        raise
    tracker.update(step="done", current=4, total=4, message=str(data.get("analysis_id") or ""))
    tracker.finish("done")
    return data, warnings


def _analysis_run_body(
    payload: dict, tracker: Optional[TaskTracker] = None
) -> tuple[Any, list]:
    """选记录 → 跑一种分析 → 写 ``analysis/<id>/`` 并返回结果与 SVG。

    payload::

        {
          "path": "<项目根>",
          "method": "t_test",
          "record_ids": ["rec-..."],
          "exp": "exp-...",            # 可选；给了就校验记录归属
          "params": {"series": "OD", "test": "welch", "alpha": 0.05},
          "analysis_id": "可选"
        }

    分析是用户显式选择的：``method`` 与 ``params`` 原样转交，宿主不替用户判断
    该用哪种检验。产物落 ``analysis/<analysis_id>/``（与记录目录同层），不写记录
    目录、不进运行归档。
    """
    from core.design.analysis import (
        AnalysisRequest,
        AnalysisRequestInvalid,
        AnalysisUnavailable,
        UnknownAnalysis,
    )
    from core.design.plot_engine import (
        PlotEngineUnavailable,
        PlotRequestInvalid as PlotEngineRequestInvalid,
        UnknownPlotEngine,
    )
    from core.presentation.stats_input import build_stats_input

    try:
        from adapters.analysis import plot_stage
        from adapters.analysis.errors import AnalysisFailed
        from adapters.analysis.storage import AnalysisStorageError, write_analysis
    except ImportError as exc:
        # ``adapters.analysis`` 顶层 import matplotlib 等可选 extra；缺依赖时
        # 与 methods 端点一致地报「分析组件不可用」，而不是裸 ImportError。
        raise ApiError("E_ANALYSIS_UNAVAILABLE", f"分析依赖不可用：{exc}") from None

    path = payload.get("path")
    root = _root(path)
    method = payload.get("method")
    if not isinstance(method, str) or not method.strip():
        raise ApiError("E_USAGE", "analysis run 需要 method（分析后端 key）")
    record_ids, wanted_exp = _analysis_record_ids(payload)
    params = payload.get("params") or {}
    if not isinstance(params, dict):
        raise ApiError("E_SCHEMA_INVALID", "params 必须是对象")

    # b-1581：绘图引擎选择入口（params.plot_engine，缺省 builtin）——非法/未实现
    # 在真正计算前拒绝；不传该键时与旧请求逐字一致。
    try:
        explicit_figure_engine = plot_stage.explicit_engine_name(params)
        plot_engine = plot_stage.resolve_engine(params=params)
    except PlotEngineRequestInvalid as exc:
        raise ApiError("E_SCHEMA_INVALID", str(exc)) from None
    except UnknownPlotEngine as exc:
        raise ApiError("E_SCHEMA_INVALID", str(exc)) from None
    except PlotEngineUnavailable as exc:
        raise ApiError("E_ANALYSIS_UNAVAILABLE", str(exc)) from None

    preprocess_warnings: list[str] = []
    if tracker is not None:
        tracker.update(step="load_records", current=1, total=4)
    measured_rows, derived_rows, _exps = _analysis_record_rows_split(
        str(root), record_ids, wanted_exp, preprocess_warnings
    )
    # b-754：qPCR 三图的熔解/扩增需要原始 xls；从记录的 refs.raw 安全解析后传给后端。
    # 用户给的 params 原样保留（落 manifest），解析出的绝对路径只进本次运行的参数。
    run_params = dict(params)
    if method == "qpcr_figures":
        run_params["raw_files"] = [
            str(item) for item in _analysis_record_raw_files(str(root), record_ids, wanted_exp)
        ]

    try:
        # b-868：实测 / 派生分两批传入，长表里用 source 列标来源；分析后端仍按
        # series 选数据，行为与合并长表一致。
        stats = build_stats_input(measured_rows, derived_rows=derived_rows)
    except ValueError as exc:
        raise ApiError("E_SCHEMA_INVALID", str(exc)) from None

    job_id = str(payload.get("job_id") or os.urandom(6).hex())
    _analysis_job_register(job_id, method)

    try:
        analysis_id = _allocate_analysis_id(root, payload.get("analysis_id"))
    except ApiError as exc:
        _analysis_job_finish(job_id, "failed", {"status": "error", "message": str(exc)})
        raise

    try:
        from adapters.analysis import run_analysis_composed

        if tracker is not None:
            tracker.update(step="analyze", current=2, total=4)
        # b-1112：ANOVA 选了多重比较（params.mc_question=all/control）时，用同一批
        # rows 组合执行并合并进 result_data["multiple_comparisons"]；不选时逐字不变。
        result, composed_params = run_analysis_composed(
            AnalysisRequest(method=method, rows=stats["rows"], params=run_params)
        )
    except (UnknownAnalysis, AnalysisRequestInvalid) as exc:
        _analysis_job_finish(job_id, "failed", {"status": "error", "message": str(exc)})
        code = "E_ANALYSIS_UNKNOWN" if isinstance(exc, UnknownAnalysis) else "E_SCHEMA_INVALID"
        raise ApiError(code, str(exc)) from None
    except AnalysisUnavailable as exc:
        _analysis_job_finish(job_id, "failed", {"status": "error", "message": str(exc)})
        raise ApiError("E_ANALYSIS_UNAVAILABLE", str(exc)) from None
    except AnalysisFailed as exc:
        _analysis_job_finish(
            job_id, "failed", {"status": "error", "message": str(exc), "details": exc.details}
        )
        raise ApiError(
            "E_ANALYSIS_FAILED", str(exc), details=exc.details
        ) from None
    except Exception as exc:  # 后端实现自身炸了：别把 job 永远留在 running
        _analysis_job_finish(
            job_id, "failed", {"status": "error", "message": f"{type(exc).__name__}: {exc}"}
        )
        raise

    # b-754：后端把多图放在 data["figures"]；落盘成 figures/<名>.svg（每张一条
    # sha256），结果 JSON 只留图名清单。前端必须经 /api/analysis/read 从磁盘读回
    # 再渲染（D4：不把内存 SVG 字符串直接塞进 DOM）。
    result_data = dict(result.data)
    result_data.pop("figures", None)

    # b-1581：绘图阶段统一入口 —— 旧图（result.figure / data['figures']）原样
    # 透传、data['plot_requests'] 按选中绘图引擎渲染；默认 builtin 与旧路径逐字节
    # 一致，单图失败只进 warnings。
    outcome = plot_stage.stage_result(result, engine=plot_engine)
    result_figure = outcome.figure
    figures = dict(outcome.figures) or None
    plot_warnings: list[str] = list(outcome.warnings)

    # b-895：报告选项选了「附加图」（箱线图 / 折线图）时，用同一批 rows 建
    # plot_request 并经绘图阶段渲染，把统计结果与附加图合并落进同一份
    # analysis/<id>/。不选，则下面 ``result_figure/figures`` 与改动前逐字一致。
    figure_type = params.get("figure_type")
    extra_figure = None
    if figure_type in ("boxplot", "line_chart"):
        if tracker is not None:
            tracker.update(step="plot", current=3, total=4)
        try:
            extra_figure, extra_warnings = plot_stage.stage_extra_plot(
                figure_type, stats["rows"], params, engine=plot_engine
            )
            plot_warnings.extend(extra_warnings)
        except (
            UnknownAnalysis,
            AnalysisRequestInvalid,
            AnalysisUnavailable,
            AnalysisFailed,
            PlotEngineUnavailable,
        ) as exc:
            # 附加图失败不拖垮统计结果：统计照常落盘，失败原因进 warnings。
            plot_warnings.append(f"附加图（{figure_type}）生成失败：{exc}")
        except Exception as exc:  # 绘图后端自身异常同样不拖垮统计
            plot_warnings.append(
                f"附加图（{figure_type}）生成失败：{type(exc).__name__}: {exc}"
            )

    if extra_figure or figures:
        merged = dict(figures or {})
        if result_figure:
            merged["method"] = result_figure
        if extra_figure:
            merged[figure_type] = extra_figure
        figures = merged
        result_figure = None

    # b-1149：可选图规格进 manifest.graph_specs；未传不写（旧 manifest 逐字不变）。
    graph_specs_value = None
    if params.get("graph_specs"):
        try:
            from adapters.analysis.graph_meta import (
                GraphSpecInvalid,
                validate_graph_specs,
            )

            graph_specs_value = validate_graph_specs(params.get("graph_specs"))
        except GraphSpecInvalid as exc:
            _analysis_job_finish(job_id, "failed", {"status": "error", "message": str(exc)})
            raise ApiError("E_SCHEMA_INVALID", str(exc)) from None

    try:
        if tracker is not None:
            tracker.update(step="write", current=4, total=4)
        with _write_session(path) as (write_root, _store):
            manifest = write_analysis(
                write_root,
                analysis_id,
                method=result.method,
                method_version=result.version,
                experiment=wanted_exp,
                record_ids=record_ids,
                # b-1112：ANOVA 组合多重比较时落规范化后的 mc_* 参数；其余方法仍按
                # 用户原始 params 落盘（不把 qpcr raw_files 等运行期键写进 manifest）。
                params=composed_params if method == "anova" else params,
                data=result_data,
                figure=result_figure,
                figures=figures,
                # b-851：与 CLI cmd_analysis_run 口径一致 —— 后端统计警告
                # （result.warnings，来自 data["warnings"]）之外，并入预处理阶段
                # 产生的跨表按列序号回退警告（preprocess_warnings）。两者来源不同、
                # 互不包含，故不重复计入；manifest 落盘后 /api/analysis/read 才能读回。
                warnings=list(result.warnings) + preprocess_warnings + plot_warnings,
                graph_specs=graph_specs_value,
                # b-1581：可选引擎元数据（旧后端/旧请求不写新键，旧 manifest 逐字不变）。
                engine=plot_stage.result_engine(result),
                figure_engine=explicit_figure_engine,
            )
    except AnalysisStorageError as exc:
        _analysis_job_finish(job_id, "failed", {"status": "error", "message": str(exc)})
        raise ApiError("E_ANALYSIS_STORAGE", str(exc)) from None

    design_events.emit(
        design_events.ANALYSIS_COMPLETED,
        {
            "project": str(root),
            "analysis_id": analysis_id,
            "method": result.method,
            "experiment": wanted_exp,
            "record_ids": list(record_ids),
        },
    )

    data = {
        "job_id": job_id,
        "analysis_id": analysis_id,
        "method": result.method,
        "method_version": result.version,
        "manifest": manifest,
        "description": stats["description"],
        "result": result_data,
        "figure": result_figure,
        "figure_names": list(figures) if figures else [],
        "warnings": list(result.warnings) + preprocess_warnings + plot_warnings,
    }
    _analysis_job_finish(job_id, "done", data)
    return data, []


def _analysis_projection(manifest: dict) -> dict[str, Any]:
    """列表用的轻量投影：不带 figure / 完整 result（那是 read 的事）。"""
    return {
        "analysis_id": manifest.get("analysis_id"),
        "method": manifest.get("method"),
        "method_version": manifest.get("method_version"),
        "created_at": manifest.get("created_at"),
        "experiment": manifest.get("experiment"),
        "record_ids": list(manifest.get("record_ids") or []),
        "has_figure": bool(manifest.get("has_figure")),
        "warnings": [str(item) for item in (manifest.get("warnings") or [])],
    }


def analysis_list(query: dict[str, list[str]]) -> tuple[Any, list]:
    """``GET /api/analysis/list``：列出已落盘的分析（时间倒序）。

    查询参数：``path``（项目根），``experiment`` / ``exp``（可选，只回该实验的）。
    列表**不带** figure 与完整 result —— 那两项走 :func:`analysis_read`。
    """
    from adapters.analysis.storage import AnalysisStorageError, list_analyses

    root = _root(_param(query, "path"))
    experiment = (_param(query, "experiment") or _param(query, "exp") or "").strip() or None
    skipped: list = []
    try:
        manifests = list_analyses(root, experiment=experiment, warnings=skipped)
    except AnalysisStorageError as exc:
        raise ApiError("E_ANALYSIS_STORAGE", str(exc)) from None
    warnings = [_warn("W_ANALYSIS_SKIPPED", str(message)) for message in skipped]
    analyses = [_analysis_projection(manifest) for manifest in manifests]
    return {"analyses": analyses, "count": len(analyses)}, warnings


def analysis_read(query: dict[str, list[str]]) -> tuple[Any, list]:
    """``GET /api/analysis/read``：读回一份分析（与 run 响应同形，前端 resultHtml 直接吃）。

    查询参数：``path``（项目根），``analysis_id``。做 sha256 完整性复核：
    产物缺失 / 哈希不一致 / 图的存在性与清单不符 → ``E_ANALYSIS_INTEGRITY``。
    """
    from adapters.analysis.storage import (
        AnalysisIntegrityError,
        AnalysisNotFoundError,
        AnalysisStorageError,
        read_analysis,
        validate_analysis_id,
    )

    analysis_id = _param(query, "analysis_id")
    if not analysis_id:
        raise ApiError("E_USAGE", "读取分析结果需要 analysis_id")
    root = _root(_param(query, "path"))
    try:
        validate_analysis_id(analysis_id)
    except AnalysisStorageError as exc:
        raise ApiError("E_USAGE", str(exc)) from None
    try:
        return read_analysis(root, analysis_id), []
    except AnalysisNotFoundError as exc:
        raise ApiError(
            "E_NOT_FOUND", str(exc), hint="用 analysis list 看有哪些已落盘的分析"
        ) from None
    except AnalysisIntegrityError as exc:
        raise ApiError("E_ANALYSIS_INTEGRITY", str(exc)) from None
    except AnalysisStorageError as exc:
        raise ApiError("E_ANALYSIS_STORAGE", str(exc)) from None


# b-1151：rerender 顶层允许键 = 元字段 + 图规格/格式/标注白名单；白名单外一律
# E_SCHEMA_INVALID（含 test/method 等统计口径键，不落新目录）。
_ANALYSIS_RERENDER_ALLOWED_KEYS = frozenset(
    {
        "path",
        "analysis_id",
        "analysis_id_new",
        "params",
        "graph_specs",
        "format_graph",
        "format_axes",
        "format_pairwise",
        "format_cld",
        "cld_sort",
        "auto_graphs",
        "p_style",
        "p_digits",
        "alpha",
        "plot_engine",
    }
)


def analysis_rerender(payload: dict) -> tuple[Any, list]:
    """``POST /api/analysis/rerender``：受控重绘（b-1149）。

    payload::

        {
          "path": "<项目根>",
          "analysis_id": "<既有 analysis_id，必填>",
          "analysis_id_new": "<新 id，可选；缺省自动生成；不能与源相同>",
          "graph_specs": {...},          # 可选：按逻辑图名的 toxlib.graph/1 规格
          "format_graph": {...}, "format_axes": {...},
          "format_pairwise": {...}, "format_cld": {...},
          "cld_sort": "legacy|semantic", "auto_graphs": true|{...},
          "p_style": "gp|apa|nejm", "p_digits": 4
        }

    语义：**不重算统计**（新 ``stats.json`` 是源 ``stats.json`` 的逐字拷贝，只从记录
    重新投影绘图输入）、**不覆写旧目录**（旧产物 sha256 不变），按新规格重绘后写入
    新 ``analysis/<新 id>/``；响应与 ``/api/analysis/read`` 同形，并附
    ``figure_names`` 与 ``rerendered_from``。顶层或内层 ``params`` 出现白名单外键
    （含 ``test`` / ``method`` 等统计口径键）抛 ``E_SCHEMA_INVALID`` 且不写新目录。
    """
    from adapters.analysis.graph_meta import GraphSpecInvalid
    from adapters.analysis.storage import (
        AnalysisNotFoundError,
        AnalysisStorageError,
        validate_analysis_id,
    )
    from core.design.plot_engine import PlotEngineUnavailable, UnknownPlotEngine

    analysis_id = payload.get("analysis_id")
    if not isinstance(analysis_id, str) or not analysis_id.strip():
        raise ApiError("E_USAGE", "rerender 需要 analysis_id")
    unknown_keys = sorted(
        str(key) for key in set(payload) - _ANALYSIS_RERENDER_ALLOWED_KEYS
    )
    if unknown_keys:
        raise ApiError(
            "E_SCHEMA_INVALID",
            f"rerender 不接受这些参数：{unknown_keys}"
            "（只接受图规格/格式/标注类覆盖，拒绝 test 等统计口径键）",
        )
    root = _root(payload.get("path"))
    try:
        validate_analysis_id(analysis_id)
    except AnalysisStorageError as exc:
        raise ApiError("E_USAGE", str(exc)) from None

    overrides: dict[str, Any] = {}
    nested = payload.get("params")
    if isinstance(nested, dict):
        overrides.update(nested)
    for key in (
        "graph_specs",
        "format_graph",
        "format_axes",
        "format_pairwise",
        "format_cld",
        "cld_sort",
        "auto_graphs",
        "p_style",
        "p_digits",
        "alpha",
        "plot_engine",
    ):
        if key in payload and payload.get(key) is not None:
            overrides[key] = payload.get(key)
    # 图规格也可由顶层 graph_specs 提供；嵌套 params 里的同名键优先。
    new_id = payload.get("analysis_id_new")
    if new_id is not None and not isinstance(new_id, str):
        raise ApiError("E_USAGE", "analysis_id_new 必须是字符串")

    try:
        from adapters.analysis.rerender import rerender_analysis

        with _write_session(payload.get("path")) as (write_root, _store):
            return (
                rerender_analysis(
                    write_root,
                    analysis_id,
                    overrides,
                    new_analysis_id=str(new_id) if new_id else None,
                ),
                [],
            )
    except GraphSpecInvalid as exc:
        raise ApiError("E_SCHEMA_INVALID", str(exc)) from None
    except UnknownPlotEngine as exc:
        raise ApiError("E_SCHEMA_INVALID", str(exc)) from None
    except PlotEngineUnavailable as exc:
        raise ApiError("E_ANALYSIS_UNAVAILABLE", str(exc)) from None
    except AnalysisNotFoundError as exc:
        raise ApiError("E_NOT_FOUND", str(exc)) from None
    except AnalysisStorageError as exc:
        raise ApiError("E_ANALYSIS_STORAGE", str(exc)) from None


def assets_raw_file(payload: dict) -> tuple[Any, list]:
    """``POST /api/assets/raw``：把仪器导出的原始文件落进 ``assets/raw/<exp>/``。

    两种输入（b-752 起）：

    - 本机源文件：``{"path", "exp", "file": "<绝对路径>", "kind"?}``（既有行为）；
    - 浏览器上传字节：``{"path", "exp", "filename": "x.xls", "data_base64": "..."}``
      （qPCR 页的 ``<input type=file>``）。上传分支先把字节写进临时目录，再走同一套
      ``copy_raw_file``（保留原名 / sha256 / 同名同 sha 复用），临时目录用完即删。

    只按字节落盘（保留原文件名），**不解析**内容。返回
    ``{asset: {path, sha256, kind, added_at}, copied}``；``asset.path`` 是项目内相对路径。
    """
    from adapters.storage.dir_manifest.raw_files import (
        MAX_RAW_FILE_BYTES,
        RawFileError,
        copy_raw_file,
    )

    exp_id = str(payload.get("exp") or payload.get("experiment") or "").strip()
    if not exp_id:
        raise ApiError("E_USAGE", "落盘原始文件需要 exp（实验 id）")
    kind = str(payload.get("kind") or "raw_instrument")

    def _store(source: Path) -> tuple[Any, bool]:
        with _write_session(payload.get("path")) as (root, store):
            project = store.load()
            try:
                asset, copied, asset_added = copy_raw_file(
                    root,
                    project,
                    dest_dir=f"assets/raw/{exp_id}",
                    source_path=source,
                    kind=kind,
                )
            except RawFileError as exc:
                raise ApiError(exc.code, exc.message) from None
            except StorageError as exc:
                raise ApiError(exc.code, exc.message) from None
            if asset_added:
                store.save(project)
            return asset, copied

    upload = payload.get("data_base64")
    if upload is not None:
        filename = Path(str(payload.get("filename") or "").replace("\\", "/")).name
        if not filename or filename in (".", ".."):
            raise ApiError("E_USAGE", "上传需要 filename（原始文件名）")
        try:
            data = base64.b64decode(str(upload), validate=True)
        except ValueError:
            raise ApiError("E_USAGE", "data_base64 不是合法 base64") from None
        if not data:
            raise ApiError("E_USAGE", "不接受空文件")
        if len(data) > MAX_RAW_FILE_BYTES:
            raise ApiError(
                "E_USAGE",
                f"原始文件超过大小上限：{len(data)} 字节 > {MAX_RAW_FILE_BYTES} 字节"
                f"（{MAX_RAW_FILE_BYTES // (1024 * 1024)}MB）",
                hint="换一个小一些的文件",
            )
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / filename
            source.write_bytes(data)
            asset, copied = _store(source)
        return {
            "asset": {
                "path": asset.path,
                "sha256": asset.sha256,
                "kind": asset.kind,
                "added_at": asset.added_at,
            },
            "copied": copied,
        }, []

    source_value = payload.get("file") or payload.get("source") or payload.get("source_path")
    if not source_value:
        raise ApiError("E_USAGE", "缺少 file（源文件的绝对路径）或 data_base64（上传内容）")
    source = Path(str(source_value)).expanduser()
    if not source.is_absolute():
        raise ApiError(
            "E_USAGE", f"源文件必须是绝对路径：{source_value}", hint="给出完整的源文件路径"
        )
    if not source.is_file():
        raise ApiError("E_IO", f"文件不存在：{source_value}", hint="检查源文件路径")
    asset, copied = _store(source)
    return {
        "asset": {
            "path": asset.path,
            "sha256": asset.sha256,
            "kind": asset.kind,
            "added_at": asset.added_at,
        },
        "copied": copied,
    }, []


# --------------------------------------------------------------------------- #
# 项目级素材库（b-1543）：上传登记 + 归类 / 别名 / 移出（asset_folders.json）
# --------------------------------------------------------------------------- #
def _asset_library_data(root: Path, study: Any) -> dict[str, Any]:
    """素材库读侧结构化列表：study.assets 减去 removed，按扩展名派发类别。

    b-1715 F5：读侧按 ``study.assets`` 过滤历史脏条目（未登记路径的
    assignments / aliases / removed 不再透出），不因旧脏数据报错。
    """
    from adapters.storage.dir_manifest import asset_folders as folders_store

    sidecar = folders_store.read_asset_folders(root)
    known = {
        str(getattr(asset, "path", "") or "")
        for asset in (study.assets or [])
    }
    removed = {path for path in sidecar["removed"] if path in known}
    assignments = {
        path: fid
        for path, fid in sidecar["assignments"].items()
        if path in known
    }
    aliases = {
        path: alias for path, alias in sidecar["aliases"].items() if path in known
    }
    items: list[dict[str, Any]] = []
    for asset in study.assets or []:
        rel = str(getattr(asset, "path", "") or "")
        if not rel or rel in removed:
            continue
        name = Path(rel).name
        alias = aliases.get(rel, "")
        category = folders_store.asset_category(rel)
        items.append(
            {
                "path": rel,
                "name": name,
                "alias": alias,
                "display_name": alias or name,
                "category": category,
                "folder_id": assignments.get(rel, ""),
                "sha256": getattr(asset, "sha256", ""),
                "kind": getattr(asset, "kind", None),
                "added_at": getattr(asset, "added_at", None),
            }
        )
    folders = sorted(
        sidecar["folders"],
        key=lambda f: (
            folders_store.CATEGORIES.index(f["category"]),
            f["order"],
            f["id"],
        ),
    )
    return {
        "assets": items,
        "folders": folders,
        "categories": [
            {
                "id": cat,
                "label": folders_store.CATEGORY_LABELS.get(cat, cat),
            }
            for cat in folders_store.CATEGORIES
        ],
        "removed": [path for path in sidecar["removed"] if path in known],
    }


def assets_library_get(path: Optional[str]) -> tuple[Any, list]:
    """``GET /api/assets/library?path=``：素材库结构化列表（三类 / 归类 / 别名）。"""
    with _read_session(path) as (root, store):
        project = store.load()
        return _asset_library_data(root, project.study), []


def assets_library_upload(payload: dict) -> tuple[Any, list]:
    """``POST /api/assets/library``：上传 / 登记素材到项目素材库。

    payload 支持 ``file``（本机绝对路径）或 ``filename`` + ``data_base64``
    （浏览器上传）；``path`` 是目标项目根（可不同于当前项目）；可选
    ``folder_id`` 表示上传后直接归入该归类（类别必须与扩展名派生类别一致）。
    文件落到 ``assets/library/<category>/``，登记 ``study.assets`` 并同步
    ``asset_folders.json``（若此前被移出则恢复）。
    """
    from adapters.storage.dir_manifest import asset_folders as folders_store
    from adapters.storage.dir_manifest.raw_files import (
        MAX_RAW_FILE_BYTES,
        RawFileError,
        copy_raw_file,
    )

    folder_id = str(payload.get("folder_id") or "").strip()

    def _store(source: Path) -> tuple[Any, bool, dict[str, Any]]:
        category = folders_store.asset_category(source.name)
        with _write_session(payload.get("path")) as (root, store):
            project = store.load()
            if folder_id:
                sidecar = folders_store.read_asset_folders(root)
                target = next(
                    (f for f in sidecar["folders"] if f["id"] == folder_id), None
                )
                if target is None:
                    raise ApiError("E_USAGE", f"归类不存在：{folder_id!r}")
                if target["category"] != category:
                    raise ApiError(
                        "E_USAGE",
                        f"归类属于类别 {target['category']!r}，素材属于 {category!r}",
                        hint="只能把素材归入同一类别的归类",
                    )
            try:
                asset, copied, asset_added = copy_raw_file(
                    root,
                    project,
                    dest_dir=f"assets/library/{category}",
                    source_path=source,
                    kind=str(payload.get("kind") or "library_asset"),
                )
            except RawFileError as exc:
                raise ApiError(exc.code, exc.message) from None
            except StorageError as exc:
                raise ApiError(exc.code, exc.message) from None
            if asset_added:
                store.save(project)
            sidecar = folders_store.read_asset_folders(root)
            changed = False
            if asset.path in set(sidecar["removed"]):
                sidecar["removed"] = [
                    item for item in sidecar["removed"] if item != asset.path
                ]
                changed = True
            if folder_id and sidecar["assignments"].get(asset.path) != folder_id:
                sidecar["assignments"][asset.path] = folder_id
                changed = True
            if changed:
                folders_store.write_asset_folders(root, sidecar)
            sidecar = folders_store.read_asset_folders(root)
            alias = sidecar["aliases"].get(asset.path, "")
            data = {
                "asset": {
                    "path": asset.path,
                    "name": Path(asset.path).name,
                    "alias": alias,
                    "display_name": alias or Path(asset.path).name,
                    "sha256": asset.sha256,
                    "kind": asset.kind,
                    "added_at": asset.added_at,
                    "category": category,
                    "folder_id": sidecar["assignments"].get(asset.path, ""),
                },
                "copied": copied,
                "folder_id": sidecar["assignments"].get(asset.path, ""),
            }
            design_events.emit(
                design_events.ASSETS_CHANGED,
                {
                    "project": str(root),
                    "action": "upload",
                    "path": asset.path,
                },
            )
            return data, copied, sidecar

    upload = payload.get("data_base64")
    if upload is not None:
        filename = Path(str(payload.get("filename") or "").replace("\\", "/")).name
        if not filename or filename in (".", ".."):
            raise ApiError("E_USAGE", "上传需要 filename（原始文件名）")
        try:
            data = base64.b64decode(str(upload), validate=True)
        except ValueError:
            raise ApiError("E_USAGE", "data_base64 不是合法 base64") from None
        if not data:
            raise ApiError("E_USAGE", "不接受空文件")
        if len(data) > MAX_RAW_FILE_BYTES:
            raise ApiError(
                "E_USAGE",
                f"原始文件超过大小上限：{len(data)} 字节 > {MAX_RAW_FILE_BYTES} 字节"
                f"（{MAX_RAW_FILE_BYTES // (1024 * 1024)}MB）",
                hint="换一个小一些的文件",
            )
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / filename
            source.write_bytes(data)
            result, _copied, _sidecar = _store(source)
        return result, []

    source_value = payload.get("file") or payload.get("source") or payload.get("source_path")
    if not source_value:
        raise ApiError("E_USAGE", "缺少 file（源文件绝对路径）或 data_base64（上传内容）")
    source = Path(str(source_value)).expanduser()
    if not source.is_absolute():
        raise ApiError(
            "E_USAGE", f"源文件必须是绝对路径：{source_value}", hint="给出完整的源文件路径"
        )
    if not source.is_file():
        raise ApiError("E_IO", f"文件不存在：{source_value}", hint="检查源文件路径")
    result, _copied, _sidecar = _store(source)
    return result, []


def _library_asset_path(
    root: Path, study: Any, raw_path: Any, *, allow_removed: bool
) -> str:
    """校验素材库写操作（assign / alias / remove）的 ``asset_path``，返回归一后的相对路径。

    b-1715 F5：非法形状（空串 / 绝对路径 / 含 ``..`` 段 / 越出项目根 / 不在 ``assets/``
    下）抛 ``ValueError``（服务端 E_USAGE）；合法形状但未登记 ``study.assets`` 或磁盘
    文件不存在抛 ``ApiError("E_NOT_FOUND")``；已移出素材库（removed）抛 ``ValueError``
    （E_USAGE「素材已移出素材库」；``remove`` 自身幂等，``allow_removed=True``）。
    """
    from adapters.storage.dir_manifest import asset_folders as folders_store

    text = str(raw_path or "").strip()
    if not text:
        raise ValueError("缺少素材路径")
    if (
        text.startswith(("/", "\\"))
        or Path(text).is_absolute()
        or (len(text) >= 2 and text[1] == ":")
    ):
        raise ValueError(f"素材路径必须是项目内 assets/ 下的相对路径：{text}")
    path = folders_store._clean_path(text)
    if any(part == ".." for part in path.split("/")):
        raise ValueError(f"素材路径不能包含 .. 段：{text}")
    if not path.startswith("assets/"):
        raise ValueError(f"素材路径必须位于 assets/ 下：{text}")
    try:
        full = resolve_inside(root, path)
    except StorageError:
        raise ValueError(f"素材路径越出项目根：{text}") from None
    registered = {
        folders_store._clean_path(getattr(asset, "path", "") or "")
        for asset in (study.assets or [])
    }
    if path not in registered:
        raise ApiError(
            "E_NOT_FOUND",
            f"素材未登记在 study.assets：{path}",
            hint="先用 asset list 查看已登记素材，或 asset add 上传",
        )
    if not full.is_file():
        raise ApiError("E_NOT_FOUND", f"素材文件不存在：{path}")
    if not allow_removed and path in set(
        folders_store.read_asset_folders(root)["removed"]
    ):
        raise ValueError(f"素材已移出素材库：{path}")
    return path


def assets_folders_post(payload: dict) -> tuple[Any, list]:
    """``POST /api/assets/folders``：素材库归类 / 别名 / 移出写操作（b-1543）。

    动作：``create`` / ``rename`` / ``delete`` / ``assign`` / ``reorder`` /
    ``alias`` / ``remove``。项目写锁 + 原子写 + 发 ``assets.changed``。
    b-1715 F5：assign / alias / remove 的 ``asset_path`` 先经 ``_library_asset_path``
    校验（形状非法 E_USAGE、未登记 / 不存在 E_NOT_FOUND、已移出 E_USAGE），
    失败时不改 ``asset_folders.json``。
    """
    from adapters.storage.dir_manifest import asset_folders as folders_store

    action = str(payload.get("action") or "").strip()
    try:
        with _write_session(payload.get("path")) as (root, store):
            if action == "create":
                saved, folder = folders_store.create_folder(
                    root, payload.get("category"), payload.get("name")
                )
                result: Any = {**saved, "folder": folder}
            elif action == "rename":
                result = folders_store.rename_folder(
                    root, payload.get("folder_id"), payload.get("name")
                )
            elif action == "delete":
                result = folders_store.delete_folder(root, payload.get("folder_id"))
            elif action == "assign":
                asset_path = _library_asset_path(
                    root, store.load().study, payload.get("asset_path"), allow_removed=False
                )
                result = folders_store.assign_asset(
                    root, asset_path, payload.get("folder_id")
                )
            elif action == "reorder":
                result = folders_store.reorder_folders(
                    root, payload.get("category"), payload.get("ids")
                )
            elif action == "alias":
                asset_path = _library_asset_path(
                    root, store.load().study, payload.get("asset_path"), allow_removed=False
                )
                result = folders_store.set_alias(
                    root, asset_path, payload.get("alias")
                )
            elif action == "remove":
                asset_path = _library_asset_path(
                    root, store.load().study, payload.get("asset_path"), allow_removed=True
                )
                result = folders_store.remove_asset(root, asset_path)
            else:
                raise ApiError("E_USAGE", f"未知素材库操作：{action!r}")
            design_events.emit(
                design_events.ASSETS_CHANGED,
                {
                    "project": str(root),
                    "action": f"folders:{action}",
                    "folder_id": str(payload.get("folder_id") or ""),
                    "asset_path": str(payload.get("asset_path") or ""),
                },
            )
    except ValueError as exc:
        raise ApiError("E_USAGE", str(exc)) from None
    return result, []


# --------------------------------------------------------------------------- #
# 仪器读数导入（b-736 阶段 1a）：Feyond-A300 xlsx / 原生 JSON → 实验记录长表
#
# 解析在 ``core.calculators.plate.adapters.feyond_a300``（只读），join 只认 toxlib
# 的板。预览端点**不写盘**；确认端点把原始文件按 R11 落 ``assets/raw/<exp>/`` 并写
# 一条实验记录（板对象没有读数槽位，所以读数只能进记录长表）。
# --------------------------------------------------------------------------- #
def _instrument_source(payload: dict) -> Path:
    """仪器文件：绝对路径或项目内相对路径 + 存在普通文件 + 非符号链接 + 非空 + 不超上限。

    相对路径口径与 ``_qpcr_source`` 对齐（b-1543）：``payload.path`` 是项目根
    （存在 ``study.toxproj``）时走 ``resolve_inside``，越界报 E_SCHEMA_INVALID，
    不存在报 E_IO；没有项目根时保持旧口径（必须是绝对路径）。
    """
    from adapters.storage.dir_manifest.raw_files import MAX_RAW_FILE_BYTES

    value = (
        payload.get("file")
        or payload.get("source_path")
        or payload.get("instrument_path")
        or payload.get("source")
    )
    if not value:
        # 兼容「path 直接给仪器文件」的调用：path 不是项目根时按源文件处理。
        candidate = payload.get("path")
        if candidate and not (Path(str(candidate)).expanduser() / PROJECT_FILE).is_file():
            value = candidate
    if not value:
        raise ApiError("E_USAGE", "缺少 file（仪器文件的绝对路径）")
    text = str(value)
    source = Path(text).expanduser()
    if not source.is_absolute():
        root_value = payload.get("path")
        project_root = None
        if root_value:
            candidate_root = Path(str(root_value)).expanduser()
            if (candidate_root / PROJECT_FILE).is_file():
                project_root = candidate_root
        if project_root is None:
            raise ApiError("E_USAGE", f"仪器文件必须是绝对路径：{value}")
        try:
            source = resolve_inside(project_root, text)
        except PathEscape:
            raise ApiError(
                "E_SCHEMA_INVALID",
                f"file 越出项目根：{text}",
                hint="只接受项目内相对路径",
            ) from None
    if source.is_symlink():
        raise ApiError("E_USAGE", f"不接受符号链接：{value}")
    if not source.is_file():
        raise ApiError("E_IO", f"文件不存在或不是普通文件：{value}")
    size = source.stat().st_size
    if size == 0:
        raise ApiError("E_USAGE", f"不接受空文件：{value}")
    if size > MAX_RAW_FILE_BYTES:
        raise ApiError(
            "E_USAGE",
            f"仪器文件超过大小上限：{size} 字节 > {MAX_RAW_FILE_BYTES} 字节",
        )
    return source


def _parse_instrument(source: Path) -> Any:
    try:
        return parse_instrument_file(source)
    except InstrumentFileError as exc:
        raise ApiError(exc.code, str(exc)) from None


def _instrument_unit(meta: dict) -> str:
    """长表单位：优先文件参数的「单位」；缺省按测量类型（Abs / 无量纲）。"""
    unit = str(meta.get("unit") or "").strip()
    if unit:
        return unit
    if str(meta.get("model") or "").upper() == "ABS":
        return "Abs"
    return "无量纲"


def _instrument_note(
    well: str, source_name: str, digest: str, block_name: str, instrument: str = ""
) -> str:
    """长表 note：与 RNA 批量表格的 ``键=值；键=值`` 约定同形。"""
    pairs = (
        ("仪器", instrument),
        ("孔位", well),
        ("来源", source_name),
        ("原始文件", digest),
        ("块", block_name),
    )
    return "；".join(f"{key}={value}" for key, value in pairs if value)


def instrument_import_parse(payload: dict) -> tuple[Any, list]:
    """``POST /api/records/import-instrument/parse``：解析 + join 预览，**不写盘**。

    payload::

        {"file": "<仪器文件绝对路径>", "path": "<项目根>", "experiment": "<exp_id>",
         "plate": "<plate_id>"（可选）}

    ``experiment`` 可选：给了就取该实验绑定的板做孔位 join，返回每块的
    ``matched / unmatched / unmapped / missing_in_result``；没给只返回解析结果。
    ``plate`` 可选：给了就用这块板（必须属于该实验），没给回退到实验的第一块板。
    """
    source = _instrument_source(payload)
    parsed = _parse_instrument(source)
    warnings = [_warn("W_INSTRUMENT_PARSE", message) for message in parsed.warnings]

    exp_id = str(payload.get("experiment") or payload.get("exp") or "").strip()
    selected_plate = str(payload.get("plate") or payload.get("plate_id") or "").strip() or None
    outcomes: list[Any] = []
    plate_id: Optional[str] = None
    if exp_id:
        with _read_session(payload.get("path")) as (root, store):
            project = store.load()
            experiment, _entry, _path = _find_experiment(root, project, exp_id)
            if selected_plate is not None:
                legacy = getattr(experiment, "legacy_plate", None)
                if (
                    selected_plate not in experiment.plate_ids
                    and (legacy is None or legacy.id != selected_plate)
                ):
                    raise ApiError(
                        "E_NOT_FOUND",
                        f"板 {selected_plate} 不属于实验 {exp_id}",
                        hint="换一个属于该实验的板",
                    )
            plate, plate_id = _plate_for(store, experiment, selected_plate)
        if plate_id is None:
            warnings.append(
                _warn("W_INSTRUMENT_NO_PLATE", f"实验 {exp_id} 没有绑定板，未做孔位 join")
            )
        else:
            # b-900：导入记录会把板上的组别名写进记录，重名在此阻断（join 之前）。
            _check_duplicate_aliases_or_raise(
                plate, action="导入记录", hint="先给重名的组改名，再导入记录"
            )
            outcomes = [join_instrument_block(block, plate) for block in parsed.blocks]
    else:
        warnings.append(
            _warn("W_INSTRUMENT_NO_EXPERIMENT", "未给 experiment，未做孔位 join（只返回解析结果）")
        )

    blocks: list[dict] = []
    for index, block in enumerate(parsed.blocks):
        entry = block.to_dict()
        if index < len(outcomes):
            outcome = outcomes[index]
            entry.update(
                {
                    "matched": [dict(item) for item in outcome.matched],
                    "unmatched": list(outcome.unmatched),
                    "unmapped": list(outcome.unmapped),
                    "missing_in_result": list(outcome.missing_in_result),
                }
            )
        else:
            entry.update(
                {"matched": [], "unmatched": [], "unmapped": [], "missing_in_result": []}
            )
        blocks.append(entry)

    data = {
        "source_path": parsed.source_path,
        "kind": parsed.kind,
        "meta": parsed.meta,
        "blocks": blocks,
        "count": len(blocks),
        "plate_id": plate_id,
        "warnings": list(parsed.warnings),
    }
    return data, warnings


_WAVELENGTH_ASSAY = {"562": "BCA", "450": "SOD", "520": "CAT", "412": "GPx", "532": "MDA"}


def _detect_instrument_assay(plate: Any, block: Any, parsed: Any) -> Optional[str]:
    """按板 assay → 块名/程序名/series → 波长映射的顺序识别指标。"""
    from core.calculators.assays.antioxidant_run import ASSAY_KEYS, canonical_assay

    plate_assay = str(getattr(plate, "assay", "") or "").strip()
    if plate_assay:
        try:
            return canonical_assay(plate_assay)
        except ValueError:
            pass
    meta = getattr(parsed, "meta", None) or {}
    texts = [str(getattr(block, "name", "") or ""), str(meta.get("program") or "")]
    texts.extend(str(series or "") for series in (getattr(block, "series", None) or []))
    for text in texts:
        upper = text.upper()
        for key in ASSAY_KEYS:
            if key.upper() in upper:
                return key
    candidates = [str(item) for item in (meta.get("wavelengths") or [])]
    candidates.extend(str(series or "") for series in (getattr(block, "series", None) or []))
    for text in candidates:
        match = re.search(r"(\d{3})", text)
        if match and match.group(1) in _WAVELENGTH_ASSAY:
            return _WAVELENGTH_ASSAY[match.group(1)]
    return None


def _select_antioxidant_block(parsed: Any, payload: dict) -> Any:
    """单指标约束：一份文件只能是一个板的单指标测量。"""
    blocks = list(getattr(parsed, "blocks", None) or [])
    non_empty = [block for block in blocks if not getattr(block, "empty", False)]
    wanted = str(
        payload.get("block")
        or payload.get("block_name")
        or payload.get("source_block")
        or ""
    ).strip()
    if wanted:
        found = next((block for block in blocks if block.name == wanted), None)
        if found is None:
            raise ApiError("E_USAGE", f"选中的测量块不存在：{wanted}")
        if getattr(found, "empty", False):
            raise ApiError("E_USAGE", f"选中的测量块没有数据：{wanted}")
        return found
    if len(non_empty) > 1:
        raise ApiError(
            "E_USAGE",
            "一份文件只能是一个板的单指标测量（文件里有多个非空测量块，请指定 block）",
            hint="拆成单指标文件，或显式选择要计算的测量块",
        )
    if not non_empty:
        raise ApiError("E_NO_DATA", "文件里没有可用的测量块（没有原始数据）")
    return non_empty[0]


def _auto_control_groups(plate: Any, assay: str) -> dict[str, Any]:
    """板组里 type=空白 的组自动分配对照角色（面板显式给了 control_groups 则以面板为准）。"""
    from core.calculators.assays.antioxidant_run import CONTROL_ROLES

    blanks = [
        group.name
        for group in (getattr(plate, "groups", None) or [])
        if str(getattr(group, "type", "") or "") == "空白"
        and getattr(group, "name", None)
    ]
    if not blanks:
        return {}
    if assay == "SOD":
        return dict(zip(CONTROL_ROLES["SOD"], blanks))
    return {"blank": blanks}


def _reject_manual_controls(payload: dict, *, where: str = "") -> None:
    """b-1554：吸光度只能从原始数据文件读取，非空手动 controls 一律拒绝。"""
    if not isinstance(payload, dict):
        return
    controls = payload.get("controls")
    if controls is None:
        return
    if not isinstance(controls, dict):
        raise ApiError("E_USAGE", "controls 必须是对象（角色 → OD）")
    non_empty = False
    for value in controls.values():
        if value is None:
            continue
        if isinstance(value, str) and not value.strip():
            continue
        non_empty = True
        break
    if non_empty:
        spec = f"（{where}）" if where else ""
        raise ApiError(
            "E_USAGE",
            f"吸光度只能从原始数据文件读取，不支持手填对照 OD{spec}",
            hint="用板上的空白组作为对照（control_groups），不要手填 OD",
        )


def _antiox_item_wells(
    outcome: Any, control_groups: Any
) -> dict[str, str]:
    """b-1554：按 join 结果 + 板组 + 对照角色算出每孔状态（用于第二张结果板）。"""
    control_labels: set[str] = set()
    if isinstance(control_groups, dict):
        for raw in control_groups.values():
            if isinstance(raw, str):
                control_labels.add(raw.strip())
            elif isinstance(raw, (list, tuple)):
                for item in raw:
                    text = str(item or "").strip()
                    if text:
                        control_labels.add(text)
    statuses: dict[str, str] = {}
    for entry in getattr(outcome, "matched", None) or []:
        well = str(entry.get("well") or "").strip()
        if not well:
            continue
        group = str(entry.get("group") or "").strip()
        group_type = str(entry.get("group_type") or "").strip()
        if group_type == "SC":
            statuses[well] = "sc"
        elif group_type == "空白" or group in control_labels:
            statuses[well] = "blank"
        elif group_type in ("NTC", "NRT"):
            statuses[well] = "blank"
        else:
            statuses[well] = "sample"
    for well in getattr(outcome, "unmatched", None) or []:
        statuses[str(well)] = "unmatched"
    for well in getattr(outcome, "unmapped", None) or []:
        statuses[str(well)] = "unmapped"
    for well in getattr(outcome, "missing_in_result", None) or []:
        statuses[str(well)] = "missing"
    return statuses


def _format_well_activity(value: Any) -> str:
    """结果板孔内数值：4 位有效数字的紧凑写法。"""
    number = float(value)
    if number == 0:
        return "0"
    text = f"{number:.4g}"
    if "e" in text or "E" in text:
        text = f"{number:.6f}".rstrip("0").rstrip(".")
    return text


def _protein_by_group_from_rows(rows: Any) -> dict[str, float]:
    """从记录的 series=BCA 结果行取每组均值（mg/mL）；原始 OD 行忽略。"""
    buckets: dict[str, list[float]] = {}
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        if str(row.get("series") or "").strip().upper() != "BCA":
            continue
        group = str(row.get("group") or "").strip()
        value = row.get("value")
        if not group or value is None or isinstance(value, bool):
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(number):
            continue
        buckets.setdefault(group, []).append(number)
    return {group: fmean(values) for group, values in buckets.items() if values}


def _resolve_bca_protein_source(
    root: Path,
    exp_id: str,
    requested_id: Optional[str] = None,
) -> tuple[Optional[str], dict[str, float]]:
    """同实验 BCA 蛋白来源：显式指定 > 最新 antioxidant_enzyme(assay=BCA) > 含 BCA 行的旧记录。"""
    channel = get_record_channel(root, key="experiment_records")
    if requested_id:
        text = str(requested_id).strip()
        record = channel.read(text)
        if record is None:
            raise ApiError("E_NOT_FOUND", f"BCA 蛋白来源记录不存在：{text}")
        payload = record.get("payload") or {}
        if payload.get("experiment") != exp_id:
            raise ApiError(
                "E_USAGE",
                f"BCA 蛋白来源记录 {text} 属于实验 {payload.get('experiment')!r}，不是 {exp_id!r}",
                hint="只能选同一实验的 BCA 记录",
            )
        return text, _protein_by_group_from_rows(record.get("rows") or [])
    items = [item for item in channel.list() if item.get("experiment") == exp_id]
    items.sort(key=lambda item: str(item.get("record_id") or ""), reverse=True)
    for require_bca_kind in (True, False):
        for item in items:
            record_id = item.get("record_id")
            if not record_id:
                continue
            record = channel.read(str(record_id))
            if record is None:
                continue
            payload = record.get("payload") or {}
            if require_bca_kind:
                antioxidant = payload.get("antioxidant")
                has_bca = False
                if isinstance(antioxidant, dict):
                    if str(antioxidant.get("assay") or "").upper() == "BCA":
                        has_bca = True
                    else:
                        imports = antioxidant.get("imports")
                        if isinstance(imports, list):
                            has_bca = any(
                                isinstance(item, dict)
                                and str(item.get("assay") or "").upper() == "BCA"
                                for item in imports
                            )
                if (
                    str(payload.get("kind") or item.get("kind") or "") != "antioxidant_enzyme"
                    or not has_bca
                ):
                    continue
            protein = _protein_by_group_from_rows(record.get("rows") or [])
            if protein:
                return str(record_id), protein
    return None, {}


def _compute_antioxidant_for_import(
    payload: dict,
    *,
    root: Path,
    exp_id: str,
    plate: Any,
    plate_id: Optional[str],
    parsed: Any,
    block: Any,
) -> dict[str, Any]:
    """解析后的单块读数 → join → 抗氧化计算（不写盘）。"""
    from core.calculators.assays.antioxidant_run import (
        ASSAY_KEYS,
        canonical_assay,
        compute_antioxidant_assay,
    )

    _reject_manual_controls(payload)
    raw_assay = str(payload.get("assay") or "").strip()
    if raw_assay.lower() == "auto":
        raw_assay = ""
    if raw_assay:
        try:
            assay = canonical_assay(raw_assay)
        except ValueError as exc:
            raise ApiError("E_USAGE", str(exc)) from None
    else:
        assay = _detect_instrument_assay(plate, block, parsed)
        if assay is None:
            raise ApiError(
                "E_USAGE",
                "无法识别抗氧化指标，请选择 assay（BCA / MDA / SOD / GPx / CAT）",
            )
    outcome = join_instrument_block(block, plate)
    if "control_groups" in payload and payload.get("control_groups") is not None:
        control_groups = payload.get("control_groups")
        if not isinstance(control_groups, dict):
            raise ApiError("E_USAGE", "control_groups 必须是对象（对照角色 → 组名）")
    elif assay in ("SOD", "GPx", "CAT"):
        # BCA/MDA 的空白是可选扣减（标准曲线截距已含空白），未显式给不做自动选组。
        control_groups = _auto_control_groups(plate, assay)
    else:
        control_groups = {}
    standard_concentrations = payload.get("standard_concentrations") or {}
    if not isinstance(standard_concentrations, dict):
        raise ApiError("E_USAGE", "standard_concentrations 必须是对象（组名 → 浓度）")
    controls = payload.get("controls") or {}
    if not isinstance(controls, dict):
        raise ApiError("E_USAGE", "controls 必须是对象（角色 → OD）")
    normalized_sc: dict[str, float] = {}
    for sc_label, sc_raw in standard_concentrations.items():
        sc_name = str(sc_label).strip()
        if not sc_name or sc_raw is None or (isinstance(sc_raw, str) and not sc_raw.strip()):
            continue
        try:
            normalized_sc[sc_name] = float(sc_raw)
        except (TypeError, ValueError):
            raise ApiError(
                "E_USAGE", f"standard_concentrations[{sc_name}] 必须是数字：{sc_raw!r}"
            ) from None
    reading_key = payload.get("reading_key") or (
        block.series[0] if len(block.series) == 1 else None
    )
    protein_by_group = (
        payload.get("protein_by_group")
        if isinstance(payload.get("protein_by_group"), dict)
        else None
    )
    protein_record_id = payload.get("protein_record_id")
    if protein_record_id is not None and not str(protein_record_id).strip():
        protein_record_id = None
    if assay != "BCA" and not protein_by_group:
        protein_record_id, protein_by_group = _resolve_bca_protein_source(
            root, exp_id, protein_record_id
        )
    try:
        computed = compute_antioxidant_assay(
            assay,
            outcome.matched,
            params=payload.get("params") or {},
            control_groups=control_groups,
            controls=controls,
            standard_concentrations=standard_concentrations,
            protein_by_group=protein_by_group,
            reading_key=reading_key,
            source_block=block.name,
        )
    except ValueError as exc:
        raise ApiError("E_USAGE", str(exc)) from None
    computed["protein_record_id"] = protein_record_id if assay != "BCA" else None
    computed["plate_id"] = plate_id
    computed["experiment"] = exp_id
    computed["block"] = block.name
    computed["source_block"] = block.name
    computed["assays"] = list(ASSAY_KEYS)
    computed["control_groups"] = dict(control_groups or {})
    computed["standard_concentrations"] = normalized_sc
    computed["qc"] = {
        "matched": len(outcome.matched),
        "unmatched": list(outcome.unmatched),
        "unmapped": list(outcome.unmapped),
        "missing_in_result": list(outcome.missing_in_result),
    }
    computed["wells"] = _antiox_item_wells(outcome, control_groups)
    return computed


def instrument_import_compute(payload: dict) -> tuple[Any, list]:
    """``POST /api/records/import-instrument/compute``：解析 + join + 计算，**不写盘**。"""
    _reject_manual_controls(payload)
    exp_id = str(payload.get("experiment") or payload.get("exp") or "").strip()
    plate_id = str(payload.get("plate_id") or payload.get("plate") or "").strip()
    if not plate_id and not exp_id:
        raise ApiError("E_USAGE", "缺少 experiment 或 plate_id")
    source = _instrument_source(payload)
    parsed = _parse_instrument(source)
    block = _select_antioxidant_block(parsed, payload)
    exp_plate_ids: list[str] = []
    with _read_session(payload.get("path")) as (root, store):
        project = store.load()
        if exp_id:
            experiment, _entry, _path = _find_experiment(root, project, exp_id)
            exp_plate_ids = [str(item) for item in (experiment.plate_ids or [])]
            plate, resolved_plate_id = _plate_for(store, experiment, plate_id or None)
        else:
            try:
                plate = store.load_plate(plate_id)
            except NotFound:
                raise ApiError("E_NOT_FOUND", f"板不存在：{plate_id}") from None
            resolved_plate_id = plate.id
        if resolved_plate_id is None:
            raise ApiError("E_USAGE", "缺少 plate_id（要 join 的板 id）")
        _check_duplicate_aliases_or_raise(
            plate, action="导入记录", hint="先给重名的组改名，再导入记录"
        )
        computed = _compute_antioxidant_for_import(
            payload,
            root=root,
            exp_id=exp_id,
            plate=plate,
            plate_id=resolved_plate_id,
            parsed=parsed,
            block=block,
        )
    outcome = join_instrument_block(block, plate)
    block_info = block.to_dict()
    block_info.update(
        {
            "matched": [dict(item) for item in outcome.matched],
            "unmatched": list(outcome.unmatched),
            "unmapped": list(outcome.unmapped),
            "missing_in_result": list(outcome.missing_in_result),
        }
    )
    compute_warnings = list(computed.get("warnings") or [])
    computed["source_path"] = parsed.source_path
    computed["parse_warnings"] = list(parsed.warnings)
    computed["warnings"] = compute_warnings + list(parsed.warnings)
    computed["kind"] = parsed.kind
    computed["meta"] = parsed.meta
    computed["blocks"] = [block_info]
    computed["count"] = 1
    computed["block"] = block.name
    if computed.get("qc") is not None:
        computed["qc"].update(
            {
                "unmatched": list(outcome.unmatched),
                "unmapped": list(outcome.unmapped),
                "missing_in_result": list(outcome.missing_in_result),
            }
        )
    # b-1598 F19⑤：dry-run（compute）与 commit 给出同一套完整告警码，
    # 预览阶段就能看到 W_INSTRUMENT_UNMATCHED / W_ANTIOXIDANT 等。
    envelope_warnings = [
        _warn("W_INSTRUMENT_PARSE", message) for message in parsed.warnings
    ]
    envelope_warnings.extend(
        _warn("W_ANTIOXIDANT", message) for message in compute_warnings
    )
    if exp_id and resolved_plate_id not in exp_plate_ids:
        envelope_warnings.append(
            _warn(
                "W_INSTRUMENT_PLATE_UNBOUND",
                f"板 {resolved_plate_id} 未挂在实验 {exp_id} 的 plate_ids 上",
            )
        )
    if outcome.unmatched:
        envelope_warnings.append(
            _warn(
                "W_INSTRUMENT_UNMATCHED",
                f"{len(outcome.unmatched)} 个孔不在板上，已跳过",
                {"wells": list(outcome.unmatched)},
            )
        )
    if outcome.unmapped:
        envelope_warnings.append(
            _warn(
                "W_INSTRUMENT_UNMAPPED",
                f"{len(outcome.unmapped)} 个孔在板上但没有分组，已跳过",
                {"wells": list(outcome.unmapped)},
            )
        )
    if outcome.missing_in_result:
        envelope_warnings.append(
            _warn(
                "W_INSTRUMENT_MISSING_IN_RESULT",
                "板上有、文件里没有的孔已列出（未写入）",
                {"wells": list(outcome.missing_in_result)},
            )
        )
    return computed, envelope_warnings


def _computed_summary(computed: dict) -> dict:
    """commit / compute 返回里 computed 的摘要形状（保持 b-1550 旧键 + b-1554 新键）。"""
    return {
        "assay": computed.get("assay"),
        "reading_key": computed.get("reading_key"),
        "params": computed.get("params") or {},
        "standard": computed.get("standard") or {},
        "controls": computed.get("controls") or {},
        "protein_by_group": computed.get("protein_by_group") or {},
        "protein_record_id": computed.get("protein_record_id"),
        "results": computed.get("results") or {},
        "formula": computed.get("formula") or "",
        "well_activities": computed.get("well_activities") or {},
        "wells": computed.get("wells") or {},
        "control_groups": computed.get("control_groups") or {},
    }


def _antiox_assay_for_item(spec: dict, plate: Any, block: Any, parsed: Any) -> str:
    """commit 前确定单个导入项的指标（显式 assay > 自动识别）。"""
    from core.calculators.assays.antioxidant_run import canonical_assay

    raw_assay = str(spec.get("assay") or "").strip()
    if raw_assay and raw_assay.lower() != "auto":
        try:
            return canonical_assay(raw_assay)
        except ValueError as exc:
            raise ApiError("E_USAGE", str(exc)) from None
    assay = _detect_instrument_assay(plate, block, parsed)
    if assay is None:
        raise ApiError(
            "E_USAGE",
            "无法识别抗氧化指标，请选择 assay（BCA / MDA / SOD / GPx / CAT）",
        )
    return assay


def instrument_import_commit(payload: dict) -> tuple[Any, list]:
    """``POST /api/records/import-instrument/commit``：确认写入。

    payload::

        {"file": "...", "path": "<项目根>", "experiment": "<exp_id>",
         "plate_id": "...", "blocks": ["测量名", ...]（可选，默认全部）,
         "series_overrides": {"测量名": ["MDA", ...]}（可选，等长改名）,
         "date": "YYYY-MM-DD"（可选）}

    服务端**自己重新解析**，不信任客户端传来的读数。原始文件按 R11 落
    ``assets/raw/<exp>/``（保留原文件名），sha256 写进长表 note。

    b-1550：给了 ``assay`` 时走抗氧化酶活性路径——服务端重解析、重 join、重计算，
    写一条 ``kind=antioxidant_enzyme`` 记录（原始 OD 行 + 每组一行结果行，顶层
    ``antioxidant`` 对象，``refs.plates`` 与 ``refs.raw`` 合并）。未给 ``assay``
    时保持旧行为（``kind=general``，只写原始 OD 行）。

    b-1554：支持 ``imports`` 批提交（无 ``imports`` 时旧单文件字段包成 1 项）；
    每项各自重解析重算，两遍顺序先算 BCA 取得 ``protein_by_group`` 再算非 BCA；
    同一记录内允许同一指标多个导入，但导入名称必须唯一；拒绝非空手动 controls。
    """
    from adapters.storage.dir_manifest.raw_files import RawFileError, copy_raw_file

    exp_id = str(payload.get("experiment") or payload.get("exp") or "").strip()
    if not exp_id:
        raise ApiError("E_USAGE", "缺少 experiment（实验 id）")

    source: Optional[Path] = None
    parsed: Any = None
    item_specs: list[dict[str, Any]] = []
    raw_imports = payload.get("imports")
    if raw_imports is not None:
        if not isinstance(raw_imports, list) or not raw_imports:
            raise ApiError("E_USAGE", "imports 必须是非空数组")
        _reject_manual_controls(payload)
        seen_names: set[str] = set()
        for index, raw in enumerate(raw_imports, start=1):
            if not isinstance(raw, dict):
                raise ApiError("E_USAGE", f"imports[{index}] 必须是对象")
            _reject_manual_controls(raw, where=f"imports[{index}]")
            file_value = str(raw.get("file") or payload.get("file") or "").strip()
            if not file_value:
                raise ApiError("E_USAGE", f"imports[{index}] 缺少 file（仪器文件）")
            plate_value = str(
                raw.get("plate")
                or raw.get("plate_id")
                or payload.get("plate_id")
                or payload.get("plate")
                or ""
            ).strip()
            if not plate_value:
                raise ApiError("E_USAGE", f"imports[{index}] 缺少 plate（板 id）")
            name = str(raw.get("name") or "").strip() or f"导入{index}"
            if name in seen_names:
                raise ApiError(
                    "E_USAGE",
                    f"导入名称重复：{name}",
                    hint="同一记录内导入名称必须唯一，改一个导入名称再保存",
                )
            seen_names.add(name)
            item = dict(raw)
            item.update({"file": file_value, "plate": plate_value, "name": name})
            item_specs.append(item)
        antioxidant_mode = True
        plate_id = ""
    else:
        plate_id = str(payload.get("plate_id") or payload.get("plate") or "").strip()
        if not plate_id:
            raise ApiError("E_USAGE", "缺少 plate_id（要 join 的板 id）")
        source = _instrument_source(payload)
        parsed = _parse_instrument(source)
        antioxidant_mode = bool(str(payload.get("assay") or "").strip())
        if antioxidant_mode:
            _reject_manual_controls(payload)
            item = dict(payload)
            item.update(
                {
                    "file": str(source),
                    "plate": plate_id,
                    "name": str(payload.get("name") or "").strip() or "导入1",
                }
            )
            item_specs = [item]

    if not antioxidant_mode:
        wanted = payload.get("blocks")
        wanted_names: Optional[set[str]] = None
        if wanted is not None:
            if not isinstance(wanted, (list, tuple)) or not wanted:
                raise ApiError("E_USAGE", "blocks 必须是非空的测量块名数组")
            wanted_names = {str(name).strip() for name in wanted}
            known = {block.name for block in parsed.blocks}
            missing = sorted(wanted_names - known)
            if missing:
                raise ApiError(
                    "E_USAGE", f"选中的测量块不存在：{'、'.join(missing)}"
                )
        blocks = [
            block
            for block in parsed.blocks
            if wanted_names is None or block.name in wanted_names
        ]
        if not blocks:
            raise ApiError("E_NOT_FOUND", "没有可导入的测量块（文件里没有原始数据）")

        overrides = payload.get("series_overrides") or {}
        if not isinstance(overrides, dict):
            raise ApiError("E_USAGE", "series_overrides 必须是对象（块名 → 指标名数组）")
        renames: dict[str, dict[str, str]] = {}
        for block in blocks:
            final = overrides.get(block.name)
            if final is None:
                continue
            if not isinstance(final, (list, tuple)) or len(final) != len(block.series):
                raise ApiError(
                    "E_USAGE",
                    f"series_overrides[{block.name}] 必须给出与解析结果等长"
                    f"（{len(block.series)} 个）的指标名数组",
                )
            cleaned = [str(name).strip() for name in final]
            if any(not name for name in cleaned):
                raise ApiError("E_USAGE", f"series_overrides[{block.name}] 含空指标名")
            renames[block.name] = dict(zip(block.series, cleaned))

        with _write_session(payload.get("path")) as (root, store):
            project = store.load()
            experiment, _entry, _exp_path = _find_experiment(root, project, exp_id)
            try:
                plate = store.load_plate(plate_id)
            except NotFound:
                raise ApiError("E_NOT_FOUND", f"板不存在：{plate_id}") from None
            # b-900：真写入前拦重名组，避免把冲突别名带进记录。
            _check_duplicate_aliases_or_raise(
                plate, action="导入记录", hint="先给重名的组改名，再导入记录"
            )
            try:
                asset, copied, asset_added = copy_raw_file(
                    root,
                    project,
                    dest_dir=f"assets/raw/{exp_id}",
                    source_path=source,
                )
            except RawFileError as exc:
                raise ApiError(exc.code, exc.message) from None
            except StorageError as exc:
                raise ApiError(exc.code, exc.message) from None
            if asset_added:
                store.save(project)

        unit = _instrument_unit(parsed.meta)
        instrument = str(parsed.meta.get("instrument") or "")
        rows = []
        unmatched: list[dict[str, str]] = []
        unmapped: list[dict[str, str]] = []
        missing_in_result: dict[str, list[str]] = {}
        for block in blocks:
            outcome = join_instrument_block(block, plate)
            rename = renames.get(block.name, {})
            for item in outcome.matched:
                for original, value in item["values"].items():
                    rows.append(
                        {
                            "group": item["group"],
                            "series": rename.get(original, original),
                            "value": value,
                            "unit": unit,
                            "replicate": item["replicate"],
                            "sample": None,
                            "note": _instrument_note(
                                item["well"],
                                source.name,
                                asset.sha256,
                                block.name,
                                instrument,
                            ),
                        }
                    )
            unmatched.extend(
                {"block": block.name, "well": well} for well in outcome.unmatched
            )
            unmapped.extend({"block": block.name, "well": well} for well in outcome.unmapped)
            if outcome.missing_in_result:
                missing_in_result[block.name] = list(outcome.missing_in_result)

        if not rows:
            raise ApiError(
                "E_NO_DATA",
                "选中的测量块里没有能对应到板的孔，未写入记录",
                hint="先在板上给孔分组（仪器侧的 Blk / Un / Pos / Neg 不认），再导入",
            )

        method = str(parsed.meta.get("type") or "").strip() or None
        qc_parts = []
        if unmatched:
            qc_parts.append(f"未对应孔 {len(unmatched)} 个（跳过）")
        if unmapped:
            qc_parts.append(f"板上未分组孔 {len(unmapped)} 个（跳过）")
        if missing_in_result:
            qc_parts.append("板上有、文件里没有的孔已列出")
        record, _record_warnings = experiment_record_add(
            {
                "path": str(root),
                "experiment": exp_id,
                "kind": "general",
                "date": payload.get("date"),
                "instrument": instrument or None,
                "method": method,
                "summary": (
                    f"仪器读数导入：{source.name}（{len(blocks)} 个测量块，"
                    f"{len(rows)} 行长表）"
                ),
                "notes": "；".join(qc_parts) or None,
                "refs": {"plates": [plate_id]},
                "rows": rows,
            }
        )

        warnings = [_warn("W_INSTRUMENT_PARSE", message) for message in parsed.warnings]
        if plate_id not in (experiment.plate_ids or []):
            warnings.append(
                _warn(
                    "W_INSTRUMENT_PLATE_UNBOUND",
                    f"板 {plate_id} 未挂在实验 {exp_id} 的 plate_ids 上",
                )
            )
        if unmatched:
            warnings.append(
                _warn(
                    "W_INSTRUMENT_UNMATCHED",
                    f"{len(unmatched)} 个孔不在板上，已跳过",
                    {"wells": unmatched},
                )
            )
        if unmapped:
            warnings.append(
                _warn(
                    "W_INSTRUMENT_UNMAPPED",
                    f"{len(unmapped)} 个孔在板上但没有分组，已跳过",
                    {"wells": unmapped},
                )
            )
        if missing_in_result:
            warnings.append(
                _warn(
                    "W_INSTRUMENT_MISSING_IN_RESULT",
                    "板上有、文件里没有的孔已列出（未写入）",
                    {"wells": missing_in_result},
                )
            )

        data = {
            "record_id": record["record_id"],
            "imported_rows": len(rows),
            "skipped": len(unmatched) + len(unmapped),
            "unmatched": unmatched,
            "unmapped": unmapped,
            "missing_in_result": missing_in_result,
            "raw_asset": {
                "path": asset.path,
                "sha256": asset.sha256,
                "kind": asset.kind,
                "copied": copied,
            },
            "blocks": [block.name for block in blocks],
            "plate_id": plate_id,
            "warnings": [item["message"] for item in warnings],
        }
        return data, warnings

    # ── b-1550 / b-1554：抗氧化酶活性（单导入兼容 + imports[] 多导入批提交）──
    prepared: list[dict[str, Any]] = []
    with _write_session(payload.get("path")) as (root, store):
        project = store.load()
        experiment, _entry, _exp_path = _find_experiment(root, project, exp_id)
        saved = False
        for spec in item_specs:
            source_path = _instrument_source(
                {"path": payload.get("path"), "file": spec.get("file")}
            )
            item_parsed = _parse_instrument(source_path)
            block = _select_antioxidant_block(item_parsed, spec)
            item_plate_id = str(spec.get("plate") or "").strip()
            try:
                plate = store.load_plate(item_plate_id)
            except NotFound:
                raise ApiError("E_NOT_FOUND", f"板不存在：{item_plate_id}") from None
            _check_duplicate_aliases_or_raise(
                plate, action="导入记录", hint="先给重名的组改名，再导入记录"
            )
            try:
                asset, copied, asset_added = copy_raw_file(
                    root,
                    project,
                    dest_dir=f"assets/raw/{exp_id}",
                    source_path=source_path,
                )
            except RawFileError as exc:
                raise ApiError(exc.code, exc.message) from None
            except StorageError as exc:
                raise ApiError(exc.code, exc.message) from None
            if asset_added:
                saved = True
            assay_name = _antiox_assay_for_item(spec, plate, block, item_parsed)
            prepared.append(
                {
                    "spec": spec,
                    "parsed": item_parsed,
                    "block": block,
                    "plate": plate,
                    "plate_id": item_plate_id,
                    "asset": asset,
                    "copied": copied,
                    "source_name": source_path.name,
                    "assay": assay_name,
                }
            )
        if saved:
            store.save(project)

    # 两遍顺序：先算本批 BCA 取得 protein_by_group，再算非 BCA（本批 BCA 优先）。
    computed_list: list[Optional[dict[str, Any]]] = [None] * len(prepared)
    bca_buckets: dict[str, list[float]] = {}
    for index, prep in enumerate(prepared):
        if prep["assay"] != "BCA":
            continue
        item_payload = dict(prep["spec"])
        item_payload["assay"] = prep["assay"]
        computed = _compute_antioxidant_for_import(
            item_payload,
            root=root,
            exp_id=exp_id,
            plate=prep["plate"],
            plate_id=prep["plate_id"],
            parsed=prep["parsed"],
            block=prep["block"],
        )
        computed_list[index] = computed
        for label, entry in (computed.get("results") or {}).items():
            try:
                value = float(entry["value"])
            except (KeyError, TypeError, ValueError):
                continue
            bca_buckets.setdefault(label, []).append(value)
    protein_by_group = {
        label: fmean(values) for label, values in bca_buckets.items() if values
    }
    for index, prep in enumerate(prepared):
        if prep["assay"] == "BCA":
            continue
        item_payload = dict(prep["spec"])
        item_payload["assay"] = prep["assay"]
        if protein_by_group:
            item_payload["protein_by_group"] = protein_by_group
            item_payload["protein_record_id"] = None
        computed_list[index] = _compute_antioxidant_for_import(
            item_payload,
            root=root,
            exp_id=exp_id,
            plate=prep["plate"],
            plate_id=prep["plate_id"],
            parsed=prep["parsed"],
            block=prep["block"],
        )

    multi = len(prepared) > 1
    rows: list[dict[str, Any]] = []
    raw_rows: list[dict[str, Any]] = []
    result_rows: list[dict[str, Any]] = []
    import_records: list[dict[str, Any]] = []
    raw_assets: list[dict[str, Any]] = []
    item_summaries: list[dict[str, Any]] = []
    all_unmatched: list[dict[str, Any]] = []
    all_unmapped: list[dict[str, Any]] = []
    missing_combined: dict[str, list[str]] = {}
    all_parse_warnings: list[str] = []
    all_compute_warnings: list[str] = []
    plate_refs: list[str] = []
    raw_refs: list[str] = []
    for index, prep in enumerate(prepared):
        computed = computed_list[index] or {}
        spec = prep["spec"]
        block = prep["block"]
        plate = prep["plate"]
        asset = prep["asset"]
        item_parsed = prep["parsed"]
        item_plate_id = prep["plate_id"]
        assay_name = prep["assay"]
        name = str(spec["name"])
        source_name = prep["source_name"]
        outcome = join_instrument_block(block, plate)
        unit = _instrument_unit(item_parsed.meta)
        instrument = str(item_parsed.meta.get("instrument") or "")
        item_raw: list[dict[str, Any]] = []
        for matched in outcome.matched:
            for original, value in matched["values"].items():
                item_raw.append(
                    {
                        "group": matched["group"],
                        "series": original,
                        "value": value,
                        "unit": unit,
                        "replicate": matched["replicate"],
                        "sample": None,
                        "note": _instrument_note(
                            matched["well"],
                            source_name,
                            asset.sha256,
                            block.name,
                            instrument,
                        )
                        + f"；导入={name}",
                    }
                )
        if not item_raw:
            raise ApiError(
                "E_NO_DATA",
                "选中的测量块里没有能对应到板的孔，未写入记录",
                hint="先在板上给孔分组（仪器侧的 Blk / Un / Pos / Neg 不认），再导入",
            )
        item_results: list[dict[str, Any]] = []
        for label, entry in (computed.get("results") or {}).items():
            item_results.append(
                {
                    "group": label,
                    "series": assay_name,
                    "value": entry["value"],
                    "unit": entry["unit"],
                    "replicate": None,
                    "sample": None,
                    "note": f"derived=1；指标={assay_name}；导入={name}",
                }
            )
        raw_rows.extend(item_raw)
        result_rows.extend(item_results)
        # 按 imports 顺序逐项 append（每项 raw 后 result）。
        rows.extend(item_raw)
        rows.extend(item_results)
        compute_warnings = list(computed.get("warnings") or [])
        control_groups_used = computed.get("control_groups") or {}
        wells = computed.get("wells") or _antiox_item_wells(
            outcome, control_groups_used
        )
        item_record: dict[str, Any] = {
            "name": name,
            "file": asset.path,
            "plate": item_plate_id,
            "assay": assay_name,
            "reading_key": computed.get("reading_key"),
            "block": block.name,
            "source_block": block.name,
            "params": computed.get("params") or {},
            "control_groups": control_groups_used,
            "standard_concentrations": computed.get("standard_concentrations") or {},
            "standard": computed.get("standard") or {},
            "results": computed.get("results") or {},
            "warnings": compute_warnings,
            "qc": {
                "matched": len(outcome.matched),
                "unmatched": list(outcome.unmatched),
                "unmapped": list(outcome.unmapped),
                "missing_in_result": list(outcome.missing_in_result),
            },
            "wells": wells,
            "well_activities": computed.get("well_activities") or {},
        }
        if assay_name != "BCA":
            item_record["protein_record_id"] = computed.get("protein_record_id")
        import_records.append(item_record)
        raw_asset_entry = {
            "path": asset.path,
            "sha256": asset.sha256,
            "kind": asset.kind,
            "copied": prep["copied"],
        }
        raw_assets.append(raw_asset_entry)
        unmatched = [
            {"block": block.name, "well": well} for well in outcome.unmatched
        ]
        unmapped = [{"block": block.name, "well": well} for well in outcome.unmapped]
        if multi:
            for entry in unmatched:
                entry["import"] = name
            for entry in unmapped:
                entry["import"] = name
        all_unmatched.extend(unmatched)
        all_unmapped.extend(unmapped)
        if outcome.missing_in_result:
            key = block.name
            if key in missing_combined:
                key = f"{name}:{block.name}"
                suffix = 2
                while key in missing_combined:
                    key = f"{name}:{block.name} ({suffix})"
                    suffix += 1
            missing_combined[key] = list(outcome.missing_in_result)
        if item_plate_id not in plate_refs:
            plate_refs.append(item_plate_id)
        if asset.path not in raw_refs:
            raw_refs.append(asset.path)
        all_parse_warnings.extend(item_parsed.warnings)
        all_compute_warnings.extend(compute_warnings)
        item_summaries.append(
            {
                "name": name,
                "assay": assay_name,
                "plate_id": item_plate_id,
                "block": block.name,
                "raw_rows": len(item_raw),
                "results_count": len(item_results),
                "raw_asset": raw_asset_entry,
                "computed": _computed_summary(computed),
                "wells": wells,
                "qc": item_record["qc"],
            }
        )

    first_prep = prepared[0]
    first_computed = computed_list[0] or {}
    first_parsed = first_prep["parsed"]
    assay_name = first_prep["assay"]
    antioxidant: dict[str, Any] = {
        "assay": assay_name,
        "reading_key": first_computed.get("reading_key"),
        "params": first_computed.get("params") or {},
        "controls": first_computed.get("controls") or {},
        "warnings": list(first_computed.get("warnings") or []),
        "source_block": first_prep["block"].name,
        "imports": import_records,
    }
    if first_computed.get("standard"):
        antioxidant["standard"] = first_computed["standard"]
    if assay_name != "BCA":
        antioxidant["protein_record_id"] = first_computed.get("protein_record_id")

    qc_parts = []
    if all_unmatched:
        qc_parts.append(f"未对应孔 {len(all_unmatched)} 个（跳过）")
    if all_unmapped:
        qc_parts.append(f"板上未分组孔 {len(all_unmapped)} 个（跳过）")
    if missing_combined:
        qc_parts.append("板上有、文件里没有的孔已列出")
    notes_value = str(payload.get("notes") or "").strip() or (
        "；".join(qc_parts + all_compute_warnings) or None
    )
    exhibits = []
    for prep in prepared:
        if prep["assay"] not in exhibits:
            exhibits.append(prep["assay"])
    if len(prepared) == 1:
        default_summary = (
            f"抗氧化酶活性（{assay_name}）：{prepared[0]['source_name']}"
            f"（{len(result_rows)} 组结果，{len(raw_rows)} 行原始）"
        )
    else:
        default_summary = (
            f"抗氧化酶活性（{len(prepared)} 个导入：{'、'.join(exhibits)}）："
            f"{len(result_rows)} 组结果，{len(raw_rows)} 行原始"
        )
    summary_value = str(payload.get("summary") or "").strip() or default_summary
    refs_value = dict(payload.get("refs") or {}) if isinstance(payload.get("refs"), dict) else {}
    merged_plates = list(refs_value.get("plates") or [])
    for item_plate in plate_refs:
        if item_plate not in merged_plates:
            merged_plates.append(item_plate)
    refs_value["plates"] = merged_plates
    merged_raw = list(refs_value.get("raw") or [])
    for raw_rel in raw_refs:
        if raw_rel not in merged_raw:
            merged_raw.append(raw_rel)
    refs_value["raw"] = merged_raw
    record, _record_warnings = experiment_record_add(
        {
            "path": str(root),
            "experiment": exp_id,
            "kind": payload.get("kind") or "antioxidant_enzyme",
            "date": payload.get("date"),
            "date_end": payload.get("date_end"),
            "operator": payload.get("operator"),
            "title": payload.get("title"),
            "summary": summary_value,
            "notes": notes_value,
            "objective_text": payload.get("objective_text"),
            "materials_text": payload.get("materials_text"),
            "results_text": payload.get("results_text"),
            "analysis_text": payload.get("analysis_text"),
            "method": payload.get("method")
            or (str(first_parsed.meta.get("type") or "").strip() or None),
            "instrument": payload.get("instrument")
            or (str(first_parsed.meta.get("instrument") or "").strip() or None),
            "refs": refs_value,
            "rows": rows,
            "antioxidant": antioxidant,
        }
    )

    warnings = [_warn("W_INSTRUMENT_PARSE", message) for message in all_parse_warnings]
    warnings.extend(
        _warn("W_ANTIOXIDANT", message) for message in all_compute_warnings
    )
    for item_plate in plate_refs:
        if item_plate not in (experiment.plate_ids or []):
            warnings.append(
                _warn(
                    "W_INSTRUMENT_PLATE_UNBOUND",
                    f"板 {item_plate} 未挂在实验 {exp_id} 的 plate_ids 上",
                )
            )
    if all_unmatched:
        warnings.append(
            _warn(
                "W_INSTRUMENT_UNMATCHED",
                f"{len(all_unmatched)} 个孔不在板上，已跳过",
                {"wells": all_unmatched},
            )
        )
    if all_unmapped:
        warnings.append(
            _warn(
                "W_INSTRUMENT_UNMAPPED",
                f"{len(all_unmapped)} 个孔在板上但没有分组，已跳过",
                {"wells": all_unmapped},
            )
        )
    if missing_combined:
        warnings.append(
            _warn(
                "W_INSTRUMENT_MISSING_IN_RESULT",
                "板上有、文件里没有的孔已列出（未写入）",
                {"wells": missing_combined},
            )
        )
    data = {
        "record_id": record["record_id"],
        "imported_rows": len(rows),
        "raw_rows": len(raw_rows),
        "results_count": len(result_rows),
        "skipped": len(all_unmatched) + len(all_unmapped),
        "unmatched": all_unmatched,
        "unmapped": all_unmapped,
        "missing_in_result": missing_combined,
        "raw_asset": raw_assets[0],
        "raw_assets": raw_assets,
        "blocks": [prep["block"].name for prep in prepared],
        "plate_id": plate_refs[0],
        "plates": plate_refs,
        "assay": assay_name,
        "computed": _computed_summary(first_computed),
        "imports": item_summaries,
        "warnings": [item["message"] for item in warnings],
    }
    return data, warnings


def instrument_import_board(payload: dict) -> tuple[Any, list]:
    """``POST /api/records/import-instrument/board``：第二张结果板。

    入参 ``{path, exp, plate, wells?, well_values?, unit?}``；按孔状态着色
    （样品 / 标准曲线 / 空白 / 未对应 / 未分组 / 缺孔），样品孔内直接显示计算后
    的酶活性数值（4 位有效数字），图例带状态孔数；返回 ``render_plate_svg`` 的
    ``svg`` / ``legend`` / ``wells`` / ``counts``。
    """
    if not isinstance(payload, dict):
        raise ApiError("E_USAGE", "payload 必须是对象")
    exp_id = str(
        payload.get("exp") or payload.get("experiment") or payload.get("exp_id") or ""
    ).strip()
    if not exp_id:
        raise ApiError("E_USAGE", "缺少 exp 参数")
    plate_id = str(payload.get("plate") or payload.get("plate_id") or "").strip() or None
    wells_raw = payload.get("wells") or {}
    if not isinstance(wells_raw, dict):
        raise ApiError("E_USAGE", "wells 必须是对象（孔名 → 状态）")
    values_raw = payload.get("well_values")
    if values_raw is None:
        values_raw = payload.get("well_activities") or {}
    if not isinstance(values_raw, dict):
        raise ApiError("E_USAGE", "well_values 必须是对象（孔名 → 数值）")
    unit = str(payload.get("unit") or "").strip()
    with _read_session(payload.get("path")) as (root, store):
        experiment, _entry, _file = _find_experiment(root, store.load(), exp_id)
        plate, _target = _plate_for(store, experiment, plate_id)
    board = PlateBoard(plate)
    status_by_well: dict[str, str] = {}
    for well, status in wells_raw.items():
        name = str(well or "").strip()
        text = str(status or "").strip()
        if name and text in ANTIOX_WELL_STATUS_COLORS:
            status_by_well[name] = text
    values: dict[str, float] = {}
    for well, raw in values_raw.items():
        name = str(well or "").strip()
        if not name:
            continue
        if raw is None or isinstance(raw, bool):
            continue
        try:
            number = float(raw)
        except (TypeError, ValueError):
            continue
        if math.isfinite(number):
            values[name] = number
            status_by_well.setdefault(name, "sample")
    fills: dict[str, str] = {}
    labels: dict[str, str] = {}
    for row in range(board.rows()):
        for col in range(board.cols()):
            well = f"{ROWS[row]}{col + 1}"
            status = status_by_well.get(well)
            if not status:
                fills[well] = ANTIOX_NO_DATA_COLOR
                continue
            fills[well] = ANTIOX_WELL_STATUS_COLORS.get(
                status, ANTIOX_NO_DATA_COLOR
            )
            if status == "sample" and well in values:
                labels[well] = _format_well_activity(values[well])
            else:
                labels[well] = ANTIOX_WELL_STATUS_SHORT.get(status, "")
    counts: dict[str, int] = {}
    for status in status_by_well.values():
        counts[status] = counts.get(status, 0) + 1
    labels_override = payload.get("well_labels")
    if isinstance(labels_override, dict):
        for well, text_value in labels_override.items():
            name = str(well or "").strip()
            if name and text_value is not None:
                labels[name] = str(text_value)
    no_data = board.rows() * board.cols() - len(status_by_well)
    legend: list[dict[str, str]] = []
    for status, color in ANTIOX_WELL_STATUS_COLORS.items():
        count = counts.get(status)
        if not count:
            continue
        zh = ANTIOX_WELL_STATUS_LABELS.get(status, status)
        if status == "sample" and unit:
            label_text = f"{zh}：酶活性（{unit}）（{count} 孔）"
        else:
            label_text = f"{zh}（{count} 孔）"
        legend.append({"label": label_text, "color": color})
    if no_data > 0:
        legend.append(
            {"label": f"无数据（{no_data} 孔）", "color": ANTIOX_NO_DATA_COLOR}
        )
    svg = render_plate_svg(
        plate,
        mode="screen",
        well_fills=fills,
        well_labels=labels,
        legend_items=legend,
    )
    return (
        {
            "exp_id": experiment.exp_id,
            "plate": plate.id or None,
            "svg": svg,
            "wells": status_by_well,
            "labels": labels,
            "counts": counts,
            "legend": legend,
            "unit": unit,
        },
        [],
    )


def reference() -> tuple[Any, list]:
    """参考文档视图：``core/rules/*.yaml`` → 人读版结构化文档（D-36）。"""
    data = reference_docs.build_reference(RULES_DIR)
    warnings = []
    if not data["available"]:
        warnings.append(_warn("W_RULES_EMPTY", data["message"]))
    return data, warnings


def plugin_guide() -> tuple[bytes, str, str]:
    """《插件制作指南》原文（b-610）：字节级原样返回，不做 markdown 渲染。

    返回 ``(bytes, media_type, Content-Disposition)``；``_handler`` 的
    ``_handle_raw`` 把第三项直接写进响应头，浏览器按附件存盘。
    """
    if not PLUGIN_GUIDE_PATH.is_file():
        raise ApiError("E_NOT_FOUND", f"插件制作指南不存在：{PLUGIN_GUIDE_FILENAME}")
    disposition = (
        'attachment; filename="plugin-guide.md"; '
        f"filename*=UTF-8''{quote(PLUGIN_GUIDE_FILENAME)}"
    )
    return PLUGIN_GUIDE_PATH.read_bytes(), "text/markdown; charset=utf-8", disposition


def _pubguide_image_url(src: str) -> str:
    """正文图片地址 → 内联读取端点；不在白名单的路径返回空串（图片被丢掉）。"""
    key = PUBGUIDE_IMAGE_KEYS.get(PurePosixPath(src).name)
    return f"/api/reference/pubchem-guide-image?name={key}" if key else ""


def pubchem_guide(query: dict[str, list[str]] | None = None) -> tuple[bytes, str, str | None]:
    """《化合物库 PubChem 导入引导》（b-695）：默认原样下载；``?format=html`` 渲染正文。

    ``format=html`` 供「参考」栏在应用内阅读：正文仍以仓库里的 .md 为唯一真源，
    服务端用 :mod:`adapters.minimd` 转成 HTML，图片按白名单映射到内联端点。
    """
    if not PUBGUIDE_PATH.is_file():
        raise ApiError("E_NOT_FOUND", f"化合物库导入引导不存在：{PUBGUIDE_FILENAME}")
    if (_param(query or {}, "format") or "").strip().lower() == "html":
        markdown = PUBGUIDE_PATH.read_text(encoding="utf-8")
        body = minimd.to_html(markdown, image_src=_pubguide_image_url)
        return body.encode("utf-8"), "text/html; charset=utf-8", None
    disposition = (
        'attachment; filename="pubchem-import-guide.md"; '
        f"filename*=UTF-8''{quote(PUBGUIDE_FILENAME)}"
    )
    return PUBGUIDE_PATH.read_bytes(), "text/markdown; charset=utf-8", disposition


def pubchem_guide_image(query: dict[str, list[str]]) -> tuple[bytes, str, str]:
    """引导里的两张截图：``name=page``（PubChem 页面）/ ``name=save``（存储面板）。

    内联返回（不设 attachment），浏览器可直接打开查看；文件名白名单在这两张之内。
    """
    name = _param(query, "name") or ""
    path = PUBGUIDE_IMAGES.get(name)
    if path is None or not path.is_file():
        raise ApiError("E_NOT_FOUND", f"引导截图不存在：{name or '（未指定）'}")
    return path.read_bytes(), "image/png", f'inline; filename="{name}.png"'


def _network_guide_image_url(src: str) -> str:
    """说明正文图片地址 → 内联读取端点；不在白名单的路径返回空串。"""
    key = NETWORK_GUIDE_IMAGE_KEYS.get(PurePosixPath(src).name)
    return f"/api/reference/network-guide-image?name={key}" if key else ""


def network_guide(query: dict[str, list[str]] | None = None) -> tuple[bytes, str, str | None]:
    """《网络代理与本地版本包说明》（b-1065）：默认原样下载；``?format=html`` 渲染正文。"""
    if not NETWORK_GUIDE_PATH.is_file():
        raise ApiError("E_NOT_FOUND", f"网络与本地版本包说明不存在：{NETWORK_GUIDE_FILENAME}")
    if (_param(query or {}, "format") or "").strip().lower() == "html":
        markdown = NETWORK_GUIDE_PATH.read_text(encoding="utf-8")
        body = minimd.to_html(markdown, image_src=_network_guide_image_url)
        return body.encode("utf-8"), "text/html; charset=utf-8", None
    disposition = (
        'attachment; filename="network-guide.md"; '
        f"filename*=UTF-8''{quote(NETWORK_GUIDE_FILENAME)}"
    )
    return NETWORK_GUIDE_PATH.read_bytes(), "text/markdown; charset=utf-8", disposition


def network_guide_image(query: dict[str, list[str]]) -> tuple[bytes, str, str]:
    """说明里的 Clash Verge 截图：``name=port``（内联返回，白名单只有这一张）。"""
    name = _param(query, "name") or ""
    path = NETWORK_GUIDE_IMAGES.get(name)
    if path is None or not path.is_file():
        raise ApiError("E_NOT_FOUND", f"说明截图不存在：{name or '（未指定）'}")
    return path.read_bytes(), "image/png", f'inline; filename="{name}.png"'


#: 可在应用内预览的图片后缀 → MIME（b-794）。
_PREVIEW_MEDIA = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
}


def photo_preview(query: dict[str, list[str]]) -> tuple[bytes, str, str]:
    """项目内照片内联返回（b-794）：只允许 ``assets/`` 下的图片，供应用内弹窗预览。"""
    rel = _param(query, "rel") or ""
    if not rel.startswith("assets/"):
        raise ApiError("E_USAGE", "只允许预览项目 assets/ 下的图片")
    root = _root(_param(query, "path"))
    try:
        full = resolve_inside(root, rel)
    except PathEscape as exc:
        raise ApiError("E_SCHEMA_INVALID", f"图片路径越界：{exc}") from None
    media = _PREVIEW_MEDIA.get(full.suffix.lower())
    if media is None:
        raise ApiError("E_USAGE", "不是可预览的图片格式")
    if not full.is_file():
        raise ApiError("E_NOT_FOUND", f"图片不存在：{rel}")
    if full.stat().st_size > MAX_PHOTO_BYTES:
        raise ApiError("E_USAGE", "图片过大，无法预览")
    return full.read_bytes(), media, None


def rules() -> tuple[Any, list]:
    if not RULES_DIR.is_dir():
        return [], [_warn("W_RULES_EMPTY", f"规则目录不存在：{RULES_DIR}")]
    files = sorted(RULES_DIR.glob("*.yaml"))
    if not files:
        return [], [_warn("W_RULES_EMPTY", "core/rules 下没有 .yaml 规则文件")]
    return [{"id": path.stem, "file": path.name} for path in files], []


# --------------------------------------------------------------------------- #
# 写侧
# --------------------------------------------------------------------------- #
@contextmanager
def _read_session(path: Optional[str]) -> Iterator[tuple[Path, ProjectStore]]:
    root = _root(path)
    yield root, get_project_store(root)


@contextmanager
def _write_session(path: Optional[str]) -> Iterator[tuple[Path, ProjectStore]]:
    root = _root(path)
    # 用户设置里的备份份数在每次写会话生效（settings.json 可能刚被改过）。
    settings_store.apply_runtime(settings_store.load_settings()["settings"])
    store = get_project_store(root)
    store.acquire()
    if store.read_only:
        raise ProjectLocked(store.lock_holder or {}, "项目被另一实例锁定，写命令被拒绝")
    try:
        yield root, store
    finally:
        store.release()


def _parse_wells(value: Any) -> list[str]:
    """接受数组或 ``A1,C1`` / ``A1:H1`` 字符串 → 去重孔位列表。"""
    if isinstance(value, str):
        raw: list[str] = []
        for token in value.split(","):
            token = token.strip()
            if not token:
                continue
            if ":" in token:
                start, _, end = token.partition(":")
                raw.extend(_expand_range(start.strip(), end.strip()))
            else:
                raw.append(token)
        return list(dict.fromkeys(raw))
    if isinstance(value, list):
        return list(dict.fromkeys(str(item).strip() for item in value if str(item).strip()))
    raise ApiError("E_USAGE", "wells 必须是数组或 A1,C1 字符串")


def _expand_range(start: str, end: str) -> list[str]:
    try:
        (r1, c1), (r2, c2) = _coord(start), _coord(end)
    except ValueError:
        raise ApiError("E_BOARD_INTEGRITY", f"非法孔位区间：{start}:{end}") from None
    out = []
    for row in range(min(r1, r2), max(r1, r2) + 1):
        for col in range(min(c1, c2), max(c1, c2) + 1):
            out.append(f"{ROWS[row]}{col + 1}")
    return out


def _coord(well: str) -> tuple[int, int]:
    if len(well) < 2 or well[0] not in ROWS:
        raise ValueError(well)
    col = int(well[1:])
    if not 1 <= col <= COLS:
        raise ValueError(well)
    return ROWS.index(well[0]), col - 1


def _optional_int(value: Any) -> Optional[int]:
    """请求体里的可选整数：缺省 / 空串 → None；非整数抛 ``E_USAGE``。"""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ApiError("E_USAGE", "数值参数不能是布尔值")
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ApiError("E_USAGE", f"数值参数不合法：{value!r}") from None
    return number


def _optional_number(value: Any) -> Optional[float]:
    """请求体里的可选数字：缺省 / 空串 → None；非数字 / 非有限抛 ``E_USAGE``。"""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ApiError("E_USAGE", "数值参数不能是布尔值")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ApiError("E_USAGE", f"数值参数不合法：{value!r}") from None
    if not math.isfinite(number):
        raise ApiError("E_USAGE", f"数值参数不合法：{value!r}")
    return number


def _derive_study_id(name: str) -> str:
    """目录名 → 合法 study_id（`08` §2：``^[A-Za-z0-9][A-Za-z0-9-]{2,63}$``）。"""
    chars = [
        ch if (ch.isascii() and (ch.isalnum() or ch == "-")) else "-"
        for ch in name.lower()
    ]
    slug = "".join(chars).strip("-")
    while "--" in slug:
        slug = slug.replace("--", "-")
    slug = slug[:64]
    if not slug or not slug[0].isalnum():
        slug = ("study-" + slug).strip("-")[:64]
    if len(slug) < 3:
        slug = (slug + "-proj")[:64]
    return slug


def project_init(payload: dict) -> tuple[Any, list]:
    raw = payload.get("path") or payload.get("dir")
    if not raw:
        raise ApiError("E_USAGE", "project init 需要 path")
    root = Path(raw).expanduser().resolve()
    if (root / PROJECT_FILE).is_file():
        raise ApiError(
            "E_PROJECT_EXISTS",
            f"{PROJECT_FILE} 已存在：{root}",
            hint="已有项目用「打开项目」",
        )
    if root.exists() and not root.is_dir():
        raise ApiError("E_USAGE", f"路径不是目录：{root}")
    study_id = payload.get("study_id") or _derive_study_id(root.name)
    study = Study(
        study_id=study_id,
        compound={"name": study_id, "purity_pct": 0.0},
        subject={"type": "other"},
        title=payload.get("title"),
        purpose=payload.get("purpose"),
    )
    get_project_initializer()(root, study=study)
    warnings = [
        _warn(
            "W_PROJECT_PLACEHOLDER",
            "compound / subject 暂用占位值，请用后续命令补全",
            {"compound": study.compound, "subject": study.subject},
        )
    ]
    data = {
        "root": str(root),
        "study_id": study_id,
        "created": [
            PROJECT_FILE,
            "experiments/",
            "library/",
            "assets/",
            "runs/",
            ".toxlocal/",
        ],
    }
    # b-976：新建的项目也进注册表，多项目树里立即能看到。
    _register_project(root)
    return data, warnings


def dialog_folder(payload: dict) -> tuple[Any, list]:
    """调平台文件选择器选目录；不可用（无显示 / 未装 / 无 GUI 会话）→ ``E_DIALOG_UNAVAILABLE``。"""
    if os.environ.get("TOXLIB_NO_DIALOG"):
        raise ApiError("E_DIALOG_UNAVAILABLE", "目录选择器已被禁用（TOXLIB_NO_DIALOG）")
    dialog, _reveal = get_host()
    try:
        selected = dialog.open_folder(initial=payload.get("initial"), title="选择目录")
    except DialogUnavailable as exc:
        raise ApiError("E_DIALOG_UNAVAILABLE", str(exc)) from None
    except Exception as exc:
        raise ApiError("E_DIALOG_UNAVAILABLE", f"目录选择器不可用：{exc}") from None
    return {"path": selected or None, "cancelled": not selected}, []


def _safe_file_types(purpose: str) -> bool:
    try:
        return bool(file_types_for(purpose))
    except UnknownExperimentType:
        return False


def _dialog_filetypes(payload: dict) -> list[tuple[str, str]]:
    """文件选择器的过滤器；不传参数时保持 PubChem HTML（b-469 加可选参数）。

    支持 ``purpose="qpcr"`` 的预置类型，或直接给 ``filetypes`` ——
    ``[{"label": "名称", "pattern": "*.xls *.csv"}, ...]``。
    """
    raw = payload.get("filetypes")
    if raw is not None:
        if not isinstance(raw, list) or not raw:
            raise ApiError("E_USAGE", "filetypes 必须是非空数组")
        types: list[tuple[str, str]] = []
        for item in raw:
            if isinstance(item, dict):
                label, pattern = item.get("label"), item.get("pattern")
            elif isinstance(item, (list, tuple)) and len(item) == 2:
                label, pattern = item
            else:
                raise ApiError("E_USAGE", "filetypes 每项是 {label, pattern} 或二元素数组")
            if not str(label or "").strip() or not str(pattern or "").strip():
                raise ApiError("E_USAGE", "filetypes 每项都需要 label 与 pattern")
            types.append((str(label), str(pattern)))
        return types
    purpose = str(payload.get("purpose") or "").strip().lower()
    if purpose:
        try:
            types = [tuple(item) for item in file_types_for(purpose)]
        except UnknownExperimentType:
            types = []
        if types:
            return types
        usable = [
            key for key in purposes() if _safe_file_types(key)
        ]
        raise ApiError("E_USAGE", f"未知的 purpose {purpose!r}；可用：{', '.join(usable)}")
    return [("PubChem HTML", "*.html"), ("所有文件", "*.*")]


def dialog_files(payload: dict) -> tuple[Any, list]:
    """选一个或多个文件；默认 PubChem HTML，可按 ``purpose`` / ``filetypes`` 换类型。"""
    if os.environ.get("TOXLIB_NO_DIALOG"):
        raise ApiError("E_DIALOG_UNAVAILABLE", "文件选择器已被禁用（TOXLIB_NO_DIALOG）")
    filetypes = _dialog_filetypes(payload)
    dialog, _reveal = get_host()
    try:
        paths = dialog.open_files(
            initial=payload.get("initial"), filetypes=filetypes, title="选择文件"
        )
    except DialogUnavailable as exc:
        raise ApiError("E_DIALOG_UNAVAILABLE", str(exc)) from None
    except Exception as exc:
        raise ApiError("E_DIALOG_UNAVAILABLE", f"文件选择器不可用：{exc}") from None
    return {"paths": paths, "cancelled": not paths}, []


#: 一次性「目标路径」令牌：``POST /api/dialog/save`` 弹框后把宿主选定路径存这里，
#: 调用方只拿 token 回来，**不传路径**。用后即焚，容量小上限防泄漏。
#: 值 = ``(路径, 用途)``；用途 ``save`` / ``file`` / ``reveal`` 按端点校验，
#: 用途不符的令牌一律拒（b-766 乙2：reveal 令牌不能当 save_token 用）。
_SAVE_TOKENS: dict[str, tuple[str, str]] = {}
_SAVE_TOKEN_LIMIT = 32
_SAVE_TOKEN_FORBIDDEN = ("path", "target", "save_path", "destination", "file")
_SAVE_TOKEN_KINDS = ("save", "file", "reveal")


def _mint_save_token(path: str, kind: str = "save") -> str:
    if kind not in _SAVE_TOKEN_KINDS:
        raise ValueError(f"未知的令牌用途：{kind}")
    token = uuid.uuid4().hex
    _SAVE_TOKENS[token] = (path, kind)
    while len(_SAVE_TOKENS) > _SAVE_TOKEN_LIMIT:
        _SAVE_TOKENS.pop(next(iter(_SAVE_TOKENS)))
    return token


def _take_save_token(token: Any, *kinds: str) -> Optional[str]:
    """查回并消费令牌；用途不在 ``kinds`` 里 → 视为无效（并已消费）。"""
    entry = _SAVE_TOKENS.pop(str(token).strip(), None)
    if entry is None:
        return None
    path, kind = entry
    if kind not in kinds:
        return None
    return path


def dialog_save(payload: dict) -> tuple[Any, list]:
    """``POST /api/dialog/save``：弹宿主「另存为」，返回选定路径 + 一次性令牌。

    信任模型：只收 ``suggested_name`` / ``initial`` / ``filetypes`` / ``title``
    四个提示参数；**任何目标路径字段一律拒绝**——路径只能来自宿主对话框。
    """
    for key in _SAVE_TOKEN_FORBIDDEN:
        if payload.get(key):
            raise ApiError(
                "E_USAGE",
                f"另存为端点不接受目标路径（收到 {key!r}）；路径只来自宿主对话框",
            )
    if os.environ.get("TOXLIB_NO_DIALOG"):
        raise ApiError("E_DIALOG_UNAVAILABLE", "另存为对话框已被禁用（TOXLIB_NO_DIALOG）")
    filetypes = None
    if payload.get("filetypes") is not None:
        filetypes = _dialog_filetypes(payload)
    dialog, _reveal = get_host()
    try:
        selected = dialog.save_file(
            suggested_name=str(payload.get("suggested_name") or ""),
            initial=payload.get("initial"),
            filetypes=filetypes,
            title=str(payload.get("title") or "另存为"),
        )
    except DialogUnavailable as exc:
        raise ApiError("E_DIALOG_UNAVAILABLE", str(exc)) from None
    except Exception as exc:
        raise ApiError("E_DIALOG_UNAVAILABLE", f"另存为对话框不可用：{exc}") from None
    if not selected:
        return {"path": None, "token": None, "cancelled": True}, []
    return {
        "path": selected,
        "token": _mint_save_token(selected, "save"),
        "cancelled": False,
    }, []


def project_open(payload: dict) -> tuple[Any, list]:
    """切换当前项目并写入最近列表（13 §3 · b-379）。"""
    raw = payload.get("path")
    if not raw:
        raise ApiError("E_USAGE", "打开项目需要 path")
    data, warnings = project_info(str(raw))
    root = Path(data["root"])
    # b-435：撤销栈是**会话级**——每次打开项目清空该项目全部实验的旧快照，
    # 避免 Ctrl+Z 回退到上一次会话；同项目内切换实验不清空。
    design_undo_store.clear_project(root)
    # b-902：板级撤销栈同样是会话级，与设计态分开清。
    plate_undo_store.clear_project(root)
    set_current_project(root)
    _remember_project(root)
    # b-976：打开过的项目进注册表（多项目树的数据源）。
    _register_project(root)
    design_events.emit(design_events.PROJECT_OPENED, {"project": str(root)})
    return data, warnings


def project_close() -> tuple[Any, list]:
    set_current_project(None)
    return {"closed": True}, []


def _check_plate_or_raise(plate: Plate) -> None:
    """保存 / 赋组前的板完整性检查（b-401：前缀位数、逐位注释长度也在这里拦）。"""
    plate.normalize_segments()
    issues = validate_plate(plate)
    if issues:
        raise ApiError(
            "E_BOARD_INTEGRITY",
            "; ".join(issue.message for issue in issues),
            details={"issues": [issue.to_dict() for issue in issues]},
        )


def _check_duplicate_aliases_or_raise(
    plate: Plate, *, action: str = "保存板", hint: str = "先给重名的组改名，再保存板"
) -> None:
    """用板动作前拦组别名重名（b-893 保存板 / b-900 导入与导出）。

    「复制套用」允许临时同名（``allow_duplicate_alias`` 跳过保存路径的检查）；
    保存 / 导入 / 导出时一旦重名即阻断，并列出冲突的别名与组。
    检查本体在 ``core.design.validation.duplicate_alias_blocker``（CLI 共用）。

    **只在把板变成交付物的动作上调用**；``board_data`` 等只读显示路径不调用，
    否则用户打不开重名板、无法改名（死锁）。
    """
    blocker = duplicate_alias_blocker(plate)
    if blocker is None:
        return
    raise ApiError(
        "E_ALIAS_DUPLICATE",
        f"{action}被阻断：" + blocker["message"],
        hint=hint,
        details={"aliases": blocker["aliases"], "groups": blocker["groups"]},
    )


def _check_duplicate_alias_regressions_or_raise(
    baseline: Optional[Plate],
    plate: Plate,
    *,
    action: str = "保存板",
) -> None:
    """保存板时的**增量**重名判定（b-904，替代保存路径上的整板重名检查）。

    只在本次操作新增重名或增加某别名的重名组数时阻断；改名把重名减少、或只改
    孔类型维持既有重名数时放行——否则存量重名板上的用户改不了名（死锁）。
    导入 / 导出 / qPCR 等「用板时」动作仍走 ``_check_duplicate_aliases_or_raise``。
    """
    regressions = duplicate_alias_regressions(baseline, plate)
    if not regressions:
        return
    parts = [
        f"组别名 {item['alias']!r} 的重名从 {item['before']} 组变为 {item['after']} 组"
        for item in regressions
    ]
    raise ApiError(
        "E_ALIAS_DUPLICATE",
        f"{action}被阻断：本次操作让重名变多——" + "；".join(parts),
        hint="本次操作新增了重名组；改成唯一别名，或先把重名改少再保存",
        details={
            "aliases": [item["alias"] for item in regressions],
            "groups": sorted({gid for item in regressions for gid in item["groups"]}),
            "regressions": regressions,
        },
    )


def plate_assign(payload: dict) -> tuple[Any, list]:
    exp_id = payload.get("exp")
    group_id = payload.get("group_id") or payload.get("group")
    if not exp_id or not group_id:
        raise ApiError("E_USAGE", "plate assign 需要 exp 与 group_id")
    wells = _parse_wells(payload.get("wells"))
    on_conflict = payload.get("on_conflict") or "ask"
    with _write_session(payload.get("path")) as (root, store):
        project = store.load()
        experiment, entry, path = _find_experiment(root, project, exp_id)
        _persist_legacy(store, experiment)
        plate_id = payload.get("plate") or (
            experiment.plate_ids[0] if experiment.plate_ids else "plate-1"
        )
        plate, _target = _plate_for(store, experiment, plate_id)
        if plate_id not in experiment.plate_ids:
            experiment.plate_ids.append(plate_id)
        baseline_plate = copy.deepcopy(plate)
        try:
            result = assign_group(
                plate,
                group_id,
                wells,
                name=payload.get("name") or payload.get("alias"),
                type=payload.get("type"),
                dilution=_optional_number(payload.get("dilution")),
                direction=payload.get("direction"),
                color=payload.get("color"),
                alias=payload.get("alias"),
                bio_repeats=_optional_int(payload.get("bio_repeats", payload.get("bio"))),
                tech_repeats=_optional_int(payload.get("tech_repeats", payload.get("tech"))),
                order_within_group=payload.get(
                    "order_within_group", payload.get("order")
                ),
                on_conflict=on_conflict,
            )
        except RepeatConflictError as exc:
            raise ApiError("E_USAGE", str(exc)) from None
        except ValueError as exc:
            raise ApiError("E_CALC_INVALID", str(exc)) from None
        if result.invalid_wells:
            raise ApiError(
                "E_BOARD_INTEGRITY",
                f"非法孔位：{', '.join(result.invalid_wells)}",
                details={"wells": result.invalid_wells},
            )
        if on_conflict == "ask" and result.conflicts:
            raise ApiError(
                "E_GROUP_OVERLAP",
                "目标孔已被其它组占用：" + ", ".join(c.well for c in result.conflicts),
                hint="选择覆盖 / 跳过，或换一组孔",
                details={
                    "wells": [c.well for c in result.conflicts],
                    "groups": sorted({c.group_id for c in result.conflicts}),
                },
            )
        legacy = getattr(experiment, "legacy_plate", None)
        if legacy is plate:
            experiment.legacy_plate = None
        _check_plate_or_raise(plate)
        known = {item.id for item in store.list_plates()} | {plate.id}
        issues = validate_experiment(experiment, filename=entry.file, known_plate_ids=known)
        if issues:
            raise ApiError(
                "E_BOARD_INTEGRITY",
                "; ".join(issue.message for issue in issues),
                details={"issues": [issue.to_dict() for issue in issues]},
            )
        if not payload.get("allow_duplicate_alias"):
            _check_duplicate_alias_regressions_or_raise(baseline_plate, plate)
        store.save_plate(plate)
        backup_before_overwrite(path, root)
        write_json_atomic(path, experiment.to_dict())
        group = plate.group_by_id(group_id)
        data = {
            "exp_id": exp_id,
            "plate": plate.id,
            "group": group_id,
            "assigned": result.assigned,
            "replicate_count": len(result.assigned),
            "direction": group.direction if group is not None else None,
            "written": True,
        }
        return data, []


def plate_generate_group(payload: dict) -> tuple[Any, list]:
    """按「组别名 + 生物学重复数 + 技术重复数 + 方向 + 组内先变哪个」生成两层组（b-384）。

    选区孔数必须等于 ``bio × tech``；铺满后每孔得到 ``(bio_index, tech_index)``，
    显示名 ``alias-bio-tech``（如 BC-1-1）。
    """
    exp_id = payload.get("exp")
    alias = str(payload.get("alias") or payload.get("name") or "").strip()
    group_id = payload.get("group_id") or payload.get("group") or alias
    if not exp_id or not alias or not group_id:
        raise ApiError("E_USAGE", "生成组需要 exp 与组别名")
    bio = _optional_int(payload.get("bio_repeats", payload.get("bio")))
    tech = _optional_int(payload.get("tech_repeats", payload.get("tech")))
    if bio is None or bio < 1 or tech is None or tech < 1:
        raise ApiError("E_USAGE", "生物学重复数和技术重复数都必须是正整数")
    order = payload.get("order_within_group", payload.get("order")) or "tech_first"
    if order not in ("tech_first", "bio_first"):
        raise ApiError("E_USAGE", "组内先变哪个必须是技术重复先变或生物学重复先变")
    wells = _parse_wells(payload.get("wells"))
    need = bio * tech
    if len(wells) != need:
        raise ApiError(
            "E_CALC_INVALID",
            f"当前选中 {len(wells)} 孔，需要 {need} 孔（生物学重复 {bio} × 技术重复 {tech}）",
        )
    on_conflict = payload.get("on_conflict") or "ask"
    with _write_session(payload.get("path")) as (root, store):
        project = store.load()
        experiment, entry, path = _find_experiment(root, project, exp_id)
        _persist_legacy(store, experiment)
        plate_id = payload.get("plate") or (
            experiment.plate_ids[0] if experiment.plate_ids else "plate-1"
        )
        plate, _target = _plate_for(store, experiment, plate_id)
        if plate_id not in experiment.plate_ids:
            experiment.plate_ids.append(plate_id)
        baseline_plate = copy.deepcopy(plate)
        try:
            result = assign_group(
                plate,
                str(group_id),
                wells,
                name=alias,
                type=payload.get("type") or "样品",
                dilution=_optional_number(payload.get("dilution")),
                direction=payload.get("direction"),
                color=payload.get("color"),
                alias=alias,
                bio_repeats=bio,
                tech_repeats=tech,
                order_within_group=order,
                on_conflict=on_conflict,
            )
        except RepeatConflictError as exc:
            raise ApiError("E_USAGE", str(exc)) from None
        except ValueError as exc:
            raise ApiError("E_CALC_INVALID", str(exc)) from None
        if result.invalid_wells:
            raise ApiError(
                "E_BOARD_INTEGRITY",
                f"非法孔位：{', '.join(result.invalid_wells)}",
                details={"wells": result.invalid_wells},
            )
        if on_conflict == "ask" and result.conflicts:
            raise ApiError(
                "E_GROUP_OVERLAP",
                "目标孔已被其它组占用：" + ", ".join(c.well for c in result.conflicts),
                hint="选择覆盖 / 跳过，或换一组孔",
                details={
                    "wells": [c.well for c in result.conflicts],
                    "groups": sorted({c.group_id for c in result.conflicts}),
                },
            )
        legacy = getattr(experiment, "legacy_plate", None)
        if legacy is plate:
            experiment.legacy_plate = None
        _check_plate_or_raise(plate)
        known = {item.id for item in store.list_plates()} | {plate.id}
        issues = validate_experiment(experiment, filename=entry.file, known_plate_ids=known)
        if issues:
            raise ApiError(
                "E_BOARD_INTEGRITY",
                "; ".join(issue.message for issue in issues),
                details={"issues": [issue.to_dict() for issue in issues]},
            )
        if not payload.get("allow_duplicate_alias"):
            _check_duplicate_alias_regressions_or_raise(baseline_plate, plate)
        store.save_plate(plate)
        backup_before_overwrite(path, root)
        write_json_atomic(path, experiment.to_dict())
        group = plate.group_by_id(str(group_id))
        roles = group_roles(group) if group is not None else None
        data = {
            "exp_id": exp_id,
            "plate": plate.id,
            "group": group_id,
            "assigned": result.assigned,
            "replicate_count": len(result.assigned),
            "direction": group.direction if group is not None else None,
            "alias": group.display_alias if group is not None else alias,
            "bio_repeats": bio,
            "tech_repeats": tech,
            "order_within_group": order,
            "roles": {
                well: {"bio": pair[0], "tech": pair[1]}
                for well, pair in (roles or {}).items()
            },
            "written": True,
        }
        return data, []


def plate_batch_alias(payload: dict) -> tuple[Any, list]:
    """b-944：一次写会话内批量改组别前缀（逐位统一编辑的写回端点）。

    每组必须带**完整** ``wells``（= 该组当前全部成员）。这是硬约束：``assign_group``
    的「选区即组成员集合」语义会把不在本次 wells 里的旧成员释放掉（place.py:100），
    传选区子集会静默删孔。所有组的校验在写盘前完成——任一组不合法即整批不写。
    """
    exp_id = payload.get("exp")
    raw_groups = payload.get("groups")
    if not exp_id or not isinstance(raw_groups, list) or not raw_groups:
        raise ApiError("E_USAGE", "批量改组需要 exp 与 groups 数组")
    if len(raw_groups) > 96:
        raise ApiError("E_USAGE", "一次改组的组数过多")
    with _write_session(payload.get("path")) as (root, store):
        project = store.load()
        experiment, entry, path = _find_experiment(root, project, exp_id)
        _persist_legacy(store, experiment)
        plate_id = payload.get("plate") or (
            experiment.plate_ids[0] if experiment.plate_ids else "plate-1"
        )
        plate, _target = _plate_for(store, experiment, plate_id)
        if plate_id not in experiment.plate_ids:
            experiment.plate_ids.append(plate_id)
        baseline_plate = copy.deepcopy(plate)
        expected_segments = baseline_plate.prefix_segment_count()
        if expected_segments < 1:
            raise ApiError("E_USAGE", "本板没有可编辑的前缀位")
        seen: set[str] = set()
        updated: list[dict[str, Any]] = []
        for index, item in enumerate(raw_groups):
            if not isinstance(item, dict):
                raise ApiError("E_USAGE", f"groups[{index}] 必须是对象")
            group_id = str(item.get("group_id") or item.get("group") or "").strip()
            alias = str(item.get("alias") or item.get("name") or "").strip()
            if not group_id or not alias:
                raise ApiError("E_USAGE", f"groups[{index}] 需要 group_id 与 alias")
            if group_id in seen:
                raise ApiError("E_USAGE", f"组 {group_id!r} 重复出现在本次改动里")
            seen.add(group_id)
            group = plate.group_by_id(group_id)
            if group is None:
                raise ApiError("E_USAGE", f"组不存在：{group_id}")
            wells = _parse_wells(item.get("wells"))
            if set(wells) != set(group.members):
                raise ApiError(
                    "E_USAGE",
                    f"组 {group_id!r} 的 wells 必须是完整成员（是选区子集会释放未选中的孔）",
                    details={"group_id": group_id, "members": list(group.members)},
                )
            errors = alias_errors(alias, expected_segments)
            if errors:
                raise ApiError(
                    "E_ALIAS_FORMAT",
                    "；".join(errors),
                    details={"group_id": group_id, "alias": alias},
                )
            try:
                result = assign_group(
                    plate,
                    group_id,
                    wells,
                    # b-1643：保存逐位前缀不覆盖既有组 name；仅 name 缺失时用 alias 兜底
                    name=group.name or alias,
                    type=item.get("type") or group.type,
                    dilution=(
                        _optional_number(item.get("dilution"))
                        if "dilution" in item
                        else group.dilution
                    ),
                    direction=group.direction,
                    alias=alias,
                    bio_repeats=group.bio_repeats,
                    tech_repeats=group.tech_repeats,
                    order_within_group=group.order_within_group,
                    on_conflict="ask",
                )
            except ValueError as exc:
                raise ApiError("E_CALC_INVALID", str(exc)) from None
            if result.invalid_wells:
                raise ApiError(
                    "E_BOARD_INTEGRITY",
                    f"非法孔位：{', '.join(result.invalid_wells)}",
                    details={"wells": result.invalid_wells},
                )
            if result.conflicts:
                raise ApiError(
                    "E_GROUP_OVERLAP",
                    "目标孔已被其它组占用：" + ", ".join(c.well for c in result.conflicts),
                    details={
                        "wells": [c.well for c in result.conflicts],
                        "groups": sorted({c.group_id for c in result.conflicts}),
                    },
                )
            updated.append(
                {
                    "group_id": group_id,
                    "alias": alias,
                    "members": list(result.assigned),
                    "replicate_count": len(result.assigned),
                }
            )
        legacy = getattr(experiment, "legacy_plate", None)
        if legacy is plate:
            experiment.legacy_plate = None
        _check_plate_or_raise(plate)
        known = {item.id for item in store.list_plates()} | {plate.id}
        issues = validate_experiment(experiment, filename=entry.file, known_plate_ids=known)
        if issues:
            raise ApiError(
                "E_BOARD_INTEGRITY",
                "; ".join(issue.message for issue in issues),
                details={"issues": [issue.to_dict() for issue in issues]},
            )
        _check_duplicate_alias_regressions_or_raise(baseline_plate, plate)
        store.save_plate(plate)
        backup_before_overwrite(path, root)
        write_json_atomic(path, experiment.to_dict())
        return (
            {
                "exp_id": exp_id,
                "plate": plate.id,
                "groups": updated,
                "written": True,
            },
            [],
        )


def plate_sync_design(payload: dict) -> tuple[Any, list]:
    """b-406：把板组同步为当前实验设计（用户点「同步板组」才执行）。

    沿用板编辑器的赋组 / 生成组实现：清空该板既有组与孔，再按设计组逐组
    ``auto_fill``（每组 n × 技术重复个孔）。不自动触发，写回设计时只给警告。
    """
    exp_id = payload.get("exp") or payload.get("exp_id")
    if not exp_id:
        raise ApiError("E_USAGE", "同步板组需要 exp")
    with _write_session(payload.get("path")) as (root, store):
        project = store.load()
        experiment, entry, exp_path = _find_experiment(root, project, exp_id)
        # b-1092：板同步经 design.read 服务取设计组 / 重复数快照。
        snapshot = get_service(DESIGN_READ).snapshot_from_experiment(experiment)
        groups_snapshot = snapshot.get("groups") or []
        if not groups_snapshot:
            raise ApiError("E_USAGE", "实验还没有设计组，先写回实验设计")
        replicates = snapshot.get("replicates") or {}
        tech = int(replicates.get("technical") or 1)
        # b-627：孔数按「生物学重复数 × 技术重复数」；组内动物数不决定孔数。
        bio = max(1, int(replicates.get("biological") or 1))
        plate_id = payload.get("plate") or (
            experiment.plate_ids[0] if experiment.plate_ids else None
        )
        if not plate_id:
            raise ApiError("E_USAGE", "实验还没有挂板，先新建并挂接一块板")
        plate, target = _plate_for(store, experiment, plate_id)
        plate.groups = []
        plate.wells = []
        specs = [
            AutoFillSpec(
                id=str(group.get("id")),
                name=str(group.get("label") or group.get("id")),
                type="样品",
                replicate_count=bio * tech,
                direction="row_major",
                design_group_id=str(group.get("id")),
            )
            for group in groups_snapshot
        ]
        result = auto_fill(plate, specs)
        if result.unfilled:
            raise ApiError(
                "E_CALC_INVALID",
                "板放不下全部设计组：" + "、".join(result.unfilled),
                hint="减少每组重复数，或再挂一块板",
            )
        legacy = getattr(experiment, "legacy_plate", None)
        if legacy is plate:
            experiment.legacy_plate = None
        _check_plate_or_raise(plate)
        store.save_plate(plate)
        backup_before_overwrite(exp_path, root)
        write_json_atomic(exp_path, experiment.to_dict())
        return {
            "exp_id": exp_id,
            "plate": plate.id,
            "groups": [
                {
                    "id": group.id,
                    "name": group.name,
                    "wells": list(group.members),
                    "replicate_count": group.replicate_count,
                }
                for group in plate.groups
            ],
            "written": True,
        }, []


def plate_segment_notes(payload: dict) -> tuple[Any, list]:
    """保存板级逐位注释（b-401）：``segment_notes`` 长度 = 前缀位数。

    最后两位（生物学 / 技术重复）由系统固定，不在 ``notes`` 里；这里只收用户可编辑的前缀段。
    """
    plate_id = payload.get("plate")
    if not plate_id:
        raise ApiError("E_USAGE", "保存板注释需要 plate 参数")
    raw_notes = payload.get("notes")
    if not isinstance(raw_notes, list):
        raise ApiError("E_USAGE", "notes 必须是字符串数组")
    with _write_session(payload.get("path")) as (_root, store):
        try:
            plate = store.load_plate(plate_id)
        except NotFound:
            raise ApiError("E_PLATE_NOT_FOUND", f"板不存在：{plate_id}") from None
        count = _optional_int(payload.get("segment_count"))
        if count is None:
            count = plate.prefix_segment_count()
        if count is None or count < 1:
            raise ApiError(
                "E_USAGE",
                "先给板上的组填一个带 “-” 的前缀，或显式给位数（segment_count）",
            )
        notes = [str(note) for note in raw_notes][:count]
        plate.segment_notes = notes + [""] * (count - len(notes))
        plate.segment_count = count
        issues = validate_plate(plate)
        if issues:
            raise ApiError(
                "E_BOARD_INTEGRITY",
                "; ".join(issue.message for issue in issues),
                details={"issues": [issue.to_dict() for issue in issues]},
            )
        store.save_plate(plate)
        return (
            {
                "plate": plate.id,
                "segment_count": plate.segment_count,
                "segment_notes": list(plate.segment_notes or []),
                "auto_segment_names": list(AUTO_SEGMENT_NAMES),
                "written": True,
            },
            [],
        )


def plate_labels(path: Optional[str], plate_id: Optional[str]) -> tuple[Any, list]:
    """板标签映射（b-401）：供 GUI 下载 / 下游脚本读取，与导出同源。"""
    if not plate_id:
        raise ApiError("E_USAGE", "缺少 plate 参数")
    with _read_session(path) as (_root, store):
        try:
            plate = store.load_plate(plate_id)
        except NotFound:
            raise ApiError("E_PLATE_NOT_FOUND", f"板不存在：{plate_id}") from None
        return build_label_map(plate), []


def experiment_create(payload: dict) -> tuple[Any, list]:
    """新建实验（语义对齐 ``toxlib experiment init``）。

    b-387：入参用 ``goal`` + ``selected``；同时兼容 ``purpose`` / ``assays`` /
    旧 ``type``（deprecated）。旧 type 自动映射为 purpose + 指标。
    """
    exp_id = payload.get("exp") or payload.get("exp_id")
    raw_purpose = payload.get("purpose") or payload.get("goal")
    raw_type = payload.get("type")
    source = raw_purpose or raw_type
    if not exp_id or not source:
        raise ApiError("E_USAGE", "新建实验需要 exp 与 purpose（旧 type 亦可）")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", str(exp_id)):
        raise ApiError(
            "E_USAGE",
            f"非法实验编号：{exp_id!r}",
            hint="只用字母、数字、下划线、点、连字符，且以字母或数字开头",
        )
    raw_assays = payload.get("assays", payload.get("selected"))
    if isinstance(raw_assays, str):
        selected: list[str] | None = [item.strip() for item in raw_assays.split(",") if item.strip()]
    elif isinstance(raw_assays, (list, tuple)):
        selected = [str(item) for item in raw_assays]
    else:
        selected = None
    try:
        purpose, assays = resolve_input(source, selected)
    except ValueError as exc:
        raise ApiError("E_TYPE_UNKNOWN", str(exc)) from None
    legacy_type = raw_type if is_legacy_type(raw_type) else None
    title = payload.get("title")
    with _write_session(payload.get("path")) as (root, store):
        project = store.load()
        if any(entry.exp_id == exp_id for entry in project.study.experiments):
            raise ApiError("E_EXP_EXISTS", f"实验已存在：{exp_id}", hint="换一个实验编号")
        rel = f"experiments/{exp_id}.toxj"
        target = resolve_inside(root, rel)
        if target.exists():
            raise ApiError("E_EXP_EXISTS", f"实验文件已存在：{rel}", hint="换一个实验编号")
        experiment = Experiment(
            exp_id=exp_id,
            type=legacy_type or purpose,
            purpose=purpose,
            assays=assays,
            title=title,
            design=Design(
                groups=[DesignGroup(id="G1", label="默认组", animals_per_group=3, role="test")],
                n_per_group=3,
                replicates=Replicates(biological=3, technical=3),
                phase=payload.get("phase") or None,
            ),
        )
        issues = validate_experiment(experiment, filename=target.name)
        if issues:
            raise ApiError(
                "E_SCHEMA_INVALID",
                "; ".join(issue.message for issue in issues),
                details={"issues": [issue.to_dict() for issue in issues]},
            )
        write_json_atomic(target, experiment.to_dict())
        project.study.experiments.append(
            ExperimentIndex(exp_id=exp_id, type=purpose, file=rel, title=title)
        )
        store.save(project)
        return {
            "exp_id": exp_id,
            "purpose": purpose,
            "assays": list(assays),
            "legacy_type": legacy_type,
            "file": rel,
            "title": title,
            "phase": payload.get("phase") or None,
        }, []


_DESIGN_ROLES = ("control", "test")


def _positive_int(value: Any, field: str) -> int:
    """设计编辑入参：必须是正整数（不接受 bool / 浮点 / 字符串）。"""
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ApiError(
            "E_SCHEMA_INVALID",
            f"{field} 必须是正整数",
            details={"field": field},
        )
    return value


def _reagent_refs_from_payload(
    payload: dict, key: str, fallback: Any
) -> Optional[list[ReagentRef]]:
    """试剂引用（b-762）：**缺键保留旧值，空值清空**——没提交 ``reagent_refs`` 的
    编辑器（如急性视图）不能把另一个编辑器写过的引用抹掉。

    元素接受对象（``id`` + 快照字段）或裸 id 字符串；``id`` 必填。
    """
    if key not in payload:
        return list(fallback) if fallback else None
    raw = payload.get(key)
    if raw in (None, ""):
        return None
    if not isinstance(raw, (list, tuple)):
        raise ApiError("E_SCHEMA_INVALID", f"{key} 必须是数组")
    refs: list[ReagentRef] = []
    for index, item in enumerate(raw):
        if isinstance(item, str):
            if not item.strip():
                raise ApiError("E_SCHEMA_INVALID", f"{key}[{index}] 缺少试剂 id")
            refs.append(ReagentRef(id=item.strip()))
            continue
        if not isinstance(item, dict):
            raise ApiError("E_SCHEMA_INVALID", f"{key}[{index}] 必须是对象")
        ref = ReagentRef.from_dict(item)
        if not isinstance(ref.id, str) or not ref.id.strip():
            raise ApiError("E_SCHEMA_INVALID", f"{key}[{index}] 缺少试剂 id")
        ref.id = ref.id.strip()
        refs.append(ref)
    return refs or None


def _design_group_from_payload(
    item: Any,
    index: int,
    biological: int,
    old_groups: Optional[dict[str, DesignGroup]] = None,
) -> DesignGroup:
    """把设计编辑器的单行输入转成 ``DesignGroup``；字段缺失时给安全默认。

    ``old_groups`` 是 ``{组 id: 旧 DesignGroup}``：提交里没有 ``reagent_refs`` 时按组 id
    回落到旧值（b-762），否则没提交该字段的编辑器会把已有引用静默抹掉。新组无旧值 → 空。
    """
    if not isinstance(item, dict):
        raise ApiError("E_SCHEMA_INVALID", f"设计组 {index + 1} 必须是对象")
    group_id = item.get("id")
    if not group_id:
        raise ApiError("E_SCHEMA_INVALID", f"设计组 {index + 1} 缺少 id")
    if any(ch.isspace() for ch in str(group_id)):
        # b-825：分析按显示名的前导组编号归并，id 含空白会误并，写入即拒。
        raise ApiError(
            "E_SCHEMA_INVALID",
            f"设计组 id {group_id!r} 不能含空格等空白字符",
            details={"field": "id"},
        )
    # b-825：组标签可留空——留空即空串（记录列退回只用组编号），不再自动命名「组 N」。
    label = item.get("label") or ""
    # b-627：读写 ``animals_per_group``（组内动物数）；旧客户端/旧文件的 ``n``
    # 作为兼容别名读入。缺省取生物学重复数。
    raw_animals = item.get("animals_per_group", item.get("n", biological))
    animals_per_group = _positive_int(
        raw_animals, f"design.groups[{index}].animals_per_group"
    )
    role = item.get("role") or "test"
    if role not in _DESIGN_ROLES:
        raise ApiError(
            "E_SCHEMA_INVALID",
            f"设计组 {group_id} 的 role={role!r} 必须是 control / test",
        )
    dose = item.get("dose")
    if dose is not None and (
        isinstance(dose, bool) or not isinstance(dose, (int, float))
    ):
        raise ApiError(
            "E_SCHEMA_INVALID",
            f"设计组 {group_id} 的剂量必须是数字或留空",
        )
    dose_unit = item.get("dose_unit")
    if dose_unit in ("", None):
        dose_unit = None
    elif not isinstance(dose_unit, str):
        raise ApiError("E_SCHEMA_INVALID", f"设计组 {group_id} 的剂量单位必须是文本")
    control_type = item.get("control_type")
    if control_type in ("", None):
        control_type = None
    elif control_type not in ("blank", "solvent"):
        raise ApiError(
            "E_SCHEMA_INVALID",
            f"设计组 {group_id} 的对照类型必须是 blank / solvent 或留空",
        )
    uses_vehicle = bool(item.get("uses_vehicle", False))
    vehicle_concentration = item.get("vehicle_concentration")
    if vehicle_concentration is not None and (
        isinstance(vehicle_concentration, bool)
        or not isinstance(vehicle_concentration, (int, float))
    ):
        raise ApiError("E_SCHEMA_INVALID", f"设计组 {group_id} 的助溶剂浓度必须是数字或留空")
    vehicle_unit = item.get("vehicle_unit")
    if vehicle_unit in ("", None):
        vehicle_unit = None
    elif not isinstance(vehicle_unit, str):
        raise ApiError("E_SCHEMA_INVALID", f"设计组 {group_id} 的助溶剂单位必须是文本")
    # b-762（A6）：组级试剂引用；提交里没给就按组 id 回落旧值，别让另一个编辑器抹掉。
    prior = (old_groups or {}).get(str(group_id))
    reagent_refs = _reagent_refs_from_payload(
        item,
        "reagent_refs",
        getattr(prior, "reagent_refs", None) if prior is not None else None,
    )
    return DesignGroup(
        id=str(group_id),
        label=str(label),
        animals_per_group=animals_per_group,
        role=str(role),
        dose=dose,
        dose_unit=dose_unit,
        control_type=control_type,
        uses_vehicle=uses_vehicle,
        vehicle_concentration=vehicle_concentration,
        vehicle_unit=vehicle_unit,
        reagent_refs=reagent_refs or [],
    )


def _synchronise_groups(
    existing: list[DesignGroup], treatnum: int, biological: int
) -> list[DesignGroup]:
    """按处理数同步设计组：保留前 N 组、不足则补 ``G<n>`` 新组。

    b-627：已有组的「组内动物数」原样保留（与生物学重复数互不联动）；
    只有新建组默认取生物学重复数。
    """
    groups = list(existing[:treatnum])
    used = {group.id for group in groups}
    index = 1
    while len(groups) < treatnum:
        while f"G{index}" in used:
            index += 1
        groups.append(
            DesignGroup(
                id=f"G{index}",
                # b-825：新组不再自动叫「组 N」；留空由记录列退回只用组编号。
                label="",
                animals_per_group=biological,
                role="test",
            )
        )
        used.add(f"G{index}")
    return groups


def _plate_group_units(group) -> int:
    """板组的「实验单元数」：优先 bio_repeats（两层组），旧组退回孔数。"""
    bio = getattr(group, "bio_repeats", None)
    try:
        value = int(bio) if bio is not None else len(getattr(group, "members", []) or [])
    except (TypeError, ValueError):
        value = len(getattr(group, "members", []) or [])
    return value


def _plate_design_mismatches(store, experiment, design) -> list[dict[str, Any]]:
    """b-406：写回设计后比较已挂板的组与设计，不一致就返回警告明细（不改板）。"""
    if design is None or not design.groups:
        return []
    # b-627：设计侧实验单元数 = 组数 × 生物学重复数；组内动物数不参与。
    unit_count = _design_bio(design)
    design_counts = [unit_count for _ in design.groups]
    design_units = sum(design_counts) if unit_count is not None else 0
    mismatches: list[dict[str, Any]] = []
    for plate_id in experiment.plate_ids:
        try:
            plate = store.load_plate(plate_id)
        except NotFound:
            continue
        plate_groups = list(getattr(plate, "groups", []) or [])
        if not plate_groups:
            continue
        plate_units = sum(_plate_group_units(group) for group in plate_groups)
        plate_wells = sum(len(getattr(group, "members", []) or []) for group in plate_groups)
        plate_counts = [_plate_group_units(group) for group in plate_groups]
        if len(plate_groups) == len(design.groups) and plate_units == design_units:
            continue
        bio = getattr(getattr(design, "replicates", None), "biological", None)
        tech = getattr(getattr(design, "replicates", None), "technical", None)
        message = (
            f"实验设计已更新为 {len(design.groups)} 组 × 生物学重复 {bio or '—'}"
            f" = {design_units} 个实验单元，但板 {plate_id} 仍是 {len(plate_groups)} 组"
            f" × 合计 {plate_units} 个实验单元（{plate_wells} 孔）；"
            "板组没有自动同步，请确认后点「同步板组」。"
        )
        mismatches.append(
            {
                "code": "W_PLATE_DESIGN_MISMATCH",
                "message": message,
                "plate": plate_id,
                "design_group_count": len(design.groups),
                "design_units": design_units,
                "design_counts": design_counts,
                "plate_group_count": len(plate_groups),
                "plate_units": plate_units,
                "plate_wells": plate_wells,
                "plate_counts": plate_counts,
                "biological": bio,
                "technical": tech,
            }
        )
    return mismatches


def _design_text(payload: dict, key: str, fallback: Optional[str]) -> Optional[str]:
    """设计里的可空文本字段：缺键保留旧值，空串归一为 None。"""
    if key not in payload:
        return fallback
    value = payload.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ApiError("E_SCHEMA_INVALID", f"{key} 必须是文本或留空")
    value = value.strip()
    return value or None


def _design_number(payload: dict, key: str, fallback: Optional[float]) -> Optional[float]:
    if key not in payload:
        return fallback
    return _optional_float(payload, key)


def _design_optional_positive_int(
    payload: dict, key: str, fallback: Optional[int]
) -> Optional[int]:
    """可空正整数：缺键保留旧值，空值清空。"""
    if key not in payload:
        return fallback
    value = payload.get(key)
    if value in (None, ""):
        return None
    return _positive_int(value, key)


def _enabled_rules_from_payload(
    payload: dict, fallback: Optional[list[str]]
) -> Optional[list[str]]:
    """实验级启用的判据编号：缺键保留旧值，空值清空。"""
    if "acute_enabled_rules" not in payload:
        return fallback
    raw = payload.get("acute_enabled_rules")
    if raw in (None, ""):
        return None
    if not isinstance(raw, (list, tuple)):
        raise ApiError("E_SCHEMA_INVALID", "acute_enabled_rules 必须是数组")
    rules: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            raise ApiError("E_SCHEMA_INVALID", "acute_enabled_rules 的每一项必须是非空字符串")
        rules.append(item.strip())
    rules = migrate_rule_ids(rules)
    return rules or None


def _acute_not_applicable_rules() -> list[str]:
    """全局设置里的「默认不适用」集合；读不到时回落到核心默认。"""
    try:
        acute = settings_store.load_settings()["settings"].get("acute") or {}
        rules = acute.get("not_applicable_rules")
    except Exception:
        rules = None
    if not isinstance(rules, list):
        return list(DEFAULT_NOT_APPLICABLE)
    return [item for item in rules if isinstance(item, str)]


def _observation_from_payload(
    payload: dict, fallback: Optional[list[str]]
) -> Optional[list[str]]:
    """观察指标：接受数组或自由填写文本（逗号 / 分号 / 换行分隔）。"""
    if "observation" not in payload:
        return fallback
    value = payload.get("observation")
    if value is None:
        return None
    if isinstance(value, str):
        items = [item.strip() for item in re.split(r"[,，、;；\n]", value) if item.strip()]
    elif isinstance(value, (list, tuple)):
        items = [str(item).strip() for item in value if str(item).strip()]
    else:
        raise ApiError("E_SCHEMA_INVALID", "observation 必须是数组或文本")
    return items or None


def _vehicle_from_payload(payload: dict, fallback: Any) -> Optional[Vehicle]:
    """顶层助溶剂：缺键保留旧值；空对象 / null 表示清空。"""
    if "vehicle" not in payload:
        return fallback
    raw = payload.get("vehicle")
    if raw in (None, "", {}):
        return None
    if not isinstance(raw, dict):
        raise ApiError("E_SCHEMA_INVALID", "vehicle 必须是对象或留空")
    name = str(raw.get("name") or "").strip()
    concentration = raw.get("concentration")
    if concentration in ("", None):
        concentration = None
    elif isinstance(concentration, bool) or not isinstance(concentration, (int, float)):
        raise ApiError("E_SCHEMA_INVALID", "助溶剂浓度必须是数字或留空")
    return Vehicle(
        name=name,
        entity_id=raw.get("entity_id") or None,
        concentration=concentration,
        unit=raw.get("unit") or None,
        source=raw.get("source") or "manual",
    )


def _overrides_from_payload(payload: dict, fallback: dict) -> dict:
    """判据覆盖理由：``{rule_id: 理由}``；缺键保留旧值。"""
    if "acute_overrides" not in payload:
        return dict(fallback or {})
    raw = payload.get("acute_overrides")
    if raw in (None, ""):
        return {}
    if not isinstance(raw, dict):
        raise ApiError("E_SCHEMA_INVALID", "acute_overrides 必须是对象")
    return {str(key): value for key, value in raw.items()}


def _design_lines_from_payload(
    payload: dict, key: str, fallback: Optional[list[str]]
) -> Optional[list[str]]:
    """多行文本设计字段（``protocol``）：接受数组或换行分隔文本；缺键保留旧值。"""
    if key not in payload:
        return fallback
    value = payload.get(key)
    if value is None:
        return None
    if isinstance(value, str):
        items = [line.strip() for line in re.split(r"\r?\n", value) if line.strip()]
    elif isinstance(value, (list, tuple)):
        items = [str(item).strip() for item in value if str(item).strip()]
    else:
        raise ApiError("E_SCHEMA_INVALID", f"{key} 必须是数组或文本")
    return items or None


def _day_list(value: Any, field: str) -> list[int]:
    """整数天列表（b-812）：接受数组或「7、14、28」这类文本；去重升序。

    b-822：文本支持闭区间写法，如 ``1-5``、``1-5, 7-9``、``1 - 5``；区间按
    「起点-终点（含两端）」展开，起点大于终点报 E_SCHEMA_INVALID。

    b-823：展开前先判上限。单个区间与展开后的总项数都最多 ``max_days``（10 年逐日），
    超限抛 E_SCHEMA_INVALID —— 必须在物化之前判，避免 ``1-999999999`` 把内存撑爆。
    """
    # ponytail: 上限写死在函数内，保持该函数可独立抽取（审核脚本按函数源码 exec）。
    max_days = 3660  # 10 年逐日；慢性 90 天、两年致癌 730 天都远低于此。
    if value in (None, ""):
        return []
    if isinstance(value, str):
        # 先收拢区间两侧的空格再切分：否则 "1 - 5" 会被分隔符里的 \s 拆成三段。
        compact = re.sub(r"(?<=\d)\s*-\s*(?=\d)", "-", value)
        parts: list[Any] = [
            part for part in re.split(r"[,，、;；\s]+", compact) if part
        ]
    elif isinstance(value, (list, tuple)):
        parts = list(value)
    else:
        raise ApiError("E_SCHEMA_INVALID", f"{field} 必须是数组或文本")
    days: list[int] = []
    for item in parts:
        text = str(item).strip()
        match = re.fullmatch(r"(\d+)\s*-\s*(\d+)", text)
        if match:
            start, end = int(match.group(1)), int(match.group(2))
            if start > end:
                raise ApiError(
                    "E_SCHEMA_INVALID",
                    f"{field} 的区间起点不能大于终点：{text!r}",
                )
            span = end - start + 1
            if span > max_days:
                raise ApiError(
                    "E_SCHEMA_INVALID",
                    f"{field} 的单个区间最多展开 {max_days} 天：{text!r}",
                )
            if len(days) + span > max_days:
                raise ApiError(
                    "E_SCHEMA_INVALID",
                    f"{field} 展开后最多 {max_days} 个时点：{text!r}",
                )
            days.extend(range(start, end + 1))
            continue
        try:
            day = int(text)
        except (TypeError, ValueError):
            raise ApiError(
                "E_SCHEMA_INVALID", f"{field} 的每一项必须是非负整数天：{item!r}"
            ) from None
        if day < 0:
            raise ApiError(
                "E_SCHEMA_INVALID", f"{field} 的每一项必须是非负整数天：{item!r}"
            )
        if len(days) + 1 > max_days:
            raise ApiError(
                "E_SCHEMA_INVALID",
                f"{field} 展开后最多 {max_days} 个时点：{item!r}",
            )
        days.append(day)
    return sorted(set(days))


def _design_endpoints_from_payload(
    payload: dict, fallback: list
) -> list[DesignEndpoint]:
    """终点清单：缺键保留旧值；空值清空。名称即与记录 ``series`` 对齐的键。"""
    if "endpoints" not in payload:
        return list(fallback or [])
    raw = payload.get("endpoints")
    if raw in (None, ""):
        return []
    if not isinstance(raw, (list, tuple)):
        raise ApiError("E_SCHEMA_INVALID", "endpoints 必须是数组")
    endpoints: list[DesignEndpoint] = []
    for index, item in enumerate(raw, start=1):
        if not isinstance(item, dict):
            raise ApiError("E_SCHEMA_INVALID", f"endpoints[{index}] 必须是对象")
        name = str(item.get("name") or "").strip()
        if not name:
            raise ApiError("E_SCHEMA_INVALID", f"endpoints[{index}].name 不能为空")
        unit = str(item.get("unit") or "").strip() or None
        endpoints.append(
            DesignEndpoint(
                name=name,
                unit=unit,
                timepoints=_day_list(item.get("timepoints"), f"endpoints[{index}].timepoints"),
            )
        )
    return endpoints


def _design_from_payload(
    payload: dict,
    old: Optional[Design],
    groups: list[DesignGroup],
    biological: int,
    technical: int,
) -> Design:
    """把设计编辑器的输入组装成 ``Design``（b-431 起含急性字段）。"""
    old = old or Design()
    extras = dict(old.extras or {})
    overrides = _overrides_from_payload(payload, extras.get("acute_overrides") or {})
    if overrides:
        extras["acute_overrides"] = overrides
    else:
        extras.pop("acute_overrides", None)
    if "observation_timepoints" in payload:
        observation_timepoints = (
            _day_list(payload.get("observation_timepoints"), "observation_timepoints")
            or None
        )
    else:
        observation_timepoints = old.observation_timepoints
    return Design(
        groups=groups,
        n_per_group=biological,
        replicates=Replicates(biological=biological, technical=technical),
        # b-812：protocol 从只读死字段变成可写（数组或换行分隔文本）；缺键回落旧值。
        protocol=_design_lines_from_payload(payload, "protocol", old.protocol),
        # b-762：route 从「只读死字段」变成可写——payload 给了就用，没给回落旧值。
        route=_design_text(payload, "route", old.route),
        # b-812：duration_days 同样打通写路径——慢性「周期表达」依赖它。
        duration_days=_design_number(payload, "duration_days", old.duration_days),
        observation=_observation_from_payload(payload, old.observation),
        phase=_design_text(payload, "phase", old.phase),
        observation_hours=_design_number(payload, "observation_hours", old.observation_hours),
        vehicle=_vehicle_from_payload(payload, old.vehicle),
        exposure_mode=_design_text(payload, "exposure_mode", old.exposure_mode),
        renewal_frequency=_design_text(
            payload, "renewal_frequency", old.renewal_frequency
        ),
        animals_per_unit=_design_optional_positive_int(
            payload, "animals_per_unit", old.animals_per_unit
        ),
        # 慢性设计（b-812）：周期 / 给药频率 / 观察时点 / 终点；缺键一律回落旧值。
        period=_design_text(payload, "period", old.period),
        dosing_frequency=_design_text(
            payload, "dosing_frequency", old.dosing_frequency
        ),
        observation_timepoints=observation_timepoints,
        endpoints=_design_endpoints_from_payload(payload, old.endpoints),
        acute_enabled_rules=_enabled_rules_from_payload(
            payload, list(old.acute_enabled_rules) if old.acute_enabled_rules else None
        ),
        # b-762（A6）：实验级母液引用；没提交就回落旧值。
        reagent_refs=_reagent_refs_from_payload(
            payload, "reagent_refs", old.reagent_refs
        ) or [],
        extras=extras,
    )


def design_write(payload: dict, *, dry_run: bool = False) -> tuple[Any, list]:
    """把试剂计划页 / 设计编辑器的输入写回实验 ``design``（b-390）。

    入参：``path`` / ``exp`` + 以下任一组合：

    - ``treatnum`` / ``biological`` / ``technical``：按处理数同步设计组（试剂页「写回」）；
    - ``groups``：设计编辑器提交的完整组列表（``treatnum`` 给出时必须与组数一致）。

    写回前过 ``validate_experiment``；失败返回字段级 issues，不落盘。
    实验没有 design 时按入参新建一份最小 design。``dry_run=True``（CLI
    ``experiment design set --dry-run``）只校验并返回结果，不落盘、不记撤销快照。
    """
    exp_id = payload.get("exp") or payload.get("exp_id")
    if not exp_id:
        raise ApiError("E_USAGE", "写回设计需要 exp")
    raw_groups = payload.get("groups")
    with _write_session(payload.get("path")) as (root, store):
        project = store.load()
        experiment, entry, exp_path = _find_experiment(root, project, exp_id)
        old = experiment.design
        old_replicates = old.replicates if old is not None else None

        biological = _positive_int(
            payload.get("biological", getattr(old_replicates, "biological", 3) or 3),
            "biological",
        )
        technical = _positive_int(
            payload.get("technical", getattr(old_replicates, "technical", 3) or 3),
            "technical",
        )

        if raw_groups is not None:
            if not isinstance(raw_groups, list):
                raise ApiError("E_SCHEMA_INVALID", "groups 必须是数组")
            old_groups = {
                group.id: group for group in (old.groups if old is not None else [])
            }
            groups = [
                _design_group_from_payload(item, index, biological, old_groups)
                for index, item in enumerate(raw_groups)
            ]
            if not groups:
                raise ApiError("E_SCHEMA_INVALID", "设计组不能为空")
            # b-627：组内动物数与生物学重复数是两个独立指标，不再强同步校验。
            if "treatnum" in payload:
                treatnum = _positive_int(payload.get("treatnum"), "treatnum")
                if treatnum != len(groups):
                    raise ApiError(
                        "E_SCHEMA_INVALID",
                        f"处理数 {treatnum} 与设计组数 {len(groups)} 不一致",
                        details={"field": "treatnum"},
                    )
        else:
            existing = list(old.groups) if old is not None else []
            treatnum = _positive_int(
                payload.get("treatnum", len(existing) or 1), "treatnum"
            )
            groups = _synchronise_groups(existing, treatnum, biological)

        # b-627：n_per_group 仍取生物学重复数（实验单元数口径）；组内动物数
        # 是各组自己的 animals_per_group，两者互不联动。
        design = _design_from_payload(
            payload, old, groups, biological, technical
        )
        experiment.design = design

        known = {plate.id for plate in store.list_plates()} | set(experiment.plate_ids or [])
        issues = validate_experiment(
            experiment, filename=entry.file, known_plate_ids=known
        )
        if issues:
            raise ApiError(
                "E_SCHEMA_INVALID",
                "; ".join(issue.message for issue in issues),
                details={"issues": [issue.to_dict() for issue in issues]},
            )

        if not dry_run:
            backup_before_overwrite(exp_path, root)
            write_json_atomic(exp_path, experiment.to_dict())
            # b-434：自动保存成功后记撤销快照；第一次写时把写前设计垫在栈底。
            design_undo_store.record(
                root,
                exp_id,
                design.to_dict(),
                limit=_design_undo_limit(),
                baseline=old.to_dict() if old is not None else None,
            )
            design_events.emit(
                design_events.DESIGN_CHANGED,
                {"project": str(root), "exp_id": str(exp_id)},
            )

        units = len(groups) * biological
        mismatches = _plate_design_mismatches(store, experiment, design)
        warnings = _units_warnings(design)
        # b-762：dose_unit 混用是提示、不阻断（急性本来就允许逐组不同单位）。
        warnings.extend(
            _warn(issue.code, issue.message, {"path": issue.path})
            for issue in design_warnings(design)
        )
        warnings.extend(
            _warn(item["code"], item["message"], item) for item in mismatches
        )
        data = {
            "exp_id": exp_id,
            "design": design.to_dict(),
            "treatnum": len(groups),
            "biological": biological,
            "technical": technical,
            "units": units,
            "plate_board_drift": mismatches,
            "written": not dry_run,
        }
        return data, warnings


def _design_undo_limit() -> int:
    """设置里的撤销快照保留份数（默认 3，非法值回落默认）。"""
    try:
        value = int(
            settings_store.load_settings()["settings"]["general"].get(
                "design_undo_limit", design_undo_store.DEFAULT_LIMIT
            )
        )
    except (TypeError, ValueError):
        return design_undo_store.DEFAULT_LIMIT
    return value if value > 0 else design_undo_store.DEFAULT_LIMIT


def _write_design_object(
    root: Path, store: Any, experiment: Experiment, entry: Any, exp_path: Path, design: Design
) -> list[dict]:
    """把完整 ``Design`` 写回实验文件（撤销 / redo 共用；仍过 validate_experiment）。"""
    experiment.design = design
    known = {plate.id for plate in store.list_plates()} | set(experiment.plate_ids or [])
    issues = validate_experiment(experiment, filename=entry.file, known_plate_ids=known)
    if issues:
        raise ApiError(
            "E_SCHEMA_INVALID",
            "; ".join(issue.message for issue in issues),
            details={"issues": [issue.to_dict() for issue in issues]},
        )
    backup_before_overwrite(exp_path, root)
    write_json_atomic(exp_path, experiment.to_dict())
    return _plate_design_mismatches(store, experiment, design)


def design_undo(payload: dict) -> tuple[Any, list]:
    """Ctrl+Z / Shift+Ctrl+Z：回退到上一快照 / 回退撤销（b-434）。

    ``apply=false`` 只返回预览（能否、目标时间点），不写盘；``apply=true`` 才写回。
    快照在 ``.toxlocal/undo/``，与 ``.toxlocal/backups/`` 互不覆盖，也不进 run。
    """
    exp_id = payload.get("exp") or payload.get("exp_id")
    if not exp_id:
        raise ApiError("E_USAGE", "回退设计需要 exp")
    redo = str(payload.get("mode") or "").lower() == "redo"
    apply = bool(payload.get("apply"))
    session = _write_session if apply else _read_session
    with session(payload.get("path")) as (root, store):
        project = store.load()
        experiment, entry, exp_path = _find_experiment(root, project, exp_id)
        preview = (
            design_undo_store.preview_redo(root, exp_id)
            if redo
            else design_undo_store.preview_undo(root, exp_id)
        )
        available = preview["can_redo"] if redo else preview["can_undo"]
        if not apply:
            return {"mode": "redo" if redo else "undo", **preview, "written": False}, []
        if not available:
            raise ApiError(
                "E_USAGE",
                "没有可回退撤销的快照" if redo else "没有可回退的快照",
            )
        design_dict = design_undo_store.target_design(root, exp_id, redo=redo)
        if design_dict is None:
            raise ApiError("E_USAGE", "快照内容为空")
        design = Design.from_dict(design_dict)
        mismatches = _write_design_object(
            root, store, experiment, entry, exp_path, design
        )
        if redo:
            design_undo_store.commit_redo(root, exp_id, limit=_design_undo_limit())
        else:
            design_undo_store.commit_undo(root, exp_id, limit=_design_undo_limit())
        design_events.emit(
            design_events.DESIGN_CHANGED,
            {
                "project": str(root),
                "exp_id": str(exp_id),
                "action": "redo" if redo else "undo",
            },
        )
        warnings = [
            _warn(item["code"], item["message"], item) for item in mismatches
        ]
        return {
            "exp_id": exp_id,
            "mode": "redo" if redo else "undo",
            "design": design.to_dict(),
            "saved_at": (preview.get("target") or {}).get("saved_at"),
            "written": True,
            "plate_board_drift": mismatches,
        }, warnings


def acute_check(payload: dict) -> tuple[Any, list]:
    """急性设计判据（b-431）：对当前 / 未保存的设计跑 TG 202 参考判据。

    全部 warning、不阻断；缺字段只提示「无法判定」。GUI 每次编辑后调用，不落盘。
    """
    exp_id = payload.get("exp") or payload.get("exp_id")
    if not exp_id:
        raise ApiError("E_USAGE", "急性检查需要 exp")
    with _read_session(payload.get("path")) as (root, store):
        project = store.load()
        experiment, _entry, _path = _find_experiment(root, project, exp_id)
        # b-1092：急性判据读已存设计经 design.read 服务快照，未保存改动仍来自 payload。
        snapshot = get_service(DESIGN_READ).snapshot_from_experiment(experiment)
        old = (
            Design.from_dict(snapshot.get("design"))
            if isinstance(snapshot.get("design"), dict)
            else None
        )
        biological = _positive_int(
            payload.get(
                "biological",
                getattr(getattr(old, "replicates", None), "biological", 3) or 3,
            ),
            "biological",
        )
        technical = _positive_int(
            payload.get(
                "technical",
                getattr(getattr(old, "replicates", None), "technical", 3) or 3,
            ),
            "technical",
        )
        raw_groups = payload.get("groups")
        if raw_groups is None:
            groups = list(old.groups) if old is not None else []
        else:
            if not isinstance(raw_groups, list):
                raise ApiError("E_SCHEMA_INVALID", "groups 必须是数组")
            old_groups = {
                group.id: group for group in (old.groups if old is not None else [])
            }
            groups = [
                _design_group_from_payload(item, index, biological, old_groups)
                for index, item in enumerate(raw_groups)
            ]
        design = _design_from_payload(payload, old, groups, biological, technical)
        default_not_applicable = _acute_not_applicable_rules()
        findings = check_design(design, not_applicable=default_not_applicable)
        return {
            "exp_id": experiment.exp_id,
            "purpose": experiment.purpose or experiment.type,
            "phase": design.effective_phase,
            "calc_version": ACUTE_CALC_VERSION,
            "design": design.to_dict(),
            "findings": [item.to_dict() for item in findings],
            "summary": summarize_acute(findings),
            "overrides": collect_overrides(design),
            "not_applicable_default": default_not_applicable,
            "not_applicable_rules": sorted(
                effective_not_applicable(design, default_not_applicable)
            ),
            "enabled_rules": list(design.acute_enabled_rules or []),
            "checked": True,
        }, [
            _warn(issue.code, issue.message, {"path": issue.path})
            for issue in design_warnings(design)
        ]


def plate_create(payload: dict) -> tuple[Any, list]:
    """新建空板（语义对齐 ``toxlib plate create``），可顺带挂到实验。"""
    plate_id = payload.get("plate") or payload.get("plate_id")
    if not plate_id:
        raise ApiError("E_USAGE", "新建板需要 plate")
    if not PLATE_ID_RE.match(str(plate_id)):
        raise ApiError(
            "E_USAGE",
            f"非法板编号：{plate_id!r}",
            hint="只用字母、数字、下划线、点、连字符，且以字母或数字开头",
        )
    assay = payload.get("assay") or None
    allowed_assays = plate_assays()
    if assay is not None and assay not in allowed_assays:
        raise ApiError("E_USAGE", f"检测项目 {assay!r} 不在 {list(allowed_assays)} 内")
    exp_id = payload.get("exp")
    with _write_session(payload.get("path")) as (root, store):
        project = store.load()
        experiment = None
        exp_path = None
        entry = None
        if exp_id:
            experiment, entry, exp_path = _find_experiment(root, project, exp_id)
            _persist_legacy(store, experiment)
        exists = False
        try:
            store.load_plate(plate_id)
            exists = True
        except NotFound:
            exists = False
        if experiment is not None and plate_id in experiment.plate_ids:
            exists = True
        if exists:
            raise ApiError("E_PLATE_EXISTS", f"板已存在：{plate_id}", hint="换一个板编号")
        plate = Plate(id=plate_id, name=payload.get("name"), assay=assay)
        store.save_plate(plate)
        plate_ids = list(experiment.plate_ids) if experiment is not None else []
        if experiment is not None and plate_id not in plate_ids:
            plate_ids.append(plate_id)
            experiment.plate_ids = plate_ids
            _raise_if_invalid(experiment, entry.file, store, plate_ids)
            backup_before_overwrite(exp_path, root)
            write_json_atomic(exp_path, experiment.to_dict())
        data = _plate_summary(plate, linked=experiment is not None)
        data["written"] = True
        data["plate_ids"] = plate_ids
        return data, []


def plate_attach(payload: dict) -> tuple[Any, list]:
    """把已存在的板挂到实验（语义对齐 ``toxlib experiment add-plate``）。"""
    exp_id = payload.get("exp")
    plate_id = payload.get("plate") or payload.get("plate_id")
    if not exp_id or not plate_id:
        raise ApiError("E_USAGE", "挂接板需要 exp 与 plate")
    with _write_session(payload.get("path")) as (root, store):
        project = store.load()
        experiment, entry, exp_path = _find_experiment(root, project, exp_id)
        _persist_legacy(store, experiment)
        try:
            store.load_plate(plate_id)
        except NotFound:
            raise ApiError(
                "E_PLATE_NOT_FOUND",
                f"板不存在：{plate_id}",
                hint="先新建板，或从板列表里选一块",
                details={"plate": plate_id},
            ) from None
        if plate_id in experiment.plate_ids:
            raise ApiError(
                "E_DUPLICATE",
                f"实验 {experiment.exp_id} 已引用板 {plate_id}",
                hint="检查已有挂接",
            )
        experiment.plate_ids = [*experiment.plate_ids, plate_id]
        _raise_if_invalid(experiment, entry.file, store, experiment.plate_ids)
        backup_before_overwrite(exp_path, root)
        write_json_atomic(exp_path, experiment.to_dict())
        return {
            "exp_id": experiment.exp_id,
            "plate": plate_id,
            "plate_ids": list(experiment.plate_ids),
            "written": True,
        }, []


def plate_detach(payload: dict, *, dry_run: bool = False) -> tuple[Any, list]:
    """把板从实验的 ``plate_ids`` 引用中移出（不删板文件）。"""
    exp_id = payload.get("exp")
    plate_id = payload.get("plate") or payload.get("plate_id")
    if not exp_id or not plate_id:
        raise ApiError("E_USAGE", "移出板需要 exp 与 plate")
    with _write_session(payload.get("path")) as (root, store):
        project = store.load()
        experiment, entry, exp_path = _find_experiment(root, project, exp_id)
        if not dry_run:
            _persist_legacy(store, experiment)
        if plate_id not in experiment.plate_ids:
            raise ApiError(
                "E_NOT_FOUND",
                f"实验 {experiment.exp_id} 未引用板 {plate_id}",
                hint="先看板列表里哪些板已挂接",
            )
        experiment.plate_ids = [pid for pid in experiment.plate_ids if pid != plate_id]
        _raise_if_invalid(experiment, entry.file, store, experiment.plate_ids)
        if not dry_run:
            backup_before_overwrite(exp_path, root)
            write_json_atomic(exp_path, experiment.to_dict())
        return {
            "exp_id": experiment.exp_id,
            "plate": plate_id,
            "plate_ids": list(experiment.plate_ids),
            "written": not dry_run,
        }, []


def experiment_rename(payload: dict) -> tuple[Any, list]:
    """修改实验的人读标题（``exp_id`` 与文件名不变）。"""
    exp_id = payload.get("exp")
    title = str(payload.get("title") or "").strip()
    if not exp_id:
        raise ApiError("E_USAGE", "重命名实验需要 exp")
    if not title:
        raise ApiError("E_USAGE", "新名称不能为空", hint="填一个人读标题")
    with _write_session(payload.get("path")) as (root, store):
        project = store.load()
        experiment, entry, exp_path = _find_experiment(root, project, exp_id)
        experiment.title = title
        backup_before_overwrite(exp_path, root)
        write_json_atomic(exp_path, experiment.to_dict())
        entry.title = title
        store.save(project)
        return {"exp_id": experiment.exp_id, "title": title, "written": True}, []


def plate_rename(payload: dict, *, dry_run: bool = False) -> tuple[Any, list]:
    """修改板的显示名称（板编号不变）。"""
    plate_id = payload.get("plate") or payload.get("plate_id")
    name = str(payload.get("name") or "").strip()
    if not plate_id:
        raise ApiError("E_USAGE", "重命名板需要 plate")
    if not name:
        raise ApiError("E_USAGE", "新名称不能为空", hint="填一个板名称")
    with _write_session(payload.get("path")) as (root, store):
        try:
            plate = store.load_plate(plate_id)
        except NotFound:
            raise ApiError("E_PLATE_NOT_FOUND", f"板不存在：{plate_id}") from None
        plate.name = name
        if not dry_run:
            store.save_plate(plate)
        return {"plate": plate.id, "name": name, "written": not dry_run}, []


#: 「保存为运行记录」里视为显式 plan 输入的键（与 ``reagent_plan`` 的计数参数同口径）。
RUN_PLAN_KEYS = ("assays", "assay", "treatnum", "treat", "units", "bio", "bio_repeats")


def _run_record_plan(
    root: Path, experiment: Experiment, payload: dict
) -> tuple[Optional[dict[str, Any]], dict[str, bytes], dict[str, str], dict[str, str], str]:
    """run record 的 plan → 产物计算（GUI ``run_record`` 与 CLI ``run record`` 共用）。

    显式 plan 键（assays/assay/treatnum/treat/units/bio/bio_repeats）→ 按 payload
    输入算；否则按实验设计重算。返回 ``(plan, outputs, output_kinds, calc_version,
    output_kind)``；无可用计划时 ``plan=None``、``outputs={}``、``output_kind="payload"``。
    """
    has_explicit_plan = any(key in payload for key in RUN_PLAN_KEYS)
    exp_id = payload.get("exp") or payload.get("exp_id") or experiment.exp_id
    # 「保存为运行记录」：界面把当前这次计算的输入一起传来 → 落的就是屏幕上那份；
    # 没传输入（菜单「运行」）才退回按实验设计重算。
    plan = (
        _plan_from_payload(
            payload, design_groups=_design_group_infos(experiment.design)
        )
        if has_explicit_plan
        else _design_reagent_plan(
            experiment,
            primer_volume_ul=_optional_float(payload, "primer_volume_ul"),
            rna_measurements=_rna_measurements_for(root, str(exp_id)),
        )
    )
    outputs: dict[str, bytes] = {}
    output_kinds: dict[str, str] = {}
    calc_version: dict[str, str] = {"core": "0.1.0"}
    output_kind = "payload"
    if plan is not None:
        if plan.get("kind") == "qpcr-prep":
            # b-471：qPCR 配液段有自己的产物，不冒充 reagent-plan。
            outputs["qpcr-prep.json"] = json.dumps(
                json_safe(plan), ensure_ascii=False, indent=2
            ).encode("utf-8")
            output_kinds["qpcr-prep.json"] = "qpcr-prep"
            calc_version = {
                "qpcr-prep": str(plan.get("calc_version") or PREP_CALC_VERSION)
            }
        else:
            artifact = get_run_artifact("reagent-plan")
            outputs[artifact.filename] = artifact.encode(plan)
            # b-1682 C1：与 qPCR 分支对称写明 kind；与 output_kind 一致，server.run_record 输出不变。
            output_kinds[artifact.filename] = artifact.kind
            output_kind = artifact.kind
            calc_version = {"count": str(plan.get("calc_version") or CALC_VERSION)}
    return plan, outputs, output_kinds, calc_version, output_kind


def run_record(payload: dict) -> tuple[Any, list]:
    """GUI「运行」：按当前实验设计发布一次不可变 run（与 ``run record`` 同实现）。"""
    exp_id = payload.get("exp") or payload.get("exp_id")
    if not exp_id:
        raise ApiError("E_USAGE", "运行需要 exp")
    with _write_session(payload.get("path")) as (root, store):
        project = store.load()
        experiment, entry, _exp_path = _find_experiment(root, project, exp_id)
        _plan, outputs, output_kinds, calc_version, output_kind = _run_record_plan(
            root, experiment, payload
        )
        if (experiment.purpose or experiment.type) == "acute_toxicity":
            artifact = get_run_artifact("acute-design")
            outputs[artifact.filename] = artifact.encode(
                build_acute_design(
                    experiment,
                    generated_at=_utc_now(),
                    not_applicable=_acute_not_applicable_rules(),
                )
            )
            output_kinds[artifact.filename] = artifact.kind
            calc_version = {**calc_version, "acute": ACUTE_CALC_VERSION}
        input_paths = payload.get("inputs") or [entry.file]
        try:
            run_id, inputs, written = publish_run(
                root,
                store,
                project,
                experiment,
                entry,
                input_paths=[str(path) for path in input_paths],
                outputs=outputs,
                output_kind=output_kind,
                output_kinds=output_kinds,
                status=payload.get("status") or "complete",
                command=payload.get("command")
                or f"toxlib run record --exp {experiment.exp_id}",
                calc_version=calc_version,
                error=payload.get("error"),
            )
        except RunPublishError as exc:
            raise ApiError(
                exc.code, exc.message, hint=exc.hint, details=exc.details
            ) from None
        return {
            "exp_id": experiment.exp_id,
            "run_id": run_id,
            "inputs": [item.to_dict() for item in inputs],
            "outputs": written,
            "written": True,
        }, []


def reveal(payload: dict) -> tuple[Any, list]:
    """在系统文件管理器中显示项目根 / 项目内文件。

    也接受 ``token``（``/api/plugin-action`` 的导出结果里 ``file_tokens.reveal``）：
    路径只从一次性令牌查回，前端不传绝对路径。令牌用后即焚。
    """
    token = str(payload.get("token") or "").strip()
    if token:
        chosen = _take_save_token(token, "reveal")
        if not chosen:
            raise ApiError("E_USAGE", "定位目标已失效；请重新导出后再点「打开储存位置」")
        full = Path(chosen)
        if not full.exists():
            raise ApiError("E_NOT_FOUND", f"文件不存在：{full}")
    else:
        root = _root(payload.get("path"))
        target = payload.get("target")
        try:
            full = resolve_inside(root, str(target)) if target else root
        except PathEscape as exc:
            raise ApiError("E_SCHEMA_INVALID", str(exc)) from None
        if not full.exists():
            raise ApiError("E_NOT_FOUND", f"文件不存在：{full}")
    _dialog, reveal_port = get_host()
    try:
        opened = reveal_port.reveal(str(full))
    except Exception:
        opened = False
    if not opened:
        raise ApiError("E_IO", f"无法打开文件管理器：{full}")
    return {"path": str(full)}, []


# --------------------------------------------------------------------------- #
# 使用体验反馈（b-647）：帮助 → 使用体验反馈…
#
# 反馈不属于任何项目，落在本机态目录 ``<state_home>/feedback/<UTC 时间戳>/``
# （与 ui-state.json / recent.json 同级，不进版本库）。剪贴板截图没有本机路径，
# 故不复用 photos.copy_photo：前端把 PNG 转 base64 塞 JSON，走现成的 _read_json。
# --------------------------------------------------------------------------- #

#: 反馈截图的 MIME → 扩展名。只收 PHOTO_SUFFIXES 里有的四种。
_FEEDBACK_MIME_SUFFIX = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/bmp": ".bmp",
}


def _feedback_home() -> Path:
    return _ui_home() / "feedback"


def feedback_submit(payload: dict) -> tuple[Any, list]:
    """保存一条反馈：描述 + 上下文 + 若干 base64 截图 → 本机反馈目录。"""
    description = str(payload.get("description") or "").strip()
    if not description:
        raise ApiError("E_FEEDBACK_EMPTY", "反馈描述为空", hint="写一句哪里不顺手再保存")

    raw_shots = payload.get("screenshots") or []
    if not isinstance(raw_shots, list):
        raise ApiError("E_USAGE", "screenshots 必须是数组")

    decoded: list[tuple[str, str, bytes]] = []
    for index, item in enumerate(raw_shots, start=1):
        if not isinstance(item, dict):
            raise ApiError("E_FEEDBACK_IMAGE", f"第 {index} 张截图格式不对")
        mime = str(item.get("type") or "").strip().lower()
        suffix = _FEEDBACK_MIME_SUFFIX.get(mime)
        if suffix is None or suffix not in PHOTO_SUFFIXES:
            raise ApiError(
                "E_FEEDBACK_IMAGE",
                f"第 {index} 张截图类型不支持：{mime or '空'}",
                hint="只支持 PNG / JPEG / WebP / BMP",
            )
        data = item.get("data")
        if not isinstance(data, str) or not data:
            raise ApiError("E_FEEDBACK_IMAGE", f"第 {index} 张截图没有数据")
        # base64 膨胀约 4/3；先按编码长度挡掉超大请求，再解码复核。
        if len(data) > MAX_PHOTO_BYTES * 4 // 3 + 8:
            raise ApiError("E_FEEDBACK_IMAGE", f"第 {index} 张截图超过 20 MB")
        try:
            blob = base64.b64decode(data, validate=True)
        except (ValueError, TypeError):
            raise ApiError("E_FEEDBACK_IMAGE", f"第 {index} 张截图不是合法 base64") from None
        if not blob:
            raise ApiError("E_FEEDBACK_IMAGE", f"第 {index} 张截图是空的")
        if len(blob) > MAX_PHOTO_BYTES:
            raise ApiError("E_FEEDBACK_IMAGE", f"第 {index} 张截图超过 20 MB")
        decoded.append((suffix, mime, blob))

    context = payload.get("context") or {}
    if not isinstance(context, dict):
        raise ApiError("E_USAGE", "context 必须是对象")

    created = datetime.now(timezone.utc)
    #: 微秒进目录名，同一秒内连续提交也不会互相覆盖。
    stamp = created.strftime("%Y%m%dT%H%M%S%fZ")
    target = _feedback_home() / stamp
    target.mkdir(parents=True, exist_ok=True)

    shots_meta = []
    for index, (suffix, mime, blob) in enumerate(decoded, start=1):
        name = f"screenshot-{index}{suffix}"
        write_atomic(target / name, blob)
        shots_meta.append({"name": name, "type": mime, "bytes": len(blob)})

    record = {
        "id": stamp,
        "created_at": created.isoformat(timespec="seconds").replace("+00:00", "Z"),
        "description": description,
        "software_version": TOOL_VERSION,
        "context": context,
        "screenshots": shots_meta,
        # b-712：新反馈默认未解决；由历史列表手动标记或版本清单自动标记。
        "resolved": False,
        "resolved_at": None,
    }
    write_json_atomic(target / "feedback.json", record)
    return {"id": stamp, "dir": str(target), "screenshots": len(shots_meta)}, []


def feedback_reveal(payload: dict) -> tuple[Any, list]:
    """在文件管理器中选中反馈目录里的 feedback.json（state_home 不在项目内，
    走不了 ``reveal`` 的项目根约束，这里沿用同一套 ``explorer /select,`` 做法）。"""
    feedback_id = str(payload.get("id") or "").strip()
    if not feedback_id:
        raise ApiError("E_USAGE", "缺少反馈 id")
    target = resolve_inside(_feedback_home(), feedback_id)
    if not target.is_dir():
        raise ApiError("E_NOT_FOUND", f"反馈目录不存在：{feedback_id}")
    marker = target / "feedback.json"
    _dialog, reveal_port = get_host()
    try:
        opened = reveal_port.reveal(str(marker if marker.is_file() else target))
    except Exception:
        opened = False
    if not opened:
        raise ApiError("E_IO", f"无法打开反馈目录：{target}")
    return {"path": str(target)}, []


def feedback_list(query: dict[str, list[str]]) -> tuple[Any, list]:
    """列出本机反馈历史（时间倒序）：每份 feedback.json 一条摘要，供前端多选。"""
    home = _feedback_home()
    items: list[dict[str, Any]] = []
    if home.is_dir():
        for entry in home.iterdir():
            if not entry.is_dir():
                continue
            meta = entry / "feedback.json"
            if not meta.is_file():
                continue
            try:
                record = json.loads(meta.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(record, dict):
                continue
            context = record.get("context") if isinstance(record.get("context"), dict) else {}
            shot_count = sum(1 for shot in entry.glob("screenshot-*") if shot.is_file())
            items.append(
                {
                    "id": str(record.get("id") or entry.name),
                    "created_at": str(record.get("created_at") or entry.name),
                    "description": str(record.get("description") or ""),
                    "screenshot_count": shot_count,
                    "view": str(context.get("view") or ""),
                    # b-712：老记录没有这些字段时按「未解决」处理。
                    "resolved": bool(record.get("resolved")),
                    "resolved_at": (
                        str(record.get("resolved_at"))
                        if record.get("resolved_at")
                        else None
                    ),
                }
            )
    # 目录名 / id 是 UTC 时间戳，字典序即时间序；倒序 = 最新在前。
    items.sort(key=lambda item: item["id"], reverse=True)
    return {"items": items, "count": len(items)}, []


def _feedback_ids(raw: Any) -> list[str]:
    """``"a,b"`` / ``["a", "b"]`` → 去重、去空、保序的 id 列表。"""
    values = raw if isinstance(raw, (list, tuple)) else str(raw or "").split(",")
    ids: list[str] = []
    for part in values:
        candidate = str(part).strip()
        if candidate and candidate not in ids:
            ids.append(candidate)
    return ids


def feedback_resolve(payload: dict) -> tuple[Any, list]:
    """把指定反馈标为已解决 / 取消已解决（b-712，按 id 精确匹配）。

    ``{"id": "..."}`` 或 ``{"ids": [...]}``；``resolved`` 缺省 ``true``。
    标记落在 ``feedback.json`` 的 ``resolved`` / ``resolved_at``；已处于目标状态
    的记录不重写（幂等）。不存在的 id 进 ``missing``，不算错误。
    """
    ids = _feedback_ids(payload.get("ids") if "ids" in payload else payload.get("id"))
    if not ids:
        raise ApiError("E_USAGE", "缺少反馈 id")
    for feedback_id in ids:
        if feedback_id in {".", ".."} or "/" in feedback_id or "\\" in feedback_id:
            raise ApiError("E_SCHEMA_INVALID", f"非法反馈 id：{feedback_id!r}")
    resolved = payload.get("resolved", True)
    if not isinstance(resolved, bool):
        raise ApiError("E_SCHEMA_INVALID", "resolved 必须是布尔值")
    from adapters.updater import mark_feedback_resolved

    result = mark_feedback_resolved(
        ids, resolved=resolved, home=_feedback_home()
    )
    return {
        "ids": ids,
        "updated": result["updated"],
        "missing": result["missing"],
        "resolved": resolved,
        "resolved_at": result["resolved_at"],
    }, []


def _feedback_zip(ids: list[str]) -> tuple[bytes, str]:
    """把一条或多条反馈打包成 zip 字节，返回 ``(bytes, 建议文件名)``。

    单条平铺（旧结构）；多条每条一个以 id 命名的子目录。浏览器下载与「另存为」
    共用这一份逻辑。
    """
    if not ids:
        raise ApiError("E_USAGE", "缺少反馈 id")

    targets: list[tuple[str, Path]] = []
    for feedback_id in ids:
        target = resolve_inside(_feedback_home(), feedback_id)
        if not target.is_dir():
            raise ApiError("E_NOT_FOUND", f"反馈目录不存在：{feedback_id}")
        if not (target / "feedback.json").is_file():
            raise ApiError("E_NOT_FOUND", f"反馈记录缺少 feedback.json：{feedback_id}")
        targets.append((feedback_id, target))

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        if len(targets) == 1:
            feedback_id, target = targets[0]
            # 单条保持旧结构（平铺），既有调用方与测试不变。
            archive.writestr("feedback.json", (target / "feedback.json").read_bytes())
            for shot in sorted(target.glob("screenshot-*")):
                if shot.is_file():
                    archive.write(shot, arcname=shot.name)
            filename = f"feedback-{feedback_id}.zip"
        else:
            # 多条：每条一个子目录（目录名 = 反馈 id），内部与单条同构。
            for feedback_id, target in targets:
                archive.writestr(
                    f"{feedback_id}/feedback.json",
                    (target / "feedback.json").read_bytes(),
                )
                for shot in sorted(target.glob("screenshot-*")):
                    if shot.is_file():
                        archive.write(shot, arcname=f"{feedback_id}/{shot.name}")
            filename = f"feedback-selected-{len(targets)}.zip"
    return buffer.getvalue(), filename


def feedback_export(query: dict[str, list[str]]) -> tuple[bytes, str, str]:
    """把一条或多条反馈打包成 zip（feedback.json + screenshot-*），交给浏览器下载。

    ``?id=`` 单条（旧用法，zip 平铺）；``?ids=a,b,c`` 多条，每条一个以 id 命名的
    子目录。多条导出内部结构与单条同构，解开后仍是一份目录 = 一条反馈。
    """
    ids = _feedback_ids(_param(query, "ids") or _param(query, "id") or "")
    body, filename = _feedback_zip(ids)
    disposition = f'attachment; filename="{filename}"'
    return body, "application/zip", disposition


def feedback_export_save(payload: dict) -> tuple[Any, list]:
    """``POST /api/feedback/export-save``：弹「另存为」，把 zip 写到用户选定位置。

    选择口径与浏览器下载共用（单条 ``id`` / 多条 ``ids``）；目标路径**只来自宿主
    对话框**，调用方不能指定写到哪里。
    """
    raw = payload.get("ids") if payload.get("ids") is not None else payload.get("id")
    body, filename = _feedback_zip(_feedback_ids(raw))
    if os.environ.get("TOXLIB_NO_DIALOG"):
        raise ApiError("E_DIALOG_UNAVAILABLE", "另存为对话框已被禁用（TOXLIB_NO_DIALOG）")
    dialog, _reveal = get_host()
    try:
        selected = dialog.save_file(
            suggested_name=filename,
            filetypes=[("ZIP 压缩包", "*.zip")],
            title="另存反馈 zip",
        )
    except DialogUnavailable as exc:
        raise ApiError("E_DIALOG_UNAVAILABLE", str(exc)) from None
    except Exception as exc:
        raise ApiError("E_DIALOG_UNAVAILABLE", f"另存为对话框不可用：{exc}") from None
    if not selected:
        return {"path": None, "cancelled": True}, []
    target = Path(selected).expanduser()
    if not target.is_absolute():
        raise ApiError("E_USAGE", "另存为路径必须是宿主对话框返回的绝对路径")
    if not target.suffix:
        target = target.with_suffix(".zip")
    write_atomic(target, body)
    return {"path": str(target), "cancelled": False, "bytes": len(body)}, []


def plate_unassign(payload: dict) -> tuple[Any, list]:
    """把孔移出组；组因此变空则删组（复用 ``place._detach`` 语义）。"""
    plate_id = payload.get("plate")
    if not plate_id:
        raise ApiError("E_USAGE", "移出组需要 plate")
    wells = _parse_wells(payload.get("wells"))
    exp_id = payload.get("exp")
    with _write_session(payload.get("path")) as (root, store):
        project = store.load()
        experiment = None
        if exp_id:
            experiment, _entry, _path = _find_experiment(root, project, exp_id)
            _persist_legacy(store, experiment)
        try:
            plate = store.load_plate(plate_id)
        except NotFound:
            raise ApiError(
                "E_PLATE_NOT_FOUND",
                f"板不存在：{plate_id}",
                hint="先新建板，或从板列表里选一块",
                details={"plate": plate_id},
            ) from None
        requested = list(dict.fromkeys(wells))
        records = {item.well: item for item in plate.wells}
        affected: dict[str, list[str]] = {}
        for well in requested:
            record = records.get(well)
            if record is not None:
                affected.setdefault(record.group_id, []).append(well)
        # b-1598 F15：先校验、后落改（零部分修改）。两层重复组只能按完整生物重复单元、
        # 完整技术重复单元或整组移出，并同步缩减排数量，保持 bio×tech == replicate_count。
        plans: list[tuple[Any, list[str], Optional[int], Optional[int]]] = []
        for group_id, group_wells in affected.items():
            group = plate.group_by_id(group_id)
            if group is None:
                continue
            members = list(group.members)
            remaining = [member for member in members if member not in set(group_wells)]
            bio_repeats = getattr(group, "bio_repeats", None)
            tech_repeats = getattr(group, "tech_repeats", None)
            roles = (
                group_roles(group)
                if bio_repeats is not None and tech_repeats is not None
                else None
            )
            next_bio: Optional[int] = None
            next_tech: Optional[int] = None
            if roles is not None and remaining:
                removed_set = set(group_wells)
                by_bio: dict[int, set[str]] = {}
                by_tech: dict[int, set[str]] = {}
                for member in members:
                    if member not in roles:
                        continue
                    bio_index, tech_index = roles[member]
                    by_bio.setdefault(bio_index, set()).add(member)
                    by_tech.setdefault(tech_index, set()).add(member)
                bio_full = not any(
                    (wells_in & removed_set) and not (wells_in <= removed_set)
                    for wells_in in by_bio.values()
                )
                tech_full = not any(
                    (wells_in & removed_set) and not (wells_in <= removed_set)
                    for wells_in in by_tech.values()
                )
                if bio_full:
                    done_bio = sum(
                        1 for wells_in in by_bio.values() if wells_in <= removed_set
                    )
                    next_bio = int(bio_repeats) - done_bio
                    next_tech = int(tech_repeats)
                elif tech_full:
                    done_tech = sum(
                        1 for wells_in in by_tech.values() if wells_in <= removed_set
                    )
                    next_tech = int(tech_repeats) - done_tech
                    next_bio = int(bio_repeats)
                else:
                    next_bio = -1
                    next_tech = -1
                if (
                    next_bio < 1
                    or next_tech < 1
                    or next_bio * next_tech != len(remaining)
                ):
                    raise ApiError(
                        "E_BOARD_INTEGRITY",
                        f"组 {group_id} 是两层重复组（生物重复 {bio_repeats} × 技术重复 "
                        f"{tech_repeats}），只能按完整生物重复单元、完整技术重复单元或整组"
                        f"移出；本次移出孔 {sorted(removed_set)} 不成完整单元",
                        hint="改选完整重复单元的全部孔，或一次移出该组全部孔",
                        details={
                            "group": group_id,
                            "wells": sorted(removed_set),
                            "remaining": remaining,
                        },
                    )
            plans.append((group, remaining, next_bio, next_tech))
        cleared: list[str] = []
        removed: list[str] = []
        for group, remaining, next_bio, next_tech in plans:
            if not remaining:
                plate.groups = [item for item in plate.groups if item is not group]
                if group.id not in removed:
                    removed.append(group.id)
                continue
            group.members = remaining
            group.replicate_count = len(remaining)
            if next_bio is not None:
                group.bio_repeats = next_bio
            if next_tech is not None:
                group.tech_repeats = next_tech
        for well in requested:
            if well not in records:
                continue
            plate.wells = [item for item in plate.wells if item.well != well]
            cleared.append(well)
        store.save_plate(plate)
        return {
            "plate": plate_id,
            "cleared": cleared,
            "groups_removed": removed,
            "written": True,
        }, []


def _plate_snapshot_source(root: Path, store: ProjectStore, exp_id: Optional[str], plate_id: str) -> Plate:
    """取板级快照要读的板：优先经实验解析（含旧内联板兜底），否则直读板文件。"""
    if exp_id:
        experiment, _entry, _path = _find_experiment(root, store.load(), exp_id)
        plate, _target = _plate_for(store, experiment, plate_id)
        return plate
    try:
        return store.load_plate(plate_id)
    except NotFound:
        raise ApiError(
            "E_PLATE_NOT_FOUND",
            f"板不存在：{plate_id}",
            hint="先新建板，或从板列表里选一块",
            details={"plate": plate_id},
        ) from None


def plate_undo(payload: dict) -> tuple[Any, list]:
    """板级撤销 / 重做（b-902）：粘贴前记快照，Ctrl+Z / Ctrl+Shift+Z 回退。

    ``mode='record'``：**写操作之前**把当前磁盘上的板压进 undo 栈（粘贴开始前调用）；
    ``mode='undo' / 'redo'``：``apply=false`` 只预览能否回退，``apply=true`` 才写回板文件。
    快照在 ``.toxlocal/undo-plate/``，与设计态的 ``.toxlocal/undo/`` 分开、互不覆盖。
    """
    plate_id = payload.get("plate")
    if not plate_id:
        raise ApiError("E_USAGE", "板快照需要 plate")
    exp_id = payload.get("exp") or payload.get("exp_id")
    mode = str(payload.get("mode") or "undo").lower()
    if mode not in ("record", "undo", "redo"):
        raise ApiError("E_USAGE", "板快照 mode 只能是 record / undo / redo")
    if mode == "record":
        with _read_session(payload.get("path")) as (root, store):
            plate = _plate_snapshot_source(root, store, exp_id, plate_id)
            data = plate_undo_store.record(
                root, plate_id, plate.to_dict(), limit=_design_undo_limit()
            )
            return {
                "plate": plate_id,
                "mode": mode,
                "recorded": True,
                "undo": len(data["undo"]),
                "redo": len(data["redo"]),
            }, []
    redo = mode == "redo"
    apply = bool(payload.get("apply"))
    session = _write_session if apply else _read_session
    with session(payload.get("path")) as (root, store):
        experiment = None
        entry = None
        exp_path = None
        if exp_id:
            experiment, entry, exp_path = _find_experiment(root, store.load(), exp_id)
        preview = (
            plate_undo_store.preview_redo(root, plate_id)
            if redo
            else plate_undo_store.preview_undo(root, plate_id)
        )
        available = preview["can_redo"] if redo else preview["can_undo"]
        if not apply:
            return {"plate": plate_id, "mode": mode, **preview, "written": False}, []
        if not available:
            raise ApiError(
                "E_USAGE",
                "没有可重做的板快照" if redo else "没有可回退的板快照",
            )
        target = plate_undo_store.target_plate(root, plate_id, redo=redo)
        if target is None:
            raise ApiError("E_USAGE", "板快照内容为空")
        # 写回前把磁盘上的当前态留一份，撤销/重做可来回切换（含粘贴中途失败的半成品）。
        current = _plate_snapshot_source(root, store, exp_id, plate_id)
        plate = Plate.from_dict(target)
        if experiment is not None and plate.id not in (experiment.plate_ids or []):
            experiment.plate_ids = list(experiment.plate_ids or []) + [plate.id]
            backup_before_overwrite(exp_path, root)
            write_json_atomic(exp_path, experiment.to_dict())
        store.save_plate(plate)
        if redo:
            plate_undo_store.commit_redo(
                root, plate_id, current.to_dict(), limit=_design_undo_limit()
            )
        else:
            plate_undo_store.commit_undo(
                root, plate_id, current.to_dict(), limit=_design_undo_limit()
            )
        return {
            "plate": plate_id,
            "mode": mode,
            "saved_at": (preview.get("target") or {}).get("saved_at"),
            "written": True,
        }, []


def _raise_if_invalid(
    experiment: Experiment,
    filename: str,
    store: ProjectStore,
    plate_ids: list[str],
) -> None:
    known = {plate.id for plate in store.list_plates()} | set(plate_ids)
    issues = validate_experiment(experiment, filename=filename, known_plate_ids=known)
    if issues:
        raise ApiError(
            "E_BOARD_INTEGRITY",
            "; ".join(issue.message for issue in issues),
            action="检查孔位和组设置",
            details={"issues": [issue.to_dict() for issue in issues]},
        )


def _plan_data(
    assays: tuple[str, ...],
    treatnum: int,
    bio_repeats: int,
    repeats: int,
    include_standard_curve: bool,
    design_groups: tuple[dict[str, Any], ...] | None = None,
) -> dict[str, Any]:
    """``compute_count`` → API/run 输出共用的试剂计划数据。"""
    result = compute_count(
        CountInput(
            assay=assays,
            treatnum=int(treatnum),
            bio_repeats=int(bio_repeats),
            tche=int(repeats),
            include_standard_curve=bool(include_standard_curve),
            design_groups=design_groups,
        )
    )
    return build_plan_payload(result, assay_order=tuple(assays))


def _design_group_infos(design: Optional[Design]) -> tuple[dict[str, Any], ...] | None:
    """b-406：把实验设计组转成 core 的 design_groups port（b-1092 经 design.read 服务）。

    只保留 core 需要的 role / n；没有设计时返回 ``None``（CLI 单跑一个 assay 同理）。
    """
    return get_service(DESIGN_READ).group_infos(design)


def _qpcr_reagent_plan(
    experiment: Experiment,
    *,
    primer_volume_ul: Optional[float] = None,
    rna_measurements: Optional[list[dict[str, Any]]] = None,
) -> Optional[dict[str, Any]]:
    """qPCR 实验的独立配液段（b-469：不进 count 的 4 列三栏）。

    结构来自 ``core.calculators.qpcr.prep``：RNA 稀释（每个组取最新一条记录）、
    引物 100 → 10 µM、Master Mix 三栏；cDNA 由 ``plan_master_mix`` 单列在
    ``per_well_components`` 且 ``in_master_mix=False``，不计入总量。

    b-477：引物工作液不再固定 100 µL，按 ``wells`` 自动算
    （每孔 0.6 µL ×（孔数 + 2 孔余量））；``primer_volume_ul`` 是界面手填的
    视图期体积，只参与本次请求，不写回项目文件。
    """
    design_service = get_service(DESIGN_READ)
    snapshot = design_service.snapshot_from_experiment(experiment)
    groups_snapshot = snapshot.get("groups") or []
    replicates = snapshot.get("replicates") or {}
    treatnum = len(groups_snapshot) if groups_snapshot else None
    raw_bio = replicates.get("biological")
    bio = int(raw_bio) if raw_bio is not None else None
    raw_tech = replicates.get("technical")
    tech = int(raw_tech) if raw_tech else None
    wells = treatnum * bio * tech if None not in (treatnum, bio, tech) else None

    warnings: list[dict[str, Any]] = []
    latest: dict[str, dict[str, Any]] = {}
    for item in rna_measurements or []:
        if not isinstance(item, dict):
            continue
        # b-641：按组取最新一条；老记录的真实样本名在「未分组」占位时兜底。
        group = measurement_group(item)
        if group:
            latest[group] = item
    rna_dilution = []
    for group, record in latest.items():
        try:
            plan = plan_rna_dilution(
                record.get("concentration_ng_ul"),
                group=group,
                a260_280=record.get("a260_280"),
                a260_230=record.get("a260_230"),
            )
        except (TypeError, ValueError) as exc:
            warnings.append(_warn("W_QPCR_RNA", f"组 {group}：{exc}"))
            continue
        rna_dilution.append(plan.to_dict())
        warnings.extend(plan.warnings)

    master_mix = None
    if wells:
        try:
            master_mix = plan_master_mix(int(wells)).to_dict()
        except (TypeError, ValueError) as exc:
            warnings.append(_warn("W_QPCR_MIX", str(exc)))
    else:
        warnings.append(
            _warn(
                "W_QPCR_MIX",
                "设计缺处理数 / 生物学重复 / 技术重复，未计算 Master Mix",
            )
        )

    try:
        primer_plan = plan_primer_dilution(
            final_volume_ul=primer_volume_ul,
            wells=int(wells) if wells else None,
        )
    except (TypeError, ValueError) as exc:
        warnings.append(_warn("W_QPCR_PRIMER", str(exc)))
        primer_plan = plan_primer_dilution()
    warnings.extend(primer_plan.warnings)

    return {
        "kind": "qpcr-prep",
        "calc_version": PREP_CALC_VERSION,
        "assay": ["qPCR"],
        "wells": wells,
        "rna_dilution": rna_dilution,
        "primer_dilution": primer_plan.to_dict(),
        "master_mix": master_mix,
        "warnings": warnings,
    }


def _design_reagent_plan(
    experiment: Experiment,
    *,
    primer_volume_ul: Optional[float] = None,
    rna_measurements: Optional[list[dict[str, Any]]] = None,
) -> Optional[dict[str, Any]]:
    """按实验设计算一份试剂计划；设计缺处理数 / 生物学重复时返回 ``None``。

    b-387：count 计算器由目的注册项声明；输入由 ``effective_assays``（勾选 ∪ 必测）
    给出，不再是 type→指标的硬映射。
    b-469：qPCR 走独立的 ``qpcr-prep`` 配液段，**不**进 ``countable_assays()``。
    b-477：``primer_volume_ul`` 只用于 qPCR 段里手动覆盖引物工作液体积。
    """
    plan_kind = _reagent_plan_kind(experiment.purpose)
    if plan_kind == "qpcr-prep":
        return _qpcr_reagent_plan(
            experiment,
            primer_volume_ul=primer_volume_ul,
            rna_measurements=rna_measurements,
        )
    design_service = get_service(DESIGN_READ)
    snapshot = design_service.snapshot_from_experiment(experiment)
    groups_snapshot = snapshot.get("groups") or []
    replicates = snapshot.get("replicates") or {}
    treatnum = len(groups_snapshot) if groups_snapshot else None
    raw_bio = replicates.get("biological")
    bio = int(raw_bio) if raw_bio is not None else None
    if treatnum is None or bio is None:
        return None
    repeats = replicates.get("technical")
    if not repeats:
        return None
    if plan_kind != "count":
        return None
    assays = tuple(a for a in experiment.effective_assays if a in countable_assays())
    if not assays:
        return None
    try:
        return _plan_data(
            assays,
            treatnum,
            bio,
            int(repeats),
            True,
            design_groups=design_service.group_infos(snapshot),
        )
    except (TypeError, ValueError):
        return None


def _plan_from_payload(
    payload: dict,
    design_groups: tuple[dict[str, Any], ...] | None = None,
) -> dict[str, Any]:
    """把请求里的计算输入（assay / treatnum / bio / repeats）转成试剂计划结构。

    ``/api/reagent/plan``、``/api/reagent/export``、``/api/run/record``（保存为运行
    记录）共用这一条路径，保证界面上看到的、导出的、落进 run 的是同一份结构。
    """
    raw = payload.get("assays", payload.get("assay", "BCA"))
    if isinstance(raw, str):
        assays: tuple[str, ...] = tuple(
            item.strip() for item in raw.split(",") if item.strip()
        ) or ("BCA",)
    elif isinstance(raw, (list, tuple)):
        assays = tuple(str(item) for item in raw) or ("BCA",)
    else:
        raise ApiError("E_USAGE", "assays 必须是字符串或数组")
    include_standard_curve = payload.get("include_standard_curve", True)
    if isinstance(include_standard_curve, str):
        include_standard_curve = include_standard_curve.lower() not in (
            "0",
            "false",
            "no",
            "off",
            "",
        )
    repeats = payload.get("repeats", payload.get("tche", 3))
    # b-384：treatnum 是主输入；兼容旧 units（treatnum = units // bio，缺 bio 时视为 units）。
    treatnum = _optional_int(payload.get("treatnum", payload.get("treat")))
    bio = _optional_int(payload.get("bio_repeats", payload.get("bio")))
    units = _optional_int(payload.get("units"))
    if treatnum is None and units is not None:
        if bio:
            # b-406：与 CLI 一致，不能整除时拒绝，不静默少算。
            if units % bio != 0:
                raise ApiError(
                    "E_USAGE",
                    f"units {units} 不能被 bio {bio} 整除，拒绝静默取整",
                    hint=f"改用 treatnum {units // bio}，或把 units 改成 {bio} 的倍数",
                )
            treatnum = units // bio
        else:
            treatnum = units
            bio = 1
    if treatnum is None:
        raise ApiError("E_USAGE", "试剂计划需要处理数（treatnum）")
    if bio is None:
        bio = 3
    try:
        return _plan_data(
            assays,
            treatnum,
            bio,
            int(repeats),
            bool(include_standard_curve),
            design_groups=design_groups,
        )
    except (TypeError, ValueError) as exc:
        raise ApiError("E_CALC_INVALID", str(exc)) from None


def _design_groups_for_payload(payload: dict) -> tuple[dict[str, Any], ...] | None:
    """GUI 计算请求带 path/exp 时，把实验设计组一并给 core；读不到就返回 None。"""
    path = payload.get("path")
    exp_id = payload.get("exp") or payload.get("exp_id")
    if not path or not exp_id:
        return None
    try:
        with _read_session(path) as (_root, store):
            experiment, _entry, _exp_path = _find_experiment(
                _root, store.load(), str(exp_id)
            )
            service = get_service(DESIGN_READ)
            snapshot = service.snapshot_from_experiment(experiment)
            return service.group_infos(snapshot)
    except (ApiError, NotFound, OSError, ServiceError):
        return None


def _payload_experiment(payload: dict) -> Optional[Experiment]:
    """请求里带 ``path`` + ``exp`` 时读实验对象；读不到返回 ``None``。"""
    path = payload.get("path")
    exp_id = payload.get("exp") or payload.get("exp_id")
    if not path or not exp_id:
        return None
    try:
        with _read_session(path) as (root, store):
            experiment, _entry, _file = _find_experiment(
                root, store.load(), str(exp_id)
            )
            return experiment
    except (ApiError, NotFound, OSError):
        return None


def reagent_plan(payload: dict) -> tuple[Any, list]:
    # b-471：qPCR 实验的配液段独立于 count，按实验设计出 qpcr-prep。
    experiment = _payload_experiment(payload)
    if experiment is not None and _reagent_plan_kind(experiment.purpose) == "qpcr-prep":
        exp_id = payload.get("exp") or payload.get("exp_id")
        measurements: list[dict[str, Any]] = []
        if payload.get("path") and exp_id:
            try:
                measurements = _rna_measurements_for(_root(payload.get("path")), str(exp_id))
            except (ApiError, OSError):
                measurements = []
        plan = _design_reagent_plan(
            experiment,
            primer_volume_ul=_optional_float(payload, "primer_volume_ul"),
            rna_measurements=measurements,
        )
        if plan is None:
            raise ApiError("E_USAGE", "qPCR 实验还没有可计算的配液段")
        return plan, list(plan.get("warnings") or [])
    return (
        _plan_from_payload(
            payload, design_groups=_design_groups_for_payload(payload)
        ),
        [],
    )


def _glossary_entries() -> list[dict[str, Any]]:
    """名词解释条目（labels.json 的 glossary.* 项）；GUI 与 CLI 导出共用。"""
    try:
        entries = json.loads(LABELS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return glossary_entries(entries)


def _qpcr_fmt(value: Any) -> str:
    """qPCR 导出里的数字格式：None → —，整数不带小数，其余最多 3 位小数。"""
    if value is None or value == "":
        return "—"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if number.is_integer():
        return str(int(number))
    return f"{number:.3f}".rstrip("0").rstrip(".")


def _qpcr_prep_rows(plan: dict[str, Any]) -> dict[str, Any]:
    """qPCR 配液段 → 导出用的分节数据（HTML / Markdown 共用）。"""
    rna_rows = []
    for item in plan.get("rna_dilution") or []:
        rna_rows.append(
            [
                item.get("group", item.get("sample_id")),
                item.get("mode"),
                f"{_qpcr_fmt(item.get('measured_conc_ng_ul'))} ng/µL",
                f"{_qpcr_fmt(item.get('target_conc_ng_ul'))} ng/µL",
                f"{_qpcr_fmt(item.get('take_volume_ul'))} µL",
                f"{_qpcr_fmt(item.get('water_volume_ul'))} µL",
                f"{_qpcr_fmt(item.get('achieved_ng'))} ng",
            ]
        )
    primer = plan.get("primer_dilution") or {}
    mix = plan.get("master_mix")
    mix_rows = []
    if mix:
        for item in mix.get("components") or []:
            mix_rows.append(
                [
                    item.get("name"),
                    _qpcr_fmt(item.get("required_ul")),
                    _qpcr_fmt(item.get("loss_ul")),
                    _qpcr_fmt(item.get("total_ul")),
                    _qpcr_fmt(item.get("per_well_ul")),
                ]
            )
    return {
        "rna_header": ["组", "方式", "实测浓度", "目标浓度", "取液", "补水", "实得"],
        "rna_rows": rna_rows,
        "primer": primer,
        "mix": mix,
        "mix_header": ["试剂", "所需（µL）", "额外损耗（µL）", "合计（µL）", "每孔（µL）"],
        "mix_rows": mix_rows,
        "warnings": [
            (item.get("message") if isinstance(item, dict) else str(item))
            for item in (plan.get("warnings") or [])
        ],
    }


def _render_qpcr_prep_html(
    plan: dict[str, Any],
    title: str,
    subtitle: str,
    generated_at: str,
) -> str:
    """qPCR 配液段的 HTML 导出（独立于 count 的 render_plan_html）。"""
    sections = _qpcr_prep_rows(plan)
    parts = [
        "<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">",
        f"<title>{html_escape(title)}</title>",
        "<style>body{font-family:system-ui,sans-serif;margin:24px;color:#222;line-height:1.5}"
        "table{border-collapse:collapse;margin:8px 0 16px;width:100%}"
        "th,td{border:1px solid #ccc;padding:4px 8px;text-align:left;font-size:13px}"
        "th{background:#f3f5f7}h1{font-size:20px}h2{font-size:16px;margin-top:24px}"
        ".hint{color:#666;font-size:12px}</style></head><body>",
        f"<h1>{html_escape(title)}</h1>",
        f"<p class=\"hint\">{html_escape(subtitle)} · {html_escape(generated_at)}</p>",
        "<p class=\"hint\">qPCR 配液段：RNA 稀释 · 引物工作液 · Master Mix；"
        "cDNA 逐孔加入，不进 Master Mix。</p>",
        f"<p>总孔数：{_qpcr_fmt(plan.get('wells'))}</p>",
        "<h2>RNA 稀释</h2>",
    ]
    if sections["rna_rows"]:
        parts.append("<table><thead><tr>")
        parts.extend(f"<th>{html_escape(str(cell))}</th>" for cell in sections["rna_header"])
        parts.append("</tr></thead><tbody>")
        for row in sections["rna_rows"]:
            parts.append("<tr>")
            parts.extend(f"<td>{html_escape(str(cell))}</td>" for cell in row)
            parts.append("</tr>")
        parts.append("</tbody></table>")
    else:
        parts.append("<p class=\"hint\">暂无 RNA 测量记录。</p>")
    primer = sections["primer"]
    parts.append("<h2>引物工作液</h2>")
    parts.append(
        f"<p>{_qpcr_fmt(primer.get('stock_um'))} µM → "
        f"{_qpcr_fmt(primer.get('working_um'))} µM：取储存液 "
        f"{_qpcr_fmt(primer.get('take_volume_ul'))} µL，加稀释液 "
        f"{_qpcr_fmt(primer.get('diluent_volume_ul'))} µL 到 "
        f"{_qpcr_fmt(primer.get('final_volume_ul'))} µL。</p>"
    )
    parts.append("<h2>Master Mix</h2>")
    mix = sections["mix"]
    if not mix:
        parts.append("<p class=\"hint\">设计缺处理数 / 生物学重复 / 技术重复，未计算 Master Mix。</p>")
    else:
        parts.append(
            f"<p>反应孔 {_qpcr_fmt(mix.get('wells'))} · 额外损耗 "
            f"{_qpcr_fmt(mix.get('overage_wells'))} 孔 · 合计 "
            f"{_qpcr_fmt(mix.get('total_wells'))} 孔 · 每孔体系 "
            f"{_qpcr_fmt(mix.get('reaction_volume_ul'))} µL</p>"
        )
        parts.append("<table><thead><tr>")
        parts.extend(f"<th>{html_escape(str(cell))}</th>" for cell in sections["mix_header"])
        parts.append("</tr></thead><tbody>")
        for row in sections["mix_rows"]:
            parts.append("<tr>")
            parts.extend(f"<td>{html_escape(str(cell))}</td>" for cell in row)
            parts.append("</tr>")
        parts.append("</tbody></table>")
        per_well = [
            item
            for item in (mix.get("per_well_components") or [])
            if item.get("in_master_mix") is False
        ]
        if per_well:
            parts.append(
                "<p>逐孔加入（不并入 Master Mix）："
                + "；".join(
                    f"{html_escape(str(item.get('name')))} "
                    f"{_qpcr_fmt(item.get('per_well_ul'))} µL/孔"
                    for item in per_well
                )
                + "</p>"
            )
    if sections["warnings"]:
        parts.append("<h2>配液提示</h2><ul>")
        parts.extend(f"<li>{html_escape(str(text))}</li>" for text in sections["warnings"])
        parts.append("</ul>")
    parts.append("</body></html>")
    return "".join(parts)


def _render_qpcr_prep_md(plan: dict[str, Any]) -> str:
    """qPCR 配液段的 Markdown 导出（独立于 count 的 render_plan_md）。"""
    sections = _qpcr_prep_rows(plan)
    lines = [
        "# qPCR 配液段",
        "",
        f"- 总孔数：{_qpcr_fmt(plan.get('wells'))}",
        "- cDNA 逐孔加入，不进 Master Mix。",
        "",
        "## RNA 稀释",
        "",
    ]
    if sections["rna_rows"]:
        lines.append("| " + " | ".join(sections["rna_header"]) + " |")
        lines.append("|" + " --- |" * len(sections["rna_header"]))
        for row in sections["rna_rows"]:
            lines.append("| " + " | ".join(str(cell) for cell in row) + " |")
    else:
        lines.append("暂无 RNA 测量记录。")
    primer = sections["primer"]
    lines += [
        "",
        "## 引物工作液",
        "",
        f"{_qpcr_fmt(primer.get('stock_um'))} µM → {_qpcr_fmt(primer.get('working_um'))} µM："
        f"取储存液 {_qpcr_fmt(primer.get('take_volume_ul'))} µL，加稀释液 "
        f"{_qpcr_fmt(primer.get('diluent_volume_ul'))} µL 到 "
        f"{_qpcr_fmt(primer.get('final_volume_ul'))} µL。",
        "",
        "## Master Mix",
        "",
    ]
    mix = sections["mix"]
    if not mix:
        lines.append("设计缺处理数 / 生物学重复 / 技术重复，未计算 Master Mix。")
    else:
        lines.append(
            f"反应孔 {_qpcr_fmt(mix.get('wells'))} · 额外损耗 "
            f"{_qpcr_fmt(mix.get('overage_wells'))} 孔 · 合计 "
            f"{_qpcr_fmt(mix.get('total_wells'))} 孔 · 每孔体系 "
            f"{_qpcr_fmt(mix.get('reaction_volume_ul'))} µL"
        )
        lines.append("")
        lines.append("| " + " | ".join(sections["mix_header"]) + " |")
        lines.append("|" + " --- |" * len(sections["mix_header"]))
        for row in sections["mix_rows"]:
            lines.append("| " + " | ".join(str(cell) for cell in row) + " |")
        per_well = [
            item
            for item in (mix.get("per_well_components") or [])
            if item.get("in_master_mix") is False
        ]
        if per_well:
            lines += [
                "",
                "逐孔加入（不并入 Master Mix）："
                + "；".join(
                    f"{item.get('name')} {_qpcr_fmt(item.get('per_well_ul'))} µL/孔"
                    for item in per_well
                ),
            ]
    if sections["warnings"]:
        lines += ["", "## 配液提示", ""]
        lines.extend(f"- {text}" for text in sections["warnings"])
    return "\n".join(lines) + "\n"


def reagent_export(payload: dict) -> tuple[Any, list]:
    """把当前这次试剂计划导出到项目内 ``assets/exports/``（HTML 或 Markdown）。

    内容与界面同源：输入就是界面计算时用的同一组参数，渲染走
    ``core.presentation.reagent_export``（CLI ``reagent plan --format`` 同一实现）。
    """
    exp_id = payload.get("exp") or payload.get("exp_id")
    if not exp_id:
        raise ApiError("E_USAGE", "导出需要 exp")
    fmt = str(payload.get("format") or "html").lower()
    if fmt not in ("html", "md"):
        raise ApiError("E_USAGE", "导出格式只支持 html / md")
    has_explicit_plan = any(
        key in payload
        for key in ("assays", "assay", "treatnum", "treat", "units", "bio", "bio_repeats")
    )
    with _write_session(payload.get("path")) as (root, store):
        project = store.load()
        experiment, _entry, _exp_path = _find_experiment(root, project, str(exp_id))
        if _reagent_plan_kind(experiment.purpose) == "qpcr-prep":
            # b-471：qPCR 用实验设计算独立配液段，不接受 count 的显式输入。
            # b-477：界面手填的引物工作液体积是视图期参数，导出时按它重算。
            plan = _design_reagent_plan(
                experiment,
                primer_volume_ul=_optional_float(payload, "primer_volume_ul"),
                rna_measurements=_rna_measurements_for(root, str(exp_id)),
            )
        else:
            plan = (
                _plan_from_payload(
                    payload, design_groups=_design_group_infos(experiment.design)
                )
                if has_explicit_plan
                else _design_reagent_plan(experiment)
            )
        if plan is None:
            raise ApiError(
                "E_USAGE",
                "还没有可导出的试剂计划：先点「计算」，或先保存设计",
            )
        now = datetime.now()
        stamp = now.strftime("%Y%m%d-%H%M%S-%f")
        generated_at = now.strftime("%Y-%m-%d %H:%M")
        title = f"试剂方案：{'/'.join(plan.get('assay') or [])}"
        subtitle = f"实验 {experiment.exp_id}" + (
            f" · {experiment.title}" if experiment.title else ""
        )
        if fmt == "html":
            if plan.get("kind") == "qpcr-prep":
                content = _render_qpcr_prep_html(
                    plan, title, subtitle, generated_at
                )
            else:
                content = render_plan_html_core(
                    plan,
                    _glossary_entries(),
                    title=title,
                    subtitle=subtitle,
                    generated_at=generated_at,
                    auto_print=bool(payload.get("auto_print")),
                )
            suffix = "html"
        else:
            if plan.get("kind") == "qpcr-prep":
                content = _render_qpcr_prep_md(plan)
            else:
                content = render_plan_md_core(plan, _glossary_entries())
            suffix = "md"
        rel = f"assets/exports/{experiment.exp_id}-{stamp}.{suffix}"
        target = resolve_inside(root, rel)
        write_atomic(target, content.encode("utf-8"))
        # b-667：打印走「服务端导出 + 默认程序打开」，不再依赖 window.open。
        opened = False
        if payload.get("open"):
            _dialog, reveal_port = get_host()
            try:
                opened = reveal_port.open_path(str(target))
            except Exception:
                opened = False
        return {
            "exp_id": experiment.exp_id,
            "format": fmt,
            "file": rel,
            "content": content,
            "generated_at": generated_at,
            "opened": opened,
        }, []


def _required_float(payload: dict, key: str, label: str) -> float:
    if key not in payload or payload.get(key) in (None, ""):
        raise ApiError("E_USAGE", f"缺少{label}")
    try:
        return float(payload.get(key))
    except (TypeError, ValueError):
        raise ApiError("E_USAGE", f"{label}必须是数字") from None


def _optional_float(payload: dict, key: str) -> Optional[float]:
    value = payload.get(key)
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ApiError("E_USAGE", "数值参数不能是布尔值")
    try:
        return float(value)
    except (TypeError, ValueError):
        raise ApiError("E_USAGE", f"数值参数不合法：{key}") from None


#: 溶液配制产物的项目级记录通道（b-867）：落 ``baselines/<record_id>/``，
#: 形状照 ``exposure_baselines``（staging → rename → 清单 + sha256 → 只读），
#: 但**不注册 RunArtifact、不动 publish_run/write_run**——那套强制 exp_id，
#: 而溶液配制是项目级工具、没有实验。
SOLUTION_RECORD_DIR = "baselines"
SOLUTION_RECORD_KIND = "solution_prep"
SOLUTION_RECORD_NAME = "record.json"
SOLUTION_MANIFEST_NAME = "manifest.json"
SOLUTION_SCHEMA_VERSION = "1.0"
SOLUTION_CALC_VERSION = "solution-1.0"
SOLUTION_MAX_ID_ATTEMPTS = 8


def _prepare_solution_data(payload: dict) -> tuple[Any, Any, dict]:
    """构造 SolutionInput、调用 core 计算并投影；``prepare`` 与「保存为产物」共用。"""
    purity = _optional_float(payload, "purity")
    solvent_name = str(payload.get("solvent_name") or "").strip() or None
    solvent_source = str(payload.get("solvent_source") or "").strip() or None
    cosolvent_name = str(payload.get("cosolvent_name") or "").strip() or None
    cosolvent_source = str(payload.get("cosolvent_source") or "").strip() or None
    if solvent_name and not solvent_source:
        solvent_source = "manual"
    if cosolvent_name and not cosolvent_source:
        cosolvent_source = "manual"
    inp = SolutionInput(
        target_conc=_required_float(payload, "conc", "目标浓度"),
        conc_unit=str(payload.get("unit") or "").strip(),
        target_vol=_required_float(payload, "volume_ml", "目标体积"),
        vol_unit="ml",
        solvent_density=_optional_float(payload, "solvent_density"),
        solute_density=_optional_float(payload, "density"),
        solute_mw=_optional_float(payload, "mw"),
        solute_state=str(payload.get("solute_state") or "solid"),
        purity_pct=100.0 if purity is None else purity,
        solvent_name=solvent_name,
        solvent_source=solvent_source,
        cosolvent_name=cosolvent_name,
        cosolvent_source=cosolvent_source,
        cosolvent_pct=_optional_float(payload, "cosolvent_pct"),
    )
    try:
        result = prepare_solution(inp)
    except ValueError as exc:
        raise ApiError("E_CALC_INVALID", str(exc)) from None
    data = build_prepare_payload(inp, result)
    data["input"].update(
        {
            "solvent_name": inp.solvent_name,
            "solvent_source": inp.solvent_source,
            "cosolvent_name": inp.cosolvent_name,
            "cosolvent_source": inp.cosolvent_source,
            "cosolvent_pct": (
                None if inp.cosolvent_pct is None else float(inp.cosolvent_pct)
            ),
        }
    )
    data["cosolvent_volume"] = quantity(result.cosolvent_volume)
    return inp, result, data


def solution_prepare(payload: dict) -> tuple[Any, list]:
    """母液配制端点（b-404）：与 CLI ``reagent solve`` 共用 core 与投影。

    b-692：接收溶剂 / 助溶剂（名称 + 来源）与助溶剂**占终体积百分比**。
    """
    _inp, _result, data = _prepare_solution_data(payload)
    return data, []


def _solution_record_dir(root: Path, record_id: str) -> Path:
    if (
        not record_id
        or record_id.startswith(".")
        or "/" in record_id
        or "\\" in record_id
    ):
        raise ApiError("E_USAGE", f"非法记录 id：{record_id!r}")
    return resolve_inside(root, f"{SOLUTION_RECORD_DIR}/{record_id}")


def _mark_record_readonly(directory: Path) -> None:
    for path in directory.rglob("*"):
        if path.is_file():
            try:
                os.chmod(path, 0o444)
            except OSError:
                pass


def _load_json_object(path: Path) -> Optional[dict]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _write_solution_record(root: Path, payload: dict, *, calc_version: str) -> str:
    """把一份配制结果落成 ``baselines/<record_id>/`` 不可变记录；返回 id。"""
    if not isinstance(payload, dict):
        raise ApiError("E_USAGE", "溶液配制产物必须是 JSON 对象")
    base = root / SOLUTION_RECORD_DIR
    base.mkdir(parents=True, exist_ok=True)
    chosen = ""
    for _ in range(SOLUTION_MAX_ID_ATTEMPTS):
        candidate = f"sol-{utc_stamp()}-{uuid.uuid4().hex[:6]}"
        if not (base / candidate).exists():
            chosen = candidate
            break
    else:
        raise ApiError("E_IO", "记录 id 连续冲突，放弃写入")
    record = dict(payload)
    record["schema_version"] = SOLUTION_SCHEMA_VERSION
    record["kind"] = SOLUTION_RECORD_KIND
    record["record_id"] = chosen
    record["calc_version"] = calc_version
    record["created_at"] = utc_iso()
    body = json.dumps(json_safe(record), ensure_ascii=False, indent=2).encode("utf-8")
    manifest = {
        "schema_version": SOLUTION_SCHEMA_VERSION,
        "kind": SOLUTION_RECORD_KIND,
        "record_id": chosen,
        "created_at": utc_iso(),
        "calc_version": calc_version,
        "artifacts": [{"path": SOLUTION_RECORD_NAME, "sha256": sha256_bytes(body)}],
    }
    staging = base / f".staging-{chosen}"
    if staging.exists():
        shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    try:
        (staging / SOLUTION_RECORD_NAME).write_bytes(body)
        write_json_atomic(staging / SOLUTION_MANIFEST_NAME, manifest)
        final = base / chosen
        if final.exists():
            raise ApiError("E_IO", f"记录已存在，不能覆盖：{chosen}")
        os.rename(staging, final)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    _mark_record_readonly(final)
    return chosen


def _read_solution_record(root: Path, record_id: str) -> Optional[dict]:
    """读回一条配制产物；kind 不符或清单缺失都返回 None。"""
    try:
        directory = _solution_record_dir(root, record_id)
    except ApiError:
        return None
    manifest = _load_json_object(directory / SOLUTION_MANIFEST_NAME)
    if not manifest or manifest.get("kind") != SOLUTION_RECORD_KIND:
        return None
    payload = _load_json_object(directory / SOLUTION_RECORD_NAME)
    if not payload or payload.get("kind") != SOLUTION_RECORD_KIND:
        return None
    return {"manifest": manifest, "payload": payload, "damaged": []}


def _iter_solution_records(root: Path) -> Iterator[dict]:
    base = root / SOLUTION_RECORD_DIR
    if not base.is_dir():
        return
    for directory in sorted(base.iterdir()):
        if not directory.is_dir() or directory.name.startswith("."):
            continue
        manifest = _load_json_object(directory / SOLUTION_MANIFEST_NAME)
        if not manifest or manifest.get("kind") != SOLUTION_RECORD_KIND:
            continue
        payload = _load_json_object(directory / SOLUTION_RECORD_NAME)
        if not payload:
            continue
        yield {"manifest": manifest, "payload": payload}


def _solution_reagent_prefill(data: dict) -> dict[str, Any]:
    """配制结果 → 试剂表单预填。只映射能明确的字段；其余留空由用户填（见报告）。"""
    inp = data.get("input") or {}
    return {
        "kind": "stock",
        "conc": inp.get("target_conc"),
        "unit": inp.get("conc_unit"),
        "solvent": inp.get("solvent_name") or "",
        "volume_ml": inp.get("target_vol"),
        "batch": "",
        "prepared_on": "",
        "expires_on": "",
        "entity_id": "",
    }


def solution_publish(payload: dict) -> tuple[Any, list]:
    """计算并落一份配制产物（只支持「配制」）；**不写试剂库**。"""
    _inp, _result, data = _prepare_solution_data(payload)
    root = _root(payload.get("path"))
    record = {
        "mode": "prepare",
        "input": data.get("input") or {},
        "result": {
            "solute_mass": data.get("solute_mass"),
            "solute_volume": data.get("solute_volume"),
            "solvent_volume": data.get("solvent_volume"),
            "cosolvent_volume": data.get("cosolvent_volume"),
            "purity_pct": data.get("purity_pct"),
            "solute_state": data.get("solute_state"),
        },
        "reagent_prefill": _solution_reagent_prefill(data),
    }
    record_id = _write_solution_record(root, record, calc_version=SOLUTION_CALC_VERSION)
    return {
        "record_id": record_id,
        "path": f"{SOLUTION_RECORD_DIR}/{record_id}",
        "record": record,
        "data": data,
    }, []


def solution_records(path: Optional[str]) -> tuple[Any, list]:
    """列出可导入的配制产物（kind=solution_prep）。"""
    root = _root(path)
    items = []
    for item in _iter_solution_records(root):
        payload = item["payload"]
        # 只导入「配制」结果；稀释 / 换算不落产物（母液→工作液链待定）。
        if payload.get("mode") != "prepare":
            continue
        items.append(
            {
                "record_id": payload.get("record_id"),
                "created_at": payload.get("created_at"),
                "calc_version": payload.get("calc_version"),
                "mode": payload.get("mode"),
                "input": payload.get("input") or {},
                "result": payload.get("result") or {},
                "reagent_prefill": payload.get("reagent_prefill") or {},
            }
        )
    return {"records": items}, []


def solution_convert(payload: dict) -> tuple[Any, list]:
    """浓度换算端点（b-404）。"""
    value = _required_float(payload, "value", "浓度值")
    from_unit = str(payload.get("from_unit") or "").strip()
    to_unit = str(payload.get("to_unit") or "").strip()
    if not from_unit or not to_unit:
        raise ApiError("E_USAGE", "缺少原单位或目标单位")
    try:
        converted = convert_concentration(
            value,
            from_unit,
            to_unit,
            solute_density=_optional_float(payload, "density"),
            solute_mw=_optional_float(payload, "mw"),
        )
    except ValueError as exc:
        raise ApiError("E_CALC_INVALID", str(exc)) from None
    return build_convert_payload(value, from_unit, to_unit, converted), []


def solution_dilute(payload: dict) -> tuple[Any, list]:
    """稀释计算端点（b-404）；``steps`` 为 ``1:10,1:100`` 时算连续多步。

    多步模式下 ``target_conc`` 可选：不给就由序列推导终浓度；给了则作为校验值，
    与推导值不一致 → ``E_CALC_INVALID``。单步模式仍需 ``target_conc`` 与单位。
    """
    stock = _required_float(payload, "stock_conc", "母液浓度")
    volume_ml = _required_float(payload, "volume_ml", "目标体积")
    stock_unit = str(payload.get("stock_unit") or "").strip()
    target_unit = str(payload.get("target_unit") or "").strip()
    if not stock_unit:
        raise ApiError("E_USAGE", "缺少母液单位")
    purity = _optional_float(payload, "purity")
    steps_text = payload.get("steps")
    try:
        steps = parse_dilution_steps(steps_text)
        if steps:
            target = _optional_float(payload, "target_conc")
            resolved_unit = target_unit or stock_unit
            series = calculate_dilution_series(
                stock,
                stock_unit,
                target,
                resolved_unit,
                steps,
                volume_ml,
                "ml",
                100.0 if purity is None else purity,
                solute_mw=_optional_float(payload, "mw"),
                solute_density=_optional_float(payload, "density"),
            )
            return (
                build_dilute_payload(
                    stock,
                    stock_unit,
                    target,
                    resolved_unit,
                    volume_ml,
                    "ml",
                    series=series,
                    steps=steps_text,
                ),
                [],
            )
        target = _required_float(payload, "target_conc", "目标浓度")
        if not target_unit:
            raise ApiError("E_USAGE", "缺少目标单位")
        result = calculate_dilution(
            stock,
            stock_unit,
            target,
            target_unit,
            volume_ml,
            "ml",
            100.0 if purity is None else purity,
            solute_mw=_optional_float(payload, "mw"),
            solute_density=_optional_float(payload, "density"),
        )
    except ValueError as exc:
        raise ApiError("E_CALC_INVALID", str(exc)) from None
    return (
        build_dilute_payload(
            stock, stock_unit, target, target_unit, volume_ml, "ml", result
        ),
        [],
    )


# --------------------------------------------------------------------------- #
# 环境暴露基准（b-425）
# --------------------------------------------------------------------------- #
def _multipliers_from(value: Any) -> Optional[list[float]]:
    if value is None or value == "":
        return None
    raw = value if isinstance(value, (list, tuple)) else re.split(r"[,，\s]+", str(value))
    values: list[float] = []
    for item in raw:
        text = str(item).strip()
        if not text:
            continue
        try:
            values.append(float(text))
        except ValueError:
            raise ApiError("E_USAGE", f"倍数区间不合法：{item!r}") from None
    return values or None


def exposure_baseline_add(payload: dict) -> tuple[Any, list]:
    """GUI 登记一条环境基准（append-only，写共享库；DOI 校验不阻断保存）。"""
    shared = settings_store.shared_library_path()
    if shared is None:
        raise ApiError(
            "E_SHARED_LIBRARY_UNSET",
            "请先在设置 → 存储位置 里选择跨项目共享库位置",
            hint="环境基准默认写共享库，才能跨项目复用",
            action="打开设置",
        )
    compound_id = str(payload.get("compound") or "").strip()
    name = str(payload.get("name") or "").strip()
    if not compound_id or not name:
        raise ApiError("E_USAGE", "登记环境基准需要化合物编号与名称")
    concentration = _required_float(payload, "concentration", "浓度")
    unit = str(payload.get("unit") or "").strip()
    if not unit:
        raise ApiError("E_USAGE", "缺少浓度单位")
    doi = normalize_doi(payload.get("doi")) or None
    source = Citation(doi=doi) if doi else None
    doi_check = None
    warnings: list = []
    if doi and payload.get("check_doi", True) is not False:
        doi_check = get_doi_checker().check(doi)
        if doi_check.verdict != "exists":
            warnings.append(
                _warn(
                    "W_DOI_UNCONFIRMED",
                    f"DOI 校验结论：{doi_check.verdict}（不阻断保存）",
                    {"doi": doi, "verdict": doi_check.verdict},
                )
            )
    baseline = EnvironmentalBaseline(
        id=str(payload.get("id") or "").strip(),
        compound={"id": compound_id, "name": name},
        medium=str(payload.get("medium") or ""),
        concentration=concentration,
        unit=unit,
        site=payload.get("site") or None,
        sampled_at=payload.get("sampled_at") or None,
        basis=payload.get("basis") or None,
        source=source,
        doi_check=doi_check,
        notes=payload.get("notes") or None,
    )
    with _write_session(payload.get("path")) as (root, _store):
        repository = get_baseline_repository(root, shared_root=shared)
        try:
            baseline = repository.add(baseline)
        except ValueError as exc:
            raise ApiError("E_CALC_INVALID", str(exc)) from None
        layer = repository.layer_of(baseline.id)
    return {"baseline": baseline_payload(baseline), "layer": layer}, warnings


def _sampled_range(value: str) -> Optional[tuple[date, date]]:
    """把采样时间解析成日期闭区间：支持 YYYY / YYYY-MM / YYYY-MM-DD。

    返回 ``(start, end)``；格式不认识或日期非法时返回 ``None``（调用方退回字符串比较）。
    """
    text = str(value or "").strip()
    match = re.fullmatch(r"(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?", text)
    if not match:
        return None
    try:
        year = int(match.group(1))
        if match.group(2) is None:
            return (date(year, 1, 1), date(year, 12, 31))
        month = int(match.group(2))
        if match.group(3) is None:
            return (date(year, month, 1), date(year, month, monthrange(year, month)[1]))
        day = int(match.group(3))
        exact = date(year, month, day)
        return (exact, exact)
    except ValueError:
        return None


def exposure_baselines(
    path: Optional[str],
    site: Optional[str] = None,
    sampled_after: Optional[str] = None,
    sampled_before: Optional[str] = None,
) -> tuple[Any, list]:
    """列出环境基准（项目内 + 已配置共享库）；供 GUI 独立视图。

    ``site`` 子串匹配（不分大小写）；``sampled_after`` / ``sampled_before`` 是
    采样时间闭区间，支持 YYYY / YYYY-MM / YYYY-MM-DD 粒度（如 ``2014-12`` 与
    ``2014-12-01`` 按整月区间比较，不会被误排除）；填了时间范围时没填
    ``sampled_at`` 的基准不出现。
    """
    root = _root(path)
    repository = get_baseline_repository(
        root, shared_root=settings_store.shared_library_path()
    )
    needle = str(site or "").strip().casefold()
    after = str(sampled_after or "").strip()
    before = str(sampled_before or "").strip()
    after_range = _sampled_range(after) if after else None
    before_range = _sampled_range(before) if before else None
    items: list[dict] = []
    for item in repository.list():
        payload = baseline_payload(item)
        if needle and needle not in str(payload.get("site") or "").casefold():
            continue
        if after or before:
            sampled = str(payload.get("sampled_at") or "").strip()
            if not sampled:
                continue
            sampled_range = _sampled_range(sampled)
            if (
                sampled_range is not None
                and (not after or after_range is not None)
                and (not before or before_range is not None)
            ):
                if after_range is not None and sampled_range[1] < after_range[0]:
                    continue
                if before_range is not None and sampled_range[0] > before_range[1]:
                    continue
            elif (after and sampled < after) or (before and sampled > before):
                # 无法规范化到日期区间（如自定义自由文本）时保留旧的字符串闭区间口径。
                continue
        items.append(payload)
    return items, []


def exposure_baseline_ref(payload: dict) -> tuple[Any, list]:
    """把一条环境基准引用到 Study 或某个 Experiment：存 id + 引用时快照（b-440）。"""
    baseline_id = str(payload.get("baseline_id") or payload.get("baseline") or "").strip()
    if not baseline_id:
        raise ApiError("E_USAGE", "缺少环境基准 id")
    exp_id = str(payload.get("exp_id") or payload.get("exp") or "").strip() or None
    with _write_session(payload.get("path")) as (root, store):
        repository = get_baseline_repository(
            root, shared_root=settings_store.shared_library_path()
        )
        baseline = repository.get(baseline_id)
        if baseline is None:
            raise ApiError("E_NOT_FOUND", f"环境基准不存在：{baseline_id}")
        ref = make_baseline_ref(baseline)
        if exp_id:
            project = store.load()
            experiment, entry, exp_path = _find_experiment(root, project, exp_id)
            refs = list(experiment.exposure_baselines or [])
            if any(item.id == ref.id for item in refs):
                raise ApiError(
                    "E_DUPLICATE", f"实验 {exp_id} 已引用环境基准 {ref.id}"
                )
            refs.append(ref)
            experiment.exposure_baselines = refs
            issues = validate_experiment(
                experiment,
                filename=entry.file,
                known_plate_ids={plate.id for plate in store.list_plates()}
                | set(experiment.plate_ids or []),
            )
            if issues:
                raise ApiError(
                    "E_SCHEMA_INVALID",
                    "; ".join(issue.message for issue in issues),
                    details={"issues": [issue.to_dict() for issue in issues]},
                )
            backup_before_overwrite(exp_path, root)
            write_json_atomic(exp_path, experiment.to_dict())
            target: dict = {"target": "experiment", "exp_id": exp_id}
        else:
            project = store.load()
            refs = list(project.study.exposure_baselines or [])
            if any(item.id == ref.id for item in refs):
                raise ApiError("E_DUPLICATE", f"Study 已引用环境基准 {ref.id}")
            refs.append(ref)
            project.study.exposure_baselines = refs
            store.save(project)
            target = {"target": "study"}
    return {**target, "ref": ref.to_dict()}, []


def exposure_convert(payload: dict) -> tuple[Any, list]:
    """按环境基准换算并落一条 ``baselines/`` 记录（与 CLI ``exposure convert`` 同口径）。"""
    baseline_id = str(payload.get("baseline_id") or payload.get("baseline") or "").strip()
    if not baseline_id:
        raise ApiError("E_USAGE", "缺少环境基准 id")
    out_unit = str(payload.get("out_unit") or "ug/l")
    multipliers = _multipliers_from(payload.get("multipliers"))
    level_doi = normalize_doi(payload.get("level_doi")) or None
    logkow_doi = normalize_doi(payload.get("logkow_doi")) or None
    for label, doi in (("倍数依据", level_doi), ("logKow 来源", logkow_doi)):
        if doi and not is_valid_doi(doi):
            raise ApiError("E_USAGE", f"{label} DOI 格式不合法：{doi!r}")
    warnings: list = []
    level_doi_check = None
    logkow_doi_check = None
    if payload.get("check_doi", True) is not False:
        checker = get_doi_checker()
        if level_doi:
            level_doi_check = checker.check(level_doi)
        if logkow_doi:
            logkow_doi_check = checker.check(logkow_doi)
        for label, check in (
            ("倍数依据 DOI", level_doi_check),
            ("logKow 来源 DOI", logkow_doi_check),
        ):
            if check is not None and check.verdict != "exists":
                warnings.append(
                    _warn(
                        "W_DOI_UNCONFIRMED",
                        f"{label}校验结论：{check.verdict}（不阻断保存）",
                        {"doi": check.doi, "verdict": check.verdict},
                    )
                )

    with _write_session(payload.get("path")) as (root, _store):
        repository = get_baseline_repository(
            root, shared_root=settings_store.shared_library_path()
        )
        baseline = repository.get(baseline_id)
        if baseline is None:
            raise ApiError("E_NOT_FOUND", f"环境基准不存在：{baseline_id}")
        f_oc = _optional_float(payload, "f_oc")
        koc = _optional_float(payload, "koc")
        logkow = _optional_float(payload, "logkow")
        method_id = str(payload.get("method") or "").strip() or None
        doc = _optional_float(payload, "doc")
        mw = _optional_float(payload, "mw")

        estimate = None
        method = None
        partition = None
        try:
            if baseline.medium in SOLID_MEDIA:
                if f_oc is None:
                    raise ApiError("E_USAGE", "沉积物 / 土壤基准换算需要有机碳分数")
                if koc is None:
                    if logkow is None or not method_id:
                        raise ApiError(
                            "E_USAGE", "缺少 Koc；改用 logKow + 估算方法由经验式估算"
                        )
                    estimate = estimate_koc(method_id, logkow)
                    koc = estimate.koc
                elif method_id:
                    method = get_koc_method(method_id)
                basis = payload.get("basis") or baseline.basis
                if not basis:
                    raise ApiError("E_CALC_INVALID", "基准需指明干重或湿重")
                partition = equilibrium_partitioning(
                    baseline.concentration,
                    baseline.unit,
                    f_oc,
                    koc,
                    medium=baseline.medium,
                    basis=basis,
                    doc_kg_l=doc,
                    logkow=logkow,
                    mw_g_mol=mw,
                    out_unit=out_unit,
                )
                applicability = ""
                if estimate is not None:
                    applicability = estimate.applicability_note
                elif method is not None and logkow is not None:
                    applicability = method.applicability(logkow)
                if applicability:
                    warnings.append(
                        _warn(
                            "W_KOC_APPLICABILITY",
                            applicability,
                            {
                                "formula_id": (estimate.method if estimate else method).formula_id,
                                "logkow": logkow,
                            },
                        )
                    )
                base = {
                    "concentration": partition.c_free,
                    "unit": partition.c_free_unit,
                    "medium": partition.medium,
                    "basis": partition.basis,
                }
            else:
                converted = convert_concentration(
                    baseline.concentration, baseline.unit, out_unit
                )
                base = {
                    "concentration": converted,
                    "unit": out_unit,
                    "medium": baseline.medium,
                    "basis": baseline.basis,
                }
                if logkow is not None:
                    warnings.append(
                        _warn("W_EXPOSURE_IGNORED", "水体基准不做平衡分配，logKow / Koc 未使用")
                    )
            levels = suggested_levels(
                base["concentration"],
                base["unit"],
                multipliers=multipliers,
                medium=base["medium"],
                basis=base["basis"],
            )
        except ValueError as exc:
            raise ApiError("E_CALC_INVALID", str(exc)) from None

        data = conversion_payload(
            baseline,
            partition=partition,
            estimate=estimate,
            method=method,
            koc=koc,
            f_oc=f_oc,
            doc_kg_l=doc,
            mw_g_mol=mw,
            logkow=logkow,
            logkow_doi=logkow_doi,
            logkow_doi_check=logkow_doi_check,
            levels=levels,
            base=base,
            level_doi=level_doi,
            level_doi_check=level_doi_check,
        )
        if payload.get("record", True) is not False:
            record_id = get_record_channel(
                root, key="exposure_baselines"
            ).write(data)
            data["record_id"] = record_id
        return data, warnings


def exposure_records(path: Optional[str]) -> tuple[Any, list]:
    """列出环境基准换算记录；``baselines/`` 与溶液配制产物共用目录，按 kind 过滤。"""
    root = _root(path)
    items: list[dict] = []
    base = root / "baselines"
    if base.is_dir():
        for directory in sorted(base.iterdir()):
            if not directory.is_dir() or directory.name.startswith("."):
                continue
            manifest = _load_json_object(directory / "manifest.json")
            if not manifest or manifest.get("kind") != "exposure_calculation":
                continue
            items.append(
                {
                    "record_id": manifest.get("record_id") or directory.name,
                    "created_at": manifest.get("created_at"),
                    "calc_version": manifest.get("calc_version"),
                }
            )
    return {"records": items}, []


def exposure_methods() -> tuple[Any, list]:
    return {
        "methods": [method_payload(item) for item in registered_koc_methods()],
        "default_multipliers": list(DEFAULT_MULTIPLIERS),
    }, []


def exposure_record(path: Optional[str], record_id: Optional[str]) -> tuple[Any, list]:
    root = _root(path)
    if not record_id:
        raise ApiError("E_USAGE", "缺少记录 id")
    record = get_record_channel(root, key="exposure_baselines").read(record_id)
    if (
        record is None
        or (record.get("manifest") or {}).get("kind") != "exposure_calculation"
    ):
        raise ApiError("E_NOT_FOUND", f"换算记录不存在：{record_id}")
    return record, []


# --------------------------------------------------------------------------- #
# 实验记录（b-559）：GUI 与 CLI ``record list/show/add`` 返回同一份结构
# --------------------------------------------------------------------------- #
def experiment_records(
    path: Optional[str],
    kind: Optional[str] = None,
    since: Optional[str] = None,
    until: Optional[str] = None,
    query: Optional[str] = None,
    history: Optional[str] = None,
    exp: Optional[str] = None,
) -> tuple[Any, list]:
    """列出实验记录；过滤口径与 ``record list`` 相同（exp / kind / 日期区间 / 关键词）。

    ``exp`` **必填**（b-583 用户补充拍板）：取具体 ``exp_id`` 时只列该实验的记录；
    取字面量 ``all`` 时才列全部记录。**不传 / 空值直接报错**——不是默认全部、也不是
    默认当前实验。GUI 从实验节点进入时传该实验的 ``exp_id``。
    """
    root = _root(path)
    wanted_exp = str(exp or "").strip()
    if not wanted_exp:
        raise ApiError("E_USAGE", "缺少 exp：请给出实验 exp_id 或 all")
    since_date = _reagent_date(since, "起始日期")
    until_date = _reagent_date(until, "结束日期")
    # b-1092：记录列表经正式服务 record.query 读取（过滤口径不变）。
    items = get_service(RECORD_QUERY).list(
        root,
        exp=wanted_exp,
        kind=kind,
        since=since_date,
        until=until_date,
        q=query,
        history=history,
    )
    return items, []


def record_groups_get(path: Optional[str]) -> tuple[Any, list]:
    """读取项目根 ``record_groups.json``（b-1535 记录归类文件夹）。"""
    from adapters.storage.dir_manifest import record_groups as groups_store

    root = _root(path)
    return groups_store.read_record_groups(root), []


def record_groups_post(payload: dict) -> tuple[Any, list]:
    """记录归类文件夹写操作（b-1535）：create / rename / delete / assign。

    走项目写锁与原子写；assign 校验记录存在且归类与记录属于同一实验。
    b-1715 F6：create 校验实验存在（不存在报 E_NOT_FOUND，不写 record_groups.json）；
    同实验同名归类由存储层拒绝（E_USAGE）；删除后同实验剩余归类 order 重排连续。
    """
    from adapters.storage.dir_manifest import record_groups as groups_store

    action = str(payload.get("action") or "").strip()
    try:
        with _write_session(payload.get("path")) as (root, store):
            if action == "create":
                experiment = str(payload.get("experiment") or "").strip()
                if experiment:
                    project = store.load()
                    if not any(
                        entry.exp_id == experiment
                        for entry in project.study.experiments
                    ):
                        raise ApiError(
                            "E_NOT_FOUND",
                            f"实验不存在：{experiment}",
                            hint="先用 experiment list 查看已有实验",
                        )
                saved, group = groups_store.create_group(
                    root, payload.get("experiment"), payload.get("name")
                )
                result: Any = {**saved, "group": group}
            elif action == "rename":
                result = groups_store.rename_group(
                    root, payload.get("group_id"), payload.get("name")
                )
            elif action == "delete":
                result = groups_store.delete_group(root, payload.get("group_id"))
            elif action == "assign":
                record_id = str(payload.get("record_id") or "").strip()
                group_id = str(payload.get("group_id") or "").strip()
                if record_id and group_id:
                    root_path = root
                    groups = groups_store.read_record_groups(root_path)
                    target = next(
                        (g for g in groups["groups"] if g["id"] == group_id), None
                    )
                    if target is None:
                        raise ValueError(f"归类不存在：{group_id!r}")
                    channel = get_record_channel(root, key="experiment_records")
                    record = channel.read(record_id)
                    if record is None:
                        raise ApiError("E_NOT_FOUND", f"实验记录不存在：{record_id}")
                    record_exp = (record.get("payload") or {}).get("experiment")
                    if target["experiment"] != record_exp:
                        raise ApiError(
                            "E_USAGE",
                            f"归类属于实验 {target['experiment']!r}，记录属于 {record_exp!r}",
                            hint="只能把记录归入同一实验的归类",
                        )
                result = groups_store.assign_record(root, record_id, group_id)
            elif action == "reorder":
                # b-1543：归类文件夹拖拽排序 / 右键上移下移。
                result = groups_store.reorder_groups(
                    root, payload.get("experiment"), payload.get("ids")
                )
            else:
                raise ApiError("E_USAGE", f"未知归类操作：{action!r}")
            design_events.emit(
                design_events.RECORDS_CHANGED,
                {
                    "project": str(root),
                    "record_id": str(payload.get("record_id") or ""),
                    "experiment": str(payload.get("experiment") or ""),
                    "action": f"groups:{action}",
                },
            )
    except ValueError as exc:
        raise ApiError("E_USAGE", str(exc)) from None
    return result, []


def experiment_record(
    path: Optional[str], record_id: Optional[str], preview: Optional[str] = None
) -> tuple[Any, list]:
    """取一条实验记录：与 ``record show`` 相同，带前 N 行预览。"""
    root = _root(path)
    if not record_id:
        raise ApiError("E_USAGE", "缺少记录 id")
    try:
        limit = int(preview) if preview not in (None, "") else 10
    except (TypeError, ValueError):
        raise ApiError("E_USAGE", f"preview 需要整数：{preview!r}") from None
    channel = get_record_channel(root, key="experiment_records")
    record = get_service(RECORD_QUERY).get(root, record_id)
    if record is None:
        raise ApiError("E_NOT_FOUND", f"实验记录不存在：{record_id}")
    table_map = _record_table_map(record)
    rows = table_map.get(1, [])
    payload = record.get("payload") or {}
    data = {
        "record": payload,
        "rows": rows,
        "row_count": sum(len(item) for item in table_map.values()),
        "preview": rows[: max(limit, 0)],
        "damaged": record.get("damaged") or [],
    }
    # b-844：每张表的可编辑数据与元信息（旧记录只有一条 index=1）。
    data["tables"] = [
        {
            "index": int(record_tables.get("index")),
            "file": record_tables.get("file"),
            "name": record_tables.get("name") or "",
            "series": record_tables.get("series") or [],
            "row_count": len(table_map.get(int(record_tables.get("index")), [])),
            "rows": table_map.get(int(record_tables.get("index")), []),
        }
        for record_tables in (record.get("tables") or [])
    ]
    # b-836：变量 / 公式与派生预览。派生值只现算，绝不写回记录目录；
    # 公式有错时把错误放在 ``preprocess_error``，记录本身照常可读。
    variables = payload.get("variables") or []
    formulas = payload.get("formulas") or []
    data["variables"] = variables
    data["formulas"] = formulas
    # b-880：数据禁用只影响派生现算（详情里的原始行照常显示，值不删）。
    exclusions = _record_exclusions(payload)
    derived_table_map = table_map
    disabled_matches: list[tuple[int, str, str]] = []
    disabled_unlocated: list[tuple[int, str, int]] = []
    if exclusions:
        derived_table_map, disabled_matches, disabled_unlocated = _filter_disabled_rows(
            table_map, exclusions
        )
    data["disabled_groups"] = list(
        dict.fromkeys(group for _table, group, _reason in disabled_matches)
    )
    # b-885：定位不到的禁用标记（重复组名等）按未禁用处理，但要可见。
    data["disabled_unlocated"] = [
        {"table": table_index, "group": group, "count": count}
        for table_index, group, count in disabled_unlocated
    ]
    raw_series = _series_names(_flatten_table_rows(table_map))
    derived_series: list[str] = []
    derived_rows: list[dict] = []
    preprocess_error = ""
    preprocess_error_code = ""
    preprocess_warnings: list[str] = []
    if formulas:
        try:
            derived_rows, preprocess_warnings = compute_derived_rows(
                derived_table_map, variables, formulas
            )
            derived_series = _series_names(derived_rows)
        except (FormulaError, ValueError, ArithmeticError) as exc:
            preprocess_error = str(exc)
            preprocess_error_code = "E_FORMULA"
            derived_series = [
                str(item.get("name") or "").strip()
                for item in formulas
                if str(item.get("name") or "").strip()
            ]
    data["derived_rows"] = derived_rows
    data["derived_by_table"] = _derived_by_table(derived_rows, formulas)
    data["derived_series"] = derived_series
    data["preprocess_error"] = preprocess_error
    data["preprocess_error_code"] = preprocess_error_code
    data["preprocess_warnings"] = preprocess_warnings
    data["series"] = raw_series + [name for name in derived_series if name not in raw_series]
    # kind=qpcr 的记录额外给一份还原后的 qpcr-results 形状，GUI 结果页可直接
    # 回看分组聚合与板图（b-605）。
    if payload.get("kind") == "qpcr":
        data["qpcr_results"] = qpcr_rows_to_result(rows)
    # b-773：反查「谁引用了本篇记录」（refs.records）——实验记录详情据此显示
    # 「关联结果录入」，让结果录入不孤立。b-1109 起 LC50 录入迁入记录表单、不再写
    # refs.records；该只读反查为旧记录兼容保留。只读扫描，不改任何文件。
    data["linked_records"] = _linked_records(channel, record)
    return data, []


def experiment_record_preprocess(payload: dict) -> tuple[Any, list]:
    """公式当场校验 + 派生预览（b-836）：**只读**，不写记录目录。

    两种入参：
    - ``{path, record_id}``：按已保存记录现算；
    - ``{rows, variables, formulas}``：表单里尚未保存的数据直接算（不需要项目路径）。

    返回 ``{variables, formulas, raw_series, derived_series, series,
    derived_rows, warnings, error}``。公式有错时 ``error`` 是中文说明、HTTP 仍 200
    ——界面拿来当场显示，不用异常打断输入。
    """
    payload = payload or {}
    record_id = str(payload.get("record_id") or "").strip()
    record_payload: dict[str, Any] = {}
    table_names: dict[int, str] = {}
    if payload.get("tables") is not None:
        try:
            table_map = normalize_table_map(payload.get("tables"))
        except ValueError as exc:
            raise ApiError("E_USAGE", str(exc)) from None
        for index, item in enumerate(payload.get("tables") or [], start=1):
            if isinstance(item, dict):
                name = str(item.get("name") or item.get("series") or "").strip()
                if name:
                    table_names[index] = name
    elif record_id:
        root = _root(payload.get("path"))
        record = get_service(RECORD_QUERY).get(root, record_id)
        if record is None:
            raise ApiError("E_NOT_FOUND", f"实验记录不存在：{record_id}")
        record_payload = record.get("payload") or {}
        table_map = _record_table_map(record)
        for item in record.get("tables") or []:
            try:
                index = int(item.get("index"))
            except (TypeError, ValueError):
                continue
            name = str(item.get("name") or "").strip()
            if name:
                table_names[index] = name
    else:
        try:
            rows = normalize_rows(payload.get("rows"))
        except ValueError as exc:
            raise ApiError("E_USAGE", str(exc)) from None
        table_map = {1: rows}
    variables = (
        payload.get("variables")
        if "variables" in payload and payload.get("variables") is not None
        else (record_payload.get("variables") or [])
    )
    formulas = (
        payload.get("formulas")
        if "formulas" in payload and payload.get("formulas") is not None
        else (record_payload.get("formulas") or [])
    )
    # b-880：表单带了禁用标记就按语义坐标剔除（被禁用格的派生值视为缺失、不产出）。
    exclusions = payload.get("exclusions")
    if exclusions is None:
        exclusions = record_payload.get("exclusions")
    exclusions = [item for item in exclusions if isinstance(item, dict)] if isinstance(
        exclusions, list
    ) else []
    derived_table_map = table_map
    disabled_matches: list[tuple[int, str, str]] = []
    disabled_unlocated: list[tuple[int, str, int]] = []
    if exclusions:
        derived_table_map, disabled_matches, disabled_unlocated = _filter_disabled_rows(
            table_map, exclusions
        )
    raw_series = _series_names(_flatten_table_rows(table_map))
    derived_rows: list[dict] = []
    warnings: list[str] = []
    error = ""
    error_code = ""
    try:
        variables = normalize_variables(variables)
        formulas = normalize_formulas(formulas)
        derived_rows, warnings = compute_derived_rows(derived_table_map, variables, formulas)
        derived_series = _series_names(derived_rows)
    except (FormulaError, ValueError, ArithmeticError) as exc:
        error = str(exc)
        error_code = "E_FORMULA"
        derived_series = []
        for item in formulas if isinstance(formulas, (list, tuple)) else []:
            name = str((item or {}).get("name") or "").strip()
            if name:
                derived_series.append(name)
    return (
        {
            "record_id": record_id or None,
            "variables": variables if isinstance(variables, list) else [],
            "formulas": formulas if isinstance(formulas, list) else [],
            "tables": [
                {
                    "index": index,
                    "name": table_names.get(index) or "",
                    "series": _series_names(table_map[index]),
                    "row_count": len(table_map[index]),
                }
                for index in sorted(table_map)
            ],
            "raw_series": raw_series,
            "derived_series": derived_series,
            "series": raw_series
            + [name for name in derived_series if name not in raw_series],
            "derived_rows": derived_rows,
            "derived_by_table": _derived_by_table(derived_rows, formulas),
            "disabled_groups": list(
                dict.fromkeys(group for _table, group, _reason in disabled_matches)
            ),
            "disabled_unlocated": [
                {"table": table_index, "group": group, "count": count}
                for table_index, group, count in disabled_unlocated
            ],
            "warnings": warnings,
            "error": error,
            "error_code": error_code,
        },
        [],
    )


def _linked_records(channel: Any, record: dict[str, Any]) -> list[dict[str, Any]]:
    """引用 ``record`` 的当前版本记录（``refs.records`` 含它的 record_id）。

    与 ``core.design.references.references_to`` 同口径的只读反查；这里走记录通道
    而不是目录扫描，因为删除 / 改名阻断本轮不做（references.py 只扫试剂面）。
    b-1109：新 LC50 记录不再写 ``refs.records``；保留本函数供旧记录兼容反查。
    """
    payload = record.get("payload") or {}
    target = str(payload.get("record_id") or "").strip()
    if not target:
        return []
    linked: list[dict[str, Any]] = []
    for item in channel.list():
        other_id = item.get("record_id")
        if not other_id or other_id == target:
            continue
        other = channel.read(other_id)
        refs = ((other or {}).get("payload") or {}).get("refs") or {}
        record_refs = refs.get("records") if isinstance(refs, dict) else None
        if not isinstance(record_refs, (list, tuple)) or target not in record_refs:
            continue
        linked.append(
            {
                "record_id": other_id,
                "kind": item.get("kind"),
                "date": item.get("date"),
                "summary": item.get("summary"),
                "row_count": item.get("row_count"),
            }
        )
    return linked


def experiment_record_export(
    path: Optional[str], record_id: Optional[str]
) -> tuple[bytes, str]:
    """把一条实验记录导成 xlsx 原始字节（GUI 下载用，按指标分 sheet）。"""
    root = _root(path)
    if not record_id:
        raise ApiError("E_USAGE", "缺少记录 id")
    record = get_record_channel(root, key="experiment_records").read(record_id)
    if record is None:
        raise ApiError("E_NOT_FOUND", f"实验记录不存在：{record_id}")
    tables = record.get("tables") or []
    blob = build_record_workbook(
        record.get("payload") or {},
        record.get("rows") or [],
        tables if len(tables) > 1 else None,
    )
    return blob, XLSX_MEDIA_TYPE


def _record_refs_payload(payload: dict, prior_refs: Any = None) -> Any:
    """记录 refs：``payload.refs`` + 可选顶层 ``raw``（b-752）。

    GUI 保存 qPCR 记录时把落盘的原始文件相对路径放在顶层 ``raw``（字符串或数组），
    这里并入 ``refs.raw``，与 CLI 的 ``refs.raw`` 同一形态。修订未给 ``raw`` 时沿用
    旧版本 ``refs.raw``，避免改元信息把追溯键丢掉。未给任何 raw 时原样返回 ``refs``。
    """
    refs = payload.get("refs")
    raw = payload.get("raw") if "raw" in payload else None
    if raw is None and isinstance(prior_refs, dict):
        raw = prior_refs.get("raw")
    if raw is None:
        return refs
    merged = dict(refs) if isinstance(refs, dict) else {}
    merged["raw"] = raw if isinstance(raw, list) else [raw]
    return merged


def _validate_record_refs_experiment(
    channel: Any, refs: Any, experiment: str
) -> None:
    """``refs.records`` 里的记录必须属于本记录所在的实验（b-776）。

    与 analysis 端点 ``_analysis_record_rows`` 同一口径：读到被引用记录时校验
    ``payload.experiment``，越界报 ``E_USAGE`` + 「记录 X 属于 Y，不是 Z」。
    ⚠️ **悬空 id 放过**（既有拍板）：读不到（``None``）就跳过——「引用的记录不存在」
    与「引用了别的实验的记录」是两回事，这里只管后者。
    """
    if not isinstance(refs, dict):
        return
    targets = refs.get("records")
    if not isinstance(targets, (list, tuple)):
        return
    for target in targets:
        referenced = channel.read(str(target))
        if referenced is None:
            continue
        referenced_exp = (referenced.get("payload") or {}).get("experiment")
        if referenced_exp != experiment:
            raise ApiError(
                "E_USAGE",
                f"记录 {target} 属于 {referenced_exp!r}，不是 {experiment!r}",
                hint="关联记录只能选同一实验的记录",
            )


def experiment_record_add(payload: dict) -> tuple[Any, list]:
    """新增一条实验记录；走项目锁与记录通道（不绕过通道写目录）。

    给出 ``qpcr_results``（``QpcrResult.to_dict()`` 形状）时，服务端把它转成
    记录长表并默认 ``kind="qpcr"``、把 QC 摘要写进 ``notes``（b-605）。
    """
    qpcr_results = payload.get("qpcr_results")
    rows = payload.get("rows")
    kind = payload.get("kind")
    summary = payload.get("summary")
    notes = payload.get("notes")
    if qpcr_results is not None:
        if not isinstance(qpcr_results, dict) or not isinstance(
            qpcr_results.get("wells"), list
        ):
            raise ApiError("E_SCHEMA_INVALID", "qpcr_results 缺少 wells 列表")
        if rows:
            raise ApiError(
                "E_USAGE", "qpcr_results 与 rows 不能同时给：二选一",
                hint="qpcr_results 由服务端转成长表",
            )
        rows = qpcr_result_to_rows(qpcr_results)
        kind = kind or "qpcr"
        summary = summary or (
            f"qPCR 聚合结果（{len(qpcr_results.get('groups') or [])} 组×基因，"
            f"{len(qpcr_results.get('wells') or [])} 孔）"
        )
        notes = notes or qpcr_result_summary_text(qpcr_results)
    date_value = _reagent_date(payload.get("date"), "实验日期")
    date_end_value = _reagent_date(payload.get("date_end"), "结束日期")
    if date_end_value is not None:
        if date_value is None:
            raise ApiError("E_USAGE", "date_end 需要同时给出 date 开始日")
        if date_end_value < date_value:
            raise ApiError(
                "E_USAGE", f"date_end 不能早于 date：{date_end_value} < {date_value}"
            )
    meta = normalize_meta(
        experiment=payload.get("experiment"),
        kind=kind,
        # b-1535 attempt-3：新建不默认今天；日期表示真实实验日期（可空）。
        date=date_value,
        date_end=date_end_value,
        operator=payload.get("operator"),
        purpose=payload.get("purpose"),
        summary=summary,
        # b-812：观察时点（整数天）；非慢性记录不给即为空。
        timepoint=payload.get("timepoint"),
        notes=notes,
        method=payload.get("method"),
        instrument=payload.get("instrument"),
        photos=payload.get("photos"),
        refs=_record_refs_payload(payload),
        lc50=payload.get("lc50"),
        antioxidant=payload.get("antioxidant"),
        # b-1535：标题与四部分自由文本（可选；空值不落键）。
        title=payload.get("title"),
        objective_text=payload.get("objective_text"),
        materials_text=payload.get("materials_text"),
        results_text=payload.get("results_text"),
        analysis_text=payload.get("analysis_text"),
    )
    with _write_session(payload.get("path")) as (root, _store):
        channel = get_record_channel(root, key="experiment_records")
        _validate_record_refs_experiment(channel, meta.get("refs"), meta["experiment"])
        try:
            record_id = channel.write(
                {
                    "meta": meta,
                    "rows": rows,
                    # b-836：记录级变量与派生公式（可选；空数组不落键）。
                    "variables": payload.get("variables"),
                    "formulas": payload.get("formulas"),
                    # b-844：多张原始表（可选；只给一张时不写 tables 元数据）。
                    "tables": payload.get("tables"),
                    # b-880：数据禁用标记（可选；空数组 / 缺省不落键）。
                    "exclusions": payload.get("exclusions"),
                    # b-1109 attempt-2：LC50 录入参数（可选；缺省不落键）。
                    "lc50": payload.get("lc50"),
                    # b-1550：抗氧化酶活性参数与结果摘要（可选；缺省不落键）。
                    "antioxidant": payload.get("antioxidant"),
                }
            )
        except FormulaError as exc:
            raise ApiError("E_FORMULA", str(exc), hint="检查变量与公式") from None
        except ValueError as exc:
            raise ApiError("E_USAGE", str(exc)) from None
        design_events.emit(
            design_events.RECORDS_CHANGED,
            {
                "project": str(root),
                "record_id": record_id,
                "experiment": meta["experiment"],
                "action": "add",
            },
        )
    if isinstance(payload.get("tables"), (list, tuple)):
        row_count = sum(
            len(item.get("rows") or [])
            for item in payload.get("tables") or []
            if isinstance(item, dict)
        )
    else:
        row_count = len(rows) if isinstance(rows, list) else 0
    return (
        {
            "record_id": record_id,
            "path": f"records/{record_id}",
            "experiment": meta["experiment"],
            "kind": meta["kind"],
            "date": meta["date"],
            "date_end": meta.get("date_end"),
            "rows": row_count,
            "written": True,
        },
        [],
    )


def experiment_record_revise(payload: dict) -> tuple[Any, list]:
    """修订一条实验记录：只增不改，写新版本并记 ``supersedes``。

    与 CLI ``record revise`` 走**同一个通道方法**（``RevisableRecordChannel.revise``），
    返回字段也一致：``record_id`` 是新版本 id、``revises`` 是被修订的旧 id。
    未给出的过程信息与长表沿用旧版本（同 CLI 语义）。
    """
    record_id = str(payload.get("record_id") or "").strip()
    if not record_id:
        raise ApiError("E_USAGE", "缺少记录 id")

    def supplied(field: str) -> bool:
        return field in payload and payload.get(field) is not None

    with _write_session(payload.get("path")) as (root, _store):
        channel = get_record_channel(root, key="experiment_records")
        old = channel.read(record_id)
        if old is None:
            raise ApiError("E_NOT_FOUND", f"实验记录不存在：{record_id}")
        if not hasattr(channel, "revise"):
            raise ApiError("E_UNSUPPORTED", "该记录通道不支持修订")
        prior = old.get("payload") or {}
        if supplied("date"):
            # 显式给空串表示清空日期；未给沿用旧版本。
            date_value = _reagent_date(payload.get("date"), "实验日期")
        else:
            date_value = prior.get("date")
        date_end_value = (
            _reagent_date(payload.get("date_end"), "结束日期")
            if supplied("date_end")
            else prior.get("date_end")
        )
        meta = {
            "experiment": payload.get("experiment") if supplied("experiment") else prior.get("experiment"),
            "kind": payload.get("kind") if supplied("kind") else prior.get("kind"),
            "date": date_value,
            "date_end": date_end_value,
            "operator": payload.get("operator") if supplied("operator") else prior.get("operator"),
            "purpose": payload.get("purpose") if supplied("purpose") else prior.get("purpose"),
            "summary": payload.get("summary") if supplied("summary") else prior.get("summary"),
            "timepoint": (
                payload.get("timepoint") if supplied("timepoint") else prior.get("timepoint")
            ),
            "notes": payload.get("notes") if supplied("notes") else prior.get("notes"),
            "method": payload.get("method") if supplied("method") else prior.get("method"),
            "instrument": (
                payload.get("instrument") if supplied("instrument") else prior.get("instrument")
            ),
            "photos": payload.get("photos") if supplied("photos") else (prior.get("photos") or []),
            "refs": _record_refs_payload(payload, prior.get("refs")) if (supplied("refs") or supplied("raw")) else (prior.get("refs") or {}),
            # b-1109 attempt-2：LC50 录入参数未给时沿用旧版本；给对象则覆盖。
            "lc50": payload.get("lc50") if supplied("lc50") else prior.get("lc50"),
            # b-1550：抗氧化酶活性对象未给时沿用旧版本；给对象则覆盖。
            "antioxidant": (
                payload.get("antioxidant") if supplied("antioxidant") else prior.get("antioxidant")
            ),
            # b-1535：标题与四部分自由文本，未给时沿用旧版本。
            "title": payload.get("title") if supplied("title") else prior.get("title"),
            "objective_text": (
                payload.get("objective_text") if supplied("objective_text") else prior.get("objective_text")
            ),
            "materials_text": (
                payload.get("materials_text") if supplied("materials_text") else prior.get("materials_text")
            ),
            "results_text": (
                payload.get("results_text") if supplied("results_text") else prior.get("results_text")
            ),
            "analysis_text": (
                payload.get("analysis_text") if supplied("analysis_text") else prior.get("analysis_text")
            ),
        }
        # b-844：多表修订。给了 tables 以它为准；只给 rows 时是单表；
        # 两者都没给时沿用旧版本的全部表（不能把表 2 之后静默丢掉）。
        if supplied("tables"):
            tables = payload.get("tables")
            rows = None
        elif supplied("rows"):
            tables = None
            rows = payload.get("rows")
        elif len(old.get("tables") or []) > 1:
            tables = [
                {"name": item.get("name"), "rows": item.get("rows")}
                for item in old.get("tables") or []
            ]
            rows = None
        else:
            tables = None
            rows = old.get("rows") or []
        # b-836：变量 / 公式未给时沿用旧版本；给空数组表示用户清空。
        variables = (
            payload.get("variables")
            if supplied("variables")
            else (prior.get("variables") or [])
        )
        formulas = (
            payload.get("formulas")
            if supplied("formulas")
            else (prior.get("formulas") or [])
        )
        # b-880：禁用标记未给时沿用旧版本；给空数组表示用户全部撤销。
        exclusions = (
            payload.get("exclusions")
            if supplied("exclusions")
            else (prior.get("exclusions") or [])
        )
        _validate_record_refs_experiment(channel, meta.get("refs"), meta.get("experiment"))
        try:
            new_id = channel.revise(
                record_id,
                {
                    "meta": meta,
                    "rows": rows,
                    "tables": tables,
                    "variables": variables,
                    "formulas": formulas,
                    "exclusions": exclusions,
                    "lc50": meta.get("lc50"),
                    "antioxidant": meta.get("antioxidant"),
                },
            )
        except FormulaError as exc:
            raise ApiError("E_FORMULA", str(exc), hint="检查变量与公式") from None
        except ValueError as exc:
            # 归一化失败（kind / 日期 / 长表某行 / 变量 / 公式）与 CLI 同为 E_USAGE，
            # 消息保留「第 N 行 …」。
            raise ApiError("E_USAGE", str(exc)) from None
        design_events.emit(
            design_events.RECORDS_CHANGED,
            {
                "project": str(root),
                "record_id": new_id,
                "revises": record_id,
                "experiment": meta["experiment"],
                "action": "revise",
            },
        )
    if isinstance(tables, (list, tuple)):
        row_count = sum(
            len(item.get("rows") or [])
            for item in tables
            if isinstance(item, dict)
        )
    else:
        row_count = len(rows) if isinstance(rows, list) else 0
    return (
        {
            "record_id": new_id,
            "revises": record_id,
            "path": f"records/{new_id}",
            "experiment": meta["experiment"],
            "kind": meta["kind"],
            "date": meta["date"],
            "date_end": meta.get("date_end"),
            "rows": row_count,
            "written": True,
        },
        [],
    )


#: 实体源文件在共享库内的留档目录（b-794）。共享库是独立的根，
#: ``provenance.source_path`` 的相对基准是**共享库根**，不是项目根（08 §1.4 补充）。
#: 常量真源在 ``adapters/storage/dir_manifest/compounds.py``（merge 侧按同一前缀校验，b-800）。


def _archive_entity_source(shared: Path, source: Path, cid: Optional[int]) -> str:
    """把实体源文件复制进共享库并校验 sha256，返回相对共享库根的 posix 路径。

    先复制 + 校验，再由调用方写 provenance；复制失败抛 ``ApiError``，不落到 merge。
    """
    try:
        data = source.read_bytes()
    except OSError as exc:
        raise ApiError("E_IO", f"读取源文件失败：{exc}") from None
    digest = hashlib.sha256(data).hexdigest()
    bucket = f"cid-{cid}" if cid is not None else f"sha-{digest[:12]}"
    rel = f"{ENTITY_RAW_DIR}/{bucket}/{source.name or 'source'}"
    try:
        target = resolve_inside(shared, rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        if hashlib.sha256(target.read_bytes()).hexdigest() != digest:
            raise ApiError("E_IO", f"复制源文件校验失败：{source.name}")
    except ApiError:
        raise
    except (OSError, PathEscape) as exc:
        raise ApiError("E_IO", f"复制源文件失败：{exc}") from None
    return rel


def entity_import(payload: dict) -> tuple[Any, list]:
    files = payload.get("files") or []
    if payload.get("file"):
        files = [payload["file"], *files]
    if not isinstance(files, list) or not files:
        raise ApiError("E_USAGE", "entity import 需要 files（PubChem HTML 路径列表）")
    overwrite = bool(payload.get("overwrite"))
    shared = settings_store.shared_library_path()
    if shared is None:
        raise ApiError(
            "E_SHARED_LIBRARY_UNSET",
            "请先在设置 → 存储位置 里选择跨项目共享库位置",
            hint="导入的化合物写进共享库，才能在多个项目间复用",
            action="打开设置",
        )
    with _write_session(payload.get("path")) as (root, _store):
        repository = get_compound_repository(root, shared_root=shared)
        results, warnings = [], []
        for item in files:
            source = Path(str(item)).expanduser()
            draft = parse_pubchem_html(source)
            # b-794：先复制源文件进共享库并校验，再写 provenance；
            # 复制失败直接抛错，不改引用（merge 不会执行）。
            source_path = _archive_entity_source(shared, source, draft.cid)
            draft.provenance = dict(draft.provenance or {})
            draft.provenance["source_path"] = source_path
            result = repository.merge(draft, overwrite=overwrite)
            for conflict in result.conflicts:
                warnings.append(
                    _warn(
                        "W_COMPOUND_CONFLICT",
                        f"{conflict['field']} 保留已有值",
                        conflict,
                    )
                )
            for message in result.warnings:
                warnings.append(
                    _warn("W_COMPOUND_MERGE", message, {"id": result.compound.id})
                )
            results.append(
                {
                    "file": Path(str(item)).name,
                    "id": result.compound.id,
                    "created": result.created,
                    "merged": result.merged,
                    "filled": result.filled,
                    "conflicts": result.conflicts,
                }
            )
        data = {
            "results": results,
            "count": len(results),
            "created": sum(1 for item in results if item["created"]),
            "merged": any(item["merged"] for item in results),
        }
        design_events.emit(
            design_events.COMPOUNDS_CHANGED,
            {
                "project": str(root),
                "ids": [item["id"] for item in results],
                "action": "import",
            },
        )
        return data, warnings


# --------------------------------------------------------------------------- #
# qPCR（b-469：UI 端点只是 ``core.calculators.qpcr`` 的薄壳，不重算 ΔCt / 重拟合）
# --------------------------------------------------------------------------- #
def _qpcr_file(value: Any, label: str = "file") -> Path:
    """qPCR 输入文件必须存在；缺文件按 ``E_IO``（与 CLI 同口径）。"""
    if not value:
        raise ApiError("E_USAGE", f"缺少 {label}（数据文件路径）")
    candidate = Path(str(value)).expanduser()
    if not candidate.is_file():
        raise ApiError("E_IO", f"文件不存在：{value}", hint=f"检查 {label} 的路径")
    return candidate


def _qpcr_source(payload: dict, value: Any, label: str = "file") -> Path:
    """qPCR 输入：既有绝对路径，或**项目内相对路径**（b-752，安全解析）。

    相对路径必须配合 ``payload.path``（项目根），走 ``resolve_inside``，
    不允许 ``..`` / 盘符 / 反斜杠越出项目根；绝对路径保持旧行为。
    """
    if not value:
        raise ApiError("E_USAGE", f"缺少 {label}（数据文件路径）")
    text = str(value)
    candidate = Path(text).expanduser()
    if candidate.is_absolute():
        if not candidate.is_file():
            raise ApiError("E_IO", f"文件不存在：{value}", hint=f"检查 {label} 的路径")
        return candidate
    root = payload.get("path")
    if not root:
        # 没有项目根时保持旧行为：相对当前工作目录判断存在性，缺文件仍是 E_IO。
        if not candidate.is_file():
            raise ApiError("E_IO", f"文件不存在：{value}", hint=f"检查 {label} 的路径")
        return candidate
    try:
        resolved = resolve_inside(root, text)
    except PathEscape:
        raise ApiError(
            "E_SCHEMA_INVALID",
            f"{label} 越出项目根：{text}",
            hint="只接受项目内相对路径",
        ) from None
    if not resolved.is_file():
        raise ApiError(
            "E_IO", f"文件不存在：{text}", hint=f"检查 {label} 的项目内相对路径"
        )
    return resolved


def _qpcr_plate_result(candidate: Path) -> PlateResult:
    """``.csv`` 走规范化 CSV 入口，其余按 QuantStudio ``.xls`` 解析。"""
    if candidate.suffix.lower() == ".csv":
        return read_normalized_csv(str(candidate))
    return parse_quantstudio_xls(str(candidate))


def _qpcr_warnings(messages: Any) -> list:
    return [_warn("W_QPCR_QC", str(message)) for message in messages or []]


def _qpcr_json_file(value: Any, label: str, root: Optional[str] = None) -> dict:
    candidate = _qpcr_source({"path": root}, value, label)
    try:
        payload = json.loads(candidate.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ApiError("E_SCHEMA_INVALID", f"{label} 不合法：{exc}") from None
    if not isinstance(payload, dict):
        raise ApiError("E_SCHEMA_INVALID", f"{label} 必须是 JSON 对象")
    return payload


def _qpcr_design_for(payload: dict) -> Any:
    """板设计：``design`` 路径（.csv / .json）优先，否则读 ``exp`` 的板对象。"""
    raw = payload.get("design")
    if raw:
        candidate = _qpcr_source(payload, raw, "design")
        suffix = candidate.suffix.lower()
        if suffix == ".csv":
            return str(candidate)
        if suffix == ".json":
            layout = _qpcr_json_file(raw, "design", root=payload.get("path"))
            plate = Plate.from_dict(layout)
            # b-900：qPCR 分析用板时（design 板对象）也要拦重名组。
            _check_duplicate_aliases_or_raise(
                plate, action="qPCR 分析", hint="先给重名的组改名，再进行分析"
            )
            return plate
        raise ApiError(
            "E_USAGE",
            f"无法识别的设计文件类型：{candidate.name}",
            hint="design 用板对象 .json 或 7 列 .csv",
        )
    exp_id = payload.get("exp") or payload.get("exp_id")
    if not exp_id:
        raise ApiError("E_USAGE", "需要 design（板文件）或 exp（实验编号）")
    with _read_session(payload.get("path")) as (root, store):
        experiment, _entry, _file = _find_experiment(root, store.load(), str(exp_id))
        plate, _target = _plate_for(store, experiment, payload.get("plate"))
        # b-900：qPCR 分析（导入仪器结果后按板 join）用板时拦重名组。
        _check_duplicate_aliases_or_raise(
            plate, action="qPCR 分析", hint="先给重名的组改名，再进行分析"
        )
        return plate


def _qpcr_spec_from_payload(payload: dict) -> QpcrSpec:
    """口径参数：``spec`` 对象或平铺字段；未传用 ``QpcrSpec`` 默认值。"""
    source = payload.get("spec") if isinstance(payload.get("spec"), dict) else {}

    def pick(name: str) -> Any:
        return source.get(name, payload.get(name))

    defaults = QpcrSpec()
    genes = pick("reference_genes")
    if genes is None:
        reference_genes = list(defaults.reference_genes)
    elif isinstance(genes, str):
        reference_genes = [item.strip() for item in genes.split(",") if item.strip()]
    elif isinstance(genes, (list, tuple)):
        reference_genes = [str(item) for item in genes]
    else:
        raise ApiError("E_USAGE", "reference_genes 必须是数组或逗号分隔字符串")
    if not reference_genes:
        raise ApiError("E_USAGE", "reference_genes 不能为空")
    return QpcrSpec(
        reference_genes=reference_genes,
        reference_agg=pick("reference_agg") or defaults.reference_agg,
        tech_repeat_agg=pick("tech_repeat_agg") or defaults.tech_repeat_agg,
        calibrator=pick("calibrator"),
    )


def _qpcr_design_labels(design: Any) -> list[str]:
    rows = (
        qpcr_design_from_csv(str(design))
        if isinstance(design, str)
        else qpcr_design_from_plate(design)
    )
    labels: list[str] = []
    for row in rows:
        if row.group_label and row.group_label not in labels:
            labels.append(row.group_label)
    return labels


def _qpcr_check_calibrator(spec: QpcrSpec, design: Any) -> None:
    """``calibrator`` 指向的组必须真实存在（与 CLI 同口径，不伪装成成功）。"""
    if not spec.calibrator:
        return
    labels = _qpcr_design_labels(design)
    if str(spec.calibrator) in labels:
        return
    shown = "、".join(labels) if labels else "（无）"
    raise ApiError(
        "E_USAGE",
        f"校准组 {spec.calibrator!r} 不存在于本板；可选组：{shown}",
        hint="calibrator 用设计里的组别标签（7 列 CSV 的「组别」列或板对象组 name）",
        details={"calibrator": spec.calibrator, "available": labels},
    )


def qpcr_parse(payload: dict) -> tuple[Any, list]:
    """xls / 规范化 CSV → 每孔表（``PlateResult``），不做 join。"""
    candidate = _qpcr_source(payload, payload.get("file") or payload.get("xls"), "file")
    result = _qpcr_plate_result(candidate)
    data = {
        "wells": [well.to_dict() for well in result.wells],
        "source": result.source,
        "warnings": list(result.warnings),
        "selfcheck": result.selfcheck,
    }
    return data, _qpcr_warnings(result.warnings)


def qpcr_compute(payload: dict) -> tuple[Any, list]:
    """xls / CSV + design + spec → ``QpcrResult.to_dict()``（与 CLI ``qpcr compute`` 同源）。"""
    candidate = _qpcr_source(payload, payload.get("file") or payload.get("xls"), "file")
    design = _qpcr_design_for(payload)
    spec = _qpcr_spec_from_payload(payload)
    _qpcr_check_calibrator(spec, design)
    result = aggregate_qpcr(join_qpcr_plate(_qpcr_plate_result(candidate), design), spec)
    return result.to_dict(), _qpcr_warnings(result.qc.get("warnings", []))


def qpcr_project(payload: dict) -> tuple[Any, list]:
    """qpcr-results → 三份投影 CSV 内容 + 标准曲线拟合摘要（纯内存，不写文件）。"""
    results = payload.get("results")
    if results is None and payload.get("results_file"):
        results = _qpcr_json_file(
            payload.get("results_file"), "results_file", root=payload.get("path")
        )
    if not isinstance(results, dict) or not isinstance(results.get("wells"), list):
        raise ApiError(
            "E_SCHEMA_INVALID",
            "结果不是 qpcr-results（缺少 wells 列表）",
            hint="先用 /api/qpcr/compute 产出结果",
        )
    amplification = payload.get("amplification")
    if not isinstance(amplification, dict):
        source = payload.get("xls")
        amplification = read_amplification(str(_qpcr_source(payload, source, "xls"))) if source else {}
    amplification_rows = project_amplification(results, amplification)
    matrix_rows = project_plate_matrix(results)
    standard = project_standard_curve(results)
    return {
        "amplification": {
            "rows": amplification_rows,
            "csv": render_projection_csv(amplification_rows),
        },
        "plate_matrix": {
            "rows": matrix_rows,
            "csv": render_projection_csv(matrix_rows),
        },
        "standard_curve": {
            "rows": standard["rows"],
            "csv": render_projection_csv(standard["rows"]),
            "fits": standard["fits"],
            "issues": standard["issues"],
        },
        "summary": {
            "fits": standard["fits"],
            "issues": standard["issues"],
            "n_observations": len(standard["observations"]),
        },
    }, []


def _qpcr_results_from_run(store: ProjectStore, run_id: str) -> dict:
    bundle = store.read_run(run_id)
    if bundle is None:
        raise ApiError("E_RUN_NOT_FOUND", f"run 不存在：{run_id}")
    blob = _qpcr_results_blob(bundle.outputs)
    if blob is None:
        raise ApiError(
            "E_USAGE",
            f"该 run 没有 {QPCR_RESULTS_FILENAME}",
            hint="qPCR 聚合结果现在存为实验记录；用 record show / /api/records 查看",
        )
    try:
        return json.loads(blob.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ApiError("E_SCHEMA_INVALID", f"{QPCR_RESULTS_FILENAME} 不合法：{exc}") from None


def qpcr_board(
    path: Optional[str],
    exp_id: Optional[str],
    plate_id: Optional[str] = None,
    run_id: Optional[str] = None,
    file: Optional[str] = None,
    results: Optional[dict] = None,
) -> tuple[Any, list]:
    """结果页板图：按每孔状态着色 / 缩写 / 图例，复用 ``render_plate_svg``。

    ``results`` 供「刚算完、还没落盘」的结果直接出图（POST /api/qpcr/board）；
    GET 仍走 ``run_id`` 或 ``file``。
    """
    if not exp_id:
        raise ApiError("E_USAGE", "缺少 exp 参数")
    with _read_session(path) as (root, store):
        experiment, _entry, _file = _find_experiment(root, store.load(), exp_id)
        plate, _target = _plate_for(store, experiment, plate_id)
        if results is None:
            if run_id:
                results = _qpcr_results_from_run(store, run_id)
            elif file:
                results = _qpcr_json_file(file, "file")
            else:
                raise ApiError("E_USAGE", "板图需要 run_id、file 或 results")
    if not isinstance(results, dict):
        raise ApiError("E_SCHEMA_INVALID", "results 必须是 qpcr-results 对象")

    board = PlateBoard(plate)
    status_by_well: dict[str, str] = {}
    for item in results.get("wells") or []:
        if isinstance(item, dict) and item.get("well") and item.get("status"):
            status_by_well[str(item["well"])] = str(item["status"])

    fills: dict[str, str] = {}
    for row in range(board.rows()):
        for col in range(board.cols()):
            well = f"{ROWS[row]}{col + 1}"
            status = status_by_well.get(well)
            fills[well] = QPCR_STATUS_COLORS.get(status, QPCR_NO_DATA_COLOR) if status else QPCR_NO_DATA_COLOR

    counts: dict[str, int] = {}
    for status in status_by_well.values():
        counts[status] = counts.get(status, 0) + 1
    no_data = board.rows() * board.cols() - len(status_by_well)
    legend = [
        {"label": f"{status}（{counts[status]} 孔）", "color": color}
        for status, color in QPCR_STATUS_COLORS.items()
        if counts.get(status)
    ]
    if no_data > 0:
        legend.append({"label": f"无数据（{no_data} 孔）", "color": QPCR_NO_DATA_COLOR})

    svg = render_plate_svg(
        plate,
        mode="screen",
        well_fills=fills,
        well_labels=status_by_well,
        legend_items=legend,
    )
    return {
        "exp_id": experiment.exp_id,
        "plate": plate.id or None,
        "svg": svg,
        "wells": status_by_well,
        "counts": counts,
        "legend": legend,
    }, []


def qpcr_board_post(payload: dict) -> tuple[Any, list]:
    """POST /api/qpcr/board：直接接收内存里的 qpcr-results。"""
    return qpcr_board(
        payload.get("path"),
        payload.get("exp") or payload.get("exp_id"),
        payload.get("plate"),
        payload.get("run_id"),
        payload.get("file"),
        payload.get("results"),
    )


def qpcr_state(path: Optional[str], exp_id: Optional[str] = None) -> tuple[Any, list]:
    """当前项目的 qPCR 实验 / 板 / 带结果的 run（结果页首屏数据）。"""
    with _read_session(path) as (root, store):
        project = store.load()
        channel = get_record_channel(root, key="experiment_records")
        record_items = channel.list()
        items = []
        for entry in project.study.experiments:
            is_qpcr = "qpcr-results" in _result_views(getattr(entry, "type", None))
            if not is_qpcr and entry.exp_id != exp_id:
                continue
            experiment, _e, _p = _find_experiment(root, project, entry.exp_id)
            plates = []
            for plate_id in experiment.plate_ids or []:
                try:
                    plate = store.load_plate(plate_id)
                except NotFound:
                    plates.append({"id": plate_id, "name": None})
                    continue
                plates.append({"id": plate.id, "name": plate.name})
            run_items, _warnings = runs(str(root), entry.exp_id)
            rna_count = sum(
                1
                for item in record_items
                if item.get("kind") == "rna"
                and item.get("experiment") == entry.exp_id
            )
            items.append(
                {
                    "exp_id": experiment.exp_id,
                    "title": experiment.title,
                    "type": experiment.purpose,
                    "plates": plates,
                    "rna_count": rna_count,
                    "runs": [
                        {
                            "run_id": item["run_id"],
                            "created_at": item["created_at"],
                            "summary": item["summary"],
                            "has_qpcr_results": any(
                                str(entry.get("path") or "")
                                .replace("\\", "/")
                                .rsplit("/", 1)[-1]
                                == QPCR_RESULTS_FILENAME
                                for entry in item.get("output_entries") or []
                            ),
                        }
                        for item in run_items
                    ],
                }
            )
        return {"project": str(root), "experiments": items}, []


def _rna_measurements_for(root: Path, exp_id: str) -> list[dict[str, Any]]:
    """从记录层取某实验的 RNA 测量（还原成旧 ``rna_measurements`` 形状）。

    b-634：一条记录可含多行，这里**逐行**展开（每行一个旧形状），不再把整批
    折叠成最后一行；日期 / 照片是记录级元信息，对批内所有行生效。
    """
    channel = get_record_channel(root, key="experiment_records")
    measurements: list[dict[str, Any]] = []
    for item in channel.list():
        if item.get("kind") != "rna" or item.get("experiment") != exp_id:
            continue
        record = channel.read(str(item.get("record_id") or ""))
        if record is None:
            continue
        payload = record.get("payload") or {}
        photos = payload.get("photos") or []
        photo = None
        if photos and isinstance(photos[0], dict) and photos[0].get("path"):
            photo = {
                "path": photos[0].get("path"),
                "sha256": photos[0].get("sha256"),
            }
        for measurement in rows_to_rna_measurements(record.get("rows")):
            measurement["measured_date"] = payload.get("date")
            measurement["created_at"] = payload.get("created_at")
            if photo is not None:
                measurement["photo"] = dict(photo)
            measurements.append(measurement)
    return measurements


def qpcr_rna_list(path: Optional[str], exp_id: Optional[str]) -> tuple[Any, list]:
    """已录入的 RNA 测量（b-631 起读记录层：``kind=rna`` 的实验记录）。

    返回形状保持旧接口（``measurements[]`` 每项是旧 ``rna_measurements`` 单条），
    让旧 RNA 视图无需改协议；数据本体在 ``records/<id>/``。
    """
    if not exp_id:
        raise ApiError("E_USAGE", "缺少 exp 参数")
    root = _root(path)
    measurements = _rna_measurements_for(root, str(exp_id))
    return {
        "exp_id": exp_id,
        "measurements": measurements,
        "count": len(measurements),
    }, []


def _rna_photo_copy(
    root: Path,
    project: Any,
    source: Path,
    sample_id: str,
    measured_date: str,
) -> tuple[dict[str, Any], bool]:
    """源路径 → 项目 ``assets/rna/``（sha256 去重）+ ``study.assets`` 的 AssetRef。

    b-585：实现收口到 ``adapters.storage.dir_manifest.photos.copy_photo``；
    RNA 路径传**宽松策略**（不传大小 / 扩展名限制），行为与改前一致。
    """
    return copy_photo(
        root,
        project,
        source,
        dest_dir="assets/rna",
        sample_id=sample_id,
        measured_date=measured_date,
        kind="rna_photo",
        added_at=_utc_now(),
    )


def _decode_photo_upload(value: Any) -> tuple[bytes, str]:
    """``data_base64`` → ``(字节, 扩展名)``；编码 / 大小 / 类型任一不过都抛 ``E_USAGE``。

    扩展名**从文件头推**（``sniff_photo_suffix``），不信客户端给的 MIME 与文件名：
    拖入 / 粘贴的字节没有可信源文件名。
    """
    if not isinstance(value, str) or not value.strip():
        raise ApiError("E_USAGE", "上传照片缺少数据（data_base64）")
    text = value.strip()
    # 兼容 ``data:image/png;base64,...`` 前缀（前端已剥；多剥一层不会误伤纯 base64）。
    if text.startswith("data:") and "," in text:
        text = text.split(",", 1)[1]
    # base64 膨胀约 4/3；先按编码长度挡掉超大请求，再解码复核（与反馈截图同口径）。
    if len(text) > MAX_PHOTO_BYTES * 4 // 3 + 8:
        raise ApiError(
            "E_USAGE",
            f"照片超过大小上限（{MAX_PHOTO_BYTES // (1024 * 1024)}MB）",
            hint="换一张小一些的照片",
        )
    try:
        data = base64.b64decode(text, validate=True)
    except (ValueError, TypeError):
        raise ApiError("E_USAGE", "data_base64 不是合法 base64") from None
    if not data:
        raise ApiError("E_USAGE", "不接受空的照片数据")
    if len(data) > MAX_PHOTO_BYTES:
        raise ApiError(
            "E_USAGE",
            f"照片超过大小上限：{len(data)} 字节 > {MAX_PHOTO_BYTES} 字节"
            f"（{MAX_PHOTO_BYTES // (1024 * 1024)}MB）",
        )
    suffix = sniff_photo_suffix(data)
    if suffix is None:
        raise ApiError(
            "E_USAGE",
            "上传内容不是图片（只支持 PNG / JPEG / WebP / BMP）",
            hint="拖入或粘贴一张图片文件",
        )
    return data, suffix


def _store_record_photo(
    payload: dict, source: Path, sample_id: str, measured_date: str
) -> tuple[Any, list]:
    """源文件 → ``assets/records/``（严格校验）+ ``study.assets``；路径通路与字节通路共用。"""
    with _write_session(payload.get("path")) as (root, store):
        project = store.load()
        photo, asset_added = copy_photo(
            root,
            project,
            source,
            dest_dir="assets/records",
            sample_id=sample_id,
            measured_date=measured_date,
            kind="record_photo",
            added_at=_utc_now(),
            max_bytes=MAX_PHOTO_BYTES,
            allowed_suffixes=PHOTO_SUFFIXES,
        )
        if asset_added:
            store.save(project)
        return {
            "path": photo["path"],
            "sha256": photo["sha256"],
            "photo": photo,
            "asset_added": asset_added,
        }, []


def experiment_record_photo(payload: dict) -> tuple[Any, list]:
    """记录照片：源路径**或**浏览器上传的字节 → ``assets/records/``（严格校验）+ ``study.assets``。

    两种输入：

    - ``{"path", "file": "<源文件绝对路径>", ...}``（既有行为，表单「选择照片…」）；
    - ``{"path", "data_base64": "...", ...}``（b-830：拖入 / 粘贴，字节没有本机路径。
      扩展名按文件头判，**不信**客户端 MIME / 文件名；先写临时目录，再走**同一个**
      :func:`copy_photo`，临时目录用完即删）。

    与 RNA 照片共用 ``copy_photo``；记录路径施加大小上限与扩展名白名单。
    返回的 ``{path, sha256}`` 直接放进 ``/api/records/add|revise`` 的 ``photos[]``。
    """
    sample_id = str(payload.get("sample_id") or "record")
    measured_date = str(
        payload.get("measured_date") or datetime.now().strftime("%Y-%m-%d")
    )
    upload = payload.get("data_base64")
    if upload is not None:
        data, suffix = _decode_photo_upload(upload)
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / f"upload{suffix}"
            source.write_bytes(data)
            return _store_record_photo(payload, source, sample_id, measured_date)
    source = _qpcr_file(
        payload.get("file") or payload.get("photo") or payload.get("source"), "photo"
    )
    return _store_record_photo(payload, source, sample_id, measured_date)


def qpcr_photo(payload: dict) -> tuple[Any, list]:
    """照片落盘：源路径 → ``assets/rna/`` + sha256 + ``study.assets``（JSON，无 multipart）。"""
    source = _qpcr_file(
        payload.get("file") or payload.get("photo") or payload.get("source"), "photo"
    )
    sample_id = str(payload.get("sample_id") or "")
    measured_date = str(payload.get("measured_date") or datetime.now().strftime("%Y-%m-%d"))
    with _write_session(payload.get("path")) as (root, store):
        project = store.load()
        photo, asset_added = _rna_photo_copy(
            root, project, source, sample_id, measured_date
        )
        if asset_added:
            store.save(project)
        return {
            "path": photo["path"],
            "sha256": photo["sha256"],
            "photo": photo,
            "asset_added": asset_added,
        }, []


def qpcr_rna_add(payload: dict) -> tuple[Any, list]:
    """新增 RNA 测量（b-631：写入实验记录层，``kind=rna``）。

    两种输入：

    - **批量（新口径）**：``rows`` 是 RNA 批量表格行（组 / 仪器名 / 孔位 /
      blank / 各指标）；一条记录 = 一批，照片 / 日期 / 来源对批内所有行生效，
      blank 行不入库。
    - **单条（旧接口兼容）**：``sample_id`` + ``concentration_ng_ul``，转成一行的
      ``kind=rna`` 记录。返回形状保持旧的 ``record``。
    """
    exp_id = payload.get("exp") or payload.get("exp_id")
    if not exp_id:
        raise ApiError("E_USAGE", "新增 RNA 记录需要 exp")
    measured_date = str(
        payload.get("measured_date") or payload.get("date") or datetime.now().strftime("%Y-%m-%d")
    )
    source = str(payload.get("source") or "手打")
    batch_rows = payload.get("rows")
    legacy = None
    legacy_dict: Optional[dict[str, Any]] = None

    if isinstance(batch_rows, list):
        rows = rna_batch_to_rows({"source": source, "rows": batch_rows})
        instrument = payload.get("instrument")
        summary = payload.get("summary") or f"RNA 测量（{len(rows)} 条指标行）"
    else:
        sample_id = str(payload.get("sample_id") or payload.get("sample") or "").strip()
        if not sample_id:
            raise ApiError("E_USAGE", "新增 RNA 记录需要 sample_id 或批量 rows")
        try:
            legacy = RnaMeasurement(
                sample_id=sample_id,
                concentration_ng_ul=payload.get(
                    "concentration_ng_ul", payload.get("conc")
                ),
                measured_date=measured_date,
                source=source,
                a260_280=payload.get("a260_280"),
                a260_230=payload.get("a260_230"),
                notes=payload.get("notes"),
                created_at=_utc_now(),
            )
        except ValueError as exc:
            raise ApiError("E_CALC_INVALID", str(exc)) from None
        rows = rna_measurement_to_rows(legacy.to_dict())
        instrument = None
        summary = payload.get("summary") or "RNA 测量"

    root = _root(payload.get("path"))
    photo: Optional[dict[str, Any]] = None
    asset_added = False
    project = None
    with _write_session(payload.get("path")) as (session_root, store):
        root = session_root
        project = store.load()
        if payload.get("photo_path"):
            rel = str(payload.get("photo_path"))
            target = resolve_inside(root, rel)
            if not target.is_file():
                raise ApiError("E_IO", f"项目内照片不存在：{rel}")
            photo = {"path": rel, "sha256": sha256_bytes(target.read_bytes())}
        elif payload.get("photo"):
            photo, asset_added = _rna_photo_copy(
                root,
                project,
                _qpcr_file(payload.get("photo"), "photo"),
                str(payload.get("sample_id") or payload.get("batch") or "rna"),
                measured_date,
            )
        if legacy is not None and photo is not None:
            legacy = RnaMeasurement.from_dict({**legacy.to_dict(), "photo": photo})
            legacy_dict = legacy.to_dict()

        meta = normalize_meta(
            experiment=str(exp_id),
            kind="rna",
            date=_reagent_date(measured_date, "测量日期"),
            operator=payload.get("operator"),
            purpose=payload.get("purpose"),
            summary=summary,
            notes=payload.get("notes"),
            method=payload.get("method"),
            instrument=instrument,
            photos=[photo] if photo else None,
            refs=payload.get("refs"),
        )
        channel = get_record_channel(root, key="experiment_records")
        record_id = channel.write({"meta": meta, "rows": rows})
        if asset_added:
            store.save(project)
        count = sum(
            1
            for item in channel.list()
            if item.get("kind") == "rna" and item.get("experiment") == str(exp_id)
        )

    if legacy is not None:
        return {
            "exp_id": exp_id,
            "record": legacy_dict or legacy.to_dict(),
            "photo": photo,
            "count": count,
            "written": True,
        }, rna_qc_warnings(legacy.a260_280, legacy.a260_230)
    return {
        "exp_id": exp_id,
        "record_id": record_id,
        "rows": len(rows),
        "photo": photo,
        "count": count,
        "written": True,
    }, []


def qpcr_prep(payload: dict) -> tuple[Any, list]:
    """准备阶段三种计算：``kind=rna`` / ``primer`` / ``master_mix``（全部调 core）。"""
    kind = str(payload.get("kind") or "").strip().lower().replace("-", "_")
    if kind == "rna":
        sample_id = str(payload.get("sample_id") or "")
        concentration = payload.get("concentration_ng_ul", payload.get("conc"))
        a260_280 = payload.get("a260_280")
        a260_230 = payload.get("a260_230")
        exp_id = payload.get("exp") or payload.get("exp_id")
        if exp_id and not sample_id:
            raise ApiError("E_USAGE", "给了 exp 就要给 sample_id")
        if exp_id:
            with _read_session(payload.get("path")) as (root, store):
                experiment, _entry, _file = _find_experiment(
                    root, store.load(), str(exp_id)
                )
                record = _latest_rna_measurement(
                    _rna_measurements_for(root, str(experiment.exp_id)),
                    experiment.exp_id,
                    sample_id,
                )
            if concentration is None:
                concentration = record.concentration_ng_ul
            if a260_280 is None:
                a260_280 = record.a260_280
            if a260_230 is None:
                a260_230 = record.a260_230
        if concentration is None:
            raise ApiError(
                "E_USAGE",
                "需要 concentration_ng_ul，或用 exp + sample_id 读已录入的 RNA 记录",
            )
        kwargs = {"group": sample_id, "a260_280": a260_280, "a260_230": a260_230}
        target_conc = payload.get("target_conc_ng_ul", payload.get("target_conc"))
        if target_conc is not None:
            kwargs["target_conc_ng_ul"] = target_conc
        target_amount = payload.get("target_amount_ng", payload.get("target_amount"))
        if target_amount is not None:
            kwargs["target_amount_ng"] = target_amount
        plan = plan_rna_dilution(concentration, **kwargs)
        return plan.to_dict(), [dict(item) for item in plan.warnings]
    if kind == "primer":
        kwargs = {}
        for key in ("stock_um", "working_um", "final_volume_ul"):
            value = _optional_float(payload, key)
            if value is not None:
                kwargs[key] = value
        return plan_primer_dilution(**kwargs).to_dict(), []
    if kind == "master_mix":
        wells = payload.get("wells")
        if wells is None:
            raise ApiError("E_USAGE", "Master Mix 需要 wells（孔数）")
        overage = payload.get("overage_wells", payload.get("overage"))
        try:
            plan = plan_master_mix(
                int(wells),
                **({"overage_wells": int(overage)} if overage is not None else {}),
            )
        except (TypeError, ValueError) as exc:
            raise ApiError("E_CALC_INVALID", str(exc)) from None
        return plan.to_dict(), []
    raise ApiError(
        "E_USAGE", f"未知的 prep kind {kind!r}；可用：rna / primer / master_mix"
    )


def _latest_rna_measurement(
    measurements: list[dict[str, Any]], exp_id: str, sample_id: str
) -> RnaMeasurement:
    records = [
        item
        for item in (measurements or [])
        if isinstance(item, dict)
        and measurement_group(item) == sample_id
    ]
    if not records:
        raise ApiError(
            "E_USAGE",
            f"实验 {exp_id} 里没有组 {sample_id!r} 的 RNA 记录",
            hint="先调用 /api/qpcr/rna 录入",
        )
    return RnaMeasurement.from_dict(records[-1])


# --------------------------------------------------------------------------- #
# HTTP 分发
# --------------------------------------------------------------------------- #
def _get_health() -> tuple[Any, list]:
    return {"status": "ok", "tool_version": TOOL_VERSION, "calc_version": CALC_VERSION}, []


# --------------------------------------------------------------------------- #
# 插件（P6a）：列表 / 启停（重启生效）/ 重启
# --------------------------------------------------------------------------- #
#: 当前进程的服务实例（``POST /api/plugins/restart`` 需要它来优雅关闭）。
_ACTIVE_SERVER: Optional[ThreadingHTTPServer] = None
_RESTART_REQUESTED = False
#: ``__main__`` 在 pywebview 模式下注册「销毁窗口」回调；重启时先关服务再关窗口，
#: ``webview.start()`` 才会返回，``__main__`` 才能切换版本并拉起新进程（b-670）。
_RESTART_WINDOW_CLOSER: Optional[Callable[[], None]] = None
#: 自定义应用图标写入 / 重置后的回调（__main__ 在窗口模式下注册，重刷 WM_SETICON）。
_APP_ICON_REFRESHER: Optional[Callable[[], None]] = None


def set_restart_window_closer(closer: Optional[Callable[[], None]]) -> None:
    global _RESTART_WINDOW_CLOSER
    _RESTART_WINDOW_CLOSER = closer


def set_app_icon_refresher(refresher: Optional[Callable[[], None]]) -> None:
    global _APP_ICON_REFRESHER
    _APP_ICON_REFRESHER = refresher


def _notify_app_icon_refreshed() -> None:
    refresher = _APP_ICON_REFRESHER
    if refresher is None:
        return
    try:
        refresher()
    except Exception:  # noqa: BLE001 - 刷新窗口图标失败不影响保存结果
        pass


def _default_restart() -> None:
    """请求重启：返回响应后关闭 serve_forever；由 ``__main__`` 在退出前另起新进程。"""
    global _RESTART_REQUESTED
    _RESTART_REQUESTED = True
    server = _ACTIVE_SERVER
    if server is None:
        return

    def _shutdown() -> None:
        time.sleep(0.15)  # 先让 HTTP 200 写回客户端
        server.shutdown()
        closer = _RESTART_WINDOW_CLOSER
        if closer is not None:
            try:
                closer()
            except Exception:  # noqa: BLE001 - 关窗失败也不能阻断重启流程
                pass

    threading.Thread(target=_shutdown, daemon=True).start()


#: 测试可替换；生产走 ``_default_restart``。
_RESTART_HOOK = _default_restart


def _plugin_frontend_url(record: dict[str, Any]) -> str:
    """插件前端入口 URL；空串 = 不要加载（前端据此在发请求前就跳过）。

    只有「已启用 + manifest 通过 + 入口文件真实存在 + 后缀在白名单内」才给 URL。
    这样前端加载器**不产生 404 请求**——browser_check 的 ``static_problems`` 是全局
    聚合断言，一个插件缺文件不该拖垮整页（b-536）。
    """
    if not record.get("enabled") or record.get("manifest_error"):
        return ""
    rel = (record.get("entry") or {}).get("frontend")
    if not rel or ":" in rel or "\\" in rel or not record.get("path"):
        return ""
    if PurePosixPath(rel).suffix.lower() not in _PLUGIN_STATIC_TYPES:
        return ""
    try:
        target = resolve_inside(record["path"], rel)
    except (PathEscape, OSError):
        return ""
    if not target.is_file():
        return ""
    return f"{PLUGIN_URL_PREFIX}{record['plugin_id']}/{rel}"


def _get_plugins() -> tuple[Any, list]:
    """已安装插件（磁盘现状 + 清单启停 + 上次加载失败原因 + 前端入口 URL）。"""
    records = plugin_records()
    for record in records:
        record["frontend_url"] = _plugin_frontend_url(record)
    return {"plugins": records}, []


def _get_services() -> tuple[Any, list]:
    """服务注册自省（b-1092）：生效来源 / 版本 / 候选 / 冲突 / 契约方法表。"""
    ensure_builtin_services()
    return services_snapshot(), []


def _get_registrations() -> tuple[Any, list]:
    """运行期注册自省：各 (registry, key) 的候选、当前生效者与未决冲突（2c）。

    基于**实际注册**，不是 manifest 声明；analysis 是懒注册，这里补一次内置注册
    （缺可选依赖时跳过，不影响其它注册表）。
    """
    ensure_builtin_services()
    try:
        ensure_builtin_assays()
    except Exception:
        pass
    try:
        from adapters.analysis import ensure_builtin_analyses

        ensure_builtin_analyses()
    except Exception:
        pass
    return registry_sources.snapshot(), []


def _post_registration_choice(payload: dict) -> tuple[Any, list]:
    """保存一个 (registry, key) 的实现选择；**重启后生效**，不做进程内热切换。"""
    registry = str(payload.get("registry") or "").strip()
    key = str(payload.get("key") or "").strip()
    source = str(payload.get("source") or "").strip()
    if not registry or not key or not source:
        raise ApiError("E_USAGE", "registry / key / source 都不能为空")
    entry = (registry_sources.snapshot()["registries"].get(registry) or {}).get(key)
    if not entry:
        raise ApiError("E_USAGE", f"未知注册项 {registry}/{key}")
    valid = {item["source"] for item in entry["candidates"]}
    if source not in valid:
        raise ApiError("E_USAGE", f"{registry}/{key} 的候选里没有来源 {source!r}")
    try:
        saved = settings_store.save_settings(
            {"registry_choices": {registry: {key: source}}}
        )
    except ValueError as exc:
        raise ApiError("E_USAGE", str(exc)) from None
    saved.pop("raw", None)
    return {
        "registry": registry,
        "key": key,
        "source": source,
        "restart_required": True,
        "registry_choices": saved["settings"].get("registry_choices", {}),
    }, []


def _post_plugin_enabled(plugin_id: str, enabled: bool) -> tuple[Any, list]:
    try:
        return set_enabled(plugin_id, enabled), []
    except PluginNotFound as exc:
        raise ApiError("E_USAGE", str(exc)) from None


def _post_plugin_uninstall(plugin_id: str) -> tuple[Any, list]:
    try:
        uninstall_plugin(plugin_id)
    except (PluginNotFound, PluginUninstallDenied) as exc:
        raise ApiError("E_USAGE", str(exc)) from None
    return {"plugin_id": plugin_id, "uninstalled": True}, []


#: 上传包体积上限（**压缩后**字节）。解压侧另受 ``install_zip`` 的 50MB 总量 /
#: 10MB 单文件 / 2000 条目限制；这里只挡住「先把内网磁盘写满」的第一步。
MAX_UPLOAD_BYTES = 64 * 1024 * 1024

#: POST 请求体上限（按路径）。``/api/records/photo`` 收 base64 照片（b-830）：
#: 20MB 原图编码后约 27.9MB，留一点 JSON 包装余量后在读体前拒绝更大的请求。
_POST_BODY_LIMITS = {
    "/api/assets/raw": MAX_UPLOAD_BYTES,
    "/api/assets/library": MAX_UPLOAD_BYTES,
    "/api/records/photo": MAX_PHOTO_BYTES * 4 // 3 + 64 * 1024,
    # b-1033：应用图标上传（主图 ≤5MB + 六张 ICO 源图合计 ≤2MB，base64 膨胀 + JSON 余量）。
    "/api/app/icon": (
        (app_icon_store.MAX_MAIN_PNG_BYTES + app_icon_store.MAX_ICO_BYTES) * 4 // 3
        + 64 * 1024
    ),
}


def _post_plugin_install(data: bytes) -> tuple[Any, list]:
    """上传 zip 安装：落临时文件后**复用** :func:`install_zip` 的全部校验。"""
    if not data:
        raise ApiError("E_SCHEMA_INVALID", "上传内容为空")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ApiError(
            "E_USAGE", f"上传包超过上限（{len(data)} > {MAX_UPLOAD_BYTES} 字节）"
        )
    handle, path = tempfile.mkstemp(prefix="toxlib-upload-", suffix=".zip")
    os.close(handle)
    try:
        Path(path).write_bytes(data)
        return install_zip(path), []
    except PluginError as exc:
        raise ApiError("E_USAGE", str(exc)) from None
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def themes_use(payload: dict) -> tuple[Any, list]:
    """``POST /api/themes/use``：校验主题 / 外观后写 ui-state（b-1493）。"""
    return theme_store.apply_selection(payload), []


def themes_uninstall(payload: dict) -> tuple[Any, list]:
    """``POST /api/themes/uninstall``：卸载用户主题（内置拒绝）。"""
    theme_id = payload.get("theme") or payload.get("id") or "" if isinstance(payload, dict) else ""
    return theme_store.uninstall_theme(str(theme_id)), []


def _post_theme_install(data: bytes) -> tuple[Any, list]:
    """``POST /api/themes/install``：上传 zip 安装主题（复用 theme_store 的校验口径）。"""
    return theme_store.install_zip_bytes(data), []


def _post_plugin_action(payload: dict) -> tuple[Any, list]:
    """通用插件操作入口：``{action, payload}`` → 插件后端注册的处理器。

    宿主不知道任何具体工具 / 格式；处理器抛 ``ValueError`` 时转成用户可读的
    ``E_USAGE``（中文原文透传），其它异常按现有 API 错误处理。
    """
    action_id = str(payload.get("action") or "").strip()
    if not action_id:
        raise ApiError("E_USAGE", "缺少 action（插件操作 id）")
    try:
        handler = get_plugin_action(action_id)
    except UnknownPluginAction as exc:
        # b-1187：插件被停用 / 未加载时给可读说明（而不是只说未注册）。
        prefix = action_id.split(".", 1)[0]
        try:
            from adapters.plugins import loaded_plugin_ids, plugins_by_id

            record = plugins_by_id().get(prefix) or plugins_by_id().get(action_id)
            if record is not None and (
                not record.get("enabled") or prefix not in loaded_plugin_ids()
            ):
                raise ApiError(
                    "E_PLUGIN",
                    f"插件 {prefix!r} 未启用或未加载，插件操作 {action_id!r} 不可用",
                    hint=f"运行 toxlib plugin enable {prefix} 并重启界面后重试",
                ) from None
        except ApiError:
            raise
        except Exception:  # noqa: BLE001 - 自省失败不影响原错误
            pass
        raise ApiError(
            "E_NOT_FOUND",
            str(exc),
            details={"registered": registered_plugin_actions()},
        ) from None
    inner = payload.get("payload")
    if inner is None:
        inner = {}
    if not isinstance(inner, dict):
        raise ApiError("E_SCHEMA_INVALID", "插件操作的 payload 必须是 JSON 对象")
    # 插件不接收前端给的写目标：先丢掉任何 `_save_path`，再由宿主按令牌注入。
    # ``save_token``（另存为写入目标）与 ``file_token``（已导出文件）用途不同，
    # 分别按 ``save`` / ``file`` 校验；reveal 令牌走到这里一律拒（b-766 乙2）。
    inner = dict(inner)
    inner.pop("_save_path", None)
    save_token = payload.get("save_token")
    file_token = payload.get("file_token")
    if save_token is not None and file_token is not None:
        raise ApiError("E_USAGE", "save_token 与 file_token 只能给一个")
    if save_token is not None:
        chosen = _take_save_token(save_token, "save")
        if not chosen:
            raise ApiError(
                "E_USAGE", "另存为目标已失效；请重新点「另存为」选择位置"
            )
        inner["_save_path"] = chosen
    elif file_token is not None:
        chosen = _take_save_token(file_token, "file")
        if not chosen:
            raise ApiError("E_USAGE", "文件令牌已失效；请重新导出后再试")
        inner["_save_path"] = chosen
    try:
        result = handler(inner)
    except PluginActionError as exc:
        raise ApiError(
            exc.code,
            exc.message,
            hint=exc.hint,
            action=exc.action,
            details=exc.details,
        ) from None
    except ValueError as exc:
        raise ApiError("E_USAGE", str(exc)) from None
    # 插件只把导出结果（绝对路径）交回来；后续「打开 / 定位」也只收令牌，不收路径。
    # 每次带 absolute_path 的结果各发一对一次性令牌，分别给「打开」与「定位」。
    if isinstance(result, dict) and isinstance(result.get("absolute_path"), str):
        absolute = str(result["absolute_path"]).strip()
        if absolute and not result.get("file_tokens"):
            result["file_tokens"] = {
                "file": _mint_save_token(absolute, "file"),
                "reveal": _mint_save_token(absolute, "reveal"),
            }
    return result, []


def _post_restart() -> tuple[Any, list]:
    """先返回 200，再由重启钩子关闭当前进程并（在 ``__main__`` 里）另起新进程。"""
    _RESTART_HOOK()
    return {"status": "restarting"}, []


def restart_requested() -> bool:
    return _RESTART_REQUESTED


def consume_restart_request() -> bool:
    """读一次并清除「需要重启」标记（``__main__`` 退出前用）。"""
    global _RESTART_REQUESTED
    pending = _RESTART_REQUESTED
    _RESTART_REQUESTED = False
    return pending


def _get_ui_version() -> tuple[Any, list]:
    return _build_stamp(), []


#: ``POST /api/plugins/<id>/enable|disable|uninstall``：插件 id 与 POST 路由表同用一份正则。
_PLUGIN_POST_RE = re.compile(
    r"^/api/plugins/([a-z0-9][a-z0-9_-]*)/(enable|disable|uninstall)$"
)
#: b-1346：宿主托管的插件视图状态路由（GET / POST 共用；独立于插件 E1 命名空间）。
_PLUGIN_VIEW_STATE_RE = re.compile(
    r"^/api/plugin-view-state/([a-z0-9][a-z0-9_-]{0,63})$"
)


def _resolve_view_state_plugin_id(path: str) -> str:
    """校验视图状态路由路径里的 plugin_id，并确认是本机已安装插件。"""
    match = _PLUGIN_VIEW_STATE_RE.match(path)
    if match is None:
        raise ApiError("E_USAGE", f"非法插件视图状态路径：{path}")
    plugin_id = match.group(1)
    if len(plugin_id) > 64 or not PLUGIN_ID_RE.match(plugin_id):
        raise ApiError(
            "E_USAGE", f"非法 plugin_id：{plugin_id!r}（小写字母/数字/_/-，≤64 字符）"
        )
    known = {
        str(record.get("plugin_id") or "")
        for record in plugin_manager.plugin_records()
    }
    if plugin_id not in known:
        raise ApiError("E_USAGE", f"未安装的插件：{plugin_id}")
    return plugin_id
#: 上传安装走**原始字节**（不是 JSON 信封）。
_PLUGIN_INSTALL_PATH = "/api/plugins/install"
#: b-1493：主题 zip 上传安装（与插件安装同样的 application/zip 原始通路）。
_THEME_INSTALL_PATH = "/api/themes/install"
_PLUGIN_RESTART_PATH = "/api/plugins/restart"

#: 写端点只接受来自本机回环页面的请求（P6d）：浏览器跨站「简单请求」可以把
#: zip 用 ``text/plain`` 打到回环端点，重启后执行攻击者代码。
#: b-655 起这条门**作用于所有 POST**（原先只有插件 / 外部调用 / 分析的几类端点），
#: 判定函数与原因码不变。
#:
#: b-622 起判定口径改成**用请求自身的 ``Host`` 头当期望来源**（浏览器同源策略用的
#: 就是它），不再拿「服务端 socket 绑定端口」当身份：
#:
#: - ``Host`` 必须是回环字面量（DNS rebinding 的攻击页 Host 是攻击者域名，照样被拒）；
#: - ``Origin``（只有 ``Referer`` 时用后者）的 scheme + netloc（host + port）必须与
#:   ``Host`` 相等，即浏览器眼里同源；端口因此可以与本进程实际绑定端口不同
#:   （端口转发 / 旧实例端口 / 反代都是这个形态），跨站 Origin 仍然不等；
#: - ``Origin: null``（沙箱 iframe / ``file://``）一律拒；
#: - ``Origin`` 与 ``Referer`` 都没有：放行（浏览器 POST 同源时可能只带 Referer，
#:   甚至都不带；剩下的只可能是 curl / CLI / 测试客户端）。
#:
#: b-625 增加 ``Sec-Fetch-Site``（现代浏览器对每个请求都带）作为**首要信号**：
#:
#: - ``same-origin``：浏览器已判定与页面同源，跳过 Origin/Referer 比对放行；
#:   但 **Host 仍必须是回环字面量**——DNS rebinding 的页面也会带 ``same-origin``，
#:   这条不撤。
#: - ``cross-site``：浏览器判定跨站，直接拒（即便 Origin/Referer 缺失或伪造）。
#: - ``same-site`` / 不存在该头：走下面的 Origin/Referer 规则。
_ALLOWED_ORIGIN_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
#: ``Origin`` 的 scheme 只认这两种。https 与 http 同样按「与 Host 同源」判定，
#: 所以本机挂 https 反代（回环 Host + 同源 https Origin）不需要再改门。
_ALLOWED_ORIGIN_SCHEMES = frozenset({"http", "https"})


def _url_parts(source: str) -> Optional[tuple[str, str, int]]:
    """绝对 URL → ``(scheme, host, port)``；没有 scheme / host 或端口非法返回 ``None``。"""
    try:
        parsed = urlsplit(source)
        host = parsed.hostname
        port = parsed.port
    except ValueError:
        return None
    scheme = (parsed.scheme or "").lower()
    if not scheme or not host:
        return None
    if port is None:
        port = 443 if scheme == "https" else 80
    return scheme, host.lower(), port


def _netloc_parts(value: str, scheme: str) -> Optional[tuple[str, int]]:
    """``Host`` 头（host[:port]）→ ``(host, port)``；端口省略时按 scheme 的默认端口。"""
    try:
        parsed = urlsplit("//" + value)
        host = parsed.hostname
        port = parsed.port
    except ValueError:
        return None
    if not host:
        return None
    if port is None:
        port = 443 if scheme == "https" else 80
    return host.lower(), port


def plugin_origin_allowed(
    origin: str, referer: str, host: str, sec_fetch_site: str = ""
) -> tuple[bool, str]:
    """请求来源判定（纯函数，b-622 / b-625；b-655 起用于所有 POST）：``(是否放行, 原因码)``。

    语义见 ``_ALLOWED_ORIGIN_HOSTS`` 上方的注释。原因码用于测试 / 日志 / 拒绝时
    给用户看的诊断文案（``origin_rejection_message``），本身不直接回显。
    """
    origin = (origin or "").strip()
    referer = (referer or "").strip()
    host = (host or "").strip()
    sec_fetch_site = (sec_fetch_site or "").strip().lower()
    if sec_fetch_site == "cross-site":
        return False, "sec-fetch-site-cross-site"
    if sec_fetch_site == "same-origin":
        # 浏览器权威同源信号；Host 仍须回环（DNS rebinding 的页面也会带 same-origin）。
        host_parts = _netloc_parts(host, "http")
        if host_parts is None:
            return False, "host-unparseable"
        if host_parts[0] not in _ALLOWED_ORIGIN_HOSTS:
            return False, "host-not-loopback"
        return True, "sec-fetch-site-same-origin"
    if not origin and not referer:
        return True, "no-browser-origin"
    if origin.lower() == "null":
        return False, "origin-null"
    kind = "origin"
    source = origin
    if not source:
        kind = "referer"
        source = referer
    parsed = _url_parts(source)
    if parsed is None:
        return False, f"{kind}-unparseable"
    scheme, src_host, src_port = parsed
    if scheme not in _ALLOWED_ORIGIN_SCHEMES:
        return False, f"{kind}-bad-scheme"
    host_parts = _netloc_parts(host, scheme)
    if host_parts is None:
        return False, "host-unparseable"
    host_name, host_port = host_parts
    if host_name not in _ALLOWED_ORIGIN_HOSTS:
        return False, "host-not-loopback"
    if (src_host, src_port) != (host_name, host_port):
        return False, f"{kind}-not-same-as-host"
    return True, "same-origin"


#: 拒绝时「可以这样处理」的建议（b-625）：按原因码给针对性指引，而不是笼统的
#: 「检查请求来源」。端口未知时保留 ``<端口>`` 占位符，用户据此知道该用本机地址。
_ORIGIN_REJECTION_ACTIONS = {
    "host-not-loopback": (
        "请用 http://127.0.0.1:<端口> 或 http://localhost:<端口> 打开本机界面；"
        "不要经代理、隧道或 tailnet 域名访问"
    ),
    "host-unparseable": (
        "请直接用浏览器打开 http://127.0.0.1:<端口>；"
        "浏览器之外的工具请显式发送 Host 头"
    ),
    "origin-null": "请用 http://127.0.0.1:<端口> 打开界面，不要用 file:// 或沙箱 iframe",
    "origin-not-same-as-host": (
        "请用与界面地址一致的 http://127.0.0.1:<端口> 打开后再点；不要从别的站点页面发起"
    ),
    "referer-not-same-as-host": (
        "请用与界面地址一致的 http://127.0.0.1:<端口> 打开后再点；不要从别的站点页面发起"
    ),
    "origin-unparseable": "Origin 不是合法的 http(s) 地址；请用 http://127.0.0.1:<端口> 打开界面",
    "referer-unparseable": "Referer 不是合法的 http(s) 地址；请用 http://127.0.0.1:<端口> 打开界面",
    "origin-bad-scheme": "来源 scheme 必须是 http 或 https；请用 http://127.0.0.1:<端口> 打开界面",
    "referer-bad-scheme": "来源 scheme 必须是 http 或 https；请用 http://127.0.0.1:<端口> 打开界面",
    "sec-fetch-site-cross-site": "请从本机界面 http://127.0.0.1:<端口> 发起；跨站页面不能写本机数据",
}
_ORIGIN_REJECTION_ACTION_DEFAULT = "请用 http://127.0.0.1:<端口> 打开本机界面后再操作"


def origin_rejection_message(
    origin: str, referer: str, host: str, sec_fetch_site: str, reason: str
) -> str:
    """把一次来源拒绝拼成**一行紧凑中文**：原因 + 实际收到的四个头（b-625）。

    只回显给已经收到 403 的请求方——不新增任何放行路径。
    """

    def shown(value: str) -> str:
        value = (value or "").strip()
        return value or "无"

    if reason == "host-unparseable" and not (host or "").strip():
        why = "请求没有 Host 头（不是浏览器发起的）"
    elif reason == "host-not-loopback":
        why = f"Host 是 {shown(host)}（非回环地址），本机界面应为 127.0.0.1 / localhost / ::1"
    elif reason == "origin-null":
        why = "Origin 是 null（file:// 或沙箱页面），本机界面不接受"
    elif reason == "origin-not-same-as-host":
        why = f"Origin 是 {shown(origin)}，与 Host {shown(host)} 不同源"
    elif reason == "referer-not-same-as-host":
        why = f"只带 Referer，且 Referer 是 {shown(referer)}，与 Host {shown(host)} 不同源"
    elif reason == "origin-unparseable":
        why = f"Origin 是 {shown(origin)}，不是合法的 http(s) 地址"
    elif reason == "referer-unparseable":
        why = f"Referer 是 {shown(referer)}，不是合法的 http(s) 地址"
    elif reason == "origin-bad-scheme":
        why = f"Origin 的 scheme 不是 http/https（是 {shown(origin)}）"
    elif reason == "referer-bad-scheme":
        why = f"Referer 的 scheme 不是 http/https（是 {shown(referer)}）"
    elif reason == "sec-fetch-site-cross-site":
        why = f"Sec-Fetch-Site 是 {shown(sec_fetch_site)}（浏览器判定为跨站请求）"
    elif reason == "host-unparseable":
        why = f"Host 头无法解析（{shown(host)}）"
    else:
        why = f"原因码 {reason}"
    actual = (
        f"实际收到 Host={shown(host)}、Origin={shown(origin)}、"
        f"Referer={shown(referer)}、Sec-Fetch-Site={shown(sec_fetch_site)}"
    )
    return f"跨站请求被拒绝：{why}；{actual}"


def plugin_origin_verdict(headers: Any) -> tuple[bool, str, str, str]:
    """从请求头得出完整结论：``(放行, 原因码, 拒绝文案, 建议)``（b-625）。

    ``headers`` 是 ``self.headers`` 那样的映射（``.get`` 即可），方便不起 HTTP
    服务直接测。
    """
    origin = headers.get("Origin") or ""
    referer = headers.get("Referer") or ""
    host = headers.get("Host") or ""
    sec_fetch_site = headers.get("Sec-Fetch-Site") or ""
    allowed, reason = plugin_origin_allowed(origin, referer, host, sec_fetch_site)
    if allowed:
        return True, reason, "", ""
    message = origin_rejection_message(origin, referer, host, sec_fetch_site, reason)
    action = _ORIGIN_REJECTION_ACTIONS.get(reason, _ORIGIN_REJECTION_ACTION_DEFAULT)
    return False, reason, message, action


# --------------------------------------------------------------------------- #
# 实验删除 / 两级回收站（b-799）
# --------------------------------------------------------------------------- #
def _bool_option(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip().lower() not in ("", "0", "false", "no", "off")
    return bool(value)


def experiment_attachments(path: Optional[str], exp: Optional[str]) -> tuple[Any, list]:
    """``GET /api/experiment/attachments``：删除弹窗要列的关联项（只读）。"""
    if not exp:
        raise ApiError("E_USAGE", "缺少 exp 参数（实验编号）")
    with _read_session(path) as (root, store):
        project = store.load()
        return trash_store.experiment_attachments(root, project, str(exp)), []


def experiment_trash(payload: dict) -> tuple[Any, list]:
    """``POST /api/experiment/trash``：实验（本体 + 勾选关联项）→ 项目回收站。

    文件先进 trash、索引后改（``trash_experiment`` 只改内存；``store.save`` 是提交点）。
    """
    exp_id = payload.get("exp") or payload.get("exp_id")
    if not exp_id:
        raise ApiError("E_USAGE", "删除实验需要 exp（实验编号）")
    include = payload.get("include") if isinstance(payload.get("include"), dict) else {}
    raw_plates = include.get("plates") or []
    if isinstance(raw_plates, str):
        include_plates = [item.strip() for item in raw_plates.split(",") if item.strip()]
    elif isinstance(raw_plates, (list, tuple)):
        include_plates = [str(item) for item in raw_plates]
    else:
        include_plates = []
    records_mode = str(include.get("records") or "current").lower()
    if records_mode not in ("current", "all", "none"):
        raise ApiError("E_USAGE", f"include.records 只能是 current / all / none：{records_mode!r}")
    with _write_session(payload.get("path")) as (root, store):
        project = store.load()
        updated, report = trash_store.trash_experiment(
            root,
            project,
            str(exp_id),
            include_plates=include_plates,
            records=records_mode,
            runs=_bool_option(include.get("runs")),
            analysis=_bool_option(include.get("analysis")),
            assets=_bool_option(include.get("assets")),
            undo=_bool_option(include.get("undo"), default=True),
            deleted_by=TOOL_VERSION,
        )
        try:
            store.save(updated)
        except BaseException:
            # 提交点失败：文件已进 trash、索引还是旧的 → 把文件搬回原位，
            # 否则用户点那个实验会 E_EXP_NOT_FOUND、恢复又被 exp_exists 拒。
            trash_store.rollback_trash(root, report["trash_id"])
            raise
    warnings = []
    if report.get("pending"):
        warnings.append(
            _warn(
                "W_TRASH_PARTIAL",
                "有部分关联项没能移入回收站；实验已从项目移除，可从回收站恢复",
                {"pending": report["pending"]},
            )
        )
    return report, warnings


def trash_list(path: Optional[str]) -> tuple[Any, list]:
    """``GET /api/trash``：扫项目内 ``trash/*/trash.json``。"""
    with _read_session(path) as (root, _store):
        return {"entries": trash_store.list_entries(root)}, []


def trash_restore(payload: dict) -> tuple[Any, list]:
    """``POST /api/trash/restore``：按清单把条目移回原位并重建索引。"""
    trash_ids = payload.get("trash_ids") or []
    if isinstance(trash_ids, str):
        trash_ids = [item.strip() for item in trash_ids.split(",") if item.strip()]
    if not trash_ids:
        raise ApiError("E_USAGE", "恢复需要 trash_ids")
    with _write_session(payload.get("path")) as (root, store):
        project = store.load()
        updated, report = trash_store.restore_entries(root, project, list(trash_ids))
        if report["restored"]:
            restored_ids = [item["trash_id"] for item in report["restored"]]
            try:
                store.save(updated)
            except BaseException:
                # 提交点失败：文件已搬回原位、索引仍缺该实验 → 搬回 trash，
                # 条目仍在，用户可重试恢复。
                trash_store.rollback_restore(root, restored_ids)
                raise
            # 先 save 成功，再清清单与空壳目录。
            trash_store.finalize_restored(root, restored_ids)
    warnings = []
    for conflict in report.get("conflicts") or []:
        warnings.append(
            _warn(
                "W_TRASH_CONFLICT",
                conflict.get("message")
                or f"回收站条目 {conflict.get('trash_id')} 与项目现有文件冲突，未恢复",
                conflict,
            )
        )
    for missing in report.get("missing") or []:
        warnings.append(_warn("W_TRASH_MISSING", f"回收站条目不存在：{missing}"))
    return report, warnings


def trash_purge(payload: dict) -> tuple[Any, list]:
    """``POST /api/trash/purge``：整目录送系统回收站；送不进就留在项目回收站。"""
    trash_ids = payload.get("trash_ids") or []
    if isinstance(trash_ids, str):
        trash_ids = [item.strip() for item in trash_ids.split(",") if item.strip()]
    if not trash_ids:
        raise ApiError("E_USAGE", "彻底删除需要 trash_ids")
    port = get_trash_port()
    with _write_session(payload.get("path")) as (root, _store):
        result = trash_store.purge_entries(root, list(trash_ids), port.send_to_trash)
    warnings = []
    for kept in result.get("kept") or []:
        warnings.append(
            _warn(
                "W_SYSTEM_TRASH_UNAVAILABLE",
                "无法送入系统回收站，条目仍保留在项目回收站",
                kept,
            )
        )
    return result, warnings


_GET_ROUTES = {
    "/api/health": lambda q: _get_health(),
    "/api/ui-version": lambda q: _get_ui_version(),
    "/api/plugins": lambda q: _get_plugins(),
    # b-1493：风格包列表 / 当前生效主题 / 外观 / 回退原因。
    "/api/themes": lambda q: (theme_store.theme_api(), []),
    "/api/registrations": lambda q: _get_registrations(),
    "/api/services": lambda q: _get_services(),
    "/api/labels": lambda q: labels(),
    "/api/messages": lambda q: messages(),
    "/api/options": lambda q: options(),
    "/api/experiment-types": lambda q: experiment_type_sets(),
    "/api/project": lambda q: project_info(_param(q, "path")),
    # b-981：导出预览是只读扫描，走 GET（写 zip 才走 POST 另存为）。
    "/api/project/export/preview": lambda q: project_export_preview(
        {"path": _param(q, "path")}
    ),
    "/api/experiments": lambda q: experiments(_param(q, "path")),
    "/api/experiment/attachments": lambda q: experiment_attachments(
        _param(q, "path"), _param(q, "exp")
    ),
    # b-799：项目回收站（扫描 trash/*/trash.json）。
    "/api/trash": lambda q: trash_list(_param(q, "path")),
    "/api/experiment": lambda q: experiment_detail(
        _param(q, "path"), _param(q, "exp")
    ),
    "/api/plates": lambda q: plates(_param(q, "path"), _param(q, "exp")),
    "/api/board": lambda q: board_data(_param(q, "path"), _param(q, "exp"), _param(q, "plate")),
    "/api/plate/labels": lambda q: plate_labels(_param(q, "path"), _param(q, "plate")),
    "/api/entities": lambda q: entities(
        _param(q, "path"), _param(q, "q"), _flag(q, "include_archived")
    ),
    "/api/reagents": lambda q: reagents(_param(q, "path"), _param(q, "q")),
    # b-867：可导入的溶液配制产物列表。
    "/api/solution/records": lambda q: solution_records(_param(q, "path")),
    "/api/runs": lambda q: runs(_param(q, "path"), _param(q, "exp")),
    "/api/run": lambda q: run_detail(_param(q, "path"), _param(q, "run_id")),
    "/api/rules": lambda q: rules(),
    "/api/reference": lambda q: reference(),
    "/api/recent": lambda q: recent(),
    # b-976：多项目注册表（树的数据源）。
    "/api/projects": lambda q: projects_list(),
    # b-978：新建实验弹窗「从示例开始」的示例清单。
    "/api/sample/experiments": lambda q: sample_experiments(),
    #: 使用体验反馈历史（b-687）：本机态，不属于任何项目。
    "/api/feedback/list": lambda q: feedback_list(q),
    "/api/ui-state": lambda q: ui_state(),
    "/api/commands": lambda q: commands(),
    "/api/command-meta": lambda q: command_meta(),
    "/api/settings": lambda q: settings_get(),
    "/api/settings/effective": lambda q: settings_effective(),
    "/api/settings/dependencies": lambda q: settings_dependencies(
        refresh=_flag(q, "refresh")
    ),
    # b-1033：自定义应用图标与 Windows 快捷方式现状。
    "/api/app/icon": lambda q: app_icon_get(),
    "/api/exposure/baselines": lambda q: exposure_baselines(
        _param(q, "path"),
        _param(q, "site"),
        _param(q, "sampled_after"),
        _param(q, "sampled_before"),
    ),
    "/api/exposure/methods": lambda q: exposure_methods(),
    "/api/exposure/records": lambda q: exposure_records(_param(q, "path")),
    "/api/exposure/record": lambda q: exposure_record(
        _param(q, "path"), _param(q, "record_id")
    ),
    "/api/acute/check": lambda q: acute_check(
        {"path": _param(q, "path"), "exp": _param(q, "exp")}
    ),
    "/api/records": lambda q: experiment_records(
        _param(q, "path"),
        _param(q, "kind"),
        _param(q, "since"),
        _param(q, "until"),
        _param(q, "q"),
        _param(q, "history"),
        _param(q, "exp"),
    ),
    "/api/record": lambda q: experiment_record(
        _param(q, "path"), _param(q, "record_id"), _param(q, "preview")
    ),
    # b-1535：实验记录归类文件夹（项目根 record_groups.json）。
    "/api/record-groups": lambda q: record_groups_get(_param(q, "path")),
    # b-1543：项目级素材库结构化列表（三类 / 归类 / 别名 / 移出过滤）。
    "/api/assets/library": lambda q: assets_library_get(_param(q, "path")),
    "/api/qpcr/state": lambda q: qpcr_state(
        _param(q, "path"), _param(q, "exp")
    ),
    "/api/qpcr/board": lambda q: qpcr_board(
        _param(q, "path"),
        _param(q, "exp"),
        _param(q, "plate"),
        _param(q, "run_id"),
        _param(q, "file"),
    ),
    "/api/qpcr/rna": lambda q: qpcr_rna_list(
        _param(q, "path"), _param(q, "exp")
    ),
    "/api/external/job": external_job,
    "/api/analysis/job": analysis_job,
    "/api/analysis/methods": lambda q: analysis_methods_endpoint(),
    # b-735：结果与图的磁盘身份（读侧）——列表 + 读回。
    "/api/analysis/list": lambda q: analysis_list(q),
    "/api/analysis/read": lambda q: analysis_read(q),
    # b-663 / b-670：程序更新（设置 → 关于）。更新不属于任何项目，不取项目锁。
    "/api/update/check": lambda q: update_check(q),
    "/api/update/state": lambda q: update_state_endpoint(),
    "/api/update/job": lambda q: update_job(q),
}


#: b-1023 P3：关于页外链白名单前缀（含 /releases、/releases/tag/...）。
OPEN_URL_ALLOWED_PREFIX = "https://github.com/likkj/toxlib"


def _open_url_allowed(url: Any) -> bool:
    """只放行 ``https://github.com/likkj/toxlib`` 下的地址（防前缀绕过）。

    b-1025：路径先反复 percent-decode 再按段消解 ``.`` / ``..``，规范化后仍须落在
    ``/likkj/toxlib`` 内；``/../..``、``%2e%2e`` 之类越出前缀的地址一律拒绝。
    """
    if not isinstance(url, str) or not url:
        return False
    if any(ch.isspace() or ord(ch) < 0x20 for ch in url) or "\\" in url:
        return False
    prefix = OPEN_URL_ALLOWED_PREFIX
    if not (
        url == prefix
        or url.startswith(prefix + "/")
        or url.startswith(prefix + "#")
        or url.startswith(prefix + "?")
    ):
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if not (
        parts.scheme == "https"
        and parts.hostname == "github.com"
        and parts.username is None
        and parts.password is None
        and parts.port is None
    ):
        return False
    path = parts.path or ""
    for _ in range(8):
        decoded = unquote(path)
        if decoded == path:
            break
        path = decoded
    else:
        return False
    if any(ch.isspace() or ord(ch) < 0x20 for ch in path):
        return False
    resolved: list[str] = []
    for segment in path.split("/"):
        if not segment or segment == ".":
            continue
        if segment == "..":
            if not resolved:
                return False
            resolved.pop()
            continue
        resolved.append(segment)
    normalized = "/" + "/".join(resolved) if resolved else "/"
    return normalized == "/likkj/toxlib" or normalized.startswith("/likkj/toxlib/")


def open_url(payload: dict[str, Any]) -> tuple[Any, list]:
    """``POST /api/open-url``：用系统默认浏览器打开白名单外链（b-1023 P3）。"""
    url = payload.get("url")
    if not _open_url_allowed(url):
        raise ApiError(
            "E_URL_NOT_ALLOWED",
            "只允许打开 toxlib 的 GitHub 链接",
            hint=f"仅支持 {OPEN_URL_ALLOWED_PREFIX} 开头的地址",
        )
    _dialog, reveal_port = get_host()
    try:
        opened = reveal_port.open_path(url)
    except Exception:
        opened = False
    if not opened:
        raise ApiError("E_IO", "无法打开链接")
    return {"url": url, "opened": True}, []


def update_check(query: dict[str, list[str]]) -> tuple[Any, list]:
    """``GET /api/update/check``：查版，登记检查时间供角标与 24h 节流。

    b-1023 P2：查到新版且「自动下载更新」开时也触发预下载（与启动检查共用
    ``updater.prefetch_after_check``）；有更新 job 在跑时跳过，避免重复下载。
    """
    from adapters.updater import (
        UpdateError,
        check_update,
        prefetch_after_check,
        record_check_error,
        record_check_result,
    )

    try:
        result = check_update(source=_param(query, "source"))
    except UpdateError as exc:
        try:
            record_check_error(exc)
        except Exception:  # noqa: BLE001 - 状态写失败不影响返回错误
            pass
        raise ApiError(
            exc.code, exc.message, hint=exc.hint, details=exc.details
        ) from None
    try:
        record_check_result(result)
    except Exception:  # noqa: BLE001 - 状态写失败不影响查版结果
        pass
    if _running_update_job() is None:
        try:
            prefetch_after_check(result)
        except Exception:  # noqa: BLE001 - 预下载失败不影响查版结果
            pass
    return result, []


_CANONICAL_VERSION_RE = re.compile(
    r"(\d+(?:\.\d+)*)(-test(?:\.(\d+))?)?$", re.IGNORECASE
)


def _canonical_version_text(value: Any) -> Optional[str]:
    """把配置里的版本串归一成 ``1.2.2`` 或带测试版后缀的形式。

    保留 ``-test`` / ``-test.N`` 后缀（不再用数字元组 join 折叠掉后缀）。
    """
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().lstrip("vV")
    match = _CANONICAL_VERSION_RE.search(text)
    if match:
        suffix = (match.group(2) or "").lower()
        return match.group(1) + suffix
    return text or None


def _update_current_version(config: dict[str, Any]) -> Optional[str]:
    """当前版本：以安装目录 ``core/version.py`` 为唯一真源（b-1081）。

    旧实现取磁盘与 ``installer.json`` 记录的较新者（b-1042），记录被误写偏高时
    （如 installer.json 记 1.1.1 而安装根 1.1.0）会把旧版显示成新版。现在：
    磁盘版本读得到就用磁盘；读不到才退回记录 / 运行期版本。
    """
    from adapters.updater import read_version_at

    install_dir = str(config.get("install_dir") or "")
    disk = read_version_at(install_dir) if install_dir else None
    if disk:
        return _canonical_version_text(disk)
    recorded = _canonical_version_text(config.get("version"))
    if recorded:
        return recorded
    from core.version import TOOL_VERSION_NUMBER

    return _canonical_version_text(TOOL_VERSION_NUMBER)


def update_state_endpoint() -> tuple[Any, list]:
    """``GET /api/update/state``：角标 / 预下载 / 暂存状态（只读）。"""
    from adapters.updater import (
        is_newer,
        load_config,
        load_update_state,
        prefetch_enabled,
        should_show_badge,
        update_log_path,
    )

    state = load_update_state()
    config = load_config()
    current = _update_current_version(config)
    raw_last = state.get("last_result")
    last: dict[str, Any] = dict(raw_last) if isinstance(raw_last, dict) else {}
    # b-1042 / b-1045：旧 update-state.json 的 last_result / staged 可能落后于当前版本。
    # 实际当前版本（运行期/磁盘/记录取较新者）是唯一比较基准；last_result.current_version
    # 仅在实际值缺失时兜底。latest <= actual current 一律不算「有新版本」，过期暂存不对外
    # 暴露（不删用户文件）。
    last_current = current or last.get("current_version")
    if (
        last.get("update_available")
        and last.get("latest_version")
        and last_current
        and not is_newer(last.get("latest_version"), last_current)
    ):
        last["update_available"] = False
    staged = state.get("staged")
    staged_version = staged.get("version") if isinstance(staged, dict) else None
    if isinstance(staged, dict) and current:
        # b-1065：显式本地版本包（source_kind=local）允许降级 / 同版本，不按「必须更新」过滤。
        if staged.get("source_kind") != "local" and (
            not staged_version or not is_newer(staged_version, current)
        ):
            staged = None
    # b-1177：last_apply_error 仅当仍对应有效 staged 且版本一致时才对外暴露；
    # staged 被过滤为 None 时旧失败记录不得盖住 update_available（b-1175 现场）。
    apply_err = state.get("last_apply_error")
    if not (
        isinstance(staged, dict)
        and isinstance(apply_err, dict)
        and (
            not apply_err.get("version")
            or str(apply_err.get("version")) == str(staged.get("version") or "")
        )
    ):
        apply_err = None
    badge_source = {"last_result": last}
    return (
        {
            "current_version": current,
            "badge": should_show_badge(badge_source, current_version=current),
            "last_check_at": state.get("last_check_at"),
            "last_result": last or state.get("last_result"),
            # b-672 F2：启动检查拿到的发布说明也回传，关于页被动路径才能显示。
            # b-674：只取真发布说明，不回退到 notes（那里可能有状态话术）。
            "release_notes": last.get("release_notes") or "",
            "predownload": state.get("predownload"),
            "staged": staged,
            "last_apply_error": apply_err,
            "update_log": str(update_log_path()),
            "prefetch": prefetch_enabled(),
        },
        [],
    )


# --------------------------------------------------------------------------- #
# 更新 job（b-670）：POST 立即返回 job_id，后台线程跑准备，GET 轮询阶段
# --------------------------------------------------------------------------- #
_UPDATE_JOBS: dict[str, dict[str, Any]] = {}
_UPDATE_JOBS_LOCK = threading.Lock()
_UPDATE_JOB_LIMIT = 8
#: 准备完成后延迟重启，让最后一次轮询能把「已准备好」写回页面。
_RESTART_DELAY_SECONDS = 1.5


def _update_job_register(job_id: str) -> None:
    with _UPDATE_JOBS_LOCK:
        if len(_UPDATE_JOBS) >= _UPDATE_JOB_LIMIT:
            finished = [
                key
                for key, record in _UPDATE_JOBS.items()
                if record.get("state") != "running"
            ]
            for old in finished[: len(_UPDATE_JOBS) - _UPDATE_JOB_LIMIT + 1]:
                _UPDATE_JOBS.pop(old, None)
        _UPDATE_JOBS[job_id] = {
            "job_id": job_id,
            "state": "running",
            "stage": "",
            "stages": [],
            "result": None,
            "started_at": _utc_now(),
            "finished_at": None,
        }


def _update_job_update(job_id: str, **changes: Any) -> None:
    with _UPDATE_JOBS_LOCK:
        record = _UPDATE_JOBS.get(job_id)
        if record is not None:
            record.update(changes)


def _update_job_stage(job_id: str, message: str) -> None:
    with _UPDATE_JOBS_LOCK:
        record = _UPDATE_JOBS.get(job_id)
        if record is None:
            return
        record["stage"] = message
        record.setdefault("stages", []).append(message)


def _update_job_finish(job_id: str, state: str, result: Any) -> None:
    _update_job_update(job_id, state=state, result=result, finished_at=_utc_now())


def _running_update_job() -> Optional[str]:
    with _UPDATE_JOBS_LOCK:
        for job_id, record in _UPDATE_JOBS.items():
            if record.get("state") == "running":
                return job_id
    return None


def update_run(payload: dict[str, Any]) -> tuple[Any, list]:
    """``POST /api/update/run``：登记 job 并立即返回 ``job_id``。

    真正的下载 / 校验 / 解包（不重建 venv）在后台线程做（``defer_apply=True``），
    运行目录不动；完成后由后台线程请求重启，``__main__`` 退出前切换版本。
    """
    source = payload.get("source")
    force = bool(payload.get("force"))
    local_path = payload.get("local_path")
    if local_path is not None:
        if not isinstance(local_path, str) or not local_path.strip():
            raise ApiError(
                "E_UPDATE_LOCAL_PATH",
                "未指定本地版本包路径",
                hint="填写或浏览选择本地版本包目录 / 单个版本包文件",
            )
        local_path = local_path.strip()
    existing = _running_update_job()
    if existing is not None:
        return {"job_id": existing, "state": "running", "reused": True}, []
    job_id = uuid.uuid4().hex
    _update_job_register(job_id)
    threading.Thread(
        target=_run_update_job,
        args=(job_id, source, force, local_path),
        name="toxlib-update-job",
        daemon=True,
    ).start()
    return {"job_id": job_id, "state": "running"}, []


def _run_update_job(
    job_id: str, source: Any, force: bool, local_path: Optional[str] = None
) -> None:
    from adapters.updater import (
        UpdateError,
        record_check_result,
        run_local_update,
        run_update,
    )

    def stage(message: str) -> None:
        _update_job_stage(job_id, message)

    try:
        if local_path:
            result = run_local_update(
                local_path,
                defer_apply=True,
                stage=stage,
            )
        else:
            result = run_update(
                source=source if isinstance(source, str) else None,
                force=force,
                defer_apply=True,
                stage=stage,
            )
    except UpdateError as exc:
        try:
            from adapters.updater import append_update_log

            append_update_log(
                "prepare",
                "job_failed",
                version=None,
                error=exc,
                details={"code": exc.code, "hint": exc.hint},
            )
        except Exception:  # noqa: BLE001 - 日志写入失败不影响 job 结果
            pass
        _update_job_finish(
            job_id,
            "failed",
            {
                "code": exc.code,
                "message": exc.message,
                "hint": exc.hint,
                "details": exc.details,
            },
        )
        return
    except Exception as exc:  # noqa: BLE001 - 后台线程不允许把异常漏出去
        try:
            from adapters.updater import append_update_log

            append_update_log("prepare", "job_failed", version=None, error=exc)
        except Exception:  # noqa: BLE001
            pass
        _update_job_finish(
            job_id, "failed", {"code": "E_UPDATE_INSTALL", "message": str(exc)}
        )
        return

    # b-672：本次 job 的结论（含 release notes）也登记进状态——启动检查被 24h
    # 节流跳过时，关于页/角标仍能拿到最新一次检查的结果。
    try:
        record_check_result(result)
    except Exception:  # noqa: BLE001 - 状态写失败不影响 job 结果
        pass

    warnings = result.pop("warnings", [])
    if result.get("pending_apply"):
        _update_job_stage(job_id, "等待重启")
        _update_job_finish(job_id, "done", result)
        threading.Thread(
            target=_restart_after_update, name="toxlib-update-restart", daemon=True
        ).start()
    elif warnings:
        result["warnings"] = warnings
        _update_job_finish(job_id, "done", result)
    else:
        _update_job_finish(job_id, "done", result)


def _restart_after_update() -> None:
    time.sleep(_RESTART_DELAY_SECONDS)
    try:
        _RESTART_HOOK()
    except Exception:  # noqa: BLE001
        pass


def update_job(query: dict[str, list[str]]) -> tuple[Any, list]:
    """``GET /api/update/job?job_id=``：``running`` / ``done`` / ``failed``。"""
    job_id = _param(query, "job_id")
    if not job_id:
        raise ApiError("E_USAGE", "查询更新任务需要 job_id")
    with _UPDATE_JOBS_LOCK:
        record = _UPDATE_JOBS.get(job_id)
        if record is None:
            raise ApiError("E_NOT_FOUND", f"没有这个更新任务：{job_id}")
        data = {
            "job_id": job_id,
            "state": record.get("state"),
            "stage": record.get("stage") or "",
            "stages": list(record.get("stages") or []),
            "started_at": record.get("started_at"),
            "finished_at": record.get("finished_at"),
            "result": record.get("result"),
        }
    return data, []


def app_rebuild(payload: dict[str, Any]) -> tuple[Any, list]:
    """``POST /api/app/rebuild``：重建 ``~/Applications/Toxlib.app``（b-694）。

    薄壳是 swiftc 编的 Mach-O，更新器不碰它；图标 / plist 模板变更后需要在
    本机重编并原子换入，重启应用才生效。
    """
    from adapters.updater import UpdateError, rebuild_app

    state_png = app_icon_store.png_path(settings_store.state_home())
    if state_png.is_file():
        # b-1532：旧版保存的方形自定义图标在重建前就地补圆角透明蒙版。
        try:
            app_icon_store.ensure_rounded_png_file(state_png)
        except Exception:  # noqa: BLE001 - 补蒙版失败不阻塞重建，保持原图
            pass
    icon = str(state_png) if state_png.is_file() else None
    try:
        result = rebuild_app(icon=icon)
    except UpdateError as exc:
        raise ApiError(
            exc.code, exc.message, hint=exc.hint, details=exc.details
        ) from None
    return result, []



def _app_icon_shortcut_exists(lnk: Optional[Path]) -> bool:
    try:
        return bool(lnk is not None and lnk.is_file())
    except OSError:
        return False


def app_icon_get() -> tuple[Any, list]:
    """``GET /api/app/icon``：自定义图标与 Windows 快捷方式现状（b-1033）。"""
    home = settings_store.state_home()
    png = app_icon_store.png_path(home)
    ico = app_icon_store.ico_path(home)
    state = app_icon_store.shortcut_state(ico)
    return {
        "custom": png.is_file(),
        "has_ico": ico.is_file(),
        "platform": app_icon_store.platform_name(),
        "shortcut_exists": bool(state.get("exists")),
        "shortcut_custom": bool(state.get("custom")),
        "shortcut_path": state.get("path") or "",
    }, []


def app_icon_update(payload: dict[str, Any]) -> tuple[Any, list]:
    """``POST /api/app/icon``：上传裁剪后的 PNG（+ 六尺寸 ICO 源图）或恢复默认（b-1033）。"""
    home = settings_store.state_home()
    png_file = app_icon_store.png_path(home)
    ico_file = app_icon_store.ico_path(home)
    platform = app_icon_store.platform_name()
    lnk = app_icon_store.shortcut_path()

    if payload.get("reset") is True:
        removed = app_icon_store.remove_icons(home)
        cleared = False
        try:
            result = app_icon_store.clear_shortcut_icon(ico_file)
            cleared = bool(result.get("cleared"))
        except (OSError, subprocess.SubprocessError):
            pass
        _notify_app_icon_refreshed()
        return {
            "custom": False,
            "has_ico": False,
            "removed": removed,
            "platform": platform,
            "shortcut_exists": _app_icon_shortcut_exists(lnk),
            "shortcut_custom": False,
            "shortcut_cleared": cleared,
        }, []

    try:
        png_bytes = app_icon_store.decode_base64(
            payload.get("png_base64"),
            max_bytes=app_icon_store.MAX_MAIN_PNG_BYTES,
            label="主图",
        )
        app_icon_store.validate_main_png(png_bytes)
        entries = app_icon_store.validate_ico_pngs(
            payload.get("ico_pngs"), platform=platform
        )
        ico_bytes = app_icon_store.build_ico(entries) if entries else None
    except ValueError as exc:
        raise ApiError("E_USAGE", str(exc)) from None

    app_icon_store.write_icons(home, png_bytes, ico_bytes)
    shortcut_exists = False
    shortcut_updated = False
    shortcut_custom = False
    if platform == "windows":
        if ico_file.is_file():
            try:
                result = app_icon_store.update_shortcut_icon(ico_file)
                shortcut_exists = bool(result.get("exists"))
                shortcut_updated = bool(result.get("updated"))
                # b-1035：只有 ico 实际存在且写入成功才报自定义。
                shortcut_custom = bool(shortcut_updated and ico_file.is_file())
            except (OSError, subprocess.SubprocessError):
                shortcut_exists = _app_icon_shortcut_exists(lnk)
        else:
            shortcut_exists = _app_icon_shortcut_exists(lnk)
    _notify_app_icon_refreshed()
    return {
        "custom": True,
        "has_ico": ico_bytes is not None,
        "platform": platform,
        "shortcut_exists": shortcut_exists,
        "shortcut_updated": shortcut_updated,
        "shortcut_custom": shortcut_custom,
    }, []


def app_icon_shortcut(payload: dict[str, Any]) -> tuple[Any, list]:
    """``POST /api/app/icon/shortcut``：显式创建 / 更新 Windows 桌面快捷方式（b-1033）。"""
    if app_icon_store.platform_name() != "windows":
        raise ApiError("E_USAGE", "只有 Windows 支持桌面快捷方式")
    if payload.get("create") is not True:
        raise ApiError("E_USAGE", "create 必须为 true")
    home = settings_store.state_home()
    ico_file = app_icon_store.ico_path(home)
    if ico_file.is_file():
        # b-1532：旧版保存的方形 ICO 在写入快捷方式前就地补圆角。
        try:
            app_icon_store.ensure_rounded_ico_file(ico_file)
        except Exception:  # noqa: BLE001 - 补蒙版失败不阻塞快捷方式
            pass
    ico_arg = ico_file if ico_file.is_file() else None
    lnk = app_icon_store.shortcut_path()
    if lnk is None:
        raise ApiError("E_USAGE", "找不到桌面目录")
    try:
        if lnk.is_file():
            # b-1035：没有实际存在的 app-icon.ico 时拒绝更新，并清掉可能残留的失效指向。
            if not ico_file.is_file():
                try:
                    app_icon_store.clear_shortcut_icon(ico_file)
                except (OSError, subprocess.SubprocessError):
                    pass
                raise ApiError(
                    "E_USAGE",
                    "还没有自定义图标，无法更新快捷方式图标",
                    hint="先选择图片并保存应用图标",
                )
            result = app_icon_store.update_shortcut_icon(ico_file)
            return {
                "created": False,
                "updated": bool(result.get("updated")),
                "path": result.get("path") or str(lnk),
                "shortcut_exists": True,
                "shortcut_custom": bool(result.get("updated") and ico_file.is_file()),
            }, []
        exe = app_icon_store.resolve_launcher_exe()
        if exe is None:
            raise ApiError(
                "E_USAGE",
                "找不到当前安装的 toxlib.exe，无法创建快捷方式",
                hint="先完成安装，或设置 TOXLIB_LAUNCHER",
            )
        result = app_icon_store.create_shortcut(exe, ico=ico_arg)
        return {
            "created": True,
            "updated": False,
            "path": result.get("path") or str(lnk),
            "shortcut_exists": True,
            "shortcut_custom": ico_arg is not None,
        }, []
    except ApiError:
        raise
    except (OSError, subprocess.SubprocessError) as exc:
        raise ApiError("E_IO", f"处理桌面快捷方式失败：{exc}") from None


#: 返回原始字节（不是 JSON 信封）的 GET：产物下载。
_RAW_GET_ROUTES = {
    "/api/run/artifact": lambda q: run_artifact(
        _param(q, "path"), _param(q, "run_id"), _param(q, "name")
    ),
    "/api/records/export": lambda q: experiment_record_export(
        _param(q, "path"), _param(q, "record_id")
    ),
    #: b-868：分析数据表导出（实测 / 派生各一张 sheet，各自表头）。
    "/api/analysis/export": analysis_tables_export,
    #: 对外规范下载（b-610）：「参考」栏与「设置 → 插件」共用同一个端点。
    "/api/reference/guide": lambda q: plugin_guide(),
    #: 化合物库导入引导原文与截图（b-695）：「参考」栏固定条目。
    "/api/reference/pubchem-guide": lambda q: pubchem_guide(q),
    "/api/reference/pubchem-guide-image": lambda q: pubchem_guide_image(q),
    #: b-1065：网络代理与本地版本包说明原文与 Clash Verge 截图。
    "/api/reference/network-guide": lambda q: network_guide(q),
    "/api/reference/network-guide-image": lambda q: network_guide_image(q),
    #: 项目内照片预览（b-794）：内联返回图片字节，供应用内弹窗。
    "/api/photo": lambda q: photo_preview(q),
    #: 使用体验反馈导出 zip（b-647）：附件下载，不暴露成静态文件。
    "/api/feedback/export": lambda q: feedback_export(q),
}

_UI_OPEN_VIEW_RE = re.compile(r"^[a-z][a-z0-9-]*$")


def _ui_norm_path(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip().replace("\\", "/")
    while len(text) > 1 and text.endswith("/"):
        text = text[:-1]
    return text.lower()


def _active_ui_hub() -> ui_events.UiCommandHub:
    server = _ACTIVE_SERVER
    hub = getattr(server, "ui_hub", None) if server is not None else None
    return hub if hub is not None else ui_events.UiCommandHub()


def _ui_validate_open_payload(payload: dict) -> dict:
    """校验 POST /api/ui/open-tab 请求体（未知字段忽略；失败抛 ApiError）。"""
    if not isinstance(payload, dict):
        raise ApiError("E_SCHEMA_INVALID", "请求体必须是 JSON 对象")

    def opt_str(name: str, max_len: int = 200) -> Optional[str]:
        value = payload.get(name)
        if value is None:
            return None
        if not isinstance(value, str):
            raise ApiError("E_SCHEMA_INVALID", f"{name} 必须是字符串")
        text = value.strip()
        if not text:
            return None
        if len(text) > max_len:
            raise ApiError("E_SCHEMA_INVALID", f"{name} 超过 {max_len} 字符")
        return text

    view = payload.get("view")
    if not isinstance(view, str) or not view.strip():
        raise ApiError("E_SCHEMA_INVALID", "view 必填且必须是字符串")
    view = view.strip()
    if not _UI_OPEN_VIEW_RE.match(view) or not workbench_views.is_openable_view(view):
        raise ApiError(
            "E_VIEW_UNKNOWN",
            f"未知视图：{view!r}",
            hint="可用视图：" + "、".join(workbench_views.OPENABLE_VIEW_LIST),
        )
    new = payload.get("new", False)
    if not isinstance(new, bool):
        raise ApiError("E_SCHEMA_INVALID", "new 必须是布尔值")
    switch_project = payload.get("switchProject", False)
    if not isinstance(switch_project, bool):
        raise ApiError("E_SCHEMA_INVALID", "switchProject 必须是布尔值")
    wait_raw = payload.get("waitMs", ui_events.UI_EVENT_DEFAULT_WAIT_MS)
    if isinstance(wait_raw, bool) or not isinstance(wait_raw, int):
        raise ApiError("E_SCHEMA_INVALID", "waitMs 必须是整数")
    if wait_raw < 0 or wait_raw > ui_events.UI_EVENT_MAX_WAIT_MS:
        raise ApiError(
            "E_SCHEMA_INVALID",
            f"waitMs 超出范围（0–{ui_events.UI_EVENT_MAX_WAIT_MS}）",
        )
    return {
        "view": view,
        "key": opt_str("key"),
        "title": opt_str("title"),
        "exp": opt_str("exp"),
        "plate": opt_str("plate"),
        "recordId": opt_str("recordId"),
        "runId": opt_str("runId"),
        "analysisId": opt_str("analysisId"),
        "new": new,
        # 用户拍板：不实现 --switch-project，跨项目一律拒绝。
        "switchProject": False,
        "project": opt_str("project", 1024),
        "window": opt_str("window", 128),
        "waitMs": wait_raw,
    }


def ui_open_tab(payload: dict, hub: Optional[ui_events.UiCommandHub] = None) -> tuple[Any, list]:
    """POST /api/ui/open-tab：推工作台指令并等前端 ack（b-1611；b-1657 扩 close/reopen）。"""
    action = payload.get("action", "open-tab") if isinstance(payload, dict) else "open-tab"
    if action is None:
        action = "open-tab"
    if not isinstance(action, str):
        raise ApiError("E_SCHEMA_INVALID", "action 必须是字符串")
    action = action.strip() or "open-tab"
    hub = hub if hub is not None else _active_ui_hub()
    if action == "close-tab":
        return _ui_close_tab(payload, hub)
    if action == "reopen-tab":
        return _ui_reopen_tab(payload, hub)
    if action != "open-tab":
        raise ApiError(
            "E_USAGE",
            f"未知动作：{action!r}",
            hint="可用动作：open-tab / close-tab / reopen-tab",
        )
    req = _ui_validate_open_payload(payload)
    target_project = req["project"]
    if target_project:
        current = current_project()
        if current is None or _ui_norm_path(current) != _ui_norm_path(target_project):
            current_text = str(current) if current is not None else "（未打开项目）"
            raise ApiError(
                "E_PROJECT_MISMATCH",
                f"界面当前项目 {current_text} 与目标项目 {target_project} 不一致",
                hint=f"请先在 GUI 中打开项目 {target_project} 后重试；ui open 不会自动切换项目",
            )
    event_payload = {
        "command_id": uuid.uuid4().hex,
        "view": req["view"],
        "key": req["key"],
        "title": req["title"],
        "exp": req["exp"],
        "plate": req["plate"],
        "recordId": req["recordId"],
        "runId": req["runId"],
        "analysisId": req["analysisId"],
        "new": req["new"],
        "project": req["project"],
        "switchProject": False,
        "ts": ui_events.now_iso(),
    }
    try:
        return (
            hub.dispatch(
                event_payload,
                window=req["window"],
                wait_ms=req["waitMs"],
                front_window=ui_events.front_window_id(),
            ),
            [],
        )
    except ui_events.UiCommandError as exc:
        raise ApiError(
            exc.code,
            exc.message,
            hint=exc.hint,
            action=ERROR_ACTIONS.get(exc.code, ""),
            details=exc.details,
        ) from None


#: b-1657：/api/ui/open-tab 的关闭模式与重开动作。
_UI_CLOSE_MODES = ("tab", "current", "view", "others", "right")


def _ui_command_str(payload: dict, name: str, max_len: int = 200) -> Optional[str]:
    value = payload.get(name)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ApiError("E_SCHEMA_INVALID", f"{name} 必须是字符串")
    text = value.strip()
    if not text:
        return None
    if len(text) > max_len:
        raise ApiError("E_SCHEMA_INVALID", f"{name} 超过 {max_len} 字符")
    return text


def _ui_command_wait_ms(payload: dict) -> int:
    wait_raw = payload.get("waitMs", ui_events.UI_EVENT_DEFAULT_WAIT_MS)
    if isinstance(wait_raw, bool) or not isinstance(wait_raw, int):
        raise ApiError("E_SCHEMA_INVALID", "waitMs 必须是整数")
    if wait_raw < 0 or wait_raw > ui_events.UI_EVENT_MAX_WAIT_MS:
        raise ApiError(
            "E_SCHEMA_INVALID",
            f"waitMs 超出范围（0–{ui_events.UI_EVENT_MAX_WAIT_MS}）",
        )
    return wait_raw


def _ui_require_same_project(target_project: Optional[str]) -> None:
    if not target_project:
        return
    current = current_project()
    if current is None or _ui_norm_path(current) != _ui_norm_path(target_project):
        current_text = str(current) if current is not None else "（未打开项目）"
        raise ApiError(
            "E_PROJECT_MISMATCH",
            f"界面当前项目 {current_text} 与目标项目 {target_project} 不一致",
            hint=f"请先在 GUI 中打开项目 {target_project} 后重试；ui open / ui close 不会自动切换项目",
        )


def _ui_validate_close_payload(payload: dict) -> dict:
    """校验 POST /api/ui/open-tab（action=close-tab）请求体。"""
    if not isinstance(payload, dict):
        raise ApiError("E_SCHEMA_INVALID", "请求体必须是 JSON 对象")
    mode = payload.get("mode")
    if not isinstance(mode, str) or not mode.strip():
        raise ApiError("E_SCHEMA_INVALID", "mode 必填且必须是字符串")
    mode = mode.strip()
    if mode not in _UI_CLOSE_MODES:
        raise ApiError(
            "E_USAGE",
            f"未知关闭模式：{mode!r}",
            hint="可用模式：" + " / ".join(_UI_CLOSE_MODES),
        )
    force = payload.get("force", False)
    if not isinstance(force, bool):
        raise ApiError("E_SCHEMA_INVALID", "force 必须是布尔值")
    tab_id = _ui_command_str(payload, "tabId")
    view = _ui_command_str(payload, "view")
    key = _ui_command_str(payload, "key")
    if mode == "tab":
        if not tab_id:
            raise ApiError("E_USAGE", "mode=tab 需要 tabId")
        if view or key:
            raise ApiError("E_USAGE", "mode=tab 不接受 view / key")
    elif mode == "view":
        if not view:
            raise ApiError("E_USAGE", "mode=view 需要 view")
        if not _UI_OPEN_VIEW_RE.match(view) or not workbench_views.is_openable_view(view):
            raise ApiError(
                "E_VIEW_UNKNOWN",
                f"未知视图：{view!r}",
                hint="可用视图：" + "、".join(workbench_views.OPENABLE_VIEW_LIST),
            )
        if tab_id:
            raise ApiError("E_USAGE", "mode=view 不接受 tabId")
    else:
        if tab_id or view or key:
            raise ApiError("E_USAGE", f"mode={mode} 不接受 tabId / view / key")
    return {
        "action": "close-tab",
        "mode": mode,
        "tabId": tab_id,
        "view": view,
        "key": key if mode == "view" else None,
        "force": force,
        "project": _ui_command_str(payload, "project", 1024),
        "window": _ui_command_str(payload, "window", 128),
        "waitMs": _ui_command_wait_ms(payload),
    }


def _ui_validate_reopen_payload(payload: dict) -> dict:
    """校验 POST /api/ui/open-tab（action=reopen-tab）请求体。"""
    if not isinstance(payload, dict):
        raise ApiError("E_SCHEMA_INVALID", "请求体必须是 JSON 对象")
    return {
        "action": "reopen-tab",
        "project": _ui_command_str(payload, "project", 1024),
        "window": _ui_command_str(payload, "window", 128),
        "waitMs": _ui_command_wait_ms(payload),
    }


def _ui_shape_close_result(dispatched: dict) -> dict:
    """把前端 ack 的关闭 / 重开结果从共享 hub 的 result.tab 载体提升到 ack 顶层。

    ``UiCommandHub.dispatch`` 只保留 ack.result 的 ``action / tab / switched_project /
    project``；close/reopen 的 ``closed / reopened`` 因此由前端放进 ``result.tab`` 透传。
    """
    ack = dispatched.get("ack") if isinstance(dispatched.get("ack"), dict) else {}
    carrier = ack.get("tab") if isinstance(ack.get("tab"), dict) else {}
    closed = carrier.get("closed") if isinstance(carrier.get("closed"), list) else []
    reopened = carrier.get("reopened") if isinstance(carrier.get("reopened"), dict) else None
    has_active = carrier.get("id") not in (None, "")
    active_tab = (
        {
            "id": carrier.get("id"),
            "view": carrier.get("view"),
            "key": carrier.get("key"),
            "title": carrier.get("title"),
        }
        if has_active
        else None
    )
    return {
        "command_id": dispatched.get("command_id"),
        "delivered": dispatched.get("delivered"),
        "window_id": dispatched.get("window_id"),
        "elapsed_ms": dispatched.get("elapsed_ms"),
        "ack": {
            "status": "ok",
            "action": ack.get("action"),
            "tab": active_tab,
            "closed": closed,
            "reopened": reopened,
            "switched_project": False,
            "project": ack.get("project"),
        },
    }


def _ui_dispatch_command(
    hub: ui_events.UiCommandHub, event_payload: dict, req: dict
) -> dict:
    _ui_require_same_project(req["project"])
    try:
        dispatched = hub.dispatch(
            event_payload,
            window=req["window"],
            wait_ms=req["waitMs"],
            front_window=ui_events.front_window_id(),
        )
    except ui_events.UiCommandError as exc:
        raise ApiError(
            exc.code,
            exc.message,
            hint=exc.hint,
            action=ERROR_ACTIONS.get(exc.code, ""),
            details=exc.details,
        ) from None
    return _ui_shape_close_result(dispatched)


def _ui_close_tab(payload: dict, hub: ui_events.UiCommandHub) -> tuple[Any, list]:
    req = _ui_validate_close_payload(payload)
    event_payload: dict[str, Any] = {
        "command_id": uuid.uuid4().hex,
        "action": "close-tab",
        "mode": req["mode"],
        "force": req["force"],
        "project": req["project"],
        "switchProject": False,
        "ts": ui_events.now_iso(),
    }
    if req["mode"] == "tab":
        event_payload["tabId"] = req["tabId"]
    elif req["mode"] == "view":
        event_payload["view"] = req["view"]
        event_payload["key"] = req["key"]
    return _ui_dispatch_command(hub, event_payload, req), []


def _ui_reopen_tab(payload: dict, hub: ui_events.UiCommandHub) -> tuple[Any, list]:
    req = _ui_validate_reopen_payload(payload)
    event_payload = {
        "command_id": uuid.uuid4().hex,
        "action": "reopen-tab",
        "project": req["project"],
        "switchProject": False,
        "ts": ui_events.now_iso(),
    }
    return _ui_dispatch_command(hub, event_payload, req), []


def ui_open_tab_ack(payload: dict, hub: Optional[ui_events.UiCommandHub] = None) -> tuple[Any, list]:
    """POST /api/ui/open-tab/ack：前端回传打开结果（终态幂等）。"""
    hub = hub if hub is not None else _active_ui_hub()
    try:
        accepted = hub.ack(payload)
    except ui_events.UiCommandError as exc:
        raise ApiError(exc.code, exc.message, details=exc.details) from None
    return {"accepted": bool(accepted)}, []


def ui_state_snapshot(server: Any) -> dict:
    """GET /api/ui/state 的返回体：实例身份 + 当前项目 + 已连接窗口。"""
    hub = getattr(server, "ui_hub", None)
    project = current_project()
    host, port = server.server_address[:2]
    conns = hub.list_connections() if hub is not None else []
    return {
        "schema": ui_events.UI_EVENT_SCHEMA,
        "pid": os.getpid(),
        "instance_id": getattr(server, "instance_id", "") or "",
        "host": str(host),
        "port": int(port),
        "started_at": getattr(server, "started_at", "") or "",
        "tool_version": TOOL_VERSION,
        "project": str(project) if project is not None else None,
        "connections": [
            {"window_id": item.get("window_id"), "connected_at": item.get("connected_at")}
            for item in conns
        ],
    }


_POST_ROUTES = {
    "/api/project/init": project_init,
    "/api/project/open": project_open,
    "/api/project/close": lambda payload: project_close(),
    # b-976：项目注册表（只增删注册项，不碰磁盘上的项目目录）。
    "/api/projects/add": projects_add,
    "/api/projects/remove": projects_remove,
    "/api/projects/reset-sample": lambda payload: reset_sample_project(),
    # b-759：项目信息页保存（白名单字段 + 备份 + 校验 + 锁）。
    "/api/project/update": project_update,
    "/api/ui-state": ui_state_write,
    "/api/dialog/folder": dialog_folder,
    "/api/dialog/files": dialog_files,
    "/api/dialog/save": dialog_save,
    "/api/experiment/create": experiment_create,
    # b-978：整条实验复制（实验 + 板 + 记录 + 分析，ID 重映射）。
    "/api/experiment/copy": experiment_copy,
    # b-981：项目包导出 / 导入（zip；导入的 scan 走原始字节通路，见 do_POST）。
    "/api/project/export/preview": project_export_preview,
    "/api/project/export-save": project_export_save,
    "/api/project/import/scan-library": project_import_scan_library,
    "/api/project/import/commit": project_import_commit,
    "/api/experiment/rename": experiment_rename,
    # b-799：删除实验 → 项目回收站（文件先进 trash、索引后改）。
    "/api/experiment/trash": experiment_trash,
    "/api/trash/restore": trash_restore,
    "/api/trash/purge": trash_purge,
    "/api/experiment/design": design_write,
    "/api/experiment/design/undo": design_undo,
    # b-902：板级撤销 / 重做（粘贴前 record，Ctrl+Z / Ctrl+Shift+Z 回退）。
    "/api/plate/undo": plate_undo,
    "/api/acute/check": acute_check,
    "/api/records/add": experiment_record_add,
    # b-836：公式当场校验 + 派生预览（只读、不落盘）。
    "/api/records/preprocess": experiment_record_preprocess,
    # b-736：酶标仪读数导入（Feyond-A300 xlsx / 原生 JSON）。parse 不写盘；
    # commit 落 assets/raw/<exp>/ 并写一条实验记录。
    "/api/records/import-instrument/parse": instrument_import_parse,
    "/api/records/import-instrument/commit": instrument_import_commit,
    # b-1550：抗氧化酶活性计算预览（解析 + join + 计算，不写盘）。
    "/api/records/import-instrument/compute": instrument_import_compute,
    # b-1554：抗氧化酶活性结果板（第二张板：每孔酶活性数值 + 状态底色）。
    "/api/records/import-instrument/board": instrument_import_board,
    "/api/records/revise": experiment_record_revise,
    "/api/records/photo": experiment_record_photo,
    # b-1535：实验记录归类文件夹写操作（create / rename / delete / assign）。
    "/api/record-groups": record_groups_post,
    "/api/qpcr/parse": qpcr_parse,
    "/api/qpcr/compute": qpcr_compute,
    "/api/qpcr/project": qpcr_project,
    "/api/qpcr/board": qpcr_board_post,
    "/api/qpcr/rna": qpcr_rna_add,
    "/api/qpcr/prep": qpcr_prep,
    "/api/qpcr/photo": qpcr_photo,
    "/api/plate/create": plate_create,
    "/api/plate/attach": plate_attach,
    "/api/plate/detach": plate_detach,
    "/api/plate/rename": plate_rename,
    "/api/plate/assign": plate_assign,
    "/api/plate/generate-group": plate_generate_group,
    "/api/plate/batch-alias": plate_batch_alias,
    "/api/plate/sync-design": plate_sync_design,
    "/api/plate/segment-notes": plate_segment_notes,
    "/api/plate/unassign": plate_unassign,
    "/api/reagent/plan": reagent_plan,
    "/api/reagent/export": reagent_export,
    "/api/solution/prepare": solution_prepare,
    "/api/solution/convert": solution_convert,
    "/api/solution/dilute": solution_dilute,
    # b-867：溶液配制产物（项目级 baselines/<record_id>/，不写试剂库）。
    "/api/solution/publish": solution_publish,
    "/api/exposure/convert": exposure_convert,
    "/api/exposure/baseline": exposure_baseline_add,
    "/api/exposure/baseline-ref": exposure_baseline_ref,
    "/api/run/record": run_record,
    "/api/entity/import": entity_import,
    "/api/entity/archive": entity_archive,
    # b-794：用系统默认程序打开实体留档的源文件（路径只从库内 provenance 取）。
    "/api/entity/open": entity_open,
    "/api/reagent/add": reagent_add,
    # b-693：编辑历史试剂（覆盖写 + revisions[] 修订记录）。
    "/api/reagent/update": reagent_update,
    "/api/reveal": reveal,
    # b-647：使用体验反馈（本机态，不属于任何项目）。
    "/api/feedback/submit": feedback_submit,
    "/api/feedback/reveal": feedback_reveal,
    # b-712：历史列表里标为已解决 / 取消已解决（按 id）。
    "/api/feedback/resolve": feedback_resolve,
    # b-691：zip 另存为（路径只来自宿主「另存为」对话框）。
    "/api/feedback/export-save": feedback_export_save,
    "/api/settings": settings_save,
    "/api/settings/dependencies/scan": settings_scan_dependencies,
    "/api/settings/reset-ui-state": lambda payload: settings_reset_ui_state(),
    "/api/settings/open-state": lambda payload: settings_open_state(),
    "/api/plugins/restart": lambda payload: _post_restart(),
    # b-1493：主题切换 / 卸载（安装 zip 走 do_POST 的 application/zip 原始通路）。
    "/api/themes/use": themes_use,
    "/api/themes/uninstall": themes_uninstall,
    "/api/plugin-action": _post_plugin_action,
    "/api/registrations/choice": _post_registration_choice,
    "/api/external/run": external_run,
    "/api/external/cancel": external_cancel,
    "/api/analysis/table": analysis_table,
    "/api/analysis/run": analysis_run,
    # b-1149：受控重绘（不重算统计、不覆写旧目录、写新 analysis_id）。
    "/api/analysis/rerender": analysis_rerender,
    # b-735：原始仪器文件落盘底座（保留原文件名 + sha256 + AssetRef）。
    "/api/assets/raw": assets_raw_file,
    # b-1543：项目级素材库上传 / 归类 / 别名 / 移出。
    "/api/assets/library": assets_library_upload,
    "/api/assets/folders": assets_folders_post,
    # b-663：执行更新（GUI「立即更新」）。
    "/api/update/run": update_run,
    # b-1023 P3：关于页外链在默认浏览器打开（前缀白名单）。
    "/api/open-url": open_url,
    # b-694：重建 ~/Applications/Toxlib.app（图标 / plist 变更需要重编薄壳）。
    "/api/app/rebuild": app_rebuild,
    # b-1033：上传裁剪后的应用图标 / 恢复默认；显式创建桌面快捷方式。
    "/api/app/icon": app_icon_update,
    "/api/app/icon/shortcut": app_icon_shortcut,
    # b-1611：工作台打开指令（仅本机、需 X-Tox-Token；见 do_POST 的令牌门）。
    "/api/ui/open-tab": ui_open_tab,
    "/api/ui/open-tab/ack": ui_open_tab_ack,
}


def _param(query: dict[str, list[str]], key: str, default: Optional[str] = None) -> Optional[str]:
    values = query.get(key)
    return values[0] if values else default


def _flag(query: dict[str, list[str]], key: str) -> bool:
    value = (_param(query, key) or "").strip().lower()
    return value not in ("", "0", "false", "no", "off")


class _Handler(BaseHTTPRequestHandler):
    server_version = "toxlib-ui/0.1"
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args: object) -> None:  # 本地工具，不刷访问日志
        return

    # -- 请求入口 ------------------------------------------------------ #
    def do_GET(self) -> None:  # noqa: N802（http.server 约定）
        parsed = urlparse(self.path)
        if parsed.path.startswith("/api/"):
            query = parse_qs(parsed.query)
            # b-1611：工作台事件流 / 实例状态（需本地令牌；在全部插件路由之前校验）。
            if parsed.path in ("/api/ui/events", "/api/ui/state"):
                token = _param(query, "token") or (self.headers.get("X-Tox-Token") or "")
                if not self._ui_token_ok(token):
                    self._send_json(
                        _failure(
                            ApiError(
                                "E_UI_AUTH",
                                "本地令牌缺失或不匹配",
                                hint=ERROR_ACTIONS["E_UI_AUTH"],
                                action=ERROR_ACTIONS["E_UI_AUTH"],
                            )
                        ),
                        status=403,
                    )
                    return
                if parsed.path == "/api/ui/state":
                    self._send_json(_success(ui_state_snapshot(self.server), []))
                    return
                self._serve_ui_events(query)
                return
            # b-1346：宿主托管的插件视图状态（插件前端 createPluginViewState 句柄）。
            if parsed.path.startswith("/api/plugin-view-state/"):
                self._serve_plugin_view_state_get(parsed.path)
                return
            # b-1187：插件自有 GET 路由（含 SSE 流式路由 /api/plugins/<id>/...）。
            plugin_route = plugin_http.find_plugin_route("GET", parsed.path)
            if plugin_route is not None:
                self._serve_plugin_route(plugin_route, query)
                return
            if parsed.path in _EXPORT_ROUTES:
                self._handle_export(query, _EXPORT_ROUTES[parsed.path])
                return
            if parsed.path in _RAW_GET_ROUTES:
                self._handle_raw(query, _RAW_GET_ROUTES[parsed.path])
                return
            route = _GET_ROUTES.get(parsed.path)
            if route is None:
                self._send_json(_failure(ApiError("E_USAGE", f"未知接口：{parsed.path}")))
                return
            self._run(route, query)
            return
        self._serve_static(parsed.path)

    def _ui_token_ok(self, token: Optional[str]) -> bool:
        expected = getattr(self.server, "ui_token", "") or ""
        if not expected or not token:
            return False
        return hmac.compare_digest(str(token), str(expected))

    def _serve_ui_events(self, query: dict[str, list[str]]) -> None:
        """b-1611：宿主 SSE ``GET /api/ui/events``（hello / open-tab / 心跳）。

        不占插件流槽：独立连接上限由 ``UiCommandHub`` 管；shutdown 经 hub.close() 唤醒。
        """
        hub = getattr(self.server, "ui_hub", None)
        if hub is None:
            self._send_json(_failure(ApiError("E_USAGE", "界面事件中心未初始化")))
            return
        window_id = (_param(query, "window_id") or "").strip() or None
        if window_id is not None and (
            len(window_id) > 128 or not re.match(r"^[A-Za-z0-9._:-]+$", window_id)
        ):
            self._send_json(
                _failure(ApiError("E_USAGE", "window_id 非法（1–128 位字母/数字/._:-）"))
            )
            return
        project = current_project()
        try:
            conn = hub.register(window_id, project=str(project) if project is not None else None)
        except event_stream.StreamLimitError as exc:
            self._send_json(_failure(ApiError("E_USAGE", str(exc))))
            return
        except ui_events.UiCommandError as exc:
            self._send_json(
                _failure(ApiError(exc.code, exc.message, hint=exc.hint, details=exc.details))
            )
            return
        try:
            self.close_connection = True
            self.send_response(200)
            for key, value in event_stream.SSE_HEADERS:
                self.send_header(key, value)
            self.end_headers()
            last_write = time.monotonic()
            while not hub.closed and not conn.closed:
                state, item = conn.get(timeout=0.2)
                if state == "closed":
                    break
                if state == "item" and item is not None:
                    self.wfile.write(item.encode("utf-8"))
                    self.wfile.flush()
                    last_write = time.monotonic()
                    continue
                if event_stream.client_gone(self.connection):
                    break
                if time.monotonic() - last_write >= hub.heartbeat:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    last_write = time.monotonic()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError, ValueError):
            pass
        finally:
            hub.unregister(conn)

    def _serve_plugin_view_state_get(self, path: str) -> None:
        """b-1346：GET /api/plugin-view-state/<plugin_id>（缺失 / 损坏回落 null）。"""
        try:
            plugin_id = _resolve_view_state_plugin_id(path)
        except ApiError as exc:
            self._send_json(_failure(exc))
            return
        self._execute(lambda: (plugin_view_state.get_view_state(plugin_id), []))

    def _serve_plugin_view_state_post(self, path: str) -> None:
        """b-1346：POST /api/plugin-view-state/<plugin_id>（校验后原子写入）。"""
        try:
            plugin_id = _resolve_view_state_plugin_id(path)
        except ApiError as exc:
            self._drain_request_body()
            self._send_json(_failure(exc))
            return
        try:
            payload = self._read_json(plugin_view_state.VIEW_STATE_MAX_REQUEST_BYTES)
        except ApiError as exc:
            self._send_json(_failure(exc))
            return
        self._execute(lambda: (plugin_view_state.save_view_state(plugin_id, payload), []))

    def _plugin_headers(self) -> dict[str, str]:
        try:
            return {str(key): str(value) for key, value in self.headers.items()}
        except Exception:  # noqa: BLE001
            return {}

    def _serve_plugin_route(
        self, route: plugin_http.PluginRoute, query: dict[str, list[str]]
    ) -> None:
        """b-1187：执行插件注册的 GET / SSE 路由；停用插件不注册路由自然 404 信封。"""
        if route.stream:
            self._serve_plugin_stream(route, query)
            return

        def call():
            ctx = plugin_http.PluginHttpContext(
                plugin_id=route.plugin_id,
                method=route.method,
                path=route.full_path,
                query=query,
                headers=self._plugin_headers(),
            )
            result = route.handler(ctx)
            return (result if result is not None else {}), []

        self._execute(call)

    def _serve_plugin_stream(
        self, route: plugin_http.PluginRoute, query: dict[str, list[str]]
    ) -> None:
        """b-1187：流式插件路由（SSE）：继承 no-store / 并发上限 / 断开清理 / shutdown 唤醒。"""
        conn = self.connection
        state = {"headers_sent": False}

        def start_headers() -> None:
            if state["headers_sent"]:
                return
            state["headers_sent"] = True
            self.close_connection = True
            self.send_response(200)
            for key, value in event_stream.SSE_HEADERS:
                self.send_header(key, value)
            self.end_headers()

        def write(chunk: bytes) -> None:
            start_headers()
            self.wfile.write(chunk)
            self.wfile.flush()

        try:
            with plugin_http.acquire_stream_slot() as cancel:
                ctx = plugin_http.PluginStreamContext(
                    write=write,
                    is_closed=lambda: cancel.is_set() or event_stream.client_gone(conn),
                    plugin_id=route.plugin_id,
                    method=route.method,
                    path=route.full_path,
                    query=query,
                    headers=self._plugin_headers(),
                )
                try:
                    route.handler(ctx)
                except plugin_http.PluginRouteError as exc:
                    if not state["headers_sent"]:
                        self._send_json(
                            _failure(
                                ApiError(
                                    exc.code,
                                    exc.message,
                                    hint=exc.hint,
                                    action=exc.action,
                                    details=exc.details,
                                )
                            )
                        )
                    return
                except ApiError as exc:
                    if not state["headers_sent"]:
                        self._send_json(_failure(exc))
                    return
                except (
                    BrokenPipeError,
                    ConnectionResetError,
                    ConnectionAbortedError,
                    OSError,
                    ValueError,
                ):
                    return
                except Exception as exc:  # noqa: BLE001
                    if not state["headers_sent"]:
                        self._send_json(_failure(_translate(exc)))
                    return
                if not state["headers_sent"]:
                    self._send_json(_success({}, []))
        except plugin_http.StreamSlotError as exc:
            self._send_json(_failure(ApiError("E_USAGE", str(exc))))

    def do_POST(self) -> None:  # noqa: N802
        # b-655：来源校验从「插件 / 外部调用 / 分析 / 通用插件操作 5 类端点」扩到
        # **所有 POST**。POST 一律是写操作，跨站页面用「简单请求」就能打到回环端口；
        # 没有 Origin / Referer 的 curl / CLI / 测试客户端照旧放行（no-browser-origin）。
        allowed, _reason, message, action = self._plugin_origin_verdict()
        if not allowed:
            # **副作用之前**拒绝；关连接，避免未读的请求体被当成下一个请求。
            # b-1328：关闭前先安全排空小请求体——Windows 带未读数据关 socket 会发
            # RST，客户端可能在读 403 响应时收到 ConnectionAbortedError(10053)。
            self._drain_request_body()
            self.close_connection = True
            self._send_json(
                _failure(ApiError("E_FORBIDDEN", message, action=action)),
                status=403,
            )
            return
        parsed = urlparse(self.path)
        if not parsed.path.startswith("/api/"):
            self._send_json(_failure(ApiError("E_USAGE", "只有 /api/ 接受 POST")))
            return
        # b-1611：/api/ui/* 在 Origin 来源门之后追加本地令牌校验（X-Tox-Token）。
        if parsed.path in ("/api/ui/open-tab", "/api/ui/open-tab/ack"):
            if not self._ui_token_ok(self.headers.get("X-Tox-Token")):
                self._drain_request_body()
                self.close_connection = True
                self._send_json(
                    _failure(
                        ApiError(
                            "E_UI_AUTH",
                            "本地令牌缺失或不匹配",
                            hint=ERROR_ACTIONS["E_UI_AUTH"],
                            action=ERROR_ACTIONS["E_UI_AUTH"],
                        )
                    ),
                    status=403,
                )
                return
        if parsed.path.startswith("/api/plugin-view-state/"):
            self._serve_plugin_view_state_post(parsed.path)
            return
        if parsed.path == _PLUGIN_INSTALL_PATH:
            ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if ctype != "application/zip":
                # 只收 application/zip：text/plain 等「简单请求」类型是浏览器跨站
                # 不用预检就能发出的，必须挡在和解包之前。
                self._drain_request_body()
                self.close_connection = True
                self._send_json(
                    _failure(ApiError("E_USAGE", "安装包必须是 application/zip")),
                    status=415,
                )
                return
            try:
                raw = self._read_raw_body(MAX_UPLOAD_BYTES)
            except ApiError as err:
                # 畸形 / 超限的 Content-Length 走 4xx：不能让客户端收到 500 或断连。
                self.close_connection = True
                self._send_json(_failure(err), status=400)
                return
            self._execute(lambda: _post_plugin_install(raw))
            return
        if parsed.path == _THEME_INSTALL_PATH:
            ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if ctype != "application/zip":
                self._drain_request_body()
                self.close_connection = True
                self._send_json(
                    _failure(ApiError("E_USAGE", "主题包必须是 application/zip")),
                    status=415,
                )
                return
            try:
                raw = self._read_raw_body(MAX_UPLOAD_BYTES)
            except ApiError as err:
                self.close_connection = True
                self._send_json(_failure(err), status=400)
                return
            self._execute(lambda: _post_theme_install(raw))
            return
        if parsed.path == _IMPORT_SCAN_PATH:
            # b-981：导入包上传与插件安装同一套 raw 通路（只收 application/zip）。
            ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if ctype != "application/zip":
                self._drain_request_body()
                self.close_connection = True
                self._send_json(
                    _failure(ApiError("E_USAGE", "导入包必须是 application/zip")),
                    status=415,
                )
                return
            try:
                raw = self._read_raw_body(MAX_UPLOAD_BYTES)
            except ApiError as err:
                self.close_connection = True
                self._send_json(_failure(err), status=400)
                return
            query = parse_qs(parsed.query)
            self._execute(lambda: _project_import_scan(raw, query))
            return
        route = _POST_ROUTES.get(parsed.path)
        if route is None and parsed.path.startswith("/api/plugins/"):
            plugin_route = plugin_http.find_plugin_route("POST", parsed.path)
            if plugin_route is not None:
                try:
                    payload = self._read_json(_POST_BODY_LIMITS.get(parsed.path))
                except ApiError as err:
                    self._send_json(_failure(err))
                    return
                query = parse_qs(parsed.query)
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")

                def plugin_call():
                    ctx = plugin_http.PluginHttpContext(
                        plugin_id=plugin_route.plugin_id,
                        method=plugin_route.method,
                        path=plugin_route.full_path,
                        query=query,
                        headers=self._plugin_headers(),
                        body=body,
                    )
                    result = plugin_route.handler(ctx)
                    return (result if result is not None else {}), []

                self._execute(plugin_call)
                return
        if route is None:
            plugin_route = _PLUGIN_POST_RE.match(parsed.path)
            if plugin_route is not None:
                plugin_id = unquote(plugin_route.group(1))
                if len(plugin_id) > 64:
                    self._send_json(
                        _failure(ApiError("E_USAGE", "插件 id 超过 64 字符"))
                    )
                    return
                action = plugin_route.group(2)

                def route(_payload, _id=plugin_id, _action=action):
                    if _action == "uninstall":
                        return _post_plugin_uninstall(_id)
                    return _post_plugin_enabled(_id, _action == "enable")

            else:
                self._send_json(_failure(ApiError("E_USAGE", f"未知接口：{parsed.path}")))
                return
        try:
            # b-752：``/api/assets/raw`` 收 base64 原始文件，复用既有的上传体上限
            # （``MAX_UPLOAD_BYTES`` / ``_read_raw_body``，插件安装同一套）。
            # b-830：``/api/records/photo`` 的字节通路同口径限体（20MB 原图）。
            payload = self._read_json(_POST_BODY_LIMITS.get(parsed.path))
        except ApiError as err:
            self._send_json(_failure(err))
            return
        if route in (ui_open_tab, ui_open_tab_ack):
            # b-1611：每台 server 自己的指令中心（不用进程级 _ACTIVE_SERVER）。
            hub = getattr(self.server, "ui_hub", None)
            self._execute(lambda: route(payload, hub=hub))
            return
        self._execute(lambda: route(payload))

    # -- 运行 ---------------------------------------------------------- #
    def _run(self, route, query: dict[str, list[str]]) -> None:
        self._execute(lambda: route(query))

    def _execute(self, call) -> None:
        try:
            data, warnings = call()
        except Exception as exc:  # 统一翻错误码；不把 traceback 漏给前端
            self._send_json(_failure(_translate(exc)))
            return
        self._send_json(_success(data, warnings))

    def _handle_export(self, query: dict[str, list[str]], fmt: str) -> None:
        """按注册表格式名导出；格式 → subject 与渲染都查表（b-397 / b-501）。"""
        try:
            subject = _EXPORT_SUBJECTS[fmt](query)
            body = export_plate(fmt, subject)
            media = get_exporter(fmt).format.media_type
        except Exception as exc:
            self._send_json(_failure(_translate(exc)))
            return
        self._send_bytes(body, media)

    def _handle_raw(self, query: dict[str, list[str]], call) -> None:
        """返回原始字节的 GET（产物下载）：``call(query) -> (bytes, media_type)``。

        第三个元素可选，是可选的 ``Content-Disposition`` 响应头（附件下载用）。
        """
        try:
            result = call(query)
            body, media = result[0], result[1]
            disposition = result[2] if len(result) > 2 else None
        except Exception as exc:
            self._send_json(_failure(_translate(exc)))
            return
        headers = {"Content-Disposition": disposition} if disposition else None
        self._send_bytes(body, media, headers=headers)

    # -- 静态页 -------------------------------------------------------- #
    def _serve_static(self, path: str) -> None:
        if path in ("", "/"):
            name = "index.html"
        else:
            name = unquote(path.lstrip("/"))
        if name.startswith(PLUGIN_URL_PREFIX.lstrip("/")):
            target = _resolve_plugin_static(name[len(PLUGIN_URL_PREFIX.lstrip("/")) :])
        elif name.startswith(THEME_URL_PREFIX.lstrip("/")):
            target = theme_store.resolve_theme_static(
                name[len(THEME_URL_PREFIX.lstrip("/")) :]
            )
        else:
            target = _resolve_static(name)
        if target is None:
            self._send_bytes(b"not found", "text/plain; charset=utf-8", status=404)
            return
        # b-1033：自定义应用图标（<state_home>/app-icon.png）存在时覆盖默认静态图。
        if name == "app-icon.png":
            try:
                custom = app_icon_store.png_path(settings_store.state_home())
                if custom.is_file():
                    self._send_bytes(custom.read_bytes(), "image/png")
                    return
            except Exception:  # noqa: BLE001 - 读自定义图标失败回落默认静态图
                pass
        body = target.read_bytes()
        if target.name == "index.html":
            # 服务端注入构建戳：脚本即使没跑，静态页也能显示服务端版本。
            # 插件目录的白名单不含 .html，所以这条分支只作用于 WEB_DIR 的 index.html。
            body = body.replace(
                BUILD_TOKEN.encode("utf-8"), _build_stamp()["display"].encode("utf-8")
            )
            # b-1493：首屏无闪注入——在 <html> 上写 data-theme / data-appearance，
            # 并在 /style.css 之后紧跟当前主题的 <link data-theme-link>；缺包 / 无效包
            # 由 theme_store 回退内置 classic。只注入属性，不新增静态 DOM id。
            body = _inject_theme_into_index(body)
            # b-1611：把本次实例的本地令牌注入 meta 供前端 workbench_open 读（不写文件、
            # 不新增静态 DOM id；仅 /api/ui/* 请求需要它）。
            token = getattr(self.server, "ui_token", "") or ""
            if token and b"</head>" in body:
                meta = (
                    f'<meta name="toxlib-ui-token" content="{html_escape(token, quote=True)}" />'
                ).encode("utf-8")
                body = body.replace(b"</head>", meta + b"\n</head>", 1)
        content_type = (
            _STATIC_TYPES.get(target.suffix)
            or _PLUGIN_STATIC_TYPES.get(target.suffix.lower())
            or theme_store.THEME_STATIC_TYPES.get(target.suffix.lower())
            or "application/octet-stream"
        )
        self._send_bytes(body, content_type)

    # -- 底层 ---------------------------------------------------------- #
    #: 拒绝响应关闭连接前最多排空的请求体字节数：覆盖正常小请求，不被大包拖住。
    _DRAIN_BODY_MAX = 64 * 1024

    def _drain_request_body(self) -> None:
        """关闭连接前排空未读请求体（b-1328）。

        Windows 上带未读接收数据关 socket 会发 RST，客户端可能读不到刚发出的
        403 / 415 响应（``ConnectionAbortedError [WinError 10053]``）。只按
        ``Content-Length`` 排空不超过 ``_DRAIN_BODY_MAX`` 的请求体，且给读取加
        短超时；畸形头、超大包或慢客户端直接放弃，仍走原来的直接关闭，拒绝
        语义与安全性不变。
        """
        raw_length = (self.headers.get("Content-Length") or "").strip()
        try:
            remaining = int(raw_length) if raw_length else 0
        except ValueError:
            return
        if remaining <= 0 or remaining > self._DRAIN_BODY_MAX:
            return
        old_timeout = self.connection.gettimeout()
        try:
            self.connection.settimeout(1.0)
            while remaining > 0:
                chunk = self.rfile.read(min(remaining, 8192))
                if not chunk:
                    break
                remaining -= len(chunk)
        except OSError:
            pass
        finally:
            try:
                self.connection.settimeout(old_timeout)
            except OSError:
                pass

    def _plugin_origin_verdict(self) -> tuple[bool, str, str, str]:
        """来源校验的完整结论：``(放行, 原因码, 拒绝文案, 建议)``（P6d / b-622、b-625）。

        判定见模块级 ``plugin_origin_allowed``：``Host`` 是回环字面量 +
        ``Origin``/``Referer`` 与 ``Host`` 同源 + ``Sec-Fetch-Site`` 规则。
        拒绝文案把**实际收到的头**回显出来，用户不必再来回问。
        """
        return plugin_origin_verdict(self.headers)

    def _plugin_origin_allowed(self) -> bool:
        """插件写端点的来源校验（P6d / b-622）：见模块级 ``plugin_origin_allowed``。

        判定改成「``Host`` 是回环字面量 + ``Origin``/``Referer`` 与 ``Host`` 同源」，
        不再拿 socket 绑定端口当身份：跨站 Origin 仍被拒，本机端口转发 / 反代 / 旧实例
        端口等「浏览器眼里同源」的访问不再误伤。
        """
        return plugin_origin_verdict(self.headers)[0]

    def _read_json(self, limit: Optional[int] = None) -> dict:
        """读 JSON 请求体；给了 ``limit`` 时复用 ``_read_raw_body`` 的在读前拒绝。"""
        if limit is not None:
            raw = self._read_raw_body(limit)
        else:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8") or "{}")
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ApiError("E_SCHEMA_INVALID", f"请求体不是合法 JSON：{exc}") from None
        if not isinstance(payload, dict):
            raise ApiError("E_SCHEMA_INVALID", "请求体必须是 JSON 对象")
        return payload

    def _read_raw_body(self, limit: int) -> bytes:
        """按 ``Content-Length`` 读原始字节；过大的请求**在读之前**拒绝。"""
        raw_length = (self.headers.get("Content-Length") or "").strip()
        try:
            length = int(raw_length) if raw_length else 0
        except ValueError:
            # 畸形头（``abc`` / ``1.5`` 等）以前会抛 ValueError → 500 / 断连。
            raise ApiError("E_SCHEMA_INVALID", "Content-Length 不是合法整数") from None
        if length <= 0:
            raise ApiError("E_SCHEMA_INVALID", "请求体为空")
        if length > limit:
            raise ApiError("E_USAGE", f"上传包超过上限（{length} > {limit} 字节）")
        data = self.rfile.read(length)
        if len(data) != length:
            raise ApiError("E_SCHEMA_INVALID", "请求体不完整")
        return data

    def _send_json(self, body: dict, status: int = 200) -> None:
        # 08 §1.2：JSON 不写 NaN/Infinity。先递归清洗再 dumps——不靠
        # allow_nan=False 兜底：这里的 dumps 在 _execute 的 try 之外，抛异常
        # 只会让客户端断连（b-630）。
        self._send_bytes(
            json.dumps(json_safe(body), ensure_ascii=False).encode("utf-8"),
            "application/json; charset=utf-8",
            status=status,
        )

    def _send_bytes(
        self,
        body: bytes,
        content_type: str,
        status: int = 200,
        headers: Optional[dict[str, str]] = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)


class _UIHTTPServer(ThreadingHTTPServer):
    #: Windows 上默认 ``allow_reuse_address=1`` 会让两个实例同时绑同一端口，
    #: 旧进程继续应答、新代码不生效。改成独占绑定：第二个实例直接报错，由启动器接管。
    allow_reuse_address = False
    daemon_threads = True

    def shutdown(self) -> None:
        plugin_http.close_active_streams()
        plugin_http.close_event_hub()
        hub = getattr(self, "ui_hub", None)
        if hub is not None:
            try:
                hub.close()
            except Exception:  # noqa: BLE001 - 关闭事件中心失败不阻断停服
                pass
        super().shutdown()

    def server_close(self) -> None:
        plugin_http.close_active_streams()
        plugin_http.close_event_hub()
        hub = getattr(self, "ui_hub", None)
        if hub is not None:
            try:
                hub.close()
            except Exception:  # noqa: BLE001 - 关闭事件中心失败不阻断停服
                pass
        super().server_close()


def make_server(host: str = "127.0.0.1", port: int = 0) -> ThreadingHTTPServer:
    """起一个绑定 ``host`` 的服务；``port=0`` 由系统分配。只绑回环。

    插件加载插在这里（``__main__`` 也在更早处显式调一次，幂等）：进程启动时
    import 一次启用的插件；失败隔离在 ``adapters.plugins.load_plugins`` 里做，
    一个坏插件不会让服务起不来。
    """
    global _ACTIVE_SERVER
    try:
        load_plugins()
    except Exception:  # 加载器自身异常也不阻断起服务
        pass
    # b-976：首启把随包示例项目复制到可写目录并注册（失败不阻断起服务）。
    try:
        ensure_sample_project()
    except Exception:
        pass
    # b-1522：首启把随包预置主题 zip（themes/<id>.zip）seed 到用户主题目录（幂等、失败不阻断起服务）。
    try:
        theme_store.ensure_presets_seeded()
    except Exception:
        pass
    server = _UIHTTPServer((host, int(port)), _Handler)
    # b-1611：每实例本地令牌 + 工作台指令中心 + 实例身份（/api/ui/state、SSE 用）。
    server.ui_token = secrets.token_urlsafe(24)
    server.ui_hub = ui_events.UiCommandHub()
    server.started_at = ui_events.now_iso()
    server.instance_id = str(uuid.uuid4())
    # b-1187：插件路由 / SSE 由 live-follow 等插件在加载期注册；共享事件中心懒创建。
    plugin_http.reopen_streams()
    _ACTIVE_SERVER = server
    return server


__all__ = [
    "make_server",
    "ApiError",
    "ui_open_tab",
    "ui_open_tab_ack",
    "ui_state_snapshot",
    "TOOL_VERSION",
    "feedback_submit",
    "feedback_reveal",
    "feedback_list",
    "feedback_resolve",
    "feedback_export",
    "restart_requested",
    "consume_restart_request",
    "set_restart_window_closer",
    "set_app_icon_refresher",
]
