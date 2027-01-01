"""图形渲染后端契约（b-987）。

与 ``core.design.analysis`` 同为「注册表 + 裁决」形状：插件在 manifest 的
``provides`` 里声明 ``{"registry": "figure_renderer", "key": "default"}``，
在 ``register_*`` 时把实现注册进来；调用方（内置分析后端）不再直接 import
``adapters.analysis.figure``，而是经 :func:`get_figure_renderer` 取当前生效实现。

**默认渲染器**由宿主在 ``adapters.analysis.figure`` 注册（``key="default"``），
包装现有 5 个 ``render_*`` 函数，输出逐字节不变。插件（如后续的 toxfig）用同一个
``key="default"`` + ``replace=True`` 声明可替换；跨来源同 key 冲突仍走
:func:`core.design.registry_sources.adjudicate`（内置默认打开，用户经
``registry_choices`` 选择后插件生效），不引入自动抢占。

本模块只放**契约与注册表**：不 import adapters、不依赖 matplotlib。

b-1581 起另加通用绘图引擎契约 ``core.design.plot_engine``（``PlotEngine`` /
``plot_request`` / ``register_plot_engine``，默认 key=``builtin``）覆盖全部 9 个
宿主 ``render_*`` 与 plot-toolkit 的 boxplot / line_chart；本模块的 5 方法
``FigureRenderer`` 契约与 ``default`` 注册表**保留作向后兼容**（旧调用点、插件
替换与回归测试继续可用），新代码优先走 ``plot_engine``。
"""

from __future__ import annotations

from typing import Any, Mapping, Protocol, Sequence

from . import registry_sources

#: 注册表名（manifest ``provides[].registry`` 的同一个值）。
FIGURE_RENDERER_REGISTRY = "figure_renderer"

#: 默认渲染器的 key；插件要顶替内置绘图就声明它。
DEFAULT_RENDERER_KEY = "default"


class UnknownFigureRenderer(LookupError):
    """按 key 取不到图形渲染后端。"""

    def __init__(self, key: str, registered: list[str]) -> None:
        self.key = key
        self.registered = list(registered)
        super().__init__(
            f"未注册的图形渲染后端 {key!r}；已注册：{', '.join(self.registered)}"
        )


class FigureRenderer(Protocol):
    """图形渲染后端。

    五个方法一一对应现有 ``adapters.analysis.figure.render_*``；``**options``
    原样转交，默认实现因此与旧调用逐字节一致。插件只需实现这五个入口，
    不需要理解分析语义（分析仍由 ``analysis`` 注册表的后端完成）。
    """

    key: str
    version: str

    def grouped_bar(
        self,
        data: Mapping[str, Sequence[float]] | Sequence[tuple[str, Sequence[float]]],
        labels: Sequence[str] | None = None,
        **options: Any,
    ) -> str:
        ...

    def dose_response(
        self,
        lcx: Sequence[Mapping],
        doses: Sequence[Mapping] | None = None,
        **options: Any,
    ) -> str:
        ...

    def relative_expression(self, groups: Sequence[Mapping], **options: Any) -> str:
        ...

    def melt_curves(
        self, curves: Mapping[str, Sequence[tuple[float, float]]], **options: Any
    ) -> str:
        ...

    def amplification_curves(
        self, series: Mapping[str, Sequence[tuple[int, float]]], **options: Any
    ) -> str:
        ...


#: 契约要求的五个方法名（注册时逐个检查，缺一个直接拒绝）。
RENDERER_METHODS = (
    "grouped_bar",
    "dose_response",
    "relative_expression",
    "melt_curves",
    "amplification_curves",
)

_RENDERERS: dict[str, FigureRenderer] = {}


def register_figure_renderer(renderer: FigureRenderer, *, replace: bool = False) -> None:
    """显式注册；默认重复 key 立即报错。``replace=True`` 换掉旧实现。"""
    key = getattr(renderer, "key", "")
    if not isinstance(key, str) or not key:
        raise ValueError("图形渲染后端必须有非空 key")
    missing = [name for name in RENDERER_METHODS if not callable(getattr(renderer, name, None))]
    if missing:
        raise ValueError(
            f"图形渲染后端 {key!r} 缺少方法：{', '.join(missing)}"
        )
    verdict = registry_sources.adjudicate(
        FIGURE_RENDERER_REGISTRY,
        key,
        renderer,
        replace=replace,
        existing=_RENDERERS.get(key),
    )
    if verdict == registry_sources.DUPLICATE:
        raise ValueError(f"图形渲染后端 {key!r} 已注册，不能重复注册")
    if verdict == registry_sources.APPLY:
        _RENDERERS[key] = renderer


def registered_figure_renderers() -> list[str]:
    return sorted(_RENDERERS)


def get_figure_renderer(key: str = DEFAULT_RENDERER_KEY) -> FigureRenderer:
    try:
        return _RENDERERS[str(key)]
    except KeyError:
        raise UnknownFigureRenderer(str(key), registered_figure_renderers()) from None


__all__ = [
    "FIGURE_RENDERER_REGISTRY",
    "DEFAULT_RENDERER_KEY",
    "RENDERER_METHODS",
    "UnknownFigureRenderer",
    "FigureRenderer",
    "register_figure_renderer",
    "registered_figure_renderers",
    "get_figure_renderer",
]
