"""检查更新（agent-panel 1.6.0，b-1278）。

- 目标：``node`` / ``npm`` / ``dsh`` / ``claude`` / ``codex`` / ``ccSwitch`` / ``hermes``；
- 版本口径：node/npm/dsh 与内置 pin 比较（node 额外带 ``satisfies_dsh``）；claude/codex
  通过 ``sources.resolve_npm_metadata`` 按当前来源顺序 / 手选 / 代理解析 npm ``latest``；
  ccSwitch 只读检测是否安装（不读取其数据库/配置）；hermes 不联网检查更新（``hermes update
  --check`` 会联网），只报告已安装版本且 ``updateCheck="unknown"``；
- 逐目标错误隔离：单个目标失败只在该目标带 ``error {code,message}``，其余目标照常返回；
- 缓存：内存 + 磁盘 ``plugin_state_dir('agent-panel')/updates.json``（``checkedAt`` 持久化，
  刷新页面后仍显示上次检查时间）；TTL 300s，``?refresh=1`` 强制刷新；
- 外部打开白名单：仅允许目标 id（``ccSwitch`` → ``https://ccswitch.io/zh/download``、
  ``hermes`` → ``https://hermes-assets.nousresearch.com/Hermes-Setup.exe``），
  前端只传 id，不接触 URL。
"""

from __future__ import annotations

import copy
import os
import threading
import time
from typing import Any, Optional

from adapters.ui import plugin_state
import env_probe
import installers
import sources
from redact import sanitize_line

PLUGIN_ID = "agent-panel"
UPDATES_FILE = "updates.json"
CACHE_TTL_SECONDS = 300.0
TARGET_IDS = ("node", "npm", "dsh", "claude", "codex", "ccSwitch", "hermes")
CLI_TARGET_IDS = ("node", "npm", "dsh", "claude", "codex")

#: 外部打开固定 allowlist（前端只传目标 id，不接触 URL）。
CC_SWITCH_DOWNLOAD_URL = "https://ccswitch.io/zh/download"
HERMES_DOWNLOAD_URL = "https://hermes-assets.nousresearch.com/Hermes-Setup.exe"
OPEN_EXTERNAL_TARGETS: dict[str, str] = {
    "ccSwitch": CC_SWITCH_DOWNLOAD_URL,
    "hermes": HERMES_DOWNLOAD_URL,
}

_LOCK = threading.RLock()
_MEM: dict[str, Any] = {"checkedAt": 0, "data": None}


def _now_ms() -> int:
    return int(time.time() * 1000)


def reset_updates_for_tests() -> None:
    with _LOCK:
        _MEM["checkedAt"] = 0
        _MEM["data"] = None


def resolve_external_url(target: Any) -> str:
    key = str(target or "").strip()
    url = OPEN_EXTERNAL_TARGETS.get(key)
    if not url:
        raise ValueError(f"不允许打开的目标：{key!r}")
    return url


# --------------------------------------------------------------------------- #
# 版本比较（semver 足够：主/次/修订 + prerelease 字典序）
# --------------------------------------------------------------------------- #
def _prerelease_parts(version: str) -> list[str]:
    base = str(version or "").strip().lstrip("v")
    if "-" not in base:
        return []
    return base.split("-", 1)[1].split(".")


def semver_compare(a: Any, b: Any) -> int:
    """比较两个版本串；返回 -1 / 0 / 1。无法解析时回退字符串比较。"""
    left = str(a or "").strip().lstrip("v")
    right = str(b or "").strip().lstrip("v")
    ta = env_probe.parse_version(left)
    tb = env_probe.parse_version(right)
    if ta == (0, 0, 0) and tb == (0, 0, 0) and left != right:
        return (left > right) - (left < right)
    if ta != tb:
        return (ta > tb) - (ta < tb)
    pa = _prerelease_parts(left)
    pb = _prerelease_parts(right)
    if not pa and not pb:
        return 0
    if not pa:
        return 1  # 正式版 > 预发布
    if not pb:
        return -1
    for x, y in zip(pa, pb):
        if x == y:
            continue
        xn = x.isdigit()
        yn = y.isdigit()
        if xn and yn:
            return (int(x) > int(y)) - (int(x) < int(y))
        if xn != yn:
            return -1 if xn else 1
        return (x > y) - (x < y)
    return (len(pa) > len(pb)) - (len(pa) < len(pb))


def _error_payload(code: Any, message: Any) -> dict[str, str]:
    return {
        "code": str(code or "E_INTERNAL"),
        "message": sanitize_line(message, limit=300),
    }


# --------------------------------------------------------------------------- #
# 缓存
# --------------------------------------------------------------------------- #
def _valid_cache(data: Any) -> bool:
    return (
        isinstance(data, dict)
        and isinstance(data.get("checkedAt"), int)
        and isinstance(data.get("targets"), dict)
    )


def _disk_cache() -> Optional[dict[str, Any]]:
    raw = plugin_state.read_plugin_state_json(PLUGIN_ID, UPDATES_FILE, None)
    if not _valid_cache(raw):
        return None
    return raw


def _store_cache(payload: dict[str, Any]) -> None:
    _MEM["checkedAt"] = int(payload.get("checkedAt") or 0)
    _MEM["data"] = copy.deepcopy(payload)
    try:
        plugin_state.write_plugin_state_json(
            PLUGIN_ID,
            UPDATES_FILE,
            {
                "schemaVersion": 1,
                "checkedAt": payload["checkedAt"],
                "targets": payload["targets"],
            },
        )
    except OSError:
        # 落盘失败不影响本次返回
        pass


def _cached_payload() -> Optional[dict[str, Any]]:
    if _valid_cache(_MEM["data"]):
        return _MEM["data"]
    disk = _disk_cache()
    if disk is not None:
        _MEM["checkedAt"] = int(disk["checkedAt"])
        _MEM["data"] = copy.deepcopy(disk)
        return _MEM["data"]
    return None


# --------------------------------------------------------------------------- #
# 检查
# --------------------------------------------------------------------------- #
def _configured_cli_paths(settings: dict[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for provider in ("claude", "codex", "dsh", "hermes"):
        block = (settings.get("providers") or {}).get(provider) or {}
        out[provider] = str(block.get("cliPath") or "")
    return out


def _npm_entry(
    target: str,
    package: str,
    installed: str,
    *,
    found: bool,
    opts: dict[str, Any],
) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "id": target,
        "found": bool(found),
        "installedVersion": str(installed or ""),
        "latestVersion": None,
        "updateAvailable": False,
        "sourceId": "",
        "registry": "",
        "error": None,
    }
    try:
        meta = sources.resolve_npm_metadata(
            package,
            "latest",
            source_mode=opts["source_mode"],
            source_id=opts["source_id"],
            source_order=opts["source_order"],
            proxy=opts["proxy"] or None,
        )
    except sources.SourceError as exc:
        entry["error"] = _error_payload(exc.code, exc.message)
        return entry
    except Exception as exc:  # noqa: BLE001 - 逐目标隔离
        entry["error"] = _error_payload("E_DOWNLOAD_FAILED", str(exc))
        return entry
    latest = str(meta.get("version") or "")
    entry["latestVersion"] = latest or None
    entry["sourceId"] = str(meta.get("sourceId") or "")
    entry["registry"] = str(meta.get("registry") or "")
    entry["integrity"] = str(meta.get("integrity") or "")
    if latest and found and installed:
        entry["updateAvailable"] = semver_compare(installed, latest) < 0
    return entry


def _compute_targets(settings: dict[str, Any], *, refresh: bool) -> dict[str, Any]:
    try:
        snapshot = env_probe.probe_environment(
            fresh=bool(refresh), configured_cli_paths=_configured_cli_paths(settings)
        )
    except Exception:  # noqa: BLE001 - 环境探测失败时版本比较退化为未安装
        snapshot = {}
    node = snapshot.get("node") if isinstance(snapshot.get("node"), dict) else {}
    npm = snapshot.get("npm") if isinstance(snapshot.get("npm"), dict) else {}
    clis = {item.get("id"): item for item in snapshot.get("clis") or [] if isinstance(item, dict)}
    opts = installers._source_opts(settings, "npm")

    targets: dict[str, Any] = {}

    node_found = bool(node.get("found"))
    node_version = str(node.get("version") or "")
    node_latest = sources.NODE_TARGET_VERSION
    node_update = node_found and (
        semver_compare(node_version, node_latest) < 0 or not bool(node.get("satisfies_dsh"))
    )
    targets["node"] = {
        "id": "node",
        "found": node_found,
        "installedVersion": node_version,
        "latestVersion": node_latest,
        "updateAvailable": bool(node_update),
        "sourceId": "builtin",
        "registry": "",
        "error": None,
        "satisfiesDsh": bool(node.get("satisfies_dsh")),
    }

    npm_found = bool(npm.get("found"))
    npm_version = str(npm.get("version") or "")
    npm_latest = sources.NPM_STANDALONE_VERSION
    targets["npm"] = {
        "id": "npm",
        "found": npm_found,
        "installedVersion": npm_version,
        "latestVersion": npm_latest,
        "updateAvailable": bool(npm_found and semver_compare(npm_version, npm_latest) < 0),
        "sourceId": "builtin",
        "registry": "",
        "error": None,
    }

    dsh_cli = clis.get("dsh") if isinstance(clis.get("dsh"), dict) else {}
    dsh_found = bool(dsh_cli.get("found"))
    dsh_version = str(dsh_cli.get("version") or "")
    dsh_latest = env_probe.DSH_VERSION_PIN
    dsh_pinned = bool(dsh_cli.get("pinned_ok"))
    targets["dsh"] = {
        "id": "dsh",
        "found": dsh_found,
        "installedVersion": dsh_version,
        "latestVersion": dsh_latest,
        "updateAvailable": bool(
            dsh_found and (dsh_version != dsh_latest or not dsh_pinned)
        ),
        "pinnedOk": dsh_pinned,
        "sourceId": "builtin",
        "registry": "",
        "error": None,
    }

    for target, package in (
        ("claude", sources.CLAUDE_PACKAGE),
        ("codex", sources.CODEX_PACKAGE),
    ):
        cli = clis.get(target) if isinstance(clis.get(target), dict) else {}
        found = bool(cli.get("found"))
        installed = str(cli.get("version") or "")
        targets[target] = _npm_entry(
            target,
            package,
            installed,
            found=found,
            opts=opts,
        )

    cc = snapshot.get("ccSwitch") if isinstance(snapshot.get("ccSwitch"), dict) else {}
    if not cc:
        try:
            cc = env_probe.probe_cc_switch(
                str(snapshot.get("platform") or ("win32" if os.name == "nt" else "darwin"))
            )
        except Exception:  # noqa: BLE001
            cc = {}
    targets["ccSwitch"] = {
        "id": "ccSwitch",
        "found": bool(cc.get("found")),
        "installedVersion": str(cc.get("version") or ""),
        "latestVersion": None,
        "updateAvailable": False,
        "path": str(cc.get("path") or ""),
        "openExternalTarget": "ccSwitch",
        "downloadUrlKey": "ccSwitch",
        "sourceId": "builtin",
        "registry": "",
        "error": None,
    }
    # Hermes：不联网检查更新（`hermes update --check` 会联网、`hermes --version` 带被动
    # 更新检查），只报告已安装版本；latestVersion=None / updateAvailable=False 且
    # updateCheck="unknown" 表示「不声称可升级」。升级走 installers 的 hermes update --yes 计划。
    hermes_cli = clis.get("hermes") if isinstance(clis.get("hermes"), dict) else {}
    hermes_found = bool(hermes_cli.get("found"))
    targets["hermes"] = {
        "id": "hermes",
        "found": hermes_found,
        "installedVersion": str(hermes_cli.get("version") or ""),
        "latestVersion": None,
        "updateAvailable": False,
        "updateCheck": "unknown",
        "path": str(hermes_cli.get("path") or ""),
        "openExternalTarget": "hermes",
        "downloadUrlKey": "hermes",
        "sourceId": "builtin",
        "registry": "",
        "error": None,
    }
    return targets


def get_updates(
    settings: Optional[dict[str, Any]] = None,
    *,
    refresh: bool = False,
    now: Optional[float] = None,
) -> dict[str, Any]:
    """返回 ``{schemaVersion, checkedAt, cached, targets, cacheTtlSeconds}``。"""
    current = settings if isinstance(settings, dict) else {}
    with _LOCK:
        cached = _cached_payload()
        if not refresh and cached is not None:
            age_ms = (_now_ms() if now is None else int(now * 1000)) - int(cached.get("checkedAt") or 0)
            if 0 <= age_ms < int(CACHE_TTL_SECONDS * 1000):
                out = copy.deepcopy(cached)
                out["cached"] = True
                out["cacheTtlSeconds"] = int(CACHE_TTL_SECONDS)
                return out
        checked_at = _now_ms() if now is None else int(now * 1000)
        targets = _compute_targets(current, refresh=bool(refresh))
        payload = {
            "schemaVersion": 1,
            "checkedAt": checked_at,
            "targets": targets,
        }
        _store_cache(payload)
        out = copy.deepcopy(payload)
        out["cached"] = False
        out["cacheTtlSeconds"] = int(CACHE_TTL_SECONDS)
        return out


def read_persisted_checked_at() -> int:
    with _LOCK:
        cached = _cached_payload()
        return int(cached.get("checkedAt") or 0) if cached else 0


__all__ = [
    "PLUGIN_ID",
    "UPDATES_FILE",
    "CACHE_TTL_SECONDS",
    "TARGET_IDS",
    "CLI_TARGET_IDS",
    "CC_SWITCH_DOWNLOAD_URL",
    "HERMES_DOWNLOAD_URL",
    "OPEN_EXTERNAL_TARGETS",
    "semver_compare",
    "resolve_external_url",
    "get_updates",
    "read_persisted_checked_at",
    "reset_updates_for_tests",
]
