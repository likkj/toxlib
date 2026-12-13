"""照片复制与引用（b-585）：记录照片与 RNA 照片共用的一份实现。

原先 ``adapters/ui/server.py`` 的 ``_rna_photo_copy`` 与 ``adapters/cli/app.py`` 的
``_rna_photo_ref`` 各写一遍同样的：文件名规则、sha256 计算、``assets/`` 落点、
AssetRef 登记、冲突去重。本模块以 server 版为**超集**收口：

- 始终做 sha256 合法性检查（CLI 原先没有）；
- ``write=False`` 的 dry-run 也走同一套冲突去重，因此报出的相对路径与实际写入
  路径一致（CLI 原先不一致）；
- 大小上限与扩展名白名单**由调用方显式传入**：记录照片传严格策略
  （``MAX_PHOTO_BYTES`` / ``PHOTO_SUFFIXES``），RNA 照片传宽松策略
  （都不传 → 保持既有行为，不新增限制）。

错误类型是 :class:`StorageError` / :class:`PhotoError`；调用方自行翻成
``ApiError`` / ``CliError``（错误类型转换不在本模块）。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Iterable, Optional

from core.design.objects import AssetRef

from .atomic import sha256_bytes, write_atomic
from .errors import StorageError
from .paths import resolve_inside

#: 记录照片大小上限（b-585）。照片远小于插件 zip 上传的 64MB。
MAX_PHOTO_BYTES = 20 * 1024 * 1024

#: 记录照片扩展名白名单；照 RNA 文件对话框过滤器（rna.js）。
PHOTO_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".bmp")

_SHA256_RE = re.compile(r"[0-9a-f]{64}")

_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


class PhotoError(StorageError):
    """照片不满足大小 / 扩展名等输入约束。"""

    code = "E_USAGE"


def sniff_photo_suffix(data: bytes) -> Optional[str]:
    """按**文件头**判断图片类型，返回扩展名；不是这几种图片时返回 ``None``。

    字节上传（拖入 / 粘贴）没有可信的源文件名，客户端给的 MIME 也不能信，
    所以扩展名只能从字节本身推。只认 ``PHOTO_SUFFIXES`` 里的四种：

    - PNG：8 字节签名 + 紧跟的 ``IHDR`` 块；
    - JPEG：``FF D8 FF`` 起始标记；
    - WebP：``RIFF....WEBP``；
    - BMP：``BM`` + 保留字段全零（单看 ``BM`` 两个字节太容易误判）。
    """
    if not isinstance(data, (bytes, bytearray)) or not data:
        return None
    head = bytes(data[:16])
    if head.startswith(_PNG_MAGIC):
        return ".png" if bytes(data[12:16]) == b"IHDR" else None
    if head.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if head.startswith(b"RIFF") and bytes(data[8:12]) == b"WEBP":
        return ".webp"
    if head.startswith(b"BM") and len(data) >= 14 and bytes(data[6:10]) == b"\x00\x00\x00\x00":
        return ".bmp"
    return None


def _safe_name(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", value).strip("._") or "sample"


def copy_photo(
    root: Path | str,
    project: Any,
    source: Path | str,
    *,
    dest_dir: str,
    sample_id: str,
    measured_date: str,
    kind: str,
    added_at: str,
    write: bool = True,
    max_bytes: Optional[int] = None,
    allowed_suffixes: Optional[Iterable[str]] = None,
) -> tuple[dict[str, Any], bool]:
    """把 ``source`` 复制进 ``<dest_dir>/`` 并登记 ``study.assets``。

    返回 ``({"path": <项目内相对路径>, "sha256": <摘要>}, asset_added)``。
    ``write=False``（dry-run）不落盘、不改 ``study.assets``，但返回的 ``path``
    与真实写入时**一致**（同样做冲突去重）。

    - ``max_bytes`` / ``allowed_suffixes`` 为 ``None`` 表示不施加该限制；
    - ``kind`` 是 AssetRef 的类型（``record_photo`` / ``rna_photo``）；
    - ``added_at`` 由调用方给（server 用 UTC、CLI 用本地时区，保持既有表示）。
    """
    source_path = Path(source).expanduser()
    if not source_path.is_file():
        raise StorageError(f"照片文件不存在：{source}")

    if max_bytes is not None:
        size = source_path.stat().st_size
        if size > max_bytes:
            raise PhotoError(
                f"照片超过大小上限：{size} 字节 > {max_bytes} 字节（{max_bytes // (1024 * 1024)}MB）"
            )
    data = source_path.read_bytes()
    suffix = source_path.suffix.lower()
    if allowed_suffixes is not None:
        allowed = tuple(str(item).lower() for item in allowed_suffixes)
        if suffix not in allowed:
            raise PhotoError(
                f"照片扩展名不在白名单：{suffix or '(无扩展名)'}；可用：{', '.join(allowed)}"
            )

    digest = sha256_bytes(data)
    if not _SHA256_RE.fullmatch(digest or ""):
        raise StorageError("照片 sha256 计算异常（不是 64 位小写十六进制）")

    safe = _safe_name(str(sample_id))
    base = f"{dest_dir}/{safe}-{measured_date}"
    rel = f"{base}{suffix}"
    candidate = resolve_inside(root, rel)
    counter = 1
    while candidate.is_file() and sha256_bytes(candidate.read_bytes()) != digest:
        rel = f"{base}-{counter}{suffix}"
        candidate = resolve_inside(root, rel)
        counter += 1

    asset_added = False
    if write:
        if not candidate.is_file():
            candidate.parent.mkdir(parents=True, exist_ok=True)
            write_atomic(candidate, data)
        rel = candidate.relative_to(Path(root).resolve()).as_posix()
        assets = list(project.study.assets or [])
        if not any(getattr(item, "path", None) == rel for item in assets):
            assets.append(
                AssetRef(path=rel, sha256=digest, kind=kind, added_at=added_at)
            )
            project.study.assets = assets
            asset_added = True

    return {"path": rel, "sha256": digest}, asset_added


__all__ = [
    "MAX_PHOTO_BYTES",
    "PHOTO_SUFFIXES",
    "PhotoError",
    "copy_photo",
    "sniff_photo_suffix",
]
