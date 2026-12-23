"""宿主托管的插件视图状态接口（b-1346）。

插件前端用 ``plugin_api.mjs`` 的 :func:`createPluginViewState` 创建句柄，经宿主内建
路由读写本插件自己的视图状态：

    GET  /api/plugin-view-state/<plugin_id>
    POST /api/plugin-view-state/<plugin_id>

状态文件固定在插件状态目录（``adapters/ui/plugin_state.py``，E4）：

    <state_home>/plugin-state/<plugin_id>/view-state.json  （锁：view-state.lock）

文件形状：``{schemaVersion: 1, pluginId, updatedAt, state}``，``state`` 由插件自定
形状、宿主不解释。该文件名与锁名是**宿主托管保留名**，插件自己的 E4 写入不得占用。

- GET 文件缺失 / 损坏（非法 JSON、非对象、schemaVersion / pluginId 不匹配）→
  返回 ``state: null, updatedAt: null``，不 404，不阻断插件启动。
- POST 顶层只允许 ``schemaVersion`` / ``state``；``schemaVersion`` 必须为 1；
  ``state`` 必须是普通 JSON 对象（非数组 / 标量 / null）；compact JSON UTF-8
  ≤ :data:`VIEW_STATE_MAX_BYTES` 字节；嵌套深度 ≤ :data:`VIEW_STATE_MAX_DEPTH`。
- 读写都在 :func:`adapters.ui.plugin_state.plugin_state_lock` 内串行化并原子替换；
  多窗口按后写覆盖（last-write-wins），响应带 ``updatedAt`` 供插件诊断。
- 字节上限 / 请求体上限 / 深度超限 / 未知键 → ``E_SCHEMA_INVALID``（details 带
  ``maxBytes`` / ``bytes`` / ``maxDepth`` / ``unknown`` 等具体原因）。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from adapters.ui import plugin_state
from core.plugins.manifest import PLUGIN_ID_RE

VIEW_STATE_FILENAME = "view-state.json"
VIEW_STATE_LOCK = "view-state.lock"
VIEW_STATE_SCHEMA_VERSION = 1
VIEW_STATE_MAX_BYTES = 32768
VIEW_STATE_MAX_DEPTH = 16
VIEW_STATE_MAX_REQUEST_BYTES = 65536

_ALLOWED_KEYS = ("schemaVersion", "state")


class PluginViewStateError(Exception):
    """可映射到宿主错误码的视图状态校验 / 读写错误。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = str(code)
        self.message = str(message)
        self.details = dict(details or {})


def _checked_plugin_id(plugin_id: Any) -> str:
    value = str(plugin_id or "").strip()
    if not value or len(value) > 64 or not PLUGIN_ID_RE.match(value):
        raise PluginViewStateError(
            "E_USAGE",
            f"非法 plugin_id：{plugin_id!r}（小写字母/数字/_/-，≤64 字符）",
        )
    return value


def view_state_path(plugin_id: str, *, create: bool = False) -> Path:
    """``<state_home>/plugin-state/<plugin_id>/view-state.json`` 路径。"""
    return plugin_state.plugin_state_path(
        _checked_plugin_id(plugin_id), VIEW_STATE_FILENAME, create_dir=create
    )


def _schema_error(message: str, **details: Any) -> None:
    raise PluginViewStateError("E_SCHEMA_INVALID", message, details=details)


def _check_depth(state: dict[str, Any], limit: int) -> None:
    """容器嵌套深度（根 state 对象算第 1 层）；超限抛 E_SCHEMA_INVALID。"""
    stack: list[tuple[Any, int]] = [(state, 1)]
    while stack:
        value, depth = stack.pop()
        if isinstance(value, dict):
            if depth > limit:
                _schema_error(
                    f"state 嵌套过深（上限 {limit} 层）",
                    field="state",
                    maxDepth=limit,
                )
            for item in value.values():
                if isinstance(item, (dict, list)):
                    stack.append((item, depth + 1))
        elif isinstance(value, list):
            if depth > limit:
                _schema_error(
                    f"state 嵌套过深（上限 {limit} 层）",
                    field="state",
                    maxDepth=limit,
                )
            for item in value:
                if isinstance(item, (dict, list)):
                    stack.append((item, depth + 1))


def validate_view_state_payload(payload: Any) -> tuple[dict[str, Any], int]:
    """校验 POST 请求体；返回 ``(state, compact_utf8_bytes)``。"""
    if not isinstance(payload, dict):
        _schema_error("请求体必须是 JSON 对象", reason="payload_not_object")
    unknown = sorted(key for key in payload if key not in _ALLOWED_KEYS)
    if unknown:
        _schema_error(
            "请求体包含未知字段",
            unknown=unknown,
            allowed=list(_ALLOWED_KEYS),
        )
    if "schemaVersion" not in payload:
        _schema_error("缺少 schemaVersion", field="schemaVersion")
    version = payload.get("schemaVersion")
    if type(version) is not int or version != VIEW_STATE_SCHEMA_VERSION:
        _schema_error(
            "schemaVersion 必须为 1",
            field="schemaVersion",
            expected=VIEW_STATE_SCHEMA_VERSION,
        )
    if "state" not in payload:
        _schema_error("缺少 state", field="state")
    state = payload.get("state")
    if not isinstance(state, dict):
        _schema_error(
            "state 必须是普通 JSON 对象（非数组 / 标量 / null）",
            field="state",
        )
    _check_depth(state, VIEW_STATE_MAX_DEPTH)
    try:
        compact = json.dumps(
            state, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        )
    except (TypeError, ValueError) as exc:
        _schema_error(f"state 不是合法 JSON：{exc}", field="state")
    size = len(compact.encode("utf-8"))
    if size > VIEW_STATE_MAX_BYTES:
        _schema_error(
            f"state 超过字节上限（{size} > {VIEW_STATE_MAX_BYTES} 字节）",
            maxBytes=VIEW_STATE_MAX_BYTES,
            bytes=size,
        )
    return state, size


def get_view_state(plugin_id: str) -> dict[str, Any]:
    """读取插件视图状态；文件缺失 / 损坏回落 ``state: null, updatedAt: null``。"""
    pid = _checked_plugin_id(plugin_id)
    document = plugin_state.read_plugin_state_json(
        pid, VIEW_STATE_FILENAME, default=None
    )
    state: Any = None
    updated_at: Any = None
    if (
        isinstance(document, dict)
        and document.get("schemaVersion") == VIEW_STATE_SCHEMA_VERSION
        and document.get("pluginId") == pid
        and isinstance(document.get("state"), dict)
    ):
        state = document["state"]
        raw_updated = document.get("updatedAt")
        updated_at = raw_updated if isinstance(raw_updated, str) else None
    return {
        "schemaVersion": VIEW_STATE_SCHEMA_VERSION,
        "pluginId": pid,
        "updatedAt": updated_at,
        "state": state,
    }


def save_view_state(plugin_id: str, payload: Any) -> dict[str, Any]:
    """校验并原子写入插件视图状态；返回 ``{pluginId, schemaVersion, updatedAt, bytes}``。"""
    pid = _checked_plugin_id(plugin_id)
    state, size = validate_view_state_payload(payload)
    with plugin_state.plugin_state_lock(pid, name=VIEW_STATE_LOCK):
        updated_at = (
            datetime.now(timezone.utc)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z")
        )
        document = {
            "schemaVersion": VIEW_STATE_SCHEMA_VERSION,
            "pluginId": pid,
            "updatedAt": updated_at,
            "state": state,
        }
        plugin_state.write_plugin_state_json(pid, VIEW_STATE_FILENAME, document)
    return {
        "pluginId": pid,
        "schemaVersion": VIEW_STATE_SCHEMA_VERSION,
        "updatedAt": updated_at,
        "bytes": size,
    }


__all__ = [
    "VIEW_STATE_FILENAME",
    "VIEW_STATE_LOCK",
    "VIEW_STATE_SCHEMA_VERSION",
    "VIEW_STATE_MAX_BYTES",
    "VIEW_STATE_MAX_DEPTH",
    "VIEW_STATE_MAX_REQUEST_BYTES",
    "PluginViewStateError",
    "view_state_path",
    "validate_view_state_payload",
    "get_view_state",
    "save_view_state",
]
