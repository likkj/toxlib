"""计算器注册表（b-397 扩展位 ①）。

``ExperimentTypeInfo.calculator_ref`` 一直只是一个字符串，没有任何地方把它解析成
可调用的计算器。本模块给这个字符串一个**唯一解析入口**：

- ``Calculator``：计算器协议（``key`` / ``version`` / ``compute(request)``）；
- ``register_calculator``：显式注册（不做 import 自动扫描，同 ``experiment_types`` I-11）；
- ``get_calculator(ref)``：按 ``calculator_ref`` 取实现，未注册抛 ``UnknownCalculator``；
- ``CountCalculator``：现有 ``compute_count`` 的适配实现，key = ``"count"``；
- ``QpcrCalculator``：qPCR 口径聚合（``core.calculators.qpcr.aggregate``）的适配实现，
  key = ``"qpcr"``。

加一个新计算器 = 写一个实现类 + 在文件末尾 ``register_calculator(...)`` 一行，
调用方（``experiment_types.resolve_calculator``、服务端、CLI）不用改。
"""

from __future__ import annotations

from typing import Any, Mapping, Protocol

from core.design import registry_sources
from core.calculators.count import CALC_VERSION, CountInput, compute_count
from core.calculators.qpcr.aggregate import (
    QPCR_CALC_VERSION,
    QpcrSpec,
    aggregate as aggregate_qpcr,
)
from core.calculators.qpcr.join import JoinResult


class Calculator(Protocol):
    """一个可被 ``calculator_ref`` 引用的计算器。"""

    key: str
    version: str

    def compute(self, request: Mapping[str, Any]) -> Any:
        ...


class UnknownCalculator(LookupError):
    """``calculator_ref`` 没有对应实现。"""

    def __init__(self, ref: str, registered: list[str]) -> None:
        self.ref = ref
        self.registered = list(registered)
        super().__init__(
            f"未注册的计算器 {ref!r}；已注册：{', '.join(self.registered)}"
        )


class CountCalculator:
    """把 ``core.calculators.count.compute_count`` 包成协议实现。

    ``request`` 是 ``CountInput`` 的字段字典；``assay`` 允许传列表，这里转成元组。
    """

    key = "count"
    version = CALC_VERSION

    def compute(self, request: Mapping[str, Any]) -> Any:
        data = dict(request or {})
        if "assay" in data:
            data["assay"] = tuple(data["assay"])
        return compute_count(CountInput(**data))


class QpcrCalculator:
    """把 qPCR 口径聚合（``core.calculators.qpcr.aggregate``）包成协议实现。

    ``request`` 两种形态：直接给 :class:`~core.calculators.qpcr.join.JoinResult`，
    或 ``{"joined": JoinResult, "spec": QpcrSpec | dict | None}``；``spec`` 传字典时
    按 :class:`~core.calculators.qpcr.aggregate.QpcrSpec` 字段构造。
    """

    key = "qpcr"
    version = QPCR_CALC_VERSION

    def compute(self, request: Mapping[str, Any] | JoinResult) -> Any:
        if isinstance(request, JoinResult):
            joined, spec = request, None
        else:
            data = dict(request or {})
            joined = data.get("joined")
            spec = data.get("spec")
            if isinstance(spec, dict):
                spec = QpcrSpec(**spec)
        if not isinstance(joined, JoinResult):
            raise TypeError("qpcr 计算器需要 JoinResult 作为 joined 输入")
        return aggregate_qpcr(joined, spec)


_CALCULATORS: dict[str, Calculator] = {}


def register_calculator(calculator: Calculator, *, replace: bool = False) -> None:
    """显式注册；默认重复 key 立即报错（避免后注册静默覆盖）。

    ``replace=True``：同 key 换掉旧实现，之后 ``get_calculator`` 立即返回新实现。
    """
    key = str(getattr(calculator, "key", ""))
    if not key:
        raise ValueError("计算器必须有非空 key")
    verdict = registry_sources.adjudicate(
        "calculator", key, calculator, replace=replace, existing=_CALCULATORS.get(key)
    )
    if verdict == registry_sources.DUPLICATE:
        raise ValueError(f"计算器 {key!r} 已注册，不能重复注册")
    if verdict == registry_sources.APPLY:
        _CALCULATORS[key] = calculator


def registered_calculators() -> list[str]:
    """已注册计算器键（排序）。"""
    return sorted(_CALCULATORS)


def get_calculator(ref: str | None) -> Calculator | None:
    """按 ``calculator_ref`` 取实现；``None`` / 空串表示「该目的没有计算器」。"""
    if not ref:
        return None
    try:
        return _CALCULATORS[str(ref)]
    except KeyError:
        raise UnknownCalculator(str(ref), registered_calculators()) from None


register_calculator(CountCalculator())
register_calculator(QpcrCalculator())

__all__ = [
    "Calculator",
    "UnknownCalculator",
    "CountCalculator",
    "QpcrCalculator",
    "register_calculator",
    "registered_calculators",
    "get_calculator",
]
