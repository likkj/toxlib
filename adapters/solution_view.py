"""溶液计算结果的展示投影（CLI / GUI 共用，b-404）。

core 只返回 dataclass；本模块把 ``SolutionResult`` / 换算值 / ``DilutionResult``
投影成同一个 ``data`` 对象，CLI 的 ``--json``、人类视图与 GUI 端点都消费它。
不重算任何数值，只做结构化与单位归一。
"""

from __future__ import annotations

from typing import Any

from core.calculators.solution import (
    DilutionResult,
    DilutionSeriesResult,
    SolutionInput,
    SolutionResult,
    normalize_conc_unit,
)

#: 机器可读的单位是小写短码；界面上再映射成习惯写法。
DISPLAY_UNITS = {
    "l": "L",
    "ml": "mL",
    "ul": "μL",
    "nl": "nL",
    "pl": "pL",
    "g": "g",
    "mg": "mg",
    "μg": "μg",
    "M": "M",
    "mM": "mM",
    "uM": "μM",
    "nM": "nM",
    "pM": "pM",
    "g/l": "g/L",
    "mg/ml": "mg/mL",
    "mg/l": "mg/L",
    "ug/ml": "μg/mL",
    "ug/l": "μg/L",
    "ng/ml": "ng/mL",
    "ng/l": "ng/L",
    "w/v%": "w/v%",
    "wt%": "wt%",
    "vol%": "vol%",
}


def display_unit(unit: str) -> str:
    return DISPLAY_UNITS.get(unit, unit)


def _number(value: float) -> float:
    """去掉浮点尾差，同时保留小数（JSON number，不产生字符串）。"""
    return round(float(value), 12)


def quantity(pair: tuple[float, str] | None) -> dict[str, Any] | None:
    if pair is None:
        return None
    value, unit = pair
    return {"value": _number(value), "unit": unit}


def build_prepare_payload(inp: SolutionInput, result: SolutionResult) -> dict[str, Any]:
    """母液配制：输入原样回显 + 溶质质量/体积与溶剂体积。"""
    return {
        "kind": "solution",
        "mode": "prepare",
        "input": {
            "target_conc": _number(inp.target_conc),
            "conc_unit": normalize_conc_unit(inp.conc_unit),
            "target_vol": _number(inp.target_vol),
            "vol_unit": inp.vol_unit.lower(),
            "solute_state": result.solute_state,
            "solute_mw": None if inp.solute_mw is None else _number(inp.solute_mw),
            "solute_density": (
                None if inp.solute_density is None else _number(inp.solute_density)
            ),
            "solvent_density": (
                None if inp.solvent_density is None else _number(inp.solvent_density)
            ),
            "purity_pct": _number(inp.purity_pct),
        },
        "solute_mass": quantity(result.solute_mass),
        "solute_volume": quantity(result.solute_volume),
        "solvent_volume": quantity(result.solvent_volume),
        "purity_pct": _number(result.purity_pct),
        "solute_state": result.solute_state,
    }


def build_convert_payload(
    value: float, from_unit: str, to_unit: str, converted: float
) -> dict[str, Any]:
    return {
        "kind": "solution",
        "mode": "convert",
        "input": {
            "value": _number(value),
            "from_unit": normalize_conc_unit(from_unit),
            "to_unit": normalize_conc_unit(to_unit),
        },
        "from_unit": normalize_conc_unit(from_unit),
        "to_unit": normalize_conc_unit(to_unit),
        "value": _number(converted),
    }


def _factor(value: float) -> str:
    return "1:%g" % _number(value)


def build_dilute_payload(
    stock_conc: float,
    stock_unit: str,
    target_conc: float,
    target_unit: str,
    target_vol: float,
    vol_unit: str,
    result: DilutionResult | None = None,
    *,
    series: DilutionSeriesResult | None = None,
    steps: str | None = None,
) -> dict[str, Any]:
    """稀释结果投影；``series`` 存在时输出逐步骤与累计倍数。

    单步（``series is None``）保持 b-404 第一轮的原形状；多步时顶层
    ``stock_volume`` / ``diluent_volume`` / ``final_volume`` 取第一步，
    ``dilution_factor`` 改为累计倍数，另给 ``final_concentration``。
    """
    if series is not None:
        first = series.steps[0]
        resolved_unit = normalize_conc_unit(target_unit) if target_unit else (
            series.final_concentration[1]
        )
        step_items = []
        for index, step in enumerate(series.steps, start=1):
            step_items.append(
                {
                    "index": index,
                    "ratio": _factor(step.ratio),
                    "stock_volume": quantity(step.stock_volume),
                    "diluent_volume": quantity(step.diluent_volume),
                    "final_volume": quantity(step.final_volume),
                    "cumulative_factor": _factor(step.cumulative_factor),
                }
            )
        return {
            "kind": "solution",
            "mode": "dilute",
            "input": {
                "stock_conc": _number(stock_conc),
                "stock_unit": normalize_conc_unit(stock_unit),
                "target_conc": None if target_conc is None else _number(target_conc),
                "target_unit": resolved_unit,
                "target_vol": _number(target_vol),
                "vol_unit": vol_unit.lower(),
                "purity_pct": _number(series.purity_pct),
                "steps": [step.ratio for step in series.steps],
                "steps_text": steps,
            },
            "stock_volume": quantity(first.stock_volume),
            "diluent_volume": quantity(first.diluent_volume),
            "final_volume": quantity(first.final_volume),
            "dilution_factor": _factor(series.cumulative_factor),
            "cumulative_factor": _factor(series.cumulative_factor),
            "final_concentration": quantity(series.final_concentration),
            "steps": step_items,
            "purity_pct": _number(series.purity_pct),
        }

    if result is None:
        raise ValueError("单步稀释缺少计算结果")
    stock_pair = quantity(result.stock_volume)
    diluent_pair = quantity(result.diluent_volume)
    final_pair = quantity((target_vol, result.stock_volume[1]))
    factor = target_vol / result.stock_volume[0] if result.stock_volume[0] else 0.0
    return {
        "kind": "solution",
        "mode": "dilute",
        "input": {
            "stock_conc": _number(stock_conc),
            "stock_unit": normalize_conc_unit(stock_unit),
            "target_conc": _number(target_conc),
            "target_unit": normalize_conc_unit(target_unit),
            "target_vol": _number(target_vol),
            "vol_unit": vol_unit.lower(),
            "purity_pct": _number(result.purity_pct),
        },
        "stock_volume": stock_pair,
        "diluent_volume": diluent_pair,
        "final_volume": final_pair,
        "dilution_factor": _factor(factor),
        "steps": [
            {
                "stock_volume": stock_pair,
                "diluent_volume": diluent_pair,
                "final_volume": final_pair,
            }
        ],
        "purity_pct": _number(result.purity_pct),
    }


__all__ = [
    "DISPLAY_UNITS",
    "build_convert_payload",
    "build_dilute_payload",
    "build_prepare_payload",
    "display_unit",
    "quantity",
]
