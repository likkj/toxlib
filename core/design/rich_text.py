"""实验记录四部分富文本的白名单消毒（b-1535 attempt-2）。

四部分自由书写字段（``objective_text`` / ``materials_text`` / ``results_text`` /
``analysis_text``）由前端富文本编辑器产出 HTML。落盘前由本模块做**白名单消毒**
防 XSS：

- 只保留白名单标签（标题 / 段落 / 换行 / 加粗 / 斜体 / 下划线 / 删除线 / 列表 /
  引用 / 代码 / 表格 / 链接 / 图片 / 分隔线 / 上标下标 / 颜色方案等）；
- ``script`` / ``style`` / ``iframe`` / ``object`` / ``embed`` / ``svg`` 等危险
  标签连同内容一起丢弃；其余未知标签只丢标签、保留文本；
- 属性只保留白名单（``a[href]`` / ``img[src]`` / 表格跨度 / 对齐 /
  有限 ``style`` 白名单）；``javascript:`` / ``data:`` 等危险 URL 直接去掉；
- 旧记录里的**纯文本**（不含 ``<``）原样保留（逐字兼容，不强制包成 HTML）。

本模块只做纯字符串处理，不碰磁盘（原则 1 判据④）。
"""

from __future__ import annotations

import html as _html
import re
from html.parser import HTMLParser
from typing import Any, Optional

#: 保留的标签（小写）。``b`` / ``strong``、``i`` / ``em``、``s`` / ``strike`` /
#: ``del`` 都保留原标签名（不同浏览器 execCommand 产出不同）。
ALLOWED_TAGS = frozenset(
    {
        "h1",
        "h2",
        "h3",
        "h4",
        "p",
        "div",
        "br",
        "hr",
        "span",
        "b",
        "strong",
        "i",
        "em",
        "u",
        "s",
        "strike",
        "del",
        "sup",
        "sub",
        "blockquote",
        "pre",
        "code",
        "ul",
        "ol",
        "li",
        "table",
        "thead",
        "tbody",
        "tfoot",
        "tr",
        "th",
        "td",
        "a",
        "img",
    }
)

#: 自带换行 / 无结束标签的空元素。
VOID_TAGS = frozenset({"br", "hr", "img"})

#: 危险标签：连同内部内容一起丢弃。
DROP_CONTENT_TAGS = frozenset(
    {
        "script",
        "style",
        "iframe",
        "object",
        "embed",
        "noscript",
        "template",
        "svg",
        "math",
        "form",
        "input",
        "button",
        "textarea",
        "select",
        "option",
        "link",
        "meta",
        "base",
    }
)

#: 允许在哪些标签上保留 style 及其属性白名单。
_ALIGN_ATTRS = frozenset({"align", "style"})
_GLOBAL_ATTRS = frozenset({"style"})
ALLOWED_ATTRS: dict[str, frozenset[str]] = {
    "a": frozenset({"href", "title", "target", "rel"}),
    "img": frozenset({"src", "alt", "title", "width", "height"}),
    "td": _ALIGN_ATTRS | {"colspan", "rowspan"},
    "th": _ALIGN_ATTRS | {"colspan", "rowspan"},
    "tr": frozenset({"align"}),
    "table": frozenset({"align", "cellpadding", "cellspacing"}),
    "p": _ALIGN_ATTRS,
    "div": _ALIGN_ATTRS,
    "h1": _ALIGN_ATTRS,
    "h2": _ALIGN_ATTRS,
    "h3": _ALIGN_ATTRS,
    "h4": _ALIGN_ATTRS,
    "span": _ALIGN_ATTRS,
    "blockquote": frozenset({"style"}),
    "pre": frozenset({"style"}),
    "code": frozenset({"style"}),
    "ul": frozenset({"style"}),
    "ol": frozenset({"style"}),
    "li": frozenset({"style"}),
}
# 未列出的允许标签默认只允许 style（如 b/i/u 不应带属性；保持白名单收紧）。
ALLOWED_ATTRS = {
    tag: ALLOWED_ATTRS.get(tag, _GLOBAL_ATTRS) for tag in ALLOWED_TAGS
}

_STYLE_PROPS = frozenset(
    {
        "color",
        "background-color",
        "text-align",
        "font-weight",
        "font-style",
        "text-decoration",
    }
)
_COLOR_RE = re.compile(
    r"^(?:#[0-9a-fA-F]{3,8}|rgba?\([\d\s.,%]+\)|hsla?\([\d\s.,%deg]+\)|[a-zA-Z]{3,20})$"
)
_ALIGN_RE = re.compile(r"^(?:left|center|right|justify)$", re.I)
_WEIGHT_RE = re.compile(r"^(?:normal|bold|bolder|lighter|[1-9]00)$", re.I)
_STYLE_FONT_RE = re.compile(r"^(?:normal|italic|oblique)$", re.I)
_TEXT_DECOR_RE = re.compile(
    r"^(?:none|underline|line-through|overline)(?:\s+(?:underline|line-through|overline))*$",
    re.I,
)
_DIM_RE = re.compile(r"^\d{1,4}%?$")
_SPAN_RE = re.compile(r"^\d{1,3}$")
_TARGET_RE = re.compile(r"^_(?:blank|self)$", re.I)
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


def _clean_style(value: str) -> str:
    kept: list[str] = []
    for raw in str(value or "").split(";"):
        if ":" not in raw:
            continue
        prop, _, val = raw.partition(":")
        prop = prop.strip().lower()
        val = val.strip()
        if prop not in _STYLE_PROPS or not val:
            continue
        if any(ch in val for ch in ("\\", "(", ")", "\"", "'", "<", ">")) and not (
            val.lower().startswith(("rgb(", "rgba(", "hsl(", "hsla("))
            and prop in ("color", "background-color")
        ):
            # 只允许受控的 rgb()/hsl() 函数形态，不接受 url()/expression() 等。
            if not _COLOR_RE.match(val):
                continue
        ok = False
        if prop in ("color", "background-color"):
            ok = bool(_COLOR_RE.match(val))
        elif prop == "text-align":
            ok = bool(_ALIGN_RE.match(val))
        elif prop == "font-weight":
            ok = bool(_WEIGHT_RE.match(val))
        elif prop == "font-style":
            ok = bool(_STYLE_FONT_RE.match(val))
        elif prop == "text-decoration":
            ok = bool(_TEXT_DECOR_RE.match(val))
        if ok:
            kept.append(f"{prop}: {val}")
    return "; ".join(kept)


def _safe_url(value: str, *, kind: str) -> Optional[str]:
    url = str(value or "").strip()
    if not url or _CONTROL_RE.search(url) or "<" in url or ">" in url:
        return None
    lowered = url.lower()
    if lowered.startswith(("javascript:", "vbscript:", "data:")):
        return None
    if kind == "img":
        if lowered.startswith(("http://", "https://")):
            return url
        # 项目内相对路径（assets/... 或 /api/photo?...）；拒绝协议相对 //host。
        if lowered.startswith("//"):
            return None
        if lowered.startswith("/api/photo?") or (
            not lowered.startswith("/") and ".." not in url.split("/")
        ):
            return url
        return None
    # a[href]
    if lowered.startswith(("http://", "https://", "mailto:")):
        return url
    if lowered.startswith("#"):
        return url
    if lowered.startswith("//"):
        return None
    if ":" in url.split("/", 1)[0]:
        return None
    return url


class _RichTextSanitizer(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self._stack: list[str] = []
        self._drop_depth = 0
        self.has_media = False
        self.has_text = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        name = str(tag or "").lower()
        if self._drop_depth:
            if name in DROP_CONTENT_TAGS:
                self._drop_depth += 1
            return
        if name in DROP_CONTENT_TAGS:
            self._drop_depth = 1
            return
        if name not in ALLOWED_TAGS:
            return
        allowed = ALLOWED_ATTRS.get(name, frozenset())
        rendered: list[str] = []
        raw_attrs = {str(k or "").lower(): v for k, v in attrs}
        has_href = False
        for key, value in raw_attrs.items():
            if key not in allowed or value is None:
                continue
            text = str(value).strip()
            if key == "style":
                cleaned = _clean_style(text)
                if cleaned:
                    rendered.append(f'style="{_html.escape(cleaned, quote=True)}"')
            elif key == "href":
                safe = _safe_url(text, kind="href")
                if safe is not None:
                    has_href = True
                    rendered.append(f'href="{_html.escape(safe, quote=True)}"')
            elif key == "src":
                safe = _safe_url(text, kind="img")
                if safe is not None:
                    rendered.append(f'src="{_html.escape(safe, quote=True)}"')
            elif key in ("align",):
                if _ALIGN_RE.match(text):
                    rendered.append(f'align="{text.lower()}"')
            elif key in ("colspan", "rowspan"):
                if _SPAN_RE.match(text) and text != "0":
                    rendered.append(f'{key}="{text}"')
            elif key in ("width", "height"):
                if _DIM_RE.match(text):
                    rendered.append(f'{key}="{text}"')
            elif key in ("cellpadding", "cellspacing"):
                if _SPAN_RE.match(text):
                    rendered.append(f'{key}="{text}"')
            elif key == "target":
                if _TARGET_RE.match(text):
                    rendered.append(f'target="{text.lower()}"')
            elif key == "rel":
                continue  # 由下面统一补 noopener
            else:
                rendered.append(f'{key}="{_html.escape(text, quote=True)}"')
        if name == "a":
            if not has_href:
                # 非法 / 缺失 href：丢弃 <a> 包装，只保留内部文本。
                return
            rel = 'rel="noopener noreferrer"'
            if not any(item.startswith("target=") for item in rendered):
                rendered.append('target="_blank"')
            rendered.append(rel)
        attr_text = (" " + " ".join(rendered)) if rendered else ""
        if name == "img":
            if "src=" not in attr_text:
                return
            self.has_media = True
        if name == "hr":
            self.has_media = True
        if name == "table":
            self.has_media = True
        if name in VOID_TAGS:
            self.out.append(f"<{name}{attr_text}>")
        else:
            self._stack.append(name)
            self.out.append(f"<{name}{attr_text}>")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        self.handle_starttag(tag, attrs)
        name = str(tag or "").lower()
        if name not in VOID_TAGS and self._stack and self._stack[-1] == name:
            self._stack.pop()
            self.out.append(f"</{name}>")

    def handle_endtag(self, tag: str) -> None:
        name = str(tag or "").lower()
        if self._drop_depth:
            if name in DROP_CONTENT_TAGS:
                self._drop_depth -= 1
            return
        if name not in ALLOWED_TAGS or name in VOID_TAGS:
            return
        if name not in self._stack:
            return
        # 弹到匹配的标签为止，保证闭合平衡。
        while self._stack:
            open_tag = self._stack.pop()
            self.out.append(f"</{open_tag}>")
            if open_tag == name:
                break

    def handle_data(self, data: str) -> None:
        if self._drop_depth or not data:
            return
        if data.strip():
            self.has_text = True
        self.out.append(_html.escape(data, quote=False))

    def handle_comment(self, data: str) -> None:
        return

    def handle_decl(self, decl: str) -> None:
        return

    def handle_pi(self, data: str) -> None:
        return

    def unknown_decl(self, data: str) -> None:
        return


def sanitize_rich_html(value: Any) -> Optional[str]:
    """消毒四部分富文本字段；空 / 只有空壳标签返回 ``None``。

    - 不含 ``<`` 的旧纯文本原样返回（首尾去空白），保持逐字兼容；
    - 含标签的 HTML 经白名单消毒（危险标签连内容丢弃、事件属性全部丢弃、
      URL 协议与 style 白名单过滤）；
    - 消毒后没有任何文本也没有图片 / 分隔线 / 表格则视为空。
    """
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if "<" not in text:
        return text
    parser = _RichTextSanitizer()
    try:
        parser.feed(text)
        parser.close()
    except Exception:
        # 解析异常按空处理（绝不原样放回未消毒内容）。
        return None
    while parser._stack:
        parser.out.append(f"</{parser._stack.pop()}>")
    out = "".join(parser.out).strip()
    if not out:
        return None
    if not parser.has_text and not parser.has_media:
        return None
    return out


class _PlainTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._drop_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        name = str(tag or "").lower()
        if self._drop_depth:
            if name in DROP_CONTENT_TAGS:
                self._drop_depth += 1
            return
        if name in DROP_CONTENT_TAGS:
            self._drop_depth = 1
        elif name in ("br", "p", "div", "li", "h1", "h2", "h3", "h4", "tr", "blockquote", "pre"):
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        name = str(tag or "").lower()
        if self._drop_depth:
            if name in DROP_CONTENT_TAGS:
                self._drop_depth -= 1

    def handle_data(self, data: str) -> None:
        if not self._drop_depth and data:
            self.parts.append(data)


def rich_text_plain(value: Any) -> str:
    """富文本 / 纯文本 → 单行纯文本（用于 purpose 派生与展示兜底）。"""
    if value is None:
        return ""
    text = str(value)
    if "<" not in text:
        return " ".join(text.split())
    parser = _PlainTextExtractor()
    try:
        parser.feed(text)
        parser.close()
    except Exception:
        return ""
    return " ".join("".join(parser.parts).split())


__all__ = [
    "ALLOWED_TAGS",
    "ALLOWED_ATTRS",
    "sanitize_rich_html",
    "rich_text_plain",
]
