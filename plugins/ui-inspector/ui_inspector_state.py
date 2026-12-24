"""ui-inspector 多窗口状态合并（b-1187）。

状态只落插件状态目录（E4 契约 ``<state_home>/plugin-state/<plugin_id>/``）：
``windows.json`` 以 ``window_id`` 分桶、原子写（``write_json_atomic``）、TTL 清理
陈旧窗口（默认 15s；前端 4s 心跳）。不写仓库 / 项目 / 插件安装目录。
读-改-写经 :func:`plugin_state_lock` 串行化（同进程线程 + 跨进程文件锁，锁文件
``state.lock`` 留在本插件状态目录），并发上报不同 ``window_id`` 不会互相覆盖或抛
``PermissionError``（b-1191）。

窗口选择规则：``focused && visible`` 且 ``updated_at`` 最新者为 front；没有同时满足
时依次退到 visible 最新、全部最新（响应里的 ``selected_by`` 如实说明）。
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Optional

from adapters.ui.plugin_actions import PluginActionError
from adapters.ui.plugin_state import (
    plugin_state_lock,
    plugin_state_path,
    read_plugin_state_json,
    write_plugin_state_json,
)

PLUGIN_ID = "ui-inspector"
STATE_FILENAME = "windows.json"
STATE_VERSION = 1
#: 前端每 4s 心跳；超过 15s 没有任何上报的窗口视为陈旧并清理。
TTL_SECONDS = 15.0
MAX_WINDOWS = 64
_WINDOW_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(moment: Optional[datetime] = None) -> str:
    moment = moment or _now()
    return moment.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace(
        "+00:00", "Z"
    )


def _parse_iso(value: Any) -> Optional[datetime]:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def _timestamp(value: Any) -> float:
    moment = _parse_iso(value)
    return moment.timestamp() if moment else 0.0


def _empty_doc() -> dict[str, Any]:
    return {"version": STATE_VERSION, "updated_at": _iso(), "windows": {}}


def _read_doc() -> dict[str, Any]:
    raw = read_plugin_state_json(PLUGIN_ID, STATE_FILENAME, default=None)
    if not isinstance(raw, dict) or not isinstance(raw.get("windows"), dict):
        return _empty_doc()
    return raw


def _write_doc(doc: dict[str, Any]) -> None:
    doc["version"] = STATE_VERSION
    doc["updated_at"] = _iso()
    write_plugin_state_json(PLUGIN_ID, STATE_FILENAME, doc)


def _prune(doc: dict[str, Any], now: datetime, *, ttl: Optional[float] = None) -> int:
    seconds = float(TTL_SECONDS if ttl is None else ttl)
    windows = doc.get("windows")
    if not isinstance(windows, dict):
        doc["windows"] = {}
        return 0
    removed = 0
    now_ts = now.timestamp()
    for window_id in list(windows.keys()):
        entry = windows.get(window_id)
        if not isinstance(entry, dict):
            windows.pop(window_id, None)
            removed += 1
            continue
        received = _parse_iso(entry.get("received_at"))
        age = now_ts - (received.timestamp() if received else 0.0)
        if received is None or age > seconds:
            windows.pop(window_id, None)
            removed += 1
    return removed


def _entry_key(entry: dict[str, Any]) -> tuple[float, str]:
    return (
        _timestamp(entry.get("updated_at")) or _timestamp(entry.get("received_at")),
        str(entry.get("window_id") or ""),
    )


def _select_front(entries: list[dict[str, Any]]) -> tuple[Optional[dict[str, Any]], str]:
    if not entries:
        return None, ""
    focused_visible = [
        item for item in entries
        if item.get("focused") and item.get("visible")
    ]
    if focused_visible:
        return max(focused_visible, key=_entry_key), "focused_visible_latest"
    visible = [item for item in entries if item.get("visible")]
    if visible:
        return max(visible, key=_entry_key), "visible_latest"
    return max(entries, key=_entry_key), "latest"


def _validate_state(state: Any) -> tuple[dict[str, Any], str]:
    if not isinstance(state, dict):
        raise PluginActionError("E_SCHEMA_INVALID", "ui-inspector.report 需要 state 对象")
    window = state.get("window")
    if not isinstance(window, dict):
        raise PluginActionError("E_SCHEMA_INVALID", "state 缺少 window 对象（窗口信息）")
    window_id = window.get("id")
    if not isinstance(window_id, str) or not _WINDOW_ID_RE.match(window_id):
        raise PluginActionError(
            "E_SCHEMA_INVALID",
            "state.window.id 缺失或非法（1–128 位字母/数字/._:-）",
        )
    return state, window_id


def report_state(payload: dict[str, Any]) -> dict[str, Any]:
    """合并一条前端上报；按 window_id 分桶并清理 TTL 陈旧窗口。"""
    state_raw = payload.get("state")
    if state_raw is None and isinstance(payload.get("window"), dict):
        # 容错：允许直接传整份 state 在最外层。
        state_raw = payload
    state, window_id = _validate_state(state_raw)
    window = state.get("window") or {}
    now = _now()
    received_at = _iso(now)
    reported_updated = state.get("timestamp") or state.get("updated_at")
    updated_at = (
        _iso(_parse_iso(reported_updated))
        if _parse_iso(reported_updated) is not None
        else received_at
    )
    entry = {
        "window_id": window_id,
        "instance_id": str(window.get("instance_id") or ""),
        "received_at": received_at,
        "updated_at": updated_at,
        "focused": bool(window.get("focused")),
        "visible": bool(window.get("visible")),
        "state": state,
    }
    # 读-改-写必须整体互斥：并发上报不同 window_id 时避免后写覆盖先写（丢窗口）。
    with plugin_state_lock(PLUGIN_ID):
        doc = _read_doc()
        _prune(doc, now)
        windows = doc.setdefault("windows", {})
        windows[window_id] = entry
        # 上限保护：只保留最新 MAX_WINDOWS 个窗口。
        if len(windows) > MAX_WINDOWS:
            ordered = sorted(windows.values(), key=_entry_key)
            for old in ordered[: len(windows) - MAX_WINDOWS]:
                windows.pop(str(old.get("window_id") or ""), None)
        _write_doc(doc)
        window_count = len(windows)
    result = {
        "stored": True,
        "window_id": window_id,
        "received_at": received_at,
        "updated_at": updated_at,
        "window_count": window_count,
        "ttl_seconds": float(TTL_SECONDS),
        "state_file": str(plugin_state_path(PLUGIN_ID, STATE_FILENAME)),
    }
    # b-1452：只读草稿写回队列，把本窗口 pending 命令捎带回前端（不创建队列文件）。
    from ui_inspector_draft import pending_for_window

    pending = pending_for_window(window_id)
    if pending:
        result["pending_apply"] = pending
    return result


def state_snapshot(
    payload: Optional[dict[str, Any]] = None,
    *,
    window: Optional[str] = None,
    all_windows: bool = False,
) -> dict[str, Any]:
    """读取多窗口状态快照；``window`` 指定单个 id，缺失报 E_WINDOW_NOT_FOUND。"""
    payload = payload or {}
    wanted = window if window is not None else payload.get("window")
    wanted = str(wanted).strip() if isinstance(wanted, str) and str(wanted).strip() else None
    include_all = bool(all_windows or payload.get("all"))
    now = _now()
    with plugin_state_lock(PLUGIN_ID):
        doc = _read_doc()
        removed = _prune(doc, now)
        if removed:
            _write_doc(doc)
    windows = doc.get("windows") or {}
    entries = sorted(windows.values(), key=_entry_key, reverse=True)
    if wanted:
        selected = next(
            (item for item in entries if item.get("window_id") == wanted), None
        )
        if selected is None:
            raise PluginActionError(
                "E_WINDOW_NOT_FOUND",
                f"没有找到窗口 {wanted!r} 的状态（未上报或已超过 TTL）",
                hint="先在打开的界面停留片刻让前端上报，或不加 --window 读取当前窗口",
            )
        result_windows = [selected]
        selected_by = "explicit"
    else:
        selected, selected_by = _select_front(entries)
        result_windows = entries
    return {
        "generated_at": _iso(now),
        "ttl_seconds": float(TTL_SECONDS),
        "all": include_all,
        "window_count": len(entries),
        "windows": result_windows,
        "selected_window_id": selected.get("window_id") if selected else None,
        "selected_by": selected_by,
        "front": selected,
        "state_file": str(plugin_state_path(PLUGIN_ID, STATE_FILENAME)),
    }


def clear_state() -> bool:
    """测试 / 显式清理用：清空窗口状态（只写本插件状态目录）。"""
    try:
        with plugin_state_lock(PLUGIN_ID):
            write_plugin_state_json(PLUGIN_ID, STATE_FILENAME, _empty_doc())
        return True
    except (OSError, TimeoutError):
        return False


__all__ = [
    "PLUGIN_ID",
    "STATE_FILENAME",
    "STATE_VERSION",
    "TTL_SECONDS",
    "MAX_WINDOWS",
    "report_state",
    "state_snapshot",
    "clear_state",
]
