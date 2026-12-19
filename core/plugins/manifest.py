"""插件 manifest 契约与产品侧校验器（b-532 / P6a；b-1085 补 contributions）。

用户已拍板：**插件由 AI 撰写**，所以契约清晰度优先于人类填表方便。据此：

- 用 JSON（与 ``contracts/`` 的 7 份数据契约同风格；``adapters/miniyaml`` 是 YAML
  子集，不支持多行标量 / 锚点，AI 生成更容易踩边界）；
- **未知字段一律拒绝**（含顶层、``entry``、``provides[]``、``contributions`` 及其
  每个子项）。理由：AI 拼错字段名时「静默忽略」会让插件带着少一项的能力上线；
  拒绝能把字段路径直接报出来。代价是宿主与插件契约同版本发布——P6b 若给前端
  加字段，必须同步本校验器；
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
      ],
      "contributions": {
        "menus": [{"id": "my-assay.tools", "title": "我的工具"}],
        "menuItems": [
          {"id": "my-assay.open", "menu": "my-assay.tools", "command": "my-assay.open"}
        ],
        "commands": [
          {"id": "my-assay.open", "title": "打开我的工具", "scope": "global",
           "action": "my-assay.open"}
        ]
      }
    }

``entry`` 至少给一个方向；``provides`` 可以是空列表（纯副作用插件），但只要有条目，
``registry`` 必须出现在 :mod:`core.plugins.catalog` 且 ``kind == extension_point``
（b-1187 起含插件自有 HTTP/SSE 路由 ``http_route``）。
``contributions`` 可选（旧 manifest 零改动合法），子键固定 7 个：
``menus`` / ``menuItems`` / ``activityBar`` / ``layoutControls`` / ``views`` /
``tree`` / ``commands``；每条 ``id`` 非空且在**同一子键内**唯一。
``contributions`` 只承载纯数据声明（渲染函数 / handler 由运行时注册）。
"""

from __future__ import annotations

import functools
import json
import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Iterable, Optional

from .catalog import REGISTRIES, is_extension_point
from .keybindings import RESERVED_CHORDS, valid_chord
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
    "contributions",
}
_ENTRY_KEYS = {"backend", "frontend"}
_PROVIDE_KEYS = {"registry", "key", "replace"}

#: ``contributions`` 子键（与 contracts/plugin.manifest.schema.json 一致）。
CONTRIBUTION_KEYS = (
    "menus",
    "menuItems",
    "activityBar",
    "layoutControls",
    "views",
    "tree",
    "commands",
)
_MENU_KEYS = {"id", "title", "order", "when", "icon"}
_MENU_ITEM_KEYS = {"id", "menu", "command", "group", "order", "when", "icon"}
_ACTIVITY_BAR_KEYS = {"id", "title", "icon", "order", "location", "view", "command", "when"}
_LAYOUT_CONTROL_KEYS = {"id", "title", "icon", "order", "command"}
_VIEW_KEYS = {"id", "title", "titleCode", "icon", "order", "when", "tree"}
_TREE_KEYS = {
    "id",
    "parent",
    "kind",
    "label",
    "label_code",
    "icon",
    "order",
    "opens",
    "command",
    "when",
}
_COMMAND_KEYS = {"id", "title", "category", "description", "scope", "default", "action"}

#: ``when`` 条件先只接受前端 ``evaluateContext`` 已有 token。
WHEN_TOKENS = frozenset(
    {
        "always",
        "project",
        "experiment",
        "calculator",
        "plan",
        "plate",
        "plate_groups",
        "selected",
    }
)
_ACTIVITY_LOCATIONS = ("top", "bottom")

#: 图标若是包内静态资源，后缀必须命中宿主静态白名单的图片子集。
ICON_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp")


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
class Contributions:
    """已校验并归一化的壳层声明；空元组表示未声明。"""

    menus: tuple[dict[str, Any], ...] = ()
    menu_items: tuple[dict[str, Any], ...] = ()
    activity_bar: tuple[dict[str, Any], ...] = ()
    layout_controls: tuple[dict[str, Any], ...] = ()
    views: tuple[dict[str, Any], ...] = ()
    tree: tuple[dict[str, Any], ...] = ()
    commands: tuple[dict[str, Any], ...] = ()

    def is_empty(self) -> bool:
        return not any(
            (
                self.menus,
                self.menu_items,
                self.activity_bar,
                self.layout_controls,
                self.views,
                self.tree,
                self.commands,
            )
        )

    def to_dict(self) -> dict[str, list[dict[str, Any]]]:
        """稳定形状回写（每个子键都是数组；命令带归一化默认值）。"""
        return {
            "menus": [dict(item) for item in self.menus],
            "menuItems": [dict(item) for item in self.menu_items],
            "activityBar": [dict(item) for item in self.activity_bar],
            "layoutControls": [dict(item) for item in self.layout_controls],
            "views": [dict(item) for item in self.views],
            "tree": [dict(item) for item in self.tree],
            "commands": [dict(item) for item in self.commands],
        }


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
    contributions: Contributions = field(default_factory=Contributions)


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


# --------------------------------------------------------------------------- #
# 内置命令规格（b-1090：默认读取 commands.json，避免不传 builtin_commands 时漏校验）
# --------------------------------------------------------------------------- #
@functools.lru_cache(maxsize=1)
def _default_builtin_command_specs() -> tuple[dict[str, Any], ...]:
    """宿主内置 commands.json 的 id / default / scope / title（缺文件时为空）。

    ``validate_manifest`` 未显式传 ``builtin_commands`` 时使用它：既核对 menuItems /
    activityBar / layoutControls / tree 的 command 引用与同 id 冲突，也核对插件命令
    默认快捷键与内置默认键的冲突（同 scope）。
    """
    path = Path(__file__).resolve().parents[2] / "adapters" / "ui" / "commands.json"
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return ()
    if not isinstance(rows, list):
        return ()
    specs: list[dict[str, Any]] = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        command_id = item.get("id")
        if not isinstance(command_id, str) or not command_id.strip():
            continue
        specs.append(
            {
                "id": command_id,
                "default": item.get("default"),
                "scope": str(item.get("scope") or "global"),
                "title": str(item.get("title") or command_id),
            }
        )
    return tuple(specs)


def _builtin_command_index(
    builtin_commands: Optional[Iterable[Any]],
) -> tuple[set[str], dict[tuple[str, str], str]]:
    """归一化 ``builtin_commands``（缺省读内置规格；允许 id 字符串或命令字典）。

    返回 ``(known_ids, defaults)``；``defaults[(scope, chord)] = command_id``。
    只传字符串 id 时无法知道内置默认键，默认键冲突检查只在给出字典规格或走
    缺省内置读取时生效（manager 与缺省路径都传规格）。
    """
    source = _default_builtin_command_specs() if builtin_commands is None else builtin_commands
    known: set[str] = set()
    defaults: dict[tuple[str, str], str] = {}
    for item in source or ():
        if isinstance(item, str):
            if item:
                known.add(item)
            continue
        if not isinstance(item, dict):
            continue
        command_id = item.get("id")
        if not isinstance(command_id, str) or not command_id.strip():
            continue
        known.add(command_id)
        default = item.get("default")
        if isinstance(default, str) and default.strip():
            scope = str(item.get("scope") or "global")
            defaults.setdefault((scope, default), command_id)
    return known, defaults


# --------------------------------------------------------------------------- #
# contributions 校验（b-1085）
# --------------------------------------------------------------------------- #
def _contrib_required_str(item: dict[str, Any], key: str, path: str) -> str:
    value = item.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ManifestError(f"{path}.{key}", "必须是非空字符串")
    return value


def _contrib_optional_str(
    item: dict[str, Any], key: str, path: str, *, allow_empty: bool = False
) -> Optional[str]:
    if key not in item:
        return None
    value = item[key]
    if not isinstance(value, str) or (not allow_empty and not value.strip()):
        raise ManifestError(
            f"{path}.{key}", "必须是字符串" if allow_empty else "必须是非空字符串"
        )
    return value


def _contrib_optional_int(item: dict[str, Any], key: str, path: str) -> Optional[int]:
    if key not in item:
        return None
    value = item[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise ManifestError(f"{path}.{key}", "必须是整数")
    return value


def _contrib_optional_when(item: dict[str, Any], path: str) -> Optional[str]:
    if "when" not in item:
        return None
    value = item["when"]
    if not isinstance(value, str) or value not in WHEN_TOKENS:
        raise ManifestError(
            f"{path}.when",
            f"必须是上下文 token 之一：{', '.join(sorted(WHEN_TOKENS))}",
        )
    return value


def _contrib_icon(item: dict[str, Any], path: str, *, required: bool) -> Optional[str]:
    if "icon" not in item:
        if required:
            raise ManifestError(
                f"{path}.icon", "必须提供（字形字符串或包内静态图片相对路径）"
            )
        return None
    value = item["icon"]
    if not isinstance(value, str) or not value.strip():
        raise ManifestError(
            f"{path}.icon", "必须是非空字符串（字形或包内静态图片相对路径）"
        )
    looks_like_path = (
        "/" in value
        or "\\" in value
        or bool(re.search(r"\.[A-Za-z0-9]+$", value))
    )
    if looks_like_path:
        rel = _safe_rel(value, f"{path}.icon")
        if PurePosixPath(rel).suffix.lower() not in ICON_SUFFIXES:
            raise ManifestError(
                f"{path}.icon",
                f"图片后缀必须是 {' / '.join(ICON_SUFFIXES)} 之一：{value!r}",
            )
        return rel
    return value


def _contrib_id(item: dict[str, Any], path: str, seen: set[str]) -> str:
    value = item.get("id")
    if not isinstance(value, str) or not value.strip():
        raise ManifestError(f"{path}.id", "必须是非空字符串")
    if value in seen:
        raise ManifestError(f"{path}.id", f"重复 id：{value!r}")
    seen.add(value)
    return value


def _check_command_ref(
    command: str, path: str, known_commands: set[str]
) -> None:
    if command not in known_commands:
        raise ManifestError(
            path,
            f"引用了未知命令 {command!r}（须在本插件 contributions.commands 或内置 commands.json 中声明）",
        )


def _validate_contributions(
    raw: dict[str, Any],
    *,
    builtin_commands: set[str],
    builtin_defaults: Optional[dict[tuple[str, str], str]] = None,
) -> Contributions:
    _check_keys(raw, set(CONTRIBUTION_KEYS), "$.contributions")

    def items_of(name: str) -> list[Any]:
        if name not in raw:
            return []
        value = raw[name]
        if not isinstance(value, list):
            raise ManifestError(f"$.contributions.{name}", "必须是数组")
        return value

    # commands 先校验，后续菜单 / 活动栏 / 布局 / 树的 command 引用据此核对。
    commands: list[dict[str, Any]] = []
    seen_commands: set[str] = set()
    builtin_default_map = builtin_defaults or {}
    plugin_defaults: dict[tuple[str, str], str] = {}
    for index, item in enumerate(items_of("commands")):
        path = f"$.contributions.commands[{index}]"
        if not isinstance(item, dict):
            raise ManifestError(path, "必须是对象")
        _check_keys(item, _COMMAND_KEYS, path)
        command_id = _contrib_id(item, path, seen_commands)
        if command_id in builtin_commands:
            raise ManifestError(
                f"{path}.id",
                f"命令 id {command_id!r} 与内置命令重复（插件命令必须使用新 id）",
            )
        title = _contrib_required_str(item, "title", path)
        category = _contrib_optional_str(item, "category", path, allow_empty=True) or ""
        description = (
            _contrib_optional_str(item, "description", path, allow_empty=True) or ""
        )
        scope = _contrib_optional_str(item, "scope", path) or "global"
        if "default" in item:
            raw_default = item["default"]
            if raw_default is None:
                default = None
            elif isinstance(raw_default, str) and raw_default.strip():
                default = raw_default
            else:
                raise ManifestError(
                    f"{path}.default", "必须是 null 或非空字符串（快捷键组合）"
                )
        else:
            default = None
        if default is not None:
            # b-1090：与宿主键位校验同规则——组合语法 / 保留键 / 同 scope 默认键冲突。
            if not valid_chord(default):
                raise ManifestError(
                    f"{path}.default",
                    f"按键组合不合法：{default}（用 Ctrl / Alt / Shift 加一个按键，例如 Ctrl+Shift+E）",
                )
            if default in RESERVED_CHORDS:
                raise ManifestError(
                    f"{path}.default", f"「{default}」是系统保留键，不能绑定"
                )
            builtin_owner = builtin_default_map.get((scope, default))
            if builtin_owner is not None:
                raise ManifestError(
                    f"{path}.default",
                    f"「{default}」与内置命令 {builtin_owner} 的默认快捷键冲突（scope={scope}）",
                )
            plugin_owner = plugin_defaults.get((scope, default))
            if plugin_owner is not None:
                raise ManifestError(
                    f"{path}.default",
                    f"「{default}」与本插件命令 {plugin_owner} 的默认快捷键冲突（scope={scope}）",
                )
            plugin_defaults[(scope, default)] = command_id
        action = _contrib_optional_str(item, "action", path) or command_id
        commands.append(
            {
                "id": command_id,
                "title": title,
                "category": category,
                "description": description,
                "scope": scope,
                "default": default,
                "action": action,
            }
        )
    command_ids = {item["id"] for item in commands}
    known_commands = set(builtin_commands) | command_ids

    menus: list[dict[str, Any]] = []
    seen_menus: set[str] = set()
    for index, item in enumerate(items_of("menus")):
        path = f"$.contributions.menus[{index}]"
        if not isinstance(item, dict):
            raise ManifestError(path, "必须是对象")
        _check_keys(item, _MENU_KEYS, path)
        _contrib_id(item, path, seen_menus)
        _contrib_required_str(item, "title", path)
        _contrib_optional_int(item, "order", path)
        _contrib_optional_when(item, path)
        _contrib_icon(item, path, required=False)
        menus.append(dict(item))

    menu_items: list[dict[str, Any]] = []
    seen_menu_items: set[str] = set()
    for index, item in enumerate(items_of("menuItems")):
        path = f"$.contributions.menuItems[{index}]"
        if not isinstance(item, dict):
            raise ManifestError(path, "必须是对象")
        _check_keys(item, _MENU_ITEM_KEYS, path)
        _contrib_id(item, path, seen_menu_items)
        _contrib_required_str(item, "menu", path)
        command = _contrib_required_str(item, "command", path)
        _check_command_ref(command, f"{path}.command", known_commands)
        _contrib_optional_str(item, "group", path)
        _contrib_optional_int(item, "order", path)
        _contrib_optional_when(item, path)
        _contrib_icon(item, path, required=False)
        menu_items.append(dict(item))

    activity_bar: list[dict[str, Any]] = []
    seen_activity: set[str] = set()
    for index, item in enumerate(items_of("activityBar")):
        path = f"$.contributions.activityBar[{index}]"
        if not isinstance(item, dict):
            raise ManifestError(path, "必须是对象")
        _check_keys(item, _ACTIVITY_BAR_KEYS, path)
        _contrib_id(item, path, seen_activity)
        _contrib_required_str(item, "title", path)
        _contrib_icon(item, path, required=True)
        _contrib_optional_int(item, "order", path)
        if "location" in item:
            location = item["location"]
            if location not in _ACTIVITY_LOCATIONS:
                raise ManifestError(
                    f"{path}.location",
                    f"必须是 {' / '.join(_ACTIVITY_LOCATIONS)} 之一",
                )
        has_view = "view" in item
        has_command = "command" in item
        if has_view == has_command:
            raise ManifestError(path, "必须且只能声明 view 或 command 之一")
        if has_view:
            _contrib_required_str(item, "view", path)
        if has_command:
            command = _contrib_required_str(item, "command", path)
            _check_command_ref(command, f"{path}.command", known_commands)
        _contrib_optional_when(item, path)
        activity_bar.append(dict(item))

    layout_controls: list[dict[str, Any]] = []
    seen_layout: set[str] = set()
    for index, item in enumerate(items_of("layoutControls")):
        path = f"$.contributions.layoutControls[{index}]"
        if not isinstance(item, dict):
            raise ManifestError(path, "必须是对象")
        _check_keys(item, _LAYOUT_CONTROL_KEYS, path)
        _contrib_id(item, path, seen_layout)
        _contrib_required_str(item, "title", path)
        _contrib_icon(item, path, required=True)
        command = _contrib_required_str(item, "command", path)
        _check_command_ref(command, f"{path}.command", known_commands)
        _contrib_optional_int(item, "order", path)
        layout_controls.append(dict(item))

    views: list[dict[str, Any]] = []
    seen_views: set[str] = set()
    for index, item in enumerate(items_of("views")):
        path = f"$.contributions.views[{index}]"
        if not isinstance(item, dict):
            raise ManifestError(path, "必须是对象")
        _check_keys(item, _VIEW_KEYS, path)
        _contrib_id(item, path, seen_views)
        _contrib_required_str(item, "title", path)
        _contrib_optional_str(item, "titleCode", path)
        _contrib_optional_int(item, "order", path)
        _contrib_optional_when(item, path)
        _contrib_icon(item, path, required=False)
        if "tree" in item:
            tree = item["tree"]
            tree_path = f"{path}.tree"
            if isinstance(tree, bool):
                pass
            elif isinstance(tree, dict):
                _check_keys(tree, {"kind", "kinds", "activate"}, tree_path)
                _contrib_required_str(tree, "kind", tree_path)
                if "kinds" in tree:
                    kinds = tree["kinds"]
                    if not isinstance(kinds, list) or not kinds or any(
                        not isinstance(kind, str) or not kind.strip() for kind in kinds
                    ):
                        raise ManifestError(
                            f"{tree_path}.kinds", "必须是非空字符串数组"
                        )
                if "activate" in tree and not isinstance(tree["activate"], bool):
                    raise ManifestError(f"{tree_path}.activate", "必须是布尔值")
            else:
                raise ManifestError(
                    tree_path, "必须是布尔值或 {kind, kinds?, activate?} 对象"
                )
        views.append(dict(item))

    tree_items: list[dict[str, Any]] = []
    seen_tree: set[str] = set()
    for index, item in enumerate(items_of("tree")):
        path = f"$.contributions.tree[{index}]"
        if not isinstance(item, dict):
            raise ManifestError(path, "必须是对象")
        _check_keys(item, _TREE_KEYS, path)
        _contrib_id(item, path, seen_tree)
        _contrib_required_str(item, "parent", path)
        _contrib_required_str(item, "kind", path)
        has_label = "label" in item
        has_label_code = "label_code" in item
        if not has_label and not has_label_code:
            raise ManifestError(f"{path}.label", "label 与 label_code 至少提供一个")
        if has_label:
            _contrib_required_str(item, "label", path)
        if has_label_code:
            _contrib_required_str(item, "label_code", path)
        _contrib_optional_int(item, "order", path)
        _contrib_optional_when(item, path)
        _contrib_icon(item, path, required=False)
        has_opens = "opens" in item
        has_command = "command" in item
        if has_opens and has_command:
            raise ManifestError(path, "opens 与 command 不能同时提供")
        if has_opens:
            _contrib_required_str(item, "opens", path)
        if has_command:
            command = _contrib_required_str(item, "command", path)
            _check_command_ref(command, f"{path}.command", known_commands)
        tree_items.append(dict(item))

    return Contributions(
        menus=tuple(menus),
        menu_items=tuple(menu_items),
        activity_bar=tuple(activity_bar),
        layout_controls=tuple(layout_controls),
        views=tuple(views),
        tree=tuple(tree_items),
        commands=tuple(commands),
    )


def validate_manifest(
    data: Any,
    *,
    root: Optional[Path | str] = None,
    builtin_commands: Optional[Iterable[Any]] = None,
) -> PluginManifest:
    """校验并返回 :class:`PluginManifest`。

    ``root`` 给出时（已解包 / 已安装的插件目录）还会检查 ``entry`` 指向的文件存在；
    只从 zip 里读 manifest 时传 ``None``，先过结构与 ``provides`` 校验。
    ``builtin_commands`` 可传内置命令规格（含 ``id`` / ``default`` / ``scope`` 的
    字典）或仅 id 字符串：用于 ``contributions.menuItems`` / ``activityBar`` /
    ``layoutControls`` / ``tree`` 的 ``command`` 引用校验、拒绝插件命令与内置同 id，
    以及 b-1090 起的默认快捷键冲突校验（同 scope）。**缺省（None）自动读取内置
    ``adapters/ui/commands.json``**——独立调用 ``validate_manifest`` 也不会漏掉
    与内置命令的引用 / id / 默认键冲突；读到文件时按完整规格校验。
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

    if "contributions" in data:
        contributions_raw = data["contributions"]
        if not isinstance(contributions_raw, dict):
            raise ManifestError("$.contributions", "必须是对象")
        builtin_ids, builtin_defaults = _builtin_command_index(builtin_commands)
        contributions = _validate_contributions(
            contributions_raw,
            builtin_commands=builtin_ids,
            builtin_defaults=builtin_defaults,
        )
    else:
        contributions = Contributions()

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
        contributions=contributions,
    )


def load_manifest(
    root: Path | str, *, builtin_commands: Optional[Iterable[Any]] = None
) -> PluginManifest:
    """读 ``<root>/plugin.json`` 并校验；文件缺失 / 非法一律 :class:`ManifestError`。"""
    path = Path(root) / MANIFEST_FILENAME
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ManifestError(MANIFEST_FILENAME, "文件不存在") from None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ManifestError(MANIFEST_FILENAME, f"无法解析：{exc}") from None
    return validate_manifest(raw, root=root, builtin_commands=builtin_commands)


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
        "contributions": manifest.contributions.to_dict(),
    }


__all__ = [
    "MANIFEST_FILENAME",
    "MANIFEST_VERSION",
    "PLUGIN_ID_RE",
    "SEMVER_RE",
    "CONTRIBUTION_KEYS",
    "WHEN_TOKENS",
    "ICON_SUFFIXES",
    "ManifestError",
    "Provide",
    "Contributions",
    "PluginManifest",
    "validate_manifest",
    "load_manifest",
    "manifest_to_dict",
]
