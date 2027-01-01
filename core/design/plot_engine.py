"""绘图引擎契约（b-1581）。

与 ``core.design.analysis`` 分层平行：

- ``analysis`` 注册表回答「同一份 rows 在某方法 key 下算出什么统计量」；
- ``plot_engine`` 注册表回答「一份 plot_request 按某绘图引擎画成什么 SVG」。

**分析与绘图分离**：分析后端只产出统计结果（可选附 ``plot_requests`` / ``plot_data``），
宿主绘图阶段（``adapters.analysis.plot_stage``）把 plot_request 交给当前生效的绘图引擎；
``analysis``/``figure_renderer`` 的旧路径（后端直接产 ``figure`` / ``data['figures']``）
保持 100% 兼容，不要求一次性迁移。

多引擎约定：

- 注册表按 ``key`` 唯一；内置引擎 key=``builtin``（``adapters.analysis.plot_engines``
  注册，包装 ``figure.py`` 的 9 个 ``render_*`` 与 plot-toolkit 的 ``boxplot`` /
  ``line_chart``，输出逐字节不变）；
- ``sci_figure`` 是**预留占位**（``RESERVED_PLOT_ENGINES``）：只登记 key、不实现，
  被选中渲染时抛 :class:`PlotEngineUnavailable`；
- 引擎选择入口：``params['plot_engine']``（单次请求）> ``manifest['figure_engine']``
  （落盘清单）> 缺省 ``builtin``（见 :func:`plot_engine_name`）。

plot_request 形状（``PlotRequest`` / 纯 dict 均可）::

    {
      "plot": "grouped_bar",          # 图种：见 adapters.analysis.plot_engines.BUILTIN_PLOT_KINDS
      "data": {...},                  # 数值 / 原始点 / 曲线（纯 JSON 形状，按图种定义）
      "spec": {...},                  # 图规格：format / axes / annotations 沿用 toxlib.graph/1
                                      #   graph_specs 形状；plot 级渲染选项放 spec['meta']
      "labels": {                     # 显示文字：title / x / y / note / name（落盘图名）
        "title": "..."
      },
      "units": {"x": "...", "y": "..."}   # 单位元数据（给其它引擎 / 展示用）
    }

``PlotEngine.render(request)`` 返回 SVG 字符串，或 ``{图名: SVG}`` 映射（多图引擎）。

本模块只放**契约与注册表**：不 import adapters、不依赖 matplotlib、不碰 IO。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Protocol, Sequence

from . import registry_sources

#: 注册表名（与 ``analysis`` / ``figure_renderer`` 同族的来源簿记名）。
PLOT_ENGINE_REGISTRY = "plot_engine"

#: 缺省绘图引擎 key。
DEFAULT_PLOT_ENGINE = "builtin"

#: 预留但尚未实现的绘图引擎 key（只登记占位，不实现）。
RESERVED_PLOT_ENGINES: tuple[str, ...] = ("sci_figure",)

#: plot_request 形状版本。加字段不升，改语义升。
PLOT_REQUEST_SCHEMA_VERSION = 1


class PlotRequestInvalid(ValueError):
    """plot_request 形状不合法（可在渲染之前拒绝）。"""


class UnknownPlotEngine(LookupError):
    """按 key 取不到绘图引擎。"""

    def __init__(self, key: str, registered: list[str]) -> None:
        self.key = key
        self.registered = list(registered)
        super().__init__(
            f"未注册的绘图引擎 {key!r}；已注册：{', '.join(self.registered)}"
        )


class PlotEngineError(RuntimeError):
    """绘图引擎执行失败（渲染异常 / 输出类型不合法）。"""


class PlotEngineUnavailable(PlotEngineError):
    """绘图引擎不可用：预留未实现，或引擎依赖缺失。"""


@dataclass(frozen=True)
class PlotRequest:
    """一次绘图请求。

    ``plot`` 是图种名；``data`` 是该图种的纯数据载荷（数值 / 原始点 / 曲线）；
    ``spec`` 复用 ``toxlib.graph/1`` 的 ``graph_specs`` 字段（``format`` / ``axes`` /
    ``annotations``），图种级渲染选项放 ``spec["meta"]``；``labels`` 放显示文字
    （``title`` / ``x`` / ``y`` / ``note``，可选 ``name`` 指定落盘图名）；``units``
    是单位元数据（供其它引擎 / 展示，内置引擎不强制使用）。
    """

    plot: str
    data: Mapping[str, Any] = field(default_factory=dict)
    spec: Mapping[str, Any] = field(default_factory=dict)
    labels: Mapping[str, Any] = field(default_factory=dict)
    units: Mapping[str, Any] = field(default_factory=dict)
    schema_version: int = PLOT_REQUEST_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not isinstance(self.plot, str) or not self.plot.strip():
            raise PlotRequestInvalid("plot 必须是非空字符串")
        object.__setattr__(self, "plot", self.plot.strip())
        for name in ("data", "spec", "labels", "units"):
            value = getattr(self, name)
            if value is None:
                value = {}
            if not isinstance(value, Mapping):
                raise PlotRequestInvalid(f"{name} 必须是对象")
            object.__setattr__(self, name, dict(value))

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "plot": self.plot,
            "data": dict(self.data),
            "spec": dict(self.spec),
            "labels": dict(self.labels),
            "units": dict(self.units),
        }


def coerce_plot_request(value: PlotRequest | Mapping[str, Any]) -> PlotRequest:
    """把 ``PlotRequest`` 或纯 dict 归一成 :class:`PlotRequest`。"""
    if isinstance(value, PlotRequest):
        return value
    if not isinstance(value, Mapping):
        raise PlotRequestInvalid(
            f"plot_request 必须是 PlotRequest 或对象：{type(value).__name__}"
        )
    if "plot" not in value:
        raise PlotRequestInvalid("plot_request 缺少 plot")
    return PlotRequest(
        plot=value.get("plot"),
        data=value.get("data") or {},
        spec=value.get("spec") or {},
        labels=value.get("labels") or {},
        units=value.get("units") or {},
        schema_version=int(value.get("schema_version") or PLOT_REQUEST_SCHEMA_VERSION),
    )


def normalize_plot_requests(
    value: PlotRequest | Mapping[str, Any] | Sequence[Any] | None,
) -> tuple[PlotRequest, ...]:
    """把「单条 / 多条 / None」归一成 ``PlotRequest`` 元组。"""
    if value is None:
        return ()
    if isinstance(value, (PlotRequest, Mapping)):
        return (coerce_plot_request(value),)
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise PlotRequestInvalid("plot_requests 必须是对象或对象列表")
    return tuple(coerce_plot_request(item) for item in value)


class PlotEngine(Protocol):
    """绘图引擎。``key`` 是注册表 key（也是 ``params.plot_engine`` 的取值）。"""

    key: str
    version: str

    def render(self, request: PlotRequest) -> str | Mapping[str, str]:
        ...


class ReservedPlotEngine:
    """预留绘图引擎占位：只登记 key，不实现；被选中渲染时明确报未实现。"""

    available = False
    version = "0.0.0"

    def __init__(self, key: str) -> None:
        self.key = key

    def render(self, request: PlotRequest) -> str | Mapping[str, str]:
        raise PlotEngineUnavailable(
            f"绘图引擎 {self.key!r} 仅预留接口位，尚未实现"
        )


_ENGINES: dict[str, PlotEngine] = {}


def register_plot_engine(engine: PlotEngine, *, replace: bool = False) -> None:
    """显式注册；默认重复 key 立即报错。``replace=True`` 换掉旧实现。"""
    key = getattr(engine, "key", "")
    if not isinstance(key, str) or not key:
        raise ValueError("绘图引擎必须有非空 key")
    if not callable(getattr(engine, "render", None)):
        raise ValueError(f"绘图引擎 {key!r} 必须有 render(request) 方法")
    verdict = registry_sources.adjudicate(
        PLOT_ENGINE_REGISTRY,
        key,
        engine,
        replace=replace,
        existing=_ENGINES.get(key),
    )
    if verdict == registry_sources.DUPLICATE:
        raise ValueError(f"绘图引擎 {key!r} 已注册，不能重复注册")
    if verdict == registry_sources.APPLY:
        _ENGINES[key] = engine


def registered_plot_engines() -> list[str]:
    return sorted(_ENGINES)


def get_plot_engine(key: str = DEFAULT_PLOT_ENGINE) -> PlotEngine:
    try:
        return _ENGINES[str(key)]
    except KeyError:
        raise UnknownPlotEngine(str(key), registered_plot_engines()) from None


def plot_engine_name(
    params: Mapping[str, Any] | None = None,
    manifest: Mapping[str, Any] | None = None,
) -> str:
    """选引擎：``params.plot_engine`` > ``manifest.figure_engine`` > ``builtin``。"""
    if isinstance(params, Mapping):
        value = params.get("plot_engine")
        if value is not None and value != "":
            if not isinstance(value, str):
                raise PlotRequestInvalid("plot_engine 必须是字符串")
            name = value.strip()
            if name:
                return name
    if isinstance(manifest, Mapping):
        value = manifest.get("figure_engine")
        if isinstance(value, str) and value.strip():
            return value.strip()
    return DEFAULT_PLOT_ENGINE


# 预留占位（如 sci_figure）在模块导入时即登记 key，便于「可选但未实现」时给出
# 明确错误而不是 UnknownPlotEngine；它们不参与任何渲染。
with registry_sources.registration_source(source="builtin"):
    for _reserved_key in RESERVED_PLOT_ENGINES:
        register_plot_engine(ReservedPlotEngine(_reserved_key))


__all__ = [
    "PLOT_ENGINE_REGISTRY",
    "DEFAULT_PLOT_ENGINE",
    "RESERVED_PLOT_ENGINES",
    "PLOT_REQUEST_SCHEMA_VERSION",
    "PlotRequestInvalid",
    "UnknownPlotEngine",
    "PlotEngineError",
    "PlotEngineUnavailable",
    "PlotRequest",
    "coerce_plot_request",
    "normalize_plot_requests",
    "PlotEngine",
    "ReservedPlotEngine",
    "register_plot_engine",
    "registered_plot_engines",
    "get_plot_engine",
    "plot_engine_name",
]
