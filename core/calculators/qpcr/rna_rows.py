"""RNA 测量 ↔ 实验记录长表（b-631）。

RNA 测量并进实验记录层后，一条记录 = 一批（一次拍照一条）：照片 / 日期 / 来源
是记录级元信息，对批内所有行生效；批内每一行 = 组（下拉自 design.groups）+
仪器名 + 孔位 + 全部指标（原始吸光度 230/260/280、260/280、260/230 与浓度）。

长表只有七列，所以一行的「全部指标」拆成多条长表行：``series`` 是指标名，
``value`` 是该指标数值，``replicate`` 是批内行号；仪器名与孔位写进 ``note``，
组写 ``group``。``sample`` 列在 RNA 记录里不再承担「样本名」概念（用户口径），
只保留给旧 ``rna_measurements`` 转记录时的 ``sample_id`` 兼容。

blank 对照**不入库**：表格里可以出现 blank 行，但 :func:`rna_batch_to_rows`
直接跳过，不产长表行。
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Optional

from .record_rows import UNGROUPED, parse_note

#: RNA 指标（series 名, 单位）。顺序 = 表格列序。
RNA_METRICS: tuple[tuple[str, str], ...] = (
    ("A230", "Abs"),
    ("A260", "Abs"),
    ("A280", "Abs"),
    ("A260/280", "无量纲"),
    ("A260/230", "无量纲"),
    ("浓度", "ng/µL"),
)

RNA_SERIES = tuple(name for name, _unit in RNA_METRICS)
_RNA_UNITS = dict(RNA_METRICS)

#: 批内行允许的字段（``values`` 子字典优先，也接受平铺的指标键）。
_ROW_FIELDS = ("group", "instrument", "well", "blank", "values")

_NOTE_SEP = "；"
_NOTE_EQ = "="


def _text(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _number(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number


def _note(pairs: Iterable[tuple[str, Any]]) -> Optional[str]:
    text = _NOTE_SEP.join(
        f"{key}{_NOTE_EQ}{value}"
        for key, value in pairs
        if value is not None and str(value) != ""
    )
    return text or None


def metric_rows(
    *,
    group: str,
    replicate: Any,
    note: Optional[str],
    values: Mapping[str, Any],
    sample: Optional[str] = None,
) -> list[dict[str, Any]]:
    """把一行的全部指标拆成长表行；空指标不写，全空返回空列表。"""
    rows: list[dict[str, Any]] = []
    for series, unit in RNA_METRICS:
        value = _number(values.get(series))
        if value is None:
            continue
        rows.append(
            {
                "group": group,
                "series": series,
                "value": value,
                "unit": unit,
                "replicate": None if replicate is None else str(replicate),
                "sample": sample,
                "note": note,
            }
        )
    return rows


def rna_batch_to_rows(
    batch: Mapping[str, Any], *, keep_blank: bool = False
) -> list[dict[str, Any]]:
    """RNA 批量表格 → 记录长表。

    ``batch`` 形状::

        {"source": "照片", "rows": [
            {"group": "BC 空白对照", "instrument": "Nanodrop", "well": "A3",
             "blank": false, "values": {"A230": 0.1, "浓度": 22.6}},
            ...
        ]}

    - ``group`` 由界面下拉自 design.groups 选出；
    - ``instrument`` / ``well`` / ``notes`` 写进每条的 ``note``；
    - ``blank`` 行默认**直接跳过**（blank 对照不入库）；b-1604 F18② 起 CLI
      ``qpcr rna add`` 传 ``keep_blank=True``，blank 行保留并在 note 写 ``空白=是``；
    - 行内显式 ``replicate`` 优先，否则按批内行序 ``index+1``；
    - 同一批的所有行共享记录级日期 / 照片 / 来源，不在这里重复。
    """
    source = _text(batch.get("source")) or None
    out: list[dict[str, Any]] = []
    for index, row in enumerate(batch.get("rows") or []):
        if not isinstance(row, Mapping):
            continue
        is_blank = bool(row.get("blank"))
        if is_blank and not keep_blank:
            continue
        values = row.get("values")
        if not isinstance(values, Mapping):
            values = {series: row.get(series) for series in RNA_SERIES}
        if all(_number(values.get(series)) is None for series in RNA_SERIES):
            continue
        group = _text(row.get("group")) or UNGROUPED
        explicit_rep = _text(row.get("replicate"))
        replicate: Any = explicit_rep if explicit_rep is not None else index + 1
        note = _note(
            (
                ("仪器", _text(row.get("instrument"))),
                ("孔位", _text(row.get("well"))),
                ("来源", source),
                ("备注", _text(row.get("notes"))),
                ("空白", "是" if is_blank else None),
            )
        )
        out.extend(
            metric_rows(
                group=group,
                replicate=replicate,
                note=note,
                values=values,
            )
        )
    return out


def rows_to_rna_batch(rows: Optional[Iterable[Mapping[str, Any]]]) -> dict[str, Any]:
    """记录长表 → RNA 批量表格形状（供编辑回填 / 旧端点列出）。"""
    buckets: dict[int, dict[str, Any]] = {}
    order: list[int] = []
    source = None
    for row in rows or []:
        if not isinstance(row, Mapping):
            continue
        series = _text(row.get("series"))
        if series not in RNA_SERIES:
            continue
        try:
            index = int(str(row.get("replicate") or "1"))
        except (TypeError, ValueError):
            index = 1
        entry = buckets.get(index)
        if entry is None:
            note = parse_note(row.get("note"))
            entry = {
                "group": _text(row.get("group")) or UNGROUPED,
                "instrument": note.get("仪器") or "",
                "well": note.get("孔位") or "",
                "blank": note.get("空白") == "是",
                "values": {},
            }
            buckets[index] = entry
            order.append(index)
            source = source or note.get("来源")
        entry["values"][series] = _number(row.get("value"))
    return {
        "source": source or "手打",
        "rows": [buckets[index] for index in sorted(order)],
    }


def rna_measurement_to_rows(measurement: Mapping[str, Any]) -> list[dict[str, Any]]:
    """旧 ``rna_measurements`` 单条 → 记录长表（兼容旧端点 / 未清存量）。

    ``sample_id`` 落 ``sample`` 列（仅兼容用，界面不展示），来源写 ``note``。
    """
    values: dict[str, Any] = {"浓度": measurement.get("concentration_ng_ul")}
    if measurement.get("a260_280") is not None:
        values["A260/280"] = measurement.get("a260_280")
    if measurement.get("a260_230") is not None:
        values["A260/230"] = measurement.get("a260_230")
    sample_id = _text(measurement.get("sample_id"))
    note = _note(
        (
            ("来源", _text(measurement.get("source"))),
            ("备注", _text(measurement.get("notes"))),
        )
    )
    return metric_rows(
        group=UNGROUPED,
        replicate=1,
        note=note,
        values=values,
        sample=sample_id,
    )


def rows_to_rna_measurement(rows: Optional[Iterable[Mapping[str, Any]]]) -> Optional[dict[str, Any]]:
    """记录长表 → 旧 ``rna_measurements`` 单条形状（旧 GET 端点兼容）。"""
    values: dict[str, float] = {}
    sample_id = None
    note: dict[str, str] = {}
    for row in rows or []:
        if not isinstance(row, Mapping):
            continue
        series = _text(row.get("series"))
        if series not in RNA_SERIES:
            continue
        number = _number(row.get("value"))
        if number is not None:
            values[series] = number
        sample_id = sample_id or _text(row.get("sample"))
        note = note or parse_note(row.get("note"))
    if not values and not sample_id:
        return None
    out: dict[str, Any] = {
        "sample_id": sample_id or (note.get("样品") or "—"),
        "concentration_ng_ul": values.get("浓度"),
        "a260_280": values.get("A260/280"),
        "a260_230": values.get("A260/230"),
        "source": note.get("来源") or "手打",
        "notes": note.get("备注"),
    }
    # b-1604 F18②：原始吸光度与孔位 / blank 读回（旧记录缺这些 series 时不写该键）。
    if values.get("A230") is not None:
        out["a230"] = values.get("A230")
    if values.get("A260") is not None:
        out["a260"] = values.get("A260")
    if values.get("A280") is not None:
        out["a280"] = values.get("A280")
    if note.get("孔位"):
        out["well"] = note.get("孔位")
    if note.get("空白") == "是":
        out["blank"] = True
    return out


def rows_to_rna_measurements(
    rows: Optional[Iterable[Mapping[str, Any]]],
) -> list[dict[str, Any]]:
    """记录长表 → 每批内**每一行**一条旧 ``rna_measurements`` 形状（b-634）。

    ``rows_to_rna_measurement`` 会把整条多行记录折叠成一条（后行覆盖前行）；
    旧 GET 端点要让批量记录**逐行**显示，所以先按 ``replicate`` 分组，再逐组转换。
    用户模型只有组和重复（b-641）：组名只进 ``group`` 键，不再冒充 ``sample_id``；
    ``sample_id`` 只留给老记录里真实录入过的样本名（界面不展示）。
    """
    buckets: dict[tuple[int, str], list[Mapping[str, Any]]] = {}
    groups: dict[tuple[int, str], str] = {}
    order: list[tuple[int, str]] = []
    for row in rows or []:
        if not isinstance(row, Mapping):
            continue
        series = _text(row.get("series"))
        if series not in RNA_SERIES:
            continue
        try:
            index = int(str(row.get("replicate") or "1"))
        except (TypeError, ValueError):
            index = 1
        group = _text(row.get("group")) or ""
        # b-1604 F18②：同批可有多个组共用同一重复号（如每组 repeat 1..3），
        # 桶键 = (replicate, group)；旧记录 group 恒同 → 行为不变。
        key = (index, group)
        if key not in buckets:
            buckets[key] = []
            groups[key] = group
            order.append(key)
        buckets[key].append(row)

    out: list[dict[str, Any]] = []
    for key in order:
        index, _ = key
        measurement = rows_to_rna_measurement(buckets[key])
        if measurement is None:
            continue
        group = groups.get(key) or ""
        if group:
            measurement["group"] = group
        measurement["replicate"] = index
        out.append(measurement)
    return out


def measurement_group(measurement: Mapping[str, Any]) -> str:
    """一条旧形状测量的有效组名（b-641）。

    新记录只写 ``group``；老记录（``qpcr rna add --sample``）的 group 是占位
    「未分组」，真实标识只在 ``sample_id`` 里——此时用后者兜底，避免把老记录
    全并成一组。界面不出现「样本名」概念，这里只是兼容老数据的取值规则。
    """
    group = _text(measurement.get("group"))
    sample = _text(measurement.get("sample_id"))
    if group and group != UNGROUPED:
        return group
    if sample and sample != "—":
        return sample
    return group or ""


__all__ = [
    "RNA_METRICS",
    "RNA_SERIES",
    "measurement_group",
    "metric_rows",
    "rna_batch_to_rows",
    "rows_to_rna_batch",
    "rna_measurement_to_rows",
    "rows_to_rna_measurement",
    "rows_to_rna_measurements",
]
