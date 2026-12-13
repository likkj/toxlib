"""``core.presentation``：GUI / CLI 共用的呈现结构（b-397 扩展位 ③）。

原则：**具体依赖抽象，不把分支硬写在调用方**（05 §4）。本包只放
「已算好的数据 → 可序列化结构」的投影，不做 I/O、不读文件、不拼平台文案。

- ``reagent_plan.build_reagent_plan``：试剂计划结构（GUI 渲染与 CLI markdown 同源）；
- ``GLOSSARY_CODES``：名词解释术语码顺序（GUI / CLI 共用）；
- ``PLAN_SECTION_KEYS``：结果区固定小节顺序；
- ``reagent_export.render_plan_md / render_plan_html``：导出渲染（b-399，GUI 与 CLI 同源）。

静态目录由调用方注入，因此本包不 import ``adapters``。
"""

from core.presentation.reagent_export import (
    glossary_entries,
    render_plan_html,
    render_plan_md,
)
from core.presentation.assay_types import purpose_assay_sets
from core.presentation.reagent_plan import (
    GLOSSARY_CODES,
    PLAN_SECTION_KEYS,
    build_reagent_plan,
)

__all__ = [
    "GLOSSARY_CODES",
    "PLAN_SECTION_KEYS",
    "build_reagent_plan",
    "glossary_entries",
    "purpose_assay_sets",
    "render_plan_md",
    "render_plan_html",
]
