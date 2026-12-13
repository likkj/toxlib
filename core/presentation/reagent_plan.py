"""试剂计划的呈现结构（b-397 扩展位 ③：GUI / CLI 共用的唯一投影）。

只做「计算结果 → 可序列化结构」的投影，**不重算任何体积**。静态元数据
（kind / role / recipe / prepare_note / source）与「另需（按说明书补足）」目录项
一律来自各 assay 描述符（b-517）；调用方注入的 ``catalog`` 现在只剩不属于
注册表的裂解试剂。因此本模块不依赖 ``adapters/``，GUI（经 HTTP JSON）与 CLI
（``--format md``）消费的是同一份结构。

``build_reagent_plan(result, catalog, assay_order=...)`` 是唯一入口；原
``adapters/reagent_view.build_plan_payload`` 保留为加载目录后的薄包装。
"""

from __future__ import annotations

from typing import Any

from core.calculators import CountResult
from core.design.assay_registry import (
    AssaySpec,
    ReagentSpec,
    UnknownAssay,
    ensure_builtin_assays,
    get_assay,
    registered_assays,
)

#: 试剂结果区「名词解释」的术语码；GUI 与 CLI 共用同一份顺序。
GLOSSARY_CODES = (
    "glossary.unit",
    "glossary.treatnum",
    "glossary.bio_repeat",
    "glossary.tech_repeat",
    "glossary.unit_count",
    "glossary.folds",
    "glossary.supernatant",
    "glossary.loss_well",
    "glossary.working_solution",
    "glossary.reaction_well",
    "glossary.blank_well",
    "glossary.standard_curve",
    "glossary.sample_per_well",
    "glossary.total_tubes",
    "glossary.take_prepare",
)

#: 结果区的固定小节键（GUI 渲染顺序 / CLI 标题都从这里取）。
PLAN_SECTION_KEYS = ("overview", "detections", "lysate", "glossary", "why_bca_once")

def _spec(assay_name: str):
    """取描述符；未注册返回 ``None``（未知指标退化成中性投影而不是崩）。"""
    try:
        return get_assay(assay_name)
    except UnknownAssay:
        return None


def _standard_curve_only_pairs() -> set[tuple[str, str]]:
    """关标准曲线时要剔除的目录项 ``(assay, 试剂名)``。

    来源全在描述符里：试剂行（含 ``catalog_only``）上的
    ``only_if_standard_curve``，以及没有计算行、只能登记在描述符上的
    ``standard_curve_only_reagents``。动态读注册表，不存快照。
    """
    ensure_builtin_assays()
    pairs: set[tuple[str, str]] = set()
    for key in registered_assays():
        spec = get_assay(key)
        for line in (*spec.reagents, *spec.catalog_only):
            if line.only_if_standard_curve:
                pairs.add((key, line.name))
        for name in spec.standard_curve_only_reagents:
            pairs.add((key, name))
    return pairs

#: b-406：两种「空白」必须在同一处说清，避免把扣背景孔当成设计里的对照组。
BLANK_NOTE = (
    "两种空白不同：①「背景空白孔」是试剂盒说明书为消除背景差异设的空白孔，"
    "用于扣背景；②「实验设计里的空白对照组」是实验设计里建的对照/空白组，"
    "它占的孔算在处理孔里，是待测样本之一，不是扣背景孔。"
)


class ReagentMetadataMissing(LookupError):
    """描述符里找不到某条试剂的静态元数据（不再静默退化为默认值）。

    b-517：两份静态元数据（描述符 vs ``reagent_catalog.json``）合并为描述符一份后，
    「找不到元数据」必须在投影时报错——旧实现在 ``meta.get("kind", "take")`` 等
    默认值上静默退化，且不匹配的目录项会从「另需」列表里无声消失。
    """

    def __init__(self, assay: str, reagent: str, reason: str = "") -> None:
        self.assay = assay
        self.reagent = reagent
        detail = f"（{reason}）" if reason else ""
        super().__init__(
            f"检测指标 {assay!r} 的试剂 {reagent!r} 在描述符里缺少静态元数据{detail}；"
            "请在该 assay 描述符的 ReagentSpec 上写全 kind/role/recipe/prepare_note/source"
        )


def _descriptor_lines(spec: AssaySpec) -> dict[str, ReagentSpec]:
    """描述符里的全部试剂行（计算行 + 只进目录行）按名字索引。"""
    return {line.name: line for line in (*spec.reagents, *spec.catalog_only)}


def _require_line(spec: AssaySpec, name: str) -> ReagentSpec:
    """取描述符里的同名试剂行；缺失或元数据不全就抛 :class:`ReagentMetadataMissing`。"""
    line = _descriptor_lines(spec).get(name)
    if line is None:
        raise ReagentMetadataMissing(spec.key, name, "描述符里没有同名试剂行")
    if not line.recipe or not line.source:
        raise ReagentMetadataMissing(spec.key, name, "recipe 或 source 为空")
    return line


def _entry(reagent, line: ReagentSpec) -> dict[str, Any]:
    return {
        "name": reagent.name,
        "per_well_ul": reagent.per_well_ul,
        "required_ul": reagent.required_ul,
        "loss_ul": reagent.loss_ul,
        "total_ul": reagent.total_ul,
        "measure": getattr(reagent, "measure", "per_well"),
        "kind": line.kind,
        "role": line.role,
        "recipe": line.recipe,
        "prepare_note": line.prepare_note,
        "source": line.source,
    }


def _catalog_entry(meta: dict, total_ul: float, measure: str) -> dict[str, Any]:
    """裂解试剂的目录条目（catalog 只剩裂解试剂；元数据必须齐全）。"""
    for field in ("kind", "role", "recipe", "prepare_note", "source"):
        if field not in meta:
            raise ReagentMetadataMissing("裂解", meta.get("name", ""), f"缺少 {field}")
    return {
        "name": meta["name"],
        "per_well_ul": None,
        "required_ul": float(total_ul),
        "loss_ul": 0.0,
        "total_ul": float(total_ul),
        "measure": measure,
        "kind": meta["kind"],
        "role": meta["role"],
        "recipe": meta["recipe"],
        "prepare_note": meta["prepare_note"],
        "source": meta["source"],
    }


def build_reagent_plan(
    result: CountResult,
    catalog: dict[str, Any],
    assay_order: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """把 ``CountResult`` 投影成 GUI / CLI 共用的试剂计划数据。

    静态元数据（kind/role/recipe/prepare_note/source）来自各 assay 描述符；
    ``catalog`` 现在只剩不属于注册表的裂解试剂（见 ``reagent_catalog.json``）。
    """
    by_name: dict[str, dict] = {}
    for item in catalog.get("reagents", []):
        by_name.setdefault(item["name"], item)
    ensure_builtin_assays()
    standard_curve_only = _standard_curve_only_pairs()
    units = result.units
    tech = result.tche

    order = [a for a in (assay_order or result.assay) if a in result.detections]
    order += [a for a in result.assay if a not in order]
    # 置顶项由描述符的 ``pin_first`` 声明；按声明顺序保持稳定。
    pinned = [key for key in order if (spec := _spec(key)) and spec.pin_first]
    for key in reversed(pinned):
        order.remove(key)
        order.insert(0, key)

    detections: list[dict[str, Any]] = []
    for assay_name in order:
        item = result.detections[assay_name]
        spec_for_meta = get_assay(assay_name)  # 未注册会抛 UnknownAssay（显式报错）
        reagents: list[dict[str, Any]] = []
        seen: set[str] = set()
        for reagent in item.reagents:
            line = _require_line(spec_for_meta, reagent.name)
            seen.add(reagent.name)
            reagents.append(_entry(reagent, line))

        # 「另需（按说明书补足）」＝描述符的 catalog_only，不再读静态目录副本。
        extra: list[dict[str, Any]] = []
        for line in spec_for_meta.catalog_only:
            if line.name in seen:
                continue
            if (
                not result.include_standard_curve
                and (assay_name, line.name) in standard_curve_only
            ):
                # b-406：关标准曲线后，标准液/标准品稀释液/5 mM H2O2 不再需要。
                continue
            _require_line(spec_for_meta, line.name)
            extra.append(
                {
                    "name": line.name,
                    "kind": line.kind,
                    "role": line.role,
                    "measure": line.measure,
                    "recipe": line.recipe,
                    "prepare_note": line.prepare_note,
                    "source": line.source,
                    "note": "按说明书补足",
                }
            )

        primary = next(
            (entry for entry in reagents if entry["name"] == item.primary_reagent),
            None,
        )
        per_well = primary["per_well_ul"] if primary else None

        roles = item.roles
        well_roles = None
        if roles is not None:
            well_roles = {
                "standard_wells": roles.standard_wells,
                "background_blank_wells": roles.background_blank_wells,
                "treatment_wells": roles.treatment_wells,
                "loss_wells": roles.loss_wells,
                "total_wells": roles.total_wells,
                "standard_per_tech": roles.standard_wells // tech if tech else 0,
                "blank_per_tech": roles.background_blank_wells // tech if tech else 0,
                "design_control_wells": (
                    roles.design_control_wells if roles.design_included else None
                ),
                "design_included": roles.design_included,
            }

        hints: list[dict[str, str]] = []
        spec = _spec(assay_name)
        if (
            spec is not None
            and spec.standard_curve_hint is not None
            and result.include_standard_curve
        ):
            code, text = spec.standard_curve_hint
            hints.append({"code": code, "text": text})

        if spec is not None:
            basis_note = spec.well_role_basis_note
            if not result.include_standard_curve:
                basis_note = spec.well_role_basis_note_no_curve or basis_note
            basis = {"source": spec.well_role_basis_source, "note": basis_note}
        else:
            basis = {"source": "", "note": ""}

        detections.append(
            {
                "assay": item.assay,
                "c_wells": item.c_wells,
                "reaction_wells": item.reaction_wells,
                "loss_wells": item.loss_wells,
                "total_wells": item.total_wells,
                "sample_ul_per_well": item.sample_ul_per_well,
                "primary_reagent": item.primary_reagent,
                "required_reagent_ul": item.required_reagent_ul,
                "loss_reagent_ul": item.loss_reagent_ul,
                "total_reagent_ul": item.total_reagent_ul,
                "reagents": reagents,
                "extra_reagents": extra,
                "sample_ul_per_unit": item.sample_ul_per_well * tech,
                "sample_total_ul": item.sample_ul_per_well * tech * units,
                "well_roles": well_roles,
                "well_roles_basis": basis,
                "hints": hints,
                "block_summary": {
                    # b-406 第二轮：孔数直接引用 DetectionUsage（core 一处算），
                    # 不再从主工作液体积反推，避免同一指标出现两个总孔数。
                    "reaction_wells": item.reaction_wells,
                    "loss_wells": item.loss_wells,
                    "total_wells": item.total_wells,
                    "standard_wells": (
                        roles.standard_wells + roles.background_blank_wells
                        if roles is not None
                        else item.c_wells * tech
                    ),
                    "per_well_ul": per_well,
                    "total_reagent_ul": primary["total_ul"] if primary else item.total_reagent_ul,
                },
                "meta": {
                    "title": spec_for_meta.title,
                    "purpose": spec_for_meta.description,
                },
            }
        )

    breakdown = []
    for assay_name in order:
        per_unit_ul = result.detections[assay_name].sample_ul_per_well * tech
        spec = _spec(assay_name)
        note = ""
        if spec is not None and spec.breakdown_note:
            # 原实现用 %d（截断浮点），这里保持同样的整数口径。
            note = spec.breakdown_note.format(per_unit_ul=int(per_unit_ul))
        breakdown.append(
            {
                "assay": assay_name,
                "sample_ul_per_well": result.detections[assay_name].sample_ul_per_well,
                "per_unit_ul": per_unit_ul,
                "total_ul": result.detections[assay_name].sample_ul_per_well * tech * units,
                "note": note,
            }
        )

    lysis_names = (
        "Western及IP细胞裂解液",
        "PMSF（蛋白酶磷酸酶抑制剂混合物）",
    )
    for name in lysis_names:
        if name not in by_name:
            raise ReagentMetadataMissing(
                "裂解", name, "reagent_catalog.json 里没有该条目"
            )
    lysis_meta = by_name[lysis_names[0]]
    pmsf_meta = by_name[lysis_names[1]]
    lysis_buffer = float(result.lysis_buffer_total_ul)
    lysis_reagents = [
        _catalog_entry(lysis_meta, lysis_buffer, "per_tube"),
        _catalog_entry(pmsf_meta, lysis_buffer / 50, "per_tube"),
    ]

    lysis = {
        "demand_ul": result.demand_ul,
        "folds": result.folds,
        "tubes": result.tubes,
        "worms_per_unit": result.worms_per_unit,
        "total_tubes": result.total_tubes,
        "total_worms": result.total_worms,
        "lysis_buffer_total_ul": result.lysis_buffer_total_ul,
    }
    lysate = {
        "per_unit_ul": result.demand_ul,
        "total_ul": result.demand_ul * units,
        "loss_per_unit_ul": result.loss_wells_ul,
        "loss_total_ul": result.loss_wells_ul * units,
        "sod_blank_total_ul": result.loss_sod_blank_ul,
        "folds": result.folds,
        "tubes": result.tubes,
        "units": units,
        "tech_repeats": tech,
        "lysis_buffer_total_ul": result.lysis_buffer_total_ul,
        "breakdown": breakdown,
        "lysis_reagents": lysis_reagents,
    }

    return {
        "assay": list(result.assay),
        "treatnum": result.treatnum,
        "units": result.units,
        "tche": result.tche,
        "bio_repeats": result.bio_repeats,
        "detections": detections,
        "lysis": lysis,
        "loss": {
            "loss_wells_ul": result.loss_wells_ul,
            "loss_sod_blank_ul": result.loss_sod_blank_ul,
            "total_loss_ul": result.total_loss_ul,
        },
        # 顶层双量纲（b-392 拍板）：每单元与全实验各给一个，界面/CLI 不得再把
        # total_demand_ul 当总量展示——它是单元需求+单元孔损耗+全实验 SOD 空白3 的混算值。
        "lysate_per_unit_ul": result.demand_ul,
        "lysate_total_ul": result.demand_ul * units,
        "lysate_loss_per_unit_ul": result.loss_wells_ul,
        "lysate_loss_total_ul": result.loss_wells_ul * units,
        "sod_blank_total_ul": result.loss_sod_blank_ul,
        "folds": result.folds,
        "tubes": result.tubes,
        "lysis_buffer_total_ul": result.lysis_buffer_total_ul,
        "lysate": lysate,
        # b-406：不再把混算值命名为 total_demand_ul（容易被当总量）。
        "mixed_diagnostic": result.total_demand_ul,
        "mixed_diagnostic_note": (
            "混算值（单元需求 + 单元孔损耗 + 全实验 SOD 空白3），不是总量；"
            "总量请用 lysate_total_ul"
        ),
        "include_standard_curve": bool(result.include_standard_curve),
        "design": {
            "included": result.design_units is not None,
            "units": result.design_units,
            "control_units": result.design_control_units,
            "group_count": result.design_group_count,
            "matches_units": result.design_matches_units,
            "control_wells": (
                (result.design_control_units or 0) * tech
                if result.design_units is not None
                else None
            ),
        },
        "blank_note": BLANK_NOTE,
        "calc_version": result.calc_version,
    }


__all__ = [
    "GLOSSARY_CODES",
    "PLAN_SECTION_KEYS",
    "ReagentMetadataMissing",
    "build_reagent_plan",
]
