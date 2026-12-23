"""协议客户端公共小工具（agent-panel，1.6.0）。"""

from __future__ import annotations

from typing import Any, Callable, Optional

from redact import redact_obj, redact_text, sanitize_line

#: 共享审批决策别名 → canonical ``allow|allow_always|deny|cancel``。
#: 三客户端（Claude/Codex/dsh）与 sessions 的 resolved 事件都走同一张表，避免事件与
#: 实际发给 CLI 的决策不一致（b-1256 F2）。
CANONICAL_DECISIONS = ("allow", "allow_always", "deny", "cancel")
DECISION_ALIASES = {
    "allow": "allow",
    "allow_once": "allow",
    "allow-once": "allow",
    "accept": "allow",
    "allowed-once": "allow",
    "allow_always": "allow_always",
    "allow-always": "allow_always",
    "allow_session": "allow_always",
    "allow-session": "allow_always",
    "acceptforsession": "allow_always",
    "deny": "deny",
    "decline": "deny",
    "reject": "deny",
    "rejected": "deny",
    "deny_once": "deny",
    "cancel": "cancel",
    "cancelled": "cancel",
    "canceled": "cancel",
}


# 读决策字段的别名顺序：dsh 审批兼容 payload.value（b-1258 C2），
# sessions 与客户端必须共用同一取键顺序，保证 resolved 事件与实际回复一致。
PROVIDER_DECISION_KEYS = {
    "claude": ("decision", "action"),
    "codex": ("decision", "action"),
    "dsh": ("decision", "value", "action"),
    "hermes": ("decision", "action"),
}


def payload_decision_raw(
    payload: Any,
    *,
    provider: str = "",
    keys: Optional[tuple[str, ...]] = None,
) -> Any:
    """按 provider 的别名顺序取第一个非空决策原始值（'' 表示未提供）。"""
    if not isinstance(payload, dict):
        return ""
    order = keys or PROVIDER_DECISION_KEYS.get(str(provider or ""), ("decision", "action"))
    for key in order:
        value = payload.get(key)
        if value is None or value == "":
            continue
        return value
    return ""


def normalize_decision(raw: Any, *, default: str = "allow") -> str:
    """把任意 decision/action 归一为 canonical 决策值。

    - 空值返回 ``default``（各 provider 默认不同：Claude allow、Codex/dsh deny）；
    - 未识别值按安全默认 ``deny``（与 Claude ``_normalize_decision`` 一致）。
    """
    text = raw if isinstance(raw, str) else str(raw or "")
    lowered = text.strip().lower()
    if not lowered:
        return default
    return DECISION_ALIASES.get(lowered, "deny")


def normalize_payload_decision(
    payload: Any, *, default: str = "allow", provider: str = "", keys: Optional[tuple[str, ...]] = None
) -> str:
    """直接对 payload 做共享归一化（取键 + canonical 映射一步完成）。"""
    return normalize_decision(
        payload_decision_raw(payload, provider=provider, keys=keys), default=default
    )


class ClientError(Exception):
    """协议客户端错误（稳定错误码；message 已脱敏）。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        details: Optional[dict[str, Any]] = None,
        hint: str = "",
    ) -> None:
        super().__init__(message)
        self.code = str(code)
        self.message = str(message)
        self.details = dict(details or {})
        self.hint = str(hint)


class EventSink:
    """线程安全地把归一化事件交给回调（回调异常不影响读线程）。"""

    def __init__(self, on_event: Optional[Callable[[dict[str, Any]], None]], *, secrets: Any = ()) -> None:
        self._on_event = on_event
        self._secrets = tuple(secrets or ())

    def emit(self, event: dict[str, Any]) -> None:
        if self._on_event is None:
            return
        try:
            # 发射前统一脱敏（保留事件形状/字段/顺序）；回调拿到的已不含已知秘密
            safe_event = redact_obj(event, self._secrets)
            self._on_event(safe_event)
        except Exception:  # noqa: BLE001
            pass

    def redact(self, text: Any, *, limit: int = 300) -> str:
        return sanitize_line(text, limit=limit, secrets=self._secrets)


def error_event(code: str, message: str, *, details: Optional[dict[str, Any]] = None, secrets: Any = ()) -> dict[str, Any]:
    return {
        "type": "error",
        "code": str(code),
        "message": sanitize_line(message, limit=500, secrets=secrets),
        "details": details or {},
    }


#: 能力标志键（b-1269）：context / compact / fork 统一由客户端如实声明，sessions 与路由据此门控。
CAPABILITY_KEYS = ("context", "compact", "fork")
#: 归一化 context 载荷中列表字段上限（避免大对象撑爆 history / 2MB 上限）。
CONTEXT_LIST_LIMIT = 200
CONTEXT_LIST_KEYS = (
    "categories",
    "memoryFiles",
    "agents",
    "mcpTools",
    "systemTools",
    "systemPromptSections",
    "skills",
    "slashCommands",
)


def default_capabilities() -> dict[str, bool]:
    return {key: False for key in CAPABILITY_KEYS}


def normalize_capabilities(raw: Any) -> dict[str, bool]:
    source = raw if isinstance(raw, dict) else {}
    return {key: bool(source.get(key)) for key in CAPABILITY_KEYS}


def normalize_command_list(raw: Any) -> list[dict[str, Any]]:
    """归一化 CLI 斜杠命令目录（Claude initialize.commands / dsh commands/list）。

    接受裸列表或 ``{commands:[...]}`` / ``{items:[...]}``；只保留驱动 UI 所需字段。
    """
    items: Any = raw
    if isinstance(raw, dict):
        items = raw.get("commands")
        if not isinstance(items, list):
            items = raw.get("items")
    if not isinstance(items, list):
        return []
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in items:
        if isinstance(item, str):
            name = item.strip()
            if not name or name in seen:
                continue
            seen.add(name)
            out.append({"name": name, "description": ""})
            continue
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("command") or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        entry: dict[str, Any] = {
            "name": name,
            "description": str(item.get("description") or ""),
        }
        hint = item.get("argumentHint") or item.get("argument_hint")
        if isinstance(hint, str) and hint:
            entry["argumentHint"] = hint
        aliases = item.get("aliases")
        if isinstance(aliases, list):
            clean = [str(alias) for alias in aliases if str(alias).strip()]
            if clean:
                entry["aliases"] = clean
        if "builtin" in item:
            entry["builtin"] = bool(item.get("builtin"))
        out.append(entry)
    return out


def bound_context_payload(data: dict[str, Any]) -> dict[str, Any]:
    """对归一化 context 载荷做有界裁剪：列表长度 ≤ CONTEXT_LIST_LIMIT，超限置 truncated。"""
    if not isinstance(data, dict):
        return {}
    result = dict(data)
    truncated_keys: list[str] = []
    for key in CONTEXT_LIST_KEYS:
        value = result.get(key)
        if isinstance(value, list) and len(value) > CONTEXT_LIST_LIMIT:
            result[key] = value[:CONTEXT_LIST_LIMIT]
            truncated_keys.append(key)
    if truncated_keys:
        result["truncated"] = True
        result["truncatedKeys"] = truncated_keys
        notes = result.get("notes")
        notes_list = list(notes) if isinstance(notes, list) else []
        notes_list.append(f"以下列表已截断到 {CONTEXT_LIST_LIMIT} 项：{', '.join(truncated_keys)}")
        result["notes"] = notes_list
    return result


def text_of_content(content: Any) -> str:
    """从字符串 / content blocks 数组提取纯文本。"""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and isinstance(block.get("text"), str):
                parts.append(block["text"])
        return "\n".join(parts)
    if isinstance(content, dict) and isinstance(content.get("text"), str):
        return content["text"]
    return ""


__all__ = [
    "CANONICAL_DECISIONS",
    "DECISION_ALIASES",
    "PROVIDER_DECISION_KEYS",
    "CAPABILITY_KEYS",
    "CONTEXT_LIST_LIMIT",
    "CONTEXT_LIST_KEYS",
    "default_capabilities",
    "normalize_capabilities",
    "normalize_command_list",
    "bound_context_payload",
    "payload_decision_raw",
    "normalize_decision",
    "normalize_payload_decision",
    "ClientError",
    "EventSink",
    "error_event",
    "text_of_content",
    "redact_text",
    "redact_obj",
]
