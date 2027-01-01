"""``QpcrResult`` ↔ 实验记录长表（b-605 阶段 4）。

记录层固定 7 列（``group, series, value, unit, replicate, sample, note``），
``qpcr-results`` 的三层结构装不下，迁移按以下约定取舍：

- **每孔一行**：``series="Ct"``、``group=组别``、``value=孔的 Ct``、
  ``sample=孔位``（如 ``A1``）、``replicate=重复号``、``note`` 带
  ``基因=…；状态=…；稀释度=…`` 与跳孔原因；
- **组×基因聚合行**：``series="<基因>·<指标>"``，指标 ∈
  ``{Ct, ΔCt, ΔΔCt, 相对表达量}``，``value`` 是对应数值；
  ``Ct`` / ``ΔCt`` / ``ΔΔCt`` 的 ``unit="Ct"``，相对表达量 ``unit="无量纲"``；
  ``note`` 带 ``n / 有效 / SD / 内参Ct / 校准组``；
- **QC 摘要与口径**不进长表（嵌套结构），由 :func:`result_summary_text` 写进记录的
  ``summary`` / ``notes`` 文本；
- **仪器诊断字段**（熔解峰、基线、阈值、flags、扩增状态、原始 Ct 等）**不进记录**，
  它们是原始仪器数据，留在 ``.xls``。

``series`` 命名是记录层 qPCR 数据的稳定约定：用户在下拉/表格里看到的就是
``Vtg·Ct``、``Vtg·相对表达量`` 这类中文标签。

纯函数、不落盘：落盘由 ``adapters/storage`` 的记录通道做。
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, Optional

from .model import STATUS_VALID

#: 每孔行的 series（固定）。
SERIES_WELL_CT = "Ct"

#: 组级聚合指标（中文标签，直接给人看）。
METRIC_CT = "Ct"
METRIC_DCT = "ΔCt"
METRIC_DDCT = "ΔΔCt"
METRIC_REL_EXPR = "相对表达量"
METRICS = (METRIC_CT, METRIC_DCT, METRIC_DDCT, METRIC_REL_EXPR)

#: 设计侧缺组别时的占位（``normalize_row`` 要求 group 非空）。
UNGROUPED = "未分组"

UNIT_CT = "Ct"
UNIT_DIMENSIONLESS = "无量纲"

#: ``note`` 里 ``键=值`` 的分隔符（半角等号 + 全角分号，便于人读也便于解析）。
_NOTE_SEP = "；"
_NOTE_EQ = "="


def series_name(gene: str, metric: str) -> str:
    """组×基因聚合行的 series：``基因·指标``。"""
    return f"{gene}·{metric}"


def _text(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _num_text(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _note(pairs: Iterable[tuple[str, Any]]) -> str:
    return _NOTE_SEP.join(
        f"{key}{_NOTE_EQ}{value}"
        for key, value in pairs
        if value is not None and str(value) != ""
    )


def parse_note(note: Any) -> Dict[str, str]:
    """``基因=Vtg；状态=有效`` → ``{"基因": "Vtg", "状态": "有效"}``。"""
    info: Dict[str, str] = {}
    for part in str(note or "").split(_NOTE_SEP):
        if _NOTE_EQ not in part:
            continue
        key, value = part.split(_NOTE_EQ, 1)
        key = key.strip()
        if key:
            info[key] = value.strip()
    return info


def _payload(result: Any) -> Mapping[str, Any]:
    if isinstance(result, Mapping):
        return result
    to_dict = getattr(result, "to_dict", None)
    if to_dict is None:
        raise TypeError("result 既不是 QpcrResult 也不是 qpcr-results 的 dict")
    return to_dict()


def result_to_rows(result: Any) -> List[Dict[str, Any]]:
    """``QpcrResult``（或其 ``to_dict()``）→ 记录长表行。

    行为约定：

    1. 先写每孔行（``series="Ct"``），跳过没有孔位的行；
    2. 再写每个「组 × 基因」的聚合行，顺序沿用 ``groups``；
    3. 每个值可能是 ``None``（如无有效孔、无校准组），记录层允许空值；
    4. 输入既不是对象也无 ``to_dict()`` 时抛 ``TypeError``。
    """
    data = _payload(result)
    rows: List[Dict[str, Any]] = []

    for well in data.get("wells") or []:
        if not isinstance(well, Mapping):
            continue
        well_id = _text(well.get("well"))
        if well_id is None:
            continue
        note_parts = [
            ("基因", _text(well.get("gene")) or "—"),
            ("状态", _text(well.get("status")) or "—"),
        ]
        if well.get("dilution") is not None:
            note_parts.append(("稀释度", _num_text(well.get("dilution"))))
        if _text(well.get("well_type")):
            note_parts.append(("类型", _text(well.get("well_type"))))
        # b-1655 F3：保留设计组身份与生物学重复序号（两层逐基因板按它们配对）。
        if _text(well.get("design_group_key")):
            note_parts.append(("设计组", _text(well.get("design_group_key"))))
        if well.get("bio_index") is not None:
            note_parts.append(("生物重复", _num_text(well.get("bio_index"))))
        join_status = _text(well.get("join_status"))
        if join_status and join_status != "matched":
            note_parts.append(("join", join_status))
        if well.get("aggregation_included") is False:
            note_parts.append(("跳孔", _text(well.get("skip_reason")) or "—"))
        rows.append(
            {
                "group": _text(well.get("group_label")) or UNGROUPED,
                "series": SERIES_WELL_CT,
                "value": well.get("ct"),
                "unit": UNIT_CT,
                "replicate": _text(well.get("repeat")),
                "sample": well_id,
                "note": _note(note_parts),
            }
        )

    for group in data.get("groups") or []:
        if not isinstance(group, Mapping):
            continue
        label = _text(group.get("group"))
        gene = _text(group.get("gene"))
        if label is None or gene is None:
            continue
        base = [("n", group.get("n")), ("有效", group.get("valid"))]
        if group.get("sd") is not None:
            base.append(("SD", _num_text(group.get("sd"))))
        if group.get("calibrator"):
            base.append(("校准组", "是"))

        def add(
            metric: str,
            value: Any,
            unit: str,
            extra: list[tuple[str, Any]],
            *,
            always: bool = False,
        ) -> None:
            # Ct 行总是写（valid=0 时 value 为空），保证「组 × 基因」的身份与
            # n/有效 不丢；其它指标为空表示该口径不适用，不写。
            if value is None and not always:
                return
            rows.append(
                {
                    "group": label,
                    "series": series_name(gene, metric),
                    "value": value,
                    "unit": unit,
                    "replicate": None,
                    "sample": None,
                    "note": _note(base + extra),
                }
            )

        add(METRIC_CT, group.get("mean_ct"), UNIT_CT, [], always=True)
        add(METRIC_DCT, group.get("dct"), UNIT_CT, [("内参Ct", _num_text(group.get("ref_ct")))])
        add(METRIC_DDCT, group.get("ddct"), UNIT_CT, [])
        add(METRIC_REL_EXPR, group.get("rel_expr"), UNIT_DIMENSIONLESS, [("公式", "2^(−ΔΔCt)")])

    return rows


def result_summary_text(result: Any) -> str:
    """QC + 口径摘要（写进记录的 ``summary`` / ``notes`` 文本）。

    长表装不下嵌套 ``qc`` / ``spec``，但跳孔原因、污染、判读存疑、校准组、
    内参与公式是复查必需，所以全部落到这段自由文本。
    """
    data = _payload(result)
    qc = data.get("qc") or {}
    spec = data.get("spec") or {}
    lines = ["qPCR 聚合结果（探索口径，论文数值以最终确认为准）"]

    refs = spec.get("reference_genes") or []
    if refs:
        lines.append(
            f"- 内参：{'、'.join(str(item) for item in refs)}"
            f"（聚合口径 {spec.get('reference_agg') or '—'}）"
        )
    calibrators = qc.get("calibrators") or spec.get("calibrator_groups") or []
    lines.append(f"- 校准组：{'、'.join(str(item) for item in calibrators) if calibrators else '无'}")
    if spec.get("formula"):
        lines.append(f"- 公式：{spec['formula']}")

    skipped = qc.get("skipped_wells") or []
    lines.append(f"- 跳孔：{len(skipped)} 孔")
    for item in skipped:
        if not isinstance(item, Mapping):
            continue
        lines.append(
            f"  · {item.get('well') or '—'}（{item.get('group') or '—'} / "
            f"{item.get('gene') or '—'}，{item.get('status') or '—'}）：{item.get('reason') or ''}"
        )
    for key, label in (
        ("contamination", "NTC/NRT 污染"),
        ("suspect_readings", "判读存疑"),
        ("missing_in_result", "设计有、结果无"),
        ("missing_in_design", "结果有、设计无"),
        ("duplicate_in_design", "设计内同孔重复"),
        ("warnings", "警告"),
    ):
        values = qc.get(key) or []
        if values:
            lines.append(f"- {label}：{'；'.join(str(item) for item in values)}")
    source = data.get("source")
    if source:
        lines.append(f"- 来源：{source}")
    return "\n".join(lines)


def _to_float(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _to_int(value: Any) -> Optional[int]:
    number = _to_float(value)
    return None if number is None else int(number)


def rows_to_result(rows: Optional[Iterable[Mapping[str, Any]]]) -> Dict[str, Any]:
    """记录长表 → ``qpcr-results`` 形状（``to_dict()`` 同构，供 GUI 回看）。

    只还原长表里有的东西：每孔 ``well / ct / status / group_label / gene /
    dilution / repeat / join_status / 跳孔``，以及组×基因的
    ``mean_ct / sd / ref_ct / dct / ddct / rel_expr``。仪器诊断字段与完整
    ``qc`` 列表不在长表里，因此返回的 ``qc`` 只含从每孔可推导的部分。
    """
    wells: List[Dict[str, Any]] = []
    groups: Dict[tuple[str, str], Dict[str, Any]] = {}
    calibrators: List[str] = []

    for row in rows or []:
        if not isinstance(row, Mapping):
            continue
        group = _text(row.get("group")) or UNGROUPED
        series = _text(row.get("series")) or ""
        note = parse_note(row.get("note"))

        if series == SERIES_WELL_CT:
            well_id = _text(row.get("sample"))
            if well_id is None:
                continue
            status = note.get("状态")
            skipped = "跳孔" in note
            wells.append(
                {
                    "well": well_id,
                    "ct": _to_float(row.get("value")),
                    "status": "" if status in (None, "—") else status,
                    "group_label": None if group == UNGROUPED else group,
                    "gene": None if note.get("基因") in (None, "—") else note.get("基因"),
                    "dilution": _to_float(note.get("稀释度")),
                    "repeat": _text(row.get("replicate")),
                    "well_type": None if note.get("类型") in (None, "—") else note.get("类型"),
                    # b-1655 F3：从 note 还原设计组身份 / 生物学重复（旧记录缺键 → None）。
                    "design_group_key": note.get("设计组"),
                    "bio_index": _to_int(note.get("生物重复")),
                    "join_status": note.get("join") or "matched",
                    "included": not skipped,
                    "aggregation_included": not skipped,
                    "skip_reason": note.get("跳孔"),
                }
            )
            continue

        if "·" not in series:
            continue
        gene, metric = series.split("·", 1)
        gene, metric = gene.strip(), metric.strip()
        if not gene or metric not in METRICS:
            continue
        entry = groups.setdefault(
            (group, gene),
            {
                "group": group,
                "gene": gene,
                "n": None,
                "valid": None,
                "mean_ct": None,
                "sd": None,
                "ref_ct": None,
                "dct": None,
                "ddct": None,
                "rel_expr": None,
                "calibrator": False,
            },
        )
        value = _to_float(row.get("value"))
        if metric == METRIC_CT:
            entry["mean_ct"] = value
            entry["n"] = _to_int(note.get("n"))
            entry["valid"] = _to_int(note.get("有效"))
            entry["sd"] = _to_float(note.get("SD"))
        elif metric == METRIC_DCT:
            entry["dct"] = value
            entry["ref_ct"] = _to_float(note.get("内参Ct"))
        elif metric == METRIC_DDCT:
            entry["ddct"] = value
        elif metric == METRIC_REL_EXPR:
            entry["rel_expr"] = value
        if note.get("校准组") == "是":
            entry["calibrator"] = True
            if group not in calibrators:
                calibrators.append(group)

    skipped_wells = [
        {
            "well": well["well"],
            "group": well["group_label"],
            "gene": well["gene"],
            "status": well["status"],
            "reason": well["skip_reason"],
        }
        for well in wells
        if not well["aggregation_included"]
    ]
    return {
        "wells": wells,
        "groups": list(groups.values()),
        "qc": {
            "skipped_wells": skipped_wells,
            "status_counts": _status_counts(wells),
            "calibrator_missing": not calibrators,
            "calibrators": calibrators,
            "contamination": [],
            "suspect_readings": [],
            "missing_in_result": [],
            "missing_in_design": [],
            "duplicate_in_design": [],
            "warnings": [],
        },
        "spec": {"calibrator_groups": list(calibrators)},
        "source": "record",
        "exploratory": True,
        "note": "从实验记录长表还原",
    }


def _status_counts(wells: List[Mapping[str, Any]]) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for well in wells:
        status = well.get("status") or ""
        if status:
            counts[status] = counts.get(status, 0) + 1
    return counts


__all__ = [
    "SERIES_WELL_CT",
    "METRIC_CT",
    "METRIC_DCT",
    "METRIC_DDCT",
    "METRIC_REL_EXPR",
    "METRICS",
    "UNGROUPED",
    "UNIT_CT",
    "UNIT_DIMENSIONLESS",
    "series_name",
    "parse_note",
    "result_to_rows",
    "rows_to_result",
    "result_summary_text",
]
