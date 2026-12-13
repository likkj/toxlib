"""插件 manifest 契约与产品侧校验器（b-532 / P6a）。

用户已拍板：**插件由 AI 撰写**，所以契约清晰度优先于人类填表方便。据此：

- 用 JSON（与 ``contracts/`` 的 7 份数据契约同风格；``adapters/miniyaml`` 是 YAML
  子集，不支持多行标量 / 锚点，AI 生成更容易踩边界）；
- **未知字段一律拒绝**（含顶层、``entry``、``provides[]``）。理由：AI 拼错字段名时
  「静默忽略」会让插件带着少一项的能力上线；拒绝能把字段路径直接报出来。
  代价是宿主与插件契约同版本发布——P6b 若给前端加字段，必须同步本校验器；
- 错误是 :class:`ManifestError`，消息以字段路径开头（``provides[1].registry``），
  纯标准库实现，不依赖 jsonschema。

manifest（``plugin.json``）形状::

    {
      "manifestVersion": 1,
      "plugin_id": "my-assay",
      "name": "我的检测项",
      "version": "1.0.0",
      "host_api_version": "0.1.0",
      "description": "可选",
      "author": "可选",
      "requires": ["other-plugin-id"],
      "entry": {"backend": "plugin.py", "frontend": "web/plugin.js"},
      "provides": [
        {"registry": "assay", "key": "MYASSAY", "replace": false}
      ]
    }

``entry`` 至少给一个方向；``provides`` 可以是空列表（纯副作用插件），但只要有条目，
``registry`` 必须出现在 :mod:`core.plugins.catalog` 且 ``kind == extension_point``。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Optional

from .catalog import REGISTRIES, is_extension_point
from core.version import HOST_API_VERSION

MANIFEST_FILENAME = "plugin.json"
MANIFEST_VERSION = 1

PLUGIN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
SEMVER_RE = re.compile(
    r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
    r"(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$"
)

_TOP_KEYS = {
    "manifestVersion",
    "plugin_id",
    "name",
    "version",
    "host_api_version",
    "description",
    "author",
    "requires",
    "entry",
    "provides",
}
_ENTRY_KEYS = {"backend", "frontend"}
_PROVIDE_KEYS = {"registry", "key", "replace"}


class ManifestError(ValueError):
    """manifest 不合法；``path`` 是字段路径，``message`` 是原因。"""

    def __init__(self, path: str, message: str) -> None:
        self.path = path
        self.message = message
        super().__init__(f"{path}: {message}")


@dataclass(frozen=True)
class Provide:
    registry: str
    key: str
    replace: bool = False


@dataclass(frozen=True)
class PluginManifest:
    plugin_id: str
    name: str
    version: str
    host_api_version: str
    entry: dict[str, str]
    provides: tuple[Provide, ...]
    manifest_version: int = MANIFEST_VERSION
    description: str = ""
    author: str = ""
    requires: tuple[str, ...] = ()


def _require_str(data: dict[str, Any], key: str, path: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ManifestError(f"{path}.{key}", "必须是非空字符串")
    return value


def _check_keys(data: dict[str, Any], allowed: set[str], path: str) -> None:
    unknown = sorted(set(data) - allowed)
    if unknown:
        raise ManifestError(
            f"{path}.{unknown[0]}", f"未知字段（允许：{', '.join(sorted(allowed))}）"
        )


def _safe_rel(value: str, path: str) -> str:
    """入口路径必须是包内相对 POSIX 路径：拒绝绝对 / 盘符 / ``..`` / 反斜杠。"""
    if "\\" in value:
        raise ManifestError(path, "入口路径必须用 / 分隔（不接受反斜杠）")
    pure = PurePosixPath(value)
    if pure.is_absolute() or value.startswith("/") or re.match(r"^[A-Za-z]:", value):
        raise ManifestError(path, "入口路径必须是包内相对路径")
    parts = [part for part in pure.parts if part not in ("", ".")]
    if not parts or any(part == ".." for part in parts):
        raise ManifestError(path, "入口路径不能包含 .. 或为空")
    return "/".join(parts)


def _semver_major(value: str, path: str) -> int:
    if not isinstance(value, str) or not SEMVER_RE.match(value):
        raise ManifestError(path, f"必须是 SemVer（如 1.2.3）：{value!r}")
    return int(value.split(".", 1)[0])


def validate_manifest(
    data: Any, *, root: Optional[Path | str] = None
) -> PluginManifest:
    """校验并返回 :class:`PluginManifest`。

    ``root`` 给出时（已解包 / 已安装的插件目录）还会检查 ``entry`` 指向的文件存在；
    只从 zip 里读 manifest 时传 ``None``，先过结构与 ``provides`` 校验。
    """
    if not isinstance(data, dict):
        raise ManifestError("$", "manifest 必须是 JSON 对象")
    _check_keys(data, _TOP_KEYS, "$")

    version_value = data.get("manifestVersion")
    if (
        isinstance(version_value, bool)
        or not isinstance(version_value, int)
        or version_value != MANIFEST_VERSION
    ):
        raise ManifestError(
            "$.manifestVersion", f"必须是 {MANIFEST_VERSION}，实际 {version_value!r}"
        )

    plugin_id = _require_str(data, "plugin_id", "$")
    if len(plugin_id) > 64 or not PLUGIN_ID_RE.match(plugin_id):
        raise ManifestError(
            "$.plugin_id",
            "只允许小写字母 / 数字 / _ / -，且以字母或数字开头（≤64 字符）",
        )
    name = _require_str(data, "name", "$")
    version = _require_str(data, "version", "$")
    _semver_major(version, "$.version")
    host_version = _require_str(data, "host_api_version", "$")
    host_major = _semver_major(host_version, "$.host_api_version")
    expected_major = int(HOST_API_VERSION.split(".", 1)[0])
    if host_major != expected_major:
        raise ManifestError(
            "$.host_api_version",
            f"宿主接口 MAJOR 为 {expected_major}（{HOST_API_VERSION}），"
            f"manifest 声明 {host_version}",
        )

    description = data.get("description", "")
    if not isinstance(description, str):
        raise ManifestError("$.description", "必须是字符串")
    author = data.get("author", "")
    if not isinstance(author, str):
        raise ManifestError("$.author", "必须是字符串")

    requires = data.get("requires", [])
    if not isinstance(requires, list) or any(
        not isinstance(item, str) or not PLUGIN_ID_RE.match(item) for item in requires
    ):
        raise ManifestError("$.requires", "必须是插件 id 字符串列表")
    if plugin_id in requires:
        raise ManifestError("$.requires", "不能依赖自己")

    entry_raw = data.get("entry")
    if not isinstance(entry_raw, dict) or not entry_raw:
        raise ManifestError("$.entry", "必须是非空对象（至少 backend 或 frontend）")
    _check_keys(entry_raw, _ENTRY_KEYS, "$.entry")
    entry: dict[str, str] = {}
    for key in sorted(entry_raw):
        value = entry_raw[key]
        if not isinstance(value, str) or not value.strip():
            raise ManifestError(f"$.entry.{key}", "必须是非空字符串")
        rel = _safe_rel(value, f"$.entry.{key}")
        entry[key] = rel
        if root is not None:
            base = Path(root)
            if not (base / rel).is_file():
                raise ManifestError(f"$.entry.{key}", f"入口文件不存在：{rel}")

    provides_raw = data.get("provides", [])
    if not isinstance(provides_raw, list):
        raise ManifestError("$.provides", "必须是数组")
    provides: list[Provide] = []
    seen: set[tuple[str, str]] = set()
    for index, item in enumerate(provides_raw):
        path = f"$.provides[{index}]"
        if not isinstance(item, dict):
            raise ManifestError(path, "必须是对象")
        _check_keys(item, _PROVIDE_KEYS, path)
        registry = item.get("registry")
        if not isinstance(registry, str) or not registry:
            raise ManifestError(f"{path}.registry", "必须是非空字符串")
        if registry not in REGISTRIES:
            raise ManifestError(
                f"{path}.registry",
                f"未知注册表 {registry!r}（已登记：{', '.join(REGISTRIES)}）",
            )
        if not is_extension_point(registry):
            kind = REGISTRIES[registry].kind
            raise ManifestError(
                f"{path}.registry",
                f"{registry!r} 是 {kind}，插件只能声明 extension_point（扩展点）",
            )
        key = item.get("key")
        if not isinstance(key, str) or not key.strip():
            raise ManifestError(f"{path}.key", "必须是非空字符串")
        replace = item.get("replace", False)
        if not isinstance(replace, bool):
            raise ManifestError(f"{path}.replace", "必须是 true / false")
        if (registry, key) in seen:
            raise ManifestError(path, f"重复声明 {registry}.{key}")
        seen.add((registry, key))
        provides.append(Provide(registry=registry, key=key, replace=replace))

    return PluginManifest(
        plugin_id=plugin_id,
        name=name,
        version=version,
        host_api_version=host_version,
        entry=entry,
        provides=tuple(provides),
        manifest_version=MANIFEST_VERSION,
        description=description,
        author=author,
        requires=tuple(requires),
    )


def load_manifest(root: Path | str) -> PluginManifest:
    """读 ``<root>/plugin.json`` 并校验；文件缺失 / 非法一律 :class:`ManifestError`。"""
    path = Path(root) / MANIFEST_FILENAME
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ManifestError(MANIFEST_FILENAME, "文件不存在") from None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ManifestError(MANIFEST_FILENAME, f"无法解析：{exc}") from None
    return validate_manifest(raw, root=root)


def manifest_to_dict(manifest: PluginManifest) -> dict[str, Any]:
    """回写 / API 展示用（字段顺序稳定）。"""
    return {
        "manifestVersion": manifest.manifest_version,
        "plugin_id": manifest.plugin_id,
        "name": manifest.name,
        "version": manifest.version,
        "host_api_version": manifest.host_api_version,
        "description": manifest.description,
        "author": manifest.author,
        "requires": list(manifest.requires),
        "entry": dict(manifest.entry),
        "provides": [
            {"registry": item.registry, "key": item.key, "replace": item.replace}
            for item in manifest.provides
        ],
    }


__all__ = [
    "MANIFEST_FILENAME",
    "MANIFEST_VERSION",
    "PLUGIN_ID_RE",
    "SEMVER_RE",
    "ManifestError",
    "Provide",
    "PluginManifest",
    "validate_manifest",
    "load_manifest",
    "manifest_to_dict",
]
