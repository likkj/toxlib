"""实验记录长表的分隔文本编解码（原则 1 许可的 ``core/*/adapters`` 例外）。

- 列名与列序一律取 ``core.design.experiment_record.DATA_COLUMNS``，这里不重定义；
- 输出 UTF-8 **无 BOM**、逗号分隔、``\\n`` 行尾（U2 既有拍板）；
- ``value`` 为 ``None`` 时落成空单元格，读回时仍为 ``""``，由上层归一成 ``None``；
- 读侧容忍输入 BOM（表格软件常带），但**写侧永远不写 BOM**。

纯函数、无文件 I/O：只吃 / 吐字节串，落盘由 ``adapters/storage`` 的 provider 做。
"""

from __future__ import annotations

import csv
import io
from typing import Any, Iterable

from core.design.experiment_record import DATA_COLUMNS


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def encode_long_table(rows: Iterable[dict[str, Any]]) -> bytes:
    """行字典 → UTF-8 无 BOM 的分隔文本字节串（首行表头）。"""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(DATA_COLUMNS)
    for row in rows:
        writer.writerow([_cell(row.get(column)) for column in DATA_COLUMNS])
    return buffer.getvalue().encode("utf-8")


def decode_long_table(data: bytes) -> list[dict[str, str]]:
    """分隔文本字节串 → 行字典（表头必须与 ``DATA_COLUMNS`` 逐字一致）。"""
    text = data.decode("utf-8-sig")
    reader = csv.reader(io.StringIO(text))
    try:
        header = next(reader)
    except StopIteration:
        raise ValueError("长表为空（缺表头）") from None
    header = [cell.strip() for cell in header]
    if len(header) != len(DATA_COLUMNS) or tuple(header) != DATA_COLUMNS:
        raise ValueError(
            f"长表表头不符：{header!r}；应为 {list(DATA_COLUMNS)}"
        )
    rows: list[dict[str, str]] = []
    for line_no, values in enumerate(reader, start=2):
        if not values or all(cell == "" for cell in values):
            continue
        if len(values) > len(DATA_COLUMNS):
            raise ValueError(f"第 {line_no} 行列数多于表头：{len(values)} > {len(DATA_COLUMNS)}")
        padded = list(values) + [""] * (len(DATA_COLUMNS) - len(values))
        rows.append(dict(zip(DATA_COLUMNS, padded)))
    return rows


__all__ = ["encode_long_table", "decode_long_table"]
