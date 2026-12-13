"""SOD 总超氧化物歧化酶检测项描述符（自包含，导入即注册）。"""

from __future__ import annotations

from core.design.assay_registry import (
    AmountTerm,
    AssayCapabilities,
    AssaySpec,
    PurposeSpec,
    ReagentSpec,
    register_assay,
)

SPEC = AssaySpec(
    key="SOD",
    display_name="SOD（总超氧化物歧化酶）",
    title="总 SOD（WST-8 法）",
    description="测定总超氧化物歧化酶清除超氧阴离子的能力。",
    # b-740：定量口径，逐字取自 b-739（S0101 p.3）；无标准曲线。
    measurement_wavelength_nm=450.0,
    reference_wavelength_nm=600.0,
    result_unit="U/mg 蛋白",
    reaction_volume_ml=0.2,
    calculation=(
        "抑制率 = (A空白1−A样品)/(A空白1−A空白2)（简化式；有空白3 用完整式）；"
        "units = 抑制率/(1−抑制率)；U/mg = units ÷ 取样体积(ml) × 稀释倍数 ÷ 蛋白浓度"
    ),
    sample_ul_per_well=10,
    curve_wells=(0, 2),
    no_curve_wells=(0, 2),
    well_role_basis_source="S0101 说明书 空白1 / 空白2",
    well_role_basis_note="2 个空白孔均为扣背景用，不是标准曲线",
    well_role_basis_note_no_curve="空白1/空白2 不是标准曲线，开关不影响",
    # b-406（S0101）：SOD 缓冲液既配 WST-8/酶工作液，又用于样品 1:1 稀释
    # （每样品孔每技术重复 10 μL）和空白1/空白2 补液（每技术重复 20+40=60 μL）。
    # 原实现只算 151 μL/孔，照单取液会中途缺液；附加量同时加到 required/total，loss 不变。
    extra_blank_sample_wells_per_unit=1,
    capabilities=AssayCapabilities(
        countable=True, plate_annotatable=True, goal_selectable=True
    ),
    purposes=(
        PurposeSpec("antioxidant_capacity", required=False),
        PurposeSpec("other", required=False),
    ),
    reagents=(
        ReagentSpec(
            name="SOD缓冲液",
            per_well_ul=151.0,
            c="c",
            measure="per_well",
            extra_terms=(
                AmountTerm("unit_tche", 10.0),
                AmountTerm("tche", 60.0),
            ),
            kind="take",
            role="component",
            recipe="试剂盒原液；WST-8/酶工作液组分，兼作样品 1:1 稀释与空白孔补液",
            prepare_note="4℃ 或冰浴；用前轻轻离心混匀",
            source="docx SOD 块；S0101；count.py SOD 组件",
        ),
        ReagentSpec(
            name="WST-8",
            per_well_ul=8.0,
            c="c",
            measure="per_well",
            kind="take",
            role="component",
            recipe="试剂盒原液，WST-8/酶工作液组分",
            prepare_note="4℃ 避光",
            source="docx SOD 块；S0101；count.py SOD 组件",
        ),
        ReagentSpec(
            name="酶溶液",
            per_well_ul=1.0,
            c="c",
            measure="per_well",
            kind="take",
            role="component",
            recipe="试剂盒原液，WST-8/酶工作液组分",
            prepare_note="用量少易沉降，用前轻离心后混匀",
            source="docx SOD 块；S0101；count.py SOD 组件",
        ),
        ReagentSpec(
            name="WST-8/酶工作液",
            per_well_ul=160.0,
            c="c",
            is_primary=True,
            measure="per_well",
            kind="prepare",
            role="working",
            recipe="SOD缓冲液 : WST-8 : 酶溶液 = 151 : 8 : 1（每反应 160µl）",
            prepare_note="现配现用；4℃ 或冰浴保存",
            source="docx SOD 配制表；count.py SOD 工作液",
        ),
        ReagentSpec(
            name="反应启动工作液",
            per_well_ul=20.0,
            c="c",
            measure="per_well",
            kind="prepare",
            role="working",
            recipe="反应启动液(40X) 按 1 : 39 用 SOD 缓冲液稀释（20µl/孔）",
            prepare_note="现配现用；加入后反应立即开始",
            source="docx SOD 块；count.py SOD 启动液",
        ),
    ),
)

register_assay(SPEC)
