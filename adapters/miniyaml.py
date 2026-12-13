"""``core/rules`` 所需 YAML 子集的极简解析器（纯标准库，无第三方）。

为什么不声明 PyYAML 依赖（b-381 取舍，见 ``docs/architecture/15``）：规则 YAML 是本项目
自己定的格式，形状写在 ``core/rules/README.md``，只用到四样东西——块映射、块序列、
``{...}`` 流映射、标量（字符串 / 数字 / 布尔 / null）。子集可控，标准库解析器约 200 行，
比在 ``pyproject.toml`` 里引一个第三方依赖更符合本项目「标准库优先」的一贯口径。

**支持**：缩进块映射与块序列（``key:`` / ``- item``）、流映射 ``{a: 1, b: "x"}``、
流序列 ``[a, b]``、单双引号标量、``#`` 注释、``true`` / ``false`` / ``null`` / ``~`` /
整数 / 浮点。**不支持**：多行标量（``|`` / ``>``）、锚点与别名、标签（``!!``）、
多文档（``---`` 只当作分隔行跳过）、复杂键。遇到不支持的写法抛 ``YamlError``，
由调用方按坏文件跳过。

用法与 PyYAML 的 ``safe_load`` 同名同签名::

    from adapters import miniyaml
    data = miniyaml.safe_load(text)
"""

from __future__ import annotations

import re
from typing import Any

__all__ = ["safe_load", "YamlError"]

_ESCAPES = {
    "n": "\n",
    "t": "\t",
    "r": "\r",
    '"': '"',
    "\\": "\\",
    "/": "/",
    "0": "\0",
}
_INT_RE = re.compile(r"[-+]?\d+")
_FLOAT_RE = re.compile(r"[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?")


class YamlError(ValueError):
    """子集之外的 YAML 写法。"""


# --------------------------------------------------------------------------- #
# 预处理：去注释、去空行、记录缩进
# --------------------------------------------------------------------------- #
def _strip_comment(line: str) -> str:
    """去掉引号外的 ``#`` 注释；``#`` 必须在行首或前一个字符是空白。"""
    out: list[str] = []
    quote: str | None = None
    index = 0
    while index < len(line):
        char = line[index]
        if quote:
            out.append(char)
            if quote == '"' and char == "\\" and index + 1 < len(line):
                out.append(line[index + 1])
                index += 2
                continue
            if char == quote:
                quote = None
            index += 1
            continue
        if char in ('"', "'"):
            quote = char
            out.append(char)
            index += 1
            continue
        if char == "#" and (index == 0 or line[index - 1] in " \t"):
            break
        out.append(char)
        index += 1
    return "".join(out).rstrip()


def _prepare(text: str) -> list[tuple[int, str]]:
    lines: list[tuple[int, str]] = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        stripped = _strip_comment(raw)
        content = stripped.strip()
        if not content or content in ("---", "..."):
            continue
        leading = stripped[: len(stripped) - len(stripped.lstrip(" \t"))]
        if "\t" in leading:
            raise YamlError("缩进不能使用制表符")
        lines.append((len(leading), content))
    return lines


# --------------------------------------------------------------------------- #
# 结构解析
# --------------------------------------------------------------------------- #
def _is_sequence_item(content: str) -> bool:
    return content == "-" or content.startswith("- ")


def _parse_block(lines: list[tuple[int, str]], index: int, indent: int) -> tuple[Any, int]:
    content = lines[index][1]
    if _is_sequence_item(content):
        return _parse_sequence(lines, index, indent)
    if _find_entry_colon(content) is None and not content[:1] in ("{", "["):
        if index + 1 != len(lines):
            raise YamlError(f"标量文档后还有其它行：{lines[index + 1][1]!r}")
        return _parse_scalar(content), index + 1
    return _parse_mapping(lines, index, indent)


def _parse_sequence(
    lines: list[tuple[int, str]], index: int, indent: int
) -> tuple[list[Any], int]:
    items: list[Any] = []
    while index < len(lines):
        line_indent, content = lines[index]
        if line_indent != indent or not _is_sequence_item(content):
            break
        rest = content[1:].strip()
        index += 1
        if rest == "":
            if index < len(lines) and lines[index][0] > indent:
                value, index = _parse_block(lines, index, lines[index][0])
            else:
                value = None
            items.append(value)
            continue
        if _find_entry_colon(rest) is not None:
            if index < len(lines) and lines[index][0] > indent:
                child_indent = lines[index][0]
            else:
                child_indent = indent + 2
            value, index = _parse_mapping(lines, index, child_indent, first=rest)
            items.append(value)
        else:
            items.append(_parse_scalar_or_flow(rest))
    return items, index


def _parse_mapping(
    lines: list[tuple[int, str]],
    index: int,
    indent: int,
    first: str | None = None,
) -> tuple[dict[str, Any], int]:
    result: dict[str, Any] = {}
    if first is not None:
        key, raw = _split_entry(first)
        if raw == "":
            if index < len(lines) and lines[index][0] > indent:
                value, index = _parse_block(lines, index, lines[index][0])
            else:
                value = None
        else:
            value = _parse_scalar_or_flow(raw)
        result[key] = value
    while index < len(lines):
        line_indent, content = lines[index]
        if line_indent != indent or _is_sequence_item(content):
            break
        key, raw = _split_entry(content)
        index += 1
        if raw == "":
            if index < len(lines) and lines[index][0] > indent:
                value, index = _parse_block(lines, index, lines[index][0])
            else:
                value = None
        else:
            value = _parse_scalar_or_flow(raw)
        result[key] = value
    return result, index


# --------------------------------------------------------------------------- #
# 行内条目与标量
# --------------------------------------------------------------------------- #
def _find_entry_colon(content: str) -> int | None:
    """找到深度 0、引号外、后接空白或行尾的 ``:``。"""
    depth = 0
    quote: str | None = None
    index = 0
    while index < len(content):
        char = content[index]
        if quote:
            if quote == '"' and char == "\\":
                index += 2
                continue
            if char == quote:
                quote = None
            index += 1
            continue
        if char in ('"', "'"):
            quote = char
        elif char in "{[":
            depth += 1
        elif char in "}]":
            depth -= 1
        elif char == ":" and depth == 0:
            if index + 1 == len(content) or content[index + 1] in " \t":
                return index
        index += 1
    return None


def _split_entry(content: str) -> tuple[str, str]:
    colon = _find_entry_colon(content)
    if colon is None:
        raise YamlError(f"不是 key: value 形式：{content!r}")
    key = _parse_key(content[:colon].strip())
    return key, content[colon + 1 :].strip()


def _parse_key(raw: str) -> str:
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in ('"', "'"):
        return str(_parse_scalar(raw))
    return raw


def _split_top(text: str, separator: str = ",") -> list[str]:
    parts: list[str] = []
    depth = 0
    quote: str | None = None
    start = 0
    index = 0
    while index < len(text):
        char = text[index]
        if quote:
            if quote == '"' and char == "\\":
                index += 2
                continue
            if char == quote:
                quote = None
            index += 1
            continue
        if char in ('"', "'"):
            quote = char
        elif char in "{[":
            depth += 1
        elif char in "}]":
            depth -= 1
        elif char == separator and depth == 0:
            parts.append(text[start:index])
            start = index + 1
        index += 1
    parts.append(text[start:])
    return [part.strip() for part in parts if part.strip()]


def _parse_scalar_or_flow(raw: str) -> Any:
    value = raw.strip()
    if value.startswith("{") and value.endswith("}"):
        return _parse_flow_mapping(value[1:-1])
    if value.startswith("[") and value.endswith("]"):
        return [_parse_scalar_or_flow(part) for part in _split_top(value[1:-1])]
    return _parse_scalar(value)


def _parse_flow_mapping(body: str) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for part in _split_top(body):
        colon = _find_entry_colon(part)
        if colon is None:
            raise YamlError(f"流映射条目不是 key: value：{part!r}")
        key = _parse_key(part[:colon].strip())
        result[key] = _parse_scalar_or_flow(part[colon + 1 :])
    return result


def _parse_scalar(raw: str) -> Any:
    value = raw.strip()
    if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        return _unescape(value[1:-1])
    if len(value) >= 2 and value[0] == "'" and value[-1] == "'":
        return value[1:-1].replace("''", "'")
    lowered = value.lower()
    if lowered in ("", "null", "~"):
        return None
    if lowered == "true":
        return True
    if lowered == "false":
        return False
    if _INT_RE.fullmatch(value):
        return int(value)
    if _FLOAT_RE.fullmatch(value):
        return float(value)
    return value


def _unescape(text: str) -> str:
    out: list[str] = []
    index = 0
    while index < len(text):
        char = text[index]
        if char == "\\" and index + 1 < len(text):
            out.append(_ESCAPES.get(text[index + 1], text[index + 1]))
            index += 2
            continue
        out.append(char)
        index += 1
    return "".join(out)


# --------------------------------------------------------------------------- #
# 入口
# --------------------------------------------------------------------------- #
def safe_load(text: str) -> Any:
    """把 YAML 文本解析成 Python 对象；空文本返回 ``None``。"""
    lines = _prepare(text)
    if not lines:
        return None
    value, index = _parse_block(lines, 0, lines[0][0])
    if index != len(lines):
        raise YamlError(f"第 {index + 1} 行缩进或结构不合法：{lines[index][1]!r}")
    return value
