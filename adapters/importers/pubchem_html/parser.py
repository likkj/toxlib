"""PubChem 导出 HTML 的流式解析器（``14`` §5 / §6 / §9）。

只依赖标准库 ``html.parser.HTMLParser``：按 64 KiB 分块喂入，不把整份 7 MB 文件
读进内存。取值靠 DOM 关系（标签节点 → 其后第一个符合值形态的相邻节点），不靠
宽正则。三种命名法（下划线保存版 / edge 插件版 / Mac Safari 网页归档）只影响文件名
解析出的 CID 与名称，正文按同一套 13 个标签定位；``.webarchive`` 先用 ``plistlib``
取出内嵌 HTML 字节，再喂同一套解析器，不另写一份解析逻辑。文件名被转存工具改成
哈希（无 ``CID`` 段）时，CID 与名称再从归档内容里取（``WebResourceURL`` / 页面标题）。
"""

from __future__ import annotations

import codecs
import hashlib
import plistlib
import re
from datetime import datetime
from html import unescape as _unescape
from pathlib import Path
from typing import Any, Optional

from core.design.entity import CompoundDraft

#: 每次从磁盘读取的块大小（14 §9）
CHUNK_SIZE = 64 * 1024
#: 单个节点文本最多保留的字符数；超出视为容器节点，不再参与匹配。
CAPTURE_LIMIT = 4096

#: 页面标签（逐字）→ 内部字段键。值节点形状由 ``_match`` 判定。
LABELS: dict[str, str] = {
    "Molecular Formula": "formula",
    "Molecular Weight": "mw",
    "XLogP3": "xlogp3",
    "XLogP3-AA": "xlogp3",
    "CAS": "cas",
    "SMILES": "smiles",
    "InChIKey": "inchikey",
    "IUPAC Name": "iupac_name",
    "Melting Point": "melting_point",
    "Boiling Point": "boiling_point",
    "Density": "density",
    "Solubility": "solubility",
    "Hydrogen Bond Donor": "hbd",
    "Hydrogen Bond Donor Count": "hbd",
    "Hydrogen Bond Acceptor": "hba",
    "Hydrogen Bond Acceptor Count": "hba",
}

#: 13 个化学字段（含两级嵌套），用于「一个都取不到 → E_IMPORT_PARSE」判定。
REQUIRED_KEYS: tuple[str, ...] = (
    "formula",
    "mw",
    "xlogp3",
    "cas",
    "smiles",
    "inchikey",
    "iupac_name",
    "melting_point",
    "boiling_point",
    "density",
    "solubility",
    "hbd",
    "hba",
)

#: 三种命名法（14 §6）。Mac Safari「存储为 → 网页归档」给的是 .webarchive。
EDGE_RE = re.compile(r"-edge插件导出的\.html$", re.IGNORECASE)
UNDERSCORE_RE = re.compile(r"^.+ _ .+ _ CID (\d+) - PubChem\.html$")
WEBARCHIVE_RE = re.compile(r"\.webarchive$", re.IGNORECASE)
CID_RE = re.compile(r"CID (\d+)")
LEADING_NUMBER_RE = re.compile(r"^\d+(?:\.\d+)*\s+")

FORMULA_RE = re.compile(r"^[A-Za-z0-9()\[\]·]+$")
CAS_RE = re.compile(r"^\d{2,7}-\d{2}-\d$")
INCHIKEY_RE = re.compile(r"^[A-Z]{14}-[A-Z]{10}-[A-Z]$")
NUM_RE = re.compile(r"^(-?\d+(?:\.\d+)?)\s*(.*)$")

#: 数值字段取不到纯数时写 null 的拒绝词（14 §5 MAP-1）
NUM_BAD_TOKENS = ("(", ")", "–", "—", "~", ";", "decompos", "less than",
                  "greater than", "miscible", "insoluble", "n/a", "nan")

#: 溶解度单位白名单：归一化写法（小写、无空格、µ/μ 统一成 u）→ 存库规范写法。
#: **单位以 PubChem 原文为准，这里只做写法归一，不做任何换算**（b-696 / 14 §5.1）。
SOLUBILITY_UNITS: dict[str, str] = {
    "mg/l": "mg/L",
    "g/l": "g/L",
    "kg/l": "kg/L",
    "mg/ml": "mg/mL",
    "g/ml": "g/mL",
    "ug/ml": "µg/mL",
    "ug/l": "µg/L",
    "ng/ml": "ng/mL",
    "mg/100ml": "mg/100 mL",
    "g/100ml": "g/100 mL",
    "mg/100g": "mg/100 g",
    "g/100g": "g/100 g",
    "mg/kg": "mg/kg",
    "g/kg": "g/kg",
    "ml/l": "mL/L",
    "ml/ml": "mL/mL",
    "l/l": "L/L",
    "g/cm3": "g/cm³",
    "mg/cm3": "mg/cm³",
    "kg/m3": "kg/m³",
    "mol/l": "mol/L",
    "mmol/l": "mmol/L",
    "umol/l": "µmol/L",
    "m": "M",
    "mm": "mM",
    "um": "µM",
    "nm": "nM",
    "ppm": "ppm",
    "ppb": "ppb",
    "%": "%",
    "wt%": "wt%",
    "vol%": "vol%",
}

#: 定性溶解度 / 无数据：没有纯数可存，整条写 null。
SOLUBILITY_QUALITATIVE = (
    "miscible", "insoluble", "soluble", "decompos", "no data", "unknown",
    "n/a", "nan",
)

#: 溶解度原文：数值 + 其余文本（单位 / 条件 / 出处）。
SOLUBILITY_NUMBER_RE = re.compile(r"^(-?\d[\d,]*(?:\.\d+)?)\s*(.*)$")
#: 单位与「at 25 °C」「(NTP, 1992)」等条件 / 出处的分界。
SOLUBILITY_TAIL_SPLIT_RE = re.compile(r"\s+at\s+|\s+in\s+|[,;(]|\s+@\s*", re.IGNORECASE)

#: 溶解度原文以溶剂名开头（``water, 1080 mg/L at 25 °C``；b-698）时剥掉前缀再解析。
#: 只认这份白名单，不做「首逗号前一律当前缀」的宽匹配——否则 ``comparable to …``
#: 这类定性描述也会被解析出数。
SOLUBILITY_SOLVENTS: tuple[str, ...] = (
    "water", "ethanol", "methanol", "acetone", "acetonitrile", "chloroform",
    "dichloromethane", "dimethyl sulfoxide", "dmso", "benzene", "toluene",
    "hexane", "heptane", "ethyl acetate", "diethyl ether", "ether",
    "isopropanol", "2-propanol", "1-octanol", "octanol", "glycerol",
    "propylene glycol",
)
SOLUBILITY_SOLVENT_PREFIX_RE = re.compile(
    r"^(?:in\s+)?(?:"
    + "|".join(re.escape(s) for s in sorted(SOLUBILITY_SOLVENTS, key=len, reverse=True))
    + r")\s*(?:[,;:]\s*|\s+)",
    re.IGNORECASE,
)


class ImportParseError(Exception):
    """不是受支持的 PubChem 导出，或一个字段都解析不到（``E_IMPORT_PARSE``）。"""

    code = "E_IMPORT_PARSE"


class PubChemImporterError(Exception):
    """文件读取失败（``E_IO``）。"""

    code = "E_IO"


def detect_encoding(head: bytes) -> str:
    """从 ``<meta charset>`` 取编码；缺省 UTF-8（14 §9 STREAM-1）。"""
    if head.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    match = re.search(rb"charset\s*=\s*[\"']?([A-Za-z0-9_.-]+)", head[:8192], re.IGNORECASE)
    if match:
        try:
            name = match.group(1).decode("ascii").lower()
            codecs.lookup(name)
            return name
        except (UnicodeDecodeError, LookupError):
            pass
    return "utf-8"


def parse_filename(path: Path | str) -> tuple[str, str]:
    """从文件名识别命名法，返回 ``(style, cid)``；不认识 → ``E_IMPORT_PARSE``。

    ``.webarchive`` 的文件名可能被转存工具改成哈希（无 ``CID`` 段），此时 cid 返回
    空串，由 :func:`parse` 再从归档内容里取；取不到才报错。
    """
    name = Path(path).name
    if EDGE_RE.search(name):
        match = CID_RE.search(name)
        if match:
            return "edge", match.group(1)
        raise ImportParseError(f"edge 版文件名缺少 CID：{name}")
    if WEBARCHIVE_RE.search(name):
        # Mac Safari 网页归档：`<名> | <分子式> | CID <cid> - PubChem.webarchive`。
        # 只认后缀 + CID 段；其余分隔符差异（` | ` / ` _ ` / 无分子式）不拒绝。
        match = CID_RE.search(name)
        return "webarchive", match.group(1) if match else ""
    match = UNDERSCORE_RE.match(name)
    if match:
        return "underscore", match.group(1)
    raise ImportParseError(f"不是支持的 PubChem 导出文件名：{name}")


def _display_name(
    path: Path | str, style: str, fallback: Optional[str] = None
) -> str:
    stem = Path(path).name
    if style == "edge":
        prefix = stem.split(" ｜ ", 1)[0]
    elif style == "webarchive":
        # Safari 用半角 ` | `；也容忍下划线保存版的分隔与无分隔的 `- PubChem` 尾巴。
        # 文件名被转成哈希、完全没有名称段时，退回页面标题的第一段。
        stem = WEBARCHIVE_RE.sub("", stem)
        for separator in (" | ", " _ "):
            if separator in stem:
                return stem.split(separator, 1)[0].strip() or (fallback or "")
        if " - PubChem" in stem:
            return (
                stem.split(" - PubChem", 1)[0].split(" CID ", 1)[0].strip()
                or (fallback or "")
            )
        return (fallback or "").strip() or stem.strip()
    else:
        prefix = stem.split(" _ ", 1)[0]
    return prefix.strip()


def _normalize_label(text: str) -> str:
    stripped = LEADING_NUMBER_RE.sub("", text.strip())
    return " ".join(stripped.split())


def _parse_number(text: str, *, integer: bool = False) -> Optional[float]:
    raw = text.strip()
    if not raw:
        return None
    lowered = raw.lower()
    if any(token in lowered for token in NUM_BAD_TOKENS):
        return None
    match = NUM_RE.match(raw)
    if not match:
        return None
    value = float(match.group(1))
    suffix = match.group(2).strip()
    if suffix and not re.match(
        r"^(?:°|at\b|g\b|mg\b|µg\b|kg\b|mol\b|mL\b|L\b|cm|m\b|%|×)", suffix, re.IGNORECASE
    ):
        return None
    if integer:
        if value != int(value):
            return None
        return int(value)
    return value


def _normalize_solubility_unit(text: str) -> Optional[str]:
    """把原文单位写法归一到白名单里的规范写法；不认识 → ``None``。"""
    unit = text.strip()
    if not unit:
        return None
    unit = unit.replace("µ", "u").replace("μ", "u").replace("³", "3")
    unit = unit.replace("^3", "3")
    unit = re.sub(r"\s+", "", unit).lower()
    return SOLUBILITY_UNITS.get(unit)


def _parse_solubility(text: str) -> Optional[dict[str, Any]]:
    """溶解度 → ``{"value": 数值, "unit": 原文单位}``（b-696 / b-698 / 14 §5.1）。

    单位按 PubChem 原文归一，**不换算、不猜成 mg/mL**：

    - 原文有数值、没有单位（``1.2``）→ ``unit: None``；
    - 以溶剂名开头（``water, 1080 mg/L at 25 °C``）→ 剥掉溶剂名前缀后照样取数值 + 单位；
      温度后缀（``at 25 °C``）**被忽略**，不入库；
    - 原文单位认不出 / 区间 / 比较级 / 定性描述 → 整条 ``None``（写 null），
      不取端点、不默认单位。
    """
    raw = text.strip()
    if not raw:
        return None
    lowered = raw.lower()
    if any(token in lowered for token in SOLUBILITY_QUALITATIVE):
        return None
    match = SOLUBILITY_NUMBER_RE.match(raw)
    if not match:
        # 溶剂名前缀（b-698）：剥掉 ``water, `` 后再试；剥不动就整条放弃。
        stripped = SOLUBILITY_SOLVENT_PREFIX_RE.sub("", raw, count=1)
        if stripped == raw:
            return None
        raw = stripped
        match = SOLUBILITY_NUMBER_RE.match(raw)
        if not match:
            return None
    try:
        value = float(match.group(1).replace(",", ""))
    except ValueError:
        return None
    tail = SOLUBILITY_TAIL_SPLIT_RE.split(match.group(2), maxsplit=1)[0]
    tail = tail.strip().rstrip(" .;,。；，、")
    if not tail:
        return {"value": value, "unit": None}
    unit = _normalize_solubility_unit(tail)
    if unit is None:
        return None
    return {"value": value, "unit": unit}


def _match(field: str, text: str) -> tuple[bool, Any]:
    """判断 ``text`` 是否符合 ``field`` 的值形态；返回 ``(ok, value)``。"""
    raw = text.strip()
    if not raw:
        return False, None
    if field == "formula":
        return (bool(FORMULA_RE.match(raw)) and any(c.isdigit() for c in raw) and
                any(c.isupper() for c in raw)), raw
    if field == "cas":
        return bool(CAS_RE.match(raw)), raw
    if field == "inchikey":
        return bool(INCHIKEY_RE.match(raw)), raw
    if field == "smiles":
        # SMILES 无空白；排除“Computed by …”之类说明文字。
        if any(c.isspace() for c in raw) or "computed by" in raw.lower():
            return False, None
        return bool(re.search(r"[A-Za-z]", raw)), raw
    if field == "iupac_name":
        lowered = raw.lower()
        if "computed by" in lowered or "pubchem release" in lowered:
            return False, None
        if len(raw) < 3 or raw == "IUPAC Name":
            return False, None
        return bool(re.search(r"[A-Za-z]", raw)), raw
    if field == "solubility":
        value = _parse_solubility(raw)
        return value is not None, value
    if field in ("mw", "xlogp3", "melting_point", "boiling_point", "density"):
        value = _parse_number(raw)
        return value is not None, value
    if field in ("hbd", "hba"):
        value = _parse_number(raw, integer=True)
        return value is not None, value
    return False, None


class _PubChemParser:
    """维护一个「最近标签 + 其后第一个匹配值」的小窗口。"""

    def __init__(self) -> None:
        from html.parser import HTMLParser

        self._html = HTMLParser(convert_charrefs=True)
        self._stack: list[dict[str, Any]] = []
        self.pending: Optional[str] = None
        self.results: dict[str, Any] = {}
        self._html.handle_starttag = self._start
        self._html.handle_startendtag = self._startend
        self._html.handle_endtag = self._end
        self._html.handle_data = self._data

    # -- HTMLParser 回调 ------------------------------------------------- #
    def _start(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        self._stack.append({"tag": tag, "buf": [], "length": 0, "truncated": False})

    def _startend(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        # 自闭合 / void 元素不携带文本，忽略。
        return

    def _data(self, data: str) -> None:
        if not self._stack:
            return
        frame = self._stack[-1]
        if frame["truncated"]:
            return
        frame["buf"].append(data)
        frame["length"] += len(data)
        if frame["length"] > CAPTURE_LIMIT:
            frame["truncated"] = True

    def _end(self, tag: str) -> None:
        if not self._stack:
            return
        if self._stack[-1]["tag"] != tag:
            index = next(
                (i for i in range(len(self._stack) - 1, -1, -1)
                 if self._stack[i]["tag"] == tag),
                None,
            )
            if index is None:
                return
            while len(self._stack) - 1 > index:
                self._close(self._stack.pop())
            frame = self._stack.pop()
        else:
            frame = self._stack.pop()
        self._close(frame)
        if tag == "section":
            self.pending = None

    # -- 帧收尾 ---------------------------------------------------------- #
    def _close(self, frame: dict[str, Any]) -> None:
        if frame["truncated"]:
            return
        text = "".join(frame["buf"]).strip()
        if not text:
            return
        label = LABELS.get(_normalize_label(text))
        if label is not None and label not in self.results:
            self.pending = label
        elif self.pending is not None and self.pending not in self.results:
            ok, value = _match(self.pending, text)
            if ok:
                self.results[self.pending] = value
                self.pending = None
        # 把自己的文本并入父帧（只在父帧未截断时），但绝不无限增长。
        if self._stack:
            parent = self._stack[-1]
            if not parent["truncated"] and parent["length"] + len(text) <= CAPTURE_LIMIT:
                parent["buf"].append(text)
                parent["length"] += len(text)

    # -- 对外 ------------------------------------------------------------ #
    def feed(self, text: str) -> None:
        self._html.feed(text)

    def close(self) -> None:
        self._html.close()


def _webarchive_payload(path: Path) -> tuple[bytes, str]:
    """从 Safari ``.webarchive``（二进制 plist）取出内嵌 HTML 与原始 URL。

    只负责解包，不解析：取出的 HTML 字节原样交给现有解析器；``WebResourceURL``
    用于文件名缺 CID 时兜底（PubChem 页面 URL 形如 ``.../compound/<cid>``）。
    解不出时给中文原因（文件不是网页归档 / 格式不受支持），不把 plistlib 的
    英文异常栈抛给用户。
    """
    try:
        with open(path, "rb") as handle:
            archive = plistlib.load(handle)
    except OSError:
        raise
    except Exception:
        raise ImportParseError(
            f"不是有效的网页归档文件（.webarchive）：{path.name}"
        ) from None
    resource = archive.get("WebMainResource") if isinstance(archive, dict) else None
    data = resource.get("WebResourceData") if isinstance(resource, dict) else None
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise ImportParseError(
            f"网页归档里没有可解析的页面数据（不是网页归档或格式不受支持）：{path.name}"
        )
    url = resource.get("WebResourceURL") if isinstance(resource, dict) else ""
    return bytes(data), url if isinstance(url, str) else ""


def _html_title(data: bytes) -> Optional[str]:
    """取页面 ``<title>`` 文本；没有 → ``None``。"""
    match = re.search(rb"<title[^>]*>(.*?)</title>", data[:65536], re.IGNORECASE | re.DOTALL)
    if not match:
        return None
    title = _unescape(match.group(1).decode("utf-8", "replace")).strip()
    return title or None


def _cid_from_webarchive(url: str, data: bytes) -> Optional[str]:
    """文件名没有 CID 时的兜底：先看归档 URL，再看页面标题。"""
    match = re.search(r"/compound/(\d+)", url)
    if match:
        return match.group(1)
    title = _html_title(data)
    if title:
        match = CID_RE.search(title)
        if match:
            return match.group(1)
    return None


def _feed(parser: _PubChemParser, chunks: Any, digest: Any) -> None:
    """把字节块喂进解析器：首块定编码，之后增量解码（14 §9 STREAM-1）。"""
    decoder = None
    try:
        for chunk in chunks:
            digest.update(chunk)
            if decoder is None:
                decoder = codecs.getincrementaldecoder(detect_encoding(chunk))("strict")
            parser.feed(decoder.decode(chunk))
        if decoder is not None:
            tail = decoder.decode(b"", final=True)
            if tail:
                parser.feed(tail)
        parser.close()
    except UnicodeDecodeError as exc:
        raise ImportParseError(f"页面编码无法按 UTF-8 解码：{exc}") from None


def parse(path: Path | str) -> CompoundDraft:
    """解析一份 PubChem 导出（HTML 或 Mac 网页归档），返回候选实体（14 §5 / §6）。"""
    source = Path(path)
    if not source.is_file():
        raise PubChemImporterError(f"文件不存在：{source}")

    style, cid_text = parse_filename(source)

    parser = _PubChemParser()
    digest = hashlib.sha256()
    fallback_name: Optional[str] = None
    try:
        if style == "webarchive":
            # provenance.sha256 对 .webarchive 记「解出的 HTML 字节」，不记归档文件字节：
            # Safari 每次保存都会改归档内的元数据（时间/URL 记录），同一页面重存会得到
            # 不同文件字节；记内容字节才与 Windows HTML 路径（文件字节 == 内容字节）
            # 保持同一口径，追溯到的是「解析进去的页面」而不是「哪一次保存」。
            html, url = _webarchive_payload(source)
            if not cid_text:
                cid_text = _cid_from_webarchive(url, html) or ""
                if not cid_text:
                    raise ImportParseError(
                        f"网页归档的文件名与页面内容里都找不到 CID：{source.name}"
                    )
            fallback_name = _title_name(html)
            chunks = (
                html[index:index + CHUNK_SIZE]
                for index in range(0, len(html), CHUNK_SIZE)
            )
            _feed(parser, chunks, digest)
        else:
            with open(source, "rb") as handle:
                _feed(parser, iter(lambda: handle.read(CHUNK_SIZE), b""), digest)
    except OSError as exc:
        raise PubChemImporterError(f"读取失败：{exc}") from None

    if not parser.results:
        raise ImportParseError(f"未解析到任何 PubChem 化学字段：{source.name}")

    return _build_draft(
        source=source,
        style=style,
        cid=int(cid_text),
        results=parser.results,
        sha256=digest.hexdigest(),
        fallback_name=fallback_name,
    )


def _title_name(data: bytes) -> Optional[str]:
    """页面标题第一段（``名 | 分子式 | CID <cid> - PubChem``）→ 名称兜底。"""
    title = _html_title(data)
    if not title:
        return None
    return title.split(" | ", 1)[0].strip() or None


def _build_draft(
    *,
    source: Path,
    style: str,
    cid: int,
    results: dict[str, Any],
    sha256: str,
    fallback_name: Optional[str] = None,
) -> CompoundDraft:
    properties = {
        "xlogp3": results.get("xlogp3"),
        "melting_point": results.get("melting_point"),
        "boiling_point": results.get("boiling_point"),
        "density": results.get("density"),
        "solubility": results.get("solubility"),
        "hbd": results.get("hbd"),
        "hba": results.get("hba"),
    }
    return CompoundDraft(
        name={"en": _display_name(source, style, fallback=fallback_name)},
        provenance={
            "source_file": source.name,
            "sha256": sha256,
            "parsed_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        },
        iupac_name=results.get("iupac_name"),
        cas=results.get("cas"),
        formula=results.get("formula"),
        mw=results.get("mw"),
        pubchem={
            "cid": cid,
            "inchikey": results.get("inchikey"),
            "smiles": results.get("smiles"),
        },
        properties=properties,
    )


__all__ = [
    "ImportParseError",
    "PubChemImporterError",
    "parse",
    "parse_filename",
    "detect_encoding",
    "LABELS",
    "REQUIRED_KEYS",
    "SOLUBILITY_UNITS",
]
