"""抗氧化五联的定量计算（纯函数，b-740 阶段 1c）。

**公式与常量一律取自 b-739 的试剂盒原文**（逐条出处见各函数 docstring）；b-739
原文没写的换算代数按**用户 2026-12-07 拍板**的「GPx 同款结构」实现，并在对应位置
注明「口径依用户拍板、非说明书原文」。

分层约束：
- 本模块**只吃显式标量 / 序列**，不吃记录长表（记录 → 输入的组装在别层做）；
- 不 import ``adapters``、不做 I/O、不打印；
- **没有 eval 式字符串公式**——一个 assay 一个显式函数，描述符只存参数与元信息。

标准曲线拟合用本模块内的最小二乘（``fit_standard_curve``）：``core`` 里现有的
``core/calculators/qpcr/projections.py:_fit_linear`` 绑定了 qPCR 的 dilution 字段
与扩增效率语义，直接复用它会把抗氧化 assay 耦合到 qPCR 口径；顶层 ``adapters``
不得 import（``core/design/analysis.py`` 的约束），故在 core 内下沉这一小段。

**稀释倍数口径（用户 2026-12-07 拍板，五个 assay 共用）**：

- ``total_volume_ul`` / ``total_volume_ml`` 是**孔内总体积**（含补足到 20µl 的稀释液）；
- ``sample_volume_ul`` 是**孔内实际样液体积**（含上板前的稀释液）；
- ``dilution_factor`` 是**上板前、上样之外**的额外稀释倍数。

按用户流程（10µl 上清 + 10µl PBS 上板）三者是 ``total=20, sample=10, dilution=1``
——2 倍稀释已经体现在 ``total/sample`` 里，**不要再单独乘 2**。各计算器都按这个
口径乘 ``dilution_factor``；``bca_concentration`` 另有一条「可能乘两次」的防御。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import fmean
from typing import Sequence

#: 每组结果统一为（数值, 单位, 警告）。``warnings`` 是字符串元组，语义同
#: ``core/design/analysis.py`` 的 ``AnalysisResult.warnings``：算出来了、但前提没满足。
@dataclass(frozen=True)
class AssayResult:
    value: float
    unit: str
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class LineFit:
    """``Y = slope·X + intercept``；``X`` 是浓度、``Y`` 是吸光度。"""

    slope: float
    intercept: float
    r_squared: float

    def invert(self, response: float) -> float:
        """由吸光度反推浓度。斜率在构造时已保证非零。"""
        return (response - self.intercept) / self.slope


def fit_standard_curve(
    concentrations: Sequence[float], responses: Sequence[float]
) -> LineFit:
    """最小二乘拟合标准曲线（X=浓度，Y=吸光度），返回带 R² 的直线。"""
    xs = [float(v) for v in concentrations]
    ys = [float(v) for v in responses]
    if len(xs) != len(ys):
        raise ValueError(
            f"标准曲线的浓度点与吸光度点数不一致：{len(xs)} vs {len(ys)}"
        )
    if len(xs) < 2:
        raise ValueError("标准曲线至少要 2 个点")
    if len(set(xs)) < 2:
        raise ValueError("标准曲线的浓度点不能全部相同")
    xbar = fmean(xs)
    ybar = fmean(ys)
    sxx = sum((x - xbar) ** 2 for x in xs)
    sxy = sum((x - xbar) * (y - ybar) for x, y in zip(xs, ys))
    slope = sxy / sxx
    if slope == 0.0:
        raise ValueError("标准曲线斜率为 0，无法由吸光度反推浓度")
    intercept = ybar - slope * xbar
    sst = sum((y - ybar) ** 2 for y in ys)
    sse = sum((y - (intercept + slope * x)) ** 2 for x, y in zip(xs, ys))
    r_squared = 1.0 - sse / sst if sst else 1.0
    return LineFit(slope=slope, intercept=intercept, r_squared=r_squared)


def _sample_ml(sample_volume_ul: float) -> float:
    if sample_volume_ul <= 0:
        raise ValueError(f"样品体积必须为正数（µl）：{sample_volume_ul}")
    return float(sample_volume_ul) / 1000.0


def _require_protein(protein_conc_mg_ml: float) -> float:
    if protein_conc_mg_ml <= 0:
        raise ValueError(f"蛋白浓度必须为正数（mg/ml）：{protein_conc_mg_ml}")
    return float(protein_conc_mg_ml)


def _adjusted(od: float, blank_od: float | None) -> float:
    return float(od) - float(blank_od) if blank_od is not None else float(od)


# --------------------------------------------------------------------------- #
# BCA：8 点标准曲线 → 蛋白浓度（mg/mL）
# --------------------------------------------------------------------------- #
def bca_concentration(
    standard_points: Sequence[float],
    standard_od: Sequence[float],
    sample_od: float,
    *,
    sample_volume_ul: float,
    dilution_factor: float = 1.0,
    total_volume_ul: float = 20.0,
    blank_od: float | None = None,
) -> AssayResult:
    """BCA 蛋白浓度（mg/mL）。

    〔原文·P0010 p.2〕标准点 0/0.025/0.05/0.1/0.2/0.3/0.4/0.5 mg/mL，562 nm，
    无固定系数——现场拟合。曲线读数对应**上板浓度**，换算回原液的代数式说明书
    没写（「记录样品体积」为隐含口径）：
    ``原液浓度 = 上板浓度 × (总体积 / 样品体积) × 上样前稀释倍数``。
    ``blank_od`` 是用户 2026-12-07 拍板加的**样品空白孔**（BC），为 ``None`` 则不扣减。

    三个体积/稀释输入的口径（用户 2026-12-07 拍板）：

    - ``total_volume_ul``：**孔内总体积**（含补足到 20µl 的稀释液）；
    - ``sample_volume_ul``：**孔内实际样液体积**（含上板前的稀释液）；
    - ``dilution_factor``：**上板前、上样之外**的额外稀释倍数。

    按用户流程（10µl 上清 + 10µl PBS 上板）应传 ``total=20, sample=10,
    dilution=1``。若 ``dilution_factor != 1`` 且 ``total/sample`` 已等于它，
    说明稀释可能被乘了两次——只给警告，不拒绝计算（用户流程也可能真的如此）。
    """
    fit = fit_standard_curve(standard_points, standard_od)
    adjusted_od = _adjusted(sample_od, blank_od)
    well_conc = fit.invert(adjusted_od)
    if sample_volume_ul <= 0 or total_volume_ul <= 0:
        raise ValueError("BCA 的样品体积与总体积必须为正数（µl）")
    ratio = float(total_volume_ul) / float(sample_volume_ul)
    dilution = float(dilution_factor)
    value = well_conc * ratio * dilution

    warnings: list[str] = []
    if dilution != 1.0 and math.isclose(
        ratio, dilution, rel_tol=1e-9, abs_tol=1e-12
    ):
        warnings.append(
            f"稀释倍数 {dilution:g} 与总体积/样品体积 {ratio:g} 相同，"
            "稀释可能被乘了两次（体积归一已含一次）；按 10µl 上清 + 10µl PBS "
            "上板应 total_volume_ul=20、sample_volume_ul=10、dilution_factor=1"
        )
    if adjusted_od < 0:
        warnings.append(
            f"样品 OD 扣空白后为负（{adjusted_od:.4f}），已按负值外推；"
            "请复核样品孔与 BC 孔是否放反"
        )
    if well_conc > 0.5:
        warnings.append(
            f"上板蛋白浓度 {well_conc:.3f} mg/mL 超过标准曲线顶 0.5 mg/mL"
            "（P0010 p.2）；结果为外推值，建议加大稀释后重测"
        )
    if well_conc < 0.010:
        warnings.append(
            f"上板蛋白浓度 {well_conc:.4f} mg/mL 低于检测下限 10 µg/mL"
            "（P0010 p.1）；建议减少上样前稀释后重测"
        )
    return AssayResult(value=value, unit="mg/mL", warnings=tuple(warnings))


# --------------------------------------------------------------------------- #
# SOD：抑制率 → units → U/mg 蛋白
# --------------------------------------------------------------------------- #
def sod_activity(
    blank1_od: float,
    blank2_od: float,
    sample_od: float,
    *,
    blank3_od: float | None = None,
    protein_conc_mg_ml: float,
    dilution_factor: float = 1.0,
    sample_volume_ul: float = 20.0,
    total_volume_ml: float = 0.2,
) -> AssayResult:
    """总 SOD 活力（U/mg 蛋白）。

    〔原文·S0101 p.3〕完整式（有空白对照3）：
    ``抑制率 = [(A空白1−A空白2) − (A样品−A空白3)] / (A空白1−A空白2)``；
    无 blank3 时用简化式（A空白2 = A空白3）：``(A空白1−A样品) / (A空白1−A空白2)``。
    活力 ``units = 抑制率 / (1−抑制率)``（p.3，50% → 1 unit）。

    〔口径依用户 2026-12-07 拍板，非说明书原文〕U/mg 归一按 GPx 同款结构：
    检测体系活力 ÷体系体积 → ×(体系体积/取样体积) → ×稀释倍数 → ÷蛋白浓度。
    """
    denominator = float(blank1_od) - float(blank2_od)
    if denominator == 0:
        raise ValueError("SOD 空白对照1 与空白对照2 的吸光度相同，无法算抑制率")
    blank1 = float(blank1_od)
    sample = float(sample_od)
    if blank3_od is None:
        inhibition = (blank1 - sample) / denominator
    else:
        inhibition = ((blank1 - float(blank2_od)) - (sample - float(blank3_od))) / denominator
    if inhibition >= 1.0:
        raise ValueError(
            f"SOD 抑制率为 {inhibition * 100:.1f}%，≥100% 无法换算为活力单位"
        )

    units_in_system = inhibition / (1.0 - inhibition)
    protein = _require_protein(protein_conc_mg_ml)
    sample_ml = _sample_ml(sample_volume_ul)
    per_ml_system = units_in_system / float(total_volume_ml)
    value = (
        per_ml_system
        * (float(total_volume_ml) / sample_ml)
        * float(dilution_factor)
        / protein
    )

    warnings: list[str] = []
    if not 0.30 <= inhibition <= 0.70:
        warnings.append(
            f"SOD 抑制率 {inhibition * 100:.1f}% 不在 30–70%（S0101 p.3 质量要求）；"
            "建议调整上样体积或稀释倍数后重测"
        )
    return AssayResult(value=value, unit="U/mg 蛋白", warnings=tuple(warnings))


# --------------------------------------------------------------------------- #
# GPx：ΔA412/min → mU/ml → U/mg 蛋白（唯一有完整原文公式的一项）
# --------------------------------------------------------------------------- #
def gpx_activity(
    blank_od: float,
    sample_od: float,
    *,
    incubation_min: float,
    protein_conc_mg_ml: float,
    dilution_factor: float = 1.0,
    sample_volume_ul: float = 3.0,
    total_volume_ml: float = 0.2,
    epsilon_per_uM_cm: float = 0.0136,
    path_length_cm: float = 0.552,
) -> AssayResult:
    """总 GPx 活力（U/mg 蛋白）。

    〔原文·S0059 p.3〕``ΔA412/min = [A412(Blank) − A412(Sample)] / min``；
    ``检测体系活力 mU/ml = (ΔA412/min) / (ε·L)``（ε = 0.0136 µM⁻¹cm⁻¹、
    L = 0.552 cm）；
    ``样品活力 = 检测体系活力 × [dil × (V/Vsample)] / 蛋白浓度``。
    已知示例核验：1.581/1.245、10 min、dil 10、Vsample 10 µl、V 0.2 ml、
    蛋白 5 mg/ml → 0.179 U/mg。

    〔原文·S0059 p.1 注意事项〕分钟数只取 DTNB 之前的孵育时间，不含显色 10 min。
    """
    if incubation_min <= 0:
        raise ValueError(f"GPx 孵育时间必须为正数（min）：{incubation_min}")
    if epsilon_per_uM_cm <= 0 or path_length_cm <= 0:
        raise ValueError("GPx 的 ε 与光径必须为正数")

    delta_per_min = (float(blank_od) - float(sample_od)) / float(incubation_min)
    system_mU_per_ml = delta_per_min / (float(epsilon_per_uM_cm) * float(path_length_cm))
    protein = _require_protein(protein_conc_mg_ml)
    sample_ml = _sample_ml(sample_volume_ul)
    value_mU_per_mg = (
        system_mU_per_ml
        * (float(total_volume_ml) / sample_ml)
        * float(dilution_factor)
        / protein
    )

    warnings: list[str] = []
    delta_minus = float(blank_od) - float(sample_od)
    if delta_minus <= 0:
        warnings.append(
            f"样品 A412 不低于空白（ΔA = {delta_minus:+.4f}），活力为正但接近 0；"
            "建议复核孔位与 DTNB 前孵育时间"
        )
    protein_ug = protein * sample_ml * 1000.0
    if not 1.0 <= protein_ug <= 100.0:
        warnings.append(
            f"取样蛋白量 {protein_ug:.1f} µg 不在说明书建议的 1–100 µg"
            "（S0059 p.1）；建议调整上样体积"
        )
    return AssayResult(value=value_mU_per_mg / 1000.0, unit="U/mg 蛋白", warnings=tuple(warnings))


# --------------------------------------------------------------------------- #
# CAT：A520 → 残余 H2O2 µmol → 消耗 → units/mg 蛋白
# --------------------------------------------------------------------------- #
def cat_activity(
    blank_od: float,
    sample_od: float,
    *,
    k: float,
    b: float,
    reaction_min: float,
    sample_volume_ul: float,
    protein_conc_mg_ml: float,
    dilution_factor: float = 250.0,
) -> AssayResult:
    """过氧化氢酶活力（units/mg 蛋白），A520 显色法（不是 240 nm 紫外法）。

    〔原文·S0051 p.3〕``残余 H2O2 µmol = (A520 − b) / k``；
    ``消耗 µmol = 空白残余 − 样品残余``；
    ``活力 = 消耗 µmol × 稀释倍数 / (反应分钟数 × 样品体积(ml) × 蛋白浓度)``。
    ``k`` / ``b`` **每次实测**（说明书示例 y = 70.281x + 0.06），故是输入不是常量；
    稀释倍数 250 是说明书直接给的常数（用户 2026-12-07 拍板：可改）。
    """
    if float(k) == 0:
        raise ValueError("CAT 标准曲线斜率 k 不能为 0（每次实验需实测 k/b）")
    if reaction_min <= 0:
        raise ValueError(f"CAT 反应时间必须为正数（min）：{reaction_min}")

    residual_blank = (float(blank_od) - float(b)) / float(k)
    residual_sample = (float(sample_od) - float(b)) / float(k)
    consumed = residual_blank - residual_sample
    protein = _require_protein(protein_conc_mg_ml)
    sample_ml = _sample_ml(sample_volume_ul)
    value = (
        consumed
        * float(dilution_factor)
        / (float(reaction_min) * sample_ml * protein)
    )

    warnings: list[str] = []
    if residual_blank <= 0:
        warnings.append(
            f"空白对照残余 H2O2 为 {residual_blank:.4f} µmol（≤0），k/b 可能标定有误"
        )
    elif consumed <= 0:
        warnings.append(
            f"样品残余 H2O2 不低于空白（消耗 {consumed:+.4f} µmol）；"
            "建议复核样品孔与空白孔是否放反"
        )
    else:
        ratio = consumed / residual_blank
        if not 0.30 <= ratio <= 0.50:
            warnings.append(
                f"H2O2 消耗 {ratio * 100:.1f}% 不在说明书建议的 30–50%"
                "（S0051 p.2）；建议调整样品量或反应时间后重测"
            )
    return AssayResult(value=value, unit="units/mg 蛋白", warnings=tuple(warnings))


# --------------------------------------------------------------------------- #
# MDA：标准曲线 → µM → µmol/mg 蛋白
# --------------------------------------------------------------------------- #
def mda_concentration(
    standard_points: Sequence[float],
    standard_od: Sequence[float],
    sample_od: float,
    *,
    protein_conc_mg_ml: float,
    dilution_factor: float = 1.0,
    sample_volume_ul: float = 100.0,
    blank_od: float | None = None,
) -> AssayResult:
    """MDA 含量（µmol/mg 蛋白）。

    〔原文·S0131 p.3〕标准点 1/2/5/10/20/50 µM（可扩 100/150/200），532 nm
    （450 参比），无固定系数——标准曲线反推 µM。
    〔原文·S0131 p.3〕单位可用 `µmol/mg蛋白`，但 **µM→µmol/mg 的换算代数原文
    没写**。

    〔口径依用户 2026-12-07 拍板，非说明书原文〕按 GPx 同款结构：
    µM(=µmol/L) × 取样体积(ml) = 样品中 µmol；×稀释倍数；÷(蛋白浓度 × 取样体积)
    = µmol/mg 蛋白。
    """
    fit = fit_standard_curve(standard_points, standard_od)
    adjusted_od = _adjusted(sample_od, blank_od)
    conc_uM = fit.invert(adjusted_od)
    protein = _require_protein(protein_conc_mg_ml)
    sample_ml = _sample_ml(sample_volume_ul)
    # µM = µmol/L = nmol/ml；× ml = nmol；/1000 = µmol。
    umol_in_sample = conc_uM * sample_ml / 1000.0
    protein_mg = protein * sample_ml
    value = umol_in_sample * float(dilution_factor) / protein_mg

    warnings: list[str] = []
    if conc_uM > 50.0:
        warnings.append(
            f"样品 MDA 浓度 {conc_uM:.1f} µM 超过标准曲线顶 50 µM"
            "（S0131 p.3，可扩至 200 µM）；结果为外推值，建议稀释后重测或扩展标准点"
        )
    if conc_uM < 1.0:
        warnings.append(
            f"样品 MDA 浓度 {conc_uM:.2f} µM 低于最低标准点 1 µM"
            "（S0131 p.3）；建议减少稀释后重测"
        )
    return AssayResult(value=value, unit="µmol/mg 蛋白", warnings=tuple(warnings))


__all__ = [
    "AssayResult",
    "LineFit",
    "fit_standard_curve",
    "bca_concentration",
    "sod_activity",
    "gpx_activity",
    "cat_activity",
    "mda_concentration",
]
