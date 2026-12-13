"""toxfig 六族表头投影（具体格式落点，原则 1 许可的 ``core/*/adapters`` 例外）。

输入一律是**实验记录的通用长表**（``group, series, value, unit, replicate,
sample, note``，经 ``_common.tidy_rows`` 归一）；本模块只做
「长表 → toxfig 表」的单向形状变换，**不反解析**、不做统计、不写文件。

六族表头的出处（〔事实〕，逐条指到 b-554 查到的代码行）：

- ``wide``：每组一列、列名 = 组名、行 = 重复
  （``toxfig/toxfig.py:666-676`` 的 oneway；ttest 同形 ``:715``）；
- ``xy``：``X,Y``（``toxfig.py:908-914``）或 ``X,Y1,Y2,Y3``
  （``toxfig.py:832-838``）；
- ``grouped_grid``：首列行标题 + ``<时间>_<重复>``，重复数由模板固定
  （``toxfig.py:689-705`` 的 twoway 5 重复；``:789-802`` 的 twoway_r3 3 重复；
  ``:811-822`` 的 oneway_grouped_r3 3 重复）；
- ``rm_grid``：首列「组」+ ``d1_1 … d9_9``（``toxfig.py:847-858``）；
- ``spss_long``：因子列 + 恰好一个数值列 + ``分析.json`` 的 spec
  （``toxfig.py:922-932``；``prism_auto/capabilities.py:170-182``）；
- ``series_long``：``group,series,value``（``toxfig.py:942-950``；
  ``capabilities.py:194-200``）。

〔推断〕列名可配的只有两处：grouped_grid / rm_grid 的**首列标题**（Prism 按
位置读，首格文字不参与分析），以及 xy 的 **X 取自哪个长表列**（长表没有独立的
数值 x 列，默认取 ``group`` 的文本并解析为数字）。其余表头逐字固定。
"""

from __future__ import annotations

from typing import Any, Iterable, Optional, Sequence

from ._common import (
    Row,
    fill_slots,
    ordered_unique,
    parse_number,
    pick_series,
    require_column,
    require_value,
    table,
    tidy_rows,
)

#: toxfig spss 的 ``分析.json`` 允许的分析种类
#: 〔事实 · ``toxfig/toxfig.py:928-932``；``capabilities.py:172``〕。
SPSS_ANALYSIS_KINDS = ("one_way_anova", "two_way_anova", "kruskal_wallis")

#: 六族的稳定键（调用方可按名查；不是文件格式名）。
TOXFIG_SHAPES = (
    "wide",
    "xy",
    "grouped_grid",
    "rm_grid",
    "spss_long",
    "series_long",
)


# ── wide：每组一列，列名 = 组名，行 = 重复 ──────────────────────────── #
def project_wide(
    rows: Optional[Iterable[Any]], *, series: Optional[str] = None
) -> dict[str, Any]:
    """``wide``：每组一列，列名 = 组名，行 = 重复。

    〔事实 · ``toxfig.py:666-676``〕oneway / ttest 等把 CSV 首行当组名。
    同一 ``group`` 内的行按出现顺序落成重复行；某组更短时其余组的对应行
    留空（``None``），与 Prism 宽表允许列长短不一一致。
    """
    data = pick_series(tidy_rows(rows), series, family="toxfig wide")
    groups = ordered_unique(row["group"] for row in data)
    columns: dict[str, list[Any]] = {group: [] for group in groups}
    for row in data:
        columns[row["group"]].append(row["value"])
    height = max((len(values) for values in columns.values()), default=0)
    out_rows = [
        [
            columns[group][index] if index < len(columns[group]) else None
            for group in groups
        ]
        for index in range(height)
    ]
    return table(groups, out_rows)


# ── xy：X,Y 或 X,Y1,Y2,Y3 ───────────────────────────────────────────── #
def project_xy(
    rows: Optional[Iterable[Any]],
    *,
    series: Optional[str] = None,
    x_column: str = "group",
) -> dict[str, Any]:
    """``xy``：两列 ``X,Y``〔事实 · ``toxfig.py:908-914``〕。

    〔推断〕长表没有独立的数值 x 列，默认把 ``group`` 的文本解析成 X；
    需要别的来源（如 ``sample``）时用 ``x_column=`` 指定。
    """
    require_column(x_column, family="toxfig xy")
    data = pick_series(tidy_rows(rows), series, family="toxfig xy")
    out_rows = []
    for index, row in enumerate(data):
        x = parse_number(
            row[x_column],
            where=f"第 {index + 1} 行 {x_column}",
            hint="toxfig xy 的 X 必须是数字",
        )
        out_rows.append([x, require_value(row, index + 1, family="toxfig xy")])
    return table(("X", "Y"), out_rows)


def project_xy_r3(
    rows: Optional[Iterable[Any]],
    *,
    series: Optional[str] = None,
    x_column: str = "group",
    reps: int = 3,
) -> dict[str, Any]:
    """``xy`` 的 3 重复变体：``X,Y1,Y2,Y3``〔事实 · ``toxfig.py:832-838``〕。

    同一个 X 必须有 ``reps`` 个 Y；``replicate`` 是数字时按它归位，
    否则按出现顺序。
    """
    require_column(x_column, family="toxfig xy_r3")
    data = pick_series(tidy_rows(rows), series, family="toxfig xy_r3")
    xs: list[float] = []
    grouped: dict[float, list[Row]] = {}
    for index, row in enumerate(data):
        x = parse_number(
            row[x_column],
            where=f"第 {index + 1} 行 {x_column}",
            hint="toxfig xy_r3 的 X 必须是数字",
        )
        if x not in grouped:
            grouped[x] = []
            xs.append(x)
        grouped[x].append(row)
    out_rows = []
    for x in xs:
        slots = fill_slots(
            grouped[x], reps, label=f"X={x:g}", family="toxfig xy_r3"
        )
        values = [
            require_value(row, index + 1, family="toxfig xy_r3")
            for index, row in enumerate(slots)
        ]
        out_rows.append([x, *values])
    return table(["X", *[f"Y{index}" for index in range(1, reps + 1)]], out_rows)


# ── grouped_grid：首列行标题 + <时间>_<重复> ────────────────────────── #
def project_grouped_grid(
    rows: Optional[Iterable[Any]],
    *,
    reps: int,
    row_title: str = "处理组",
) -> dict[str, Any]:
    """``grouped_grid``：首列行标题 + ``<时间>_<重复>``。

    〔事实 · ``toxfig.py:689-705``〕twoway 模板固定 5 重复；``:789-802`` /
    ``:811-822`` 的 r3 模板固定 3 重复。**重复数由模板决定，调用方必须显式传
    ``reps``**，本函数不猜。``series`` 在这里是时间标签（如 ``0h`` / ``24h``）。
    """
    if reps < 1:
        raise ValueError(f"toxfig grouped_grid 的 reps 必须 ≥ 1，收到 {reps}")
    data = tidy_rows(rows)
    if not data:
        raise ValueError("toxfig grouped_grid 投影需要至少一行数据")
    groups = ordered_unique(row["group"] for row in data)
    times = ordered_unique(row["series"] for row in data)
    header = [row_title] + [
        f"{time}_{rep}" for time in times for rep in range(1, reps + 1)
    ]
    out_rows = []
    for group in groups:
        cells: list[Any] = []
        for time in times:
            subset = [
                row
                for row in data
                if row["group"] == group and row["series"] == time
            ]
            slots = fill_slots(
                subset,
                reps,
                label=f"{group}/{time}",
                family="toxfig grouped_grid",
            )
            for row in slots:
                if row["value"] is None:
                    raise ValueError(
                        f"toxfig grouped_grid 的 {group}/{time} 有空 value；"
                        f"网格表不接受空单元格"
                    )
                cells.append(float(row["value"]))
        out_rows.append([group, *cells])
    return table(header, out_rows)


# ── rm_grid：首列「组」+ d1_1 … d9_9 ────────────────────────────────── #
def _day_label(text: Any) -> str:
    label = str(text).strip()
    return f"d{label}" if label.isdigit() else label


def project_rm_grid(
    rows: Optional[Iterable[Any]],
    *,
    reps_per_day: int = 9,
    row_title: str = "组",
) -> dict[str, Any]:
    """``rm_grid``：首列「组」+ ``d1_1 … d9_9``〔事实 · ``toxfig.py:847-858``〕。

    9 个日龄 × 9 个重复是 toxfig 模板的固定头；本函数按长表里实际出现的日龄
    生成列，重复数由 ``reps_per_day`` 指定（默认 9）。``series`` 在这里是
    日龄标签（``d1`` 或数字 ``1``，数字会自动补 ``d`` 前缀）。
    """
    if reps_per_day < 1:
        raise ValueError(f"toxfig rm_grid 的 reps_per_day 必须 ≥ 1，收到 {reps_per_day}")
    data = tidy_rows(rows)
    if not data:
        raise ValueError("toxfig rm_grid 投影需要至少一行数据")
    groups = ordered_unique(row["group"] for row in data)
    src_days = ordered_unique(row["series"] for row in data)
    days = [_day_label(day) for day in src_days]
    header = [row_title] + [
        f"{day}_{rep}" for day in days for rep in range(1, reps_per_day + 1)
    ]
    out_rows = []
    for group in groups:
        cells: list[Any] = []
        for src_day in src_days:
            subset = [
                row
                for row in data
                if row["group"] == group and row["series"] == src_day
            ]
            slots = fill_slots(
                subset,
                reps_per_day,
                label=f"{group}/{src_day}",
                family="toxfig rm_grid",
            )
            for row in slots:
                if row["value"] is None:
                    raise ValueError(
                        f"toxfig rm_grid 的 {group}/{src_day} 有空 value；"
                        f"网格表不接受空单元格"
                    )
                cells.append(float(row["value"]))
        out_rows.append([group, *cells])
    return table(header, out_rows)


# ── spss_long：因子列 + 恰好一个数值列 + 分析.json spec ─────────────── #
def project_spss_long(
    rows: Optional[Iterable[Any]],
    *,
    factors: Sequence[str] = ("group",),
    analysis_kind: str,
    post_hoc: Optional[str] = None,
    value_name: str = "value",
) -> dict[str, Any]:
    """``spss_long``：因子列 + 恰好一个数值列 + ``分析.json`` 的 spec。

    〔事实 · ``toxfig.py:922-932``〕默认表头 ``group,value``；``分析.json``
    指定 ``kind`` / ``factors`` / ``post_hoc``。〔事实 ·
    ``capabilities.py:170-182``〕``kind`` 闭集为 ``one_way_anova`` /
    ``two_way_anova`` / ``kruskal_wallis``。

    返回多一个 ``analysis`` 键（就是 ``分析.json`` 的内容），调用方落盘时写它。
    ``value_name`` 只是**输出列名**，数值仍取长表的 ``value`` 列。
    """
    if analysis_kind not in SPSS_ANALYSIS_KINDS:
        raise ValueError(
            f"toxfig spss 的分析种类 {analysis_kind!r} 不支持；"
            f"可用：{list(SPSS_ANALYSIS_KINDS)}"
        )
    factor_list = list(factors)
    if not factor_list:
        raise ValueError("toxfig spss 至少要一个因子列")
    if len(set(factor_list)) != len(factor_list):
        raise ValueError(f"toxfig spss 的因子列重复：{factor_list}")
    for factor in factor_list:
        require_column(factor, family="toxfig spss")
        if factor == value_name:
            raise ValueError(
                f"toxfig spss 的因子列不能是数值列 {value_name!r}；"
                f"因子列与数值列必须分开"
            )
    data = tidy_rows(rows)
    out_rows = [
        [row[factor] for factor in factor_list]
        + [require_value(row, index + 1, family="toxfig spss")]
        for index, row in enumerate(data)
    ]
    analysis: dict[str, Any] = {"kind": analysis_kind, "factors": factor_list}
    if post_hoc is not None:
        analysis["post_hoc"] = post_hoc
    return table([*factor_list, value_name], out_rows, analysis=analysis)


# ── series_long：group,series,value ─────────────────────────────────── #
def project_series_long(rows: Optional[Iterable[Any]]) -> dict[str, Any]:
    """``series_long``：``group,series,value``。

    〔事实 · ``toxfig.py:942-950``〕表头就用这三个名字；x = group，柱按
    series 并排，不跑统计。
    """
    data = tidy_rows(rows)
    out_rows = [
        [row["group"], row["series"], require_value(row, index + 1, family="toxfig series_long")]
        for index, row in enumerate(data)
    ]
    return table(("group", "series", "value"), out_rows)


# ── 分析页数据表（b-613）：wide / xy / grouped 三种 Prism 表型 ────────── #
#: 分析页可切换的表型（不是 toxfig 六族的全部，只取毒理常用的三种）。
ANALYSIS_TABLE_SHAPES = ("wide", "xy", "grouped")

#: 表型的中文名（前端只做展示，真源仍在这里的 id）。
ANALYSIS_TABLE_LABELS = {
    "wide": "列表",
    "xy": "XY",
    "grouped": "分组",
}


def _row_units(rows: Sequence[Row]) -> str:
    units = ordered_unique(
        str(row["unit"]).strip()
        for row in rows
        if row.get("unit") is not None and str(row["unit"]).strip()
    )
    return " / ".join(units)


def _analysis_xy_table(data: Sequence[Row], *, series: Optional[str]) -> dict[str, Any]:
    """分析页 XY 表：X（独立数值列）+ 每个指标一列，重复在 ``Y1..Yk`` 子列。

    X 取 ``group`` 的数值文本；组名不能转数字、或两个组名解析成同一个数时
    抛中文 ``ValueError``（前端据此说明「无法生成 XY 表」）。``series`` 是曲线
    （指标）身份，未指定时要求长表只有一个指标（``pick_series`` 的既有口径）。
    """
    picked = pick_series(data, series, family="分析页 XY 表")
    labels: dict[float, str] = {}
    xs: list[float] = []
    buckets: dict[tuple[float, str], list[Any]] = {}
    for row in picked:
        label = str(row["group"]).strip()
        try:
            x = float(label)
        except ValueError:
            raise ValueError(
                f"这批记录的组名不是数值（{label!r}），无法生成 XY 表；"
                f"请改用列表表或分组表"
            ) from None
        if x in labels:
            if labels[x] != label:
                raise ValueError(
                    f"组名 {labels[x]!r} 与 {label!r} 解析成同一个数值 {x:g}，"
                    f"X 轴无法区分；请改用列表表或分组表"
                )
        else:
            labels[x] = label
            xs.append(x)
        buckets.setdefault((x, row["series"]), []).append(row.get("value"))
    names = ordered_unique(row["series"] for row in picked)
    reps = max((len(values) for values in buckets.values()), default=1)
    header: list[Any] = ["X"]
    subheader: list[Any] = [""]
    for name in names:
        for rep in range(1, reps + 1):
            header.append(name)
            subheader.append(f"Y{rep}")
    out_rows = []
    for x in xs:
        cells: list[Any] = [x]
        for name in names:
            values = buckets.get((x, name), [])
            for rep in range(reps):
                cells.append(values[rep] if rep < len(values) else None)
        out_rows.append(cells)
    return table(header, out_rows, subheader=subheader)


def _analysis_grouped_table(data: Sequence[Row]) -> dict[str, Any]:
    """分析页分组表：首列行标题（组）+ ``<series>_<重复>`` 子列。

    与 ``project_grouped_grid`` 的区别只在**容忍缺测**：某格重复不足时按出现
    顺序填、剩余单元格留空；``project_grouped_grid`` 是 toxfig 落盘用、必须
    恰好整格，语义不动。
    """
    groups = ordered_unique(row["group"] for row in data)
    times = ordered_unique(row["series"] for row in data)
    buckets: dict[tuple[Any, Any], list[Any]] = {}
    for row in data:
        buckets.setdefault((row["group"], row["series"]), []).append(row.get("value"))
    reps = max((len(values) for values in buckets.values()), default=1)
    header: list[Any] = ["处理组"] + [
        f"{time}_{rep}" for time in times for rep in range(1, reps + 1)
    ]
    out_rows = []
    for group in groups:
        cells: list[Any] = []
        for time in times:
            values = buckets.get((group, time), [])
            for rep in range(reps):
                cells.append(values[rep] if rep < len(values) else None)
        out_rows.append([group, *cells])
    return table(header, out_rows)


def project_analysis_table(
    rows: Optional[Iterable[Any]], *, shape: str, series: Optional[str] = None
) -> dict[str, Any]:
    """分析页数据表投影（b-613）：一行记录 → 三种 Prism 表型之一。

    - ``wide``（列表）：复用 ``project_wide``——列标题 = 组名（不带单位）、
      行 = 重复；某组更短时其余组对应行留空；
    - ``xy``：X（独立一列数值）+ 每个指标一列，重复在 ``Y1..Yk`` 子列；
    - ``grouped``：首列行标题 + ``<series>_<重复>`` 子列，容忍缺测；
      ``series`` 给了就只投这一个指标（b-868：此前 grouped 忽略 series，
      指标下拉点了没反应）。

    返回值在 ``table()`` 的统一形状上加 ``subheader``（XY 的 Y1..Yk；其余为空）
    与 ``unit``（表头上方说明行的单位，列标题里不带）。不可投影时抛中文
    ``ValueError``，由调用方转成「该表型不可用 + 原因」。
    """
    data = tidy_rows(rows)
    if not data:
        raise ValueError("没有数据可投影：先勾选包含长表的实验记录")
    if shape == "wide":
        picked = pick_series(data, series, family="分析页列表表")
        out = project_wide(picked)
        out.setdefault("subheader", [])
        out["unit"] = _row_units(picked)
        return out
    if shape == "xy":
        out = _analysis_xy_table(data, series=series)
        out["unit"] = _row_units(
            [row for row in data if series is None or row["series"] == series]
        )
        return out
    if shape == "grouped":
        picked = (
            data
            if series is None
            else pick_series(data, series, family="分析页分组表")
        )
        out = _analysis_grouped_table(picked)
        out.setdefault("subheader", [])
        out["unit"] = _row_units(picked)
        return out
    raise ValueError(
        f"未知表型 {shape!r}；可用：{list(ANALYSIS_TABLE_SHAPES)}"
    )


def analysis_table_options(
    rows: Optional[Iterable[Any]], *, series: Optional[str] = None
) -> dict[str, Any]:
    """三种表型的可用性 + 默认建议（b-613）。

    - ``suggested``：能生成 XY 表（组名全部可数值化且一一对应）就建议 XY，
      否则建议列表表——「有剂量走 XY，只有分组走列表」；
    - ``shapes[]``：每种表型都列出来（前端不静默隐藏），不可用的带中文
      ``reason``（后端原样给前端显示）。
    """
    shapes = []
    for shape in ANALYSIS_TABLE_SHAPES:
        try:
            project_analysis_table(rows, shape=shape, series=series)
        except ValueError as exc:
            shapes.append(
                {
                    "id": shape,
                    "label": ANALYSIS_TABLE_LABELS[shape],
                    "available": False,
                    "reason": str(exc),
                }
            )
        else:
            shapes.append(
                {
                    "id": shape,
                    "label": ANALYSIS_TABLE_LABELS[shape],
                    "available": True,
                    "reason": "",
                }
            )
    available = [item["id"] for item in shapes if item["available"]]
    if "xy" in available:
        suggested = "xy"
    elif "wide" in available:
        suggested = "wide"
    else:
        suggested = available[0] if available else "wide"
    return {"suggested": suggested, "shapes": shapes}


__all__ = [
    "ANALYSIS_TABLE_LABELS",
    "ANALYSIS_TABLE_SHAPES",
    "SPSS_ANALYSIS_KINDS",
    "TOXFIG_SHAPES",
    "analysis_table_options",
    "project_analysis_table",
    "project_grouped_grid",
    "project_rm_grid",
    "project_series_long",
    "project_spss_long",
    "project_wide",
    "project_xy",
    "project_xy_r3",
]
