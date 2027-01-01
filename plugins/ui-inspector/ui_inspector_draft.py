"""ui-inspector 草稿写回队列（b-1452）。

动作 ``ui-inspector.draft.apply`` / ``ui-inspector.draft.ack``：

- 写回命令落 ``<state_home>/plugin-state/ui-inspector/draft-apply.json``
  （原子写 + ``plugin_state_lock``，30s TTL、上限 32 条）；
- ``report_state`` 只读本队列，按 ``window_id`` 在响应里捎带 ``pending_apply``
  （不创建文件：只读 + 懒创建，保持 report 状态目录白名单）；
- ``apply`` 校验结构与白名单、选窗口并确认记录表单已打开，然后入队并阻塞等待
  前端 ack（默认 6000ms，超时 ``E_APPLY_TIMEOUT``）；
- ``ack`` 把前端应用结果写回命令状态，幂等。

写回只填当前打开的记录表单，不保存、不落盘、不写项目数据。
"""

from __future__ import annotations

import time
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from adapters.ui.plugin_actions import PluginActionError
from adapters.ui.plugin_state import (
    plugin_state_lock,
    read_plugin_state_json,
    write_plugin_state_json,
)
import ui_inspector_state as state_impl

PLUGIN_ID = "ui-inspector"
DRAFT_FILENAME = "draft-apply.json"
DRAFT_VERSION = 1
#: 命令在队列里保留 30s（apply 最长等 15s，留出 ack 与读取余量）。
DRAFT_TTL_SECONDS = 30.0
DRAFT_MAX_COMMANDS = 32
DEFAULT_WAIT_MS = 6000
MAX_WAIT_MS = 15000
POLL_INTERVAL_SECONDS = 0.03

SCALAR_FIELDS = frozenset({
    "date",
    "timepoint",
    "operator",
    # b-1675（N1）：前端 DRAFT_SCALAR_FIELDS 已支持的标题与四个富文本正文。
    "title",
    "purpose",
    "summary",
    "objective_text",
    "materials_text",
    "results_text",
    "analysis_text",
    "notes",
    "method",
    "instrument",
})
READ_ONLY_FIELDS = frozenset({
    "photos",
    "editingId",
    "activeTable",
    "experiment",
    "refs",
    "qpcr",
    # b-1675（N1）：与前端 DRAFT_READ_ONLY_FIELDS 对齐，patch 报 E_READ_ONLY_FIELD。
    "antioxidant",
})
STRUCTURED_FIELDS = frozenset({
    "kind",
    "rows",
    "tables",
    "rnaRows",
    "variables",
    "formulas",
    "lc50",
})
ALLOWED_PATCH_FIELDS = SCALAR_FIELDS | STRUCTURED_FIELDS
_TERMINAL_STATUSES = ("done", "error")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(moment: Optional[datetime] = None) -> str:
    moment = moment or _now()
    return moment.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace(
        "+00:00", "Z"
    )


def _empty_doc() -> dict[str, Any]:
    return {"version": DRAFT_VERSION, "updated_at": _iso(), "commands": {}}


def _read_doc() -> dict[str, Any]:
    raw = read_plugin_state_json(PLUGIN_ID, DRAFT_FILENAME, default=None)
    if not isinstance(raw, dict) or not isinstance(raw.get("commands"), dict):
        return _empty_doc()
    return raw


def _write_doc(doc: dict[str, Any]) -> None:
    doc["version"] = DRAFT_VERSION
    doc["updated_at"] = _iso()
    write_plugin_state_json(PLUGIN_ID, DRAFT_FILENAME, doc)


def _prune_commands(doc: dict[str, Any], now: datetime) -> None:
    commands = doc.get("commands")
    if not isinstance(commands, dict):
        doc["commands"] = {}
        return
    now_ts = now.timestamp()
    for command_id in list(commands.keys()):
        entry = commands.get(command_id)
        if not isinstance(entry, dict):
            commands.pop(command_id, None)
            continue
        expires = state_impl._parse_iso(entry.get("expires_at"))
        if expires is None or expires.timestamp() <= now_ts:
            commands.pop(command_id, None)
    while len(commands) > DRAFT_MAX_COMMANDS:
        oldest_id = min(
            commands.keys(),
            key=lambda cid: state_impl._timestamp(
                (commands.get(cid) or {}).get("created_at")
            ),
        )
        commands.pop(oldest_id, None)


def _new_command_id(commands: dict[str, Any]) -> str:
    while True:
        candidate = "cmd-" + uuid.uuid4().hex[:16]
        if candidate not in commands:
            return candidate


def _validate_apply_payload(
    payload: Any,
) -> tuple[Optional[str], dict[str, Any], dict[str, Any], dict[str, Any], int]:
    if not isinstance(payload, dict):
        raise PluginActionError("E_SCHEMA_INVALID", "ui-inspector.draft.apply 需要 JSON 对象")
    window = payload.get("window")
    if window is not None:
        if not isinstance(window, str) or not window.strip() or len(window) > 128:
            raise PluginActionError("E_USAGE", "window 必须是非空字符串（≤128 字符）")
        window = window.strip()
    wait_ms = payload.get("wait_ms", DEFAULT_WAIT_MS)
    if (
        isinstance(wait_ms, bool)
        or not isinstance(wait_ms, int)
        or wait_ms < 0
        or wait_ms > MAX_WAIT_MS
    ):
        raise PluginActionError("E_USAGE", f"wait_ms 需为 0–{MAX_WAIT_MS} 的整数")
    expected = payload.get("expected")
    if not isinstance(expected, dict) or "editingId" not in expected:
        raise PluginActionError(
            "E_PATCH_INVALID",
            "缺少 expected.editingId（null 表示新建记录）",
            details={"field": "expected"},
        )
    editing_id = expected.get("editingId")
    if editing_id is not None and (
        not isinstance(editing_id, str) or not editing_id.strip() or len(editing_id) > 128
    ):
        raise PluginActionError(
            "E_PATCH_INVALID",
            "expected.editingId 必须是字符串（≤128 字符）或 null",
            details={"field": "editingId"},
        )
    base = payload.get("base")
    if not isinstance(base, dict):
        raise PluginActionError(
            "E_PATCH_INVALID",
            "base 必须是对象（每个 patch 键都要带旧值）",
            details={"field": "base"},
        )
    patch = payload.get("patch")
    if not isinstance(patch, dict) or not patch:
        raise PluginActionError(
            "E_PATCH_INVALID",
            "patch 必须是非空对象",
            details={"field": "patch"},
        )
    for key in patch.keys():
        if key in READ_ONLY_FIELDS:
            raise PluginActionError(
                "E_READ_ONLY_FIELD",
                f"字段 {key} 只读，不能写回",
                details={"field": key},
            )
        if key not in ALLOWED_PATCH_FIELDS:
            raise PluginActionError(
                "E_PATCH_INVALID",
                f"patch 含未知字段 {key}",
                details={"field": key},
            )
        if key not in base:
            raise PluginActionError(
                "E_PATCH_INVALID",
                f"base 缺少 patch 键 {key} 的旧值",
                details={"field": key},
            )
    return window, expected, base, patch, int(wait_ms)


def _select_target_window(window: Optional[str]) -> str:
    snapshot = state_impl.state_snapshot({}, window=window)
    if window is None:
        selected = snapshot.get("front")
        if not isinstance(selected, dict):
            raise PluginActionError(
                "E_FORM_NOT_OPEN",
                "没有新鲜的窗口状态（界面未打开或已超过 TTL）",
                hint="先在界面打开记录表单并停留片刻，再重试写回",
            )
    else:
        windows = snapshot.get("windows") or []
        selected = windows[0] if windows else None
        if not isinstance(selected, dict):
            raise PluginActionError(
                "E_WINDOW_NOT_FOUND",
                f"没有找到窗口 {window!r} 的状态",
                hint="先用 ui state 确认窗口 id，或不传 window 选当前窗口",
            )
    state = selected.get("state")
    records = state.get("records") if isinstance(state, dict) else None
    if not isinstance(records, dict) or records.get("formOpen") is not True:
        raise PluginActionError(
            "E_FORM_NOT_OPEN",
            "目标窗口的记录表单没有打开",
            hint="先在界面打开记录表单（新建或编辑），再重试写回",
            details={"window_id": selected.get("window_id")},
        )
    if not isinstance(records.get("draft"), dict):
        raise PluginActionError(
            "E_FORM_DRAFT_EMPTY",
            "目标窗口的记录表单已打开，但界面没有上报草稿",
            hint="等界面重新上报 ui state 后再试；若仍为空，先关闭再重开记录表单",
            details={"window_id": selected.get("window_id")},
        )
    return str(selected.get("window_id") or "")


def _result_or_raise(result: Any, *, command_id: str, window_id: str) -> dict[str, Any]:
    data = result if isinstance(result, dict) else {}
    if data.get("ok") is True:
        response: dict[str, Any] = {
            "ok": True,
            "applied": True,
            "command_id": command_id,
            "window_id": str(data.get("window_id") or window_id),
        }
        if "editing_id" in data:
            response["editing_id"] = data.get("editing_id")
        changed = data.get("changed")
        if isinstance(changed, list):
            response["changed"] = [str(item) for item in changed][:64]
        return response
    code = str(data.get("code") or "E_PATCH_INVALID")
    message = str(data.get("message") or "草稿写回被界面拒绝")
    details = data.get("details") if isinstance(data.get("details"), dict) else {}
    merged = dict(details)
    merged.setdefault("command_id", command_id)
    merged.setdefault("window_id", window_id)
    raise PluginActionError(code, message, details=merged)


def _read_command(command_id: str) -> Optional[dict[str, Any]]:
    doc = _read_doc()
    commands = doc.get("commands")
    if not isinstance(commands, dict):
        return None
    entry = commands.get(command_id)
    return entry if isinstance(entry, dict) else None


def apply_draft(payload: Any) -> dict[str, Any]:
    """入队一条写回命令并阻塞等待前端 ack；成功返回应用结果，失败抛带错误码。"""
    window, expected, base, patch, wait_ms = _validate_apply_payload(payload)
    window_id = _select_target_window(window)
    now = _now()
    with plugin_state_lock(PLUGIN_ID):
        doc = _read_doc()
        _prune_commands(doc, now)
        commands = doc.setdefault("commands", {})
        command_id = _new_command_id(commands)
        commands[command_id] = {
            "command_id": command_id,
            "window_id": window_id,
            "status": "pending",
            "expected": expected,
            "base": base,
            "patch": patch,
            "created_at": _iso(now),
            "expires_at": _iso(now + _ttl_delta()),
            "result": None,
        }
        doc["updated_at"] = _iso(now)
        _write_doc(doc)

    deadline = time.monotonic() + wait_ms / 1000.0
    while True:
        entry = _read_command(command_id)
        if isinstance(entry, dict) and entry.get("status") in _TERMINAL_STATUSES:
            return _result_or_raise(
                entry.get("result"), command_id=command_id, window_id=window_id
            )
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(POLL_INTERVAL_SECONDS, remaining))

    timed_out = False
    result: Any = None
    with plugin_state_lock(PLUGIN_ID):
        doc = _read_doc()
        _prune_commands(doc, _now())
        commands = doc.get("commands")
        entry = commands.get(command_id) if isinstance(commands, dict) else None
        if isinstance(entry, dict) and entry.get("status") == "pending":
            entry["status"] = "error"
            entry["result"] = {
                "ok": False,
                "code": "E_APPLY_TIMEOUT",
                "message": f"等待界面确认超时（{wait_ms}ms），草稿未确认写回",
            }
            doc["updated_at"] = _iso()
            _write_doc(doc)
            timed_out = True
        elif isinstance(entry, dict):
            result = entry.get("result")
    if timed_out:
        raise PluginActionError(
            "E_APPLY_TIMEOUT",
            f"等待界面确认超时（{wait_ms}ms），草稿未确认写回",
            hint="确认界面已打开记录表单并启用 ui-inspector 插件；可加大 wait_ms 后重试",
            details={"command_id": command_id, "window_id": window_id, "wait_ms": wait_ms},
        )
    return _result_or_raise(result, command_id=command_id, window_id=window_id)


def _ttl_delta():
    from datetime import timedelta

    return timedelta(seconds=DRAFT_TTL_SECONDS)


def _clean_ack_result(payload: dict[str, Any]) -> dict[str, Any]:
    ok = bool(payload.get("ok"))
    result: dict[str, Any] = {
        "ok": ok,
        "applied": bool(payload.get("applied")) if "applied" in payload else ok,
    }
    if "editing_id" in payload:
        editing_id = payload.get("editing_id")
        result["editing_id"] = (
            str(editing_id)[:128] if isinstance(editing_id, str) else None
        )
    if isinstance(payload.get("changed"), list):
        result["changed"] = [
            str(item)[:64] for item in payload["changed"][:64]
        ]
    if not ok:
        code = payload.get("code")
        result["code"] = str(code)[:64] if isinstance(code, str) and code.strip() else "E_PATCH_INVALID"
        message = payload.get("message")
        result["message"] = str(message)[:500] if isinstance(message, str) else ""
        details = payload.get("details")
        result["details"] = details if isinstance(details, dict) else {}
    return result


def ack_draft(payload: Any) -> dict[str, Any]:
    """前端回传应用结果；命令不存在时返回 recorded=False（迟到 / 已过期）。"""
    if not isinstance(payload, dict):
        raise PluginActionError("E_SCHEMA_INVALID", "ui-inspector.draft.ack 需要 JSON 对象")
    command_id = payload.get("command_id")
    if not isinstance(command_id, str) or not command_id.strip() or len(command_id) > 128:
        raise PluginActionError("E_USAGE", "ack 需要 command_id 字符串")
    ok = payload.get("ok")
    if not isinstance(ok, bool):
        raise PluginActionError("E_USAGE", "ack 需要布尔 ok")
    clean = _clean_ack_result(payload)
    with plugin_state_lock(PLUGIN_ID):
        doc = _read_doc()
        _prune_commands(doc, _now())
        commands = doc.get("commands")
        entry = commands.get(command_id) if isinstance(commands, dict) else None
        if not isinstance(entry, dict):
            return {"recorded": False, "command_id": command_id}
        if entry.get("status") == "pending":
            entry["status"] = "done" if ok else "error"
            entry["result"] = clean
            doc["updated_at"] = _iso()
            _write_doc(doc)
        return {
            "recorded": True,
            "command_id": command_id,
            "status": entry.get("status"),
        }


def pending_for_window(window_id: str) -> list[dict[str, Any]]:
    """只读队列：该窗口尚未过期的 pending 命令（不创建队列文件）。"""
    raw = read_plugin_state_json(PLUGIN_ID, DRAFT_FILENAME, default=None)
    if not isinstance(raw, dict):
        return []
    commands = raw.get("commands")
    if not isinstance(commands, dict):
        return []
    now = _now()
    pending: list[dict[str, Any]] = []
    for entry in commands.values():
        if not isinstance(entry, dict) or entry.get("status") != "pending":
            continue
        if str(entry.get("window_id") or "") != str(window_id):
            continue
        expires = state_impl._parse_iso(entry.get("expires_at"))
        if expires is None or expires <= now:
            continue
        pending.append({
            "command_id": entry.get("command_id"),
            "patch": entry.get("patch"),
            "base": entry.get("base"),
            "expected": entry.get("expected"),
            "created_at": entry.get("created_at"),
            "expires_at": entry.get("expires_at"),
        })
    pending.sort(key=lambda item: str(item.get("created_at") or ""))
    return pending


def clear_draft_queue() -> bool:
    """测试 / 显式清理用：清空写回队列（只写本插件状态目录）。"""
    try:
        with plugin_state_lock(PLUGIN_ID):
            _write_doc(_empty_doc())
        return True
    except (OSError, TimeoutError):
        return False


__all__ = [
    "PLUGIN_ID",
    "DRAFT_FILENAME",
    "DRAFT_VERSION",
    "DRAFT_TTL_SECONDS",
    "DRAFT_MAX_COMMANDS",
    "DEFAULT_WAIT_MS",
    "MAX_WAIT_MS",
    "apply_draft",
    "ack_draft",
    "pending_for_window",
    "clear_draft_queue",
]
