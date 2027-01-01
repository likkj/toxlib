"""F09 AskUserQuestion 诊断日志（脱敏 JSONL，只记形状不记正文）。

目的：Mac 实机「同一会话第 2 次 AskUserQuestion 不渲染卡片」时，先判断根因落在
哪一环——

- 没有任何 can_use_tool 行 → CLI 未发 control_request；
- 有行但 questionsType 非 list / route != question_request → 后端分支未触发；
- route == question_request 且 questionEmitted == true → 后端已 emit，问题在 SSE/前端。

落盘位置紧邻其它插件状态：``<state_home>/plugin-state/agent-panel/`` 下的
``askuserquestion-diag.jsonl``（超过 512KiB 轮转，保留 1 个 ``.1`` 备份）。
绝不写入 question / header / options.label / description / answers 等用户正文；
任何异常都在本模块内吞掉，不影响主流程。
"""

from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Optional

from adapters.ui import plugin_state
from redact import sanitize_line

PLUGIN_ID = "agent-panel"
DIAG_FILENAME = "askuserquestion-diag.jsonl"
DIAG_BACKUP_FILENAME = "askuserquestion-diag.1.jsonl"
DIAG_LOCK_NAME = "ask-diag.lock"
# 默认单文件上限（字节）；测试可 monkeypatch 该模块级常量
MAX_DIAG_BYTES = 512 * 1024
MAX_QUESTION_SHAPES = 20
MAX_INPUT_KEYS = 32

_SAFE_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,63}$")
_ASK_TOOLS = ("askuserquestion", "ask_user_question")


def _now_ms() -> int:
    return int(time.time() * 1000)


def _iso_utc(ts_ms: int) -> str:
    try:
        return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(ts_ms / 1000.0)) + f".{ts_ms % 1000:03d}Z"
    except Exception:  # noqa: BLE001
        return ""


def _text(value: Any, limit: int = 80) -> str:
    if value is None:
        return ""
    try:
        return sanitize_line(value, limit=limit)
    except Exception:  # noqa: BLE001
        return ""


def _type_name(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, dict):
        return "dict"
    if isinstance(value, list):
        return "list"
    if isinstance(value, str):
        return "str"
    return "other"


def _safe_key(key: Any) -> str:
    text = str(key)
    return text if _SAFE_KEY_RE.match(text) else "<non-ident-key>"


def _safe_keys(obj: Any, limit: int = MAX_INPUT_KEYS) -> tuple[list[str], int]:
    if not isinstance(obj, dict):
        return [], 0
    keys = [_safe_key(key) for key in list(obj.keys())[:limit]]
    return keys, len(obj)


def _length(value: Any) -> Optional[int]:
    return len(value) if isinstance(value, str) else None


def _options_shape(value: Any) -> tuple[str, Optional[int]]:
    if value is None:
        return "missing", None
    if isinstance(value, list):
        return "list", len(value)
    return _type_name(value), None


def _question_shape(index: int, item: Any) -> dict[str, Any]:
    if not isinstance(item, dict):
        return {"index": index, "type": _type_name(item)}
    shape: dict[str, Any] = {
        "index": index,
        "type": "dict",
        "keys": [_safe_key(key) for key in list(item.keys())[:MAX_INPUT_KEYS]],
        "questionLength": _length(item.get("question")),
        "headerLength": _length(item.get("header")),
    }
    options_type, options_count = _options_shape(item.get("options"))
    shape["optionsType"] = options_type
    shape["optionsCount"] = options_count
    shape["multiSelectType"] = _type_name(item.get("multiSelect")) if "multiSelect" in item else "missing"
    return shape


def _question_shapes(questions: Any) -> tuple[list[dict[str, Any]], bool]:
    if not isinstance(questions, list):
        return [], False
    shapes = [_question_shape(index, item) for index, item in enumerate(questions[:MAX_QUESTION_SHAPES])]
    return shapes, len(questions) > MAX_QUESTION_SHAPES


def _serialized_bytes(value: Any) -> Optional[int]:
    if value is None:
        return None
    try:
        return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    except Exception:  # noqa: BLE001
        return None


def _route_for(tool_name: str, input_data: Any, questions: Any) -> str:
    lowered = str(tool_name or "").lower()
    if lowered in _ASK_TOOLS and isinstance(questions, list):
        return "question_request"
    if lowered == "exitplanmode":
        return "plan_request"
    return "approval_request"


def build_can_use_tool_diag(
    *,
    session_id: str = "",
    native_session_id: str = "",
    request_id: str = "",
    tool_use_id: str = "",
    turn_id: str = "",
    tool_name: str = "",
    raw_input: Any = None,
    input_data: Any = None,
    route: str = "",
    interaction_id: str = "",
) -> dict[str, Any]:
    """构造 can_use_tool 的脱敏形状记录（只含类型/长度/安全键名）。"""
    ts = _now_ms()
    lowered = str(tool_name or "").lower()
    data = input_data if isinstance(input_data, dict) else {}
    has_questions = isinstance(data, dict) and "questions" in data
    questions = data.get("questions") if isinstance(data, dict) else None
    input_keys, input_key_count = _safe_keys(raw_input if isinstance(raw_input, dict) else None)
    shapes, shapes_truncated = _question_shapes(questions)
    resolved_route = str(route or _route_for(tool_name, data, questions))
    if isinstance(questions, list):
        questions_type = "list"
        questions_count: Optional[int] = len(questions)
    elif questions is None:
        questions_type = "null" if has_questions else "missing"
        questions_count = None
    else:
        questions_type = _type_name(questions)
        questions_count = None
    return {
        "ts": ts,
        "iso": _iso_utc(ts),
        "event": "can_use_tool",
        "subtype": "can_use_tool",
        "sessionId": _text(session_id),
        "nativeSessionId": _text(native_session_id),
        "requestId": _text(request_id),
        "toolUseId": _text(tool_use_id),
        "turnId": _text(turn_id),
        "toolName": _text(tool_name),
        "toolNameLower": _text(lowered),
        "isAskUserQuestion": lowered in _ASK_TOOLS,
        "inputType": _type_name(raw_input),
        "inputKeys": input_keys,
        "inputKeysTruncated": input_key_count > len(input_keys),
        "inputKeyCount": input_key_count,
        "inputSerializedBytes": _serialized_bytes(raw_input),
        "questionsType": questions_type,
        "questionsCount": questions_count,
        "questionShapes": shapes,
        "questionShapesTruncated": shapes_truncated,
        "route": resolved_route,
        "questionEmitted": resolved_route == "question_request",
        "interactionId": _text(interaction_id),
    }


def build_interaction_emitted_diag(
    *,
    session_id: str = "",
    event_type: str = "",
    provider: str = "",
    interaction_id: str = "",
    tool_name: str = "",
    tool_use_id: str = "",
    questions: Any = None,
    input_data: Any = None,
) -> dict[str, Any]:
    """sessions.py 侧记录：SSE 事件流实际发出 question/approval/plan_request 的形状。"""
    ts = _now_ms()
    lowered = str(tool_name or "").lower()
    data = input_data if isinstance(input_data, dict) else {}
    raw_questions = questions if questions is not None else data.get("questions")
    shapes, shapes_truncated = _question_shapes(raw_questions)
    if isinstance(raw_questions, list):
        questions_type = "list"
        questions_count: Optional[int] = len(raw_questions)
    elif raw_questions is None:
        questions_type = "missing"
        questions_count = None
    else:
        questions_type = _type_name(raw_questions)
        questions_count = None
    route = str(event_type or "")
    if route not in ("question_request", "approval_request", "plan_request"):
        route = _route_for(tool_name, data, raw_questions)
    return {
        "ts": ts,
        "iso": _iso_utc(ts),
        "event": "interaction_emitted",
        "subtype": _text(event_type, limit=40),
        "sessionId": _text(session_id),
        "provider": _text(provider, limit=40),
        "interactionId": _text(interaction_id),
        "toolName": _text(tool_name),
        "toolNameLower": _text(lowered),
        "isAskUserQuestion": lowered in _ASK_TOOLS,
        "questionsType": questions_type,
        "questionsCount": questions_count,
        "questionShapes": shapes,
        "questionShapesTruncated": shapes_truncated,
        "route": route,
        "questionEmitted": route == "question_request",
        "toolUseId": _text(tool_use_id),
    }


def _append_line(line: str) -> None:
    data = line.encode("utf-8")
    max_bytes = max(1, int(MAX_DIAG_BYTES))
    with plugin_state.plugin_state_lock(PLUGIN_ID, name=DIAG_LOCK_NAME, timeout=1.0):
        path = plugin_state.plugin_state_path(PLUGIN_ID, DIAG_FILENAME, create_dir=True)
        backup = plugin_state.plugin_state_path(PLUGIN_ID, DIAG_BACKUP_FILENAME)
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        if size > 0 and size + len(data) > max_bytes:
            try:
                os.replace(path, backup)
            except OSError:
                pass
            try:
                path.unlink()
            except OSError:
                pass
        with open(path, "ab") as handle:
            handle.write(data)


def _record(diag: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    if not isinstance(diag, dict):
        return None
    try:
        line = json.dumps(diag, ensure_ascii=False, separators=(",", ":"), default=str) + "\n"
        _append_line(line)
        return diag
    except Exception:  # noqa: BLE001 - 诊断失败绝不外泄
        return None


def record_can_use_tool(**kwargs: Any) -> Optional[dict[str, Any]]:
    """记录一条 can_use_tool 形状；失败静默返回 None。"""
    try:
        return _record(build_can_use_tool_diag(**kwargs))
    except Exception:  # noqa: BLE001
        return None


def record_interaction_emitted(**kwargs: Any) -> Optional[dict[str, Any]]:
    """记录一条 SSE interaction_request 形状；失败静默返回 None。"""
    try:
        return _record(build_interaction_emitted_diag(**kwargs))
    except Exception:  # noqa: BLE001
        return None


def diag_paths() -> tuple[Any, Any]:
    """返回 (主文件路径, .1 备份路径)（不创建目录）。"""
    return (
        plugin_state.plugin_state_path(PLUGIN_ID, DIAG_FILENAME),
        plugin_state.plugin_state_path(PLUGIN_ID, DIAG_BACKUP_FILENAME),
    )


__all__ = [
    "PLUGIN_ID",
    "DIAG_FILENAME",
    "DIAG_BACKUP_FILENAME",
    "MAX_DIAG_BYTES",
    "build_can_use_tool_diag",
    "build_interaction_emitted_diag",
    "record_can_use_tool",
    "record_interaction_emitted",
    "diag_paths",
]
