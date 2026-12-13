"""板标签映射（b-401）：完整标签派生与「位次 → 注释 → 取值」三层对应。

单一来源在 core：SVG 孔内文字、7 列 CSV 的组别列、组列表与导出的
``<板名>-labels.json`` 都从这里取同一份口径，不各自拼一遍。

- 完整标签 = 前缀 + ``-`` + 生物学重复号 + ``-`` + 技术重复号（``objects.full_label``）；
- 前缀按 ``-`` 分段（``objects.split_segments``），空位 ``null`` / ``空`` 渲染为 ``—``；
- 两层编号来自 ``group_roles``（b-384），不另算一套。

本模块只做数据组装，不做 I/O；落盘 / 读取见 ``adapters/plate_labels.py``。
"""

from __future__ import annotations

import json
from typing import Any, Optional

from core.design.objects import (
    AUTO_SEGMENT_NAMES,
    full_label,
    is_placeholder_segment,
    split_segments,
)
from core.json_safe import json_safe

from .model import PlateBoard


def _as_board(subject: Any):
    if hasattr(subject, "rows") and hasattr(subject, "well"):
        return subject
    return PlateBoard(subject)


def _segment_count(board: Any) -> int:
    resolver = getattr(board, "segment_count", None)
    return int(resolver()) if callable(resolver) else 0


def _segment_notes(board: Any, count: int) -> list[str]:
    notes = list(getattr(board, "segment_notes", lambda: [])())
    return (notes + [""] * count)[:count]


def full_label_of(board: Any, well: str) -> Optional[str]:
    """孔 → 完整标签；无此孔或单层旧组按 ``前缀-序号`` 退回。"""
    resolver = getattr(board, "_plate", None)
    if resolver is not None and callable(getattr(resolver, "full_label_of", None)):
        return resolver.full_label_of(well)
    group = board.group_of(well)
    if group is None:
        return None
    roles = board.replicate_roles(well)
    if roles is not None:
        return full_label(group.alias or group.name, roles[0], roles[1])
    index = board.replicate_index(well)
    if index is None:
        return group.alias or group.name
    return f"{group.alias or group.name}-{index}"


def group_label_map(board: Any, group_id: str) -> dict[str, str]:
    """某组的孔 → 完整标签（按组内方向排序后的成员顺序）。"""
    labels: dict[str, str] = {}
    for well in board.members(group_id):
        label = full_label_of(board, well)
        if label is not None:
            labels[well] = label
    return labels


def build_label_map(subject: Any) -> dict[str, Any]:
    """构件机器可读映射：前缀位数、逐位注释、每组完整标签、位次三层对应。"""
    board = _as_board(subject)
    plate = getattr(board, "_plate", subject)
    segment_count = _segment_count(board)
    notes = _segment_notes(board, segment_count)

    groups: list[dict[str, Any]] = []
    well_labels: dict[str, str] = {}
    for group in board.groups():
        labels = group_label_map(board, group.id)
        well_labels.update(labels)
        ordered = list(labels.values())
        groups.append(
            {
                "id": group.id,
                "name": group.name,
                "prefix": group.alias or group.name,
                "segments": split_segments(group.alias or group.name),
                "labels": labels,
                "label_range": (
                    [ordered[0], ordered[-1]] if ordered else []
                ),
                "color": group.color,
            }
        )

    positions: list[dict[str, Any]] = []
    for index in range(segment_count):
        values: list[str] = []
        for group in board.groups():
            alias = group.alias
            if alias is None:
                continue
            segments = split_segments(alias)
            if index >= len(segments):
                continue
            value = segments[index]
            if value not in values:
                values.append(value)
        positions.append(
            {
                "index": index + 1,
                "note": notes[index] if index < len(notes) else "",
                "values": values,
                "placeholders": [value for value in values if is_placeholder_segment(value)],
                "auto": False,
            }
        )

    bio_values: list[str] = []
    tech_values: list[str] = []
    for well in well_labels:
        roles = board.replicate_roles(well)
        if roles is None:
            continue
        for value, bucket in ((roles[0], bio_values), (roles[1], tech_values)):
            text = str(value)
            if text not in bucket:
                bucket.append(text)
    auto_values = (sorted(bio_values, key=int), sorted(tech_values, key=int))
    for offset, name in enumerate(AUTO_SEGMENT_NAMES):
        values = [str(value) for value in auto_values[offset]]
        positions.append(
            {
                "index": segment_count + offset + 1,
                "note": name,
                "values": values,
                "placeholders": [],
                "auto": True,
            }
        )

    return {
        "plate": getattr(plate, "id", None),
        "name": getattr(plate, "name", None),
        "segment_count": segment_count,
        "segment_notes": notes,
        "auto_segment_names": list(AUTO_SEGMENT_NAMES),
        "groups": groups,
        "well_labels": well_labels,
        "positions": positions,
    }


def label_map_json(subject: Any) -> str:
    """映射的 JSON 文本（UTF-8 友好；末尾换行）。"""
    return json.dumps(json_safe(build_label_map(subject)), ensure_ascii=False, indent=2) + "\n"


__all__ = [
    "build_label_map",
    "full_label_of",
    "group_label_map",
    "label_map_json",
]
