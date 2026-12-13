"""试剂计划的展示投影（GUI / CLI 共用，b-392；b-397 移入 ``core.presentation``）。

本模块现在只负责**加载静态目录**并把结果交给
``core.presentation.reagent_plan.build_reagent_plan``——真正共用的结构与 GUI / CLI
消费的数据在 core。``CATALOG_PATH`` 仍是唯一目录位置；名称必须与
``core/calculators/count.py`` 的 ``_REAGENTS`` / ``CATALOG_ONLY_REAGENTS`` /
``LYSIS_REAGENT_NAMES`` 逐字一致。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from core.calculators.count import CountResult
from core.calculators.solution import KNOWN_CONC_UNITS, normalize_conc_unit
from core.design.entity import REAGENT_TYPES
from core.design.objects import Reagent
from core.presentation.reagent_plan import build_reagent_plan

CATALOG_PATH = Path(__file__).resolve().parent / "ui" / "reagent_catalog.json"


def normalize_reagent_unit(unit: str) -> str:
    """把试剂浓度单位归一到 core 的短符号；不认识的单位抛 ``ValueError``。"""
    original = str(unit or "").strip()
    normalized = normalize_conc_unit(original)
    if normalized not in KNOWN_CONC_UNITS:
        raise ValueError(f"未知浓度单位：{original}")
    return normalized


def reagent_view(
    reagent: Reagent, source: str, entity_name: str | None = None
) -> dict[str, Any]:
    """GUI / CLI 共用的试剂列表行（字段名与 ``08`` §7.2 一致）。"""
    return {
        "id": reagent.id,
        "name": reagent.id,
        "reagent_type": reagent.reagent_type,
        "target_conc": reagent.target_conc,
        "target_unit": reagent.target_unit,
        "solvent": reagent.solvent or {},
        "volume_ml": reagent.volume_ml,
        "batch": reagent.batch,
        "prepared_on": reagent.prepared_on,
        "expires_on": reagent.expires_on,
        "entity_id": reagent.entity_id,
        "entity_name": entity_name,
        "notes": reagent.notes,
        "source": source,
    }


def load_catalog() -> dict[str, Any]:
    return json.loads(CATALOG_PATH.read_text(encoding="utf-8"))


def build_plan_payload(result: CountResult, assay_order: tuple[str, ...] | None = None) -> dict[str, Any]:
    """把 ``CountResult`` 投影成 GUI / CLI 共用的试剂计划数据。"""
    return build_reagent_plan(result, load_catalog(), assay_order=assay_order)


__all__ = [
    "CATALOG_PATH",
    "REAGENT_TYPES",
    "build_plan_payload",
    "load_catalog",
    "normalize_reagent_unit",
    "reagent_view",
]
