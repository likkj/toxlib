"""core.calculators.plate：板模型与铺孔规则。

- ``ports``：``BoardView`` / ``WellCell`` / ``GroupView``（声明处）；
- ``model``：``PlateBoard``——用对象模型里的 ``Plate`` 实现 ``BoardView``；
- ``place``：``assign_group`` / ``auto_fill`` 与冲突、越界处理；
- ``adapters.seven_column``：板 → 7 列 CSV 行的单向投影。

子模块按需直接 import；本 ``__init__`` 只导出 port 类型，避免在
``core.design.ports`` 的 re-export 路径上触发 ``model`` / ``place`` 的加载。
"""

from core.calculators.plate.ports import BoardView, GroupView, WellCell

__all__ = ["BoardView", "GroupView", "WellCell"]
