"""插件状态目录契约（b-1187，E4）。

插件跨请求 / 跨进程共享状态**只落这里**（不是项目目录、不是仓库、也不是插件安装目录）：

    <state_home>/plugin-state/<plugin_id>/

- ``state_home`` 由 :func:`adapters.ui.settings.state_home` 决定（``TOXLIB_UI_HOME``
  优先；测试用临时目录）；不写真实 HOME / 项目数据 / 插件目录。
- 写文件一律经 :func:`write_plugin_state_json`（复用 ``write_json_atomic`` 同目录临时
  文件 + fsync + ``os.replace``），读侧永远看到完整 JSON。
- 路径校验：``plugin_id`` 必须符合 manifest 规则；``filename`` 只允许单层安全文件名
  （拒绝 ``/`` / ``\\`` / ``..`` / 冒号 / 隐藏文件）。
- 清理约定：插件自行在读取 / 上报时清理陈旧条目（如 TTL）；停用 / 卸载插件后其
  状态目录可保留供再次启用读取，也可由用户手工删除；宿主不自动跨插件清理。
  :func:`delete_plugin_state_dir` 只删本插件自己的状态目录（测试 / 显式清理用）。
- 并发（b-1191）：共享状态文件的读-改-写用 :func:`plugin_state_lock` 串行化（同进程
  线程 + 跨进程文件锁，纯标准库；锁文件 ``state.lock`` 留在本插件状态目录）；读写 helper
  对并发替换下的瞬时 OSError 短暂重试，读取失败不再被误判为空文档。
"""

from __future__ import annotations

import contextlib
import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Optional

from adapters.storage.dir_manifest.atomic import write_json_atomic
from core.plugins.manifest import PLUGIN_ID_RE

PLUGIN_STATE_ROOTNAME = "plugin-state"
_FILENAME_RE = None  # 仅用显式检查，避免过宽正则
_IO_RETRIES = 5
_IO_RETRY_DELAY = 0.01
_THREAD_LOCKS: dict[str, threading.Lock] = {}
_THREAD_LOCKS_GUARD = threading.Lock()

try:  # Windows 文件锁（字节范围）
    import msvcrt
except ImportError:  # pragma: no cover - 非 Windows
    msvcrt = None  # type: ignore[assignment]
try:  # POSIX 文件锁
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]


def plugin_state_root() -> Path:
    """所有插件状态目录的根：``<state_home>/plugin-state``。"""
    from adapters.ui import settings as settings_store

    return settings_store.state_home() / PLUGIN_STATE_ROOTNAME


def _check_plugin_id(plugin_id: Any) -> str:
    value = str(plugin_id or "").strip()
    if not value or len(value) > 64 or not PLUGIN_ID_RE.match(value):
        raise ValueError(
            f"非法 plugin_id：{plugin_id!r}（小写字母/数字/_/-，≤64 字符）"
        )
    return value


def _check_filename(filename: Any) -> str:
    value = str(filename or "").strip()
    if (
        not value
        or value != Path(value).name
        or value.startswith(".")
        or "/" in value
        or "\\" in value
        or ".." in value
        or ":" in value
        or "\x00" in value
    ):
        raise ValueError(f"非法插件状态文件名：{filename!r}（只允许单层安全文件名）")
    return value


def plugin_state_dir(plugin_id: str, *, create: bool = False) -> Path:
    """插件状态目录：``<state_home>/plugin-state/<plugin_id>/``。

    ``create=True`` 时才创建目录（``parents=True, exist_ok=True``）；默认只返回路径，
    不产生任何磁盘副作用。
    """
    pid = _check_plugin_id(plugin_id)
    directory = plugin_state_root() / pid
    if create:
        directory.mkdir(parents=True, exist_ok=True)
    return directory


def plugin_state_path(plugin_id: str, filename: str, *, create_dir: bool = False) -> Path:
    """插件状态目录内的单个文件路径（校验文件名）。"""
    directory = plugin_state_dir(plugin_id, create=create_dir)
    return directory / _check_filename(filename)


def write_plugin_state_json(
    plugin_id: str, filename: str, data: Any, *, retries: int = _IO_RETRIES
) -> Path:
    """原子写插件状态 JSON；返回落盘路径（父目录不存在时自动建）。

    并发替换同名目标遇瞬时 ``PermissionError``（Windows）时短暂重试，仍失败向上抛出。
    """
    target = plugin_state_path(plugin_id, filename, create_dir=True)
    attempts = max(1, int(retries))
    for attempt in range(attempts):
        try:
            write_json_atomic(target, data)
            return target
        except PermissionError:
            if attempt + 1 >= attempts:
                raise
            time.sleep(_IO_RETRY_DELAY * (attempt + 1))
    return target  # pragma: no cover


def read_plugin_state_json(
    plugin_id: str, filename: str, default: Any = None, *, retries: int = _IO_RETRIES
) -> Any:
    """读插件状态 JSON；文件不存在 / 损坏时返回 ``default``。

    文件不存在 → ``default``；JSON 损坏 → ``default``。并发替换下的瞬时 ``OSError``
    （如 Windows ``PermissionError``）短暂重试后仍失败则向上抛出，不再静默当作空文档
    （b-1191：避免并发读取把其他窗口状态误判为空而覆盖）。
    """
    target = plugin_state_path(plugin_id, filename)
    attempts = max(1, int(retries))
    text: Optional[str] = None
    for attempt in range(attempts):
        try:
            text = target.read_text(encoding="utf-8")
            break
        except FileNotFoundError:
            return default
        except OSError:
            if attempt + 1 >= attempts:
                raise
            time.sleep(_IO_RETRY_DELAY * (attempt + 1))
    try:
        return json.loads(text) if text is not None else default
    except (ValueError, UnicodeDecodeError):
        return default


def _thread_lock_for(path: Path) -> threading.Lock:
    key = str(path)
    with _THREAD_LOCKS_GUARD:
        lock = _THREAD_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _THREAD_LOCKS[key] = lock
        return lock


def _acquire_os_lock(handle: Any, deadline: float, lock_path: Path) -> None:
    while True:
        try:
            if msvcrt is not None:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            elif fcntl is not None:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except OSError:
            if time.monotonic() >= deadline:
                raise TimeoutError(f"等待插件状态锁超时：{lock_path}")
            time.sleep(0.005)


def _release_os_lock(handle: Any) -> None:
    try:
        if msvcrt is not None:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        elif fcntl is not None:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass


@contextlib.contextmanager
def plugin_state_lock(
    plugin_id: str, *, name: str = "state.lock", timeout: float = 10.0
):
    """插件状态目录内的互斥锁（同进程线程 + 跨进程；纯标准库）。

    用于共享状态文件的读-改-写：块内完成读取、修改、原子写；同进程其他线程经
    ``threading.Lock`` 阻塞，其他进程（CLI / 服务）经 ``state.lock`` 文件锁阻塞。
    """
    lock_path = plugin_state_path(plugin_id, name, create_dir=True)
    thread_lock = _thread_lock_for(lock_path)
    wait = max(0.1, float(timeout))
    if not thread_lock.acquire(timeout=wait):
        raise TimeoutError(f"等待插件状态锁超时：{lock_path}")
    handle = None
    try:
        fd = os.open(
            str(lock_path),
            os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0),
            0o666,
        )
        handle = os.fdopen(fd, "r+b")
        _acquire_os_lock(handle, time.monotonic() + wait, lock_path)
        try:
            yield lock_path
        finally:
            _release_os_lock(handle)
    finally:
        if handle is not None:
            handle.close()
        thread_lock.release()


def delete_plugin_state_dir(plugin_id: str) -> bool:
    """删除某插件自己的状态目录（只限 plugin-state 内；返回是否删了东西）。"""
    import shutil

    directory = plugin_state_dir(plugin_id)
    if not directory.exists():
        return False
    # 防误删：确认目录直接位于 plugin_state_root 下。
    if directory.parent.resolve() != plugin_state_root().resolve():
        raise ValueError("拒绝删除 plugin-state 之外的目录")
    shutil.rmtree(directory)
    return True


__all__ = [
    "PLUGIN_STATE_ROOTNAME",
    "plugin_state_root",
    "plugin_state_dir",
    "plugin_state_path",
    "write_plugin_state_json",
    "read_plugin_state_json",
    "plugin_state_lock",
    "delete_plugin_state_dir",
]
