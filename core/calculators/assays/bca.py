"""BCA 蛋白浓度检测项描述符（自包含，导入即注册）。"""

from __future__ import annotations

from core.design.assay_registry import (
    AssayCapabilities,
    AssaySpec,
    PurposeSpec,
    ReagentSpec,
    register_assay,
)

SPEC = AssaySpec(
    key="BCA",
    display_name="BCA（蛋白浓度）",
    title="蛋白浓度（必测）",
    description="测定样品蛋白浓度，用于把各指标按蛋白量归一。",
    # b-740：定量口径，逐字取自 b-739（P0010 p.1–p.2）。
    standard_curve_points=(0.0, 0.025, 0.05, 0.1, 0.2, 0.3, 0.4, 0.5),
    standard_curve_unit="mg/mL",
    measurement_wavelength_nm=562.0,
    result_unit="mg/mL",
    calculation=(
        "OD = a·c + b（8 点现场拟合，无固定系数）；"
        "c原液 = (OD − b)/a × 20/样品体积 × 上样前稀释倍数"
    ),
    sample_ul_per_well=10,
    curve_wells=(8, 0),
    no_curve_wells=(0, 0),
    always_counted=True,
    # —— 呈现侧（P3b）：孔位依据 / 置顶 / 专属提示 / 裂解分项 / 导出说明 ——
    well_role_basis_source="P0010 说明书（8 个标准点）+ count.py 基线",
    well_role_basis_note="0/1/2/4/8/12/16/20 µL 共 8 点，与说明书一致",
    well_role_basis_note_no_curve="关标准曲线：标准孔 0，仅保留样品孔",
    pin_first=True,
    standard_curve_hint=(
        "shell.reagent.hint_bca_standard",
        "标准液制备另备：取 20 µL 25 mg/mL 标准品 + 980 µL PBS"
        "（或标准品稀释液）配成 1 mL 0.5 mg/mL（P0010）。本计划的 PBS"
        "只计样品孔 1:1 稀释，标准液制备所需的约 980 µL 稀释液请按说明书另备。",
    ),
    breakdown_note="BCA 的这 {per_unit_ul} μL 是测蛋白浓度用的，只测一次",
    pooled_measure_once=True,
    # 目录项「标准品稀释液」只在开标准曲线时需要；它没有对应的计算行，
    # 无法用 only_if_standard_curve 标志表达，故在描述符上显式声明。
    standard_curve_only_reagents=("标准品稀释液",),
    capabilities=AssayCapabilities(
        countable=True, plate_annotatable=True, goal_selectable=True
    ),
    purposes=(
        PurposeSpec("antioxidant_capacity", required=True),
        PurposeSpec("other", required=False),
    ),
    reagents=(
        ReagentSpec(
            name="BCA工作液",
            per_well_ul=200.0,
            c="c",
            is_primary=True,
            ceil_total=False,
            measure="per_well",
            kind="prepare",
            role="working",
            recipe="BCA-A液 : BCA-B液 = 50 : 1；A=⌈工作液×50/51⌉、B=⌈工作液/51⌉",
            prepare_note="充分混匀；室温保存，24 小时内用完",
            source="docx BCA 块；P0010；count.py BCA 工作液公式",
        ),
        ReagentSpec(
            name="PBS",
            per_well_ul=10.0,
            c=0,
            ceil_total=False,
            measure="per_well",
            kind="take",
            role="standalone",
            recipe="样品孔每孔 10µl PBS，与 10µl 上清 1:1 稀释",
            prepare_note="室温；自备",
            source="docx BCA 加样说明",
        ),
        # 10 §5 层⑤：A=ceil(工作液×50/51)、B=ceil(工作液/51)，各自在总量层 ceil。
        ReagentSpec(
            name="BCA-A液",
            derived_from="BCA工作液",
            ratio_num=50,
            ratio_den=51,
            measure="per_well",
            kind="take",
            role="component",
            recipe="试剂盒原液，按 50:1 与 B 液混合",
            prepare_note="直接量取，不单独计入取用清单",
            source="docx BCA 块；P0010",
        ),
        ReagentSpec(
            name="BCA-B液",
            derived_from="BCA工作液",
            ratio_num=1,
            ratio_den=51,
            measure="per_well",
            kind="take",
            role="component",
            recipe="试剂盒原液，按 50:1 与 A 液混合",
            prepare_note="直接量取，不单独计入取用清单",
            source="docx BCA 块；P0010",
        ),
        # b-392：docx BCA 试剂表「0.5mg/ml 蛋白标准液（220µl）」；仅标准曲线用。
        ReagentSpec(
            name="0.5mg/ml蛋白标准液",
            fixed_ul=220.0,
            measure="fixed",
            only_if_standard_curve=True,
            kind="prepare",
            role="standalone",
            recipe="30mg BSA + 1.2ml 蛋白标准配制液 → 25mg/ml；取 20µl + 980µl PBS → 0.5mg/ml",
            prepare_note="按说明书配约 220µl；-20℃ 保存",
            source="docx BCA 试剂表与溶液配制；P0010",
        ),
    ),
    catalog_only=(
        ReagentSpec(
            name="标准品稀释液",
            measure="manual",
            kind="take",
            role="standalone",
            recipe="试剂盒原液；标准孔用它将 0.5mg/ml 标准液补足到 20µl",
            prepare_note="按说明书补足",
            source="docx BCA 加样说明；P0010",
        ),
    ),
)

register_assay(SPEC)
