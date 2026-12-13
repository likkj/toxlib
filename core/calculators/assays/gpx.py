"""GPx 谷胱甘肽过氧化物酶检测项描述符（自包含，导入即注册）。"""

from __future__ import annotations

from core.design.assay_registry import (
    AssayCapabilities,
    AssaySpec,
    PurposeSpec,
    ReagentSpec,
    register_assay,
)

SPEC = AssaySpec(
    key="GPx",
    display_name="GPx（谷胱甘肽过氧化物酶）",
    title="总 GPx（DTNB 法）",
    description="测定总谷胱甘肽过氧化物酶分解过氧化物的能力。",
    # b-740：定量口径，逐字取自 b-739（S0059 p.3；唯一有完整原文公式的一项）。
    measurement_wavelength_nm=412.0,
    result_unit="U/mg 蛋白",
    epsilon_per_uM_cm=0.0136,
    path_length_cm=0.552,
    reaction_volume_ml=0.2,
    calculation=(
        "ΔA412/min = (A空白−A样品)/孵育分钟；体系活力 mU/ml = (ΔA/min)/(ε·L)；"
        "U/mg = 体系活力 × (V/V样品) × 稀释倍数 ÷ 蛋白浓度"
    ),
    sample_ul_per_well=3,
    curve_wells=(0, 1),
    no_curve_wells=(0, 1),
    well_role_basis_source="简化步骤 / S0059",
    well_role_basis_note="1 个空白对照孔；无标准曲线",
    well_role_basis_note_no_curve="1 个空白对照孔，开关不影响",
    capabilities=AssayCapabilities(
        countable=True, plate_annotatable=True, goal_selectable=True
    ),
    purposes=(
        PurposeSpec("antioxidant_capacity", required=False),
        PurposeSpec("other", required=False),
    ),
    reagents=(
        ReagentSpec(
            name="10 mM GSH",
            per_well_ul=5.0,
            c="c",
            measure="per_well",
            kind="prepare",
            role="standalone",
            recipe="4.5mg GSH + 1.5ml 双蒸水，溶解混匀",
            prepare_note="-20℃ 保存",
            source="docx GPx 块；S0059；count.py GPx 组件",
        ),
        ReagentSpec(
            name="15 mM 过氧化物",
            per_well_ul=12.0,
            c="c",
            measure="per_well",
            kind="prepare",
            role="standalone",
            recipe="21.5µl Cum-OOH + 10ml ddH2O",
            prepare_note="当日使用，冰浴存放",
            source="docx GPx 块；S0059；count.py GPx 组件",
        ),
        # 总量按工程取整（ceil 于总量层）。
        ReagentSpec(
            name="DTNB储备液",
            per_well_ul=6.6,
            c="c",
            ceil_total=True,
            measure="per_well",
            kind="prepare",
            role="standalone",
            recipe="4.5mg DTNB + 1.5ml DMSO，溶解混匀",
            prepare_note="-20℃ 保存；总量按工程取整",
            source="docx GPx 块；S0059；count.py GPx 组件",
        ),
        # b-392：docx GPx 加样表；空白 183、样品孔补足到 200（约 180）。按空白孔上限
        # 183 μL/孔保守计，避免样品孔低估。
        ReagentSpec(
            name="谷胱甘肽过氧化物酶检测缓冲液",
            per_well_ul=183.0,
            c="c",
            is_primary=True,
            measure="per_well",
            kind="take",
            role="standalone",
            recipe="试剂盒原液；空白孔 183µl、样品孔补足到 200µl（约 180µl）",
            prepare_note="使用前温育到 25℃",
            source="docx GPx 加样表；S0059",
        ),
    ),
)

register_assay(SPEC)
