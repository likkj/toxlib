"""铺孔规则（09 §5 ①–⑥）：拖选赋组与自动铺板。

- ``assign_group``：选中孔只定成员集合，序号按组 ``direction`` 投影（D-25）；
  允许跨行跨列；目标孔已被别的组占用时**不静默覆盖**——返回 ``Conflict``
  （占用孔 + 原组），由调用方用 ``on_conflict`` 选择覆盖 / 跳过 / 取消。
- ``auto_fill``：只填空孔、不重置已有布局，按 specs 顺序连续铺、自然换行；
  空间不足即停止并报告未铺完的组（已铺的保留）。
- 越界孔（不是 A1..H12）进 ``AssignResult.invalid_wells``，不发生任何写入。

本模块不做 I/O、不打印。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Optional

from core.design.objects import (
    ALL_DIRECTIONS,
    Group,
    Plate,
    Well,
    is_well,
    normalize_direction,
    well_sort_key,
)

ROWS = "ABCDEFGH"
COLS = 12
DIRECTIONS = ALL_DIRECTIONS  # 旧 row/column 仍合法，写入时归一到 *_major / *_serpentine
CONFLICT_POLICIES = ("ask", "overwrite", "skip", "cancel")


class RepeatConflictError(ValueError):
    """``on_conflict=skip`` 遇冲突且组带生物/技术重复数：拒绝半铺（b-1598 F15）。"""

    code = "E_USAGE"


@dataclass(frozen=True)
class Conflict:
    """目标孔已被别的组占用（09 §5 ③）。"""

    well: str
    group_id: str
    group_name: Optional[str] = None


@dataclass
class AssignResult:
    group_id: str
    assigned: list[str] = field(default_factory=list)
    conflicts: list[Conflict] = field(default_factory=list)
    invalid_wells: list[str] = field(default_factory=list)
    cancelled: bool = False

    @property
    def ok(self) -> bool:
        return not (self.conflicts or self.invalid_wells or self.cancelled)


def infer_direction(wells: Iterable[str]) -> str:
    """按选区形状推断方向（09 §5 ④）：宽 > 高 → ``row_major``；否则 ``column_major``。"""
    rows: list[int] = []
    cols: list[int] = []
    for well in wells:
        if not is_well(well):
            continue
        rows.append(ord(well[0]) - ord("A"))
        cols.append(int(well[1:]) - 1)
    if not rows:
        return "column_major"
    height = max(rows) - min(rows) + 1
    width = max(cols) - min(cols) + 1
    return "row_major" if width > height else "column_major"


def assign_group(
    plate: Plate,
    group_id: str,
    wells: Iterable[str],
    *,
    name: Optional[str] = None,
    type: Optional[str] = None,
    direction: Optional[str] = None,
    color: Optional[str] = None,
    design_group_id: Optional[str] = None,
    gene: Optional[str] = None,
    dilution: Optional[float] = None,
    alias: Optional[str] = None,
    bio_repeats: Optional[int] = None,
    tech_repeats: Optional[int] = None,
    order_within_group: Optional[str] = None,
    on_conflict: str = "ask",
) -> AssignResult:
    """把选区赋给组 ``group_id``（组不存在则新建）。

    ``on_conflict``：

    - ``ask``（默认）：有冲突时不写，返回 ``conflicts``；调用方决定后重调；
    - ``cancel``：同上，但 ``cancelled=True``；
    - ``skip``：只赋空孔，``replicate_count`` 为实际铺到的孔数；
    - ``overwrite``：把冲突孔从原组摘走（原组空则删组；成员不足则保留原
      ``replicate_count``，保存时由完整性校验报错）。

    无论哪种模式，该组旧成员中不在本次选区里的孔都会被释放——选区即组的成员集合。
    """
    if on_conflict not in CONFLICT_POLICIES:
        raise ValueError(f"on_conflict 必须是 {CONFLICT_POLICIES} 之一，收到 {on_conflict!r}")
    if direction is not None and direction not in DIRECTIONS:
        raise ValueError(f"direction 必须是 {DIRECTIONS} 之一，收到 {direction!r}")
    if order_within_group is not None and order_within_group not in ("tech_first", "bio_first"):
        raise ValueError(
            f"order_within_group 必须是 tech_first / bio_first 之一，收到 {order_within_group!r}"
        )

    selected = list(dict.fromkeys(wells))
    result = AssignResult(group_id=group_id)

    invalid = [well for well in selected if not is_well(well)]
    if invalid:
        result.invalid_wells = invalid
        return result

    existing = plate.group_by_id(group_id)

    conflicts: list[Conflict] = []
    for well in selected:
        owner_id = _owner_of(plate, well)
        if owner_id is not None and owner_id != group_id:
            owner = plate.group_by_id(owner_id)
            conflicts.append(
                Conflict(well=well, group_id=owner_id, group_name=owner.name if owner else None)
            )
    result.conflicts = conflicts

    if conflicts and on_conflict in ("ask", "cancel"):
        result.cancelled = on_conflict == "cancel"
        return result

    # b-1598 F15：skip 会只铺剩余孔；若同时给了生物学 / 技术重复数，
    # replicate_count 必然与 bio × tech 不一致，直接明确拒绝、不再半铺。
    if (
        conflicts
        and on_conflict == "skip"
        and (bio_repeats is not None or tech_repeats is not None)
    ):
        blocked = ", ".join(conflict.well for conflict in conflicts)
        raise RepeatConflictError(
            f"孔 {blocked} 已被其它组占用：给了生物/技术重复数时不能用 skip 只铺剩余孔"
            "（replicate_count 会与 生物重复×技术重复 不一致）；请改用 overwrite、"
            "换无冲突的孔位，或不指定 --bio/--tech"
        )

    targets = selected
    if conflicts and on_conflict == "skip":
        blocked = {conflict.well for conflict in conflicts}
        targets = [well for well in selected if well not in blocked]

    resolved_direction = normalize_direction(
        direction
        or (existing.direction if existing is not None else None)
        or infer_direction(selected)
    )

    # 覆盖：先把冲突孔从原组摘走（原组空则删组）。
    if conflicts and on_conflict == "overwrite":
        for conflict in conflicts:
            _detach(plate, conflict.well, conflict.group_id)

    # 释放本组旧成员中不在本次选区里的孔。
    if existing is not None:
        for well in list(existing.members):
            if well not in targets:
                _remove_record(plate, well)

    if not targets:
        if existing is not None:
            plate.groups = [group for group in plate.groups if group is not existing]
        return result

    for well in targets:
        _remove_record(plate, well)
        plate.wells.append(Well(well=well, group_id=group_id))

    members = sorted(targets, key=lambda w: well_sort_key(w, "row"))
    if existing is None:
        plate.groups.append(
            Group(
                id=group_id,
                name=name or group_id,
                type=type or "样品",
                replicate_count=len(members),
                direction=resolved_direction,
                members=members,
                color=color,
                design_group_id=design_group_id,
                gene=gene,
                dilution=dilution,
                alias=alias,
                bio_repeats=bio_repeats,
                tech_repeats=tech_repeats,
                order_within_group=order_within_group,
            )
        )
    else:
        existing.members = members
        existing.replicate_count = len(members)
        existing.direction = resolved_direction
        if name is not None:
            existing.name = name
        if type is not None:
            existing.type = type
        if color is not None:
            existing.color = color
        if design_group_id is not None:
            existing.design_group_id = design_group_id
        if gene is not None:
            existing.gene = gene
        if dilution is not None:
            existing.dilution = dilution
        if alias is not None:
            existing.alias = alias
        if bio_repeats is not None:
            existing.bio_repeats = bio_repeats
        if tech_repeats is not None:
            existing.tech_repeats = tech_repeats
        if order_within_group is not None:
            existing.order_within_group = order_within_group

    result.assigned = members
    return result


@dataclass
class AutoFillSpec:
    """``auto_fill`` 的一组计划。"""

    id: str
    name: Optional[str] = None
    type: str = "样品"
    replicate_count: int = 1
    direction: str = "row_major"
    color: Optional[str] = None
    design_group_id: Optional[str] = None
    gene: Optional[str] = None
    dilution: Optional[float] = None


@dataclass
class AutoFillResult:
    placed: dict[str, list[str]] = field(default_factory=dict)
    skipped: list[str] = field(default_factory=list)
    unfilled: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.unfilled


def auto_fill(plate: Plate, specs: Iterable[AutoFillSpec]) -> AutoFillResult:
    """只往空孔里铺；已存在的组原样跳过（不重置已有布局）。"""
    specs = list(specs)
    for spec in specs:
        if spec.direction not in DIRECTIONS:
            raise ValueError(f"direction 必须是 {DIRECTIONS} 之一，收到 {spec.direction!r}")
        if spec.replicate_count < 1:
            raise ValueError(f"replicate_count 必须 ≥ 1，收到 {spec.replicate_count!r}")

    empty = {
        f"{row}{col}"
        for row in ROWS
        for col in range(1, COLS + 1)
        if not any(record.well == f"{row}{col}" for record in plate.wells)
    }
    result = AutoFillResult()

    for index, spec in enumerate(specs):
        if plate.group_by_id(spec.id) is not None:
            result.skipped.append(spec.id)
            continue
        candidates = [well for well in _order(spec.direction) if well in empty]
        if len(candidates) < spec.replicate_count:
            result.unfilled.extend(item.id for item in specs[index:])
            break
        chosen = candidates[: spec.replicate_count]
        outcome = assign_group(
            plate,
            spec.id,
            chosen,
            name=spec.name,
            type=spec.type,
            direction=spec.direction,
            color=spec.color,
            design_group_id=spec.design_group_id,
            gene=spec.gene,
            dilution=spec.dilution,
        )
        if not outcome.ok:  # 空孔集合内的写入不应产生冲突；兜底不静默吞掉
            raise RuntimeError(f"auto_fill 内部冲突：{outcome.conflicts}")
        result.placed[spec.id] = outcome.assigned
        empty.difference_update(chosen)
    return result


def _order(direction: str) -> list[str]:
    """整块板按方向的孔位扫描序（b-384 四种）。"""
    direction = normalize_direction(direction)
    if direction == "column_major":
        return [f"{row}{col}" for col in range(1, COLS + 1) for row in ROWS]
    if direction == "column_serpentine":
        out: list[str] = []
        for index, col in enumerate(range(1, COLS + 1)):
            rows = ROWS if index % 2 == 0 else ROWS[::-1]
            out.extend(f"{row}{col}" for row in rows)
        return out
    if direction == "row_serpentine":
        out = []
        for index, row in enumerate(ROWS):
            cols = range(1, COLS + 1) if index % 2 == 0 else range(COLS, 0, -1)
            out.extend(f"{row}{col}" for col in cols)
        return out
    return [f"{row}{col}" for row in ROWS for col in range(1, COLS + 1)]


def _owner_of(plate: Plate, well: str) -> Optional[str]:
    for record in plate.wells:
        if record.well == well:
            return record.group_id
    return None


def _remove_record(plate: Plate, well: str) -> None:
    plate.wells = [record for record in plate.wells if record.well != well]


def _detach(plate: Plate, well: str, group_id: str) -> None:
    """把 ``well`` 从 ``group_id`` 摘走；组空则删组。"""
    group = plate.group_by_id(group_id)
    if group is not None:
        group.members = [member for member in group.members if member != well]
        if not group.members:
            plate.groups = [item for item in plate.groups if item is not group]
    _remove_record(plate, well)
