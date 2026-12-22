"""下载与校验（agent-panel，1.6.0）。

纯标准库 urllib：

- 显式代理配置（空/None/``direct`` 一律直连；否则 ``ProxyHandler({http, https})``；
  **永不**读取 HTTP_PROXY/HTTPS_PROXY 环境变量或 Windows 注册表/系统代理）；
- 逐块下载到 ``<dest>.part``，失败 / 校验不匹配 / 取消一律删除 ``.part``，成功后
  ``os.replace`` 原子落盘；
- **必须**携带 ``expected_sha256``（Node 包：同源 SHASUMS256 + 代码内 pin）或
  ``expected_integrity``（npm 包：registry 元数据 SRI integrity），两者都缺直接拒绝；
- 多来源按顺序自动回退，错误详情带脱敏后的 attempts。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from redact import redact_text, sanitize_line

USER_AGENT = "toxlib-agent-panel/1.0"
DEFAULT_CHUNK_SIZE = 65536
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_CRLF_RE = re.compile(r"[\x00\r\n]")

# 允许 SRI 的算法（按强度排序）
_INTEGRITY_ORDER = ("sha512", "sha384", "sha256", "sha1")


class DownloadError(Exception):
    """下载失败（稳定错误码 + 脱敏 message/details）。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        details: Optional[dict[str, Any]] = None,
    ) -> None:
        super().__init__(message)
        self.code = str(code)
        self.message = str(message)
        self.details = dict(details or {})


class ChecksumError(DownloadError):
    """下载内容校验不匹配。"""

    def __init__(self, message: str, *, details: Optional[dict[str, Any]] = None) -> None:
        super().__init__("E_CHECKSUM_MISMATCH", message, details=details)


# --------------------------------------------------------------------------- #
# 代理
# --------------------------------------------------------------------------- #
def validate_proxy_url(proxy: str) -> str:
    value = str(proxy or "").strip()
    if not value:
        return ""
    if _CRLF_RE.search(value) or any(ch in value for ch in ('"', "'", "<", ">", "`", "\\")):
        raise DownloadError("E_PROXY_INVALID", "代理地址含非法字符")
    try:
        parts = urllib.parse.urlsplit(value)
        port = parts.port
    except ValueError:
        raise DownloadError("E_PROXY_INVALID", "代理地址不是合法 URL") from None
    if parts.scheme not in ("http", "https"):
        raise DownloadError("E_PROXY_INVALID", "代理地址只支持 http:// 或 https://")
    if not parts.hostname:
        raise DownloadError("E_PROXY_INVALID", "代理地址缺少主机名")
    if port is not None and not (1 <= port <= 65535):
        raise DownloadError("E_PROXY_INVALID", "代理端口非法")
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        raise DownloadError("E_PROXY_INVALID", "代理地址不能带路径、查询串或锚点")
    return value


def resolve_proxy(proxy: Optional[str] = None, env: Optional[dict[str, str]] = None) -> Optional[str]:
    """解析显式代理：``None``/空/``direct`` 一律直连（**不读**环境变量或系统代理）。

    ``env`` 参数仅为兼容旧调用保留，永不参与解析：空 ``proxyUrl`` 时元数据与下载都直连；
    只有调用方显式传入代理 URL 时才返回校验后的代理串。
    """
    del env  # 显式忽略：代理只来自插件设置（显式传入）
    if proxy is None:
        return None
    text = str(proxy).strip()
    if text.lower() in ("", "direct", "none", "off"):
        return None
    return validate_proxy_url(text)


def build_opener(proxy: Optional[str] = None) -> urllib.request.OpenerDirector:
    """显式 ProxyHandler：绝不让 urllib 去读环境变量 / Windows 注册表 / 系统代理。"""
    resolved = resolve_proxy(proxy)
    handlers: list[Any] = []
    if resolved:
        handlers.append(urllib.request.ProxyHandler({"http": resolved, "https": resolved}))
    else:
        handlers.append(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener(*handlers)


def _guarded_url(url: Any) -> str:
    text = str(url or "").strip()
    if not text or _CRLF_RE.search(text):
        raise DownloadError("E_DOWNLOAD_FAILED", "下载地址非法（空或含控制字符）")
    parts = urllib.parse.urlsplit(text)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise DownloadError("E_DOWNLOAD_FAILED", "下载地址只支持 http/https")
    return text


def open_url(
    url: str,
    *,
    proxy: Optional[str] = None,
    timeout: float = 15.0,
    headers: Optional[dict[str, str]] = None,
    opener: Optional[urllib.request.OpenerDirector] = None,
) -> Any:
    """打开下载 URL（调用方负责关闭响应）；网络错误转 DownloadError。"""
    safe_url = _guarded_url(url)
    req_headers = {"User-Agent": USER_AGENT}
    for key, value in (headers or {}).items():
        if isinstance(key, str) and isinstance(value, str) and not _CRLF_RE.search(key) and not _CRLF_RE.search(value):
            req_headers[key] = value
    request = urllib.request.Request(safe_url, headers=req_headers, method="GET")
    try:
        return (opener or build_opener(proxy)).open(request, timeout=max(0.1, float(timeout)))
    except urllib.error.HTTPError as exc:
        raise DownloadError(
            "E_DOWNLOAD_FAILED",
            f"下载失败（HTTP {getattr(exc, 'code', 0)}）",
            details={"status": int(getattr(exc, "code", 0) or 0)},
        ) from None
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise DownloadError(
            "E_DOWNLOAD_FAILED",
            sanitize_line(f"下载连接失败：{exc}", limit=300),
        ) from None


def fetch_bytes(
    url: str,
    *,
    proxy: Optional[str] = None,
    timeout: float = 10.0,
    max_bytes: int = 4 * 1024 * 1024,
) -> bytes:
    """GET 一个小资源（SHASUMS / npm 元数据）；非 2xx 或超限报错。"""
    safe_url = _guarded_url(url)
    request = urllib.request.Request(safe_url, headers={"User-Agent": USER_AGENT}, method="GET")
    try:
        with build_opener(proxy).open(request, timeout=max(0.1, float(timeout))) as resp:
            status = int(getattr(resp, "status", 200) or 200)
            if status < 200 or status >= 300:
                raise DownloadError("E_DOWNLOAD_FAILED", f"请求失败（HTTP {status}）", details={"status": status})
            data = resp.read(max_bytes + 1)
    except DownloadError:
        raise
    except urllib.error.HTTPError as exc:
        raise DownloadError(
            "E_DOWNLOAD_FAILED",
            f"请求失败（HTTP {getattr(exc, 'code', 0)}）",
            details={"status": int(getattr(exc, "code", 0) or 0)},
        ) from None
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise DownloadError(
            "E_DOWNLOAD_FAILED", sanitize_line(f"请求连接失败：{exc}", limit=300)
        ) from None
    if len(data) > max_bytes:
        raise DownloadError("E_DOWNLOAD_FAILED", f"响应超过大小上限（{max_bytes} 字节）")
    return data


# --------------------------------------------------------------------------- #
# 哈希 / integrity
# --------------------------------------------------------------------------- #
def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path, *, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def normalize_sha256(value: Any) -> str:
    text = str(value or "").strip().lower()
    if text.startswith("sha256:"):
        text = text[len("sha256:"):]
    return text


def parse_integrity(integrity: Any) -> list[tuple[str, str]]:
    """解析 npm SRI 串（可空格分隔多条）：返回 [(algo, base64), ...]。"""
    out: list[tuple[str, str]] = []
    if not isinstance(integrity, str) or not integrity.strip():
        return out
    for token in integrity.split():
        if "-" not in token:
            continue
        algo, _, digest = token.partition("-")
        algo = algo.strip().lower()
        if algo not in _INTEGRITY_ORDER or not digest:
            continue
        try:
            base64.b64decode(digest, validate=True)
        except Exception:  # noqa: BLE001
            continue
        out.append((algo, digest))
    return out


def verify_integrity_bytes(data: bytes, integrity: str) -> bool:
    """按 SRI 校验字节；返回是否匹配。无有效条目返回 False。"""
    entries = parse_integrity(integrity)
    if not entries:
        return False
    by_algo: dict[str, list[str]] = {}
    for algo, digest in entries:
        by_algo.setdefault(algo, []).append(digest)
    for algo in _INTEGRITY_ORDER:
        if algo not in by_algo:
            continue
        try:
            computed = base64.b64encode(hashlib.new(algo, data).digest()).decode("ascii")
        except ValueError:
            continue
        return any(hmac.compare_digest(computed, expected) for expected in by_algo[algo])
    return False


def verify_integrity_file(path: Path, integrity: str, *, chunk_size: int = 1024 * 1024) -> bool:
    entries = parse_integrity(integrity)
    if not entries:
        return False
    by_algo: dict[str, list[str]] = {}
    for algo, digest in entries:
        by_algo.setdefault(algo, []).append(digest)
    for algo in _INTEGRITY_ORDER:
        if algo not in by_algo:
            continue
        try:
            hasher = hashlib.new(algo)
        except ValueError:
            continue
        with Path(path).open("rb") as handle:
            while True:
                chunk = handle.read(chunk_size)
                if not chunk:
                    break
                hasher.update(chunk)
        computed = base64.b64encode(hasher.digest()).decode("ascii")
        return any(hmac.compare_digest(computed, expected) for expected in by_algo[algo])
    return False


def verify_sha256_file(path: Path, expected: str) -> None:
    expected_norm = normalize_sha256(expected)
    if not SHA256_RE.match(expected_norm):
        raise ChecksumError("期望的 SHA256 值格式非法")
    actual = sha256_file(path)
    if not hmac.compare_digest(actual, expected_norm):
        raise ChecksumError("下载内容 SHA256 与期望不一致", details={"expected": expected_norm, "actual": actual})


# --------------------------------------------------------------------------- #
# 多源下载（.part → 校验 → os.replace）
# --------------------------------------------------------------------------- #
def _part_path(dest: Path) -> Path:
    return dest.with_name(dest.name + ".part")


def _unlink_quiet(path: Path) -> None:
    try:
        if path.exists():
            path.unlink()
    except OSError:
        pass


def download_with_fallback(
    candidates: Iterable[dict[str, Any]],
    dest: Path | str,
    *,
    expected_sha256: Optional[str] = None,
    expected_integrity: Optional[str] = None,
    proxy: Optional[str] = None,
    cancel_event: Optional[Any] = None,
    progress_cb: Optional[Callable[[int, int], None]] = None,
    timeout: float = 300.0,
    stall_timeout: float = 15.0,
    max_bytes: int = 512 * 1024 * 1024,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
) -> dict[str, Any]:
    """按顺序尝试来源下载并校验；全失败时抛 E_DOWNLOAD_FAILED / E_CHECKSUM_MISMATCH。

    返回 ``{path, sourceId, bytes, sha256, attempts}``。取消抛 ``E_CANCELLED``。
    """
    items = [item for item in candidates if isinstance(item, dict) and item.get("url")]
    if not items:
        raise DownloadError("E_DOWNLOAD_FAILED", "没有可用的下载来源", details={"attempts": []})
    sha_expected = normalize_sha256(expected_sha256) if expected_sha256 else ""
    integrity = str(expected_integrity or "").strip()
    if sha_expected and not SHA256_RE.match(sha_expected):
        raise DownloadError("E_CHECKSUM_REQUIRED", "expected_sha256 格式非法")
    if not sha_expected and not integrity:
        raise DownloadError(
            "E_CHECKSUM_REQUIRED", "下载必须提供 expected_sha256 或 expected_integrity 校验"
        )
    if integrity and not parse_integrity(integrity):
        raise DownloadError("E_CHECKSUM_REQUIRED", "expected_integrity 不是有效 SRI 串")

    target = Path(dest)
    target.parent.mkdir(parents=True, exist_ok=True)
    part = _part_path(target)
    attempts: list[dict[str, Any]] = []
    saw_checksum = False
    proxy_value = resolve_proxy(proxy)
    opener = build_opener(proxy_value)

    for item in items:
        source_id = str(item.get("sourceId") or item.get("id") or item.get("base_url") or "")
        url = str(item.get("url") or "")
        if cancel_event is not None and cancel_event.is_set():
            _unlink_quiet(part)
            raise DownloadError("E_CANCELLED", "下载已取消", details={"attempts": attempts})
        _unlink_quiet(part)
        started = time.monotonic()
        try:
            _guarded_url(url)
            request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT}, method="GET")
            with opener.open(request, timeout=max(0.1, float(stall_timeout))) as resp:
                status = int(getattr(resp, "status", 200) or 200)
                if status < 200 or status >= 300:
                    raise DownloadError("E_DOWNLOAD_FAILED", f"HTTP {status}", details={"status": status})
                total_header = resp.headers.get("Content-Length") if getattr(resp, "headers", None) else None
                try:
                    total = int(total_header) if total_header is not None else 0
                except (TypeError, ValueError):
                    total = 0
                if total > max_bytes:
                    raise DownloadError("E_DOWNLOAD_FAILED", f"文件超过大小上限（{max_bytes} 字节）")
                done = 0
                digest = hashlib.sha256()
                if progress_cb is not None:
                    try:
                        progress_cb(0, total)
                    except Exception:  # noqa: BLE001
                        pass
                with part.open("wb") as handle:
                    while True:
                        if cancel_event is not None and cancel_event.is_set():
                            raise DownloadError("E_CANCELLED", "下载已取消")
                        if time.monotonic() - started > max(1.0, float(timeout)):
                            raise DownloadError("E_DOWNLOAD_FAILED", "下载超时")
                        chunk = resp.read(chunk_size)
                        if not chunk:
                            break
                        done += len(chunk)
                        if done > max_bytes:
                            raise DownloadError("E_DOWNLOAD_FAILED", f"文件超过大小上限（{max_bytes} 字节）")
                        handle.write(chunk)
                        digest.update(chunk)
                        if progress_cb is not None:
                            try:
                                progress_cb(done, total)
                            except Exception:  # noqa: BLE001
                                pass
            actual_sha = digest.hexdigest()
            if sha_expected and not hmac.compare_digest(actual_sha, sha_expected):
                saw_checksum = True
                raise ChecksumError(
                    "下载内容 SHA256 与期望不一致",
                    details={"expected": sha_expected, "actual": actual_sha},
                )
            if integrity and not verify_integrity_file(part, integrity):
                saw_checksum = True
                raise ChecksumError("下载内容 integrity 与期望不一致")
            os.replace(str(part), str(target))
            attempts.append(
                {"sourceId": source_id, "ok": True, "bytes": done, "elapsedMs": int((time.monotonic() - started) * 1000)}
            )
            return {
                "path": str(target),
                "sourceId": source_id,
                "bytes": done,
                "sha256": actual_sha,
                "attempts": list(attempts),
            }
        except DownloadError as exc:
            _unlink_quiet(part)
            if exc.code == "E_CANCELLED":
                attempts.append({"sourceId": source_id, "ok": False, "code": exc.code, "error": "已取消"})
                raise DownloadError("E_CANCELLED", "下载已取消", details={"attempts": attempts}) from None
            if isinstance(exc, ChecksumError):
                saw_checksum = True
            attempts.append(
                {
                    "sourceId": source_id,
                    "ok": False,
                    "code": exc.code,
                    "error": sanitize_line(exc.message, limit=200),
                }
            )
        except urllib.error.HTTPError as exc:
            _unlink_quiet(part)
            attempts.append(
                {
                    "sourceId": source_id,
                    "ok": False,
                    "code": "E_DOWNLOAD_FAILED",
                    "error": f"HTTP {getattr(exc, 'code', 0)}",
                }
            )
        except (urllib.error.URLError, OSError, socket.timeout, ValueError) as exc:
            _unlink_quiet(part)
            attempts.append(
                {
                    "sourceId": source_id,
                    "ok": False,
                    "code": "E_DOWNLOAD_FAILED",
                    "error": sanitize_line(str(exc), limit=200),
                }
            )
    _unlink_quiet(part)
    if saw_checksum:
        raise ChecksumError(
            "所有来源下载内容均未通过校验", details={"attempts": attempts}
        )
    raise DownloadError("E_DOWNLOAD_FAILED", "所有来源均下载失败", details={"attempts": attempts})


__all__ = [
    "DownloadError",
    "ChecksumError",
    "validate_proxy_url",
    "resolve_proxy",
    "build_opener",
    "open_url",
    "fetch_bytes",
    "sha256_bytes",
    "sha256_file",
    "normalize_sha256",
    "parse_integrity",
    "verify_integrity_bytes",
    "verify_integrity_file",
    "verify_sha256_file",
    "download_with_fallback",
]
