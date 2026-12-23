"""analysis-toolkit 的数据交接后端（b-615 / b-757）。

**Prism 知识只在这个插件里**：宿主不出现 Prism / .prism 字样，也不认识任何外部
工具。本模块把分析页当前的投影表写成文件（xlsx / prism），或把当前分析已落盘的
图导出成 SVG，并可按系统文件关联打开写好的文件。

能力边界（b-609 事实）：

- 只**交数据**，不代算统计；
- ``.prism`` 是 zip 容器：只写「数据表」条目（document / sheet / data sets /
  table content+CSV），不写 analyses/graphs；
- ``.xlsx`` 用 openpyxl 写**与分析投影表同一张表**（行 = 重复、列 = 组别）；
- ``.svg`` 从 ``analysis/<analysis_id>/figures/`` 读回当前分析已有的图，经
  ``read_analysis`` 做 sha256 复核后原样落盘（分析投影表不参与）；
- 「在 Prism 中打开」只调用系统文件关联（``os.startfile``），**不起脚本、不跑
  prism_auto、不做 COM、不杀任何进程**。

b-757：导出格式收敛为 xlsx / prism / svg；旧的兼容 XML 格式与「复制到剪贴板」下线。
「另存为」恢复到任意位置：前端只拿宿主「另存为」对话框返回的一次性令牌，
``/api/plugin-action`` 按令牌查回真实路径后注入 ``_save_path``；插件不接收前端给的
目标路径（绝对路径只来自令牌查回）。
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import subprocess
import sys
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from adapters.storage.dir_manifest.atomic import write_atomic
from adapters.storage.dir_manifest.paths import PathEscape, resolve_inside
from core.presentation.adapters.stats_inputs import project_analysis_table
from core.version import TOOL_VERSION_NUMBER

#: 插件操作 id（前端与后端共用这些字符串；宿主只按 id 分发，不解析含义）。
EXPORT = "analysis-toolkit.export"
OPEN_IN_PRISM = "analysis-toolkit.open-in-prism"
#: b-1376：按当前分析构建含数据表 + 分析节点的 .prism（实现见 prism_builder.py）。
BUILD_PRISM = "analysis-toolkit.build-prism"
ACTION_IDS = (EXPORT, OPEN_IN_PRISM, BUILD_PRISM)

#: 允许的导出格式（b-757：只留 xlsx / prism / svg）。
FORMATS = ("xlsx", "prism", "svg")

#: 默认导出目录（项目内相对路径；不写仓库）。
EXPORT_DIR = "assets/exports"

_UNSAFE = re.compile(r"[^0-9A-Za-z._\-一-鿿]+")


class ExportError(ValueError):
    """用户可读的导出错误（中文原文会透传到界面）。"""


# --------------------------------------------------------------------------- #
# 表投影与通用格式化
# --------------------------------------------------------------------------- #
def _shape(payload: dict) -> str:
    shape = str(payload.get("shape") or "wide").strip()
    if shape not in ("wide", "xy", "grouped"):
        raise ExportError(f"未知表型 {shape!r}；可用：列表 / XY / 分组")
    return shape


def build_table(payload: dict) -> tuple[str, dict[str, Any]]:
    """按分析页的表型复用宿主投影（不另写口径）。

    统一入口 ``project_analysis_table``：与 ``project_wide`` / ``project_xy`` /
    ``project_grouped_grid`` 同一套表头口径（分析页变体容忍缺测）。
    """
    rows = payload.get("rows")
    if not isinstance(rows, list) or not rows:
        raise ExportError("没有数据行：先在分析页勾选包含长表的实验记录")
    shape = _shape(payload)
    series = payload.get("series") or None
    try:
        table = project_analysis_table(rows, shape=shape, series=series)
    except ValueError as exc:
        raise ExportError(str(exc)) from None
    return shape, table


def _fmt(value: Any) -> str:
    if value is None or value == "":
        return ""
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, float)):
        return format(float(value), ".10g")
    return str(value)


def _cell(value: Any) -> str:
    """CSV 单元格：空值留空；逗号 / 引号 / 换行按 RFC4180 加引号。"""
    text = _fmt(value)
    if any(ch in text for ch in (",", '"', "\n", "\r")):
        return '"' + text.replace('"', '""') + '"'
    return text


def _data_csv(table: dict[str, Any]) -> tuple[str, int, int]:
    rows = table.get("rows") or []
    header = table.get("header") or []
    lines = [",".join(_cell(cell) for cell in row) for row in rows]
    return "\n".join(lines) + ("\n" if lines else ""), len(header), len(rows)


def _digest(text: str) -> str:
    """``.dt`` 桩：32 位十六进制。语义未公开，Prism 打开后会重写它。"""
    return hashlib.md5(text.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------- #
# .prism（zip 容器：只写数据表）
# --------------------------------------------------------------------------- #
def _json_bytes(obj: Any) -> bytes:
    return json.dumps(obj, ensure_ascii=False, indent="\t").encode("utf-8")


def _replicate(last_row: int, *, value_type: str = "real",
               extra: Optional[list[str]] = None) -> dict[str, Any]:
    return {
        "@class": "DriverReplicate",
        "valueType": value_type,
        "commonAttributes": ["NUMERIC", *(extra or [])],
        "significantDigitsCount": 7,
        "lastRow": last_row,
        "firstRow": 0,
    }


def _data_set(uid: str, fen_id: int, title: Optional[str], fmt: str,
              last_row: int, *, attributes: list[str],
              replicated: bool, value_type: str = "real",
              extra: Optional[list[str]] = None,
              repeats: int = 1) -> dict[str, Any]:
    """一个 DataSet 描述。``replicates`` 的 ``range`` 是**重复子列下标**（0~N-1），
    不是行号；行数另由 ``lastRow`` 表示（与真实样本一致）。"""
    payload: dict[str, Any] = {
        "@class": "DataSet",
        "$id": "sheets/data_sheet/data_table/data_set.schema.json",
        "uid": uid,
        "fenID": fen_id,
        "format": fmt,
    }
    if title is not None:
        payload["title"] = title
    payload["attributes"] = attributes
    if replicated:
        payload["replicate ranges"] = [
            {"range": f"0~{max(repeats - 1, 0)}",
             "replicate": _replicate(last_row, value_type=value_type, extra=extra)}
        ]
    else:
        payload["replicates"] = [
            _replicate(last_row, value_type=value_type, extra=extra)
        ]
    return payload


def _document(sheet_uid: str, title: str) -> dict[str, Any]:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    user = os.environ.get("USERNAME") or os.environ.get("USER") or ""
    author = {"name": "Prism", "user": user, "version": "11.1.0.224", "platform": "Win"}
    return {
        "@class": "Document",
        "$id": "document.schema.json",
        "creationDate": now,
        "modificationDate": now,
        "createdBy": dict(author),
        "modifiedBy": dict(author),
        "formatVersion": "1-6-1",
        "minFormatVersion": "1-2-0",
        "minPrismVersion": "10.1.0",
        "compatibility": [{"formatVersion": "1-0-0", "action": "warningOpen"}],
        "sheets": {
            "data": [sheet_uid],
            "analyses": [],
            "graphs": [],
            "info": [],
            "graphpad": {},
        },
        "uiSettings": {},
        "customColors": [
            "#ea8379ff", "#b395bdff", "#e9c46aff", "#d5ecbbff",
            "#8ecfb0ff", "#57b1abff", "#397db7ff", "#26557bff",
            "#7daee0ff", "#299d8fff", "#d87659ff",
        ],
        "sheetAttributesMap": {sheet_uid: {"title": title}},
    }


def _sheet_common(sheet_uid: str, title: str, table: dict[str, Any]) -> dict[str, Any]:
    return {
        "@class": "DataSheet",
        "$id": "sheets/data_sheet/data_sheet.schema.json",
        "uid": sheet_uid,
        "fenID": 0,
        "title": title,
        "isCustomTitle": True,
        "table": table,
        "font": {"family": "Arial", "size": 10.0},
        "titleWidth": 94,
        "xSubColWidth": 94,
        "maxDataSets": 2048,
        "maxRow": 500000,
        "selectionRange": {
            "startCell": {"row": 0, "column": 0, "subcolumn": 0},
            "endCell": {"row": 0, "column": 0, "subcolumn": 0},
        },
        "anchorRow": 0,
        "anchorColumn": 0,
        "firstSubColumn": 0,
        "xRowWidth": 0,
        "rowTitlesWidth": 94,
        "subColumnTitleType": "default",
    }


def _prism_wide(table: dict[str, Any], title: str) -> tuple[dict, dict, list[dict], str, int, int]:
    header = [str(cell) for cell in (table.get("header") or [])]
    rows = table.get("rows") or []
    csv_text, columns, height = _data_csv(table)
    set_uids = [str(uuid.uuid4()).upper() for _ in header]
    sets = [
        _data_set(
            uid, index, group, "y_single", height - 1,
            attributes=["DS_ATTR_Y"], replicated=False,
        )
        for index, (uid, group) in enumerate(zip(set_uids, header))
    ]
    sheet_uid = str(uuid.uuid4()).upper()
    table_uid = str(uuid.uuid4()).upper()
    sheet_table = {
        "@class": "DataTable",
        "$id": "sheets/data_sheet/data_table/data_table.schema.json",
        "uid": table_uid,
        "format": "column",
        "dataFormat": "y_single",
        "dataSets": set_uids,
    }
    content = {
        "$id": "sheets/data_sheet/data_table/data_table_storage.schema.json",
        "numberOfColumns": columns,
        "numberOfRows": height,
        "version": 1,
    }
    return sheet_table, content, sets, csv_text, columns, height


def _prism_xy(table: dict[str, Any], title: str) -> tuple[dict, dict, list[dict], str, int, int]:
    names, reps = _xy_names(table)
    rows = table.get("rows") or []
    csv_text, columns, height = _data_csv(table)
    x_uid = str(uuid.uuid4()).upper()
    y_uids = [str(uuid.uuid4()).upper() for _ in names]
    sets = [
        _data_set(
            uid, index, name, "y_replicates", height - 1,
            attributes=["DS_ATTR_Y"], replicated=True,
            extra=["USER"] if reps > 1 else None, repeats=reps,
        )
        for index, (uid, name) in enumerate(zip(y_uids, names))
    ]
    sets.append(
        _data_set(
            x_uid, len(names), "X", "y_single", height - 1,
            attributes=["DS_ATTR_X"], replicated=False,
        )
    )
    table_uid = str(uuid.uuid4()).upper()
    sheet_table = {
        "@class": "XYDataTable",
        "$id": "sheets/data_sheet/data_table/data_table.schema.json",
        "uid": table_uid,
        "format": "xy",
        "dataFormat": "y_replicates",
        "replicatesCount": reps,
        "dataSets": y_uids,
        "xDataSetFormat": "y_single",
        "xDataSet": x_uid,
    }
    content = {
        "$id": "sheets/data_sheet/data_table/data_table_storage.schema.json",
        "numberOfColumns": columns,
        "numberOfRows": height,
        "version": 1,
    }
    return sheet_table, content, sets, csv_text, columns, height


def _prism_grouped(table: dict[str, Any], title: str) -> tuple[dict, dict, list[dict], str, int, int]:
    times, starts, reps = _grouped_layout(table)
    rows = table.get("rows") or []
    csv_text, columns, height = _data_csv(table)
    row_uid = str(uuid.uuid4()).upper()
    y_uids = [str(uuid.uuid4()).upper() for _ in times]
    sets = [
        _data_set(
            uid, index, time, "y_replicates", height - 1,
            attributes=["DS_ATTR_Y"], replicated=True, repeats=reps,
        )
        for index, (uid, time) in enumerate(zip(y_uids, times))
    ]
    sets.append(
        _data_set(
            row_uid, len(times), None, "text", height - 1,
            attributes=["DS_ATTR_RT"], replicated=False,
            value_type="string",
        )
    )
    table_uid = str(uuid.uuid4()).upper()
    sheet_table = {
        "@class": "DataTable",
        "$id": "sheets/data_sheet/data_table/data_table.schema.json",
        "uid": table_uid,
        "format": "grouped",
        "dataFormat": "y_replicates",
        "replicatesCount": reps,
        "rowTitlesDataSet": row_uid,
        "dataSets": y_uids,
    }
    content = {
        "$id": "sheets/data_sheet/data_table/data_table_storage.schema.json",
        "numberOfColumns": columns,
        "numberOfRows": height,
        "version": 1,
    }
    return sheet_table, content, sets, csv_text, columns, height


def render_prism(shape: str, table: dict[str, Any], title: str = "toxlib 数据表") -> bytes:
    """生成只含数据表的 ``.prism``（zip）；条目名与真实样本对齐。"""
    if shape == "wide":
        sheet_table, content, sets, csv_text, _, _ = _prism_wide(table, title)
    elif shape == "xy":
        sheet_table, content, sets, csv_text, _, _ = _prism_xy(table, title)
    else:
        sheet_table, content, sets, csv_text, _, _ = _prism_grouped(table, title)

    sheet_uid = str(uuid.uuid4()).upper()
    table_uid = sheet_table["uid"]
    sheet = _sheet_common(sheet_uid, title, sheet_table)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("document.json", _json_bytes(_document(sheet_uid, title)))
        archive.writestr(f"data/sheets/{sheet_uid}/", b"")
        archive.writestr(f"data/sheets/{sheet_uid}/sheet.json", _json_bytes(sheet))
        for item in sets:
            archive.writestr(f"data/sets/{item['uid']}.json", _json_bytes(item))
        archive.writestr(f"data/tables/{table_uid}/", b"")
        archive.writestr(f"data/tables/{table_uid}/content.json", _json_bytes(content))
        archive.writestr(f"data/tables/{table_uid}/data.csv", csv_text.encode("utf-8"))
        archive.writestr(
            f"data/tables/{table_uid}/data.dt", _digest(csv_text).encode("ascii")
        )
        archive.writestr("info/", b"")
    return buffer.getvalue()


# --------------------------------------------------------------------------- #
# .xlsx（openpyxl：与分析投影表同一张表）
# --------------------------------------------------------------------------- #
def _xlsx_value(value: Any) -> Any:
    """数值保持数值（xlsx 里可继续算），文本保持文本，空值留空。"""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        return value
    return str(value)


def render_xlsx(shape: str, table: dict[str, Any], title: str = "toxlib 数据表") -> bytes:
    """把分析投影表写成单 sheet 工作簿：标题行（+ 子标题行）+ 行 = 重复、列 = 组别。"""
    from openpyxl import Workbook  # 依赖已在 pyproject；延迟导入避免插件启动成本

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = (_safe(title) or "数据")[:31]
    for line in (table.get("header") or [], table.get("subheader") or []):
        if line:
            sheet.append([_xlsx_value(cell) for cell in line])
    for row in table.get("rows") or []:
        sheet.append([_xlsx_value(cell) for cell in row])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _xy_names(table: dict[str, Any]) -> tuple[list[str], int]:
    """XY 表头 ``[X, name, name, ...]`` → (唯一曲线名, 重复数)。"""
    header = table.get("header") or []
    names: list[str] = []
    for name in header[1:]:
        text = str(name)
        if text not in names:
            names.append(text)
    reps = (len(header) - 1) // len(names) if names else 1
    return names, max(reps, 1)


def _grouped_layout(table: dict[str, Any]) -> tuple[list[str], list[int], int]:
    """分组表头 ``[行标题, <时间>_<重复>, ...]`` → (时间, 每个时间首列下标, 重复数)。"""
    header = [str(cell) for cell in (table.get("header") or [])]
    if not header:
        raise ExportError("分组表没有列标题")
    times: list[str] = []
    starts: dict[str, int] = {}
    reps = 0
    for index in range(1, len(header)):
        match = re.match(r"^(.*)_(\d+)$", header[index])
        if not match:
            raise ExportError(
                f"分组表的列标题 {header[index]!r} 不是「<时间>_<重复>」形状"
            )
        time, rep_text = match.group(1), int(match.group(2))
        if time not in starts:
            starts[time] = index
            times.append(time)
        reps = max(reps, rep_text)
    return times, [starts[time] for time in times], max(reps, 1)


# --------------------------------------------------------------------------- #
# 落盘 / 旁注 / 打开
# --------------------------------------------------------------------------- #
def _safe(part: str) -> str:
    text = _UNSAFE.sub("_", str(part)).strip("._")
    return text or "record"


def _project_root(payload: dict) -> Path:
    raw = payload.get("path")
    if not isinstance(raw, str) or not raw.strip():
        raise ExportError("缺少项目路径：先打开一个项目")
    root = Path(raw).expanduser().resolve()
    if not root.is_dir():
        raise ExportError(f"项目目录不存在：{root}")
    return root


def _export_directory(payload: dict) -> str:
    """项目内相对目录（默认 ``assets/exports``，可改）；盘符 / 绝对路径一律拒绝。"""
    raw = payload.get("directory")
    text = str(raw).strip().replace("\\", "/") if raw else EXPORT_DIR
    text = text.strip("/") or EXPORT_DIR
    if ":" in text.split("/")[0]:
        raise ExportError("导出位置必须是项目内相对路径（如 assets/exports）")
    return text


def _save_target(payload: dict) -> Optional[Path]:
    """宿主「另存为」注入的绝对路径（``_save_path``）；没选位置时返回 ``None``。

    前端拿不到这个值：``/api/plugin-action`` 先 pop 掉前端给的 ``_save_path``，再按
    一次性令牌从宿主对话框查回真实路径注入。因此这里收到非绝对路径，只能是调用
    方绕过了宿主，直接拒绝。
    """
    raw = payload.get("_save_path")
    if not isinstance(raw, str) or not raw.strip():
        return None
    target = Path(raw).expanduser()
    if not target.is_absolute():
        raise ExportError("另存为路径必须是宿主对话框返回的绝对路径")
    if target.suffix.lower() == ".json":
        raise ExportError(
            "另存为不能用 .json 后缀：旁注是同名的 .json，会覆盖导出文件本身。"
            "请改用 .xlsx / .prism / .svg 后缀。"
        )
    return target


def _with_suffix(target: Path, suffix: str) -> Path:
    """宿主对话框没带后缀时补上（用户只输了文件名）。"""
    return target if target.suffix else target.with_suffix(f".{suffix}")


def _relative_file(target: Path, root: Path) -> Optional[str]:
    """项目内文件给相对路径；另存到项目外给 ``None``（前端不据此拼路径）。"""
    try:
        return target.resolve().relative_to(root).as_posix()
    except ValueError:
        return None


def _sidecar_label(sidecar: Path, root: Path) -> str:
    relative = _relative_file(sidecar, root)
    return relative if relative is not None else str(sidecar)


def _analysis_record_ids(payload: dict) -> Optional[list[str]]:
    """``analysis_id`` 对应分析自己的 ``record_ids``（导出自洽的唯一来源）。

    没有 ``analysis_id`` 时返回 ``None``，由调用方回落到当前勾选。
    """
    analysis_id = str(payload.get("analysis_id") or "").strip()
    if not analysis_id:
        return None
    from adapters.analysis.storage import (
        AnalysisNotFoundError,
        AnalysisStorageError,
        read_manifest,
    )

    try:
        manifest = read_manifest(_project_root(payload), analysis_id)
    except AnalysisNotFoundError:
        raise ExportError(f"找不到这次分析：{analysis_id}") from None
    except (AnalysisStorageError, ValueError) as exc:
        raise ExportError(str(exc)) from None
    ids = manifest.get("record_ids")
    return [str(item) for item in ids] if isinstance(ids, list) else []


def _resolved_payload(payload: dict) -> dict:
    """有分析时把 ``record_ids`` 统一成该分析自己的，保证一次导出只来自一份数据。

    前端会按宿主发布的 ``analysisRecordIds`` 取同一批行；后端再以分析清单为准
    覆盖旁注里的 ``record_ids``，两者不会再出现「analysis_id=A / record_ids=B」。
    """
    ids = _analysis_record_ids(payload)
    if ids is None:
        return payload
    resolved = dict(payload)
    resolved["record_ids"] = ids
    return resolved


def _file_name(payload: dict, suffix: str) -> str:
    """``export-<实验>-<YYYYMMDD>-<HHMMSS>.<suffix>``（格式无关，b-757）。

    文件名只保留实验名 + 日期 + 时刻；record id 等元信息挪到同目录同名的
    ``.json`` 旁注里。
    """
    exp = _safe(payload.get("exp") or "analysis")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return f"export-{exp}-{stamp}.{suffix}"


def _shape_metrics(shape: str, table: dict[str, Any]) -> dict[str, int]:
    """旁注里的「行×列、组数、重复数」：三型表各按自己的列语义算。"""
    header = table.get("header") or []
    rows = table.get("rows") or []
    if shape == "xy":
        names, reps = _xy_names(table)
        groups = len(names)
    elif shape == "grouped":
        times, _starts, reps = _grouped_layout(table)
        groups = len(times)
    else:
        # wide：列 = 组，行 = 重复。
        groups, reps = len(header), len(rows)
    return {
        "rows": len(rows),
        "columns": len(header),
        "groups": groups,
        "replicates": reps,
    }


def _sidecar(payload: dict, *, fmt: str, shape: str, table: dict[str, Any],
             name: str, extra: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """与导出文件同目录同名的 ``.json`` 旁注。

    至少记：对应文件名、record id 列表、数据形状（行×列 / 组数 / 重复数）、
    列与单位、生成时间、生成者版本；``extra`` 用于 svg（analysis_id / 图名）。
    """
    metrics = _shape_metrics(shape, table) if shape else {
        "rows": 0, "columns": 0, "groups": 0, "replicates": 0,
    }
    payload_out = {
        "file": name,
        "format": fmt,
        "exp": payload.get("exp") or None,
        "record_ids": [str(item) for item in (payload.get("record_ids") or [])],
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "generator": {"name": "toxlib", "version": TOOL_VERSION_NUMBER},
        "shape": shape,
        "table": {
            "rows": metrics["rows"],
            "columns": metrics["columns"],
            "groups": metrics["groups"],
            "replicates": metrics["replicates"],
            "header": [str(cell) for cell in (table.get("header") or [])],
            "subheader": [str(cell) for cell in (table.get("subheader") or [])],
            "unit": str(table.get("unit") or ""),
        },
    }
    analysis_id = str(payload.get("analysis_id") or "").strip()
    if analysis_id:
        payload_out["analysis_id"] = analysis_id
    if extra:
        payload_out.update(extra)
    return payload_out


def _sidecar_path(target: Path) -> Path:
    return target.with_suffix(".json")


def _write_sidecar(target: Path, payload: dict, *, fmt: str, shape: str,
                   table: dict[str, Any], extra: Optional[dict[str, Any]] = None) -> Path:
    sidecar = _sidecar(
        payload, fmt=fmt, shape=shape, table=table, name=target.name, extra=extra
    )
    text = json.dumps(sidecar, ensure_ascii=False, indent=2) + "\n"
    path = _sidecar_path(target)
    write_atomic(path, text.encode("utf-8"))
    return path


def _render(payload: dict, fmt: str) -> tuple[str, dict[str, Any], bytes]:
    """构建表与文件字节；``fmt`` 只接受 ``xlsx`` / ``prism``（svg 走图通道）。"""
    if fmt not in ("xlsx", "prism"):
        raise ExportError(f"不支持的导出格式 {fmt!r}")
    shape, table = build_table(payload)
    base_title = str(payload.get("title") or "toxlib 数据表")
    unit = str(table.get("unit") or "").strip()
    title = f"{base_title}（单位：{unit}）" if unit else base_title
    if fmt == "xlsx":
        body = render_xlsx(shape, table, title)
    else:
        body = render_prism(shape, table, title)
    return shape, table, body


def _write_export(payload: dict, *, fmt: str, shape: str, table: dict[str, Any],
                  body: bytes) -> dict[str, Any]:
    root = _project_root(payload)
    save_target = _save_target(payload)
    if save_target is not None:
        target = _with_suffix(save_target, fmt)
        write_atomic(target, body)
        sidecar = _write_sidecar(target, payload, fmt=fmt, shape=shape, table=table)
        return {
            "file": _relative_file(target, root),
            "absolute_path": str(target),
            "name": target.name,
            "bytes": len(body),
            "sidecar": _sidecar_label(sidecar, root),
        }
    directory = _export_directory(payload)
    name = _file_name(payload, fmt)
    rel = f"{directory}/{name}"
    try:
        target = resolve_inside(root, rel)
    except PathEscape as exc:
        raise ExportError(f"导出路径不合法：{exc}") from None
    write_atomic(target, body)
    sidecar = _write_sidecar(target, payload, fmt=fmt, shape=shape, table=table)
    return {
        "file": rel,
        "absolute_path": str(target),
        "name": name,
        "bytes": len(body),
        "sidecar": sidecar.relative_to(root).as_posix(),
    }


def export_file(payload: dict, fmt: str) -> dict[str, Any]:
    """把当前表写成文件；``fmt`` 接受 ``xlsx`` / ``prism`` / ``svg``。"""
    payload = _resolved_payload(payload)
    if fmt == "svg":
        return _export_figures(payload)
    shape, table, body = _render(payload, fmt)
    result = _write_export(payload, fmt=fmt, shape=shape, table=table, body=body)
    result.update({"format": fmt, "shape": shape, "unit": table.get("unit") or ""})
    return result


# --------------------------------------------------------------------------- #
# SVG（从已落盘的分析图通道读回）
# --------------------------------------------------------------------------- #
def _analysis_figures(payload: dict) -> tuple[str, dict[str, str]]:
    """读当前分析已落盘的图；路径全部经 ``read_analysis``（项目内 + sha256 复核）。

    前端只传 ``analysis_id``，不传任何文件路径，所以没有路径穿越面。
    """
    from adapters.analysis.storage import (
        AnalysisIntegrityError,
        AnalysisNotFoundError,
        AnalysisStorageError,
        read_analysis,
    )

    analysis_id = str(payload.get("analysis_id") or "").strip()
    if not analysis_id:
        raise ExportError("没有当前分析的 id：先在分析页运行一次分析")
    root = _project_root(payload)
    try:
        data = read_analysis(root, analysis_id)
    except AnalysisNotFoundError:
        raise ExportError(f"找不到这次分析：{analysis_id}") from None
    except AnalysisIntegrityError as exc:
        raise ExportError(f"分析产物完整性校验失败：{exc}") from None
    except AnalysisStorageError as exc:
        raise ExportError(str(exc)) from None
    figures = {
        str(name): str(svg)
        for name, svg in (data.get("figures") or {}).items()
        if str(svg).strip()
    }
    if not figures and str(data.get("figure") or "").strip():
        figures = {"figure": str(data["figure"])}
    if not figures:
        raise ExportError("这次分析没有图：勾选「生成图」重跑后再导出 SVG")
    return analysis_id, figures


def _export_figures(payload: dict) -> dict[str, Any]:
    """把当前分析已有的每张图各写一个 ``export-<实验>-<时刻>-<图名>.svg``。

    另存为时写到宿主对话框给的路径；多张图共用用户选的名字，按 ``-<图名>`` 派生
    兄弟文件（旁注也各写一份）。
    """
    analysis_id, figures = _analysis_figures(payload)
    root = _project_root(payload)
    save_target = _save_target(payload)
    directory = None if save_target is not None else _export_directory(payload)
    exp = _safe(payload.get("exp") or "analysis")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    files: list[dict[str, Any]] = []
    for name, svg in figures.items():
        if save_target is not None:
            base = _with_suffix(save_target, "svg")
            target = base if len(figures) == 1 else base.with_name(
                f"{base.stem}-{_safe(name)}{base.suffix}"
            )
        else:
            rel = f"{directory}/export-{exp}-{stamp}-{_safe(name)}.svg"
            try:
                target = resolve_inside(root, rel)
            except PathEscape as exc:
                raise ExportError(f"导出路径不合法：{exc}") from None
        body = svg.encode("utf-8")
        write_atomic(target, body)
        sidecar = _write_sidecar(
            target, payload, fmt="svg", shape="", table={},
            extra={"analysis_id": analysis_id, "figure": name},
        )
        files.append({
            "file": _relative_file(target, root),
            "absolute_path": str(target),
            "name": target.name,
            "bytes": len(body),
            "sidecar": _sidecar_label(sidecar, root),
        })
    first = files[0]
    return {
        "format": "svg",
        "files": files,
        "count": len(files),
        "file": first["file"],
        "absolute_path": first["absolute_path"],
        "name": first["name"],
        "bytes": sum(item["bytes"] for item in files),
        "analysis_id": analysis_id,
        "sidecar": first["sidecar"],
    }


# --------------------------------------------------------------------------- #
# 打开
# --------------------------------------------------------------------------- #
def _open_via(command: str):
    def opener(target: str) -> None:
        subprocess.run([command, target], check=True)

    return opener


def _default_opener():
    """系统文件关联打开：Windows ``startfile``，macOS ``open``，其它 ``xdg-open``。"""
    if os.name == "nt":
        return getattr(os, "startfile", None)
    if sys.platform == "darwin":
        return _open_via("open")
    return _open_via("xdg-open")


def open_in_prism(payload: dict, *, opener=None) -> dict[str, Any]:
    """用系统文件关联打开 ``.prism``（不起脚本、不做进程管理）。

    三种来源，优先级从高到低：

    1. ``_save_path``（宿主按一键令牌注入的另存为绝对路径）——直接打开它；
    2. ``file``（项目内相对路径，刚从项目内导出）——直接打开，**不再另写一份**；
    3. 都没有——保持旧行为：先写原生 ``.prism`` 再打开。
    """
    save_path = payload.get("_save_path")
    if isinstance(save_path, str) and save_path.strip():
        target = Path(save_path).expanduser()
        if not target.is_absolute():
            raise ExportError("另存为路径必须是宿主对话框返回的绝对路径")
        if not target.is_file():
            raise ExportError(f"要打开的文件不存在：{target}")
        result = {
            "file": None,
            "absolute_path": str(target),
            "name": target.name,
            "format": "prism",
        }
    elif payload.get("file"):
        root = _project_root(payload)
        try:
            target = resolve_inside(root, str(payload["file"]))
        except PathEscape as exc:
            raise ExportError(f"要打开的文件路径不合法：{exc}") from None
        if not target.is_file():
            raise ExportError(f"要打开的文件不存在：{payload['file']}")
        result = {
            "file": str(payload["file"]),
            "absolute_path": str(target),
            "name": target.name,
            "format": "prism",
        }
    else:
        result = export_file(payload, "prism")
        target = Path(result["absolute_path"])

    if opener is None:
        opener = _default_opener()
    if opener is None:
        raise ExportError("当前系统没有可用的文件关联打开方式")
    try:
        opener(str(target))
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ExportError(f"无法用系统文件关联打开：{exc}") from None
    result.update({"opened": True, "format": "prism"})
    return result


# --------------------------------------------------------------------------- #
# 操作处理器（插件入口注册）
# --------------------------------------------------------------------------- #
def handle_export(payload: dict) -> dict[str, Any]:
    fmt = str(payload.get("format") or "").strip().lower()
    if fmt not in FORMATS:
        raise ExportError(f"不支持的导出格式 {fmt!r}；可用：{' / '.join(FORMATS)}")
    return export_file(payload, fmt)


def handle_open_in_prism(payload: dict) -> dict[str, Any]:
    return open_in_prism(payload)


def handle_build_prism(payload: dict) -> dict[str, Any]:
    """b-1376：委托给 ``prism_builder``（延迟导入，避免模块初始化环）。

    构建失败转成宿主可透传的 ``PluginActionError``：API 错误带稳定 ``code`` 与
    ``details.reason_code``，中文原文给界面 notice。
    """
    from adapters.ui.plugin_actions import PluginActionError
    from prism_builder import PrismBuildError
    from prism_builder import handle_build_prism as _build

    try:
        return _build(payload)
    except PrismBuildError as exc:
        unsupported_tokens = (
            "PENDING", "UNSUPPORTED", "PARENT_ONLY", "UNKNOWN_METHOD", "NOT_OPEN",
            "NO_SUPPORT",
        )
        code = (
            "E_PRISM_UNSUPPORTED"
            if any(token in exc.reason_code for token in unsupported_tokens)
            else "E_PRISM_BUILD_FAILED"
        )
        raise PluginActionError(
            code,
            exc.message,
            action=BUILD_PRISM,
            details={"reason_code": exc.reason_code, **exc.details},
        ) from None


HANDLERS = {
    EXPORT: handle_export,
    OPEN_IN_PRISM: handle_open_in_prism,
    BUILD_PRISM: handle_build_prism,
}


__all__ = [
    "ACTION_IDS",
    "BUILD_PRISM",
    "EXPORT",
    "EXPORT_DIR",
    "ExportError",
    "FORMATS",
    "HANDLERS",
    "OPEN_IN_PRISM",
    "build_table",
    "export_file",
    "handle_build_prism",
    "handle_export",
    "handle_open_in_prism",
    "open_in_prism",
    "render_prism",
    "render_xlsx",
]
