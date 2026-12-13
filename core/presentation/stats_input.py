"""统计输入表的规范构造与描述（阶段 2a · b-579）。

**内部真源只有一套**：``core.design.experiment_record`` 的通用长表
``group, series, value, unit, replicate, sample, note``〔事实 ·
``core/design/experiment_record.py:37``〕。本模块不另建输入形状，只把这张表
**规范化 + 描述**，供各外部工具的投影层（``core/*/adapters/``）消费。

- ``build_stats_input(rows, derived_rows=...)``：输入实验记录的 rows（实测），
  可选再给一组派生行，输出
  ``{"rows": 规范化长表, "description": 描述}``。两批行在长表里用 ``source``
  列区分（``measured`` / ``derived``，b-868）——派生值不再混进实测行；
- ``describe_stats_input(rows)``：只要描述（行列数 / 指标列表 / 分组列表）。

校验全部复用 ``normalize_rows``〔事实 · ``experiment_record.py:179``〕：
未知列、缺必填列、``group`` / ``series`` 为空、``value`` 不是数字都会抛
``ValueError``（消息带行号）。**这里不复制一份校验逻辑**。

本模块**不出现任何外部工具名**（原则 1：具体格式名只许落在
``core/*/adapters/``）；表头投影见 ``core/presentation/adapters/stats_inputs/``。
"""

from __future__ import annotations

from typing import Any, Iterable, Optional

from core.design.experiment_record import (
    DATA_COLUMNS,
    describe_rows,
    normalize_rows,
)

#: 描述里额外给出的分组维度（``describe_rows`` 只给 series）。
GROUP_COLUMN = "group"

#: 长表 ``source`` 列的取值（b-868）：实测行 / 派生行。派生公式现算、不落盘，
#: 但统计输入里必须让下游一眼分得清来源。
SOURCE_MEASURED = "measured"
SOURCE_DERIVED = "derived"
SOURCE_COLUMN = "source"


def _ordered_unique(values: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for value in values:
        if value not in seen:
            seen.add(value)
            out.append(value)
    return out


def build_stats_input(
    rows: Optional[Iterable[Any]],
    *,
    derived_rows: Optional[Iterable[Any]] = None,
) -> dict[str, Any]:
    """规范化实验记录长表，并返回长表本体与描述。

    ``rows`` 是实测行；``derived_rows`` 是公式派生行（可选）。两批行都过
    ``normalize_rows``，然后各自在行内加 ``source`` 列（``measured`` /
    ``derived``），让下游能区分来源。不给 ``derived_rows`` 时全部按实测处理
    （旧调用行为不变）。

    ``DATA_COLUMNS`` 仍是那 7 列：``source`` 是**统计输入这一层**补的来源标记，
    不写回记录、也不进落盘契约。
    """
    measured = normalize_rows(rows)
    for row in measured:
        row[SOURCE_COLUMN] = SOURCE_MEASURED
    derived = normalize_rows(derived_rows) if derived_rows else []
    for row in derived:
        row[SOURCE_COLUMN] = SOURCE_DERIVED
    normalized = measured + derived
    description = describe_rows(normalized)
    # ``describe_rows`` 的契约只含 series；这里补上分组列表，不重算已有字段。
    description["groups"] = _ordered_unique(
        row[GROUP_COLUMN] for row in normalized
    )
    description["sources"] = {
        SOURCE_MEASURED: len(measured),
        SOURCE_DERIVED: len(derived),
    }
    return {"rows": normalized, "description": description}


def describe_stats_input(rows: Optional[Iterable[Any]]) -> dict[str, Any]:
    """只要规范化后的描述（行列数 / 指标列表 / 分组列表）。"""
    return build_stats_input(rows)["description"]


__all__ = [
    "DATA_COLUMNS",
    "GROUP_COLUMN",
    "SOURCE_COLUMN",
    "SOURCE_DERIVED",
    "SOURCE_MEASURED",
    "build_stats_input",
    "describe_stats_input",
]
