"""qPCR A / B / C 三套契约投影（具体格式落点，``core/*/adapters`` 例外）。

输入仍是**实验记录的通用长表**；输出是 ``reference/qpcr/pipeline/原始数据导出的后处理/``
下三份 toxfig 需求 config 的表头：

- **A 多系列折线**：``series, x, y``〔事实 · ``toxfig_需求A_多系列折线.config.json``〕；
- **B 96 孔状态矩阵**：``行, 1 … 12``〔事实 · ``toxfig_需求B_96孔状态矩阵.config.json``〕；
- **C 标准曲线与效率 E**：``X, Y``，X 已是 log10〔事实 · ``toxfig_需求C_标准曲线与效率E.config.json``〕。

表头常量**直接复用** ``core.calculators.qpcr.projections`` 里已有的三份定义
（``AMPLIFICATION_HEADER`` / ``MATRIX_HEADER`` / ``STANDARD_CURVE_HEADER``，
该模块 :40-47），不在这里再抄一遍列名。

**toxfig 侧待新增**〔事实 · b-554 Q7，finding 16〕：toxfig 现有 TYPES 只有
``figure`` 的 ``group,series,value`` 与 ``prism`` 的 ``wide/xy/grouped_grid/rm_grid``；
**没有 A（多系列折线）与 B（96 孔矩阵）的形状**。所以本模块产出 A/B 是
「本仓先产出、toxfig 侧待新增形状」，**不是说 toxfig 现在能吃**。
只有 C 与 toxfig ``linear_reg`` 的 ``X,Y`` 完全一致（``toxfig.py:908-914``）。
"""

from __future__ import annotations

from typing import Any, Iterable, Optional

from core.calculators.qpcr.projections import (
    AMPLIFICATION_HEADER,
    MATRIX_HEADER,
    PLATE_COLS,
    PLATE_ROWS,
    STANDARD_CURVE_HEADER,
)

from ._common import (
    ordered_unique,
    parse_number,
    pick_series,
    require_column,
    require_value,
    table,
    tidy_rows,
)

#: A 只取 config 必填的三列（已有常量含可选追溯列，本投影不产）。
A_HEADER = AMPLIFICATION_HEADER[:3]
#: B 的 8×12 矩阵表头 ``("行","1",…,"12")``。
B_HEADER = MATRIX_HEADER
#: C 的 ``("X","Y")``。
C_HEADER = STANDARD_CURVE_HEADER[:2]

#: toxfig 侧尚不存在的形状（写进报告 / 文档，避免误以为现成可投）。
TOXFIG_PENDING_SHAPES = (
    "qPCR A：series,x,y 多系列折线（toxfig 侧待新增）",
    "qPCR B：行,1..12 的 96 孔状态矩阵（toxfig 侧待新增）",
)


# ── A：多系列折线（series,x,y）──────────────────────────────────────── #
def project_qpcr_a(
    rows: Optional[Iterable[Any]],
    *,
    series_column: str = "series",
    x_column: str = "group",
) -> dict[str, Any]:
    """A 多系列折线：``series, x, y``。

    〔推断〕长表没有独立的数值 x 列，默认 ``series`` = 曲线系列（如孔/样本/靶标）、
    ``group`` = x（循环数 / 温度，文本解析为数字）、``value`` = y（ΔRn 等）。
    需要别的来源时用 ``series_column=`` / ``x_column=`` 覆盖。

    每个系列的 x 升序输出；缺 y 的行整行报错（缺测应在长表里不出现，不补 0）。
    """
    require_column(series_column, family="qPCR A")
    require_column(x_column, family="qPCR A")
    data = tidy_rows(rows)
    if not data:
        raise ValueError("qPCR A 投影需要至少一行数据")
    curves = ordered_unique(row[series_column] for row in data)
    out_rows: list[list[Any]] = []
    for curve in curves:
        points: list[tuple[float, int, float]] = []
        for index, row in enumerate(data):
            if row[series_column] != curve:
                continue
            x = parse_number(
                row[x_column],
                where=f"第 {index + 1} 行 {x_column}",
                hint="qPCR A 的 x 必须是数字（默认取 group）",
            )
            y = require_value(row, index + 1, family="qPCR A")
            points.append((x, index, y))
        points.sort(key=lambda item: (item[0], item[1]))
        for x, _, y in points:
            out_rows.append([curve, x, y])
    return table(A_HEADER, out_rows)


# ── B：96 孔状态矩阵（行, 1..12）────────────────────────────────────── #
def project_qpcr_b(
    rows: Optional[Iterable[Any]],
    *,
    row_column: str = "group",
    column_column: str = "replicate",
    state_column: str = "note",
) -> dict[str, Any]:
    """B 96 孔状态矩阵：``行, 1 … 12``，格值是离散状态文字。

    〔推断〕长表的 ``value`` 是数值列、不能承载离散状态，所以默认
    ``group`` = 行号（A–H）、``replicate`` = 列号（1–12）、``note`` = 状态标签。
    空单元格 = 该孔没上样（输出空串 ``""``，与既有 B 投影一致）。

    **toxfig 侧待新增**：toxfig 没有矩阵入口，本表由本仓先产出。
    """
    for name in (row_column, column_column, state_column):
        require_column(name, family="qPCR B")
    data = tidy_rows(rows)
    cells: dict[tuple[str, int], str] = {}
    for index, row in enumerate(data):
        raw_row = row[row_column]
        row_label = str(raw_row).strip().upper() if raw_row is not None else ""
        if row_label not in PLATE_ROWS:
            raise ValueError(
                f"第 {index + 1} 行 {row_column}={raw_row!r} 不是 96 孔的行号"
                f"（应为 A–H）"
            )
        raw_col = row[column_column]
        try:
            col_number = int(str(raw_col).strip())
        except (TypeError, ValueError):
            raise ValueError(
                f"第 {index + 1} 行 {column_column}={raw_col!r} 不是 96 孔的列号"
                f"（应为 1–12）"
            ) from None
        if col_number not in PLATE_COLS:
            raise ValueError(
                f"第 {index + 1} 行 {column_column}={col_number} 超出 96 孔的列号 1–12"
            )
        key = (row_label, col_number)
        if key in cells:
            raise ValueError(f"qPCR B 的孔位 {row_label}{col_number} 出现两次")
        state = row[state_column]
        cells[key] = "" if state is None else str(state)
    out_rows = [
        [row_label, *[cells.get((row_label, col), "") for col in PLATE_COLS]]
        for row_label in PLATE_ROWS
    ]
    return table(B_HEADER, out_rows)


# ── C：标准曲线与效率 E（X,Y）──────────────────────────────────────── #
def project_qpcr_c(
    rows: Optional[Iterable[Any]],
    *,
    series: Optional[str] = None,
    x_column: str = "group",
) -> dict[str, Any]:
    """C 标准曲线：``X, Y``，X 已是 log10 稀释倍数。

    〔事实 · ``toxfig.py:908-914``〕与 toxfig ``linear_reg`` 的 ``X,Y`` 完全一致。
    〔推断〕默认 ``group`` = X（已取对数的稀释度，文本解析为数字）、
    ``value`` = Y（Ct）；按 X 升序输出。
    """
    require_column(x_column, family="qPCR C")
    data = pick_series(tidy_rows(rows), series, family="qPCR C")
    points: list[tuple[float, int, float]] = []
    for index, row in enumerate(data):
        x = parse_number(
            row[x_column],
            where=f"第 {index + 1} 行 {x_column}",
            hint="qPCR C 的 X 必须是数字（默认取 group，且应已是 log10）",
        )
        y = require_value(row, index + 1, family="qPCR C")
        points.append((x, index, y))
    points.sort(key=lambda item: (item[0], item[1]))
    return table(C_HEADER, [[x, y] for x, _, y in points])


__all__ = [
    "A_HEADER",
    "B_HEADER",
    "C_HEADER",
    "TOXFIG_PENDING_SHAPES",
    "project_qpcr_a",
    "project_qpcr_b",
    "project_qpcr_c",
]
