"""原始仪器文件落盘（b-735 阶段 0）。

把仪器导出的原始文件**保留原文件名**复制进 ``<dest_dir>/``（调用方传
``assets/raw/<实验id>``），算 sha256 并登记 ``study.assets`` 的 AssetRef。

与 :mod:`photos` 的区别：``copy_photo`` 按 ``<sample>-<date>`` 重命名、给记录照片
用；原始仪器文件要能回溯到仪器导出的原名，所以单独实现，**不改 copy_photo**。

本轮只做底座（按字节落盘 + 登记 + 端点）；仪器文件解析（xlsx / JSON 内容）是
阶段 1 的事。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from core.design.objects import AssetRef

from .atomic import sha256_bytes, utc_iso, write_atomic
from .errors import StorageError
from .paths import resolve_inside

#: 原始仪器文件大小上限（b-735）。照片是 20MB；仪器导出的 xlsx / CSV / JSON
#: 通常远小于此，取 64MB 留足大表余量，同时挡住误传的巨型文件。
MAX_RAW_FILE_BYTES = 64 * 1024 * 1024


class RawFileError(StorageError):
    """原始文件不满足输入约束（空文件 / 超限 / 目录 / 符号链接）。"""

    code = "E_USAGE"


def copy_raw_file(
    root: Path | str,
    project: Any,
    *,
    dest_dir: str,
    source_path: Path | str,
    kind: str = "raw_instrument",
    added_at: Optional[str] = None,
    max_bytes: Optional[int] = MAX_RAW_FILE_BYTES,
) -> tuple[AssetRef, bool, bool]:
    """复制一个原始仪器文件并登记 AssetRef。

    返回 ``(asset, copied, asset_added)``：

    - ``asset``：登记进 ``study.assets`` 的 :class:`AssetRef`（``path`` 是项目内
      相对路径，``sha256`` 是实际字节摘要）；
    - ``copied``：本次是否**新写了文件**（同名且同 sha256 → 复用，``False``）；
    - ``asset_added``：``study.assets`` 里是否新增了一条（按 path 去重）。

    规则：保留**原文件名**；同名同 sha 复用；同名不同 sha 加 ``-1`` / ``-2`` 后缀，
    **绝不覆盖**；空文件拒收；``max_bytes=None`` 表示不施加大小限制。
    """
    source = Path(source_path).expanduser()
    if source.is_symlink():
        raise RawFileError(f"不接受符号链接：{source_path}")
    if not source.is_file():
        raise RawFileError(f"源文件不存在或不是普通文件：{source_path}")
    size = source.stat().st_size
    if size == 0:
        raise RawFileError(f"不接受空文件：{source_path}")
    if max_bytes is not None and size > max_bytes:
        raise RawFileError(
            f"原始文件超过大小上限：{size} 字节 > {max_bytes} 字节"
            f"（{max_bytes // (1024 * 1024)}MB）"
        )

    data = source.read_bytes()
    digest = sha256_bytes(data)

    prefix = dest_dir.strip("/")
    stem = Path(source.name).stem
    suffix = Path(source.name).suffix
    rel = f"{prefix}/{source.name}"
    candidate = resolve_inside(root, rel)
    copied = True
    counter = 1
    while candidate.exists():
        if candidate.is_file() and sha256_bytes(candidate.read_bytes()) == digest:
            copied = False  # 同 sha 已有文件：复用，不写
            break
        rel = f"{prefix}/{stem}-{counter}{suffix}"
        candidate = resolve_inside(root, rel)
        counter += 1

    if copied:
        candidate.parent.mkdir(parents=True, exist_ok=True)
        write_atomic(candidate, data)

    rel = candidate.relative_to(Path(root).resolve()).as_posix()
    stamp = added_at or utc_iso()
    assets = list(project.study.assets or [])
    existing = next((item for item in assets if getattr(item, "path", None) == rel), None)
    if existing is not None:
        return existing, copied, False
    asset = AssetRef(path=rel, sha256=digest, kind=kind, added_at=stamp)
    assets.append(asset)
    project.study.assets = assets
    return asset, copied, True


__all__ = [
    "MAX_RAW_FILE_BYTES",
    "RawFileError",
    "copy_raw_file",
]
