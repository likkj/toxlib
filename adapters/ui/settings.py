"""用户设置：读写 ``settings.json`` + 生效路径 + 迁移（b-386）。

``settings.json`` 自身的位置**不能由它自己决定**。优先级（``13`` §16）：

1. 命令行 ``--settings <path>``（``set_settings_path``）
2. 环境变量 ``TOXLIB_SETTINGS``
3. 默认配置根 ``<config>/toxlib/settings.json``
4. 内置默认值

文件里只存**用户改过的值**；读侧按节与默认值合并，并给出每个键的来源
（``default`` / ``user``）。快捷键同理：只存覆盖，运行时 ``默认 ← 覆盖`` 生成 lookup。

改存储位置默认**不迁移**：旧目录原样保留，绝不自动删除或搬移。只有显式勾选
「复制旧数据」时才 copy（不是 move），冲突按 mtime 新者胜，并写 ``.migrate-log.json``。
"""

from __future__ import annotations

import copy
import json
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

from adapters.storage.dir_manifest.atomic import write_json_atomic

SETTINGS_ENV = "TOXLIB_SETTINGS"
STATE_ENV = "TOXLIB_UI_HOME"

DEFAULTS: dict[str, Any] = {
    "version": 1,
    "general": {
        "reopen_last_project": True,
        "default_project": None,
        # b-434：设计态撤销快照保留份数（Ctrl+Z 能回退几步）。
        "design_undo_limit": 3,
        # b-794：使用体验反馈草稿在本机保留的分钟数；超时自动丢弃。
        "feedback_draft_ttl_min": 5,
    },
    "paths": {
        "shared_library": None,
        "state_home": None,
        "cache_home": None,
        "backup_keep": 20,
        "migrate_on_change": False,
    },
    "keybindings": {},
    # 2c：同一后端扩展点有多个实现时用户的选择。
    # ``{registry: {key: source_id}}``，source_id 是 ``builtin`` 或插件 id。
    # 只记用户选过的项；没记的按「内置/先注册者生效」。
    "registry_choices": {},
    "acute": {
        # 默认不适用的判据（明显随实验动物而变，见 core/calculators/acute.py）。
        # §16 拆分后只有「每浓度 5 只」（16-01A）默认不适用。
        "not_applicable_rules": ["TG202-14-02", "TG202-14-03", "TG202-16-01A"],
    },
    "server": {
        "port": 8765,
        "open_browser": False,
    },
    # b-670：更新体验。``prefetch`` = 启动查到新版本后后台预下载（默认开）。
    "update": {
        "prefetch": True,
    },
    # b-1065：网络代理设置。mode = off（沿用系统/环境代理）/ port（默认模式，
    # 用本机回环 http://127.0.0.1:<port>）/ custom（自定义 http 或 https 代理 + 可选认证）。
    "network": {
        "mode": "off",
        "port": 7897,
        "url": "",
        "username": "",
        "password": "",
    },
}

#: ``settings_path()`` 的一次性覆盖（``python -m adapters.ui --settings``）。
_settings_path_override: Optional[Path] = None

#: 记录上一次运行时实际生效的备份份数（仅供测试/诊断）。
_runtime: dict[str, Any] = {}


# --------------------------------------------------------------------------- #
# 位置
# --------------------------------------------------------------------------- #
def set_settings_path(path: Path | str | None) -> None:
    """命令行 ``--settings`` 指到哪，之后就读写哪。"""
    global _settings_path_override
    _settings_path_override = Path(path).expanduser() if path else None


def default_config_root() -> Path:
    if os.name == "nt":
        base = os.environ.get("APPDATA")
        return (Path(base) if base else Path.home() / "AppData" / "Roaming") / "toxlib"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "toxlib"
    base = os.environ.get("XDG_CONFIG_HOME")
    return (Path(base) if base else Path.home() / ".config") / "toxlib"


def default_cache_root() -> Path:
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA")
        return (Path(base) if base else Path.home() / "AppData" / "Local") / "toxlib" / "cache"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "toxlib"
    base = os.environ.get("XDG_CACHE_HOME")
    return (Path(base) if base else Path.home() / ".cache") / "toxlib"


def settings_path() -> Path:
    if _settings_path_override is not None:
        return _settings_path_override
    raw = os.environ.get(SETTINGS_ENV)
    if raw:
        return Path(raw).expanduser()
    return default_config_root() / "settings.json"


# --------------------------------------------------------------------------- #
# 读
# --------------------------------------------------------------------------- #
def _read_raw() -> dict[str, Any]:
    path = settings_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _merge(base: dict[str, Any], raw: dict[str, Any]) -> dict[str, Any]:
    """只按已知节合并；``keybindings`` 是平表。"""
    merged = copy.deepcopy(base)
    for section in ("general", "paths", "server", "acute", "update", "network"):
        incoming = raw.get(section)
        if isinstance(incoming, dict):
            for key in merged[section]:
                if key in incoming:
                    merged[section][key] = incoming[key]
    if isinstance(raw.get("keybindings"), dict):
        merged["keybindings"] = {
            str(key): ("" if value is None else str(value))
            for key, value in raw["keybindings"].items()
        }
    if isinstance(raw.get("registry_choices"), dict):
        merged["registry_choices"] = {
            str(registry): {
                str(key): str(source)
                for key, source in keys.items()
                if isinstance(key, str) and isinstance(source, str) and source
            }
            for registry, keys in raw["registry_choices"].items()
            if isinstance(registry, str) and isinstance(keys, dict)
        }
    # b-435：旧判据编号读入即迁移（TG202-16-01 → TG202-16-01A），写回只写新编号。
    from core.calculators.acute import migrate_rule_ids

    acute = merged.get("acute") or {}
    rules = acute.get("not_applicable_rules")
    if isinstance(rules, list):
        acute["not_applicable_rules"] = migrate_rule_ids(
            [item for item in rules if isinstance(item, str)]
        )
        merged["acute"] = acute
    return merged


def _sources(raw: dict[str, Any]) -> dict[str, str]:
    sources: dict[str, str] = {}
    for section in ("general", "paths", "server", "acute", "update", "network"):
        incoming = raw.get(section) if isinstance(raw.get(section), dict) else {}
        for key in DEFAULTS[section]:
            sources[f"{section}.{key}"] = "user" if key in incoming else "default"
    choices = raw.get("registry_choices")
    if isinstance(choices, dict):
        for registry, keys in choices.items():
            if isinstance(registry, str) and isinstance(keys, dict):
                for key in keys:
                    sources[f"registry_choices.{registry}.{key}"] = "user"
    return sources


def load_settings() -> dict[str, Any]:
    """返回 ``{settings, sources, file, raw}``；文件坏了按默认值走。"""
    raw = _read_raw()
    return {
        "settings": _merge(DEFAULTS, raw),
        "sources": _sources(raw),
        "file": str(settings_path()),
        "raw": raw,
    }


def shared_library_path() -> Optional[Path]:
    value = load_settings()["settings"]["paths"].get("shared_library")
    return Path(str(value)).expanduser() if value else None


def state_home() -> Path:
    """本机状态目录：``TOXLIB_UI_HOME`` > 设置 > ``~/.toxlocal``。"""
    raw = os.environ.get(STATE_ENV)
    if raw:
        return Path(raw).expanduser()
    value = load_settings()["settings"]["paths"].get("state_home")
    if value:
        return Path(str(value)).expanduser()
    return Path.home() / ".toxlocal"


def cache_home() -> Path:
    value = load_settings()["settings"]["paths"].get("cache_home")
    return Path(str(value)).expanduser() if value else default_cache_root()


# --------------------------------------------------------------------------- #
# 写
# --------------------------------------------------------------------------- #
def _normalize_path_value(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def validate(updates: dict[str, Any]) -> None:
    """保存前校验（抛 ``ValueError``，由 server 翻成 ``E_USAGE``）。"""
    general = updates.get("general")
    if general is not None:
        if not isinstance(general, dict):
            raise ValueError("通用设置必须是对象")
        if "reopen_last_project" in general and not isinstance(
            general["reopen_last_project"], bool
        ):
            raise ValueError("「恢复上次项目」必须是开关")
        if "default_project" in general:
            general["default_project"] = _normalize_path_value(
                general["default_project"]
            )
        if "design_undo_limit" in general:
            try:
                limit = int(general["design_undo_limit"])
            except (TypeError, ValueError):
                raise ValueError("撤销快照保留份数必须是 1–10 的整数") from None
            if not 1 <= limit <= 10:
                raise ValueError("撤销快照保留份数必须是 1–10 的整数")
            general["design_undo_limit"] = limit
        if "feedback_draft_ttl_min" in general:
            try:
                ttl = int(general["feedback_draft_ttl_min"])
            except (TypeError, ValueError):
                raise ValueError("反馈草稿保留时长必须是 1–120 的整数分钟") from None
            if not 1 <= ttl <= 120:
                raise ValueError("反馈草稿保留时长必须是 1–120 的整数分钟")
            general["feedback_draft_ttl_min"] = ttl
    paths = updates.get("paths")
    if paths is not None:
        if not isinstance(paths, dict):
            raise ValueError("存储位置必须是对象")
        for key in ("shared_library", "state_home", "cache_home"):
            if key in paths:
                paths[key] = _normalize_path_value(paths[key])
        if "backup_keep" in paths:
            try:
                keep = int(paths["backup_keep"])
            except (TypeError, ValueError):
                raise ValueError("备份份数必须是 1–200 的整数") from None
            if not 1 <= keep <= 200:
                raise ValueError("备份份数必须是 1–200 的整数")
            paths["backup_keep"] = keep
        if "migrate_on_change" in paths and not isinstance(
            paths["migrate_on_change"], bool
        ):
            raise ValueError("「复制旧数据」必须是开关")
    server = updates.get("server")
    if server is not None:
        if not isinstance(server, dict):
            raise ValueError("运行设置必须是对象")
        if "port" in server:
            try:
                port = int(server["port"])
            except (TypeError, ValueError):
                raise ValueError("端口必须是 1–65535 的整数") from None
            if not 1 <= port <= 65535:
                raise ValueError("端口必须是 1–65535 的整数")
            server["port"] = port
        if "open_browser" in server and not isinstance(server["open_browser"], bool):
            raise ValueError("「自动打开浏览器」必须是开关")
    update = updates.get("update")
    if update is not None:
        if not isinstance(update, dict):
            raise ValueError("更新设置必须是对象")
        if "prefetch" in update and not isinstance(update["prefetch"], bool):
            raise ValueError("「后台预下载」必须是开关")
    network = updates.get("network")
    if network is not None:
        if not isinstance(network, dict):
            raise ValueError("网络设置必须是对象")
        mode = str(network.get("mode") or "off").strip().lower()
        if mode not in ("off", "port", "custom"):
            raise ValueError("代理模式只能是关闭 / 默认 / 高级")
        network["mode"] = mode
        if "port" in network:
            raw_port = network["port"]
            if raw_port is None or (isinstance(raw_port, str) and not raw_port.strip()):
                if mode == "port":
                    raise ValueError("默认模式必须填写代理端口（1–65535）")
                network["port"] = DEFAULTS["network"]["port"]
            else:
                try:
                    port = int(raw_port)
                except (TypeError, ValueError):
                    raise ValueError("代理端口必须是 1–65535 的整数") from None
                if not 1 <= port <= 65535:
                    raise ValueError("代理端口必须是 1–65535 的整数")
                network["port"] = port
        elif mode == "port":
            raise ValueError("默认模式必须填写代理端口（1–65535）")
        if "url" in network:
            network["url"] = str(network["url"] or "").strip()
        if "username" in network:
            network["username"] = str(network["username"] or "")
        if "password" in network:
            network["password"] = str(network["password"] or "")
        if mode == "custom":
            url = str(network.get("url") or "").strip()
            if not url:
                raise ValueError("高级模式必须填写 http 或 https 代理地址")
            parts = urlsplit(url)
            scheme = parts.scheme.lower()
            if scheme in ("socks", "socks4", "socks5", "socks5h"):
                raise ValueError(
                    "不支持 SOCKS 代理（socks5 等），请改用 http 或 https 代理"
                )
            if scheme not in ("http", "https"):
                raise ValueError("代理地址只支持 http:// 或 https:// 开头")
            if not parts.hostname:
                raise ValueError("代理地址缺少主机名")
            try:
                parsed_port = parts.port
            except ValueError:
                raise ValueError("代理地址端口必须是 1–65535 的整数") from None
            if parsed_port is not None and not 1 <= parsed_port <= 65535:
                raise ValueError("代理地址端口必须是 1–65535 的整数")
            network["url"] = url
    choices = updates.get("registry_choices")
    if choices is not None:
        if not isinstance(choices, dict):
            raise ValueError("实现选择必须是对象")
        clean: dict[str, dict[str, str]] = {}
        for registry, keys in choices.items():
            if not isinstance(registry, str) or not registry:
                raise ValueError("实现选择的注册表名必须是非空字符串")
            if not isinstance(keys, dict):
                raise ValueError(f"实现选择 {registry} 必须是对象")
            inner: dict[str, str] = {}
            for key, source in keys.items():
                if not isinstance(key, str) or not key:
                    raise ValueError(f"实现选择 {registry} 的 key 必须是非空字符串")
                if not isinstance(source, str) or not source.strip():
                    raise ValueError(
                        f"实现选择 {registry}/{key} 的来源必须是非空字符串"
                    )
                inner[key] = source.strip()
            clean[registry] = inner
        updates["registry_choices"] = clean
    acute = updates.get("acute")
    if acute is not None:
        if not isinstance(acute, dict):
            raise ValueError("急性判据设置必须是对象")
        if "not_applicable_rules" in acute:
            rules = acute["not_applicable_rules"]
            if not isinstance(rules, list) or any(
                not isinstance(item, str) for item in rules
            ):
                raise ValueError("默认不适用判据必须是编号数组")
            from core.calculators.acute import (
                BIOLOGY_DEPENDENT_REASONS,
                migrate_rule_ids,
            )

            rules = migrate_rule_ids(rules)
            unknown = [item for item in rules if item not in BIOLOGY_DEPENDENT_REASONS]
            if unknown:
                raise ValueError(
                    "默认不适用判据只能是 " + "、".join(BIOLOGY_DEPENDENT_REASONS)
                )
            acute["not_applicable_rules"] = sorted(set(rules))


def save_settings(payload: dict[str, Any], *, dry_run: bool = False) -> dict[str, Any]:
    """把 ``general/paths/server/keybindings`` 合并写回 settings.json。

    ``payload["migrate"]`` 为真时，对改变了的共享库 / 状态目录 / 缓存目录执行
    copy 迁移（不是 move），旧目录原样保留。``dry_run`` 只做合并与校验、不落盘
    （CLI 的 ``settings set --dry-run`` 用；b-655）。
    """
    current = load_settings()
    before = current["settings"]
    raw = _read_raw()

    updates: dict[str, Any] = {}
    for section in ("general", "paths", "server", "acute", "update", "network"):
        if isinstance(payload.get(section), dict):
            updates[section] = copy.deepcopy(payload[section])
    if isinstance(payload.get("keybindings"), dict):
        updates["keybindings"] = {
            str(key): ("" if value is None else str(value))
            for key, value in payload["keybindings"].items()
        }
    if isinstance(payload.get("registry_choices"), dict):
        updates["registry_choices"] = copy.deepcopy(payload["registry_choices"])
    validate(updates)

    # 只把用户明确提交的键写回文件；默认值不落盘。
    saved_raw = copy.deepcopy(raw)
    for section in ("general", "paths", "server", "acute", "update", "network"):
        if section not in updates:
            continue
        existing = saved_raw.get(section)
        if not isinstance(existing, dict):
            existing = {}
        existing.update(updates[section])
        saved_raw[section] = existing
    if "keybindings" in updates:
        saved_raw["keybindings"] = updates["keybindings"]
    if "registry_choices" in updates:
        # (registry, key) 粒度合并：只覆盖本次提交的项，其它选择保留。
        existing = saved_raw.get("registry_choices")
        if not isinstance(existing, dict):
            existing = {}
        for registry, keys in updates["registry_choices"].items():
            bucket = existing.get(registry)
            if not isinstance(bucket, dict):
                bucket = {}
            bucket.update(keys)
            existing[registry] = bucket
        saved_raw["registry_choices"] = existing
    saved_raw["version"] = 1
    merged = _merge(DEFAULTS, saved_raw)

    migrate = bool(payload.get("migrate")) and not dry_run
    migrated: list[dict[str, Any]] = []
    if migrate:
        migrated = _migrate_changed_paths(before, merged)

    if not dry_run:
        write_json_atomic(settings_path(), saved_raw)
        apply_runtime(merged)
        result = load_settings()
    else:
        result = {
            "settings": merged,
            "sources": _sources(saved_raw),
            "file": str(settings_path()),
            "raw": saved_raw,
        }
    result["migrated"] = migrated
    return result


def apply_runtime(settings: dict[str, Any]) -> None:
    """把设置里会影响进程行为的项落到运行时（目前是备份份数）。"""
    from adapters.storage.dir_manifest import atomic

    try:
        keep = int(settings.get("paths", {}).get("backup_keep", 20))
    except (TypeError, ValueError):
        keep = 20
    atomic.set_backup_keep(keep)
    _runtime["backup_keep"] = keep


def runtime() -> dict[str, Any]:
    return dict(_runtime)


# --------------------------------------------------------------------------- #
# 生效位置
# --------------------------------------------------------------------------- #
def effective_paths(project_root: Optional[Path]) -> dict[str, Any]:
    settings = load_settings()
    values = settings["settings"]
    shared = _normalize_path_value(values["paths"].get("shared_library"))
    state = state_home()
    cache = cache_home()
    project = Path(project_root).resolve() if project_root else None

    items = [
        {
            "id": "project_data",
            "name": "项目内数据",
            "path": str(project) if project else None,
            "configurable": False,
            "exists": bool(project and project.is_dir()),
            "hint": "随项目走，含实验、板、素材与运行记录",
        },
        {
            "id": "shared_library",
            "name": "跨项目共享库",
            "path": shared,
            "configurable": True,
            "exists": bool(shared and Path(shared).is_dir()),
            "hint": "未设置时禁止导入化合物",
        },
        {
            "id": "local_state",
            "name": "本机状态目录",
            "path": str(state),
            "configurable": True,
            "exists": state.is_dir(),
            "hint": "最近项目、界面状态与设置文件",
        },
        {
            "id": "cache",
            "name": "可重建缓存",
            "path": str(cache),
            "configurable": True,
            "exists": cache.is_dir(),
            "hint": "缺失可随时重建，不进备份",
        },
        {
            "id": "backups",
            "name": "项目内备份",
            "path": str(project / ".toxlocal" / "backups") if project else None,
            "configurable": True,
            "configurable_hint": "只可改份数，位置固定在项目内",
            "exists": bool(project and (project / ".toxlocal" / "backups").is_dir()),
            "hint": f"每个文件保留 {values['paths'].get('backup_keep', 20)} 份",
        },
    ]
    return {
        "items": items,
        "settings_file": str(settings_path()),
        "state_home": str(state),
        "cache_home": str(cache),
        "shared_library": shared,
        "shared_library_configured": bool(shared),
        "project_root": str(project) if project else None,
        "sources": settings["sources"],
    }


# --------------------------------------------------------------------------- #
# 迁移：copy，不 move；冲突 mtime 新者胜；写 .migrate-log.json
# --------------------------------------------------------------------------- #
def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _copy_tree(source: Path, target: Path, *, only: Optional[tuple[str, ...]] = None) -> dict:
    copied: list[str] = []
    skipped: list[str] = []
    conflicts: list[dict[str, str]] = []
    if not source.is_dir() or source.resolve() == target.resolve():
        return {
            "source": str(source),
            "target": str(target),
            "copied": copied,
            "skipped": skipped,
            "conflicts": conflicts,
        }
    for item in sorted(source.rglob("*")):
        if not item.is_file():
            continue
        rel = item.relative_to(source)
        if only is not None and rel.as_posix() not in only:
            continue
        if item.name == ".migrate-log.json":
            continue
        destination = target / rel
        if destination.exists():
            if item.stat().st_mtime <= destination.stat().st_mtime:
                skipped.append(rel.as_posix())
                continue
            conflicts.append(
                {
                    "path": rel.as_posix(),
                    "kept": "incoming",
                    "reason": "旧文件更新，覆盖目标",
                }
            )
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, destination)
        copied.append(rel.as_posix())
    log = {
        "when": _utc_now(),
        "source": str(source),
        "target": str(target),
        "copied": copied,
        "skipped": skipped,
        "conflicts": conflicts,
    }
    target.mkdir(parents=True, exist_ok=True)
    write_json_atomic(target / ".migrate-log.json", log)
    return log


def _same(old: Any, new: Any) -> bool:
    return _normalize_path_value(old) == _normalize_path_value(new)


def _migrate_changed_paths(before: dict[str, Any], after: dict[str, Any]) -> list[dict]:
    old_paths = before.get("paths", {})
    new_paths = after.get("paths", {})
    logs: list[dict] = []
    pairs = (
        ("shared_library", None),
        ("state_home", ("recent.json", "ui-state.json", "app-icon.png", "app-icon.ico")),
        ("cache_home", None),
    )
    for key, only in pairs:
        old = _normalize_path_value(old_paths.get(key))
        new = _normalize_path_value(new_paths.get(key))
        if not old or not new or _same(old, new):
            continue
        logs.append(_copy_tree(Path(old), Path(new), only=only))
    return logs


__all__ = [
    "DEFAULTS",
    "SETTINGS_ENV",
    "STATE_ENV",
    "set_settings_path",
    "default_config_root",
    "default_cache_root",
    "settings_path",
    "load_settings",
    "save_settings",
    "shared_library_path",
    "state_home",
    "cache_home",
    "effective_paths",
    "apply_runtime",
    "runtime",
    "validate",
]
