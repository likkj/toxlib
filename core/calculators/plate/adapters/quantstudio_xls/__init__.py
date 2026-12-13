"""QuantStudio ``.xls`` 只读解析（入口①），落 core 内 adapters。

分层依据 ``docs/architecture/05_板布局交互.md:173``：板格式的**单向投影**
归 core 内 adapters；只有**双向读写仪器工程文件**（``.eds``）才落顶层
``adapters/instruments/``。本轮是只读解析，所以放在这里。
"""

from core.calculators.plate.adapters.quantstudio_xls.reader import (
    COLUMN_ALIASES,
    HEADER_ROW,
    parse,
    read_amplification,
    recompute_multicomponent,
)

__all__ = [
    "COLUMN_ALIASES",
    "HEADER_ROW",
    "parse",
    "read_amplification",
    "recompute_multicomponent",
]
