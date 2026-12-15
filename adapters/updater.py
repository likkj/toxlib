"""toxlib 更新器（b-663）。

**一份实现，两个入口**：CLI 的 ``toxlib update`` 与主体 app GUI 的「检查更新」
都调用本模块。Swift 安装器不再做更新（只负责首次安装 / doctor / uninstall）。

只用标准库（urllib / hashlib / tarfile / json / shutil / subprocess）；
外部工具 ``uv`` 通过 subprocess 调用（安装器已保证装好）。

版本目录布局（用户拍板，上限一版）::

    <install-dir>/                 # 当前版本（例 ~/toxlib）
    <install-dir>-versions/        # 旧版本（例 ~/toxlib-versions/）
      <旧版本号>/                    # 完整一份（含 .venv）

更新流程（任何一步失败都回滚）::

    查清单 → 下载 → 校验 sha256+size → 清旧版（只留将移入的这一份）
    → 当前 install-dir 整份移到 -versions/<当前版本>
    → 解包新版本到 install-dir → 复制 .python → 重建 venv + 装依赖
    → 写回版本记录

``.python``（python-build-standalone）随旧版一起被移走；新版本目录需要自己的
解释器才能重建 venv，所以从刚移走的备份里复制一份回来（不是软链：软链会在
下一次更新删旧版时断掉）。备份里的 ``.venv`` 不动，供手动切回旧版时使用。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Optional

__all__ = [
    "DEFAULT_SOURCE",
    "UpdateError",
    "app_running",
    "apply_staged",
    "check_update",
    "host_platform",
    "is_newer",
    "join_url",
    "load_update_state",
    "mark_feedback_resolved",
    "maybe_check_and_prefetch",
    "parse_version",
    "prefetch_after_check",
    "prefetch_enabled",
    "prepare_update",
    "proxy_url_from_settings",
    "read_version_at",
    "rebuild_app",
    "record_check_error",
    "record_check_result",
    "resolve_install_dir",
    "run_local_update",
    "run_update",
    "save_update_state",
    "select_asset",
    "should_check_for_update",
    "should_show_badge",
    "update_state_path",
]

#: 与 Swift 安装器的 ``kDefaultSource`` 保持一致。
DEFAULT_SOURCE = "https://github.com/likkj/toxlib/releases/latest/download"
#: b-1026：旧安装器/更新器（≤1.0.x）写进 ``installer.json`` 的历史默认 source。
#: 只精确匹配这两个串（``normalize_source`` 去尾斜杠后相等），单向迁到 DEFAULT_SOURCE；
#: 未知自定义 source 一律保留。b-1040：仓会进公开快照，历史源串不存明文，
#: 改存 ``normalize_source`` 后的 SHA-256 指纹（两条：旧 Tailscale 迁移桥 / 本机回环桥），
#: 精确匹配语义不变。
LEGACY_SOURCE_SHA256 = (
    "c8d3a35a75d46b1b2f302eb1405e0ee2fa6c6ebb5276ebbabda4c05e4b7ae386",
    "40b6ac9b644091f3a7a36e1a85b41a4f7b10658da8c28bc8b5cdedbf3de23c79",
)
MANIFEST_NAME = "versions.json"
MANIFEST_SCHEMA = "toxlib.dist/1"
DEFAULT_INSTALL_DIR = "~/toxlib"
DEFAULT_DATA_DIR = "~/.toxlocal"
DEFAULT_CONFIG_PATH = "~/.toxlib/installer.json"
#: 判断一个目录是不是 toxlib 安装根（与 Windows 薄壳 ``ToxlibLauncher.py`` 同一判据）。
INSTALL_ROOT_MARKER = Path("adapters") / "ui" / "server.py"
PYWEBVIEW_VERSION = "6.2.1"
#: 平台分派（b-925）：只有 Windows 会因某个进程的 CWD 停在目标目录里而拒绝改名；
#: POSIX 允许 rename 被 CWD 占用的目录，所以 chdir 重试只在 Windows 上启用。
IS_WINDOWS = os.name == "nt"
TUNA_PYPI = "https://pypi.tuna.tsinghua.edu.cn/simple"
ALIYUN_PYPI = "https://mirrors.aliyun.com/pypi/simple"

#: 本机更新状态（上次检查、预下载、暂存版本）；放 ``state_home()``，不放安装目录。
UPDATE_STATE_NAME = "update-state.json"
#: 启动检查节流：24 小时内只查一次。
CHECK_INTERVAL_SECONDS = 24 * 60 * 60
#: ``last_check_at`` 比现在晚超过这个量 → 视为时钟回拨 / 手改，按损坏重查。
CHECK_FUTURE_TOLERANCE_SECONDS = 60 * 60
#: 暂存目录后缀：``<install-dir>-staging/<版本>``，准备阶段只碰这里。
STAGING_SUFFIX = "-staging"
#: 反馈 id 形状（``YYYYMMDDTHHMMSSffffffZ``）；同时挡住路径分隔符与 ``..``。
FEEDBACK_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")

_STATE_LOCK = threading.RLock()
#: b-1023 P2：预下载单飞（启动检查 / 手动检查 / 更新 job 之间同一时刻只跑一个）。
_PREFETCH_GUARD = threading.Lock()
_PREFETCH_BUSY = False
#: 同一缓存文件的进程内下载锁（预下载线程 vs 更新 job 线程）；跨进程由 .part 兜底。
_DOWNLOAD_LOCKS: dict[str, threading.Lock] = {}
_DOWNLOAD_LOCKS_GUARD = threading.Lock()

ProgressFn = Callable[[str], None]


class UpdateError(Exception):
    """带稳定错误码的更新失败（CLI 翻 ``CliError``，GUI 翻 ``ApiError``）。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        hint: str = "",
        details: Optional[dict[str, Any]] = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.details = details or {}


# --------------------------------------------------------------------------- #
# 配置与纯函数
# --------------------------------------------------------------------------- #
def _expand(path: str) -> str:
    return os.path.expanduser(path)


def config_path() -> Path:
    """安装器配置位置；``TOXLIB_INSTALLER_CONFIG`` 可覆盖（测试 / 非默认安装）。"""
    return Path(_expand(os.environ.get("TOXLIB_INSTALLER_CONFIG") or DEFAULT_CONFIG_PATH))


def _default_install_dir() -> str:
    """安装根默认值：Windows 用 ``%LOCALAPPDATA%\\toxlib``（批②落位），其余沿用 ``~/toxlib``。"""
    local = os.environ.get("LOCALAPPDATA")
    if os.name == "nt" and local:
        return str(Path(local) / "toxlib")
    return DEFAULT_INSTALL_DIR


def host_platform() -> tuple[str, str]:
    """本机资产平台：Windows → ``windows/x64``；其余保持历史的 ``mac/arm64``。"""
    if os.name == "nt":
        return ("windows", "x64")
    return ("mac", "arm64")


def _install_root_at(path: Path) -> Optional[Path]:
    """``path`` 是 toxlib 安装根（含 marker）就返回解析后的路径，否则 ``None``。"""
    try:
        if (path / INSTALL_ROOT_MARKER).is_file():
            return path.resolve()
    except OSError:
        pass
    return None


def resolve_install_dir(explicit: Optional[str] = None) -> Optional[Path]:
    """解析安装根（用户拍板顺序，b-921）。

    1) 显式入参 → 2) ``TOXLIB_INSTALL_DIR`` → 3) ``TOXLIB_HOME``（marker 校验，
    与薄壳 ``ToxlibLauncher.py`` 的「TOXLIB_HOME 权威」一致；指错就不再往下猜）
    → 4) ``installer.json`` 的 ``install_dir`` → 5) 从 ``sys.prefix`` 自推（venv 内
    运行时 ``Path(sys.prefix).parent``）→ 6) ``%LOCALAPPDATA%\\toxlib``（非 Windows
    回退 ``~/toxlib``）→ 7) 返回 ``None``，由调用方报 ``E_UPDATE_NOT_INSTALLED``。
    """
    if explicit:
        return Path(_expand(str(explicit)))
    env_install = os.environ.get("TOXLIB_INSTALL_DIR")
    if env_install:
        return Path(_expand(env_install))
    env_home = os.environ.get("TOXLIB_HOME")
    if env_home:
        return _install_root_at(Path(_expand(env_home)))
    try:
        raw = json.loads(config_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    config_install = raw.get("install_dir") if isinstance(raw, dict) else None
    if isinstance(config_install, str) and config_install:
        return Path(_expand(config_install))
    derived = _install_root_at(Path(sys.prefix).parent)
    if derived is not None:
        return derived
    local = os.environ.get("LOCALAPPDATA")
    fallback = Path(local) / "toxlib" if local else Path(_expand(DEFAULT_INSTALL_DIR))
    return _install_root_at(fallback)


def load_config() -> dict[str, Any]:
    """读 ``installer.json``，缺字段用默认值；环境变量优先于文件。"""
    config: dict[str, Any] = {
        "source": DEFAULT_SOURCE,
        "install_dir": _default_install_dir(),
        "data_dir": DEFAULT_DATA_DIR,
        "app_dir": "~/Applications",
        "version": None,
        # b-697：Mac 安装器首装时写的安装时间（GUI 拿它当第二时间源）；
        # 更新后的 ``last_applied.applied_at`` 优先于它。
        "installed_at": None,
    }
    path = config_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    if isinstance(raw, dict):
        for key in ("source", "install_dir", "data_dir", "app_dir", "version", "installed_at"):
            value = raw.get(key)
            if isinstance(value, str) and value:
                config[key] = value
    # b-1026：installer.json 里的历史默认 source 单向迁到 DEFAULT_SOURCE；
    # 不写盘（load_config 有只读调用方），显式 TOXLIB_SOURCE 仍在下面覆盖。
    if _is_legacy_source(config.get("source")):
        config["source"] = DEFAULT_SOURCE
    for env_key, config_key in (
        ("TOXLIB_SOURCE", "source"),
        ("TOXLIB_INSTALL_DIR", "install_dir"),
        ("TOXLIB_DATA_DIR", "data_dir"),
    ):
        value = os.environ.get(env_key)
        if value:
            config[config_key] = value
    return config


def normalize_source(source: str) -> str:
    value = (source or "").strip()
    while len(value) > 1 and value.endswith("/"):
        value = value[:-1]
    return value


def _source_sha256(source: str) -> str:
    """``normalize_source`` 后的 UTF-8 SHA-256 指纹。"""
    return hashlib.sha256(normalize_source(source).encode("utf-8")).hexdigest()


def _is_legacy_source(source: Any) -> bool:
    """``source`` 是否精确等于历史默认源（``normalize_source`` 后的 SHA-256 精确匹配）。"""
    return isinstance(source, str) and _source_sha256(source) in LEGACY_SOURCE_SHA256


def join_url(base: str, name: str) -> str:
    """``source`` 与 ``assets[].name`` 拼下载 URL（去掉两侧多余斜杠）。"""
    b = normalize_source(base)
    n = (name or "").lstrip("/")
    return b + "/" + n


def parse_version(text: Optional[str]) -> tuple[int, ...]:
    """把 ``v1.2.3`` / ``1.2.3-beta`` 归一成可比较的数字元组。"""
    if not text:
        return ()
    core = text.strip().lstrip("vV")
    parts = re.split(r"[^0-9]+", core)
    return tuple(int(part) for part in parts if part.isdigit())


def is_newer(latest: Optional[str], current: Optional[str]) -> bool:
    if not latest:
        return False
    if not current:
        return True
    return parse_version(latest) > parse_version(current)


def select_asset(
    assets: list[dict[str, Any]], platform: str = "mac", arch: str = "arm64"
) -> Optional[dict[str, Any]]:
    """优先精确匹配 platform/arch；老清单缺字段时按文件名 ``-mac-arm64`` 兜底。"""
    for asset in assets:
        if (
            str(asset.get("platform") or "").lower() == platform.lower()
            and str(asset.get("arch") or "").lower() == arch.lower()
        ):
            return asset
    token = f"-{platform}-{arch}".lower()
    for asset in assets:
        if token in str(asset.get("name") or "").lower():
            return asset
    return None


def read_version_at(install_dir: Path | str) -> Optional[str]:
    """从**磁盘上这份代码**读版本号（不是运行中的模块）。

    安装目录里的 ``core/version.py`` 是版本真源；读不到返回 ``None``。
    """
    source = Path(_expand(str(install_dir))) / "core" / "version.py"
    try:
        text = source.read_text(encoding="utf-8")
    except OSError:
        return None
    match = re.search(
        r"^\s*TOOL_VERSION_NUMBER\s*=\s*[\"']([^\"']+)[\"']", text, re.MULTILINE
    )
    return match.group(1) if match else None


def _parse_manifest(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise UpdateError("E_UPDATE_MANIFEST", "versions.json 不是 JSON 对象")
    version = raw.get("version")
    assets = raw.get("assets")
    if not isinstance(version, str) or not version:
        raise UpdateError("E_UPDATE_MANIFEST", "versions.json 缺 version")
    if not isinstance(assets, list) or not assets:
        raise UpdateError("E_UPDATE_MANIFEST", "versions.json 的 assets 为空")
    parsed_assets = [
        item for item in assets if isinstance(item, dict) and item.get("name")
    ]
    if not parsed_assets:
        raise UpdateError("E_UPDATE_MANIFEST", "versions.json 没有可用的资产条目")
    # b-712：老版本包 / 老清单没有这个字段 —— 缺了就按空列表处理，绝不报错。
    raw_resolved = raw.get("resolved_feedback_ids")
    resolved_ids: list[str] = []
    if isinstance(raw_resolved, list):
        for item in raw_resolved:
            value = item.strip() if isinstance(item, str) else ""
            if value and value not in resolved_ids:
                resolved_ids.append(value)
    return {
        "schema": raw.get("schema") or "",
        "version": version,
        "tag_name": raw.get("tag_name") or f"v{version}",
        "notes": raw.get("notes") or raw.get("body") or "",
        "published_at": raw.get("published_at") or "",
        "assets": parsed_assets,
        "resolved_feedback_ids": resolved_ids,
    }


# --------------------------------------------------------------------------- #
# 网络（b-1065：设置页代理设置统一在 _open_url 注入）
# --------------------------------------------------------------------------- #
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
_LOCAL_LOOPBACK = "127.0.0.1"


def network_settings() -> dict[str, Any]:
    """读 settings.json 的 ``network`` 节（读不到按空对象，走默认行为）。"""
    try:
        from adapters.ui.settings import load_settings

        value = load_settings()["settings"].get("network")
    except Exception:  # noqa: BLE001 - 读不到设置不能阻断更新
        return {}
    return value if isinstance(value, dict) else {}


def proxy_url_from_settings(settings: Optional[dict[str, Any]] = None) -> Optional[str]:
    """把 ``network`` 设置翻成代理 URL；关闭 / 非法配置返回 ``None``（沿用原行为）。"""
    net = settings if isinstance(settings, dict) else network_settings()
    mode = str(net.get("mode") or "off").strip().lower()
    if mode == "off":
        return None
    if mode == "port":
        try:
            port = int(net.get("port"))
        except (TypeError, ValueError):
            return None
        if not 1 <= port <= 65535:
            return None
        # 用 f-string 拼端口，避免源码里出现完整的回环端口字面量。
        return f"http://{_LOCAL_LOOPBACK}:{port}"
    if mode == "custom":
        raw = str(net.get("url") or "").strip()
        if not raw:
            return None
        try:
            parts = urllib.parse.urlsplit(raw)
            scheme = parts.scheme.lower()
            _ = parts.port
        except ValueError:
            return None
        if scheme not in ("http", "https") or not parts.hostname:
            return None
        hostport = parts.netloc.rsplit("@", 1)[-1]
        username = str(net.get("username") or "")
        password = str(net.get("password") or "")
        if username or password:
            creds = (
                f"{urllib.parse.quote(username, safe='')}:"
                f"{urllib.parse.quote(password, safe='')}@"
            )
            hostport = creds + hostport
        return f"{scheme}://{hostport}"
    return None


def _redact_proxy(proxy: str) -> str:
    """代理地址去掉用户名密码后的安全形式（进错误 details / 日志用）。"""
    try:
        parts = urllib.parse.urlsplit(proxy)
        host = parts.hostname or ""
        port = f":{parts.port}" if parts.port else ""
        return f"{parts.scheme}://{host}{port}"
    except ValueError:
        return "<proxy>"


def _redact_text(text: str, proxy: Optional[str]) -> str:
    value = str(text or "")
    if not proxy or not value:
        return value
    value = value.replace(proxy, _redact_proxy(proxy))
    try:
        parts = urllib.parse.urlsplit(proxy)
    except ValueError:
        return value
    for secret in (parts.password, parts.username):
        if secret:
            value = value.replace(secret, "***")
            value = value.replace(urllib.parse.unquote(secret), "***")
    return value


def _is_local_host(host: Optional[str]) -> bool:
    return (host or "").strip().lower() in _LOCAL_HOSTS


def _open_url(url: str, timeout: float):
    """所有出站 HTTP(S) 的统一入口；激活设置页代理时走 ProxyHandler。

    - ``file://``（本地版本包）与 127.0.0.1 / localhost / ::1 一律直连，不走代理；
    - 代理关闭 / 未配置 → 保持 ``urllib.request.urlopen`` 原行为（环境 / 系统代理）；
    - 代理失败 → 独立错误码 ``E_UPDATE_PROXY``，错误文案与 details 不泄露凭据。
    """
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        return urllib.request.urlopen(url, timeout=timeout)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https") or _is_local_host(parsed.hostname):
        return urllib.request.urlopen(url, timeout=timeout)
    proxy = proxy_url_from_settings()
    if not proxy:
        return urllib.request.urlopen(url, timeout=timeout)
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": proxy, "https": proxy})
    )
    try:
        return opener.open(url, timeout=timeout)
    except urllib.error.HTTPError as exc:
        if exc.code == 407:
            raise UpdateError(
                "E_UPDATE_PROXY",
                "代理认证失败（HTTP 407），请检查代理用户名与密码",
                hint="检查网络设置中的代理地址与认证信息，或关闭代理",
                details={"proxy": _redact_proxy(proxy), "status": 407},
            ) from None
        raise
    except urllib.error.URLError as exc:
        raise UpdateError(
            "E_UPDATE_PROXY",
            "通过代理访问失败，请检查代理地址与端口，或关闭代理后重试",
            hint="检查网络设置中的代理地址与端口，或改为关闭",
            details={
                "proxy": _redact_proxy(proxy),
                "error": _redact_text(str(exc.reason), proxy),
            },
        ) from None
    except OSError as exc:
        raise UpdateError(
            "E_UPDATE_PROXY",
            "通过代理访问失败，请检查代理地址与端口，或关闭代理后重试",
            hint="检查网络设置中的代理地址与端口，或改为关闭",
            details={
                "proxy": _redact_proxy(proxy),
                "error": _redact_text(str(exc), proxy),
            },
        ) from None


def fetch_manifest(source: str, *, timeout: float = 20, retries: int = 2) -> dict[str, Any]:
    url = join_url(source, MANIFEST_NAME)
    last: Optional[BaseException] = None
    for _attempt in range(max(1, retries + 1)):
        try:
            with _open_url(url, timeout) as response:
                data = response.read()
            return _parse_manifest(json.loads(data.decode("utf-8")))
        except UpdateError:
            raise
        except (urllib.error.URLError, OSError, ValueError) as exc:
            last = exc
    raise UpdateError(
        "E_UPDATE_MANIFEST",
        f"取版本清单失败：{url}",
        hint="检查网络与发布源地址（--source）",
        details={"url": url, "error": str(last)},
    )


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _download_lock(dest: Path) -> threading.Lock:
    key = os.path.abspath(str(dest))
    with _DOWNLOAD_LOCKS_GUARD:
        lock = _DOWNLOAD_LOCKS.get(key)
        if lock is None:
            lock = _DOWNLOAD_LOCKS[key] = threading.Lock()
        return lock


def download_asset(
    source: str,
    asset: dict[str, Any],
    dest: Path,
    *,
    timeout: float = 120,
    retries: int = 2,
) -> Path:
    """下载到 ``dest``；已有且 sha256 匹配就复用。校验 size（若清单给了）。

    先写本进程独有的 ``.part`` 临时文件，size + sha256 都通过后 ``os.replace``
    原子落位（b-672）。预下载与「立即更新」job 可能同时下载同一个包：同一进程内
    由 dest 锁串行化，跨进程则各写各的临时文件，``dest`` 要么不存在、要么是
    某个下载者校验过的**完整**文件，另一侧不会再看到被截断的半包。
    """
    dest = Path(dest)
    with _download_lock(dest):
        return _download_asset(source, asset, dest, timeout=timeout, retries=retries)


def _download_asset(
    source: str,
    asset: dict[str, Any],
    dest: Path,
    *,
    timeout: float = 120,
    retries: int = 2,
) -> Path:
    url = join_url(source, str(asset["name"]))
    expected_sha = str(asset.get("sha256") or "").lower()
    expected_size = int(asset.get("size") or 0)
    dest.parent.mkdir(parents=True, exist_ok=True)

    if dest.is_file() and expected_sha and _sha256_file(dest) == expected_sha:
        return dest

    last: Optional[BaseException] = None
    temp: Optional[Path] = None
    for _attempt in range(max(1, retries + 1)):
        handle_fd, temp_name = tempfile.mkstemp(
            prefix=dest.name + ".", suffix=".part", dir=str(dest.parent)
        )
        os.close(handle_fd)
        temp = Path(temp_name)
        try:
            with _open_url(url, timeout) as response, temp.open("wb") as handle:
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    handle.write(chunk)
            last = None
            break
        except (urllib.error.URLError, OSError) as exc:
            last = exc
            try:
                temp.unlink()
            except OSError:
                pass
            temp = None
    if last is not None or temp is None:
        raise UpdateError(
            "E_UPDATE_DOWNLOAD",
            f"下载安装包失败：{url}",
            hint="检查网络 / 发布源，稍后重试",
            details={"url": url, "error": str(last)},
        )

    def _discard() -> None:
        try:
            temp.unlink()
        except OSError:
            pass

    actual_size = temp.stat().st_size
    if expected_size and actual_size != expected_size:
        _discard()
        raise UpdateError(
            "E_UPDATE_CHECKSUM",
            f"安装包大小不符（期望 {expected_size}，实际 {actual_size}）",
            hint="删除缓存后重试",
            details={"url": url, "expected_size": expected_size, "actual_size": actual_size},
        )
    actual_sha = _sha256_file(temp)
    if expected_sha and actual_sha != expected_sha:
        _discard()
        raise UpdateError(
            "E_UPDATE_CHECKSUM",
            "安装包 sha256 校验失败",
            hint="删除缓存后重试；如仍失败，发布源可能损坏",
            details={"url": url, "expected_sha256": expected_sha, "actual_sha256": actual_sha},
        )
    os.replace(temp, dest)
    return dest


# --------------------------------------------------------------------------- #
# 解包 / 目录操作
# --------------------------------------------------------------------------- #
def _validate_archive(path: Path) -> None:
    try:
        with tarfile.open(path, "r:*") as archive:
            for member in archive.getmembers():
                name = member.name
                if name.startswith("/") or ".." in Path(name).parts:
                    raise UpdateError(
                        "E_UPDATE_ARCHIVE", f"安装包含不安全路径，拒绝解包：{name}"
                    )
    except (tarfile.TarError, OSError) as exc:
        raise UpdateError(
            "E_UPDATE_ARCHIVE", f"无法读取安装包：{exc}", details={"path": str(path)}
        ) from exc


def _extract_archive(path: Path, target: Path) -> None:
    with tarfile.open(path, "r:*") as archive:
        try:
            archive.extractall(target, filter="data")
        except TypeError:  # Python < 3.12 没有 filter 参数
            archive.extractall(target)


_DRIVE_RE = re.compile(r"^[A-Za-z]:")


def _is_zip_archive(path: Path, asset: Optional[dict[str, Any]] = None) -> bool:
    """zip 分派：清单 ``asset.platform == "windows"`` 优先，否则按内容嗅探。

    **不看 ``.zip`` 后缀**（b-921）：后缀由发布方随便写，内容才可信。
    """
    if asset is not None and str(asset.get("platform") or "").lower() == "windows":
        return True
    try:
        return zipfile.is_zipfile(path)
    except OSError:
        return False


def _check_zip_member(name: str) -> None:
    """拒绝绝对路径 / 盘符 / UNC / 反斜杠 / ``..`` 段（与批②安装器同口径）。"""
    if not name:
        raise UpdateError("E_UPDATE_ARCHIVE", "安装包含空条目名，拒绝解包")
    if name.startswith("/") or name.startswith("\\"):
        raise UpdateError("E_UPDATE_ARCHIVE", f"安装包含绝对路径，拒绝解包：{name}")
    if _DRIVE_RE.match(name):
        raise UpdateError("E_UPDATE_ARCHIVE", f"安装包含盘符路径，拒绝解包：{name}")
    if "\\" in name:
        raise UpdateError("E_UPDATE_ARCHIVE", f"安装包含反斜杠路径，拒绝解包：{name}")
    if any(part == ".." for part in PurePosixPath(name).parts):
        raise UpdateError("E_UPDATE_ARCHIVE", f"安装包含 .. 段，拒绝解包：{name}")


def _validate_zip(path: Path) -> None:
    try:
        with zipfile.ZipFile(path) as archive:
            for info in archive.infolist():
                _check_zip_member(info.filename)
            bad = archive.testzip()
    except (zipfile.BadZipFile, OSError) as exc:
        raise UpdateError(
            "E_UPDATE_ARCHIVE",
            f"无法读取安装包（不是合法 zip）：{exc}",
            details={"path": str(path)},
        ) from exc
    if bad:
        raise UpdateError("E_UPDATE_ARCHIVE", f"安装包损坏（CRC 校验失败）：{bad}")


def _extract_zip(path: Path, target: Path) -> None:
    target = Path(target).resolve()
    target.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(path) as archive:
            for info in archive.infolist():
                _check_zip_member(info.filename)
                dest = target.joinpath(*PurePosixPath(info.filename).parts).resolve()
                if dest != target and target not in dest.parents:
                    raise UpdateError(
                        "E_UPDATE_ARCHIVE",
                        f"安装包条目越界，拒绝解包：{info.filename}",
                    )
                if info.is_dir():
                    dest.mkdir(parents=True, exist_ok=True)
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as src, open(dest, "wb") as out:
                    shutil.copyfileobj(src, out)
    except (zipfile.BadZipFile, OSError) as exc:
        raise UpdateError(
            "E_UPDATE_ARCHIVE", f"解包失败：{exc}", details={"path": str(path)}
        ) from exc


def versions_dir(install_dir: Path) -> Path:
    """``<install-dir>-versions``（例 ``~/toxlib`` → ``~/toxlib-versions``）。"""
    return Path(str(install_dir) + "-versions")


def _safe_label(version: Optional[str]) -> str:
    label = (version or "unknown").strip()
    label = re.sub(r"[^A-Za-z0-9._+-]", "_", label)
    return label or "unknown"


def _prune_versions(root: Path) -> None:
    """上限一版：进入本次移动前清掉所有已有旧版本目录。"""
    if not root.is_dir():
        return
    for child in root.iterdir():
        if child.is_dir():
            shutil.rmtree(child)
        else:
            child.unlink()


def _copy_python(backup_dir: Path, install_dir: Path) -> bool:
    """把旧版的独立 Python 复制进新目录（供重建 venv）。没有就返回 False。"""
    source = backup_dir / ".python"
    target = install_dir / ".python"
    if not source.is_dir() or target.exists():
        return False
    shutil.copytree(source, target, symlinks=True)
    return True


#: Windows 安装根里的运行时落位物（批②安装器生成，**不在**发布包里）。
#: b-930 起薄壳是 onedir 目录 ``<root>\toxlib\``（含 toxlib.exe + _internal + 指针）。
WINDOWS_ROOT_RUNTIME = ("toxlib", "uv.exe", "r_portable")

#: b-930 之前的单文件薄壳落位（存量安装仍是这个形状）。更新时要连同复制，
#: 否则旧安装升上来后新根里没有可启动的薄壳。它不解决 CWD 占用问题——存量用户
#: 需要重跑一次新版安装器，由 ``step_shell`` 清掉根内旧 ``toxlib.exe`` 并换成目录。
LEGACY_WINDOWS_ROOT_RUNTIME = ("toxlib.exe", "installdir.txt")


def _copy_root_runtime(backup_dir: Path, target: Path) -> list[str]:
    """把 Windows 安装根内的运行时文件复制进暂存目录（Mac 根内没有 → 空操作）。

    zip 里只有源码；不先把这些搬进暂存目录，整根替换后就是「更新成功但软件消失」。
    ``r_portable`` 约 365MB，按用户拍板全量复制（简单、可回滚），换来的是新根一落地
    就能启动。旧根里的原件随备份留在 ``-versions/<旧版>``，回滚时仍在。

    b-930：薄壳由单文件变 onedir 目录，搬的是整个 ``toxlib`` 目录。存量安装没有该
    目录（只有根内 ``toxlib.exe`` + ``installdir.txt``），此时按旧清单兼容复制，
    保证升级后旧薄壳仍能拉起；真正换成 onedir 由新版安装器完成。
    """
    names = list(WINDOWS_ROOT_RUNTIME)
    if not (backup_dir / "toxlib").is_dir():
        # 存量（b-930 之前）布局：搬运旧单文件薄壳与指针。
        names += list(LEGACY_WINDOWS_ROOT_RUNTIME)
    copied: list[str] = []
    for name in names:
        source = backup_dir / name
        destination = target / name
        if not source.exists() or destination.exists():
            continue
        try:
            if source.is_dir():
                shutil.copytree(source, destination, symlinks=True)
            else:
                shutil.copy2(source, destination)
        except OSError as exc:
            # 复制失败就中止更新：旧根还在，比「更新成功但薄壳/R 消失」安全。
            raise UpdateError(
                "E_UPDATE_INSTALL",
                f"保留安装根运行时文件失败：{name}",
                hint="检查磁盘空间 / 关闭占用该文件的程序后重试",
                details={"name": name, "error": str(exc)},
            ) from exc
        copied.append(name)
    return copied


def _find_uv(root: Optional[Path] = None) -> Optional[str]:
    """找 uv；``root`` 是真实安装根（Windows 安装器把 ``uv.exe`` 放在根内）。"""
    explicit = os.environ.get("TOXLIB_UV")
    if explicit:
        return explicit
    found = shutil.which("uv")
    if found:
        return found
    candidates: list[Path] = []
    if root is not None:
        candidates.extend((root / "uv.exe", root / ".venv" / "Scripts" / "uv.exe"))
    candidates.extend(
        Path(_expand(candidate))
        for candidate in (
            "~/.local/bin/uv",
            "~/.local/bin/uv.exe",
            "~/.cargo/bin/uv.exe",
            "/opt/homebrew/bin/uv",
            "/usr/local/bin/uv",
        )
    )
    for path in candidates:
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
    return None


def _subprocess_env() -> dict[str, str]:
    """子进程环境：启用设置页代理时注入 HTTP(S)_PROXY，原样保留 NO_PROXY 等。"""
    env = dict(os.environ)
    proxy = proxy_url_from_settings()
    if proxy:
        for key in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
            env[key] = proxy
    return env


def _run(
    command: list[str],
    *,
    cwd: Optional[Path] = None,
    env: Optional[dict[str, str]] = None,
) -> subprocess.CompletedProcess:
    return subprocess.run(
        command,
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        env=env,
    )


def _python_for_venv(install_dir: Path, backup_dir: Path) -> str:
    """按布局找独立 Python：POSIX ``.python/bin/python3`` 与 Windows ``.python/python.exe``。"""
    for candidate in (
        install_dir / ".python" / "bin" / "python3",
        install_dir / ".python" / "python.exe",
        backup_dir / ".python" / "bin" / "python3",
        backup_dir / ".python" / "python.exe",
    ):
        if candidate.is_file():
            return str(candidate)
    return sys.executable


def _rebuild_venv(install_dir: Path, backup_dir: Path) -> None:
    uv = _find_uv(backup_dir)
    if uv is None:
        raise UpdateError(
            "E_UPDATE_INSTALL",
            "找不到 uv，无法重建虚拟环境",
            hint="先运行安装器安装依赖，或把 uv 放进 PATH / 设 TOXLIB_UV",
        )
    python = _python_for_venv(install_dir, backup_dir)
    venv = install_dir / ".venv"
    proxy_env = _subprocess_env()
    created = _run([uv, "venv", "--python", python, str(venv)], env=proxy_env)
    if created.returncode != 0:
        raise UpdateError(
            "E_UPDATE_INSTALL",
            "重建 venv 失败",
            details={"stderr": (created.stderr or created.stdout or "")[-2000:]},
        )
    scripts_python = venv / "Scripts" / "python.exe"
    venv_python = str(scripts_python if scripts_python.is_file() else venv / "bin" / "python")
    failures = []
    for index in (TUNA_PYPI, ALIYUN_PYPI):
        installed = _run(
            [
                uv,
                "pip",
                "install",
                "--python",
                venv_python,
                "--index-url",
                index,
                "-e",
                ".[analysis]",
                f"pywebview=={PYWEBVIEW_VERSION}",
            ],
            cwd=install_dir,
            env=proxy_env,
        )
        if installed.returncode == 0:
            return
        failures.append(f"{index}：{(installed.stderr or installed.stdout or '')[-800:]}")
    raise UpdateError(
        "E_UPDATE_INSTALL", "应用依赖安装失败（所有源）", details={"failures": failures}
    )


def _write_config_version(version: str) -> None:
    """把最新版本写回 ``installer.json``（保留其它字段）。"""
    path = config_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    raw["version"] = version
    # b-1026：写版本成功时把旧的默认 source 持久化迁移到 DEFAULT_SOURCE，保留其它键。
    if _is_legacy_source(raw.get("source")):
        raw["source"] = DEFAULT_SOURCE
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temp, path)


# --------------------------------------------------------------------------- #
# 本机更新状态（b-670）
# --------------------------------------------------------------------------- #
def state_home_dir() -> Path:
    """状态文件所在目录：沿用 ``adapters.ui.settings.state_home()`` 的优先级。"""
    try:
        from adapters.ui.settings import state_home

        return state_home()
    except Exception:  # noqa: BLE001 - 状态目录读不到也不能阻断更新
        return Path.home() / ".toxlocal"


def update_state_path() -> Path:
    return state_home_dir() / UPDATE_STATE_NAME


def _now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse_utc(text: Any) -> Optional[datetime]:
    if not text:
        return None
    try:
        value = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value


def feedback_home_dir() -> Path:
    """本机反馈根目录：``<state_home>/feedback``（与 ``server._feedback_home`` 同口径）。"""
    return state_home_dir() / "feedback"


def mark_feedback_resolved(
    ids: Any,
    *,
    resolved: bool = True,
    resolved_at: Optional[str] = None,
    home: Optional[Path | str] = None,
) -> dict[str, Any]:
    """按 id 给本机反馈记录打「已解决」标（b-712）。

    两处共用：① ``POST /api/feedback/resolve``（用户在历史列表里手动标 / 撤销）；
    ② :func:`apply_staged`（新版本清单自带 ``resolved_feedback_ids``，切换后自动标）。
    已处于目标状态的记录不重写（保留原 ``resolved_at``），所以重复应用是幂等的；
    找不到 / id 非法的项进 ``missing``，不抛错。返回 ``updated`` / ``missing``。
    """
    base = Path(home) if home is not None else feedback_home_dir()
    stamp = resolved_at or _now_utc()
    updated: list[str] = []
    missing: list[str] = []
    seen: set[str] = set()
    for raw in ids or []:
        feedback_id = str(raw or "").strip()
        if not feedback_id or feedback_id in seen:
            continue
        seen.add(feedback_id)
        if feedback_id in {".", ".."} or not FEEDBACK_ID_PATTERN.match(feedback_id):
            missing.append(feedback_id)
            continue
        meta = base / feedback_id / "feedback.json"
        try:
            record = json.loads(meta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            missing.append(feedback_id)
            continue
        if not isinstance(record, dict):
            missing.append(feedback_id)
            continue
        current = bool(record.get("resolved"))
        if current == resolved and (not resolved or record.get("resolved_at")):
            continue
        record["resolved"] = resolved
        record["resolved_at"] = stamp if resolved else None
        temp = meta.with_name(meta.name + ".tmp")
        try:
            temp.write_text(
                json.dumps(record, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            os.replace(temp, meta)
        except OSError:
            try:
                temp.unlink()
            except OSError:
                pass
            missing.append(feedback_id)
            continue
        updated.append(feedback_id)
    return {
        "updated": updated,
        "missing": missing,
        "resolved": resolved,
        "resolved_at": stamp if resolved else None,
    }


def load_update_state() -> dict[str, Any]:
    """读 ``<state_home>/update-state.json``；缺文件或坏 JSON 按空对象。"""
    try:
        raw = json.loads(update_state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    return raw if isinstance(raw, dict) else {}


def save_update_state(state: dict[str, Any]) -> None:
    """原子写（temp + ``os.replace``），读侧不会看到半截文件。"""
    path = update_state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(
        json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    os.replace(temp, path)


def mutate_update_state(change: Callable[[dict[str, Any]], Any]) -> dict[str, Any]:
    """读-改-写一次状态文件（进程内串行，避免预下载与手动检查互相覆盖）。"""
    with _STATE_LOCK:
        state = load_update_state()
        change(state)
        save_update_state(state)
        return state


def should_check_for_update(
    state: dict[str, Any],
    *,
    now: Optional[datetime] = None,
    interval: int = CHECK_INTERVAL_SECONDS,
) -> bool:
    """上次检查够新就跳过（24h 节流）。时间戳缺失/损坏按「该查」。

    ``last_check_at`` 落在未来超过 :data:`CHECK_FUTURE_TOLERANCE_SECONDS`
    （时钟回拨 / 手改）也按损坏处理，否则会永久跳过检查。
    """
    last = _parse_utc((state or {}).get("last_check_at"))
    if last is None:
        return True
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    elapsed = (moment - last).total_seconds()
    if elapsed < -CHECK_FUTURE_TOLERANCE_SECONDS:
        return True
    return elapsed >= interval


def should_show_badge(
    state: dict[str, Any], current_version: Optional[str] = None
) -> bool:
    """「已检查过且有新版」才显示设置页签角标。

    版本按 :func:`is_newer` 数值元组比较（b-1042 / b-1045）：显式传入的
    ``current_version``（实际当前版本）优先；只有调用方没给实际值时才用
    ``last_result.current_version`` 兜底。latest <= current 一律不算有新版。
    """
    last = (state or {}).get("last_result") or {}
    latest = last.get("latest_version")
    if not bool(last.get("update_available")) or not latest:
        return False
    current = current_version or last.get("current_version")
    if not current:
        return True
    return is_newer(latest, current)


def _record_check(state: dict[str, Any], result: dict[str, Any]) -> None:
    state["last_check_at"] = _now_utc()
    # release_notes 只取清单里的真发布说明（b-674）：check_update 在 check_only /
    # 预下载完成时会把 notes 改写成「有新版本：…」这类状态话术，不能拿它兜底，
    # 否则关于页会把状态话术当更新说明显示。状态话术仍留在 check_update 返回值的
    # notes 里（CLI / /api/update/check 照常可见），只是不进 last_result。
    release_notes = result.get("release_notes") or ""
    current = result.get("current_version")
    latest = result.get("latest_version")
    available = bool(result.get("update_available"))
    # b-1042：latest <= current（旧榜单 / 缓存）不落「有新版本」。
    if available and current and latest and not is_newer(latest, current):
        available = False
    state["last_result"] = {
        "current_version": current,
        "latest_version": latest,
        "update_available": available,
        "notes": release_notes,
        "release_notes": release_notes,
        "checked_at": state["last_check_at"],
    }


def record_check_result(result: dict[str, Any]) -> dict[str, Any]:
    """手动 / 启动检查完成后登记检查时间与结论（供角标与节流）。"""
    return mutate_update_state(lambda state: _record_check(state, result))


def record_check_error(exc: UpdateError) -> dict[str, Any]:
    """检查失败时覆盖 stale ``last_result``（保留 ``staged``，b-1065）。"""
    return mutate_update_state(lambda state: _record_check_error(state, exc))


def app_running(*, host: str = "127.0.0.1", timeout: float = 0.25) -> bool:
    """toxlib 界面是否正在运行（b-672 O2）。

    判据：设置里配置的端口上 ``GET /api/health`` 报 ``tool_version`` 以 ``toxlib``
    开头——与 ``adapters/ui/__main__.py`` 启动时接管旧实例用的是同一个接口。
    启动时端口被占会顺延到后续 20 个端口，这里同样按这个区间探一遍。
    """
    try:
        from adapters.ui.settings import load_settings

        server = load_settings()["settings"].get("server") or {}
        port = int(server.get("port") or 8765)
    except Exception:  # noqa: BLE001 - 读不到设置就按默认端口探
        port = 8765

    def probe(candidate: int) -> bool:
        try:
            with urllib.request.urlopen(
                f"http://{host}:{candidate}/api/health", timeout=timeout
            ) as resp:
                body = json.load(resp)
        except Exception:  # noqa: BLE001 - 连不上 = 这个端口没在跑 toxlib
            return False
        data = body.get("data") if isinstance(body, dict) else None
        return isinstance(data, dict) and str(data.get("tool_version", "")).startswith(
            "toxlib"
        )

    for candidate in [port] + list(range(port + 1, port + 21)):
        if probe(candidate):
            return True
    return False


def prefetch_enabled() -> bool:
    """「后台预下载」开关；设置缺失时默认开（用户拍板）。"""
    try:
        from adapters.ui.settings import load_settings

        value = (load_settings()["settings"].get("update") or {}).get("prefetch")
    except Exception:  # noqa: BLE001 - 读不到设置也按默认开
        return True
    return True if value is None else bool(value)


def prefetch_update(
    result: dict[str, Any],
    *,
    data_dir: Optional[str] = None,
    stage: Optional[ProgressFn] = None,
) -> Path:
    """后台预下载到 ``<data_dir>/cache/``；只下载 + 校验，不解包。"""
    asset = result.get("asset") or {}
    source = result.get("source")
    name = asset.get("name")
    if not source or not name:
        raise UpdateError("E_UPDATE_MANIFEST", "清单缺少可下载的资产")
    config = load_config()
    resolved_data = Path(_expand(data_dir or config["data_dir"]))
    emit = stage or (lambda _message: None)
    emit("下载更新包")
    return download_asset(str(source), asset, resolved_data / "cache" / str(name))


def _write_predownload(
    result: dict[str, Any], *, archive: Optional[Path] = None, exc: Optional[UpdateError] = None
) -> dict[str, Any]:
    """把预下载结论落进 ``update-state.json`` 的 ``predownload``（不碰 last_result）。"""
    latest = result.get("latest_version")
    if exc is not None:
        predownload: dict[str, Any] = {
            "version": latest,
            "state": "failed",
            "error": exc.code,
            "message": exc.message,
            "at": _now_utc(),
        }
    else:
        predownload = {
            "version": latest,
            "state": "downloaded",
            "archive": str(archive),
            "at": _now_utc(),
        }
    mutate_update_state(lambda current: current.__setitem__("predownload", predownload))
    return predownload


def prefetch_after_check(
    result: dict[str, Any], *, stop_event: Optional[threading.Event] = None
) -> Optional[dict[str, Any]]:
    """b-1023 P2：查版结果有新版且开关开时预下载并落 ``predownload``。

    启动检查与手动检查共用这一条路径：已下载过同一版本直接复用；同一时刻只允许
    一个预下载（``_PREFETCH_BUSY``），避免与更新 job / 另一路检查并发重复下载。
    任何失败只写 ``predownload.state="failed"``，不抛、不改 ``last_result``。
    """
    if not result.get("update_available") or not prefetch_enabled():
        return None
    if stop_event is not None and stop_event.is_set():
        return None
    latest = result.get("latest_version")
    existing = load_update_state().get("predownload") or {}
    if (
        isinstance(existing, dict)
        and existing.get("state") == "downloaded"
        and existing.get("version") == latest
    ):
        return existing
    global _PREFETCH_BUSY
    with _PREFETCH_GUARD:
        if _PREFETCH_BUSY:
            return None
        _PREFETCH_BUSY = True
    try:
        try:
            archive = prefetch_update(result)
        except UpdateError as exc:
            return _write_predownload(result, exc=exc)
        except Exception as exc:  # noqa: BLE001 - 预下载失败不能影响查版结果
            return _write_predownload(
                result,
                exc=UpdateError("E_UPDATE_DOWNLOAD", f"预下载失败：{exc}"),
            )
        return _write_predownload(result, archive=archive)
    finally:
        with _PREFETCH_GUARD:
            _PREFETCH_BUSY = False


def maybe_check_and_prefetch(*, stop_event: Optional[threading.Event] = None) -> dict[str, Any]:
    """启动时的一次性检查：24h 节流 → 查版 → （开关开）后台预下载。

    所有失败都静默返回（不抛），调用方不需要额外兜底；失败原因写进状态文件。

    **拿到清单就写 last_result**（b-672 O3），预下载结果之后单独补写
    ``predownload``：角标只依赖清单，不等下载完成，也不依赖前端那次 9s 补拉。
    下载在状态锁之外进行，避免几分钟的网络等待阻塞手动检查/更新 job。
    """
    state = load_update_state()
    if not should_check_for_update(state):
        return {"skipped": True, "reason": "fresh"}
    try:
        result = check_update()
    except UpdateError as exc:
        mutate_update_state(lambda current: _record_check_error(current, exc))
        return {"error": exc.code, "message": exc.message}

    mutate_update_state(lambda current: _record_check(current, result))

    prefetch_after_check(result, stop_event=stop_event)
    return result


def _record_check_error(state: dict[str, Any], exc: UpdateError) -> None:
    state["last_check_at"] = _now_utc()
    state["last_result"] = {
        "update_available": False,
        "error": exc.code,
        "message": exc.message,
        "checked_at": state["last_check_at"],
    }


# --------------------------------------------------------------------------- #
# 准备 / 应用分离（b-670）：准备只写暂存目录，进程退出后才切换运行目录
# --------------------------------------------------------------------------- #
def staging_root(install_dir: Path | str) -> Path:
    """``<install-dir>-staging``（与安装目录同卷，切换用 rename）。"""
    return Path(str(_expand(str(install_dir))) + STAGING_SUFFIX)


def _prune_staging(root: Path, keep: Optional[Path]) -> None:
    if not root.is_dir():
        return
    keep_resolved = keep.resolve() if keep is not None else None
    for child in root.iterdir():
        if keep_resolved is not None:
            try:
                if child.resolve() == keep_resolved:
                    continue
            except OSError:
                pass
        if child.is_dir():
            shutil.rmtree(child, ignore_errors=True)
        else:
            try:
                child.unlink()
            except OSError:
                pass


def _text_path_forms(path: Path) -> tuple[str, str, str]:
    """同一路径在磁盘文件里的三种写法：repr 双反斜杠 / 正斜杠(file URL) / 原始。"""
    raw = str(path)
    return (raw.replace("\\", "\\\\"), raw.replace("\\", "/"), raw)


def _relocate_venv(venv: Path, old_prefix: Path, new_prefix: Path) -> None:
    """把暂存目录里建好的 venv 记录的绝对路径改到最终安装目录。

    两种布局都扫（**按目录是否存在判断，不按平台**）：
    - POSIX：``venv/lib/python*/site-packages`` + ``venv/bin``；
    - Windows：``venv/Lib/site-packages`` + ``venv/Scripts``。

    替换口径（b-921）：Windows 文件里同一路径至少有三种写法——setuptools editable
    finder 的 repr 双反斜杠（``'D:\\\\College\\\\...'``）、PEP 610 ``direct_url.json``
    的 ``file:///path/to/toxlib/...``（正斜杠）、以及原始单反斜杠。按「双反斜杠 → 正斜杠
    → 原始」顺序各替换一次；只替换命中的写法，POSIX 下三种写法相同，只生效一次。
    """
    venv = Path(venv)
    if not venv.is_dir():
        return
    site_dirs: list[Path] = []
    lib = venv / "lib"
    if lib.is_dir():
        site_dirs.extend(
            path for path in lib.glob("python*/site-packages") if path.is_dir()
        )
    upper_site = venv / "Lib" / "site-packages"
    if upper_site.is_dir() and upper_site not in site_dirs:
        site_dirs.append(upper_site)
    targets: list[Path] = []
    for site in site_dirs:
        for item in site.iterdir():
            if item.is_symlink() or not item.is_file():
                continue
            if item.suffix in {".pth", ".py", ".json"}:
                targets.append(item)
        targets.extend(
            item
            for item in site.glob("*.dist-info/direct_url.json")
            if item.is_file() and not item.is_symlink()
        )
    for scripts_name in ("bin", "Scripts"):
        bin_dir = venv / scripts_name
        if not bin_dir.is_dir():
            continue
        for item in bin_dir.iterdir():
            if item.is_symlink() or not item.is_file():
                continue
            try:
                if item.stat().st_size <= 1024 * 1024:
                    targets.append(item)
            except OSError:
                continue
    old_bytes = [os.fsencode(form) for form in _text_path_forms(old_prefix)]
    new_bytes = [os.fsencode(form) for form in _text_path_forms(new_prefix)]
    for item in targets:
        try:
            data = item.read_bytes()
        except OSError:
            continue
        changed = False
        for old, new in zip(old_bytes, new_bytes):
            if old and old in data:
                data = data.replace(old, new)
                changed = True
        if changed:
            try:
                item.write_bytes(data)
            except OSError:
                pass


def prepare_update(
    result: dict[str, Any],
    *,
    data_dir: Optional[str] = None,
    archive: Optional[Path] = None,
    stage: Optional[ProgressFn] = None,
) -> dict[str, Any]:
    """下载（如需）+ 校验 + 解包 + 重建 venv，全部做在 ``-staging/<版本>``。

    **不碰运行目录**——调用方之后可以继续使用当前进程，切换留给应用阶段。
    """
    emit = stage or (lambda _message: None)
    if not result.get("update_available"):
        result["pending_apply"] = False
        return result
    install = resolve_install_dir(result.get("install_dir") or None)
    if install is None:
        raise UpdateError(
            "E_UPDATE_NOT_INSTALLED",
            "找不到 toxlib 安装目录，无法准备更新",
            hint="设置 TOXLIB_HOME / TOXLIB_INSTALL_DIR 指向安装根，或重新运行安装器",
        )
    if not install.is_dir():
        raise UpdateError(
            "E_UPDATE_NOT_INSTALLED",
            f"安装目录不存在：{install}",
            hint="先运行安装器完成首次安装",
            details={"install_dir": str(install)},
        )
    latest = str(result.get("latest_version") or "")
    root = staging_root(install)
    target = root / _safe_label(latest)
    emit("准备暂存目录")
    root.mkdir(parents=True, exist_ok=True)
    _prune_staging(root, target)
    if target.exists():
        shutil.rmtree(target)
    if archive is None:
        archive = prefetch_update(result, data_dir=data_dir, stage=emit)
    archive_path = Path(archive)
    # 按清单 asset.platform / 内容嗅探分派（不看后缀）：tar 分支保持原样。
    is_zip = _is_zip_archive(archive_path, result.get("asset"))
    emit("校验安装包")
    if is_zip:
        _validate_zip(archive_path)
    else:
        _validate_archive(archive_path)
    emit("解包到暂存目录")
    target.mkdir(parents=True, exist_ok=False)
    if is_zip:
        _extract_zip(archive_path, target)
    else:
        _extract_archive(archive_path, target)
    # 先建 venv（用运行目录的 .python，路径在切换后仍有效），再复制 .python 进暂存目录。
    emit("重建虚拟环境")
    _rebuild_venv(target, install)
    if _copy_python(install, target):
        emit("已复制独立 Python 到暂存目录")
    kept = _copy_root_runtime(install, target)
    if kept:
        emit(f"已保留安装根运行时文件（{', '.join(kept)}）")
    result["staged"] = {
        "version": latest,
        "path": str(target),
        "staging_root": str(root),
        "prepared_at": _now_utc(),
        # b-712：版本清单随包携带「已解决的反馈 id」，切换后由 apply_staged 应用。
        "resolved_feedback_ids": [
            str(item).strip()
            for item in (result.get("resolved_feedback_ids") or [])
            if isinstance(item, str) and item.strip()
        ],
    }
    result["pending_apply"] = True
    result["updated"] = False
    return result


def apply_staged(
    *,
    install_dir: Optional[str] = None,
    staged: Optional[dict[str, Any]] = None,
    stage: Optional[ProgressFn] = None,
) -> dict[str, Any]:
    """进程退出后调用：把暂存目录 rename 成安装目录，旧目录移入 ``-versions``。

    运行中**不要**调用（会换掉自身源码目录）；只在 ``__main__`` 关掉服务后、
    重新拉起之前执行。
    """
    emit = stage or (lambda _message: None)
    config = load_config()
    install = resolve_install_dir(install_dir)
    if install is None:
        raise UpdateError(
            "E_UPDATE_NOT_INSTALLED",
            "找不到 toxlib 安装目录，无法应用暂存更新",
            hint="设置 TOXLIB_HOME / TOXLIB_INSTALL_DIR 指向安装根，或重新运行安装器",
        )
    if staged is None:
        staged = load_update_state().get("staged") or {}
    target = Path(str(staged.get("path") or ""))
    latest = staged.get("version")
    if not latest or not target.is_dir():
        raise UpdateError(
            "E_UPDATE_STAGED",
            "没有可应用的暂存更新",
            hint="先在设置 → 关于里点「立即更新」",
            details={"staged": staged},
        )
    if not install.is_dir():
        raise UpdateError(
            "E_UPDATE_NOT_INSTALLED",
            f"安装目录不存在：{install}",
            details={"install_dir": str(install)},
        )
    current = read_version_at(install) or config.get("version")
    versions = versions_dir(install)
    backup = versions / _safe_label(current)
    emit("切换版本")
    moved = False
    # b-925：本进程 CWD 被改动前的原值（None = 从未改动）。finally 里恢复——
    # CLI 调用方在 apply 之后还要继续跑，不能把它的 CWD 留在临时目录。
    cwd_before: Optional[str] = None

    def rename_dir(src: Path, dst: Path) -> None:
        """同卷目录改名：只用 ``os.rename``，失败即失败，绝不做复制后删除的兜底。

        Windows 上只要有进程的 CWD 停在安装根（或它的任意子目录）里，``os.rename``
        就会报 WinError 32/5（b-924 Q1-a/g/l/m 实测）；复制式移动遇到这类 OSError
        会退化成「先完整复制、再删源目录」，删源撞锁时会把源目录删掉一半——
        所以这里的目录切换一律用 ``os.rename``。只有这种锁定类错误才把本进程 CWD
        移到安装根之外后重试一次；POSIX 改名目录不受 CWD 影响、首次即成功，永远
        不会进入 chdir 分支，Mac 路径与改前等价。
        """
        nonlocal cwd_before
        try:
            os.rename(str(src), str(dst))
            return
        except OSError as exc:
            winerror = getattr(exc, "winerror", None)
            if not IS_WINDOWS or winerror not in (5, 32):
                raise
        if cwd_before is None:
            cwd_before = os.getcwd()
            # 必须出安装根：CWD 停在任意子目录里同样会挡住 rename（Q1-l）。
            os.chdir(tempfile.gettempdir())
        os.rename(str(src), str(dst))

    try:
        _prune_versions(versions)
        versions.mkdir(parents=True, exist_ok=True)
        rename_dir(install, backup)
        moved = True
        rename_dir(target, install)
        _relocate_venv(install / ".venv", target, install)
        _write_config_version(str(latest))
    except Exception as exc:  # noqa: BLE001 - 统一回滚后按 UpdateError 抛
        if moved:
            emit("切换失败，回滚到旧版本")
            # 新根先挪开（不删除：万一它里面有锁，删除会再失败一次），再把旧版挪回。
            failed = versions / f"failed-{_safe_label(current)}"
            try:
                if install.exists():
                    rename_dir(install, failed)
                rename_dir(backup, install)
            except Exception as rollback_error:  # noqa: BLE001
                raise UpdateError(
                    "E_UPDATE_ROLLBACK",
                    f"切换失败且回滚失败：{exc}；回滚错误：{rollback_error}；"
                    f"旧版本完整保留在 {backup}",
                    hint=f"把 {backup} 移回 {install} 即可恢复旧版",
                    details={
                        "install_dir": str(install),
                        "backup_dir": str(backup),
                        "failed_dir": str(failed),
                        "error": str(exc),
                        "rollback_error": str(rollback_error),
                    },
                ) from exc
            # 只有真回滚成功才允许说「已回滚」。
            if isinstance(exc, UpdateError):
                raise
            raise UpdateError(
                "E_UPDATE_INSTALL",
                f"切换版本失败，已回滚：{exc}",
                details={"error": str(exc)},
            ) from exc
        # moved=False：旧安装根原封未动（rename 失败，或 _prune_versions 就失败了）。
        if isinstance(exc, UpdateError):
            raise
        raise UpdateError(
            "E_UPDATE_INSTALL",
            f"切换版本失败，旧版本未改动：{exc}",
            details={"error": str(exc), "install_dir": str(install)},
        ) from exc
    finally:
        if cwd_before is not None:
            try:
                os.chdir(cwd_before)
            except OSError:
                # 原 CWD 落在被换掉的旧根子目录里 → 退回临时目录，不让调用方卡死。
                os.chdir(tempfile.gettempdir())

    def change(state: dict[str, Any]) -> None:
        state.pop("staged", None)
        state.pop("predownload", None)
        state["last_applied"] = {"version": str(latest), "applied_at": _now_utc()}
        # b-672 F1：更新成功后清掉「有新版本」结论，否则角标常亮、关于页一直显示
        # 旧 current_version（重启后的 24h 节流还会挡住自动重查）。
        state["last_result"] = {
            "current_version": str(latest),
            "latest_version": str(latest),
            "update_available": False,
            "notes": "",
            "release_notes": "",
            "checked_at": _now_utc(),
        }

    mutate_update_state(change)
    # b-712：新版本清单可能带「已解决反馈 id」——切换成功后按 id 自动标。
    # 字段缺失（老包 / 老清单）或标记失败都静默跳过：版本已经切好了，不能因此判失败。
    marked: list[str] = []
    resolved_ids = staged.get("resolved_feedback_ids") if isinstance(staged, dict) else None
    if isinstance(resolved_ids, list) and resolved_ids:
        try:
            marked = mark_feedback_resolved(resolved_ids)["updated"]
        except Exception:  # noqa: BLE001 - 反馈标记失败不阻断更新
            marked = []
    try:
        staging_root(install).rmdir()
    except OSError:
        pass
    return {
        "updated": True,
        "version": str(latest),
        "backup_dir": str(backup),
        "pending_apply": False,
        "resolved_feedback_ids": marked,
    }


# --------------------------------------------------------------------------- #
# 重建应用程序（b-694）：只重建 ~/Applications/Toxlib.app，不动源码与 venv
# --------------------------------------------------------------------------- #
APP_BUNDLE_NAME = "Toxlib.app"
#: 构建期间与换入时的同目录临时名（同卷 rename 才是原子的）。
APP_BUNDLE_TEMP = ".Toxlib.app.new"
APP_BUNDLE_BACKUP = ".Toxlib.app.bak"


def _find_swiftc() -> Optional[str]:
    """swiftc 来自 Xcode Command Line Tools；Finder 启动的 PATH 只有系统目录。"""
    found = shutil.which("swiftc")
    if found:
        return found
    for candidate in ("/usr/bin/swiftc", "/opt/homebrew/bin/swiftc"):
        if Path(candidate).is_file() and os.access(candidate, os.X_OK):
            return candidate
    return None


def rebuild_app(
    *,
    app_dir: Optional[str] = None,
    install_dir: Optional[str] = None,
    version: Optional[str] = None,
    icon: Optional[str] = None,
    stage: Optional[ProgressFn] = None,
) -> dict[str, Any]:
    """重建 ``<app_dir>/Toxlib.app``（macOS 设置 → 关于的「重建应用」按钮）。

    更新器只换源码头，**完全不碰 .app**；新图标 / 新 plist 要落到已装机器上，
    只能由这里重新编译薄壳并换入。流程：

    1. 构建到同目录临时 bundle ``.Toxlib.app.new``（复用参数化后的 build-app.sh，
       不在 Python 里再抄一份 plist 模板）；
    2. 构建失败 → 删临时目录，**现有 .app 原样保留**；
    3. 成功后旧 bundle 换名 ``.Toxlib.app.bak``、新 bundle rename 成 ``Toxlib.app``
       ——最终路径不变（``TOXLIB_LAUNCHER`` 指向它）；换入失败则把 .bak 换回来；
    4. 删掉 .bak。

    所以任何时刻磁盘上要么是旧 .app，要么是完整的新 .app，不会出现半成品。
    """
    emit = stage or (lambda _message: None)
    config = load_config()
    app_home = Path(_expand(app_dir or config.get("app_dir") or "~/Applications"))
    install = Path(_expand(install_dir or config["install_dir"]))
    script = install / "tools" / "mac" / "launcher" / "build-app.sh"
    if not script.is_file():
        raise UpdateError(
            "E_APP_REBUILD",
            f"找不到构建脚本：{script}",
            hint="先运行安装器完成首次安装",
            details={"install_dir": str(install)},
        )
    if _find_swiftc() is None:
        raise UpdateError(
            "E_APP_REBUILD",
            "没有可用的 swiftc，无法重建应用程序",
            hint="先运行 xcode-select --install 安装 Xcode Command Line Tools，再重试",
        )

    resolved_version = (
        version or read_version_at(install) or config.get("version") or "0.0.0"
    )
    app_home.mkdir(parents=True, exist_ok=True)
    final = app_home / APP_BUNDLE_NAME
    temp = app_home / APP_BUNDLE_TEMP
    backup = app_home / APP_BUNDLE_BACKUP
    for stale in (temp, backup):
        if stale.exists():
            shutil.rmtree(stale, ignore_errors=True)

    emit("构建新的 .app")
    command = [
        "sh",
        str(script),
        "--output",
        str(app_home),
        "--app-name",
        temp.name,
        "--version",
        str(resolved_version),
        "--install-dir",
        str(install),
    ]
    # b-1033：自定义应用图标（<state_home>/app-icon.png）存在时才传 --icon。
    if icon and Path(icon).is_file():
        command += ["--icon", str(icon)]
    built = _run(command)
    if built.returncode != 0:
        shutil.rmtree(temp, ignore_errors=True)
        raise UpdateError(
            "E_APP_REBUILD",
            "重建 .app 失败",
            hint="检查 Xcode Command Line Tools（swiftc / codesign）与构建输出",
            details={
                "exit_code": built.returncode,
                "output": ((built.stderr or "") + (built.stdout or ""))[-2000:],
            },
        )
    if not (temp / "Contents" / "MacOS" / "toxlib").is_file():
        shutil.rmtree(temp, ignore_errors=True)
        raise UpdateError(
            "E_APP_REBUILD",
            "构建脚本没有产出可执行的 .app",
            details={"expected": str(temp / "Contents" / "MacOS" / "toxlib")},
        )

    emit("换入新的 .app")
    moved_old = False
    try:
        if final.exists():
            os.rename(str(final), str(backup))
            moved_old = True
        os.rename(str(temp), str(final))
    except OSError as exc:
        # 新 bundle 没换上去：把旧 bundle 原样放回，删掉半成品。
        if moved_old and not final.exists():
            try:
                os.rename(str(backup), str(final))
            except OSError:
                pass
        shutil.rmtree(temp, ignore_errors=True)
        raise UpdateError(
            "E_APP_REBUILD",
            f"换入新的 .app 失败，已保留旧版：{exc}",
            hint="关掉 Toxlib 后重试；必要时手动把 .Toxlib.app.bak 改回 Toxlib.app",
            details={"app_dir": str(app_home), "error": str(exc)},
        ) from exc

    shutil.rmtree(backup, ignore_errors=True)
    return {
        "rebuilt": True,
        "path": str(final),
        "version": str(resolved_version),
        "restart_required": True,
        "message": "已重建应用程序（含图标）；请退出并重新打开 Toxlib 生效",
    }



# --------------------------------------------------------------------------- #
# 本地版本包（b-1065）：本地目录（versions.json + 资产）或单个 .tar.gz / .zip
# --------------------------------------------------------------------------- #
_SHA256_LOCAL_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_VERSION_PATTERN = re.compile(
    r"^\s*TOOL_VERSION_NUMBER\s*=\s*[\"']([^\"']+)[\"']", re.MULTILINE
)


def _validate_local_asset(asset: dict[str, Any]) -> None:
    """本地清单资产校验：name 只能是 basename（防路径穿越），sha256 必须非空有效。"""
    name = str(asset.get("name") or "")
    if (
        not name
        or name in {".", ".."}
        or ".." in name
        or ":" in name
        or any(ch in name for ch in ("/", "\\", "\x00"))
        or Path(name).name != name
        or PurePosixPath(name).name != name
    ):
        raise UpdateError(
            "E_UPDATE_LOCAL_PATH",
            f"本地清单的资产名含非法路径，拒绝使用：{name or '（空）'}",
            hint="检查 versions.json 的 assets[].name，只能是不含路径分隔符的文件名",
        )
    if not _SHA256_LOCAL_RE.match(str(asset.get("sha256") or "").strip()):
        raise UpdateError(
            "E_UPDATE_CHECKSUM",
            "本地清单的资产 sha256 缺失或格式非法（需 64 位十六进制）",
            hint="重新生成 versions.json，确保每个资产都带有效 sha256",
        )


def _archive_version(path: Path, is_zip: bool) -> Optional[str]:
    """从版本包内 ``core/version.py`` 读版本号（不解包到磁盘）。"""
    if is_zip:
        try:
            with zipfile.ZipFile(path) as archive:
                for info in archive.infolist():
                    norm = info.filename.replace("\\", "/").lstrip("./")
                    if norm == "core/version.py":
                        text = archive.read(info).decode("utf-8", errors="ignore")
                        match = _VERSION_PATTERN.search(text)
                        return match.group(1) if match else None
        except (zipfile.BadZipFile, OSError):
            return None
        return None
    try:
        with tarfile.open(path, "r:*") as archive:
            for member in archive.getmembers():
                norm = member.name.replace("\\", "/").lstrip("./")
                if norm == "core/version.py" and member.isfile():
                    handle = archive.extractfile(member)
                    if handle is None:
                        continue
                    text = handle.read().decode("utf-8", errors="ignore")
                    match = _VERSION_PATTERN.search(text)
                    return match.group(1) if match else None
    except (tarfile.TarError, OSError):
        return None
    return None


def _run_local_directory_update(
    directory: Path,
    *,
    install_dir: Optional[str] = None,
    data_dir: Optional[str] = None,
    current_version: Optional[str] = None,
    defer_apply: bool = True,
    stage: Optional[ProgressFn] = None,
) -> dict[str, Any]:
    manifest_path = directory / MANIFEST_NAME
    if not manifest_path.is_file():
        raise UpdateError(
            "E_UPDATE_LOCAL_PATH",
            f"本地目录缺少 {MANIFEST_NAME}：{directory}",
            hint="选择包含 versions.json 与版本包资产的目录",
            details={"path": str(directory)},
        )
    try:
        raw_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise UpdateError(
            "E_UPDATE_MANIFEST",
            f"读取本地 {MANIFEST_NAME} 失败：{exc}",
            hint="检查 versions.json 是否为合法 JSON",
            details={"path": str(manifest_path)},
        ) from exc
    manifest = _parse_manifest(raw_manifest)
    host_name, host_arch = host_platform()
    asset = select_asset(manifest["assets"], platform=host_name, arch=host_arch)
    if asset is None:
        names = ", ".join(str(item.get("name")) for item in manifest["assets"])
        raise UpdateError(
            "E_UPDATE_ASSET",
            f"本地清单里没有 {host_name}/{host_arch} 资产（有：{names}）",
            hint="准备本机平台的版本包后再试",
            details={"assets": names, "platform": host_name, "arch": host_arch},
        )
    _validate_local_asset(asset)
    asset_path = (directory / str(asset["name"])).resolve()
    try:
        asset_path.relative_to(directory)
    except ValueError:
        raise UpdateError(
            "E_UPDATE_LOCAL_PATH",
            f"本地清单的资产路径越出目录，拒绝使用：{asset['name']}",
            hint="检查 versions.json 的 assets[].name",
        ) from None
    if not asset_path.is_file():
        raise UpdateError(
            "E_UPDATE_LOCAL_PATH",
            f"本地目录缺少资产文件：{asset['name']}",
            hint="确认资产文件与 versions.json 位于同一目录",
            details={"path": str(asset_path)},
        )
    return run_update(
        source=directory.as_uri(),
        install_dir=install_dir,
        data_dir=data_dir,
        current_version=current_version,
        force=True,
        platform=host_name,
        arch=host_arch,
        defer_apply=defer_apply,
        stage=stage,
        source_kind="local",
    )


def _run_local_package_update(
    path: Path,
    *,
    install_dir: Optional[str] = None,
    data_dir: Optional[str] = None,
    current_version: Optional[str] = None,
    defer_apply: bool = True,
    stage: Optional[ProgressFn] = None,
) -> dict[str, Any]:
    emit = stage or (lambda _message: None)
    config = load_config()
    resolved_install = resolve_install_dir(install_dir)
    resolved_data = Path(_expand(data_dir or config["data_dir"]))
    current = (
        current_version
        or (read_version_at(resolved_install) if resolved_install is not None else None)
        or config.get("version")
    )
    is_zip = zipfile.is_zipfile(path)
    if is_zip:
        _validate_zip(path)
        detected = ("windows", "x64")
    else:
        _validate_archive(path)
        detected = ("mac", "arm64")
    host_name, host_arch = host_platform()
    if detected != (host_name, host_arch):
        raise UpdateError(
            "E_UPDATE_ASSET",
            f"本地版本包平台不匹配：本机需要 {host_name}/{host_arch}，"
            f"版本包是 {detected[0]}/{detected[1]}",
            hint="下载与本机平台匹配的版本包后再试",
            details={
                "host_platform": host_name,
                "host_arch": host_arch,
                "package_platform": detected[0],
                "package_arch": detected[1],
            },
        )
    version = _archive_version(path, is_zip)
    if not version:
        raise UpdateError(
            "E_UPDATE_ARCHIVE",
            "无法从版本包读取版本号（缺少 core/version.py）",
            hint="换一个完整的 toxlib 版本包",
            details={"path": str(path)},
        )
    if resolved_install is None:
        raise UpdateError(
            "E_UPDATE_NOT_INSTALLED",
            "找不到 toxlib 安装目录，无法更新",
            hint="设置 TOXLIB_HOME / TOXLIB_INSTALL_DIR 指向安装根，或重新运行安装器",
        )
    if not resolved_install.is_dir():
        raise UpdateError(
            "E_UPDATE_NOT_INSTALLED",
            f"安装目录不存在：{resolved_install}",
            hint="先运行安装器完成首次安装",
            details={"install_dir": str(resolved_install)},
        )
    asset = {
        "name": path.name,
        "size": path.stat().st_size,
        "sha256": _sha256_file(path),
        "platform": detected[0],
        "arch": detected[1],
    }
    result: dict[str, Any] = {
        "current_version": current,
        "latest_version": version,
        "update_available": True,
        "check_only": False,
        "updated": False,
        "force": True,
        "defer_apply": defer_apply,
        "install_dir": str(resolved_install),
        "source": "",
        "asset": asset,
        "tag_name": f"v{version}",
        "notes": "",
        "release_notes": "",
        "resolved_feedback_ids": [],
        "warnings": [],
        "source_kind": "local",
    }
    emit(f"校验本地版本包：{path.name}")
    result = prepare_update(
        result, data_dir=str(resolved_data), archive=path, stage=emit
    )
    if isinstance(result.get("staged"), dict):
        result["staged"]["source_kind"] = "local"
    if defer_apply:
        archive_path = str(path)

        def change(state: dict[str, Any]) -> None:
            state["staged"] = result["staged"]
            state["predownload"] = {
                "version": version,
                "state": "downloaded",
                "archive": archive_path,
                "at": _now_utc(),
            }

        mutate_update_state(change)
        result["notes"] = f"已准备好 {version}，重启后生效"
        return result
    applied = apply_staged(
        install_dir=str(resolved_install), staged=result["staged"], stage=emit
    )
    result.update(applied)
    result.pop("staged", None)
    result["notes"] = f"已更新：{current or '未知'} → {version}"
    return result


def run_local_update(
    path: str | Path,
    *,
    install_dir: Optional[str] = None,
    data_dir: Optional[str] = None,
    current_version: Optional[str] = None,
    defer_apply: bool = False,
    stage: Optional[ProgressFn] = None,
) -> dict[str, Any]:
    """指定本地版本包路径更新（b-1065）：目录内含 versions.json 或单个版本包文件。"""
    raw = str(path or "").strip()
    if not raw:
        raise UpdateError(
            "E_UPDATE_LOCAL_PATH",
            "未指定本地版本包路径",
            hint="填写或浏览选择本地版本包目录 / 单个版本包文件",
        )
    try:
        target = Path(_expand(raw)).resolve()
        exists = target.exists()
        is_dir = target.is_dir() if exists else False
        is_file = target.is_file() if exists else False
    except OSError as exc:
        raise UpdateError(
            "E_UPDATE_LOCAL_PATH",
            f"无法访问本地路径：{exc}",
            hint="检查路径权限后重试",
            details={"path": raw},
        ) from exc
    if not exists:
        raise UpdateError(
            "E_UPDATE_LOCAL_PATH",
            f"本地版本包路径不存在：{target}",
            hint="检查路径或通过「浏览」重新选择",
            details={"path": str(target)},
        )
    if is_dir:
        return _run_local_directory_update(
            target,
            install_dir=install_dir,
            data_dir=data_dir,
            current_version=current_version,
            defer_apply=defer_apply,
            stage=stage,
        )
    if is_file:
        return _run_local_package_update(
            target,
            install_dir=install_dir,
            data_dir=data_dir,
            current_version=current_version,
            defer_apply=defer_apply,
            stage=stage,
        )
    raise UpdateError(
        "E_UPDATE_LOCAL_PATH",
        f"本地版本包路径既不是文件也不是目录：{target}",
        hint="选择包含 versions.json 的目录或 .tar.gz / .zip 版本包文件",
        details={"path": str(target)},
    )


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
def check_update(
    *,
    source: Optional[str] = None,
    install_dir: Optional[str] = None,
    current_version: Optional[str] = None,
    platform: Optional[str] = None,
    arch: Optional[str] = None,
) -> dict[str, Any]:
    """只查版：不动任何文件。GUI GET / CLI ``--check-only`` 用。"""
    return run_update(
        source=source,
        install_dir=install_dir,
        current_version=current_version,
        platform=platform,
        arch=arch,
        check_only=True,
    )


def run_update(
    *,
    source: Optional[str] = None,
    install_dir: Optional[str] = None,
    data_dir: Optional[str] = None,
    current_version: Optional[str] = None,
    check_only: bool = False,
    force: bool = False,
    platform: Optional[str] = None,
    arch: Optional[str] = None,
    defer_apply: bool = False,
    stage: Optional[ProgressFn] = None,
    source_kind: Optional[str] = None,
) -> dict[str, Any]:
    """查版并在需要时更新；返回结果 dict（含 ``warnings``）。

    ``defer_apply=True`` 只做「准备」（暂存目录里下载/校验/解包/建 venv），把切换
    留给进程退出后的 :func:`apply_staged`；GUI 的 job 用这个模式。默认
    （``defer_apply=False``）立即切换，CLI ``toxlib update`` 用这个模式。

    ``platform`` / ``arch`` 缺省时用 :func:`host_platform` 的检测值；测试与跨平台
    发布验收可显式指定（不改变 ``select_asset`` 的默认 mac/arm64）。
    """
    emit = stage or (lambda _message: None)
    config = load_config()
    resolved_source = normalize_source(source or config["source"])
    resolved_install = resolve_install_dir(install_dir)
    resolved_data = Path(_expand(data_dir or config["data_dir"]))
    default_platform, default_arch = host_platform()
    asset_platform = platform or default_platform
    asset_arch = arch or default_arch
    current = (
        current_version
        or (read_version_at(resolved_install) if resolved_install is not None else None)
        or config.get("version")
    )

    emit(f"获取版本清单：{join_url(resolved_source, MANIFEST_NAME)}")
    manifest = fetch_manifest(resolved_source)
    latest = manifest["version"]
    asset = select_asset(
        manifest["assets"], platform=asset_platform, arch=asset_arch
    )
    if asset is None:
        names = ", ".join(str(item.get("name")) for item in manifest["assets"])
        raise UpdateError(
            "E_UPDATE_ASSET",
            f"清单里没有 {asset_platform}/{asset_arch} 资产（有：{names}）",
            details={
                "assets": names,
                "platform": asset_platform,
                "arch": asset_arch,
            },
        )

    available = is_newer(latest, current) or (force and current is not None)
    result: dict[str, Any] = {
        "current_version": current,
        "latest_version": latest,
        "update_available": available,
        "check_only": check_only,
        "updated": False,
        "force": force,
        "defer_apply": defer_apply,
        "install_dir": str(resolved_install) if resolved_install is not None else "",
        "source": resolved_source,
        "asset": {
            "name": asset.get("name"),
            "size": asset.get("size"),
            "sha256": asset.get("sha256"),
            "platform": asset.get("platform"),
            "arch": asset.get("arch"),
        },
        "tag_name": manifest.get("tag_name"),
        "notes": manifest.get("notes") or "",
        "release_notes": manifest.get("notes") or "",
        # b-712：清单里「本版本已解决的反馈 id」；老清单纯空列表。
        "resolved_feedback_ids": list(manifest.get("resolved_feedback_ids") or []),
        "warnings": [],
    }

    if not available:
        result["notes"] = "已是最新版本"
        result["pending_apply"] = False
        return result
    if check_only:
        result["notes"] = f"有新版本：{current or '未知'} → {latest}"
        return result

    if resolved_install is None:
        raise UpdateError(
            "E_UPDATE_NOT_INSTALLED",
            "找不到 toxlib 安装目录，无法更新",
            hint="设置 TOXLIB_HOME / TOXLIB_INSTALL_DIR 指向安装根，或重新运行安装器",
        )
    if not resolved_install.is_dir():
        raise UpdateError(
            "E_UPDATE_NOT_INSTALLED",
            f"安装目录不存在：{resolved_install}",
            hint="先运行安装器完成首次安装",
            details={"install_dir": str(resolved_install)},
        )

    cache_name = str(asset.get("name"))
    emit(f"下载安装包：{join_url(resolved_source, cache_name)}")
    archive = download_asset(resolved_source, asset, resolved_data / "cache" / cache_name)
    result = prepare_update(
        result, data_dir=str(resolved_data), archive=archive, stage=emit
    )
    if source_kind:
        result["source_kind"] = source_kind
        if isinstance(result.get("staged"), dict):
            result["staged"]["source_kind"] = source_kind

    if defer_apply:
        def change(state: dict[str, Any]) -> None:
            state["staged"] = result["staged"]
            state["predownload"] = {
                "version": latest,
                "state": "downloaded",
                "archive": str(archive),
                "at": _now_utc(),
            }

        mutate_update_state(change)
        result["notes"] = f"已准备好 {latest}，重启后生效"
        return result

    applied = apply_staged(install_dir=str(resolved_install), staged=result["staged"], stage=emit)
    result.update(applied)
    result.pop("staged", None)
    result["notes"] = f"已更新：{current or '未知'} → {latest}"
    return result
