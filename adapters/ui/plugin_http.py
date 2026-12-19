"""插件可注册的后端 HTTP / SSE 路由扩展点（b-1187，E1）。

插件后端入口在加载期（``adapters.plugins.manager.load_plugins`` 提供来源上下文）
调用 :func:`register_plugin_route` 声明自己的路由：

    register_plugin_route("GET", "events", handler, stream=True)
    # 挂到：GET /api/plugins/<plugin_id>/events

- 只绑回环地址（服务本身只监听 127.0.0.1）；POST 继承宿主 ``plugin_origin_verdict``
  同源 / 回环 ``Host`` 校验。
- 路由前缀固定 ``/api/plugins/<plugin_id>/``；``path`` 是包内风格相对路径（无前导斜杠、
  不允许 ``..`` / 反斜杠 / 查询串 / 盘符）。``key`` 冲突按插件 id 隔离，不同插件同
  后缀互不影响；同插件内同 ``(method, path)`` 重复注册直接 ``ValueError``。
- 停用 / 未加载的插件不会执行入口，因此不会注册路由（纯插件形态：停用即无端点）。
- 响应：非流式 handler 返回 JSON-able 数据，宿主包成既有 ``{ok,data,error,warnings}``
  信封；流式 handler 只支持 GET，宿主负责 SSE 响应头，handler 用上下文提供的方法
  写字节 / 心跳 / 检查断开。
- GET 继承 ``Cache-Control: no-store``；流式路由继承 ``event_stream`` 的并发上限
  （默认 16）与断开清理；``close_active_streams`` / ``close_event_hub`` 在服务关闭
  时唤醒所有连接，关闭不阻塞。
- 共享的只读事件中心通过 :func:`get_event_hub` 懒创建；停用 live-follow 后没有任何
  subscribe，也就不会启动 watcher 线程。

本模块只做内存注册、校验与插件路由上下文，不承载具体工具逻辑。
"""

from __future__ import annotations

import contextlib
import json
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Iterator, Optional

from adapters.ui import event_stream
from core.design import registry_sources
from core.plugins.manifest import PLUGIN_ID_RE

#: 宿主保留的 POST 尾段（插件生命周期端点），插件路由不得占用。
_RESERVED_TAILS = frozenset({"enable", "disable", "uninstall"})
_PATH_SEGMENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._~-]*$")
_METHODS = ("GET", "POST")


class PluginRouteError(Exception):
    """插件路由可映射到宿主错误码的校验 / 业务错误。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        hint: str = "",
        action: str = "",
        details: Optional[dict[str, Any]] = None,
    ) -> None:
        super().__init__(message)
        self.code = str(code)
        self.message = str(message)
        self.hint = str(hint)
        self.action = str(action)
        self.details = dict(details or {})


class StreamSlotError(RuntimeError):
    """插件流式路由并发达到上限。"""


@dataclass(frozen=True)
class PluginRoute:
    plugin_id: str
    method: str
    path: str
    full_path: str
    handler: Callable[["PluginHttpContext"], Any]
    stream: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "plugin_id": self.plugin_id,
            "method": self.method,
            "path": self.path,
            "full_path": self.full_path,
            "stream": self.stream,
        }


_ROUTES: dict[tuple[str, str], PluginRoute] = {}
_ROUTES_LOCK = threading.RLock()

_EVENT_HUB: Optional[event_stream.EventHub] = None
_EVENT_HUB_LOCK = threading.RLock()

_STREAMS_LOCK = threading.RLock()
_ACTIVE_STREAMS: dict[int, threading.Event] = {}
_STREAM_SEQ = 0
_STREAM_CLOSED = False


# --------------------------------------------------------------------------- #
# 注册 / 查找
# --------------------------------------------------------------------------- #
def _normalize_method(method: Any) -> str:
    value = str(method or "").strip().upper()
    if value not in _METHODS:
        raise ValueError(f"插件路由 method 只支持 {' / '.join(_METHODS)}，收到 {method!r}")
    return value


def _normalize_path(path: Any) -> str:
    raw = str(path or "").strip()
    if not raw or "\\" in raw or "?" in raw or "#" in raw or ":" in raw or "\x00" in raw:
        raise ValueError(f"插件路由 path 非法（不能为空 / 含反斜杠 / ? / # / :）：{path!r}")
    raw = raw.lstrip("/")
    if not raw:
        raise ValueError("插件路由 path 不能为空")
    pure = PurePosixPath(raw)
    parts = [part for part in pure.parts if part not in ("", ".")]
    if not parts or any(part == ".." for part in parts):
        raise ValueError(f"插件路由 path 不能包含 ..：{path!r}")
    if any(not _PATH_SEGMENT_RE.match(part) for part in parts):
        raise ValueError(f"插件路由 path 段只允许字母数字与 . _ ~ -：{path!r}")
    return "/".join(parts)


def current_plugin_id() -> str:
    """当前注册来源的插件 id；不在插件加载上下文时返回空串。"""
    source = registry_sources.current_source()
    if source.source != "plugin" or not source.plugin_id:
        return ""
    return source.plugin_id


def register_plugin_route(
    method: str,
    path: str,
    handler: Callable[["PluginHttpContext"], Any],
    *,
    stream: bool = False,
) -> PluginRoute:
    """注册插件自有路由；只在插件加载期（来源上下文存在）调用。"""
    plugin_id = current_plugin_id()
    if not plugin_id:
        raise RuntimeError(
            "register_plugin_route 只能在插件后端加载期间（来源插件上下文内）调用"
        )
    if not PLUGIN_ID_RE.match(plugin_id) or len(plugin_id) > 64:
        raise ValueError(f"插件 id 非法：{plugin_id!r}")
    method_norm = _normalize_method(method)
    rel = _normalize_path(path)
    if not callable(handler):
        raise ValueError("插件路由 handler 必须可调用")
    if bool(stream) and method_norm != "GET":
        raise ValueError("stream=True 的插件路由只支持 GET（SSE）")
    if method_norm == "POST" and rel.split("/", 1)[0] in _RESERVED_TAILS:
        raise ValueError(f"POST 插件路由不能占用宿主保留尾段：{rel!r}")
    full_path = f"/api/plugins/{plugin_id}/{rel}"
    route = PluginRoute(
        plugin_id=plugin_id,
        method=method_norm,
        path=rel,
        full_path=full_path,
        handler=handler,
        stream=bool(stream),
    )
    with _ROUTES_LOCK:
        key = (method_norm, full_path)
        if key in _ROUTES:
            raise ValueError(
                f"插件路由已注册：{method_norm} {full_path}（同插件同方法同路径不能重复注册）"
            )
        _ROUTES[key] = route
    return route


def find_plugin_route(method: str, path: str) -> Optional[PluginRoute]:
    try:
        return _ROUTES.get((str(method or "").upper(), str(path or "")))
    except Exception:  # noqa: BLE001
        return None


def registered_plugin_routes() -> list[dict[str, Any]]:
    with _ROUTES_LOCK:
        return [
            _ROUTES[key].to_dict() for key in sorted(_ROUTES)
        ]


def reset_plugin_routes() -> None:
    """测试 / 诊断用：清空已注册插件路由（生产不调用）。"""
    with _ROUTES_LOCK:
        _ROUTES.clear()


# --------------------------------------------------------------------------- #
# 请求上下文
# --------------------------------------------------------------------------- #
class PluginHttpContext:
    """交给插件路由 handler 的请求上下文（只读请求数据 + 有限流式写入口）。"""

    def __init__(
        self,
        *,
        plugin_id: str,
        method: str,
        path: str,
        query: Optional[dict[str, list[str]]] = None,
        headers: Optional[dict[str, str]] = None,
        body: bytes = b"",
        params: Optional[dict[str, str]] = None,
    ) -> None:
        self.plugin_id = plugin_id
        self.method = method
        self.path = path
        self.query: dict[str, list[str]] = {
            str(key): list(values) if isinstance(values, (list, tuple)) else [str(values)]
            for key, values in (query or {}).items()
        }
        self.headers: dict[str, str] = {
            str(key).lower(): str(value) for key, value in (headers or {}).items()
        }
        self.body = bytes(body or b"")
        self.params = dict(params or {})
        self.files: list[Any] = []
        self.cookies: list[Any] = []

    def query_first(self, key: str, default: Optional[str] = None) -> Optional[str]:
        values = self.query.get(key)
        return values[0] if values else default

    def flag(self, key: str) -> bool:
        value = (self.query_first(key) or "").strip().lower()
        return value not in ("", "0", "false", "no", "off")

    def json(self) -> dict[str, Any]:
        if not self.body:
            return {}
        try:
            data = json.loads(self.body.decode("utf-8") or "{}")
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise PluginRouteError("E_SCHEMA_INVALID", f"请求体不是合法 JSON：{exc}") from None
        if not isinstance(data, dict):
            raise PluginRouteError("E_SCHEMA_INVALID", "请求体必须是 JSON 对象")
        return data


class PluginStreamContext(PluginHttpContext):
    """流式路由上下文：``write`` / ``heartbeat`` / ``is_closed``。"""

    def __init__(
        self,
        *,
        write: Callable[[bytes], None],
        is_closed: Callable[[], bool],
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._write = write
        self._closed = is_closed
        self.last_write_at = time.monotonic()

    def write(self, chunk: Any) -> None:
        if isinstance(chunk, str):
            data = chunk.encode("utf-8")
        elif isinstance(chunk, (bytes, bytearray)):
            data = bytes(chunk)
        else:
            raise TypeError("插件流式路由只能写 bytes / str")
        if not data:
            return
        self._write(data)
        self.last_write_at = time.monotonic()

    def heartbeat(self) -> None:
        """写一行 SSE 注释心跳（``: ping``）。"""
        self.write(b": ping\n\n")

    def is_closed(self) -> bool:
        """连接是否已断开 / 服务正在关闭（实现方提供）。"""
        try:
            return bool(self._closed())
        except Exception:  # noqa: BLE001
            return True

    @property
    def sse_headers(self) -> tuple[tuple[str, str], ...]:
        return event_stream.SSE_HEADERS


def resolve_project_root(query: Any) -> Path:
    """插件路由共用的项目根校验（与宿主 ``_root`` 同错误码）。

    ``query`` 是 ``dict[str, list[str]]``；返回展开并解析后的项目根。
    """
    values = query.get("path") if isinstance(query, dict) else None
    raw = values[0] if isinstance(values, list) and values else (values if isinstance(values, str) else None)
    if not raw:
        raise PluginRouteError("E_USAGE", "缺少 path 参数（项目根）")
    root = Path(str(raw)).expanduser().resolve()
    if not (root / "study.toxproj").is_file():
        raise PluginRouteError(
            "E_PROJECT_NOT_FOUND",
            f"未在 {root} 找到 study.toxproj",
            hint="用 --project 指向项目根，或先 project init",
        )
    return root


# --------------------------------------------------------------------------- #
# 流式并发上限 / 关闭唤醒
# --------------------------------------------------------------------------- #
@contextlib.contextmanager
def acquire_stream_slot() -> Iterator[threading.Event]:
    """占用一个流式连接名额并返回取消事件；超限抛 :class:`StreamSlotError`。"""
    global _STREAM_SEQ, _STREAM_CLOSED
    with _STREAMS_LOCK:
        if _STREAM_CLOSED:
            raise StreamSlotError("事件流服务已关闭")
        limit = int(getattr(event_stream, "EVENT_STREAM_MAX_CONNECTIONS", 16))
        if len(_ACTIVE_STREAMS) >= max(1, limit):
            raise StreamSlotError(
                f"事件流并发连接已达上限（{limit}），请关闭多余页面后重试"
            )
        _STREAM_SEQ += 1
        token = _STREAM_SEQ
        cancel = threading.Event()
        _ACTIVE_STREAMS[token] = cancel
    try:
        yield cancel
    finally:
        with _STREAMS_LOCK:
            _ACTIVE_STREAMS.pop(token, None)


def active_stream_count() -> int:
    with _STREAMS_LOCK:
        return len(_ACTIVE_STREAMS)


def reopen_streams() -> None:
    """测试 / 新服务启动时允许重新接受流式连接。"""
    global _STREAM_CLOSED
    with _STREAMS_LOCK:
        _STREAM_CLOSED = False


def close_active_streams() -> None:
    """服务关闭时唤醒全部流式连接（不阻塞在写 / 等数据上）。"""
    global _STREAM_CLOSED
    with _STREAMS_LOCK:
        _STREAM_CLOSED = True
        events = list(_ACTIVE_STREAMS.values())
    for cancel in events:
        try:
            cancel.set()
        except Exception:  # noqa: BLE001
            pass


# --------------------------------------------------------------------------- #
# 共享事件中心（live-follow 等插件路由复用）
# --------------------------------------------------------------------------- #
def get_event_hub() -> event_stream.EventHub:
    """取得共享只读事件中心；首次调用时懒创建并启动 watcher 线程。"""
    global _EVENT_HUB
    with _EVENT_HUB_LOCK:
        if _EVENT_HUB is None or _EVENT_HUB.closed:
            hub = event_stream.EventHub()
            hub.start()
            _EVENT_HUB = hub
        return _EVENT_HUB


def current_event_hub() -> Optional[event_stream.EventHub]:
    """当前已创建的共享事件中心（不创建）。"""
    with _EVENT_HUB_LOCK:
        return _EVENT_HUB


def close_event_hub() -> None:
    """关闭共享事件中心（唤醒订阅连接；下次请求可按需重新创建）。"""
    global _EVENT_HUB
    with _EVENT_HUB_LOCK:
        hub = _EVENT_HUB
        _EVENT_HUB = None
    if hub is not None:
        try:
            hub.close()
        except Exception:  # noqa: BLE001
            pass


__all__ = [
    "PluginRouteError",
    "StreamSlotError",
    "PluginRoute",
    "PluginHttpContext",
    "PluginStreamContext",
    "current_plugin_id",
    "register_plugin_route",
    "find_plugin_route",
    "registered_plugin_routes",
    "reset_plugin_routes",
    "resolve_project_root",
    "acquire_stream_slot",
    "active_stream_count",
    "reopen_streams",
    "close_active_streams",
    "get_event_hub",
    "current_event_hub",
    "close_event_hub",
]
