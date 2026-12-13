"""溶液配制 / 浓度换算 / 稀释（纯函数）。

口径按 ``docs/architecture/10_计算器口径.md`` §6：基线取 web 版
``SolutionCalculator``（``project/Count/solution_calculator_web/app.py:93-352``，
D-02 / b-304 已核三份实现一致）。该文件在仓库之外、不 import，逻辑按原样移植；
``estimate_koc`` / ``sediment_to_pore_water`` 不搬（10 §9 推断 4）。

无 I/O、不产生字符串；``steps`` 文案留给格式化层。
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

MOLAR_TO_BASE = {"M": 1.0, "mM": 1e-3, "uM": 1e-6, "nM": 1e-9, "pM": 1e-12}
MOLAR_FROM_BASE = {"M": 1.0, "mM": 1e3, "uM": 1e6, "nM": 1e9, "pM": 1e12}
MOLAR_UNITS = ("M", "mM", "uM", "nM", "pM")
PCT_UNITS = ("w/v%", "wt%", "vol%")

# b-404：质量浓度（g/L 为中枢）。CLI / GUI 的「mg/ml」「mg/L」等直接走这里；
# 1 mg/mL = 1 g/L，w/v% = 10 g/L。
MASS_CONC_TO_G_PER_L = {
    "g/l": 1.0,
    "mg/ml": 1.0,
    "mg/l": 1e-3,
    "ug/ml": 1e-3,
    "ug/l": 1e-6,
    "ng/ml": 1e-6,
    "ng/l": 1e-9,
}
MASS_CONC_UNITS = tuple(MASS_CONC_TO_G_PER_L)

# b-404：体积摩尔浓度的常用写法归一到短符号（mmol/l → mM）。
# 键是 lower + μ→u 后的字面串。
_CONC_UNIT_ALIASES = {
    "m": "M",
    "mol/l": "M",
    "mm": "mM",
    "mmol/l": "mM",
    "um": "uM",
    "umol/l": "uM",
    "nm": "nM",
    "nmol/l": "nM",
    "pm": "pM",
    "pmol/l": "pM",
}

# b-404 第三轮：多步稀释里「填了目标浓度」只作为校验值。相对误差 ≤1% 视为一致，
# 容一点手填舍入（如 0.033 对 1/30），又能拦住单位 / 倍数错误（至少差 10 倍）。
DILUTION_TARGET_REL_TOL = 1e-2

VOLUME_TO_L = {"l": 1.0, "ml": 1e-3, "ul": 1e-6, "nl": 1e-9, "pl": 1e-12}
VOLUME_TO_ML = {k: v * 1000 for k, v in VOLUME_TO_L.items()}
_DISPLAY_VOLUME = {"L": "l", "mL": "ml", "uL": "ul", "μL": "ul", "nL": "nl", "pL": "pl"}
_REVERSE_VOLUME = {v: k for k, v in _DISPLAY_VOLUME.items()}

IGNORE_SOLUTE_VOLUME_BELOW = 1e-6

KNOWN_CONC_UNITS = set(MOLAR_UNITS) | set(PCT_UNITS) | set(MASS_CONC_UNITS)


def normalize_conc_unit(unit: str) -> str:
    """把浓度单位写法归一到短符号；未知单位原样返回，由调用方报错。

    ``mol/l → M``、``mmol/l → mM``、``μmol/l → uM``；质量浓度统一小写；
    百分比保持原样（``w/v%`` / ``wt%`` / ``vol%``）。
    """
    raw = str(unit or "").strip()
    low = raw.lower().replace("μ", "u").replace("µ", "u")
    if low in _CONC_UNIT_ALIASES:
        return _CONC_UNIT_ALIASES[low]
    if low in MASS_CONC_TO_G_PER_L:
        return low
    if low in PCT_UNITS:
        return low
    return raw


def _require_known_unit(unit: str, original: str) -> str:
    if unit not in KNOWN_CONC_UNITS:
        raise ValueError("未知浓度单位: %s" % original)
    return unit


@dataclass(frozen=True)
class SolutionInput:
    """母液配制输入（10 §7.2）。

    溶剂 / 助溶剂只是**标签 + 体积占比**，不引入宿主对象：

    - ``solvent_name`` / ``solvent_source``：溶剂显示名与来源
      （``"water"`` 内置 Water、``"entity"`` 化合物库、``"manual"`` 手填）。
    - ``cosolvent_name`` / ``cosolvent_source`` / ``cosolvent_pct``：助溶剂与
      其**占终体积的百分比**（0–100，不是占剩余体积的百分比）。
    """

    target_conc: float
    conc_unit: str
    target_vol: float
    vol_unit: str
    solvent_density: float | None = None
    solute_density: float | None = None
    solute_mw: float | None = None
    solute_state: str = "solid"
    purity_pct: float = 100.0
    solvent_name: str | None = None
    solvent_source: str | None = None
    cosolvent_name: str | None = None
    cosolvent_source: str | None = None
    cosolvent_pct: float | None = None


@dataclass(frozen=True)
class SolutionResult:
    """母液配制结果；(值, 单位) 或 None。

    ``solvent_volume`` 是**补足体积**：目标体积 − 溶质体积 − 助溶剂体积。
    ``cosolvent_volume`` 只在给了 ``cosolvent_pct`` 时才有值。
    """

    solute_mass: tuple[float, str] | None
    solute_volume: tuple[float, str] | None
    solvent_volume: tuple[float, str]
    purity_pct: float
    solute_state: str
    cosolvent_volume: tuple[float, str] | None = None


@dataclass(frozen=True)
class DilutionResult:
    """稀释结果（10 §6.2）。"""

    stock_volume: tuple[float, str]
    diluent_volume: tuple[float, str]
    purity_pct: float


@dataclass(frozen=True)
class DilutionStepResult:
    """连续稀释中的一步：从上一份溶液取液、加稀释剂、定容。"""

    ratio: float
    stock_volume: tuple[float, str]
    diluent_volume: tuple[float, str]
    final_volume: tuple[float, str]
    cumulative_factor: float


@dataclass(frozen=True)
class DilutionSeriesResult:
    """连续多步稀释结果；每步最终体积都等于目标体积（单步口径的逐步沿用）。"""

    steps: tuple[DilutionStepResult, ...]
    cumulative_factor: float
    final_concentration: tuple[float, str]
    purity_pct: float


_STEP_RE = re.compile(r"^\s*1\s*[:：]\s*(\S+)\s*$")


def parse_dilution_steps(value: str | None) -> tuple[float, ...] | None:
    """解析 ``"1:10,1:100"`` → ``(10.0, 100.0)``；None / 空串返回 None（单步）。

    只接受 ``1:N``（N > 1，可带小数），半角/全角逗号与冒号均可；
    非法写法抛中文 ``ValueError``，由出口层翻成错误对象。
    """
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    parts = [part.strip() for part in text.replace("，", ",").split(",")]
    ratios: list[float] = []
    for index, part in enumerate(parts, start=1):
        if not part:
            raise ValueError("稀释序列第 %d 步为空，格式应为 1:N（如 1:10,1:100）" % index)
        match = _STEP_RE.match(part)
        if not match:
            raise ValueError(
                "稀释序列格式应为 1:N，用逗号分隔（第 %d 步收到「%s」，如 1:10,1:100）"
                % (index, part)
            )
        raw = match.group(1)
        try:
            ratio = float(raw)
        except ValueError:
            raise ValueError("稀释倍数不是有效数字（第 %d 步「%s」）" % (index, part)) from None
        if not math.isfinite(ratio) or ratio <= 1:
            raise ValueError("稀释倍数必须大于 1（第 %d 步「%s」）" % (index, part))
        ratios.append(ratio)
    return tuple(ratios)


def _coerce_steps(steps) -> tuple[float, ...]:
    """把字符串或数字序列统一成 ``tuple[float, ...]``。"""
    if steps is None:
        raise ValueError("稀释序列不能为空")
    if isinstance(steps, str):
        parsed = parse_dilution_steps(steps)
        if not parsed:
            raise ValueError("稀释序列不能为空")
        return parsed
    ratios: list[float] = []
    for index, raw in enumerate(steps, start=1):
        try:
            ratio = float(raw)
        except (TypeError, ValueError):
            raise ValueError("稀释倍数不是有效数字（第 %d 步「%s」）" % (index, raw)) from None
        if not math.isfinite(ratio) or ratio <= 1:
            raise ValueError("稀释倍数必须大于 1（第 %d 步「%s」）" % (index, raw))
        ratios.append(ratio)
    if not ratios:
        raise ValueError("稀释序列不能为空")
    return tuple(ratios)


def _vol_key(unit: str) -> str:
    key = _DISPLAY_VOLUME.get(unit, unit.lower())
    if key not in VOLUME_TO_L:
        raise ValueError("未知体积单位: %s" % unit)
    return key


def _display_volume(unit: str) -> str:
    return _REVERSE_VOLUME[_vol_key(unit)]


def _positive(value, name) -> float:
    if value is None:
        raise ValueError("%s 为必填项" % name)
    v = float(value)
    if v <= 0:
        raise ValueError("%s 必须大于 0" % name)
    return v


def prepare_solution(inp: SolutionInput) -> SolutionResult:
    """计算母液配制所需的溶质质量/体积与溶剂体积。"""
    conc = _positive(inp.target_conc, "目标浓度")
    target_vol = _positive(inp.target_vol, "目标体积")
    purity_factor = float(inp.purity_pct) / 100.0
    if purity_factor <= 0:
        raise ValueError("纯度必须大于 0%")
    if purity_factor > 1:
        raise ValueError("纯度必须在 0–100% 之间")

    vol_key = _vol_key(inp.vol_unit)
    volume_l = target_vol * VOLUME_TO_L[vol_key]
    volume_ml = target_vol * VOLUME_TO_ML[vol_key]

    state = inp.solute_state
    if state not in ("solid", "liquid"):
        raise ValueError("溶质状态必须是 solid 或 liquid")

    original_unit = inp.conc_unit
    conc_unit = _require_known_unit(normalize_conc_unit(original_unit), original_unit)

    solute_mass = None
    solute_mass_unit = "g"
    solute_volume = None

    def _liquid_from_base_mass(base_mass):
        """base_mass（g）→ (溶质体积 mL, 实际称量质量 g)。"""
        if not inp.solute_density or inp.solute_density <= 0:
            raise ValueError("液体溶质需提供有效密度（>0 g/mL）")
        return base_mass / (inp.solute_density * purity_factor), base_mass / purity_factor

    def _assign_liquid(base_mass):
        volume_ml, mass = _liquid_from_base_mass(base_mass)
        return volume_ml / VOLUME_TO_ML[vol_key], mass

    if conc_unit == "w/v%":
        base_mass = (conc / 100) * volume_ml
        if state == "solid":
            solute_mass = base_mass / purity_factor
        else:
            solute_volume, solute_mass = _assign_liquid(base_mass)

    elif conc_unit == "wt%":
        solvent_density = inp.solvent_density if inp.solvent_density else 1.0
        solution_mass = volume_ml * solvent_density
        base_mass = (conc / 100) * solution_mass
        if state == "solid":
            solute_mass = base_mass / purity_factor
        else:
            solute_volume, solute_mass = _assign_liquid(base_mass)

    elif conc_unit == "vol%":
        if state != "liquid":
            raise ValueError("vol% 浓度仅适用于液体溶质")
        if not inp.solute_density or inp.solute_density <= 0:
            raise ValueError("液体溶质需提供有效密度（>0 g/mL）")
        base_volume = (conc / 100) * target_vol
        solute_volume = base_volume / purity_factor
        solute_vol_ml = solute_volume * VOLUME_TO_ML[vol_key]
        solute_mass = solute_vol_ml * inp.solute_density / purity_factor

    elif conc_unit in MASS_CONC_UNITS:
        # 质量浓度：conc × (g/L 系数) × 体积 L = 溶质质量 g
        base_mass = conc * MASS_CONC_TO_G_PER_L[conc_unit] * volume_l
        if state == "solid":
            solute_mass = base_mass / purity_factor
        else:
            solute_volume, solute_mass = _assign_liquid(base_mass)

    elif conc_unit in MOLAR_UNITS:
        if not inp.solute_mw or inp.solute_mw <= 0:
            raise ValueError("摩尔浓度需提供有效摩尔质量（>0 g/mol）")
        moles = conc * MOLAR_TO_BASE[conc_unit] * volume_l
        base_mass = moles * inp.solute_mw
        if state == "solid":
            solute_mass = base_mass / purity_factor
        else:
            solute_volume, solute_mass = _assign_liquid(base_mass)

    else:
        raise ValueError("未知浓度单位: %s" % original_unit)

    if solute_mass is not None:
        if solute_mass < 1e-3:
            solute_mass *= 1e6
            solute_mass_unit = "μg"
        elif solute_mass < 1:
            solute_mass *= 1e3
            solute_mass_unit = "mg"

    # 助溶剂：占比是**占终体积**的百分比（用户口径），不是占剩余体积。
    cosolvent_volume = None
    cosolvent_pct = inp.cosolvent_pct
    if inp.cosolvent_name and cosolvent_pct is None:
        raise ValueError("助溶剂需填写占终体积百分比")
    if cosolvent_pct is not None:
        pct = float(cosolvent_pct)
        if not math.isfinite(pct) or pct < 0 or pct > 100:
            raise ValueError("助溶剂占终体积百分比必须在 0–100 之间")
        if pct > 0 and not (inp.cosolvent_name or "").strip():
            raise ValueError("助溶剂占比大于 0 时需选择助溶剂")
        cosolvent_volume = target_vol * pct / 100.0

    solvent_volume = target_vol
    if solute_volume and solute_volume > IGNORE_SOLUTE_VOLUME_BELOW:
        solvent_volume -= solute_volume
    if cosolvent_volume:
        solvent_volume -= cosolvent_volume
    if solvent_volume < 0:
        if solvent_volume > -1e-9:
            solvent_volume = 0.0  # 浮点尾差，不是真的超体积
        elif cosolvent_volume:
            raise ValueError("溶质体积与助溶剂体积之和超过目标体积，请检查参数")
        else:
            raise ValueError("溶质体积超过目标体积，请检查参数")

    unit = _display_volume(inp.vol_unit)
    return SolutionResult(
        solute_mass=(solute_mass, solute_mass_unit) if solute_mass is not None else None,
        solute_volume=(solute_volume, unit) if solute_volume is not None else None,
        solvent_volume=(solvent_volume, unit),
        purity_pct=float(inp.purity_pct),
        solute_state=state,
        cosolvent_volume=(
            (cosolvent_volume, unit) if cosolvent_volume is not None else None
        ),
    )


# ---------------------------------------------------------------- 浓度换算
def _molar_to_molar(value, from_unit, to_unit):
    return value * MOLAR_TO_BASE[from_unit] * MOLAR_FROM_BASE[to_unit]


def _molar_to_wv(value, from_unit, solute_mw):
    if not solute_mw or solute_mw <= 0:
        raise ValueError("摩尔浓度转换为 w/v% 需提供有效摩尔质量（>0 g/mol）")
    return value * MOLAR_TO_BASE[from_unit] * solute_mw * 0.1


def _wv_to_molar(wv_value, to_unit, solute_mw):
    if not solute_mw or solute_mw <= 0:
        raise ValueError("w/v% 转换为摩尔浓度需提供有效摩尔质量（>0 g/mol）")
    return (wv_value / solute_mw) * 10 * MOLAR_FROM_BASE[to_unit]


def _wv_from_unit(value, unit, solute_density):
    """任意单位 → w/v%（质量浓度先折成 g/L）。"""
    if unit == "w/v%":
        return value
    if unit == "vol%":
        if not solute_density or solute_density <= 0:
            raise ValueError("vol% 转换为 w/v% 需提供有效溶质密度（>0 g/mL）")
        return value * solute_density
    if unit in MASS_CONC_TO_G_PER_L:
        return value * MASS_CONC_TO_G_PER_L[unit] / 10.0
    raise ValueError("未知的初始百分比单位: %s" % unit)


def _unit_from_wv(wv_value, unit, solute_density):
    """w/v% → 任意单位（质量浓度由 g/L 还原）。"""
    if unit == "w/v%":
        return wv_value
    if unit == "vol%":
        if not solute_density or solute_density <= 0:
            raise ValueError("w/v% 转换为 vol% 需提供有效溶质密度（>0 g/mL）")
        return wv_value / solute_density
    if unit in MASS_CONC_TO_G_PER_L:
        return wv_value * 10.0 / MASS_CONC_TO_G_PER_L[unit]
    raise ValueError("未知的目标百分比单位: %s" % unit)


def convert_concentration(value, from_unit, to_unit, *, solute_density=None, solute_mw=None):
    """以 w/v% 为中枢的浓度单位换算（10 §6.2）。

    支持摩尔单位（M / mM / uM / nM / pM 及 mmol/l 等写法）、百分比
    （w/v% / wt% / vol%）与质量浓度（g/l / mg/ml / mg/l / ug/ml / ug/l / ng/ml / ng/l）。
    质量↔物质的量需 ``solute_mw``；vol% 参与换算需 ``solute_density``。
    """
    if value is None:
        raise ValueError("浓度值不能为空")
    numeric = float(value)
    if numeric < 0:
        raise ValueError("浓度值不能为负")
    original_from, original_to = from_unit, to_unit
    from_unit = _require_known_unit(normalize_conc_unit(from_unit), original_from)
    to_unit = _require_known_unit(normalize_conc_unit(to_unit), original_to)

    if solute_density is not None and solute_density <= 0:
        raise ValueError("溶质密度必须大于 0")
    if solute_mw is not None and solute_mw <= 0:
        raise ValueError("溶质摩尔质量必须大于 0")

    from_molar = from_unit in MOLAR_UNITS
    to_molar = to_unit in MOLAR_UNITS
    if from_molar and to_molar:
        return _molar_to_molar(numeric, from_unit, to_unit)
    if not from_molar and not to_molar:
        wv = _wv_from_unit(numeric, from_unit, solute_density)
        return _unit_from_wv(wv, to_unit, solute_density)
    if from_molar and not to_molar:
        wv = _molar_to_wv(numeric, from_unit, solute_mw)
        return _unit_from_wv(wv, to_unit, solute_density)
    wv = _wv_from_unit(numeric, from_unit, solute_density)
    return _wv_to_molar(wv, to_unit, solute_mw)


# ---------------------------------------------------------------- 稀释
def _normalized_dilution_values(
    stock_conc, stock_unit, target_conc, target_unit, purity_pct, solute_mw, solute_density
):
    """校验浓度/纯度，并把母液浓度换到目标单位。

    返回 ``(stock_value, target_value, purity_factor)``；不做「母液必须高于目标」的判断，
    单步与多步各自的调用方按需判断。
    """
    original_stock, original_target = stock_unit, target_unit
    stock_unit = _require_known_unit(normalize_conc_unit(stock_unit), original_stock)
    target_unit = _require_known_unit(normalize_conc_unit(target_unit), original_target)

    stock_value = float(stock_conc)
    target_value = float(target_conc)
    if stock_value <= 0:
        raise ValueError("原液浓度必须大于 0")
    if target_value <= 0:
        raise ValueError("目标浓度必须大于 0")
    if stock_unit != target_unit:
        stock_value = convert_concentration(
            stock_value,
            stock_unit,
            target_unit,
            solute_mw=solute_mw,
            solute_density=solute_density,
        )

    purity_factor = float(purity_pct) / 100.0
    if purity_factor <= 0:
        raise ValueError("纯度必须大于 0%")
    if purity_factor > 1:
        raise ValueError("纯度必须在 0–100% 之间")
    return stock_value, target_value, purity_factor


def _has_value(value) -> bool:
    """``None`` / 空串视为「没填」；0 是填了值（由调用方按 >0 校验）。"""
    return value is not None and str(value).strip() != ""


def _format_number(value: float) -> str:
    """数值写成易读短串（去掉多余小数零），只用于错误说明。"""
    return "%.6g" % float(value)


def _series_context(stock_conc, stock_unit, target_unit, purity_pct,
                    solute_mw, solute_density):
    """多步稀释的上下文：归一单位、校验母液/纯度、把母液浓度换到输出单位。

    与 :func:`_normalized_dilution_values` 的差别是**目标浓度不参与**：
    多步模式的目标浓度只作校验值，输出单位缺省取母液单位。
    返回 ``(stock_value, out_unit, purity_factor)``。
    """
    original_stock = stock_unit
    stock_unit = _require_known_unit(normalize_conc_unit(stock_unit), original_stock)
    if _has_value(target_unit):
        out_unit = _require_known_unit(normalize_conc_unit(target_unit), target_unit)
    else:
        out_unit = stock_unit

    stock_value = float(stock_conc)
    if stock_value <= 0:
        raise ValueError("原液浓度必须大于 0")
    purity_factor = float(purity_pct) / 100.0
    if purity_factor <= 0:
        raise ValueError("纯度必须大于 0%")
    if purity_factor > 1:
        raise ValueError("纯度必须在 0–100% 之间")
    if stock_unit != out_unit:
        stock_value = convert_concentration(
            stock_value,
            stock_unit,
            out_unit,
            solute_mw=solute_mw,
            solute_density=solute_density,
        )
    return stock_value, out_unit, purity_factor


def calculate_dilution(stock_conc, stock_unit, target_conc, target_unit,
                       target_vol, vol_unit, purity_pct=100.0, *,
                       solute_mw=None, solute_density=None) -> DilutionResult:
    """从原液配制目标浓度溶液（10 §6.2）。

    两个浓度单位可以不同（如原液 ``mg/ml``、目标 ``mM``）；跨量纲时按
    ``convert_concentration`` 换算，需 ``solute_mw``（质量↔物质的量）或
    ``solute_density``（vol%）。
    """
    if float(target_vol) <= 0:
        raise ValueError("目标体积必须大于 0")
    stock_value, target_value, purity_factor = _normalized_dilution_values(
        stock_conc,
        stock_unit,
        target_conc,
        target_unit,
        purity_pct,
        solute_mw,
        solute_density,
    )
    if stock_value <= target_value:
        raise ValueError("原液浓度必须高于目标浓度才能进行稀释")

    volume_l = float(target_vol) * VOLUME_TO_L[_vol_key(vol_unit)]
    stock_volume = (target_value * volume_l) / stock_value / VOLUME_TO_L[_vol_key(vol_unit)]

    adjusted = stock_volume / purity_factor
    diluent = float(target_vol) - adjusted
    if diluent < 0:
        raise ValueError("计算得到的稀释剂体积为负数，请检查输入参数")

    unit = _display_volume(vol_unit)
    return DilutionResult(
        stock_volume=(adjusted, unit),
        diluent_volume=(diluent, unit),
        purity_pct=float(purity_pct),
    )


def calculate_dilution_series(stock_conc, stock_unit, target_conc, target_unit, steps,
                              target_vol, vol_unit, purity_pct=100.0, *,
                              solute_mw=None, solute_density=None) -> DilutionSeriesResult:
    """连续多步稀释：``steps`` 是 ``1:N`` 序列（字符串或 N 的序列）。

    口径沿用 :func:`calculate_dilution`：**每一步的最终体积都等于 ``target_vol``**。
    第 i 步从第 i-1 步的溶液取 ``target_vol / N``，加稀释剂补足到 ``target_vol``；
    母液纯度只折算第一步的取液量（后续步骤取的是已配好的溶液）。
    ``cumulative_factor`` 是各步 N 的连乘；``final_concentration`` 是按目标浓度单位
    表达的终浓度（母液浓度 ÷ 累计倍数）。

    ``target_conc`` 在多步模式下**可选**（b-404 第三轮）：传 None / 空串时完全由序列
    推导；传了则只作**校验值**——与推导终浓度换算到同一单位后比较，相对误差超过
    :data:`DILUTION_TARGET_REL_TOL` 抛中文 ``ValueError``。``target_unit`` 省略时
    终浓度按母液单位表达。
    """
    if float(target_vol) <= 0:
        raise ValueError("目标体积必须大于 0")
    ratios = _coerce_steps(steps)
    stock_value, out_unit, purity_factor = _series_context(
        stock_conc, stock_unit, target_unit, purity_pct, solute_mw, solute_density
    )

    volume = float(target_vol)
    unit = _display_volume(vol_unit)
    cumulative = 1.0
    computed: list[DilutionStepResult] = []
    for index, ratio in enumerate(ratios):
        take = volume / ratio
        if index == 0:
            take /= purity_factor
        diluent = volume - take
        if diluent < 0:
            raise ValueError(
                "第 %d 步计算得到的稀释剂体积为负数，请检查稀释倍数或纯度" % (index + 1)
            )
        cumulative *= ratio
        computed.append(
            DilutionStepResult(
                ratio=ratio,
                stock_volume=(take, unit),
                diluent_volume=(diluent, unit),
                final_volume=(volume, unit),
                cumulative_factor=cumulative,
            )
        )

    derived = stock_value / cumulative
    if _has_value(target_conc):
        given = float(target_conc)
        if not math.isfinite(given) or given <= 0:
            raise ValueError("目标浓度必须大于 0")
        deviation = abs(derived - given) / derived
        if deviation > DILUTION_TARGET_REL_TOL:
            factor = max(derived, given) / min(derived, given)
            raise ValueError(
                "稀释序列推导的终浓度是 %s %s，与填写的目标浓度 %s %s 不一致"
                "（相差约 %s 倍）"
                % (
                    _format_number(derived),
                    out_unit,
                    _format_number(given),
                    out_unit,
                    _format_number(factor),
                )
            )

    return DilutionSeriesResult(
        steps=tuple(computed),
        cumulative_factor=cumulative,
        final_concentration=(derived, out_unit),
        purity_pct=float(purity_pct),
    )
