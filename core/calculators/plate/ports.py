"""板视图 port（``BoardView``）与只读单元格 / 组视图。

声明归属：本文件是 ``BoardView``、``WellCell``、``GroupView`` 的**唯一声明处**
（09 §6）；``core/design/ports.py`` 从这里 re-export，以保持 ``core.design.ports`` 的导入面。

本模块只依赖标准库，**不 import ``core.design``**——否则 ``design/ports.py`` 与本文件
会构成循环导入。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Protocol


@dataclass
class WellCell:
    """``BoardView.well(row, col)`` 的单元格视图。"""

    well: str
    group_id: str
    gene: Optional[str] = None
    dilution: Optional[float] = None
    well_type: Optional[str] = None
    note: Optional[str] = None


@dataclass
class GroupView:
    """``BoardView.groups`` / ``group_of`` 的组视图。"""

    id: str
    name: str
    type: str
    replicate_count: int
    direction: str
    members: list[str] = field(default_factory=list)
    color: Optional[str] = None
    design_group_id: Optional[str] = None
    # b-384 组内两层编号；旧板这些字段为 None
    alias: Optional[str] = None
    bio_repeats: Optional[int] = None
    tech_repeats: Optional[int] = None
    order_within_group: Optional[str] = None


class BoardView(Protocol):
    """板的只读视图；``members`` 返回已按 direction 排序的结果（09 §6）。

    ``well(row, col)`` 的行列号是 **0 起**：``row ∈ [0, 8)``、``col ∈ [0, 12)``，
    ``(0, 0)`` 即 A1。
    """

    def rows(self) -> int:
        ...

    def cols(self) -> int:
        ...

    def well(self, row: int, col: int) -> Optional[WellCell]:
        ...

    def group_of(self, well: str) -> Optional[GroupView]:
        ...

    def groups(self) -> list[GroupView]:
        ...

    def members(self, group_id: str) -> list[str]:
        ...

    def replicate_index(self, well: str) -> Optional[int]:
        ...

    def replicate_roles(self, well: str) -> Optional[tuple[int, int]]:
        """组内两层编号 ``(bio_index, tech_index)``；旧板组返回 ``None``（b-384）。"""
        ...


__all__ = ["WellCell", "GroupView", "BoardView"]
