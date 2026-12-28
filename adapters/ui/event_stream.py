"""项目数据的只读事件流（SSE）与轻量 watcher（b-1185）。

纯标准库，不引入新依赖；**只读**：不写项目数据、不新增任何写端点。

两路事件来源：

1. **文件系统指纹**：后台守护线程每 :data:`EVENT_WATCH_INTERVAL_SECONDS`（默认 0.25s）
   轻量扫描项目数据目录（``study.toxproj`` / ``experiments/`` / ``plates/`` /
   ``library/`` / ``records/`` / ``analysis/`` / ``runs/`` / ``.toxlocal/task-status/``），
   只看路径 + mtime_ns + size；排除 ``.toxlocal/backups/``、``*.tmp-*``、
   ``.staging-*``、``__pycache__``。指纹变化去抖（默认 0.15s）后广播 ``change``。
   这样 CLI 独立进程写盘也能在亚秒级被观察到。
2. **进程内 design_events**：订阅 :mod:`core.design.events` 的通配主题，UI 自身写请求
   完成后立即广播 ``change``（source=``ui``），并同步刷新该项目的指纹快照避免重复广播。

连接协议（``GET /api/events/stream?path=<项目根>``）：

- 响应头 ``Content-Type: text/event-stream; charset=utf-8``、``Cache-Control: no-store``；
- 连接建立先发 ``retry: 1000`` 与 ``event: hello``（含 ``revision`` / ``ts`` / ``tasks``）；
- 变化推 ``event: change``，data 为 JSON：``{project, revision, ts, areas, source, tasks}``；
- 每 :data:`EVENT_STREAM_HEARTBEAT_SECONDS`（默认 15s）发一行注释心跳 ``: ping``；
- 每个连接一个有界队列（默认 64），满时丢最旧一条保留最新；
- 并发连接上限 :data:`EVENT_STREAM_MAX_CONNECTIONS`（默认 16），超限抛 :class:`StreamLimitError`；
- 断开即退订；:meth:`EventHub.close` 唤醒并清理所有连接，不阻塞关闭。
"""

from __future__ import annotations

import json
import logging
import os
import queue
import socket
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from adapters.storage.task_status import STALE_AFTER_SECONDS, list_task_statuses
from core.design import events as design_events

#: 测试可 monkeypatch 的模块级默认值（EventHub 构造时读取）。
EVENT_WATCH_INTERVAL_SECONDS = 0.25
EVENT_DEBOUNCE_SECONDS = 0.15
EVENT_STREAM_HEARTBEAT_SECONDS = 15.0
EVENT_STREAM_MAX_CONNECTIONS = 16
EVENT_STREAM_QUEUE_MAX = 64

#: 观察区 → 相对项目根的文件 / 目录。
AREA_PATHS: dict[str, tuple[str, ...]] = {
    "tree": ("study.toxproj", "experiments", "plates"),
    "design": ("experiments",),
    "board": ("plates",),
    "library": ("library",),
    "records": ("records",),
    "analysis": ("analysis",),
    "runs": ("runs",),
    "task": (".toxlocal/task-status",),
}
AREA_ORDER: tuple[str, ...] = (
    "tree",
    "design",
    "board",
    "library",
    "records",
    "analysis",
    "runs",
    "task",
)

#: 进程内事件主题 → 变化区。
TOPIC_AREAS: dict[str, tuple[str, ...]] = {
    design_events.DESIGN_CHANGED: ("design", "tree"),
    design_events.REAGENTS_CHANGED: ("library",),
    design_events.COMPOUNDS_CHANGED: ("library",),
    design_events.RECORDS_CHANGED: ("records",),
    design_events.ASSETS_CHANGED: ("tree",),
    design_events.ANALYSIS_COMPLETED: ("analysis",),
    design_events.PROJECT_OPENED: ("tree",),
}

_logger = logging.getLogger("toxlib.event_stream")


class StreamLimitError(RuntimeError):
    """并发事件流连接数已达上限。"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace(
        "+00:00", "Z"
    )


def _canonical_root(root: Path | str) -> str:
    try:
        resolved = Path(root).expanduser().resolve()
    except OSError:
        resolved = Path(root).expanduser()
    return os.path.normcase(str(resolved))


def _excluded(parts: tuple[str, ...], name: str) -> bool:
    if "__pycache__" in parts:
        return True
    if any(part.startswith(".staging-") for part in parts):
        return True
    if ".tmp-" in name or name.startswith(".staging-") or name.endswith(".tmp"):
        return True
    # 只显式排除 .toxlocal/backups（任务状态目录不在排除之列）。
    for index, part in enumerate(parts[:-1]):
        if part == ".toxlocal" and index + 1 < len(parts) and parts[index + 1] == "backups":
            return True
    return False


def _scan_rel(base: Path, root: Path, out: dict[str, list[int]]) -> None:
    try:
        if base.is_file():
            try:
                stat = base.stat()
            except OSError:
                return
            rel = base.relative_to(root).as_posix()
            out[rel] = [stat.st_mtime_ns, stat.st_size]
            return
        if not base.is_dir():
            return
    except OSError:
        return
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [
            name
            for name in dirnames
            if name != "__pycache__" and not name.startswith(".staging-") and name != "backups"
        ]
        directory = Path(dirpath)
        for name in filenames:
            full = directory / name
            try:
                rel_parts = full.relative_to(root).parts
            except ValueError:
                continue
            if _excluded(rel_parts, name):
                continue
            try:
                stat = full.stat()
            except OSError:
                continue
            out[full.relative_to(root).as_posix()] = [stat.st_mtime_ns, stat.st_size]


def scan_project_fingerprint(root: Path | str) -> dict[str, dict[str, list[int]]]:
    """轻量扫描：返回 ``{area: {rel_posix: [mtime_ns, size]}}``；异常不外抛。"""
    base_root = Path(root)
    result: dict[str, dict[str, list[int]]] = {}
    for area in AREA_ORDER:
        files: dict[str, list[int]] = {}
        for rel in AREA_PATHS.get(area, ()):
            _scan_rel(base_root / rel, base_root, files)
        result[area] = files
    return result


#: SSE 响应头（供内置 HTTP 处理器与后续插件路由复用）。
SSE_HEADERS: tuple[tuple[str, str], ...] = (
    ("Content-Type", "text/event-stream; charset=utf-8"),
    ("Cache-Control", "no-store"),
    ("Connection", "close"),
    ("X-Accel-Buffering", "no"),
)


def format_sse(event: str, payload: dict[str, Any]) -> str:
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return f"event: {event}\ndata: {data}\n\n"


def stream_messages(
    hub: "EventHub",
    sub: Subscription,
    *,
    is_gone: Optional[Any] = None,
    heartbeat: Optional[float] = None,
):
    """逐块产出某个订阅的 SSE 字节流（可复用生成器；与 HTTP 实现解耦）。

    - 有消息立即 yield 已编码 UTF-8 字节；
    - 空闲满心跳间隔 yield ``b": ping\n\n"``；
    - 订阅关闭 / hub 关闭 / ``is_gone()`` 为真时结束。
    调用方（内置 ``server.py`` 或后续插件路由）只负责把字节写到自己的连接。
    """
    interval = hub.heartbeat if heartbeat is None else float(heartbeat)
    last_write = time.monotonic()
    while not hub.closed and not sub.closed:
        state, item = sub.get(timeout=0.2)
        if state == "closed":
            break
        if state == "item" and item is not None:
            yield item.encode("utf-8")
            last_write = time.monotonic()
            continue
        if is_gone is not None and is_gone():
            break
        if time.monotonic() - last_write >= interval:
            yield b": ping\n\n"
            last_write = time.monotonic()


class Subscription:
    """一个事件流连接：有界队列 + 关闭信号。"""

    def __init__(self, hub: "EventHub", root: Path, maxsize: int) -> None:
        self.hub = hub
        self.root = root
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
            # 队列满：丢最旧一条，保留最新变化（客户端总是追最新状态）。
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
        """返回 ``(状态, 文本)``：``("item", text)`` / ``("closed", None)`` / ``("timeout", None)``。"""
        if self.closed:
            return "closed", None
        try:
            item = self.queue.get(timeout=timeout)
        except queue.Empty:
            return ("closed", None) if self.closed else ("timeout", None)
        if item is None or self.closed:
            return "closed", None
        return "item", item


class EventHub:
    """事件中心：订阅者注册表 + 文件 watcher 线程 + design_events 桥接。"""

    def __init__(
        self,
        *,
        interval: Optional[float] = None,
        debounce: Optional[float] = None,
        heartbeat: Optional[float] = None,
        max_connections: Optional[int] = None,
        queue_max: Optional[int] = None,
        watch: bool = True,
    ) -> None:
        self.interval = float(
            EVENT_WATCH_INTERVAL_SECONDS if interval is None else interval
        )
        self.debounce = float(EVENT_DEBOUNCE_SECONDS if debounce is None else debounce)
        self.heartbeat = float(
            EVENT_STREAM_HEARTBEAT_SECONDS if heartbeat is None else heartbeat
        )
        self.max_connections = int(
            EVENT_STREAM_MAX_CONNECTIONS if max_connections is None else max_connections
        )
        self.queue_max = int(EVENT_STREAM_QUEUE_MAX if queue_max is None else queue_max)
        self.watch = bool(watch)
        self._lock = threading.RLock()
        self._subs: dict[str, set[Subscription]] = {}
        self._states: dict[str, dict[str, Any]] = {}
        self._revision = 0
        self._stop = threading.Event()
        self._closed = False
        self._started = False
        self._thread: Optional[threading.Thread] = None
        self._design_subscription: Any = None

    # -- 生命周期 ------------------------------------------------------ #
    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def revision(self) -> int:
        with self._lock:
            return self._revision

    def connection_count(self) -> int:
        with self._lock:
            return sum(len(bucket) for bucket in self._subs.values())

    def start(self) -> None:
        with self._lock:
            if self._started or self._closed:
                return
            self._started = True
        try:
            self._design_subscription = design_events.subscribe(
                "*", self._on_design_event, source="event-stream"
            )
        except Exception:  # noqa: BLE001 - 订阅失败不影响 watcher
            self._design_subscription = None
        if self.watch:
            thread = threading.Thread(
                target=self._run, name="toxlib-event-watch", daemon=True
            )
            self._thread = thread
            thread.start()

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._stop.set()
            subscriptions = [
                sub for bucket in self._subs.values() for sub in bucket
            ]
            self._subs.clear()
            self._states.clear()
            subscription = self._design_subscription
            self._design_subscription = None
            thread = self._thread
        if subscription is not None:
            try:
                subscription.dispose()
            except Exception:  # noqa: BLE001
                pass
        for sub in subscriptions:
            try:
                sub.signal_close()
            except Exception:  # noqa: BLE001
                pass
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)

    # -- 订阅 ---------------------------------------------------------- #
    def subscribe(self, root: Path | str) -> Subscription:
        key = _canonical_root(root)
        with self._lock:
            if self._closed:
                raise RuntimeError("事件流已关闭")
            count = sum(len(bucket) for bucket in self._subs.values())
            if count >= self.max_connections:
                raise StreamLimitError(
                    f"事件流并发连接已达上限（{self.max_connections}），请关闭多余页面后重试"
                )
            state = self._states.get(key)
            if state is None:
                resolved = Path(key)
                try:
                    resolved = Path(root).expanduser().resolve()
                except OSError:
                    resolved = Path(root).expanduser()
                try:
                    fingerprint = scan_project_fingerprint(resolved)
                except Exception:  # noqa: BLE001
                    fingerprint = {area: {} for area in AREA_ORDER}
                state = {
                    "root": resolved,
                    "fp": fingerprint,
                    "pending": set(),
                    "deadline": 0.0,
                }
                self._states[key] = state
            resolved_root = state["root"]
            sub = Subscription(self, resolved_root, self.queue_max)
            self._subs.setdefault(key, set()).add(sub)
            revision = self._revision
        if not self._started:
            self.start()
        payload = self._payload(resolved_root, [], "hello", revision=revision)
        sub.push(format_sse("hello", payload))
        return sub

    def unsubscribe(self, sub: Subscription) -> None:
        key = _canonical_root(sub.root)
        with self._lock:
            bucket = self._subs.get(key)
            if bucket is not None:
                bucket.discard(sub)
                if not bucket:
                    self._subs.pop(key, None)
                    self._states.pop(key, None)
        try:
            sub.signal_close()
        except Exception:  # noqa: BLE001
            pass

    # -- 公共快照（插件 / 其它路由可复用） ------------------------------ #
    def snapshot(self, root: Path | str) -> dict[str, Any]:
        """返回当前项目快照 ``{project, revision, ts, areas:[], source:"snapshot", tasks}``。"""
        with self._lock:
            revision = self._revision
        resolved = Path(root).expanduser()
        try:
            resolved = resolved.resolve()
        except OSError:
            pass
        return self._payload(resolved, [], "snapshot", revision=revision)

    # -- 广播 ---------------------------------------------------------- #
    def _payload(
        self,
        root: Path,
        areas: list[str],
        source: str,
        *,
        revision: Optional[int] = None,
    ) -> dict[str, Any]:
        try:
            tasks = list_task_statuses(root)
        except Exception:  # noqa: BLE001
            tasks = []
        return {
            "project": str(root),
            "revision": self._revision if revision is None else int(revision),
            "ts": _now_iso(),
            "areas": list(areas),
            "source": source,
            "tasks": tasks,
            "stale_after_seconds": STALE_AFTER_SECONDS,
        }

    def _broadcast(self, root: Path, areas: list[str], source: str) -> None:
        key = _canonical_root(root)
        with self._lock:
            bucket = self._subs.get(key)
            if not bucket:
                return
            subscriptions = list(bucket)
            self._revision += 1
            revision = self._revision
        payload = self._payload(root, sorted(set(areas)), source, revision=revision)
        text = format_sse("change", payload)
        for sub in subscriptions:
            sub.push(text)

    # -- design_events 桥接 -------------------------------------------- #
    def _on_design_event(self, envelope: dict[str, Any]) -> None:
        try:
            topic = str(envelope.get("topic") or "")
            areas = TOPIC_AREAS.get(topic)
            if not areas:
                return
            payload = envelope.get("payload") or {}
            project = payload.get("project") if isinstance(payload, dict) else None
            if not project:
                return
            key = _canonical_root(str(project))
            with self._lock:
                state = self._states.get(key)
                bucket = self._subs.get(key)
                if state is None or not bucket:
                    return
                root = state["root"]
            self._broadcast(root, list(areas), "ui")
            # 同步刷新指纹，避免 watcher 对同一批写入再广播一次。
            try:
                fingerprint = scan_project_fingerprint(root)
                with self._lock:
                    current = self._states.get(key)
                    if current is not None:
                        current["fp"] = fingerprint
                        current["pending"].difference_update(areas)
            except Exception:  # noqa: BLE001
                pass
        except Exception:  # noqa: BLE001 - 订阅者异常绝不拖垮写请求
            _logger.exception("处理 design_events 转发失败")

    # -- watcher ------------------------------------------------------- #
    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self._tick()
            except Exception:  # noqa: BLE001 - watcher 异常不拖垮服务
                _logger.exception("事件 watcher tick 失败")
            self._stop.wait(self.interval)

    def _tick(self) -> None:
        with self._lock:
            keys = [key for key, bucket in self._subs.items() if bucket]
        if not keys:
            return
        now = time.monotonic()
        for key in keys:
            with self._lock:
                state = self._states.get(key)
                if state is None:
                    continue
                root = state["root"]
            try:
                fingerprint = scan_project_fingerprint(root)
            except Exception:  # noqa: BLE001
                continue
            areas: list[str] = []
            with self._lock:
                state = self._states.get(key)
                if state is None or key not in self._subs:
                    continue
                previous = state["fp"]
                changed = [
                    area
                    for area in AREA_ORDER
                    if fingerprint.get(area) != previous.get(area)
                ]
                if changed:
                    state["fp"] = fingerprint
                    state["pending"].update(changed)
                    state["deadline"] = now + self.debounce
                if state["pending"] and now >= state["deadline"]:
                    areas = sorted(state["pending"])
                    state["pending"] = set()
                    state["deadline"] = 0.0
            if areas:
                self._broadcast(root, areas, "watch")


def client_gone(conn: Any) -> bool:
    """非阻塞判断连接对端是否已关闭（用 select + MSG_PEEK）。"""
    import select

    try:
        readable, _, _ = select.select([conn], [], [], 0)
        if not readable:
            return False
        data = conn.recv(1, socket.MSG_PEEK)
        return data == b""
    except (OSError, ValueError):
        return True


__all__ = [
    "EVENT_WATCH_INTERVAL_SECONDS",
    "EVENT_DEBOUNCE_SECONDS",
    "EVENT_STREAM_HEARTBEAT_SECONDS",
    "EVENT_STREAM_MAX_CONNECTIONS",
    "EVENT_STREAM_QUEUE_MAX",
    "AREA_PATHS",
    "AREA_ORDER",
    "TOPIC_AREAS",
    "StreamLimitError",
    "Subscription",
    "EventHub",
    "scan_project_fingerprint",
    "SSE_HEADERS",
    "format_sse",
    "stream_messages",
    "client_gone",
]
