"""CAT 过氧化氢酶检测项描述符（自包含，导入即注册）。"""

from __future__ import annotations

from core.design.assay_registry import (
    AssayCapabilities,
    AssaySpec,
    PurposeSpec,
    ReagentSpec,
    register_assay,
)

SPEC = AssaySpec(
    key="CAT",
    display_name="CAT（过氧化氢酶）",
    title="过氧化氢酶（CAT）",
    description="测定过氧化氢酶分解过氧化氢的能力。",
    # b-740：定量口径，逐字取自 b-739（S0051 p.1/p.3）。A520 显色法，不是 240 nm
    # 紫外法；k/b 每次实测（不是常量，故不作为描述符字段，而是计算器输入）。
    measurement_wavelength_nm=520.0,
    result_unit="units/mg 蛋白",
    default_dilution_factor=250.0,
    calculation=(
        "残余H2O2 µmol = (A520 − b)/k；消耗 = 空白残余 − 样品残余；"
        "units/mg = 消耗 × 稀释倍数 ÷ (反应分钟 × 样品体积ml × 蛋白浓度)"
    ),
    sample_ul_per_well=5,
    # 开曲线 5 标准 + 1 空白；关曲线只留 1 个空白对照。
    curve_wells=(5, 1),
    no_curve_wells=(0, 1),
    well_role_basis_source="S0051 说明书标准曲线 5 点 + 1 空白",
    well_role_basis_note="5 个标准浓度（0/12.5/25/50/75 µL）加 1 个空白对照",
    well_role_basis_note_no_curve="关标准曲线：只保留 1 个空白对照孔",
    capabilities=AssayCapabilities(
        countable=True, plate_annotatable=True, goal_selectable=True
    ),
    purposes=(
        PurposeSpec("antioxidant_capacity", required=False),
        PurposeSpec("other", required=False),
    ),
    reagents=(
        # b-406 第二轮：250 mM H2O2 逐反应管加（样品管 + 空白管各 10 µL；标准曲线
        # 用的是预先配好的 5 mM），每技术重复只有 1 个空白管 → c 固定 1，不随标准孔增长。
        ReagentSpec(
            name="250 mM H2O2",
            per_well_ul=10.0,
            c=1,
            measure="per_well",
            kind="prepare",
            role="standalone",
            recipe="1M H2O2 用双蒸水稀释 4 倍",
            prepare_note="现配现用",
            source="docx CAT 块；S0051；count.py CAT 组件",
        ),
        # 显色工作液逐孔加，c 走孔数口径（开曲线 6 = 5 标准 + 1 空白，关曲线 1）。
        ReagentSpec(
            name="显色工作液",
            per_well_ul=200.0,
            c="c",
            is_primary=True,
            measure="per_well",
            kind="prepare",
            role="working",
            recipe="显色底物 : 过氧化物酶 = 1000 : 1（例 5µl 酶 + 5ml 底物）",
            prepare_note="现配现用",
            source="docx CAT 块；S0051；count.py CAT 工作液",
        ),
        # 终止液逐反应管加（标准孔不加），每技术重复 1 个空白管 → c 固定 1。
        ReagentSpec(
            name="过氧化氢酶反应终止液",
            per_well_ul=450.0,
            c=1,
            measure="per_tube",
            kind="take",
            role="standalone",
            recipe="每管 450µl 终止反应",
            prepare_note="加入后颠倒混匀",
            source="docx CAT 块；S0051",
        ),
        # b-392：docx CAT「5mM 过氧化氢溶液（500µl）」；仅标准曲线用，固定 500 µL。
        ReagentSpec(
            name="5 mM H2O2",
            fixed_ul=500.0,
            measure="fixed",
            only_if_standard_curve=True,
            kind="prepare",
            role="standalone",
            recipe="1M H2O2 稀释 200 倍；测一次标准曲线约需 162.5µl，按 500µl 配制",
            prepare_note="现配现用；不测标准曲线可不配",
            source="docx CAT 块；S0051",
        ),
    ),
    catalog_only=(
        ReagentSpec(
            name="过氧化氢酶检测缓冲液",
            measure="manual",
            kind="take",
            role="standalone",
            recipe="试剂盒原液；标准曲线补足到 100µl，反应后每管再加 40µl",
            prepare_note="按说明书补足",
            source="docx CAT 块；S0051",
        ),
    ),
)

register_assay(SPEC)
