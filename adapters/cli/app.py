"""toxlib CLI 主体（11 §1–§8）。

22 组命令：``project / experiment / trash / compound / reagent / solution / plate /
run / rules / assay / plugin / settings / external / analysis / exposure / acute /
record / qpcr / update / feedback / ui / agent``；统一 ``{ok,data,error,warnings}`` 信封（``--json`` 时
stdout 只输出这一个 JSON），退出码 0/1/2/3。计算、板投影、序列化一律调用
``core/`` 与 ``adapters/storage/``。

本模块只做三件事：解析参数、把 core 的结果装进信封、把异常翻成错误码。
"""

from __future__ import annotations

import argparse
import base64
import copy
import json
import math
import os
import re
import sys
import uuid
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterator, Optional

from adapters import miniyaml
from adapters import reference as reference_docs
from adapters.json_safe import json_safe
import adapters.citation.doi  # noqa: F401  # 导入即注册默认 DoiChecker（b-503）
import adapters.services  # noqa: F401  # 导入即注册内置服务 provider（b-1092）
from adapters.exposure_view import (
    baseline_payload,
    conversion_payload,
    method_payload,
)
from adapters.importers import ImportParseError as ImporterParseError
from adapters.importers import PubChemImporterError
from adapters.importers import parse_pubchem_html
from adapters.plugins import (
    PluginError,
    install_zip,
    load_plugins,
    loaded_plugin_ids,
    plugin_records,
    set_enabled,
)
from adapters.run_publish import RunPublishError, publish_run
from adapters.resource_paths import resource_path
from adapters.external import cleanup_workspace, make_workspace, run_external
from adapters.plate_labels import labels_filename, write_label_map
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
from adapters.export.record_xlsx import write_record_xlsx
from adapters.storage.dir_manifest import (
    BoardIntegrityError,
    NotFound,
    PathEscape,
    ProjectLocked,
    RunImmutable,
    SchemaMajorMismatch,
    StorageError,
    experiment_attachments,
    list_entries as trash_list_entries,
    purge_entries,
    restore_entries,
    trash_experiment,
)
from adapters.storage.dir_manifest.trash import (  # b-802 提交点回滚
    finalize_restored,
    rollback_restore,
    rollback_trash,
)
from adapters.storage.dir_manifest.atomic import (
    backup_before_overwrite,
    sha256_bytes,
    write_atomic,
    write_json_atomic,
)
from adapters.storage.dir_manifest.experiment_records import (
    RECORD_CHANNEL_KEY_EXPERIMENTS,
)
from adapters.storage.dir_manifest.lock import ProjectLock
from adapters.storage.dir_manifest.paths import resolve_inside
from adapters.storage.dir_manifest.photos import (
    MAX_PHOTO_BYTES,
    PHOTO_SUFFIXES,
    copy_photo,
)
from adapters.storage.dir_manifest.raw_files import copy_raw_file
from adapters.storage.dir_manifest.schema import check_major
from adapters.storage.task_status import (
    TaskTracker,
    current_tracker,
    set_current_tracker,
    update_current_tracker,
)
from core.calculators import CountInput, compute_count
from core.calculators.plate.adapters import export_plate
from core.calculators.plate.labels import build_label_map
from core.calculators.plate.model import PlateBoard
from core.calculators.plate.place import assign_group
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
    build_acute_design,
    check_design,
    collect_overrides,
    summarize as summarize_acute,
)
from core.calculators.plate.adapters.quantstudio_xls import (
    parse as parse_quantstudio_xls,
    read_amplification,
)
from core.calculators.qpcr.aggregate import QpcrSpec, aggregate as aggregate_qpcr
from core.calculators.qpcr.join import (
    design_from_csv as qpcr_design_from_csv,
    design_from_plate as qpcr_design_from_plate,
    join_plate as join_qpcr_plate,
)
from core.calculators.qpcr.prep import (
    DEFAULT_MASTER_MIX_OVERAGE_WELLS,
    DEFAULT_PRIMER_STOCK_UM,
    DEFAULT_PRIMER_WORKING_UM,
    DEFAULT_PRIMER_WORKING_VOLUME_UL,
    DEFAULT_RNA_TARGET_AMOUNT_NG,
    DEFAULT_RNA_TARGET_CONC_NG_UL,
    RNA_SOURCES,
    RnaMeasurement,
    plan_master_mix,
    plan_primer_dilution,
    plan_rna_dilution,
    rna_qc_warnings,
)
from core.calculators.qpcr.projections import write_projections
from core.calculators.qpcr.record_rows import (
    result_summary_text as qpcr_result_summary_text,
    result_to_rows as qpcr_result_to_rows,
)
from core.calculators.qpcr.rna_rows import (
    measurement_group,
    rna_batch_to_rows,
    rna_measurement_to_rows,
    rows_to_rna_measurements,
)
from core.design.adapters.long_table import decode_long_table
from core.design.experiment_record import (
    RECORD_KINDS,
    normalize_antioxidant,
    normalize_lc50,
    normalize_meta,
)
from core.design.external_call import (
    STATUS_OK as EXTERNAL_OK,
    ExternalCallRequest,
    ExternalRequestInvalid,
    error_code_for_status,
    validate_request,
)
from core.design.run_outputs import get_run_artifact
from core.design.record_channels import get_record_channel
from core.design.environment import (
    BASES as ENVIRONMENT_BASES,
    MEDIA as ENVIRONMENT_MEDIA,
    BaselineRepository,
    Citation,
    EnvironmentalBaseline,
    get_baseline_repository,
    get_doi_checker,
    is_valid_doi,
    make_baseline_ref,
    normalize_doi,
)
from core.design.entity import (
    ReagentRepository,
    get_compound_repository,
    get_reagent_repository,
)
from core.design.ports import ProjectStore, get_project_initializer, get_project_store
from core.design.assay_registry import (
    assays_with,
    ensure_builtin_assays,
    get_assay,
    registered_assays,
)
from core.design.assays import is_legacy_type, purposes, resolve_input
from core.design.experiment_types import UnknownExperimentType
from core.version import TOOL_VERSION
from core.presentation.assay_types import purpose_assay_sets
from core.design.objects import (
    Compound,
    Design,
    DesignGroup,
    Experiment,
    ExperimentIndex,
    Plate,
    Replicates,
    Study,
    Reagent,
    apply_study_changes,
)
from core.design.validation import (
    duplicate_alias_blocker,
    duplicate_alias_regressions,
    validate_experiment,
    validate_plate,
    validate_study,
)

from .format_text import (
    render_compound,
    render_human,
    render_plan_html,
    render_plan_md,
    render_record_show,
    render_solution,
)

PROJECT_FILE = "study.toxproj"
REPO_ROOT = resource_path()
RULES_DIR = resource_path("core", "rules")
ROWS = "ABCDEFGH"
COLS = 12
RUN_STATUSES = ("running", "complete", "failed")

#: 错误码 → 退出码（11 §4 / §5；任务书口径：项目缺失归用户错误退 1，锁归环境错误退 2）
EXIT_FOR = {
    "E_PROJECT_LOCKED": 2,
    "E_IO": 2,
    "E_ASSET_MISSING": 3,
    # 外部进程失败是环境问题（工具没装好 / 跑挂了 / 产物没出），与 11 §4 的 E_IO 同档。
    "E_EXTERNAL_EXIT": 2,
    "E_EXTERNAL_TIMEOUT": 2,
    "E_EXTERNAL_ARTIFACT_MISSING": 2,
    "E_EXTERNAL_SPAWN": 2,
    # 更新（b-663）：网络 / 磁盘 / 依赖失败都是环境问题，退 2。
    "E_UPDATE_MANIFEST": 2,
    "E_UPDATE_ASSET": 2,
    "E_UPDATE_DOWNLOAD": 2,
    "E_UPDATE_CHECKSUM": 2,
    "E_UPDATE_ARCHIVE": 2,
    "E_UPDATE_INSTALL": 2,
    "E_UPDATE_ROLLBACK": 2,
    "E_UPDATE_NOT_INSTALLED": 2,
    # b-672：GUI 正在运行时不许就地替换运行目录（会新旧模块混装）。
    "E_UPDATE_APP_RUNNING": 2,
}


# --------------------------------------------------------------------------- #
# 错误与信封
# --------------------------------------------------------------------------- #
class CliError(Exception):
    """带稳定 ``code`` 与退出码的 CLI 错误。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        hint: str = "",
        details: Optional[dict[str, Any]] = None,
        exit_code: Optional[int] = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.details = details or {}
        self.exit_code = EXIT_FOR.get(code, 1) if exit_code is None else exit_code


def _warn(code: str, message: str, details: Optional[dict[str, Any]] = None) -> dict:
    return {"code": code, "message": message, "details": details or {}}


def _success(data: Any, warnings: Optional[list] = None) -> dict:
    return {"ok": True, "data": data, "error": None, "warnings": list(warnings or [])}


def _failure(err: CliError, warnings: Optional[list] = None) -> dict:
    return {
        "ok": False,
        "data": None,
        "error": {
            "code": err.code,
            "message": err.message,
            "hint": err.hint,
            "details": err.details,
        },
        "warnings": list(warnings or []),
    }


def _translate(exc: BaseException) -> CliError:
    """把 core / storage 的异常翻成 CLI 错误码（11 §5）。"""
    if isinstance(exc, CliError):
        return exc
    if isinstance(exc, RunPublishError):
        return CliError(
            exc.code,
            exc.message,
            hint=exc.hint,
            details=exc.details,
            exit_code=exc.exit_code,
        )
    if isinstance(exc, ProjectLocked):
        return CliError(
            "E_PROJECT_LOCKED",
            exc.message or "项目被另一实例锁定",
            hint="改为只读打开，或等持有者释放锁",
            details={"holder": exc.holder},
            exit_code=2,
        )
    if isinstance(exc, SchemaMajorMismatch):
        return CliError("E_SCHEMA_MAJOR", exc.message)
    if isinstance(exc, PathEscape):
        return CliError("E_SCHEMA_INVALID", exc.message)
    if isinstance(exc, RunImmutable):
        return CliError("E_RUN_IMMUTABLE", exc.message)
    if isinstance(exc, NotFound):
        return CliError("E_PROJECT_NOT_FOUND", exc.message)
    if isinstance(exc, UnknownExperimentType):
        return CliError(
            "E_TYPE_UNKNOWN", str(exc), details={"registered": exc.registered}
        )
    if isinstance(exc, json.JSONDecodeError):
        return CliError("E_SCHEMA_INVALID", f"JSON 不合法：{exc}")
    if isinstance(exc, ImporterParseError):
        return CliError("E_IMPORT_PARSE", str(exc))
    if isinstance(exc, PubChemImporterError):
        return CliError("E_IO", str(exc), exit_code=2)
    if isinstance(exc, FileNotFoundError):
        return CliError("E_IO", f"文件不存在：{exc.filename}", exit_code=2)
    if isinstance(exc, OSError):
        return CliError("E_IO", str(exc), exit_code=2)
    if isinstance(exc, StorageError):
        return CliError(exc.code, exc.message)
    if isinstance(exc, PluginError):
        return CliError("E_PLUGIN", str(exc))
    if isinstance(exc, ValueError):
        return CliError("E_CALC_INVALID", str(exc))
    return CliError("E_IO", f"未预期错误：{type(exc).__name__}: {exc}", exit_code=2)


def _json_mode(args: argparse.Namespace) -> bool:
    return getattr(args, "json", False) is True


def _emit_success(args: argparse.Namespace, data: Any, warnings: list) -> None:
    if getattr(args, "_printed", False):  # 命令已自行写出（如 CSV 到 stdout）
        return
    if _json_mode(args):
        print(json.dumps(json_safe(_success(data, warnings)), ensure_ascii=False))
        return
    if isinstance(data, dict) and data.get("kind") == "solution":
        print(render_solution(data))
        return
    if isinstance(data, dict) and data.get("kind") == "compound":
        print(render_compound(data))
        return
    # b-846：record show 按表分段（表名 / 指标名），不再只打印 <N 项>。
    if (
        isinstance(data, dict)
        and data.get("record") is not None
        and isinstance(data.get("tables"), list)
        and "preview" in data
        and "row_count" in data
    ):
        print(render_record_show(data))
        return
    fmt = getattr(args, "format", None)
    if fmt == "md" and isinstance(data, dict) and "detections" in data:
        print(render_plan_md(data))
    else:
        print(render_human(data))


def _emit_error(args: Optional[argparse.Namespace], err: CliError) -> None:
    if args is not None and _json_mode(args):
        print(json.dumps(json_safe(_failure(err)), ensure_ascii=False))
        return
    print(f"{err.code}: {err.message}", file=sys.stderr)
    if err.hint:
        print(f"  hint: {err.hint}", file=sys.stderr)


# --------------------------------------------------------------------------- #
# 项目解析与写锁
# --------------------------------------------------------------------------- #
def _looks_like_project(root: Path) -> bool:
    return (root / PROJECT_FILE).is_file()


def _resolve_root(project_arg: Optional[str]) -> Path:
    """``--project`` > ``TOXLIB_PROJECT``；两者都没有直接报错（b-655）。

    不再从 cwd 向上找 ``study.toxproj``，也不读 GUI 上次打开的项目：AI / 脚本从
    任意目录调用时，「静默命中相邻项目」比报错危险得多。用户拍板 CLI 一律显式给项目。
    """
    source = project_arg or os.environ.get("TOXLIB_PROJECT")
    if not source:
        raise CliError(
            "E_PROJECT_NOT_FOUND",
            "未指定项目（study.toxproj）",
            hint="用 --project 指向项目根，或设 TOXLIB_PROJECT",
        )
    candidate = Path(source).expanduser()
    if candidate.name == PROJECT_FILE or candidate.is_file():
        candidate = candidate.parent
    root = candidate.resolve()
    if not _looks_like_project(root):
        raise CliError(
            "E_PROJECT_NOT_FOUND",
            f"未在 {root} 找到 {PROJECT_FILE}",
            hint="用 --project 指向项目根，或先 toxlib project init",
        )
    return root


def _cli_task_kind(args: argparse.Namespace) -> str:
    """从解析结果派生任务 kind（``group.verb[.sub]``）；缺失时回落 ``cli``。"""
    group = str(getattr(args, "group", "") or "").strip()
    verb = str(getattr(args, "verb", "") or "").strip()
    sub = str(getattr(args, "sub", "") or "").strip()
    parts = [part for part in (group, verb, sub) if part]
    return ".".join(parts) or "cli"


@contextmanager
def _project_session(
    args: argparse.Namespace, *, write: bool
) -> Iterator[tuple[Path, ProjectStore]]:
    """解析项目根；写命令先取写锁，锁被他人持有时抛 ``ProjectLocked``（退 2）。

    b-1185：写会话统一包一层任务状态（best-effort，``.toxlocal/task-status/``）：
    开始 ``running``、正常结束 ``done``、异常 / 中断 ``failed``；``--dry-run`` 不写；
    嵌套写会话（如 ``analysis run`` 外层已起任务）复用外层任务不重复建。
    """
    root = _resolve_root(getattr(args, "project", None))
    store = get_project_store(root)
    tracker: Optional[TaskTracker] = None
    if write:
        store.acquire()
        if store.read_only:
            raise ProjectLocked(
                store.lock_holder or {},
                "项目被另一实例锁定，写命令被拒绝",
            )
        if not getattr(args, "dry_run", False):
            active = current_tracker()
            same_root = False
            if active is not None:
                try:
                    same_root = active.root.resolve() == root.resolve()
                except OSError:
                    same_root = False
            if not same_root:
                kind = _cli_task_kind(args)
                tracker = TaskTracker(root, kind=kind, label=kind, source="cli")
                tracker.start()
                set_current_tracker(tracker)
    try:
        yield root, store
    except BaseException as exc:
        if tracker is not None:
            tracker.fail(f"{type(exc).__name__}: {exc}")
        raise
    else:
        if tracker is not None:
            tracker.finish("done")
    finally:
        if tracker is not None:
            set_current_tracker(None)
        store.release()


def _find_experiment(root: Path, project: Any, exp_id: str) -> tuple[Experiment, Any, Path]:
    entry = next((e for e in project.study.experiments if e.exp_id == exp_id), None)
    if entry is None:
        raise CliError(
            "E_EXP_NOT_FOUND", f"实验不存在：{exp_id}", hint="先看 toxlib experiment list"
        )
    path = resolve_inside(root, entry.file)
    if not path.is_file():
        raise CliError("E_EXP_NOT_FOUND", f"实验文件不存在：{entry.file}")
    data = json.loads(path.read_text(encoding="utf-8"))
    check_major(data, entry.file)
    return Experiment.from_dict(data), entry, path


def _save_experiment(root: Path, path: Path, experiment: Experiment, dry_run: bool) -> None:
    if dry_run:
        return
    backup_before_overwrite(path, root)
    write_json_atomic(path, experiment.to_dict())


def _parse_wells(spec: str) -> list[str]:
    """``A1,C1`` 或 ``A1:H1``（可逗号叠加）→ 孔位列表；非法孔位交给完整性校验。"""
    wells: list[str] = []
    for token in spec.split(","):
        token = token.strip()
        if not token:
            continue
        if ":" in token:
            start, _, end = token.partition(":")
            wells.extend(_expand_range(start.strip(), end.strip()))
        else:
            wells.append(token)
    return list(dict.fromkeys(wells))


def _expand_range(start: str, end: str) -> list[str]:
    try:
        (r1, c1), (r2, c2) = _coord(start), _coord(end)
    except ValueError:
        raise CliError(
            "E_BOARD_INTEGRITY",
            f"非法孔位区间：{start}:{end}",
            hint="孔位形如 A1..H12",
        ) from None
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


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


# --------------------------------------------------------------------------- #
# project
# --------------------------------------------------------------------------- #
def cmd_project_init(args: argparse.Namespace) -> tuple[Any, list]:
    root = Path(args.dir).expanduser()
    if root.exists() and any(root.iterdir()):
        raise CliError(
            "E_PROJECT_EXISTS",
            f"目标目录非空：{root}",
            hint="换一个空目录；已有项目用 --project 打开",
        )
    study = Study(
        study_id=args.study_id,
        compound={"name": args.study_id, "purity_pct": 0.0},
        subject={"type": "other"},
        title=getattr(args, "title", None),
        purpose=getattr(args, "purpose", None),
    )
    warnings = [
        _warn(
            "W_PROJECT_PLACEHOLDER",
            "compound / subject 暂用占位值，请用后续命令补全",
            {"compound": study.compound, "subject": study.subject},
        )
    ]
    data = {
        "root": str(root.resolve()),
        "study_id": args.study_id,
        "created": [
            PROJECT_FILE,
            "experiments/",
            "library/",
            "assets/",
            "runs/",
            ".toxlocal/",
        ],
    }
    if getattr(args, "dry_run", False):
        data["would_write"] = [str((root / PROJECT_FILE).resolve())]
        return data, warnings
    get_project_initializer()(root, study=study)
    # b-994：与 UI 的 project_init 同口径写注册表，CLI 建的项目也能进多项目树。
    # --dry-run 已在上面返回，不会落盘；register_project 对已存在条目只更新不追加。
    from adapters import project_registry

    project_registry.register_project(root)
    return data, warnings


def cmd_project_list(args: argparse.Namespace) -> tuple[Any, list]:
    """只读列出多项目注册表（``<state_home>/projects.json``）。

    与 UI 的 ``GET /api/projects`` 同一数据源；CLI 无会话态，``active`` 仅当
    ``--project`` / ``TOXLIB_PROJECT`` 指向该项时为真。注册表缺失按空列表处理。
    """
    from adapters import project_registry

    active_key = _active_project_key(getattr(args, "project", None))
    items: list[dict[str, Any]] = []
    for entry in project_registry.read_projects():
        path = Path(entry["path"])
        exists = path.is_dir() and (path / PROJECT_FILE).is_file()
        item: dict[str, Any] = {
            "path": entry["path"],
            "name": entry["name"],
            "study_id": None,
            "experiment_count": None,
            "exists": exists,
            "active": active_key is not None and entry["path"] == active_key,
            "sample": entry["sample"],
            "last_opened_at": entry["last_opened_at"],
        }
        if exists:
            item.update(project_registry.project_summary(path))
        items.append(item)
    return items, []


def _active_project_key(project_arg: Optional[str]) -> Optional[str]:
    """``--project`` / ``TOXLIB_PROJECT`` 的注册表路径键；没给则无 active。"""
    source = project_arg or os.environ.get("TOXLIB_PROJECT")
    if not source:
        return None
    from adapters import project_registry

    candidate = Path(source).expanduser()
    if candidate.name == PROJECT_FILE or candidate.is_file():
        candidate = candidate.parent
    return project_registry.project_path_key(candidate)


def cmd_project_reset_sample(args: argparse.Namespace) -> tuple[Any, list]:
    """把旧示例移进 ``<state_home>/trash/sample-<utc>`` 后从随包目录重拷并注册。

    只在示例已注册或目标目录已存在时执行；``--dry-run`` 只算路径、零写盘。
    """
    from adapters import project_registry

    dry_run = bool(getattr(args, "dry_run", False))
    target = project_registry.sample_project_path()
    target_key = project_registry.project_path_key(target)
    registered = any(
        project_registry.project_path_key(entry["path"]) == target_key
        for entry in project_registry.read_projects()
    )
    if not registered and not target.exists():
        raise CliError(
            "E_PROJECT_NOT_FOUND",
            "示例项目尚未创建",
            hint="先启动一次 toxlib 界面（首启会自动复制示例），或检查 state_home 设置",
            details={"sample_path": str(target)},
        )
    result = project_registry.reset_sample(dry_run=dry_run)
    data = {
        "path": result["path"],
        "trashed": result["trashed"],
        "written": not dry_run,
    }
    if dry_run:
        data["would_write"] = result["would_write"]
    return data, []


def cmd_project_info(args: argparse.Namespace) -> tuple[Any, list]:
    root = _resolve_root(getattr(args, "project", None))
    store = get_project_store(root)
    warnings: list = []
    lock = ProjectLock(root)
    holder = lock.read()
    locked = holder is not None and not lock.is_stale(holder)
    if locked:
        warnings.append(
            _warn(
                "W_PROJECT_LOCKED",
                "项目被另一实例锁定，已只读打开",
                {"holder": holder},
            )
        )
    study = store.load().study
    data = {
        "root": str(root),
        "schema_version": study.schema_version,
        "study_id": study.study_id,
        "title": study.title,
        "purpose": study.purpose,
        "background": study.background,
        "rationale": study.rationale,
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
    return data, warnings


def _json_option(value: Optional[str], flag: str) -> Any:
    if value is None:
        return None
    try:
        return json.loads(value)
    except json.JSONDecodeError as exc:
        raise CliError("E_USAGE", f"{flag} 不是合法 JSON：{exc}") from None


def cmd_project_set(args: argparse.Namespace) -> tuple[Any, list]:
    """修改项目级字段（b-759）；与 ``/api/project/update`` 同一白名单与归一。"""
    payload: dict[str, Any] = {}
    for field_name in ("study_id", "title", "purpose", "ethics_approval", "site"):
        value = getattr(args, field_name, None)
        if value is not None:
            payload[field_name] = value
    compound: dict[str, Any] = {}
    if getattr(args, "compound_name", None) is not None:
        compound["name"] = args.compound_name
    if getattr(args, "compound_entity", None) is not None:
        compound["entity_id"] = args.compound_entity
    if compound:
        payload["compound"] = compound
    if getattr(args, "period_start", None) is not None or getattr(args, "period_end", None) is not None:
        period = {}
        if getattr(args, "period_start", None) is not None:
            period["start"] = args.period_start
        if getattr(args, "period_end", None) is not None:
            period["end"] = args.period_end
        payload["period"] = period
    for field_name, json_flag in (
        ("background", "--background-json"),
        ("rationale", "--rationale-json"),
    ):
        text_value = getattr(args, field_name, None)
        json_value = getattr(args, f"{field_name}_json", None)
        if text_value is not None and json_value is not None:
            raise CliError("E_USAGE", f"--{field_name} 与 {json_flag} 只能给一个")
        if json_value is not None:
            payload[field_name] = _json_option(json_value, json_flag)
        elif text_value is not None:
            payload[field_name] = text_value
    if not payload:
        raise CliError(
            "E_USAGE",
            "没有要修改的字段",
            hint="至少给一个字段参数，如 --title / --purpose / --background",
        )
    with _project_session(args, write=True) as (root, store):
        project = store.load()
        try:
            changed = apply_study_changes(project.study, payload)
        except ValueError as exc:
            raise CliError("E_USAGE", str(exc)) from None
        issues = validate_study(project.study)
        if issues:
            raise CliError(
                "E_SCHEMA_INVALID",
                "; ".join(issue.message for issue in issues),
                details={"issues": [issue.to_dict() for issue in issues]},
            )
        dry_run = bool(getattr(args, "dry_run", False))
        if not dry_run:
            # store.save() 内含 backup_before_overwrite + 原子写，不裸写项目根文件。
            store.save(project)
        warnings: list = []
        if not (project.study.compound or {}).get("entity_id"):
            warnings.append(
                _warn(
                    "W_COMPOUND_UNLINKED",
                    "受试物尚未关联化合物库条目（可选）",
                    {"compound": project.study.compound},
                )
            )
        data = {
            "root": str(root),
            "changed": changed,
            "written": not dry_run,
        }
        if dry_run:
            data["would_write"] = [str((root / PROJECT_FILE).resolve())]
        return data, warnings


def _split_csv(value: Any) -> list[str]:
    if isinstance(value, str):
        return [item.strip() for item in value.split(",") if item.strip()]
    return []


def _parse_exp_map(value: Any) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for item in _split_csv(value):
        source, sep, target = item.partition("=")
        if not sep or not source.strip() or not target.strip():
            raise CliError("E_USAGE", f"--exp-map 格式应为 SRC=NEW：{item!r}")
        mapping[source.strip()] = target.strip()
    return mapping


def cmd_project_export(args: argparse.Namespace) -> tuple[Any, list]:
    """导出项目包（zip）；``--keys`` / ``--include`` / ``--exp`` / ``--no-assets`` 控制内容。

    ``--dry-run`` 只读预览（成员 / 依赖 / 计数），**不写 ``--out``**——与 UI 的
    导出预览同语义，且不再重演 b-985 指出的「dry-run 静默写盘」。
    """
    from adapters.storage.dir_manifest.package import build_package, preview_package
    from core.design.project_package import MEMBER_TYPES

    out = getattr(args, "out", None)
    dry_run = bool(getattr(args, "dry_run", False))
    if not out and not dry_run:
        raise CliError("E_USAGE", "导出需要 --out 输出路径", hint="例：--out D:/tmp/pkg.zip")
    types = _split_csv(getattr(args, "include", None))
    unknown = [item for item in types if item not in MEMBER_TYPES]
    if unknown:
        raise CliError(
            "E_USAGE",
            f"--include 含未知类型：{', '.join(unknown)}",
            hint=f"可用：{', '.join(MEMBER_TYPES)}",
        )
    keys = _split_csv(getattr(args, "keys", None)) or None
    root = _resolve_root(getattr(args, "project", None))
    options = dict(
        keys=keys,
        types=types or None,
        exp_ids=_split_csv(getattr(args, "exp_ids", None)) or None,
        include_assets=not bool(getattr(args, "no_assets", False)),
    )
    if dry_run:
        summary = preview_package(root, **options)
        summary["dry_run"] = True
        return summary, []
    summary = build_package(root, out, **options)
    return summary, []


def cmd_project_import(args: argparse.Namespace) -> tuple[Any, list]:
    """导入项目包（zip）；``--dry-run`` 只列出内容与冲突，不写盘。"""
    import tempfile
    from adapters.storage.dir_manifest.package import (
        commit_import,
        plan_import,
        scan_package,
    )

    zip_path = Path(getattr(args, "file", "") or "").expanduser()
    if not zip_path.is_file():
        raise CliError("E_USAGE", f"找不到导入包：{zip_path}")
    selection = _split_csv(getattr(args, "select", None)) or None
    skip = _split_csv(getattr(args, "skip", None)) or None
    exp_map = _parse_exp_map(getattr(args, "exp_map", None))
    on_conflict = str(getattr(args, "on_conflict", "ask") or "ask")
    dry_run = bool(getattr(args, "dry_run", False))
    work = Path(tempfile.mkdtemp(prefix="toxlib-cli-import-"))
    try:
        manifest = scan_package(zip_path, work)
        unpacked = work / "unpacked"
        if dry_run:
            result = plan_import(
                manifest,
                unpacked,
                _resolve_root(getattr(args, "project", None)),
                selection=selection,
                exp_id_map=exp_map,
                on_conflict=on_conflict,
                skip=skip,
            )
            result["dry_run"] = True
            return result, []
        with _project_session(args, write=True) as (root, _store):
            result = commit_import(
                manifest,
                unpacked,
                root,
                selection=selection,
                exp_id_map=exp_map,
                on_conflict=on_conflict,
                skip=skip,
            )
        return result, []
    finally:
        import shutil

        shutil.rmtree(work, ignore_errors=True)


# --------------------------------------------------------------------------- #
# experiment
# --------------------------------------------------------------------------- #
def cmd_experiment_list(args: argparse.Namespace) -> tuple[Any, list]:
    with _project_session(args, write=False) as (root, store):
        project = store.load()
        return [entry.to_dict() for entry in project.study.experiments], []


def cmd_experiment_show(args: argparse.Namespace) -> tuple[Any, list]:
    with _project_session(args, write=False) as (root, store):
        project = store.load()
        experiment, _entry, _path = _find_experiment(root, project, args.exp_id)
        return experiment.to_dict(), []


def cmd_experiment_init(args: argparse.Namespace) -> tuple[Any, list]:
    """新建 ``experiments/<exp_id>.toxj`` 并写索引项（11 §1 experiment）。

    设计输入用最小可用默认值（单组 G1、n=3）；后续用 ``experiment set`` 补。
    b-387：``--purpose`` 是新入口，``--type`` 保留为 deprecated 别名（旧脚本仍可用）。
    """
    with _project_session(args, write=True) as (root, store):
        project = store.load()
        exp_id = args.exp_id
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", exp_id):
            raise CliError(
                "E_USAGE",
                f"非法 exp_id：{exp_id!r}",
                hint="只用字母、数字、下划线、点、连字符，且以字母或数字开头",
            )
        raw_purpose = getattr(args, "purpose", None)
        raw_type = getattr(args, "exp_type", None)
        if raw_purpose and raw_type:
            raise CliError("E_USAGE", "--purpose 与 --type 只能给一个")
        source = raw_purpose or raw_type
        if not source:
            raise CliError(
                "E_USAGE",
                "新建实验需要 --purpose（--type 为旧别名）",
                hint="可选目的键见 core/design/experiment_types 的 REGISTRY（含慢性毒性）",
            )
        raw_assays = getattr(args, "assays", None)
        assays_arg = (
            [item.strip() for item in raw_assays.split(",") if item.strip()]
            if isinstance(raw_assays, str)
            else None
        )
        try:
            purpose, assays = resolve_input(source, assays_arg)
        except ValueError as exc:
            raise CliError("E_TYPE_UNKNOWN", str(exc)) from None
        legacy_type = raw_type if is_legacy_type(raw_type) else None
        if any(entry.exp_id == exp_id for entry in project.study.experiments):
            raise CliError(
                "E_EXP_EXISTS", f"实验已存在：{exp_id}", hint="换一个 exp_id 或先 experiment list"
            )
        rel = f"experiments/{exp_id}.toxj"
        path = resolve_inside(root, rel)
        if path.exists():
            raise CliError("E_EXP_EXISTS", f"实验文件已存在：{rel}")

        title = getattr(args, "title", None)
        phase = getattr(args, "phase", None)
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
                phase=phase,
            ),
        )
        _raise_if_invalid(experiment, path.name)
        data = {
            "exp_id": exp_id,
            "purpose": purpose,
            "assays": list(assays),
            "legacy_type": legacy_type,
            "file": rel,
            "title": title,
            "phase": phase,
        }
        if getattr(args, "dry_run", False):
            data["would_write"] = [str(path)]
            return data, []

        write_json_atomic(path, experiment.to_dict())
        project.study.experiments.append(
            ExperimentIndex(exp_id=exp_id, type=purpose, file=rel, title=title)
        )
        store.save(project)
        return data, []


def cmd_experiment_add_plate(args: argparse.Namespace) -> tuple[Any, list]:
    """把一块已存在的板挂到实验上（``experiment.plate_ids``）。"""
    with _project_session(args, write=True) as (root, store):
        project = store.load()
        experiment, entry, path = _find_experiment(root, project, args.exp_id)
        plate_id = args.plate_id
        _load_plate(store, plate_id, experiment)  # 不存在 → E_PLATE_NOT_FOUND
        if plate_id in experiment.plate_ids:
            raise CliError(
                "E_DUPLICATE",
                f"实验 {experiment.exp_id} 已引用板 {plate_id}",
                hint="先 plate list 看已挂的板",
            )
        experiment.plate_ids.append(plate_id)
        _persist_legacy_plate(store, experiment, getattr(args, "dry_run", False))
        _raise_if_invalid(
            experiment,
            entry.file,
            known_plate_ids={plate.id for plate in store.list_plates()} | {plate_id},
        )
        data = {
            "exp_id": experiment.exp_id,
            "plate": plate_id,
            "plate_ids": list(experiment.plate_ids),
            "written": not getattr(args, "dry_run", False),
        }
        if getattr(args, "dry_run", False):
            data["would_write"] = [str(path)]
            return data, []
        _save_experiment(root, path, experiment, False)
        return data, []


def cmd_experiment_trash(args: argparse.Namespace) -> tuple[Any, list]:
    """删除实验（本体 + 勾选关联项）→ 项目回收站（b-799）。"""
    raw_plates = getattr(args, "plates", None)
    include_plates = (
        [item.strip() for item in raw_plates.split(",") if item.strip()]
        if isinstance(raw_plates, str)
        else list(raw_plates or [])
    )
    with _project_session(args, write=True) as (root, store):
        project = store.load()
        updated, report = trash_experiment(
            root,
            project,
            args.exp_id,
            include_plates=include_plates,
            records=args.records,
            runs=bool(getattr(args, "runs", False)),
            analysis=bool(getattr(args, "analysis", False)),
            assets=bool(getattr(args, "assets", False)),
            undo=bool(getattr(args, "undo", True)),
            deleted_by=TOOL_VERSION,
        )
        try:
            store.save(updated)
        except BaseException:
            # 提交点失败：把文件搬回原位，避免「索引有项、文件没了」的硬悬空。
            rollback_trash(root, report["trash_id"])
            raise
    warnings = []
    if report.get("pending"):
        warnings.append(
            _warn(
                "W_TRASH_PARTIAL",
                "有部分关联项没能移入回收站；实验已从项目移除",
                {"pending": report["pending"]},
            )
        )
    return report, warnings


def cmd_experiment_restore(args: argparse.Namespace) -> tuple[Any, list]:
    """从项目回收站恢复（b-799）。目标已存在 → 拒绝并报告冲突。"""
    with _project_session(args, write=True) as (root, store):
        project = store.load()
        updated, report = restore_entries(root, project, list(args.trash_ids))
        if report["restored"]:
            restored_ids = [item["trash_id"] for item in report["restored"]]
            try:
                store.save(updated)
            except BaseException:
                rollback_restore(root, restored_ids)
                raise
            finalize_restored(root, restored_ids)
    warnings = []
    for conflict in report.get("conflicts") or []:
        warnings.append(
            _warn(
                "W_TRASH_CONFLICT",
                conflict.get("message")
                or f"回收站条目 {conflict.get('trash_id')} 与现有文件冲突，未恢复",
                conflict,
            )
        )
    return report, warnings


def cmd_trash_list(args: argparse.Namespace) -> tuple[Any, list]:
    with _project_session(args, write=False) as (root, _store):
        return {"entries": trash_list_entries(root)}, []


def cmd_trash_purge(args: argparse.Namespace) -> tuple[Any, list]:
    """把条目送系统回收站。CLI 不加载 ``adapters.platform``，因此必定降级。"""
    with _project_session(args, write=True) as (root, _store):
        result = purge_entries(root, list(args.trash_ids), lambda _path: False)
    if result["kept"]:
        raise CliError(
            "E_TRASH_SYSTEM_UNAVAILABLE",
            "CLI 不加载平台实现，无法把条目送入系统回收站；条目仍保留在项目回收站",
            hint="在界面「回收站」页勾选后点「删除所选」",
            details=result,
            exit_code=2,
        )
    if result["missing"]:
        raise CliError(
            "E_NOT_FOUND",
            f"回收站条目不存在：{', '.join(result['missing'])}",
        )
    return result, []


# --------------------------------------------------------------------------- #
# compound
# --------------------------------------------------------------------------- #
def cmd_compound_add(args: argparse.Namespace) -> tuple[Any, list]:
    with _project_session(args, write=True) as (root, _store):
        compound_id = "cmp-" + uuid.uuid4().hex[:8]
        name = {"zh": args.name}
        if getattr(args, "name_en", None):
            name["en"] = args.name_en
        properties = {}
        if getattr(args, "density", None) is not None:
            properties["density"] = args.density
        compound = Compound(
            id=compound_id,
            name=name,
            provenance={
                "source_file": "manual",
                "sha256": sha256_bytes(args.name.encode("utf-8")),
                "parsed_at": _now_iso(),
            },
            iupac_name=getattr(args, "iupac", None),
            cas=getattr(args, "cas", None),
            formula=getattr(args, "formula", None),
            mw=getattr(args, "mw", None),
            properties=properties or None,
            archived=False,
        )
        rel = f"library/compounds/{compound_id}.json"
        target = resolve_inside(root, rel)
        if target.exists():
            raise CliError("E_DUPLICATE", f"实体已存在：{compound_id}")
        data = {"id": compound_id, "path": rel, "name": name}
        if getattr(args, "dry_run", False):
            data["would_write"] = [str(target)]
            return data, []
        write_json_atomic(target, compound.to_dict())
        return data, []


def _shared_library_root(
    explicit: Optional[str] = None, layer: Optional[str] = None
) -> Optional[Path]:
    """实体导入落层（用户 2026-12-04 拍板：CLI 与 UI 一样写共享库）。

    ``--layer project`` 是兼容开关：等价 b-399 之前的旧行为（只写项目内、不认识共享库）。
    ``--shared`` 显式覆盖设置里的共享库位置。设置解析与 UI 共用
    ``adapters.ui.settings``（延迟导入：包初始化会连到 server → cli，顶层导入会成环）。
    """
    if layer == "project":
        return None
    if explicit:
        return Path(explicit).expanduser()
    from adapters.ui import settings as settings_store

    return settings_store.shared_library_path()


def _acute_not_applicable_rules() -> list[str]:
    """全局「默认不适用」集合（与 GUI 共用 settings.json）。"""
    from adapters.ui import settings as settings_store
    from core.calculators.acute import DEFAULT_NOT_APPLICABLE

    try:
        acute = settings_store.load_settings()["settings"].get("acute") or {}
        rules = acute.get("not_applicable_rules")
    except Exception:
        rules = None
    if not isinstance(rules, list):
        return list(DEFAULT_NOT_APPLICABLE)
    return [item for item in rules if isinstance(item, str)]


def cmd_compound_list(args: argparse.Namespace) -> tuple[Any, list]:
    root = _resolve_root(getattr(args, "project", None))
    repository = get_compound_repository(
        root, shared_root=_shared_library_root(getattr(args, "shared", None))
    )
    query = getattr(args, "query", None)
    items = []
    for compound in repository.list(
        include_archived=bool(getattr(args, "include_archived", False))
    ):
        inchikey = (compound.pubchem or {}).get("inchikey")
        haystack = " ".join(
            [
                json.dumps(compound.name, ensure_ascii=False),
                str(compound.cas or ""),
                str(inchikey or ""),
                str(compound.formula or ""),
            ]
        )
        if query and query not in haystack:
            continue
        items.append(
            {
                "id": compound.id,
                "name": compound.name,
                "cas": compound.cas,
                "formula": compound.formula,
                "mw": compound.mw,
                "inchikey": inchikey,
                "archived": bool(compound.archived),
            }
        )
    return items, []


def cmd_compound_show(args: argparse.Namespace) -> tuple[Any, list]:
    root = _resolve_root(getattr(args, "project", None))
    compound = get_compound_repository(
        root, shared_root=_shared_library_root(getattr(args, "shared", None))
    ).get(args.id)
    if compound is None:
        raise CliError("E_ENTITY_NOT_FOUND", f"实体不存在：{args.id}")
    return compound.to_dict(), []


def cmd_compound_import(args: argparse.Namespace) -> tuple[Any, list]:
    files = list(getattr(args, "files", None) or [])
    legacy = getattr(args, "file", None)
    if legacy:
        files.extend(legacy if isinstance(legacy, list) else [legacy])
    if not files:
        raise CliError(
            "E_USAGE",
            "缺少 HTML 文件：compound import <html...> --project <dir>",
        )
    overwrite = bool(getattr(args, "overwrite", False))
    layer = getattr(args, "layer", None)
    explicit_shared = getattr(args, "shared", None)
    if layer == "project" and explicit_shared:
        raise CliError("E_USAGE", "--layer project 与 --shared 不能同时给")
    with _project_session(args, write=True) as (root, _store):
        # 先解析全部文件：文件缺失 / 解析失败先报（与旧行为一致），再判断落层。
        drafts = []
        for item in files:
            source = Path(item).expanduser()
            drafts.append((source, parse_pubchem_html(source)))

        shared_root = _shared_library_root(explicit_shared, layer)
        if shared_root is None and layer != "project":
            raise CliError(
                "E_SHARED_LIBRARY_UNSET",
                "未设置跨项目共享库位置；导入的实体默认写共享库，才能跨项目复用",
                hint="在 toxlib 设置 → 存储位置 里选择共享库，"
                "或加 --shared <路径>，或加 --layer project 写项目内（旧行为）",
            )
        note = (
            "兼容开关 --layer project：写入项目内 library/compounds，不参与跨项目复用"
            if layer == "project"
            else f"导入写入跨项目共享库：{shared_root}"
            "（CLI 默认已统一写共享库；旧脚本如需写项目层请加 --layer project）"
        )
        repository = get_compound_repository(root, shared_root=shared_root)
        results: list[dict[str, Any]] = []
        warnings: list[dict[str, Any]] = []
        for source, draft in drafts:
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
                    "file": source.name,
                    "id": result.compound.id,
                    "created": result.created,
                    "merged": result.merged,
                    "filled": result.filled,
                    "conflicts": result.conflicts,
                    "layer": repository.layer_of(result.compound.id),
                }
            )
        return {
            "results": results,
            "count": len(results),
            "created": sum(1 for item in results if item["created"]),
            "merged": any(item["merged"] for item in results),
            "layer": "project" if layer == "project" else "shared",
            "shared_library": str(shared_root) if shared_root is not None else None,
            "note": note,
        }, warnings


# --------------------------------------------------------------------------- #
# reagent
# --------------------------------------------------------------------------- #
def _reagent_repository(
    root: Path, explicit_shared: Optional[str] = None
) -> ReagentRepository:
    """项目内 + 已配置（或临时指定）的共享库；内置层留给后续分发。"""
    return get_reagent_repository(
        root, shared_root=_shared_library_root(explicit_shared)
    )


def _reagent_date(value: Optional[str], flag: str) -> Optional[str]:
    """试剂日期字段只收 ``YYYY-MM-DD``；空值按未填处理。"""
    if value is None or str(value).strip() == "":
        return None
    text = str(value).strip()
    try:
        return datetime.strptime(text, "%Y-%m-%d").date().isoformat()
    except ValueError:
        raise CliError(
            "E_USAGE", f"{flag} 需要 YYYY-MM-DD：{text}", hint="例：2026-12-04"
        ) from None


def cmd_reagent_add(args: argparse.Namespace) -> tuple[Any, list]:
    """``reagent add``：新建试剂；**只写项目内** ``library/reagents``（b-408）。"""
    reagent_id = str(getattr(args, "id", "") or "").strip()
    if not reagent_id:
        raise CliError("E_USAGE", "缺少试剂编号")
    kind = str(getattr(args, "kind", "") or "").strip()
    if kind not in REAGENT_TYPES:
        raise CliError(
            "E_USAGE",
            f"未知试剂种类：{kind or '（空）'}",
            hint="可用：stock（母液）/ working（工作液）/ kit（试剂盒）/ buffer（缓冲液）",
        )
    try:
        unit = normalize_reagent_unit(getattr(args, "unit", ""))
    except ValueError as exc:
        raise CliError(
            "E_CALC_INVALID",
            str(exc),
            hint="可用单位写法同 reagent solve：mg/ml、mM、uM、w/v% 等",
        ) from None
    conc = float(getattr(args, "conc"))
    volume_ml = float(getattr(args, "volume_ml"))
    if conc <= 0:
        raise CliError("E_CALC_INVALID", f"浓度必须大于 0：{conc:g}")
    if volume_ml <= 0:
        raise CliError("E_CALC_INVALID", f"体积必须大于 0：{volume_ml:g}")
    solvent = str(getattr(args, "solvent", "") or "").strip()
    if not solvent:
        raise CliError("E_USAGE", "缺少溶剂名称")
    # b-885：助溶剂浓度与单位可选；不填时只写 name，不补新键（老对象兼容）。
    solvent_fields: dict[str, Any] = {"name": solvent}
    raw_conc = getattr(args, "solvent_conc", None)
    raw_unit = str(getattr(args, "solvent_unit", "") or "").strip()
    if raw_conc is None:
        if raw_unit:
            raise CliError(
                "E_USAGE",
                "给了 --solvent-unit 但没有 --solvent-conc",
                hint="两者都不给表示不记录助溶剂浓度",
            )
    else:
        solvent_conc = float(raw_conc)
        if not (solvent_conc > 0) or not math.isfinite(solvent_conc):
            raise CliError(
                "E_CALC_INVALID", f"助溶剂浓度必须大于 0：{solvent_conc:g}"
            )
        if not raw_unit:
            raise CliError(
                "E_USAGE",
                "助溶剂浓度需要 --solvent-unit",
                hint="可用单位同 --unit：mg/ml、mM、w/v%% 等",
            )
        try:
            solvent_unit = normalize_reagent_unit(raw_unit)
        except ValueError as exc:
            raise CliError("E_CALC_INVALID", str(exc)) from None
        solvent_fields = {
            "name": solvent,
            "concentration": solvent_conc,
            "unit": solvent_unit,
        }
    batch = str(getattr(args, "batch", "") or "")
    prepared_on = _reagent_date(
        getattr(args, "prepared_on", None), "--prepared-on"
    ) or date.today().isoformat()
    expires_on = _reagent_date(getattr(args, "expires_on", None), "--expires-on")
    entity_id = str(getattr(args, "entity_id", "") or "").strip() or None

    with _project_session(args, write=True) as (root, store):
        repository = _reagent_repository(root)
        if repository.layer_of(reagent_id) is not None:
            raise CliError(
                "E_DUPLICATE",
                f"试剂已存在：{reagent_id}",
                hint="换一个编号，或先用 reagent show 查看现有条目",
            )
        if entity_id is not None:
            compound = get_compound_repository(
                root, shared_root=_shared_library_root(None)
            ).get(entity_id)
            if compound is None:
                raise CliError(
                    "E_ENTITY_NOT_FOUND",
                    f"关联实体不存在：{entity_id}",
                    hint="先用 compound list 查实体 id，或省略 --entity",
                )
        reagent = Reagent(
            id=reagent_id,
            reagent_type=kind,
            target_conc=conc,
            target_unit=unit,
            solvent=solvent_fields,
            volume_ml=volume_ml,
            batch=batch,
            prepared_on=prepared_on,
            expires_on=expires_on,
            entity_id=entity_id,
        )
        repository.save(reagent)
        # study.reagents 统一存 id；旧数据里的显示名称仍按原样保留（GUI 容错）。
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
        return data, []


def cmd_reagent_list(args: argparse.Namespace) -> tuple[Any, list]:
    """``reagent list``：列项目内试剂（含 ``study.reagents`` 里的旧名称记录）。"""
    root = _resolve_root(getattr(args, "project", None))
    repository = _reagent_repository(root, getattr(args, "shared", None))
    query = getattr(args, "query", None)
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for reagent in repository.list(project_only=True):
        source = repository.layer_of(reagent.id) or "project"
        item = reagent_view(reagent, source)
        seen.add(reagent.id)
        items.append(item)
    # 旧数据容错：study.reagents 里可能是显示名称而不是 id。
    try:
        study = get_project_store(root).load().study
        refs = list(study.reagents or [])
    except Exception:
        refs = []
    for ref in refs:
        ref = str(ref)
        if ref in seen:
            continue
        reagent = repository.get(ref)
        if reagent is not None:
            items.append(
                reagent_view(reagent, repository.layer_of(ref) or "project")
            )
        else:
            items.append(
                {
                    "id": ref,
                    "name": ref,
                    "reagent_type": None,
                    "target_conc": None,
                    "target_unit": None,
                    "solvent": {},
                    "volume_ml": None,
                    "batch": None,
                    "prepared_on": None,
                    "expires_on": None,
                    "entity_id": None,
                    "entity_name": None,
                    "notes": None,
                    "source": "legacy",
                }
            )
        seen.add(ref)
    if query:
        needle = str(query)
        items = [
            item
            for item in items
            if needle in json.dumps(item, ensure_ascii=False)
        ]
    return items, []


def cmd_reagent_show(args: argparse.Namespace) -> tuple[Any, list]:
    """``reagent show``：单条试剂 13 字段 + 来源层级（项目 / 共享 / 内置）。"""
    root = _resolve_root(getattr(args, "project", None))
    repository = _reagent_repository(root, getattr(args, "shared", None))
    reagent = repository.get(args.id)
    if reagent is None:
        raise CliError("E_NOT_FOUND", f"试剂不存在：{args.id}")
    data = reagent.to_dict()
    data["source"] = repository.layer_of(reagent.id)
    if reagent.entity_id:
        entity = get_compound_repository(
            root, shared_root=_shared_library_root(None)
        ).get(reagent.entity_id)
        data["entity_name"] = (
            (entity.name or {}).get("zh") or (entity.name or {}).get("en")
        ) if entity is not None else None
    return data, []


def cmd_reagent_plan(args: argparse.Namespace) -> tuple[Any, list]:
    warnings: list = []
    treatnum = getattr(args, "treatnum", None)
    bio = getattr(args, "bio", None)
    units = getattr(args, "units", None)
    if treatnum is None and units is not None:
        warnings.append(
            _warn(
                "W_DEPRECATED_UNITS",
                "--units 已弃用，请改用 --treatnum（处理数）+ --bio（生物学重复数）",
            )
        )
        if bio:
            # b-406：不再静默整除；不能整除时直接报错，避免少算一个实验单元。
            if units % bio != 0:
                raise CliError(
                    "E_USAGE",
                    f"--units {units} 不能被 --bio {bio} 整除，拒绝静默取整",
                    hint=f"改用 --treatnum {units // bio} --bio {bio}，或把 --units 改成 {bio} 的倍数",
                )
            treatnum = units // bio
        else:
            treatnum = units
            bio = 1
    if treatnum is None:
        raise CliError("E_USAGE", "缺少 --treatnum（处理数）")
    if bio is None:
        bio = 3
    # b-406：--assay 可重复，每个值一个指标（与 GUI 的多指标计划同源）。
    raw_assays = getattr(args, "assay", None) or []
    if isinstance(raw_assays, str):
        raw_assays = [raw_assays]
    assays = tuple(dict.fromkeys(raw_assays))
    include_standard_curve = getattr(args, "include_standard_curve", True)
    try:
        result = compute_count(
            CountInput(
                assay=assays,
                treatnum=treatnum,
                bio_repeats=bio,
                tche=args.tche,
                include_standard_curve=bool(include_standard_curve),
            )
        )
    except ValueError as exc:
        raise CliError("E_CALC_INVALID", str(exc)) from None

    data = build_plan_payload(result, assay_order=assays)
    fmt = getattr(args, "format", None)
    out = getattr(args, "out", None)
    if fmt in ("md", "html"):
        # 与 GUI 导出同源：渲染实现都在 core.presentation.reagent_export。
        rendered = render_plan_md(data) if fmt == "md" else render_plan_html(data)
        blob = rendered.encode("utf-8")
        if out in (None, "-"):
            if _json_mode(args):
                data["format"] = fmt
                return data, warnings
            print(rendered, end="")
            args._printed = True
            return data, warnings
        target = Path(out).expanduser()
        if target.exists() and not getattr(args, "force", False):
            raise CliError(
                "E_OUTPUT_EXISTS",
                f"输出已存在：{out}",
                hint="加 --force 覆盖",
            )
        exported = {
            "assay": data.get("assay"),
            "format": fmt,
            "out": str(target),
            "bytes": len(blob),
        }
        if getattr(args, "dry_run", False):
            exported["would_write"] = [str(target)]
            return exported, warnings
        write_atomic(target, blob)
        return exported, warnings
    return data, warnings


def cmd_reagent_solve(args: argparse.Namespace) -> tuple[Any, list]:
    """``reagent solve``：母液配制 → 溶质质量/体积 + 溶剂体积（b-404）。

    b-692：``--solvent`` / ``--cosolvent`` / ``--cosolvent-pct`` 可给溶剂与
    助溶剂；助溶剂占比是**占终体积**的百分比。
    """
    solvent = str(getattr(args, "solvent", "") or "").strip() or None
    cosolvent = str(getattr(args, "cosolvent", "") or "").strip() or None
    inp = SolutionInput(
        target_conc=args.conc,
        conc_unit=args.unit,
        target_vol=args.volume_ml,
        vol_unit="ml",
        solvent_density=getattr(args, "solvent_density", None),
        solute_density=getattr(args, "density", None),
        solute_mw=getattr(args, "mw", None),
        solute_state=args.solute_state,
        purity_pct=getattr(args, "purity", 100.0),
        solvent_name=solvent,
        solvent_source="manual" if solvent else None,
        cosolvent_name=cosolvent,
        cosolvent_source="manual" if cosolvent else None,
        cosolvent_pct=getattr(args, "cosolvent_pct", None),
    )
    try:
        result = prepare_solution(inp)
    except ValueError as exc:
        raise CliError("E_CALC_INVALID", str(exc)) from None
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
    return data, []


def cmd_reagent_convert(args: argparse.Namespace) -> tuple[Any, list]:
    """``reagent convert``：浓度单位换算（b-404）。"""
    try:
        converted = convert_concentration(
            args.value,
            args.from_unit,
            args.to_unit,
            solute_density=getattr(args, "density", None),
            solute_mw=getattr(args, "mw", None),
        )
    except ValueError as exc:
        raise CliError("E_CALC_INVALID", str(exc)) from None
    return (
        build_convert_payload(args.value, args.from_unit, args.to_unit, converted),
        [],
    )


def cmd_reagent_dilute(args: argparse.Namespace) -> tuple[Any, list]:
    """``reagent dilute``：母液 → 目标浓度；``--steps`` 时算连续多步（b-404）。"""
    try:
        steps = parse_dilution_steps(getattr(args, "steps", None))
        if steps:
            # 多步：--target 可选，给了只作校验值；单位缺省取母液单位。
            target_unit = args.target_unit or args.stock_unit
            series = calculate_dilution_series(
                args.stock,
                args.stock_unit,
                args.target,
                target_unit,
                steps,
                args.volume_ml,
                "ml",
                getattr(args, "purity", 100.0),
                solute_mw=getattr(args, "mw", None),
                solute_density=getattr(args, "density", None),
            )
            payload = build_dilute_payload(
                args.stock,
                args.stock_unit,
                args.target,
                target_unit,
                args.volume_ml,
                "ml",
                series=series,
                steps=getattr(args, "steps", None),
            )
            return payload, []
        if args.target is None or not args.target_unit:
            raise CliError(
                "E_USAGE",
                "单步稀释需要 --target 与 --target-unit；多步（--steps）时可省略 --target",
            )
        result = calculate_dilution(
            args.stock,
            args.stock_unit,
            args.target,
            args.target_unit,
            args.volume_ml,
            "ml",
            getattr(args, "purity", 100.0),
            solute_mw=getattr(args, "mw", None),
            solute_density=getattr(args, "density", None),
        )
    except ValueError as exc:
        raise CliError("E_CALC_INVALID", str(exc)) from None
    return (
        build_dilute_payload(
            args.stock,
            args.stock_unit,
            args.target,
            args.target_unit,
            args.volume_ml,
            "ml",
            result,
        ),
        [],
    )


# --------------------------------------------------------------------------- #
# plate（2026-12-03 起按板 id 操作，板文件 plates/<id>.json）
# --------------------------------------------------------------------------- #
def _load_plate(store: ProjectStore, plate_id: str, experiment: Any = None):
    """按 id 读板；旧版内联板（``experiment.legacy_plate``）作为兜底来源。"""
    try:
        return store.load_plate(plate_id)
    except NotFound:
        legacy = getattr(experiment, "legacy_plate", None) if experiment is not None else None
        if legacy is not None and getattr(legacy, "id", None) == plate_id:
            return legacy
        raise CliError(
            "E_PLATE_NOT_FOUND",
            f"板不存在：{plate_id}",
            hint="先跑 toxlib plate list",
            details={"plate": plate_id},
        ) from None


def _persist_legacy_plate(
    store: ProjectStore, experiment: Experiment, dry_run: bool = False
) -> None:
    """把旧实验的内联板落成独立板文件，随后清空内存里的旧板。"""
    legacy = getattr(experiment, "legacy_plate", None)
    if legacy is None:
        return
    if not dry_run:
        store.save_plate(legacy)
    experiment.legacy_plate = None


def _plate_summary(plate: Plate) -> dict[str, Any]:
    return {
        "id": plate.id,
        "name": plate.name,
        "assay": plate.assay,
        "format": plate.format,
        "groups": len(plate.groups),
        "wells": len(plate.wells),
        "file": f"plates/{plate.id}.json",
    }


def cmd_plate_list(args: argparse.Namespace) -> tuple[Any, list]:
    with _project_session(args, write=False) as (_root, store):
        return [_plate_summary(plate) for plate in store.list_plates()], []


def cmd_plate_create(args: argparse.Namespace) -> tuple[Any, list]:
    """新建空板（``toxlib plate create --plate <id>``）。"""
    with _project_session(args, write=True) as (_root, store):
        plate_id = args.plate_id
        exists = True
        try:
            store.load_plate(plate_id)
        except NotFound:
            exists = False
        if exists:
            raise CliError(
                "E_PLATE_EXISTS",
                f"板已存在：{plate_id}",
                hint="换一个板 id，或直接在已有板上 assign",
            )
        plate = Plate(
            id=plate_id,
            name=getattr(args, "name", None),
            assay=getattr(args, "assay", None),
        )
        data = _plate_summary(plate)
        data["written"] = False
        if getattr(args, "dry_run", False):
            data["would_write"] = [f"plates/{plate_id}.json"]
            return data, []
        store.save_plate(plate)
        data["written"] = True
        return data, []


def cmd_plate_show(args: argparse.Namespace) -> tuple[Any, list]:
    with _project_session(args, write=False) as (_root, store):
        plate = _load_plate(store, args.plate_id)
        data = plate.to_dict()
        board = PlateBoard(plate)
        data["replicate_index"] = {
            group.id: {well: board.replicate_index(well) for well in group.members}
            for group in plate.groups
        }
        return data, []


def cmd_plate_export(args: argparse.Namespace) -> tuple[Any, list]:
    with _project_session(args, write=False) as (root, store):
        plate = _load_plate(store, args.plate_id)
        issues = validate_plate(plate)
        if issues:
            raise CliError(
                "E_BOARD_INTEGRITY",
                "; ".join(issue.message for issue in issues),
                details={"issues": [issue.to_dict() for issue in issues]},
            )
        # b-900：导出会把板变成交付物，重名组在这里阻断（与 GUI 导出同口径）。
        blocker = duplicate_alias_blocker(plate)
        if blocker is not None:
            raise CliError(
                "E_ALIAS_DUPLICATE",
                "导出被阻断：" + blocker["message"],
                hint="先给重名的组改名，再导出",
                details={"aliases": blocker["aliases"], "groups": blocker["groups"]},
            )
        csv_text = export_plate("seven_column", plate).decode("utf-8")
        rows = len(csv_text.splitlines()) - 1
        out = getattr(args, "out", None)
        if out in (None, "-"):
            if _json_mode(args):
                return (
                    {
                        "plate": plate.id,
                        "format": "csv",
                        "header": csv_text.splitlines()[0],
                        "rows": rows,
                        "csv": csv_text,
                        "label_map": build_label_map(plate),
                    },
                    [],
                )
            print(csv_text, end="")
            args._printed = True
            return {"plate": plate.id, "rows": rows}, []
        target = Path(out).expanduser()
        if target.exists() and not getattr(args, "force", False):
            raise CliError(
                "E_OUTPUT_EXISTS",
                f"输出已存在：{out}",
                hint="加 --force 覆盖",
            )
        labels_target = target.parent / labels_filename(plate)
        data = {
            "plate": plate.id,
            "out": str(target),
            "header": csv_text.splitlines()[0],
            "rows": rows,
            "labels": str(labels_target),
        }
        if getattr(args, "dry_run", False):
            data["would_write"] = [str(target), str(labels_target)]
            return data, []
        write_atomic(target, csv_text.encode("utf-8"))
        write_label_map(plate, labels_target)
        return data, []


def cmd_plate_export_svg(args: argparse.Namespace) -> tuple[Any, list]:
    """板布局 SVG（与 GUI ``/api/board.svg`` 同一份纯 Python 渲染，无界面依赖）。

    ``--exp`` 走 ``server.board_svg``（与 GUI 同一条取板 + 渲染路径）；只给
    ``--plate`` 时直接读板对象调 ``render_plate_svg``。``mode`` 默认 ``export``
    （命令行是导出命令），``paper`` / ``orientation`` / ``font_pt`` 原样透传。
    """
    plate_id = getattr(args, "plate_id", None)
    exp_id = getattr(args, "exp_id", None)
    if not plate_id and not exp_id:
        raise CliError(
            "E_USAGE",
            "plate export svg 需要 --plate 或 --exp",
            hint="给板 id（--plate），或给实验（--exp，可再用 --plate 指定其中一块板）",
        )
    root = _resolve_root(getattr(args, "project", None))
    mode = getattr(args, "mode", None) or "export"
    paper = getattr(args, "paper", None)
    orientation = getattr(args, "orientation", None)
    font_pt = getattr(args, "font_pt", None)
    if exp_id:
        from adapters.ui.server import ApiError, board_svg

        try:
            svg = board_svg(
                str(root), exp_id, plate_id, mode, paper, orientation, font_pt
            )
        except ApiError as exc:
            raise CliError(
                exc.code, exc.message, hint=exc.hint, details=exc.details
            ) from None
        except ValueError as exc:
            raise CliError("E_USAGE", str(exc)) from None
    else:
        from adapters.ui.render_svg import render_plate_svg

        with _project_session(args, write=False) as (_root, store):
            plate = _load_plate(store, plate_id)
            try:
                svg = render_plate_svg(
                    plate,
                    mode=mode,
                    paper=paper,
                    orientation=orientation,
                    font_pt=font_pt,
                )
            except ValueError as exc:
                raise CliError("E_USAGE", str(exc)) from None
    blob = svg.encode("utf-8")
    out = getattr(args, "out", None)
    base = {
        "plate": plate_id,
        "exp": exp_id,
        "mode": mode,
        "paper": paper,
        "orientation": orientation,
        "font_pt": font_pt,
        "bytes": len(blob),
    }
    if out in (None, "-"):
        if _json_mode(args):
            return ({**base, "svg": svg}, [])
        print(svg, end="")
        args._printed = True
        return (base, [])
    target = Path(out).expanduser()
    if target.exists() and not getattr(args, "force", False):
        raise CliError(
            "E_OUTPUT_EXISTS", f"输出已存在：{out}", hint="加 --force 覆盖"
        )
    data = {**base, "out": str(target)}
    if getattr(args, "dry_run", False):
        data["would_write"] = [str(target)]
        return data, []
    write_atomic(target, blob)
    data["written"] = True
    return data, []


def cmd_plate_import(args: argparse.Namespace) -> tuple[Any, list]:
    with _project_session(args, write=True) as (root, store):
        source = getattr(args, "input_file", None)
        if not source:
            raise CliError("E_USAGE", "缺少板布局 JSON：--input <file>（或 --file）")
        if source == "-":
            raw = sys.stdin.read()
        else:
            source_path = Path(source).expanduser()
            if not source_path.is_file():
                raise CliError("E_IO", f"布局文件不存在：{source}", exit_code=2)
            raw = source_path.read_text(encoding="utf-8")
        layout = json.loads(raw)
        plate = Plate.from_dict(layout if isinstance(layout, dict) else {})
        plate.id = args.plate_id
        data = _plate_summary(plate)
        data["written"] = False
        if getattr(args, "dry_run", False):
            data["would_write"] = [f"plates/{plate.id}.json"]
            return data, []
        store.save_plate(plate)
        data["written"] = True
        return data, []


def cmd_plate_assign(args: argparse.Namespace) -> tuple[Any, list]:
    with _project_session(args, write=True) as (root, store):
        plate = _load_plate(store, args.plate_id)
        baseline_plate = copy.deepcopy(plate)
        wells = _parse_wells(args.wells)
        on_conflict = getattr(args, "on_conflict", None) or "error"
        if on_conflict == "error":
            on_conflict = "ask"
        if getattr(args, "force", False):
            on_conflict = "overwrite"
        result = assign_group(
            plate,
            args.group_id,
            wells,
            name=getattr(args, "name", None),
            type=getattr(args, "group_type", None),
            direction=getattr(args, "direction", None),
            alias=getattr(args, "alias", None),
            bio_repeats=getattr(args, "bio_repeats", None),
            tech_repeats=getattr(args, "tech_repeats", None),
            order_within_group=getattr(args, "order", None),
            on_conflict=on_conflict,
        )
        if result.invalid_wells:
            raise CliError(
                "E_BOARD_INTEGRITY",
                f"非法孔位：{', '.join(result.invalid_wells)}",
                hint="孔位形如 A1..H12",
                details={"wells": result.invalid_wells},
            )
        if on_conflict == "ask" and result.conflicts:
            raise CliError(
                "E_GROUP_OVERLAP",
                "目标孔已被其它组占用：" + ", ".join(c.well for c in result.conflicts),
                hint="加 --force 覆盖，或换一组孔",
                details={
                    "wells": [c.well for c in result.conflicts],
                    "groups": sorted({c.group_id for c in result.conflicts}),
                },
            )
        plate.normalize_segments()
        issues = validate_plate(plate)
        if issues:
            raise CliError(
                "E_BOARD_INTEGRITY",
                "; ".join(issue.message for issue in issues),
                details={"issues": [issue.to_dict() for issue in issues]},
            )
        # b-901/b-904：本次改动已应用到内存板，按「相对改动前磁盘板是否新增/增加重名」
        # 增量判定——存量重名板逐个改名能走通；导入 / 导出仍走整板全拦。
        regressions = duplicate_alias_regressions(baseline_plate, plate)
        if regressions:
            raise CliError(
                "E_ALIAS_DUPLICATE",
                "保存被阻断：本次操作让重名变多——"
                + "；".join(
                    f"组别名 {item['alias']!r} 的重名从 {item['before']} 组变为 {item['after']} 组"
                    for item in regressions
                ),
                hint="本次操作新增了重名组；改成唯一别名，或先把重名改少再保存",
                details={
                    "aliases": [item["alias"] for item in regressions],
                    "groups": sorted({gid for item in regressions for gid in item["groups"]}),
                    "regressions": regressions,
                },
            )
        if getattr(args, "dry_run", False):
            group = plate.group_by_id(args.group_id)
            return (
                {
                    "plate": plate.id,
                    "group": args.group_id,
                    "assigned": result.assigned,
                    "replicate_count": len(result.assigned),
                    "direction": group.direction if group is not None else None,
                    "written": False,
                },
                [],
            )
        store.save_plate(plate)
        group = plate.group_by_id(args.group_id)
        return (
            {
                "plate": plate.id,
                "group": args.group_id,
                "assigned": result.assigned,
                "replicate_count": len(result.assigned),
                "direction": group.direction if group is not None else None,
                "written": True,
            },
            [],
        )


def cmd_plate_notes(args: argparse.Namespace) -> tuple[Any, list]:
    """保存板级逐位注释（b-401）：``--note`` 可重复，长度 = 前缀位数。"""
    with _project_session(args, write=True) as (_root, store):
        plate = _load_plate(store, args.plate_id)
        count = getattr(args, "count", None) or plate.prefix_segment_count()
        if not count or count < 1:
            raise CliError(
                "E_USAGE",
                "先给板上的组填一个带 “-” 的前缀，或用 --count 显式给位数",
            )
        notes = list(getattr(args, "notes", None) or [])
        plate.segment_count = int(count)
        plate.segment_notes = (notes + [""] * (int(count) - len(notes)))[: int(count)]
        issues = validate_plate(plate)
        if issues:
            raise CliError(
                "E_BOARD_INTEGRITY",
                "; ".join(issue.message for issue in issues),
                details={"issues": [issue.to_dict() for issue in issues]},
            )
        if getattr(args, "dry_run", False):
            return (
                {
                    "plate": plate.id,
                    "segment_count": plate.segment_count,
                    "segment_notes": list(plate.segment_notes or []),
                    "written": False,
                },
                [],
            )
        store.save_plate(plate)
        return (
            {
                "plate": plate.id,
                "segment_count": plate.segment_count,
                "segment_notes": list(plate.segment_notes or []),
                "written": True,
            },
            [],
        )


def _raise_if_invalid(
    experiment: Experiment,
    filename: str,
    known_plate_ids: Optional[set[str]] = None,
) -> None:
    issues = validate_experiment(
        experiment, filename=filename, known_plate_ids=known_plate_ids
    )
    if issues:
        raise CliError(
            "E_BOARD_INTEGRITY",
            "; ".join(issue.message for issue in issues),
            details={"issues": [issue.to_dict() for issue in issues]},
        )


# --------------------------------------------------------------------------- #
# run
# --------------------------------------------------------------------------- #
def cmd_run_list(args: argparse.Namespace) -> tuple[Any, list]:
    with _project_session(args, write=False) as (root, store):
        runs_dir = root / "runs"
        items, warnings = [], []
        if runs_dir.is_dir():
            for path in runs_dir.iterdir():
                if not path.is_dir() or path.name.startswith(".staging-"):
                    continue
                try:
                    bundle = store.read_run(path.name)
                except Exception as exc:  # 损坏的 run 只提示，不阻断列表
                    warnings.append(_warn("W_RUN_UNREADABLE", f"{path.name}: {exc}"))
                    continue
                if bundle is None:
                    continue
                manifest = bundle.manifest
                if getattr(args, "exp", None) and manifest.exp_id != args.exp:
                    continue
                items.append(
                    {
                        "run_id": manifest.run_id,
                        "exp_id": manifest.exp_id,
                        "status": manifest.status,
                        "created_at": manifest.created_at,
                        "command": manifest.command,
                    }
                )
        items.sort(key=lambda item: item.get("created_at") or "", reverse=True)
        limit = getattr(args, "limit", None)
        if limit is not None:
            items = items[:limit]
        return items, warnings


def cmd_run_show(args: argparse.Namespace) -> tuple[Any, list]:
    with _project_session(args, write=False) as (_root, store):
        bundle = store.read_run(args.run_id)
        if bundle is None:
            raise CliError("E_RUN_NOT_FOUND", f"run 不存在：{args.run_id}")
        data = bundle.manifest.to_dict()
        data["outputs_available"] = sorted(bundle.outputs)
        return data, []


def cmd_run_record(args: argparse.Namespace) -> tuple[Any, list]:
    """把 payload JSON 组装成 manifest，经 ``write_run`` 发布为不可变 run（11 §1）。"""
    with _project_session(args, write=True) as (root, store):
        project = store.load()
        experiment, entry, _path = _find_experiment(root, project, args.exp)

        payload_path = Path(args.payload).expanduser()
        if not payload_path.is_file():
            raise CliError("E_IO", f"payload 文件不存在：{args.payload}", exit_code=2)
        raw = payload_path.read_bytes()
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise CliError("E_SCHEMA_INVALID", f"payload JSON 不合法：{exc}") from None
        if not isinstance(payload, dict):
            raise CliError("E_SCHEMA_INVALID", "payload 必须是 JSON 对象")

        status = payload.get("status") or "complete"
        if status not in RUN_STATUSES:
            raise CliError(
                "E_SCHEMA_INVALID",
                f"payload.status {status!r} 不在 {list(RUN_STATUSES)} 内",
            )

        input_paths: list[str] = []
        for item in payload.get("inputs") or []:
            rel = item.get("path") if isinstance(item, dict) else item
            if not isinstance(rel, str) or not rel:
                raise CliError("E_SCHEMA_INVALID", f"inputs 项非法：{item!r}")
            input_paths.append(rel)

        outputs: dict[str, bytes] = {}
        output_kinds: dict[str, str] = {}
        out_name = getattr(args, "output", None)
        if out_name:
            rel = Path(str(out_name).replace("\\", "/")).name
            outputs[rel] = raw
        if (experiment.purpose or experiment.type) == "acute_toxicity":
            artifact = get_run_artifact("acute-design")
            outputs[artifact.filename] = artifact.encode(
                build_acute_design(
                    experiment,
                    generated_at=_now_iso(),
                    not_applicable=_acute_not_applicable_rules(),
                )
            )
            output_kinds[artifact.filename] = artifact.kind

        data: dict[str, Any] = {
            "exp_id": experiment.exp_id,
            "inputs": [{"path": rel} for rel in input_paths],
            "outputs": sorted(outputs),
        }
        if getattr(args, "dry_run", False):
            for rel in input_paths:
                full = resolve_inside(root, rel)
                if not full.is_file():
                    raise CliError("E_IO", f"输入文件不存在：{rel}", exit_code=2)
            data["would_write"] = ["runs/"]
            return data, []

        run_id, inputs, written = publish_run(
            root,
            store,
            project,
            experiment,
            entry,
            input_paths=input_paths,
            outputs=outputs,
            output_kind="payload",
            output_kinds=output_kinds,
            status=status,
            command=payload.get("command"),
            calc_version=payload.get("calc_version"),
            error=payload.get("error"),
        )
        data["inputs"] = [item.to_dict() for item in inputs]
        data["run_id"] = run_id
        data["outputs"] = written
        return data, []


# --------------------------------------------------------------------------- #
# rules（只查不校验，D-36）
# --------------------------------------------------------------------------- #
def cmd_rules_list(args: argparse.Namespace) -> tuple[Any, list]:
    if not RULES_DIR.is_dir():
        return [], [_warn("W_RULES_EMPTY", f"规则目录不存在：{RULES_DIR}")]
    files = sorted(RULES_DIR.glob("*.yaml"))
    if not files:
        return [], [_warn("W_RULES_EMPTY", "core/rules 下没有 .yaml 规则文件", {"dir": str(RULES_DIR)})]
    entries: list[dict[str, Any]] = []
    for path in files:
        entry: dict[str, Any] = {"id": path.stem, "file": path.name}
        try:
            data = miniyaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = None
        if isinstance(data, dict):
            entry["title"] = str(data.get("title") or path.stem)
            entry["spec"] = str(data.get("spec") or data.get("id") or path.stem)
            entry["description"] = str(data.get("description") or "")
        count = 0
        sections = data.get("sections") if isinstance(data, dict) else None
        for section in sections or []:
            if isinstance(section, dict):
                count += len(section.get("items") or section.get("rules") or [])
        entry["count"] = count
        entries.append(entry)
    return entries, []


def cmd_rules_show(args: argparse.Namespace) -> tuple[Any, list]:
    path = RULES_DIR / f"{args.rule_id}.yaml"
    if not path.is_file():
        raise CliError(
            "E_USAGE", f"规则不存在：{args.rule_id}", hint="先看 toxlib rules list"
        )
    text = path.read_text(encoding="utf-8")
    document: Any = None
    try:
        document = reference_docs._normalize_document(path, miniyaml.safe_load(text))
    except ValueError:
        document = None
    return (
        {"id": args.rule_id, "file": path.name, "document": document, "text": text},
        [],
    )


# --------------------------------------------------------------------------- #
# assay（检测项注册表，只查；P6 运行期加载插件后的枚举入口）
# --------------------------------------------------------------------------- #
def cmd_assay_list(args: argparse.Namespace) -> tuple[Any, list]:
    """列出当前注册表里的检测项：key、显示名、能力位、目的归属。

    每调用一次都重新读注册表，所以运行期注册（P6 插件）后立即能看到。
    """
    ensure_builtin_assays()
    entries: list[dict[str, Any]] = []
    for key in registered_assays():
        spec = get_assay(key)
        capabilities = spec.capabilities
        entries.append(
            {
                "key": key,
                "display_name": spec.display_name,
                "capabilities": {
                    "countable": capabilities.countable,
                    "plate_annotatable": capabilities.plate_annotatable,
                    "goal_selectable": capabilities.goal_selectable,
                },
                "purposes": [
                    {"purpose": item.purpose, "required": item.required}
                    for item in spec.purposes
                ],
            }
        )
    return entries, []


def cmd_assay_types(args: argparse.Namespace) -> tuple[Any, list]:
    """按实验目的列出可选 / 必测指标（与 GUI 新建实验对话框同一份数据）。

    运行期读注册表派生，新注册的检测项自动出现；qPCR 单独追加。
    """
    allowed, required = purpose_assay_sets()
    entries = [
        {
            "purpose": purpose,
            "allowed": list(allowed.get(purpose, [])),
            "required": list(required.get(purpose, [])),
        }
        for purpose in purposes()
    ]
    return entries, []


# --------------------------------------------------------------------------- #
# plugin（插件：安装 / 列表 / 启停；装卸 = 重启生效）
# --------------------------------------------------------------------------- #
def cmd_plugin_install(args: argparse.Namespace) -> tuple[Any, list]:
    """从 zip 安装插件；写入清单后**重启进程才加载**。"""
    record = install_zip(args.zip)
    return record, [_warn("W_RESTART_REQUIRED", "已安装；重启后加载生效")]


def cmd_plugin_list(args: argparse.Namespace) -> tuple[Any, list]:
    """已安装插件（磁盘现状 + 启停 + 上次加载失败原因）。"""
    return {"plugins": plugin_records()}, []


def cmd_plugin_enable(args: argparse.Namespace) -> tuple[Any, list]:
    return set_enabled(args.plugin_id, True), [
        _warn("W_RESTART_REQUIRED", "已启用；重启后生效")
    ]


def cmd_plugin_disable(args: argparse.Namespace) -> tuple[Any, list]:
    return set_enabled(args.plugin_id, False), [
        _warn("W_RESTART_REQUIRED", "已停用；重启后生效")
    ]


def cmd_plugin_registrations(args: argparse.Namespace) -> tuple[Any, list]:
    """列出所有可替换注册表与当前生效 / 候选 / 冲突（b-987）。

    与 ``GET /api/registrations`` 同一份数据；内置注册在读取前补一次（分析是懒
    注册），这样 ``figure_renderer`` 的默认实现也会出现。
    """
    from adapters.ui.server import _get_registrations

    return _get_registrations()


def _parse_analysis_params(entries: list[str]) -> dict[str, Any]:
    """``--param K=V``（可重复）→ dict；值能按 JSON 解析就按 JSON。"""
    params: dict[str, Any] = {}
    for spec in entries or []:
        key, sep, raw = str(spec).partition("=")
        key = key.strip()
        if not sep or not key:
            raise CliError(
                "E_USAGE",
                f"--param 需要 KEY=VALUE，收到 {spec!r}",
                hint="例：--param test=welch --param alpha=0.01",
            )
        params[key] = _dotted_value(raw)
    return params


# --------------------------------------------------------------------------- #
# 与 GUI 共用的写操作（b-655）
#
# 设计写回 / 板重命名 / 移板 / 设置保存 / 插件操作这五个动词**直接调用
# ``adapters.ui.server`` 里的既有实现**，不复制一份：
# ``adapters.ui.server`` 导入耗时约 0.27s（独立进程实测），CLI 自身导入约 0.25s，
# 且两者共享绝大多数 core / storage 导入，增量代价 < 0.1s；把 5 个函数连同
# ``_write_session`` / ``_find_experiment`` / ``_raise_if_invalid`` 等 8 个 helper
# 迁到新模块要多搬 ~200 行并让 GUI 改调用点，收益只有省下这点导入。所以这里
# **懒 import**（命令真正执行时才加载），仅这一条依赖方向：CLI → UI 后端。
# --------------------------------------------------------------------------- #
def _shared_write(fn: Any, payload: dict[str, Any], **kwargs: Any) -> tuple[Any, list]:
    """调用 UI 后端的写实现，把 ``ApiError`` 翻成 CLI 错误码。"""
    from adapters.ui.server import ApiError

    try:
        return fn(payload, **kwargs)
    except ApiError as exc:
        raise CliError(
            exc.code, exc.message, hint=exc.hint, details=exc.details
        ) from None


def _read_payload_arg(args: argparse.Namespace, what: str) -> dict[str, Any]:
    """``--payload FILE`` 或 ``--value JSON`` 读一个 JSON 对象（都不给 → ``{}``）。"""
    path = getattr(args, "payload", None)
    inline = getattr(args, "value", None)
    if path and inline:
        raise CliError("E_USAGE", f"{what}不能同时给 --payload 与 --value")
    if path:
        try:
            raw = Path(path).read_text(encoding="utf-8")
        except OSError as exc:
            raise CliError("E_IO", f"读不了 {path}：{exc}", exit_code=2) from None
        except UnicodeDecodeError as exc:
            raise CliError("E_SCHEMA_INVALID", f"{path} 不是 UTF-8：{exc}") from None
        source = path
    elif inline:
        raw = inline
        source = "--value"
    else:
        return {}
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise CliError("E_SCHEMA_INVALID", f"{source} 不是合法 JSON：{exc}") from None
    if not isinstance(payload, dict):
        raise CliError("E_SCHEMA_INVALID", f"{what}必须是 JSON 对象")
    return payload


def _dotted_value(raw: str) -> Any:
    """``--set k=v`` 的 v：能按 JSON 解析就按 JSON（数字 / 布尔 / 数组），否则当字符串。"""
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw


def _apply_dotted(payload: dict[str, Any], spec: str) -> None:
    """把 ``SECTION.KEY=VALUE``（可多级）写进 ``payload``。"""
    key_path, sep, raw = spec.partition("=")
    parts = [part for part in key_path.split(".") if part]
    if not sep or len(parts) < 2:
        raise CliError(
            "E_USAGE",
            f"--set 需要 SECTION.KEY=VALUE，收到 {spec!r}",
            hint="例：--set server.port=9000 或 --set general.design_undo_limit=4",
        )
    node = payload
    for part in parts[:-1]:
        child = node.get(part)
        if not isinstance(child, dict):
            child = {}
            node[part] = child
        node = child
    node[parts[-1]] = _dotted_value(raw)


def cmd_experiment_design_set(args: argparse.Namespace) -> tuple[Any, list]:
    """写回实验设计：组列表（``--value`` JSON）或按处理数同步（``--treatnum``）。"""
    from adapters.ui.server import design_write

    root = _resolve_root(getattr(args, "project", None))
    payload = _read_payload_arg(args, "设计 payload")
    payload["path"] = str(root)
    payload["exp"] = args.exp_id
    for flag, key in (("treatnum", "treatnum"), ("biological", "biological"), ("technical", "technical")):
        value = getattr(args, flag, None)
        if value is not None:
            payload[key] = value
    return _shared_write(
        design_write, payload, dry_run=bool(getattr(args, "dry_run", False))
    )


def cmd_plate_rename(args: argparse.Namespace) -> tuple[Any, list]:
    from adapters.ui.server import plate_rename

    root = _resolve_root(getattr(args, "project", None))
    return _shared_write(
        plate_rename,
        {"path": str(root), "plate": args.plate_id, "name": args.name},
        dry_run=bool(getattr(args, "dry_run", False)),
    )


def cmd_plate_detach(args: argparse.Namespace) -> tuple[Any, list]:
    from adapters.ui.server import plate_detach

    root = _resolve_root(getattr(args, "project", None))
    return _shared_write(
        plate_detach,
        {"path": str(root), "exp": args.exp_id, "plate": args.plate_id},
        dry_run=bool(getattr(args, "dry_run", False)),
    )


def cmd_settings_set(args: argparse.Namespace) -> tuple[Any, list]:
    """保存设置：``--value`` JSON（按节合并）或 ``--set SECTION.KEY=VALUE`` 重复。"""
    from adapters.ui.server import settings_save

    payload = _read_payload_arg(args, "设置 payload")
    for spec in getattr(args, "set_values", None) or []:
        _apply_dotted(payload, spec)
    if not payload:
        raise CliError(
            "E_USAGE",
            "没有要写入的设置",
            hint="用 --value '{\"server\":{\"port\":9000}}' 或 --set server.port=9000",
        )
    return _shared_write(
        settings_save, payload, dry_run=bool(getattr(args, "dry_run", False))
    )


def cmd_plugin_action(args: argparse.Namespace) -> tuple[Any, list]:
    """调用插件注册的 action（宿主不认识具体工具，处理器由插件提供）。"""
    from adapters.ui.server import _post_plugin_action

    payload = _read_payload_arg(args, "插件操作 payload")
    return _shared_write(
        _post_plugin_action, {"action": args.action_id, "payload": payload}
    )


def _require_loaded_plugin(plugin_id: str, what: str) -> None:
    """CLI 薄包装先确认插件已启用且已加载；否则给可读错误而不是「未知动作」。"""
    from adapters.plugins import loaded_plugin_ids, plugin_records

    records = {record.get("plugin_id"): record for record in plugin_records()}
    record = records.get(plugin_id)
    if record is None:
        raise CliError(
            "E_PLUGIN",
            f"{what} 需要内置插件 {plugin_id!r}（当前未安装/未发现）",
            hint=f"确认插件目录 plugins/{plugin_id}/ 存在并重启",
        )
    if not record.get("enabled") or plugin_id not in loaded_plugin_ids():
        reason = record.get("error") or record.get("manifest_error") or ""
        extra = f"（{reason}）" if reason else ""
        raise CliError(
            "E_PLUGIN",
            f"{what} 需要插件 {plugin_id!r}，但它未启用或未加载{extra}",
            hint=f"运行 toxlib plugin enable {plugin_id} 并重启界面/进程后重试",
        )


def cmd_ui_state(args: argparse.Namespace) -> tuple[Any, list]:
    """读取当前 / 多窗口 UI 状态 JSON（经 ui-inspector 插件动作）。"""
    _require_loaded_plugin("ui-inspector", "ui state")
    from adapters.ui.server import _post_plugin_action

    payload: dict[str, Any] = {"op": "state"}
    window = getattr(args, "window_id", None)
    if window:
        payload["window"] = str(window)
    if getattr(args, "all_windows", False):
        payload["all"] = True
    return _shared_write(
        _post_plugin_action,
        {"action": "ui-inspector.state", "payload": payload},
    )


def cmd_ui_screenshot(args: argparse.Namespace) -> tuple[Any, list]:
    """截取 toxlib 窗口 PNG 到 --out（经 ui-inspector 插件动作；显式触发、不自动上传）。"""
    _require_loaded_plugin("ui-inspector", "ui screenshot")
    from adapters.ui.server import _post_plugin_action

    out = getattr(args, "out", None)
    if not out:
        raise CliError(
            "E_USAGE",
            "ui screenshot 需要 --out PATH",
            hint="例：toxlib ui screenshot --out D:/tmp/shot.png --json",
        )
    method = str(getattr(args, "method", None) or "auto")
    payload: dict[str, Any] = {
        "op": "screenshot",
        "out": str(out),
        "method": method,
    }
    window = getattr(args, "window_id", None)
    if window:
        payload["window"] = str(window)
    url = getattr(args, "url", None)
    if url:
        payload["url"] = str(url)
    project = getattr(args, "project", None)
    if project:
        payload["project"] = str(project)
    return _shared_write(
        _post_plugin_action,
        {"action": "ui-inspector.screenshot", "payload": payload},
    )


def _agent_action(action_id: str, payload: dict[str, Any], what: str) -> tuple[Any, list]:
    """``agent`` 组薄包装：经 agent-panel 插件动作（不起 HTTP、不直接 import 插件内部）。"""
    _require_loaded_plugin("agent-panel", what)
    from adapters.ui.server import _post_plugin_action

    return _shared_write(
        _post_plugin_action, {"action": action_id, "payload": payload}
    )


def cmd_agent_probe(args: argparse.Namespace) -> tuple[Any, list]:
    """重新探测本机环境（等价 GET state?fresh=1 的环境部分，经 agent-panel.env.probe）。"""
    payload = {"fresh": bool(getattr(args, "fresh", True))}
    return _agent_action("agent-panel.env.probe", payload, "agent probe")


def cmd_agent_updates(args: argparse.Namespace) -> tuple[Any, list]:
    """检查更新（等价 GET updates，经 agent-panel.env.updates）。"""
    payload = {"refresh": bool(getattr(args, "refresh", False))}
    return _agent_action("agent-panel.env.updates", payload, "agent updates")


def cmd_agent_plan(args: argparse.Namespace) -> tuple[Any, list]:
    """生成安装 / 升级计划（等价 POST install/plan，经 agent-panel.env.plan）。"""
    payload: dict[str, Any] = {
        "target": str(args.target),
        "action": str(getattr(args, "action", None) or "install"),
    }
    source_id = getattr(args, "source_id", None)
    if source_id:
        payload["sourceId"] = str(source_id)
    version = getattr(args, "version", None)
    if version:
        payload["version"] = str(version)
    return _agent_action("agent-panel.env.plan", payload, "agent plan")


def cmd_agent_start(args: argparse.Namespace) -> tuple[Any, list]:
    """按已生成计划确认并启动任务（同步执行到终态，经 agent-panel.env.start）。"""
    payload = {
        "planId": str(args.plan_id),
        "confirmToken": str(args.confirm_token),
    }
    return _agent_action("agent-panel.env.start", payload, "agent start")


def cmd_agent_cancel(args: argparse.Namespace) -> tuple[Any, list]:
    """请求取消安装任务（等价 POST install/cancel，经 agent-panel.env.cancel）。"""
    return _agent_action(
        "agent-panel.env.cancel", {"jobId": str(args.job_id)}, "agent cancel"
    )


def cmd_agent_job(args: argparse.Namespace) -> tuple[Any, list]:
    """查看安装任务状态（等价 GET install/job，经 agent-panel.env.job）。"""
    return _agent_action(
        "agent-panel.env.job", {"jobId": str(args.job_id)}, "agent job"
    )


def cmd_agent_upgrade_all(args: argparse.Namespace) -> tuple[Any, list]:
    """全部升级：按依赖顺序为可升级目标生成计划；--execute 串行同步执行。"""
    payload: dict[str, Any] = {
        "refresh": bool(getattr(args, "refresh", True)),
        "execute": bool(getattr(args, "execute", False)),
    }
    targets = getattr(args, "targets", None)
    if targets:
        payload["targets"] = [str(item) for item in targets]
    return _agent_action("agent-panel.env.upgrade-all", payload, "agent upgrade-all")


def cmd_agent_enable(args: argparse.Namespace) -> tuple[Any, list]:
    """打开 provider 显示开关（等价 POST settings providers.<p>.enabled=true）。"""
    payload = {"provider": str(args.provider), "enabled": True}
    return _agent_action("agent-panel.env.set-enabled", payload, "agent enable")


def cmd_agent_disable(args: argparse.Namespace) -> tuple[Any, list]:
    """关闭 provider 显示开关（等价 POST settings providers.<p>.enabled=false）。"""
    payload = {"provider": str(args.provider), "enabled": False}
    return _agent_action("agent-panel.env.set-enabled", payload, "agent disable")


# --------------------------------------------------------------------------- #
# b-969：UI→CLI 对等补齐
#
# 数据写操作一律复用 ``adapters.ui.server`` 里的既有实现（与 b-655 的五个动词
# 同一依赖方向：CLI → UI 后端，懒 import），不在 CLI 里复制业务逻辑。
# 插件 / 分析类命令走既有插件通道或 core 注册表，不硬编码原生后端。
# --------------------------------------------------------------------------- #
def _reject_dry_run(args: argparse.Namespace, command: str) -> None:
    """没有预览实现的写命令遇到 ``--dry-run`` 直接拒绝，不能静默照写。"""
    if getattr(args, "dry_run", False):
        raise CliError(
            "E_USAGE",
            f"{command} 不支持 --dry-run",
            hint="该命令没有预览实现；先执行，需要回退用对应的 undo / 修订命令",
        )


def _read_json_arg(raw: str, what: str) -> Any:
    """``--variables`` / ``--formulas``：文件路径或内联 JSON（数组 / 对象）。"""
    text = raw
    candidate = Path(raw).expanduser()
    if candidate.is_file():
        try:
            text = candidate.read_text(encoding="utf-8")
        except OSError as exc:
            raise CliError("E_IO", f"读不了 {raw}：{exc}", exit_code=2) from None
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise CliError("E_SCHEMA_INVALID", f"{what}不是合法 JSON：{exc}") from None


def cmd_experiment_rename(args: argparse.Namespace) -> tuple[Any, list]:
    """改实验的人读标题；``exp_id`` 与文件名不变，同时更新项目索引。"""
    _reject_dry_run(args, "experiment rename")
    from adapters.ui.server import experiment_rename

    root = _resolve_root(getattr(args, "project", None))
    return _shared_write(
        experiment_rename,
        {"path": str(root), "exp": args.exp_id, "title": args.title},
    )


def cmd_experiment_design_undo(args: argparse.Namespace) -> tuple[Any, list]:
    """设计撤销 / 重做；``--dry-run`` 只预览能否回退。"""
    from adapters.ui.server import design_undo

    root = _resolve_root(getattr(args, "project", None))
    return _shared_write(
        design_undo,
        {
            "path": str(root),
            "exp": args.exp_id,
            "mode": args.mode,
            "apply": not bool(getattr(args, "dry_run", False)),
        },
    )


def cmd_plate_unassign(args: argparse.Namespace) -> tuple[Any, list]:
    """把孔移出组；组因此变空则删组（复用 place ``_detach`` 语义）。"""
    _reject_dry_run(args, "plate unassign")
    from adapters.ui.server import plate_unassign

    root = _resolve_root(getattr(args, "project", None))
    return _shared_write(
        plate_unassign,
        {
            "path": str(root),
            "plate": args.plate_id,
            "wells": args.wells,
            "exp": getattr(args, "exp_id", None),
        },
    )


def cmd_plate_generate_group(args: argparse.Namespace) -> tuple[Any, list]:
    """按组别名 + 生物学 / 技术重复生成两层组（选区孔数 = bio × tech）。"""
    _reject_dry_run(args, "plate generate-group")
    from adapters.ui.server import plate_generate_group

    root = _resolve_root(getattr(args, "project", None))
    on_conflict = getattr(args, "on_conflict", "ask") or "ask"
    if on_conflict == "error":
        on_conflict = "ask"
    return _shared_write(
        plate_generate_group,
        {
            "path": str(root),
            "exp": args.exp_id,
            "plate": getattr(args, "plate_id", None),
            "group_id": args.group_id,
            "alias": args.alias,
            "bio_repeats": args.bio_repeats,
            "tech_repeats": args.tech_repeats,
            "wells": args.wells,
            "order": getattr(args, "order", None),
            "direction": getattr(args, "direction", None),
            "type": getattr(args, "group_type", None),
            "on_conflict": on_conflict,
        },
    )


def cmd_plate_batch_alias(args: argparse.Namespace) -> tuple[Any, list]:
    """批量改组别前缀；每组必须带完整 wells（服务端整批校验后一次写盘）。"""
    _reject_dry_run(args, "plate batch-alias")
    from adapters.ui.server import plate_batch_alias

    root = _resolve_root(getattr(args, "project", None))
    payload = _read_payload_arg(args, "批量改组 payload")
    payload["path"] = str(root)
    payload["exp"] = args.exp_id
    if getattr(args, "plate_id", None):
        payload["plate"] = args.plate_id
    return _shared_write(plate_batch_alias, payload)


def cmd_plate_sync_design(args: argparse.Namespace) -> tuple[Any, list]:
    """把板组同步为当前实验设计（清空板组后按设计组 auto_fill）。"""
    _reject_dry_run(args, "plate sync-design")
    from adapters.ui.server import plate_sync_design

    root = _resolve_root(getattr(args, "project", None))
    return _shared_write(
        plate_sync_design,
        {
            "path": str(root),
            "exp": args.exp_id,
            "plate": getattr(args, "plate_id", None),
        },
    )


def cmd_plate_undo(args: argparse.Namespace) -> tuple[Any, list]:
    """板级撤销 / 重做；``record`` 在写前压栈，``undo/redo`` 可先预览。"""
    from adapters.ui.server import plate_undo

    # b-981：record 是纯写操作（写 .toxlocal/undo-plate/），没有预览实现——
    # 旧代码只给 undo/redo 传 apply=False，record + --dry-run 会静默写盘。
    # 这里直接拒绝，dry-run 一律零写盘（与其它无预览写命令同口径）。
    if args.mode == "record":
        _reject_dry_run(args, "plate undo --mode record")
    root = _resolve_root(getattr(args, "project", None))
    payload = {
        "path": str(root),
        "plate": args.plate_id,
        "exp": getattr(args, "exp_id", None),
        "mode": args.mode,
    }
    if args.mode != "record":
        payload["apply"] = not bool(getattr(args, "dry_run", False))
    return _shared_write(plate_undo, payload)


def cmd_reagent_update(args: argparse.Namespace) -> tuple[Any, list]:
    """编辑项目层试剂；省略的字段沿用原值，旧值写进 ``revisions[]``。"""
    _reject_dry_run(args, "reagent update")
    from adapters.ui.server import reagent_update

    reagent_id = str(getattr(args, "id", "") or "").strip()
    if not reagent_id:
        raise CliError("E_USAGE", "缺少试剂编号")
    reason = str(getattr(args, "reason", "") or "").strip()
    if not reason:
        raise CliError(
            "E_USAGE",
            "修改试剂必须给 --reason",
            hint="ALCOA：任何编辑都要注明日期与理由",
        )
    root = _resolve_root(getattr(args, "project", None))
    existing = _reagent_repository(root).get(reagent_id)
    if existing is None:
        raise CliError(
            "E_NOT_FOUND",
            f"试剂不存在：{reagent_id}",
            hint="先用 reagent list 查项目层现有条目",
        )
    old_solvent = (
        existing.solvent
        if isinstance(existing.solvent, dict)
        else {"name": str(existing.solvent or "")}
    )
    payload: dict[str, Any] = {
        "path": str(root),
        "id": reagent_id,
        "reason": reason,
        "kind": getattr(args, "kind", None) or existing.reagent_type,
        "conc": (
            existing.target_conc
            if getattr(args, "conc", None) is None
            else args.conc
        ),
        "unit": getattr(args, "unit", None) or existing.target_unit,
        "solvent": getattr(args, "solvent", None) or old_solvent.get("name") or "",
        "volume_ml": (
            existing.volume_ml
            if getattr(args, "volume_ml", None) is None
            else args.volume_ml
        ),
        "batch": (
            existing.batch if getattr(args, "batch", None) is None else args.batch
        ),
        "prepared_on": getattr(args, "prepared_on", None) or existing.prepared_on,
        "expires_on": (
            existing.expires_on
            if getattr(args, "expires_on", None) is None
            else args.expires_on
        ),
        "entity_id": (
            existing.entity_id
            if getattr(args, "entity_id", None) is None
            else args.entity_id
        ),
    }
    # 助溶剂浓度：用户没提就沿用原值的键（不写会清空；server b-885 只认缺键）。
    if getattr(args, "solvent_conc", None) is not None:
        payload["solvent_conc"] = args.solvent_conc
    elif old_solvent.get("concentration") is not None:
        payload["solvent_conc"] = old_solvent["concentration"]
    if getattr(args, "solvent_unit", None):
        payload["solvent_unit"] = args.solvent_unit
    elif old_solvent.get("unit"):
        payload["solvent_unit"] = old_solvent["unit"]
    return _shared_write(reagent_update, payload)


def cmd_solution_publish(args: argparse.Namespace) -> tuple[Any, list]:
    """计算并落一份配制产物（``baselines/<record_id>/``，不写试剂库）。"""
    _reject_dry_run(args, "solution publish")
    from adapters.ui.server import solution_publish

    root = _resolve_root(getattr(args, "project", None))
    solvent = str(getattr(args, "solvent", "") or "").strip() or None
    cosolvent = str(getattr(args, "cosolvent", "") or "").strip() or None
    payload: dict[str, Any] = {
        "path": str(root),
        "conc": args.conc,
        "unit": args.unit,
        "volume_ml": args.volume_ml,
        "solute_state": args.solute_state,
        "mw": getattr(args, "mw", None),
        "density": getattr(args, "density", None),
        "solvent_density": getattr(args, "solvent_density", None),
        "purity": getattr(args, "purity", 100.0),
        "solvent_name": solvent,
        "solvent_source": "manual" if solvent else None,
        "cosolvent_name": cosolvent,
        "cosolvent_source": "manual" if cosolvent else None,
        "cosolvent_pct": getattr(args, "cosolvent_pct", None),
    }
    return _shared_write(solution_publish, payload)


def cmd_compound_archive(args: argparse.Namespace) -> tuple[Any, list]:
    """归档 / 取消归档实体（软删除，只改 archived 标志）。"""
    _reject_dry_run(args, "compound archive")
    from adapters.ui.server import entity_archive

    root = _resolve_root(getattr(args, "project", None))
    return _shared_write(
        entity_archive,
        {
            "path": str(root),
            "id": args.id,
            "archived": not bool(getattr(args, "unarchive", False)),
        },
    )


def cmd_record_preprocess(args: argparse.Namespace) -> tuple[Any, list]:
    """公式当场校验 + 派生预览（只读，不写记录目录）。"""
    from adapters.ui.server import experiment_record_preprocess

    payload: dict[str, Any] = {}
    record_id = str(getattr(args, "record", None) or "").strip()
    if record_id:
        root = _resolve_root(getattr(args, "project", None))
        payload["path"] = str(root)
        payload["record_id"] = record_id
    else:
        data = getattr(args, "data", None)
        if not data:
            raise CliError("E_USAGE", "需要 --record 或 --data", hint="二选一")
        payload["rows"] = _read_long_table(data)
    for flag, key in (("variables", "variables"), ("formulas", "formulas")):
        raw = getattr(args, flag, None)
        if raw:
            payload[key] = _read_json_arg(raw, f"--{flag} ")
    return _shared_write(experiment_record_preprocess, payload)


def cmd_analysis_table(args: argparse.Namespace) -> tuple[Any, list]:
    """把记录投成分析数据表（实测 / 派生各一张；表型不可用不报错）。"""
    from adapters.ui.server import analysis_table

    root = _resolve_root(getattr(args, "project", None))
    return _shared_write(
        analysis_table,
        {
            "path": str(root),
            "record_ids": list(getattr(args, "records", None) or []),
            "exp": getattr(args, "exp_id", None),
            "shape": getattr(args, "shape", None),
            "series": getattr(args, "series", None),
        },
    )


def cmd_analysis_methods(args: argparse.Namespace) -> tuple[Any, list]:
    """可用分析后端清单（读 core 注册表；已加载插件注册的后端同样出现）。"""
    from adapters.ui.server import analysis_methods_endpoint

    return analysis_methods_endpoint()


#: 分析导出经通用插件动作通道（宿主只认 action id，不认具体格式）。
_ANALYSIS_EXPORT_ACTION = "analysis-toolkit.export"


def _analysis_export_rows(root: Path, record_ids: list[str]) -> list[dict]:
    """按记录取长表行（与界面插件 ``loadRows`` 同一来源：``/api/record`` 的 ``rows``）。"""
    from adapters.ui.server import ApiError, experiment_record

    rows: list[dict] = []
    for record_id in record_ids:
        try:
            data, _warnings = experiment_record(str(root), record_id)
        except ApiError as exc:
            raise CliError(
                exc.code, exc.message, hint=exc.hint, details=exc.details
            ) from None
        rows.extend(list(data.get("rows") or []))
    return rows


def _analysis_export_out_targets(result: dict, out: str) -> tuple[list[tuple[Path, Path]], Path]:
    """``--out`` → [(源文件, 目标文件)] 与用于回显的 out 值（不写盘）。"""
    files = result.get("files")
    if isinstance(files, list) and files:
        sources = [Path(str(item["absolute_path"])) for item in files if isinstance(item, dict)]
    else:
        sources = [Path(str(result["absolute_path"]))]
    sources = [item for item in sources if str(item)]
    if not sources:
        raise CliError("E_UNEXPECTED", "插件导出未返回产物路径")
    raw_out = str(out)
    out_path = Path(raw_out).expanduser()
    wants_dir = raw_out.endswith(("/", "\\")) or out_path.is_dir()
    if len(sources) == 1 and not wants_dir:
        target = out_path if out_path.suffix else out_path.with_suffix(sources[0].suffix)
        return ([(sources[0], target)], target)
    if out_path.exists() and not out_path.is_dir():
        raise CliError(
            "E_USAGE",
            f"多张图导出时 --out 必须是目录：{out}",
            hint="给一个目录路径（如 --out figures/）",
        )
    if len(sources) > 1 and not wants_dir and out_path.suffix:
        raise CliError(
            "E_USAGE",
            f"多张图导出时 --out 必须是目录：{out}",
            hint="给一个目录路径（如 --out figures/）",
        )
    return ([(source, out_path / source.name) for source in sources], out_path)


def cmd_analysis_export(args: argparse.Namespace) -> tuple[Any, list]:
    """导出分析数据表或已落盘图（复用 analysis-toolkit 插件导出动作）。

    插件先把产物写入项目内 ``--directory``（默认 ``assets/exports``）并写同名
    ``.json`` 旁注；本命令不复制插件逻辑，只负责拼契约 payload、调用
    ``_post_plugin_action``，并在给了 ``--out`` 时把主产物安全复制到指定路径
    （旁注留在项目内导出目录）。``--dry-run`` 没有预览实现，直接拒绝。
    """
    _reject_dry_run(args, "analysis export")
    fmt = str(getattr(args, "format", None) or "").strip().lower()
    if not fmt:
        raise CliError(
            "E_USAGE",
            "analysis export 需要 --format",
            hint="可用格式由 analysis-toolkit 导出插件校验（不支持的值会列出可用清单）",
        )
    root = _resolve_root(getattr(args, "project", None))
    analysis_id = str(getattr(args, "analysis_id", None) or "").strip() or None
    exp = getattr(args, "exp", None) or None
    record_ids = [
        str(item).strip()
        for item in (getattr(args, "records", None) or [])
        if str(item).strip()
    ]
    if analysis_id:
        from adapters.analysis.storage import (
            AnalysisNotFoundError,
            AnalysisStorageError,
            read_manifest,
        )

        try:
            manifest = read_manifest(root, analysis_id)
        except AnalysisNotFoundError:
            raise CliError("E_NOT_FOUND", f"找不到这次分析：{analysis_id}") from None
        except (AnalysisStorageError, ValueError) as exc:
            raise CliError("E_USAGE", str(exc)) from None
        record_ids = [str(item) for item in (manifest.get("record_ids") or [])]
        if not exp:
            exp = manifest.get("experiment") or None

    rows_file = getattr(args, "rows_file", None)
    rows: list[dict] = []
    if rows_file:
        source = Path(str(rows_file)).expanduser()
        if not source.is_file():
            raise CliError("E_IO", f"--rows 文件不存在：{rows_file}", exit_code=2)
        try:
            loaded = json.loads(source.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise CliError("E_SCHEMA_INVALID", f"--rows 不是合法 JSON：{exc}") from None
        if isinstance(loaded, dict):
            loaded = loaded.get("rows")
        if not isinstance(loaded, list):
            raise CliError("E_SCHEMA_INVALID", "--rows 需要长表行 JSON 数组")
        rows = [item for item in loaded if isinstance(item, dict)]
    elif fmt != "svg" and record_ids:
        rows = _analysis_export_rows(root, record_ids)

    if fmt != "svg" and not rows:
        if not rows_file and not record_ids and not analysis_id:
            raise CliError(
                "E_USAGE",
                "没有可导出的数据行",
                hint="给 --analysis-id、--record ID 或 --rows FILE",
            )
        raise CliError(
            "E_USAGE",
            "没有可导出的数据行：选中的记录没有长表行",
            hint="换有数据行的记录，或用 --rows FILE 直接给长表行",
        )

    directory = str(getattr(args, "directory", None) or "").strip()
    if directory:
        normalized = directory.replace("\\", "/")
        if Path(directory).is_absolute() or ":" in normalized.split("/")[0] or normalized.startswith("/"):
            raise CliError(
                "E_USAGE",
                "导出目录必须是项目内相对路径（如 assets/exports）",
            )

    out = getattr(args, "out", None)
    if out == "-":
        raise CliError("E_USAGE", "analysis export 的 --out 需要文件或目录路径（不支持 -）")

    payload: dict[str, Any] = {
        "path": str(root),
        "exp": exp,
        "record_ids": record_ids,
        "shape": getattr(args, "shape", None) or "wide",
        "series": getattr(args, "series", None) or "",
        "rows": rows,
        "format": fmt,
        "directory": directory or "assets/exports",
        "analysis_id": analysis_id,
    }
    if getattr(args, "title", None):
        payload["title"] = args.title

    from adapters.ui.server import _post_plugin_action

    result, warnings = _shared_write(
        _post_plugin_action, {"action": _ANALYSIS_EXPORT_ACTION, "payload": payload}
    )
    if not out:
        return result, warnings

    pairs, out_label = _analysis_export_out_targets(result, out)
    force = bool(getattr(args, "force", False))
    for _source, target in pairs:
        if target.exists() and not force:
            raise CliError(
                "E_OUTPUT_EXISTS", f"输出已存在：{target}", hint="加 --force 覆盖"
            )
    copied = 0
    for source, target in pairs:
        blob = source.read_bytes()
        write_atomic(target, blob)
        copied += len(blob)
    data = dict(result)
    data["out"] = str(out_label)
    data["out_files"] = [str(target) for _source, target in pairs]
    data["copied_bytes"] = copied
    return data, warnings


# --------------------------------------------------------------------------- #
# feedback（本机反馈：复用 adapters.ui.server 的既有实现，不起 HTTP 服务）
# --------------------------------------------------------------------------- #
_FEEDBACK_MIME_BY_SUFFIX = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
}


def _api_call(fn: Any, *args: Any, **kwargs: Any) -> Any:
    """调用 UI 后端的纯函数（不经 HTTP），把 ``ApiError`` 翻成 CLI 错误码。"""
    from adapters.ui.server import ApiError

    try:
        return fn(*args, **kwargs)
    except ApiError as exc:
        raise CliError(
            exc.code, exc.message, hint=exc.hint, details=exc.details
        ) from None


def _feedback_context(raw: Optional[str], view: Optional[str]) -> dict:
    context: dict[str, Any] = {}
    if raw:
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            candidate = Path(raw).expanduser()
            if not candidate.is_file():
                raise CliError(
                    "E_SCHEMA_INVALID",
                    "context 不是合法 JSON，也不是存在的文件",
                    hint="传内联 JSON 对象（'{\"view\":\"main\"}'）或 JSON 文件路径",
                ) from None
            try:
                parsed = json.loads(candidate.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise CliError("E_SCHEMA_INVALID", f"context 文件不是合法 JSON：{exc}") from None
        if not isinstance(parsed, dict):
            raise CliError("E_SCHEMA_INVALID", "context 必须是 JSON 对象")
        context = dict(parsed)
    if view is not None:
        context["view"] = str(view)
    return context


def _feedback_screenshots(paths: list[str]) -> list[dict[str, str]]:
    """截图路径 → ``[{type, data}]``（base64；大小 / 类型再交后端同源校验）。"""
    from adapters.storage.dir_manifest.photos import MAX_PHOTO_BYTES

    shots: list[dict[str, str]] = []
    for index, raw in enumerate(paths, start=1):
        source = Path(str(raw)).expanduser()
        if not source.is_file():
            raise CliError("E_IO", f"第 {index} 张截图不存在：{raw}", exit_code=2)
        mime = _FEEDBACK_MIME_BY_SUFFIX.get(source.suffix.lower())
        if mime is None:
            raise CliError(
                "E_FEEDBACK_IMAGE",
                f"第 {index} 张截图类型不支持：{source.name}",
                hint="只支持 PNG / JPEG / WebP / BMP",
            )
        try:
            blob = source.read_bytes()
        except OSError as exc:
            raise CliError("E_IO", f"读不了截图 {raw}：{exc}", exit_code=2) from None
        if not blob:
            raise CliError("E_FEEDBACK_IMAGE", f"第 {index} 张截图是空的")
        if len(blob) > MAX_PHOTO_BYTES:
            raise CliError("E_FEEDBACK_IMAGE", f"第 {index} 张截图超过 20 MB")
        shots.append({"type": mime, "data": base64.b64encode(blob).decode("ascii")})
    return shots


def cmd_feedback_submit(args: argparse.Namespace) -> tuple[Any, list]:
    """保存一条反馈（``<state_home>/feedback/<stamp>/``；与界面 feedback_submit 同源）。"""
    _reject_dry_run(args, "feedback submit")
    from adapters.ui.server import feedback_submit

    payload = {
        "description": args.description,
        "screenshots": _feedback_screenshots(list(getattr(args, "screenshot", None) or [])),
        "context": _feedback_context(
            getattr(args, "context", None), getattr(args, "view", None)
        ),
    }
    return _shared_write(feedback_submit, payload)


def cmd_feedback_list(args: argparse.Namespace) -> tuple[Any, list]:
    from adapters.ui.server import feedback_list

    data, warnings = _api_call(feedback_list, {})
    if not _json_mode(args):
        items = data.get("items") or []
        if not items:
            print("没有反馈记录。")
        else:
            lines = []
            for item in items:
                mark = "已解决" if item.get("resolved") else "未解决"
                lines.append(
                    f"{item.get('id')}  {item.get('created_at')}  [{mark}]  "
                    f"{item.get('screenshot_count')} 张截图  "
                    f"{item.get('view') or '—'}  {item.get('description')}"
                )
            print("\n".join(lines))
        args._printed = True
    return data, warnings


def cmd_feedback_resolve(args: argparse.Namespace) -> tuple[Any, list]:
    _reject_dry_run(args, "feedback resolve")
    from adapters.ui.server import feedback_resolve

    payload = {
        "ids": list(getattr(args, "ids", None) or []),
        "resolved": not bool(getattr(args, "unresolve", False)),
    }
    return _shared_write(feedback_resolve, payload)


def cmd_feedback_export(args: argparse.Namespace) -> tuple[Any, list]:
    """把反馈打成 zip（``_feedback_zip`` 与浏览器下载 / 另存共用同一份逻辑）。"""
    from adapters.ui.server import _feedback_ids, _feedback_zip, feedback_list

    out = getattr(args, "out", None)
    if not out or out == "-":
        raise CliError(
            "E_USAGE",
            "feedback export 需要 --out PATH.zip",
            hint="给出 zip 输出文件路径",
        )
    raw_ids = getattr(args, "ids", None) or []
    ids = _feedback_ids(",".join(str(item) for item in raw_ids))
    if getattr(args, "all_items", False):
        if ids:
            raise CliError("E_USAGE", "--all 与 --ids 只能给一个")
        data, _warnings = _api_call(feedback_list, {})
        ids = [str(item.get("id")) for item in (data.get("items") or []) if item.get("id")]
        if not ids:
            raise CliError("E_USAGE", "没有可导出的反馈")
    elif not ids:
        raise CliError(
            "E_USAGE", "feedback export 需要 --ids ID[,ID...] 或 --all",
            hint="例：--ids 20261219T101500000000Z 或 --all",
        )
    body, filename = _api_call(_feedback_zip, ids)
    target = Path(out).expanduser()
    if target.exists() and not getattr(args, "force", False):
        raise CliError(
            "E_OUTPUT_EXISTS", f"输出已存在：{out}", hint="加 --force 覆盖"
        )
    data_out = {
        "ids": ids,
        "count": len(ids),
        "filename": filename,
        "out": str(target),
        "bytes": len(body),
    }
    if getattr(args, "dry_run", False):
        data_out["would_write"] = [str(target)]
        return data_out, []
    write_atomic(target, body)
    data_out["written"] = True
    return data_out, []


def cmd_plugin_uninstall(args: argparse.Namespace) -> tuple[Any, list]:
    """卸载用户层插件；内置 / 共享层只能停用（与 GUI 同一实现）。"""
    from adapters.ui.server import _post_plugin_uninstall

    return _shared_write(_post_plugin_uninstall, args.plugin_id)


def cmd_plugin_restart(args: argparse.Namespace) -> tuple[Any, list]:
    """显式重载插件清单并报告结果。

    CLI 没有长驻服务：每次调用本来就是新进程、启动时已 ``load_plugins``。
    这条命令把「重启后生效」的语义显式化，供脚本在启停后验证加载状态。
    """
    load_plugins()
    return (
        {
            "restarted": True,
            "loaded": sorted(loaded_plugin_ids()),
            "plugins": plugin_records(),
        },
        [],
    )


# --------------------------------------------------------------------------- #
# theme（风格包：列表 / 当前 / 切换 / 校验 / 安装 / 卸载；b-1493）
# --------------------------------------------------------------------------- #
def _theme_call(fn: Any, *args: Any, **kwargs: Any) -> Any:
    """调用 theme_store；把 ThemeError 翻成 CLI 错误信封。"""
    from adapters.ui.theme_store import ThemeError

    try:
        return fn(*args, **kwargs)
    except ThemeError as exc:
        raise CliError(exc.code, str(exc)) from None


def cmd_theme_list(args: argparse.Namespace) -> tuple[Any, list]:
    from adapters.ui import theme_store

    return theme_store.theme_api(), []


def cmd_theme_current(args: argparse.Namespace) -> tuple[Any, list]:
    from adapters.ui import theme_store

    return theme_store.theme_state(), []


def cmd_theme_use(args: argparse.Namespace) -> tuple[Any, list]:
    from adapters.ui import theme_store

    payload: dict[str, Any] = {"theme": args.theme_id}
    if getattr(args, "appearance", None):
        payload["appearance"] = args.appearance
    if getattr(args, "dry_run", False):
        api = theme_store.theme_api()
        record = next((item for item in api["themes"] if item["id"] == args.theme_id), None)
        if record is None:
            raise CliError("E_THEME_NOT_FOUND", f"未找到主题 {args.theme_id!r}")
        if not record.get("valid"):
            raise CliError(
                "E_THEME_INVALID",
                f"主题 {args.theme_id!r} 无效：{record.get('manifest_error') or '校验失败'}",
            )
        if "appearance" in payload and payload["appearance"] not in theme_store.APPEARANCES:
            raise CliError(
                "E_THEME_INVALID",
                f"外观只能是 {' / '.join(theme_store.APPEARANCES)}",
            )
        return {"dry_run": True, **payload, "current": api["current"]}, []
    api = _theme_call(theme_store.apply_selection, payload)
    return (
        {
            "theme": api["current"],
            "requested": api["requested"],
            "appearance": api["appearance"],
            "applied": True,
        },
        [_warn("W_REFRESH_REQUIRED", "已切换主题；刷新界面或重新打开后生效")],
    )


def cmd_theme_validate(args: argparse.Namespace) -> tuple[Any, list]:
    from adapters.ui import theme_store

    return theme_store.validate_path(args.path), []


def cmd_theme_install(args: argparse.Namespace) -> tuple[Any, list]:
    from adapters.ui import theme_store

    if getattr(args, "dry_run", False):
        return _theme_call(theme_store.plan_install_zip, args.zip), []
    return _theme_call(theme_store.install_zip, args.zip), []


def cmd_theme_uninstall(args: argparse.Namespace) -> tuple[Any, list]:
    from adapters.ui import theme_store

    if getattr(args, "dry_run", False):
        records = {item["id"]: item for item in theme_store.theme_records()}
        record = records.get(args.theme_id)
        if record is None:
            raise CliError("E_THEME_NOT_FOUND", f"未找到主题 {args.theme_id!r}")
        if record.get("source") != "user":
            raise CliError("E_THEME_DENIED", "内置主题随软件分发，不能卸载")
        return {"dry_run": True, "theme": args.theme_id, "would_uninstall": True}, []
    return _theme_call(theme_store.uninstall_theme, args.theme_id), []



# --------------------------------------------------------------------------- #
# acute（急性毒性设计校验，b-431）
# --------------------------------------------------------------------------- #
def cmd_acute_check(args: argparse.Namespace) -> tuple[Any, list]:
    """对某个实验的设计跑 TG 202 参考判据；全部 warning、可覆盖。"""
    with _project_session(args, write=False) as (root, store):
        project = store.load()
        experiment, _entry, _path = _find_experiment(root, project, args.exp_id)
        design = experiment.design
        findings = check_design(
            design, not_applicable=_acute_not_applicable_rules()
        )
        data = {
            "exp_id": experiment.exp_id,
            "purpose": experiment.purpose or experiment.type,
            "phase": getattr(design, "effective_phase", None)
            if design is not None
            else "definitive",
            "calc_version": ACUTE_CALC_VERSION,
            "findings": [item.to_dict() for item in findings],
            "summary": summarize_acute(findings),
            "overrides": collect_overrides(design),
        }
        return data, []


# --------------------------------------------------------------------------- #
# 参数解析
# --------------------------------------------------------------------------- #
class _Parser(argparse.ArgumentParser):
    """参数错误统一翻成 ``E_USAGE``（退 1），不抛裸 SystemExit(2)。"""

    def error(self, message: str) -> None:  # type: ignore[override]
        raise CliError("E_USAGE", message, hint="见 toxlib --help")


def countable_assay_keys() -> tuple[str, ...]:
    """``--assay`` 可取的检测指标：注册表中 ``countable``，按注册顺序。"""
    ensure_builtin_assays()
    return tuple(assays_with(countable=True))


def _assay_arg(value: str) -> str:
    """``--assay`` 的取值校验（运行期读注册表，不用 import 时快照的 choices）。

    用自定义 ``type`` 而不是 ``choices=tuple(...)``：``choices`` 在
    ``build_parser()`` 时求值，P6 若在 parser 构建之后才加载插件就会漏掉新检测项；
    ``type`` 在 ``parse_args()`` 时校验，永远看到当前注册表。
    """
    allowed = countable_assay_keys()
    if value not in allowed:
        raise argparse.ArgumentTypeError(
            f"检测指标 {value!r} 不在 {list(allowed)} 内"
        )
    return value


#: 通用 ``--format`` 的默认取值（产物格式；``analysis export`` 的格式由插件定义，传 None 放开）。
_COMMON_FORMAT_CHOICES = ("json", "md", "html", "csv", "png")


def _add_common(
    parser: argparse.ArgumentParser,
    *,
    json_envelope: bool = True,
    format_choices: Optional[tuple[str, ...]] = _COMMON_FORMAT_CHOICES,
) -> None:
    parser.add_argument("--project", metavar="PATH", default=argparse.SUPPRESS)
    if json_envelope:
        parser.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    parser.add_argument("--out", metavar="PATH", default=argparse.SUPPRESS)
    parser.add_argument("--quiet", action="store_true", default=argparse.SUPPRESS)
    parser.add_argument("--dry-run", dest="dry_run", action="store_true", default=argparse.SUPPRESS)
    parser.add_argument("--force", action="store_true", default=argparse.SUPPRESS)
    if format_choices is None:
        # 格式清单由调用方（插件）定义：宿主不硬编码具体格式名。
        parser.add_argument(
            "--format", metavar="FORMAT", default=argparse.SUPPRESS,
            help="产物格式（可用值由插件校验，不支持的值会列出可用清单）",
        )
    else:
        parser.add_argument(
            "--format", choices=format_choices, default=argparse.SUPPRESS
        )


def _add_qpcr_spec_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--ref-genes", dest="ref_genes", default=None, metavar="GAPDH,RPL13",
        help="内参基因，逗号分隔；缺省用 core 默认值",
    )
    parser.add_argument(
        "--ref-agg", dest="ref_agg", default=None,
        help="内参聚合口径；缺省 ct_mean（不支持的取值报错退 1）",
    )
    parser.add_argument(
        "--tech-agg", dest="tech_agg", default=None,
        help="技术重复聚合口径；缺省 ct_then_dct（不支持的取值报错退 1）",
    )
    parser.add_argument(
        "--calibrator", default=None, metavar="GROUP",
        help="校准组标签；缺省取板对象里的 calibrator 标记",
    )


def _add_qpcr_raw_args(parser: argparse.ArgumentParser) -> None:
    """qPCR 原始 `.xls` 资产化开关（b-752）：默认复制落盘，可显式关闭。"""
    parser.add_argument(
        "--copy-raw", dest="copy_raw", action="store_true", default=True,
        help="默认：把 --xls 复制进 assets/raw/<exp>/ 并登记 AssetRef",
    )
    parser.add_argument(
        "--no-copy-raw", dest="copy_raw", action="store_false",
        help="只读原地，不复制 / 不登记（旧行为）",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="toxlib", description="toxlib 命令行（M3）")
    _add_common(parser)
    parser.add_argument("--version", action="version", version=TOOL_VERSION)
    groups = parser.add_subparsers(dest="group", required=True)

    project = groups.add_parser("project", help="项目生命周期")
    _add_common(project)
    psub = project.add_subparsers(dest="verb", required=True)
    init = psub.add_parser("init", help="新建项目")
    _add_common(init)
    init.add_argument("dir", metavar="DIR")
    init.add_argument("--study-id", dest="study_id", required=True)
    init.add_argument("--title", default=None)
    init.add_argument("--purpose", default=None)
    plist = psub.add_parser(
        "list", help="列出多项目注册表（只读；与界面左侧项目树同一份数据）"
    )
    _add_common(plist)
    preset = psub.add_parser(
        "reset-sample",
        help="重置示例项目：旧示例移入回收目录后重拷干净示例（--dry-run 只预览）",
    )
    _add_common(preset)
    info = psub.add_parser("info", help="项目信息")
    _add_common(info)
    pset = psub.add_parser("set", help="修改项目级字段（写回 study.toxproj）")
    _add_common(pset)
    pset.add_argument("--study-id", dest="study_id", default=None, help="研究编号")
    pset.add_argument("--title", default=None, help="研究标题")
    pset.add_argument("--purpose", default=None, help="研究目的")
    pset.add_argument("--compound-name", dest="compound_name", default=None, help="受试物名称")
    pset.add_argument(
        "--compound-entity",
        dest="compound_entity",
        default=None,
        help="关联化合物库条目 id；传空串取消关联",
    )
    pset.add_argument("--ethics", dest="ethics_approval", default=None, help="伦理审批号")
    pset.add_argument("--site", default=None, help="实验地点")
    pset.add_argument("--period-start", dest="period_start", default=None, help="周期开始 YYYY-MM-DD")
    pset.add_argument("--period-end", dest="period_end", default=None, help="周期结束 YYYY-MM-DD")
    pset.add_argument(
        "--background", default=None, help="研究背景（自由文本）；结构化用 --background-json"
    )
    pset.add_argument(
        "--background-json",
        dest="background_json",
        default=None,
        metavar="JSON",
        help='结构化背景：{"problem","objective","hypothesis","assessment_endpoints"} 内联 JSON',
    )
    pset.add_argument(
        "--rationale", default=None, help="立足点（自由文本）；结构化用 --rationale-json"
    )
    pset.add_argument(
        "--rationale-json",
        dest="rationale_json",
        default=None,
        metavar="JSON",
        help="结构化立足点（子项同 background）内联 JSON",
    )
    pexport = psub.add_parser(
        "export", help="导出项目包（zip；--out 指定输出；--dry-run 只预览不写盘）"
    )
    _add_common(pexport)
    pexport.add_argument(
        "--include",
        default=None,
        help="按类型筛选：experiment / plate / record / analysis / asset，逗号分隔；缺省全部",
    )
    pexport.add_argument(
        "--keys",
        default=None,
        help="按成员键导出：experiment:<id>,plate:<id>,… 逗号分隔；优先于 --include",
    )
    pexport.add_argument(
        "--exp", dest="exp_ids", default=None, help="只导出这些实验，逗号分隔"
    )
    pexport.add_argument(
        "--no-assets", dest="no_assets", action="store_true", help="不包含照片 / raw 附件"
    )
    pimport = psub.add_parser("import", help="导入项目包（zip；--dry-run 只预览）")
    _add_common(pimport)
    pimport.add_argument("--file", required=True, help="要导入的 zip 包")
    pimport.add_argument(
        "--select", default=None, help="要导入的成员键，逗号分隔；缺省全部实验"
    )
    pimport.add_argument(
        "--exp-map", dest="exp_map", default=None, help="同名实验改名：SRC=NEW,SRC2=NEW2"
    )
    pimport.add_argument("--skip", default=None, help="跳过的实验成员键，逗号分隔")
    pimport.add_argument(
        "--on-conflict",
        dest="on_conflict",
        choices=("ask", "skip", "rename"),
        default="ask",
        help="同名实验策略：ask（默认，报冲突）/ skip / rename",
    )

    experiment = groups.add_parser("experiment", help="实验")
    _add_common(experiment)
    esub = experiment.add_subparsers(dest="verb", required=True)
    einit = esub.add_parser("init", help="新建实验")
    _add_common(einit)
    einit.add_argument("--exp", dest="exp_id", required=True)
    einit.add_argument(
        "--purpose",
        default=None,
        help="实验目的键（见 core/design/experiment_types 的 REGISTRY，含慢性毒性）",
    )
    einit.add_argument(
        "--type",
        dest="exp_type",
        default=None,
        help="（已弃用）旧实验类型；自动映射为 purpose + assays",
    )
    einit.add_argument(
        "--assays", default=None, help="检测指标，逗号分隔（如 MDA,SOD；BCA 由目的派生）"
    )
    einit.add_argument("--title", default=None)
    einit.add_argument(
        "--phase",
        choices=("range_finding", "definitive"),
        default=None,
        help="急性毒性阶段：range_finding / definitive（可空）",
    )
    elist = esub.add_parser("list")
    _add_common(elist)
    eshow = esub.add_parser("show")
    _add_common(eshow)
    eshow.add_argument("exp_id", metavar="EXP_ID")
    erename = esub.add_parser("rename", help="修改实验的人读标题（exp_id 与文件名不变）")
    _add_common(erename)
    erename.add_argument("--exp", dest="exp_id", required=True)
    erename.add_argument("--title", required=True, help="新的实验标题（不能为空）")
    eaddplate = esub.add_parser("add-plate", help="把板挂到实验")
    _add_common(eaddplate)
    eaddplate.add_argument("--exp", dest="exp_id", required=True)
    eaddplate.add_argument("--plate", dest="plate_id", required=True)
    # b-799：删除实验 → 项目回收站；恢复在 experiment restore。
    etrash = esub.add_parser("trash", help="删除实验并移入项目回收站")
    _add_common(etrash)
    etrash.add_argument("--exp", dest="exp_id", required=True)
    etrash.add_argument(
        "--plates", default=None, help="一并移走的板 id，逗号分隔（默认不带走板）"
    )
    etrash.add_argument(
        "--records",
        choices=("current", "all", "none"),
        required=True,
        help="实验记录：current / all / none（必须显式指定，与 GUI 默认不勾记录一致）",
    )
    etrash.add_argument("--runs", action="store_true", help="同时带走运行记录")
    etrash.add_argument("--analysis", action="store_true", help="同时带走分析产物")
    etrash.add_argument("--assets", action="store_true", help="同时带走资产文件")
    etrash.add_argument(
        "--no-undo",
        dest="undo",
        action="store_false",
        default=True,
        help="不带走设计撤销栈（默认带走）",
    )
    erestore = esub.add_parser("restore", help="从项目回收站恢复实验")
    _add_common(erestore)
    erestore.add_argument("trash_ids", nargs="+", metavar="TRASH_ID")
    edesign = esub.add_parser("design", help="实验设计（写回）")
    _add_common(edesign)
    edesign_sub = edesign.add_subparsers(dest="sub", required=True)
    edesign_set = edesign_sub.add_parser(
        "set", help="写回设计：groups 列表或按处理数同步（与 GUI 同一实现）"
    )
    _add_common(edesign_set)
    edesign_set.add_argument("--exp", dest="exp_id", required=True)
    edesign_set.add_argument("--payload", default=None, metavar="FILE", help="设计 payload JSON 文件")
    edesign_set.add_argument("--value", default=None, metavar="JSON", help="设计 payload 内联 JSON")
    edesign_set.add_argument("--treatnum", type=int, default=None, help="处理数（与 groups 数一致）")
    edesign_set.add_argument("--bio", dest="biological", type=int, default=None, help="生物学重复")
    edesign_set.add_argument("--tech", dest="technical", type=int, default=None, help="技术重复")
    edesign_undo = edesign_sub.add_parser(
        "undo", help="设计撤销 / 重做（--dry-run 只预览，不写回）"
    )
    _add_common(edesign_undo)
    edesign_undo.add_argument("--exp", dest="exp_id", required=True)
    edesign_undo.add_argument(
        "--mode", choices=("undo", "redo"), default="undo", help="undo（默认）/ redo"
    )

    # b-799：项目回收站。CLI 不加载平台实现 → purge 永远降级为「保留在项目回收站」。
    trash_group = groups.add_parser("trash", help="项目回收站")
    _add_common(trash_group)
    tsub = trash_group.add_subparsers(dest="verb", required=True)
    tlist = tsub.add_parser("list", help="列出回收站条目")
    _add_common(tlist)
    tpurge = tsub.add_parser("purge", help="删除所选（送系统回收站；CLI 下不可用）")
    _add_common(tpurge)
    tpurge.add_argument("trash_ids", nargs="+", metavar="TRASH_ID")

    compound = groups.add_parser("compound", help="实体库")
    _add_common(compound)
    csub = compound.add_subparsers(dest="verb", required=True)
    cadd = csub.add_parser("add")
    _add_common(cadd)
    cadd.add_argument("--name", required=True, help="中文名")
    cadd.add_argument("--name-en", dest="name_en", default=None)
    cadd.add_argument("--cas", default=None)
    cadd.add_argument("--formula", default=None)
    cadd.add_argument("--mw", type=float, default=None)
    cadd.add_argument("--density", type=float, default=None)
    cadd.add_argument("--iupac", default=None)
    clist = csub.add_parser("list")
    _add_common(clist)
    clist.add_argument("--query", default=None)
    clist.add_argument("--include-archived", dest="include_archived", action="store_true")
    clist.add_argument("--shared", default=None, metavar="PATH", help="临时指定共享库位置")
    cshow = csub.add_parser("show")
    _add_common(cshow)
    cshow.add_argument("id", metavar="ID")
    cshow.add_argument("--shared", default=None, metavar="PATH", help="临时指定共享库位置")
    cimport = csub.add_parser("import")
    _add_common(cimport)
    cimport.add_argument("files", nargs="*", metavar="HTML", help="PubChem 导出的 html，可多个")
    cimport.add_argument(
        "--file", action="append", default=None, metavar="HTML", help="（旧用法）可重复"
    )
    cimport.add_argument("--overwrite", action="store_true", help="冲突时用文件值覆盖")
    cimport.add_argument(
        "--shared",
        default=None,
        metavar="PATH",
        help="临时指定共享库位置（默认读设置里的跨项目共享库）",
    )
    cimport.add_argument(
        "--layer",
        choices=("shared", "project"),
        default=None,
        help="写入层；project 为兼容旧行为的开关（只写项目内、不认识共享库）",
    )
    carchive = csub.add_parser("archive", help="归档 / 取消归档实体（软删除）")
    _add_common(carchive)
    carchive.add_argument("--id", required=True, metavar="ID", help="实体 id")
    carchive.add_argument("--unarchive", action="store_true", help="取消归档")

    reagent = groups.add_parser("reagent", help="试剂与耗材")
    _add_common(reagent)
    rsub = reagent.add_subparsers(dest="verb", required=True)
    radd = rsub.add_parser("add", help="新建试剂（只写项目内 library/reagents）")
    _add_common(radd)
    radd.add_argument("id", metavar="ID", help="项目内唯一的试剂编号")
    radd.add_argument(
        "--kind",
        required=True,
        metavar="KIND",
        help="试剂种类：stock（母液）/ working（工作液）/ kit（试剂盒）/ buffer（缓冲液）",
    )
    radd.add_argument("--conc", type=float, required=True, help="目标浓度，必须大于 0")
    radd.add_argument(
        "--unit",
        required=True,
        help="浓度单位：mg/ml、mg/l、ug/ml、g/l、M、mM、uM、nM、pM、w/v%%、wt%%、vol%%",
    )
    radd.add_argument("--solvent", required=True, help="溶剂名称，例如 DMSO、PBS")
    radd.add_argument(
        "--solvent-conc",
        dest="solvent_conc",
        type=float,
        default=None,
        help="助溶剂浓度（>0），可选；填了就同时要给 --solvent-unit",
    )
    radd.add_argument(
        "--solvent-unit",
        dest="solvent_unit",
        default=None,
        help="助溶剂浓度单位，与 --solvent-conc 同时给；只给单位不报浓度会报错",
    )
    radd.add_argument(
        "--volume-ml",
        dest="volume_ml",
        type=float,
        required=True,
        help="配制得到的体积，单位 mL，必须大于 0",
    )
    radd.add_argument("--batch", default="", help="批号；未知可省略")
    radd.add_argument(
        "--prepared-on",
        dest="prepared_on",
        default=None,
        help="配制日期 YYYY-MM-DD；省略取今天",
    )
    radd.add_argument(
        "--expires-on",
        dest="expires_on",
        default=None,
        help="有效期 YYYY-MM-DD；可省略",
    )
    radd.add_argument(
        "--entity",
        dest="entity_id",
        default=None,
        metavar="ID",
        help="关联实体库条目 id（可选）",
    )
    rlist = rsub.add_parser("list", help="列项目内试剂（含旧名称记录）")
    _add_common(rlist)
    rlist.add_argument("--query", default=None, help="按编号 / 溶剂 / 批号 / 关联实体筛选")
    rlist.add_argument(
        "--shared", default=None, metavar="PATH", help="临时指定共享库位置（只读层）"
    )
    rshow = rsub.add_parser("show", help="单个试剂详情（含来源层级）")
    _add_common(rshow)
    rshow.add_argument("id", metavar="ID", help="试剂编号")
    rshow.add_argument(
        "--shared", default=None, metavar="PATH", help="临时指定共享库位置（只读层）"
    )
    rplan = rsub.add_parser("plan")
    _add_common(rplan)
    rplan.add_argument(
        "--assay",
        action="append",
        default=["BCA"],
        type=_assay_arg,
        metavar="{" + ",".join(countable_assay_keys()) + "}",
        help="检测指标，可重复（如 --assay BCA --assay MDA；默认 BCA）",
    )
    rplan.add_argument("--treatnum", type=int, default=None, help="处理数（主输入）")
    rplan.add_argument("--bio", type=int, default=None, help="生物学重复数（默认 3）")
    rplan.add_argument(
        "--units", type=int, default=None, help="已弃用；等价于 --treatnum（可配 --bio）"
    )
    rplan.add_argument("--tche", type=int, default=3)
    rplan.add_argument(
        "--include-standard-curve",
        dest="include_standard_curve",
        action="store_true",
        default=True,
        help="做标准曲线（默认）",
    )
    rplan.add_argument(
        "--no-standard-curve",
        dest="include_standard_curve",
        action="store_false",
        help="不做标准曲线：标准孔归零，只保留必要的空白孔",
    )

    rsolve = rsub.add_parser("solve", help="母液配制：由目标浓度与体积算溶质与溶剂用量")
    _add_common(rsolve)
    rsolve.add_argument(
        "--conc", type=float, required=True, metavar="N", help="目标浓度（>0），单位由 --unit 指定"
    )
    rsolve.add_argument(
        "--unit",
        required=True,
        metavar="UNIT",
        help="浓度单位：M / mM / uM / nM / pM / mmol/l；mg/ml / mg/l / ug/ml；w/v%% / wt%% / vol%%",
    )
    rsolve.add_argument(
        "--volume-ml", dest="volume_ml", type=float, required=True, metavar="ML",
        help="目标体积，单位 mL（>0）",
    )
    rsolve.add_argument(
        "--solute-state",
        dest="solute_state",
        choices=("solid", "liquid"),
        default="solid",
        help="溶质状态：solid=称质量，liquid=量体积（默认 solid）",
    )
    rsolve.add_argument(
        "--mw", type=float, default=None, metavar="G/MOL",
        help="摩尔质量 g/mol；摩尔浓度（M 系）必填",
    )
    rsolve.add_argument(
        "--density", type=float, default=None, metavar="G/ML",
        help="溶质密度 g/mL；液体溶质必填",
    )
    rsolve.add_argument(
        "--solvent-density", dest="solvent_density", type=float, default=None, metavar="G/ML",
        help="溶剂密度 g/mL；wt%% 浓度用，缺省按 1.0",
    )
    rsolve.add_argument(
        "--purity", type=float, default=100.0, metavar="PCT",
        help="纯度百分比（0–100]，默认 100；用量按此折算",
    )
    rsolve.add_argument(
        "--solvent", default=None, metavar="NAME",
        help="溶剂名称（可选，来源记为 manual）；只作标签，不参与体积公式",
    )
    rsolve.add_argument(
        "--cosolvent", default=None, metavar="NAME",
        help="助溶剂名称（可选）；与 --cosolvent-pct 成对使用",
    )
    rsolve.add_argument(
        "--cosolvent-pct", dest="cosolvent_pct", type=float, default=None, metavar="PCT",
        help="助溶剂占终体积的百分比（0–100，不是占剩余体积）",
    )

    rconvert = rsub.add_parser("convert", help="浓度单位换算（质量与物质的量互换需摩尔质量）")
    _add_common(rconvert)
    rconvert.add_argument(
        "--value", type=float, required=True, metavar="N", help="要换算的浓度值（≥0）"
    )
    rconvert.add_argument(
        "--from", dest="from_unit", required=True, metavar="UNIT",
        help="原单位：M / mM / uM / nM / pM / mmol/l；mg/ml / mg/l / ug/ml；w/v%% / wt%% / vol%%",
    )
    rconvert.add_argument(
        "--to", dest="to_unit", required=True, metavar="UNIT",
        help="目标单位，取值同 --from",
    )
    rconvert.add_argument(
        "--mw", type=float, default=None, metavar="G/MOL",
        help="摩尔质量 g/mol；质量浓度与摩尔浓度互换时必填",
    )
    rconvert.add_argument(
        "--density", type=float, default=None, metavar="G/ML",
        help="溶质密度 g/mL；vol%% 参与换算时必填",
    )

    rdilute = rsub.add_parser("dilute", help="稀释计算：由母液浓度配出目标浓度")
    _add_common(rdilute)
    rdilute.add_argument(
        "--stock", type=float, required=True, metavar="N", help="母液浓度（>0），单位由 --stock-unit 指定"
    )
    rdilute.add_argument(
        "--stock-unit", dest="stock_unit", required=True, metavar="UNIT",
        help="母液浓度单位，取值同 reagent convert",
    )
    rdilute.add_argument(
        "--target", type=float, default=None, metavar="N",
        help="目标浓度（>0）；单步时必填，多步（--steps）时可省略、填了则作为校验值",
    )
    rdilute.add_argument(
        "--target-unit", dest="target_unit", default=None, metavar="UNIT",
        help="目标浓度单位；单步时必填，多步时可省略（默认取母液单位）",
    )
    rdilute.add_argument(
        "--volume-ml", dest="volume_ml", type=float, required=True, metavar="ML",
        help="要配制的目标体积，单位 mL（>0）",
    )
    rdilute.add_argument(
        "--purity", type=float, default=100.0, metavar="PCT",
        help="母液纯度百分比（0–100]，默认 100；取液量按此折算",
    )
    rdilute.add_argument(
        "--mw", type=float, default=None, metavar="G/MOL",
        help="摩尔质量 g/mol；母液与目标跨质量/摩尔单位时必填",
    )
    rdilute.add_argument(
        "--density", type=float, default=None, metavar="G/ML",
        help="溶质密度 g/mL；vol%% 参与换算时必填",
    )
    rdilute.add_argument(
        "--steps", default=None, metavar="SEQ",
        help="连续稀释序列，逗号分隔的 1:N（如 1:10,1:100）；省略则只算一步",
    )
    rupdate = rsub.add_parser(
        "update", help="编辑项目层试剂（省略字段沿用原值，旧值记入 revisions）"
    )
    _add_common(rupdate)
    rupdate.add_argument("id", metavar="ID")
    rupdate.add_argument("--reason", required=True, help="修改理由（ALCOA 必填）")
    rupdate.add_argument("--kind", default=None, help="省略沿用原值")
    rupdate.add_argument("--conc", type=float, default=None, help="省略沿用原值")
    rupdate.add_argument("--unit", default=None, help="省略沿用原值")
    rupdate.add_argument("--solvent", default=None, help="省略沿用原值")
    rupdate.add_argument("--solvent-conc", dest="solvent_conc", type=float, default=None)
    rupdate.add_argument("--solvent-unit", dest="solvent_unit", default=None)
    rupdate.add_argument("--volume-ml", dest="volume_ml", type=float, default=None)
    rupdate.add_argument("--batch", default=None, help="省略沿用原值；给空串表示清空")
    rupdate.add_argument("--prepared-on", dest="prepared_on", default=None)
    rupdate.add_argument("--expires-on", dest="expires_on", default=None)
    rupdate.add_argument("--entity", dest="entity_id", default=None, help="省略沿用原值")

    solution = groups.add_parser(
        "solution", help="溶液配制产物（发布到 baselines/，不写试剂库）"
    )
    _add_common(solution)
    solsub = solution.add_subparsers(dest="verb", required=True)
    solpublish = solsub.add_parser("publish", help="计算并落一份配制产物")
    _add_common(solpublish)
    solpublish.add_argument("--conc", type=float, required=True, metavar="N", help="目标浓度（>0）")
    solpublish.add_argument("--unit", required=True, metavar="UNIT", help="浓度单位")
    solpublish.add_argument(
        "--volume-ml", dest="volume_ml", type=float, required=True, metavar="ML",
        help="目标体积（mL，>0）",
    )
    solpublish.add_argument(
        "--solute-state", dest="solute_state", choices=("solid", "liquid"), default="solid"
    )
    solpublish.add_argument("--mw", type=float, default=None, metavar="G/MOL")
    solpublish.add_argument("--density", type=float, default=None, metavar="G/ML")
    solpublish.add_argument(
        "--solvent-density", dest="solvent_density", type=float, default=None, metavar="G/ML"
    )
    solpublish.add_argument("--purity", type=float, default=100.0, metavar="PCT")
    solpublish.add_argument("--solvent", default=None, metavar="NAME")
    solpublish.add_argument("--cosolvent", default=None, metavar="NAME")
    solpublish.add_argument(
        "--cosolvent-pct", dest="cosolvent_pct", type=float, default=None, metavar="PCT"
    )

    plate = groups.add_parser("plate", help="板（独立对象，按板 id 操作）")
    _add_common(plate)
    plsub = plate.add_subparsers(dest="verb", required=True)
    pllist = plsub.add_parser("list", help="列出项目内板")
    _add_common(pllist)
    plcreate = plsub.add_parser("create", help="新建空板")
    _add_common(plcreate)
    plcreate.add_argument("--plate", dest="plate_id", required=True)
    plcreate.add_argument("--name", default=None)
    plcreate.add_argument("--assay", default=None, help="BCA/MDA/SOD/GPx/CAT/qPCR/无关")
    plshow = plsub.add_parser("show", help="查看板")
    _add_common(plshow)
    plshow.add_argument("--plate", dest="plate_id", required=True)
    pimport = plsub.add_parser("import", help="导入板布局 JSON（只吃 JSON）")
    _add_common(pimport)
    pimport.add_argument("--input", dest="input_file", metavar="FILE", default=argparse.SUPPRESS)
    pimport.add_argument("--file", dest="input_file", metavar="FILE", default=argparse.SUPPRESS)
    pimport.add_argument("--plate", dest="plate_id", required=True)
    passign = plsub.add_parser("assign", help="赋组")
    _add_common(passign)
    passign.add_argument("--plate", dest="plate_id", required=True)
    passign.add_argument("--group", dest="group_id", required=True)
    passign.add_argument("--wells", required=True, help="A1,C1 或 A1:H1")
    passign.add_argument(
        "--direction",
        choices=(
            "row",
            "column",
            "row_major",
            "column_major",
            "row_serpentine",
            "column_serpentine",
        ),
        default=None,
    )
    passign.add_argument("--name", default=None)
    passign.add_argument("--type", dest="group_type", default=None)
    passign.add_argument("--alias", default=None, help="组别前缀，如 BC 或 BC-A-GAPDH")
    passign.add_argument("--bio", dest="bio_repeats", type=int, default=None)
    passign.add_argument("--tech", dest="tech_repeats", type=int, default=None)
    passign.add_argument(
        "--order", choices=("tech_first", "bio_first"), default=None
    )
    passign.add_argument(
        "--on-conflict", dest="on_conflict", choices=("error", "skip", "overwrite"), default=None
    )
    plnotes = plsub.add_parser("notes", help="保存板级逐位注释")
    _add_common(plnotes)
    plnotes.add_argument("--plate", dest="plate_id", required=True)
    plnotes.add_argument("--note", dest="notes", action="append", default=None)
    plnotes.add_argument("--count", type=int, default=None, help="前缀位数（默认由组推导）")
    plrename = plsub.add_parser("rename", help="修改板显示名称（板编号不变）")
    _add_common(plrename)
    plrename.add_argument("--plate", dest="plate_id", required=True)
    plrename.add_argument("--name", required=True, help="新的板名称（不能为空）")
    pldetach = plsub.add_parser("detach", help="把板从实验的引用中移出（不删板文件）")
    _add_common(pldetach)
    pldetach.add_argument("--exp", dest="exp_id", required=True)
    pldetach.add_argument("--plate", dest="plate_id", required=True)
    punassign = plsub.add_parser("unassign", help="把孔移出组；组变空则删组")
    _add_common(punassign)
    punassign.add_argument("--plate", dest="plate_id", required=True)
    punassign.add_argument("--wells", required=True, help="A1,C1 或 A1:H1")
    punassign.add_argument("--exp", dest="exp_id", default=None, help="关联实验（可选）")
    pgenerate = plsub.add_parser(
        "generate-group", help="按组别名 + 生物学/技术重复生成两层组（孔数 = bio × tech）"
    )
    _add_common(pgenerate)
    pgenerate.add_argument("--exp", dest="exp_id", required=True)
    pgenerate.add_argument("--plate", dest="plate_id", default=None)
    pgenerate.add_argument("--group", dest="group_id", required=True, help="组 id")
    pgenerate.add_argument("--alias", required=True, help="组别前缀，如 BC")
    pgenerate.add_argument("--bio", dest="bio_repeats", type=int, required=True, help="生物学重复数")
    pgenerate.add_argument("--tech", dest="tech_repeats", type=int, required=True, help="技术重复数")
    pgenerate.add_argument("--wells", required=True)
    pgenerate.add_argument(
        "--direction",
        choices=(
            "row",
            "column",
            "row_major",
            "column_major",
            "row_serpentine",
            "column_serpentine",
        ),
        default=None,
    )
    pgenerate.add_argument("--type", dest="group_type", default=None)
    pgenerate.add_argument(
        "--order", choices=("tech_first", "bio_first"), default=None,
        help="组内先变哪个（默认 tech_first）",
    )
    pgenerate.add_argument(
        "--on-conflict", dest="on_conflict",
        choices=("ask", "skip", "overwrite", "error"), default="ask",
    )
    pbatch = plsub.add_parser("batch-alias", help="批量改组别前缀（每组须带完整 wells）")
    _add_common(pbatch)
    pbatch.add_argument("--exp", dest="exp_id", required=True)
    pbatch.add_argument("--plate", dest="plate_id", default=None)
    pbatch.add_argument("--payload", default=None, metavar="FILE", help="含 groups 数组的 JSON 文件")
    pbatch.add_argument("--value", default=None, metavar="JSON", help="含 groups 数组的内联 JSON")
    psync = plsub.add_parser("sync-design", help="把板组同步为当前实验设计")
    _add_common(psync)
    psync.add_argument("--exp", dest="exp_id", required=True)
    psync.add_argument("--plate", dest="plate_id", default=None)
    pundo = plsub.add_parser("undo", help="板级撤销 / 重做（record 在写前压栈）")
    _add_common(pundo)
    pundo.add_argument("--plate", dest="plate_id", required=True)
    pundo.add_argument("--exp", dest="exp_id", default=None)
    pundo.add_argument(
        "--mode", choices=("record", "undo", "redo"), default="undo",
        help="record 压栈 / undo（默认）/ redo；undo/redo 加 --dry-run 只预览",
    )
    pexport = plsub.add_parser("export", help="导出")
    _add_common(pexport)
    exsub = pexport.add_subparsers(dest="sub", required=True)
    seven = exsub.add_parser("seven-column", help="7 列 CSV")
    _add_common(seven)
    seven.add_argument("--plate", dest="plate_id", required=True)
    psvg = exsub.add_parser(
        "svg", help="板布局 SVG（与界面 /api/board.svg 同源渲染，纯 Python 无界面）"
    )
    _add_common(psvg)
    psvg.add_argument("--plate", dest="plate_id", default=None, help="板 id（与 --exp 至少给一个）")
    psvg.add_argument(
        "--exp", dest="exp_id", default=None,
        help="实验 exp_id：与界面同一条取板路径；不给 --plate 时取该实验第一块板",
    )
    psvg.add_argument(
        "--mode", choices=("export", "screen"), default="export",
        help="渲染档位：export（导出纸面自适应，默认）/ screen（屏幕网格固定 40px）",
    )
    psvg.add_argument(
        "--paper", default=None, metavar="PAPER",
        help="导出纸面：A5 / A4 / A3 / A2 / A1 / Letter（mode=export 生效）",
    )
    psvg.add_argument(
        "--orientation", default=None, metavar="ORIENT",
        help="方向：portrait（竖版）/ landscape（横版）",
    )
    psvg.add_argument(
        "--font-pt", dest="font_pt", default=None, metavar="PT",
        help="孔内目标字号 3–24 pt（mode=export 生效，缺省 9）",
    )

    run = groups.add_parser("run", help="运行记录")
    _add_common(run)
    runsub = run.add_subparsers(dest="verb", required=True)
    rlist = runsub.add_parser("list")
    _add_common(rlist)
    rlist.add_argument("--exp", default=None)
    rlist.add_argument("--limit", type=int, default=None)
    rshow = runsub.add_parser("show")
    _add_common(rshow)
    rshow.add_argument("run_id", metavar="RUN_ID")
    rshow.add_argument("--manifest", action="store_true")
    rshow.add_argument("--outputs", action="store_true")
    rrecord = runsub.add_parser("record", help="由 payload JSON 发布一条 run")
    _add_common(rrecord)
    rrecord.add_argument("--exp", required=True)
    rrecord.add_argument("--payload", required=True, metavar="FILE")
    rrecord.add_argument("--output", default=None, metavar="FILE", help="把 payload 复制进 run 目录")

    rules = groups.add_parser("rules", help="规则参考（只查不校验）")
    _add_common(rules)
    rulesub = rules.add_subparsers(dest="verb", required=True)
    rl = rulesub.add_parser("list")
    _add_common(rl)
    rs = rulesub.add_parser("show")
    _add_common(rs)
    rs.add_argument("rule_id", metavar="RULE_ID")

    assay = groups.add_parser("assay", help="检测项注册表（只查）")
    _add_common(assay)
    assaysub = assay.add_subparsers(dest="verb", required=True)
    alist = assaysub.add_parser("list", help="列出当前注册的检测项")
    _add_common(alist)
    atypes = assaysub.add_parser("types", help="按实验目的列出可选/必测指标")
    _add_common(atypes)

    plugin = groups.add_parser("plugin", help="插件：安装 / 列表 / 启停（重启生效）")
    _add_common(plugin)
    psub = plugin.add_subparsers(dest="verb", required=True)
    pinstall = psub.add_parser("install", help="从 zip 安装插件（同 id 已存在则拒绝）")
    _add_common(pinstall)
    pinstall.add_argument("zip", metavar="PATH", help="插件 zip（根目录需有 plugin.json）")
    plist = psub.add_parser("list", help="列出已安装插件与加载状态")
    _add_common(plist)
    penable = psub.add_parser("enable", help="启用插件（写入清单，重启后生效）")
    _add_common(penable)
    penable.add_argument("plugin_id", metavar="ID")
    pdisable = psub.add_parser("disable", help="停用插件（写入清单，重启后生效）")
    _add_common(pdisable)
    pdisable.add_argument("plugin_id", metavar="ID")
    puninstall = psub.add_parser(
        "uninstall", help="卸载用户层插件（内置 / 共享层只能停用）"
    )
    _add_common(puninstall)
    puninstall.add_argument("plugin_id", metavar="ID")
    prestart = psub.add_parser(
        "restart", help="显式重载插件清单（CLI 每次调用本就是新进程）"
    )
    _add_common(prestart)
    pregistrations = psub.add_parser(
        "registrations", help="列出可替换注册表：生效来源 / 用户选择 / 候选 / 冲突"
    )
    _add_common(pregistrations)
    paction = psub.add_parser("action", help="调用插件注册的通用操作（宿主不认具体工具）")
    _add_common(paction)
    paction.add_argument("action_id", metavar="ACTION_ID")
    paction.add_argument("--payload", default=None, metavar="FILE", help="操作 payload JSON 文件")
    paction.add_argument("--value", default=None, metavar="JSON", help="操作 payload 内联 JSON")

    theme = groups.add_parser("theme", help="风格包：列表 / 当前 / 切换 / 校验 / 安装 / 卸载")
    _add_common(theme)
    tsub = theme.add_subparsers(dest="verb", required=True)
    tlist = tsub.add_parser("list", help="列出内置与用户风格包及校验状态")
    _add_common(tlist)
    tcurrent = tsub.add_parser("current", help="当前生效主题 / 外观 / 回退原因")
    _add_common(tcurrent)
    tuse = tsub.add_parser("use", help="切换主题或外观（写 ui-state，刷新界面后生效）")
    _add_common(tuse)
    tuse.add_argument("theme_id", metavar="ID")
    tuse.add_argument(
        "--appearance",
        choices=("system", "light", "dark"),
        default=None,
        metavar="MODE",
        help="外观：system / light / dark（缺省不改）",
    )
    tvalidate = tsub.add_parser("validate", help="校验主题目录或 zip（不安装）")
    _add_common(tvalidate)
    tvalidate.add_argument("path", metavar="PATH")
    tinstall = tsub.add_parser("install", help="从 zip 安装用户主题（同 id 已存在则拒绝）")
    _add_common(tinstall)
    tinstall.add_argument("zip", metavar="PATH")
    tuninstall = tsub.add_parser("uninstall", help="卸载用户主题（内置主题不可卸载）")
    _add_common(tuninstall)
    tuninstall.add_argument("theme_id", metavar="ID")

    ui = groups.add_parser("ui", help="界面状态读取与截图（经 ui-inspector 插件；显式命令）")
    _add_common(ui)
    uisub = ui.add_subparsers(dest="verb", required=True)
    uistate = uisub.add_parser("state", help="读取当前 / 多窗口 UI 状态 JSON")
    _add_common(uistate)
    ustate_group = uistate.add_mutually_exclusive_group()
    ustate_group.add_argument(
        "--window", dest="window_id", default=None, metavar="ID",
        help="只取指定窗口 id 的状态（缺失报 E_WINDOW_NOT_FOUND）",
    )
    ustate_group.add_argument(
        "--all", dest="all_windows", action="store_true",
        help="返回全部已上报窗口（默认也返回 windows[] + selected_window_id）",
    )
    ushot = uisub.add_parser(
        "screenshot", help="截取 toxlib 自身窗口 PNG 到 --out（--out 必填，不自动建目录）"
    )
    _add_common(ushot)
    ushot.add_argument(
        "--method", choices=("auto", "window", "render"), default="auto",
        help="截图方法：auto（Windows/macOS 窗口，其它平台无头渲染）/ window / render",
    )
    ushot.add_argument(
        "--window", dest="window_id", default=None, metavar="ID",
        help="--method window 时的标题匹配串（必须含 toxlib）或 UI 状态窗口 id",
    )
    ushot.add_argument(
        "--url", default=None, metavar="URL",
        help="--method render 打开的页面 URL（省略用本机服务地址）",
    )

    agent = groups.add_parser(
        "agent",
        help="Agent 面板安装与依赖：探测 / 检查更新 / 计划与任务 / 显示开关（经 agent-panel 插件动作）",
    )
    _add_common(agent)
    asub = agent.add_subparsers(dest="verb", required=True)
    aprobe = asub.add_parser(
        "probe", help="重新探测本机环境（Node / npm / Claude / Codex / dsh / Hermes / CC Switch）"
    )
    _add_common(aprobe)
    aprobe.add_argument(
        "--no-fresh", dest="fresh", action="store_false", default=True,
        help="允许使用短 TTL 缓存（缺省强制重新探测）",
    )
    aupdates = asub.add_parser(
        "updates", help="检查更新（node/npm/dsh/claude/codex + Hermes / CC Switch 只读）"
    )
    _add_common(aupdates)
    aupdates.add_argument(
        "--refresh", action="store_true", help="忽略 300s 缓存强制重新检查"
    )
    aplan = asub.add_parser(
        "plan", help="生成安装 / 升级计划（只读预检，返回 planId + confirmToken）"
    )
    _add_common(aplan)
    aplan.add_argument(
        "--target", required=True, metavar="TARGET",
        help="目标：node / npm / dsh / claude / codex / hermes",
    )
    aplan.add_argument(
        "--action", default="install", metavar="ACTION",
        help="动作：install / update / repair（hermes 仅支持 update）",
    )
    aplan.add_argument(
        "--source-id", dest="source_id", default=None, metavar="ID",
        help="手选下载来源 id（可选）",
    )
    aplan.add_argument(
        "--version", default=None, metavar="VERSION",
        help="目标版本覆盖（可选）",
    )
    astart = asub.add_parser(
        "start", help="按已生成计划确认并启动安装 / 升级任务（同步执行到终态）"
    )
    _add_common(astart)
    astart.add_argument("--plan-id", dest="plan_id", required=True, metavar="ID")
    astart.add_argument(
        "--confirm-token", dest="confirm_token", required=True, metavar="TOKEN"
    )
    acancel = asub.add_parser("cancel", help="请求取消运行中的安装任务")
    _add_common(acancel)
    acancel.add_argument("--job-id", dest="job_id", required=True, metavar="ID")
    ajob = asub.add_parser("job", help="查看安装任务状态")
    _add_common(ajob)
    ajob.add_argument("--job-id", dest="job_id", required=True, metavar="ID")
    aall = asub.add_parser(
        "upgrade-all",
        help="全部升级：按依赖顺序为可升级目标生成计划（--execute 串行同步执行）",
    )
    _add_common(aall)
    aall.add_argument(
        "--execute", action="store_true",
        help="生成计划并用确认令牌串行同步执行（缺省只生成计划供核对）",
    )
    aall.add_argument(
        "--refresh", dest="refresh", action="store_true", default=True,
        help="检查前强制刷新更新缓存（默认开启）",
    )
    aall.add_argument(
        "--no-refresh", dest="refresh", action="store_false",
        help="复用 300s 更新缓存",
    )
    aall.add_argument(
        "--target", dest="targets", action="append", default=None, metavar="TARGET",
        help="只处理指定目标（可重复；缺省全部可升级目标）",
    )
    aenable = asub.add_parser(
        "enable", help="打开 provider 显示开关（等价 providers.<p>.enabled=true）"
    )
    _add_common(aenable)
    aenable.add_argument(
        "provider", metavar="PROVIDER", help="provider：claude / codex / dsh / hermes"
    )
    adisable = asub.add_parser(
        "disable", help="关闭 provider 显示开关（等价 providers.<p>.enabled=false）"
    )
    _add_common(adisable)
    adisable.add_argument(
        "provider", metavar="PROVIDER", help="provider：claude / codex / dsh / hermes"
    )

    settings = groups.add_parser("settings", help="本机设置（写入生效；路径类改动要迁移用 --value '{\"migrate\":true}'）")
    _add_common(settings)
    ssub = settings.add_subparsers(dest="verb", required=True)
    sset = ssub.add_parser("set", help="保存设置：按节合并，或 --set SECTION.KEY=VALUE")
    _add_common(sset)
    sset.add_argument("--payload", default=None, metavar="FILE", help="设置 JSON 文件（按节合并）")
    sset.add_argument("--value", default=None, metavar="JSON", help="设置内联 JSON（按节合并）")
    sset.add_argument(
        "--set", dest="set_values", action="append", default=None, metavar="SECTION.KEY=VALUE",
        help="单点覆盖，可重复；值能按 JSON 解析就按 JSON（数字 / 布尔），否则当字符串",
    )

    external = groups.add_parser(
        "external", help="外部 CLI 调用（超时 / 取消 / 产物缺失可区分）"
    )
    _add_common(external)
    extsub = external.add_subparsers(dest="verb", required=True)
    erun = extsub.add_parser("run", help="在受管工作目录里跑一条外部命令")
    _add_common(erun)
    erun.add_argument(
        "--timeout", type=float, default=60.0, metavar="SECONDS",
        help="超时秒数；到点杀进程树（默认 60）",
    )
    erun.add_argument(
        "--expect", action="append", default=[], metavar="REL",
        help="期望产物（工作目录内相对 POSIX 路径，可重复）；退出码 0 但缺失即报 E_EXTERNAL_ARTIFACT_MISSING",
    )
    erun.add_argument(
        "--workdir", default=None, metavar="DIR",
        help="工作目录；省略则建临时目录并在结束后删除（--keep 保留）",
    )
    erun.add_argument(
        "--keep", action="store_true", help="保留临时工作目录（显式 --workdir 时本来就不删）",
    )
    erun.add_argument(
        "--limit", dest="output_limit", type=int, default=4096, metavar="BYTES",
        help="stdout/stderr 只回传尾部这么多字节（默认 4096）",
    )
    erun.add_argument(
        "command", nargs="+", metavar="CMD", help="``--`` 之后的命令与参数"
    )

    analysis = groups.add_parser(
        "analysis", help="实验记录分析（Python 统计 / R 剂量效应，按 method 选择）"
    )
    _add_common(analysis)
    ansub = analysis.add_subparsers(dest="verb", required=True)
    arun = ansub.add_parser("run", help="对选中的实验记录跑一种分析并落 analysis/<id>/")
    _add_common(arun)
    arun.add_argument(
        "--method", required=True,
        help="分析后端 key（describe / t_test / rank_test / variance_homogeneity / "
             "normality / multiple_comparison / dose_response）",
    )
    arun.add_argument(
        "--record", action="append", default=[], metavar="ID",
        help="实验记录 id，可重复；至少一条",
    )
    arun.add_argument("--exp", default=None, help="校验记录归属的实验 exp_id（可选）")
    arun.add_argument(
        "--series", default=None, help="指标名；记录含多个指标时必填"
    )
    arun.add_argument(
        "--group-by", dest="group_by", default=None,
        help="分组列，逗号分隔（默认 group；慢性跨时点用 group,sample）",
    )
    arun.add_argument(
        "--test", default=None,
        help="检验类型：student/welch/paired、mannwhitney/kruskal、"
             "levene/bartlett/fligner、shapiro/normaltest/anderson、"
             "tukey/dunn/games_howell/dunnett",
    )
    arun.add_argument("--alpha", type=float, default=0.05, help="显著性水平（默认 0.05）")
    arun.add_argument("--control", default=None, help="Dunnett 的对照组名")
    arun.add_argument(
        "--model", default=None, help="剂量效应模型：LL.4 / LL.3 / W1.4 / BC.5"
    )
    arun.add_argument("--reference", default=None, help="剂量效应相对毒力的参考曲线")
    arun.add_argument("--timeout", type=float, default=None, help="R 外部调用超时秒数")
    arun.add_argument("--analysis-id", default=None, help="指定分析 id（默认自动生成）")
    arun.add_argument("--no-figure", action="store_true", help="不生成柱状图 SVG")
    arun.add_argument(
        "--param", action="append", default=[], metavar="K=V",
        help="分析参数，可重复（与 UI 的 params 等价，值能按 JSON 解析就按 JSON）；"
             "插件专属参数原样转交，内置后端拼错参数会报错。"
             "ANOVA 内嵌多重比较用 --param mc_question=all|control "
             "--param mc_test=tukey|dunn|games_howell|dunnett（all 随 equal_var 缺省 tukey/"
             "games_howell；control 可选 --param mc_control=<组名>，留空=第一组）",
    )
    alist = ansub.add_parser("list", help="列出已落盘的分析（时间倒序）")
    _add_common(alist)
    alist.add_argument(
        "--experiment", default=None, metavar="EXP_ID", help="只列某个实验的分析（可选）"
    )
    ashow = ansub.add_parser("show", help="读回一份已落盘的分析（含结果与图路径）")
    _add_common(ashow)
    ashow.add_argument("analysis_id", metavar="ANALYSIS_ID")
    acchk = ansub.add_parser(
        "crosscheck-probit",
        help="用 R(drc) 复算 probit 并与 Python 主实现互校（不落盘、不是分析后端）",
    )
    _add_common(acchk)
    acchk.add_argument(
        "--csv", required=True, metavar="PATH",
        help="含 dose,ntested,ndead 三列的 CSV",
    )
    acchk.add_argument(
        "--log-base", dest="log_base", default="10", help="对数底：10（默认）或 e"
    )
    acchk.add_argument("--level", type=float, default=0.5, help="LCx 的概率档（默认 0.5）")
    acchk.add_argument("--alpha", type=float, default=0.05, help="显著性水平（默认 0.05）")
    acchk.add_argument("--timeout", type=float, default=None, help="R 外部调用超时秒数")
    amethods = ansub.add_parser(
        "methods", help="列出可用分析后端（读 core 注册表，含插件注册的后端）"
    )
    _add_common(amethods)
    atable = ansub.add_parser(
        "table", help="把记录投成分析数据表（实测 / 派生各一张）"
    )
    _add_common(atable)
    atable.add_argument(
        "--record", dest="records", action="append", default=[], metavar="ID",
        help="实验记录 id，可重复；至少一条",
    )
    atable.add_argument("--exp", dest="exp_id", default=None, help="校验记录归属的实验 exp_id（可选）")
    atable.add_argument("--shape", choices=("wide", "xy", "grouped"), default=None)
    atable.add_argument("--series", default=None, help="指标名（可选）")
    aexport = ansub.add_parser(
        "export",
        help="导出分析数据表或已落盘图（经 analysis-toolkit 插件导出动作，格式由插件校验）",
    )
    _add_common(aexport, format_choices=None)
    aexport.add_argument(
        "--analysis-id", dest="analysis_id", default=None, metavar="ANALYSIS_ID",
        help="已落盘分析 id（svg 必需；数据表导出时据此取该分析的 record_ids）",
    )
    aexport.add_argument("--exp", default=None, help="实验 exp_id（可选；不给且给了 --analysis-id 时取分析记录里的）")
    aexport.add_argument(
        "--record", dest="records", action="append", default=[], metavar="ID",
        help="实验记录 id，可重复（数据表导出的行来源；与 --rows 二选一）",
    )
    aexport.add_argument(
        "--rows", dest="rows_file", default=None, metavar="FILE",
        help="长表行 JSON 数组文件（直接给插件 rows，替代 --record 取数）",
    )
    aexport.add_argument("--shape", choices=("wide", "xy", "grouped"), default=None, help="表型（默认 wide）")
    aexport.add_argument("--series", default=None, help="指标名（可选）")
    aexport.add_argument(
        "--directory", default=None, metavar="REL",
        help="项目内导出子目录（默认 assets/exports；必须是相对路径）",
    )
    aexport.add_argument("--title", default=None, help="数据表标题（可选）")

    feedback = groups.add_parser("feedback", help="本机反馈：提交 / 列表 / 标记已解决 / 导出 zip")
    _add_common(feedback)
    fbsub = feedback.add_subparsers(dest="verb", required=True)
    fbsubmit = fbsub.add_parser("submit", help="保存一条反馈（描述 + 可选截图）")
    _add_common(fbsubmit)
    fbsubmit.add_argument("--description", required=True, help="反馈描述（不能为空）")
    fbsubmit.add_argument(
        "--screenshot", action="append", default=[], metavar="PATH",
        help="截图路径（PNG / JPEG / WebP / BMP，可重复；读取后转 base64 交后端校验）",
    )
    fbsubmit.add_argument(
        "--context", default=None, metavar="JSON|FILE",
        help="上下文 JSON 对象（内联或文件路径；可选）",
    )
    fbsubmit.add_argument("--view", default=None, help="当前界面视图（写入 context.view 的快捷写法）")
    fblist = fbsub.add_parser("list", help="列出本机反馈（时间倒序）")
    _add_common(fblist)
    fbresolve = fbsub.add_parser("resolve", help="把反馈标为已解决（--unresolve 取消标记）")
    _add_common(fbresolve)
    fbresolve.add_argument("ids", nargs="+", metavar="ID", help="反馈 id（可多个）")
    fbresolve.add_argument("--unresolve", action="store_true", help="取消已解决标记")
    fbexport = fbsub.add_parser("export", help="把一条或多条反馈打包成 zip 写到 --out")
    _add_common(fbexport)
    fbexport.add_argument(
        "--ids", action="append", default=[], metavar="ID",
        help="反馈 id（可重复或逗号分隔）",
    )
    fbexport.add_argument("--all", dest="all_items", action="store_true", help="导出全部本机反馈")

    exposure = groups.add_parser("exposure", help="环境暴露基准与换算")
    _add_common(exposure)
    exsub = exposure.add_subparsers(dest="verb", required=True)

    badd = exsub.add_parser("baseline-add", help="登记一条环境基准（append-only）")
    _add_common(badd)
    badd.add_argument("--id", default=None, help="显式 id（默认自动生成 env-…）")
    badd.add_argument("--compound", required=True, metavar="CMP_ID", help="化合物实体 id")
    badd.add_argument("--name", required=True, help="化合物名称快照")
    badd.add_argument("--medium", required=True, choices=ENVIRONMENT_MEDIA)
    badd.add_argument("--concentration", required=True, type=float)
    badd.add_argument("--unit", required=True, help="ng/L、µg/L、mg/L、µg/kg dw…")
    badd.add_argument("--basis", choices=ENVIRONMENT_BASES, default=None)
    badd.add_argument("--site", default=None)
    badd.add_argument("--sampled-at", dest="sampled_at", default=None)
    badd.add_argument("--doi", default=None)
    badd.add_argument("--doi-title", dest="doi_title", default=None)
    badd.add_argument("--doi-year", dest="doi_year", type=int, default=None)
    badd.add_argument("--notes", default=None)
    badd.add_argument("--layer", choices=("project", "shared"), default=None)
    badd.add_argument("--shared", default=None, metavar="PATH")
    badd.add_argument("--no-doi-check", dest="no_doi_check", action="store_true")

    blist = exsub.add_parser("baseline-list", help="列出环境基准")
    _add_common(blist)
    blist.add_argument("--q", default=None)
    blist.add_argument("--site", default=None, help="按点位筛选（子串，不分大小写）")
    blist.add_argument(
        "--sampled-after", dest="sampled_after", default=None, metavar="DATE",
        help="采样时间下界（含，ISO 日期）",
    )
    blist.add_argument(
        "--sampled-before", dest="sampled_before", default=None, metavar="DATE",
        help="采样时间上界（含，ISO 日期）",
    )
    blist.add_argument("--include-archived", dest="include_archived", action="store_true")
    blist.add_argument("--shared", default=None, metavar="PATH")

    bref = exsub.add_parser(
        "baseline-ref", help="把一条环境基准引用到 Study 或某个 Experiment（存 id + 快照）"
    )
    _add_common(bref)
    bref.add_argument("id", metavar="ENV_ID")
    bref.add_argument(
        "--exp", dest="exp_id", default=None,
        help="引用到该实验；不给则引用到 Study",
    )
    bref.add_argument("--shared", default=None, metavar="PATH")

    bshow = exsub.add_parser("baseline-show", help="查看一条环境基准")
    _add_common(bshow)
    bshow.add_argument("id", metavar="ENV_ID")
    bshow.add_argument("--shared", default=None, metavar="PATH")

    conv = exsub.add_parser("convert", help="按环境基准换算并落一条记录")
    _add_common(conv)
    conv.add_argument("--baseline", required=True, metavar="ENV_ID")
    conv.add_argument("--f-oc", dest="f_oc", type=float, default=None, help="有机碳分数 (0,1]")
    conv.add_argument("--koc", type=float, default=None, help="直接给 Koc（L/kg）")
    conv.add_argument(
        "--logkow", type=float, default=None,
        help="logKow；给 --doc 做 DOC 校正时必填",
    )
    conv.add_argument("--method", default=None, metavar="FORMULA_ID", help="logKoc 经验式 id")
    conv.add_argument("--basis", choices=ENVIRONMENT_BASES, default=None)
    conv.add_argument(
        "--doc", type=float, default=None,
        help="DOC 浓度 kg/L；DOC 校正需同时给 --logkow（k_doc = 0.08 × Kow）",
    )
    conv.add_argument("--mw", type=float, default=None, help="摩尔质量 g/mol")
    conv.add_argument("--out-unit", dest="out_unit", default="ug/l")
    conv.add_argument("--multipliers", default=None, help="默认 0.1,1,10,100")
    conv.add_argument("--level-doi", dest="level_doi", default=None)
    conv.add_argument(
        "--logkow-doi", dest="logkow_doi", default=None,
        help="logKow 取值的来源 DOI（与倍数依据 DOI 同一种落盘形状）",
    )
    conv.add_argument(
        "--no-doi-check", dest="no_doi_check", action="store_true",
        help="跳过网络校验（离线先存；verdict 记 null）",
    )
    conv.add_argument("--shared", default=None, metavar="PATH")
    conv.add_argument("--no-record", dest="no_record", action="store_true")

    rlist = exsub.add_parser("records", help="列出换算记录")
    _add_common(rlist)
    rshow = exsub.add_parser("record", help="读回一条换算记录")
    _add_common(rshow)
    rshow.add_argument("record_id", metavar="RECORD_ID")
    methods = exsub.add_parser("methods", help="列出 logKoc 经验式与核查状态")
    _add_common(methods)

    acute = groups.add_parser("acute", help="急性毒性设计校验（TG 202 参考判据）")
    _add_common(acute)
    acutesub = acute.add_subparsers(dest="verb", required=True)
    acheck = acutesub.add_parser("check", help="对实验设计跑参考判据（全部 warning）")
    _add_common(acheck)
    acheck.add_argument("--exp", required=True, dest="exp_id")

    record = groups.add_parser("record", help="实验记录（绑定一个 experiment、不进 runs）")
    _add_common(record)
    recsub = record.add_subparsers(dest="verb", required=True)
    recadd = recsub.add_parser("add", help="写一条实验记录（过程信息 + 长表）")
    _add_common(recadd)
    recadd.add_argument("--exp", required=True, dest="experiment", help="所属实验 exp_id（必填）")
    recadd.add_argument(
        "--kind",
        choices=RECORD_KINDS,
        default="general",
        help="general（一般）/ rna（RNA 测量）/ qpcr（qPCR 结果）/ lc50（LC50 结果）/ antioxidant_enzyme（抗氧化酶活性）；默认 general",
    )
    recadd.add_argument(
        "--date", default=None, metavar="YYYY-MM-DD", help="真实实验日期（开始日）；省略不填、不默认今天"
    )
    recadd.add_argument(
        "--date-end", dest="date_end", default=None, metavar="YYYY-MM-DD",
        help="日期区间结束日（可选；不早于 --date）",
    )
    recadd.add_argument("--operator", default=None, help="操作人")
    recadd.add_argument("--purpose", default=None, help="实验目的（自由文本）")
    recadd.add_argument("--summary", default=None, help="做了什么（自由文本）")
    recadd.add_argument(
        "--timepoint", type=int, default=None,
        help="观察时点（整数天，b-812）：慢性的一篇记录 = 一个观察时点",
    )
    recadd.add_argument("--notes", default=None, help="备注")
    recadd.add_argument("--method", default=None, help="测量方法（自由文本）")
    recadd.add_argument("--instrument", default=None, help="测量仪器（自由文本）")
    recadd.add_argument("--title", default=None, help="记录标题（自由文本，b-1535）")
    recadd.add_argument("--objective-text", default=None, help="实验目的自由文本（b-1535）")
    recadd.add_argument("--materials-text", default=None, help="实验材料与方法自由文本（b-1535）")
    recadd.add_argument("--results-text", default=None, help="实验结果自由文本（b-1535）")
    recadd.add_argument("--analysis-text", default=None, help="结果分析自由文本（b-1535）")
    recadd.add_argument(
        "--photo", action="append", default=None, metavar="PATH",
        help="照片路径（可重复；复制进 assets/records/ 并在记录里存 {path, sha256}）",
    )
    recadd.add_argument(
        "--data",
        default=None,
        metavar="FILE",
        help="长表文件（首行表头 group,series,value,unit,replicate,sample,note；- 读 stdin）",
    )
    recadd.add_argument(
        "--plate", action="append", default=None, metavar="PLATE_ID", help="引用板 id，可重复"
    )
    recadd.add_argument(
        "--reagent", action="append", default=None, metavar="ID", help="引用试剂 id，可重复"
    )
    recadd.add_argument(
        "--entity", action="append", default=None, metavar="ID", help="引用实体 id，可重复"
    )
    recadd.add_argument(
        "--sample", action="append", default=None, metavar="NAME", help="样本标识，可重复"
    )
    recadd.add_argument(
        "--record-ref",
        action="append",
        dest="record_ref",
        default=None,
        metavar="RECORD_ID",
        help="关联的其他实验记录 id（b-769，结果录入 → 所属记录），可重复",
    )
    _add_record_lc50_arguments(recadd)
    _add_record_antioxidant_arguments(recadd)
    reclist = recsub.add_parser("list", help="列实验记录（可按 exp / kind / 日期 / 关键词过滤）")
    _add_common(reclist)
    reclist.add_argument(
        "--exp",
        required=True,
        dest="experiment",
        metavar="EXP_ID|all",
        help="实验 exp_id（只列该实验）或 all（列全部）；必填",
    )
    reclist.add_argument("--kind", choices=RECORD_KINDS, default=None)
    reclist.add_argument("--since", default=None, metavar="YYYY-MM-DD")
    reclist.add_argument("--until", default=None, metavar="YYYY-MM-DD")
    reclist.add_argument("--query", default=None)
    reclist.add_argument(
        "--history",
        action="store_true",
        help="列出全部版本（默认只列当前版本；被修订过的旧版本默认不出现在列表里）",
    )
    recshow = recsub.add_parser("show", help="查看一条实验记录")
    _add_common(recshow)
    recshow.add_argument("record_id", metavar="RECORD_ID")
    recshow.add_argument("--preview", type=int, default=10, help="预览前 N 行（默认 10）")
    recpre = recsub.add_parser(
        "preprocess", help="公式当场校验 + 派生预览（只读，不落盘）"
    )
    _add_common(recpre)
    recpre.add_argument("--record", dest="record", default=None, metavar="RECORD_ID")
    recpre.add_argument(
        "--data", default=None, metavar="FILE",
        help="长表文件（- 读 stdin）；与 --record 二选一",
    )
    recpre.add_argument("--variables", default=None, metavar="JSON|FILE")
    recpre.add_argument("--formulas", default=None, metavar="JSON|FILE")
    recexport = recsub.add_parser("export", help="把一条实验记录导成 xlsx（按指标分 sheet）")
    _add_common(recexport)
    recexport.add_argument("record_id", metavar="RECORD_ID")
    recrevise = recsub.add_parser(
        "revise", help="修订一条实验记录（只增不改：写新版本并记 supersedes）"
    )
    _add_common(recrevise)
    recrevise.add_argument("record_id", metavar="RECORD_ID", help="被修订的旧记录 id")
    recrevise.add_argument("--exp", default=None, dest="experiment", metavar="EXP_ID", help="省略沿用旧版本")
    recrevise.add_argument("--kind", choices=RECORD_KINDS, default=None, help="省略沿用旧版本")
    recrevise.add_argument(
        "--date", default=None, metavar="YYYY-MM-DD", help="开始日；省略沿用旧版本，空串清空"
    )
    recrevise.add_argument(
        "--date-end", dest="date_end", default=None, metavar="YYYY-MM-DD",
        help="结束日；省略沿用旧版本，空串清空",
    )
    recrevise.add_argument("--operator", default=None, help="省略沿用旧版本")
    recrevise.add_argument("--purpose", default=None, help="省略沿用旧版本")
    recrevise.add_argument("--summary", default=None, help="省略沿用旧版本")
    recrevise.add_argument(
        "--timepoint", type=int, default=None,
        help="观察时点（整数天）；省略沿用旧版本",
    )
    recrevise.add_argument("--notes", default=None, help="省略沿用旧版本")
    recrevise.add_argument("--method", default=None, help="省略沿用旧版本")
    recrevise.add_argument("--instrument", default=None, help="省略沿用旧版本")
    recrevise.add_argument("--title", default=None, help="记录标题（b-1535）；省略沿用旧版本")
    recrevise.add_argument("--objective-text", default=None, help="实验目的自由文本；省略沿用旧版本")
    recrevise.add_argument("--materials-text", default=None, help="实验材料与方法自由文本；省略沿用旧版本")
    recrevise.add_argument("--results-text", default=None, help="实验结果自由文本；省略沿用旧版本")
    recrevise.add_argument("--analysis-text", default=None, help="结果分析自由文本；省略沿用旧版本")
    recrevise.add_argument(
        "--photo", action="append", default=None, metavar="PATH",
        help="新照片（可重复）；给出时整体替换旧照片列表，省略沿用旧版本",
    )
    recrevise.add_argument(
        "--data",
        default=None,
        metavar="FILE",
        help="新长表（同 record add）；省略沿用旧版本的长表",
    )
    recrevise.add_argument(
        "--plate", action="append", default=None, metavar="PLATE_ID", help="引用板 id，可重复"
    )
    recrevise.add_argument(
        "--reagent", action="append", default=None, metavar="ID", help="引用试剂 id，可重复"
    )
    recrevise.add_argument(
        "--entity", action="append", default=None, metavar="ID", help="引用实体 id，可重复"
    )
    recrevise.add_argument(
        "--sample", action="append", default=None, metavar="NAME", help="样本标识，可重复"
    )
    recrevise.add_argument(
        "--record-ref",
        action="append",
        dest="record_ref",
        default=None,
        metavar="RECORD_ID",
        help="关联的其他实验记录 id（b-769），可重复；给出时整体替换，省略沿用旧版本",
    )
    _add_record_lc50_arguments(recrevise)
    _add_record_antioxidant_arguments(recrevise)

    recimp = recsub.add_parser(
        "import-instrument",
        help="导入仪器导出文件（Feyond-A300 xlsx / 原生 JSON）并计算抗氧化酶活性记录",
    )
    _add_common(recimp)
    recimp.add_argument("--file", default=None, metavar="PATH", help="仪器导出文件（绝对路径或项目内相对路径；与 --imports 二选一）")
    recimp.add_argument("--exp", required=True, dest="experiment", metavar="EXP_ID", help="所属实验")
    recimp.add_argument("--plate", default=None, dest="plate_id", metavar="PLATE_ID", help="要 join 的板 id（与 --imports 二选一）")
    recimp.add_argument(
        "--imports", default=None, dest="imports_opt", metavar="JSON|FILE",
        help="多导入项数组（JSON 或文件）；每项 {file, plate, assay, name?, block?, params?, control_groups?, standard_concentrations?, protein_record_id?}",
    )
    recimp.add_argument(
        "--block", action="append", default=None, dest="blocks", metavar="NAME",
        help="只导入这些测量块（可重复）；省略=全部",
    )
    recimp.add_argument(
        "--series-override", action="append", default=None, dest="series_overrides",
        metavar="BLOCK=S1,S2",
        help="改某测量块的指标名（如 hyx-ros-45min=MDA,SOD）；可重复",
    )
    recimp.add_argument("--date", default=None, metavar="YYYY-MM-DD", help="实验日期；省略取今天")
    recimp.add_argument(
        "--assay", default=None, metavar="ASSAY",
        help="抗氧化指标：BCA / MDA / SOD / GPx / CAT；省略自动识别",
    )
    recimp.add_argument("--params", default=None, metavar="JSON|FILE", help="计算参数对象（JSON 或文件）")
    recimp.add_argument("--dilution-factor", type=float, default=None, dest="dilution_factor")
    recimp.add_argument("--sample-volume-ul", type=float, default=None, dest="sample_volume_ul")
    recimp.add_argument("--total-volume-ul", type=float, default=None, dest="total_volume_ul")
    recimp.add_argument("--total-volume-ml", type=float, default=None, dest="total_volume_ml")
    recimp.add_argument("--reaction-min", type=float, default=None, dest="reaction_min")
    recimp.add_argument("--incubation-min", type=float, default=None, dest="incubation_min")
    recimp.add_argument("--k", type=float, default=None)
    recimp.add_argument("--b", type=float, default=None)
    recimp.add_argument(
        "--control-group", action="append", default=None, dest="control_groups",
        metavar="ROLE=GROUP", help="对照角色 → 板组名（如 blank=空白1）；可重复",
    )
    recimp.add_argument(
        "--standard-concentration", action="append", default=None,
        dest="standard_concentrations", metavar="GROUP=VALUE",
        help="SC 组的标准浓度（如 SC-1=0.025）；可重复",
    )
    recimp.add_argument(
        "--protein-record", default=None, dest="protein_record_id",
        metavar="RECORD_ID", help="非 BCA 指标的 BCA 蛋白来源记录 id；省略自动查找",
    )
    recimp.add_argument(
        "--no-compute", action="store_true", dest="no_compute",
        help="只导入原始 OD 行（旧行为，kind=general）",
    )
    # --dry-run（来自 _add_common）= 只解析预览 / 计算预览，不写盘、不写记录。

    qpcr = groups.add_parser("qpcr", help="qPCR 结果解析、join、聚合与投影")
    _add_common(qpcr)
    qsub = qpcr.add_subparsers(dest="verb", required=True)

    qparse = qsub.add_parser("parse", help="解析仪器 .xls，输出每孔表")
    _add_common(qparse)
    qparse.add_argument("--xls", required=True, metavar="PATH")
    _add_qpcr_raw_args(qparse)
    qparse.add_argument(
        "--exp", dest="exp_id", default=None, metavar="EXP_ID",
        help="复制落盘时的所属实验（--copy-raw 用；省略则不落盘）",
    )

    qjoin = qsub.add_parser("join", help="join 板设计并报 qc 差异")
    _add_common(qjoin)
    qjoin.add_argument("--xls", required=True, metavar="PATH")
    qjoin.add_argument("--design", required=True, metavar="PATH", help="板对象 .json 或 7 列 .csv")
    _add_qpcr_raw_args(qjoin)
    qjoin.add_argument(
        "--exp", dest="exp_id", default=None, metavar="EXP_ID",
        help="复制落盘时的所属实验（--copy-raw 用；省略则不落盘）",
    )

    qcompute = qsub.add_parser("compute", help="按口径聚合 ΔCt / ΔΔCt / 相对表达量")
    _add_common(qcompute)
    qcompute.add_argument("--xls", required=True, metavar="PATH")
    qcompute.add_argument("--design", required=True, metavar="PATH")
    _add_qpcr_spec_args(qcompute)
    _add_qpcr_raw_args(qcompute)
    qcompute.add_argument(
        "--exp", dest="exp_id", default=None, metavar="EXP_ID",
        help="复制落盘时的所属实验（--copy-raw 用；省略则不落盘）",
    )

    qproject = qsub.add_parser("project", help="把 qpcr-results.json 投影成三份 CSV")
    _add_common(qproject)
    qproject.add_argument("--results", required=True, metavar="PATH", help="qpcr-results.json")
    qproject.add_argument(
        "--xls", default=None, metavar="PATH", help="可选：同一 .xls，用于 A 视图逐循环曲线"
    )

    qrun = qsub.add_parser("run", help="parse → join → compute → project 一条龙")
    _add_common(qrun)
    qrun.add_argument("--xls", required=True, metavar="PATH")
    qrun.add_argument("--design", required=True, metavar="PATH")
    _add_qpcr_spec_args(qrun)
    _add_qpcr_raw_args(qrun)
    qrun.add_argument(
        "--exp", dest="exp_id", default=None, metavar="EXP_ID",
        help="所属实验 exp_id（--save-record 时必填）",
    )
    qrun.add_argument(
        "--save-record", dest="save_record", action="store_true",
        help="把结果写成一条 kind=qpcr 的实验记录（进 records/，不进 runs/）",
    )

    qrna = qsub.add_parser("rna", help="RNA 测量记录（准备阶段）")
    _add_common(qrna)
    qrna_sub = qrna.add_subparsers(dest="sub", required=True)

    qrna_add = qrna_sub.add_parser("add", help="录入一次 RNA 测量（可附照片）")
    _add_common(qrna_add)
    qrna_add.add_argument("--exp", required=True, dest="exp_id")
    qrna_add.add_argument("--sample", required=True, dest="sample_id")
    qrna_add.add_argument("--conc", required=True, type=float, metavar="NG_PER_UL")
    qrna_add.add_argument("--a260-280", dest="a260_280", type=float, default=None)
    qrna_add.add_argument("--a260-230", dest="a260_230", type=float, default=None)
    qrna_add.add_argument("--date", dest="measured_date", default=None, metavar="YYYY-MM-DD")
    qrna_add.add_argument("--source", choices=RNA_SOURCES, default="手打")
    qrna_add.add_argument("--photo", default=None, metavar="PATH", help="测量照片，复制进 assets/rna/")
    qrna_add.add_argument("--notes", default=None)

    qrna_list = qrna_sub.add_parser("list", help="列出 RNA 测量记录")
    _add_common(qrna_list)
    qrna_list.add_argument("--exp", required=True, dest="exp_id")
    qrna_list.add_argument("--sample", default=None, dest="sample_id")

    qprep = qsub.add_parser("prep", help="准备阶段计算（RNA 稀释 / 引物 / Master Mix）")
    _add_common(qprep)
    qprep_sub = qprep.add_subparsers(dest="sub", required=True)

    qprep_rna = qprep_sub.add_parser("rna", help="RNA 稀释到目标浓度并给出取液量")
    _add_common(qprep_rna)
    qprep_rna.add_argument("--exp", default=None, dest="exp_id")
    qprep_rna.add_argument("--sample", default=None, dest="sample_id")
    qprep_rna.add_argument("--conc", type=float, default=None, metavar="NG_PER_UL")
    qprep_rna.add_argument(
        "--target-conc", dest="target_conc", type=float,
        default=DEFAULT_RNA_TARGET_CONC_NG_UL, metavar="NG_PER_UL",
    )
    qprep_rna.add_argument(
        "--target-amount", dest="target_amount", type=float,
        default=DEFAULT_RNA_TARGET_AMOUNT_NG, metavar="NG",
    )
    qprep_rna.add_argument("--a260-280", dest="a260_280", type=float, default=None)
    qprep_rna.add_argument("--a260-230", dest="a260_230", type=float, default=None)

    qprep_primer = qprep_sub.add_parser("primer", help="引物储存液 → 工作液")
    _add_common(qprep_primer)
    qprep_primer.add_argument("--stock", type=float, default=DEFAULT_PRIMER_STOCK_UM, metavar="UM")
    qprep_primer.add_argument("--working", type=float, default=DEFAULT_PRIMER_WORKING_UM, metavar="UM")
    qprep_primer.add_argument(
        "--volume", dest="final_volume", type=float,
        default=DEFAULT_PRIMER_WORKING_VOLUME_UL, metavar="UL",
    )

    qprep_mix = qprep_sub.add_parser("master-mix", help="qPCR Master Mix 总量（+2 孔 overage）")
    _add_common(qprep_mix)
    qprep_mix.add_argument("--wells", required=True, type=int)
    qprep_mix.add_argument(
        "--overage", type=int, default=DEFAULT_MASTER_MIX_OVERAGE_WELLS,
    )

    # b-663：更新入口（与 GUI「检查更新」共用 adapters.updater）。
    update = groups.add_parser("update", help="检查并安装新版本")
    _add_common(update)
    update.add_argument(
        "--source", default=None,
        help="发布源根地址（默认读 ~/.toxlib/installer.json）",
    )
    update.add_argument(
        "--check-only", dest="check_only", action="store_true",
        help="只查版并报告，不动任何文件",
    )

    return parser


# --------------------------------------------------------------------------- #
# exposure（环境暴露基准与换算，b-425）
# --------------------------------------------------------------------------- #
def _environment_repository(
    root: Path, explicit_shared: Optional[str] = None
) -> BaselineRepository:
    return get_baseline_repository(
        root, shared_root=_shared_library_root(explicit_shared)
    )


def _parse_multipliers(spec: Optional[str]) -> Optional[list[float]]:
    if spec is None or not str(spec).strip():
        return None
    values: list[float] = []
    for part in re.split(r"[,，\s]+", str(spec).strip()):
        if not part:
            continue
        try:
            values.append(float(part))
        except ValueError:
            raise CliError(
                "E_USAGE", f"倍数区间不合法：{spec!r}", hint="例：0.1,1,10,100"
            ) from None
    if not values:
        raise CliError("E_USAGE", "倍数区间不能为空")
    return values


def cmd_exposure_baseline_add(args: argparse.Namespace) -> tuple[Any, list]:
    """登记一条环境基准（append-only；默认要求共享库，同 compound import）。"""
    layer = getattr(args, "layer", None)
    explicit_shared = getattr(args, "shared", None)
    if layer == "project" and explicit_shared:
        raise CliError("E_USAGE", "--layer project 与 --shared 不能同时给")
    shared_root = _shared_library_root(explicit_shared, layer)
    if shared_root is None and layer != "project":
        raise CliError(
            "E_SHARED_LIBRARY_UNSET",
            "未设置跨项目共享库位置；环境基准默认写共享库，才能跨项目复用",
            hint="在 toxlib 设置 → 存储位置 里选择共享库，"
            "或加 --shared <路径>，或加 --layer project 写项目内",
        )

    warnings: list[dict] = []
    doi = normalize_doi(getattr(args, "doi", None))
    source = None
    doi_check = None
    if doi:
        source = Citation(
            doi=doi,
            title=getattr(args, "doi_title", None),
            year=getattr(args, "doi_year", None),
        )
        if not getattr(args, "no_doi_check", False):
            doi_check = get_doi_checker().check(doi)
            if doi_check.verdict != "exists":
                warnings.append(
                    _warn(
                        "W_DOI_UNCONFIRMED",
                        f"DOI 校验结论：{doi_check.verdict}（不阻断保存）",
                        {
                            "doi": doi,
                            "verdict": doi_check.verdict,
                            "checked_at": doi_check.checked_at,
                            "source": doi_check.source,
                            "warnings": doi_check.warnings,
                        },
                    )
                )

    baseline = EnvironmentalBaseline(
        id=str(getattr(args, "id", "") or "").strip(),
        compound={"id": args.compound, "name": args.name},
        medium=args.medium,
        concentration=args.concentration,
        unit=args.unit,
        site=getattr(args, "site", None),
        sampled_at=getattr(args, "sampled_at", None),
        basis=getattr(args, "basis", None),
        source=source,
        doi_check=doi_check,
        notes=getattr(args, "notes", None),
    )
    with _project_session(args, write=True) as (root, _store):
        repository = get_baseline_repository(root, shared_root=shared_root)
        baseline = repository.add(baseline)
        layer_name = repository.layer_of(baseline.id)
    return {
        "baseline": baseline_payload(baseline),
        "layer": layer_name,
        "shared_library": str(shared_root) if shared_root is not None else None,
    }, warnings


def cmd_exposure_baseline_list(args: argparse.Namespace) -> tuple[Any, list]:
    root = _resolve_root(getattr(args, "project", None))
    repository = _environment_repository(root, getattr(args, "shared", None))
    query = getattr(args, "q", None)
    site = str(getattr(args, "site", None) or "").strip().casefold()
    after = str(getattr(args, "sampled_after", None) or "").strip()
    before = str(getattr(args, "sampled_before", None) or "").strip()
    items: list[dict[str, Any]] = []
    for baseline in repository.list(
        include_archived=bool(getattr(args, "include_archived", False))
    ):
        payload = baseline_payload(baseline)
        if query:
            haystack = " ".join(
                [
                    str(payload.get("id") or ""),
                    str(payload.get("site") or ""),
                    json.dumps(payload.get("compound") or {}, ensure_ascii=False),
                ]
            )
            if query not in haystack:
                continue
        if site and site not in str(payload.get("site") or "").casefold():
            continue
        if after or before:
            sampled = str(payload.get("sampled_at") or "").strip()
            if not sampled or (after and sampled < after) or (before and sampled > before):
                continue
        items.append(payload)
    return items, []


def cmd_exposure_baseline_show(args: argparse.Namespace) -> tuple[Any, list]:
    root = _resolve_root(getattr(args, "project", None))
    repository = _environment_repository(root, getattr(args, "shared", None))
    baseline = repository.get(args.id)
    if baseline is None:
        raise CliError("E_ENTITY_NOT_FOUND", f"环境基准不存在：{args.id}")
    return {"baseline": baseline_payload(baseline), "layer": repository.layer_of(baseline.id)}, []


def cmd_exposure_baseline_ref(args: argparse.Namespace) -> tuple[Any, list]:
    """把一条环境基准引用到 Study 或某个 Experiment：**存 id + 引用时快照**（b-440）。

    ``--exp`` 不给时引用到 Study（``study.exposure_baselines``）。引用只新增，
    同一 id 重复引用被拒（E_DUPLICATE）；实体 append-only 语义不变。
    """
    with _project_session(args, write=True) as (root, store):
        repository = _environment_repository(root, getattr(args, "shared", None))
        baseline = repository.get(args.id)
        if baseline is None:
            raise CliError(
                "E_ENTITY_NOT_FOUND",
                f"环境基准不存在：{args.id}",
                hint="先看 toxlib exposure baseline-list",
            )
        ref = make_baseline_ref(baseline)
        exp_id = getattr(args, "exp_id", None)
        if exp_id:
            project = store.load()
            experiment, entry, path = _find_experiment(root, project, exp_id)
            refs = list(experiment.exposure_baselines or [])
            if any(item.id == ref.id for item in refs):
                raise CliError(
                    "E_DUPLICATE",
                    f"实验 {exp_id} 已引用环境基准 {ref.id}",
                    hint="同一基准只引用一次；换了采样就换一条基准",
                )
            refs.append(ref)
            experiment.exposure_baselines = refs
            _raise_if_invalid(experiment, entry.file)
            _save_experiment(root, path, experiment, False)
            target: dict[str, Any] = {"target": "experiment", "exp_id": exp_id}
        else:
            project = store.load()
            refs = list(project.study.exposure_baselines or [])
            if any(item.id == ref.id for item in refs):
                raise CliError(
                    "E_DUPLICATE",
                    f"Study 已引用环境基准 {ref.id}",
                    hint="同一基准只引用一次；换了采样就换一条基准",
                )
            refs.append(ref)
            project.study.exposure_baselines = refs
            store.save(project)
            target = {"target": "study"}
        return {**target, "ref": ref.to_dict()}, []


def cmd_exposure_methods(args: argparse.Namespace) -> tuple[Any, list]:
    methods = registered_koc_methods()
    verified = sum(1 for method in methods if method.verified)
    return {
        "methods": [method_payload(method) for method in methods],
        "default_multipliers": list(DEFAULT_MULTIPLIERS),
        "note": (
            f"{len(methods)} 条 logKoc 经验式：{verified} 条已核验、"
            f"{len(methods) - verified} 条未核验；出处与适用域见各条 note。"
        ),
    }, []


def cmd_exposure_convert(args: argparse.Namespace) -> tuple[Any, list]:
    """按一条环境基准换算并落一条项目级记录（``baselines/``）。"""
    explicit_shared = getattr(args, "shared", None)
    multipliers = _parse_multipliers(getattr(args, "multipliers", None))
    level_doi = normalize_doi(getattr(args, "level_doi", None)) or None
    logkow_doi = normalize_doi(getattr(args, "logkow_doi", None)) or None
    for label, doi in (("倍数依据", level_doi), ("logKow 来源", logkow_doi)):
        if doi and not is_valid_doi(doi):
            raise CliError("E_USAGE", f"{label} DOI 格式不合法：{doi!r}")
    out_unit = str(getattr(args, "out_unit", None) or "ug/l")
    warnings: list[dict] = []
    level_doi_check = None
    logkow_doi_check = None
    if not getattr(args, "no_doi_check", False):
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
                        {
                            "doi": check.doi,
                            "verdict": check.verdict,
                            "checked_at": check.checked_at,
                            "source": check.source,
                            "warnings": check.warnings,
                        },
                    )
                )

    with _project_session(args, write=True) as (root, _store):
        repository = get_baseline_repository(
            root, shared_root=_shared_library_root(explicit_shared)
        )
        baseline = repository.get(args.baseline)
        if baseline is None:
            raise CliError(
                "E_ENTITY_NOT_FOUND",
                f"环境基准不存在：{args.baseline}",
                hint="先看 toxlib exposure baseline-list",
            )

        estimate = None
        method = None
        koc = getattr(args, "koc", None)
        partition = None
        if baseline.medium in SOLID_MEDIA:
            if getattr(args, "f_oc", None) is None:
                raise CliError("E_USAGE", "沉积物 / 土壤基准换算需要 --f-oc")
            if koc is None:
                if getattr(args, "logkow", None) is None or not getattr(args, "method", None):
                    raise CliError(
                        "E_USAGE", "缺少 --koc；改用 --logkow + --method 由经验式估算"
                    )
                estimate = estimate_koc(args.method, args.logkow)
                koc = estimate.koc
            elif getattr(args, "method", None):
                method = get_koc_method(args.method)
            basis = getattr(args, "basis", None) or baseline.basis
            if not basis:
                raise CliError(
                    "E_CALC_INVALID",
                    "沉积物 / 土壤基准必须指明干重或湿重（--basis 或基准自带 basis）",
                )
            doc_kg_l = getattr(args, "doc", None)
            logkow_value = getattr(args, "logkow", None)
            if doc_kg_l is not None and logkow_value is None:
                raise CliError(
                    "E_USAGE",
                    "DOC 校正需要 --logkow：k_doc = 0.08 × Kow（Burkhard 2000），"
                    "请同时给出 --logkow；或去掉 --doc 不做 DOC 校正",
                )
            partition = equilibrium_partitioning(
                baseline.concentration,
                baseline.unit,
                args.f_oc,
                koc,
                medium=baseline.medium,
                basis=basis,
                doc_kg_l=doc_kg_l,
                logkow=logkow_value,
                mw_g_mol=getattr(args, "mw", None),
                out_unit=out_unit,
            )
            base = {
                "concentration": partition.c_free,
                "unit": partition.c_free_unit,
                "medium": partition.medium,
                "basis": partition.basis,
            }
        else:
            converted = convert_concentration(baseline.concentration, baseline.unit, out_unit)
            base = {
                "concentration": converted,
                "unit": out_unit,
                "medium": baseline.medium,
                "basis": baseline.basis,
            }
            if getattr(args, "logkow", None) is not None:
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
        payload = conversion_payload(
            baseline,
            partition=partition,
            estimate=estimate,
            method=method,
            koc=koc,
            f_oc=getattr(args, "f_oc", None),
            doc_kg_l=getattr(args, "doc", None),
            mw_g_mol=getattr(args, "mw", None),
            logkow=getattr(args, "logkow", None),
            logkow_doi=logkow_doi,
            logkow_doi_check=logkow_doi_check,
            levels=levels,
            base=base,
            level_doi=level_doi,
            level_doi_check=level_doi_check,
        )
        if not getattr(args, "no_record", False):
            record_id = get_record_channel(
                root, key="exposure_baselines"
            ).write(payload)
            payload["record_id"] = record_id
        return payload, warnings


def cmd_exposure_records_list(args: argparse.Namespace) -> tuple[Any, list]:
    # b-872：GUI 侧 exposure_records 已按 manifest.kind=exposure_calculation 过滤
    # （``baselines/`` 与溶液配制产物共用目录）；CLI 复用同一函数，不另写判据。
    from adapters.ui.server import exposure_records

    root = _resolve_root(getattr(args, "project", None))
    return exposure_records(str(root))


def cmd_exposure_record_show(args: argparse.Namespace) -> tuple[Any, list]:
    from adapters.ui.server import ApiError, exposure_record

    root = _resolve_root(getattr(args, "project", None))
    try:
        return exposure_record(str(root), args.record_id)
    except ApiError as exc:
        raise CliError(exc.code, exc.message, hint=exc.hint, details=exc.details) from None


# --------------------------------------------------------------------------- #
# record（实验记录：绑定一个 experiment、不进 runs，b-557 / b-583）
# --------------------------------------------------------------------------- #
def _record_date(value: Optional[str], flag: str) -> Optional[str]:
    """日期参数只收 ``YYYY-MM-DD``；空值按未填处理。"""
    if value is None or str(value).strip() == "":
        return None
    text = str(value).strip()
    try:
        return datetime.strptime(text, "%Y-%m-%d").date().isoformat()
    except ValueError:
        raise CliError(
            "E_USAGE", f"{flag} 需要 YYYY-MM-DD：{text}", hint="例：2026-12-05"
        ) from None


def _read_long_table(path: Optional[str]) -> list[dict]:
    """读入长表：``--data <file>`` 或 ``--data -``（stdin）；不给则空表。"""
    if not path:
        return []
    if path == "-":
        blob = sys.stdin.buffer.read()
    else:
        source = Path(path).expanduser()
        if not source.is_file():
            raise CliError("E_IO", f"长表文件不存在：{path}", exit_code=2)
        blob = source.read_bytes()
    try:
        return decode_long_table(blob)
    except (UnicodeDecodeError, ValueError) as exc:
        raise CliError("E_SCHEMA_INVALID", f"长表解析失败：{exc}") from None


def _add_record_lc50_arguments(parser: argparse.ArgumentParser) -> None:
    """record add / revise 的 LC50 录入参数旗标（092249）。"""
    parser.add_argument(
        "--log-base",
        dest="log_base",
        default=None,
        metavar="BASE",
        help="LC50 对数底：10（默认）/ e（自然对数）/ 大于 1 的数；仅 --kind lc50，与 --lc50 互斥",
    )
    parser.add_argument(
        "--level",
        dest="level",
        type=float,
        default=None,
        metavar="LEVEL",
        help="LCx 概率档 (0,1)：LC10=0.1、LC50=0.5（默认）、LC90=0.9；仅 --kind lc50，与 --lc50 互斥",
    )
    parser.add_argument(
        "--lc50",
        dest="lc50_opt",
        default=None,
        metavar="JSON|FILE",
        help='整个 lc50 对象（JSON 或文件）：{"log_base":10|"e"|>1,"level":0.1..0.9}；仅 --kind lc50，与 --log-base/--level 互斥',
    )


def _record_lc50_args(
    args: argparse.Namespace,
    kind: Any,
    prior: Any = None,
) -> Optional[dict[str, Any]]:
    """把 ``--log-base`` / ``--level`` / ``--lc50`` 合并校验成顶层 ``lc50`` 对象（092249）。

    - kind 不是 ``lc50`` 却给了任一旗标 → ``E_USAGE``；
    - kind=lc50 且无旗标：add 返回 ``None``（不写顶层 lc50），revise 返回 ``prior``（沿用旧值）；
    - ``--lc50`` 与 ``--log-base`` / ``--level`` 互斥 → ``E_USAGE``；``--lc50`` 坏 JSON 走
      ``_read_json_arg``（``E_SCHEMA_INVALID``）；
    - 只给 ``--log-base`` / ``--level`` 时以旧 lc50 为底、显式旗标覆盖，缺键由
      ``normalize_lc50`` 补默认 10 / 0.5；非法值（底 ≤ 1、level 越界等）→ ``E_USAGE``。
    """
    log_base = getattr(args, "log_base", None)
    level = getattr(args, "level", None)
    lc50_opt = getattr(args, "lc50_opt", None)
    flags_given = log_base is not None or level is not None or lc50_opt is not None
    if kind != "lc50":
        if flags_given:
            raise CliError(
                "E_USAGE",
                "--log-base / --level / --lc50 仅用于 --kind lc50",
            )
        return None
    if not flags_given:
        return prior
    if lc50_opt is not None and (log_base is not None or level is not None):
        raise CliError(
            "E_USAGE",
            "--lc50 与 --log-base / --level 互斥，不能同时给出",
        )
    try:
        if lc50_opt is not None:
            raw = _read_json_arg(lc50_opt, "--lc50")
            return normalize_lc50(raw)
        merged = dict(prior) if isinstance(prior, dict) else {}
        if log_base is not None:
            merged["log_base"] = log_base
        if level is not None:
            merged["level"] = level
        return normalize_lc50(merged)
    except ValueError as exc:
        raise CliError("E_USAGE", str(exc)) from None



def _add_record_antioxidant_arguments(parser: argparse.ArgumentParser) -> None:
    """record add / revise 的抗氧化酶活性对象旗标（b-1550）。"""
    parser.add_argument(
        "--antioxidant",
        dest="antioxidant_opt",
        default=None,
        metavar="JSON|FILE",
        help='整个 antioxidant 对象（JSON 或文件）：{"assay":"BCA",...} 或含 imports[]；仅 --kind antioxidant_enzyme',
    )


def _record_antioxidant_arg(
    args: argparse.Namespace,
    kind: Any,
    prior: Any = None,
) -> Optional[dict[str, Any]]:
    """--antioxidant 合并校验（b-1550，照 lc50 先例）：仅 antioxidant_enzyme 可用。"""
    raw_flag = getattr(args, "antioxidant_opt", None)
    if kind != "antioxidant_enzyme":
        if raw_flag is not None:
            raise CliError("E_USAGE", "--antioxidant 仅用于 --kind antioxidant_enzyme")
        return None
    if raw_flag is None:
        return prior
    try:
        raw = _read_json_arg(raw_flag, "--antioxidant")
        return normalize_antioxidant(raw)
    except ValueError as exc:
        raise CliError("E_USAGE", str(exc)) from None

def _record_refs(args: argparse.Namespace) -> dict:
    # b-769：``records`` 是关联的其他实验记录 id（结果录入 → 所属记录）。
    return {
        "plates": list(getattr(args, "plate", None) or []),
        "reagents": list(getattr(args, "reagent", None) or []),
        "entities": list(getattr(args, "entity", None) or []),
        "samples": list(getattr(args, "sample", None) or []),
        "records": list(getattr(args, "record_ref", None) or []),
    }


def _record_photos(
    root: Path,
    project: Any,
    args: argparse.Namespace,
    meta: dict[str, Any],
    *,
    write: bool,
) -> tuple[list[dict[str, str]], bool]:
    """把 ``--photo`` 指向的文件复制进 ``assets/records/`` 并返回记录里的引用列表。"""
    photos: list[dict[str, str]] = []
    seen_photos: set[tuple[str, str]] = set()
    asset_added = False
    sample = next(iter(getattr(args, "sample", None) or []), "record")
    measured = str(meta.get("date") or date.today().isoformat())
    for photo_path in getattr(args, "photo", None) or []:
        photo, added = copy_photo(
            root,
            project,
            _qpcr_input_file(photo_path, "--photo"),
            dest_dir="assets/records",
            sample_id=sample,
            measured_date=measured,
            kind="record_photo",
            added_at=_now_iso(),
            write=write,
            max_bytes=MAX_PHOTO_BYTES,
            allowed_suffixes=PHOTO_SUFFIXES,
        )
        # b-1405（C2）：同一条记录重复 --photo 同一张（path + sha256 相同）只记一条。
        key = (str(photo.get("path") or ""), str(photo.get("sha256") or ""))
        if key in seen_photos:
            asset_added = asset_added or added
            continue
        seen_photos.add(key)
        photos.append(photo)
        asset_added = asset_added or added
    return photos, asset_added


def cmd_record_add(args: argparse.Namespace) -> tuple[Any, list]:
    """写一条实验记录：过程信息 + 长表（``records/<record_id>/``）。"""
    rows = _read_long_table(getattr(args, "data", None))
    meta = {
        "experiment": getattr(args, "experiment", None),
        "kind": args.kind,
        # b-1535 attempt-3：真实实验日期，新建不默认今天；区间落 date=开始日 + date_end=结束日。
        "date": _record_date(getattr(args, "date", None), "--date"),
        "date_end": _record_date(getattr(args, "date_end", None), "--date-end"),
        "operator": getattr(args, "operator", None),
        "purpose": getattr(args, "purpose", None),
        "summary": getattr(args, "summary", None),
        "timepoint": getattr(args, "timepoint", None),
        "notes": getattr(args, "notes", None),
        "method": getattr(args, "method", None),
        "instrument": getattr(args, "instrument", None),
        "title": getattr(args, "title", None),
        "objective_text": getattr(args, "objective_text", None),
        "materials_text": getattr(args, "materials_text", None),
        "results_text": getattr(args, "results_text", None),
        "analysis_text": getattr(args, "analysis_text", None),
        "refs": _record_refs(args),
    }
    # 092249：LC50 录入参数（仅 kind=lc50 且给旗标时落顶层 lc50；CLI 不触发分析）。
    meta["lc50"] = _record_lc50_args(args, meta["kind"])
    # b-1550：抗氧化酶活性对象（仅 kind=antioxidant_enzyme 且给 --antioxidant 时落盘）。
    meta["antioxidant"] = _record_antioxidant_arg(args, meta["kind"])
    dry_run = bool(getattr(args, "dry_run", False))
    with _project_session(args, write=True) as (root, store):
        project = store.load()
        photos, photos_added = _record_photos(
            root, project, args, meta, write=not dry_run
        )
        if photos:
            meta["photos"] = photos
        if dry_run:
            return (
                {
                    "experiment": meta["experiment"],
                    "kind": meta["kind"],
                    "date": meta["date"],
                    "rows": len(rows),
                    "photos": photos,
                    "written": False,
                    "would_write": ["records/"],
                    **({"lc50": meta["lc50"]} if meta.get("lc50") is not None else {}),
                    **({"antioxidant": meta["antioxidant"]} if meta.get("antioxidant") is not None else {}),
                },
                [],
            )
        channel = get_record_channel(root, key=RECORD_CHANNEL_KEY_EXPERIMENTS)
        try:
            record_id = channel.write({"meta": meta, "rows": rows})
        except ValueError as exc:
            raise CliError("E_USAGE", str(exc)) from None
        if photos_added:
            store.save(project)
    return (
        {
            "record_id": record_id,
            "path": f"records/{record_id}",
            "experiment": meta["experiment"],
            "kind": meta["kind"],
            "date": meta["date"],
            "date_end": meta.get("date_end"),
            "rows": len(rows),
            "photos": photos,
            "written": True,
            **({"lc50": meta["lc50"]} if meta.get("lc50") is not None else {}),
            **({"antioxidant": meta["antioxidant"]} if meta.get("antioxidant") is not None else {}),
        },
        [],
    )


def cmd_record_list(args: argparse.Namespace) -> tuple[Any, list]:
    """列出实验记录；可按 exp / kind / 日期区间 / 关键词过滤。

    ``--exp`` 必填：具体 ``exp_id`` 只列该实验；字面量 ``all`` 才列全部记录。
    与 ``GET /api/records`` 同口径（不传 exp 直接报错）。
    """
    root = _resolve_root(getattr(args, "project", None))
    items = get_record_channel(root, key=RECORD_CHANNEL_KEY_EXPERIMENTS).list(
        include_history=bool(getattr(args, "history", False))
    )
    exp = str(getattr(args, "experiment", None) or "").strip()
    if not exp:
        raise CliError("E_USAGE", "缺少 --exp：请给出实验 exp_id 或 all")
    if exp != "all":
        items = [item for item in items if item.get("experiment") == exp]
    kind = getattr(args, "kind", None)
    if kind:
        items = [item for item in items if item.get("kind") == kind]
    since = _record_date(getattr(args, "since", None), "--since")
    until = _record_date(getattr(args, "until", None), "--until")
    if since or until:
        filtered = []
        for item in items:
            item_date = str(item.get("date") or "")
            if not item_date:
                continue
            # b-1535 attempt-3：日期区间按「与 [since, until] 有交集」匹配：
            # 开始日 <= until 且 结束日（date_end 缺失取开始日）>= since。
            item_end = str(item.get("date_end") or item_date)
            if since and item_end < since:
                continue
            if until and item_date > until:
                continue
            filtered.append(item)
        items = filtered
    query = getattr(args, "query", None)
    if query:
        needle = str(query)
        items = [
            item
            for item in items
            if needle in json.dumps(item, ensure_ascii=False)
        ]
    return items, []


def cmd_record_show(args: argparse.Namespace) -> tuple[Any, list]:
    """查看一条实验记录：过程信息 + 每张表（表名 / 指标名）+ 前 N 行预览。"""
    root = _resolve_root(getattr(args, "project", None))
    record = get_record_channel(root, key=RECORD_CHANNEL_KEY_EXPERIMENTS).read(
        args.record_id
    )
    if record is None:
        raise CliError("E_NOT_FOUND", f"实验记录不存在：{args.record_id}")
    rows = record.get("rows") or []
    preview = int(getattr(args, "preview", 10) or 0)
    return (
        {
            "record": record.get("payload") or {},
            "rows": rows,
            "row_count": len(rows),
            "preview": rows[: max(preview, 0)],
            # b-844：每条表一段（表号 / 表名 / 指标名 / 行），多表记录不会只剩表 1。
            "tables": [
                {
                    "index": item.get("index"),
                    "file": item.get("file"),
                    "name": item.get("name") or "",
                    "series": item.get("series") or [],
                    "row_count": len(item.get("rows") or []),
                    "rows": item.get("rows") or [],
                }
                for item in (record.get("tables") or [])
            ],
            "damaged": record.get("damaged") or [],
        },
        [],
    )


def cmd_record_export(args: argparse.Namespace) -> tuple[Any, list]:
    """把一条实验记录导成 xlsx（一条记录一个工作簿，按指标分 sheet）。"""
    root = _resolve_root(getattr(args, "project", None))
    record = get_record_channel(root, key=RECORD_CHANNEL_KEY_EXPERIMENTS).read(
        args.record_id
    )
    if record is None:
        raise CliError("E_NOT_FOUND", f"实验记录不存在：{args.record_id}")
    if not getattr(args, "out", None):
        raise CliError(
            "E_USAGE", "record export 需要 --out PATH.xlsx", hint="给出输出文件路径"
        )
    out = Path(args.out).expanduser()
    if out.exists() and not getattr(args, "force", False):
        raise CliError(
            "E_USAGE", f"目标文件已存在：{out}", hint="加 --force 覆盖"
        )
    tables = record.get("tables") or []
    sheets = write_record_xlsx(
        out,
        record.get("payload") or {},
        record.get("rows") or [],
        tables if len(tables) > 1 else None,
    )
    return (
        {
            "record_id": args.record_id,
            "out": str(out),
            "sheets": sheets,
            "written": True,
        },
        [],
    )


def cmd_record_revise(args: argparse.Namespace) -> tuple[Any, list]:
    """修订一条实验记录：只增不改，写新版本并记 ``supersedes``。

    未显式给出的过程信息与长表**沿用旧版本**（``record add`` 的语义是全新写一条，
    修订则是「在旧版本基础上改几处」）。
    """
    rows_supplied = getattr(args, "data", None) is not None
    new_rows = _read_long_table(getattr(args, "data", None)) if rows_supplied else None
    refs_supplied = any(
        getattr(args, field, None) is not None
        for field in ("plate", "reagent", "entity", "sample", "record_ref")
    )
    photos_supplied = getattr(args, "photo", None) is not None
    dry_run = bool(getattr(args, "dry_run", False))
    with _project_session(args, write=True) as (root, store):
        project = store.load()
        channel = get_record_channel(root, key=RECORD_CHANNEL_KEY_EXPERIMENTS)
        old = channel.read(args.record_id)
        if old is None:
            raise CliError("E_NOT_FOUND", f"实验记录不存在：{args.record_id}")
        if not hasattr(channel, "revise"):
            raise CliError("E_UNSUPPORTED", "该记录通道不支持修订")
        prior = old.get("payload") or {}
        meta = {
            "experiment": (
                args.experiment if args.experiment is not None else prior.get("experiment")
            ),
            "kind": args.kind if args.kind is not None else prior.get("kind"),
            "date": (
                _record_date(args.date, "--date")
                if args.date is not None
                else prior.get("date")
            ),
            "date_end": (
                _record_date(getattr(args, "date_end", None), "--date-end")
                if getattr(args, "date_end", None) is not None
                else prior.get("date_end")
            ),
            "operator": (
                args.operator if args.operator is not None else prior.get("operator")
            ),
            "purpose": args.purpose if args.purpose is not None else prior.get("purpose"),
            "summary": args.summary if args.summary is not None else prior.get("summary"),
            "timepoint": (
                args.timepoint if args.timepoint is not None else prior.get("timepoint")
            ),
            "notes": args.notes if args.notes is not None else prior.get("notes"),
            "method": args.method if args.method is not None else prior.get("method"),
            "instrument": (
                args.instrument if args.instrument is not None else prior.get("instrument")
            ),
            "title": getattr(args, "title", None) if getattr(args, "title", None) is not None else prior.get("title"),
            "objective_text": (
                getattr(args, "objective_text", None)
                if getattr(args, "objective_text", None) is not None
                else prior.get("objective_text")
            ),
            "materials_text": (
                getattr(args, "materials_text", None)
                if getattr(args, "materials_text", None) is not None
                else prior.get("materials_text")
            ),
            "results_text": (
                getattr(args, "results_text", None)
                if getattr(args, "results_text", None) is not None
                else prior.get("results_text")
            ),
            "analysis_text": (
                getattr(args, "analysis_text", None)
                if getattr(args, "analysis_text", None) is not None
                else prior.get("analysis_text")
            ),
            "refs": _record_refs(args) if refs_supplied else (prior.get("refs") or {}),
        }
        # 092249：修订时省略 lc50 旗标沿用旧值；--lc50 整体替换；--log-base/--level 覆盖式合并。
        effective_kind = args.kind if args.kind is not None else prior.get("kind")
        meta["lc50"] = _record_lc50_args(args, effective_kind, prior.get("lc50"))
        meta["antioxidant"] = _record_antioxidant_arg(
            args, effective_kind, prior.get("antioxidant")
        )
        photos: list[dict[str, str]] = []
        photos_added = False
        if photos_supplied:
            photos, photos_added = _record_photos(
                root, project, args, meta, write=not dry_run
            )
            meta["photos"] = photos
        else:
            meta["photos"] = prior.get("photos") or []
        # 未给 --data 时**不传 rows**：让通道沿用旧版本的全部表（多表记录不会塌成表 1）。
        # 给了 --data 又是多表记录则明确报错——CLI 的长表入口只能写一张表，
        # 静默接受会丢掉表 2+。
        prior_tables = old.get("tables") or []
        if rows_supplied and len(prior_tables) > 1:
            raise CliError(
                "E_USAGE",
                f"该记录有 {len(prior_tables)} 张表，--data 只能替换表 1，会丢掉其余表；"
                "请在界面里编辑多表记录，或不给 --data 沿用旧表",
            )
        rows = new_rows if rows_supplied else None
        row_count = (
            len(rows)
            if rows is not None
            else sum(len(item.get("rows") or []) for item in prior_tables)
        )
        if dry_run:
            return (
                {
                    "revises": args.record_id,
                    "experiment": meta["experiment"],
                    "kind": meta["kind"],
                    "date": meta["date"],
                    "rows": row_count,
                    "photos": meta["photos"],
                    "written": False,
                    "would_write": ["records/"],
                    **({"lc50": meta["lc50"]} if meta.get("lc50") is not None else {}),
                    **({"antioxidant": meta["antioxidant"]} if meta.get("antioxidant") is not None else {}),
                },
                [],
            )
        try:
            record_id = channel.revise(
                args.record_id,
                {"meta": meta, **({"rows": rows} if rows is not None else {})},
            )
        except ValueError as exc:
            raise CliError("E_USAGE", str(exc)) from None
        if photos_added:
            store.save(project)
    return (
        {
            "record_id": record_id,
            "revises": args.record_id,
            "path": f"records/{record_id}",
            "experiment": meta["experiment"],
            "kind": meta["kind"],
            "date": meta["date"],
            "date_end": meta.get("date_end"),
            "rows": row_count,
            "written": True,
            **({"lc50": meta["lc50"]} if meta.get("lc50") is not None else {}),
            **({"antioxidant": meta["antioxidant"]} if meta.get("antioxidant") is not None else {}),
        },
        [],
    )


def _record_series_overrides(values: Optional[list[str]]) -> dict[str, list[str]]:
    """``BLOCK=S1,S2`` 列表 → ``{block: [series...]}``。"""
    overrides: dict[str, list[str]] = {}
    for item in values or []:
        block, sep, names = str(item).partition("=")
        if not sep or not block.strip():
            raise CliError(
                "E_USAGE",
                f"--series-override 需要 BLOCK=S1,S2 形式：{item}",
                hint="例：--series-override hyx-ros-45min=MDA",
            )
        overrides[block.strip()] = [name.strip() for name in names.split(",") if name.strip()]
    return overrides


def _record_import_instrument_payload(args: argparse.Namespace, root: Any) -> dict:
    """组装 import-instrument 的 payload（b-1550 增抗氧化计算参数；b-1554 增 --imports 多导入）。"""
    payload: dict[str, Any] = {
        "path": str(root),
        "file": args.file,
        "experiment": args.experiment,
        "plate_id": getattr(args, "plate_id", None),
        "blocks": getattr(args, "blocks", None),
        "series_overrides": _record_series_overrides(getattr(args, "series_overrides", None)),
        "date": getattr(args, "date", None),
    }
    raw_imports = getattr(args, "imports_opt", None)
    if raw_imports:
        if getattr(args, "no_compute", False):
            raise CliError("E_USAGE", "--imports 不能与 --no-compute 同用")
        parsed_imports = _read_json_arg(raw_imports, "--imports")
        if not isinstance(parsed_imports, list) or not parsed_imports:
            raise CliError(
                "E_USAGE",
                "--imports 需要非空 JSON 数组（每项 {file, plate, assay, ...}）",
            )
        items: list[dict[str, Any]] = []
        for index, raw in enumerate(parsed_imports, start=1):
            if not isinstance(raw, dict):
                raise CliError("E_USAGE", f"--imports 第 {index} 项必须是对象")
            items.append(raw)
        clean: dict[str, Any] = {
            "path": payload["path"],
            "experiment": payload["experiment"],
            "date": payload["date"],
            "imports": items,
        }
        return clean
    if not getattr(args, "file", None):
        raise CliError("E_USAGE", "缺少 --file（仪器导出文件）")
    if not getattr(args, "plate_id", None):
        raise CliError("E_USAGE", "缺少 --plate（要 join 的板 id）")
    if getattr(args, "no_compute", False):
        return payload
    params: dict[str, Any] = {}
    raw_params = getattr(args, "params", None)
    if raw_params:
        parsed_params = _read_json_arg(raw_params, "--params")
        if not isinstance(parsed_params, dict):
            raise CliError("E_USAGE", "--params 需要 JSON 对象")
        params.update(parsed_params)
    for attr in (
        "dilution_factor",
        "sample_volume_ul",
        "total_volume_ul",
        "total_volume_ml",
        "reaction_min",
        "incubation_min",
        "k",
        "b",
    ):
        value = getattr(args, attr, None)
        if value is not None:
            params[attr] = value
    control_groups: dict[str, str] = {}
    for item in getattr(args, "control_groups", None) or []:
        role, sep, group = str(item).partition("=")
        if not sep or not role.strip() or not group.strip():
            raise CliError(
                "E_USAGE",
                f"--control-group 需要 ROLE=GROUP 形式：{item}",
                hint="例：--control-group blank1=空白1",
            )
        control_groups[role.strip()] = group.strip()
    standard_concentrations: dict[str, float] = {}
    for item in getattr(args, "standard_concentrations", None) or []:
        group, sep, raw = str(item).partition("=")
        if not sep or not group.strip() or not raw.strip():
            raise CliError(
                "E_USAGE",
                f"--standard-concentration 需要 GROUP=VALUE 形式：{item}",
                hint="例：--standard-concentration SC-1=0.025",
            )
        try:
            standard_concentrations[group.strip()] = float(raw.strip())
        except ValueError:
            raise CliError(
                "E_USAGE",
                f"--standard-concentration 的浓度必须是数字：{item}",
            ) from None
    payload["assay"] = getattr(args, "assay", None) or "auto"
    blocks = getattr(args, "blocks", None) or []
    if blocks:
        if len(blocks) > 1:
            raise CliError(
                "E_USAGE",
                "一份文件只能是一个板的单指标测量（只能指定一个 --block）",
            )
        payload["block"] = blocks[0]
    if params:
        payload["params"] = params
    if control_groups:
        payload["control_groups"] = control_groups
    if standard_concentrations:
        payload["standard_concentrations"] = standard_concentrations
    if getattr(args, "protein_record_id", None):
        payload["protein_record_id"] = getattr(args, "protein_record_id")
    return payload


def cmd_record_import_instrument(args: argparse.Namespace) -> tuple[Any, list]:
    """导入仪器导出文件：默认自动计算抗氧化酶活性；``--no-compute`` 走旧原始行导入。"""
    from adapters.ui.server import (
        instrument_import_commit,
        instrument_import_compute,
        instrument_import_parse,
    )

    root = _resolve_root(getattr(args, "project", None))
    payload = _record_import_instrument_payload(args, root)
    if getattr(args, "dry_run", False):
        if payload.get("imports"):
            results: list[Any] = []
            all_warnings: list[Any] = []
            for item in payload["imports"]:
                merged = {
                    "path": payload["path"],
                    "experiment": payload["experiment"],
                }
                merged.update(item)
                data, warnings = _shared_write(instrument_import_compute, merged)
                results.append(data)
                all_warnings.extend(warnings)
            return {"imports": results}, all_warnings
        if getattr(args, "no_compute", False):
            return _shared_write(instrument_import_parse, payload)
        return _shared_write(instrument_import_compute, payload)
    return _shared_write(instrument_import_commit, payload)


# --------------------------------------------------------------------------- #
# qpcr（S5：解析 / join / 聚合 / 投影，CLI 只调 core，不重算）
# --------------------------------------------------------------------------- #
QPCR_RESULTS_FILE = "qpcr-results.json"


def _qpcr_input_file(path: Optional[str], flag: str) -> Path:
    """输入文件必须存在；缺文件按契约 §5 归 ``E_IO``（环境错误，退 2）。"""
    if not path:
        raise CliError("E_USAGE", f"缺少 {flag} <PATH>", hint=f"给出 {flag} 指向的文件")
    candidate = Path(path).expanduser()
    if not candidate.is_file():
        raise CliError(
            "E_IO",
            f"文件不存在：{path}",
            hint=f"检查 {flag} 的路径",
            exit_code=2,
        )
    return candidate


def _qpcr_copy_raw(args: argparse.Namespace, xls_path: Path) -> dict[str, Any]:
    """把 ``--xls`` 复制进 ``assets/raw/<exp>/`` 并登记 ``AssetRef``（b-752）。

    默认开启；``--no-copy-raw`` 关闭。没有 ``--exp`` 时无从确定 ``assets/raw/<实验id>/``，
    故跳过复制并在返回值里记原因——这样 ``qpcr parse --xls`` 这类无项目调用保持原行为。
    返回段落进 CLI 信封的 ``data.raw``（落盘相对路径 + sha256）。
    """
    if not getattr(args, "copy_raw", True):
        return {"copied": False, "reason": "--no-copy-raw"}
    exp_id = getattr(args, "exp_id", None)
    if not exp_id:
        return {
            "copied": False,
            "reason": "缺少 --exp，无法确定 assets/raw/<实验id>/；加 --exp 或 --no-copy-raw",
        }
    with _project_session(args, write=True) as (root, store):
        project = store.load()
        asset, file_written, asset_added = copy_raw_file(
            root,
            project,
            dest_dir=f"assets/raw/{exp_id}",
            source_path=xls_path,
        )
        if asset_added:
            store.save(project)
    return {
        "copied": True,
        "path": asset.path,
        "sha256": asset.sha256,
        "kind": asset.kind,
        "added_at": asset.added_at,
        "file_written": file_written,
        "asset_added": asset_added,
    }


def _qpcr_design(path: str) -> Any:
    """板设计：``.json`` → 板对象（``Plate``）；``.csv`` → 7 列 CSV 路径原样交给 core。"""
    candidate = _qpcr_input_file(path, "--design")
    suffix = candidate.suffix.lower()
    if suffix == ".csv":
        return str(candidate)
    if suffix == ".json":
        try:
            layout = json.loads(candidate.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise CliError("E_SCHEMA_INVALID", f"设计 JSON 不合法：{exc}")
        if not isinstance(layout, dict):
            raise CliError("E_SCHEMA_INVALID", "设计 JSON 必须是板对象（dict）")
        return Plate.from_dict(layout)
    raise CliError(
        "E_USAGE",
        f"无法识别的设计文件类型：{candidate.name}",
        hint="--design 用板对象 .json 或 7 列 .csv",
    )


def _qpcr_spec(args: argparse.Namespace) -> QpcrSpec:
    """口径参数：未传就用 ``QpcrSpec`` 默认值；传了不支持的值由 core 报错（退 1）。"""
    defaults = QpcrSpec()
    raw_genes = getattr(args, "ref_genes", None)
    if raw_genes is None:
        reference_genes = list(defaults.reference_genes)
    else:
        reference_genes = [item.strip() for item in raw_genes.split(",") if item.strip()]
        if not reference_genes:
            raise CliError("E_USAGE", "--ref-genes 不能为空", hint="如 --ref-genes GAPDH,RPL13")
    ref_agg = getattr(args, "ref_agg", None)
    tech_agg = getattr(args, "tech_agg", None)
    return QpcrSpec(
        reference_genes=reference_genes,
        reference_agg=defaults.reference_agg if ref_agg is None else ref_agg,
        tech_repeat_agg=defaults.tech_repeat_agg if tech_agg is None else tech_agg,
        calibrator=getattr(args, "calibrator", None),
    )


def _qpcr_envelope_warnings(messages: Any) -> list:
    return [
        _warn("W_QPCR_QC", str(message))
        for message in messages or []
    ]


def _qpcr_check_targets(paths: list[Path], force: bool) -> None:
    if force:
        return
    existing = [str(path) for path in paths if path.exists()]
    if existing:
        raise CliError(
            "E_OUTPUT_EXISTS",
            "产物已存在：" + "、".join(existing),
            hint="换 --out 目录，或加 --force 覆盖",
            details={"paths": existing},
        )


def _qpcr_result_summary(written: dict[str, Any], directory: Path) -> tuple[list, dict]:
    standard = written["standard_curve"]
    files = [
        {
            "kind": "amplification",
            "path": str(directory / "A_扩增曲线.csv"),
            "rows": len(written["amplification"]) - 1,
        },
        {
            "kind": "plate_matrix",
            "path": str(directory / "B_96孔状态矩阵.csv"),
            "rows": len(written["plate_matrix"]) - 1,
        },
        {
            "kind": "standard_curve",
            "path": str(directory / "C_标准曲线.csv"),
            "rows": len(standard["rows"]) - 1,
        },
    ]
    summary = {
        "fits": standard["fits"],
        "issues": standard["issues"],
        "n_observations": len(standard["observations"]),
    }
    return files, summary


def _qpcr_design_group_labels(design: Any) -> list[str]:
    """设计侧实际存在的组别标签（板对象 / 7 列 CSV 的「组别」列）。"""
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


def _qpcr_check_calibrator(args: argparse.Namespace, design: Any) -> None:
    """``--calibrator`` 指向的组名必须真实存在于 design；否则退 1。

    core 对「不存在的校准组」按「没有校准组」处理（只警告、退 0）。CLI 侧把
    「用户传错组名」与「本来就没指定」分开：传错就是参数错误，不伪装成成功。
    """
    wanted = getattr(args, "calibrator", None)
    if not wanted:
        return
    labels = _qpcr_design_group_labels(design)
    if wanted in labels:
        return
    shown = "、".join(labels) if labels else "（无）"
    raise CliError(
        "E_USAGE",
        f"校准组 {wanted!r} 不存在于本板；可选组：{shown}",
        hint="--calibrator 用设计里的组别标签（7 列 CSV 的「组别」列或板对象组 name）",
        details={"calibrator": wanted, "available": labels},
    )


def cmd_qpcr_parse(args: argparse.Namespace) -> tuple[Any, list]:
    path = _qpcr_input_file(args.xls, "--xls")
    result = parse_quantstudio_xls(str(path))
    data = {
        "wells": [well.to_dict() for well in result.wells],
        "source": result.source,
        "warnings": list(result.warnings),
        "selfcheck": result.selfcheck,
        "raw": _qpcr_copy_raw(args, path),
    }
    return data, _qpcr_envelope_warnings(result.warnings)


def cmd_qpcr_join(args: argparse.Namespace) -> tuple[Any, list]:
    path = _qpcr_input_file(args.xls, "--xls")
    design = _qpcr_design(args.design)
    plate = parse_quantstudio_xls(str(path))
    joined = join_qpcr_plate(plate, design)
    data = {
        "wells": [item.to_dict() for item in joined.wells],
        "qc": joined.qc,
        "raw": _qpcr_copy_raw(args, path),
    }
    return data, _qpcr_envelope_warnings(joined.warnings)


def cmd_qpcr_compute(args: argparse.Namespace) -> tuple[Any, list]:
    path = _qpcr_input_file(args.xls, "--xls")
    design = _qpcr_design(args.design)
    _qpcr_check_calibrator(args, design)
    spec = _qpcr_spec(args)
    plate = parse_quantstudio_xls(str(path))
    joined = join_qpcr_plate(plate, design)
    result = aggregate_qpcr(joined, spec)
    payload = result.to_dict()
    payload["raw"] = _qpcr_copy_raw(args, path)
    return payload, _qpcr_envelope_warnings(result.qc.get("warnings", []))


def cmd_qpcr_project(args: argparse.Namespace) -> tuple[Any, list]:
    results_path = _qpcr_input_file(args.results, "--results")
    try:
        payload = json.loads(results_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise CliError("E_SCHEMA_INVALID", f"结果 JSON 不合法：{exc}")
    if not isinstance(payload, dict) or not isinstance(payload.get("wells"), list):
        raise CliError(
            "E_SCHEMA_INVALID",
            "结果 JSON 不是 qpcr-results.json（缺少 wells 列表）",
            hint="先用 qpcr compute / qpcr run 产出 qpcr-results.json",
        )
    out = getattr(args, "out", None)
    if not out:
        raise CliError("E_USAGE", "缺少 --out <DIR>", hint="投影 CSV 需要产物目录")
    directory = Path(out).expanduser()
    _qpcr_check_targets(
        [
            directory / "A_扩增曲线.csv",
            directory / "B_96孔状态矩阵.csv",
            directory / "C_标准曲线.csv",
        ],
        bool(getattr(args, "force", False)),
    )
    amplification: dict = {}
    if getattr(args, "xls", None):
        xls_path = _qpcr_input_file(args.xls, "--xls")
        amplification = read_amplification(str(xls_path))
    written = write_projections(str(directory), payload, amplification)
    files, summary = _qpcr_result_summary(written, directory)
    return {
        "directory": str(directory),
        "files": files,
        "standard_curve": summary,
    }, []


def cmd_qpcr_run(args: argparse.Namespace) -> tuple[Any, list]:
    path = _qpcr_input_file(args.xls, "--xls")
    design = _qpcr_design(args.design)
    _qpcr_check_calibrator(args, design)
    spec = _qpcr_spec(args)
    plate = parse_quantstudio_xls(str(path))
    joined = join_qpcr_plate(plate, design)
    result = aggregate_qpcr(joined, spec)
    payload = result.to_dict()
    warnings = _qpcr_envelope_warnings(result.qc.get("warnings", []))
    raw_info = _qpcr_copy_raw(args, path)

    if getattr(args, "save_record", False):
        exp_id = getattr(args, "exp_id", None)
        if not exp_id:
            raise CliError(
                "E_USAGE", "--save-record 需要 --exp <exp_id>",
                hint="结果型产物归实验记录层，必须绑定一个实验",
            )
        rows = qpcr_result_to_rows(result)
        refs: dict[str, list[str]] = {
            "plates": [],
            "reagents": [],
            "entities": [],
            "samples": [],
        }
        if raw_info.get("copied") and raw_info.get("path"):
            refs["raw"] = [raw_info["path"]]
        meta = {
            "experiment": exp_id,
            "kind": "qpcr",
            "date": date.today().isoformat(),
            "summary": (
                f"qPCR 聚合结果（{len(result.groups)} 组×基因，"
                f"{len(result.wells)} 孔）"
            ),
            "notes": qpcr_result_summary_text(result),
            "refs": refs,
        }
        with _project_session(args, write=True) as (root, _store):
            channel = get_record_channel(
                root, key=RECORD_CHANNEL_KEY_EXPERIMENTS
            )
            try:
                record_id = channel.write({"meta": meta, "rows": rows})
            except ValueError as exc:
                raise CliError("E_USAGE", str(exc)) from None
        payload["record"] = {
            "record_id": record_id,
            "path": f"records/{record_id}",
            "rows": len(rows),
        }

    out = getattr(args, "out", None)
    if not out:
        envelope = dict(payload)
        envelope["raw"] = raw_info
        return envelope, warnings

    directory = Path(out).expanduser()
    results_path = directory / QPCR_RESULTS_FILE
    _qpcr_check_targets(
        [
            results_path,
            directory / "A_扩增曲线.csv",
            directory / "B_96孔状态矩阵.csv",
            directory / "C_标准曲线.csv",
        ],
        bool(getattr(args, "force", False)),
    )
    written = write_projections(str(directory), result, read_amplification(str(path)))
    results_path.write_text(
        json.dumps(json_safe(payload), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    files, summary = _qpcr_result_summary(written, directory)
    payload["outputs"] = {"results": str(results_path), "files": files}
    payload["standard_curve"] = summary
    envelope = dict(payload)
    envelope["raw"] = raw_info
    return envelope, warnings


# --------------------------------------------------------------------------- #
# qpcr 准备阶段（S6：RNA 测量记录 / RNA 稀释 / 引物 / Master Mix）
# --------------------------------------------------------------------------- #
def _rna_photo_ref(
    root: Path,
    project: Any,
    photo_path: str,
    sample_id: str,
    measured_date: str,
    *,
    write: bool,
) -> tuple[dict[str, Any], bool]:
    """把照片复制进 ``assets/rna/``，返回记录里的相对引用；``write=False`` 只算路径。

    b-585：实现收口到 ``copy_photo``；RNA 路径传**宽松策略**（不传大小 / 扩展名限制），
    dry-run 与真实写入走同一套冲突去重，报出的路径一致。
    """
    source = _qpcr_input_file(photo_path, "--photo")
    return copy_photo(
        root,
        project,
        source,
        dest_dir="assets/rna",
        sample_id=sample_id,
        measured_date=measured_date,
        kind="rna_photo",
        added_at=_now_iso(),
        write=write,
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
        raise CliError(
            "E_ENTITY_NOT_FOUND",
            f"实验 {exp_id} 里没有组 {sample_id!r} 的 RNA 记录",
            hint="先用 qpcr rna add --exp ... --sample ... 录入",
        )
    return RnaMeasurement.from_dict(records[-1])


def _rna_measurements_from_records(root: Path, exp_id: str) -> list[dict[str, Any]]:
    """记录层（``kind=rna``）→ 旧 ``rna_measurements`` 单条形状（CLI 兼容）。"""
    channel = get_record_channel(root, key=RECORD_CHANNEL_KEY_EXPERIMENTS)
    out: list[dict[str, Any]] = []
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
            out.append(measurement)
    return out


def cmd_qpcr_rna_add(args: argparse.Namespace) -> tuple[Any, list]:
    measured_date = getattr(args, "measured_date", None) or date.today().isoformat()
    with _project_session(args, write=True) as (root, store):
        project = store.load()
        experiment, _entry, _path = _find_experiment(root, project, args.exp_id)
        try:
            record = RnaMeasurement(
                sample_id=args.sample_id,
                concentration_ng_ul=args.conc,
                measured_date=measured_date,
                source=args.source,
                a260_280=getattr(args, "a260_280", None),
                a260_230=getattr(args, "a260_230", None),
                notes=getattr(args, "notes", None),
                created_at=_now_iso(),
            )
        except ValueError as exc:
            raise CliError("E_CALC_INVALID", str(exc)) from None

        photo = None
        asset_added = False
        dry_run = bool(getattr(args, "dry_run", False))
        if getattr(args, "photo", None):
            photo, asset_added = _rna_photo_ref(
                root,
                project,
                args.photo,
                args.sample_id,
                measured_date,
                write=not dry_run,
            )
            record = RnaMeasurement.from_dict({**record.to_dict(), "photo": photo})

        rows = rna_measurement_to_rows(record.to_dict())
        meta = normalize_meta(
            experiment=experiment.exp_id,
            kind="rna",
            date=measured_date,
            operator=None,
            purpose=None,
            summary="RNA 测量",
            notes=getattr(args, "notes", None),
            method=None,
            instrument=None,
            photos=[photo] if photo else None,
            refs=None,
        )
        channel = get_record_channel(root, key=RECORD_CHANNEL_KEY_EXPERIMENTS)
        if dry_run:
            return {
                "exp_id": experiment.exp_id,
                "record": record.to_dict(),
                "photo": photo,
                "count": 0,
                "written": False,
                "would_write": ["records/ (kind=rna)"],
            }, rna_qc_warnings(record.a260_280, record.a260_230)
        record_id = channel.write({"meta": meta, "rows": rows})
        if asset_added:
            store.save(project)
        count = sum(
            1
            for item in channel.list()
            if item.get("kind") == "rna" and item.get("experiment") == experiment.exp_id
        )
        return {
            "exp_id": experiment.exp_id,
            "record_id": record_id,
            "record": record.to_dict(),
            "photo": photo,
            "count": count,
            "written": True,
        }, rna_qc_warnings(record.a260_280, record.a260_230)


def cmd_qpcr_rna_list(args: argparse.Namespace) -> tuple[Any, list]:
    with _project_session(args, write=False) as (root, store):
        project = store.load()
        experiment, _entry, _path = _find_experiment(root, project, args.exp_id)
        records = _rna_measurements_from_records(root, experiment.exp_id)
        if getattr(args, "sample_id", None):
            records = [
                item
                for item in records
                if measurement_group(item) == args.sample_id
            ]
        return {
            "exp_id": experiment.exp_id,
            "measurements": records,
            "count": len(records),
        }, []


def cmd_qpcr_prep_rna(args: argparse.Namespace) -> tuple[Any, list]:
    sample_id = getattr(args, "sample_id", None) or ""
    conc = getattr(args, "conc", None)
    a260_280 = getattr(args, "a260_280", None)
    a260_230 = getattr(args, "a260_230", None)
    if getattr(args, "exp_id", None):
        if not sample_id:
            raise CliError("E_USAGE", "给了 --exp 就要给 --sample", hint="--sample <样本标识>")
        with _project_session(args, write=False) as (root, store):
            project = store.load()
            experiment, _entry, _path = _find_experiment(root, project, args.exp_id)
            record = _latest_rna_measurement(
                _rna_measurements_from_records(root, experiment.exp_id),
                experiment.exp_id,
                sample_id,
            )
        if conc is None:
            conc = record.concentration_ng_ul
        if a260_280 is None:
            a260_280 = record.a260_280
        if a260_230 is None:
            a260_230 = record.a260_230
    if conc is None:
        raise CliError(
            "E_USAGE",
            "需要 --conc，或用 --exp + --sample 读已录入的 RNA 记录",
            hint="--conc <ng/µl>",
        )
    try:
        plan = plan_rna_dilution(
            conc,
            group=sample_id,
            target_conc_ng_ul=args.target_conc,
            target_amount_ng=args.target_amount,
            a260_280=a260_280,
            a260_230=a260_230,
        )
    except ValueError as exc:
        raise CliError("E_CALC_INVALID", str(exc)) from None
    return plan.to_dict(), [dict(item) for item in plan.warnings]


def cmd_qpcr_prep_primer(args: argparse.Namespace) -> tuple[Any, list]:
    try:
        plan = plan_primer_dilution(
            args.stock, args.working, getattr(args, "final_volume", DEFAULT_PRIMER_WORKING_VOLUME_UL)
        )
    except ValueError as exc:
        raise CliError("E_CALC_INVALID", str(exc)) from None
    return plan.to_dict(), []


def cmd_qpcr_prep_master_mix(args: argparse.Namespace) -> tuple[Any, list]:
    try:
        plan = plan_master_mix(args.wells, overage_wells=args.overage)
    except ValueError as exc:
        raise CliError("E_CALC_INVALID", str(exc)) from None
    return plan.to_dict(), []


_QPCR_NESTED = {
    ("rna", "add"): cmd_qpcr_rna_add,
    ("rna", "list"): cmd_qpcr_rna_list,
    ("prep", "rna"): cmd_qpcr_prep_rna,
    ("prep", "primer"): cmd_qpcr_prep_primer,
    ("prep", "master-mix"): cmd_qpcr_prep_master_mix,
}


# --------------------------------------------------------------------------- #
def cmd_external_run(args: argparse.Namespace) -> tuple[Any, list]:
    """在受管工作目录里跑一条外部命令（b-594）。

    超时 / 取消 / 非 0 退出 / 产物缺失是**四种不同失败**，分别翻成
    ``E_EXTERNAL_TIMEOUT`` / ``E_EXTERNAL_CANCELLED`` / ``E_EXTERNAL_EXIT`` /
    ``E_EXTERNAL_ARTIFACT_MISSING``；返回体里始终带 ``status`` 与输出尾部。
    """
    argv = list(getattr(args, "command", None) or [])
    if not argv:
        raise CliError(
            "E_USAGE", "缺少外部命令：toxlib external run [--expect REL] -- <命令...>"
        )

    keep = bool(getattr(args, "keep", False))
    explicit_workdir = getattr(args, "workdir", None)
    created = explicit_workdir is None
    workdir = make_workspace() if created else Path(str(explicit_workdir)).expanduser()
    workdir.mkdir(parents=True, exist_ok=True)

    try:
        request = ExternalCallRequest(
            argv=argv,
            workdir=str(workdir),
            timeout=getattr(args, "timeout", 60.0),
            expect=tuple(getattr(args, "expect", None) or ()),
            output_limit=getattr(args, "output_limit", 4096),
        )
        try:
            validate_request(request)
        except ExternalRequestInvalid as exc:
            raise CliError("E_USAGE", str(exc)) from None

        result = run_external(request)
        data = result.to_dict()
        data["workdir_kept"] = (not created) or keep
        if result.status != EXTERNAL_OK:
            code = error_code_for_status(result.status) or "E_EXTERNAL_EXIT"
            raise CliError(code, result.message, details=data)
        return data, []
    finally:
        if created and not keep:
            cleanup_workspace(workdir)


def cmd_analysis_run(args: argparse.Namespace) -> tuple[Any, list]:
    """b-1185：外层包任务状态（跨进程进度），覆盖计算 + 落盘全程。"""
    root = _resolve_root(getattr(args, "project", None))
    method = str(getattr(args, "method", None) or "analysis").strip() or "analysis"
    tracker = TaskTracker(
        root,
        kind="analysis.run",
        label=f"analysis run · {method}",
        source="cli",
    )
    tracker.start()
    set_current_tracker(tracker)
    try:
        data, warnings = _cmd_analysis_run_body(args)
    except BaseException as exc:
        tracker.fail(f"{type(exc).__name__}: {exc}")
        raise
    else:
        tracker.update(
            step="done",
            current=4,
            total=4,
            message=str(data.get("analysis_id") or "") if isinstance(data, dict) else "",
        )
        tracker.finish("done")
        return data, warnings
    finally:
        set_current_tracker(None)


def _cmd_analysis_run_body(args: argparse.Namespace) -> tuple[Any, list]:
    """对选中的实验记录跑一种分析，产物落 ``analysis/<analysis_id>/``（b-596）。"""
    from core.design.analysis import (
        AnalysisRequest,
        AnalysisRequestInvalid,
        AnalysisUnavailable,
        UnknownAnalysis,
        get_analysis,
    )
    from core.presentation.stats_input import build_stats_input

    try:
        from adapters.analysis import new_analysis_id, run_analysis_composed, write_analysis
        from adapters.analysis.errors import AnalysisFailed
        from adapters.analysis.storage import AnalysisStorageError, validate_analysis_id
    except ImportError as exc:  # 可选 extra ``analysis`` 没装
        raise CliError("E_ANALYSIS_UNAVAILABLE", f"分析依赖不可用：{exc}") from None

    method = str(getattr(args, "method", None) or "").strip()
    if not method:
        raise CliError("E_USAGE", "analysis run 需要 --method")
    record_ids = [str(item) for item in (getattr(args, "record", None) or [])]
    if not record_ids:
        raise CliError("E_USAGE", "analysis run 需要至少一个 --record ID")

    params: dict[str, Any] = {"alpha": float(getattr(args, "alpha", 0.05) or 0.05)}
    for key in ("series", "test", "control", "model", "reference"):
        value = getattr(args, key, None)
        if value:
            params[key] = str(value)
    # b-812：分组维度（组别 × 时点）。``--group-by group,sample``；不给则沿用旧口径
    # （后端在行内 sample 有多个值时自动按 group×sample 分，见 adapters/analysis/rows.py）。
    group_by = getattr(args, "group_by", None)
    if group_by:
        columns = [item.strip() for item in str(group_by).replace("，", ",").split(",") if item.strip()]
        if columns:
            params["group_by"] = columns
    if getattr(args, "timeout", None):
        params["timeout"] = float(args.timeout)
    if getattr(args, "no_figure", False):
        params["figure"] = False
    # b-987：--param K=V 可重复，与 UI 的 params 等价；插件专属参数原样转交。
    extra_params = _parse_analysis_params(getattr(args, "param", None) or [])
    if extra_params:
        try:
            from adapters.analysis import ensure_builtin_analyses

            ensure_builtin_analyses()
            backend = get_analysis(method)
        except (UnknownAnalysis, AnalysisUnavailable):
            backend = None
        allowed = getattr(backend, "param_keys", None) if backend is not None else None
        if allowed is not None:
            unknown = sorted(set(extra_params) - set(allowed))
            if unknown:
                raise CliError(
                    "E_USAGE",
                    f"未知分析参数：{', '.join(unknown)}",
                    hint=f"{method} 可用参数：{', '.join(allowed)}",
                )
        params.update(extra_params)

    root = _resolve_root(getattr(args, "project", None))
    wanted_exp = getattr(args, "exp", None)
    # b-825：与服务端 /api/analysis/run 共用同一份长表构造（含按组编号归并显示名）；
    # 不允许 CLI 自己再写一份归并逻辑。
    from adapters.ui.server import ApiError, _analysis_record_rows_split

    analysis_warnings: list[str] = []
    update_current_tracker(root, step="load_records", current=1, total=4)
    try:
        # b-872：与 GUI ``analysis_run`` 走同一份实测/派生拆分，再分别交给
        # ``build_stats_input`` 标 source；不再先拼回一张合并长表。
        measured_rows, derived_rows, exp_seen = _analysis_record_rows_split(
            str(root), record_ids, wanted_exp, analysis_warnings
        )
    except ApiError as exc:
        raise CliError(exc.code, exc.message, hint=exc.hint, details=exc.details) from None

    update_current_tracker(root, step="prepare_stats", current=2, total=4)
    try:
        stats = build_stats_input(measured_rows, derived_rows=derived_rows)
    except ValueError as exc:
        raise CliError("E_SCHEMA_INVALID", str(exc)) from None

    update_current_tracker(root, step="analyze", current=3, total=4)
    try:
        # b-1112：与 GUI / API 共用同一组合逻辑 —— ANOVA + mc_question=all/control
        # 时同一批 rows 再跑 multiple_comparison，合并进 result_data。
        result, manifest_params = run_analysis_composed(
            AnalysisRequest(method=method, rows=stats["rows"], params=params)
        )
    except UnknownAnalysis as exc:
        raise CliError("E_ANALYSIS_UNKNOWN", str(exc)) from None
    except AnalysisRequestInvalid as exc:
        raise CliError("E_SCHEMA_INVALID", str(exc)) from None
    except AnalysisUnavailable as exc:
        raise CliError("E_ANALYSIS_UNAVAILABLE", str(exc)) from None
    except AnalysisFailed as exc:
        raise CliError("E_ANALYSIS_FAILED", str(exc), details=exc.details) from None

    analysis_id = getattr(args, "analysis_id", None) or new_analysis_id()
    try:
        validate_analysis_id(analysis_id)
    except AnalysisStorageError as exc:
        raise CliError("E_USAGE", str(exc)) from None
    result_data = dict(result.data)
    figures_out = None
    figure_out = result.figure
    if params.get("auto_graphs"):
        raw_figures = result_data.pop("figures", None)
        if isinstance(raw_figures, dict) and raw_figures:
            merged = dict(raw_figures)
            if figure_out:
                merged["method"] = figure_out
            figures_out = merged
            figure_out = None
    graph_specs_value = None
    if params.get("graph_specs"):
        try:
            from adapters.analysis.graph_meta import GraphSpecInvalid, validate_graph_specs

            graph_specs_value = validate_graph_specs(params.get("graph_specs"))
        except GraphSpecInvalid as exc:
            raise CliError("E_SCHEMA_INVALID", str(exc)) from None
    update_current_tracker(root, step="write", current=4, total=4)
    try:
        with _project_session(args, write=True) as (root, _store):
            manifest = write_analysis(
                root,
                analysis_id,
                method=result.method,
                method_version=result.version,
                experiment=wanted_exp or (next(iter(exp_seen)) if len(exp_seen) == 1 else None),
                record_ids=record_ids,
                params=manifest_params,
                data=result_data,
                figure=figure_out,
                figures=figures_out,
                warnings=list(result.warnings) + analysis_warnings,
                graph_specs=graph_specs_value,
            )
    except AnalysisStorageError as exc:
        raise CliError("E_USAGE", str(exc)) from None
    return (
        {
            "analysis_id": analysis_id,
            "method": result.method,
            "method_version": result.version,
            "manifest": manifest,
            "description": stats["description"],
            "result": result_data,
            "figure": None
            if getattr(args, "no_figure", False) or figures_out
            else f"analysis/{analysis_id}/figure.svg",
            "figure_names": list(figures_out) if figures_out else [],
            "warnings": list(result.warnings) + analysis_warnings,
        },
        [],
    )


def cmd_analysis_list(args: argparse.Namespace) -> tuple[Any, list]:
    """列出已落盘的分析（新的在前）；``--experiment`` 只回该实验的。"""
    from adapters.analysis.storage import AnalysisStorageError, list_analyses

    root = _resolve_root(getattr(args, "project", None))
    experiment = getattr(args, "experiment", None) or None
    skipped: list = []
    try:
        manifests = list_analyses(root, experiment=experiment, warnings=skipped)
    except AnalysisStorageError as exc:
        raise CliError("E_ANALYSIS_STORAGE", str(exc)) from None
    warnings = [_warn("W_ANALYSIS_SKIPPED", str(message)) for message in skipped]
    analyses = [
        {
            "analysis_id": manifest.get("analysis_id"),
            "method": manifest.get("method"),
            "method_version": manifest.get("method_version"),
            "created_at": manifest.get("created_at"),
            "experiment": manifest.get("experiment"),
            "record_ids": list(manifest.get("record_ids") or []),
            "has_figure": bool(manifest.get("has_figure")),
            "warnings": [str(item) for item in (manifest.get("warnings") or [])],
        }
        for manifest in manifests
    ]
    if not _json_mode(args):
        if not analyses:
            print("没有已落盘的分析。")
        else:
            lines = [f"共 {len(analyses)} 条分析（新的在前）："]
            for item in analyses:
                figure = "有图" if item["has_figure"] else "无图"
                lines.append(
                    f"{item['created_at'] or '—'}  {item['analysis_id'] or '—'}  "
                    f"{item['method'] or '—'}  {len(item['record_ids'])} 条记录  {figure}"
                )
            print("\n".join(lines))
        args._printed = True
    return {"analyses": analyses, "count": len(analyses)}, warnings


def cmd_analysis_show(args: argparse.Namespace) -> tuple[Any, list]:
    """读回一份已落盘的分析。

    图给**路径**（``analysis/<id>/figure.svg``）而不是 SVG 内容：CLI 与 GUI 不对称
    是既有惯例（见 ``cmd_analysis_run`` 的返回）。
    """
    from adapters.analysis.storage import (
        AnalysisIntegrityError,
        AnalysisNotFoundError,
        AnalysisStorageError,
        read_analysis,
        validate_analysis_id,
    )

    root = _resolve_root(getattr(args, "project", None))
    analysis_id = str(getattr(args, "analysis_id", "") or "")
    try:
        validate_analysis_id(analysis_id)
    except AnalysisStorageError as exc:
        raise CliError("E_USAGE", str(exc)) from None
    try:
        data = read_analysis(root, analysis_id)
    except AnalysisNotFoundError as exc:
        raise CliError("E_NOT_FOUND", str(exc)) from None
    except AnalysisIntegrityError as exc:
        raise CliError("E_ANALYSIS_INTEGRITY", str(exc)) from None
    except AnalysisStorageError as exc:
        raise CliError("E_ANALYSIS_STORAGE", str(exc)) from None
    data = dict(data)
    data["figure"] = f"analysis/{analysis_id}/figure.svg" if data.get("figure") else None
    if not _json_mode(args):
        lines = [
            f"分析：{data.get('analysis_id')}",
            f"方法：{data.get('method')}（{data.get('method_version')}）",
            f"图：{data['figure'] or '（无）'}",
        ]
        for warning in data.get("warnings") or []:
            lines.append(f"提醒：{warning}")
        print("\n".join(lines))
        args._printed = True
    return data, []


def cmd_analysis_crosscheck_probit(args: argparse.Namespace) -> tuple[Any, list]:
    """R(drc) 与 Python 主实现的 probit 互校（b-747 阶段 2b）。

    **不落盘、不是分析后端**：R2 要的是「互为校验」，不是给用户多一个方法
    （注册进分析表会撞前端 ``PURPOSE_GROUPS`` 的对齐测试，且 R 不是每台机器都有）。
    """
    from core.design.analysis import AnalysisRequestInvalid, AnalysisUnavailable

    try:
        from adapters.analysis.errors import AnalysisFailed
        from adapters.analysis.probit_r import crosscheck_probit, read_probit_csv
    except ImportError as exc:  # 可选 extra ``analysis`` 没装
        raise CliError("E_ANALYSIS_UNAVAILABLE", f"分析依赖不可用：{exc}") from None

    csv_path = str(getattr(args, "csv", "") or "").strip()
    if not csv_path:
        raise CliError("E_USAGE", "crosscheck-probit 需要 --csv")
    timeout = getattr(args, "timeout", None)
    try:
        doses, tested, dead = read_probit_csv(csv_path)
        result = crosscheck_probit(
            doses,
            tested,
            dead,
            log_base=getattr(args, "log_base", "10") or "10",
            level=float(getattr(args, "level", 0.5) or 0.5),
            alpha=float(getattr(args, "alpha", 0.05) or 0.05),
            timeout=float(timeout) if timeout else 120.0,
        )
    except AnalysisRequestInvalid as exc:
        raise CliError("E_SCHEMA_INVALID", str(exc)) from None
    except AnalysisUnavailable as exc:
        raise CliError("E_ANALYSIS_UNAVAILABLE", str(exc)) from None
    except AnalysisFailed as exc:
        raise CliError("E_ANALYSIS_FAILED", str(exc), details=exc.details) from None

    if not _json_mode(args):
        comparison = result["comparison"]
        max_ci = comparison["max_ci_rel_diff"]
        lc50 = comparison["lc50"]
        lines = [
            f"R 与 Python 互校（{len(comparison['levels'])} 档，log_base={result['python']['log_base']}）",
            f"点估计最大相对差：{comparison['max_estimate_rel_diff']:.4%}",
            "CI 最大相对差：" + ("无可比 CI" if max_ci is None else f"{max_ci:.4%}"),
            f"LC50：Python {lc50['python']['estimate']:.4f} / R {lc50['r']['estimate']:.4f}"
            + (
                ""
                if lc50["estimate_rel_diff"] is None
                else f"（相对差 {lc50['estimate_rel_diff']:.4%}）"
            ),
        ]
        for warning in result["r"]["warnings"]:
            lines.append(f"R 提醒：{warning}")
        print("\n".join(lines))
        args._printed = True
    return result, []


# --------------------------------------------------------------------------- #
# update（b-663）：与 GUI「检查更新」共用 adapters.updater
# --------------------------------------------------------------------------- #
def cmd_update(args: argparse.Namespace) -> tuple[Any, list]:
    """查版；默认执行更新（安装根内备份 → 就地覆写源码 → 仅依赖声明变化时增量装依赖）。
    ``--check-only`` 不写盘。

    b-672：CLI 是同步阻塞的，没有「退出前切换」的时机，所以不做 job；但 GUI
    正在运行时**拒绝**就地换目录（否则新旧模块混装、设置页版本与磁盘不一致），
    提示用户先退出 app 或改用 app 里的「立即更新」。
    """
    from adapters.updater import UpdateError as _UpdateError
    from adapters.updater import app_running, run_update

    check_only = bool(getattr(args, "check_only", False))
    if not check_only and app_running():
        raise CliError(
            "E_UPDATE_APP_RUNNING",
            "toxlib 界面正在运行，不能就地替换运行目录",
            hint="先退出 app（或在 app 的设置 → 关于里点「立即更新」），再运行 toxlib update",
        )
    try:
        result = run_update(
            source=getattr(args, "source", None),
            check_only=check_only,
            force=bool(getattr(args, "force", False)),
        )
    except _UpdateError as exc:
        raise CliError(exc.code, exc.message, hint=exc.hint, details=exc.details) from None
    warnings = result.pop("warnings", [])
    if not _json_mode(args):
        current = result.get("current_version") or "未知"
        latest = result.get("latest_version") or "未知"
        lines = [f"当前版本：{current}", f"最新版本：{latest}"]
        if result.get("updated"):
            lines.append(f"已更新到 {latest}；请重启 toxlib（或 Toxlib.app）以生效。")
        elif result.get("check_only") and result.get("update_available"):
            lines.append("有新版本可用；去掉 --check-only 执行更新。")
        else:
            lines.append(result.get("notes") or "已是最新版本")
        print("\n".join(lines))
        args._printed = True
    return result, warnings


_HANDLERS = {
    ("project", "init"): cmd_project_init,
    ("project", "list"): cmd_project_list,
    ("project", "reset-sample"): cmd_project_reset_sample,
    ("project", "info"): cmd_project_info,
    ("project", "set"): cmd_project_set,
    ("project", "export"): cmd_project_export,
    ("project", "import"): cmd_project_import,
    ("experiment", "init"): cmd_experiment_init,
    ("experiment", "list"): cmd_experiment_list,
    ("experiment", "show"): cmd_experiment_show,
    ("experiment", "rename"): cmd_experiment_rename,
    ("experiment", "add-plate"): cmd_experiment_add_plate,
    ("experiment", "trash"): cmd_experiment_trash,
    ("experiment", "restore"): cmd_experiment_restore,
    ("trash", "list"): cmd_trash_list,
    ("trash", "purge"): cmd_trash_purge,
    ("compound", "add"): cmd_compound_add,
    ("compound", "list"): cmd_compound_list,
    ("compound", "show"): cmd_compound_show,
    ("compound", "import"): cmd_compound_import,
    ("compound", "archive"): cmd_compound_archive,
    ("reagent", "plan"): cmd_reagent_plan,
    ("reagent", "add"): cmd_reagent_add,
    ("reagent", "list"): cmd_reagent_list,
    ("reagent", "show"): cmd_reagent_show,
    ("reagent", "solve"): cmd_reagent_solve,
    ("reagent", "convert"): cmd_reagent_convert,
    ("reagent", "dilute"): cmd_reagent_dilute,
    ("reagent", "update"): cmd_reagent_update,
    ("solution", "publish"): cmd_solution_publish,
    ("plate", "list"): cmd_plate_list,
    ("plate", "create"): cmd_plate_create,
    ("plate", "show"): cmd_plate_show,
    ("plate", "import"): cmd_plate_import,
    ("plate", "assign"): cmd_plate_assign,
    ("plate", "unassign"): cmd_plate_unassign,
    ("plate", "generate-group"): cmd_plate_generate_group,
    ("plate", "batch-alias"): cmd_plate_batch_alias,
    ("plate", "sync-design"): cmd_plate_sync_design,
    ("plate", "undo"): cmd_plate_undo,
    ("plate", "notes"): cmd_plate_notes,
    ("plate", "rename"): cmd_plate_rename,
    ("plate", "detach"): cmd_plate_detach,
    ("run", "list"): cmd_run_list,
    ("run", "show"): cmd_run_show,
    ("run", "record"): cmd_run_record,
    ("rules", "list"): cmd_rules_list,
    ("rules", "show"): cmd_rules_show,
    ("assay", "list"): cmd_assay_list,
    ("assay", "types"): cmd_assay_types,
    ("plugin", "install"): cmd_plugin_install,
    ("plugin", "list"): cmd_plugin_list,
    ("plugin", "enable"): cmd_plugin_enable,
    ("plugin", "disable"): cmd_plugin_disable,
    ("plugin", "uninstall"): cmd_plugin_uninstall,
    ("plugin", "restart"): cmd_plugin_restart,
    ("plugin", "registrations"): cmd_plugin_registrations,
    ("plugin", "action"): cmd_plugin_action,
    ("theme", "list"): cmd_theme_list,
    ("theme", "current"): cmd_theme_current,
    ("theme", "use"): cmd_theme_use,
    ("theme", "validate"): cmd_theme_validate,
    ("theme", "install"): cmd_theme_install,
    ("theme", "uninstall"): cmd_theme_uninstall,
    ("ui", "state"): cmd_ui_state,
    ("ui", "screenshot"): cmd_ui_screenshot,
    ("agent", "probe"): cmd_agent_probe,
    ("agent", "updates"): cmd_agent_updates,
    ("agent", "plan"): cmd_agent_plan,
    ("agent", "start"): cmd_agent_start,
    ("agent", "cancel"): cmd_agent_cancel,
    ("agent", "job"): cmd_agent_job,
    ("agent", "upgrade-all"): cmd_agent_upgrade_all,
    ("agent", "enable"): cmd_agent_enable,
    ("agent", "disable"): cmd_agent_disable,
    ("settings", "set"): cmd_settings_set,
    ("external", "run"): cmd_external_run,
    ("analysis", "run"): cmd_analysis_run,
    ("analysis", "list"): cmd_analysis_list,
    ("analysis", "show"): cmd_analysis_show,
    ("analysis", "table"): cmd_analysis_table,
    ("analysis", "methods"): cmd_analysis_methods,
    ("analysis", "export"): cmd_analysis_export,
    ("analysis", "crosscheck-probit"): cmd_analysis_crosscheck_probit,
    ("feedback", "submit"): cmd_feedback_submit,
    ("feedback", "list"): cmd_feedback_list,
    ("feedback", "resolve"): cmd_feedback_resolve,
    ("feedback", "export"): cmd_feedback_export,
    ("exposure", "baseline-add"): cmd_exposure_baseline_add,
    ("exposure", "baseline-list"): cmd_exposure_baseline_list,
    ("exposure", "baseline-show"): cmd_exposure_baseline_show,
    ("exposure", "baseline-ref"): cmd_exposure_baseline_ref,
    ("exposure", "convert"): cmd_exposure_convert,
    ("exposure", "records"): cmd_exposure_records_list,
    ("exposure", "record"): cmd_exposure_record_show,
    ("exposure", "methods"): cmd_exposure_methods,
    ("record", "add"): cmd_record_add,
    ("record", "list"): cmd_record_list,
    ("record", "show"): cmd_record_show,
    ("record", "export"): cmd_record_export,
    ("record", "preprocess"): cmd_record_preprocess,
    ("record", "revise"): cmd_record_revise,
    # b-736：酶标仪读数导入（--dry-run = 解析预览，不写盘）
    ("record", "import-instrument"): cmd_record_import_instrument,
    ("acute", "check"): cmd_acute_check,
    ("qpcr", "parse"): cmd_qpcr_parse,
    ("qpcr", "join"): cmd_qpcr_join,
    ("qpcr", "compute"): cmd_qpcr_compute,
    ("qpcr", "project"): cmd_qpcr_project,
    ("qpcr", "run"): cmd_qpcr_run,
}


def dispatch(args: argparse.Namespace) -> tuple[Any, list]:
    if args.group == "update":
        return cmd_update(args)
    if args.group == "plate" and args.verb == "export":
        sub = getattr(args, "sub", None)
        if sub == "seven-column":
            return cmd_plate_export(args)
        if sub == "svg":
            return cmd_plate_export_svg(args)
    if args.group == "experiment" and args.verb == "design" and getattr(args, "sub", None) == "set":
        return cmd_experiment_design_set(args)
    if args.group == "experiment" and args.verb == "design" and getattr(args, "sub", None) == "undo":
        return cmd_experiment_design_undo(args)
    if args.group == "qpcr" and args.verb in ("rna", "prep"):
        handler = _QPCR_NESTED.get((args.verb, getattr(args, "sub", None)))
        if handler is not None:
            return handler(args)
    handler = _HANDLERS.get((args.group, args.verb))
    if handler is None:
        raise CliError("E_USAGE", f"未知命令：{args.group} {args.verb}")
    return handler(args)


def _ensure_utf8_output() -> None:
    """Windows 控制台默认 GBK；JSON 里的 µ/⌈ 等字符会直接崩。统一用 UTF-8 输出。"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8")
        except (ValueError, OSError):
            pass


def _maybe_sync_skill_on_startup() -> None:
    """新版本启动时幂等同步 skill 共享源（b-1216）；失败吞掉，不阻断 CLI。"""
    try:
        from adapters import updater

        updater.sync_skill_on_startup()
    except Exception:
        pass


def main(argv: Optional[list[str]] = None) -> int:
    _ensure_utf8_output()
    # b-1216：无 staged 的启动路径也做一次轻量 skill 指纹校验（开发态 / 无配置跳过）。
    _maybe_sync_skill_on_startup()
    # 插件必须在 build_parser 之前加载：--assay 的 metavar / type 校验都运行期读注册表。
    try:
        load_plugins()
    except Exception:
        pass
    parser = build_parser()
    try:
        args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    except CliError as err:
        # 参数错误发生在 argparse 阶段，没有 Namespace；仍按 --json 是否出现决定信封。
        raw_argv = sys.argv[1:] if argv is None else argv
        if "--json" in raw_argv:
            print(json.dumps(json_safe(_failure(err)), ensure_ascii=False))
        else:
            _emit_error(None, err)
        return err.exit_code

    try:
        data, warnings = dispatch(args)
    except Exception as exc:  # 统一翻错误码；不把 traceback 漏给脚本
        err = _translate(exc)
        _emit_error(args, err)
        return err.exit_code

    _emit_success(args, data, warnings)
    return 0


__all__ = ["main", "build_parser", "CliError", "TOOL_VERSION"]


if __name__ == "__main__":  # 兼容 `python -m adapters.cli.app ...`（正式入口仍是 adapters.cli）
    raise SystemExit(main())
