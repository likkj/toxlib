"""外部文件 → 实体候选的导入器（``14`` §10）。

导入器只负责把外来文件解析成 ``core.design.entity.CompoundDraft``，不写任何文件；
落盘由 ``CompoundRepository.merge`` 完成。
"""

from __future__ import annotations

from .pubchem_html import (
    ImportParseError,
    PubChemImporterError,
    parse as parse_pubchem_html,
)

__all__ = ["ImportParseError", "PubChemImporterError", "parse_pubchem_html"]
