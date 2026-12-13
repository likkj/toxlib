"""检测孔数与裂解材料计算（纯函数）。

口径依据 ``docs/architecture/10_计算器口径.md`` 与 ``reference/count/count.py``（D-02 基线）。
无 I/O、无全局状态、不产生字符串；非法输入抛 ``ValueError``，由出口层翻译。

要点：
- 通用孔数式 ``(units + c) * tche + 2``，c 见 10 §2；
- 损耗与所需分列（D-27）：``required_*`` / ``loss_*`` / ``total_*``；
- 每管上清 80 μL、``folds = ceil(demand/80)``（D-26）；
- 取整层次按 10 §5：DTNB 总量 ceil、BCA A/B 各自 ceil，其余不逐孔取整。

P3a 起 assay 的数值口径不再写在本文件里：每个检测项是一个**自包含描述符**
（``core.calculators.assays.<key>`` 里构造、导入即 ``register_assay``）。
本文件只按描述符驱动计算；同名常量导出改为从注册表派生，供既有测试与调用方使用。
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from core.design.assay_registry import AssaySpec, get_assay, registered_assays

CALC_VERSION = "1.4.0"  # b-406 第二轮：孔数单一来源（C_WELLS 由 WELL_ROLE_SPLIT 派生，CAT 统一按 6 对照孔）

# D-26 / count.py:18-19
LYSATE_PER_TUBE = 80          # 每管裂解后可得上清（μL），固定
LYSIS_BUFFER_PER_TUBE = 100   # 每管加入裂解液（μL），固定
LOSS_WELLS = 2                # 每个检测固定的工程损耗孔


def _countable_keys() -> tuple[str, ...]:
    """当前注册的「可计数」assay 键，按注册顺序（= 规范顺序）。"""
    return tuple(
        key for key in registered_assays() if get_assay(key).capabilities.countable
    )


# 以下常量是注册表的**快照**（注册发生在 ``core.calculators.assays`` 导入时）。
# ``compute_count`` 不依赖快照，而是每次按注册表动态取——这样运行期新注册的检测项
# 也能立即参与计算；快照只为既有 import 面保留。
ALL_ASSAYS = _countable_keys()

# 每个检测孔从裂解上清中吸取的体积（μL）
SAMPLE_PER_WELL = {key: get_assay(key).sample_ul_per_well for key in ALL_ASSAYS}

# b-406：每个技术重复的对照孔分解（标准曲线孔, 背景空白孔）。
# **这是「孔数」的唯一来源**：C_WELLS / C_WELLS_NO_CURVE 由它求和派生，
# 孔位角色与 DetectionUsage 的 reaction/total_wells 都从这里算，不再各算各的。
WELL_ROLE_SPLIT = {key: tuple(get_assay(key).curve_wells) for key in ALL_ASSAYS}
WELL_ROLE_SPLIT_NO_CURVE = {
    key: tuple(get_assay(key).no_curve_wells) for key in ALL_ASSAYS
}

# 10 §2：每个技术重复配套的对照/标准孔数——由上面的角色分解求和，单一口径。
C_WELLS = {assay: sum(split) for assay, split in WELL_ROLE_SPLIT.items()}
C_WELLS_NO_CURVE = {
    assay: sum(split) for assay, split in WELL_ROLE_SPLIT_NO_CURVE.items()
}

# 实验设计里「对照 / 空白」组的角色名（其余视为处理组）。
CONTROL_GROUP_ROLES = ("control", "blank", "vehicle", "negative", "对照", "空白")

# b-392：说明书里有、但没有明确逐孔公式的试剂。只进静态目录（按说明书补足），
# 不参与计算；名字来自各 assay 描述符的 ``catalog_only``，和 adapters/ui/reagent_catalog.json
# 逐字对得上。
CATALOG_ONLY_REAGENTS = tuple(
    line.name for key in ALL_ASSAYS for line in get_assay(key).catalog_only
)
# b-392：裂解相关试剂（量由管数派生，不是逐孔试剂）。不是 assay 数据，留在本文件。
LYSIS_REAGENT_NAMES = (
    "Western及IP细胞裂解液",
    "PMSF（蛋白酶磷酸酶抑制剂混合物）",
)


@dataclass(frozen=True)
class CountInput:
    """一次材料用量计算的输入（与 ``reference/count/count.py`` 入参同构）。

    ``treatnum`` 是唯一必填业务输入；``units = treatnum × bio_repeats`` 是内部派生量，
    不作为输入暴露（b-384 修回原版口径）。``samplenum`` 同样是纯派生量，不再提供覆盖入口。
    """

    assay: tuple[str, ...] = ("BCA",)
    treatnum: int = 1
    bio_repeats: int = 3
    tche: int = 3
    worms_per_tube: int = 5
    include_standard_curve: bool = True
    samples_per_well: Mapping[str, float] | None = None
    # b-406：可选的设计组信息（core 的 port）。每项至少含 ``role`` 与 ``n``；
    # GUI 传实验设计的组，CLI 单跑一个 assay 时不传 → 孔位只给三类数、不按设计细分。
    design_groups: tuple[Mapping[str, Any], ...] | None = None


@dataclass(frozen=True)
class ReagentNeed:
    """单个试剂的所需 / 损耗 / 合计（D-27 三栏）。

    ``measure`` 标明计量口径（b-392）：``per_well`` 每孔用量、``per_tube``
    每个反应管用量、``fixed`` 固定配制量（不乘孔数）。
    """

    name: str
    per_well_ul: float | None
    required_ul: float
    loss_ul: float
    total_ul: float
    measure: str = "per_well"


@dataclass(frozen=True)
class WellRoles:
    """b-406：单个检测的孔位角色分解（标准 / 背景空白 / 处理 / 损耗）。

    ``treatment_wells`` 含实验设计里的空白对照组所占的孔——那是待测样本之一；
    ``background_blank_wells`` 只指试剂盒说明书为扣背景设的空白孔，两者不同。
    ``design_control_wells`` 是 ``treatment_wells`` 里属于设计对照组的子集，
    没有设计信息时为 0 且 ``design_included=False``。
    """

    standard_wells: int
    background_blank_wells: int
    treatment_wells: int
    loss_wells: int
    total_wells: int
    design_control_wells: int = 0
    design_included: bool = False


@dataclass(frozen=True)
class DetectionUsage:
    """单个检测的孔数与试剂用量。"""

    assay: str
    c_wells: int
    reaction_wells: int
    loss_wells: int
    total_wells: int
    sample_ul_per_well: float
    primary_reagent: str
    required_reagent_ul: float
    loss_reagent_ul: float
    total_reagent_ul: float
    reagents: tuple[ReagentNeed, ...]
    roles: WellRoles | None = None


@dataclass(frozen=True)
class CountResult:
    """计算结果：裂解计划 + 每检测明细。"""

    treatnum: int
    units: int
    samplenum: int
    tche: int
    bio_repeats: int
    assay: tuple[str, ...]
    detections: dict[str, DetectionUsage]
    # 裂解与虫数（按每个实验单元）
    demand_ul: float
    folds: int
    tubes: int
    worms_per_unit: int
    total_tubes: int
    total_worms: int
    lysis_buffer_total_ul: float
    # 额外损耗（D-27）
    loss_wells_ul: float
    loss_sod_blank_ul: float
    total_loss_ul: float
    total_demand_ul: float
    calc_version: str = CALC_VERSION
    include_standard_curve: bool = True
    # b-406：设计组输入的回显；未传设计时为 None。
    design_units: int | None = None
    design_control_units: int | None = None
    design_group_count: int | None = None
    design_matches_units: bool | None = None


def folds_for_demand(demand_ul: float) -> int:
    """``ceil(demand / 80)``；demand 非正时报错。"""
    if demand_ul <= 0:
        raise ValueError("裂解上清需求必须为正数")
    return int(math.ceil(demand_ul / LYSATE_PER_TUBE))


def _ceil_volume(value: float) -> int:
    """总量层向上取整，先消掉浮点尾差（10 §5）。"""
    return int(math.ceil(round(value, 9)))


def _pos_int(name: str, value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} 必须是整数")
    if value <= 0:
        raise ValueError(f"{name} 必须为正数")
    return value


def _reagent_need(name, per_well, c_wells, units, tche, ceil_total, measure="per_well"):
    reaction_wells = (units + c_wells) * tche
    total_wells = reaction_wells + LOSS_WELLS
    if ceil_total:
        required = _ceil_volume(per_well * reaction_wells)
        total = _ceil_volume(per_well * total_wells)
        loss = total - required
    else:
        required = float(per_well * reaction_wells)
        loss = float(per_well * LOSS_WELLS)
        total = float(per_well * total_wells)
    return ReagentNeed(name, per_well, required, loss, total, measure)


def _fixed_need(name, volume_ul):
    """固定配制量：不随孔数变化，所需=合计=固定体积，损耗 0。"""
    total = float(volume_ul)
    return ReagentNeed(name, None, total, 0.0, total, "fixed")


def _extra_amount(line, units, tche):
    """按附加量项累加线性量（SOD：10·units·tche + 60·tche）。"""
    extra = 0.0
    for term in line.extra_terms:
        if term.basis == "unit_tche":
            extra += term.ul * units * tche
        elif term.basis == "tche":
            extra += term.ul * tche
        else:
            raise ValueError(f"{line.name}: 未知附加量项 basis {term.basis!r}")
    return extra


def _detection(
    assay,
    units,
    tche,
    include_standard_curve,
    design_control_units=0,
    design_included=False,
):
    spec: AssaySpec = get_assay(assay)
    # b-406 第二轮：孔数只从角色分解这一处算。standard/blank 之和就是该指标
    # 每技术重复的对照孔数 c，reaction/total_wells 与 WellRoles 共用同一次计算。
    split = spec.curve_wells if include_standard_curve else spec.no_curve_wells
    standard_per_tech, blank_per_tech = split[0], split[1]
    c_wells = standard_per_tech + blank_per_tech
    reaction_wells = (units + c_wells) * tche
    total_wells = reaction_wells + LOSS_WELLS

    reagents = []
    primary = None
    for line in spec.reagents:
        if line.only_if_standard_curve and not include_standard_curve:
            continue
        if line.derived_from is not None:
            # 派生行：父试剂每孔量 × 孔数，乘比例后各自在总量层 ceil。
            parent = next(
                (item for item in reagents if item.name == line.derived_from), None
            )
            if parent is None or parent.per_well_ul is None:
                raise ValueError(
                    f"{assay}: 派生行 {line.name!r} 找不到父试剂 {line.derived_from!r}"
                )
            base_required = parent.per_well_ul * reaction_wells
            base_total = parent.per_well_ul * total_wells
            required = _ceil_volume(base_required * line.ratio_num / line.ratio_den)
            total = _ceil_volume(base_total * line.ratio_num / line.ratio_den)
            reagents.append(
                ReagentNeed(line.name, None, required, total - required, total, line.measure)
            )
            continue
        if line.fixed_ul is not None:
            reagents.append(_fixed_need(line.name, line.fixed_ul))
            continue
        c_for_reagent = c_wells if line.c == "c" else line.c
        need = _reagent_need(
            line.name,
            line.per_well_ul,
            c_for_reagent,
            units,
            tche,
            line.ceil_total,
            line.measure,
        )
        if line.extra_terms:
            extra = _extra_amount(line, units, tche)
            # 附加量同时加到 required/total，loss 不变（SOD 缓冲液补足）。
            need = ReagentNeed(
                need.name,
                need.per_well_ul,
                need.required_ul + extra,
                need.loss_ul,
                need.total_ul + extra,
                need.measure,
            )
        reagents.append(need)
        if line.is_primary:
            primary = need

    if primary is None and reagents:
        primary = reagents[0]

    roles = WellRoles(
        standard_wells=standard_per_tech * tche,
        background_blank_wells=blank_per_tech * tche,
        treatment_wells=units * tche,
        loss_wells=LOSS_WELLS,
        total_wells=total_wells,
        design_control_wells=design_control_units * tche if design_included else 0,
        design_included=design_included,
    )

    return DetectionUsage(
        assay=assay,
        c_wells=c_wells,
        reaction_wells=reaction_wells,
        loss_wells=LOSS_WELLS,
        total_wells=total_wells,
        sample_ul_per_well=spec.sample_ul_per_well,
        primary_reagent=primary.name if primary is not None else "",
        required_reagent_ul=primary.required_ul if primary is not None else 0.0,
        loss_reagent_ul=primary.loss_ul if primary is not None else 0.0,
        total_reagent_ul=primary.total_ul if primary is not None else 0.0,
        reagents=tuple(reagents),
        roles=roles,
    )


def compute_count(inp: CountInput) -> CountResult:
    """计算材料用量；无 I/O，纯函数。

    ``units = treatnum × bio_repeats`` 与 ``samplenum = units × tche`` 都在这里派生，
    调用方不再输入实验单元数（b-384）。
    """
    treatnum = _pos_int("treatnum", inp.treatnum)
    bio_repeats = _pos_int("bio_repeats", inp.bio_repeats)
    tche = _pos_int("tche", inp.tche)
    worms_per_tube = _pos_int("worms_per_tube", inp.worms_per_tube)
    units = treatnum * bio_repeats

    countable = _countable_keys()
    if isinstance(inp.assay, str):
        raw_assay = [inp.assay]
    else:
        raw_assay = list(inp.assay)
    unknown = [a for a in raw_assay if a not in countable]
    if unknown:
        raise ValueError("未知检测指标: %s" % ", ".join(unknown))
    # 必测兜底（BCA）：由描述符的 ``always_counted`` 驱动，上游 purpose 的
    # required_assays 与它口径一致（b-387）。不再写死字面串。
    required_keys = tuple(a for a in countable if get_assay(a).always_counted)
    selected = set(raw_assay)
    selected.update(required_keys)
    assay = tuple(a for a in countable if a in selected)

    samples_per_well = {a: get_assay(a).sample_ul_per_well for a in countable}
    if inp.samples_per_well is not None:
        for key, value in inp.samples_per_well.items():
            if key not in countable:
                raise ValueError("未知上样量指标: %s" % key)
            if not isinstance(value, (int, float)) or value <= 0:
                raise ValueError("samples_per_well 必须为正数: %s" % key)
            samples_per_well[key] = value

    samplenum = units * tche

    # b-406：可选设计组（role, n）。只用来把「实验设计里的空白对照组」占的孔
    # 从处理孔里标出来；处理孔总数仍按 treatnum × bio_repeats。
    design_units: int | None = None
    design_control_units: int | None = None
    design_group_count: int | None = None
    design_matches: bool | None = None
    if inp.design_groups is not None:
        design_units = 0
        design_control_units = 0
        design_group_count = 0
        for group in inp.design_groups:
            if not isinstance(group, Mapping):
                raise ValueError("design_groups 的每一项必须是映射（至少含 role、n）")
            n = group.get("n")
            if isinstance(n, bool) or not isinstance(n, int) or n <= 0:
                raise ValueError("design_groups 的 n 必须是正整数")
            role = str(group.get("role") or "").strip().lower()
            design_units += n
            design_group_count += 1
            if role in CONTROL_GROUP_ROLES:
                design_control_units += n
        design_matches = design_units == units

    design_included = design_units is not None
    control_units = design_control_units or 0

    detections = {
        a: _detection(
            a,
            units,
            tche,
            inp.include_standard_curve,
            design_control_units=control_units,
            design_included=design_included,
        )
        for a in assay
    }

    # ---- 裂解需求（10 §3.2）：必测项（BCA）固定计入且只计一次，其余按选中检测 ----
    other_assays = [a for a in assay if a not in required_keys]
    required_demand = sum(samples_per_well[a] for a in required_keys if a in assay)
    demand = tche * (
        sum(samples_per_well[a] for a in other_assays) + required_demand
    )
    folds = folds_for_demand(demand)
    tubes = units * folds
    worms_per_unit = worms_per_tube * folds
    total_worms = worms_per_unit * units
    lysis_buffer_total = tubes * LYSIS_BUFFER_PER_TUBE

    # ---- 额外损耗（D-27）：+2 孔损耗 + 描述符声明的额外空白样品孔（SOD 空白3） ----
    loss_wells = LOSS_WELLS * sum(samples_per_well[a] for a in assay)
    loss_sod_blank = 0
    for a in assay:
        extra_wells = get_assay(a).extra_blank_sample_wells_per_unit
        if extra_wells:
            loss_sod_blank += units * tche * samples_per_well[a] * extra_wells
    total_loss = loss_wells + loss_sod_blank

    return CountResult(
        treatnum=treatnum,
        units=units,
        samplenum=samplenum,
        tche=tche,
        bio_repeats=bio_repeats,
        assay=assay,
        detections=detections,
        demand_ul=float(demand),
        folds=folds,
        tubes=tubes,
        worms_per_unit=worms_per_unit,
        total_tubes=tubes,
        total_worms=total_worms,
        lysis_buffer_total_ul=float(lysis_buffer_total),
        loss_wells_ul=float(loss_wells),
        loss_sod_blank_ul=float(loss_sod_blank),
        total_loss_ul=float(total_loss),
        total_demand_ul=float(demand + total_loss),
        include_standard_curve=bool(inp.include_standard_curve),
        design_units=design_units,
        design_control_units=design_control_units,
        design_group_count=design_group_count,
        design_matches_units=design_matches,
    )
