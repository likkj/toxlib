"""宿主绘图阶段（b-1581）：分析结果 / 绘图请求 → 绘图引擎 → 落盘图。

统一入口（``(AnalysisResult / plot_request, plot_engine) -> figures``）：

- :func:`render_plot`：单条 ``plot_request`` → 选中的 ``PlotEngine`` → SVG；
- :func:`render_requests`：多条 → ``{图名: SVG}`` + 不阻断的 warnings；
- :func:`stage_result`：把 ``AnalysisResult`` 的旧图（``figure`` / ``data['figures']``）
  与新约定 ``data['plot_requests']`` 一起归一成 ``(figure, figures, warnings)``；
- :func:`stage_extra_plot`：``/api/analysis/run`` 的 ``figure_type`` 附加图
  （``boxplot`` / ``line_chart``）走同一阶段，经 PlotEngine 渲染。

**向后兼容**：旧后端直接在 ``figure`` / ``data['figures']`` 给 SVG 时原样透传，不重绘；
默认 ``builtin`` 引擎按图种映射回既有 ``render_*``，输出逐字节不变；绘图失败只进
warnings，不拖垮统计结果（沿用 ``/api/analysis/run`` 附加图失败口径）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from core.design.analysis import AnalysisRequest, validate_request
from core.design.plot_engine import (
    PlotEngine,
    PlotEngineError,
    PlotEngineUnavailable,
    PlotRequest,
    PlotRequestInvalid,
    coerce_plot_request,
    get_plot_engine,
    normalize_plot_requests,
    plot_engine_name,
)

from . import graph_meta
from .plot_engines import (
    ensure_builtin_plot_engine,
    load_plot_toolkit_module,
)

_FIGURE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


@dataclass(frozen=True)
class PlotStageOutcome:
    """绘图阶段产物：单图 / 多图 / 警告 / 实际使用的引擎 key。"""

    figure: str | None
    figures: dict[str, str]
    warnings: tuple[str, ...]
    engine: str


def explicit_engine_name(params: Mapping[str, Any] | None) -> str | None:
    """``params.plot_engine`` 显式指定时的引擎 key；未指定（或空）返回 None。"""
    if not isinstance(params, Mapping):
        return None
    value = params.get("plot_engine")
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise PlotRequestInvalid("plot_engine 必须是字符串")
    name = value.strip()
    return name or None


def resolve_engine(
    params: Mapping[str, Any] | None = None,
    manifest: Mapping[str, Any] | None = None,
    *,
    engine: str | PlotEngine | None = None,
) -> PlotEngine:
    """取当前生效绘图引擎：``params.plot_engine`` > ``manifest.figure_engine`` >
    ``builtin``；显式传入引擎对象时直接用。预留未实现的引擎抛
    :class:`PlotEngineUnavailable`。"""
    ensure_builtin_plot_engine()
    if engine is not None and not isinstance(engine, str):
        if not callable(getattr(engine, "render", None)) or not getattr(engine, "key", ""):
            raise PlotRequestInvalid(
                "engine 必须是引擎 key 或带 key / render(request) 的 PlotEngine"
            )
        if getattr(engine, "available", True) is False:
            raise PlotEngineUnavailable(
                f"绘图引擎 {engine.key!r} 仅预留接口位，尚未实现"
            )
        return engine
    if isinstance(engine, str):
        name = plot_engine_name({"plot_engine": engine})
    else:
        name = plot_engine_name(params, manifest)
    selected = get_plot_engine(name)
    if getattr(selected, "available", True) is False:
        raise PlotEngineUnavailable(
            f"绘图引擎 {name!r} 仅预留接口位，尚未实现"
        )
    return selected


def result_engine(result: Any) -> str | None:
    """分析结果的引擎元数据：``AnalysisResult.engine`` 或 ``data['engine']``。

    ``data['engine']`` 沿用多引擎先例（如 SPSS 后端的 ``data['engine']='spss'``）；
    两者都没有时返回 None（旧后端）。
    """
    value = getattr(result, "engine", None)
    if isinstance(value, str) and value.strip():
        return value.strip()
    data = getattr(result, "data", None)
    if isinstance(data, Mapping):
        nested = data.get("engine")
        if isinstance(nested, str) and nested.strip():
            return nested.strip()
    return None


def plot_request_name(request: PlotRequest | Mapping[str, Any]) -> str:
    """一份 plot_request 的落盘图名：``labels.name`` > ``plot``。"""
    req = coerce_plot_request(request)
    value = req.labels.get("name")
    if value is None or value == "":
        value = req.spec.get("name")
    if value is None or value == "":
        return req.plot
    return str(value)


def _render_one(engine: PlotEngine, request: PlotRequest) -> str | dict[str, str]:
    out = engine.render(request)
    if isinstance(out, str):
        return out
    if isinstance(out, Mapping):
        rendered: dict[str, str] = {}
        for name, svg in out.items():
            if not isinstance(svg, str):
                raise PlotEngineError(
                    f"绘图引擎 {engine.key!r} 的 {name!r} 输出不是 SVG 字符串"
                )
            rendered[str(name)] = svg
        return rendered
    raise PlotEngineError(
        f"绘图引擎 {engine.key!r} 返回了不支持的输出类型：{type(out).__name__}"
        "（应为 SVG 字符串或 {图名: SVG} 映射）"
    )


def render_plot(
    plot_request: PlotRequest | Mapping[str, Any],
    *,
    params: Mapping[str, Any] | None = None,
    manifest: Mapping[str, Any] | None = None,
    engine: str | PlotEngine | None = None,
) -> str | dict[str, str]:
    """单条 plot_request → 绘图引擎输出（SVG 字符串或 ``{图名: SVG}``）。"""
    selected = resolve_engine(params, manifest, engine=engine)
    return _render_one(selected, coerce_plot_request(plot_request))


def render_requests(
    requests: Sequence[PlotRequest | Mapping[str, Any]] | PlotRequest | Mapping[str, Any],
    *,
    params: Mapping[str, Any] | None = None,
    manifest: Mapping[str, Any] | None = None,
    engine: str | PlotEngine | None = None,
) -> tuple[dict[str, str], list[str]]:
    """多条 plot_request → ``({图名: SVG}, warnings)``；单条失败只进 warnings。"""
    selected = resolve_engine(params, manifest, engine=engine)
    figures: dict[str, str] = {}
    warnings: list[str] = []
    for req in normalize_plot_requests(requests):
        name = plot_request_name(req)
        if not _FIGURE_NAME_RE.match(name):
            warnings.append(f"绘图请求图名不合法：{name!r}（已跳过）")
            continue
        try:
            out = _render_one(selected, req)
        except Exception as exc:  # noqa: BLE001 - 单图失败不拖垮统计结果
            warnings.append(f"绘图（{name} / {req.plot}）生成失败：{exc}")
            continue
        if isinstance(out, str):
            figures[name] = out
        else:
            figures.update(out)
    return figures, warnings


def stage_result(
    result: Any,
    *,
    params: Mapping[str, Any] | None = None,
    manifest: Mapping[str, Any] | None = None,
    engine: str | PlotEngine | None = None,
    extra_requests: Sequence[PlotRequest | Mapping[str, Any]] = (),
) -> PlotStageOutcome:
    """把 ``AnalysisResult`` 交给绘图阶段：旧图透传 + ``data['plot_requests']`` 渲染。"""
    selected = resolve_engine(params, manifest, engine=engine)
    data = getattr(result, "data", None)
    data = data if isinstance(data, Mapping) else {}
    figure = getattr(result, "figure", None)
    if figure is not None and not isinstance(figure, str):
        figure = None
    figures: dict[str, str] = {}
    legacy = data.get("figures")
    if isinstance(legacy, Mapping):
        for key, svg in legacy.items():
            if isinstance(svg, str):
                figures[str(key)] = svg
    warnings: list[str] = []
    requests = list(normalize_plot_requests(data.get("plot_requests")))
    requests.extend(coerce_plot_request(item) for item in extra_requests)
    for req in requests:
        name = plot_request_name(req)
        if not _FIGURE_NAME_RE.match(name):
            warnings.append(f"绘图请求图名不合法：{name!r}（已跳过）")
            continue
        try:
            out = _render_one(selected, req)
        except Exception as exc:  # noqa: BLE001 - 绘图失败只进 warnings
            warnings.append(f"绘图（{name} / {req.plot}）生成失败：{exc}")
            continue
        if isinstance(out, str):
            if name == "method":
                figure = out
            else:
                figures[name] = out
        else:
            figures.update(out)
    return PlotStageOutcome(
        figure=figure,
        figures=figures,
        warnings=tuple(warnings),
        engine=str(getattr(selected, "key", "")),
    )


def _flag(value: Any, default: bool = False) -> bool:
    """把 checkbox 传上来的 true/false/字符串解析成布尔（与 plot-toolkit 同口径）。"""
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip().lower() not in ("false", "0", "no", "off", "")
    return bool(value)


def _method_description(method: str, default: str) -> str:
    try:
        from core.design.analysis import get_analysis

        return str(getattr(get_analysis(method), "description", "") or default)
    except Exception:  # noqa: BLE001 - 插件未注册时退回与插件一致的默认描述
        return default


def build_extra_plot_request(
    method: str, rows: Sequence[Mapping[str, Any]], params: Mapping[str, Any]
) -> PlotRequest:
    """``figure_type`` 附加图（boxplot / line_chart）→ plot_request。

    取数口径复用 plot-toolkit 的 ``select_box_groups`` / ``select_line_series``
    （只读调用，不改插件）；渲染参数与插件后端逐项对齐。
    """
    plot_backends = load_plot_toolkit_module("plot_backends")
    if plot_backends is None:
        raise RuntimeError("plot-toolkit 插件模块不可用")
    request = AnalysisRequest(method=method, rows=rows, params=params)
    validate_request(request)
    params = dict(params or {})
    if method == "boxplot":
        _series, groups, unit = plot_backends.select_box_groups(request)
        overlay_points = _flag(
            params.get("overlay_points", params.get("points")), False
        )
        show_outliers = _flag(params.get("show_outliers"), True)
        title = params.get("title") or _method_description("boxplot", "箱线图")
        fmt, axes_spec = graph_meta.resolve_render_options(params, "boxplot")
        return PlotRequest(
            plot="boxplot",
            data={"groups": dict(groups)},
            spec={
                "format": fmt,
                "axes": axes_spec,
                "meta": {
                    "overlay_points": overlay_points,
                    "show_outliers": show_outliers,
                },
            },
            labels={"title": str(title), "y": str(params.get("ylabel") or unit or "值")},
            units={"y": unit} if unit else {},
        )
    if method == "line_chart":
        _series, _x_axis, x_values, lines, unit = plot_backends.select_line_series(
            request
        )
        error = plot_backends._pick_error(params)
        overlay_points = _flag(
            params.get("overlay_points", params.get("points")), False
        )
        title = params.get("title") or _method_description("line_chart", "折线图")
        fmt, axes_spec = graph_meta.resolve_render_options(params, "line_chart")
        return PlotRequest(
            plot="line_chart",
            data={
                "lines": {
                    str(name): {str(x): list(values) for x, values in points.items()}
                    for name, points in lines.items()
                },
                "x_values": list(x_values),
            },
            spec={
                "format": fmt,
                "axes": axes_spec,
                "meta": {"error": error, "overlay_points": overlay_points},
            },
            labels={"title": str(title), "y": str(params.get("ylabel") or unit or "值")},
            units={"y": unit} if unit else {},
        )
    raise PlotRequestInvalid(f"不支持的附加图类型：{method!r}")


def stage_extra_plot(
    method: str,
    rows: Sequence[Mapping[str, Any]],
    params: Mapping[str, Any],
    *,
    engine: str | PlotEngine | None = None,
) -> tuple[str | None, tuple[str, ...]]:
    """附加图阶段：校验 → 建 plot_request → 选中绘图引擎渲染单个 SVG。"""
    from .dialog_schema import validate_dialog_params

    validate_dialog_params(method, params)
    request = build_extra_plot_request(method, rows, params)
    if _flag(params.get("figure"), True) is False:
        return None, ()
    selected = resolve_engine(params, engine=engine)
    out = _render_one(selected, request)
    if not isinstance(out, str):
        raise PlotEngineError(
            f"附加图（{method}）的绘图引擎 {getattr(selected, 'key', '?')!r} 必须返回单个 SVG 字符串"
        )
    return out, ()


__all__ = [
    "PlotStageOutcome",
    "explicit_engine_name",
    "resolve_engine",
    "result_engine",
    "plot_request_name",
    "render_plot",
    "render_requests",
    "stage_result",
    "build_extra_plot_request",
    "stage_extra_plot",
]
