"""孔位 join：仪器读数 → toxlib ``Plate`` 的组 / 重复 / 稀释度 + QC（b-736）。

语义源只认 toxlib 的板（R8）：仪器侧的 ``Blk`` / ``Un 045`` / ``Pos`` / ``Neg``
一律不认，不在板上的孔全部跳过并列出，**不塞「未分组」**——记录契约要求
``group`` 非空（``core/design/experiment_record.py:237-242``）。

组名口径与 ``core/calculators/plate/adapters/seven_column.py`` 一致：

- 单层组：``group.name``；
- 两层组：``alias-bio``，``replicate`` 取技术重复序号（``tech``）。

QC 语义照 qPCR 先例（``core/calculators/qpcr/join.py:277-337``）：

- ``unmatched``（= 文件有、板上没有）：列出、不写入；
- ``unmapped``（= 板上有孔、但孔没有分组）：列出、不写入；
- ``missing_in_result``（= 板上有、文件里没有）：列出。

标准曲线浓度**只能来自板**（仪器文件里一个浓度点都没有）：``group.type == "SC"``
的孔带出 ``well.dilution``（缺省回落 ``group.dilution``），供阶段 1c 反推曲线。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from core.calculators.plate.adapters.feyond_a300.reader import Block
from core.calculators.plate.model import PlateBoard

ROWS = "ABCDEFGH"


@dataclass
class JoinOutcome:
    """一个测量块 join 到板后的结果。"""

    block: str = ""
    matched: list[dict[str, Any]] = field(default_factory=list)
    unmatched: list[str] = field(default_factory=list)
    unmapped: list[str] = field(default_factory=list)
    missing_in_result: list[str] = field(default_factory=list)

    @property
    def skipped(self) -> list[str]:
        return list(self.unmatched) + list(self.unmapped)

    def to_dict(self) -> dict[str, Any]:
        return {
            "block": self.block,
            "matched": [dict(item) for item in self.matched],
            "unmatched": list(self.unmatched),
            "unmapped": list(self.unmapped),
            "missing_in_result": list(self.missing_in_result),
            "skipped": self.skipped,
        }


def _well_key(well: str) -> tuple[int, int]:
    if not well or well[0].upper() not in ROWS:
        return (99, 99)
    try:
        number = int(well[1:])
    except ValueError:
        return (99, 99)
    return (ROWS.index(well[0].upper()), number)


def _plate_well_names(plate: Any) -> set[str]:
    """板上所有登记过的孔（``wells`` + ``groups[].members`` 两视图并集）。"""
    names = {str(getattr(well, "well", "")).strip().upper() for well in plate.wells or []}
    for group in plate.groups or []:
        for member in getattr(group, "members", None) or []:
            names.add(str(member).strip().upper())
    names.discard("")
    return names


def _cell(board: PlateBoard, well: str) -> Any:
    if not well or well[0].upper() not in ROWS:
        return None
    try:
        number = int(well[1:])
    except ValueError:
        return None
    return board.well(ROWS.index(well[0].upper()), number - 1)


def join_block(block: Block, plate: Any) -> JoinOutcome:
    """把测量块的每个有效孔 join 到板；不改 ``plate``、不抛缺孔异常。"""
    board = PlateBoard(plate)
    plate_wells = _plate_well_names(plate)
    file_wells = {reading.well.upper() for reading in block.readings}

    outcome = JoinOutcome(block=block.name)
    for reading in block.readings:
        well = reading.well.upper()
        if well not in plate_wells:
            outcome.unmatched.append(well)
            continue
        group = board.group_of(well)
        if group is None:
            # 孔登记在板上、但不属于任何组：记录契约 group 不能为空。
            outcome.unmapped.append(well)
            continue

        roles = board.replicate_roles(well)
        if roles is not None:
            bio_index, tech_index = roles
            label = f"{group.alias or group.name}-{bio_index}"
            replicate: Optional[str] = str(tech_index)
        else:
            label = group.name
            index = board.replicate_index(well)
            replicate = str(index) if index is not None else None

        dilution: Optional[float] = None
        if group.type == "SC":
            cell = _cell(board, well)
            dilution = None if cell is None else cell.dilution

        outcome.matched.append(
            {
                "well": well,
                "group": label,
                "group_type": group.type,
                "replicate": replicate,
                "dilution": dilution,
                "values": dict(reading.values),
            }
        )

    outcome.unmatched.sort(key=_well_key)
    outcome.unmapped.sort(key=_well_key)
    outcome.missing_in_result = sorted(plate_wells - file_wells, key=_well_key)
    return outcome


__all__ = ["JoinOutcome", "join_block"]
