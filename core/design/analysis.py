"""分析后端契约（b-596 阶段 2b）。

一个 analysis 后端 = 「同一份规范化长表 ``rows``，按 ``key`` 选一种分析」。
与 calculator 的语义不同（calculator 是「每实验目的一个结果口径器」，由
``experiment_types.calculator_ref`` 一对一绑定），analysis 是**可选择**的：
同一份 rows 可以跑描述统计、t 检验、方差齐性、多重比较、剂量效应……

本模块只放**形状与纯校验**：请求 / 结果的数据类、注册表、错误类型。**不做落盘、
不 import adapters、不出现任何具体工具名**（原则 1 判据④）；实现放
``adapters/analysis/``，前端展示与产物落盘由宿主负责。

**不内置指标语义**：后端只回答「这组数在这些参数下算出什么」，不判断「该用哪种
检验」。每种分析单独注册、单独调用、单独返回结果，由用户选择。

**多引擎约定（b-1581）**：注册表按 ``key`` 唯一。同一统计方法若有多个引擎实现
（原生 Python / 外部工具等），**每个引擎用独立的 method key，key 自带引擎名**
（沿用 ``spss_probit`` 先例；后续可选外部引擎也用各自前缀的独立 key），不做
「同 key 多引擎切换」。引擎元数据可用 ``AnalysisResult.engine`` 或
``data["engine"]``（如 ``data["engine"]="spss"``），宿主落盘到 manifest 的可选
``engine`` 字段。

**结果 data 规范化约定（b-1581）**：

- ``data`` 是 JSON-safe 的映射，统计字段沿用各方法既有形状（不改旧 backend）；
- 可选 ``data["plot_requests"]``：``plot_request`` 列表（形状见
  ``core.design.plot_engine.PlotRequest``），由宿主绘图阶段按绘图引擎渲染；
- 可选 ``data["plot_data"]``：绘图用的数值 / 原始点 / 曲线原始数据（供重绘或其它
  引擎读取）；
- 旧后端直接给 ``AnalysisResult.figure``（单图 SVG）或 ``data["figures"]``（多图
  ``{名: SVG}``）的路径**保持 100% 兼容**，新后端可令 ``figure=None`` 只给
  ``plot_requests``。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Protocol, Sequence

from . import registry_sources

#: 请求 / 结果形状的版本。加字段不升，改语义升。
ANALYSIS_SCHEMA_VERSION = 1


class AnalysisRequestInvalid(ValueError):
    """请求字段不合法（可在真正计算之前拒绝）。"""


class UnknownAnalysis(LookupError):
    """按 key 取不到分析后端。"""

    def __init__(self, key: str, registered: list[str]) -> None:
        self.key = key
        self.registered = list(registered)
        super().__init__(
            f"未注册的分析后端 {key!r}；已注册：{', '.join(self.registered)}"
        )


class AnalysisUnavailable(RuntimeError):
    """分析依赖没装齐（可选 extra ``analysis``）或后端自身不可用。"""


@dataclass(frozen=True)
class AnalysisRequest:
    """一次分析。

    ``rows`` 是规范化长表（``group / series / value / unit / replicate / sample /
    note``，见 ``core.design.experiment_record``）；``params`` 由后端自行解释
    （检验类型、指标名、显著性水平、模型等）。宿主不替用户选检验——``params``
    原样转交。
    """

    method: str
    rows: Sequence[Mapping[str, Any]] = ()
    params: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "rows", tuple(self.rows))
        object.__setattr__(self, "params", dict(self.params))


@dataclass(frozen=True)
class AnalysisResult:
    """一次分析的产物。

    ``data`` 是后端自定义的 JSON 形状；``figure`` 是可选的 **SVG 字符串**（前端
    ``innerHTML`` 直接展示，不引入前端图表库）。``warnings`` 给「算出来了但有
    前提没满足」这类提醒，不算失败。

    ``engine`` 是可选的引擎标识（b-1581）；旧后端可留 None，或用
    ``data["engine"]`` 给同样的元数据（``spss_probit`` 先例）。绘图请求走
    ``data["plot_requests"]`` 时见 ``core.design.plot_engine``。
    """

    method: str
    version: str
    data: Mapping[str, Any]
    figure: str | None = None
    warnings: Sequence[str] = ()
    schema_version: int = ANALYSIS_SCHEMA_VERSION
    engine: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "data", dict(self.data))
        object.__setattr__(self, "warnings", tuple(self.warnings))

    def to_dict(self) -> dict[str, Any]:
        out = {
            "schema_version": self.schema_version,
            "method": self.method,
            "version": self.version,
            "data": dict(self.data),
            "figure": self.figure,
            "warnings": list(self.warnings),
        }
        if self.engine is not None:
            out["engine"] = self.engine
        return out


class AnalysisBackend(Protocol):
    """分析后端。``key`` 是 manifest ``provides[].key`` 的同一个值。"""

    key: str
    version: str

    def analyze(self, request: AnalysisRequest) -> AnalysisResult:
        ...


def validate_request(request: AnalysisRequest) -> None:
    """在真正计算之前拒绝明显非法的请求；不碰文件系统。"""
    if not isinstance(request.method, str) or not request.method.strip():
        raise AnalysisRequestInvalid("method 必须是非空字符串")
    for index, row in enumerate(request.rows):
        if not isinstance(row, Mapping):
            raise AnalysisRequestInvalid(f"rows[{index}] 必须是对象")
    if not isinstance(request.params, Mapping):
        raise AnalysisRequestInvalid("params 必须是对象")


_ANALYSES: dict[str, AnalysisBackend] = {}
# key -> 注册时来源（b-1328：``registry_sources.reset()`` 清簿记后据此恢复追踪）
_ANALYSIS_SOURCES: dict[str, registry_sources.RegistrationSource] = {}


def register_analysis(backend: AnalysisBackend, *, replace: bool = False) -> None:
    """显式注册；默认重复 key 立即报错。``replace=True`` 换掉旧实现。"""
    key = getattr(backend, "key", "")
    if not isinstance(key, str) or not key:
        raise ValueError("分析后端必须有非空 key")
    if not callable(getattr(backend, "analyze", None)):
        raise ValueError(f"分析后端 {key!r} 必须有 analyze(request) 方法")
    verdict = registry_sources.adjudicate(
        "analysis", key, backend, replace=replace, existing=_ANALYSES.get(key)
    )
    if verdict == registry_sources.DUPLICATE:
        raise ValueError(f"分析后端 {key!r} 已注册，不能重复注册")
    if verdict == registry_sources.APPLY:
        _ANALYSES[key] = backend
        _ANALYSIS_SOURCES[key] = registry_sources.current_source()


def _resync_sources() -> None:
    """按已注册后端重建 analysis 来源追踪（``registry_sources.reset()`` 钩子）。

    ``reset()`` 只清簿记、不动 ``_ANALYSES``；这里把仍在字典里的每个后端按注册时
    记录的来源重新登记，保证任何调用顺序下 ``active_source("analysis", key)`` 非空。
    """
    for key in sorted(_ANALYSES):
        if registry_sources.active_source("analysis", key) is not None:
            continue
        source = _ANALYSIS_SOURCES.get(key) or registry_sources.RegistrationSource()
        with registry_sources.registration_source(
            source=source.source, plugin_id=source.plugin_id, version=source.version
        ):
            registry_sources.adjudicate("analysis", key, _ANALYSES[key], replace=True)


registry_sources.register_resync("analysis", _resync_sources)


def registered_analyses() -> list[str]:
    return sorted(_ANALYSES)


def registered_analysis_backends() -> list[AnalysisBackend]:
    """按 key 排序的全部后端（``/api/analysis/methods`` 用）。"""
    return [_ANALYSES[key] for key in sorted(_ANALYSES)]


def get_analysis(key: str) -> AnalysisBackend:
    try:
        return _ANALYSES[str(key)]
    except KeyError:
        raise UnknownAnalysis(str(key), registered_analyses()) from None


__all__ = [
    "ANALYSIS_SCHEMA_VERSION",
    "AnalysisRequestInvalid",
    "UnknownAnalysis",
    "AnalysisUnavailable",
    "AnalysisRequest",
    "AnalysisResult",
    "AnalysisBackend",
    "validate_request",
    "register_analysis",
    "registered_analyses",
    "registered_analysis_backends",
    "get_analysis",
]
