"""Feyond-A300 导出文件解析：magic 嗅探 → xlsx / 原生 JSON → 逐块读数。

事实基线（b-728 survey，逐条带证据）：

- **扩展名不可信**：``qwe.xlsx`` 与 ``20260513.csv`` 实际是 JSON，所以先读 magic；
- xlsx 三份真文件共用 ``常规信息 / 仪器信息 / 文件参数`` + ``布局`` + ``原始数据``
  骨架；``数据合集.xlsx`` 是「一个 sheet = 一次独立测量」（10 个 sheet），
  其余是「一个工作簿 = 一次测量、信息与原始数据分在不同 sheet」；
- ``openpyxl.load_workbook(read_only=True)`` 在这批文件上只读到 1×1（``<dimension
  ref="A1"/>`` 写错），所以**必须非 read_only 加载**；
- 单元格文字格常带 TAB / 首尾空格，取值一律 ``strip()``；
- 只读 ``原始数据`` 矩阵（A–H × 1–12）与 ``信息`` 段；不读 ``布局``（语义以 toxlib
  板为准）、``浓度/因子``（全是 1 的占位）、``减去空白`` / ``结果``（派生块）；
- 原生 JSON 顶层数组每个元素 = 一次测量，``rawData`` 里 ``type=1`` 是每孔测量，
  ``well`` 是 **1 起逐行蛇形**编号（1=A1 … 12=A12、13=B12 … 24=B1）；
- 值取 ``abs``（仪器换算值）；``sampleData`` / ``referenceData`` / ``gain`` 首版不读；
- ``user`` 块含明文密码，**只白名单读取**，绝不返回。

错误类型 :class:`InstrumentFileError` 沿用仓里导入器错误码 ``E_IMPORT_PARSE``
（``adapters/importers/pubchem_html/parser.py:148``）。它不直接子类化那个类：
``ImportParseError`` 在 ``adapters/`` 层，core 不得反向 import adapters；这里复制
同一个 ``code`` 保持错误码口径一致，由调用方（server / CLI）翻成信封。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

MAGIC_XLSX = b"PK\x03\x04"
MAGIC_JSON = b'[{"'
MAGIC_BOM = b"\xef\xbb\xbf"

XLSX_KIND = "endpoint_xlsx"
JSON_KIND = "native_json"

ROWS = "ABCDEFGH"
COLS = 12

#: ``信息`` 段里的小节标记（均在 A 列）。
SECTION_MARKERS = (
    "常规信息",
    "仪器信息",
    "文件参数",
    "布局",
    "浓度/因子",
    "原始数据",
    "减去空白",
    "结果",
    "数据",
)

#: 只读的小节（D13）。
INFO_SECTIONS = ("常规信息", "仪器信息", "文件参数")


class InstrumentFileError(Exception):
    """仪器文件不是可导入的 Feyond-A300 读数导出（``E_IMPORT_PARSE``）。"""

    code = "E_IMPORT_PARSE"


@dataclass
class Reading:
    """一个孔的读数：``values`` 键是 series 名（指标名）。"""

    well: str
    values: dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"well": self.well, "values": dict(self.values)}


@dataclass
class Block:
    """一次测量（xlsx 的一个 sheet / JSON 的一个数组元素）。"""

    name: str
    series: list[str] = field(default_factory=list)
    readings: list[Reading] = field(default_factory=list)
    empty: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "series": list(self.series),
            "readings": [item.to_dict() for item in self.readings],
            "empty": self.empty,
        }


@dataclass
class ParsedInstrumentFile:
    """一份仪器文件解析后的统一结构（不落盘）。"""

    source_path: str
    kind: str
    meta: dict[str, Any] = field(default_factory=dict)
    blocks: list[Block] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_path": self.source_path,
            "kind": self.kind,
            "meta": dict(self.meta),
            "blocks": [block.to_dict() for block in self.blocks],
            "warnings": list(self.warnings),
        }


# --------------------------------------------------------------------------- #
# 识别
# --------------------------------------------------------------------------- #
def detect_kind(head: bytes) -> str:
    """按 magic bytes 判定格式：``endpoint_xlsx`` / ``native_json`` / ``csv`` / ``unknown``。

    扩展名不参与判定（``qwe.xlsx`` 实为 JSON）。BOM 只在判定时剥掉。
    """
    if head.startswith(MAGIC_XLSX):
        return XLSX_KIND
    body = head[len(MAGIC_BOM):] if head.startswith(MAGIC_BOM) else head
    if body.startswith(MAGIC_JSON) or body.lstrip().startswith(MAGIC_JSON):
        return JSON_KIND
    if head.startswith(MAGIC_BOM) and b"," in head:
        return "csv"
    return "unknown"


def _read_head(path: Path, size: int = 64) -> bytes:
    with path.open("rb") as handle:
        return handle.read(size)


# --------------------------------------------------------------------------- #
# 入口
# --------------------------------------------------------------------------- #
def parse(path: str | Path) -> ParsedInstrumentFile:
    """解析一份 Feyond-A300 导出文件；不可导入时抛 :class:`InstrumentFileError`。"""
    source = Path(path).expanduser()
    if not source.is_file():
        raise InstrumentFileError(f"文件不存在或不是普通文件：{path}")
    head = _read_head(source)
    kind = detect_kind(head)
    if kind == XLSX_KIND:
        return _parse_xlsx(source)
    if kind == JSON_KIND:
        return _parse_json(source)
    if kind == "csv":
        raise InstrumentFileError(
            "这是仪器导出的 CSV 文本，首版不解析（R7）。"
            "请用仪器软件另存为 xlsx 或原生 JSON 后再导入。"
        )
    raise InstrumentFileError(
        "无法识别的文件格式：既不是 OOXML（xlsx）也不是 Feyond 原生 JSON。"
        "请确认这是酶标仪导出的 xlsx / JSON 文件。"
    )


# --------------------------------------------------------------------------- #
# series 名生成（纯函数，供前端预览复用）
# --------------------------------------------------------------------------- #
def _number_text(value: Any) -> str:
    """``470`` / ``470.0`` → ``"470"``；其它原样 strip。"""
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def series_from_wavelength(text: Any) -> list[str]:
    """从 ``文件参数`` 的波长描述生成默认指标名（R9，纯函数）。

    - ``Ex: 485 Em: 530`` → ``["Ex485_Em530"]``
    - ``450`` / ``A450`` → ``["A450"]``
    - ``Start: 200 End: 700 Step: 10`` → ``["A200", "A210", …]``
    - 空 / 认不出 → ``["OD"]``

    自动名只是默认值，用户在预览面板里可改成 ``MDA`` / ``SOD`` 这类真名。
    """
    raw = "" if text is None else str(text).strip()
    if not raw:
        return ["OD"]
    match = re.search(
        r"Ex\s*[:：]?\s*(\d+(?:\.\d+)?).*?Em\s*[:：]?\s*(\d+(?:\.\d+)?)",
        raw,
        re.IGNORECASE,
    )
    if match:
        return [f"Ex{_number_text(float(match.group(1)))}_Em{_number_text(float(match.group(2)))}"]
    match = re.search(
        r"Start\s*[:：]?\s*(\d+).*?End\s*[:：]?\s*(\d+).*?Step\s*[:：]?\s*(\d+)",
        raw,
        re.IGNORECASE,
    )
    if match:
        start, end, step = (int(match.group(1)), int(match.group(2)), int(match.group(3)))
        if step <= 0 or end < start:
            return [f"A{start}"]
        return [f"A{wavelength}" for wavelength in range(start, end + 1, step)]
    numbers = re.findall(r"\d+(?:\.\d+)?", raw)
    if len(numbers) == 1:
        return [f"A{_number_text(float(numbers[0]))}"]
    if len(numbers) > 1:
        return [f"A{_number_text(float(number))}" for number in numbers]
    return ["OD"]


def well_from_snake(index: int) -> Optional[str]:
    """JSON 的 1 起逐行蛇形孔号 → ``"A1"``；越界返回 ``None``。

    第 1/3/5/7 行左→右，第 2/4/6/8 行右→左（b-728 F5 实测：8 个 sheet 全中）。
    """
    if not isinstance(index, int) or index < 1 or index > len(ROWS) * COLS:
        return None
    zero = index - 1
    row, col = divmod(zero, COLS)
    if row % 2 == 1:
        col = COLS - 1 - col
    return f"{ROWS[row]}{col + 1}"


def _well_key(well: str) -> tuple[int, int]:
    if not well or well[0].upper() not in ROWS:
        return (99, 99)
    try:
        number = int(well[1:])
    except ValueError:
        return (99, 99)
    return (ROWS.index(well[0].upper()), number)


# --------------------------------------------------------------------------- #
# xlsx
# --------------------------------------------------------------------------- #
def _cell_text(cell: Any) -> str:
    value = getattr(cell, "value", None)
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return str(value).strip()


def _as_number(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _find_markers(ws: Any) -> list[tuple[str, int]]:
    markers: list[tuple[str, int]] = []
    for row in range(1, ws.max_row + 1):
        text = _cell_text(ws.cell(row=row, column=1))
        if text in SECTION_MARKERS:
            markers.append((text, row))
    return markers


def _section_bounds(
    markers: list[tuple[str, int]], name: str, sheet_end: int
) -> list[tuple[int, int]]:
    """返回某小节的所有 ``(start, end)`` 行区间（不含标记行；end 不含）。"""
    bounds: list[tuple[int, int]] = []
    for position, (marker, row) in enumerate(markers):
        if marker != name:
            continue
        end = markers[position + 1][1] if position + 1 < len(markers) else sheet_end + 1
        bounds.append((row + 1, end))
    return bounds


def _read_info_pairs(ws: Any, start: int, end: int) -> list[tuple[str, str]]:
    """信息段：标签在 B 列、值在 D 列；空标签但 D 有值的行是上一项的续行。"""
    pairs: list[tuple[str, str]] = []
    for row in range(start, end):
        label = _cell_text(ws.cell(row=row, column=2))
        value = _cell_text(ws.cell(row=row, column=4))
        if not label and not value:
            continue
        pairs.append((label, value))
    return pairs


def _info_from_sheet(ws: Any) -> tuple[dict[str, str], list[str]]:
    """读一个 sheet 的 ``常规信息 / 仪器信息 / 文件参数``；返回（标量表, 波长列表）。"""
    markers = _find_markers(ws)
    info: dict[str, str] = {}
    wavelengths: list[str] = []
    for name in INFO_SECTIONS:
        for start, end in _section_bounds(markers, name, ws.max_row):
            in_wavelength = False
            for label, value in _read_info_pairs(ws, start, end):
                if not label:
                    # 续行：只对波长有意义（核酸的多波长就是多行空标签）。
                    if in_wavelength and value:
                        wavelengths.append(value)
                    continue
                if label == "波长":
                    in_wavelength = True
                    if value:
                        wavelengths.append(value)
                    continue
                in_wavelength = False
                info.setdefault(label, value)
    return info, wavelengths


def _find_matrix_header(ws: Any, start: int, end: int) -> tuple[Optional[int], list[int]]:
    """在原始数据段里找列头行（含连续 1..12 的行），返回（行号, 列号列表）。"""
    for row in range(start, end):
        numbers: list[int] = []
        columns: list[int] = []
        for column in range(1, ws.max_column + 1):
            text = _cell_text(ws.cell(row=row, column=column))
            if text.isdigit():
                numbers.append(int(text))
                columns.append(column)
        if len(numbers) >= 2 and numbers == list(range(1, len(numbers) + 1)):
            return row, columns
    return None, []


def _read_matrix(
    ws: Any, start: int, end: int
) -> list[tuple[str, list[Optional[float]]]]:
    """读 A–H × 1–12 矩阵；返回（孔位, 按列序的值）。列头位置动态推断，不写死行号。"""
    header_row, columns = _find_matrix_header(ws, start, end)
    if header_row is None or not columns:
        return []
    label_column = columns[0] - 1
    rows: list[tuple[str, list[Optional[float]]]] = []
    for row in range(header_row + 1, end):
        label = _cell_text(ws.cell(row=row, column=label_column)).upper()
        if label not in ROWS:
            continue
        values = [_as_number(ws.cell(row=row, column=column).value) for column in columns]
        rows.append((label, values))
    return rows


def _workbook_info(wb: Any) -> tuple[dict[str, str], list[str]]:
    """工作簿级信息：取第一个带 ``常规信息`` 的 sheet。"""
    for ws in wb.worksheets:
        info, wavelengths = _info_from_sheet(ws)
        if info:
            return info, wavelengths
    return {}, []


def _nucleic_error() -> InstrumentFileError:
    return InstrumentFileError(
        "该文件是核酸格式（A230 / A260 / A280），首版不解析（R18）。"
        "请用「RNA 录入」通道录入该测量的结果。"
    )


def _looks_nucleic(wb: Any) -> bool:
    for ws in wb.worksheets:
        if _cell_text(ws.cell(row=1, column=1)) == "数据":
            header = [_cell_text(ws.cell(row=2, column=column)) for column in range(1, 11)]
            if "A260" in header or "A230" in header:
                return True
    return False


def _parse_xlsx(source: Path) -> ParsedInstrumentFile:
    import openpyxl

    try:
        # 非 read_only：这批文件 <dimension ref="A1"/> 写错，read_only 只能读到 1×1。
        workbook = openpyxl.load_workbook(source, data_only=True)
    except Exception as exc:  # noqa: BLE001 —— 交给统一错误类型
        raise InstrumentFileError(f"xlsx 无法打开：{exc}") from None

    info, wavelength_values = _workbook_info(workbook)
    declared_type = (info.get("类型") or "").strip()
    if declared_type == "核酸" or _looks_nucleic(workbook):
        raise _nucleic_error()

    if wavelength_values:
        series = series_from_wavelength(wavelength_values[0])
    else:
        series = ["OD"]

    warnings: list[str] = []
    blocks: list[Block] = []
    for ws in workbook.worksheets:
        markers = _find_markers(ws)
        bounds = _section_bounds(markers, "原始数据", ws.max_row)
        if not bounds:
            continue
        local_info, local_wavelengths = _info_from_sheet(ws)
        # 每个 sheet 是一次独立测量，波长按自己的信息段生成（数据合集 10 个 sheet
        # 的 Ex/Em 各不相同）；没有局部信息时才用工作簿级。
        if local_wavelengths:
            block_series = series_from_wavelength(local_wavelengths[0])
        else:
            block_series = list(series)
        name = (
            local_info.get("程序名")
            or info.get("程序名")
            or str(ws.title).strip()
        )
        readings: list[Reading] = []
        for start, end in bounds:
            for label, values in _read_matrix(ws, start, end):
                for offset, value in enumerate(values):
                    if value is None:
                        continue
                    well = f"{label}{offset + 1}"
                    readings.append(Reading(well=well, values={block_series[0]: value}))
        readings.sort(key=lambda item: _well_key(item.well))
        blocks.append(
            Block(
                name=name,
                series=[block_series[0]],
                readings=readings,
                empty=not readings,
            )
        )

    if not blocks:
        raise InstrumentFileError(
            "文件里没有「原始数据」表：不是 Feyond-A300 终点法读数导出，无法导入。"
        )
    if len(series) > 1:
        warnings.append(
            f"文件参数里有 {len(series)} 个波长，首版 xlsx 矩阵只按第一个指标"
            f"「{series[0]}」导入"
        )
    for block in blocks:
        if block.empty:
            warnings.append(f"测量「{block.name}」的原始数据为空（该次测量没有数据）")

    meta = _xlsx_meta(info, wavelength_values)
    return ParsedInstrumentFile(
        source_path=str(source),
        kind=XLSX_KIND,
        meta=meta,
        blocks=blocks,
        warnings=warnings,
    )


def _xlsx_meta(info: dict[str, str], wavelengths: list[str]) -> dict[str, Any]:
    return {
        "program": info.get("程序名") or "",
        "instrument": info.get("仪器名称") or "",
        "software": info.get("软件版本") or "",
        "timestamp": info.get("时间") or "",
        "type": info.get("类型") or "",
        "model": "",
        "wavelengths": list(wavelengths),
        "unit": info.get("单位") or "",
    }


# --------------------------------------------------------------------------- #
# 原生 JSON
# --------------------------------------------------------------------------- #
def _json_series(element: dict[str, Any]) -> tuple[list[str], list[str]]:
    """从 ``prscFile`` / ``setting`` 生成 series 与可读波长（不读 user / log / analysis）。"""
    prsc = element.get("prscFile") or {}
    setting = element.get("setting") or {}
    model = str(prsc.get("model") or "").upper()
    kind = str(prsc.get("type") or "")

    fluorescence = setting.get("fl") or setting.get("trf") or {}
    excitation = fluorescence.get("waveEX")
    emission = fluorescence.get("waveEM")
    if excitation and emission:
        return (
            [f"Ex{_number_text(excitation)}_Em{_number_text(emission)}"],
            [f"Ex{_number_text(excitation)} Em{_number_text(emission)}"],
        )

    absorption = setting.get("abs") or {}
    if kind.lower() == "spectrum":
        try:
            start = int(absorption.get("start"))
            end = int(absorption.get("end"))
            step = int(absorption.get("step") or 1)
        except (TypeError, ValueError):
            start = end = step = 0
        if step > 0 and end >= start:
            wavelengths = list(range(start, end + 1, step))
            return (
                [f"A{wavelength}" for wavelength in wavelengths],
                [str(wavelength) for wavelength in wavelengths],
            )

    if model == "ABS":
        enabled = [
            absorption.get(f"wave{index}")
            for index in range(1, 5)
            if absorption.get(f"wave{index}Enable")
        ]
        wavelength = enabled[0] if len(enabled) == 1 else None
        if wavelength is None and absorption.get("start") == absorption.get("end"):
            wavelength = absorption.get("start")
        if wavelength is not None:
            return (
                [f"A{_number_text(wavelength)}"],
                [_number_text(wavelength)],
            )

    return ["OD"], []


def _json_timestamp(prsc: dict[str, Any]) -> str:
    value = prsc.get("createTime")
    if not isinstance(value, (int, float)):
        return ""
    try:
        return datetime.fromtimestamp(value / 1000.0).isoformat(timespec="seconds")
    except (OverflowError, OSError, ValueError):
        return ""


def _parse_json(source: Path) -> ParsedInstrumentFile:
    try:
        text = source.read_text(encoding="utf-8-sig")
        data = json.loads(text)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InstrumentFileError(f"JSON 无法读取：{exc}") from None
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list) or not data:
        raise InstrumentFileError("原生 JSON 顶层不是测量记录数组。")

    warnings: list[str] = []
    blocks: list[Block] = []
    for element in data:
        if not isinstance(element, dict) or "rawData" not in element:
            continue
        prsc = element.get("prscFile") or {}
        series, _labels = _json_series(element)
        readings: dict[str, dict[str, float]] = {}
        raw_rows = element.get("rawData") or []
        for item in raw_rows:
            if not isinstance(item, dict) or item.get("type") != 1:
                continue  # type=3/4 是参比 / 空白通道
            well = well_from_snake(item.get("well"))
            if well is None:
                continue
            value = _as_number(item.get("abs"))
            if value is None:
                continue
            index = item.get("wavelengthIndex")
            index = index if isinstance(index, int) and index >= 0 else 0
            name = series[index] if index < len(series) else series[-1]
            readings.setdefault(well, {})[name] = value
        ordered = [
            Reading(well=well, values=readings[well])
            for well in sorted(readings, key=_well_key)
        ]
        block_name = str(prsc.get("fileName") or f"block-{len(blocks) + 1}").strip()
        blocks.append(
            Block(
                name=block_name,
                series=list(series),
                readings=ordered,
                empty=not ordered,
            )
        )

    if not blocks:
        raise InstrumentFileError(
            "该文件只有测量参数、没有测量数据（元素里没有 rawData 段），"
            "不能作为读数导入源。"
        )

    for block in blocks:
        if block.empty:
            warnings.append(f"测量「{block.name}」的原始数据为空（该次测量没有数据）")

    first = next(
        (element for element in data if isinstance(element, dict) and "rawData" in element),
        {},
    )
    prsc = first.get("prscFile") or {}
    _series, labels = _json_series(first)
    meta = {
        "program": str(prsc.get("fileName") or "").strip(),
        "instrument": "",
        "software": "",
        "timestamp": _json_timestamp(prsc),
        "type": str(prsc.get("type") or ""),
        "model": str(prsc.get("model") or ""),
        "wavelengths": list(labels),
        "unit": "",
    }
    if not meta["instrument"]:
        warnings.append("原生 JSON 不含仪器名称，meta.instrument 留空")

    return ParsedInstrumentFile(
        source_path=str(source),
        kind=JSON_KIND,
        meta=meta,
        blocks=blocks,
        warnings=warnings,
    )


__all__ = [
    "Block",
    "InstrumentFileError",
    "JSON_KIND",
    "ParsedInstrumentFile",
    "Reading",
    "XLSX_KIND",
    "detect_kind",
    "parse",
    "series_from_wavelength",
    "well_from_snake",
]
