"""MDA 脂质过氧化检测项描述符（自包含，导入即注册）。"""

from __future__ import annotations

from core.design.assay_registry import (
    AssayCapabilities,
    AssaySpec,
    PurposeSpec,
    ReagentSpec,
    register_assay,
)

SPEC = AssaySpec(
    key="MDA",
    display_name="MDA（脂质氧化）",
    title="脂质过氧化（MDA）",
    description="测定脂质过氧化产物丙二醛的含量。",
    # b-740：定量口径，逐字取自 b-739（S0131 p.3）。曲线点取说明书原文 6 点
    # （可扩 100/150/200 µM）。用户 2026-12-07 拍板「统一成 6 点」，板规划的
    # 标准孔（9→6）随之一致，见 curve_wells。
    standard_curve_points=(1.0, 2.0, 5.0, 10.0, 20.0, 50.0),
    standard_curve_unit="µM",
    measurement_wavelength_nm=532.0,
    reference_wavelength_nm=450.0,
    result_unit="µmol/mg 蛋白",
    calculation=(
        "OD = a·c + b（标准点现场拟合）；c(µM) 反推后："
        "µmol/mg = c(µmol/L) × 取样体积(ml)/1000 × 稀释倍数 ÷ (蛋白浓度 × 取样体积)"
    ),
    # 用户 2026-12-07 拍板「MDA 统一成 6 点」：curve_wells 的语义是
    # （每技术重复的标准孔数, 背景空白孔数），故 6 个标准孔 + 1 个空白 = (6, 1)，
    # 共 7 孔，与 S0131 说明书默认一致。旧值 (9, 0)（2026-12-04 拍板）作废。
    sample_ul_per_well=100,
    curve_wells=(6, 1),
    no_curve_wells=(0, 1),
    well_role_basis_source="S0131 说明书标准曲线 6 点 + 1 空白",
    well_role_basis_note="6 个标准浓度（1/2/5/10/20/50 µM）加 1 个空白对照",
    well_role_basis_note_no_curve="关标准曲线：仅保留 1 个空白对照孔",
    notes=(
        "用户 2026-12-07 拍板：MDA 统一成说明书原文 6 点，standard_curve_points 与"
        " curve_wells（6 标准 + 1 空白）保持一致。此前的 9 孔规划已作废。"
    ),
    capabilities=AssayCapabilities(
        countable=True, plate_annotatable=True, goal_selectable=True
    ),
    purposes=(
        PurposeSpec("antioxidant_capacity", required=False),
        PurposeSpec("other", required=False),
    ),
    reagents=(
        ReagentSpec(
            name="TBA稀释液",
            per_well_ul=150.0,
            c="c",
            measure="per_well",
            kind="take",
            role="component",
            recipe="试剂盒原液，MDA 检测工作液组分",
            prepare_note="直接量取",
            source="docx MDA 配制表；S0131；count.py MDA 组件",
        ),
        ReagentSpec(
            name="TBA储存液",
            per_well_ul=50.0,
            c="c",
            measure="per_well",
            kind="prepare",
            role="component",
            recipe="TBA 粉末 + TBA 配制液配成 0.37%（例 18.5mg + 5ml），70℃ 助溶",
            prepare_note="室温避光，至少 3 个月内有效",
            source="docx MDA 块；S0131；count.py MDA 组件",
        ),
        ReagentSpec(
            name="抗氧化剂",
            per_well_ul=3.0,
            c="c",
            measure="per_well",
            kind="take",
            role="component",
            recipe="试剂盒原液，MDA 检测工作液组分",
            prepare_note="直接量取",
            source="docx MDA 配制表；S0131；count.py MDA 组件",
        ),
        ReagentSpec(
            name="MDA检测工作液",
            per_well_ul=203.0,
            c="c",
            is_primary=True,
            measure="per_well",
            kind="prepare",
            role="working",
            recipe="TBA稀释液 : TBA储存液 : 抗氧化剂 = 150 : 50 : 3（每孔 203µl）",
            prepare_note="临用现配；70℃ 助溶并剧烈 Vortex",
            source="docx MDA 配制表；count.py MDA 工作液",
        ),
    ),
)

register_assay(SPEC)
