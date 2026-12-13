"""环境暴露基准的展示投影（CLI / GUI 共用，b-425）。

core 只返回 dataclass；本模块把环境基准、换算结果与建议倍数投影成同一个
``data`` 对象，CLI 的 ``--json``、人类视图与 GUI 端点都消费它。不重算任何数值。
"""

from __future__ import annotations

from typing import Any, Optional

from core.calculators.exposure import (
    KocEstimate,
    KocMethod,
    MULTIPLIER_RULE,
    PartitionResult,
)
from core.design.environment import (
    DoiCheck,
    EnvironmentalBaseline,
    normalize_doi,
)

MEDIUM_TEXT = {
    "water": "水体",
    "sediment": "沉积物",
    "pore_water": "孔隙水",
    "soil": "土壤",
    "biota": "生物体",
}
BASIS_TEXT = {"dry": "干重", "wet": "湿重"}
VERDICT_TEXT = {
    "exists": "已核验",
    "not_found": "未注册",
    "error": "无法确认",
}
VERDICT_STATE = {
    "exists": "verified",
    "not_found": "not_registered",
    "error": "unknown",
}


def _number(value: Any) -> Any:
    try:
        return round(float(value), 12)
    except (TypeError, ValueError):
        return value


def doi_state(check) -> str:
    """三态：``verified`` / ``not_registered`` / ``unknown``；无校验记录 → ``unchecked``。"""
    if check is None:
        return "unchecked"
    return VERDICT_STATE.get(getattr(check, "verdict", ""), "unknown")


def baseline_payload(baseline: EnvironmentalBaseline) -> dict[str, Any]:
    check = baseline.doi_check
    return {
        "kind": "environmental_baseline",
        "id": baseline.id,
        "compound": dict(baseline.compound or {}),
        "medium": baseline.medium,
        "medium_text": MEDIUM_TEXT.get(baseline.medium, baseline.medium),
        "site": baseline.site,
        "sampled_at": baseline.sampled_at,
        "concentration": _number(baseline.concentration),
        "unit": baseline.unit,
        "basis": baseline.basis,
        "basis_text": BASIS_TEXT.get(baseline.basis or "", None),
        "doi": baseline.source.doi if baseline.source else None,
        "doi_title": baseline.source.title if baseline.source else None,
        "doi_year": baseline.source.year if baseline.source else None,
        "doi_state": doi_state(check),
        "doi_verdict": check.verdict if check else None,
        "doi_verdict_text": VERDICT_TEXT.get(check.verdict, "") if check else None,
        "doi_checked_at": check.checked_at if check else None,
        "doi_source": check.source if check else None,
        "archived": bool(baseline.archived),
        "notes": baseline.notes,
    }


def method_payload(method: Optional[KocMethod]) -> Optional[dict[str, Any]]:
    if method is None:
        return None
    return {
        "formula_id": method.formula_id,
        "compound_class": method.compound_class,
        "expression": method.expression,
        "doi": method.doi,
        "version": method.version,
        "verified": bool(method.verified),
        "verified_text": "已核验" if method.verified else "待核查",
        "note": method.note,
    }


def doi_record(
    doi: Optional[str], check: Optional[DoiCheck] = None
) -> Optional[dict[str, Any]]:
    """把一条 DOI 依据落成统一形状：``doi`` + ``verdict`` + ``checked_at``（b-440）。

    与来源 DOI 的落盘形状一致；未校验（离线先存）时 verdict / checked_at 记 null，
    不伪造「已核验」。``not_found`` 与 ``error`` 原样保留，界面分开展示。
    """
    if not doi:
        return None
    if check is None:
        return {
            "doi": normalize_doi(doi),
            "verdict": None,
            "checked_at": None,
            "source": None,
            "warnings": None,
        }
    return check.to_dict()


def conversion_payload(
    baseline: EnvironmentalBaseline,
    *,
    partition: Optional[PartitionResult],
    estimate: Optional[KocEstimate] = None,
    method: Optional[KocMethod] = None,
    koc: Optional[float] = None,
    f_oc: Optional[float] = None,
    doc_kg_l: Optional[float] = None,
    mw_g_mol: Optional[float] = None,
    logkow: Optional[float] = None,
    logkow_doi: Optional[str] = None,
    logkow_doi_check: Optional[DoiCheck] = None,
    levels: list[dict[str, Any]],
    base: Optional[dict[str, Any]] = None,
    level_doi: Optional[str] = None,
    level_doi_check: Optional[DoiCheck] = None,
    record_id: Optional[str] = None,
) -> dict[str, Any]:
    method = method or (estimate.method if estimate is not None else None)
    if base is None and partition is not None:
        base = {
            "concentration": partition.c_free,
            "unit": partition.c_free_unit,
            "medium": partition.medium,
            "basis": partition.basis,
        }
    return {
        "kind": "exposure_conversion",
        "baseline": baseline_payload(baseline),
        "method": method_payload(method),
        "input": {
            "f_oc": None if f_oc is None else _number(f_oc),
            "koc": _number(koc if koc is not None else (10 ** estimate.logkoc if estimate else None)),
            "logkoc": _number(estimate.logkoc) if estimate is not None else None,
            "logkow": None if logkow is None else _number(logkow),
            "logkow_doi": doi_record(logkow_doi, logkow_doi_check),
            "doc_kg_l": None if doc_kg_l is None else _number(doc_kg_l),
            "mw_g_mol": None if mw_g_mol is None else _number(mw_g_mol),
            "medium": partition.medium if partition is not None else baseline.medium,
            "basis": (
                partition.basis if partition is not None
                else (baseline.basis if baseline.basis else None)
            ),
        },
        "partition": (
            None
            if partition is None
            else {
                "kd_l_per_kg": _number(partition.kd_l_per_kg),
                "c_sed_ug_per_kg": _number(partition.c_sed_ug_per_kg),
                "c_free": _number(partition.c_free),
                "c_free_unit": partition.c_free_unit,
                "c_total": _number(partition.c_total),
                "c_total_unit": partition.c_total_unit,
                "doc_factor": _number(partition.doc_factor),
                "c_free_umol_per_l": (
                    None if partition.c_free_umol_per_l is None
                    else _number(partition.c_free_umol_per_l)
                ),
                "c_total_umol_per_l": (
                    None if partition.c_total_umol_per_l is None
                    else _number(partition.c_total_umol_per_l)
                ),
            }
        ),
        "base": (
            None
            if base is None
            else {
                "concentration": _number(base.get("concentration")),
                "unit": base.get("unit"),
                "medium": base.get("medium"),
                "basis": base.get("basis"),
            }
        ),
        "levels": [
            {
                "factor": _number(item["factor"]),
                "concentration": _number(item["concentration"]),
                "unit": item.get("unit"),
                "medium": item.get("medium"),
                "basis": item.get("basis"),
            }
            for item in levels
        ],
        "basis_citation": dict(MULTIPLIER_RULE),
        "level_doi": doi_record(level_doi, level_doi_check),
        "record_id": record_id,
    }


__all__ = [
    "MEDIUM_TEXT",
    "BASIS_TEXT",
    "VERDICT_TEXT",
    "doi_state",
    "doi_record",
    "baseline_payload",
    "method_payload",
    "conversion_payload",
]
