"""原子写与备份轮转（12 §2 / §3）。

永不直接截断目标文件：同目录 ``<name>.tmp-<pid>-<4hex>`` → flush + fsync → ``os.replace``。
提供**崩溃安全**（进程 / 系统崩在写的中途，目标仍是旧版本），不保证**掉电持久**：
数据可能还在盘缓存里。darwin 用 ``F_FULLFSYNC`` 尽量把缓存刷到驱动器。
备份：覆盖写之前把旧文件复制到 ``.toxlocal/backups/<相对路径 / 换 __>.<UTCstamp>.bak``，
每个文件保留最新 5 份。
"""

from __future__ import annotations

import hashlib
import os
import secrets
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import json

from adapters.json_safe import json_safe

#: 每个文件保留的备份份数（U5，12 §3）。运行时可被用户设置覆盖（b-386）。
BACKUP_KEEP = 5
#: 临时文件被视为残留的年龄（12 §2）
TMP_MAX_AGE_SECONDS = 24 * 3600

#: 当前进程实际生效的备份份数；``set_backup_keep`` 由 UI 设置层更新。
_default_keep = BACKUP_KEEP


def set_backup_keep(keep: int) -> None:
    """设置进程内的备份份数（1–200）；非法值保持原样。"""
    global _default_keep
    try:
        value = int(keep)
    except (TypeError, ValueError):
        return
    if value > 0:
        _default_keep = value


def utc_stamp(when: datetime | None = None) -> str:
    """``2026-12-03T06-31-05Z``（冒号换连字符，目录名安全）。"""
    moment = when or datetime.now(timezone.utc)
    return moment.strftime("%Y-%m-%dT%H-%M-%SZ")


def utc_stamp_precise(when: datetime | None = None) -> str:
    """备份用时间戳：秒级部分后接 6 位微秒，保证同秒多次保存名字唯一且单调。"""
    moment = when or datetime.now(timezone.utc)
    return f"{utc_stamp(moment)}-{moment.microsecond:06d}"


def utc_iso(when: datetime | None = None) -> str:
    """``2026-12-03T06:31:05Z``（ISO 8601 秒精度 UTC）。"""
    moment = when or datetime.now(timezone.utc)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path | str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _fsync_dir(directory: Path) -> None:
    """POSIX 上 fsync 父目录；Windows 无等价操作 → 跳过（12 §2 第 4 步）。"""
    if os.name == "nt":
        return
    try:
        fd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _fsync_file(fd: int) -> None:
    """把文件数据刷向稳定介质。

    macOS 的 ``fsync`` 只把数据交给驱动器缓存，不等它真正落盘（RocksDB 因此改用
    ``F_FULLFSYNC``）。其它平台保持 ``os.fsync``；darwin 上若拿不到 ``F_FULLFSYNC``
    就退回普通 fsync。
    """
    if sys.platform == "darwin":
        try:
            import fcntl

            fcntl.fcntl(fd, fcntl.F_FULLFSYNC)
            return
        except (ImportError, AttributeError, OSError):
            pass
    os.fsync(fd)


def write_atomic(path: Path | str, data: bytes) -> None:
    """原子写字节；失败删除 tmp、目标保持旧版本（12 §2）。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f"{target.name}.tmp-{os.getpid()}-{secrets.token_hex(2)}")
    try:
        with open(tmp, "wb") as handle:
            handle.write(data)
            handle.flush()
            _fsync_file(handle.fileno())
        os.replace(tmp, target)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    _fsync_dir(target.parent)


def write_json_atomic(path: Path | str, obj: Any) -> None:
    """UTF-8 无 BOM、LF、两空格缩进（08 §1.2）。"""
    text = json.dumps(json_safe(obj), ensure_ascii=False, indent=2) + "\n"
    write_atomic(path, text.encode("utf-8"))


def _backup_name(flat: str, stamp: str) -> str:
    return f"{flat}.{stamp}.bak"


def backup_before_overwrite(
    path: Path | str, root: Path | str, keep: int | None = None
) -> Path | None:
    """把现有目标复制进 ``.toxlocal/backups/``，再裁到最新 ``keep`` 份（12 §3）。

    目标不存在（首次写）→ 不产生备份，返回 ``None``。``keep`` 缺省取进程内
    当前值（UI 设置里的「备份份数」，b-386）。
    """
    target = Path(path)
    if not target.exists():
        return None
    if keep is None:
        keep = _default_keep
    root_path = Path(root)
    rel = target.resolve().relative_to(root_path.resolve()).as_posix()
    flat = rel.replace("/", "__")
    backup_dir = root_path / ".toxlocal" / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)

    stamp = utc_stamp_precise()
    backup = backup_dir / _backup_name(flat, stamp)
    if backup.exists():  # 理论上不会：同微秒内重复写；兜底用纳秒后缀
        backup = backup_dir / f"{flat}.{stamp}-{time.time_ns()}.bak"

    write_atomic(backup, target.read_bytes())
    _prune_backups(backup_dir, flat, keep)
    return backup


def _prune_backups(backup_dir: Path, flat: str, keep: int) -> None:
    items = [
        p
        for p in backup_dir.iterdir()
        if p.is_file() and p.name.startswith(flat + ".") and p.name.endswith(".bak")
    ]
    items.sort(key=lambda p: (p.stat().st_mtime_ns, p.name))
    for old in items[:-keep] if keep > 0 else items:
        try:
            old.unlink()
        except OSError:
            pass


def cleanup_stale_tmp(root: Path | str, max_age: float = TMP_MAX_AGE_SECONDS) -> int:
    """删除 mtime 超过 ``max_age`` 的 ``*.tmp-*``；新鲜的不动（12 §2，P5-3）。"""
    now = time.time()
    removed = 0
    for path in Path(root).rglob("*.tmp-*"):
        try:
            if path.is_file() and now - path.stat().st_mtime > max_age:
                path.unlink()
                removed += 1
        except OSError:
            pass
    return removed


__all__ = [
    "BACKUP_KEEP",
    "TMP_MAX_AGE_SECONDS",
    "set_backup_keep",
    "utc_stamp",
    "utc_stamp_precise",
    "utc_iso",
    "sha256_bytes",
    "sha256_file",
    "write_atomic",
    "write_json_atomic",
    "backup_before_overwrite",
    "cleanup_stale_tmp",
]
