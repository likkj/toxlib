"""agent-panel → notify-hub ``notify.broker`` 通知接入（b-1265）。

设计边界：

- 惰性查找 ``get_service('notify.broker', version_min='1.0')``；服务缺失、版本不符、
  查找失败或 ``notify``/``cancel`` 抛错一律静默 no-op，绝不影响会话事件流 / SSE /
  history（调用方 :meth:`SessionRuntime.emit` 也在 try/except 内兜底）；
- 触发点在 ``SessionRuntime.emit`` 脱敏、清洗、分配 seq 并广播**之后**、且不持有任何
  会话锁——通知接入不修改已 emit 的事件本体或顺序，也不在持锁时做阻塞调用；
- ``question_request`` → ``kind='ask'``、``delay_seconds=62``（可被 question_resolved /
  session_state stopped 撤销）；Claude 有 ``toolUseId`` 时 dedupe_key 沿用全局 router hook
  的 ``ask:<toolUseId>``，其余为 ``tl.ask.<provider>.<sessionId>.<interactionId>``；
- ``turn_completed`` → ``kind='task_done'``、``tl.done.<provider>.<sessionId>.<seq>``；
  ``isError`` 时标题标失败但仍通知；
- ``question_resolved`` / ``session_state stopped`` → ``cancel`` 对应待发 ask key；
- ``approval_request`` / ``plan_request`` / ``tool_*`` / ``text_delta`` 等不通知。
"""

from __future__ import annotations

import hashlib
import re
import threading
from typing import Any, Optional

CALLER = "agent-panel"
SERVICE_KEY = "notify.broker"
SERVICE_VERSION_MIN = "1.0"
ASK_DELAY_SECONDS = 62
TITLE_LIMIT = 120
BODY_LIMIT = 200
# broker validate_outgoing 接受的 dedupe_key 口径（notify-hub _ID_RE）
_ID_RE = re.compile(r"^[A-Za-z0-9_.:@-]{1,200}$")
_MAX_PENDING_SESSIONS = 256
_MAX_PENDING_PER_SESSION = 64

# 会话内待发 ask 的 dedupe_key 追踪：sessionId -> {interactionId: dedupe_key}
_PENDING_LOCK = threading.Lock()
_PENDING: dict[str, dict[str, str]] = {}


def _reset_for_tests() -> None:
    """测试隔离：清空待发 ask 追踪状态。"""
    with _PENDING_LOCK:
        _PENDING.clear()


def _get_service() -> Optional[Any]:
    """惰性取 notify.broker；任何异常返回 None（静默降级）。"""
    try:
        from core.design.services import get_service

        return get_service(SERVICE_KEY, version_min=SERVICE_VERSION_MIN)
    except Exception:  # noqa: BLE001 - 服务缺失/版本不符/导入失败都静默 no-op
        return None


def _text(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return ""


def _clip(text: str, limit: int) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    if limit <= 1:
        return text[:limit]
    return text[: limit - 1] + "…"


def _valid_key(key: str) -> bool:
    return bool(_ID_RE.match(key))


def _hashed_key(prefix: str, *parts: Any) -> str:
    canonical = "\x1f".join(str(part) for part in parts)
    digest = hashlib.sha1(canonical.encode("utf-8", errors="replace")).hexdigest()[:24]
    return f"{prefix}.{digest}"


def ask_dedupe_key(
    *,
    provider: str,
    session_id: str,
    interaction_id: str,
    tool_use_id: str = "",
) -> str:
    """ask 的 dedupe_key：Claude toolUseId 优先与全局 router hook 对齐。"""
    if tool_use_id:
        key = f"ask:{tool_use_id}"
        if _valid_key(key):
            return key
        return _hashed_key("ask", "toolUseId", tool_use_id)
    key = f"tl.ask.{provider}.{session_id}.{interaction_id}"
    if _valid_key(key):
        return key
    return _hashed_key("tl.ask", provider, session_id, interaction_id)


def done_dedupe_key(*, provider: str, session_id: str, seq: Any) -> str:
    key = f"tl.done.{provider}.{session_id}.{seq}"
    if _valid_key(key):
        return key
    return _hashed_key("tl.done", provider, session_id, seq)


def _first_question(event: dict[str, Any]) -> dict[str, Any]:
    questions = event.get("questions")
    if isinstance(questions, list):
        for item in questions:
            if isinstance(item, dict):
                return item
            if isinstance(item, str) and item.strip():
                return {"question": item}
    return {}


def _options_summary(first: dict[str, Any]) -> str:
    options = first.get("options")
    if not isinstance(options, list):
        return ""
    labels: list[str] = []
    for opt in options:
        if isinstance(opt, dict):
            label = (
                _text(opt.get("label"))
                or _text(opt.get("text"))
                or _text(opt.get("title"))
                or _text(opt.get("value"))
            )
        else:
            label = _text(opt)
        if label:
            labels.append(label)
    return " / ".join(labels)


def _ask_payload(
    event: dict[str, Any],
    *,
    provider: str,
    session_id: str,
    session_title: str,
    exp_id: str = "",
) -> dict[str, Any]:
    first = _first_question(event)
    header = _text(first.get("header")) or _text(first.get("title"))
    question = (
        _text(first.get("question"))
        or _text(first.get("text"))
        or _text(first.get("prompt"))
        or _text(event.get("message"))
        or header
    )
    options = _options_summary(first)
    title_parts = ["Agent 提问"]
    if header:
        title_parts.append(header)
    if session_title and session_title != header:
        title_parts.append(session_title)
    if len(title_parts) == 1 and provider:
        title_parts.append(provider)
    title = _clip(" · ".join(title_parts), TITLE_LIMIT)
    body_parts: list[str] = []
    if question:
        body_parts.append(question)
    if options:
        body_parts.append(f"选项：{options}")
    body = _clip("\n".join(body_parts), BODY_LIMIT)
    interaction_id = _text(event.get("interactionId"))
    tool_use_id = _text(event.get("toolUseId"))
    dedupe_key = ask_dedupe_key(
        provider=provider,
        session_id=session_id,
        interaction_id=interaction_id,
        tool_use_id=tool_use_id,
    )
    request: dict[str, Any] = {
        "caller": CALLER,
        "kind": "ask",
        "title": title,
        "body": body,
        "dedupe_key": dedupe_key,
        "delay_seconds": ASK_DELAY_SECONDS,
    }
    if exp_id:
        request["exp_id"] = _clip(exp_id, 64)
    return {
        "request": request,
        "interactionId": interaction_id,
    }


def _done_payload(
    event: dict[str, Any],
    *,
    provider: str,
    session_id: str,
    session_title: str,
    exp_id: str = "",
) -> dict[str, Any]:
    is_error = bool(event.get("isError"))
    status = _text(event.get("status")) or _text(event.get("subtype"))
    interrupted = bool(event.get("interrupted")) or status == "interrupted"
    if interrupted:
        label = "Agent 任务已中断"
    else:
        label = "Agent 任务失败" if is_error else "Agent 任务完成"
    label_title = session_title or provider or session_id
    title = _clip(f"{label} · {label_title}", TITLE_LIMIT)
    body_parts = [part for part in (provider, status) if part]
    if is_error and not interrupted:
        body_parts.append("isError=true")
    body = _clip(" · ".join(body_parts), BODY_LIMIT)
    dedupe_key = done_dedupe_key(
        provider=provider, session_id=session_id, seq=event.get("seq")
    )
    request: dict[str, Any] = {
        "caller": CALLER,
        "kind": "task_done",
        "title": title,
        "body": body,
        "dedupe_key": dedupe_key,
    }
    if exp_id:
        request["exp_id"] = _clip(exp_id, 64)
    return request


def _remember_pending(session_id: str, interaction_id: str, key: str) -> None:
    with _PENDING_LOCK:
        if len(_PENDING) >= _MAX_PENDING_SESSIONS and session_id not in _PENDING:
            oldest = next(iter(_PENDING))
            _PENDING.pop(oldest, None)
        entries = _PENDING.setdefault(session_id, {})
        entries[interaction_id] = key
        while len(entries) > _MAX_PENDING_PER_SESSION:
            entries.pop(next(iter(entries)))


def _pop_pending(session_id: str, interaction_id: str) -> Optional[str]:
    with _PENDING_LOCK:
        entries = _PENDING.get(session_id)
        if not entries:
            return None
        key = entries.pop(interaction_id, None)
        if not entries:
            _PENDING.pop(session_id, None)
        return key


def _pop_session_pending(session_id: str) -> list[str]:
    with _PENDING_LOCK:
        entries = _PENDING.pop(session_id, None) or {}
    return list(dict.fromkeys(entries.values()))


def _safe_notify(service: Any, request: dict[str, Any]) -> None:
    try:
        service.notify(request)
    except Exception:  # noqa: BLE001 - broker 异常静默降级
        pass


def _safe_cancel(service: Any, dedupe_key: str) -> None:
    if not dedupe_key:
        return
    try:
        service.cancel(dedupe_key)
    except Exception:  # noqa: BLE001
        pass


def _handle_question_request(
    event: dict[str, Any],
    *,
    provider: str,
    session_id: str,
    session_title: str,
    exp_id: str = "",
) -> None:
    payload = _ask_payload(
        event,
        provider=provider,
        session_id=session_id,
        session_title=session_title,
        exp_id=exp_id,
    )
    request = payload["request"]
    interaction_id = payload["interactionId"]
    if interaction_id:
        # 先登记再 notify：避免 answer/stop 与 request 并发时漏撤销
        _remember_pending(session_id, interaction_id, request["dedupe_key"])
    service = _get_service()
    if service is None:
        return
    _safe_notify(service, request)


def _handle_question_resolved(
    event: dict[str, Any],
    *,
    provider: str,
    session_id: str,
) -> None:
    interaction_id = _text(event.get("interactionId"))
    key = _pop_pending(session_id, interaction_id) if interaction_id else None
    if not key and interaction_id:
        key = ask_dedupe_key(
            provider=provider,
            session_id=session_id,
            interaction_id=interaction_id,
        )
    if not key:
        return
    service = _get_service()
    if service is None:
        return
    _safe_cancel(service, key)


def _handle_stopped(session_id: str) -> None:
    keys = _pop_session_pending(session_id)
    if not keys:
        return
    service = _get_service()
    if service is None:
        return
    for key in keys:
        _safe_cancel(service, key)


def _handle_turn_completed(
    event: dict[str, Any],
    *,
    provider: str,
    session_id: str,
    session_title: str,
    exp_id: str = "",
) -> None:
    request = _done_payload(
        event,
        provider=provider,
        session_id=session_id,
        session_title=session_title,
        exp_id=exp_id,
    )
    service = _get_service()
    if service is None:
        return
    _safe_notify(service, request)


def on_event(
    event: Any,
    *,
    session_id: str,
    provider: str = "",
    session_title: str = "",
    exp_id: str = "",
) -> None:
    """SessionRuntime.emit 脱敏/清洗/seq 分配并广播之后调用；永不抛异常。"""
    try:
        if not isinstance(event, dict):
            return
        sid = str(session_id or "").strip()
        if not sid:
            return
        event_type = str(event.get("type") or "")
        prov = str(event.get("provider") or provider or "").strip()
        title = str(session_title or "").strip()
        exp_hint = str(exp_id or "").strip()
        if event_type == "question_request":
            _handle_question_request(
                event, provider=prov, session_id=sid, session_title=title, exp_id=exp_hint
            )
        elif event_type == "question_resolved":
            _handle_question_resolved(event, provider=prov, session_id=sid)
        elif event_type == "turn_completed":
            _handle_turn_completed(
                event, provider=prov, session_id=sid, session_title=title, exp_id=exp_hint
            )
        elif event_type == "session_state" and str(event.get("state") or "") == "stopped":
            _handle_stopped(sid)
        # approval_request / plan_request / tool_* / text_delta 等不通知
    except Exception:  # noqa: BLE001 - 通知接入异常不得影响事件流
        return


__all__ = [
    "ASK_DELAY_SECONDS",
    "CALLER",
    "ask_dedupe_key",
    "done_dedupe_key",
    "on_event",
]
