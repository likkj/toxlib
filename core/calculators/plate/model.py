"""``PlateBoard``：用对象模型里的 ``Plate`` 实现 ``BoardView`` 的只读视图。

视图**实时读** plate（不缓存），编辑后无需重建。``members`` / ``replicate_index``
的排序一律调用 ``core.design.objects.well_sort_key``——排序逻辑只此一处（D-25）。
孔记录里未设置的 ``gene`` / ``dilution`` / ``well_type`` / ``note`` 取所属组默认（08 §4）。

不做 I/O、不打印。
"""

from __future__ import annotations

from typing import Optional

from core.design.objects import (
    is_placeholder_segment,
    split_segments,
    group_roles,
    well_sort_key,
)

from .ports import GroupView, WellCell

ROWS = "ABCDEFGH"
COLS = 12


def well_name(row: int, col: int) -> Optional[str]:
    """0 起的 ``(row, col)`` → ``"A1"``；越界返回 ``None``。"""
    if 0 <= row < len(ROWS) and 0 <= col < COLS:
        return f"{ROWS[row]}{col + 1}"
    return None


def _pick(record, group, attr: str):
    value = getattr(record, attr, None)
    if value is not None:
        return value
    return getattr(group, attr, None) if group is not None else None


class PlateBoard:
    """``core.design.objects.Plate`` 的 ``BoardView`` 实现。"""

    def __init__(self, plate: object) -> None:
        self._plate = plate

    # ---- BoardView ------------------------------------------------------ #

    def rows(self) -> int:
        return len(ROWS)

    def cols(self) -> int:
        return COLS

    def well(self, row: int, col: int) -> Optional[WellCell]:
        name = well_name(row, col)
        if name is None:
            return None
        record = self._record(name)
        if record is None:
            return None
        group = self._group(record.group_id)
        return WellCell(
            well=name,
            group_id=record.group_id,
            gene=_pick(record, group, "gene"),
            dilution=_pick(record, group, "dilution"),
            well_type=_pick(record, group, "well_type"),
            note=_pick(record, group, "note"),
        )

    def group_of(self, well: str) -> Optional[GroupView]:
        record = self._record(well)
        if record is None:
            return None
        return self._view(record.group_id)

    def groups(self) -> list[GroupView]:
        return [self._view(group.id) for group in self._plate.groups]

    def members(self, group_id: str) -> list[str]:
        group = self._group(group_id)
        if group is None:
            return []
        return sorted(group.members, key=lambda w: well_sort_key(w, group.direction))

    def replicate_index(self, well: str) -> Optional[int]:
        for group in self._plate.groups:
            if well in group.members:
                ordered = sorted(
                    group.members, key=lambda w: well_sort_key(w, group.direction)
                )
                return ordered.index(well) + 1
        return None

    def replicate_roles(self, well: str) -> Optional[tuple[int, int]]:
        """组内两层编号 ``(bio_index, tech_index)``；旧板组返回 ``None``（b-384）。"""
        for group in self._plate.groups:
            if well in group.members:
                roles = group_roles(group)
                return roles.get(well) if roles is not None else None
        return None

    def full_label(self, well: str) -> Optional[str]:
        """孔 → 完整标签；两层组 ``alias-bio-tech``，单层旧组 ``alias-序号``。"""
        resolver = getattr(self._plate, "full_label_of", None)
        return resolver(well) if callable(resolver) else None

    def segment_count(self) -> int:
        """本板前缀位数（板级 ``segment_count`` 或由组前缀推导）。"""
        resolver = getattr(self._plate, "prefix_segment_count", None)
        return resolver() if callable(resolver) else 0

    def segment_notes(self) -> list[str]:
        """逐位注释（不含自动两位）；无注释时返回与位数等长的空串列表。"""
        resolver = getattr(self._plate, "effective_segment_notes", None)
        return resolver() if callable(resolver) else []

    def gene_segment_index(self) -> Optional[int]:
        """被注释为「基因 / 基因名」的位次下标（0 起）；没有返回 ``None``。"""
        for index, note in enumerate(self.segment_notes()):
            if str(note).strip() in ("基因", "基因名"):
                return index
        return None

    def prefix_segment(self, well: str, index: int) -> Optional[str]:
        """某孔所属组前缀的第 ``index`` 位取值；越界返回 ``None``。"""
        group = self.group_of(well)
        if group is None or group.alias is None:
            return None
        segments = split_segments(group.alias)
        if 0 <= index < len(segments) and not is_placeholder_segment(segments[index]):
            return segments[index]
        return None

    # ---- helpers -------------------------------------------------------- #

    def _record(self, well: str):
        for record in self._plate.wells:
            if record.well == well:
                return record
        return None

    def _group(self, group_id: str):
        for group in self._plate.groups:
            if group.id == group_id:
                return group
        return None

    def _view(self, group_id: str) -> Optional[GroupView]:
        group = self._group(group_id)
        if group is None:
            return None
        return GroupView(
            id=group.id,
            name=group.name,
            type=group.type,
            replicate_count=group.replicate_count,
            direction=group.direction,
            members=sorted(
                group.members, key=lambda w: well_sort_key(w, group.direction)
            ),
            color=group.color,
            design_group_id=group.design_group_id,
            alias=group.display_alias if group.two_level else None,
            bio_repeats=group.bio_repeats,
            tech_repeats=group.tech_repeats,
            order_within_group=group.order_within_group,
        )
