"""风格包（theme）manifest 契约与校验（b-1493）。

与插件（``core/plugins/manifest.py``）平行的独立机制：

- 根目录 ``<repo>/themes/<id>/``（内置只读）与 ``<state_home>/themes/<id>/``（用户可写），
  与 ``plugins/`` 分属两个文件夹，不注册进插件注册表；
- manifest 文件名 ``theme.json``，未知字段一律拒绝；
- 入口 ``entry`` 是包内相对 POSIX ``.css``；CSS 为纯样式（禁止 @import / 外链 /
  脚本 / expression() / javascript: / 外部字体下载；安全检查针对剥注释后的文本），
  ``url()`` 允许包内相对 ``assets/`` 资源与白名单 MIME 的 ``data:`` URI（b-1522）；
- ``hostThemeApiVersion`` 与插件 ``host_api_version`` 同口径：MAJOR 与
  :data:`core.version.HOST_API_VERSION` 的 MAJOR 一致即可；
- 每个主题入口 CSS 必须同时定义 8 个宿主 CSS 变量（--fg / --muted / --line / --accent /
  --accent-strong / --danger / --focus / --bg，取值保持颜色语义）与 light / dark
  两套 token（``prefers-color-scheme: dark`` 跟随系统、``[data-appearance="light|dark"]``
  手动锁定）；包内其它辅助 CSS 只做安全禁区与 ``url()`` 检查（b-1522）。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Optional

from core.version import HOST_API_VERSION

MANIFEST_FILENAME = "theme.json"
MANIFEST_VERSION = 1

THEME_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
SEMVER_RE = re.compile(
    r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
    r"(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$"
)

#: 8 个宿主与插件共用的硬契约 CSS 变量（名字与颜色语义不得改）。
REQUIRED_CSS_VARS = (
    "fg",
    "muted",
    "line",
    "accent",
    "accent-strong",
    "danger",
    "focus",
    "bg",
)

#: 静态服务允许的后缀（只端出样式 / 字体 / 图片，绝不端出 .js/.mjs/.html/.py/.json）。
THEME_STATIC_TYPES = {
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".avif": "image/avif",
    ".woff2": "font/woff2",
    ".woff": "font/woff",
    ".ttf": "font/ttf",
}

#: 包内允许携带的文件后缀：静态资源 + 署名 / 许可说明（.md/.txt 不对外静态服务）。
THEME_PACKAGE_SUFFIXES = frozenset(THEME_STATIC_TYPES) | {".md", ".txt"}

#: 入口 / preview 允许的后缀。
ENTRY_SUFFIXES = (".css",)
PREVIEW_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp")

#: 包内相对 POSIX 路径的 ASCII 安全字符集（b-1497 R2 单一真源）：字母 / 数字 / _ / - / .。
#: manifest 校验、静态路由（theme_store.resolve_theme_static）与首屏注入（server）
#: 共用它；拒绝空格、非 ASCII（中文）、反斜杠、盘符、`:` 等。
THEME_REL_SAFE_RE = re.compile(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*")
#: 入口 ``entry`` 的完整形态：ASCII 安全相对 POSIX 路径 + ``.css`` 后缀。
THEME_ENTRY_RE = re.compile(rf"{THEME_REL_SAFE_RE.pattern}\.css")


def is_safe_theme_rel(value: Any) -> bool:
    """包内相对 POSIX 路径是否只用 ASCII 安全字符集且无 ``..`` / 隐藏段。"""
    if not isinstance(value, str) or not value:
        return False
    if not THEME_REL_SAFE_RE.fullmatch(value):
        return False
    return not any(part == ".." or part.startswith(".") for part in value.split("/"))


def is_valid_theme_entry(value: Any) -> bool:
    """``entry`` 是否合法：匹配 :data:`THEME_ENTRY_RE` 且无 ``..`` / 隐藏段。"""
    return (
        isinstance(value, str)
        and bool(THEME_ENTRY_RE.fullmatch(value))
        and is_safe_theme_rel(value)
    )

#: theme.css 中一律禁止的写法（错误消息里的 reason 一并给出）。
FORBIDDEN_CSS_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"@import\b", "@import 不允许（主题只能引用本包内资源）"),
    (r"@namespace\b", "@namespace 不允许"),
    (r"(?i)https?://", "不允许出现 http(s):// 外链"),
    (r"(?i)expression\s*\(", "不允许 expression()"),
    (r"(?i)javascript\s*:", "不允许 javascript: 协议"),
    (r"(?i)<\s*script", "不允许 <script>"),
    (r"(?i)-moz-binding\s*:", "不允许 -moz-binding"),
    (r"(?i)behavior\s*:", "不允许 CSS behavior"),
)

_URL_RE = re.compile(r"(?i)url\(\s*(['\"]?)(.*?)\1\s*\)")
#: data: URI（b-1522）：``data:<mime>[;params],<payload>``。
_DATA_URI_RE = re.compile(r"^data:([^;,]*)((?:;[^,]*)*),(.*)$", re.IGNORECASE | re.S)
_APPEARANCE_LIGHT_RE = re.compile(r"""\[data-appearance\s*=\s*['"]light['"]\s*\]""")
_APPEARANCE_DARK_RE = re.compile(r"""\[data-appearance\s*=\s*['"]dark['"]\s*\]""")
_PREFERS_DARK_RE = re.compile(r"prefers-color-scheme\s*:\s*dark", re.IGNORECASE)

#: theme.json 顶层允许字段（未知字段拒绝）。
_TOP_KEYS = {
    "manifestVersion",
    "id",
    "name",
    "version",
    "hostThemeApiVersion",
    "entry",
    "description",
    "author",
    "preview",
    "tokens",
}
_TOKEN_KEY_RE = re.compile(r"^--[a-z0-9][a-z0-9-]*$")


class ThemeManifestError(ValueError):
    """主题包不合法；``path`` 是字段 / 文件路径，``message`` 是原因。"""

    def __init__(self, path: str, message: str) -> None:
        self.path = path
        self.message = message
        super().__init__(f"{path}: {message}")


@dataclass(frozen=True)
class ThemeManifest:
    theme_id: str
    name: str
    version: str
    host_theme_api_version: str
    entry: str
    manifest_version: int = MANIFEST_VERSION
    description: str = ""
    author: str = ""
    preview: Optional[str] = None
    tokens: dict[str, str] = field(default_factory=dict)


def _check_keys(data: dict[str, Any], allowed: set[str], path: str) -> None:
    unknown = sorted(set(data) - allowed)
    if unknown:
        raise ThemeManifestError(
            f"{path}.{unknown[0]}", f"未知字段（允许：{', '.join(sorted(allowed))}）"
        )


def _require_str(data: dict[str, Any], key: str, path: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ThemeManifestError(f"{path}.{key}", "必须是非空字符串")
    return value


def _safe_rel(value: str, path: str) -> str:
    """包内相对 POSIX 路径：拒绝绝对 / 盘符 / ``..`` / 反斜杠。"""
    if "\\" in value:
        raise ThemeManifestError(path, "路径必须用 / 分隔（不接受反斜杠）")
    pure = PurePosixPath(value)
    if pure.is_absolute() or value.startswith("/") or re.match(r"^[A-Za-z]:", value):
        raise ThemeManifestError(path, "路径必须是包内相对路径")
    parts = [part for part in pure.parts if part not in ("", ".")]
    if not parts or any(part == ".." for part in parts):
        raise ThemeManifestError(path, "路径不能包含 .. 或为空")
    if any(part.startswith(".") for part in parts):
        raise ThemeManifestError(path, "路径不能包含隐藏段")
    return "/".join(parts)


def _semver_major(value: str, path: str) -> int:
    if not isinstance(value, str) or not SEMVER_RE.match(value):
        raise ThemeManifestError(path, f"必须是 SemVer（如 1.2.3）：{value!r}")
    return int(value.split(".", 1)[0])


def validate_manifest(
    data: Any,
    *,
    root: Optional[Path | str] = None,
    dir_name: Optional[str] = None,
) -> ThemeManifest:
    """校验 theme.json；``root`` 给出时核对 entry / preview 文件存在。"""
    if not isinstance(data, dict):
        raise ThemeManifestError("$", "manifest 必须是 JSON 对象")
    _check_keys(data, _TOP_KEYS, "$")

    version_value = data.get("manifestVersion")
    if (
        isinstance(version_value, bool)
        or not isinstance(version_value, int)
        or version_value != MANIFEST_VERSION
    ):
        raise ThemeManifestError(
            "$.manifestVersion", f"必须是 {MANIFEST_VERSION}，实际 {version_value!r}"
        )

    theme_id = _require_str(data, "id", "$")
    if len(theme_id) > 64 or not THEME_ID_RE.match(theme_id):
        raise ThemeManifestError(
            "$.id",
            "只允许小写字母 / 数字 / _ / -，且以字母或数字开头（≤64 字符）",
        )
    if dir_name is not None and theme_id != dir_name:
        raise ThemeManifestError(
            "$.id", f"必须与所在目录名一致（目录 {dir_name!r}，manifest {theme_id!r}）"
        )

    name = _require_str(data, "name", "$")
    version = _require_str(data, "version", "$")
    _semver_major(version, "$.version")
    host_version = _require_str(data, "hostThemeApiVersion", "$")
    host_major = _semver_major(host_version, "$.hostThemeApiVersion")
    expected_major = int(HOST_API_VERSION.split(".", 1)[0])
    if host_major != expected_major:
        raise ThemeManifestError(
            "$.hostThemeApiVersion",
            f"宿主主题接口 MAJOR 为 {expected_major}（{HOST_API_VERSION}），"
            f"manifest 声明 {host_version}",
        )

    description = data.get("description", "")
    if not isinstance(description, str):
        raise ThemeManifestError("$.description", "必须是字符串")
    author = data.get("author", "")
    if not isinstance(author, str):
        raise ThemeManifestError("$.author", "必须是字符串")

    entry_raw = _require_str(data, "entry", "$")
    entry = _safe_rel(entry_raw, "$.entry")
    if not is_valid_theme_entry(entry):
        raise ThemeManifestError(
            "$.entry",
            "入口必须匹配 ASCII 安全相对路径正则 "
            f"{THEME_ENTRY_RE.pattern}（仅字母/数字/_/-/.，无空格、中文、反斜杠、"
            f"盘符、.. 或隐藏段，后缀 .css）：{entry!r}",
        )
    if root is not None and not (Path(root) / entry).is_file():
        raise ThemeManifestError("$.entry", f"入口文件不存在：{entry}")

    preview: Optional[str] = None
    if "preview" in data:
        preview_raw = data["preview"]
        if not isinstance(preview_raw, str) or not preview_raw.strip():
            raise ThemeManifestError("$.preview", "必须是非空字符串")
        preview = _safe_rel(preview_raw, "$.preview")
        if PurePosixPath(preview).suffix.lower() not in PREVIEW_SUFFIXES:
            raise ThemeManifestError(
                "$.preview", f"预览图后缀必须是 {' / '.join(PREVIEW_SUFFIXES)} 之一"
            )
        if root is not None and not (Path(root) / preview).is_file():
            raise ThemeManifestError("$.preview", f"预览图不存在：{preview}")

    tokens: dict[str, str] = {}
    if "tokens" in data:
        raw_tokens = data["tokens"]
        if not isinstance(raw_tokens, dict):
            raise ThemeManifestError("$.tokens", "必须是对象")
        for key, value in raw_tokens.items():
            if not isinstance(key, str) or not _TOKEN_KEY_RE.match(key):
                raise ThemeManifestError(
                    "$.tokens", f"变量名必须匹配 ^--[a-z0-9][a-z0-9-]*$：{key!r}"
                )
            if (
                not isinstance(value, str)
                or not value.strip()
                or len(value) > 120
                or any(ch in value for ch in ";{}<>")
                or "url(" in value.lower()
            ):
                raise ThemeManifestError(
                    f"$.tokens.{key}", "取值必须是不含 ; { } < > 或 url( 的短字符串"
                )
            tokens[key] = value

    return ThemeManifest(
        theme_id=theme_id,
        name=name,
        version=version,
        host_theme_api_version=host_version,
        entry=entry,
        manifest_version=MANIFEST_VERSION,
        description=description,
        author=author,
        preview=preview,
        tokens=tokens,
    )


def load_manifest(
    root: Path | str, *, dir_name: Optional[str] = None
) -> ThemeManifest:
    """读 ``<root>/theme.json`` 并校验；缺失 / 非法一律 :class:`ThemeManifestError`。"""
    path = Path(root) / MANIFEST_FILENAME
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ThemeManifestError(MANIFEST_FILENAME, "文件不存在") from None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ThemeManifestError(MANIFEST_FILENAME, f"无法解析：{exc}") from None
    return validate_manifest(raw, root=root, dir_name=dir_name)


_CSS_COMMENT_RE = re.compile(r"/\*.*?\*/", re.S)
_VAR_DECL_RE = re.compile(r"^\s*(--[A-Za-z0-9_-]+)\s*:\s*(.*?)\s*$", re.S)
_VAR_REF_RE = re.compile(r"var\(\s*(--[A-Za-z0-9_-]+)")
#: ``:not([data-appearance="light"])`` 是暗色根的常见限定，不是浅色锁定。
_NOT_LIGHT_LOCK_RE = re.compile(
    r""":not\(\s*\[data-appearance\s*=\s*['"]light['"]\s*\]\s*\)"""
)


def _targets_root(selector: str) -> bool:
    """选择器是否直接作用于根元素（``:root`` / ``html`` + 复合限定）。

    ``:root:not(...)`` / ``:root[data-appearance="dark"]`` / ``html`` 为真；
    ``.unrelated``、``:root .child``、``div > html`` 等非根目标为假（b-1497 R1）。
    """
    text = selector.strip()
    match = re.match(r"^(?::root|html)(?![\w-])", text)
    if not match:
        return False
    square = paren = 0
    for ch in text[match.end():]:
        if ch == "[":
            square += 1
        elif ch == "]":
            square = max(0, square - 1)
        elif ch == "(":
            paren += 1
        elif ch == ")":
            paren = max(0, paren - 1)
        elif square == 0 and paren == 0 and (ch.isspace() or ch in ">+~"):
            return False
    return True


def _css_rule_blocks(text: str):
    """粗略扫描 CSS 规则块：产出 ``(in_dark_media, selector, {var: value})``。

    只解析契约校验要用的层级：顶层规则、``@media (prefers-color-scheme: dark)`` 内规则；
    其它 at-rule 仅透传父层媒体上下文。只收集自定义属性（``--*``）声明。
    """
    stack: list[dict[str, Any]] = []
    buf: list[str] = []
    quote = ""
    for ch in text:
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = ""
            continue
        if ch in ("'", '"'):
            quote = ch
            buf.append(ch)
            continue
        if ch == "{":
            prelude = "".join(buf).strip()
            buf = []
            parent_dark = stack[-1]["media_dark"] if stack else False
            is_at = prelude.startswith("@")
            stack.append(
                {
                    "prelude": prelude,
                    "is_at": is_at,
                    "media_dark": parent_dark
                    or (is_at and bool(_PREFERS_DARK_RE.search(prelude))),
                }
            )
            continue
        if ch == "}":
            content = "".join(buf).strip()
            buf = []
            if not stack:
                continue
            frame = stack.pop()
            if frame["is_at"]:
                continue
            decls: dict[str, str] = {}
            for part in content.split(";"):
                match = _VAR_DECL_RE.match(part)
                if match:
                    decls[match.group(1)] = match.group(2)
            yield frame["media_dark"], frame["prelude"], decls
            continue
        buf.append(ch)


def _css_variable_scopes(css: str) -> dict[str, dict[str, str]]:
    """按选择器段 / 媒体块归集自定义属性：root / light 锁定 / 系统暗色 / dark 锁定。"""
    scopes: dict[str, dict[str, str]] = {
        "root": {},
        "light": {},
        "dark-media": {},
        "dark": {},
    }
    text = _CSS_COMMENT_RE.sub("", css)
    for in_dark_media, selector, decls in _css_rule_blocks(text):
        if not decls:
            continue
        for part in selector.split(","):
            part = part.strip()
            if not part or not _targets_root(part):
                continue
            bare = _NOT_LIGHT_LOCK_RE.sub("", part)
            if in_dark_media:
                if _APPEARANCE_LIGHT_RE.search(bare):
                    continue
                scopes["dark-media"].update(decls)
            elif _APPEARANCE_DARK_RE.search(bare):
                scopes["dark"].update(decls)
            elif _APPEARANCE_LIGHT_RE.search(bare):
                scopes["light"].update(decls)
            else:
                scopes["root"].update(decls)
    return scopes


def _var_resolvable(var: str, effective: dict[str, str], scope: dict[str, str], seen: frozenset[str]):
    """返回 ``(可解析到字面值, 依赖链是否经过 scope 内的变量)``。"""
    if var in seen or var not in effective:
        return False, False
    value = effective[var]
    refs = _VAR_REF_RE.findall(value)
    touched = var in scope
    if not refs:
        return bool(value.strip()), touched
    for ref in refs:
        resolved, ref_touched = _var_resolvable(ref, effective, scope, seen | {var})
        if not resolved:
            return False, False
        touched = touched or ref_touched
    return True, touched


def _missing_vars(
    base: dict[str, str],
    scope: dict[str, str],
    *,
    must_touch_scope: bool,
) -> list[str]:
    """该段生效后仍未完整定义的必需变量（必须可解析到字面值）。

    ``must_touch_scope=True`` 用于 light 锁定段与暗色段：每个必需变量要么由该段
    直接重定义，要么其 ``var(--x)`` 映射链里有被该段覆盖的变量（禁止空壳段继承
    ``:root`` 的浅色值）。
    """
    effective = {**base, **scope}
    missing: list[str] = []
    for name in REQUIRED_CSS_VARS:
        var = f"--{name}"
        if var not in effective:
            missing.append(var)
            continue
        resolved, touched = _var_resolvable(var, effective, scope, frozenset())
        if not resolved or (must_touch_scope and not touched):
            missing.append(var)
    return missing


def _validate_data_uri(value: str, path: str) -> None:
    """校验 ``data:`` URI：MIME 白名单 + ``data:image/svg+xml`` 必须 base64（b-1522）。"""
    match = _DATA_URI_RE.match(value)
    if not match:
        raise ThemeManifestError(path, f"data: URI 格式不合法：{value[:80]!r}")
    mime = match.group(1).strip().lower()
    params = [part.strip().lower() for part in match.group(2).split(";") if part.strip()]
    payload = match.group(3)
    if not mime:
        raise ThemeManifestError(path, "data: URI 必须声明 MIME 类型")
    allowed = (
        mime.startswith("image/")
        or mime.startswith("font/")
        or mime.startswith("application/font-")
        or mime == "application/octet-stream"
    )
    if not allowed:
        raise ThemeManifestError(
            path,
            f"data: URI 的 MIME 不在白名单（仅 image/*、font/*、application/font-*、"
            f"application/octet-stream）：{mime!r}",
        )
    if mime == "image/svg+xml" and "base64" not in params:
        raise ThemeManifestError(path, "data:image/svg+xml 必须使用 base64 编码")
    if not payload.strip():
        raise ThemeManifestError(path, "data: URI 内容不能为空")


def validate_theme_css(
    css: Any, *, path: str = "theme.css", require_contract: bool = True
) -> None:
    """校验主题 CSS：禁外链 / 脚本 / @import + url() 白名单；``require_contract`` 为真时
    再要求 8 个宿主变量在 light/dark 四段各自完整（仅 manifest.entry 强制，包内辅助 CSS
    只跑安全禁区与 url() 检查，b-1522）。

    安全禁区与 url() 都在**剥离 CSS 注释后**的文本上检查（注释里的 http 链接不误伤）。
    """
    if not isinstance(css, str) or not css.strip():
        raise ThemeManifestError(path, "样式内容为空")
    text = _CSS_COMMENT_RE.sub("", css)
    for pattern, reason in FORBIDDEN_CSS_PATTERNS:
        if re.search(pattern, text):
            raise ThemeManifestError(path, reason)
    for match in _URL_RE.finditer(text):
        value = match.group(2).strip()
        if not value:
            raise ThemeManifestError(path, "url() 不能为空")
        if value.lower().startswith("data:"):
            _validate_data_uri(value, path)
            continue
        if (
            value.startswith("//")
            or ":" in value
            or value.startswith("/")
            or value.startswith("\\")
            or ".." in value
        ):
            raise ThemeManifestError(
                path, f"url() 只允许包内相对 assets/ 路径或 data: URI：{value!r}"
            )
        if not value.lower().startswith("assets/"):
            raise ThemeManifestError(
                path, f"url() 只允许指向本包 assets/ 下的资源：{value!r}"
            )
        if PurePosixPath(value).suffix.lower() not in THEME_STATIC_TYPES:
            raise ThemeManifestError(path, f"url() 资源后缀不在白名单：{value!r}")

    if not require_contract:
        return

    scopes = _css_variable_scopes(css)
    root_missing = _missing_vars(scopes["root"], {}, must_touch_scope=False)
    if root_missing:
        raise ThemeManifestError(
            path, f"缺少必需的宿主 CSS 变量：{', '.join(root_missing)}"
        )
    light_missing = _missing_vars(scopes["root"], scopes["light"], must_touch_scope=True)
    if light_missing:
        raise ThemeManifestError(
            path,
            f'[data-appearance="light"] 段未完整定义 CSS 变量：{", ".join(light_missing)}',
        )
    for key, label in (
        ("dark-media", "跟随系统暗色段（prefers-color-scheme: dark）"),
        ("dark", '手动深色段 [data-appearance="dark"]'),
    ):
        dark_missing = _missing_vars(scopes["root"], scopes[key], must_touch_scope=True)
        if dark_missing:
            raise ThemeManifestError(
                path, f"{label}未定义或未覆盖 CSS 变量：{', '.join(dark_missing)}"
            )
    if not _PREFERS_DARK_RE.search(css):
        raise ThemeManifestError(path, "缺少 prefers-color-scheme: dark 暗色定义")
    if not _APPEARANCE_LIGHT_RE.search(css):
        raise ThemeManifestError(path, '缺少 [data-appearance="light"] 手动浅色锁定')
    if not _APPEARANCE_DARK_RE.search(css):
        raise ThemeManifestError(path, '缺少 [data-appearance="dark"] 手动深色锁定')


_SVG_FORBIDDEN = (
    (re.compile(r"(?i)<\s*script\b"), "<script> 不允许"),
    (re.compile(r"(?i)<\s*foreignObject\b"), "<foreignObject> 不允许"),
    (re.compile(r"(?i)<\s*(iframe|object|embed)\b"), "嵌入外部文档不允许"),
    (re.compile(r"(?i)\son[a-z]+\s*="), "禁止 SVG 事件属性（on*）"),
    (re.compile(r"(?i)javascript\s*:"), "禁止 javascript: 协议"),
    (re.compile(r"(?i)https?://"), "SVG 不允许外链 http(s)://"),
    (re.compile(r"""(?i)\b(?:xlink:href|href)\s*=\s*['"]\s*//"""), "SVG 不允许协议相对外链"),
    (re.compile(r"""(?i)\b(?:xlink:href|href)\s*=\s*['"](?!#)"""), "SVG href 只允许内部 # 引用"),
)


def validate_svg(text: Any, *, path: str = "icon.svg") -> None:
    """校验图标 SVG：24×24 风格资源，禁止脚本 / 事件属性 / 外部 href。

    允许 SVG 标准命名空间声明（``xmlns="http://www.w3.org/2000/svg"`` 等，不是外链请求）。
    """
    if not isinstance(text, str) or "<svg" not in text.lower():
        raise ThemeManifestError(path, "不是 SVG 文件")
    # 去掉合法的 xmlns 命名空间声明后再查 http(s):// 外链。
    stripped = re.sub(
        r"""(?i)\bxmlns(?::[a-z]+)?\s*=\s*['"]https?://www\.w3\.org/[^'"]*['"]""",
        "",
        text,
    )
    for pattern, reason in _SVG_FORBIDDEN:
        if pattern.search(stripped):
            raise ThemeManifestError(path, reason)


def validate_theme_package(
    root: Path | str, *, dir_name: Optional[str] = None
) -> ThemeManifest:
    """校验一个已解包的主题目录：manifest + CSS + 包内文件白名单 + SVG 安全。"""
    base = Path(root)
    if not base.is_dir():
        raise ThemeManifestError("$", f"主题目录不存在：{base}")
    manifest = load_manifest(base, dir_name=dir_name)
    for path in sorted(base.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(base).as_posix()
        if any(part.startswith(".") for part in rel.split("/")):
            raise ThemeManifestError(rel, "包内不允许隐藏文件")
        if path.is_symlink():
            raise ThemeManifestError(rel, "包内不允许符号链接")
        if rel == MANIFEST_FILENAME:
            continue
        suffix = path.suffix.lower()
        if suffix not in THEME_PACKAGE_SUFFIXES:
            raise ThemeManifestError(rel, f"不允许的文件类型：{suffix or '(无后缀)'}")
        if suffix == ".css":
            try:
                css = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                raise ThemeManifestError(rel, f"无法读取：{exc}") from None
            validate_theme_css(css, path=rel, require_contract=(rel == manifest.entry))
        elif suffix == ".svg":
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                raise ThemeManifestError(rel, f"无法读取：{exc}") from None
            validate_svg(text, path=rel)
    if not (base / manifest.entry).is_file():  # 双保险（manifest 已限 .css）
        raise ThemeManifestError("$.entry", f"入口文件不存在：{manifest.entry}")
    return manifest


def manifest_to_dict(manifest: ThemeManifest) -> dict[str, Any]:
    return {
        "manifestVersion": manifest.manifest_version,
        "id": manifest.theme_id,
        "name": manifest.name,
        "version": manifest.version,
        "hostThemeApiVersion": manifest.host_theme_api_version,
        "entry": manifest.entry,
        "description": manifest.description,
        "author": manifest.author,
        "preview": manifest.preview,
        "tokens": dict(manifest.tokens),
    }


__all__ = [
    "MANIFEST_FILENAME",
    "MANIFEST_VERSION",
    "THEME_ID_RE",
    "REQUIRED_CSS_VARS",
    "THEME_STATIC_TYPES",
    "THEME_PACKAGE_SUFFIXES",
    "ENTRY_SUFFIXES",
    "PREVIEW_SUFFIXES",
    "THEME_REL_SAFE_RE",
    "THEME_ENTRY_RE",
    "is_safe_theme_rel",
    "is_valid_theme_entry",
    "FORBIDDEN_CSS_PATTERNS",
    "ThemeManifestError",
    "ThemeManifest",
    "validate_manifest",
    "load_manifest",
    "validate_theme_css",
    "validate_svg",
    "validate_theme_package",
    "manifest_to_dict",
]
