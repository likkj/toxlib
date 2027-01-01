"""工作台打开指令通道（b-1611，方案 B：HTTP 端点 + 宿主 SSE ``/api/ui/events``）。

与 :mod:`adapters.ui.event_stream` 的 ``EventHub`` 分开：open-tab 是**指令**，
不按项目根订阅、不是 change 快照，也不与 live-follow 插件共享；只复用它的
SSE 响应头 / :func:`format_sse` / :func:`client_gone`。

线程模型：

- 每个已连接的前端页面（``GET /api/ui/events?token=…&window_id=…``）注册一条
  :class:`UiConnection`（有界队列 + 关闭信号）；连接上限 :data:`UI_EVENT_STREAM_MAX_CONNECTIONS`。
- ``POST /api/ui/open-tab`` 调 :meth:`UiCommandHub.dispatch`：选目标连接
  （``window`` 精确指定；否则仅 1 个连接发它，多连接优先 ui-inspector 的 front
  窗口、取不到用最新连接；0 连接时在 ``wait_ms`` 预算内等新连接）→ 推
  ``event: open-tab`` → 阻塞等前端 ``POST /api/ui/open-tab/ack``（同一预算）。
- 无连接预算内唤醒失败 → ``E_NO_WINDOW``；投递后无 ack → ``E_APPLY_TIMEOUT``
  （复用既有码）；前端 ack 的 error 原样透传。
- :meth:`UiCommandHub.close` 由 ``_UIHTTPServer.shutdown/server_close`` 调用：
  唤醒并结束所有 SSE 线程与等待中的 dispatch，不阻塞关闭。
"""

from __future__ import annotations

import queue
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from adapters.ui import event_stream

#: 测试可 monkeypatch 的模块级默认值（UiCommandHub 构造时读取）。
UI_EVENT_SCHEMA = 1
UI_EVENT_HEARTBEAT_SECONDS = 15.0
UI_EVENT_STREAM_MAX_CONNECTIONS = 16
UI_EVENT_STREAM_QUEUE_MAX = 64
UI_EVENT_DEFAULT_WAIT_MS = 3000
UI_EVENT_MAX_WAIT_MS = 15000
#: ui-inspector 窗口状态 TTL（与 ``plugins/ui-inspector/ui_inspector_state.py`` 同值）。
UI_INSPECTOR_TTL_SECONDS = 15.0


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace(
        "+00:00", "Z"
    )


def _parse_ts(value: Any) -> Optional[float]:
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
    return moment.timestamp()


class UiCommandError(Exception):
    """指令通道的稳定错误（server 层翻成 ``ApiError`` 信封）。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        hint: str = "",
        details: Optional[dict[str, Any]] = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.details = details or {}


class UiConnection:
    """一条前端 SSE 连接：有界队列 + 关闭信号（仿 ``event_stream.Subscription``）。"""

    def __init__(
        self,
        hub: "UiCommandHub",
        conn_id: str,
        window_id: str,
        seq: int,
        connected_at: str,
        maxsize: int,
    ) -> None:
        self.hub = hub
        self.conn_id = conn_id
        self.window_id = window_id
        self.seq = seq
        self.connected_at = connected_at
        self.queue: "queue.Queue[Optional[str]]" = queue.Queue(maxsize=maxsize)
        self.closed = False
        self._lock = threading.Lock()

    def push(self, text: str) -> None:
        with self._lock:
            if self.closed:
                return
            try:
                self.queue.put_nowait(text)
                return
            except queue.Full:
                pass
            # 队列满：丢最旧一条，保留最新指令 / 事件。
            try:
                self.queue.get_nowait()
            except queue.Empty:
                pass
            try:
                self.queue.put_nowait(text)
            except queue.Full:
                pass

    def signal_close(self) -> None:
        with self._lock:
            if self.closed:
                return
            self.closed = True
            try:
                self.queue.put_nowait(None)
            except queue.Full:
                try:
                    self.queue.get_nowait()
                    self.queue.put_nowait(None)
                except (queue.Empty, queue.Full):
                    pass

    def get(self, timeout: float = 0.2) -> tuple[str, Optional[str]]:
        """返回 ``("item", text)`` / ``("closed", None)`` / ``("timeout", None)``。"""
        if self.closed:
            return "closed", None
        try:
            item = self.queue.get(timeout=timeout)
        except queue.Empty:
            return ("closed", None) if self.closed else ("timeout", None)
        if item is None or self.closed:
            return "closed", None
        return "item", item


class UiCommandHub:
    """工作台指令中心：连接表 + 等待连接 / 等待 ack 的阻塞式派发。"""

    def __init__(
        self,
        *,
        heartbeat: Optional[float] = None,
        max_connections: Optional[int] = None,
        queue_max: Optional[int] = None,
    ) -> None:
        self.heartbeat = float(
            UI_EVENT_HEARTBEAT_SECONDS if heartbeat is None else heartbeat
        )
        self.max_connections = int(
            UI_EVENT_STREAM_MAX_CONNECTIONS
            if max_connections is None
            else max_connections
        )
        self.queue_max = int(
            UI_EVENT_STREAM_QUEUE_MAX if queue_max is None else queue_max
        )
        self._cond = threading.Condition(threading.Lock())
        self._conns: dict[str, UiConnection] = {}
        self._pending: dict[str, dict[str, Any]] = {}
        self._seq = 0
        self._closed = False

    @property
    def closed(self) -> bool:
        return self._closed

    def connection_count(self) -> int:
        with self._cond:
            return len(self._conns)

    # -- 连接生命周期 -------------------------------------------------- #
    def register(
        self, window_id: Optional[str] = None, *, project: Optional[str] = None
    ) -> UiConnection:
        """登记一条 SSE 连接并排队 ``retry`` + ``event: hello``；超限抛 StreamLimitError。"""
        wid = str(window_id or "").strip()
        if not wid:
            wid = "win-" + uuid.uuid4().hex[:8]
        with self._cond:
            if self._closed:
                raise UiCommandError("E_NO_WINDOW", "界面服务已关闭")
            if len(self._conns) >= self.max_connections:
                raise event_stream.StreamLimitError(
                    f"界面事件流并发连接已达上限（{self.max_connections}），请关闭多余页面后重试"
                )
            self._seq += 1
            seq = self._seq
            conn_id = f"ui-{seq}-{uuid.uuid4().hex[:6]}"
            connected_at = now_iso()
            conn = UiConnection(
                self, conn_id, wid, seq, connected_at, self.queue_max
            )
            self._conns[conn_id] = conn
            count = len(self._conns)
        conn.push("retry: 1000\n\n")
        conn.push(
            event_stream.format_sse(
                "hello",
                {
                    "schema": 1,
                    "window_id": wid,
                    "project": project,
                    "ts": now_iso(),
                    "connections": count,
                },
            )
        )
        return conn

    def unregister(self, conn: Optional[UiConnection]) -> None:
        if conn is None:
            return
        with self._cond:
            self._conns.pop(conn.conn_id, None)
            self._cond.notify_all()
        try:
            conn.signal_close()
        except Exception:  # noqa: BLE001
            pass

    def list_connections(self) -> list[dict[str, Any]]:
        with self._cond:
            conns = sorted(self._conns.values(), key=lambda item: item.seq)
        return [
            {
                "connection_id": conn.conn_id,
                "window_id": conn.window_id,
                "connected_at": conn.connected_at,
            }
            for conn in conns
        ]

    # -- 派发 ---------------------------------------------------------- #
    def _pick_target_locked(
        self, window: Optional[str], front_window: Optional[str]
    ) -> Optional[UiConnection]:
        conns = list(self._conns.values())
        if not conns:
            return None
        if window:
            matches = [conn for conn in conns if conn.window_id == window]
            return max(matches, key=lambda conn: conn.seq) if matches else None
        if len(conns) == 1:
            return conns[0]
        if front_window:
            matches = [conn for conn in conns if conn.window_id == front_window]
            if matches:
                return max(matches, key=lambda conn: conn.seq)
        return max(conns, key=lambda conn: conn.seq)

    def dispatch(
        self,
        payload: dict[str, Any],
        *,
        window: Optional[str] = None,
        wait_ms: int = UI_EVENT_DEFAULT_WAIT_MS,
        front_window: Optional[str] = None,
    ) -> dict[str, Any]:
        """向目标连接推 ``open-tab`` 并等 ack；返回 ``{command_id, delivered, window_id, elapsed_ms, ack}``。"""
        started = time.monotonic()
        budget_ms = max(0, int(wait_ms))
        deadline = started + budget_ms / 1000.0
        window = str(window).strip() if window else None
        command_id = str(payload.get("command_id") or uuid.uuid4().hex)
        with self._cond:
            while True:
                if self._closed:
                    raise UiCommandError("E_NO_WINDOW", "界面服务已关闭")
                if window:
                    target = self._pick_target_locked(window, None)
                    if target is None:
                        raise UiCommandError(
                            "E_WINDOW_NOT_FOUND",
                            f"没有找到窗口 {window!r} 的事件流连接",
                            hint="确认该窗口已打开并已连接；或省略 --window 发往前台窗口",
                        )
                    break
                target = self._pick_target_locked(None, front_window)
                if target is not None:
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise UiCommandError(
                        "E_NO_WINDOW",
                        "没有发现已连接的 toxlib 工作台窗口",
                        hint="先打开 toxlib 界面并等页面加载完成，然后重试",
                    )
                self._cond.wait(timeout=min(remaining, 0.2))
            event = dict(payload)
            event["command_id"] = command_id
            event.setdefault("ts", now_iso())
            entry: dict[str, Any] = {
                "event": event,
                "window_id": target.window_id,
                "connection_id": target.conn_id,
                "created_at": now_iso(),
                "ack": None,
            }
            self._pending[command_id] = entry
            target.push(event_stream.format_sse("open-tab", event))
            self._cond.notify_all()
        try:
            with self._cond:
                while True:
                    if entry["ack"] is not None:
                        ack = entry["ack"]
                        break
                    if self._closed:
                        raise UiCommandError(
                            "E_NO_WINDOW",
                            "界面服务已关闭，打开指令未完成",
                            details={
                                "command_id": command_id,
                                "window_id": target.window_id,
                            },
                        )
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise UiCommandError(
                            "E_APPLY_TIMEOUT",
                            f"已向窗口 {target.window_id} 发送打开指令，但 {budget_ms}ms 内未收到界面确认",
                            hint="界面可能正忙或页面已断开；稍后重试或检查界面",
                            details={
                                "command_id": command_id,
                                "window_id": target.window_id,
                                "delivered": 1,
                                "wait_ms": budget_ms,
                            },
                        )
                    self._cond.wait(timeout=min(remaining, 0.2))
            elapsed_ms = int(round((time.monotonic() - started) * 1000))
            if ack.get("status") == "ok":
                result = ack.get("result")
                if not isinstance(result, dict):
                    result = {}
                tab = result.get("tab")
                return {
                    "command_id": command_id,
                    "delivered": 1,
                    "window_id": target.window_id,
                    "elapsed_ms": elapsed_ms,
                    "ack": {
                        "status": "ok",
                        "action": str(result.get("action") or "opened"),
                        "tab": tab if isinstance(tab, dict) else None,
                        "switched_project": bool(result.get("switched_project")),
                        "project": result.get("project"),
                    },
                }
            err = ack.get("error")
            if not isinstance(err, dict):
                err = {}
            code = str(err.get("code") or "E_OPEN_FAILED")
            details = err.get("details")
            details = dict(details) if isinstance(details, dict) else {}
            details.setdefault("command_id", command_id)
            details.setdefault("window_id", target.window_id)
            raise UiCommandError(
                code,
                str(err.get("message") or "界面未能打开目标视图"),
                hint=str(err.get("hint") or ""),
                details=details,
            )
        finally:
            with self._cond:
                self._pending.pop(command_id, None)

    def ack(self, payload: dict[str, Any]) -> bool:
        """前端确认：已知且未终结的 command_id 返回 True；未知 / 已终结幂等返回 False。"""
        if not isinstance(payload, dict):
            raise UiCommandError("E_SCHEMA_INVALID", "ack 请求体必须是 JSON 对象")
        command_id = payload.get("command_id")
        if not isinstance(command_id, str) or not command_id.strip():
            raise UiCommandError("E_SCHEMA_INVALID", "缺少 command_id")
        command_id = command_id.strip()
        status = payload.get("status")
        if status not in ("ok", "error"):
            raise UiCommandError("E_SCHEMA_INVALID", "status 必须是 ok 或 error")
        window_id = payload.get("window_id")
        if window_id is not None and not isinstance(window_id, str):
            raise UiCommandError("E_SCHEMA_INVALID", "window_id 必须是字符串")
        result = payload.get("result")
        if result is not None and not isinstance(result, dict):
            raise UiCommandError("E_SCHEMA_INVALID", "result 必须是对象")
        error = payload.get("error")
        if status == "error":
            if (
                not isinstance(error, dict)
                or not isinstance(error.get("code"), str)
                or not error.get("code").strip()
            ):
                raise UiCommandError("E_SCHEMA_INVALID", "status=error 时 error.code 必填")
        elif error is not None and not isinstance(error, dict):
            raise UiCommandError("E_SCHEMA_INVALID", "error 必须是对象")
        with self._cond:
            entry = self._pending.get(command_id)
            if entry is None or entry["ack"] is not None:
                return False
            if window_id and window_id != entry["window_id"]:
                return False
            entry["ack"] = {
                "status": status,
                "result": result or {},
                "error": error or {},
            }
            self._cond.notify_all()
            return True

    def close(self) -> None:
        with self._cond:
            if self._closed:
                return
            self._closed = True
            conns = list(self._conns.values())
            self._conns.clear()
            self._cond.notify_all()
        for conn in conns:
            try:
                conn.signal_close()
            except Exception:  # noqa: BLE001
                pass


def front_window_id() -> Optional[str]:
    """读 ui-inspector 的 ``windows.json`` 取 ``focused && visible`` 的最新窗口 id。

    只读、失败（插件停用 / 文件缺失 / 过期）返回 ``None``，由调用方退回最新连接。
    """
    try:
        from adapters.ui import plugin_state

        raw = plugin_state.read_plugin_state_json(
            "ui-inspector", "windows.json", default=None
        )
        if not isinstance(raw, dict):
            return None
        windows = raw.get("windows")
        if not isinstance(windows, dict):
            return None
        now = time.time()
        candidates: list[tuple[float, str]] = []
        for wid, entry in windows.items():
            if not isinstance(entry, dict):
                continue
            received = _parse_ts(entry.get("received_at"))
            if received is None or now - received > UI_INSPECTOR_TTL_SECONDS:
                continue
            if not (entry.get("focused") and entry.get("visible")):
                continue
            updated = _parse_ts(entry.get("updated_at")) or received
            candidates.append((updated, str(entry.get("window_id") or wid)))
        if not candidates:
            return None
        return max(candidates)[1] or None
    except Exception:  # noqa: BLE001 - 取不到 front 就退回最新连接
        return None


__all__ = [
    "UI_EVENT_HEARTBEAT_SECONDS",
    "UI_EVENT_STREAM_MAX_CONNECTIONS",
    "UI_EVENT_STREAM_QUEUE_MAX",
    "UI_EVENT_DEFAULT_WAIT_MS",
    "UI_EVENT_MAX_WAIT_MS",
    "UiCommandError",
    "UiConnection",
    "UiCommandHub",
    "front_window_id",
    "now_iso",
]
