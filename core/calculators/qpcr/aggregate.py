"""S3：qPCR 口径聚合（ΔCt → ΔΔCt → 相对表达量）。

输入是 S2 的 :class:`~core.calculators.qpcr.join.JoinResult`（每孔 = 仪器侧 + 设计侧），
输出 :class:`QpcrResult`，可直接 ``to_dict()`` 落成 ``qpcr-results.json``。

口径（用户 2026-12-05 拍板，全部经 :class:`QpcrSpec` 可配）：

- ``reference_genes`` 默认 ``["GAPDH", "RPL13"]``；``reference_agg='ct_mean'``
  = 把组内**全部内参基因的有效孔 Ct 取均值**，作为 ΔCt 的减数（双内参取 Ct 均值）；
- ``tech_repeat_agg='ct_then_dct'``：先按「组 × 基因」聚合 Ct（有效孔均值），再算 ΔCt；
- ``ΔCt = Ct(靶基因) − Ct(内参)``；``ΔΔCt = ΔCt(样本组) − ΔCt(校准组)``；
  ``相对表达量 = 2^(−ΔΔCt)``；
- 校准组默认取板对象里 ``calibrator=True`` 的组，``spec.calibrator`` 可显式覆盖；
- 未检出 / 零扩增 / Ct伪值 / join 未纳入（duplicate、设计缺失）的孔**一律跳孔**，
  逐孔记进 ``qc['skipped_wells']``，不阻断；
- NTC / NRT 只有「有效」（Amp 且有数值 Ct）才记「疑似污染」；Ct伪值（有 Ct 但
  No Amp）另记「判读存疑，不计入污染」；零扩增 / 未检出 不报污染类警告；
- 本板没有靶基因（所有基因均为内参）时另给一条警告，说明 ΔCt 无法计算；
- 没有校准组时**只出 ΔCt**：ΔΔCt 与相对表达量置 ``None``，给一条警告，
  不抛异常、不静默出 0。

结果带 ``exploratory=True`` 与说明「探索口径，论文数值以最终确认为准」。
"""

from __future__ import annotations

import statistics
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Union

from .join import JoinResult, JoinedWell
from .model import (
    STATUS_CT_PSEUDO,
    STATUS_UNDETECTED,
    STATUS_VALID,
    STATUS_ZERO,
)

#: 聚合口径版本（run manifest 的 ``calc_version`` 用）。
QPCR_CALC_VERSION = "1.0"

#: 探索口径说明（落进 ``qpcr-results.json`` 的 ``note``）。
EXPLORATORY_NOTE = "探索口径，论文数值以最终确认为准"

DEFAULT_REFERENCE_GENES = ("GAPDH", "RPL13")
REFERENCE_AGG_CT_MEAN = "ct_mean"
TECH_REPEAT_CT_THEN_DCT = "ct_then_dct"

#: 跳孔原因（四类状态里除「有效」外的三类 + join 未纳入）。
_SKIP_REASONS = {
    STATUS_ZERO: "零扩增（Undetermined），不参与聚合",
    STATUS_CT_PSEUDO: "Ct伪值（No Amp），不参与聚合",
    STATUS_UNDETECTED: "未检出（无 Ct），不参与聚合",
}


@dataclass
class QpcrSpec:
    """聚合口径参数（默认值即用户 2026-12-05 拍板的口径）。"""

    reference_genes: List[str] = field(
        default_factory=lambda: list(DEFAULT_REFERENCE_GENES)
    )
    reference_agg: str = REFERENCE_AGG_CT_MEAN
    tech_repeat_agg: str = TECH_REPEAT_CT_THEN_DCT
    #: 校准组显式覆盖：组别标签（``design.group_label``）或标签列表；
    #: ``None`` = 从板对象的 ``calibrator`` 标记取。
    calibrator: Optional[Union[str, Sequence[str]]] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class QpcrGroup:
    """一组一基因的聚合结果。

    ``n`` = 该「组 × 基因」在设计侧纳入的孔数（含被跳的孔）；
    ``valid`` = 真正参与聚合的有效孔数；
    ``ref_ct`` = 该组内参聚合 Ct（靶基因才算 ΔCt，内参基因行的 ``dct`` 为 ``None``）。
    """

    group: str
    gene: str
    n: int
    valid: int
    mean_ct: Optional[float] = None
    sd: Optional[float] = None
    ref_ct: Optional[float] = None
    dct: Optional[float] = None
    ddct: Optional[float] = None
    rel_expr: Optional[float] = None
    calibrator: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class QpcrResult:
    """整板聚合结果：每孔表 + 组聚合 + qc + 实际生效口径 + 来源。"""

    wells: List[JoinedWell] = field(default_factory=list)
    groups: List[QpcrGroup] = field(default_factory=list)
    qc: Dict[str, Any] = field(default_factory=dict)
    spec: Dict[str, Any] = field(default_factory=dict)
    source: str = ""
    exploratory: bool = True
    note: str = EXPLORATORY_NOTE
    #: 每孔是否参与聚合 + 跳孔原因（与 ``wells`` 等长，落盘时并进每孔 dict）。
    _well_flags: List[Dict[str, Any]] = field(default_factory=list, repr=False)

    def to_dict(self) -> Dict[str, Any]:
        wells: List[Dict[str, Any]] = []
        for index, item in enumerate(self.wells):
            data = item.to_dict()
            flag = self._well_flags[index] if index < len(self._well_flags) else {}
            data.update(flag)
            wells.append(data)
        return {
            "wells": wells,
            "groups": [group.to_dict() for group in self.groups],
            "qc": self.qc,
            "spec": self.spec,
            "source": self.source,
            "exploratory": self.exploratory,
            "note": self.note,
        }


def _validate_spec(spec: QpcrSpec) -> None:
    if spec.reference_agg != REFERENCE_AGG_CT_MEAN:
        raise ValueError(
            f"未知的 reference_agg {spec.reference_agg!r}；目前只支持 "
            f"{REFERENCE_AGG_CT_MEAN!r}"
        )
    if spec.tech_repeat_agg != TECH_REPEAT_CT_THEN_DCT:
        raise ValueError(
            f"未知的 tech_repeat_agg {spec.tech_repeat_agg!r}；目前只支持 "
            f"{TECH_REPEAT_CT_THEN_DCT!r}"
        )


def _resolve_calibrators(
    joined: JoinResult, spec: QpcrSpec
) -> tuple[List[str], List[str]]:
    """返回（生效的校准组标签, 警告列表）。"""
    warnings: List[str] = []
    if spec.calibrator:
        requested = (
            [spec.calibrator]
            if isinstance(spec.calibrator, str)
            else [str(item) for item in spec.calibrator]
        )
        known = {
            item.design.group_label
            for item in joined.wells
            if item.design is not None and item.design.group_label
        }
        matched = [label for label in requested if label in known]
        for label in requested:
            if label not in known:
                warnings.append(f"指定的校准组 {label!r} 不在数据中")
        if not matched:
            warnings.append("未找到可用的校准组，ΔΔCt 与相对表达量未计算")
        return matched, warnings

    labels: List[str] = []
    for item in joined.wells:
        design = item.design
        if design is not None and design.calibrator is True and design.group_label:
            if design.group_label not in labels:
                labels.append(design.group_label)
    if not labels:
        warnings.append("未指定校准组，ΔΔCt 与相对表达量未计算")
    elif len(labels) > 1:
        warnings.append(f"发现多个校准组 {labels}，ΔΔCt 以第一个为基准")
    return labels, warnings


def _control_label(group_label: Optional[str], well_type: Optional[str]) -> Optional[str]:
    """NTC / NRT 识别：类型或组别以 ``NTC`` / ``NRT`` 起头。"""
    for value in (well_type, group_label):
        text = (value or "").strip().upper()
        if text.startswith("NTC"):
            return "NTC"
        if text.startswith("NRT"):
            return "NRT"
    return None


def _skip_reason(item: JoinedWell, group_label: Optional[str], gene: Optional[str]) -> Optional[str]:
    """孔不参与聚合的原因；``None`` = 参与。"""
    if not item.included:
        return f"join 未纳入（{item.join_status}）"
    if not group_label:
        return "设计侧缺少组别"
    if not gene:
        return "设计侧缺少基因"
    if item.result.status != STATUS_VALID:
        return _SKIP_REASONS.get(item.result.status, f"{item.result.status}，不参与聚合")
    if item.result.ct is None:
        return "无数值 Ct"
    return None


def aggregate(joined: JoinResult, spec: Optional[QpcrSpec] = None) -> QpcrResult:
    """按 ``spec`` 把 join 后的每孔表聚合成 ΔCt / ΔΔCt / 相对表达量。"""
    spec = spec if spec is not None else QpcrSpec()
    _validate_spec(spec)
    refs = {str(gene).strip().upper() for gene in spec.reference_genes if str(gene).strip()}

    calibrator_labels, warnings = _resolve_calibrators(joined, spec)
    warnings = list(joined.qc.get("warnings", [])) + warnings
    calibrator_set = set(calibrator_labels)

    well_flags: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    status_counts: Dict[str, int] = {}
    contamination: List[str] = []
    suspect_readings: List[str] = []
    totals: Dict[tuple[str, str], int] = {}
    buckets: Dict[tuple[str, str], List[float]] = {}

    for item in joined.wells:
        design = item.design
        group_label = design.group_label if design is not None else None
        gene = design.gene if design is not None else None
        well_type = design.well_type if design is not None else None
        status = item.result.status
        status_counts[status] = status_counts.get(status, 0) + 1

        reason = _skip_reason(item, group_label, gene)
        included = reason is None
        well_flags.append({"aggregation_included": included, "skip_reason": reason})

        if included:
            key = (group_label, gene)  # type: ignore[arg-type]
            buckets.setdefault(key, []).append(float(item.result.ct))
        else:
            skipped.append(
                {
                    "well": item.well,
                    "group": group_label,
                    "gene": gene,
                    "status": status,
                    "reason": reason,
                }
            )

        # NTC / NRT 只有「有效」（Amp 且有数值 Ct）才算污染信号；
        # Ct伪值（有 Ct 但 No Amp）是判读噪声，另记「判读存疑」，不计入污染；
        # 零扩增 / 未检出 不报任何污染类警告。
        control = _control_label(group_label, well_type)
        if control is not None:
            if status == STATUS_VALID:
                contamination.append(
                    f"{item.well}（{control}）有效扩增（Ct {item.result.ct:.4g}），疑似污染"
                )
            elif status == STATUS_CT_PSEUDO:
                suspect_readings.append(
                    f"{item.well}（{control}）有 Ct {item.result.ct:.4g} "
                    "但无扩增（判读存疑），不计入污染"
                )

    # 每「组 × 基因」的孔数：设计侧纳入的孔（含被跳的），保证 valid=0 的组也可见。
    for item in joined.wells:
        design = item.design
        if design is None or not item.included:
            continue
        if not design.group_label or not design.gene:
            continue
        key = (design.group_label, design.gene)
        totals[key] = totals.get(key, 0) + 1

    # 本板基因全是内参 → 没有靶基因，ΔCt 无从计算（与「无校准组」是两件事）。
    design_genes: List[str] = []
    for item in joined.wells:
        gene = item.design.gene if item.design is not None else None
        if gene and gene not in design_genes:
            design_genes.append(gene)
    if design_genes and all(gene.upper() in refs for gene in design_genes):
        warnings.append("本板没有靶基因（所有基因均为内参），ΔCt 无法计算")

    # 组内内参聚合 Ct：该组全部内参基因有效孔 Ct 的均值。
    ref_by_group: Dict[str, Optional[float]] = {}
    for group_label, gene in totals:
        if group_label in ref_by_group:
            continue
        values = [
            value
            for (bucket_group, bucket_gene), bucket in buckets.items()
            if bucket_group == group_label and bucket_gene.upper() in refs
            for value in bucket
        ]
        ref_by_group[group_label] = statistics.fmean(values) if values else None

    groups: List[QpcrGroup] = []
    for (group_label, gene), total in totals.items():
        values = buckets.get((group_label, gene), [])
        mean_ct = statistics.fmean(values) if values else None
        sd = statistics.stdev(values) if len(values) > 1 else None
        is_reference = gene.upper() in refs
        ref_ct = None if is_reference else ref_by_group.get(group_label)
        dct = None
        if not is_reference and mean_ct is not None and ref_ct is not None:
            dct = mean_ct - ref_ct
        groups.append(
            QpcrGroup(
                group=group_label,
                gene=gene,
                n=total,
                valid=len(values),
                mean_ct=mean_ct,
                sd=sd,
                ref_ct=ref_ct,
                dct=dct,
                calibrator=group_label in calibrator_set,
            )
        )

    # 校准组每个基因的 ΔCt（多校准组时取第一个，已有 warning）。
    calibrator_dct: Dict[str, float] = {}
    for group in groups:
        if group.calibrator and group.dct is not None:
            calibrator_dct.setdefault(group.gene.upper(), group.dct)

    if calibrator_labels:
        for group in groups:
            if group.dct is None:
                continue
            base = calibrator_dct.get(group.gene.upper())
            if base is None:
                continue
            group.ddct = group.dct - base
            group.rel_expr = 2.0 ** (-group.ddct)

    warnings.extend(contamination)
    warnings.extend(suspect_readings)

    qc: Dict[str, Any] = {
        "skipped_wells": skipped,
        "status_counts": status_counts,
        "contamination": contamination,
        "suspect_readings": suspect_readings,
        "calibrator_missing": not calibrator_labels,
        "calibrators": list(calibrator_labels),
        "missing_in_result": list(joined.qc.get("missing_in_result", [])),
        "missing_in_design": list(joined.qc.get("missing_in_design", [])),
        "duplicate_in_design": list(joined.qc.get("duplicate_in_design", [])),
        "warnings": warnings,
    }

    effective_spec = spec.to_dict()
    effective_spec["calibrator_groups"] = list(calibrator_labels)
    effective_spec["formula"] = (
        "ΔCt = Ct(靶基因) − Ct(内参); "
        "ΔΔCt = ΔCt(样本组) − ΔCt(校准组); "
        "相对表达量 = 2^(−ΔΔCt)"
    )

    source = ""
    for item in joined.wells:
        if item.result.source:
            source = item.result.source
            break

    return QpcrResult(
        wells=list(joined.wells),
        groups=groups,
        qc=qc,
        spec=effective_spec,
        source=source,
        exploratory=True,
        note=EXPLORATORY_NOTE,
        _well_flags=well_flags,
    )


def _canonical_wells(data: Mapping[str, Any]) -> List[Mapping[str, Any]]:
    wells = data.get("wells") or []
    return [item for item in wells if isinstance(item, Mapping)]


def _well_value(well: Mapping[str, Any], *keys: str) -> Any:
    for key in keys:
        value = well.get(key)
        if value is not None:
            return value
    return None


def _group_sem(values: Sequence[float]) -> tuple[Optional[float], Optional[float]]:
    nums = [float(value) for value in values]
    if not nums:
        return None, None
    mean = statistics.fmean(nums)
    if len(nums) < 2:
        return mean, 0.0
    variance = statistics.variance(nums)
    return mean, (variance / len(nums)) ** 0.5


def per_well_relative_expression(
    result: Any, spec: Optional[QpcrSpec] = None
) -> Dict[str, Any]:
    """按**每孔展开**算相对表达量（柱图用；b-754）。

    与 :func:`aggregate` 的「先聚合 Ct 再算 ΔCt」（已定口径 ②）不同，这里：
    每个靶基因孔各自减同组内参孔 Ct 均值得到 ΔCt，再减校准组同一基因的
    ΔCt 均值得到 ΔΔCt，``rel_expr = 2^(−ΔΔCt)``。柱高 = 组×基因内每孔 rel_expr
    的均值，误差棒 = SEM(n 孔)。

    输入接受 :class:`QpcrResult` 或其 ``to_dict()``（记录长表还原的形状同样适用）。
    纯函数、不落盘、不绘图。
    """
    data = result if isinstance(result, Mapping) else result.to_dict()
    spec_genes = spec.reference_genes if spec is not None else None
    if not spec_genes:
        spec_genes = (data.get("spec") or {}).get("reference_genes") or list(
            DEFAULT_REFERENCE_GENES
        )
    reference_genes = [str(gene).strip() for gene in spec_genes if str(gene).strip()]
    refs = {gene.upper() for gene in reference_genes}

    if spec is not None and spec.calibrator:
        calibrators = (
            [str(spec.calibrator)]
            if isinstance(spec.calibrator, str)
            else [str(item) for item in spec.calibrator]
        )
    else:
        qc = data.get("qc") or {}
        spec_data = data.get("spec") or {}
        calibrators = [
            str(item)
            for item in (
                qc.get("calibrators")
                or spec_data.get("calibrator_groups")
                or []
            )
        ]

    warnings: List[str] = []
    group_order: List[str] = []
    target_wells: Dict[str, List[Mapping[str, Any]]] = {}
    ref_values: Dict[str, List[float]] = {}

    for well in _canonical_wells(data):
        if well.get("aggregation_included") is False:
            continue
        group = _well_value(well, "group_label", "group")
        gene = _well_value(well, "gene")
        ct = _well_value(well, "ct", "value")
        if not group or not gene or ct is None:
            continue
        group = str(group)
        gene = str(gene)
        try:
            ct = float(ct)
        except (TypeError, ValueError):
            continue
        if group not in group_order:
            group_order.append(group)
        if gene.upper() in refs:
            ref_values.setdefault(group, []).append(ct)
        else:
            target_wells.setdefault(group, []).append(
                {"well": well.get("well"), "gene": gene, "ct": ct}
            )

    ref_mean: Dict[str, Optional[float]] = {
        group: (statistics.fmean(values) if values else None)
        for group, values in ref_values.items()
    }
    for group in group_order:
        if group not in ref_mean or ref_mean[group] is None:
            if target_wells.get(group):
                warnings.append(f"{group} 没有可用的内参孔（{'/'.join(reference_genes)}），ΔCt 无法计算")

    # 每孔 ΔCt。
    per_well: List[Dict[str, Any]] = []
    for group in group_order:
        base = ref_mean.get(group)
        for item in target_wells.get(group, []):
            if base is None:
                continue
            dct = item["ct"] - base
            per_well.append(
                {
                    "well": item["well"],
                    "group": group,
                    "gene": item["gene"],
                    "ct": item["ct"],
                    "dct": dct,
                    "ddct": None,
                    "rel_expr": None,
                }
            )

    calibrator_set = set(calibrators)
    if not calibrators:
        warnings.append("未指定校准组，ΔΔCt 与相对表达量未计算")
    baseline: Dict[str, List[float]] = {}
    for item in per_well:
        if item["group"] in calibrator_set:
            baseline.setdefault(item["gene"].upper(), []).append(item["dct"])
    baseline_mean = {
        gene: statistics.fmean(values) for gene, values in baseline.items()
    }
    if calibrators:
        for item in per_well:
            base = baseline_mean.get(item["gene"].upper())
            if base is None:
                continue
            ddct = item["dct"] - base
            item["ddct"] = ddct
            item["rel_expr"] = 2.0 ** (-ddct)

    # 组×基因汇总（只汇总算得出 rel_expr 的孔）。
    gene_order: Dict[str, List[str]] = {}
    for item in per_well:
        genes = gene_order.setdefault(item["group"], [])
        if item["gene"] not in genes:
            genes.append(item["gene"])
    groups_out: List[Dict[str, Any]] = []
    for group in group_order:
        genes_out: List[Dict[str, Any]] = []
        for gene in gene_order.get(group, []):
            values = [
                item["rel_expr"]
                for item in per_well
                if item["group"] == group
                and item["gene"] == gene
                and item["rel_expr"] is not None
            ]
            if not values:
                continue
            mean, sem = _group_sem(values)
            genes_out.append(
                {"gene": gene, "n": len(values), "mean": mean, "sem": sem}
            )
        if genes_out:
            groups_out.append(
                {
                    "group": group,
                    "calibrator": group in calibrator_set,
                    "genes": genes_out,
                }
            )

    if not groups_out and calibrators:
        warnings.append("没有算出可画的相对表达量（检查靶基因 / 内参孔 / 校准组）")

    return {
        "reference_genes": reference_genes,
        "calibrators": list(calibrators),
        "wells": per_well,
        "groups": groups_out,
        "warnings": warnings,
    }


__all__ = [
    "DEFAULT_REFERENCE_GENES",
    "EXPLORATORY_NOTE",
    "QPCR_CALC_VERSION",
    "QpcrGroup",
    "QpcrResult",
    "QpcrSpec",
    "aggregate",
    "per_well_relative_expression",
]
