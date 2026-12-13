"""qPCR 准备阶段（纯函数）：RNA 测量记录、RNA 稀释、引物工作液、Master Mix。

口径依据（本模块只读、不在代码里重述）：

- 湿实验参数来自《转录组测序后 qPCR 验证说明书 v2.0》（b-445 survey）：
  RNA 500 ng 进 10 µl gDNA 清除体系，其中 RNA 体积 + DEPC 水 = 8 µl
  （另 2 µl 是 10X Buffer 1 µl + gDNA EZeraser 1 µl）；RNA 要求
  50–140 ng/µl、A260/A280 ≈ 2.0、A260/A230 2.0–2.2。
- qPCR 20 µl = SYBR Mix 10 µl + 正/反向引物各 0.6 µl + cDNA 2 µl + ddH2O 6.8 µl。
  **cDNA 逐孔单独加、不稀释，不属于 Master Mix**。
- D-27：所需 / 额外损耗 / 合计三栏，overage 固定 +2 孔。

稀释一律调用 ``core.calculators.solution.calculate_dilution``，本模块不另写
浓度 × 体积的独立稀释公式。``solution.py`` 的质量浓度单位表没有 ``ng/µl``，而
``1 ng/µl = 1 µg/ml``（数值不变），所以调用时统一换成 ``ug/ml``。

无 I/O、无全局状态；非法输入抛中文 ``ValueError``。记录对象只做序列化与自洽校验，
落盘位置（项目文件 / ``assets/``）由适配层决定。
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any, Optional

from core.calculators.solution import calculate_dilution

PREP_CALC_VERSION = "qpcr-prep-1.0"

#: 目标浓度默认 100 ng/µl（用户 2026-12-05 拍板，可配置）。
DEFAULT_RNA_TARGET_CONC_NG_UL = 100.0
#: 每个 gDNA 清除体系投入 500 ng RNA（protocol）。
DEFAULT_RNA_TARGET_AMOUNT_NG = 500.0
#: gDNA 清除体系总体积 10 µl；RNA 体积 + 水 = 8 µl。
GDNA_SYSTEM_VOLUME_UL = 10.0
GDNA_RNA_WATER_UL = 8.0
#: 「等于或接近目标浓度」的相对容差（5%）：容得下手测偏差与移液误差。
RNA_CONC_REL_TOL = 0.05

#: A260/A280 ≈2.0 的实现区间（±0.1）；A260/A230 按 protocol 2.0–2.2。
A260_280_RANGE = (1.9, 2.1)
A260_230_RANGE = (2.0, 2.2)

#: 记录来源闭集。
RNA_SOURCES = ("手打", "AI", "照片")

#: 引物：100 µM 储存液 → 10 µM 工作液；每孔正/反向各 0.6 µl。
DEFAULT_PRIMER_STOCK_UM = 100.0
DEFAULT_PRIMER_WORKING_UM = 10.0
DEFAULT_PRIMER_WORKING_VOLUME_UL = 100.0
PRIMER_PER_WELL_UL = 0.6
#: 移液下限：用户实际用的是 0.2–2 µL 移液枪，低于 0.2 µL 无法准确吸取。
MIN_PIPETTABLE_UL = 0.2
QPCR_REACTION_VOLUME_UL = 20.0

#: qPCR 每孔体积（protocol）。
SYBR_MIX_PER_WELL_UL = 10.0
PRIMER_FWD_PER_WELL_UL = 0.6
PRIMER_REV_PER_WELL_UL = 0.6
WATER_PER_WELL_UL = 6.8
CDNA_PER_WELL_UL = 2.0
#: D-27 工程余量：Master Mix 按 +2 孔备。
DEFAULT_MASTER_MIX_OVERAGE_WELLS = 2

#: ``solution.py`` 里等值的质量浓度单位（1 ng/µl = 1 µg/ml）。
_RNA_CONC_UNIT_FOR_SOLUTION = "ug/ml"

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _number(value: float) -> float:
    """去掉浮点尾差（JSON number，不产生字符串）。"""
    return round(float(value), 12)


def _positive(value: Any, name: str) -> float:
    numeric = float(value)
    if not math.isfinite(numeric) or numeric <= 0:
        raise ValueError("%s 必须大于 0" % name)
    return numeric


def _warn(code: str, message: str, details: Optional[dict[str, Any]] = None) -> dict:
    return {"code": code, "message": message, "details": details or {}}


# --------------------------------------------------------------------------- #
# RNA 测量记录
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class RnaMeasurement:
    """一次 RNA 浓度 / 纯度测量。

    ``photo`` 是 ``{"path": <项目内相对路径>, "sha256": <可选>}``；绝对路径不进记录
    （02 §6 跨机路径约束），照片本体由适配层写进项目 ``assets/``。
    """

    sample_id: str
    concentration_ng_ul: float
    measured_date: str
    source: str = "手打"
    a260_280: Optional[float] = None
    a260_230: Optional[float] = None
    photo: Optional[dict[str, Any]] = None
    notes: Optional[str] = None
    created_at: Optional[str] = None

    def __post_init__(self) -> None:
        if not isinstance(self.sample_id, str) or not self.sample_id.strip():
            raise ValueError("样本标识不能为空")
        object.__setattr__(self, "concentration_ng_ul", _positive(self.concentration_ng_ul, "RNA 浓度"))
        if not isinstance(self.measured_date, str) or not _DATE_RE.match(self.measured_date):
            raise ValueError("测量日期必须是 YYYY-MM-DD")
        if self.source not in RNA_SOURCES:
            raise ValueError("来源必须是 %s 之一" % " / ".join(RNA_SOURCES))
        for key in ("a260_280", "a260_230"):
            value = getattr(self, key)
            if value is not None:
                object.__setattr__(self, key, _positive(value, key))
        if self.photo is not None:
            if not isinstance(self.photo, dict) or not str(self.photo.get("path") or "").strip():
                raise ValueError("照片附件至少需要项目内相对路径 path")

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "sample_id": self.sample_id,
            "concentration_ng_ul": _number(self.concentration_ng_ul),
            "measured_date": self.measured_date,
            "source": self.source,
        }
        if self.a260_280 is not None:
            out["a260_280"] = _number(self.a260_280)
        if self.a260_230 is not None:
            out["a260_230"] = _number(self.a260_230)
        if self.photo is not None:
            out["photo"] = dict(self.photo)
        if self.notes is not None:
            out["notes"] = self.notes
        if self.created_at is not None:
            out["created_at"] = self.created_at
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RnaMeasurement":
        return cls(
            sample_id=data.get("sample_id"),
            concentration_ng_ul=data.get("concentration_ng_ul"),
            measured_date=data.get("measured_date"),
            source=data.get("source", "手打"),
            a260_280=data.get("a260_280"),
            a260_230=data.get("a260_230"),
            photo=data.get("photo"),
            notes=data.get("notes"),
            created_at=data.get("created_at"),
        )


def rna_qc_warnings(
    a260_280: Optional[float] = None,
    a260_230: Optional[float] = None,
) -> list[dict]:
    """A260/A280 与 A260/A230 只给警告，不阻断（protocol 区间见模块常量）。"""
    warnings: list[dict] = []
    if a260_280 is not None:
        low, high = A260_280_RANGE
        if not (low <= float(a260_280) <= high):
            warnings.append(
                _warn(
                    "W_RNA_A260_280",
                    "A260/A280 = %g，期望 ≈2.0（%g–%g）" % (float(a260_280), low, high),
                    {"value": float(a260_280), "expected": [low, high]},
                )
            )
    if a260_230 is not None:
        low, high = A260_230_RANGE
        if not (low <= float(a260_230) <= high):
            warnings.append(
                _warn(
                    "W_RNA_A260_230",
                    "A260/A230 = %g，期望 %g–%g" % (float(a260_230), low, high),
                    {"value": float(a260_230), "expected": [low, high]},
                )
            )
    return warnings


# --------------------------------------------------------------------------- #
# RNA 稀释到固定浓度
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class RnaDilutionPlan:
    """把实测 RNA 稀释 / 取液到gDNA 清除体系（默认 500 ng / 100 ng/µl）。

    ``mode``：

    - ``pre_dilute``：实测浓度高于目标，先一步稀释到目标浓度再取；
    - ``direct``：等于或接近目标，直接按目标量取液；
    - ``low``：低于目标，按可用体积取满（不超过 RNA+水 的 8 µl），可能不足 500 ng。
    """

    group: str
    mode: str
    measured_conc_ng_ul: float
    target_conc_ng_ul: float
    target_amount_ng: float
    take_volume_ul: float
    water_volume_ul: float
    achieved_ng: float
    pre_dilution: Optional[dict[str, Any]]
    warnings: tuple[dict, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": "qpcr-rna-dilution",
            "calc_version": PREP_CALC_VERSION,
            "group": self.group,
            "mode": self.mode,
            "measured_conc_ng_ul": _number(self.measured_conc_ng_ul),
            "target_conc_ng_ul": _number(self.target_conc_ng_ul),
            "target_amount_ng": _number(self.target_amount_ng),
            "system": {
                "total_volume_ul": _number(GDNA_SYSTEM_VOLUME_UL),
                "rna_plus_water_ul": _number(GDNA_RNA_WATER_UL),
            },
            "take_volume_ul": _number(self.take_volume_ul),
            "water_volume_ul": _number(self.water_volume_ul),
            "achieved_ng": _number(self.achieved_ng),
            "pre_dilution": self.pre_dilution,
            "warnings": [dict(item) for item in self.warnings],
        }


def plan_rna_dilution(
    concentration_ng_ul: float,
    *,
    group: str = "",
    target_conc_ng_ul: float = DEFAULT_RNA_TARGET_CONC_NG_UL,
    target_amount_ng: float = DEFAULT_RNA_TARGET_AMOUNT_NG,
    a260_280: Optional[float] = None,
    a260_230: Optional[float] = None,
) -> RnaDilutionPlan:
    """RNA 稀释 / 取液计划；三种浓度情形都返回数据对象，不抛异常（除输入非法）。"""
    conc = _positive(concentration_ng_ul, "RNA 浓度")
    target = _positive(target_conc_ng_ul, "目标浓度")
    amount = _positive(target_amount_ng, "目标 RNA 量")

    warnings = rna_qc_warnings(a260_280, a260_230)
    system = GDNA_RNA_WATER_UL

    # 体系边界：目标量 ÷ 目标浓度 就是取液体积，必须先能塞进 RNA+水 的 8 µl。
    # 协议外配置（如 500 ng / 50 ng/µl = 10 µl，或 1000 ng / 100 ng/µl）在这里
    # 直接报错，不静默钳制到 8 µl——否则调用方会以为达到了目标量，配液指令还会
    # 出现负的补水量。
    required_volume = amount / target
    if required_volume > system + 1e-9:
        raise ValueError(
            "需要 %g µl，超过 gDNA 清除体系可用的 %g µl；请降低目标量或提高目标浓度"
            % (required_volume, system)
        )

    upper = target * (1.0 + RNA_CONC_REL_TOL)
    lower = target * (1.0 - RNA_CONC_REL_TOL)

    pre_dilution: Optional[dict[str, Any]] = None
    if conc > upper:
        # 一步稀释到目标浓度；目标体积取「所需 RNA 体积」，避免多余工作液。
        working_volume = amount / target
        dilution = calculate_dilution(
            conc,
            _RNA_CONC_UNIT_FOR_SOLUTION,
            target,
            _RNA_CONC_UNIT_FOR_SOLUTION,
            working_volume,
            "ul",
        )
        stock_ul = dilution.stock_volume[0]
        diluent_ul = dilution.diluent_volume[0]
        pre_dilution = {
            "final_concentration_ng_ul": _number(target),
            "stock_take_ul": _number(stock_ul),
            "diluent_ul": _number(diluent_ul),
            "final_volume_ul": _number(working_volume),
            "dilution_factor": _number(working_volume / stock_ul) if stock_ul else None,
            "note": "先按此表稀释成工作液，再从工作液取液",
        }
        take = working_volume
        water = system - take
        achieved = take * target
        mode = "pre_dilute"
    elif conc >= lower:
        take = amount / conc
        if take <= system:
            water = system - take
            achieved = take * conc
            mode = "direct"
        else:
            take = system
            water = 0.0
            achieved = take * conc
            mode = "low"
            warnings.append(
                _warn(
                    "W_RNA_INSUFFICIENT",
                    "RNA 不足 %g ng：实测 %g ng/µl，最多取 %g µl = %g ng"
                    % (amount, conc, system, achieved),
                    {
                        "target_amount_ng": _number(amount),
                        "measured_conc_ng_ul": _number(conc),
                        "max_take_ul": _number(system),
                        "achieved_ng": _number(achieved),
                    },
                )
            )
    else:
        needed = amount / conc
        take = min(needed, system)
        water = system - take
        achieved = take * conc
        mode = "low"
        if achieved + 1e-9 < amount:
            warnings.append(
                _warn(
                    "W_RNA_INSUFFICIENT",
                    "RNA 不足 %g ng：实测 %g ng/µl，最多取 %g µl = %g ng；"
                    "建议浓缩或增加 RNA 投入"
                    % (amount, conc, system, achieved),
                    {
                        "target_amount_ng": _number(amount),
                        "measured_conc_ng_ul": _number(conc),
                        "max_take_ul": _number(system),
                        "achieved_ng": _number(achieved),
                    },
                )
            )
        else:
            warnings.append(
                _warn(
                    "W_RNA_LOW_CONC",
                    "实测浓度 %g ng/µl 低于目标 %g ng/µl，未先稀释，直接取 %g µl"
                    % (conc, target, take),
                    {
                        "measured_conc_ng_ul": _number(conc),
                        "target_conc_ng_ul": _number(target),
                        "take_volume_ul": _number(take),
                    },
                )
            )

    # 任何分支都不许输出负补水量或超过 8 µl 的取液量（防协议外组合漏网）。
    if take > system + 1e-9 or water < -1e-9:
        raise ValueError(
            "计算得到的取液量 %g µl / 补水量 %g µl 超出 gDNA 清除体系可用的 %g µl；"
            "请降低目标量或提高目标浓度" % (take, water, system)
        )

    return RnaDilutionPlan(
        group=str(group or ""),
        mode=mode,
        measured_conc_ng_ul=conc,
        target_conc_ng_ul=target,
        target_amount_ng=amount,
        take_volume_ul=take,
        water_volume_ul=water,
        achieved_ng=achieved,
        pre_dilution=pre_dilution,
        warnings=tuple(warnings),
    )


# --------------------------------------------------------------------------- #
# 引物工作液
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class PrimerDilutionPlan:
    stock_um: float
    working_um: float
    final_volume_ul: float
    take_volume_ul: float
    diluent_volume_ul: float
    dilution_factor: float
    per_well_ul: float
    reaction_conc_um: float
    wells: Optional[int] = None
    overage_wells: int = 0
    auto_volume_ul: Optional[float] = None
    volume_source: str = "default"
    warnings: tuple[dict, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": "qpcr-primer-dilution",
            "calc_version": PREP_CALC_VERSION,
            "stock_um": _number(self.stock_um),
            "working_um": _number(self.working_um),
            "final_volume_ul": _number(self.final_volume_ul),
            "take_volume_ul": _number(self.take_volume_ul),
            "diluent_volume_ul": _number(self.diluent_volume_ul),
            "dilution_factor": _number(self.dilution_factor),
            "per_well_ul": _number(self.per_well_ul),
            "reaction_conc_um": _number(self.reaction_conc_um),
            "wells": self.wells,
            "overage_wells": self.overage_wells,
            "auto_volume_ul": (
                None if self.auto_volume_ul is None else _number(self.auto_volume_ul)
            ),
            "volume_source": self.volume_source,
            "min_pipettable_ul": _number(MIN_PIPETTABLE_UL),
            "warnings": [dict(item) for item in self.warnings],
        }


def plan_primer_dilution(
    stock_um: float = DEFAULT_PRIMER_STOCK_UM,
    working_um: float = DEFAULT_PRIMER_WORKING_UM,
    final_volume_ul: Optional[float] = None,
    *,
    wells: Optional[int] = None,
) -> PrimerDilutionPlan:
    """100 µM 储存液 → 10 µM 工作液；一步稀释，复用 ``calculate_dilution``。

    ``final_volume_ul`` 为 ``None`` 时按需自动定体积：给定 ``wells`` 用
    ``PRIMER_PER_WELL_UL × (wells + DEFAULT_MASTER_MIX_OVERAGE_WELLS)``；
    没给 ``wells`` 保持旧默认 100 µL（CLI 与旧调用不受影响）。显式传入
    ``final_volume_ul`` 以传入值为准。无论哪种来源，终体积都要满足
    「取储存液 ≥ ``MIN_PIPETTABLE_UL``」，不够就抬到下限并给一条 warning。
    """
    stock = _positive(stock_um, "储存液浓度")
    working = _positive(working_um, "工作液浓度")

    auto_volume: Optional[float] = None
    if wells is not None:
        if isinstance(wells, bool) or not isinstance(wells, int) or wells <= 0:
            raise ValueError("孔数必须是正整数")
        auto_volume = PRIMER_PER_WELL_UL * (
            wells + DEFAULT_MASTER_MIX_OVERAGE_WELLS
        )

    if final_volume_ul is not None:
        requested = _positive(final_volume_ul, "工作液体积")
        volume_source = "manual"
    elif auto_volume is not None:
        requested = auto_volume
        volume_source = "auto"
    else:
        requested = DEFAULT_PRIMER_WORKING_VOLUME_UL
        volume_source = "default"

    warnings: list[dict] = []
    # 取储存液的体积 = 终体积 ÷ 稀释倍数，所以下限按稀释倍数折算到终体积。
    min_volume = MIN_PIPETTABLE_UL * (stock / working)
    volume = requested
    if volume < min_volume - 1e-9:
        volume = min_volume
        warnings.append(
            _warn(
                "W_PRIMER_MIN_VOLUME",
                "按需量 %g µL 低于移液下限，已抬到 %g µL"
                % (_number(requested), _number(volume)),
                {
                    "requested_ul": _number(requested),
                    "final_volume_ul": _number(volume),
                    "min_pipettable_ul": _number(MIN_PIPETTABLE_UL),
                },
            )
        )

    try:
        dilution = calculate_dilution(stock, "uM", working, "uM", volume, "ul")
    except ValueError as exc:
        raise ValueError(str(exc)) from None
    take = dilution.stock_volume[0]
    return PrimerDilutionPlan(
        stock_um=stock,
        working_um=working,
        final_volume_ul=volume,
        take_volume_ul=take,
        diluent_volume_ul=dilution.diluent_volume[0],
        dilution_factor=(volume / take) if take else 0.0,
        per_well_ul=PRIMER_PER_WELL_UL,
        reaction_conc_um=(PRIMER_PER_WELL_UL * working) / QPCR_REACTION_VOLUME_UL,
        wells=wells,
        overage_wells=DEFAULT_MASTER_MIX_OVERAGE_WELLS if wells is not None else 0,
        auto_volume_ul=auto_volume,
        volume_source=volume_source,
        warnings=tuple(warnings),
    )


# --------------------------------------------------------------------------- #
# Master Mix（D-27 三栏；cDNA 逐孔单加）
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class MixComponent:
    name: str
    per_well_ul: float
    required_ul: float
    loss_ul: float
    total_ul: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "per_well_ul": _number(self.per_well_ul),
            "required_ul": _number(self.required_ul),
            "loss_ul": _number(self.loss_ul),
            "total_ul": _number(self.total_ul),
        }


@dataclass(frozen=True)
class MasterMixPlan:
    wells: int
    overage_wells: int
    total_wells: int
    reaction_volume_ul: float
    components: tuple[MixComponent, ...]
    master_mix_total: MixComponent
    cdna_total_ul: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": "qpcr-master-mix",
            "calc_version": PREP_CALC_VERSION,
            "columns": ["所需", "额外损耗", "合计"],
            "wells": self.wells,
            "overage_wells": self.overage_wells,
            "total_wells": self.total_wells,
            "reaction_volume_ul": _number(self.reaction_volume_ul),
            "components": [item.to_dict() for item in self.components],
            "master_mix_total": self.master_mix_total.to_dict(),
            "per_well_components": [
                {
                    "name": "cDNA 模板",
                    "per_well_ul": _number(CDNA_PER_WELL_UL),
                    "wells": self.wells,
                    "total_ul": _number(self.cdna_total_ul),
                    "in_master_mix": False,
                    "note": "逐孔单独加，不稀释；不计入 Master Mix 总量",
                }
            ],
            "warnings": [],
        }


def _mix_component(name: str, per_well: float, wells: int, overage: int) -> MixComponent:
    required = per_well * wells
    loss = per_well * overage
    return MixComponent(
        name=name,
        per_well_ul=per_well,
        required_ul=required,
        loss_ul=loss,
        total_ul=required + loss,
    )


def plan_master_mix(
    wells: int,
    *,
    overage_wells: int = DEFAULT_MASTER_MIX_OVERAGE_WELLS,
) -> MasterMixPlan:
    """按孔数 + overage 计算 Master Mix 三栏；cDNA 单列、不进总量。"""
    if isinstance(wells, bool) or not isinstance(wells, int) or wells <= 0:
        raise ValueError("孔数必须是正整数")
    if (
        isinstance(overage_wells, bool)
        or not isinstance(overage_wells, int)
        or overage_wells < 0
    ):
        raise ValueError("overage 必须是非负整数")

    components = (
        _mix_component("SYBR Mix", SYBR_MIX_PER_WELL_UL, wells, overage_wells),
        _mix_component("正向引物", PRIMER_FWD_PER_WELL_UL, wells, overage_wells),
        _mix_component("反向引物", PRIMER_REV_PER_WELL_UL, wells, overage_wells),
        _mix_component("ddH2O", WATER_PER_WELL_UL, wells, overage_wells),
    )
    total = MixComponent(
        name="Master Mix 合计",
        per_well_ul=sum(item.per_well_ul for item in components),
        required_ul=sum(item.required_ul for item in components),
        loss_ul=sum(item.loss_ul for item in components),
        total_ul=sum(item.total_ul for item in components),
    )
    return MasterMixPlan(
        wells=wells,
        overage_wells=overage_wells,
        total_wells=wells + overage_wells,
        reaction_volume_ul=QPCR_REACTION_VOLUME_UL,
        components=components,
        master_mix_total=total,
        cdna_total_ul=CDNA_PER_WELL_UL * wells,
    )


__all__ = [
    "A260_230_RANGE",
    "A260_280_RANGE",
    "CDNA_PER_WELL_UL",
    "DEFAULT_MASTER_MIX_OVERAGE_WELLS",
    "DEFAULT_PRIMER_STOCK_UM",
    "DEFAULT_PRIMER_WORKING_UM",
    "DEFAULT_PRIMER_WORKING_VOLUME_UL",
    "DEFAULT_RNA_TARGET_AMOUNT_NG",
    "DEFAULT_RNA_TARGET_CONC_NG_UL",
    "GDNA_RNA_WATER_UL",
    "GDNA_SYSTEM_VOLUME_UL",
    "MasterMixPlan",
    "MIN_PIPETTABLE_UL",
    "MixComponent",
    "PREP_CALC_VERSION",
    "PRIMER_PER_WELL_UL",
    "PrimerDilutionPlan",
    "QPCR_REACTION_VOLUME_UL",
    "RNA_CONC_REL_TOL",
    "RNA_SOURCES",
    "RnaDilutionPlan",
    "RnaMeasurement",
    "plan_master_mix",
    "plan_primer_dilution",
    "plan_rna_dilution",
    "rna_qc_warnings",
]
