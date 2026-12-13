"""项目锁（12 §4 / U3）。

``.toxlocal/lock.json``：``pid`` / ``host`` / ``token`` / ``created_at``。
已存在且未 stale → 第二实例只读；stale（同 host 时 pid 不存在，或超过 24 h）→ 自动接管。
"""

from __future__ import annotations

import json
import os
import secrets
import socket
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from core.version import TOOL_VERSION

from .atomic import utc_iso

#: 超过该年龄即视为 stale（12 §4；任务口径 24 h）
STALE_AFTER_SECONDS = 24 * 3600


def local_host() -> str:
    return socket.gethostname()


def lock_path(project_root: Path | str) -> Path:
    return Path(project_root) / ".toxlocal" / "lock.json"


def _parse_time(value: Any) -> Optional[float]:
    if not isinstance(value, str):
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


def _pid_alive(pid: int) -> bool:
    """进程是否还活着。Windows 上不能用 ``os.kill(pid, 0)``（会退化为 TerminateProcess）。"""
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        query_limited = 0x1000
        still_active = 259
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(query_limited, False, int(pid))
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
            return bool(ok) and code.value == still_active
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _safe_unlink(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


class ProjectLock:
    """一个实例的锁句柄。``acquire()`` 成功返回自身，第二实例返回 ``None``。"""

    def __init__(self, project_root: Path | str, tool_version: str = TOOL_VERSION):
        self.root = Path(project_root)
        self.path = lock_path(self.root)
        self.tool_version = tool_version
        self.token: Optional[str] = None
        self.holder: dict[str, Any] = {}
        self.held = False

    # -- 读 -- #
    def read(self) -> Optional[dict[str, Any]]:
        try:
            with open(self.path, encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def is_stale(self, info: Optional[dict[str, Any]] = None) -> bool:
        info = info if info is not None else self.read()
        if info is None:
            # 不可解析：按文件 mtime 判龄，避免把别人正在写的空文件当 stale
            try:
                age = time.time() - self.path.stat().st_mtime
            except OSError:
                return True
            return age > STALE_AFTER_SECONDS
        created = _parse_time(info.get("created_at") or info.get("acquired_at"))
        if created is None:
            try:
                created = self.path.stat().st_mtime
            except OSError:
                return True
        if time.time() - created > STALE_AFTER_SECONDS:
            return True
        if info.get("host") == local_host():
            pid = info.get("pid")
            if not isinstance(pid, int):
                return True
            return not _pid_alive(pid)
        # 跨 host 不承诺（D-12），只按年龄判
        return False

    # -- 获取 / 释放 -- #
    def acquire(self) -> Optional["ProjectLock"]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        current = self.read()
        if current is not None and not self.is_stale(current):
            self.holder = current
            self.held = False
            return None

        for _attempt in range(2):
            try:
                handle = open(self.path, "x", encoding="utf-8")
            except FileExistsError:
                current = self.read()
                if current is not None and not self.is_stale(current):
                    self.holder = current
                    self.held = False
                    return None
                _safe_unlink(self.path)  # stale：删锁重试一次（12 §4）
                continue
            token = secrets.token_hex(4)
            info = {
                "pid": os.getpid(),
                "host": local_host(),
                "token": token,
                "created_at": utc_iso(),
                "tool_version": self.tool_version,
            }
            with handle:
                json.dump(info, handle, ensure_ascii=False)
                handle.flush()
                os.fsync(handle.fileno())
            self.token = token
            self.holder = info
            self.held = True
            return self

        self.holder = self.read() or {}
        self.held = False
        return None

    def release(self) -> None:
        """仅当磁盘 token 与内存一致时删锁（避免删掉别人接管后的锁）。"""
        if not self.held:
            return
        current = self.read()
        if current is not None and current.get("token") == self.token:
            _safe_unlink(self.path)
        self.held = False
        self.token = None

    def __enter__(self) -> Optional["ProjectLock"]:
        return self.acquire()

    def __exit__(self, *_exc: object) -> None:
        self.release()


__all__ = [
    "STALE_AFTER_SECONDS",
    "local_host",
    "lock_path",
    "ProjectLock",
]
