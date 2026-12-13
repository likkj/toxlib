"""环境暴露基准的换算纯函数（b-425；出处核验 b-488 / b-491）。

**单位换算与介质换算分层**：

- 单位换算：水体浓度复用 ``solution.convert_concentration``（只复用不改造）；
  沉积物 / 土壤的干重基单位（µg/kg dw、mg/kg dw…）另写，必须同时给介质与干 / 湿重
  基准，否则干湿重无法区分。
- 介质换算：有机碳归一化平衡分配 ``Kd = f_oc × Koc``、``C_free = C_sed / Kd``，
  可选 DOC 校正 ``k_doc = 0.08 × Kow``（Burkhard 2000，天然 DOC）、
  ``C_total = C_free × (1 + doc_kg_L × k_doc)``，可选摩尔浓度换算（需摩尔质量）。

无 I/O、不产生面向界面的字符串；非法输入一律抛中文 ``ValueError``。

**logKoc 经验式注册表（4 条，出处均按原文核验，b-488）**：

- PAHs：``0.98·logKow − 0.32``（Schwarzenbach et al. 2003 Table 9.2 Eq 9-26b）。
- PCBs / 氯代苯：``0.74·logKow + 0.15``（同书 Eq 9-26a；该式类别本就含
  alkylated and chlorinated benzenes，氯苯不再单列）。
- 混合疏水有机物（PAH + 氯代烃）：``1.00·logKow − 0.21``（Karickhoff et al. 1979 Eq 6）。
- 通用兜底：``0.903·logKow + 0.094``（Baker 1997；适用 logKow 1.7–7.0）。

Phenols 的 ``0.74·logKow + 0.22`` 多轮精确检索零命中、未找到可核验出处，已停用。
DOC 校正的 ``0.08·Kow`` 取自 Burkhard 2000 **摘要级证据**（ACS 全文封闭，未逐字
读到原文回归式），95% 置信区间上下各约 20 倍。
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Iterable, Optional

from core.calculators.solution import (
    MASS_CONC_TO_G_PER_L,
    convert_concentration,
    normalize_conc_unit,
)
from core.design import registry_sources

CALC_VERSION = "exposure-1.1"

#: 固体介质（质量比单位只用于这些介质）。
SOLID_MEDIA: tuple[str, ...] = ("sediment", "soil")
BASES: tuple[str, ...] = ("dry", "wet")

#: 质量比 → µg/kg 的系数。
RATIO_TO_UG_PER_KG = {"ng/kg": 1e-3, "ug/kg": 1.0, "mg/kg": 1e3, "g/kg": 1e6}

_RATIO_RE = re.compile(r"^(ng|ug|mg|g)/kg(?:[ _-]*(dw|ww))?$")


def _clean_unit(unit: str) -> str:
    return (
        str(unit or "")
        .strip()
        .lower()
        .replace("μ", "u")
        .replace("µ", "u")
    )


def _parse_ratio_unit(unit: str) -> tuple[str, Optional[str]]:
    text = _clean_unit(unit).replace(" ", "")
    match = _RATIO_RE.match(text)
    if match is None:
        raise ValueError(f"未知的质量比单位：{unit!r}（应为 ng/kg、µg/kg dw、mg/kg dw 等）")
    mass, suffix = match.group(1), match.group(2)
    basis = {"dw": "dry", "ww": "wet"}.get(suffix)
    return f"{mass}/kg", basis


def normalize_ratio_unit(unit: str) -> str:
    """把干重 / 湿重质量比单位归一成 ``ug/kg dw`` 这种短写法。"""
    mass, basis = _parse_ratio_unit(unit)
    suffix = {"dry": "dw", "wet": "ww"}[basis]
    return f"{mass} {suffix}" if basis else mass


def is_ratio_unit(unit: str) -> bool:
    try:
        _parse_ratio_unit(unit)
    except ValueError:
        return False
    return True


def convert_mass_ratio(
    value: float,
    from_unit: str,
    to_unit: str,
    *,
    medium: str,
    basis: str,
) -> tuple[float, str]:
    """干重 / 湿重质量比单位换算（µg/kg dw ↔ mg/kg dw …）。

    必须给 ``medium``（沉积物 / 土壤）与 ``basis``（dry / wet）：同一个裸 ``µg/kg``
    无法区分干重与湿重，拒绝换算。干重与湿重之间不换算（缺含水率），抛 ``ValueError``。
    """
    if medium not in SOLID_MEDIA:
        raise ValueError(f"质量比单位只用于沉积物 / 土壤等固体介质，当前介质：{medium!r}")
    if basis not in BASES:
        raise ValueError(f"未知质量基准：{basis!r}（可选：{', '.join(BASES)}）")
    numeric = float(value)
    if numeric < 0:
        raise ValueError("浓度值不能为负")
    from_mass, from_basis = _parse_ratio_unit(from_unit)
    to_mass, to_basis = _parse_ratio_unit(to_unit)
    if from_basis is None or to_basis is None:
        raise ValueError("质量比单位必须带干重或湿重后缀（如 µg/kg dw、mg/kg ww）")
    if from_basis != basis or to_basis != basis:
        raise ValueError("单位后缀与所填干重 / 湿重基准不一致")
    if from_basis != to_basis:  # 防御：上面已保证一致
        raise ValueError("干重与湿重之间不能直接换算（缺含水率）")
    ug = numeric * RATIO_TO_UG_PER_KG[from_mass]
    return ug / RATIO_TO_UG_PER_KG[to_mass], normalize_ratio_unit(to_unit)


def convert_water_concentration(
    value: float, from_unit: str, to_unit: str
) -> tuple[float, str]:
    """水体浓度换算：直接复用 ``solution.convert_concentration``（不改造）。"""
    converted = convert_concentration(value, from_unit, to_unit)
    return converted, normalize_conc_unit(to_unit)


# --------------------------------------------------------------------------- #
# 介质换算：有机碳归一化平衡分配
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class PartitionResult:
    """一条沉积物基准换算到孔隙水 / 自由溶解相的结果。"""

    kd_l_per_kg: float
    c_sed_ug_per_kg: float
    c_free: float
    c_free_unit: str
    c_total: float
    c_total_unit: str
    doc_factor: float
    medium: str
    basis: str
    c_free_umol_per_l: Optional[float] = None
    c_total_umol_per_l: Optional[float] = None


def equilibrium_partitioning(
    c_sed: float,
    c_unit: str,
    f_oc: float,
    koc: float,
    *,
    medium: str = "sediment",
    basis: str = "dry",
    doc_kg_l: Optional[float] = None,
    logkow: Optional[float] = None,
    mw_g_mol: Optional[float] = None,
    out_unit: str = "ug/l",
) -> PartitionResult:
    """``Kd = f_oc × Koc``、``C_free = C_sed / Kd``；可选 DOC 与摩尔浓度。

    ``c_unit`` 必须是带干 / 湿重后缀的质量比单位；``out_unit`` 是水体质量浓度
    （ng/l、ug/l、mg/l）。``doc_kg_l`` 单位 kg/L；给 DOC 时必须同时给 ``logkow``，
    按 ``k_doc = 0.08 × Kow``（Burkhard 2000，天然 DOC；95% CL 上下各约 20 倍）
    做校正——不再使用无出处的 ``0.1 × Koc``。
    """
    if medium not in SOLID_MEDIA:
        raise ValueError(f"平衡分配只适用于沉积物 / 土壤，当前介质：{medium!r}")
    if basis not in BASES:
        raise ValueError(f"未知质量基准：{basis!r}（可选：{', '.join(BASES)}）")
    numeric = float(c_sed)
    if numeric < 0:
        raise ValueError("沉积物浓度不能为负")
    try:
        fraction = float(f_oc)
    except (TypeError, ValueError):
        raise ValueError("有机碳分数 f_oc 必须是数值") from None
    if not math.isfinite(fraction) or fraction <= 0 or fraction > 1:
        raise ValueError("有机碳分数 f_oc 必须在 (0, 1] 内")
    try:
        koc_value = float(koc)
    except (TypeError, ValueError):
        raise ValueError("Koc 必须是数值") from None
    if not math.isfinite(koc_value) or koc_value <= 0:
        raise ValueError("Koc 必须大于 0")

    mass_unit, unit_basis = _parse_ratio_unit(c_unit)
    if unit_basis is None:
        raise ValueError("沉积物浓度单位必须带干重或湿重后缀（如 µg/kg dw）")
    if unit_basis != basis:
        raise ValueError("浓度单位后缀与所填干重 / 湿重基准不一致")
    c_sed_ug = numeric * RATIO_TO_UG_PER_KG[mass_unit]

    kd = fraction * koc_value
    c_free_ug_l = c_sed_ug / kd

    doc_factor = 1.0
    if doc_kg_l is not None:
        doc = float(doc_kg_l)
        if doc < 0:
            raise ValueError("DOC 浓度不能为负")
        if logkow is None:
            raise ValueError(
                "DOC 校正需要 logKow：k_doc = 0.08 × Kow（Burkhard 2000），"
                "请同时给出 logKow"
            )
        try:
            logkow_value = float(logkow)
        except (TypeError, ValueError):
            raise ValueError("logKow 必须是数值") from None
        if not math.isfinite(logkow_value):
            raise ValueError("logKow 必须是有限数值")
        k_doc = 0.08 * 10.0 ** logkow_value
        doc_factor = 1.0 + doc * k_doc
    c_total_ug_l = c_free_ug_l * doc_factor

    out_norm = normalize_conc_unit(out_unit)
    if out_norm not in MASS_CONC_TO_G_PER_L:
        raise ValueError(f"输出单位必须是水体质量浓度（ng/l、ug/l、mg/l…）：{out_unit!r}")
    c_free_out = convert_concentration(c_free_ug_l, "ug/l", out_norm)
    c_total_out = convert_concentration(c_total_ug_l, "ug/l", out_norm)

    c_free_umol = c_total_umol = None
    if mw_g_mol is not None:
        mw_value = float(mw_g_mol)
        if mw_value <= 0:
            raise ValueError("摩尔质量必须大于 0")
        # µg/L ÷ g/mol = µmol/L
        c_free_umol = c_free_ug_l / mw_value
        c_total_umol = c_total_ug_l / mw_value

    return PartitionResult(
        kd_l_per_kg=kd,
        c_sed_ug_per_kg=c_sed_ug,
        c_free=c_free_out,
        c_free_unit=out_norm,
        c_total=c_total_out,
        c_total_unit=out_norm,
        doc_factor=doc_factor,
        medium=medium,
        basis=basis,
        c_free_umol_per_l=c_free_umol,
        c_total_umol_per_l=c_total_umol,
    )


# --------------------------------------------------------------------------- #
# logKoc 经验式注册表
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class KocMethod:
    """一条 logKoc 经验式：``formula id`` + DOI + 版本 + 是否已核验 + 适用域。"""

    formula_id: str
    compound_class: str
    slope: float
    intercept: float
    doi: str
    expression: str
    version: str = "1.0"
    verified: bool = False
    note: str = ""
    min_logkow: Optional[float] = None
    max_logkow: Optional[float] = None

    def logkoc(self, logkow: float) -> float:
        value = float(logkow)
        if not math.isfinite(value):
            raise ValueError("logKow 必须是有限数值")
        return self.slope * value + self.intercept

    def applicability(self, logkow: float) -> str:
        """返回超出适用域的提示；在范围内返回空串。"""
        value = float(logkow)
        if self.min_logkow is not None and value < self.min_logkow:
            return (
                f"超出适用域：logKow {value:g} < {self.min_logkow:g}，"
                f"{self.expression} 的拟合范围自 {self.min_logkow:g} 起"
            )
        if self.max_logkow is not None and value > self.max_logkow:
            return (
                f"超出拟合范围：logKow {value:g} > {self.max_logkow:g}，"
                f"{self.expression} 外推结果仅供参考"
            )
        return ""


#: 出处均经 b-488 按原文核验（DOI 见各条 note / doi）。
_METHODS: dict[str, KocMethod] = {}

#: 旧 formula id → 现行 id 的兼容映射（历史记录 / 旧界面选项）。
#: 只有**系数没变**的旧 id 才允许映射；系数变了的旧 id 进 `_RETIRED_FORMULA_IDS`。
_LEGACY_FORMULA_IDS: dict[str, str] = {
    # 旧界面把氯苯单列；b-491 起并入教科书的 9-26a（该式本就含氯代苯，系数 0.74/0.15 不变）。
    "logkoc-chlorobenzenes-schwarzenbach2003": "logkoc-pcbs-schwarzenbach2003",
    # 旧 PCB 行 0.74/0.15 与 Eq 9-26a 完全相同，只是出处标错，可安全映射。
    "logkoc-pcbs-seth1999": "logkoc-pcbs-schwarzenbach2003",
    # 旧「农药」行 1.00/−0.21 与 Karickhoff 1979 Eq 6 相同，只是类别 / 出处标错，可安全映射。
    "logkoc-pesticides-karickhoff1981": "logkoc-mixed-hydrophobics-karickhoff1979",
}

#: 已不可用的旧 formula id → 中文原因（**不映射**，避免把旧项目静默换成不同公式）。
_RETIRED_FORMULA_IDS: dict[str, str] = {
    "logkoc-pahs-seth1999": (
        "PAH 公式已按文献核验更换（0.72·logKow + 0.49 → 0.98·logKow − 0.32，"
        "Schwarzenbach et al. 2003 Eq 9-26b），旧 id 不再映射；请重新选择方法"
    ),
    "logkoc-phenols-sabljic1995": (
        "酚类 0.74·logKow + 0.22 未找到可核验出处，已停用；请改用其他方法或直接填 Koc"
    ),
}


def register_koc_method(method: KocMethod, *, replace: bool = False) -> None:
    """显式注册 logKoc 经验式；默认重复 id 报错。

    ``replace=True``：同 ``formula_id`` 换掉旧经验式，``get_koc_method`` 立即生效。
    """
    if not method.formula_id:
        raise ValueError("经验式必须有 formula id")
    verdict = registry_sources.adjudicate(
        "koc_method",
        method.formula_id,
        method,
        replace=replace,
        existing=_METHODS.get(method.formula_id),
    )
    if verdict == registry_sources.DUPLICATE:
        raise ValueError(f"经验式 {method.formula_id!r} 已注册，不能重复注册")
    if verdict == registry_sources.APPLY:
        _METHODS[method.formula_id] = method


def registered_koc_methods() -> list[KocMethod]:
    return [_METHODS[key] for key in sorted(_METHODS)]


def get_koc_method(formula_id: str) -> KocMethod:
    key = str(formula_id)
    if key in _RETIRED_FORMULA_IDS:
        raise ValueError(f"旧 logKoc 经验式 {key!r} 已不可用：{_RETIRED_FORMULA_IDS[key]}")
    key = _LEGACY_FORMULA_IDS.get(key, key)
    try:
        return _METHODS[key]
    except KeyError:
        raise ValueError(
            f"未注册的 logKoc 经验式：{formula_id!r}；"
            f"已注册：{', '.join(sorted(_METHODS))}"
        ) from None


@dataclass(frozen=True)
class KocEstimate:
    logkoc: float
    koc: float
    method: KocMethod
    applicability_note: str = ""


def estimate_koc(formula_id: str, logkow: float) -> KocEstimate:
    """按注册表里的经验式由 logKow 估算 Koc；超出适用域只给提示、不阻断。"""
    method = get_koc_method(formula_id)
    logkoc = method.logkoc(logkow)
    return KocEstimate(
        logkoc=logkoc,
        koc=10.0 ** logkoc,
        method=method,
        applicability_note=method.applicability(logkow),
    )


_SCHWARZENBACH_2003 = "10.1002/0471649643"
_KARICKHOFF_1979 = "10.1016/0043-1354(79)90201-X"
_BAKER_1997 = "10.2175/106143097X125281"

register_koc_method(
    KocMethod(
        formula_id="logkoc-pahs-schwarzenbach2003",
        compound_class="PAHs (monopolar)",
        slope=0.98,
        intercept=-0.32,
        doi=_SCHWARZENBACH_2003,
        expression="logKoc = 0.98·logKow − 0.32",
        verified=True,
        note=(
            "Schwarzenbach et al. 2003 Table 9.2 Eq 9-26b：PAHs (monopolar)，"
            "N=14，R²=0.98，适用 logKow 2.2–6.4。"
        ),
        min_logkow=2.2,
        max_logkow=6.4,
    )
)
register_koc_method(
    KocMethod(
        formula_id="logkoc-pcbs-schwarzenbach2003",
        compound_class="PCBs / 氯代苯（alkylated and chlorinated benzenes, PCBs）",
        slope=0.74,
        intercept=0.15,
        doi=_SCHWARZENBACH_2003,
        expression="logKoc = 0.74·logKow + 0.15",
        verified=True,
        note=(
            "Schwarzenbach et al. 2003 Table 9.2 Eq 9-26a："
            "Alkylated and chlorinated benzenes, PCBs (apolar)，N=32，R²=0.96，"
            "适用 logKow 2.2–7.3；该式类别本就含氯代苯，氯苯不再单列。"
        ),
        min_logkow=2.2,
        max_logkow=7.3,
    )
)
register_koc_method(
    KocMethod(
        formula_id="logkoc-mixed-hydrophobics-karickhoff1979",
        compound_class="混合疏水有机物（PAH + 氯代烃）",
        slope=1.0,
        intercept=-0.21,
        doi=_KARICKHOFF_1979,
        expression="logKoc = logKow − 0.21",
        verified=True,
        note=(
            "Karickhoff et al. 1979 Eq (6)：logKoc = 1.00·logKow − 0.21（R²=1.00）；"
            "数据集为 PAH 与氯代烃在沉积物细粒级（<50 µm）上的吸附，不是农药专用式。"
        ),
    )
)
register_koc_method(
    KocMethod(
        formula_id="logkoc-general-baker1997",
        compound_class="通用（非类别专用）",
        slope=0.903,
        intercept=0.094,
        doi=_BAKER_1997,
        expression="logKoc = 0.903·logKow + 0.094",
        verified=True,
        note=(
            "Baker et al. 1997：72 个化合物，解释 91% 变异，适用 logKow 1.7–7.0；"
            "原文指出 logKow < 1.7 不适用。证据等级：摘要（未见全文回归表）。"
        ),
        min_logkow=1.7,
        max_logkow=7.0,
    )
)


# --------------------------------------------------------------------------- #
# 建议倍数区间（design 级：一个基准 + 一组倍数）
# --------------------------------------------------------------------------- #
DEFAULT_MULTIPLIERS: tuple[float, ...] = (0.1, 1.0, 10.0, 100.0)

#: 默认倍数的依据：CRED c13 是**定性**条款（只查阅、不校验，D-36），
#: 不是数值阈值；用户可为某个倍数另填定量文献 DOI。
MULTIPLIER_RULE = {
    "rule_id": "cred_c13",
    "message": "浓度间距是否合理",
    "source": "core/rules/cred.yaml",
    "kind": "judgement",
    "applicability": "aquatic_ecotox",
}


def suggested_levels(
    value: float,
    unit: str,
    *,
    multipliers: Optional[Iterable[float]] = None,
    medium: Optional[str] = None,
    basis: Optional[str] = None,
) -> list[dict]:
    """把基准值展开成一组建议暴露浓度（默认 0.1× / 1× / 10× / 100×）。"""
    base = float(value)
    if base < 0:
        raise ValueError("基准值不能为负")
    factors = list(DEFAULT_MULTIPLIERS if multipliers is None else multipliers)
    if not factors:
        raise ValueError("倍数区间不能为空")
    levels: list[dict] = []
    for factor in factors:
        numeric = float(factor)
        if not math.isfinite(numeric) or numeric <= 0:
            raise ValueError(f"倍数必须是正数：{factor!r}")
        levels.append(
            {
                "factor": numeric,
                "concentration": base * numeric,
                "unit": unit,
                "medium": medium,
                "basis": basis,
            }
        )
    return levels


__all__ = [
    "CALC_VERSION",
    "SOLID_MEDIA",
    "BASES",
    "RATIO_TO_UG_PER_KG",
    "normalize_ratio_unit",
    "is_ratio_unit",
    "convert_mass_ratio",
    "convert_water_concentration",
    "PartitionResult",
    "equilibrium_partitioning",
    "KocMethod",
    "KocEstimate",
    "register_koc_method",
    "registered_koc_methods",
    "get_koc_method",
    "estimate_koc",
    "DEFAULT_MULTIPLIERS",
    "MULTIPLIER_RULE",
    "suggested_levels",
]
