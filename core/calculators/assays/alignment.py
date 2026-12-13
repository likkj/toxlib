"""实验内多块 assay 板的「按组编号」跨板对齐（b-740 阶段 1c）。

**用户 2026-12-07 拍板：组编号是跨板对齐的钥匙，软件不做人工跨板对照表**——同一
组编号在五块 assay 板上就是同一批样品。因此本模块**只消费设计里已有的组编号**，
不新增「跨板对照表」字段，也不改 ``Plate`` / ``Group``。

标签口径与 ``feyond_a300.join.join_block`` / ``seven_column.py`` 一致：

- 单层组：``group.name``；
- 两层组（bio × tech）：``alias-bio``（``replicate_roles`` 的生物学序号）。

对不上的组（某块板缺某个组）**报告出来，不静默丢弃**；同一块板里同一标签落在
多个不同组上（设计冲突）也报告——这种板无法可靠对齐。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from core.calculators.plate.adapters.feyond_a300 import Block, join_block
from core.calculators.plate.model import PlateBoard


@dataclass(frozen=True)
class GroupAlignment:
    """一个组编号在各 assay 板上的孔位。"""

    key: str
    wells_by_assay: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    #: 有其它板、但这块板没有该组的 assay 键（按输入顺序）。
    missing_in: tuple[str, ...] = ()

    @property
    def complete(self) -> bool:
        return not self.missing_in


@dataclass(frozen=True)
class AlignmentReport:
    """一次跨板对齐的产物；``groups`` 按首次出现的组编号顺序。"""

    groups: tuple[GroupAlignment, ...] = ()
    warnings: tuple[str, ...] = ()

    def get(self, key: str) -> GroupAlignment | None:
        for item in self.groups:
            if item.key == key:
                return item
        return None

    def by_key(self) -> dict[str, GroupAlignment]:
        return {item.key: item for item in self.groups}

    def to_dict(self) -> dict[str, Any]:
        return {
            "groups": [
                {
                    "key": item.key,
                    "wells_by_assay": {
                        assay: list(wells) for assay, wells in item.wells_by_assay.items()
                    },
                    "missing_in": list(item.missing_in),
                }
                for item in self.groups
            ],
            "warnings": list(self.warnings),
        }


def group_labels(plate: Any) -> tuple[dict[str, tuple[str, ...]], list[str]]:
    """一块板上的「组编号 → 孔位」；返回（标签表, 设计冲突警告）。

    只用组自带的编号（``name`` / ``alias``），不读仪器侧的分组名。
    """
    board = PlateBoard(plate)
    labels: dict[str, list[str]] = {}
    owners: dict[str, set[str]] = {}
    warnings: list[str] = []
    for group in board.groups():
        for well in board.members(group.id):
            roles = board.replicate_roles(well)
            label = (
                f"{group.alias or group.name}-{roles[0]}" if roles is not None else group.name
            )
            labels.setdefault(label, []).append(well)
            owners.setdefault(label, set()).add(group.id)
    for label, ids in owners.items():
        if len(ids) > 1:
            warnings.append(
                f"组编号 {label!r} 在一块板上落在 {len(ids)} 个不同组上，无法可靠对齐"
            )
    return {key: tuple(wells) for key, wells in labels.items()}, warnings


def align_plates(plates: Mapping[str, Any]) -> AlignmentReport:
    """按组编号把多块 assay 板的孔位对上。

    ``plates`` 的键是 assay 键（如 ``"BCA"``），值是 ``core.design.objects.Plate``；
    遍历顺序即报告里组的顺序。缺组与同板重号都进 ``warnings``，不静默丢弃。
    """
    per_plate: dict[str, dict[str, tuple[str, ...]]] = {}
    warnings: list[str] = []
    for assay, plate in plates.items():
        labels, plate_warnings = group_labels(plate)
        per_plate[assay] = labels
        warnings.extend(f"{assay} 板：{message}" for message in plate_warnings)

    order: list[str] = []
    seen: set[str] = set()
    for labels in per_plate.values():
        for key in labels:
            if key not in seen:
                seen.add(key)
                order.append(key)

    groups: list[GroupAlignment] = []
    for key in order:
        wells_by_assay = {
            assay: labels[key] for assay, labels in per_plate.items() if key in labels
        }
        missing = tuple(assay for assay in per_plate if key not in per_plate[assay])
        if missing:
            warnings.append(
                f"组编号 {key!r} 在 {'、'.join(missing)} 板上缺失（其它板有该组）"
            )
        groups.append(
            GroupAlignment(key=key, wells_by_assay=wells_by_assay, missing_in=missing)
        )
    return AlignmentReport(groups=tuple(groups), warnings=tuple(warnings))


def align_readings(
    plates: Mapping[str, Any], blocks: Mapping[str, Block]
) -> tuple[dict[str, dict[str, list[dict[str, Any]]]], list[str]]:
    """把各板**读数**按组编号对上：``{组编号: {assay: [join 的 matched 记录]}}``。

    读数 → 组标签走 ``join_block``（同一套标签口径），因此这里不重算孔位标签。
    返回值的第二项是警告：join 的 ``unmatched`` / ``unmapped`` / ``missing_in_result``
    与「某块板缺该组」，全部报告、不静默丢弃。

    ``plates`` / ``blocks`` 的键是 assay 键；只有两边都提供的 assay 参与对齐。
    """
    shared = [assay for assay in plates if assay in blocks]
    warnings: list[str] = [
        f"{assay}：有板无读数（未参与对齐）" for assay in plates if assay not in blocks
    ]
    warnings.extend(
        f"{assay}：有读数无板（未参与对齐）" for assay in blocks if assay not in plates
    )

    buckets: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for assay in shared:
        outcome = join_block(blocks[assay], plates[assay])
        for item in outcome.matched:
            buckets.setdefault(item["group"], {}).setdefault(assay, []).append(item)
        if outcome.unmatched:
            warnings.append(
                f"{assay} 板：文件里有、板上没有的孔 {'、'.join(outcome.unmatched)}"
            )
        if outcome.unmapped:
            warnings.append(
                f"{assay} 板：板上登记但未归组的孔 {'、'.join(outcome.unmapped)}"
            )
        if outcome.missing_in_result:
            warnings.append(
                f"{assay} 板：板上有、读数里缺的孔 {'、'.join(outcome.missing_in_result)}"
            )

    if shared:
        design = align_plates({assay: plates[assay] for assay in shared})
        for item in design.groups:
            buckets.setdefault(item.key, {})
        for item in design.groups:
            if item.missing_in:
                warnings.append(
                    f"组编号 {item.key!r} 在 {'、'.join(item.missing_in)} 板上缺失（其它板有该组）"
                )
    return buckets, warnings


__all__ = [
    "GroupAlignment",
    "AlignmentReport",
    "group_labels",
    "align_plates",
    "align_readings",
]
