"""统计输入表投影的公共工具（纯函数，无格式名）。

本模块只放各投影共用的**行归一 / 查表 / 空值校验 / 重复槽位**逻辑；
具体表头与形状在同包 ``toxfig_tables`` / ``qpcr_tables`` / ``sci_figure_tables``。
"""

from __future__ import annotations

from typing import Any, Iterable, Optional, Sequence

from core.design.experiment_record import DATA_COLUMNS, normalize_rows

Row = dict[str, Any]


def tidy_rows(rows: Optional[Iterable[Any]]) -> list[Row]:
    """复用实验记录的归一逻辑：未知列 / 缺列 / 空 group·series / 非数字 value
    都在这里抛出带行号的 ``ValueError``。"""
    return normalize_rows(rows)


def table(
    header: Sequence[Any], rows: Iterable[Sequence[Any]], **extra: Any
) -> dict[str, Any]:
    """投影结果的统一形状：``{"header": [...], "rows": [[...], ...], **extra}``。"""
    payload: dict[str, Any] = {
        "header": [str(cell) for cell in header],
        "rows": [list(row) for row in rows],
    }
    payload.update(extra)
    return payload


def ordered_unique(values: Iterable[Any]) -> list[Any]:
    seen: set[Any] = set()
    out: list[Any] = []
    for value in values:
        if value not in seen:
            seen.add(value)
            out.append(value)
    return out


def series_labels(rows: Sequence[Row]) -> list[str]:
    return ordered_unique(row["series"] for row in rows)


def pick_series(
    rows: Sequence[Row], series: Optional[str], *, family: str
) -> list[Row]:
    """按 ``series``（指标）过滤；未指定时要求只有一个指标。

    投影到「一组/一列一个值」的形状（wide / xy / 曲线）时，多个指标塞进同一张
    表会互相覆盖，所以这里要求调用方显式选择。
    """
    labels = series_labels(rows)
    if series is None:
        if not labels:
            raise ValueError(f"{family} 投影需要至少一行数据")
        if len(labels) > 1:
            raise ValueError(
                f"{family} 投影一次只能投一个指标；长表里有 {labels!r}，"
                f"请用 series= 指定"
            )
        return list(rows)
    if series not in labels:
        raise ValueError(
            f"{family} 投影找不到指标 {series!r}；可用：{labels!r}"
        )
    return [row for row in rows if row["series"] == series]


def require_column(column: str, *, family: str) -> str:
    if column not in DATA_COLUMNS:
        raise ValueError(
            f"{family} 投影的列名 {column!r} 不在长表里；可用：{list(DATA_COLUMNS)}"
        )
    return column


def parse_number(text: Any, *, where: str, hint: str) -> float:
    """把文本列解析成数字；空值与非数字都给可读错误（带行号由 ``where`` 给）。"""
    if text is None or str(text).strip() == "":
        raise ValueError(f"{where} 为空，{hint}")
    try:
        return float(str(text).strip())
    except ValueError:
        raise ValueError(f"{where} 不是数字：{text!r}；{hint}") from None


def require_value(row: Row, line_no: int, *, family: str) -> float:
    value = row.get("value")
    if value is None:
        raise ValueError(
            f"第 {line_no} 行 value 为空，{family} 投影不接受空值"
            f"（缺测应整行不出现）"
        )
    return float(value)


def _replicate_slot(row: Row) -> Optional[int]:
    text = row.get("replicate")
    if text is None or str(text).strip() == "":
        return None
    try:
        return int(str(text).strip())
    except ValueError:
        return None


def fill_slots(
    rows: Sequence[Row], reps: int, *, label: str, family: str
) -> list[Row]:
    """把一个 (组, 时间/日龄) 下的行放进 ``1..reps`` 的固定槽位。

    - 行数必须**恰好**等于模板固定的重复数；不足/超出都报可读错误；
    - 有 ``replicate`` 数字时按它归位（必须落在 1..reps、不能重复）；
    - 没有 ``replicate`` 的行按出现顺序补进空槽。
    """
    if len(rows) != reps:
        raise ValueError(
            f"{family} 的 {label} 有 {len(rows)} 个重复，模板固定 {reps} 个"
        )
    slots: dict[int, Row] = {}
    unnamed: list[Row] = []
    for row in rows:
        slot = _replicate_slot(row)
        if slot is None:
            unnamed.append(row)
            continue
        if not 1 <= slot <= reps:
            raise ValueError(
                f"{family} 的 {label} 重复编号 {slot} 超出 1..{reps}"
            )
        if slot in slots:
            raise ValueError(
                f"{family} 的 {label} 重复编号 {slot} 出现两次"
            )
        slots[slot] = row
    free = [slot for slot in range(1, reps + 1) if slot not in slots]
    if len(unnamed) != len(free):
        raise ValueError(
            f"{family} 的 {label} 重复槽位对不上："
            f"已编号 {sorted(slots)}，未编号 {len(unnamed)} 行"
        )
    for slot, row in zip(free, unnamed):
        slots[slot] = row
    return [slots[slot] for slot in range(1, reps + 1)]


__all__ = [
    "Row",
    "fill_slots",
    "ordered_unique",
    "parse_number",
    "pick_series",
    "require_column",
    "require_value",
    "series_labels",
    "table",
    "tidy_rows",
]
