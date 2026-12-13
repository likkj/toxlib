"""core.calculators.qpcr：qPCR 结果解析、板设计 join 与口径聚合的共用层。

- ``quantstudio_xls.parse``：入口①，只读解析 QuantStudio 导出的 ``.xls``；
- ``read_normalized_csv``：入口②，读规范化 CSV；
- ``WellResult`` / ``PlateResult``：两条入口共用的数据结构；
- ``join_plate``：按孔位原串把仪器侧每孔表与板设计（板对象 / 7 列 CSV）join；
- ``aggregate`` / ``QpcrSpec``：ΔCt → ΔΔCt → 2^(−ΔΔCt) 口径聚合，产出
  ``qpcr-results.json`` 的内容（S3）。

出图、CLI 不在本轮。
"""

from core.calculators.qpcr.aggregate import (
    QPCR_CALC_VERSION,
    QpcrGroup,
    QpcrResult,
    QpcrSpec,
    aggregate,
    per_well_relative_expression,
)
from core.calculators.qpcr.csv_normalized import read_normalized_csv
from core.calculators.qpcr.join import (
    JOIN_DUPLICATE,
    JOIN_MATCHED,
    JOIN_MISSING_IN_DESIGN,
    DesignWell,
    JoinedWell,
    JoinResult,
    design_from_csv,
    design_from_plate,
    join_plate,
)
from core.calculators.qpcr.model import (
    FLAG_NAMES,
    STATUSES,
    STATUS_CT_PSEUDO,
    STATUS_UNDETECTED,
    STATUS_VALID,
    STATUS_ZERO,
    PlateResult,
    WellResult,
    classify_status,
)
from core.calculators.qpcr.prep import (
    PREP_CALC_VERSION,
    MasterMixPlan,
    PrimerDilutionPlan,
    RnaDilutionPlan,
    RnaMeasurement,
    plan_master_mix,
    plan_primer_dilution,
    plan_rna_dilution,
    rna_qc_warnings,
)

__all__ = [
    "FLAG_NAMES",
    "PREP_CALC_VERSION",
    "QPCR_CALC_VERSION",
    "QpcrGroup",
    "QpcrResult",
    "QpcrSpec",
    "MasterMixPlan",
    "PrimerDilutionPlan",
    "RnaDilutionPlan",
    "RnaMeasurement",
    "STATUSES",
    "STATUS_CT_PSEUDO",
    "STATUS_UNDETECTED",
    "STATUS_VALID",
    "STATUS_ZERO",
    "JOIN_DUPLICATE",
    "JOIN_MATCHED",
    "JOIN_MISSING_IN_DESIGN",
    "DesignWell",
    "JoinedWell",
    "JoinResult",
    "PlateResult",
    "WellResult",
    "aggregate",
    "per_well_relative_expression",
    "classify_status",
    "design_from_csv",
    "design_from_plate",
    "join_plate",
    "plan_master_mix",
    "plan_primer_dilution",
    "plan_rna_dilution",
    "read_normalized_csv",
    "rna_qc_warnings",
]
