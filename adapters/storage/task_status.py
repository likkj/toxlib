"""跨进程任务状态协议（b-1185）。

CLI 写命令与 UI 服务端耗时操作把「正在运行 / 已完成 / 失败」写到项目内
``.toxlocal/task-status/<task_id>.json``，每个任务一个文件——多进程各写各的
文件，不需要读改写共享状态，也就没有多进程竞争；写入复用
:func:`adapters.storage.dir_manifest.atomic.write_json_atomic`（同目录临时文件 +
fsync + ``os.replace``），读侧永远看到完整文件。

字段（只增不改）：

- ``id`` / ``kind`` / ``label`` / ``status``（``running`` | ``done`` | ``failed``）
- ``step`` / ``current`` / ``total`` / ``message``
- ``source``（``cli`` | ``ui``）/ ``pid`` / ``host``
- ``started_at`` / ``updated_at``（UTC ISO8601，毫秒精度）

**best-effort**：所有写入 / 清理 / 读取错误都吞掉，绝不使主命令失败。任务状态
只落在 ``.toxlocal/task-status/`` 里，不写项目数据文件、不占项目写锁。

**stale 判定**：``status == "running"`` 且同机 pid 已不存在，或 ``updated_at``
超过 :data:`STALE_AFTER_SECONDS`（默认 5 分钟）→ 读侧标 ``stale: true`` 与
``stale_reason``（``pid_gone`` / ``timeout``）。跨机任务无法探 pid，只按超时判。

**旧文件清理**：仅限任务状态目录；超过 :data:`CLEANUP_MAX_AGE_SECONDS`（24 小时）
或超出保留条数 :data:`CLEANUP_KEEP`（最近 50 条）的旧文件在列取时尽力删除。
"""

from __future__ import annotations

import json
import os
import secrets
import socket
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from adapters.storage.dir_manifest.atomic import write_json_atomic

TASK_STATUS_DIRNAME = ".toxlocal/task-status"
STALE_AFTER_SECONDS = 300.0
CLEANUP_MAX_AGE_SECONDS = 24 * 3600.0
CLEANUP_KEEP = 50

VALID_STATUSES = ("running", "done", "failed")

_active_local = threading.local()


# --------------------------------------------------------------------------- #
# 时间 / 路径 / 基础工具
# --------------------------------------------------------------------------- #
def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(moment: Optional[datetime] = None) -> str:
    moment = moment or _now()
    return moment.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace(
        "+00:00", "Z"
    )


def parse_iso(value: Any) -> Optional[datetime]:
    """解析 ISO8601（``Z`` 或带偏移）；非法返回 None。"""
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


def task_status_dir(root: Path | str) -> Path:
    return Path(root) / ".toxlocal" / "task-status"


def new_task_id(kind: str, *, pid: Optional[int] = None) -> str:
    slug = "".join(ch if (ch.isalnum() or ch in "-_") else "-" for ch in str(kind or "task"))
    slug = "-".join(part for part in slug.split("-") if part)[:32] or "task"
    return f"{slug}-{pid if pid is not None else os.getpid()}-{secrets.token_hex(3)}"


def _current_host() -> str:
    try:
        return socket.gethostname()
    except OSError:
        return ""


def is_pid_alive(pid: Any) -> bool:
    """本机 pid 是否还活着（跨平台；异常一律当不存在）。"""
    try:
        value = int(pid)
    except (TypeError, ValueError):
        return False
    if value <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes

            kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            handle = kernel32.OpenProcess(0x1000, False, value)  # QUERY_LIMITED_INFORMATION
            if not handle:
                return False
            try:
                exit_code = ctypes.c_ulong(0)
                ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
                return bool(ok) and int(exit_code.value) == 259  # STILL_ACTIVE
            finally:
                kernel32.CloseHandle(handle)
        except Exception:  # noqa: BLE001 - 探活失败保守当不存在
            return False
    try:
        os.kill(value, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


# --------------------------------------------------------------------------- #
# 写
# --------------------------------------------------------------------------- #
def write_task_status_document(root: Path | str, task_id: str, document: dict[str, Any]) -> bool:
    """原子写一个任务状态文件；失败返回 False（best-effort，不抛）。"""
    name = str(task_id or "").strip()
    if not name or "/" in name or "\\" in name or name.startswith(".") or ".." in name:
        return False
    try:
        target = task_status_dir(root) / f"{name}.json"
        write_json_atomic(target, document)
        return True
    except Exception:  # noqa: BLE001 - best-effort
        return False


class TaskTracker:
    """单个任务的状态文件写入器（start → update → finish / fail）。

    每个方法都是 best-effort：写盘失败只静默跳过，不影响调用方。
    """

    def __init__(
        self,
        root: Path | str,
        *,
        kind: str,
        label: str = "",
        source: str = "cli",
        task_id: Optional[str] = None,
        pid: Optional[int] = None,
        host: Optional[str] = None,
    ) -> None:
        self.root = Path(root)
        self.kind = str(kind or "task")
        self.label = str(label or self.kind)
        self.source = "ui" if source == "ui" else "cli"
        self.id = str(task_id or new_task_id(self.kind, pid=pid))
        self.pid = int(pid if pid is not None else os.getpid())
        self.host = str(host if host is not None else _current_host())
        self.status = "running"
        self.step = ""
        self.current = 0
        self.total = 0
        self.message = ""
        self.started_at = _iso()
        self.updated_at = self.started_at
        self.extra: dict[str, Any] = {}

    def document(self) -> dict[str, Any]:
        doc: dict[str, Any] = {
            "id": self.id,
            "kind": self.kind,
            "label": self.label,
            "status": self.status,
            "step": self.step,
            "current": int(self.current or 0),
            "total": int(self.total or 0),
            "message": self.message,
            "source": self.source,
            "pid": self.pid,
            "host": self.host,
            "started_at": self.started_at,
            "updated_at": self.updated_at,
        }
        if self.extra:
            for key, value in self.extra.items():
                if key not in doc:
                    doc[key] = value
        return doc

    def flush(self) -> bool:
        self.updated_at = _iso()
        return write_task_status_document(self.root, self.id, self.document())

    def start(self) -> "TaskTracker":
        self.status = "running"
        self.flush()
        return self

    def update(
        self,
        *,
        step: Optional[str] = None,
        current: Optional[int] = None,
        total: Optional[int] = None,
        message: Optional[str] = None,
        label: Optional[str] = None,
    ) -> bool:
        if step is not None:
            self.step = str(step)
        if current is not None:
            try:
                self.current = int(current)
            except (TypeError, ValueError):
                pass
        if total is not None:
            try:
                self.total = int(total)
            except (TypeError, ValueError):
                pass
        if message is not None:
            self.message = str(message)
        if label is not None:
            self.label = str(label)
        if self.status != "failed":
            self.status = "running"
        return self.flush()

    def finish(self, status: str = "done", message: Optional[str] = None) -> bool:
        self.status = status if status in VALID_STATUSES else "done"
        if message is not None:
            self.message = str(message)
        return self.flush()

    def fail(self, message: Optional[str] = None) -> bool:
        text = str(message or "")
        if len(text) > 240:
            text = text[:237] + "..."
        return self.finish("failed", text)


# --------------------------------------------------------------------------- #
# 进程内当前任务（CLI 嵌套写会话识别用）
# --------------------------------------------------------------------------- #
def current_tracker() -> Optional[TaskTracker]:
    tracker = getattr(_active_local, "tracker", None)
    return tracker if isinstance(tracker, TaskTracker) else None


def set_current_tracker(tracker: Optional[TaskTracker]) -> None:
    _active_local.tracker = tracker


def update_current_tracker(
    root: Optional[Path | str] = None,
    *,
    step: Optional[str] = None,
    current: Optional[int] = None,
    total: Optional[int] = None,
    message: Optional[str] = None,
) -> bool:
    """更新本进程当前任务（若存在且 root 匹配）；没有任务或写失败返回 False。"""
    tracker = current_tracker()
    if tracker is None:
        return False
    if root is not None:
        try:
            if Path(root).resolve() != tracker.root.resolve():
                return False
        except OSError:
            pass
    return tracker.update(step=step, current=current, total=total, message=message)


# --------------------------------------------------------------------------- #
# 读 / stale / 清理
# --------------------------------------------------------------------------- #
def _read_one(path: Path) -> Optional[dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    task_id = data.get("id")
    if not isinstance(task_id, str) or not task_id.strip():
        return None
    return data


def _task_moment(data: dict[str, Any]) -> Optional[datetime]:
    return parse_iso(data.get("updated_at")) or parse_iso(data.get("started_at"))


def _stale_reason(data: dict[str, Any], now: datetime, host: str) -> str:
    if data.get("status") != "running":
        return ""
    moment = parse_iso(data.get("updated_at")) or parse_iso(data.get("started_at"))
    if moment is None:
        return "timeout"
    age = (now - moment).total_seconds()
    if age > STALE_AFTER_SECONDS:
        return "timeout"
    task_host = str(data.get("host") or "")
    if not task_host or task_host == host:
        if not is_pid_alive(data.get("pid")):
            return "pid_gone"
    return ""


def _enrich(data: dict[str, Any], now: datetime, host: str) -> dict[str, Any]:
    doc = dict(data)
    reason = _stale_reason(data, now, host)
    doc["stale"] = bool(reason)
    doc["stale_reason"] = reason
    return doc


def _cleanup(
    directory: Path,
    *,
    now: datetime,
    max_age: float = CLEANUP_MAX_AGE_SECONDS,
    keep: int = CLEANUP_KEEP,
) -> int:
    """只清理任务状态目录内的 ``*.json``；坏文件按 mtime 计龄。"""
    try:
        entries = [p for p in directory.iterdir() if p.is_file() and p.suffix == ".json"]
    except OSError:
        return 0
    records: list[tuple[float, str, Path]] = []
    for path in entries:
        try:
            stat = path.stat()
        except OSError:
            continue
        data = _read_one(path)
        moment = _task_moment(data) if data is not None else None
        when = moment.timestamp() if moment is not None else stat.st_mtime
        records.append((when, path.name, path))
    records.sort(key=lambda item: (item[0], item[1]), reverse=True)  # 最新在前
    now_ts = now.timestamp()
    removed = 0
    kept: list[tuple[float, str, Path]] = []
    for index, (when, _name, path) in enumerate(records):
        too_old = (now_ts - when) > max_age
        beyond_keep = index >= max(1, int(keep))
        if too_old or beyond_keep:
            try:
                path.unlink()
                removed += 1
                continue
            except OSError:
                pass
        kept.append((when, _name, path))
    return removed


def list_task_statuses(
    root: Path | str,
    *,
    cleanup: bool = True,
    now: Optional[datetime] = None,
) -> list[dict[str, Any]]:
    """列出项目任务状态（按 ``updated_at`` 倒序），附 ``stale`` / ``stale_reason``。

    best-effort：目录不存在 / 文件损坏 / 清理失败都返回空列表或跳过单条。
    """
    try:
        directory = task_status_dir(root)
        if not directory.is_dir():
            return []
        moment = now or _now()
        host = _current_host()
        if cleanup:
            _cleanup(directory, now=moment)
        items: list[dict[str, Any]] = []
        try:
            paths = sorted(p for p in directory.iterdir() if p.is_file() and p.suffix == ".json")
        except OSError:
            return []
        for path in paths:
            if path.name.startswith("."):
                continue
            data = _read_one(path)
            if data is None:
                continue
            items.append(_enrich(data, moment, host))
        items.sort(
            key=lambda item: (
                (parse_iso(item.get("updated_at")) or parse_iso(item.get("started_at")) or _EPOCH),
                str(item.get("id") or ""),
            ),
            reverse=True,
        )
        return items
    except Exception:  # noqa: BLE001 - 读侧 best-effort
        return []


_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


__all__ = [
    "TASK_STATUS_DIRNAME",
    "STALE_AFTER_SECONDS",
    "CLEANUP_MAX_AGE_SECONDS",
    "CLEANUP_KEEP",
    "VALID_STATUSES",
    "TaskTracker",
    "task_status_dir",
    "new_task_id",
    "parse_iso",
    "is_pid_alive",
    "write_task_status_document",
    "list_task_statuses",
    "current_tracker",
    "set_current_tracker",
    "update_current_tracker",
]
