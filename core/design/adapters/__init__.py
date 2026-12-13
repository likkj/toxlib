"""``core.design.adapters``：实验记录数据契约的格式适配（原则 1 许可的唯一例外）。

``core/*/adapters/`` 是「具体格式」在 core 内的合法落点（与
``core/calculators/plate/adapters/seven_column.py`` 同一做法）。本包只放
**纯函数**：把长表编成字节串 / 从字节串解回行，不做任何文件 I/O。
"""

from .long_table import decode_long_table, encode_long_table

__all__ = ["encode_long_table", "decode_long_table"]
