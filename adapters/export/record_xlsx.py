"""实验记录 xlsx 导出（b-585 / b-623）。

**一条记录 → 一个工作簿，按指标（``series``）分 sheet**：sheet 内行 = 重复
（``replicate``，缺省用占位名）、列 = 组别（``group``）、单元格 = ``value``。
同一 ``(重复, 组别)`` 出现多行时按行拆开，不静默丢值。``sample`` 字段仍留在
长表契约里，但导出不含样本列（b-623：界面与导出都不出现样本概念）。

``unit`` 放在列头：``组别 (单位)``——同一组内取首个非空单位，表里直接可读。

Excel 硬约束在这里收口：sheet 名 ≤ 31 字符、去掉 ``: \\ / ? * [ ]``、重名加 ``-2``
序号。xlsx 是具体格式名，所以本模块在 ``adapters/`` 下，``core/`` 不出现它。
"""

from __future__ import annotations

import re
from io import BytesIO
from pathlib import Path
from typing import Any, Iterable, Optional

from openpyxl import Workbook

from adapters.storage.dir_manifest.atomic import write_atomic

#: xlsx 的 HTTP media type。
XLSX_MEDIA_TYPE = (
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
)

#: Excel sheet 名的硬约束。
SHEET_NAME_LIMIT = 31
_INVALID_SHEET_CHARS = re.compile(r"[:\\/?*\[\]]")

#: 行 / 列缺值时的占位标签。b-623：行 = 重复，不再用样本。
_REPEAT_FALLBACK = "重复"
_GROUP_FALLBACK = "(未分组)"
_SERIES_FALLBACK = "(未命名指标)"


def _text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def series_names(rows: Iterable[dict[str, Any]]) -> list[str]:
    """按首次出现顺序给出指标名（空指标归到一个占位名）。"""
    names: list[str] = []
    for row in rows:
        name = _text(row.get("series")) or _SERIES_FALLBACK
        if name not in names:
            names.append(name)
    return names


def sheet_name(series: str, used: set[str]) -> str:
    """把指标名变成合法且唯一的 sheet 名；``used`` 存 ``casefold`` 后的名字。"""
    base = _INVALID_SHEET_CHARS.sub("_", _text(series)).strip() or "series"
    base = base[:SHEET_NAME_LIMIT]
    name = base
    index = 2
    while name.casefold() in used:
        suffix = f"-{index}"
        name = base[: SHEET_NAME_LIMIT - len(suffix)] + suffix
        index += 1
    used.add(name.casefold())
    return name


def _fill_sheet(sheet: Any, rows: list[dict[str, Any]]) -> None:
    """把一个指标的所有行摊成「行=重复、列=组别」的矩阵。"""
    groups: list[str] = []
    buckets: dict[str, dict[str, list[tuple[Any, str, str]]]] = {}
    row_order: list[str] = []
    for row in rows:
        group = _text(row.get("group")) or _GROUP_FALLBACK
        if group not in groups:
            groups.append(group)
        # b-623：行键只看 replicate；sample 不参与导出。
        key = _text(row.get("replicate")) or _REPEAT_FALLBACK
        if key not in buckets:
            buckets[key] = {}
            row_order.append(key)
        buckets[key].setdefault(group, []).append(
            (row.get("value"), _text(row.get("replicate")), _text(row.get("unit")))
        )

    headers: list[str] = [_REPEAT_FALLBACK]
    for group in groups:
        unit = ""
        for key in row_order:
            for _value, _replicate, candidate in buckets[key].get(group, []):
                if candidate:
                    unit = candidate
                    break
            if unit:
                break
        headers.append(f"{group} ({unit})" if unit else group)
    sheet.append(headers)

    for key in row_order:
        key_rows = max(
            (len(buckets[key].get(group, [])) for group in groups), default=1
        ) or 1
        for index in range(key_rows):
            label = key
            if key_rows > 1:
                hint = ""
                for group in groups:
                    entries = buckets[key].get(group, [])
                    if index < len(entries) and entries[index][1]:
                        hint = entries[index][1]
                        break
                label = f"{key} [{hint}]" if hint else f"{key} ({index + 1})"
            line: list[Any] = [label]
            for group in groups:
                entries = buckets[key].get(group, [])
                value = entries[index][0] if index < len(entries) else None
                line.append(value)
            sheet.append(line)


def _table_row_groups(rows: Optional[list], tables: Optional[list]) -> list[list[dict[str, Any]]]:
    """导出分组：给了多张表就每张表一组，否则整份 ``rows`` 一组（旧单表行为）。

    ``tables`` 接受 ``[{rows: [...]}]``（存储读回的 ``record["tables"]``）或
    直接的行数组；每张表各自按指标分 sheet，同名指标也不会被并到一张表里。
    """
    if not tables:
        return [list(rows or [])]
    groups: list[list[dict[str, Any]]] = []
    for item in tables:
        if isinstance(item, dict):
            groups.append(list(item.get("rows") or []))
        else:
            groups.append(list(item or []))
    return groups


def build_record_workbook(
    payload: Optional[dict],
    rows: Optional[list],
    tables: Optional[list] = None,
) -> bytes:
    """把一个记录的过程信息与长表行导成一个 xlsx 的字节。

    ``tables``（b-844）非空时按**每张表**分 sheet（表内仍按指标分）；
    不给则整份 ``rows`` 按指标分 —— 旧单表记录的产物逐字不变。
    """
    payload = payload or {}
    workbook = Workbook()
    workbook.remove(workbook.active)
    # b-1535 attempt-3：日期区间口径随导出保留在文档属性（不新增 sheet / 不改表格行）。
    record_date = str(payload.get("date") or "").strip()
    record_date_end = str(payload.get("date_end") or "").strip()
    if record_date:
        workbook.properties.title = str(payload.get("record_id") or "")
        workbook.properties.subject = "experiment record"
        workbook.properties.description = (
            f"date={record_date}" + (f"; date_end={record_date_end}" if record_date_end else "")
        )

    used: set[str] = set()
    created = 0
    for data_rows in _table_row_groups(rows, tables):
        for name in series_names(data_rows):
            series_rows = [
                row
                for row in data_rows
                if (_text(row.get("series")) or _SERIES_FALLBACK) == name
            ]
            sheet = workbook.create_sheet(sheet_name(name, used))
            _fill_sheet(sheet, series_rows)
            created += 1
    if not created:
        sheet = workbook.create_sheet("record")
        sheet.append(["record_id", "message"])
        sheet.append([payload.get("record_id") or "", "该记录没有数据行"])

    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def write_record_xlsx(
    path: Path | str,
    payload: Optional[dict],
    rows: Optional[list],
    tables: Optional[list] = None,
) -> list[str]:
    """写 xlsx 到 ``path``；返回 sheet 名列表。"""
    blob = build_record_workbook(payload, rows, tables)
    write_atomic(path, blob)
    return _workbook_sheet_names(rows, tables)


def _workbook_sheet_names(
    rows: list[dict[str, Any]], tables: Optional[list] = None
) -> list[str]:
    used: set[str] = set()
    names: list[str] = []
    for data_rows in _table_row_groups(rows, tables):
        for name in series_names(data_rows):
            names.append(sheet_name(name, used))
    return names or ["record"]


__all__ = [
    "XLSX_MEDIA_TYPE",
    "SHEET_NAME_LIMIT",
    "build_record_workbook",
    "series_names",
    "sheet_name",
    "write_record_xlsx",
]
