#!/usr/bin/env python3
"""toxlib 首装下载器（Windows，b-919，分发施工批②）。

**与批①的 ``dist/toxlib/``（onedir 薄壳）是两件东西**：

- ``toxlib.exe``（软件本体薄壳）只启动已装好的环境，不下载、不装依赖；
- ``toxlib-installer.exe``（本文件）一次性把整套环境装出来：查版 → 下载 → 校验 →
  解包 → Python/venv/依赖 → R+drc → 薄壳 → CLI → skill → 写 installer.json。

对标 ``tools/mac/installer/ToxlibInstaller.swift`` 的六步编排与 0/1/2 退出码。
**纯标准库**（含 tkinter）：不 import 第三方、不 import 项目代码——首装时目标机
还没有源码可 import。

两种入口、**同一套步骤**：

- 无 ``--yes``：tkinter 图形界面，**单窗口两状态**——先显示「选项页」（安装目录 /
  安装 skill / 桌面快捷方式 / 高级里的发布源），**点「开始安装」之前不下载、不落盘**；
  点开始后切到进度页（进度条 + 日志区 + 取消）。b-936 之前是打开即自动开装，已废弃；
- ``--yes``：非交互，跑完全相同的 ``run_steps``，日志打到 stdout 并同时写 ``--log-file``。

exe 用 PyInstaller ``--windowed`` 构建（b-929）：Windows **根本不分配控制台**，任何默认
终端下双击都不会有黑框。代价是 ``sys.stdout`` / ``sys.stderr`` 可能是 ``None``——启动最早期
用 ``AttachConsole`` 接管父控制台（从终端 / 自动化跑时可用；双击时失败则静默降级为黑洞流），
``--help`` 在无控制台时改为显示在 tkinter 窗口里。进度输出始终另写 ``--log-file``
（默认 ``<安装根>\\install.log``），不依赖 stdout 重定向。

安装逻辑全在 ``run_steps`` / ``step_*``，GUI 只负责起线程、贴日志、更新进度条——
不把安装逻辑写进事件处理（Mac 的 InstallerGUI 把二进制当子进程跑，是同一原则）。

可复用的网络/清单函数从 ``adapters/updater.py`` **复制**而来（首装时 import 不到
项目代码）；文件:行号见各函数上方注释。updater 的 POSIX 专属部分（run_update /
_find_uv / _python_for_venv / _rebuild_venv / tar 解包）**不复制**，Windows 另写。
"""

from __future__ import annotations

import argparse
import errno
import functools
import hashlib
import http.client
import json
import os
import queue
import re
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
import pathlib
from datetime import timezone
from email.utils import parsedate_to_datetime

Path = pathlib.Path
PurePosixPath = pathlib.PurePosixPath

# 安装器自身版本；build-installer.py 会断言它与 core/version.py 的
# TOOL_VERSION_NUMBER 一致（照 Mac build-installer.sh 的做法，防版本漂移）。
INSTALLER_VERSION = "1.2.3"

DEFAULT_SOURCE = "https://github.com/likkj/toxlib/releases/latest/download"
MANIFEST_NAME = "versions.json"
DEFAULT_CONFIG_PATH = "~/.toxlib/installer.json"
DEFAULT_DATA_DIR = "~/.toxlocal"
DEFAULT_SKILL_SOURCE_DIR = "~/.toxlib/skill-source/toxlib"
PYWEBVIEW_VERSION = "6.2.1"

TUNA_PYPI = "https://pypi.tuna.tsinghua.edu.cn/simple"
ALIYUN_PYPI = "https://mirrors.aliyun.com/pypi/simple"

#: python-build-standalone 的 **Windows x64** 资产（实测 NJU/USTC 镜像存在）。
PYTHON_TARBALL_NAME = (
    "cpython-3.12.16+20261211-x86_64-pc-windows-msvc-install_only_stripped.tar.gz"
)
PBS_PRIMARY = (
    "https://mirror.nju.edu.cn/github-release/astral-sh/python-build-standalone/"
    "LatestRelease/" + PYTHON_TARBALL_NAME
)
PBS_FALLBACK = (
    "https://mirrors.ustc.edu.cn/github-release/astral-sh/python-build-standalone/"
    "LatestRelease/" + PYTHON_TARBALL_NAME
)
#: PBS 官方 release（astral-sh/python-build-standalone tag 20261211）的 SHA256SUMS。
PBS_SHA256 = "7e10570ab4d0c7b21560f86ddf8b2214f4192a9ec4428c57b8250adab68755cd"

#: R 用 CRAN 官方 Windows 安装器（Inno Setup），/CURRENTUSER 免管理员。
R_INSTALLER_NAME = "R-4.6.2-win.exe"
R_PRIMARY = (
    "https://mirrors.tuna.tsinghua.edu.cn/CRAN/bin/windows/base/" + R_INSTALLER_NAME
)
R_FALLBACK = "https://mirrors.ustc.edu.cn/CRAN/bin/windows/base/" + R_INSTALLER_NAME
CRAN_PRIMARY = "https://mirrors.tuna.tsinghua.edu.cn/CRAN"
CRAN_FALLBACK = "https://mirrors.ustc.edu.cn/CRAN"
#: CRAN 官方仅发布 MD5（md5sum.R-4.6.2.txt），未发布 sha256；这里 pin 官方 MD5 并在
#: 下载后校验。若后续上游发布 sha256，再补 R_INSTALLER_SHA256 并同时校验。
R_INSTALLER_MD5 = "d01b7413cce5540a35eaf8295ef32197"

#: 下载/重试参数：connect 短超时 + read 长超时；可重试错误按指数退避。
CONNECT_TIMEOUT = 20.0
READ_TIMEOUT = 120.0
RETRY_BACKOFF_INITIAL = 0.5
RETRY_BACKOFF_CAP = 30.0
#: 无持久进展的失败最多重试次数（共 1 + 4 次尝试，等待 0.5→1→2→4s）。
RETRY_MAX_FAILURES = 4
DOWNLOAD_CHUNK_SIZE = 1024 * 1024

#: Windows 文件占用（PermissionError / EACCES / EPERM / EBUSY / WinError 5/32）退避重试。
FILE_RETRY_INITIAL = 0.1
FILE_RETRY_MAX_DELAY = 1.6
FILE_RETRY_TOTAL_SECONDS = 60.0

EXIT_OK = 0
EXIT_FAIL = 1
EXIT_USAGE = 2

_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_DOWNLOAD_LOCKS: dict[str, threading.Lock] = {}
_DOWNLOAD_LOCKS_GUARD = threading.Lock()


class InstallerError(Exception):
    """安装失败（中文文案；main 捕获后打印并退 1，不甩 traceback）。"""


# --------------------------------------------------------------------------- #
# 控制台 / 日志：--windowed 构建没有控制台，stdout 可能是 None（b-929）
# --------------------------------------------------------------------------- #
_HAS_STDOUT = True


class _NullStream:
    """没有控制台且接管失败时的黑洞流：保证 ``print`` / ``argparse`` 不抛异常。"""

    def write(self, text: str) -> int:
        return len(text)

    def flush(self) -> None:
        pass

    def isatty(self) -> bool:
        return False

    def writable(self) -> bool:
        return True

    def readable(self) -> bool:
        return False


def _ensure_stdio() -> bool:
    """``--windowed`` 下补上 stdio：接管父控制台，失败则降级为黑洞。

    双击启动时父进程没有控制台，``AttachConsole`` 失败 —— 这里**不** ``AllocConsole``，
    所以不会凭空冒出黑框（b-927 实测 ``SW_HIDE`` 在本机藏不住 Windows Terminal）。
    从终端 / 自动化运行时父进程有控制台，接管后 ``--yes`` 的 stdout 照常可重定向。
    返回是否有可用的 stdout。
    """
    global _HAS_STDOUT
    if sys.stdout is not None and sys.stderr is not None:
        _HAS_STDOUT = True
        return True
    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.kernel32.AttachConsole(-1)  # ATTACH_PARENT_PROCESS
            if sys.stdout is None:
                sys.stdout = open(  # noqa: SIM115 - 进程级常驻，不在这里关
                    "CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1
                )
            if sys.stderr is None:
                sys.stderr = open(  # noqa: SIM115
                    "CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1
                )
            if sys.stdin is None:
                try:
                    sys.stdin = open(  # noqa: SIM115
                        "CONIN$", "r", encoding="utf-8", errors="replace"
                    )
                except OSError:
                    pass
        except Exception:  # noqa: BLE001 - 接管失败必须降级，不许抛异常
            pass
    if sys.stdout is None:
        sys.stdout = _NullStream()  # type: ignore[assignment]
    if sys.stderr is None:
        sys.stderr = _NullStream()  # type: ignore[assignment]
    _HAS_STDOUT = not isinstance(sys.stdout, _NullStream)
    return _HAS_STDOUT


def _open_log_file(path: Path):
    """打开日志文件（行缓冲）；失败只提示并返回 ``None``，不影响安装。"""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        return path.open("w", encoding="utf-8", buffering=1)
    except OSError as exc:
        print(f"提示：无法写入日志文件 {path}（{exc}）", file=sys.stderr, flush=True)
        return None


def _has_flag(argv: list[str], *names: str) -> bool:
    return any(item in names for item in argv)


def _show_help_window(parser: argparse.ArgumentParser) -> int:
    """无控制台（双击）时 ``--help`` 不能静默：帮助显示在 tkinter 窗口里，退 0。"""
    text = parser.format_help()
    try:
        import tkinter as tk
        from tkinter import scrolledtext

        app = tk.Tk()
        app.title(f"toxlib 首装下载器 {INSTALLER_VERSION} · 帮助")
        app.geometry("780x600")
        tk.Label(
            app,
            text="从终端运行 toxlib-installer.exe --help > help.txt 可把帮助保存到文件。",
            anchor="w",
        ).pack(fill="x", padx=12, pady=(10, 4))
        box = scrolledtext.ScrolledText(app, wrap="word")
        box.pack(fill="both", expand=True, padx=12, pady=(0, 8))
        box.insert("1.0", text)
        box.configure(state="disabled")
        tk.Button(app, text="关闭", width=10, command=app.destroy).pack(pady=(0, 12))
        app.mainloop()
        return EXIT_OK
    except Exception:  # noqa: BLE001 - tkinter 也不可用时写日志兜底
        fallback = Path(_default_install_root()) / "install-help.txt"
        try:
            fallback.parent.mkdir(parents=True, exist_ok=True)
            fallback.write_text(text, encoding="utf-8")
            print(f"帮助已写入 {fallback}", file=sys.stderr, flush=True)
        except OSError:
            pass
        return EXIT_OK


# --------------------------------------------------------------------------- #
# 网络 / 清单：从 adapters/updater.py 复制（首装时 import 不到项目代码）
# --------------------------------------------------------------------------- #
def _expand(path: str) -> str:
    return os.path.expanduser(path)


def config_path() -> Path:
    """安装器配置位置（复制自 updater.py:124-126）。"""
    return Path(_expand(os.environ.get("TOXLIB_INSTALLER_CONFIG") or DEFAULT_CONFIG_PATH))


def normalize_source(source: str) -> str:
    value = (source or "").strip()
    while len(value) > 1 and value.endswith("/"):
        value = value[:-1]
    return value


def join_url(base: str, name: str) -> str:
    """``source`` 与资产名拼 URL（复制自 updater.py:169-173）。"""
    b = normalize_source(base)
    n = (name or "").lstrip("/")
    return b + "/" + n


def select_asset(
    assets: list[dict], platform: str = "mac", arch: str = "arm64"
) -> dict | None:
    """优先精确匹配 platform/arch；老清单缺字段时按文件名兜底（updater.py:193-207）。"""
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


def _parse_manifest(raw) -> dict:
    """清单校验（复制自 updater.py:226-256；错误类改成 InstallerError）。"""
    if not isinstance(raw, dict):
        raise InstallerError("versions.json 不是 JSON 对象")
    version = raw.get("version")
    assets = raw.get("assets")
    if not isinstance(version, str) or not version:
        raise InstallerError("versions.json 缺 version")
    if not isinstance(assets, list) or not assets:
        raise InstallerError("versions.json 的 assets 为空")
    parsed_assets = [
        item for item in assets if isinstance(item, dict) and item.get("name")
    ]
    if not parsed_assets:
        raise InstallerError("versions.json 没有可用的资产条目")
    return {
        "schema": raw.get("schema") or "",
        "version": version,
        "tag_name": raw.get("tag_name") or f"v{version}",
        "notes": raw.get("notes") or raw.get("body") or "",
        "published_at": raw.get("published_at") or "",
        "assets": parsed_assets,
    }


class _SplitTimeoutHTTPConnection(http.client.HTTPConnection):
    """连接阶段用短超时（CONNECT_TIMEOUT），建立后改用 read 超时。"""

    def __init__(
        self,
        host,
        port=None,
        timeout: float = READ_TIMEOUT,
        *,
        _connect_timeout: float = CONNECT_TIMEOUT,
        **kwargs,
    ) -> None:
        self._read_timeout = timeout
        super().__init__(host, port, timeout=_connect_timeout, **kwargs)

    def connect(self) -> None:
        super().connect()
        if self.sock is not None:
            self.sock.settimeout(self._read_timeout)


class _SplitTimeoutHTTPSConnection(http.client.HTTPSConnection):
    """同 ``_SplitTimeoutHTTPConnection``，用于 HTTPS。"""

    def __init__(
        self,
        host,
        port=None,
        timeout: float = READ_TIMEOUT,
        *,
        _connect_timeout: float = CONNECT_TIMEOUT,
        **kwargs,
    ) -> None:
        self._read_timeout = timeout
        super().__init__(host, port, timeout=_connect_timeout, **kwargs)

    def connect(self) -> None:
        super().connect()
        if self.sock is not None:
            self.sock.settimeout(self._read_timeout)


class _SplitTimeoutHTTPHandler(urllib.request.HTTPHandler):
    def __init__(self, *, connect_timeout: float = CONNECT_TIMEOUT) -> None:
        super().__init__()
        self._connect_timeout = connect_timeout

    def http_open(self, req):
        return self.do_open(
            functools.partial(
                _SplitTimeoutHTTPConnection, _connect_timeout=self._connect_timeout
            ),
            req,
        )


class _SplitTimeoutHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(
        self,
        *,
        connect_timeout: float = CONNECT_TIMEOUT,
        context=None,
        check_hostname=None,
    ) -> None:
        # 与标准库一致：check_hostname 只作用于 HTTPSHandler 持有的 context，
        # 不能透传给 HTTPSConnection.__init__（Python 3.12 不接受该关键字）。
        super().__init__(context=context, check_hostname=check_hostname)
        self._connect_timeout = connect_timeout

    def https_open(self, req):
        return self.do_open(
            functools.partial(
                _SplitTimeoutHTTPSConnection, _connect_timeout=self._connect_timeout
            ),
            req,
            context=self._context,
        )


def _open_url(
    url: str,
    timeout: float = READ_TIMEOUT,
    *,
    connect_timeout: float = CONNECT_TIMEOUT,
):
    """打开 URL：connect 阶段短超时、随后切到 ``timeout``（read 超时）。"""
    handlers = [
        _SplitTimeoutHTTPHandler(connect_timeout=connect_timeout),
        _SplitTimeoutHTTPSHandler(connect_timeout=connect_timeout),
    ]
    opener = urllib.request.build_opener(*handlers)
    return opener.open(url, timeout=timeout)


def _parse_retry_after(value) -> float | None:
    """解析 HTTP ``Retry-After``（秒数或 HTTP-date），返回非负秒数。"""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return max(0.0, float(text))
    except ValueError:
        pass
    try:
        parsed = parsedate_to_datetime(text)
        if parsed is None:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return max(0.0, parsed.timestamp() - time.time())
    except (TypeError, ValueError, OverflowError):
        return None


def _retry_after_seconds(exc: BaseException) -> float | None:
    headers = getattr(exc, "headers", None)
    if headers is None:
        return None
    try:
        return _parse_retry_after(headers.get("Retry-After"))
    except Exception:  # noqa: BLE001 - 头部解析失败不影响主流程
        return None


def _is_retryable_error(exc: BaseException) -> bool:
    """下载错误分类：408/429/5xx、超时、连接重置/失败、短读、临时 DNS 可重试。"""
    if isinstance(exc, InstallerError):
        return False
    if isinstance(exc, (ssl.SSLCertVerificationError, ssl.CertificateError)):
        return False
    if isinstance(exc, urllib.error.HTTPError):
        code = int(getattr(exc, "code", 0) or 0)
        return code in (408, 429) or 500 <= code <= 599
    if isinstance(exc, urllib.error.URLError):
        reason = getattr(exc, "reason", None)
        if isinstance(reason, BaseException):
            return _is_retryable_error(reason)
        return False
    if isinstance(exc, http.client.IncompleteRead):
        return True
    if isinstance(exc, (ConnectionError, TimeoutError, socket.timeout, socket.gaierror)):
        return True
    if isinstance(exc, ssl.SSLError):
        return False
    if isinstance(exc, http.client.HTTPException):
        return False
    return False


def _retry_delay(failure_index: int, retry_after: float | None = None) -> float:
    """第 N 次失败后的等待：0.5→1→2→4s 指数退避，尊重 Retry-After，单次封顶 30s。"""
    base = RETRY_BACKOFF_INITIAL * (2 ** max(0, failure_index - 1))
    delay = min(base, RETRY_BACKOFF_CAP)
    if retry_after is not None:
        delay = max(delay, retry_after)
    return min(delay, RETRY_BACKOFF_CAP)


def _sleep_or_cancel(seconds: float, cancel_event: threading.Event | None) -> None:
    if seconds <= 0:
        return
    if cancel_event is None:
        time.sleep(seconds)
    elif cancel_event.wait(seconds):
        raise InstallerError("已取消（用户请求停止）")


def _is_file_busy_error(exc: BaseException) -> bool:
    """是否属于 Windows 文件占用类错误（可退避重试）。"""
    if isinstance(exc, PermissionError):
        return True
    if isinstance(exc, OSError):
        if exc.errno in (errno.EACCES, errno.EPERM, errno.EBUSY):
            return True
        if getattr(exc, "winerror", None) in (5, 32):
            return True
    return False


def _retry_io(
    func,
    *args,
    cancel_event: threading.Event | None = None,
    total_seconds: float = FILE_RETRY_TOTAL_SECONDS,
    **kwargs,
):
    """有界退避执行文件操作：占用类错误 0.1s 起倍增到 1.6s 上限，总时长约 60s。"""
    start = time.monotonic()
    delay = FILE_RETRY_INITIAL
    while True:
        try:
            return func(*args, **kwargs)
        except OSError as exc:
            if not _is_file_busy_error(exc):
                raise
            elapsed = time.monotonic() - start
            if elapsed >= total_seconds:
                raise
            wait = min(delay, max(0.0, total_seconds - elapsed))
            if cancel_event is not None:
                if cancel_event.wait(wait):
                    raise InstallerError("已取消（用户请求停止）") from exc
            else:
                time.sleep(wait)
            delay = min(delay * 2, FILE_RETRY_MAX_DELAY)


def _discard_file(path: Path | None) -> None:
    if path is None:
        return
    try:
        path.unlink()
    except OSError:
        pass


def _make_temp(dest: Path) -> Path:
    handle_fd, temp_name = tempfile.mkstemp(
        prefix=dest.name + ".", suffix=".part", dir=str(dest.parent)
    )
    os.close(handle_fd)
    return Path(temp_name)


class _RetryExhaustedError(Exception):
    def __init__(self, cause: BaseException) -> None:
        super().__init__(str(cause))
        self.cause = cause


def _download_chunked(
    url: str,
    temp: Path,
    *,
    timeout: float = READ_TIMEOUT,
    connect_timeout: float = CONNECT_TIMEOUT,
    progress=None,
    cancel_event: threading.Event | None = None,
) -> None:
    """把 URL 流式写入 ``temp``，逐块回报字节进度并响应取消。"""
    report = progress or (lambda done, total: None)
    if cancel_event is not None and cancel_event.is_set():
        raise InstallerError("已取消（用户请求停止）")
    with _open_url(url, timeout, connect_timeout=connect_timeout) as response:
        headers = getattr(response, "headers", None)
        raw_total = None
        if headers is not None:
            try:
                raw_total = headers.get("Content-Length")
            except Exception:  # noqa: BLE001
                raw_total = None
        try:
            total = int(raw_total) if raw_total is not None else 0
        except (TypeError, ValueError):
            total = 0
        if total < 0:
            total = 0
        done = 0
        report(0, total)
        with temp.open("wb") as handle:
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise InstallerError("已取消（用户请求停止）")
                chunk = response.read(DOWNLOAD_CHUNK_SIZE)
                if not chunk:
                    break
                handle.write(chunk)
                done += len(chunk)
                report(done, total)
        if total and done != total:
            raise http.client.IncompleteRead(b"", total - done)


def _download_with_retries(
    url: str,
    temp_factory,
    *,
    timeout: float,
    connect_timeout: float,
    progress,
    cancel_event: threading.Event | None,
    log,
    max_retries: int,
) -> Path:
    """单 URL 下载：错误分类 + 指数退避 + Retry-After；返回已写完的临时文件。"""
    failures = 0
    while True:
        temp = temp_factory()
        try:
            _download_chunked(
                url,
                temp,
                timeout=timeout,
                connect_timeout=connect_timeout,
                progress=progress,
                cancel_event=cancel_event,
            )
            return temp
        except InstallerError:
            _discard_file(temp)
            raise
        except Exception as exc:
            _discard_file(temp)
            if cancel_event is not None and cancel_event.is_set():
                raise InstallerError("已取消（用户请求停止）") from exc
            if not _is_retryable_error(exc):
                raise
            failures += 1
            if failures > max_retries:
                raise _RetryExhaustedError(exc) from exc
            delay = _retry_delay(failures, _retry_after_seconds(exc))
            if log is not None:
                log(
                    f"  下载失败（{exc}）；{delay:.1f}s 后重试"
                    f"（第 {failures}/{max_retries} 次重试）"
                )
            _sleep_or_cancel(delay, cancel_event)


def fetch_manifest(source: str, *, timeout: float = 20, retries: int = 2) -> dict:
    """取版本清单（复制自 updater.py:266-283）。"""
    url = join_url(source, MANIFEST_NAME)
    last = None
    for _attempt in range(max(1, retries + 1)):
        try:
            with _open_url(url, timeout) as response:
                data = response.read()
            return _parse_manifest(json.loads(data.decode("utf-8")))
        except InstallerError:
            raise
        except (urllib.error.URLError, OSError, ValueError) as exc:
            last = exc
    raise InstallerError(f"取版本清单失败：{url}（{last}）")


def _hash_file(path: Path, algorithm: str) -> str:
    digest = hashlib.new(algorithm)
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sha256_file(path: Path) -> str:
    return _hash_file(path, "sha256")


def _md5_file(path: Path) -> str:
    return _hash_file(path, "md5")


def _download_lock(dest: Path) -> threading.Lock:
    key = os.path.abspath(str(dest))
    with _DOWNLOAD_LOCKS_GUARD:
        lock = _DOWNLOAD_LOCKS.get(key)
        if lock is None:
            lock = _DOWNLOAD_LOCKS[key] = threading.Lock()
        return lock


def download_asset(
    source: str,
    asset: dict,
    dest: Path,
    *,
    timeout: float = READ_TIMEOUT,
    retries: int = RETRY_MAX_FAILURES,
    ctx: "Context | None" = None,
) -> Path:
    """下载安装包并校验 size + sha256；缓存校验不过则删除重下。"""
    dest = Path(dest)
    with _download_lock(dest):
        return _download_asset(
            source, asset, dest, timeout=timeout, retries=retries, ctx=ctx
        )


def _download_asset(
    source: str,
    asset: dict,
    dest: Path,
    *,
    timeout: float,
    retries: int,
    ctx: "Context | None" = None,
) -> Path:
    url = join_url(source, str(asset["name"]))
    expected_sha = str(asset.get("sha256") or "").lower()
    expected_size = int(asset.get("size") or 0)
    cancel_event = ctx.cancel_event if ctx is not None else None
    log = ctx.log if ctx is not None else None
    progress = ctx.byte_progress if ctx is not None else None
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file():
        if expected_sha and _sha256_file(dest) == expected_sha:
            return dest
        if expected_sha and log is not None:
            log(f"缓存校验失败，删除后重新下载：{dest.name}")
        if expected_sha:
            try:
                _retry_io(dest.unlink, cancel_event=cancel_event)
            except OSError:
                pass
    try:
        temp = _download_with_retries(
            url,
            lambda: _make_temp(dest),
            timeout=timeout,
            connect_timeout=CONNECT_TIMEOUT,
            progress=progress,
            cancel_event=cancel_event,
            log=log,
            max_retries=max(0, int(retries)),
        )
    except _RetryExhaustedError as exc:
        raise InstallerError(f"下载安装包失败：{url}（{exc.cause}）") from exc.cause
    except InstallerError:
        raise
    except Exception as exc:  # noqa: BLE001 - 不可重试错误也转中文提示
        raise InstallerError(f"下载安装包失败：{url}（{exc}）") from exc

    try:
        actual_size = temp.stat().st_size
        if expected_size and actual_size != expected_size:
            raise InstallerError(
                f"安装包大小不符（期望 {expected_size}，实际 {actual_size}）：{url}"
            )
        actual_sha = _sha256_file(temp)
        if expected_sha and actual_sha != expected_sha:
            raise InstallerError(f"安装包 sha256 校验失败：{url}")
        try:
            _retry_io(os.replace, temp, dest, cancel_event=cancel_event)
        except OSError as exc:
            raise InstallerError(f"安装包落盘失败：{dest}（{exc}）") from exc
    except InstallerError:
        _discard_file(temp)
        raise
    return dest


def _download_url_impl(
    url: str,
    dest: Path,
    ctx: "Context",
    *,
    timeout: float,
    retries: int,
    expected_sha256: str | None,
    expected_md5: str | None,
) -> tuple[bool, BaseException | None]:
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if ctx.cancel_event.is_set():
        raise InstallerError("已取消（用户请求停止）")
    try:
        temp = _download_with_retries(
            url,
            lambda: _make_temp(dest),
            timeout=timeout,
            connect_timeout=CONNECT_TIMEOUT,
            progress=ctx.byte_progress,
            cancel_event=ctx.cancel_event,
            log=ctx.log,
            max_retries=max(0, int(retries)),
        )
    except _RetryExhaustedError as exc:
        ctx.log(f"  下载失败（已重试 {max(0, int(retries))} 次）：{exc.cause}")
        return False, exc.cause
    except InstallerError:
        raise
    except Exception as exc:  # noqa: BLE001
        if ctx.cancel_event.is_set():
            raise InstallerError("已取消（用户请求停止）") from exc
        if _is_retryable_error(exc):
            ctx.log(f"  下载失败：{exc}")
        else:
            ctx.log(f"  下载失败（不可重试）：{exc}")
        return False, exc
    try:
        if temp.stat().st_size <= 0:
            raise InstallerError("下载内容为空")
        if expected_sha256:
            actual = _sha256_file(temp)
            if actual != expected_sha256.lower():
                raise InstallerError(
                    f"校验失败（sha256 期望 {expected_sha256.lower()}，实际 {actual}）：{url}"
                )
        if expected_md5:
            actual_md5 = _md5_file(temp)
            if actual_md5 != expected_md5.lower():
                raise InstallerError(
                    f"校验失败（md5 期望 {expected_md5.lower()}，实际 {actual_md5}）：{url}"
                )
        try:
            _retry_io(os.replace, temp, dest, cancel_event=ctx.cancel_event)
        except OSError as exc:
            raise InstallerError(f"落盘失败：{dest}（{exc}）") from exc
        return True, None
    except InstallerError as exc:
        _discard_file(temp)
        ctx.log(f"  {exc}")
        return False, exc
    except OSError as exc:
        _discard_file(temp)
        ctx.log(f"  写入失败：{exc}")
        return False, exc


def download_first(
    urls: list[str],
    dest: Path,
    ctx: "Context",
    *,
    expected_sha256: str | None = None,
    expected_md5: str | None = None,
) -> Path:
    """按顺序尝试多个镜像下载到 ``dest``。

    只复用经过 sha 校验通过的缓存；校验失败删除后重下。每轮每个镜像只试一次
    （失败尽快切下一个镜像），全部镜像失败后再按指数退避重试整轮。
    """
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    candidates = [url for url in (urls or []) if url]
    if not candidates:
        raise InstallerError("下载失败：没有可用的下载地址")
    if dest.is_file() and dest.stat().st_size > 0:
        if expected_sha256 or expected_md5:
            valid = True
            if expected_sha256 and _sha256_file(dest) != expected_sha256.lower():
                valid = False
            if valid and expected_md5 and _md5_file(dest) != expected_md5.lower():
                valid = False
            if valid:
                ctx.log(
                    f"复用缓存：{dest.name}（{dest.stat().st_size} 字节，校验通过）"
                )
                return dest
            ctx.log(f"缓存校验失败，删除后重新下载：{dest.name}")
            try:
                _retry_io(dest.unlink, cancel_event=ctx.cancel_event)
            except OSError as exc:
                raise InstallerError(
                    f"删除校验失败的缓存失败：{dest}（{exc}）"
                ) from exc
        else:
            ctx.log(f"缓存缺少校验值，不复用：{dest.name}")

    failures = 0
    while True:
        retryable_error: BaseException | None = None
        last_error: BaseException | None = None
        for url in candidates:
            ctx.check()
            ctx.log(f"下载：{url}")
            ok, error = _download_url_impl(
                url,
                dest,
                ctx,
                timeout=READ_TIMEOUT,
                retries=0,
                expected_sha256=expected_sha256,
                expected_md5=expected_md5,
            )
            if ok:
                return dest
            last_error = error
            if error is not None and _is_retryable_error(error):
                retryable_error = error
        if ctx.cancel_event.is_set():
            raise InstallerError("已取消（用户请求停止）")
        if retryable_error is None:
            detail = f"（{last_error}）" if last_error is not None else ""
            raise InstallerError(
                f"下载失败（所有镜像均不可用）：{candidates[-1]}{detail}"
            )
        failures += 1
        if failures > RETRY_MAX_FAILURES:
            raise InstallerError(
                f"下载失败（所有镜像均不可用）：{candidates[-1]}（{retryable_error}）"
            )
        delay = _retry_delay(failures, _retry_after_seconds(retryable_error))
        ctx.log(
            f"  所有镜像均失败（{retryable_error}）；{delay:.1f}s 后重试"
            f"（第 {failures}/{RETRY_MAX_FAILURES} 次重试）"
        )
        _sleep_or_cancel(delay, ctx.cancel_event)


def download_url(
    url: str,
    dest: Path,
    ctx: "Context",
    *,
    timeout: float = READ_TIMEOUT,
    retries: int = RETRY_MAX_FAILURES,
    expected_sha256: str | None = None,
    expected_md5: str | None = None,
) -> bool:
    """无清单校验的下载：原子写 ``.part`` → 校验 → 落位。失败返回 False。"""
    ok, _error = _download_url_impl(
        url,
        Path(dest),
        ctx,
        timeout=timeout,
        retries=retries,
        expected_sha256=expected_sha256,
        expected_md5=expected_md5,
    )
    return ok


# --------------------------------------------------------------------------- #
# 解包：zip 安全预检 + bsdtar 解 tar.gz（Windows 自带 tar.exe）
# --------------------------------------------------------------------------- #
def _check_member(name: str, kind: str) -> None:
    """拒绝绝对路径 / 盘符 / 反斜杠 / ``..`` 段（MAC 只查绝对路径与 ..，这里更严）。"""
    if not name:
        raise InstallerError(f"{kind}包含空条目名，拒绝解包")
    if name.startswith("/") or name.startswith("\\"):
        raise InstallerError(f"{kind}包含绝对路径，拒绝解包：{name}")
    if _DRIVE_RE.match(name):
        raise InstallerError(f"{kind}包含盘符路径，拒绝解包：{name}")
    if "\\" in name:
        raise InstallerError(f"{kind}包含反斜杠路径，拒绝解包：{name}")
    if any(part == ".." for part in name.split("/")):
        raise InstallerError(f"{kind}包含 .. 段，拒绝解包：{name}")


def validate_zip(path: Path) -> None:
    try:
        with zipfile.ZipFile(path) as archive:
            for info in archive.infolist():
                _check_member(info.filename, "安装包")
            bad = archive.testzip()
    except (zipfile.BadZipFile, OSError) as exc:
        raise InstallerError(f"无法读取安装包（不是合法 zip）：{exc}") from exc
    if bad:
        raise InstallerError(f"安装包损坏（CRC 校验失败）：{bad}")


def extract_zip(
    path: Path, target: Path, *, cancel_event: threading.Event | None = None
) -> None:
    target = Path(target).resolve()
    target.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path) as archive:
        for info in archive.infolist():
            if cancel_event is not None and cancel_event.is_set():
                raise InstallerError("已取消（用户请求停止）")
            _check_member(info.filename, "安装包")
            dest = target.joinpath(*PurePosixPath(info.filename).parts).resolve()
            if dest != target and target not in dest.parents:
                raise InstallerError(f"安装包条目越界，拒绝解包：{info.filename}")
            if info.is_dir():
                _retry_io(
                    dest.mkdir, parents=True, exist_ok=True, cancel_event=cancel_event
                )
                continue

            def _extract_one(dest=dest, info=info) -> None:
                def _do() -> None:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(info) as src, open(dest, "wb") as out:
                        while True:
                            if cancel_event is not None and cancel_event.is_set():
                                raise InstallerError("已取消（用户请求停止）")
                            chunk = src.read(1024 * 1024)
                            if not chunk:
                                break
                            out.write(chunk)

                try:
                    _retry_io(_do, cancel_event=cancel_event)
                except InstallerError:
                    _discard_file(dest)
                    raise

            _extract_one()


def _tar_executable() -> str:
    """优先用 Windows 自带 ``%SystemRoot%\\System32\\tar.exe``，不存在再回退 PATH。"""
    system_root = os.environ.get("SystemRoot")
    if system_root:
        candidate = Path(system_root) / "System32" / "tar.exe"
        if candidate.is_file():
            return str(candidate)
    return shutil.which("tar") or "tar"


def extract_tar_gz(
    path: Path,
    target: Path,
    strip: int = 1,
    *,
    cancel_event: threading.Event | None = None,
) -> None:
    """用 Windows 自带 bsdtar 解 tar.gz（System32\\tar.exe，Win10 1803+）。

    先 ``tar -tzf`` 列表并逐条做与 zip 相同的路径安全检查，再解包。
    不依赖 PATH 上的裸 ``tar``：优先 ``%SystemRoot%\\System32\\tar.exe``，
    不存在才回退 ``shutil.which("tar")``（b-1071）。解包子进程可被取消中断。
    """
    target.mkdir(parents=True, exist_ok=True)
    tar = _tar_executable()
    rc, listing = _run_capture([tar, "-tzf", str(path)], cancel_event=cancel_event)
    if rc != 0:
        raise InstallerError(f"无法读取 Python 安装包：{listing[-400:]}")
    for line in listing.splitlines():
        name = line.strip()
        if name:
            _check_member(name, "Python 包")
    if cancel_event is not None and cancel_event.is_set():
        raise InstallerError("已取消（用户请求停止）")
    rc = _run(
        [tar, "-xzf", str(path), "-C", str(target), "--strip-components", str(strip)],
        cancel_event=cancel_event,
    )
    if rc != 0:
        raise InstallerError(f"解包 Python 运行时失败（tar 退出码 {rc}）")


# --------------------------------------------------------------------------- #
# 子进程
# --------------------------------------------------------------------------- #
def _command_failure_error(command: list[str], returncode: int, output: str) -> InstallerError:
    detail = _tail(output or "", 1200)
    notes: list[str] = []
    if not detail:
        notes.append("无输出")
    if returncode == 0xC000013A:
        notes.append("进程可能被控制台窗口关闭、Ctrl+C 或安全软件终止")
    note = f"\n（{'；'.join(notes)}）" if notes else ""
    return InstallerError(
        f"命令失败（退出码 {returncode}）：{command[0]}\n{detail}{note}"
    )


def _terminate_process(proc) -> None:
    """取消/超时时终止子进程：先 terminate，等不到再 kill。"""
    try:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2)
    except OSError:
        pass


def _run_cancellable(
    command: list[str],
    *,
    cwd: Path | None = None,
    timeout: float = 600,
    cancel_event: threading.Event | None = None,
) -> tuple[int, str, str]:
    """Popen + 轮询：支持取消与超时，取消时终止子进程并清理。"""
    try:
        proc = subprocess.Popen(
            command,
            cwd=str(cwd) if cwd else None,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except FileNotFoundError as exc:
        raise InstallerError(f"找不到命令：{command[0]}（{exc}）") from exc
    deadline = time.monotonic() + timeout if timeout else None
    while True:
        if cancel_event is not None and cancel_event.is_set():
            _terminate_process(proc)
            raise InstallerError("已取消（用户请求停止）")
        if deadline is not None and time.monotonic() >= deadline:
            _terminate_process(proc)
            raise InstallerError(f"命令超时（{timeout:.0f}s）：{command[0]}")
        try:
            stdout, stderr = proc.communicate(timeout=0.2)
            return proc.returncode, stdout or "", stderr or ""
        except subprocess.TimeoutExpired:
            continue


def _run(
    command: list[str],
    *,
    cwd: Path | None = None,
    timeout: float = 600,
    cancel_event: threading.Event | None = None,
) -> int:
    if cancel_event is not None:
        rc, stdout, stderr = _run_cancellable(
            command, cwd=cwd, timeout=timeout, cancel_event=cancel_event
        )
        if rc != 0:
            raise _command_failure_error(command, rc, stderr + stdout)
        return rc
    try:
        result = subprocess.run(
            command,
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except FileNotFoundError as exc:
        raise InstallerError(f"找不到命令：{command[0]}（{exc}）") from exc
    except subprocess.TimeoutExpired as exc:
        raise InstallerError(f"命令超时（{timeout:.0f}s）：{command[0]}") from exc
    if result.returncode != 0:
        raise _command_failure_error(
            command, result.returncode, (result.stderr or "") + (result.stdout or "")
        )
    return result.returncode


def _run_capture(
    command: list[str],
    *,
    cwd: Path | None = None,
    timeout: float = 600,
    cancel_event: threading.Event | None = None,
) -> tuple[int, str]:
    if cancel_event is not None:
        rc, stdout, stderr = _run_cancellable(
            command, cwd=cwd, timeout=timeout, cancel_event=cancel_event
        )
        return rc, stdout + stderr
    try:
        result = subprocess.run(
            command,
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except FileNotFoundError as exc:
        raise InstallerError(f"找不到命令：{command[0]}（{exc}）") from exc
    except subprocess.TimeoutExpired as exc:
        raise InstallerError(f"命令超时（{timeout:.0f}s）：{command[0]}") from exc
    return result.returncode, (result.stdout or "") + (result.stderr or "")


def _tail(text: str, limit: int) -> str:
    text = (text or "").strip()
    return text[-limit:] if len(text) > limit else text


# --------------------------------------------------------------------------- #
# 运行上下文
# --------------------------------------------------------------------------- #
class Context:
    """一次安装运行所需的全部输入 + 日志/进度/取消钩子（GUI 与 CLI 共用）。"""

    def __init__(
        self,
        *,
        root: Path,
        data_dir: Path,
        skill_source_dir: Path,
        source: str,
        projects: list[str],
        create_claude: bool = False,
        no_skill: bool = False,
        launcher: str | None = None,
        shortcuts: str = "none",
        log_fn=None,
        progress_fn=None,
        byte_progress_fn=None,
    ) -> None:
        self.root = Path(root).expanduser()
        self.data_dir = Path(data_dir).expanduser()
        self.skill_source_dir = Path(skill_source_dir).expanduser()
        self.source = normalize_source(source)
        self.projects = list(projects or [])
        self.create_claude = create_claude
        self.no_skill = no_skill
        self.launcher = launcher
        self.shortcuts = shortcuts
        self.cancel_event = threading.Event()
        self._log_fn = log_fn or (lambda message: print(message, flush=True))
        self._progress_fn = progress_fn or (lambda done, total: None)
        self._byte_progress_fn = byte_progress_fn or (lambda done, total: None)

    def log(self, message: str) -> None:
        self._log_fn(message)

    def progress(self, done: int, total: int) -> None:
        self._progress_fn(done, total)

    def byte_progress(self, done: int, total: int) -> None:
        """当前下载已收字节 / 总字节（total=0 表示未知）。"""
        self._byte_progress_fn(done, total)

    def begin(self, index: int, label: str) -> None:
        self.progress(index - 1, 6)
        self.log(f"[{index}/6] {label} …")

    def end(self, index: int) -> None:
        self.progress(index, 6)
        self.log(f"[{index}/6] 完成")

    def skip(self, index: int, label: str, reason: str) -> None:
        self.progress(index, 6)
        self.log(f"[{index}/6] 跳过 {label}：{reason}")

    def check(self) -> None:
        if self.cancel_event.is_set():
            raise InstallerError("已取消（用户请求停止）")


def _resource_path(name: str) -> Path | None:
    """PyInstaller onefile 解压目录（``sys._MEIPASS``）里的随包文件；开发态无。"""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        candidate = Path(base) / name
        if candidate.is_file():
            return candidate
    return None


def _resource_dir(name: str) -> Path | None:
    """PyInstaller 解压目录里的随包**目录**（b-930：onedir 薄壳是目录不是单文件）。"""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        candidate = Path(base) / name
        if candidate.is_dir():
            return candidate
    return None


# --------------------------------------------------------------------------- #
# 已有安装环境检测（复用依赖，仅更新 toxlib 包）
# --------------------------------------------------------------------------- #
def _same_path(left, right) -> bool:
    try:
        a = os.path.normcase(os.path.abspath(os.path.expanduser(str(left))))
        b = os.path.normcase(os.path.abspath(os.path.expanduser(str(right))))
    except OSError:
        return False
    return a == b


def _read_installer_config() -> dict:
    path = config_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _probe_existing(
    command: list[str],
    *,
    expected: str | None = None,
    timeout: float = 120,
    cancel_event: threading.Event | None = None,
) -> tuple[bool, str]:
    try:
        rc, out = _run_capture(command, timeout=timeout, cancel_event=cancel_event)
    except InstallerError:
        if cancel_event is not None and cancel_event.is_set():
            raise
        return False, ""
    except OSError as exc:
        return False, str(exc)
    ok = rc == 0 and (expected is None or expected in out)
    return ok, out


def detect_existing_environment(ctx: Context) -> dict:
    """探测安装根是否已有可用环境：文件存在 + 轻量探活。"""
    root = ctx.root
    ctx.check()
    result = {
        "root": str(root),
        "config_points_to_root": False,
        "python_runtime_ok": False,
        "venv_ok": False,
        "rscript_ok": False,
        "drc_ok": False,
        "shell_ok": False,
        "reuse_python": False,
        "reuse_r": False,
        "reuse_dependencies": False,
    }
    config = _read_installer_config()
    if config.get("install_dir") and _same_path(config["install_dir"], root):
        result["config_points_to_root"] = True

    python_exe = root / ".python" / "python.exe"
    if python_exe.is_file():
        ok, _out = _probe_existing(
            [str(python_exe), "-c", "import sys; print(sys.version_info[0])"],
            timeout=60,
            cancel_event=ctx.cancel_event,
        )
        result["python_runtime_ok"] = ok

    venv_python = root / ".venv" / "Scripts" / "python.exe"
    if venv_python.is_file():
        ok, _out = _probe_existing(
            [
                str(venv_python),
                "-c",
                "import webview, numpy, matplotlib; print('deps_ok')",
            ],
            expected="deps_ok",
            timeout=180,
            cancel_event=ctx.cancel_event,
        )
        result["venv_ok"] = ok

    rscript = root / "r_portable" / "bin" / "x64" / "Rscript.exe"
    if rscript.is_file():
        ok_r, _out = _probe_existing(
            [str(rscript), "--version"], timeout=60, cancel_event=ctx.cancel_event
        )
        result["rscript_ok"] = ok_r
        if ok_r:
            ok_drc, out_drc = _probe_existing(
                [
                    str(rscript),
                    "--vanilla",
                    "-e",
                    "cat(as.character(packageVersion('drc')))",
                ],
                timeout=180,
                cancel_event=ctx.cancel_event,
            )
            result["drc_ok"] = ok_drc and bool(out_drc.strip())

    result["shell_ok"] = (root / "toxlib" / "toxlib.exe").is_file()
    result["reuse_python"] = result["python_runtime_ok"] and result["venv_ok"]
    result["reuse_r"] = result["rscript_ok"] and result["drc_ok"]
    result["reuse_dependencies"] = result["reuse_python"] and result["reuse_r"]
    return result


# --------------------------------------------------------------------------- #
# 六个步骤
# --------------------------------------------------------------------------- #
def step_package(ctx: Context) -> dict:
    """1/6 安装包：取清单 → 选 windows/x64 → 下载 → 校验 size+sha256 → 安全解 zip。"""
    ctx.begin(1, "获取安装包")
    manifest = fetch_manifest(ctx.source)
    version = manifest["version"]
    asset = select_asset(manifest["assets"], platform="windows", arch="x64")
    if asset is None:
        names = ", ".join(str(item.get("name")) for item in manifest["assets"])
        raise InstallerError(f"清单里没有 windows/x64 资产（有：{names}）")
    ctx.log(f"版本：{version}；资产：{asset.get('name')}")
    dest = ctx.data_dir / "cache" / str(asset["name"])
    ctx.log(f"下载安装包：{join_url(ctx.source, str(asset['name']))}")
    download_asset(ctx.source, asset, dest, ctx=ctx)
    ctx.check()
    ctx.log("校验并解包安装包（zip，含路径安全预检）…")
    validate_zip(dest)
    ctx.check()
    extract_zip(dest, ctx.root, cancel_event=ctx.cancel_event)
    if not (ctx.root / "adapters" / "ui" / "server.py").is_file():
        raise InstallerError(
            f"解包后没有找到源码根标记：{ctx.root}\\adapters\\ui\\server.py"
        )
    ctx.end(1)
    return {"version": version, "asset": str(asset["name"])}


def _ensure_uv(ctx: Context) -> Path:
    target = ctx.root / "uv.exe"
    if target.is_file():
        ctx.log(f"复用 uv：{target}")
        return target
    source: Path | None = None
    embedded = _resource_path("uv.exe")
    explicit = os.environ.get("TOXLIB_UV_EXE")
    found = shutil.which("uv")
    if embedded is not None:
        source = embedded
    elif explicit and Path(explicit).is_file():
        source = Path(explicit)
    elif found:
        source = Path(found)
    if source is None:
        raise InstallerError(
            "安装器里没有内嵌 uv.exe，PATH 里也找不到 uv。请用 build-installer.py 重新构建。"
        )
    try:
        _retry_io(shutil.copy2, source, target, cancel_event=ctx.cancel_event)
    except OSError as exc:
        raise InstallerError(f"复制 uv 失败：{target}（{exc}）") from exc
    ctx.log(f"安装 uv：{target}")
    return target


def step_python(ctx: Context, *, existing: dict | None = None) -> dict:
    """2/6 Python + venv + 依赖：pbs → 解包 → uv venv → uv pip install → import 自检。"""
    existing = existing or {}
    python_dir = ctx.root / ".python"
    python_exe = python_dir / "python.exe"
    venv = ctx.root / ".venv"
    venv_python = venv / "Scripts" / "python.exe"

    if existing.get("python_runtime_ok") and existing.get("venv_ok"):
        ctx.skip(2, "安装 Python 运行时与依赖", "已有可用环境，复用（不重复下载 PBS / 依赖）")
        uv = _ensure_uv(ctx)
        return {"uv": str(uv), "venv_python": str(venv_python)}

    ctx.begin(2, "安装 Python 运行时与依赖")
    uv = _ensure_uv(ctx)

    runtime_ready = (
        bool(existing.get("python_runtime_ok"))
        if existing
        else python_exe.is_file()
    )
    if not runtime_ready:
        archive = ctx.data_dir / "cache" / PYTHON_TARBALL_NAME
        urls = [os.environ.get("TOXLIB_PBS_URL") or PBS_PRIMARY, PBS_FALLBACK]
        download_first(urls, archive, ctx, expected_sha256=PBS_SHA256)
        ctx.check()
        ctx.log("解包 Python 运行时（python-build-standalone）…")
        try:
            extract_tar_gz(
                archive, python_dir, strip=1, cancel_event=ctx.cancel_event
            )
        except InstallerError:
            if ctx.cancel_event.is_set() and python_dir.exists():
                try:
                    shutil.rmtree(python_dir)
                except OSError:
                    pass
            raise
    else:
        ctx.log("复用已有 Python 运行时（跳过 PBS 下载）")
    if not python_exe.is_file():
        raise InstallerError(f"解包后没有找到解释器：{python_exe}")

    venv_ready = bool(existing.get("venv_ok")) if existing else venv_python.is_file()
    if not venv_ready:
        if existing and venv.exists():
            ctx.log("已有虚拟环境探活失败，重建虚拟环境（.venv）…")
            try:
                _retry_io(shutil.rmtree, venv, cancel_event=ctx.cancel_event)
            except OSError as exc:
                raise InstallerError(f"清理损坏的虚拟环境失败：{venv}（{exc}）") from exc
        if not venv_python.is_file():
            ctx.log("创建虚拟环境（uv venv）…")
            _run(
                [str(uv), "venv", "--python", str(python_exe), str(venv)],
                cwd=ctx.root,
                timeout=600,
                cancel_event=ctx.cancel_event,
            )
        if not venv_python.is_file():
            raise InstallerError(f"uv venv 没有生成解释器：{venv_python}")

        rc, _out = _run_capture(
            [str(venv_python), "-c", "import webview, numpy, matplotlib"],
            cancel_event=ctx.cancel_event,
        )
        if rc != 0:
            ctx.log("安装项目依赖（uv pip install -e .[analysis] pywebview）…")
            indexes = [
                os.environ.get("TOXLIB_PYPI_INDEX") or TUNA_PYPI,
                ALIYUN_PYPI,
            ]
            failures = []
            for index in indexes:
                ctx.check()
                try:
                    _run(
                        [
                            str(uv), "pip", "install", "--python", str(venv_python),
                            "--index-url", index, "-e", ".[analysis]",
                            f"pywebview=={PYWEBVIEW_VERSION}",
                        ],
                        cwd=ctx.root,
                        timeout=1800,
                        cancel_event=ctx.cancel_event,
                    )
                    failures = []
                    break
                except InstallerError as exc:
                    failures.append(f"{index}：{exc}")
            if failures:
                raise InstallerError("应用依赖安装失败（所有源）：\n" + "\n".join(failures))

        rc, out = _run_capture(
            [
                str(venv_python),
                "-c",
                "import webview, numpy, matplotlib; print('deps_ok')",
            ],
            cancel_event=ctx.cancel_event,
        )
        if rc != 0 or "deps_ok" not in out:
            raise InstallerError(
                "依赖自检失败（import webview/numpy/matplotlib）：" + _tail(out, 800)
            )
        ctx.log(f"依赖自检通过：{out.strip()}")
    else:
        ctx.log("复用已有虚拟环境与依赖（探活通过，跳过 uv venv / uv pip）")
    ctx.end(2)
    return {"uv": str(uv), "venv_python": str(venv_python)}


def step_r(ctx: Context, *, existing: dict | None = None) -> dict:
    """3/6 R + drc：CRAN 官方安装器静默装到 <root>\\r_portable，drc 装进 R 自带 library。"""
    existing = existing or {}
    rscript = ctx.root / "r_portable" / "bin" / "x64" / "Rscript.exe"
    library = ctx.root / "r_portable" / "library"
    rscript_ready = bool(existing.get("rscript_ok")) if existing else rscript.is_file()
    drc_ready = bool(existing.get("drc_ok")) if existing else (library / "drc").is_dir()

    if rscript_ready and drc_ready:
        ctx.skip(3, "安装 R 与 drc", "已有可用环境，复用（不重复下载 R 安装器与 drc）")
        return {"rscript": str(rscript), "drc": "复用"}

    ctx.begin(3, "安装 R 与 drc")
    if not rscript_ready:
        installer = ctx.data_dir / "cache" / R_INSTALLER_NAME
        urls = [os.environ.get("TOXLIB_R_INSTALLER_URL") or R_PRIMARY, R_FALLBACK]
        download_first(urls, installer, ctx, expected_md5=R_INSTALLER_MD5)
        ctx.check()
        ctx.log("运行 R 安装器（/VERYSILENT /CURRENTUSER，免管理员）…")
        # Inno Setup：/CURRENTUSER 装到当前用户、不弹 UAC；/DIR 指定 <root>\r_portable。
        rc, out = _run_capture(
            [
                str(installer), "/VERYSILENT", "/CURRENTUSER",
                f"/DIR={ctx.root / 'r_portable'}", "/COMPONENTS=main,x64", "/NORESTART",
            ],
            timeout=1800,
            cancel_event=ctx.cancel_event,
        )
        # Inno：0 成功；3010 成功但需重启。其余视为失败。
        if rc not in (0, 3010):
            raise InstallerError(f"R 安装失败（退出码 {rc}）：{_tail(out, 800)}")
    else:
        ctx.log("复用已有 R 运行时（跳过 R 安装器下载与安装）")
    if not rscript.is_file():
        raise InstallerError(f"R 安装后没有找到 Rscript：{rscript}")

    if not (library / "drc").is_dir():
        repos = [os.environ.get("TOXLIB_CRAN_REPO") or CRAN_PRIMARY, CRAN_FALLBACK]
        # dependencies 只取 Depends/Imports/LinkingTo，不要 TRUE（会多拉 Suggests）。
        failures = []
        for repo in repos:
            ctx.check()
            code = (
                f'install.packages("drc", lib="{library.as_posix()}", '
                f'repos="{repo}", '
                'dependencies=c("Depends","Imports","LinkingTo"))'
            )
            ctx.log(f"安装 drc（CRAN：{repo}）…")
            rc, out = _run_capture(
                [str(rscript), "--vanilla", "-e", code],
                timeout=2400,
                cancel_event=ctx.cancel_event,
            )
            if rc == 0 and (library / "drc").is_dir():
                failures = []
                break
            failures.append(f"{repo}：{_tail(out, 600)}")
        if failures:
            raise InstallerError("drc 安装失败（所有 CRAN 镜像）：\n" + "\n".join(failures))
    else:
        ctx.log("drc 已存在，跳过安装")

    rc, out = _run_capture(
        [str(rscript), "--vanilla", "-e", "cat(as.character(packageVersion('drc')))"],
        cancel_event=ctx.cancel_event,
    )
    if rc != 0 or not out.strip():
        raise InstallerError(f"drc 验收失败：{_tail(out, 600)}")
    ctx.log(f"drc 版本：{out.strip()}")
    ctx.end(3)
    return {"rscript": str(rscript), "drc": out.strip()}


def _as_launcher_dir(candidate: Path) -> Path | None:
    """把 onedir 目录或其里的 ``toxlib.exe`` 归一成薄壳目录；否则返回 None。

    **不能**把「随便一个 toxlib.exe 的父目录」当薄壳目录：旧版单文件
    ``dist/toxlib.exe`` 的父目录是 ``dist/``，拷过去会把安装器/uv 一起搬进安装根。
    onedir 的判据是目录里有 ``toxlib.exe``，且从文件入口进来时要求同级有 ``_internal``。
    """
    if candidate.is_dir():
        return candidate if (candidate / "toxlib.exe").is_file() else None
    if candidate.is_file():
        parent = candidate.parent
        if candidate.name.lower() == "toxlib.exe" and (parent / "_internal").is_dir():
            return parent
    return None


def _launcher_source(ctx: Context) -> Path:
    """返回预构建的 onedir 薄壳**目录**（b-930：薄壳是目录，不再是单文件）。"""
    if ctx.launcher:
        candidate = Path(ctx.launcher).expanduser()
        resolved = _as_launcher_dir(candidate)
        if resolved is None:
            raise InstallerError(
                f"--launcher 指定的不是 onedir 薄壳目录（需含 toxlib.exe 与 _internal）：{candidate}"
            )
        return resolved
    embedded = _resource_dir("toxlib")
    if embedded is not None:
        resolved = _as_launcher_dir(embedded)
        if resolved is not None:
            return resolved
    explicit = os.environ.get("TOXLIB_LAUNCHER_EXE")
    if explicit:
        resolved = _as_launcher_dir(Path(explicit))
        if resolved is not None:
            return resolved
    # 开发态回退：仓库 dist/toxlib/（安装器脚本位于 tools/win/installer/）。
    fallback = Path(__file__).resolve().parents[3] / "dist" / "toxlib"
    if (fallback / "toxlib.exe").is_file():
        return fallback
    raise InstallerError(
        "安装器里没有内嵌 toxlib 薄壳目录，也找不到 dist/toxlib/toxlib.exe。"
        "请先构建薄壳再构建安装器。"
    )


def step_shell(ctx: Context) -> dict:
    """4/6 薄壳：拷预构建的 onedir 目录到 ``<root>\\toxlib``，写 exe 同级指针。"""
    ctx.begin(4, "安装软件本体薄壳")
    source = _launcher_source(ctx)
    target = ctx.root / "toxlib"
    # 存量迁移（b-930）：旧版薄壳是根内单文件 toxlib.exe + 根级 installdir.txt。
    # 留着它双击照样把 CWD 停在安装根、照样复现整根 rename 失败，所以安装时清掉。
    legacy_exe = ctx.root / "toxlib.exe"
    if legacy_exe.exists():
        try:
            _retry_io(legacy_exe.unlink, cancel_event=ctx.cancel_event)
            ctx.log(f"已移除旧版单文件薄壳：{legacy_exe}")
        except OSError as exc:
            ctx.log(
                f"提示：未能移除旧版薄壳 {legacy_exe}（{exc}）；"
                "请关闭 toxlib 后手动删除，避免误双击旧版"
            )
    legacy_pointer = ctx.root / "installdir.txt"
    if legacy_pointer.exists():
        try:
            _retry_io(legacy_pointer.unlink, cancel_event=ctx.cancel_event)
        except OSError:
            pass

    def _replace_shell() -> None:
        if target.exists():
            if os.path.islink(str(target)) or (
                hasattr(os.path, "isjunction") and os.path.isjunction(target)
            ):
                if hasattr(os.path, "isjunction") and os.path.isjunction(target):
                    os.rmdir(target)
                else:
                    os.unlink(target)
            else:
                shutil.rmtree(target)
        shutil.copytree(source, target)

    try:
        _retry_io(_replace_shell, cancel_event=ctx.cancel_event)
    except OSError as exc:
        raise InstallerError(f"拷贝薄壳目录失败：{target}（{exc}）") from exc
    exe = target / "toxlib.exe"
    if not exe.is_file():
        raise InstallerError(f"拷贝薄壳失败：{exe}")
    pointer = target / "installdir.txt"
    # 批①的 dist/toxlib/installdir.txt 写的是构建机路径；这里必须重写为安装根。
    try:
        _retry_io(
            pointer.write_text,
            str(ctx.root) + "\n",
            encoding="utf-8",
            cancel_event=ctx.cancel_event,
        )
    except OSError as exc:
        raise InstallerError(f"写入薄壳指针失败：{pointer}（{exc}）") from exc
    ctx.log(f"薄壳：{exe}")
    ctx.log(f"指针：{pointer} → {ctx.root}")
    ctx.end(4)
    return {"toxlib": str(exe), "toxlib_dir": str(target), "installdir": str(pointer)}


def _desktop_dir() -> Path | None:
    """真实桌面目录（尊重 OneDrive 重定向）；纯 ctypes，不引入第三方。"""
    if os.name != "nt":
        return None
    try:
        import ctypes

        buffer = ctypes.create_unicode_buffer(260)
        # CSIDL_DESKTOPDIRECTORY = 0x0010
        if ctypes.windll.shell32.SHGetFolderPathW(None, 0x0010, None, 0, buffer) != 0:
            return None
        text = buffer.value
        return Path(text) if text else None
    except Exception:
        return None


def _ps_quote(text: str) -> str:
    """PowerShell 单引号字符串转义（单引号本身写两次）。"""
    return "'" + str(text).replace("'", "''") + "'"


def _create_desktop_shortcut(ctx: Context, destination: Path | None = None) -> Path | None:
    """在桌面建 ``toxlib.lnk``；起点指向桌面（根外）。失败抛异常，由调用方降级。"""
    target = ctx.root / "toxlib" / "toxlib.exe"
    folder = destination or _desktop_dir()
    if folder is None:
        ctx.log("提示：未找到桌面目录，跳过快捷方式")
        return None
    lnk = folder / "toxlib.lnk"
    # 真实双击 .lnk（Start-in 为空）时 CWD = 快捷方式所在目录（b-928 实测）。
    # 桌面不在安装根内；仍显式写 WorkingDirectory，不依赖空值行为。
    working = folder
    try:
        if working.resolve().is_relative_to(ctx.root.resolve()):
            working = Path(tempfile.gettempdir())
    except OSError:
        pass
    script = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$sc = $ws.CreateShortcut({_ps_quote(str(lnk))}); "
        f"$sc.TargetPath = {_ps_quote(str(target))}; "
        f"$sc.WorkingDirectory = {_ps_quote(str(working))}; "
        "$sc.Description = 'toxlib'; "
        "$sc.Save()"
    )
    completed = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        timeout=60,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if completed.returncode != 0 or not lnk.is_file():
        detail = (completed.stderr or completed.stdout or "").strip()
        raise OSError(f"PowerShell 退出码 {completed.returncode}：{detail[:200]}")
    return lnk


def _maybe_create_shortcut(ctx: Context) -> Path | None:
    """``--shortcuts desktop`` 时才建；任何失败只提示，绝不让安装失败。"""
    if getattr(ctx, "shortcuts", "none") != "desktop":
        return None
    try:
        path = _create_desktop_shortcut(ctx)
    except Exception as exc:  # noqa: BLE001 - 快捷方式是可选增强，失败降级
        ctx.log(f"提示：创建桌面快捷方式失败（{exc}）；安装不受影响")
        return None
    if path is not None:
        ctx.log(f"桌面快捷方式：{path} → {ctx.root / 'toxlib' / 'toxlib.exe'}")
    return path


def step_cli(ctx: Context) -> dict:
    """5/6 CLI：Windows 不需要 shell shim，直接用 .venv\\Scripts\\toxlib.exe。"""
    ctx.begin(5, "检查 CLI 入口")
    cli = ctx.root / ".venv" / "Scripts" / "toxlib.exe"
    if not cli.is_file():
        raise InstallerError(
            f"没有找到 CLI 入口：{cli}（uv pip install -e . 应生成 project.scripts）"
        )
    rc, out = _run_capture(
        [str(cli), "--version"],
        cwd=ctx.root,
        timeout=180,
        cancel_event=ctx.cancel_event,
    )
    if rc != 0:
        raise InstallerError(f"CLI 自检失败（--version 退出码 {rc}）：{_tail(out, 600)}")
    ctx.log(f"CLI：{cli}（{out.strip()}）")
    ctx.end(5)
    return {"cli": str(cli)}


def _install_skill_source(source: Path, destination: Path, ctx: Context) -> None:
    if not (source / "SKILL.md").is_file():
        raise InstallerError(f"找不到 skill 源：{source}")
    if destination.is_symlink():
        raise InstallerError(
            f"{destination} 是软链，不是可刷新的 skill 副本；不覆盖，请先手动清理"
        )
    if destination.exists():
        if not (destination / "SKILL.md").is_file():
            raise InstallerError(
                f"{destination} 已存在但缺 SKILL.md；不覆盖，请先手动清理"
            )
        ctx.log(f"刷新 skill 共享源：{destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)

    def _replace_skill_copy() -> None:
        if destination.exists():
            shutil.rmtree(destination)
        shutil.copytree(source, destination)

    try:
        _retry_io(_replace_skill_copy, cancel_event=ctx.cancel_event)
    except OSError as exc:
        raise InstallerError(f"复制 skill 共享源失败：{destination}（{exc}）") from exc
    ctx.log(f"skill 共享源：{destination}（从 {source} 复制）")


def _link_project_skill(
    project: Path, shared: Path, create_claude: bool, ctx: Context, failures: list[str]
) -> None:
    if not project.is_dir():
        ctx.log(f"[FAIL] 项目根不存在：{project}")
        failures.append(f"项目根不存在：{project}")
        return
    claude_dir = project / ".claude"
    skills_dir = claude_dir / "skills"
    if not skills_dir.is_dir():
        if not claude_dir.is_dir() and not create_claude:
            ctx.log(f"[FAIL] {project} 没有 .claude；加 --create-claude 才会建")
            failures.append(f"{project} 没有 .claude")
            return
        skills_dir.mkdir(parents=True, exist_ok=True)
    dest = skills_dir / "toxlib"
    if dest.exists() or dest.is_symlink():
        try:
            same = os.path.realpath(dest) == os.path.realpath(shared)
        except OSError:
            same = False
        if same:
            ctx.log(f"[ OK ] 已就绪：{dest} → {shared}")
        else:
            ctx.log(f"[FAIL] {dest} 已存在且指向别处；不覆盖")
            failures.append(f"{dest} 冲突")
        return
    # Windows 建目录链接要提权（符号链接）；junction（mklink /J）免提权。
    rc, _out = _run_capture(
        ["cmd", "/c", "mklink", "/J", str(dest), str(shared)],
        cancel_event=ctx.cancel_event,
    )
    if rc == 0:
        ctx.log(f"[ OK ] {dest} → {shared}（junction）")
    else:
        try:
            _retry_io(shutil.copytree, shared, dest, cancel_event=ctx.cancel_event)
        except OSError as exc:
            ctx.log(f"[FAIL] 建链接与复制都失败：{dest}（{exc}）")
            failures.append(f"{dest}：{exc}")
            return
        ctx.log(f"[ OK ] {dest}（junction 不可用，已复制）")


def step_skill(ctx: Context) -> list[str]:
    """6/6 skill：复制到共享源；项目级用 junction（免提权）或复制。"""
    ctx.begin(6, "安装 skill")
    if ctx.no_skill:
        ctx.log("--no-skill：跳过共享源与链接")
        ctx.end(6)
        return []
    source = ctx.root / "tools" / "mac" / "skill" / "toxlib"
    _install_skill_source(source, ctx.skill_source_dir, ctx)
    failures: list[str] = []
    for project in ctx.projects:
        _link_project_skill(
            Path(project).expanduser(), ctx.skill_source_dir, ctx.create_claude, ctx, failures
        )
    if not ctx.projects:
        ctx.log("未指定 --project：skill 只装到共享源，没有建项目级链接")
    ctx.end(6)
    return failures


def write_installer_config(
    ctx: Context, version: str, *, shortcut: Path | None = None
) -> Path:
    """写 ``~/.toxlib/installer.json``（不写的话软件内更新不知道装在哪、从哪更新）。"""
    path = config_path()
    skill_links = [
        str(Path(project).expanduser() / ".claude" / "skills" / "toxlib")
        for project in ctx.projects
    ]
    config = {
        "source": ctx.source,
        "install_dir": str(ctx.root),
        "data_dir": str(ctx.data_dir),
        "skill_source_dir": str(ctx.skill_source_dir),
        "version": version,
        "installed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    if skill_links:
        config["skill_links"] = skill_links
    if shortcut is not None:
        config["shortcut"] = str(shortcut)
    try:
        _retry_io(
            path.parent.mkdir,
            parents=True,
            exist_ok=True,
            cancel_event=ctx.cancel_event,
        )
    except OSError as exc:
        raise InstallerError(f"创建配置目录失败：{path.parent}（{exc}）") from exc
    temp = path.with_name(path.name + ".tmp")
    payload = json.dumps(config, ensure_ascii=False, indent=2) + "\n"
    try:
        _retry_io(
            temp.write_text, payload, encoding="utf-8", cancel_event=ctx.cancel_event
        )
        _retry_io(os.replace, temp, path, cancel_event=ctx.cancel_event)
    except OSError as exc:
        _discard_file(temp)
        raise InstallerError(f"写入安装器配置失败：{path}（{exc}）") from exc
    return path


def _uninstaller_source() -> Path | None:
    """查找随包/构建目录里的独立卸载器 uninstaller.exe。"""
    embedded = _resource_path("uninstaller.exe")
    if embedded is not None:
        return embedded
    explicit = os.environ.get("TOXLIB_UNINSTALLER_EXE")
    if explicit and Path(explicit).is_file():
        return Path(explicit)
    here = Path(__file__).resolve().parent / "uninstaller.exe"
    if here.is_file():
        return here
    fallback = Path(__file__).resolve().parents[3] / "dist" / "uninstaller.exe"
    if fallback.is_file():
        return fallback
    return None


def _install_uninstaller(ctx: Context) -> Path | None:
    """把独立卸载器复制到安装根 ``<root>\\uninstaller.exe``（只放安装目录内）。"""
    source = _uninstaller_source()
    if source is None:
        ctx.log(
            "提示：安装器里没有内嵌 uninstaller.exe，跳过安装卸载器"
            "（请用 build-installer.py 重新构建）"
        )
        return None
    target = ctx.root / "uninstaller.exe"
    try:
        _retry_io(shutil.copy2, source, target, cancel_event=ctx.cancel_event)
    except OSError as exc:
        raise InstallerError(f"复制卸载器失败：{target}（{exc}）") from exc
    ctx.log(f"卸载器：{target}")
    return target


def run_steps(ctx: Context) -> dict:
    """六步串行（GUI 与 --yes 共用这一套实现）。任何一步失败抛 InstallerError。"""
    ctx.root.mkdir(parents=True, exist_ok=True)
    ctx.data_dir.mkdir(parents=True, exist_ok=True)
    ctx.check()
    ctx.log("检测已有安装环境…")
    existing = detect_existing_environment(ctx)
    if existing.get("config_points_to_root"):
        ctx.log("检测到已有安装记录（installer.json 指向当前安装根）")
    if existing["reuse_dependencies"]:
        ctx.log(
            "检测到已有环境，复用依赖，仅更新 toxlib 包"
            "（跳过 Python 运行时与 R/drc 依赖下载）"
        )
    elif any(
        existing.get(key)
        for key in ("python_runtime_ok", "venv_ok", "rscript_ok", "drc_ok", "shell_ok")
    ):
        ctx.log("检测到部分已有环境，仅补齐缺失或损坏的依赖")
    else:
        ctx.log("未检测到可复用的已有环境，执行完整安装")
    package = step_package(ctx)
    ctx.check()
    step_python(ctx, existing=existing)
    ctx.check()
    step_r(ctx, existing=existing)
    ctx.check()
    step_shell(ctx)
    ctx.check()
    step_cli(ctx)
    ctx.check()
    failures = step_skill(ctx)
    config = write_installer_config(ctx, package["version"])
    ctx.log(f"安装器配置已写入：{config}")
    _install_uninstaller(ctx)
    if failures:
        raise InstallerError("skill 步骤有失败：" + "；".join(failures))
    # 六步之外的收尾：可选的桌面快捷方式（失败只提示，绝不影响安装结果）。
    shortcut = _maybe_create_shortcut(ctx)
    if shortcut is not None:
        try:
            write_installer_config(ctx, package["version"], shortcut=shortcut)
        except InstallerError as exc:
            ctx.log(f"提示：记录快捷方式路径失败（{exc}）；安装不受影响")
    return {"ok": True, "version": package["version"], "root": str(ctx.root)}


# --------------------------------------------------------------------------- #
# 入口：--yes（非交互）与 tkinter 图形界面
# --------------------------------------------------------------------------- #
def _format_bytes_size(value: int) -> str:
    value = max(0, int(value or 0))
    if value < 1024:
        return f"{value} B"
    size = float(value)
    for unit in ("KB", "MB", "GB", "TB"):
        size /= 1024.0
        if size < 1024.0 or unit == "TB":
            return f"{size:.2f} {unit}"
    return f"{value} B"


def _format_bytes_progress(done: int, total: int) -> str:
    done = max(0, int(done or 0))
    total = max(0, int(total or 0))
    if total > 0:
        percent = min(100, int(done * 100 / total))
        return (
            f"已下载 {_format_bytes_size(done)} / {_format_bytes_size(total)}"
            f"（{percent}%）"
        )
    return f"已下载 {_format_bytes_size(done)}"


def _make_byte_progress_logger(log, *, interval: float = 1.0):
    """--yes / CLI 模式的字节进度：按时间节流写日志。"""
    state = {"last_time": 0.0, "last_done": -1}

    def report(done: int, total: int) -> None:
        done = max(0, int(done or 0))
        total = max(0, int(total or 0))
        if done == 0:
            state["last_time"] = 0.0
            state["last_done"] = -1
            return
        now = time.monotonic()
        finished = total > 0 and done >= total
        due = state["last_time"] == 0.0 or (now - state["last_time"]) >= interval
        if done != state["last_done"] and (due or finished):
            log(f"  下载进度：{_format_bytes_progress(done, total)}")
            state["last_time"] = now
            state["last_done"] = done

    return report


def run_cli(ctx: Context, log) -> int:
    """``--yes``：进度走 ``log``（stdout + ``--log-file``），不依赖 stdout 重定向。"""
    ctx._log_fn = log  # type: ignore[attr-defined]
    ctx._progress_fn = lambda done, total: None  # type: ignore[attr-defined]
    ctx._byte_progress_fn = _make_byte_progress_logger(log)  # type: ignore[attr-defined]
    try:
        result = run_steps(ctx)
    except InstallerError as exc:
        log(f"\n[FAIL] {exc}", err=True)
        return EXIT_FAIL
    except Exception as exc:  # noqa: BLE001 - 黑框里不甩 traceback
        log(f"\n[FAIL] 意外错误：{exc}", err=True)
        return EXIT_FAIL
    log(f"\n安装完成：toxlib {result['version']} → {result['root']}")
    return EXIT_OK


def _env_truthy(name: str) -> bool:
    value = (os.environ.get(name) or "").strip().lower()
    return value not in ("", "0", "false", "no")


def _env_seconds(name: str) -> float | None:
    value = (os.environ.get(name) or "").strip()
    if not value:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _probe_parent_writable(path: Path) -> str | None:
    """用「建临时文件再删」探测最近一个已存在上级目录是否可写。

    Windows 上 ``os.access`` 不可靠，所以按 b-934 的建议实际建文件再删。
    """
    probe = path
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    if probe.exists() and not probe.is_dir():
        return f"安装目录的上级不是文件夹：{probe}"
    if not probe.exists():
        return f"找不到可用的上级目录：{path}"
    try:
        handle_fd, name = tempfile.mkstemp(prefix=".toxlib-writable-", dir=str(probe))
    except OSError as exc:
        return f"安装目录不可写（{probe}）：{exc}"
    os.close(handle_fd)
    try:
        os.unlink(name)
    except OSError:
        pass
    return None


def _validate_install_root(text: str) -> str | None:
    """选项页校验（b-936）：绝对路径 + 不在 Program Files + 上级可写。返回中文错误或 None。"""
    raw = (text or "").strip()
    if not raw:
        return "安装目录不能为空。"
    path = Path(os.path.expandvars(raw)).expanduser()
    if not path.is_absolute():
        return f"安装目录必须是绝对路径（带盘符，例如 D:\\toxlib）：{raw}"
    if path.exists() and not path.is_dir():
        return f"安装目录已存在但不是文件夹：{path}"
    lowered_parts = [part.lower() for part in path.parts]
    if "program files" in lowered_parts or "program files (x86)" in lowered_parts:
        return (
            "不要安装到 Program Files：那里需要管理员权限，升级时也容易被正在运行的程序占用。\n"
            "请换一个用户可写的目录（例如 D:\\toxlib）。"
        )
    return _probe_parent_writable(path)


def run_gui(ctx: Context, write_line, start_log=None) -> int:
    import tkinter as tk
    from tkinter import filedialog, messagebox, scrolledtext, ttk

    events: "queue.Queue[tuple]" = queue.Queue()
    ctx._log_fn = lambda message: events.put(("log", message))  # type: ignore[attr-defined]
    ctx._progress_fn = lambda done, total: events.put(  # type: ignore[attr-defined]
        ("progress", done, total)
    )
    ctx._byte_progress_fn = lambda done, total: events.put(  # type: ignore[attr-defined]
        ("byte_progress", done, total)
    )

    # 测试缝（b-936）：只在显式设环境变量时生效，双击 / 命令行常规运行零影响。
    # 用法见 b-936 报告；探针脚本在 <DATA>/tmp/b936/。
    test_start = _env_truthy("TOXLIB_INSTALLER_TEST_START")
    test_quiet = _env_truthy("TOXLIB_INSTALLER_TEST_AUTO_CLOSE")
    test_root = os.environ.get("TOXLIB_INSTALLER_TEST_ROOT") or ""
    test_cancel_after = _env_seconds("TOXLIB_INSTALLER_TEST_CANCEL_AFTER")
    test_close_after = _env_seconds("TOXLIB_INSTALLER_TEST_CLOSE_AFTER")

    app = tk.Tk()
    app.title(f"toxlib 首装下载器 {INSTALLER_VERSION}")
    app.geometry("760x620")
    app.minsize(640, 520)
    # --windowed 构建没有控制台，无需再隐藏任何窗口（b-929）。

    state = {"code": EXIT_FAIL, "running": False, "started": False}
    default_root = str(ctx.root)

    options = tk.Frame(app)
    progress = tk.Frame(app)

    # ---------------------------- 选项页 ---------------------------- #
    tk.Label(
        options, text="toxlib 首装下载器", font=("Microsoft YaHei UI", 15, "bold"), anchor="w"
    ).pack(fill="x", padx=14, pady=(12, 2))
    tk.Label(
        options,
        text="选好安装参数后点「开始安装」。在此之前不会下载、也不会写入任何文件。",
        anchor="w",
    ).pack(fill="x", padx=14, pady=(0, 10))

    box = tk.LabelFrame(options, text="安装参数", padx=10, pady=8)
    box.pack(fill="x", padx=14)

    root_row = tk.Frame(box)
    root_row.pack(fill="x", pady=(0, 6))
    tk.Label(root_row, text="安装目录：", width=10, anchor="w").pack(side="left")
    root_var = tk.StringVar(value=str(ctx.root))
    root_entry = tk.Entry(root_row, textvariable=root_var)
    root_entry.pack(side="left", fill="x", expand=True)

    def browse() -> None:
        chosen = filedialog.askdirectory(
            title="选择安装目录", initialdir=root_var.get().strip() or default_root
        )
        if chosen:
            root_var.set(chosen)

    tk.Button(root_row, text="浏览…", width=8, command=browse).pack(side="left", padx=(6, 0))
    tk.Button(
        root_row, text="恢复默认", width=10, command=lambda: root_var.set(default_root)
    ).pack(side="left", padx=(6, 0))

    skill_var = tk.BooleanVar(value=not ctx.no_skill)
    tk.Checkbutton(
        box, text="安装 skill（toxlib 的 Claude skill，推荐）", variable=skill_var, anchor="w"
    ).pack(fill="x")
    shortcut_var = tk.BooleanVar(value=getattr(ctx, "shortcuts", "none") == "desktop")
    tk.Checkbutton(
        box, text="创建桌面快捷方式", variable=shortcut_var, anchor="w"
    ).pack(fill="x")

    advanced_button = tk.Button(options, text="显示高级设置", width=14)
    advanced_button.pack(anchor="w", padx=14, pady=(10, 0))

    advanced = tk.LabelFrame(options, text="高级", padx=10, pady=8)
    source_row = tk.Frame(advanced)
    source_row.pack(fill="x")
    tk.Label(source_row, text="发布源：", width=10, anchor="w").pack(side="left")
    source_var = tk.StringVar(value=ctx.source)
    tk.Entry(source_row, textvariable=source_var).pack(side="left", fill="x", expand=True)
    tk.Label(
        advanced,
        text="一般不需要改。源地址不对会导致下载失败。",
        anchor="w",
        fg="#666666",
    ).pack(fill="x", pady=(4, 0))

    def toggle_advanced() -> None:
        if advanced.winfo_manager():
            advanced.pack_forget()
            advanced_button.configure(text="显示高级设置")
        else:
            advanced.pack(fill="x", padx=14, pady=(6, 0))
            advanced_button.configure(text="隐藏高级设置")

    advanced_button.configure(command=toggle_advanced)

    bottom = tk.Frame(options)
    bottom.pack(side="bottom", fill="x", padx=14, pady=(10, 12))
    start_button = tk.Button(bottom, text="开始安装", width=12)
    start_button.pack(side="left")
    exit_button = tk.Button(bottom, text="退出", width=12, command=lambda: close())
    exit_button.pack(side="left", padx=(8, 0))

    # ---------------------------- 进度页 ---------------------------- #
    tk.Label(
        progress, text="toxlib 首装下载器", font=("Microsoft YaHei UI", 15, "bold"), anchor="w"
    ).pack(fill="x", padx=14, pady=(12, 2))
    info_root = tk.Label(progress, text=f"安装根：{ctx.root}", anchor="w")
    info_root.pack(fill="x", padx=14)
    info_source = tk.Label(progress, text=f"发布源：{ctx.source}", anchor="w")
    info_source.pack(fill="x", padx=14, pady=(0, 8))

    bar = ttk.Progressbar(progress, mode="determinate", maximum=6)
    bar.pack(fill="x", padx=14, pady=(4, 4))

    status = tk.Label(progress, text="准备开始…", anchor="w")
    status.pack(fill="x", padx=14)

    byte_status = tk.Label(progress, text="下载进度：—", anchor="w", fg="#555555")
    byte_status.pack(fill="x", padx=14)

    log_box = scrolledtext.ScrolledText(progress, height=18, state="disabled", wrap="word")
    log_box.pack(fill="both", expand=True, padx=14, pady=8)

    warn = tk.Label(
        progress,
        text="安装过程中请勿关闭此窗口。",
        fg="#b00020",
        font=("Microsoft YaHei UI", 10, "bold"),
        anchor="w",
    )
    warn.pack(fill="x", padx=14)

    buttons = tk.Frame(progress)
    buttons.pack(fill="x", padx=14, pady=(6, 12))
    cancel_button = tk.Button(buttons, text="取消", width=12, state="disabled")
    close_button = tk.Button(buttons, text="关闭", width=12, state="disabled")
    cancel_button.pack(side="left")
    close_button.pack(side="right")

    def append(message: str) -> None:
        write_line(message)  # 界面里看到的每行都同时进日志文件（点开始后才打开）
        log_box.configure(state="normal")
        log_box.insert("end", message + "\n")
        log_box.see("end")
        log_box.configure(state="disabled")

    def worker() -> None:
        try:
            result = run_steps(ctx)
        except InstallerError as exc:
            events.put(("error", str(exc)))
        except Exception as exc:  # noqa: BLE001
            events.put(("error", f"意外错误：{exc}"))
        else:
            events.put(("done", result))

    def start() -> None:
        if state["started"]:
            return
        raw = root_var.get().strip()
        problem = _validate_install_root(raw)
        if problem is not None:
            append(f"[FAIL] {problem}")
            if test_start:
                state["code"] = EXIT_FAIL
                app.after(100, app.destroy)  # 校验失败必须退 1，不能走 close() 的“未开始=0”
                return
            messagebox.showerror("安装目录不可用", problem)
            return
        root = Path(os.path.expandvars(raw)).expanduser()
        try:
            existing = root.is_dir() and any(root.iterdir())
        except OSError:
            existing = False
        if existing and not test_start:
            if not messagebox.askyesno(
                "目录非空",
                f"{root} 已经存在且不是空的。\n"
                "继续会在该目录里解包，不删除其它文件。是否继续？",
            ):
                return
        source = source_var.get().strip()
        ctx.root = root
        if source:
            ctx.source = normalize_source(source)
        ctx.no_skill = not bool(skill_var.get())
        ctx.shortcuts = "desktop" if shortcut_var.get() else "none"

        state["started"] = True
        state["running"] = True
        if start_log is not None:
            start_log(ctx.root)
        info_root.configure(text=f"安装根：{ctx.root}")
        info_source.configure(text=f"发布源：{ctx.source}")
        options.pack_forget()
        progress.pack(fill="both", expand=True)
        cancel_button.configure(state="normal")
        status.configure(text="安装中…")
        append("开始安装…")
        if test_cancel_after is not None:
            app.after(int(test_cancel_after * 1000), cancel)
        threading.Thread(target=worker, daemon=True).start()

    def cancel() -> None:
        ctx.cancel_event.set()
        cancel_button.configure(state="disabled")
        append("正在取消…（立即中断当前下载 / 安装并清理临时文件）")

    def close() -> None:
        if not state["started"]:
            state["code"] = EXIT_OK  # 未点开始就关窗：什么都没发生，不算失败
        app.destroy()

    def simulate_click() -> None:
        """测试缝：模拟用户点「开始安装」（只在 TOXLIB_INSTALLER_TEST_START 时被调度）。"""
        start()

    def drain() -> None:
        try:
            while True:
                item = events.get_nowait()
                kind = item[0]
                if kind == "log":
                    append(item[1])
                elif kind == "progress":
                    bar.configure(value=item[1])
                    status.configure(text=f"进度：{item[1]}/{item[2]}")
                    byte_status.configure(text="下载进度：—")
                elif kind == "byte_progress":
                    byte_status.configure(
                        text=f"下载进度：{_format_bytes_progress(item[1], item[2])}"
                    )
                elif kind == "done":
                    state["code"] = EXIT_OK
                    state["running"] = False
                    bar.configure(value=bar["maximum"])
                    status.configure(text=f"安装完成：toxlib {item[1]['version']}")
                    append("安装完成。")
                    cancel_button.configure(state="disabled")
                    close_button.configure(state="normal")
                    if test_quiet:
                        app.after(50, close)
                    else:
                        messagebox.showinfo(
                            "安装完成",
                            f"toxlib {item[1]['version']} 已安装到：\n{item[1]['root']}",
                        )
                elif kind == "error":
                    state["code"] = EXIT_FAIL
                    state["running"] = False
                    status.configure(text="安装失败")
                    append(f"[FAIL] {item[1]}")
                    cancel_button.configure(state="disabled")
                    close_button.configure(state="normal")
                    if test_quiet:
                        app.after(50, close)
                    else:
                        messagebox.showerror("安装失败", item[1])
        except queue.Empty:
            pass
        if app.winfo_exists():
            app.after(100, drain)

    start_button.configure(command=start)
    cancel_button.configure(command=cancel)
    close_button.configure(command=close)
    app.protocol("WM_DELETE_WINDOW", close)

    options.pack(fill="both", expand=True)
    app.after(100, drain)
    # b-936：不再 app.after(..., start) —— 只有用户点「开始安装」才启动。
    if test_start:
        if test_root:
            root_var.set(test_root)
        app.after(300, simulate_click)
    if test_close_after is not None:
        app.after(int(test_close_after * 1000), close)
    app.mainloop()
    return state["code"]



def _default_install_root() -> str:
    base = os.environ.get("LOCALAPPDATA")
    if base:
        return str(Path(base) / "toxlib")
    return os.path.expanduser("~/toxlib")


def build_parser() -> argparse.ArgumentParser:
    task = argparse.ArgumentParser(
        prog="toxlib-installer",
        description="toxlib 首装下载器（Windows）：一次性把整套环境装出来。",
        epilog="退出码：0 成功；1 失败；2 用法错误。",
    )
    task.add_argument(
        "--source",
        default=DEFAULT_SOURCE,
        help=f"发布源根地址（默认 {DEFAULT_SOURCE}）",
    )
    task.add_argument(
        "--install-root",
        default=_default_install_root(),
        help="安装根（默认 %%LOCALAPPDATA%%\\toxlib；不要放 Program Files）",
    )
    task.add_argument(
        "--data-dir",
        default=DEFAULT_DATA_DIR,
        help=f"本机状态/缓存根（默认 {DEFAULT_DATA_DIR}）",
    )
    task.add_argument(
        "--skill-source-dir",
        default=DEFAULT_SKILL_SOURCE_DIR,
        help=f"skill 共享源目录（默认 {DEFAULT_SKILL_SOURCE_DIR}）",
    )
    task.add_argument(
        "--project", action="append", default=[], help="要链接 skill 的项目根；可重复"
    )
    task.add_argument(
        "--create-claude", action="store_true", help="项目没有 .claude 时允许新建"
    )
    task.add_argument("--no-skill", action="store_true", help="不安装 skill")
    task.add_argument(
        "--launcher", default=None, help="指定预构建的 toxlib 薄壳目录或 toxlib.exe（开发用）"
    )
    task.add_argument(
        "--shortcuts",
        choices=("none", "desktop"),
        default="none",
        help="快捷方式：none 不创建（默认）；desktop 在桌面创建 toxlib.lnk",
    )
    task.add_argument(
        "--log-file",
        default=None,
        help="把进度输出同时写入该文件（默认 <安装根>\\install.log；windowed 下 stdout 可能是空的）",
    )
    task.add_argument("--yes", "-y", action="store_true", help="非交互模式（不弹窗，跑同一套步骤）")
    task.add_argument(
        "--version", action="version", version=f"toxlib-installer {INSTALLER_VERSION}"
    )
    return task


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    # 最早期接上 stdio：windowed 双击时 stdout/stderr 是 None，argparse 会崩。
    _ensure_stdio()
    if not _HAS_STDOUT and _has_flag(raw, "-h", "--help"):
        return _show_help_window(build_parser())
    task = build_parser()
    args = task.parse_args(raw)
    log_path = (
        Path(args.log_file).expanduser()
        if args.log_file
        else Path(args.install_root).expanduser() / "install.log"
    )
    # b-936：GUI 下日志延后到「点开始安装」才打开（否则打开向导就会 mkdir 安装根 + 建
    # install.log，违背「未开始零落盘」）。--yes 仍在 run_cli 之前打开（行为不变）。
    log_state: dict = {"handle": None}

    def open_log(path: Path) -> None:
        if log_state["handle"] is not None:
            return
        log_state["handle"] = _open_log_file(path)

    def write_line(message: str) -> None:
        handle = log_state["handle"]
        if handle is not None:
            handle.write(message + "\n")

    def log(message: str, err: bool = False) -> None:
        if err:
            print(message, file=sys.stderr, flush=True)
        else:
            print(message, flush=True)
        write_line(message)

    ctx = Context(
        root=Path(args.install_root),
        data_dir=Path(args.data_dir),
        skill_source_dir=Path(args.skill_source_dir),
        source=args.source,
        projects=args.project,
        create_claude=args.create_claude,
        no_skill=args.no_skill,
        launcher=args.launcher,
        shortcuts=args.shortcuts,
    )

    def start_log(root: Path) -> None:
        """GUI 点「开始安装」后：日志进显式 --log-file，否则进所选安装根的 install.log。"""
        path = Path(args.log_file).expanduser() if args.log_file else root / "install.log"
        open_log(path)
        log(f"日志文件：{path}")

    try:
        if args.yes:
            open_log(log_path)
            log(f"日志文件：{log_path}")
            return run_cli(ctx, log)
        try:
            return run_gui(ctx, write_line, start_log)
        except InstallerError:
            raise
        except Exception as exc:  # noqa: BLE001 - tkinter 不可用等
            log(f"无法启动图形界面：{exc}", err=True)
            return EXIT_FAIL
    finally:
        if log_state["handle"] is not None:
            log_state["handle"].close()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except InstallerError as exc:  # 兜底：未捕获的安装错误也不甩 traceback
        print(f"toxlib-installer: {exc}", file=sys.stderr)
        raise SystemExit(EXIT_FAIL)
