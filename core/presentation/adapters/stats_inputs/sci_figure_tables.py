"""sci-figure 两种长表形状的投影（具体格式落点，``core/*/adapters`` 例外）。

输入仍是实验记录的通用长表；输出形状取自 b-554 对 sci-figure-kit 模板的实测：

- ``bar-with-points``：``group,value``
  〔事实 · ``非私人项目/sci-figure-kit-mods/mods/sci-figure/templates/bar-with-points.py:8-10``
  「需要两列 group / value」〕；
- ``scatter-groups``：``x,y,group``
  〔事实 · ``…/templates/scatter-groups.py:8-10``「需要三列 x, y 数值, group 分组名」〕。

**series 与 x,y 的语义差别**〔事实 · b-554 Q7，finding 16〕：toxfig 的 ``series``
是**分组维度**（柱按 series 并排），sci-figure 的 ``x`` 是**数值轴**、``group``
才是分组。因此两个投影的映射不同：

- ``bar``：``group`` → ``group``、``value`` → ``value``；inner ``series`` 只用来
  选一个指标（一次只能投一个，否则柱会重名）。
- ``scatter``：〔推断〕``group`` 列（文本解析为数字）→ ``x``、``value`` → ``y``、
  ``series`` → ``group``（内部分组/系列在散点里是颜色分组）。需要别的来源时用
  ``x_column=`` / ``group_column=`` 覆盖；``series=`` 可先把内部指标过滤成一个。
"""

from __future__ import annotations

from typing import Any, Iterable, Optional

from ._common import (
    ordered_unique,
    parse_number,
    pick_series,
    require_column,
    require_value,
    series_labels,
    table,
    tidy_rows,
)

#: sci-figure 模板的文件约定（不是 toxfig 的 shape 名）。
SCI_FIGURE_SHAPES = ("bar_with_points", "scatter_groups")


def project_bar_with_points(
    rows: Optional[Iterable[Any]], *, series: Optional[str] = None
) -> dict[str, Any]:
    """``bar-with-points`` 的长表：``group, value``。

    〔事实 · ``bar-with-points.py:8-10``〕只要 ``group`` 与 ``value`` 两列。
    ``series`` 是内部指标维度，这里只用于选一个指标，不输出。
    """
    data = pick_series(tidy_rows(rows), series, family="sci-figure bar")
    out_rows = [
        [row["group"], require_value(row, index + 1, family="sci-figure bar")]
        for index, row in enumerate(data)
    ]
    return table(("group", "value"), out_rows)


def project_scatter_groups(
    rows: Optional[Iterable[Any]],
    *,
    x_column: str = "group",
    group_column: str = "series",
    series: Optional[str] = None,
) -> dict[str, Any]:
    """``scatter-groups`` 的长表：``x, y, group``。

    〔事实 · ``scatter-groups.py:8-10``〕x / y 是数值、group 是分组名。
    〔推断〕内部 ``group`` 默认当数值 x（散点的横轴），内部 ``series`` 默认当
    sci-figure 的 ``group``（颜色分组）；这只是一种映射假设，可用参数覆盖。

    输出按 ``group`` 首次出现序、组内按 x 升序排列。
    """
    require_column(x_column, family="sci-figure scatter")
    require_column(group_column, family="sci-figure scatter")
    data = tidy_rows(rows)
    if series is not None:
        labels = series_labels(data)
        if series not in labels:
            raise ValueError(
                f"sci-figure scatter 投影找不到指标 {series!r}；可用：{labels!r}"
            )
        data = [row for row in data if row["series"] == series]

    groups = ordered_unique(row[group_column] for row in data)
    out_rows: list[list[Any]] = []
    for group in groups:
        points: list[tuple[float, int, float]] = []
        for index, row in enumerate(data):
            if row[group_column] != group:
                continue
            x = parse_number(
                row[x_column],
                where=f"第 {index + 1} 行 {x_column}",
                hint="sci-figure scatter 的 x 必须是数字（默认取 group）",
            )
            y = require_value(row, index + 1, family="sci-figure scatter")
            points.append((x, index, y))
        points.sort(key=lambda item: (item[0], item[1]))
        for x, _, y in points:
            out_rows.append([x, y, group])
    return table(("x", "y", "group"), out_rows)


__all__ = [
    "SCI_FIGURE_SHAPES",
    "project_bar_with_points",
    "project_scatter_groups",
]
