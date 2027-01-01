"""内置绘图引擎（b-1581）：``PlotEngine`` 的 ``builtin`` 适配器。

把宿主 ``figure.py`` 的 9 个 ``render_*`` 与 plot-toolkit 的 ``render_boxplot`` /
``render_line_chart`` 适配成 ``PlotEngine``（key=``builtin``）：

- ``render(request)`` 按 ``request.plot`` 把 ``data`` / ``spec`` / ``labels`` 映射回
  既有 ``render_*`` 的关键字参数；参数缺省与旧调用点逐项一致，因此默认 builtin 下
  输出与旧路径**逐字节不变**；
- plot-toolkit 插件代码不改，只按 ``plugins/plot-toolkit/plot_figures.py`` 动态加载
  其渲染函数（与 ``rerender`` 同一加载口径）；
- 不承担统计语义；统计计算仍归分析后端。

plot_request 的 ``data`` 形状（``PlotRequest`` 见 ``core.design.plot_engine``）：

=====================  ==========================================================
plot                   data
=====================  ==========================================================
grouped_bar            ``{"groups": {组名: [值...]}, "labels": [...]?}``
dose_response          ``{"lcx": [...], "doses": [...]?, "gof": {...}?}``
relative_expression    ``{"groups": [...]}``
melt_curves            ``{"curves": {孔位: [[x, y], ...]}}``
amplification_curves   ``{"series": {...}, "thresholds": {...}?, "cts": {...}?}``
residual_plot          ``{"residuals": {...}}``
qq_plot                ``{"residuals": {...}}``
difference_ci          ``{"pairs": [...]}``
regression_residuals   ``{"curves": [...]}``
boxplot                ``{"groups": {组名: [值...]}, "labels": [...]?}``
line_chart             ``{"lines": {线名: {x: [值...]}}, "x_values": [...]}``
=====================  ==========================================================

``spec`` 复用 ``toxlib.graph/1`` 的 ``format`` / ``axes`` / ``annotations``；图种级
渲染选项（``alpha`` / ``level`` / ``note`` / ``overlay_points`` / ``show_outliers`` /
``error`` / ``x_log`` / ``labels``（系列显示名））放 ``spec["meta"]``。
``labels`` 放 ``title`` / ``x`` / ``y`` / ``note`` / ``name``；``units`` 只作元数据。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any, Mapping

from core.design.plot_engine import (
    DEFAULT_PLOT_ENGINE,
    PlotEngineError,
    PlotRequest,
    coerce_plot_request,
    register_plot_engine,
)

from . import figure

#: builtin 引擎支持的 plot 名闭集。
BUILTIN_PLOT_KINDS: tuple[str, ...] = (
    "grouped_bar",
    "dose_response",
    "relative_expression",
    "melt_curves",
    "amplification_curves",
    "residual_plot",
    "qq_plot",
    "difference_ci",
    "regression_residuals",
    "boxplot",
    "line_chart",
)

_PLOT_TOOLKIT_DIR = Path(__file__).resolve().parents[2] / "plugins" / "plot-toolkit"


def load_plot_toolkit_module(name: str):
    """动态加载 ``plugins/plot-toolkit/<name>.py``（不修改插件代码）。"""
    module = sys.modules.get(name)
    if module is not None:
        return module
    if not _PLOT_TOOLKIT_DIR.is_dir():
        return None
    if str(_PLOT_TOOLKIT_DIR) not in sys.path:
        sys.path.insert(0, str(_PLOT_TOOLKIT_DIR))
    path = _PLOT_TOOLKIT_DIR / f"{name}.py"
    if not path.is_file():
        return None
    spec = importlib.util.spec_from_file_location(f"_toxlib_plot_toolkit_{name}", path)
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _plot_figures():
    module = load_plot_toolkit_module("plot_figures")
    if module is None:
        raise PlotEngineError("plot-toolkit 插件模块不可用（缺少 plot_figures.py）")
    return module


def _options(spec: Mapping[str, Any]) -> dict[str, Any]:
    """图种级渲染选项：``spec['meta']`` 为主，兼容 ``spec['options']``。"""
    meta = spec.get("meta") if isinstance(spec.get("meta"), Mapping) else {}
    extra = spec.get("options") if isinstance(spec.get("options"), Mapping) else {}
    merged = dict(meta)
    merged.update(extra)
    return merged


def _text(container: Mapping[str, Any], key: str) -> str | None:
    value = container.get(key)
    if value is None:
        return None
    text = str(value)
    return text if text != "" else None


def _pick(labels: Mapping[str, Any], meta: Mapping[str, Any], key: str) -> str | None:
    """显示文字：先 ``labels[key]``，再 ``meta[key]``（如 note）。"""
    value = _text(labels, key)
    if value is not None:
        return value
    return _text(meta, key)


def _axis_labels(
    labels: Mapping[str, Any], meta: Mapping[str, Any]
) -> dict[str, str]:
    """只返回显式给出的轴标签；缺省时让 render_* 用自己的默认文案。"""
    out: dict[str, str] = {}
    xlabel = _pick(labels, meta, "x") or _pick(labels, meta, "xlabel")
    if xlabel is not None:
        out["xlabel"] = xlabel
    ylabel = _pick(labels, meta, "y") or _pick(labels, meta, "ylabel")
    if ylabel is not None:
        out["ylabel"] = ylabel
    return out


def _annotations(spec: Mapping[str, Any], meta: Mapping[str, Any]) -> Any:
    if "annotations" in spec:
        return spec.get("annotations")
    return meta.get("annotations")


def _figure_renderer():
    """当前生效的旧 ``figure_renderer``（5 方法契约）；默认实现转发到 ``figure.py``。"""
    from core.design.figure_renderer import get_figure_renderer

    figure.ensure_default_figure_renderer()
    return get_figure_renderer()


def _non_none(values: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in values.items() if value is not None}


def _alpha(meta: Mapping[str, Any], default: float = 0.05) -> float:
    value = meta.get("alpha")
    return default if value is None else float(value)


class BuiltinPlotEngine:
    """内置绘图引擎：包装宿主 9 个 ``render_*`` + plot-toolkit 2 个 ``render_*``。"""

    key = DEFAULT_PLOT_ENGINE
    version = "1.0.0"
    available = True

    def render(self, request: PlotRequest | Mapping[str, Any]) -> str:
        req = coerce_plot_request(request)
        handler = getattr(self, f"_render_{req.plot}", None)
        if handler is None:
            raise PlotEngineError(
                f"内置绘图引擎不支持 plot={req.plot!r}（支持：{', '.join(BUILTIN_PLOT_KINDS)}）"
            )
        return handler(req)

    # ── 宿主 figure.py 9 个 render_* ──────────────────────────────────── #
    # 其中 5 个（grouped_bar / dose_response / relative_expression /
    # melt_curves / amplification_curves）经旧 figure_renderer 当前生效实现转发：
    # 默认 DefaultFigureRenderer 逐字节转发到同一 render_*，插件若按旧 5 方法契约
    # 替换顶替仍继续生效（向后兼容）。
    def _render_grouped_bar(self, req: PlotRequest) -> str:
        data, spec, labels = req.data, req.spec, req.labels
        meta = _options(spec)
        groups = data.get("groups")
        if groups is None:
            raise PlotEngineError("grouped_bar 缺少 data.groups")
        x_labels = data.get("labels")
        kwargs: dict[str, Any] = {
            "annotations": _annotations(spec, meta),
            "alpha": _alpha(meta),
        }
        title = _pick(labels, meta, "title")
        if title is not None:
            kwargs["title"] = title
        ylabel = _pick(labels, meta, "y")
        if ylabel is not None:
            kwargs["ylabel"] = ylabel
        kwargs.update(
            _non_none({"format": spec.get("format"), "axes": spec.get("axes")})
        )
        return _figure_renderer().grouped_bar(
            groups,
            list(x_labels) if isinstance(x_labels, (list, tuple)) else None,
            **kwargs,
        )

    def _render_dose_response(self, req: PlotRequest) -> str:
        data, spec, labels = req.data, req.spec, req.labels
        meta = _options(spec)
        lcx = data.get("lcx")
        if lcx is None:
            raise PlotEngineError("dose_response 缺少 data.lcx")
        level = meta.get("level")
        kwargs: dict[str, Any] = {
            "level": 0.5 if level is None else float(level),
            "gof": data.get("gof", meta.get("gof")),
        }
        kwargs.update(_non_none({"title": _pick(labels, meta, "title")}))
        kwargs.update(_non_none(_axis_labels(labels, meta)))
        kwargs.update(
            _non_none(
                {
                    "note": _pick(labels, meta, "note"),
                    "format": spec.get("format"),
                    "axes": spec.get("axes"),
                }
            )
        )
        if "x_log" in meta:
            kwargs["x_log"] = meta.get("x_log")
        if "annotations" in spec or "annotations" in meta:
            kwargs["annotations"] = _annotations(spec, meta)
        return _figure_renderer().dose_response(lcx, data.get("doses"), **kwargs)

    def _render_relative_expression(self, req: PlotRequest) -> str:
        data, spec, labels = req.data, req.spec, req.labels
        meta = _options(spec)
        groups = data.get("groups")
        if groups is None:
            raise PlotEngineError("relative_expression 缺少 data.groups")
        kwargs: dict[str, Any] = {}
        kwargs.update(
            _non_none(
                {
                    "title": _pick(labels, meta, "title"),
                    "ylabel": _pick(labels, meta, "y"),
                    "note": _pick(labels, meta, "note"),
                    "format": spec.get("format"),
                    "axes": spec.get("axes"),
                }
            )
        )
        if "annotations" in spec or "annotations" in meta:
            kwargs["annotations"] = _annotations(spec, meta)
        return _figure_renderer().relative_expression(groups, **kwargs)

    def _render_melt_curves(self, req: PlotRequest) -> str:
        data, spec, labels = req.data, req.spec, req.labels
        meta = _options(spec)
        curves = data.get("curves")
        if curves is None:
            raise PlotEngineError("melt_curves 缺少 data.curves")
        kwargs: dict[str, Any] = {}
        kwargs.update(
            _non_none(
                {
                    "title": _pick(labels, meta, "title"),
                    "note": _pick(labels, meta, "note"),
                    "format": spec.get("format"),
                    "axes": spec.get("axes"),
                }
            )
        )
        kwargs.update(_non_none(_axis_labels(labels, meta)))
        series_labels = meta.get("labels")
        if not isinstance(series_labels, Mapping):
            series_labels = labels.get("items")
        if isinstance(series_labels, Mapping):
            kwargs["labels"] = series_labels
        if "annotations" in spec or "annotations" in meta:
            kwargs["annotations"] = _annotations(spec, meta)
        return _figure_renderer().melt_curves(curves, **kwargs)

    def _render_amplification_curves(self, req: PlotRequest) -> str:
        data, spec, labels = req.data, req.spec, req.labels
        meta = _options(spec)
        series = data.get("series")
        if series is None:
            raise PlotEngineError("amplification_curves 缺少 data.series")
        kwargs: dict[str, Any] = {}
        kwargs.update(
            _non_none(
                {
                    "title": _pick(labels, meta, "title"),
                    "note": _pick(labels, meta, "note"),
                    "format": spec.get("format"),
                    "axes": spec.get("axes"),
                }
            )
        )
        kwargs.update(_non_none(_axis_labels(labels, meta)))
        thresholds = data.get("thresholds", meta.get("thresholds"))
        if thresholds is not None:
            kwargs["thresholds"] = thresholds
        cts = data.get("cts", meta.get("cts"))
        if cts is not None:
            kwargs["cts"] = cts
        series_labels = meta.get("labels")
        if not isinstance(series_labels, Mapping):
            series_labels = labels.get("items")
        if isinstance(series_labels, Mapping):
            kwargs["labels"] = series_labels
        if "annotations" in spec or "annotations" in meta:
            kwargs["annotations"] = _annotations(spec, meta)
        return _figure_renderer().amplification_curves(series, **kwargs)

    def _render_residual_plot(self, req: PlotRequest) -> str:
        data, spec, labels = req.data, req.spec, req.labels
        meta = _options(spec)
        residuals = data.get("residuals")
        if not isinstance(residuals, Mapping):
            raise PlotEngineError("residual_plot 缺少 data.residuals")
        kwargs: dict[str, Any] = {
            "title": _pick(labels, meta, "title"),
            "format": spec.get("format"),
            "axes": spec.get("axes"),
        }
        kwargs.update(_axis_labels(labels, meta))
        return figure.render_residual_plot(residuals, **kwargs)

    def _render_qq_plot(self, req: PlotRequest) -> str:
        data, spec, labels = req.data, req.spec, req.labels
        meta = _options(spec)
        residuals = data.get("residuals")
        if not isinstance(residuals, Mapping):
            raise PlotEngineError("qq_plot 缺少 data.residuals")
        kwargs: dict[str, Any] = {
            "title": _pick(labels, meta, "title"),
            "format": spec.get("format"),
            "axes": spec.get("axes"),
        }
        kwargs.update(_axis_labels(labels, meta))
        return figure.render_qq_plot(residuals, **kwargs)

    def _render_difference_ci(self, req: PlotRequest) -> str:
        data, spec, labels = req.data, req.spec, req.labels
        meta = _options(spec)
        pairs = data.get("pairs")
        if pairs is None:
            raise PlotEngineError("difference_ci 缺少 data.pairs")
        kwargs: dict[str, Any] = {
            "title": _pick(labels, meta, "title"),
            "alpha": _alpha(meta),
            "format": spec.get("format"),
            "axes": spec.get("axes"),
        }
        kwargs.update(_axis_labels(labels, meta))
        return figure.render_difference_ci(pairs, **kwargs)

    def _render_regression_residuals(self, req: PlotRequest) -> str:
        data, spec, labels = req.data, req.spec, req.labels
        meta = _options(spec)
        curves = data.get("curves")
        if curves is None:
            raise PlotEngineError("regression_residuals 缺少 data.curves")
        kwargs: dict[str, Any] = {
            "title": _pick(labels, meta, "title"),
            "format": spec.get("format"),
            "axes": spec.get("axes"),
        }
        kwargs.update(_axis_labels(labels, meta))
        return figure.render_regression_residuals(curves, **kwargs)

    # ── plot-toolkit 2 个 render_*（插件代码不改，动态加载） ───────────── #
    def _render_boxplot(self, req: PlotRequest) -> str:
        data, spec, labels = req.data, req.spec, req.labels
        meta = _options(spec)
        groups = data.get("groups")
        if groups is None:
            raise PlotEngineError("boxplot 缺少 data.groups")
        x_labels = data.get("labels")
        kwargs: dict[str, Any] = {
            "title": _pick(labels, meta, "title"),
            "ylabel": _pick(labels, meta, "y"),
            "overlay_points": bool(meta.get("overlay_points", False)),
            "show_outliers": bool(meta.get("show_outliers", True)),
            "format": spec.get("format"),
            "axes": spec.get("axes"),
        }
        if "annotations" in spec or "annotations" in meta:
            kwargs["annotations"] = _annotations(spec, meta)
        return _plot_figures().render_boxplot(
            groups,
            list(x_labels) if isinstance(x_labels, (list, tuple)) else None,
            **kwargs,
        )

    def _render_line_chart(self, req: PlotRequest) -> str:
        data, spec, labels = req.data, req.spec, req.labels
        meta = _options(spec)
        lines = data.get("lines")
        if lines is None:
            raise PlotEngineError("line_chart 缺少 data.lines")
        x_values = data.get("x_values")
        if x_values is None:
            raise PlotEngineError("line_chart 缺少 data.x_values")
        kwargs: dict[str, Any] = {
            "title": _pick(labels, meta, "title"),
            "ylabel": _pick(labels, meta, "y"),
            "error": str(meta.get("error") or "sd"),
            "overlay_points": bool(meta.get("overlay_points", False)),
            "format": spec.get("format"),
            "axes": spec.get("axes"),
        }
        if "annotations" in spec or "annotations" in meta:
            kwargs["annotations"] = _annotations(spec, meta)
        return _plot_figures().render_line_chart(lines, list(x_values), **kwargs)


_ENSURED = False


def ensure_builtin_plot_engine() -> None:
    """注册内置绘图引擎（幂等）；显式标成 ``builtin`` 来源。"""
    global _ENSURED
    if _ENSURED:
        return
    from core.design.registry_sources import registration_source

    with registration_source(source="builtin"):
        register_plot_engine(BuiltinPlotEngine(), replace=True)
    _ENSURED = True


# 模块导入即注册：宿主绘图阶段 import 本模块后即可按 default key 取到 builtin。
ensure_builtin_plot_engine()


__all__ = [
    "BUILTIN_PLOT_KINDS",
    "BuiltinPlotEngine",
    "ensure_builtin_plot_engine",
    "load_plot_toolkit_module",
]
