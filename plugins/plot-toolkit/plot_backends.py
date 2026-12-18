"""箱线图分析后端（插件自包含，b-882）。

把宿主规范化后的长表 ``rows``（列 ``group / series / value / unit / replication /
sample / note``）投影成 ``{组: [数值]}``，算箱体描述统计，再交给
:func:`plot_figures.render_boxplot` 出 SVG。取数规则参照宿主
``adapters/analysis/rows.py:select_groups``，但本插件不依赖宿主实现。
"""

from __future__ import annotations

from collections import OrderedDict
from typing import Any, Mapping, Sequence

import numpy as np

from core.design.analysis import (
    AnalysisRequest,
    AnalysisRequestInvalid,
    AnalysisResult,
    validate_request,
)

from plot_figures import render_boxplot, render_line_chart

VERSION = "0.2.0"


def _deep_merge(base, override):
    if not isinstance(base, dict) or not isinstance(override, dict):
        return override if override is not None else base
    out = dict(base)
    for key, value in override.items():
        if isinstance(out.get(key), dict) and isinstance(value, dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _canonical_format(value):
    if not isinstance(value, Mapping):
        return {"global": {}, "datasets": {}}
    if "global" in value or "datasets" in value:
        return {
            "global": dict(value.get("global") or {}),
            "datasets": dict(value.get("datasets") or {}),
        }
    return {"global": dict(value), "datasets": {}}


def _resolve_render_options(params: Mapping[str, Any], figure_name: str):
    """从 params.graph_specs / format_graph / format_axes 取本图表的覆盖值（b-1149）。"""
    specs = params.get("graph_specs")
    spec = None
    if isinstance(specs, Mapping):
        for key in (figure_name, "method", "figure"):
            if isinstance(specs.get(key), Mapping):
                spec = specs[key]
                break
    spec = spec or {}
    top_format = params.get("format_graph") if isinstance(params.get("format_graph"), Mapping) else None
    spec_format = spec.get("format") if isinstance(spec.get("format"), Mapping) else None
    fmt = None
    if top_format is not None or spec_format is not None:
        top_c = _canonical_format(top_format)
        spec_c = _canonical_format(spec_format)
        merged = {
            "global": _deep_merge(top_c["global"], spec_c["global"]),
            "datasets": _deep_merge(top_c["datasets"], spec_c["datasets"]),
        }
        if merged["global"] or merged["datasets"]:
            fmt = merged
    top_axes = params.get("format_axes") if isinstance(params.get("format_axes"), Mapping) else None
    spec_axes = spec.get("axes") if isinstance(spec.get("axes"), Mapping) else None
    axes_spec = None
    if top_axes is not None or spec_axes is not None:
        merged_axes = _deep_merge(top_axes or {}, spec_axes or {})
        if merged_axes:
            axes_spec = merged_axes
    return fmt, axes_spec


def _flag(value: Any, default: bool = False) -> bool:
    """把 checkbox 传上来的 true/false/字符串解析成布尔（与宿主同口径）。"""
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip().lower() not in ("false", "0", "no", "off", "")
    return bool(value)


def _pick_series(rows: Sequence[Mapping[str, Any]], params: Mapping[str, Any]) -> str:
    """``params.series`` 优先；否则要求记录里只有一个指标。"""
    series = params.get("series")
    if isinstance(series, str) and series.strip():
        return series.strip()
    seen: list[str] = []
    for index, row in enumerate(rows):
        if "series" not in row:
            raise AnalysisRequestInvalid(f"rows[{index}] 缺少列 'series'")
        value = str(row["series"])
        if value not in seen:
            seen.append(value)
    if len(seen) == 1:
        return seen[0]
    if not seen:
        raise AnalysisRequestInvalid("rows 为空，没有可画的指标")
    raise AnalysisRequestInvalid(
        "rows 含多个指标，请在 params.series 指定一个：" + "、".join(seen)
    )


def select_box_groups(
    request: AnalysisRequest,
) -> tuple[str, "OrderedDict[str, list[float]]", str | None]:
    """返回 ``(series, {group: [value...]}, unit)``。

    ``params.groups`` 若给出列表，则只保留这些组并按该顺序排列（用于用户指定
    展示顺序）；数值按行序累积。
    """
    rows = list(request.rows or [])
    params = dict(request.params or {})
    series = _pick_series(rows, params)
    wanted = params.get("groups")
    wanted_list = [str(item) for item in wanted] if isinstance(wanted, (list, tuple)) else None

    groups: "OrderedDict[str, list[float]]" = OrderedDict()
    if wanted_list:
        for name in wanted_list:
            groups.setdefault(name, [])
    unit: str | None = None
    for index, row in enumerate(rows):
        if str(row.get("series", "")) != series:
            continue
        if "group" not in row:
            raise AnalysisRequestInvalid(f"rows[{index}] 缺少列 'group'")
        group = str(row["group"])
        if wanted_list and group not in groups:
            continue
        raw = row.get("value")
        try:
            value = float(raw)
        except (TypeError, ValueError):
            raise AnalysisRequestInvalid(
                f"rows[{index}].value 不是数字：{raw!r}"
            ) from None
        groups.setdefault(group, []).append(value)
        if unit is None and row.get("unit"):
            unit = str(row["unit"])

    if not groups:
        raise AnalysisRequestInvalid(f"指标 {series!r} 没有任何分组数据")
    empty = [name for name, values in groups.items() if not values]
    if empty:
        raise AnalysisRequestInvalid("这些组没有数据：" + "、".join(empty))
    return series, groups, unit


def summarize(groups: Mapping[str, Sequence[float]]) -> list[dict[str, Any]]:
    """每组一条箱体统计；四分位数与 matplotlib 同样用线性插值。"""
    summary: list[dict[str, Any]] = []
    for name, values in groups.items():
        array = np.asarray(values, dtype=float)
        summary.append(
            {
                "group": name,
                "n": int(array.size),
                "min": float(array.min()),
                "q1": float(np.percentile(array, 25)),
                "median": float(np.median(array)),
                "q3": float(np.percentile(array, 75)),
                "max": float(array.max()),
                "mean": float(array.mean()),
            }
        )
    return summary


class BoxplotBackend:
    """``boxplot``：分组箱线图，可选叠加原始观测点。"""

    key = "boxplot"
    version = VERSION
    description = "箱线图"
    formula = (
        "箱体 = Q1–Q3（四分位），中线 = 中位数，须 = 1.5×IQR 内的极值；"
        "可选叠加原始观测点。"
    )

    def analyze(self, request: AnalysisRequest) -> AnalysisResult:
        validate_request(request)
        series, groups, unit = select_box_groups(request)
        params = dict(request.params or {})
        # ``points`` 是 ``overlay_points`` 的短别名，方便前端/CLI 传参。
        overlay_points = _flag(
            params.get("overlay_points", params.get("points")), False
        )
        show_outliers = _flag(params.get("show_outliers"), True)

        data = {
            "series": series,
            "unit": unit,
            "overlay_points": overlay_points,
            "groups": summarize(groups),
        }
        figure = None
        if _flag(params.get("figure"), True):
            title = params.get("title") or self.description
            fmt, axes_spec = _resolve_render_options(params, "boxplot")
            figure = render_boxplot(
                groups,
                title=str(title),
                ylabel=str(params.get("ylabel") or unit or "值"),
                overlay_points=overlay_points,
                show_outliers=show_outliers,
                format=fmt,
                axes=axes_spec,
            )
        return AnalysisResult(
            method=self.key,
            version=self.version,
            data=data,
            figure=figure,
        )


__all__ = ["BoxplotBackend", "select_box_groups", "summarize"]


# ── 折线图（b-885）──────────────────────────────────────────────────── #
#: 折线图的 X 轴取哪一列。``group`` = 组别/剂量；``sample`` = 时点（D1/D3…）。
X_AXES = ("group", "sample")
#: 误差线口径；``none`` 只画均值点与连线。
ERROR_TYPES = ("sd", "sem", "none")


def _pick_x_axis(params: Mapping[str, Any]) -> str:
    x_axis = str(params.get("x") or "group").strip().lower()
    if x_axis not in X_AXES:
        raise AnalysisRequestInvalid(
            f"未知的 X 轴来源 {x_axis!r}；可用：{' / '.join(X_AXES)}"
        )
    return x_axis


def _pick_error(params: Mapping[str, Any]) -> str:
    error = str(params.get("error") or "sd").strip().lower()
    if error not in ERROR_TYPES:
        raise AnalysisRequestInvalid(
            f"未知的误差线类型 {error!r}；可用：{' / '.join(ERROR_TYPES)}"
        )
    return error


def select_line_series(
    request: AnalysisRequest,
) -> tuple[str, str, list[str], "OrderedDict[str, 'OrderedDict[str, list[float]]']", str | None]:
    """返回 ``(series, x_axis, x_values, {线名: {x: [value...]}}, unit)``。

    X 轴取 ``group`` 时，每条线按 ``sample``（时点）分；X 轴取 ``sample`` 时，
    每条线按 ``group`` 分。X 值按首次出现顺序排列，``params.x_order`` 可覆盖。
    缺 X 值或 X 重复到无法成点的组合按缺失处理（不伪造 0）。
    """
    rows = list(request.rows or [])
    params = dict(request.params or {})
    series = _pick_series(rows, params)
    x_axis = _pick_x_axis(params)
    line_col = "group" if x_axis == "sample" else "sample"

    wanted_x = params.get("x_order")
    x_values: list[str] = (
        [str(item) for item in wanted_x] if isinstance(wanted_x, (list, tuple)) else []
    )
    lines: "OrderedDict[str, OrderedDict[str, list[float]]]" = OrderedDict()
    unit: str | None = None
    for index, row in enumerate(rows):
        if str(row.get("series", "")) != series:
            continue
        x_value = str(row.get(x_axis, "") or "").strip()
        if not x_value:
            raise AnalysisRequestInvalid(
                f"rows[{index}] 缺少 X 轴列 {x_axis!r}；换一个 X 轴来源或补数据"
            )
        line_name = str(row.get(line_col, "") or "").strip() or "全部"
        raw = row.get("value")
        try:
            value = float(raw)
        except (TypeError, ValueError):
            raise AnalysisRequestInvalid(
                f"rows[{index}].value 不是数字：{raw!r}"
            ) from None
        lines.setdefault(line_name, OrderedDict()).setdefault(x_value, []).append(value)
        if x_value not in x_values:
            x_values.append(x_value)
        if unit is None and row.get("unit"):
            unit = str(row["unit"])

    if not lines:
        raise AnalysisRequestInvalid(f"指标 {series!r} 没有任何可画的数据")
    # 只保留真正有数据的 X 值（x_order 里多写的忽略）。
    x_values = [x for x in x_values if any(x in points for points in lines.values())]
    if not x_values:
        raise AnalysisRequestInvalid("没有可画的 X 值")
    return series, x_axis, x_values, lines, unit


def summarize_lines(
    x_values: Sequence[str],
    lines: Mapping[str, Mapping[str, Sequence[float]]],
    error: str,
) -> list[dict[str, Any]]:
    """每条线一个点列：``{x, n, mean, sd, sem}``。

    SD 用 **ddof=1**（与宿主 ``adapters/analysis/statistics.py:_mean_sd`` 同口径）；
    SEM = SD / sqrt(n)（**分母 n**，不是 n-1）；单样本 SD/SEM 记 0。
    """
    summary: list[dict[str, Any]] = []
    for name, points in lines.items():
        series_points: list[dict[str, Any]] = []
        for x_value in x_values:
            values = points.get(x_value)
            if not values:
                continue
            array = np.asarray(list(values), dtype=float)
            n = int(array.size)
            mean = float(array.mean())
            sd = float(array.std(ddof=1)) if n > 1 else 0.0
            sem = float(sd / np.sqrt(n)) if n > 0 else 0.0
            series_points.append(
                {"x": x_value, "n": n, "mean": mean, "sd": sd, "sem": sem}
            )
        summary.append({"name": name, "points": series_points})
    return summary


class LineChartBackend:
    """``line_chart``：按组/时点连线的折线图，可选误差线与原始点。"""

    key = "line_chart"
    version = VERSION
    description = "折线图"
    formula = (
        "每组每个 X 取算术均值连线；误差线 = SD（ddof=1）或 SEM（SD/√n，分母 n），"
        "也可不画误差线；可选叠加原始观测点。"
    )

    def analyze(self, request: AnalysisRequest) -> AnalysisResult:
        validate_request(request)
        series, x_axis, x_values, lines, unit = select_line_series(request)
        params = dict(request.params or {})
        error = _pick_error(params)
        overlay_points = _flag(
            params.get("overlay_points", params.get("points")), False
        )
        data = {
            "series": series,
            "unit": unit,
            "x": x_axis,
            "x_values": list(x_values),
            "error": error,
            "overlay_points": overlay_points,
            "lines": summarize_lines(x_values, lines, error),
        }
        figure = None
        if _flag(params.get("figure"), True):
            title = params.get("title") or self.description
            fmt, axes_spec = _resolve_render_options(params, "line_chart")
            figure = render_line_chart(
                lines,
                x_values,
                title=str(title),
                ylabel=str(params.get("ylabel") or unit or "值"),
                error=error,
                overlay_points=overlay_points,
                format=fmt,
                axes=axes_spec,
            )
        return AnalysisResult(
            method=self.key,
            version=self.version,
            data=data,
            figure=figure,
        )


__all__ = [
    "BoxplotBackend",
    "LineChartBackend",
    "select_box_groups",
    "select_line_series",
    "summarize",
    "summarize_lines",
]
