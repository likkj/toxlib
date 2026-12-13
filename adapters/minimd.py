"""极简 Markdown → HTML（只覆盖《化合物库 PubChem 导入引导》用到的语法）。

为什么自己写：本仓没有前端构建步骤，参考栏也没有第三方 md 渲染器可复用
（``adapters/miniyaml.py`` 是同一路数：够用的小解析器，不引依赖）。

支持：ATX 标题、段落、有序 / 无序列表、引用块、图片、行内代码、加粗。
其余语法按普通文本输出；所有文本先做 HTML 转义，正文里的尖括号不会被当成标签。
图片地址交给调用方的 ``image_src`` 解析，返回空串则丢掉该图。
"""

from __future__ import annotations

import html
import re
from typing import Callable

_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
_ORDERED = re.compile(r"^\d+\.\s+(.*)$")
_UNORDERED = re.compile(r"^[-*]\s+(.*)$")
_IMAGE = re.compile(r"^!\[([^\]]*)\]\(([^)]+)\)\s*$")
_QUOTE = re.compile(r"^>\s?(.*)$")
_CODE = re.compile(r"`([^`]+)`")
_BOLD = re.compile(r"\*\*([^*]+)\*\*")


def _is_block(line: str) -> bool:
    stripped = line.strip()
    return bool(
        _HEADING.match(stripped)
        or _IMAGE.match(stripped)
        or _ORDERED.match(stripped)
        or _UNORDERED.match(stripped)
        or _QUOTE.match(stripped)
    )


def _inline(text: str) -> str:
    """行内格式：先转义，再贴标签（顺序不能反，否则标签会被转义掉）。"""
    escaped = html.escape(text, quote=False)
    escaped = _CODE.sub(r"<code>\1</code>", escaped)
    return _BOLD.sub(r"<strong>\1</strong>", escaped)


def to_html(text: str, *, image_src: Callable[[str], str] | None = None) -> str:
    """把受控的 Markdown 文本转成 HTML 片段。

    ``image_src`` 接收正文里的原始地址（如 ``images/pubchem-dmso-page.png``），
    返回可请求的 URL；默认原样使用，调用方可借它做白名单映射。
    """
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: list[str] = []
    i = 0
    total = len(lines)
    while i < total:
        line = lines[i]
        stripped = line.strip()
        if not stripped:
            i += 1
            continue

        heading = _HEADING.match(stripped)
        if heading:
            level = len(heading.group(1))
            out.append(f"<h{level}>{_inline(heading.group(2))}</h{level}>")
            i += 1
            continue

        image = _IMAGE.match(stripped)
        if image:
            alt, src = image.group(1), image.group(2)
            url = image_src(src) if image_src else src
            if url:
                out.append(
                    f'<p><img src="{html.escape(url, quote=True)}"'
                    f' alt="{html.escape(alt, quote=True)}"></p>'
                )
            i += 1
            continue

        if _QUOTE.match(stripped):
            parts = []
            while i < total:
                match = _QUOTE.match(lines[i].strip())
                if not match:
                    break
                parts.append(match.group(1))
                i += 1
            out.append(f"<blockquote><p>{_inline(' '.join(parts))}</p></blockquote>")
            continue

        if _ORDERED.match(stripped):
            items = []
            while i < total:
                match = _ORDERED.match(lines[i].strip())
                if not match:
                    break
                items.append(match.group(1))
                i += 1
            out.append("<ol>" + "".join(f"<li>{_inline(item)}</li>" for item in items) + "</ol>")
            continue

        if _UNORDERED.match(stripped):
            items = []
            while i < total:
                match = _UNORDERED.match(lines[i].strip())
                if not match:
                    break
                items.append(match.group(1))
                i += 1
            out.append("<ul>" + "".join(f"<li>{_inline(item)}</li>" for item in items) + "</ul>")
            continue

        parts = []
        while i < total and lines[i].strip() and not _is_block(lines[i]):
            parts.append(lines[i].strip())
            i += 1
        out.append(f"<p>{_inline(' '.join(parts))}</p>")

    return "\n".join(out)
