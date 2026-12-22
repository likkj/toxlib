"""下载来源候选与可信校验（agent-panel，1.6.0）。

- Node 5 源：官方 nodejs.org/dist、npmmirror、清华 TUNA、中科大 USTC、华为云；
- npm 4 registry：npmjs、npmmirror、腾讯云、华为云；
- 默认排序官方优先、失败自动回退；支持用户手选（仍保留其余源做回退）；
- ``?target=node|npm`` 的可达性探测（GET 小文件、8s 超时、5 分钟缓存、不写任何用户配置）；
- 双校验：优先取同源 ``SHASUMS256.txt`` 并解析，与代码内 pin（v24.22.3 / v24.18.0）交叉
  比对；SHASUMS 拉不到时回退 pin；npm 包校验 registry 元数据 integrity（并与已知 pin 核对）。
"""

from __future__ import annotations

import json
import time
import urllib.parse
from typing import Any, Iterable, Optional

from downloads import (
    ChecksumError,
    DownloadError,
    fetch_bytes,
    normalize_sha256,
    parse_integrity,
)
from redact import sanitize_line

NODE_TARGET_VERSION = "24.22.3"
NODE_ROLLBACK_VERSION = "24.18.0"
NPM_STANDALONE_VERSION = "11.19.1"
NPM_STANDALONE_PACKAGE = "npm"
DSH_PACKAGE = "@deepseek-ai/dsh"
DSH_PACKAGE_SPEC = "@deepseek-ai/dsh@0.3.0-rc.4"
CLAUDE_PACKAGE = "@anthropic-ai/claude-code"
CODEX_PACKAGE = "@openai/codex"
PROBE_CACHE_TTL_SECONDS = 300.0
PROBE_TIMEOUT_SECONDS = 4.0

NODE_SOURCES: tuple[dict[str, Any], ...] = (
    {
        "id": "nodejs",
        "label": "Node.js 官方",
        "kind": "node_dist",
        "base_url": "https://nodejs.org/dist",
        "is_official": True,
        "trust": "official",
        "checksum": "shasums_sha256",
        "priority": 0,
    },
    {
        "id": "npmmirror",
        "label": "npmmirror",
        "kind": "node_dist",
        "base_url": "https://npmmirror.com/mirrors/node",
        "is_official": False,
        "trust": "mirror",
        "checksum": "shasums_sha256",
        "priority": 1,
    },
    {
        "id": "tuna",
        "label": "清华 TUNA",
        "kind": "node_dist",
        "base_url": "https://mirrors.tuna.tsinghua.edu.cn/nodejs-release",
        "is_official": False,
        "trust": "mirror",
        "checksum": "shasums_sha256",
        "priority": 2,
    },
    {
        "id": "ustc",
        "label": "中科大 USTC",
        "kind": "node_dist",
        "base_url": "https://mirrors.ustc.edu.cn/node",
        "is_official": False,
        "trust": "mirror",
        "checksum": "shasums_sha256",
        "priority": 3,
    },
    {
        "id": "huaweicloud",
        "label": "华为云",
        "kind": "node_dist",
        "base_url": "https://mirrors.huaweicloud.com/nodejs",
        "is_official": False,
        "trust": "mirror",
        "checksum": "shasums_sha256",
        "priority": 4,
    },
)

NPM_SOURCES: tuple[dict[str, Any], ...] = (
    {
        "id": "npmjs",
        "label": "npm 官方",
        "kind": "npm_registry",
        "base_url": "https://registry.npmjs.org",
        "is_official": True,
        "trust": "official",
        "checksum": "npm_integrity",
        "priority": 0,
    },
    {
        "id": "npmmirror",
        "label": "npmmirror",
        "kind": "npm_registry",
        "base_url": "https://registry.npmmirror.com",
        "is_official": False,
        "trust": "mirror",
        "checksum": "npm_integrity",
        "priority": 1,
    },
    {
        "id": "tencent",
        "label": "腾讯云",
        "kind": "npm_registry",
        "base_url": "https://mirrors.cloud.tencent.com/npm",
        "is_official": False,
        "trust": "mirror",
        "checksum": "npm_integrity",
        "priority": 2,
    },
    {
        "id": "huaweicloud",
        "label": "华为云",
        "kind": "npm_registry",
        "base_url": "https://mirrors.huaweicloud.com/repository/npm",
        "is_official": False,
        "trust": "mirror",
        "checksum": "npm_integrity",
        "priority": 3,
    },
)

#: Node v24.22.3 资产 SHA256（b-1231 五源 SHASUMS 一致 + b-1227/b-1230 实下载核对）。
PINNED_SHA256: dict[str, dict[str, str]] = {
    "v24.22.3": {
        "node-v24.22.3-win-x64.zip": "e612af99f626ab415ea225af6bce5c971feb448cb5cae250bb1c3fa50c5f7d9f",
        "node-v24.22.3-x64.msi": "4a1ab5bdec5434bae58efae6c3e5077a011f6f1e76d2b47b7b10af043f7db545",
        "node-v24.22.3-darwin-arm64.tar.gz": "ff6e17d4874b76d272212b908cc020d6e815fba5a6c7eaaa06add725840307fd",
        "node-v24.22.3-win-arm64.zip": "b3cc74a295b39d4f273271e96f58c06dd2b35757ca12abec64c7d0598b434f14",
        "node-v24.22.3-darwin-x64.tar.gz": "977614af0504c81045e7fd85596dbca0e5f951b96681516dadafedcca8c447f7",
        "node-v24.22.3-arm64.msi": "6f36bfd098e103dc221ef9632c470a0879be88096c542d93c8802146d028da77",
    },
    # 回滚用旧版 MSI（b-1231 已核 SHASUMS256）
    "v24.18.0": {
        "node-v24.18.0-x64.msi": "e30cd4ca15529583afe0efc978f1ae3ab3a93c2400c222d0752d17900552ebb3",
    },
}

#: 已知版本的 npm dist.integrity（b-1231 四 registry 一致）。
PINNED_NPM_INTEGRITY: dict[str, str] = {
    "@deepseek-ai/dsh@0.3.0-rc.4": (
        "sha512-oFCpk2UMNSwwVECCq7HIbOD7zwg7z9CXkaDKXhUd00AdsE7fG6WFd4P32AN+qmO+uwvloK5QqHMReu1823p37Q=="
    ),
    "@anthropic-ai/claude-code@2.1.353": (
        "sha512-bBT0iIYSrKzLLmCLj/dDVHGgTuofL7E5jlVm3agjgkTiMK+BXxnlWgHzt17rBNyaGyivaQWBLTGEStTWiYEEtw=="
    ),
    "@openai/codex@0.179.0": (
        "sha512-lLH1ba5CW1xIqlyMLUttVB/zL+TZ+z+2BpBIJ0aczOooIhiNA+XgDpPiG9PMh4XwKAxFBwl5bPeyoiICYVRtgA=="
    ),
}


class SourceError(Exception):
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


# --------------------------------------------------------------------------- #
# 候选来源
# --------------------------------------------------------------------------- #
def raw_sources(target: str) -> list[dict[str, Any]]:
    if target == "node":
        return [dict(item) for item in NODE_SOURCES]
    if target == "npm":
        return [dict(item) for item in NPM_SOURCES]
    raise SourceError("E_SOURCE_INVALID", f"未知来源目标：{target!r}（只支持 node / npm）")


def source_by_id(target: str, source_id: str) -> Optional[dict[str, Any]]:
    for item in raw_sources(target):
        if item["id"] == source_id:
            return item
    return None


def order_sources(
    target: str,
    *,
    source_mode: str = "auto",
    source_id: str = "",
    source_order: Optional[Iterable[str]] = None,
) -> list[dict[str, Any]]:
    """按设置排序：手选 sourceId 最前、用户 sourceOrder、模式、官方优先级；保留全部源做回退。"""
    sources = raw_sources(target)
    by_id = {item["id"]: item for item in sources}
    ordered_ids: list[str] = []

    def push(value: str) -> None:
        if value in by_id and value not in ordered_ids:
            ordered_ids.append(value)

    if source_id:
        if source_id not in by_id:
            raise SourceError("E_SOURCE_INVALID", f"未知来源：{source_id!r}")
        push(source_id)
    for item in source_order or []:
        if item in by_id:
            push(str(item))
    remaining = [item for item in sources if item["id"] not in ordered_ids]
    if source_mode == "mirror":
        remaining.sort(key=lambda item: (bool(item["is_official"]), item["priority"]))
    elif source_mode == "official":
        remaining.sort(key=lambda item: (not bool(item["is_official"]), item["priority"]))
    else:
        remaining.sort(key=lambda item: item["priority"])
    for item in remaining:
        push(item["id"])
    out: list[dict[str, Any]] = []
    for index, sid in enumerate(ordered_ids):
        entry = dict(by_id[sid])
        entry["order"] = index
        out.append(entry)
    return out


# --------------------------------------------------------------------------- #
# 资产命名 / URL
# --------------------------------------------------------------------------- #
def node_asset_for(platform: str, arch: str = "x64", version: str = NODE_TARGET_VERSION) -> dict[str, str]:
    """目标平台主安装资产（MSI / tar.gz / zip）与文件名。"""
    version = str(version).lstrip("v")
    if platform == "win32":
        arch_tag = "arm64" if arch == "arm64" else "x64"
        msi = f"node-v{version}-{arch_tag}.msi"
        zip_name = f"node-v{version}-win-{arch_tag}.zip"
        return {"kind": "msi", "filename": msi, "msi": msi, "zip": zip_name}
    if platform == "darwin":
        arch_tag = "arm64" if arch == "arm64" else "x64"
        name = f"node-v{version}-darwin-{arch_tag}.tar.gz"
        return {"kind": "tar.gz", "filename": name, "archive": name}
    arch_tag = "arm64" if arch == "arm64" else "x64"
    name = f"node-v{version}-linux-{arch_tag}.tar.xz"
    return {"kind": "tar.xz", "filename": name, "archive": name}


def node_version_tag(version: str = NODE_TARGET_VERSION) -> str:
    return "v" + str(version).lstrip("v")


def node_asset_url(source: dict[str, Any], version: str, filename: str) -> str:
    return f"{str(source['base_url']).rstrip('/')}/{node_version_tag(version)}/{filename}"


def node_shasums_url(source: dict[str, Any], version: str) -> str:
    return f"{str(source['base_url']).rstrip('/')}/{node_version_tag(version)}/SHASUMS256.txt"


def npm_package_path(package: str, version: str = "latest") -> str:
    pkg = str(package or "").strip().strip("/")
    if pkg.startswith("@") and "/" in pkg:
        return f"/{pkg}/{version}" if version else f"/{pkg}"
    encoded = urllib.parse.quote(pkg, safe="")
    return f"/{encoded}/{version}" if version else f"/{encoded}"


def npm_metadata_url(source: dict[str, Any] | str, package: str, version: str = "latest") -> str:
    base = source["base_url"] if isinstance(source, dict) else str(source)
    return f"{str(base).rstrip('/')}{npm_package_path(package, version)}"


def node_candidates(
    *,
    platform: str,
    arch: str = "x64",
    version: str = NODE_TARGET_VERSION,
    source_mode: str = "auto",
    source_id: str = "",
    source_order: Optional[Iterable[str]] = None,
) -> list[dict[str, Any]]:
    asset = node_asset_for(platform, arch, version)
    out: list[dict[str, Any]] = []
    for source in order_sources(
        "node", source_mode=source_mode, source_id=source_id, source_order=source_order
    ):
        out.append(
            {
                "sourceId": source["id"],
                "label": source["label"],
                "base_url": source["base_url"],
                "is_official": source["is_official"],
                "trust": source["trust"],
                "checksum": source["checksum"],
                "order": source.get("order", 0),
                "version": str(version).lstrip("v"),
                "filename": asset["filename"],
                "asset": asset,
                "url": node_asset_url(source, version, asset["filename"]),
                "shasums_url": node_shasums_url(source, version),
            }
        )
    return out


def npm_candidates(
    package: str,
    version: str = "latest",
    *,
    source_mode: str = "auto",
    source_id: str = "",
    source_order: Optional[Iterable[str]] = None,
    probe_package: Optional[str] = None,
) -> list[dict[str, Any]]:
    probe_pkg = probe_package or package
    probe_ver = "0.3.0-rc.4" if probe_pkg == DSH_PACKAGE else "latest"
    out: list[dict[str, Any]] = []
    for source in order_sources(
        "npm", source_mode=source_mode, source_id=source_id, source_order=source_order
    ):
        out.append(
            {
                "sourceId": source["id"],
                "label": source["label"],
                "base_url": source["base_url"],
                "is_official": source["is_official"],
                "trust": source["trust"],
                "checksum": source["checksum"],
                "order": source.get("order", 0),
                "package": package,
                "version": version,
                "url": npm_metadata_url(source, package, version),
                "probe_url": npm_metadata_url(source, probe_pkg, probe_ver),
            }
        )
    return out


# --------------------------------------------------------------------------- #
# 可达性探测（小文件 GET + 缓存）
# --------------------------------------------------------------------------- #
_PROBE_CACHE: dict[str, Any] = {}


def clear_probe_cache() -> None:
    _PROBE_CACHE.clear()


def probe_candidates(
    candidates: list[dict[str, Any]],
    *,
    proxy: Optional[str] = None,
    timeout: float = PROBE_TIMEOUT_SECONDS,
    use_cache: bool = True,
) -> list[dict[str, Any]]:
    """对候选逐个 GET 小文件探活；返回带 reachable/latency_ms/error 的新列表。"""
    now = time.time()
    key = json.dumps(
        {
            "urls": [c.get("probe_url") or c.get("shasums_url") or c.get("url") for c in candidates],
            "proxy": bool(proxy),
        },
        sort_keys=True,
    )
    if use_cache and key in _PROBE_CACHE and now - _PROBE_CACHE[key]["at"] < PROBE_CACHE_TTL_SECONDS:
        cached = {item["sourceId"]: item for item in _PROBE_CACHE[key]["items"]}
        out: list[dict[str, Any]] = []
        for cand in candidates:
            item = dict(cand)
            status = cached.get(item.get("sourceId"), {})
            item["reachable"] = status.get("reachable")
            item["latency_ms"] = status.get("latency_ms")
            item["probe_status"] = status.get("probe_status")
            item["probe_error"] = status.get("probe_error", "")
            out.append(item)
        return out
    out = []
    for cand in candidates:
        item = dict(cand)
        probe_url = str(item.get("probe_url") or item.get("shasums_url") or item.get("url") or "")
        started = time.monotonic()
        reachable = False
        probe_status: Optional[int] = None
        error = ""
        try:
            body = fetch_bytes(probe_url, proxy=proxy, timeout=timeout, max_bytes=512 * 1024)
            reachable = bool(body)
            probe_status = 200
            if not reachable:
                error = "探测响应为空"
        except DownloadError as exc:
            error = sanitize_line(exc.message, limit=200)
            status = exc.details.get("status") if isinstance(exc.details, dict) else None
            probe_status = int(status) if isinstance(status, int) else None
            reachable = False
        except Exception as exc:  # noqa: BLE001
            error = sanitize_line(str(exc), limit=200)
        latency = int((time.monotonic() - started) * 1000)
        item.update(
            {
                "reachable": reachable,
                "latency_ms": latency,
                "probe_status": probe_status,
                "probe_error": error,
            }
        )
        out.append(item)
    if use_cache:
        _PROBE_CACHE[key] = {
            "at": now,
            "items": [
                {
                    "sourceId": item.get("sourceId"),
                    "reachable": item.get("reachable"),
                    "latency_ms": item.get("latency_ms"),
                    "probe_status": item.get("probe_status"),
                    "probe_error": item.get("probe_error", ""),
                }
                for item in out
            ],
        }
    return out


# --------------------------------------------------------------------------- #
# SHASUMS / 期望哈希
# --------------------------------------------------------------------------- #
def parse_shasums(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for raw_line in str(text or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        digest, name = parts[0].strip().lower(), parts[1].strip()
        if name.startswith("*"):
            name = name[1:]
        # 只收 64 位十六进制，忽略签名/其它行
        if len(digest) == 64 and all(ch in "0123456789abcdef" for ch in digest):
            out[name] = digest
    return out


def pinned_sha256(version: str, filename: str) -> Optional[str]:
    return PINNED_SHA256.get(node_version_tag(version), {}).get(filename)


def fetch_source_shasum(
    source: dict[str, Any] | str,
    version: str,
    filename: str,
    *,
    proxy: Optional[str] = None,
    timeout: float = 8.0,
) -> Optional[str]:
    base = source["base_url"] if isinstance(source, dict) else str(source)
    url = f"{str(base).rstrip('/')}/{node_version_tag(version)}/SHASUMS256.txt"
    try:
        text = fetch_bytes(url, proxy=proxy, timeout=timeout, max_bytes=512 * 1024).decode(
            "utf-8", "replace"
        )
    except DownloadError:
        return None
    return parse_shasums(text).get(filename)


def expected_sha256_for(
    source: dict[str, Any] | str,
    version: str,
    filename: str,
    *,
    proxy: Optional[str] = None,
    timeout: float = 8.0,
) -> tuple[str, str]:
    """双校验：同源 SHASUMS256.txt 解析 + 内置 pin 交叉比对/回退。

    返回 ``(sha256, origin)``，``origin`` ∈ ``shasums+pinned`` / ``shasums`` / ``pinned``。
    若 SHASUMS 与 pin 不一致抛 ``SourceError("E_CHECKSUM_MISMATCH")``。
    """
    pinned = pinned_sha256(version, filename)
    fetched = fetch_source_shasum(source, version, filename, proxy=proxy, timeout=timeout)
    if fetched and pinned and fetched.lower() != pinned.lower():
        raise SourceError(
            "E_CHECKSUM_MISMATCH",
            f"{filename} 的 SHASUMS256 与内置 pin 不一致（来源不可信）",
        )
    if fetched and pinned:
        return fetched.lower(), "shasums+pinned"
    if fetched:
        return fetched.lower(), "shasums"
    if pinned:
        return pinned.lower(), "pinned"
    raise SourceError("E_CHECKSUM_UNKNOWN", f"无法为 {filename} 取得可信 SHA256（SHASUMS 与 pin 均缺失）")


# --------------------------------------------------------------------------- #
# npm 元数据
# --------------------------------------------------------------------------- #
def fetch_npm_metadata(
    source: dict[str, Any],
    package: str,
    version: str = "latest",
    *,
    proxy: Optional[str] = None,
    timeout: float = 8.0,
) -> dict[str, Any]:
    """从指定 registry 取包元数据并校验 integrity。"""
    url = npm_metadata_url(source, package, version)
    try:
        raw = fetch_bytes(url, proxy=proxy, timeout=timeout, max_bytes=2 * 1024 * 1024)
    except DownloadError as exc:
        raise SourceError(
            "E_DOWNLOAD_FAILED",
            f"获取 {package} 元数据失败：{exc.message}",
            details={"sourceId": source.get("id"), "status": exc.details.get("status")},
        ) from None
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise SourceError("E_DOWNLOAD_FAILED", f"{package} 元数据不是合法 JSON") from None
    if not isinstance(data, dict):
        raise SourceError("E_DOWNLOAD_FAILED", f"{package} 元数据形状非法")
    resolved_version = str(data.get("version") or "").strip()
    dist = data.get("dist")
    if not resolved_version or not isinstance(dist, dict):
        raise SourceError("E_DOWNLOAD_FAILED", f"{package} 元数据缺少 version/dist")
    integrity = str(dist.get("integrity") or "").strip()
    if not integrity or not parse_integrity(integrity):
        raise SourceError("E_CHECKSUM_UNKNOWN", f"{package}@{resolved_version} 缺少有效 integrity")
    pinned_key = f"{package}@{resolved_version}"
    pinned = PINNED_NPM_INTEGRITY.get(pinned_key)
    if pinned and pinned != integrity:
        raise SourceError(
            "E_CHECKSUM_MISMATCH",
            f"{package}@{resolved_version} 的 registry integrity 与内置 pin 不一致",
        )
    tarball = str(dist.get("tarball") or "").strip()
    if not tarball:
        raise SourceError("E_DOWNLOAD_FAILED", f"{package}@{resolved_version} 缺少 tarball 地址")
    if not tarball.startswith("http://") and not tarball.startswith("https://"):
        tarball = f"{str(source['base_url']).rstrip('/')}/{tarball.lstrip('/')}"
    return {
        "package": package,
        "version": resolved_version,
        "sourceId": source.get("id", ""),
        "registry": source.get("base_url", ""),
        "tarball": tarball,
        "integrity": integrity,
        "shasum": str(dist.get("shasum") or ""),
        "pinned_match": bool(pinned and pinned == integrity),
    }


def resolve_npm_metadata(
    package: str,
    version: str = "latest",
    *,
    source_mode: str = "auto",
    source_id: str = "",
    source_order: Optional[Iterable[str]] = None,
    proxy: Optional[str] = None,
    timeout: float = 8.0,
) -> dict[str, Any]:
    """按来源顺序解析 npm 元数据（失败自动回退）；全失败抛 ``E_DOWNLOAD_FAILED``。"""
    candidates = npm_candidates(
        package,
        version,
        source_mode=source_mode,
        source_id=source_id,
        source_order=source_order,
        probe_package=package,
    )
    attempts: list[dict[str, Any]] = []
    for cand in candidates:
        source = {
            "id": cand["sourceId"],
            "base_url": cand["base_url"],
            "label": cand.get("label", ""),
            "is_official": cand.get("is_official", False),
        }
        try:
            meta = fetch_npm_metadata(source, package, version, proxy=proxy, timeout=timeout)
            meta["attempts"] = attempts
            return meta
        except SourceError as exc:
            attempts.append(
                {
                    "sourceId": cand["sourceId"],
                    "ok": False,
                    "code": exc.code,
                    "error": sanitize_line(exc.message, limit=200),
                }
            )
    raise SourceError(
        "E_DOWNLOAD_FAILED",
        f"所有 registry 均无法解析 {package}@{version}",
        details={"attempts": attempts},
    )


__all__ = [
    "NODE_TARGET_VERSION",
    "NODE_ROLLBACK_VERSION",
    "NPM_STANDALONE_VERSION",
    "NPM_STANDALONE_PACKAGE",
    "DSH_PACKAGE",
    "DSH_PACKAGE_SPEC",
    "CLAUDE_PACKAGE",
    "CODEX_PACKAGE",
    "NODE_SOURCES",
    "NPM_SOURCES",
    "PINNED_SHA256",
    "PINNED_NPM_INTEGRITY",
    "SourceError",
    "raw_sources",
    "source_by_id",
    "order_sources",
    "node_asset_for",
    "node_version_tag",
    "node_asset_url",
    "node_shasums_url",
    "npm_package_path",
    "npm_metadata_url",
    "node_candidates",
    "npm_candidates",
    "probe_candidates",
    "clear_probe_cache",
    "parse_shasums",
    "pinned_sha256",
    "fetch_source_shasum",
    "expected_sha256_for",
    "fetch_npm_metadata",
    "resolve_npm_metadata",
]
