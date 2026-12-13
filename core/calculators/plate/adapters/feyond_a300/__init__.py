"""Feyond-A300 酶标仪导出文件的**只读**解析（b-736 阶段 1a），落 core 内 adapters。

分层依据与 ``quantstudio_xls`` 相同（``docs/architecture/05_板布局交互.md:173``）：
板格式的**单向投影 / 只读解析**归 core 内 adapters；只有**双向读写仪器工程文件**
才落顶层 ``adapters/instruments/``。本包不写任何文件、不碰 ``adapters/``（core
不得反向 import adapters），只把仪器导出的 xlsx / 原生 JSON 读成「块 → 孔 → 读数」。

它不是 ``BoardExporter``（导出侧注册表在 ``adapters/registry.py``）：输入是外部仪器
的测量结果，输出是读数行，语义源仍是 toxlib 的 ``Plate``——join 层只认板上的组，
不认仪器侧的 ``Blk`` / ``Un 045`` / ``Pos`` / ``Neg``（b-728 R8）。

两个模块：

- :mod:`reader`：magic 嗅探 → xlsx / 原生 JSON → :class:`ParsedInstrumentFile`；
- :mod:`join`：按孔位 join 到 :class:`core.design.objects.Plate` 并产出 QC。

安全：原生 JSON 的 ``user`` 块含明文密码。本包**只白名单读取**
``prscFile`` / ``rawData`` / ``setting``，``user`` 块不进任何返回值、不落任何文件。
"""

from core.calculators.plate.adapters.feyond_a300.join import (
    JoinOutcome,
    join_block,
)
from core.calculators.plate.adapters.feyond_a300.reader import (
    Block,
    InstrumentFileError,
    ParsedInstrumentFile,
    Reading,
    detect_kind,
    parse,
    series_from_wavelength,
    well_from_snake,
)

__all__ = [
    "Block",
    "InstrumentFileError",
    "JoinOutcome",
    "ParsedInstrumentFile",
    "Reading",
    "detect_kind",
    "join_block",
    "parse",
    "series_from_wavelength",
    "well_from_snake",
]
