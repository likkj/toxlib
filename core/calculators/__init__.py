"""core.calculators：宿主无关的纯函数计算器。

- ``count``：检测孔数、试剂体积、裂解折叠（D-26/D-27）；
- ``solution``：母液配制、浓度换算、稀释（10 §6）。
"""

# 先导入内置 assay 描述符包，触发各模块的 register_assay；count 的模块级常量快照
# 依赖注册已完成。
from . import assays as _assays  # noqa: F401

from core.calculators.count import (
    CALC_VERSION,
    CountInput,
    CountResult,
    DetectionUsage,
    ReagentNeed,
    compute_count,
    folds_for_demand,
)
from core.calculators.registry import (
    Calculator,
    CountCalculator,
    UnknownCalculator,
    get_calculator,
    register_calculator,
    registered_calculators,
)
from core.calculators.solution import (
    DilutionResult,
    DilutionSeriesResult,
    DilutionStepResult,
    SolutionInput,
    SolutionResult,
    calculate_dilution,
    calculate_dilution_series,
    convert_concentration,
    normalize_conc_unit,
    parse_dilution_steps,
    prepare_solution,
)

__all__ = [
    "CALC_VERSION",
    "CountInput",
    "CountResult",
    "DetectionUsage",
    "ReagentNeed",
    "compute_count",
    "folds_for_demand",
    "Calculator",
    "CountCalculator",
    "UnknownCalculator",
    "get_calculator",
    "register_calculator",
    "registered_calculators",
    "DilutionResult",
    "DilutionSeriesResult",
    "DilutionStepResult",
    "SolutionInput",
    "SolutionResult",
    "calculate_dilution",
    "calculate_dilution_series",
    "convert_concentration",
    "normalize_conc_unit",
    "parse_dilution_steps",
    "prepare_solution",
]
