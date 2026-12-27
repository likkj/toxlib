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
import importlib.util
import json
import os
import queue
import re
import shutil
import socket
import ssl
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import pathlib
from datetime import timezone
from email.utils import parsedate_to_datetime

Path = pathlib.Path
PurePosixPath = pathlib.PurePosixPath

# 安装器自身版本；build-installer.py 会断言它与 core/version.py 的
# TOOL_VERSION_NUMBER 一致（照 Mac build-installer.sh 的做法，防版本漂移）。
INSTALLER_VERSION = "1.8.0"

DEFAULT_SOURCE = "https://github.com/likkj/toxlib/releases/latest/download"
MANIFEST_NAME = "versions.json"
DEFAULT_CONFIG_PATH = "~/.toxlib/installer.json"
#: b-1084：默认数据根统一 ``~/.toxlib``（state/cache/r_portable/skill-source 在其下）；
#: 旧 ``~/.toxlocal`` 仍做兼容读取（不删除）。
DEFAULT_DATA_DIR = "~/.toxlib"
DEFAULT_SKILL_SOURCE_DIR = "~/.toxlib/skill-source/toxlib"
#: b-1216：skill 指纹清单（随包 skill 目录内）与 Windows CLI shim。
SKILL_MANIFEST_NAME = "skill-manifest.json"
CLI_SHIM_NAME = "toxlib.cmd"
CLI_SHIM_MARKER = "rem toxlib cli shim"
DEFAULT_SCAN_ROOT = "~"
PYWEBVIEW_VERSION = "6.2.1"
#: b-1120 A1：薄壳摊平到安装根（toxlib.exe/_internal 与 uninstaller.exe 同级）；
#: 旧 b-930 布局的子目录名（安装时清掉，启动器/卸载器仍兼容识别）。
LAUNCHER_LEGACY_SUBDIR = "toxlib"
LAUNCHER_EXE_NAME = "toxlib.exe"
LAUNCHER_INTERNAL_NAME = "_internal"
LAUNCHER_POINTER_NAME = "installdir.txt"

#: b-1086：项目级 skill 扫描口径（与 Mac 安装器 kProjectMarkers /
#: kOtherAgentProjectDirs / kScanSkipNames 完全一致）。
PROJECT_MARKERS = (".git", "study.toxproj", ".claude")
OTHER_AGENT_PROJECT_DIRS = (
    ".agents/skills",
    ".codex/skills",
    ".gemini/skills",
    ".cursor/skills",
    ".opencode/skills",
    ".continue/skills",
)
SCAN_SKIP_NAMES = frozenset(
    {
        "Library", ".Trash", "node_modules", ".git", ".venv", "venv",
        "__pycache__", ".cache", ".npm", ".cargo", ".rustup", ".toxlocal",
        "Applications", "Pictures", "Music", "Movies", "Public",
    }
)

TUNA_PYPI = "https://pypi.tuna.tsinghua.edu.cn/simple"
ALIYUN_PYPI = "https://mirrors.aliyun.com/pypi/simple"

#: python-build-standalone 的 **Windows x64** 资产（b-1168：pin tag 20261215）。
#: 不要拼滚动别名目录——上游 tag 一滚动，镜像别名里只剩新资产，
#: 固定名字的旧资产就 404；必须走版本化目录 ``/<tag>/<urlencoded asset>``。
PYTHON_PBS_TAG = "20261215"
PYTHON_TARBALL_NAME = (
    f"cpython-3.12.16+{PYTHON_PBS_TAG}-x86_64-pc-windows-msvc-install_only_stripped.tar.gz"
)
#: PBS 官方 20261215 `SHA256SUMS`（x86_64-pc-windows-msvc install_only_stripped）。
PBS_SHA256 = "51ce1061f62891598a63d3adefd55d4e6381ac82f2d2dbc7fe352511789831da"
PYTHON_TARBALL_SIZE = 22404750
#: 版本化多源：NJU → USTC → 官方 GitHub Releases（均在版本 tag 目录下）。
PBS_MIRROR_BASES = (
    "https://mirror.nju.edu.cn/github-release/astral-sh/python-build-standalone",
    "https://mirrors.ustc.edu.cn/github-release/astral-sh/python-build-standalone",
    "https://github.com/astral-sh/python-build-standalone/releases/download",
)


def _pbs_asset_url(base: str, tag: str = PYTHON_PBS_TAG) -> str:
    """版本化目录 URL；资产名里的 ``+`` 编码为 ``%2B``。"""
    return f"{base}/{tag}/{urllib.parse.quote(PYTHON_TARBALL_NAME, safe='')}"


PBS_PRIMARY = _pbs_asset_url(PBS_MIRROR_BASES[0])
PBS_FALLBACK = _pbs_asset_url(PBS_MIRROR_BASES[1])
PBS_OFFICIAL = _pbs_asset_url(PBS_MIRROR_BASES[2])


def pbs_download_urls(override: str | None = None) -> list[str]:
    """Python 运行时候选 URL：TOXLIB_PBS_URL 覆盖首位优先，其后 NJU → USTC → 官方。"""
    raw = override if override is not None else os.environ.get("TOXLIB_PBS_URL")
    urls: list[str] = []
    if raw and str(raw).strip():
        urls.append(str(raw).strip())
    urls.extend(_pbs_asset_url(base) for base in PBS_MIRROR_BASES)
    return list(dict.fromkeys(urls))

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

#: R 目标包（b-1140）：drc 剂量效应 + 混合模型（lme4 / pbkrtest / lmerTest / emmeans）。
#: 与 ``adapters/analysis/r_engine.py`` 的 ``R_TARGET_PACKAGES`` 同一清单（安装器是
#: 独立脚本，不 import 仓内代码）；CRAN 闭包按 Depends/Imports/LinkingTo 补齐。
#: b-1464（C1）：estimability 也是 emmeans 的必需依赖，纳入目标清单使 missing /
#: 重装 / 验收口径一致（此前只探不装）。
R_TARGET_PACKAGES = ("drc", "lme4", "pbkrtest", "lmerTest", "emmeans", "estimability")
#: 逐包探活清单（b-1464：与 R_TARGET_PACKAGES 同口径；记录实际版本不 pin）。
R_PROBE_PACKAGES = R_TARGET_PACKAGES

#: 下载/重试参数：connect 短超时 + read 长超时；可重试错误按指数退避。
CONNECT_TIMEOUT = 20.0
READ_TIMEOUT = 120.0
#: b-1192：总停滞超时——连续 N 秒无字节增长按超时计入重试/切镜像。
#: 可用 TOXLIB_DOWNLOAD_STALL_TIMEOUT 覆盖（秒，仅用于诊断/测试）。
DOWNLOAD_STALL_TIMEOUT = 120.0
#: 长子进程心跳/进度输出间隔（秒）。
HEARTBEAT_INTERVAL = 30.0
RETRY_BACKOFF_INITIAL = 0.5
RETRY_BACKOFF_CAP = 30.0
#: 无持久进展的失败最多重试次数（共 1 + 4 次尝试，等待 0.5→1→2→4s）。
RETRY_MAX_FAILURES = 4
DOWNLOAD_CHUNK_SIZE = 1024 * 1024

#: Windows 文件占用（PermissionError / EACCES / EPERM / EBUSY / WinError 5/32）退避重试。
FILE_RETRY_INITIAL = 0.1
FILE_RETRY_MAX_DELAY = 1.6
FILE_RETRY_TOTAL_SECONDS = 60.0
#: b-1477：文件占用等待日志间隔（秒）；不刷屏、不改变 60s 总预算。
FILE_RETRY_LOG_INTERVAL = 5.0
#: b-1477：Restart Manager 预检最多注册的文件数（防旧目录巨大拖慢启动）。
BUSY_CHECK_MAX_FILES = 2000

#: b-1477：运行时 CJK 安全字体候选（按优先级）；全不命中回退 TkDefaultFont。
CJK_FONT_CANDIDATES = (
    "Microsoft YaHei UI",
    "Microsoft YaHei",
    "微软雅黑",
    "SimSun",
    "宋体",
    "NSimSun",
    "新宋体",
    "Noto Sans CJK SC",
)
CJK_FALLBACK_FONT_FAMILY = "TkDefaultFont"
CJK_TEXT_FONT_SIZE = 10

#: b-1481 W1：WebView2 Runtime 只读检测（只记日志，不自动下载、不阻断安装）。
WEBVIEW2_CLIENT_GUID = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
WEBVIEW2_DOWNLOAD_URL = "https://go.microsoft.com/fwlink/p/?LinkId=2124703"
WEBVIEW2_STATUS_INSTALLED = "installed"
WEBVIEW2_STATUS_MISSING = "missing"
WEBVIEW2_STATUS_UNKNOWN = "unknown"
#: 注册表候选位置：HKLM 64 位 / HKLM WOW6432Node / HKCU（读 EdgeUpdate\\Clients\\{GUID} 的 pv）。
WEBVIEW2_REGISTRY_LOCATIONS = (
    ("HKLM", "SOFTWARE\\Microsoft\\EdgeUpdate\\Clients\\" + WEBVIEW2_CLIENT_GUID),
    (
        "HKLM",
        "SOFTWARE\\WOW6432Node\\Microsoft\\EdgeUpdate\\Clients\\" + WEBVIEW2_CLIENT_GUID,
    ),
    ("HKCU", "SOFTWARE\\Microsoft\\EdgeUpdate\\Clients\\" + WEBVIEW2_CLIENT_GUID),
)

#: b-1481 W3：HKCU ARP 卸载注册项（键名与 uninstaller.py 一致）。
ARP_UNINSTALL_SUBKEY = "Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\toxlib"
ARP_DISPLAY_NAME = "toxlib"

EXIT_OK = 0
EXIT_FAIL = 1
EXIT_USAGE = 2

_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_DOWNLOAD_LOCKS: dict[str, threading.Lock] = {}
_DOWNLOAD_LOCKS_GUARD = threading.Lock()


class InstallerError(Exception):
    """安装失败（中文文案；main 捕获后打印并退 1，不甩 traceback）。"""


class InstallerNonFatalError(InstallerError):
    """核心安装已完成，但非核心步骤（如 skill 建链）有失败；文案区分并提示。"""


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


def _pick_cjk_font_family(available) -> str | None:
    """b-1477：从已安装字体族按候选顺序选首个 CJK 安全族；全不命中返回 None。"""
    normalized: dict[str, str] = {}
    for name in available or ():
        try:
            text = str(name).strip()
        except Exception:  # noqa: BLE001 - 字体枚举项异常直接跳过
            continue
        if text:
            normalized.setdefault(text.casefold(), text)
    for candidate in CJK_FONT_CANDIDATES:
        if candidate.casefold() in normalized:
            return candidate
    return None


def _resolve_cjk_font(root=None) -> tuple[str, bool]:
    """b-1477：用已创建的 Tk root 探测已装字体，返回 ``(family, fallback)``。

    ``fallback=True`` 表示候选全不命中，调用方应回退命名默认字体 ``TkDefaultFont``。
    tkinter 不可用 / families() 异常同样回退，绝不阻塞界面。
    """
    families: list[str] = []
    try:
        import tkinter.font as tkfont

        families = list(tkfont.families(root) if root is not None else tkfont.families())
    except Exception:  # noqa: BLE001 - 探测失败必须降级
        families = []
    picked = _pick_cjk_font_family(families)
    if picked is None:
        return CJK_FALLBACK_FONT_FAMILY, True
    return picked, False


def _cjk_font_option(family: str, size: int = CJK_TEXT_FONT_SIZE):
    """b-1477：给 Text/ScrolledText 的 ``font=`` 参数；回退用命名默认字体。"""
    if not family or family == CJK_FALLBACK_FONT_FAMILY:
        return CJK_FALLBACK_FONT_FAMILY
    return (family, size)


def _show_help_window(parser: argparse.ArgumentParser) -> int:
    """无控制台（双击）时 ``--help`` 不能静默：帮助显示在 tkinter 窗口里，退 0。"""
    text = parser.format_help()
    try:
        import tkinter as tk
        from tkinter import scrolledtext

        app = tk.Tk()
        app.title(f"toxlib 首装下载器 {INSTALLER_VERSION} · 帮助")
        app.geometry("780x600")
        help_font, _help_fallback = _resolve_cjk_font(app)
        tk.Label(
            app,
            text="从终端运行 toxlib-installer.exe --help > help.txt 可把帮助保存到文件。",
            anchor="w",
        ).pack(fill="x", padx=12, pady=(10, 4))
        box = scrolledtext.ScrolledText(
            app, wrap="word", font=_cjk_font_option(help_font)
        )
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


#: b-1168：本地回环主机一律直连，不走显式代理（也不继承环境代理）。
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _is_local_host(host: str | None) -> bool:
    return (host or "").strip().lower() in _LOCAL_HOSTS


def _normalize_proxy_url(raw) -> str | None:
    """校验并归一代理地址：仅 http/https、需主机名与合法端口；空串返回 None。

    允许 ``http://user:pass@host:port`` 形式；返回值供 urllib / 子进程 env 使用，
    错误与日志不得回显原文（用 :func:`_redact_proxy` / :func:`_redact_text`）。
    """
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        parts = urllib.parse.urlsplit(text)
        _ = parts.port
    except ValueError:
        raise InstallerError(
            "代理地址无效：仅支持 http:// 或 https://，端口需在 1-65535"
        ) from None
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https") or not parts.hostname:
        raise InstallerError(
            "代理地址无效：仅支持 http:// 或 https:// 且需包含主机名"
            "（例如 http://127.0.0.1:端口）"
        )
    return text


def _redact_proxy(proxy: str | None) -> str:
    """代理地址去掉用户名密码后的安全形式（日志 / 错误文案用）。"""
    if not proxy:
        return ""
    try:
        parts = urllib.parse.urlsplit(str(proxy))
        host = parts.hostname or ""
        port = f":{parts.port}" if parts.port else ""
        return f"{parts.scheme}://{host}{port}"
    except ValueError:
        return "<proxy>"


def _redact_text(text: str, proxy: str | None) -> str:
    """把文本里的代理原文与用户名/密码替换成脱敏形式。"""
    value = str(text or "")
    if not proxy or not value:
        return value
    value = value.replace(str(proxy), _redact_proxy(proxy))
    try:
        parts = urllib.parse.urlsplit(str(proxy))
    except ValueError:
        return value
    for secret in (parts.password, parts.username):
        if secret:
            value = value.replace(secret, "***")
            value = value.replace(urllib.parse.unquote(secret), "***")
    return value


def _open_url(
    url: str,
    timeout: float = READ_TIMEOUT,
    *,
    connect_timeout: float = CONNECT_TIMEOUT,
    proxy: str | None = None,
):
    """打开 URL：connect 阶段短超时、随后切到 ``timeout``（read 超时）。

    b-1168：``proxy`` 为显式代理（http/https）时对外部地址走 ``ProxyHandler``；
    localhost / 127.0.0.1 / ::1 永远直连；``proxy`` 为空时保持 urllib 默认
    （环境变量 HTTP_PROXY/HTTPS_PROXY 与系统代理）。
    """
    handlers = [
        _SplitTimeoutHTTPHandler(connect_timeout=connect_timeout),
        _SplitTimeoutHTTPSHandler(connect_timeout=connect_timeout),
    ]
    try:
        parsed = urllib.parse.urlsplit(url)
        scheme = parsed.scheme.lower()
        host = parsed.hostname
    except ValueError:
        scheme, host = "", None
    if scheme in ("http", "https"):
        if _is_local_host(host):
            handlers.append(urllib.request.ProxyHandler({}))
        elif proxy:
            handlers.append(
                urllib.request.ProxyHandler({"http": proxy, "https": proxy})
            )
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


def _webview2_version_from_pv(pv) -> str | None:
    """b-1481 W1：pv 非空且非 0.0.0.0 视为已安装，返回版本串。"""
    text = str(pv or "").strip()
    if not text or text == "0.0.0.0":
        return None
    return text


def _winreg_pv_reader(winreg):
    """b-1481 W1：返回 ``reader(hive_name, subkey) -> pv``（缺失抛 FileNotFoundError）。"""
    hives = {
        "HKLM": winreg.HKEY_LOCAL_MACHINE,
        "HKCU": winreg.HKEY_CURRENT_USER,
    }

    def read(hive_name: str, subkey: str):
        hive = hives[hive_name]
        access = winreg.KEY_READ | getattr(winreg, "KEY_WOW64_64KEY", 0)
        try:
            with winreg.OpenKey(hive, subkey, 0, access) as key:
                value, _kind = winreg.QueryValueEx(key, "pv")
                return value
        except OSError:
            if access == winreg.KEY_READ:
                raise
            with winreg.OpenKey(hive, subkey, 0, winreg.KEY_READ) as key:
                value, _kind = winreg.QueryValueEx(key, "pv")
                return value

    return read


def detect_webview2_runtime(*, platform: str | None = None, reader=None) -> dict:
    """b-1481 W1：只读检测 WebView2 Runtime 版本（非阻塞、不抛异常）。

    返回 ``{"status": "installed"|"missing"|"unknown", "version": str|None,
    "location": str|None}``。非 Windows 或 winreg 不可用返回 ``unknown``；全部位置
    读取异常返回 ``unknown``；可读取但无有效 pv（空或 ``0.0.0.0``）返回 ``missing``。
    """
    plat = os.name if platform is None else platform
    if plat != "nt":
        return {"status": WEBVIEW2_STATUS_UNKNOWN, "version": None, "location": None}
    if reader is None:
        try:
            import winreg
        except Exception:  # noqa: BLE001 - 非 Windows/winreg 不可用按未知处理
            return {"status": WEBVIEW2_STATUS_UNKNOWN, "version": None, "location": None}
        reader = _winreg_pv_reader(winreg)
    readable = False
    saw_error = False
    for hive_name, subkey in WEBVIEW2_REGISTRY_LOCATIONS:
        try:
            pv = reader(hive_name, subkey)
        except FileNotFoundError:
            readable = True
            continue
        except Exception:  # noqa: BLE001 - 单个位置失败继续试其它位置
            saw_error = True
            continue
        readable = True
        version = _webview2_version_from_pv(pv)
        if version is not None:
            return {
                "status": WEBVIEW2_STATUS_INSTALLED,
                "version": version,
                "location": f"{hive_name}\\{subkey}",
            }
    if not readable and saw_error:
        return {"status": WEBVIEW2_STATUS_UNKNOWN, "version": None, "location": None}
    return {"status": WEBVIEW2_STATUS_MISSING, "version": None, "location": None}


def format_webview2_log(result: dict) -> str:
    """b-1481 W1：把检测结果转成单行日志文案（已装带版本；缺失/未知给引导链接）。"""
    status = (result or {}).get("status")
    version = (result or {}).get("version")
    if status == WEBVIEW2_STATUS_INSTALLED:
        return f"WebView2 Runtime：已安装（版本 {version or '未知'}）"
    if status == WEBVIEW2_STATUS_MISSING:
        return (
            "[WARN] 未检测到 WebView2 Runtime，toxlib 图形界面可能需要 WebView2 Runtime；"
            f"请安装：{WEBVIEW2_DOWNLOAD_URL}（不自动下载、不阻断安装）"
        )
    return (
        "WebView2 Runtime：无法检测（非 Windows 或注册表不可用）；"
        f"若图形界面无法启动请安装：{WEBVIEW2_DOWNLOAD_URL}"
    )


def log_webview2_status(ctx: Context, result: dict | None = None) -> dict:
    """b-1481 W1：安装流程记录 WebView2 状态（只读、非阻塞、不抛异常）。"""
    if result is None:
        try:
            result = detect_webview2_runtime()
        except Exception as exc:  # noqa: BLE001 - 检测失败按未知降级
            result = {
                "status": WEBVIEW2_STATUS_UNKNOWN,
                "version": None,
                "location": None,
                "error": str(exc),
            }
    try:
        ctx.log(format_webview2_log(result))
    except Exception:  # noqa: BLE001 - 日志失败不影响安装
        pass
    return result


def _restart_manager_file_holders(paths: list[str]) -> list[dict]:
    """b-1477：纯标准库 ctypes 调 Windows Restart Manager 查占用文件的进程。

    返回 ``[{"pid": int, "name": str}, ...]``；非 Windows / 空路径 / 任意 API 失败
    一律返回 ``[]``（降级：调用方仍走 _retry_io 重试与错误提示，不阻塞安装）。
    只读查询，绝不结束任何进程。
    """
    cleaned = [str(p) for p in (paths or ()) if p]
    if not cleaned or os.name != "nt":
        return []
    try:
        import ctypes
        import ctypes.wintypes as wt

        class _RmUniqueProcess(ctypes.Structure):
            _fields_ = [
                ("dwProcessId", wt.DWORD),
                ("ProcessStartTime", wt.FILETIME),
            ]

        class _RmProcessInfo(ctypes.Structure):
            _fields_ = [
                ("Process", _RmUniqueProcess),
                ("strAppName", ctypes.c_wchar * 256),
                ("strServiceShortName", ctypes.c_wchar * 64),
                ("ApplicationType", ctypes.c_int),
                ("AppStatus", wt.ULONG),
                ("TSSessionId", wt.DWORD),
                ("bRestartable", wt.BOOL),
            ]

        dll = ctypes.WinDLL("rstrtmgr.dll", use_last_error=True)
        dll.RmStartSession.argtypes = [
            ctypes.POINTER(wt.DWORD),
            wt.DWORD,
            ctypes.c_wchar_p,
        ]
        dll.RmStartSession.restype = wt.DWORD
        dll.RmRegisterResources.argtypes = [
            wt.DWORD,
            ctypes.c_uint,
            ctypes.POINTER(ctypes.c_wchar_p),
            ctypes.c_uint,
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_void_p,
        ]
        dll.RmRegisterResources.restype = wt.DWORD
        dll.RmGetList.argtypes = [
            wt.DWORD,
            ctypes.POINTER(ctypes.c_uint),
            ctypes.POINTER(ctypes.c_uint),
            ctypes.POINTER(_RmProcessInfo),
            ctypes.POINTER(wt.DWORD),
        ]
        dll.RmGetList.restype = wt.DWORD
        dll.RmEndSession.argtypes = [wt.DWORD]
        dll.RmEndSession.restype = wt.DWORD

        session = wt.DWORD(0)
        session_key = ctypes.create_unicode_buffer(65)
        if dll.RmStartSession(ctypes.byref(session), 0, session_key) != 0:
            return []
        try:
            arr = (ctypes.c_wchar_p * len(cleaned))(*cleaned)
            if (
                dll.RmRegisterResources(
                    session.value, len(cleaned), arr, 0, None, 0, None
                )
                != 0
            ):
                return []
            need = ctypes.c_uint(0)
            count = ctypes.c_uint(0)
            rc = dll.RmGetList(
                session.value,
                ctypes.byref(need),
                ctypes.byref(count),
                None,
                ctypes.byref(wt.DWORD()),
            )
            if rc == 0 and need.value == 0:
                return []
            if rc not in (0, 234):  # ERROR_SUCCESS / ERROR_MORE_DATA
                return []
            if need.value <= 0:
                return []
            n = int(need.value)
            infos = (_RmProcessInfo * n)()
            count = ctypes.c_uint(n)
            rc = dll.RmGetList(
                session.value,
                ctypes.byref(need),
                ctypes.byref(count),
                infos,
                ctypes.byref(wt.DWORD()),
            )
            if rc not in (0, 234):
                return []
            found: list[dict] = []
            for index in range(min(int(count.value), n)):
                found.append(
                    {
                        "pid": int(infos[index].Process.dwProcessId),
                        "name": str(infos[index].strAppName or ""),
                    }
                )
            return found
        finally:
            try:
                dll.RmEndSession(session.value)
            except Exception:  # noqa: BLE001 - 结束会话失败忽略
                pass
    except Exception:  # noqa: BLE001 - 探测失败必须降级
        return []


def _collect_busy_check_files(path: Path, limit: int = BUSY_CHECK_MAX_FILES) -> list[str]:
    """b-1477：收集要注册给 Restart Manager 的文件路径（目录递归、限上限）。"""
    try:
        if path.is_file():
            return [str(path)]
        if path.is_dir():
            files: list[str] = []
            for base, _dirs, names in os.walk(path):
                for name in sorted(names):
                    files.append(os.path.join(base, name))
                    if len(files) >= limit:
                        return files
            return files
    except OSError:
        pass
    return []


def _shell_busy_target_groups(root: Path) -> list[tuple[Path, list[str]]]:
    """b-1477：薄壳目标占用预检分组 ``(展示路径, 注册文件列表)``。

    覆盖根级 ``toxlib.exe``、根级 ``_internal`` 与旧布局 ``<root>\\toxlib`` 目录内文件。
    """
    target_exe = root / LAUNCHER_EXE_NAME
    target_internal = root / LAUNCHER_INTERNAL_NAME
    target_pointer = root / LAUNCHER_POINTER_NAME
    legacy_dir = root / LAUNCHER_LEGACY_SUBDIR
    groups: list[tuple[Path, list[str]]] = []
    if target_exe.is_file():
        groups.append((target_exe, [str(target_exe)]))
    if target_pointer.is_file():
        groups.append((target_pointer, [str(target_pointer)]))
    internal_files = _collect_busy_check_files(target_internal)
    if internal_files:
        groups.append((target_internal, internal_files))
    legacy_files = _collect_busy_check_files(legacy_dir)
    if legacy_files:
        groups.append((legacy_dir, legacy_files))
    return groups


def _detect_shell_file_holders(root: Path) -> list[dict]:
    """b-1477：step_shell 破坏性操作前的只读占用预检；返回 ``[{pid,name,path}]``。"""
    holders: list[dict] = []
    seen: set[tuple] = set()
    for display, files in _shell_busy_target_groups(root):
        try:
            found = _restart_manager_file_holders(files)
        except Exception:  # noqa: BLE001 - 预检失败不阻断
            found = []
        for item in found or ():
            pid = item.get("pid")
            name = item.get("name") or "未知进程"
            key = (pid, name, str(display))
            if key in seen:
                continue
            seen.add(key)
            holders.append({"pid": pid, "name": name, "path": str(display)})
    return holders


def _holders_for_path(path) -> list[dict]:
    """b-1477：针对单个失败路径查询占用进程（展示路径即该路径）。"""
    target = Path(str(path))
    files = _collect_busy_check_files(target) or [str(target)]
    try:
        found = _restart_manager_file_holders(files)
    except Exception:  # noqa: BLE001 - 探测失败降级
        found = []
    result: list[dict] = []
    seen: set[tuple] = set()
    for item in found or ():
        pid = item.get("pid")
        name = item.get("name") or "未知进程"
        if (pid, name) in seen:
            continue
        seen.add((pid, name))
        result.append({"pid": pid, "name": name, "path": str(target)})
    return result


def _format_busy_hint(holders, *, fallback_path=None) -> str:
    """b-1477：占用提示文案（进程名/PID + 路径 + 关闭后重试指引）。"""
    items: list[str] = []
    for item in list(holders or [])[:3]:
        name = item.get("name") or "未知进程"
        pid = item.get("pid")
        pid_text = f"PID {pid}" if pid not in (None, "") else "PID 未知"
        path = item.get("path") or fallback_path or "目标文件"
        items.append(f"进程 {name}（{pid_text}）占用 {path}")
    if items:
        return (
            "检测到 toxlib 正在运行/文件被占用："
            + "；".join(items)
            + "，请关闭后点「重试」或重新运行安装器。"
        )
    if fallback_path:
        return (
            f"文件可能被占用：{fallback_path}；"
            "请关闭正在运行的 toxlib 等占用程序后点「重试」或重新运行安装器。"
        )
    return "请关闭正在运行的 toxlib 等占用程序后点「重试」或重新运行安装器。"


def _retry_io(
    func,
    *args,
    cancel_event: threading.Event | None = None,
    total_seconds: float = FILE_RETRY_TOTAL_SECONDS,
    log=None,
    wait_path=None,
    **kwargs,
):
    """有界退避执行文件操作：占用类错误 0.1s 起倍增到 1.6s 上限，总时长约 60s。

    b-1477：可传 ``log`` 在等待期间每 :data:`FILE_RETRY_LOG_INTERVAL` 秒输出一条
    ``文件被占用，正在等待释放：<路径>``（不改变总时长预算）。
    """
    start = time.monotonic()
    delay = FILE_RETRY_INITIAL
    last_wait_log: float | None = None
    while True:
        try:
            return func(*args, **kwargs)
        except OSError as exc:
            if not _is_file_busy_error(exc):
                raise
            elapsed = time.monotonic() - start
            if elapsed >= total_seconds:
                raise
            if log is not None and (
                last_wait_log is None
                or elapsed - last_wait_log >= FILE_RETRY_LOG_INTERVAL
            ):
                failed = getattr(exc, "filename", None) or wait_path or "目标路径"
                try:
                    log(f"文件被占用，正在等待释放：{failed}")
                except Exception:  # noqa: BLE001 - 日志失败不影响重试
                    pass
                last_wait_log = elapsed
            wait = min(delay, max(0.0, total_seconds - elapsed))
            if cancel_event is not None:
                if cancel_event.wait(wait):
                    raise InstallerError("已取消（用户请求停止）") from exc
            else:
                time.sleep(wait)
            delay = min(delay * 2, FILE_RETRY_MAX_DELAY)


def _rmtree_remove_readonly(func, path, exc) -> None:
    """b-1477：shutil.rmtree ``onexc`` 容错——PermissionError 清只读后重试一次。"""
    if isinstance(exc, PermissionError):
        try:
            os.chmod(path, stat.S_IWRITE)
            func(path)
            return
        except OSError:
            pass
    raise exc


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


def _download_stall_timeout() -> float:
    """当前下载停滞超时（环境变量可覆盖；<=0 关闭）。"""
    raw = (os.environ.get("TOXLIB_DOWNLOAD_STALL_TIMEOUT") or "").strip()
    if raw:
        try:
            return max(0.0, float(raw))
        except ValueError:
            pass
    return float(DOWNLOAD_STALL_TIMEOUT)


def _download_chunked(
    url: str,
    temp: Path,
    *,
    timeout: float = READ_TIMEOUT,
    connect_timeout: float = CONNECT_TIMEOUT,
    stall_timeout: float | None = None,
    progress=None,
    cancel_event: threading.Event | None = None,
    proxy: str | None = None,
) -> None:
    """把 URL 流式写入 ``temp``，逐块回报字节进度并响应取消。

    b-1192：连续 ``stall_timeout`` 秒无字节增长按超时（抛出可重试的 TimeoutError）。
    同时把 socket 读超时压到不超过 stall_timeout，避免单次 read 卡到 READ_TIMEOUT。
    """
    report = progress or (lambda done, total: None)
    if cancel_event is not None and cancel_event.is_set():
        raise InstallerError("已取消（用户请求停止）")
    stall_limit = _download_stall_timeout() if stall_timeout is None else max(0.0, float(stall_timeout))
    read_timeout = timeout
    if stall_limit > 0:
        read_timeout = min(timeout, stall_limit) if timeout else stall_limit
    with _open_url(
        url, read_timeout, connect_timeout=connect_timeout, proxy=proxy
    ) as response:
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
        last_progress = time.monotonic()
        report(0, total)
        with temp.open("wb") as handle:
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise InstallerError("已取消（用户请求停止）")
                if stall_limit > 0 and time.monotonic() - last_progress >= stall_limit:
                    raise TimeoutError(
                        f"下载停滞（连续 {stall_limit:.0f}s 无字节增长）：{url}"
                    )
                try:
                    chunk = response.read(DOWNLOAD_CHUNK_SIZE)
                except (socket.timeout, TimeoutError) as exc:
                    raise TimeoutError(
                        f"下载停滞/读超时（{stall_limit or timeout:.0f}s 无响应）：{url}"
                    ) from exc
                if not chunk:
                    break
                if stall_limit > 0 and time.monotonic() - last_progress >= stall_limit:
                    raise TimeoutError(
                        f"下载停滞（连续 {stall_limit:.0f}s 无字节增长）：{url}"
                    )
                handle.write(chunk)
                done += len(chunk)
                last_progress = time.monotonic()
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
    proxy: str | None = None,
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
                proxy=proxy,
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


def fetch_manifest(
    source: str,
    *,
    timeout: float = 20,
    retries: int = 2,
    proxy: str | None = None,
    cancel_event: threading.Event | None = None,
) -> dict:
    """取版本清单（复制自 updater.py:266-283）；b-1192 支持取消。"""
    url = join_url(source, MANIFEST_NAME)
    last = None
    for attempt in range(max(1, retries + 1)):
        if cancel_event is not None and cancel_event.is_set():
            raise InstallerError("已取消（用户请求停止）")
        try:
            with _open_url(url, timeout, proxy=proxy) as response:
                data = response.read()
            if cancel_event is not None and cancel_event.is_set():
                raise InstallerError("已取消（用户请求停止）")
            return _parse_manifest(json.loads(data.decode("utf-8")))
        except InstallerError:
            raise
        except (urllib.error.URLError, OSError, ValueError) as exc:
            if cancel_event is not None and cancel_event.is_set():
                raise InstallerError("已取消（用户请求停止）") from exc
            last = exc
            if attempt < retries:
                delay = _retry_delay(attempt + 1)
                _sleep_or_cancel(min(delay, 1.0), cancel_event)
    raise InstallerError(
        f"取版本清单失败：{url}（{_redact_text(str(last), proxy)}）"
    )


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
    proxy = getattr(ctx, "proxy", None)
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
            proxy=proxy,
        )
    except _RetryExhaustedError as exc:
        raise InstallerError(
            f"下载安装包失败：{url}（{_redact_text(str(exc.cause), proxy)}）"
        ) from exc.cause
    except InstallerError:
        raise
    except Exception as exc:  # noqa: BLE001 - 不可重试错误也转中文提示
        raise InstallerError(
            f"下载安装包失败：{url}（{_redact_text(str(exc), proxy)}）"
        ) from exc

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
    expected_size: int | None = None,
) -> tuple[bool, BaseException | None]:
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if ctx.cancel_event.is_set():
        raise InstallerError("已取消（用户请求停止）")
    proxy = getattr(ctx, "proxy", None)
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
            proxy=proxy,
        )
    except _RetryExhaustedError as exc:
        ctx.log(
            f"  下载失败（已重试 {max(0, int(retries))} 次）："
            f"{_redact_text(str(exc.cause), proxy)}"
        )
        return False, exc.cause
    except InstallerError:
        raise
    except Exception as exc:  # noqa: BLE001
        if ctx.cancel_event.is_set():
            raise InstallerError("已取消（用户请求停止）") from exc
        message = _redact_text(str(exc), proxy)
        if _is_retryable_error(exc):
            ctx.log(f"  下载失败：{message}")
        else:
            ctx.log(f"  下载失败（不可重试）：{message}")
        return False, exc
    try:
        actual_size = temp.stat().st_size
        if actual_size <= 0:
            raise InstallerError("下载内容为空")
        if expected_size and actual_size != expected_size:
            raise InstallerError(
                f"大小不符（期望 {expected_size} 字节，实际 {actual_size} 字节）：{url}"
            )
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
        ctx.log(f"  {_redact_text(str(exc), proxy)}")
        return False, exc
    except OSError as exc:
        _discard_file(temp)
        ctx.log(f"  写入失败：{_redact_text(str(exc), proxy)}")
        return False, exc


def _all_mirrors_error(
    candidates: list[str],
    attempts: list[tuple[str, str]],
    dest: Path,
) -> str:
    """逐 URL 列出失败原因 + 手动下载/本地包/改用本机 Python 的补救指引。"""
    lines = [f"  - {url}：{reason}" for url, reason in attempts]
    if not lines:
        lines = [f"  - {url}：未知错误" for url in candidates]
    hint = (
        f"手动下载后放到缓存路径：{dest}\n"
        "  或使用本地已下载的 Python 运行时包：CLI 加 --python-archive PATH"
        "（或设环境变量 TOXLIB_PBS_FILE），校验大小与 sha256 后使用；\n"
        "  或改用本机 Python 3.12：CLI 加 --python <python.exe>，"
        "GUI 在「Python / R 依赖」区选择本机 Python 候选。"
    )
    return (
        "下载失败（所有镜像均不可用）：\n"
        + "\n".join(lines)
        + "\n补救："
        + hint
    )


def download_first(
    urls: list[str],
    dest: Path,
    ctx: "Context",
    *,
    expected_sha256: str | None = None,
    expected_md5: str | None = None,
    expected_size: int | None = None,
) -> Path:
    """按顺序尝试多个镜像下载到 ``dest``。

    只复用经过 sha/size 校验通过的缓存；校验失败删除后重下。每轮每个镜像只试一次
    （失败尽快切下一个镜像），全部镜像失败后再按指数退避重试整轮。
    """
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    candidates = [url for url in (urls or []) if url]
    if not candidates:
        raise InstallerError("下载失败：没有可用的下载地址")
    proxy = getattr(ctx, "proxy", None)
    if dest.is_file() and dest.stat().st_size > 0:
        if expected_sha256 or expected_md5:
            valid = True
            actual_size = dest.stat().st_size
            if expected_size and actual_size != expected_size:
                valid = False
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
        attempts: list[tuple[str, str]] = []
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
                expected_size=expected_size,
            )
            if ok:
                return dest
            last_error = error
            reason = _redact_text(str(error), proxy) if error is not None else "未知错误"
            attempts.append((url, reason))
            if error is not None and _is_retryable_error(error):
                retryable_error = error
        if ctx.cancel_event.is_set():
            raise InstallerError("已取消（用户请求停止）")
        if retryable_error is None:
            raise InstallerError(_all_mirrors_error(candidates, attempts, dest))
        failures += 1
        if failures > RETRY_MAX_FAILURES:
            raise InstallerError(_all_mirrors_error(candidates, attempts, dest))
        delay = _retry_delay(failures, _retry_after_seconds(retryable_error))
        ctx.log(
            f"  所有镜像均失败（{_redact_text(str(retryable_error), proxy)}）；"
            f"{delay:.1f}s 后重试"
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
    expected_size: int | None = None,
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
        expected_size=expected_size,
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


def _extract_zip_tree(
    path: Path, staging: Path, *, cancel_event: threading.Event | None = None
) -> None:
    """把 zip 安全解到 staging（不碰最终目标；失败由调用方清 staging）。"""
    staging_root = staging.resolve()
    with zipfile.ZipFile(path) as archive:
        for info in archive.infolist():
            if cancel_event is not None and cancel_event.is_set():
                raise InstallerError("已取消（用户请求停止）")
            _check_member(info.filename, "安装包")
            dest = staging_root.joinpath(*PurePosixPath(info.filename).parts).resolve()
            if dest != staging_root and staging_root not in dest.parents:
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
                except Exception:
                    _discard_file(dest)
                    raise

            _extract_one()


def extract_zip(
    path: Path, target: Path, *, cancel_event: threading.Event | None = None
) -> None:
    """安全解 zip：先完整解到 staging，成功后逐文件落位；失败回滚已落位文件。

    b-1192：不再直接往安装根半写——取消/损坏/落位失败都清理 staging 并回滚，
    目标目录不留半成品。
    """
    if cancel_event is not None and cancel_event.is_set():
        raise InstallerError("已取消（用户请求停止）")
    target = Path(target).resolve()
    target.mkdir(parents=True, exist_ok=True)
    staging = Path(
        tempfile.mkdtemp(prefix=f".{target.name}.staging-", dir=str(target.parent))
    )
    backup = Path(
        tempfile.mkdtemp(prefix=f".{target.name}.backup-", dir=str(target.parent))
    )
    moved: list[Path] = []
    backed_up: list[tuple[Path, Path]] = []
    created_dirs: list[Path] = []
    try:
        _extract_zip_tree(path, staging, cancel_event=cancel_event)
        if cancel_event is not None and cancel_event.is_set():
            raise InstallerError("已取消（用户请求停止）")
        # 提交：先建目录，再备份并原子替换文件；任何一步失败都回滚。
        for directory in sorted(staging.rglob("*")):
            if not directory.is_dir():
                continue
            rel = directory.relative_to(staging)
            dest_dir = target / rel
            if not dest_dir.exists():
                dest_dir.mkdir(parents=True, exist_ok=True)
                created_dirs.append(dest_dir)
        for source in sorted(staging.rglob("*")):
            if source.is_dir():
                continue
            if cancel_event is not None and cancel_event.is_set():
                raise InstallerError("已取消（用户请求停止）")
            rel = source.relative_to(staging)
            dest = target / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.exists() or dest.is_symlink():
                saved = backup / rel
                saved.parent.mkdir(parents=True, exist_ok=True)
                _retry_io(os.replace, dest, saved, cancel_event=cancel_event)
                backed_up.append((saved, dest))
            _retry_io(os.replace, source, dest, cancel_event=cancel_event)
            moved.append(dest)
    except BaseException:
        # 回滚：删本次新落位文件，恢复被覆盖的原文件，删除本次新建空目录。
        for dest in reversed(moved):
            try:
                if dest.exists() or dest.is_symlink():
                    dest.unlink()
            except OSError:
                pass
        for saved, dest in reversed(backed_up):
            try:
                if saved.exists() or saved.is_symlink():
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(saved, dest)
            except OSError:
                pass
        for directory in reversed(created_dirs):
            try:
                directory.rmdir()
            except OSError:
                pass
        raise
    finally:
        shutil.rmtree(staging, ignore_errors=True)
        shutil.rmtree(backup, ignore_errors=True)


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
    b-1192：列表/解包/取消失败时清理半解包目录，不留半成品。
    """
    target = Path(target)
    try:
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
        if cancel_event is not None and cancel_event.is_set():
            raise InstallerError("已取消（用户请求停止）")
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)
        raise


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
    """取消/超时时终止子进程及其进程树（只针对本次启动的 PID）。

    b-1192：Windows 用 ``taskkill /PID <pid> /T /F`` 杀本次启动的整棵进程树
    （uv / R 安装器 / Rscript 会再起子进程），失败回退 terminate/kill；
    POSIX 优先杀进程组（Popen 以 start_new_session 启动）。
    """
    pid = getattr(proc, "pid", None)
    if os.name == "nt" and pid:
        try:
            subprocess.run(
                ["taskkill", "/PID", str(int(pid)), "/T", "/F"],
                capture_output=True,
                timeout=10,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except Exception:  # noqa: BLE001 - taskkill 不可用则回退
            pass
    elif pid and os.name != "nt":
        try:
            import signal

            os.killpg(os.getpgid(int(pid)), signal.SIGTERM)
        except Exception:  # noqa: BLE001
            pass
    try:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass
    except OSError:
        pass


def _collect_after_kill(proc) -> str:
    """终止后尽量收集已产生的输出（用于错误文案与日志）。"""
    try:
        stdout, stderr = proc.communicate(timeout=2)
        return (stdout or "") + (stderr or "")
    except Exception:  # noqa: BLE001
        try:
            proc.kill()
            stdout, stderr = proc.communicate(timeout=2)
            return (stdout or "") + (stderr or "")
        except Exception:  # noqa: BLE001
            return ""


def _proxy_subprocess_env(proxy: str | None) -> dict[str, str] | None:
    """子进程环境：显式代理时注入 HTTP(S)_PROXY（保留 NO_PROXY 等其它变量）。"""
    if not proxy:
        return None
    env = dict(os.environ)
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
        env[key] = proxy
    return env


def _run_cancellable(
    command: list[str],
    *,
    cwd: Path | None = None,
    timeout: float = 600,
    cancel_event: threading.Event | None = None,
    env: dict[str, str] | None = None,
    heartbeat_interval: float = 0.0,
    heartbeat_fn=None,
) -> tuple[int, str, str]:
    """Popen + 轮询：支持取消、超时与心跳；取消/超时终止整棵进程树并收集已输出内容。"""
    popen_kwargs: dict = {}
    if os.name != "nt":
        popen_kwargs["start_new_session"] = True
    try:
        proc = subprocess.Popen(
            command,
            cwd=str(cwd) if cwd else None,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            **popen_kwargs,
        )
    except FileNotFoundError as exc:
        raise InstallerError(f"找不到命令：{command[0]}（{exc}）") from exc
    started = time.monotonic()
    deadline = started + timeout if timeout else None
    last_heartbeat = started
    while True:
        if cancel_event is not None and cancel_event.is_set():
            _terminate_process(proc)
            partial = _collect_after_kill(proc)
            raise InstallerError(
                f"已取消（用户请求停止）：{command[0]}"
                + (f"\n{_tail(partial, 600)}" if partial.strip() else "")
            )
        now = time.monotonic()
        if deadline is not None and now >= deadline:
            _terminate_process(proc)
            partial = _collect_after_kill(proc)
            detail = _tail(partial, 800) if partial.strip() else ""
            message = f"命令超时（{timeout:.0f}s）：{command[0]}"
            if detail:
                message += f"\n{detail}"
            raise InstallerError(message)
        if heartbeat_interval > 0 and heartbeat_fn is not None:
            if now - last_heartbeat >= heartbeat_interval:
                last_heartbeat = now
                try:
                    heartbeat_fn(now - started)
                except Exception:  # noqa: BLE001 - 心跳失败不影响命令
                    pass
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
    env: dict[str, str] | None = None,
    heartbeat_interval: float = 0.0,
    heartbeat_fn=None,
) -> int:
    if cancel_event is not None or heartbeat_interval > 0:
        rc, stdout, stderr = _run_cancellable(
            command,
            cwd=cwd,
            timeout=timeout,
            cancel_event=cancel_event,
            env=env,
            heartbeat_interval=heartbeat_interval,
            heartbeat_fn=heartbeat_fn,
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
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except FileNotFoundError as exc:
        raise InstallerError(f"找不到命令：{command[0]}（{exc}）") from exc
    except subprocess.TimeoutExpired as exc:
        partial = ""
        for stream in (exc.stdout, exc.stderr):
            if isinstance(stream, bytes):
                partial += stream.decode("utf-8", errors="replace")
            elif stream:
                partial += str(stream)
        detail = _tail(partial, 800) if partial.strip() else ""
        raise InstallerError(
            f"命令超时（{timeout:.0f}s）：{command[0]}"
            + (f"\n{detail}" if detail else "")
        ) from exc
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
    env: dict[str, str] | None = None,
    heartbeat_interval: float = 0.0,
    heartbeat_fn=None,
) -> tuple[int, str]:
    if cancel_event is not None or heartbeat_interval > 0:
        rc, stdout, stderr = _run_cancellable(
            command,
            cwd=cwd,
            timeout=timeout,
            cancel_event=cancel_event,
            env=env,
            heartbeat_interval=heartbeat_interval,
            heartbeat_fn=heartbeat_fn,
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
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except FileNotFoundError as exc:
        raise InstallerError(f"找不到命令：{command[0]}（{exc}）") from exc
    except subprocess.TimeoutExpired as exc:
        partial = ""
        for stream in (exc.stdout, exc.stderr):
            if isinstance(stream, bytes):
                partial += stream.decode("utf-8", errors="replace")
            elif stream:
                partial += str(stream)
        detail = _tail(partial, 800) if partial.strip() else ""
        raise InstallerError(
            f"命令超时（{timeout:.0f}s）：{command[0]}"
            + (f"\n{detail}" if detail else "")
        ) from exc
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
        skill_source_explicit: bool = True,
        # b-1086：依赖复用/下载选择 + skill 项目扫描根。
        use_python: str | None = None,
        use_rscript: str | None = None,
        download_python: bool = False,
        download_r: bool = False,
        dependency_preferences: dict | None = None,
        scan_root: str = "~",
        dependency_plan: dict | None = None,
        # b-1168：下载器网络代理（仅 http/https，不落盘）与本地 Python 运行时包。
        proxy: str | None = None,
        python_archive: str | None = None,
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
        # b-1084：未显式指定 --skill-source-dir 时默认跟随数据根。
        self.skill_source_explicit = skill_source_explicit
        # b-1086：依赖选择与扫描根。
        self.use_python = str(use_python) if use_python else None
        self.use_rscript = str(use_rscript) if use_rscript else None
        self.download_python = bool(download_python)
        self.download_r = bool(download_r)
        # b-1192：显式选择偏好（auto / download / reuse），写入 installer.json 供下次预填；
        # 明确区分「用户显式下载官方」与「自动扫描无候选后下载」。
        prefs = {"python": "auto", "r": "auto"}
        if self.download_python:
            prefs["python"] = "download"
        elif self.use_python:
            prefs["python"] = "reuse"
        if self.download_r:
            prefs["r"] = "download"
        elif self.use_rscript:
            prefs["r"] = "reuse"
        if isinstance(dependency_preferences, dict):
            for key in ("python", "r"):
                value = dependency_preferences.get(key)
                if value in ("auto", "download", "reuse"):
                    prefs[key] = value
        self.dependency_preferences = prefs
        self.scan_root = str(scan_root or "~")
        self.dependency_plan = dependency_plan
        # b-1168：代理经 _normalize_proxy_url 校验（空/None → None）；不写入任何配置。
        self.proxy = _normalize_proxy_url(proxy)
        env_archive = os.environ.get("TOXLIB_PBS_FILE") or ""
        self.python_archive = (
            str(python_archive).strip()
            if python_archive and str(python_archive).strip()
            else (env_archive.strip() or None)
        )
        self.dependency_result: dict = {"python": {}, "r": {}}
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


# --------------------------------------------------------------------------- #
# 依赖探测（b-1086）：与运行时共享 adapters/dependency_probe.py（纯标准库）
# --------------------------------------------------------------------------- #
_DEPENDENCY_PROBE_MODULE = None


def _dependency_probe():
    """惰性加载探测模块：开发态从仓库 adapters/ 读，打包态从 _MEIPASS 读。

    加载失败返回 None（降级为「无外部候选 → 下载官方依赖」），不让安装崩。
    """
    global _DEPENDENCY_PROBE_MODULE
    if _DEPENDENCY_PROBE_MODULE is not None:
        return _DEPENDENCY_PROBE_MODULE
    candidates: list[Path] = []
    embedded = _resource_path("dependency_probe.py")
    if embedded is not None:
        candidates.append(embedded)
    try:
        candidates.append(
            Path(__file__).resolve().parents[3] / "adapters" / "dependency_probe.py"
        )
    except Exception:
        pass
    for path in candidates:
        try:
            if not path.is_file():
                continue
            spec = importlib.util.spec_from_file_location(
                "toxlib_dependency_probe_embedded", path
            )
            if spec is None or spec.loader is None:
                continue
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            _DEPENDENCY_PROBE_MODULE = module
            return module
        except Exception:
            continue
    return None


def scan_dependencies(**kwargs) -> dict:
    """扫描本机 Python/R 候选；模块不可用时明确标记并返回空结果（不联网、不崩）。"""
    module = _dependency_probe()
    if module is None:
        return {
            "python": [],
            "r": [],
            "candidates": [],
            "module_missing": True,
            "error": "依赖探测模块不可用（dependency_probe.py 缺失），默认下载官方依赖",
        }
    try:
        return module.scan_dependencies(**kwargs)
    except Exception as exc:  # noqa: BLE001 - 扫描失败不阻塞安装
        return {
            "python": [],
            "r": [],
            "candidates": [],
            "error": f"扫描本机依赖失败：{exc}",
        }


def dedupe_dependency_candidates(kind: str, candidates: list) -> list:
    """按安装去重（同一 R 的 bin/x64 与 bin 只留一条）；共享 dependency_probe。"""
    module = _dependency_probe()
    if module is not None:
        try:
            return module.dedupe_candidates(list(candidates or []), kind=kind)
        except Exception:  # noqa: BLE001 - 降级仍可用
            pass
    seen: set[str] = set()
    out: list = []
    for item in candidates or []:
        if not isinstance(item, dict):
            continue
        key = os.path.normcase(
            os.path.abspath(str(item.get("executable") or item.get("path") or ""))
        )
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


def group_dependency_candidates(candidates: list) -> dict:
    """按来源分组（保持发现顺序）；共享 dependency_probe.group_by_source。"""
    module = _dependency_probe()
    if module is not None:
        try:
            return module.group_by_source(list(candidates or []))
        except Exception:  # noqa: BLE001
            pass
    groups: dict = {}
    for item in candidates or []:
        if not isinstance(item, dict):
            continue
        source = str(item.get("source") or "unknown")
        groups.setdefault(source, []).append(item)
    return groups


def _r_probe_env(proxy: str | None = None) -> dict[str, str]:
    """探针 / R 安装子进程环境：去掉用户 R_LIBS*，避免外部 R 自带包让验收失真。"""
    env = dict(os.environ)
    for key in list(env):
        if key.upper() in ("R_LIBS", "R_LIBS_USER", "R_LIBS_SITE"):
            env.pop(key, None)
    if proxy:
        for key in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
            env[key] = proxy
    return env


def _inspect_dependency(kind: str, executable: str, *, source: str = "selected") -> dict:
    module = _dependency_probe()
    if module is None:
        return {
            "kind": kind,
            "path": str(executable),
            "executable": str(executable),
            "version": None,
            "source": source,
            "applicable": False,
            "reason": "探测模块不可用",
        }
    try:
        return module.inspect_dependency(kind, executable, source=source)
    except Exception as exc:  # noqa: BLE001
        return {
            "kind": kind,
            "path": str(executable),
            "executable": str(executable),
            "version": None,
            "source": source,
            "applicable": False,
            "reason": f"探测失败：{exc}",
        }


def _pick_applicable(candidates: list, kind: str) -> dict | None:
    for item in candidates:
        if item.get("kind") == kind and item.get("applicable"):
            return item
    return None


def resolve_gui_dependency_choice(choice: str, candidates: list, kind: str) -> dict:
    """把 GUI 依赖选择串解析成 ``{mode, executable, download}``（可测试）。

    ``choice`` 取值三态：``auto``（空串 / ``null`` 等价，自动复用首个适用候选，无候选
    才下载）、``download``（显式下载官方）、``reuse::<path>`` / ``reuse:<path>``（显式
    选中候选）。b-1192 起委托共享契约 ``dependency_probe.resolve_selection``，与设置页
    同一纯函数；模块不可用时本地降级。保留原有三元返回结构。
    """
    deduped = dedupe_dependency_candidates(kind, list(candidates or []))
    module = _dependency_probe()
    if module is not None:
        try:
            resolved = module.resolve_selection(kind, choice, deduped)
            return {
                "mode": str(resolved.get("mode") or "download"),
                "executable": resolved.get("executable"),
                "download": bool(resolved.get("download")),
            }
        except Exception:  # noqa: BLE001 - 降级到本地等价解析
            pass
    raw = "" if choice is None else str(choice).strip()
    if raw.lower() == "download":
        return {"mode": "download", "executable": None, "download": True}
    for prefix in ("reuse::", "reuse:"):
        if raw.startswith(prefix):
            path = raw[len(prefix):].strip()
            if path:
                return {"mode": "reuse", "executable": path, "download": False}
            break
    picked = _pick_applicable(deduped, kind)
    if picked is not None:
        return {
            "mode": "reuse",
            "executable": str(picked.get("executable")),
            "download": False,
        }
    return {"mode": "download", "executable": None, "download": True}


def dependency_preference_from_choice(choice: str) -> str:
    """把选择串映射成可持久化偏好：``auto`` / ``download`` / ``reuse``。"""
    module = _dependency_probe()
    if module is not None:
        try:
            return str(module.choice_to_preference(choice))
        except Exception:  # noqa: BLE001
            pass
    raw = "" if choice is None else str(choice).strip()
    if raw.lower() == "download":
        return "download"
    if raw.startswith("reuse:") and raw.split(":", 1)[1].lstrip(":").strip():
        return "reuse"
    return "auto"


def read_dependency_preferences(
    *,
    settings_path: Path | None = None,
    installer_config: dict | None = None,
) -> dict:
    """读取运行时 ``settings.json``（尊重 ``TOXLIB_SETTINGS``）与 ``installer.json``
    偏好，返回 GUI 启动预填三态（只读，不写任何文件）。

    ``choice``：``reuse::<path>``（settings 已存路径优先）→ ``download``（上次显式
    下载官方偏好）→ ``auto``。``mode`` 偏好记录在 ``installer.json`` 的
    ``dependencies.mode = {"python": ..., "r": ...}``（不改变 settings.json schema）。
    """
    path = Path(settings_path) if settings_path else default_settings_path()
    try:
        raw_settings = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw_settings = {}
    if not isinstance(raw_settings, dict):
        raw_settings = {}
    deps = raw_settings.get("dependencies")
    if not isinstance(deps, dict):
        deps = {}
    config = installer_config if isinstance(installer_config, dict) else _read_installer_config()
    cfg_deps = config.get("dependencies") if isinstance(config.get("dependencies"), dict) else {}
    mode_info = cfg_deps.get("mode") if isinstance(cfg_deps.get("mode"), dict) else {}
    result: dict = {}
    for kind in ("python", "r"):
        saved = deps.get(kind)
        saved_text = str(saved) if saved else None
        pref = str(mode_info.get(kind) or "auto")
        if pref not in ("auto", "download", "reuse"):
            pref = "auto"
        if saved_text:
            choice, source = f"reuse::{saved_text}", "settings"
        elif pref == "download":
            choice, source = "download", "installer-preference"
        else:
            choice, source = "auto", "installer-preference"
        result[kind] = {
            "choice": choice,
            "saved": saved_text,
            "preference": pref,
            "source": source,
            "settings_file": str(path),
        }
    return result


def build_dependency_plan(ctx: Context, existing: dict) -> dict:
    """决定 Python/R 走复用还是下载分支（纯决策 + 可测试）。"""
    scan_cache: dict = {}

    def scan_once() -> dict:
        if "result" not in scan_cache:
            scan_cache["result"] = scan_dependencies()
        return scan_cache["result"]

    # ---- Python ----
    if existing.get("python_runtime_ok") and existing.get("venv_ok"):
        python_plan = {"mode": "reuse-existing", "executable": None, "auto": False,
                       "version": None, "source": "existing", "reason": "安装根已有可用运行时与虚拟环境"}
    elif ctx.download_python:
        python_plan = {"mode": "download", "executable": None, "auto": False,
                       "version": None, "source": "official", "reason": "用户选择下载官方 Python"}
    elif ctx.use_python:
        verdict = _inspect_dependency("python", ctx.use_python)
        if verdict.get("applicable"):
            python_plan = {"mode": "reuse", "executable": str(Path(ctx.use_python).expanduser()),
                           "auto": False, "version": verdict.get("version"),
                           "source": verdict.get("source", "selected"),
                           "reason": verdict.get("reason", "")}
        else:
            python_plan = {"mode": "download", "executable": None, "auto": False,
                           "version": verdict.get("version"), "source": "official",
                           "reason": f"所选 Python 不适用（{verdict.get('reason')}），改下载官方 Python"}
    elif existing.get("python_runtime_ok"):
        python_plan = {"mode": "reuse-existing", "executable": None, "auto": False,
                       "version": None, "source": "existing", "reason": "安装根已有可用 Python 运行时"}
    else:
        scanned = scan_once()
        picked = _pick_applicable(
            dedupe_dependency_candidates("python", scanned.get("python", [])), "python"
        )
        if picked is not None:
            python_plan = {"mode": "reuse", "executable": picked["executable"], "auto": True,
                           "version": picked.get("version"), "source": picked.get("source"),
                           "reason": picked.get("reason", "")}
        else:
            python_plan = {"mode": "download", "executable": None, "auto": True,
                           "version": None, "source": "official",
                           "reason": "未找到适用的本机 Python 候选，下载官方 Python 3.12"}

    # ---- R ----
    if existing.get("rscript_ok") and existing.get("r_packages_ok"):
        r_plan = {"mode": "reuse-existing", "executable": None, "auto": False,
                  "version": None, "source": "existing", "reason": "安装根已有可用 R 与目标 R 包"}
    elif ctx.download_r:
        r_plan = {"mode": "download", "executable": None, "auto": False,
                  "version": None, "source": "official", "reason": "用户选择下载官方 R"}
    elif ctx.use_rscript:
        verdict = _inspect_dependency("r", ctx.use_rscript)
        if verdict.get("applicable"):
            r_plan = {"mode": "reuse", "executable": str(Path(ctx.use_rscript).expanduser()),
                      "auto": False, "version": verdict.get("version"),
                      "source": verdict.get("source", "selected"),
                      "reason": verdict.get("reason", "")}
        else:
            r_plan = {"mode": "download", "executable": None, "auto": False,
                      "version": verdict.get("version"), "source": "official",
                      "reason": f"所选 R 不适用（{verdict.get('reason')}），改下载官方 R"}
    elif existing.get("rscript_ok"):
        r_plan = {"mode": "reuse-existing", "executable": None, "auto": False,
                  "version": None, "source": "existing", "reason": "安装根已有可用 R 运行时（缺目标包时补齐）"}
    else:
        scanned = scan_once()
        picked = _pick_applicable(
            dedupe_dependency_candidates("r", scanned.get("r", [])), "r"
        )
        if picked is not None:
            r_plan = {"mode": "reuse", "executable": picked["executable"], "auto": True,
                      "version": picked.get("version"), "source": picked.get("source"),
                      "reason": picked.get("reason", "")}
        else:
            r_plan = {"mode": "download", "executable": None, "auto": True,
                      "version": None, "source": "official",
                      "reason": "未找到适用的本机 R 候选，下载官方 R 4.6.2"}

    return {"python": python_plan, "r": r_plan}


def log_dependency_plan(ctx: Context, plan: dict) -> None:
    for kind, label in (("python", "Python"), ("r", "R")):
        item = plan.get(kind) or {}
        mode = item.get("mode")
        if mode == "reuse":
            ctx.log(
                f"{label} 复用本机候选：{item.get('executable')} "
                f"（{item.get('version')}，来源 {item.get('source')}）"
            )
        elif mode == "reuse-existing":
            ctx.log(f"{label} 复用安装根已有环境（{item.get('reason')}）")
        else:
            ctx.log(f"{label} 下载官方依赖：{item.get('reason')}")


def _probe_existing(
    command: list[str],
    *,
    expected: str | None = None,
    timeout: float = 120,
    cancel_event: threading.Event | None = None,
) -> tuple[bool, str]:
    """探活子进程：返回 ``(ok, output_or_reason)``。

    失败时第二项给出可读原因（超时 / 找不到命令 / 退出码 / 输出无标记），不再吞成
    空串，调用方据此区分「探活超时」与「不可用」并写日志。取消照常抛出。
    """
    try:
        rc, out = _run_capture(command, timeout=timeout, cancel_event=cancel_event)
    except InstallerError as exc:
        if cancel_event is not None and cancel_event.is_set():
            raise
        return False, str(exc)
    except OSError as exc:
        return False, f"无法启动命令：{exc}"
    ok = rc == 0 and (expected is None or expected in out)
    if ok:
        return True, out
    detail = _tail(out, 400) if (out or "").strip() else "无输出"
    return False, f"退出码 {rc}：{detail}"


def _r_package_probe_code(
    packages: tuple[str, ...] = R_PROBE_PACKAGES,
    library: Path | str | None = None,
) -> str:
    """逐包探活 R 代码：每行输出 ``包名=版本``，缺包输出 ``包名=missing``。

    b-1192：``library`` 给出时把私有库放到 ``.libPaths()`` 首位。
    b-1464：不再要求 ``find.package()`` 解析结果必须位于私有库——私有库同名包优先，
    私有库没有时回退认所选 R 自身默认库（``R_HOME/library`` 与 R 自身用户库；调用方
    已用 ``_r_probe_env`` 清掉用户 ``R_LIBS/R_LIBS_USER/R_LIBS_SITE``）。
    b-1467：包目录存在但载入失败（例如已装依赖损坏）时，不再只报 ``missing``——额外
    输出 ``! 包名: 错误原因``，并递归检查该包 DESCRIPTION 的 Depends/Imports/LinkingTo
    闭包，把导致失败的依赖也列成 ``! 依赖: 原因``；解析侧把 ``!`` 行与版本行分开。
    """
    names = ",".join("'" + str(name) + "'" for name in packages)
    base_names = (
        "'', 'R', 'base', 'compiler', 'datasets', 'graphics', 'grDevices', "
        "'grid', 'methods', 'parallel', 'splines', 'stats', 'stats4', 'tcltk', "
        "'tools', 'translations', 'utils'"
    )
    diag = (
        ".probe_diag <- function(p, seen) { "
        "if (p %in% seen) return(invisible(NULL)); "
        "seen <- c(seen, p); "
        "err <- tryCatch({ suppressWarnings(suppressPackageStartupMessages("
        "loadNamespace(p))); '' }, error = function(e) conditionMessage(e)); "
        "if (nzchar(err)) cat('! ', p, ': ', "
        "gsub('[\\r\\n]+', ' ', substr(err, 1, 200)), '\\n', sep = ''); "
        "d <- tryCatch(suppressWarnings(packageDescription(p)), "
        "error = function(e) NULL); "
        "if (is.null(d) || length(d) == 0 || (length(d) == 1 && is.na(d))) "
        "return(invisible(NULL)); "
        "vals <- unlist(lapply(c('Depends', 'Imports', 'LinkingTo'), function(f) { "
        "v <- d[[f]]; if (is.null(v) || length(v) == 0 || is.na(v)) '' else v })); "
        "if (length(vals) == 0) return(invisible(NULL)); "
        "parts <- trimws(sub('\\\\(.*$', '', trimws(unlist(strsplit(vals, ','))))); "
        "parts <- parts[nzchar(parts)]; "
        f"parts <- setdiff(parts, c({base_names}, seen)); "
        "for (q in parts) .probe_diag(q, seen) }; "
    )
    loop = (
        f"for (p in c({names})) {{ "
        "ok <- suppressWarnings(suppressPackageStartupMessages("
        "requireNamespace(p, quietly = TRUE))); "
        "v <- if (ok) as.character(tryCatch(packageVersion(p), "
        "error = function(e) NULL)) else NULL; "
        "cat(p, '=', if (!is.null(v) && nzchar(v)) v else 'missing', '\\n', sep = ''); "
        "if (!ok) { d0 <- tryCatch(suppressWarnings(packageDescription(p)), "
        "error = function(e) NULL); "
        "if (!(is.null(d0) || length(d0) == 0 || (length(d0) == 1 && is.na(d0)))) "
        "tryCatch(.probe_diag(p, character(0)), error = function(e) NULL) } }"
    )
    if library is not None:
        lib_text = str(library).replace("\\", "/").replace('"', '\\"')
        return (
            f".probe_lib <- '{lib_text}'; "
            ".libPaths(c(.probe_lib, .libPaths())); "
            + diag
            + loop
        )
    return diag + loop


def _parse_r_package_versions(text: str) -> dict[str, str]:
    versions: dict[str, str] = {}
    for line in (text or "").splitlines():
        if "=" not in line or line.lstrip().startswith("!"):
            continue
        name, _, value = line.partition("=")
        name = name.strip()
        value = value.strip()
        if name and value and value != "missing":
            versions[name] = value
    return versions


def _parse_r_probe_diagnostics(text: str) -> dict[str, str]:
    """解析探针 ``! 包名: 错误原因`` 诊断行（b-1467）。"""
    diagnostics: dict[str, str] = {}
    for line in (text or "").splitlines():
        stripped = line.strip()
        if not stripped.startswith("!"):
            continue
        name, sep, message = stripped[1:].strip().partition(":")
        name = name.strip()
        message = message.strip()
        if sep and name and message:
            diagnostics[name] = message
    return diagnostics


def _r_probe_diagnostics_text(diagnostics: dict[str, str]) -> str:
    """把探针诊断拼成单行中文/原文摘要（b-1467）。"""
    return "；".join(f"{name}: {message}" for name, message in diagnostics.items())


def _r_broken_dependency_names(diagnostics: dict[str, str], targets) -> list[str]:
    """诊断里载入失败且不是目标包自身的包名 = 需要修复/重装的依赖（b-1467）。"""
    target_set = set(targets)
    return [name for name in diagnostics if name not in target_set]


def _probe_r_packages_full(
    rscript: Path,
    *,
    library: Path | str | None = None,
    timeout: float = 180,
    cancel_event: threading.Event | None = None,
) -> tuple[dict[str, str], list[str], str, dict[str, str]]:
    """探测目标 R 包（b-1467 扩展）：额外返回逐包载入失败诊断。

    返回 ``(已装版本表, 缺失包列表, 失败输出尾, 诊断表)``；诊断表来自探针输出的
    ``! 包名: 错误原因`` 行（含递归查出的坏依赖）。
    """
    code = _r_package_probe_code(library=library)
    try:
        rc, out = _run_capture(
            [str(rscript), "--vanilla", "-e", code],
            timeout=timeout,
            cancel_event=cancel_event,
            env=_r_probe_env(),
        )
    except InstallerError as exc:
        if cancel_event is not None and cancel_event.is_set():
            raise
        raise InstallerError(
            f"R 包探针失败（无法执行 Rscript）：{exc}"
        ) from exc
    except OSError as exc:
        raise InstallerError(f"R 包探针失败（无法启动 Rscript）：{exc}") from exc
    if rc != 0:
        raise InstallerError(
            f"R 包探针失败（Rscript 退出码 {rc}）：{_tail(out, 600)}"
        )
    versions = _parse_r_package_versions(out)
    missing = [name for name in R_TARGET_PACKAGES if not versions.get(name)]
    detail = "" if not missing else _tail(out, 600)
    diagnostics = _parse_r_probe_diagnostics(out)
    return versions, missing, detail, diagnostics


def _probe_r_packages(
    rscript: Path,
    *,
    library: Path | str | None = None,
    timeout: float = 180,
    cancel_event: threading.Event | None = None,
) -> tuple[dict[str, str], list[str], str]:
    """探测目标 R 包：返回 ``(已装版本表, 缺失包列表, 失败输出尾)``。

    b-1192：探针超时 / 启动失败 / 非零退出都抛出明确 ``InstallerError``，不再折算成
    「5 个包全缺 + detail 空」；缺包只在探针成功执行后按版本表判定。``library``
    给出时把私有库前置优先，回退认所选 R 自身默认库；并清掉用户 ``R_LIBS*``。
    b-1467：失败包的真实载入错误随 detail 输出（``! 包名: 原因``），不再只报 missing。
    """
    versions, missing, detail, _diagnostics = _probe_r_packages_full(
        rscript,
        library=library,
        timeout=timeout,
        cancel_event=cancel_event,
    )
    return versions, missing, detail


def _format_r_versions(versions: dict[str, str]) -> str:
    return "，".join(f"{name} {version}" for name, version in versions.items())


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
        "r_packages": {},
        "r_packages_ok": False,
        "shell_ok": False,
        "reuse_python": False,
        "reuse_r": False,
        "reuse_dependencies": False,
        "probe_errors": {},
    }
    probes_errors: dict[str, str] = result["probe_errors"]
    config = _read_installer_config()
    if config.get("install_dir") and _same_path(config["install_dir"], root):
        result["config_points_to_root"] = True

    python_exe = root / ".python" / "python.exe"
    if python_exe.is_file():
        ok, reason = _probe_existing(
            [str(python_exe), "-c", "import sys; print(sys.version_info[0])"],
            timeout=60,
            cancel_event=ctx.cancel_event,
        )
        result["python_runtime_ok"] = ok
        if not ok:
            probes_errors["python_runtime"] = reason
            ctx.log(f"探活失败（Python 运行时）：{reason}")

    venv_python = root / ".venv" / "Scripts" / "python.exe"
    if venv_python.is_file():
        ok, reason = _probe_existing(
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
        if not ok:
            probes_errors["venv"] = reason
            ctx.log(f"探活失败（虚拟环境依赖）：{reason}")

    rscript = root / "r_portable" / "bin" / "x64" / "Rscript.exe"
    library = root / "r_portable" / "library"
    if rscript.is_file():
        ok_r, reason_r = _probe_existing(
            [str(rscript), "--version"], timeout=60, cancel_event=ctx.cancel_event
        )
        result["rscript_ok"] = ok_r
        if not ok_r:
            probes_errors["rscript"] = reason_r
            ctx.log(f"探活失败（R 运行时）：{reason_r}")
        if ok_r:
            try:
                versions, missing, _detail = _probe_r_packages(
                    rscript,
                    library=library,
                    timeout=180,
                    cancel_event=ctx.cancel_event,
                )
            except InstallerError as exc:
                if ctx.cancel_event.is_set():
                    raise
                versions, missing = {}, list(R_TARGET_PACKAGES)
                probes_errors["r_packages"] = str(exc)
                ctx.log(f"探活失败（R 目标包）：{exc}")
            result["r_packages"] = versions
            result["r_packages_ok"] = not missing
            result["drc_ok"] = bool(versions.get("drc"))

    # b-1120 A1：新布局在根级 <root>\toxlib.exe；旧布局 <root>\toxlib\toxlib.exe 也认。
    result["shell_ok"] = (
        (root / "toxlib.exe").is_file()
        or (root / "toxlib" / "toxlib.exe").is_file()
    )
    result["reuse_python"] = result["python_runtime_ok"] and result["venv_ok"]
    result["reuse_r"] = result["rscript_ok"] and result["r_packages_ok"]
    result["reuse_dependencies"] = result["reuse_python"] and result["reuse_r"]
    return result


# --------------------------------------------------------------------------- #
# 六个步骤
# --------------------------------------------------------------------------- #
def step_package(ctx: Context) -> dict:
    """1/6 安装包：取清单 → 选 windows/x64 → 下载 → 校验 size+sha256 → 安全解 zip。"""
    ctx.begin(1, "获取安装包")
    manifest = fetch_manifest(
        ctx.source, proxy=getattr(ctx, "proxy", None), cancel_event=ctx.cancel_event
    )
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


def _use_local_python_archive(local: Path, archive: Path, ctx: Context) -> None:
    """校验并复用用户提供的本地 Python 运行时包（大小 + sha256），不触网。"""
    local = Path(local)
    if not local.is_file():
        raise InstallerError(f"本地 Python 运行时包不存在：{local}")
    actual_size = local.stat().st_size
    if actual_size != PYTHON_TARBALL_SIZE:
        raise InstallerError(
            f"本地 Python 运行时包大小不符：{local}"
            f"（期望 {PYTHON_TARBALL_SIZE} 字节，实际 {actual_size} 字节）"
        )
    actual_sha = _sha256_file(local)
    if actual_sha != PBS_SHA256.lower():
        raise InstallerError(
            f"本地 Python 运行时包 sha256 校验失败：{local}"
            f"（期望 {PBS_SHA256.lower()}，实际 {actual_sha}）"
        )
    ctx.log(f"使用本地 Python 运行时包：{local}（{actual_size} 字节，校验通过）")
    if local.resolve() != archive.resolve():
        archive.parent.mkdir(parents=True, exist_ok=True)
        try:
            _retry_io(shutil.copy2, local, archive, cancel_event=ctx.cancel_event)
        except OSError as exc:
            raise InstallerError(
                f"复制本地 Python 运行时包到缓存失败：{archive}（{exc}）"
            ) from exc


def _install_python_runtime(ctx: Context, python_dir: Path) -> None:
    """下载（或复用本地/缓存）PBS tar.gz，按 pin 的 size + sha256 校验后解包。"""
    archive = ctx.data_dir / "cache" / PYTHON_TARBALL_NAME
    urls = pbs_download_urls(os.environ.get("TOXLIB_PBS_URL"))
    local_path = (
        getattr(ctx, "python_archive", None)
        or os.environ.get("TOXLIB_PBS_FILE")
        or ""
    )
    if local_path:
        _use_local_python_archive(Path(os.path.expandvars(local_path)).expanduser(), archive, ctx)
    else:
        ctx.log("Python 运行时下载地址：")
        for index, url in enumerate(urls, 1):
            ctx.log(f"  {index}. {url}")
        ctx.log(f"缓存路径：{archive}")
        if getattr(ctx, "proxy", None):
            ctx.log(f"网络代理：{_redact_proxy(ctx.proxy)}（凭据已隐藏）")
        download_first(
            urls,
            archive,
            ctx,
            expected_sha256=PBS_SHA256,
            expected_size=PYTHON_TARBALL_SIZE,
        )
    ctx.check()
    ctx.log("解包 Python 运行时（python-build-standalone）…")
    try:
        extract_tar_gz(archive, python_dir, strip=1, cancel_event=ctx.cancel_event)
    except InstallerError:
        if ctx.cancel_event.is_set() and python_dir.exists():
            try:
                shutil.rmtree(python_dir)
            except OSError:
                pass
        raise


#: b-1213：依赖自检命令（含 tkinter：缺 Tk 的解释器会导致文件选择器不可用）。
_DEPS_IMPORT_CHECK = "import webview, numpy, matplotlib, tkinter"
_DEPS_SELF_CHECK = "import webview, numpy, matplotlib, tkinter; print('deps_ok')"


def _install_project_deps(ctx: Context, uv: Path, venv_python: Path, sub_env) -> None:
    """虚拟环境缺依赖时经 uv 装项目依赖（TUNA → Aliyun 两源）。"""
    rc, _out = _run_capture(
        [str(venv_python), "-c", _DEPS_IMPORT_CHECK],
        cancel_event=ctx.cancel_event,
    )
    if rc == 0:
        return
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
                env=sub_env,
            )
            failures = []
            break
        except InstallerError as exc:
            failures.append(f"{index}：{exc}")
    if failures:
        raise InstallerError("应用依赖安装失败（所有源）：\n" + "\n".join(failures))


def _deps_self_check(ctx: Context, venv_python: Path) -> tuple[bool, str]:
    rc, out = _run_capture(
        [str(venv_python), "-c", _DEPS_SELF_CHECK],
        cancel_event=ctx.cancel_event,
    )
    return (rc == 0 and "deps_ok" in out), out


def step_python(ctx: Context, *, existing: dict | None = None) -> dict:
    """2/6 Python + venv + 依赖：pbs → 解包 → uv venv → uv pip install → import 自检。

    b-1086：若依赖计划选中了本机适用的 Python 候选，则用该解释器创建**隔离**
    ``<root>/.venv``（不污染系统环境），跳过 PBS 下载；用户选择下载或无适用候选
    时仍走原有 PBS 流程（sha256/镜像保留）。
    """
    existing = existing or {}
    python_dir = ctx.root / ".python"
    python_exe = python_dir / "python.exe"
    venv = ctx.root / ".venv"
    venv_python = venv / "Scripts" / "python.exe"
    plan = ((getattr(ctx, "dependency_plan", None) or {}).get("python")) or {}

    if existing.get("python_runtime_ok") and existing.get("venv_ok"):
        ctx.skip(2, "安装 Python 运行时与依赖", "已有可用环境，复用（不重复下载 PBS / 依赖）")
        uv = _ensure_uv(ctx)
        ctx.dependency_result["python"] = {
            **plan,
            "mode": plan.get("mode") or "reuse-existing",
            "runtime": "existing",
        }
        return {"uv": str(uv), "venv_python": str(venv_python)}

    ctx.begin(2, "安装 Python 运行时与依赖")
    uv = _ensure_uv(ctx)
    sub_env = _proxy_subprocess_env(getattr(ctx, "proxy", None))
    if sub_env is not None:
        ctx.log(f"子进程代理：{_redact_proxy(ctx.proxy)}（HTTP_PROXY/HTTPS_PROXY，凭据已隐藏）")
    reuse_external = plan.get("mode") == "reuse" and bool(plan.get("executable"))
    runtime_ready = (
        bool(existing.get("python_runtime_ok"))
        if existing
        else python_exe.is_file()
    )
    selected_python = python_exe
    if reuse_external:
        selected_python = Path(str(plan["executable"])).expanduser()
        if not selected_python.is_file():
            raise InstallerError(f"所选 Python 解释器不存在：{selected_python}")
        ctx.log(
            f"复用已有 Python 解释器：{selected_python}"
            f"（{plan.get('version') or '未知版本'}，来源 {plan.get('source')}）；"
            "用选中解释器创建隔离 .venv（不下载 PBS）"
        )
    elif not runtime_ready:
        _install_python_runtime(ctx, python_dir)
    else:
        ctx.log("复用已有 Python 运行时（跳过 PBS 下载）")
    if not selected_python.is_file():
        raise InstallerError(f"解包后没有找到解释器：{selected_python}")

    venv_ready = bool(existing.get("venv_ok")) if existing else venv_python.is_file()
    if not venv_ready:
        if existing and venv.exists():
            ctx.log("已有虚拟环境探活失败，重建虚拟环境（.venv）…")
            try:
                _retry_io(shutil.rmtree, venv, cancel_event=ctx.cancel_event)
            except OSError as exc:
                raise InstallerError(f"清理损坏的虚拟环境失败：{venv}（{exc}）") from exc
        if not venv_python.is_file():
            ctx.log("创建虚拟环境（uv venv，--python 选中解释器）…")
            try:
                _run(
                    [str(uv), "venv", "--python", str(selected_python), str(venv)],
                    cwd=ctx.root,
                    timeout=600,
                    cancel_event=ctx.cancel_event,
                    env=sub_env,
                )
            except InstallerError as exc:
                if reuse_external and plan.get("auto"):
                    ctx.log(f"提示：复用 Python 创建虚拟环境失败（{exc}），改下载官方 Python 3.12")
                    try:
                        shutil.rmtree(venv, ignore_errors=True)
                    except OSError:
                        pass
                    _install_python_runtime(ctx, python_dir)
                    selected_python = python_exe
                    if not selected_python.is_file():
                        raise InstallerError(
                            f"解包后没有找到解释器：{selected_python}"
                        ) from None
                    _run(
                        [str(uv), "venv", "--python", str(selected_python), str(venv)],
                        cwd=ctx.root,
                        timeout=600,
                        cancel_event=ctx.cancel_event,
                        env=sub_env,
                    )
                else:
                    raise
        if not venv_python.is_file():
            raise InstallerError(f"uv venv 没有生成解释器：{venv_python}")

        _install_project_deps(ctx, uv, venv_python, sub_env)
        deps_ok, out = _deps_self_check(ctx, venv_python)
        if not deps_ok and reuse_external and plan.get("auto"):
            # b-1213：外部 Python 复用是自动选择时，自检失败（如缺 tkinter/Tk）
            # 同 uv venv 失败分支一样自动回退下载 pin 的 PBS；显式 reuse 不回退。
            ctx.log(
                "提示：外部 Python 依赖自检失败"
                f"（{_tail(out, 200)}），改用自动下载 Python"
            )
            shutil.rmtree(venv, ignore_errors=True)
            _install_python_runtime(ctx, python_dir)
            selected_python = python_exe
            reuse_external = False
            if not selected_python.is_file():
                raise InstallerError(f"解包后没有找到解释器：{selected_python}")
            _run(
                [str(uv), "venv", "--python", str(selected_python), str(venv)],
                cwd=ctx.root,
                timeout=600,
                cancel_event=ctx.cancel_event,
                env=sub_env,
            )
            if not venv_python.is_file():
                raise InstallerError(f"uv venv 没有生成解释器：{venv_python}")
            _install_project_deps(ctx, uv, venv_python, sub_env)
            deps_ok, out = _deps_self_check(ctx, venv_python)
        if not deps_ok:
            raise InstallerError(
                "依赖自检失败（import webview/numpy/matplotlib/tkinter）："
                + _tail(out, 800)
            )
        ctx.log(f"依赖自检通过：{out.strip()}")
    else:
        ctx.log("复用已有虚拟环境与依赖（探活通过，跳过 uv venv / uv pip）")
    ctx.end(2)
    ctx.dependency_result["python"] = {
        **plan,
        "mode": plan.get("mode") or ("reuse" if selected_python != python_exe else "download"),
        "executable": str(selected_python),
        "venv": str(venv_python),
        "isolated_venv": True,
    }
    return {"uv": str(uv), "venv_python": str(venv_python), "python": str(selected_python)}


def _windows_short_path(text: str) -> str | None:
    """GetShortPathNameW：把非 ASCII 路径缩成 8.3 短路径（仅当结果是纯 ASCII 时返回）。"""
    if os.name != "nt" or not text:
        return None
    try:
        import ctypes

        buffer = ctypes.create_unicode_buffer(32768)
        length = ctypes.windll.kernel32.GetShortPathNameW(
            str(text), buffer, len(buffer)
        )
        if not length or length >= len(buffer):
            return None
        result = buffer.value
    except Exception:  # noqa: BLE001
        return None
    if result and all(ord(ch) < 128 for ch in result) and result != text:
        return result
    return None


def _encode_r_shim_cmd(content: str) -> bytes:
    """按系统 ANSI 代码页编码 .cmd（b-1192 根因修复）。

    cmd.exe 按系统代码页（中文 Windows=GBK/936）读取批处理；UTF-8 写非 ASCII
    库路径会被误读并破坏 R_LIBS。这里用 Python ``mbcs``（Windows ANSI 代码页）
    编码；若内容含该代码页无法表示的字符，调用方应先用 8.3 短路径替换路径。
    """
    for encoding in ("mbcs", "gbk"):
        try:
            return content.encode(encoding)
        except (UnicodeEncodeError, LookupError):
            continue
    raise InstallerError(
        "写入 R_LIBS shim 失败：路径含系统代码页无法表示的字符，且无可用 8.3 短路径"
    )


def _write_r_shim(shim: Path, real_rscript: Path, library: Path) -> None:
    """写 R_LIBS shim：复用外部 R 时只把私有库塞进 R_LIBS，不碰系统 R。

    b-1192：Windows 不再以 UTF-8 写 .cmd（中文库路径会被 cmd.exe 误读）；先尝试
    8.3 短路径消除非 ASCII，再按系统 ANSI 代码页编码（实测中文路径下
    ``R_LIBS`` 与 ``.libPaths()`` 正确）。
    """
    shim.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        real_text = str(real_rscript)
        lib_text = str(library)
        if not (real_text.isascii() and lib_text.isascii()):
            real_text = _windows_short_path(real_text) or real_text
            lib_text = _windows_short_path(lib_text) or lib_text
        content = (
            "@echo off\r\n"
            "setlocal\r\n"
            f'set "R_LIBS={lib_text};%R_LIBS%"\r\n'
            f'"{real_text}" %*\r\n'
        )
        shim.write_bytes(_encode_r_shim_cmd(content))
        return
    content = (
        "#!/bin/sh\n"
        f'R_LIBS="{library}${{R_LIBS:+:$R_LIBS}}"\n'
        f'exec "{real_rscript}" "$@"\n'
    )
    shim.write_text(content, encoding="utf-8", newline="")
    try:
        shim.chmod(0o755)
    except OSError:
        pass


def _r_install_failure_hint(out: str, repo: str) -> str:
    """按 ``install.packages`` 原始输出关键词给出可操作中文提示（b-1464，纯函数）。"""
    text = (out or "").lower()
    hints: list[str] = []
    if "not available" in text:
        hints.append(
            f"{repo} 可能未提供对应 R 版本的二进制/包：可换镜像（设置环境变量 "
            "TOXLIB_CRAN_REPO）或改选「下载官方 R 4.6.2」"
        )
    if any(
        key in text
        for key in (
            "cannot open url",
            "internetopenurl",
            "unable to access",
            "cannot open the connection",
            "download.file",
            "timeout",
        )
    ):
        hints.append(
            "CRAN 下载/连接失败：检查网络与代理（HTTP(S)_PROXY），或换镜像 "
            "TOXLIB_CRAN_REPO 后重试"
        )
    if "non-zero exit status" in text:
        hints.append(
            "源码包编译/安装失败：确认已装与本机 R 匹配的 Rtools，或换镜像获取 Windows "
            "二进制，也可改选「下载官方 R 4.6.2」"
        )
    if "rtools" in text:
        hints.append(
            "源码编译需要 Rtools：安装与本机 R 匹配的 Rtools，或换镜像获取 Windows 二进制"
        )
    if "there is no package called" in text:
        hints.append("依赖包缺失/不可加载：检查 CRAN 镜像是否提供完整依赖闭包，或换镜像后重试")
    if not hints:
        hints.append(
            f"请查看安装输出定位失败包；可换镜像（TOXLIB_CRAN_REPO，当前 {repo}）或改选"
            "「下载官方 R 4.6.2」"
        )
    return "；".join(hints)


def _remove_r_library_entry(entry: Path, ctx: Context, label: str) -> None:
    """删除私有库内的一个直接子项（仅限私有库；b-1464）。"""
    ctx.log(f"{label}：{entry}")
    try:
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry, ignore_errors=True)
        else:
            entry.unlink()
    except OSError:
        pass


def _snapshot_r_library(library: Path) -> set[str]:
    """私有库直接子项名称快照（b-1464：切镜像失败时按差分清本轮新增）。"""
    try:
        return {entry.name for entry in library.iterdir()}
    except OSError:
        return set()


def _rollback_r_install_round(
    library: Path, snapshot: set[str], packages: list[str], ctx: Context
) -> None:
    """切下一镜像前清理本轮半装：本轮新增条目 + 仍缺目标包目录 + ``00LOCK*``。

    只动私有库 ``library`` 的直接子项；快照前已存在且不在仍缺清单里的好包保留，
    不触碰 R 自身库。
    """
    try:
        entries = list(library.iterdir())
    except OSError:
        entries = []
    for entry in entries:
        if entry.name in snapshot:
            continue
        _remove_r_library_entry(entry, ctx, "切镜像前清理本轮新增的半装条目")
    for name in packages:
        target = library / name
        if target.exists() or target.is_symlink():
            _remove_r_library_entry(target, ctx, "切镜像前删除仍缺的目标 R 包目录")
    try:
        locks = list(library.glob("00LOCK*"))
    except OSError:
        locks = []
    for entry in locks:
        _remove_r_library_entry(entry, ctx, "切镜像前清理 R 包锁目录")


def _clear_r_install_artifacts(library: Path, packages: list[str], ctx: Context) -> None:
    """删除可疑锁目录与缺失/损坏包目录（b-1192：不信任 is_dir()，强制重装）。"""
    try:
        entries = list(library.iterdir())
    except OSError:
        entries = []
    for entry in entries:
        if entry.name.startswith("00LOCK"):
            ctx.log(f"清理可疑 R 包锁目录：{entry}")
            try:
                if entry.is_dir() and not entry.is_symlink():
                    shutil.rmtree(entry, ignore_errors=True)
                else:
                    entry.unlink()
            except OSError:
                pass
    for name in packages:
        target = library / name
        if target.exists() or target.is_symlink():
            ctx.log(f"删除缺失/损坏的目标 R 包目录以便强制重装：{target}")
            try:
                if target.is_dir() and not target.is_symlink():
                    shutil.rmtree(target, ignore_errors=True)
                else:
                    target.unlink()
            except OSError:
                pass


def _install_drc_to_library(
    ctx: Context,
    rscript: Path,
    library: Path,
    packages: tuple[str, ...] = R_TARGET_PACKAGES,
    *,
    timeout: float = 2400.0,
    verify_timeout: float = 180.0,
) -> str | None:
    """把目标 R 包（drc + 混合模型栈）及 CRAN 依赖装进指定私有库。

    b-1192：
    - 以探针/可加载性为真值（不再以目录存在为准）；探针报 missing 的包删除对应
      目录（含 00LOCK* 锁目录）并强制重装；
    - 安装 ``rc == 0`` 后仍要求可加载（再次探针全部存在）才算成功；
    - 超时/非零退出按 CRAN 镜像捕获并切换下一个镜像；超时杀进程树、保留超时前
      输出，安装期间定期写心跳日志；
    - 取消照常抛出（不当作镜像失败）。
    b-1464：
    - 探针私有库前置优先并回退认所选 R 自身默认库（见 ``_r_package_probe_code``）；
    - 失败 reason 保留 remaining + 探针输出 + 安装输出 + 可操作提示；
    - 每镜像安装前快照私有库，失败切镜像前按差分清理本轮新增/仍缺/锁目录。
    b-1467：
    - 目标包刚解包成功（rc==0）但探针加载失败时，读取探针的 ``! 包名: 原因`` 诊断与
      坏依赖闭包：私有库里的坏依赖目录删除以便重装；R 自身默认库里的坏依赖则加入
      显式安装清单装进私有库（私有库前置覆盖），并在当前镜像重试一次。
    """
    targets = tuple(packages)
    library.mkdir(parents=True, exist_ok=True)
    versions, missing, _detail = _probe_r_packages(
        rscript,
        library=library,
        timeout=verify_timeout,
        cancel_event=ctx.cancel_event,
    )
    if not missing:
        # 所有目标包可加载；顺手清理陈旧锁目录（不影响已加载包）。
        try:
            for entry in library.glob("00LOCK*"):
                ctx.log(f"清理陈旧 R 包锁目录：{entry}")
                shutil.rmtree(entry, ignore_errors=True)
        except OSError:
            pass
        ctx.log(
            f"目标 R 包已存在于私有库并可加载，跳过安装：{library}（{', '.join(targets)}）"
        )
        return None

    repos = [os.environ.get("TOXLIB_CRAN_REPO") or CRAN_PRIMARY, CRAN_FALLBACK]
    failures: list[str] = []
    remaining = list(missing)
    repaired: set[str] = set()
    force_install: list[str] = []
    for repo in repos:
        ctx.check()
        if not remaining:
            break
        for attempt_no in range(2):  # b-1467：正常尝试 + 最多 1 次坏依赖修复重试
            if not remaining:
                break
            ctx.check()
            _clear_r_install_artifacts(library, remaining, ctx)
            # b-1464（C2）：安装前快照私有库直接子项；本轮失败切镜像前删本轮新增/仍缺/锁目录。
            snapshot = _snapshot_r_library(library)
            requested_targets = list(remaining)
            install_names = list(remaining) + [
                name for name in force_install if name not in remaining
            ]
            install_text = ", ".join(install_names)
            missing_r = ", ".join(f'"{name}"' for name in install_names)
            code = (
                f'install.packages(c({missing_r}), lib="{library.as_posix()}", '
                f'repos="{repo}", '
                'dependencies=c("Depends","Imports","LinkingTo"))'
            )
            ctx.log(
                f"安装 R 包 {install_text}（CRAN：{repo}）到私有库 {library} …"
            )

            def _heartbeat(elapsed: float, _repo=repo, _pkgs=install_text) -> None:
                ctx.log(
                    f"  R 包安装进行中（{int(elapsed)}s，镜像 {_repo}，包：{_pkgs}）…"
                )

            try:
                rc, out = _run_capture(
                    [str(rscript), "--vanilla", "-e", code],
                    timeout=timeout,
                    cancel_event=ctx.cancel_event,
                    env=_r_probe_env(getattr(ctx, "proxy", None)),
                    heartbeat_interval=HEARTBEAT_INTERVAL,
                    heartbeat_fn=_heartbeat,
                )
            except InstallerError as exc:
                if ctx.cancel_event.is_set():
                    raise
                failures.append(f"{repo}：{exc}")
                ctx.log(f"CRAN 镜像 {repo} 安装失败/超时：{exc}；尝试下一个镜像")
                _rollback_r_install_round(library, snapshot, remaining, ctx)
                break
            # rc==0 仍须可加载（探针为真值）。
            try:
                post_versions, post_missing, post_detail, post_diag = (
                    _probe_r_packages_full(
                        rscript,
                        library=library,
                        timeout=verify_timeout,
                        cancel_event=ctx.cancel_event,
                    )
                )
            except InstallerError as exc:
                if ctx.cancel_event.is_set():
                    raise
                failures.append(f"{repo}：安装后探针失败：{exc}")
                ctx.log(f"CRAN 镜像 {repo} 安装后探针失败：{exc}")
                _rollback_r_install_round(library, snapshot, remaining, ctx)
                break
            remaining = [name for name in targets if not post_versions.get(name)]
            if rc == 0 and not remaining:
                return None
            diag_text = _r_probe_diagnostics_text(post_diag)
            # b-1467：装完 rc==0 但目标包仍加载失败 → 诊断坏依赖并修复后同镜像重试一次。
            broken = [
                name
                for name in _r_broken_dependency_names(post_diag, targets)
                if name not in repaired
            ]
            if rc == 0 and remaining and broken and attempt_no == 0:
                repaired.update(broken)
                detail_lines = "；".join(
                    f"{name}: {post_diag.get(name, '')}" for name in broken
                )
                ctx.log(
                    f"R 包加载失败原因：{detail_lines}；"
                    f"清理/重装坏依赖 {', '.join(broken)} 后重试当前镜像：{repo}"
                )
                for dep in broken:
                    entry = library / dep
                    if entry.exists() or entry.is_symlink():
                        _remove_r_library_entry(
                            entry, ctx, "删除加载失败的 R 依赖包目录以便重装"
                        )
                    if dep not in force_install:
                        # 显式请求安装到私有库：即使所选 R 自身库里有同名坏副本，
                        # 也会被私有库前置的新副本覆盖。
                        force_install.append(dep)
                _rollback_r_install_round(library, snapshot, remaining, ctx)
                # b-1467：回滚会删掉本轮新装条目（含刚装好的其它目标包），下一轮
                # 除仍缺目标外还必须重装本轮请求过、已被回滚删除的目标包。
                remaining = list(
                    dict.fromkeys(
                        remaining
                        + [t for t in requested_targets if t not in snapshot]
                    )
                )
                continue
            if rc == 0:
                ctx.log(
                    f"R 包安装命令退出码 0，但验收仍缺 {'、'.join(remaining)}；"
                    f"加载错误：{diag_text or '无'}；"
                    f"R 安装输出尾部：{_tail(out, 800) or '无'}"
                )
            # b-1464（A）+ b-1467：失败原因同时保留 remaining + 加载错误 + 探针输出 +
            # 安装输出 + 可操作提示。
            reason = (
                f"退出码 {rc}；仍不可加载：{'、'.join(remaining) if remaining else '无'}；"
                f"加载错误：{diag_text or '无'}；"
                f"安装输出：{_tail(out, 600) or '无'}；"
                f"探针输出：{_tail(post_detail, 600) or '无'}；"
                f"提示：{_r_install_failure_hint(out, repo)}"
            )
            failures.append(f"{repo}：{reason}")
            ctx.log(
                f"CRAN 镜像 {repo} 安装后验收未通过"
                f"（仍缺/不可加载：{'、'.join(remaining) or '无'}），尝试下一个镜像"
            )
            _rollback_r_install_round(library, snapshot, remaining, ctx)
            remaining = list(
                dict.fromkeys(
                    remaining
                    + [t for t in requested_targets if t not in snapshot]
                )
            )
            break
    return "R 包安装失败（所有 CRAN 镜像）：\n" + "\n".join(failures)


def step_r(ctx: Context, *, existing: dict | None = None) -> dict:
    """3/6 R + 目标 R 包（drc / lme4 / pbkrtest / lmerTest / emmeans）。

    - 默认下载 CRAN 官方安装器静默装到 ``<root>\\r_portable``，目标包装进其 library；
    - b-1086：若依赖计划选中本机适用 R 候选，则复用该 Rscript，只把目标包装进
      ``<data_dir>/r_portable/library`` 并写 R_LIBS shim（不修改系统 R）；
    - 安装根已有可用 R + 全部目标包时直接复用（不重复下载）；缺哪个包只补哪个。
    """
    existing = existing or {}
    rscript = ctx.root / "r_portable" / "bin" / "x64" / "Rscript.exe"
    library = ctx.root / "r_portable" / "library"
    plan = ((getattr(ctx, "dependency_plan", None) or {}).get("r")) or {}
    rscript_ready = bool(existing.get("rscript_ok")) if existing else rscript.is_file()
    # b-1192：跳过决策只信探针结果（detect_existing_environment 的 r_packages_ok），
    # 不再用 (library/name).is_dir() 当「已安装」。
    packages_ready = bool(existing.get("r_packages_ok")) if existing else False

    if rscript_ready and packages_ready:
        ctx.skip(3, "安装 R 与目标 R 包", "已有可用环境，复用（不重复下载 R 安装器与 R 包）")
        versions = dict(existing.get("r_packages") or {})
        ctx.dependency_result["r"] = {
            **plan,
            "mode": plan.get("mode") or "reuse-existing",
            "runtime": "existing",
            "drc": versions.get("drc", "复用"),
            "packages": versions,
        }
        return {"rscript": str(rscript), "drc": "复用", "packages": versions}

    ctx.begin(3, "安装 R 与目标 R 包")
    reuse_external = plan.get("mode") == "reuse" and bool(plan.get("executable"))
    if reuse_external:
        real_rscript = Path(str(plan["executable"])).expanduser()
        if not real_rscript.is_file():
            raise InstallerError(f"所选 Rscript 不存在：{real_rscript}")
        private_root = ctx.data_dir / "r_portable"
        private_library = private_root / "library"
        shim = (
            private_root / "bin" / "x64" / "Rscript.cmd"
            if os.name == "nt"
            else private_root / "bin" / "Rscript"
        )
        ctx.log(
            f"复用外部 R（私有库 + R_LIBS shim，不修改系统 R）：{real_rscript}"
            f"（R {plan.get('version') or '未知版本'}，来源 {plan.get('source')}）"
        )
        private_library.mkdir(parents=True, exist_ok=True)
        if shim.is_file():
            try:
                versions, missing, _detail = _probe_r_packages(
                    shim,
                    library=private_library,
                    timeout=180,
                    cancel_event=ctx.cancel_event,
                )
            except InstallerError as exc:
                if ctx.cancel_event.is_set():
                    raise
                versions, missing = {}, list(R_TARGET_PACKAGES)
                ctx.log(f"现有 R shim/私有库探针失败（将重写 shim 并补齐）：{exc}")
            if not missing and versions:
                ctx.log(
                    f"复用已有 R 私有库与 shim：{shim}（{_format_r_versions(versions)}）"
                )
                ctx.end(3)
                ctx.dependency_result["r"] = {
                    **plan,
                    "mode": "reuse",
                    "real_rscript": str(real_rscript),
                    "shim": str(shim),
                    "library": str(private_library),
                    "drc": versions.get("drc", ""),
                    "packages": versions,
                }
                return {
                    "rscript": str(shim),
                    "drc": versions.get("drc", ""),
                    "packages": versions,
                    "reused": True,
                    "real_rscript": str(real_rscript),
                    "library": str(private_library),
                }
            ctx.log("现有 R 私有库或 shim 校验失败，补齐缺失包与 shim")
        private_library.mkdir(parents=True, exist_ok=True)
        failure = _install_drc_to_library(ctx, real_rscript, private_library)
        if failure:
            raise InstallerError(failure)
        _write_r_shim(shim, real_rscript, private_library)
        ctx.log(f"写入 R_LIBS shim：{shim}")
        versions, missing, detail = _probe_r_packages(
            shim,
            library=private_library,
            timeout=180,
            cancel_event=ctx.cancel_event,
        )
        if missing:
            raise InstallerError(
                f"R 包验收失败（经 shim），缺：{'、'.join(missing)}：{detail}"
            )
        ctx.log(f"R 包版本：{_format_r_versions(versions)}")
        ctx.end(3)
        ctx.dependency_result["r"] = {
            **plan,
            "mode": "reuse",
            "real_rscript": str(real_rscript),
            "shim": str(shim),
            "library": str(private_library),
            "drc": versions.get("drc", ""),
            "packages": versions,
        }
        return {
            "rscript": str(shim),
            "drc": versions.get("drc", ""),
            "packages": versions,
            "reused": True,
            "real_rscript": str(real_rscript),
            "library": str(private_library),
        }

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

    failure = _install_drc_to_library(ctx, rscript, library)
    if failure:
        raise InstallerError(failure)

    versions, missing, detail = _probe_r_packages(
        rscript, library=library, timeout=180, cancel_event=ctx.cancel_event
    )
    if missing:
        raise InstallerError(f"R 包验收失败，缺：{'、'.join(missing)}：{detail}")
    ctx.log(f"R 包版本：{_format_r_versions(versions)}")
    ctx.end(3)
    ctx.dependency_result["r"] = {
        **plan,
        "mode": plan.get("mode") or "download",
        "executable": str(rscript),
        "drc": versions.get("drc", ""),
        "packages": versions,
        "library": str(library),
    }
    return {"rscript": str(rscript), "drc": versions.get("drc", ""), "packages": versions}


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
    """4/6 薄壳：把 onedir 产物摊平到安装根——``<root>\\toxlib.exe`` + ``_internal\\``
    + 根级 ``installdir.txt``（b-1120 A1：与 ``<root>\\uninstaller.exe`` 同级）。

    b-1477：破坏性操作前先做 Restart Manager 占用预检（命中即提示关闭并点「重试」，
    绝不自动杀进程）；先把新根级薄壳完整落位，再清理旧布局 ``<root>\\toxlib\\``
    （b-930～b-1117）——旧目录清理遇占用按 _retry_io 有界重试，仍失败只记 WARN 不阻断。
    旧单文件残留（根级 ``toxlib.exe``/``installdir.txt``）由新产物原地覆盖，不再先删。
    """
    ctx.begin(4, "安装软件本体薄壳")
    source = _launcher_source(ctx)
    root = ctx.root
    target_exe = root / "toxlib.exe"
    target_internal = root / "_internal"
    pointer = root / "installdir.txt"
    legacy_dir = root / LAUNCHER_LEGACY_SUBDIR
    had_legacy = legacy_dir.exists()

    # b-1477 A：破坏性操作前只读预检占用进程；命中即停并提示用户关闭后重试。
    holders = _detect_shell_file_holders(root)
    if holders:
        message = _format_busy_hint(holders)
        ctx.log(message)
        raise InstallerError(message)

    def _remove_legacy_subdir() -> None:
        if not legacy_dir.exists():
            return
        if os.path.islink(str(legacy_dir)) or (
            hasattr(os.path, "isjunction") and os.path.isjunction(legacy_dir)
        ):
            if hasattr(os.path, "isjunction") and os.path.isjunction(legacy_dir):
                os.rmdir(legacy_dir)
            else:
                os.unlink(legacy_dir)
        elif legacy_dir.is_dir():
            # b-1477 C：只读文件先清只读后重试一次。
            shutil.rmtree(legacy_dir, onexc=_rmtree_remove_readonly)
        else:
            legacy_dir.unlink()

    def _replace_shell() -> None:
        """b-1477 B：先完整落位新根级薄壳（保留异常回滚），旧目录清理在之后另做。"""
        source_exe = source / "toxlib.exe"
        source_internal = source / "_internal"
        if not source_exe.is_file() or not source_internal.is_dir():
            raise OSError(f"薄壳源目录不完整：{source}")
        # 先把新 _internal 完整拷到临时目录，再换入；避免半成品。
        staged_internal = root / "_internal.new"
        if staged_internal.exists():
            shutil.rmtree(staged_internal)
        shutil.copytree(source_internal, staged_internal)
        stale_internal = root / "_internal.old"
        if stale_internal.exists():
            shutil.rmtree(stale_internal)
        moved_old = False
        try:
            if target_internal.exists():
                os.replace(str(target_internal), str(stale_internal))
                moved_old = True
            os.replace(str(staged_internal), str(target_internal))
        except OSError:
            if moved_old and not target_internal.exists() and stale_internal.exists():
                try:
                    os.replace(str(stale_internal), str(target_internal))
                except OSError:
                    pass
            shutil.rmtree(staged_internal, ignore_errors=True)
            raise
        if stale_internal.exists():
            shutil.rmtree(stale_internal, ignore_errors=True)
        temp_exe = root / "toxlib.exe.new"
        if temp_exe.exists():
            temp_exe.unlink()
        shutil.copy2(source_exe, temp_exe)
        os.replace(str(temp_exe), str(target_exe))

    try:
        _retry_io(
            _replace_shell,
            cancel_event=ctx.cancel_event,
            log=ctx.log,
            wait_path=target_exe,
        )
    except OSError as exc:
        # b-1477 C：优先显示真实失败路径（exc.filename），并附占用进程/关闭提示。
        failed_path = getattr(exc, "filename", None) or target_exe
        if _is_file_busy_error(exc):
            detail_holders = _holders_for_path(failed_path)
            if not detail_holders:
                detail_holders = _detect_shell_file_holders(root)
            hint = _format_busy_hint(detail_holders, fallback_path=failed_path)
        else:
            hint = "请检查该路径的权限/磁盘状态后点「重试」或重新运行安装器。"
        raise InstallerError(f"安装薄壳失败：{failed_path}（{exc}）。{hint}") from exc
    if not target_exe.is_file():
        raise InstallerError(f"安装薄壳失败：{target_exe}")
    if not target_internal.is_dir():
        raise InstallerError(f"安装薄壳失败：{target_internal}")
    # dist/toxlib/installdir.txt 写的是构建机路径/占位符；这里必须重写为安装根。
    try:
        _retry_io(
            pointer.write_text,
            str(root) + "\n",
            encoding="utf-8",
            cancel_event=ctx.cancel_event,
            log=ctx.log,
            wait_path=pointer,
        )
    except OSError as exc:
        raise InstallerError(f"写入薄壳指针失败：{pointer}（{exc}）") from exc
    # b-1477 B：新根级薄壳与指针已就位，再尽力清理旧布局目录；占用失败降级 WARN。
    if had_legacy:
        try:
            _retry_io(
                _remove_legacy_subdir,
                cancel_event=ctx.cancel_event,
                log=ctx.log,
                wait_path=legacy_dir,
            )
        except OSError as exc:
            failed_path = getattr(exc, "filename", None) or legacy_dir
            detail = f"{failed_path}（{exc}）"
            if _is_file_busy_error(exc):
                legacy_holders = _holders_for_path(failed_path)
                if not legacy_holders:
                    legacy_holders = _detect_shell_file_holders(root)
                if legacy_holders:
                    detail = "；".join(
                        f"进程 {item.get('name') or '未知进程'}"
                        f"（PID {item.get('pid')}）占用 {item.get('path') or failed_path}"
                        for item in legacy_holders[:3]
                    )
            ctx.log(
                f"[WARN] 旧目录 {legacy_dir} 仍有占用未清除：{detail}，"
                "关闭占用程序后可手动删除或下次安装重试"
            )
        if getattr(ctx, "shortcuts", "none") != "desktop":
            ctx.log(
                f"提示：旧布局目录 {legacy_dir} 的桌面快捷方式（若存在）可改指新程序：{target_exe}"
            )
    ctx.log(f"薄壳：{target_exe}")
    ctx.log(f"薄壳依赖目录：{target_internal}")
    ctx.log(f"指针：{pointer} → {root}")
    ctx.end(4)
    return {
        "toxlib": str(target_exe),
        "toxlib_dir": str(root),
        "internal": str(target_internal),
        "installdir": str(pointer),
    }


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


def _open_directory(path) -> bool:
    """b-1481 W4：用系统文件管理器打开目录；失败返回 False，绝不抛异常。"""
    try:
        target = Path(os.path.expandvars(str(path))).expanduser()
        if not target.is_dir():
            return False
        if os.name == "nt":
            starter = getattr(os, "startfile", None)
            if starter is None:
                return False
            starter(str(target))
            return True
        opener = shutil.which("open") or shutil.which("xdg-open")
        if not opener:
            return False
        subprocess.Popen(
            [opener, str(target)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return True
    except Exception:  # noqa: BLE001 - 打开目录失败不崩
        return False


def _ps_quote(text: str) -> str:
    """PowerShell 单引号字符串转义（单引号本身写两次）。"""
    return "'" + str(text).replace("'", "''") + "'"


def _create_desktop_shortcut(ctx: Context, destination: Path | None = None) -> Path | None:
    """在桌面建 ``toxlib.lnk``；起点指向桌面（根外）。失败抛异常，由调用方降级。"""
    # b-1120 A1：薄壳与 uninstaller.exe 同级在安装根，快捷方式指向根级 exe。
    target = ctx.root / "toxlib.exe"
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
    try:
        rc, out = _run_capture(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            timeout=60,
            cancel_event=getattr(ctx, "cancel_event", None),
        )
    except InstallerError as exc:
        if getattr(ctx, "cancel_event", None) is not None and ctx.cancel_event.is_set():
            raise
        raise OSError(f"PowerShell 快捷方式失败：{exc}") from exc
    if rc != 0 or not lnk.is_file():
        detail = (out or "").strip()
        raise OSError(f"PowerShell 退出码 {rc}：{detail[:200]}")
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
        ctx.log(f"桌面快捷方式：{path} → {ctx.root / 'toxlib.exe'}")
    return path


# --------------------------------------------------------------------------- #
# 旧版本检测（b-1205）：两条途径（桌面快捷方式 / 指定安装目录只读扫描）
# --------------------------------------------------------------------------- #
_VERSION_LINE_RE = re.compile(
    r"^\s*TOOL_VERSION_NUMBER\s*=\s*[\"']([^\"']+)[\"']", re.MULTILINE
)
_INSPECT_MARKERS = (
    LAUNCHER_EXE_NAME,
    f"{LAUNCHER_LEGACY_SUBDIR}/{LAUNCHER_EXE_NAME}",
    LAUNCHER_INTERNAL_NAME,
    LAUNCHER_POINTER_NAME,
    "adapters/ui/server.py",
    "core/version.py",
    "pyproject.toml",
    "uninstaller.exe",
    ".venv/Scripts/python.exe",
    ".python/python.exe",
    "r_portable/bin/x64/Rscript.exe",
    ".toxlib-update/applied-manifest.json",
)


def _read_install_version(root: Path) -> str | None:
    """读 ``<root>/core/version.py`` 的 ``TOOL_VERSION_NUMBER``（与 updater/launcher 同口径）。"""
    try:
        text = (root / "core" / "version.py").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    match = _VERSION_LINE_RE.search(text)
    return match.group(1).strip() if match else None


def inspect_install_dir(path) -> dict | None:
    """途径 (b)：只读文件级检查目录是否为 toxlib 安装根（b-1205）。

    不递归 walk、不运行目录内任何程序、不调用 ``detect_existing_environment``（探活子进程
    最长 180s）。返回 ``{root, version, layout, legacy, markers}``；不存在 / 非目录 /
    非 toxlib 目录 / 权限错 → None。
    """
    raw = str(path or "").strip()
    if not raw:
        return None
    try:
        root = Path(os.path.expandvars(raw)).expanduser()
        if not root.is_dir():
            return None
        root_exe = (root / LAUNCHER_EXE_NAME).is_file()
        legacy_exe = (root / LAUNCHER_LEGACY_SUBDIR / LAUNCHER_EXE_NAME).is_file()
        source_root = (root / "adapters" / "ui" / "server.py").is_file() and (
            root / "core" / "version.py"
        ).is_file()
        if root_exe:
            layout = "a1"
        elif legacy_exe and source_root:
            layout = "legacy"
        elif source_root:
            layout = "source"
        else:
            return None
        markers: list[str] = []
        for rel in _INSPECT_MARKERS:
            target = root / rel
            try:
                if target.is_file() or target.is_dir():
                    markers.append(rel)
            except OSError:
                continue
    except OSError:
        return None
    return {
        "root": str(root),
        "version": _read_install_version(root) or "未知版本",
        "layout": layout,
        "legacy": layout == "legacy",
        "markers": markers,
    }


def _same_root_config_data_dir(root) -> str | None:
    """命中同根旧安装时从 installer.json 取 ``data_dir``（仅 install_dir 与该根一致）。"""
    config = _read_installer_config()
    data_dir = config.get("data_dir")
    if not isinstance(data_dir, str) or not data_dir.strip():
        return None
    if not _same_path(config.get("install_dir"), root):
        return None
    return data_dir.strip()


def _shortcut_target_path(lnk: Path) -> str | None:
    """读 .lnk 的 TargetPath（只读 PowerShell WScript.Shell；显式 UTF-8 输出防中文路径乱码）。"""
    script = (
        "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; "
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$sc = $ws.CreateShortcut({_ps_quote(str(lnk))}); "
        "Write-Output $sc.TargetPath"
    )
    try:
        rc, out = _run_capture(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            timeout=20,
        )
    except Exception:  # noqa: BLE001 - 无 PowerShell / 超时 / 权限错 → 未检测到
        return None
    if rc != 0:
        return None
    for line in (out or "").splitlines():
        cleaned = line.replace("\ufeff", "").strip()
        if cleaned:
            return cleaned
    return None


def _install_from_shortcut_target(target: str) -> dict | None:
    try:
        path = Path(os.path.expandvars(str(target or "").strip())).expanduser()
    except (OSError, ValueError):
        return None
    if path.name.lower() != LAUNCHER_EXE_NAME.lower():
        return None
    try:
        if not path.is_file():
            return None
    except OSError:
        return None
    parent = path.parent
    # 旧 b-930 子目录布局：<root>\toxlib\toxlib.exe，根是 parent.parent；
    # 默认 A1 根也叫 toxlib（<LOCALAPPDATA>\toxlib\toxlib.exe），其 parent.parent 无源码标记。
    if parent.name.lower() == LAUNCHER_LEGACY_SUBDIR.lower():
        legacy_info = inspect_install_dir(parent.parent)
        if legacy_info is not None and legacy_info.get("layout") == "legacy":
            return legacy_info
    info = inspect_install_dir(parent)
    if info is not None and info.get("layout") == "a1":
        return info
    return None


def discover_existing_install_via_shortcut() -> dict | None:
    """途径 (a)：从 installer.json 记录的快捷方式（优先）或桌面 ``toxlib.lnk`` 解析旧安装（只读）。"""
    candidates: list[Path] = []
    config = _read_installer_config()
    configured = config.get("shortcut")
    if isinstance(configured, str) and configured.strip():
        try:
            cfg_lnk = Path(os.path.expandvars(configured.strip())).expanduser()
            if cfg_lnk.name.lower() == "toxlib.lnk" and cfg_lnk.is_file():
                candidates.append(cfg_lnk)
        except OSError:
            pass
    desktop = _desktop_dir()
    if desktop is not None:
        desktop_lnk = desktop / "toxlib.lnk"
        if not any(_same_path(item, desktop_lnk) for item in candidates):
            candidates.append(desktop_lnk)
    for lnk in candidates:
        try:
            if not lnk.is_file():
                continue
        except OSError:
            continue
        target = _shortcut_target_path(lnk)
        if not target:
            continue
        info = _install_from_shortcut_target(target)
        if info is None:
            continue
        info["via"] = "shortcut"
        info["shortcut"] = str(lnk)
        info["config_data_dir"] = _same_root_config_data_dir(info["root"])
        return info
    return None


def _skill_file_hashes(root: Path) -> dict[str, str]:
    """b-1216：逐文件 sha256（相对 POSIX 路径 → hex）；与 updater.skill_file_hashes 同算法。"""
    result: dict[str, str] = {}
    if not root.is_dir():
        return result
    paths: list[Path] = []
    for path in root.rglob("*"):
        try:
            if "__pycache__" in path.parts:
                continue
            if path.is_symlink() or not path.is_file():
                continue
        except OSError:
            continue
        paths.append(path)
    paths.sort(key=lambda p: p.relative_to(root).as_posix())
    for path in paths:
        rel = path.relative_to(root).as_posix()
        try:
            result[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            continue
    return result


def _skill_tree_digest(root: Path) -> str:
    """b-1216：skill 目录整体指纹；与 updater.skill_tree_digest 必须逐字节一致。"""
    hashes = _skill_file_hashes(root)
    payload = "".join(
        f"{rel}\0{digest}\n" for rel, digest in sorted(hashes.items())
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _skill_version_at(skill_dir: Path, fallback: str) -> str:
    """读 skill-manifest.json 的 version；缺失时退回应用版本号。"""
    try:
        raw = json.loads((skill_dir / SKILL_MANIFEST_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return fallback
    if isinstance(raw, dict):
        version = raw.get("version")
        if isinstance(version, str) and version.strip():
            return version.strip()
    return fallback


def user_local_bin_dir() -> Path:
    """Windows 用户可执行目录：``%USERPROFILE%\\.local\\bin``。"""
    home = os.environ.get("USERPROFILE") or str(Path.home())
    return Path(home) / ".local" / "bin"


def cli_shim_text(cli_exe: Path) -> str:
    """``toxlib.cmd`` 内容（CRLF；首行 rem 标记供卸载器识别自有 shim）。"""
    return f"@{CLI_SHIM_MARKER}\r\n@\"{cli_exe}\" %*\r\n"


class _WinRegStore:
    """HKCU\\Environment\\Path 读写（仅 Windows；失败由调用方降级 warning）。"""

    def read_user_path(self) -> str:
        import winreg

        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ
            ) as key:
                value, _kind = winreg.QueryValueEx(key, "Path")
                return str(value)
        except FileNotFoundError:
            return ""

    def write_user_path(self, value: str) -> None:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE
        ) as key:
            winreg.SetValueEx(key, "Path", 0, winreg.REG_EXPAND_SZ, value)


def _path_entry_key(value: str) -> str:
    raw = value.strip().strip('"')
    expanded = os.path.expandvars(raw)
    return os.path.normcase(os.path.normpath(expanded))


def ensure_user_path_entry(
    bin_dir: Path, *, registry=None, log=None
) -> dict:
    """把 ``bin_dir`` 幂等追加到 HKCU\\Environment\\Path（不覆盖已有值，失败只 warning）。"""
    result = {
        "changed": False,
        "bin_dir": str(bin_dir),
        "backup": None,
        "warning": None,
    }
    store = registry if registry is not None else _WinRegStore()
    try:
        old = store.read_user_path()
    except Exception as exc:  # noqa: BLE001 - 读不到用户 PATH 不阻塞安装
        result["warning"] = f"读取用户 PATH 失败，未追加：{exc}"
        if log is not None:
            log(f"[WARN] {result['warning']}")
        return result
    result["backup"] = old
    target = _path_entry_key(str(bin_dir))
    entries = [part for part in str(old or "").split(";") if part.strip()]
    if any(_path_entry_key(part) == target for part in entries):
        return result
    new_value = (
        (str(old).rstrip(";") + ";" if old and str(old).strip() else "")
        + str(bin_dir)
    )
    try:
        store.write_user_path(new_value)
    except Exception as exc:  # noqa: BLE001 - 写 PATH 失败不阻塞安装
        result["warning"] = f"写入用户 PATH 失败（不阻塞安装）：{exc}"
        if log is not None:
            log(f"[WARN] {result['warning']}")
        return result
    result["changed"] = True
    if log is not None:
        log(f"已将 {bin_dir} 追加到用户 PATH（旧值：{old!r}）")
    return result


def install_cli_shim(ctx: Context, cli: Path | None = None) -> dict:
    """在 ``~/.local/bin`` 创建/刷新 ``toxlib.cmd`` 并把该目录加到用户 PATH。"""
    cli = cli or (ctx.root / ".venv" / "Scripts" / "toxlib.exe")
    bin_dir = user_local_bin_dir()
    shim = bin_dir / CLI_SHIM_NAME
    info: dict = {
        "shim": str(shim),
        "created": False,
        "unchanged": False,
        "warnings": [],
        "path": None,
    }
    try:
        _retry_io(
            bin_dir.mkdir, parents=True, exist_ok=True, cancel_event=ctx.cancel_event
        )
        text = cli_shim_text(cli)
        old = None
        if shim.is_file():
            try:
                old = shim.read_bytes().decode("utf-8", errors="ignore")
            except OSError:
                old = None
        if old == text:
            info["unchanged"] = True
        else:
            temp = shim.with_name(shim.name + ".tmp")
            _retry_io(
                temp.write_text,
                text,
                encoding="utf-8",
                newline="",
                cancel_event=ctx.cancel_event,
            )
            _retry_io(os.replace, temp, shim, cancel_event=ctx.cancel_event)
            info["created"] = True
    except OSError as exc:
        msg = f"创建 CLI shim 失败（{shim}）：{exc}"
        info["warnings"].append(msg)
        ctx.log(f"[WARN] {msg}")
        return info
    ctx.log(f"CLI shim：{shim}")
    path_result = ensure_user_path_entry(bin_dir, log=ctx.log)
    info["path"] = path_result
    if path_result.get("warning"):
        info["warnings"].append(path_result["warning"])
    return info


def step_cli(ctx: Context) -> dict:
    """5/6 CLI：检查 .venv\\Scripts\\toxlib.exe，并建 ~/.local/bin/toxlib.cmd + 追加 PATH。"""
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
    shim = install_cli_shim(ctx, cli)
    ctx.end(5)
    return {
        "cli": str(cli),
        "shim": shim.get("shim"),
        "shim_created": bool(shim.get("created")),
        "path_updated": bool((shim.get("path") or {}).get("changed")),
        "warnings": shim.get("warnings") or [],
    }


def is_project_root(names) -> bool:
    """目录项里含 .git / study.toxproj / .claude 任一 → 项目根。"""
    return any(marker in set(names) for marker in PROJECT_MARKERS)


def discover_project_claudes(
    scan_root: str | Path, max_depth: int = 2, home: str | Path | None = None
) -> list[dict]:
    """扫描根下探测项目级 .claude（镜像 Mac ``discoverProjectClaudes``）。

    从扫描根（含根自身）广度优先最多 ``max_depth`` 层，跳过隐藏目录与常见排除
    目录；只探测、不创建任何东西。
    """
    root = Path(scan_root).expanduser()
    if not root.is_dir():
        return []
    home_path = Path(home).resolve() if home is not None else None
    results: list[dict] = []
    seen: set[Path] = set()

    def consider(directory: Path) -> None:
        resolved = directory.resolve()
        if home_path is not None and resolved == home_path:
            return
        if resolved in seen:
            return
        try:
            entries = list(directory.iterdir())
        except OSError:
            return
        names = {entry.name for entry in entries}
        markers = [marker for marker in PROJECT_MARKERS if marker in names]
        has_claude = (directory / ".claude").is_dir()
        if not markers and not has_claude:
            return
        seen.add(resolved)
        results.append(
            {
                "root": str(directory),
                "claude_dir": str(directory / ".claude"),
                "skills_dir": str(directory / ".claude" / "skills"),
                "has_claude": has_claude,
                "has_skills": (directory / ".claude" / "skills").is_dir(),
                "markers": markers,
                "other_agent_dirs": [
                    str(directory / sub)
                    for sub in OTHER_AGENT_PROJECT_DIRS
                    if (directory / sub).is_dir()
                ],
            }
        )

    consider(root)
    frontier = [root]
    depth = 0
    while depth < max_depth and frontier:
        next_frontier: list[Path] = []
        for parent in frontier:
            try:
                children = sorted(parent.iterdir())
            except OSError:
                continue
            for child in children:
                if child.name.startswith(".") or child.name in SCAN_SKIP_NAMES:
                    continue
                try:
                    if not child.is_dir():
                        continue
                except OSError:
                    continue
                consider(child)
                next_frontier.append(child)
        frontier = next_frontier
        depth += 1
    return results


def other_agent_skill_dirs(projects: list[dict]) -> list[str]:
    """所有候选项目下探测到的其它 agent 技能目录（只读列出，不建链）。"""
    dirs: list[str] = []
    for item in projects:
        dirs.extend(item.get("other_agent_dirs") or [])
    return dirs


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
    # b-1192：显式短超时 + 可取消；超时/失败降级为复制（取消照常抛出）。
    mklink_error: str | None = None
    try:
        rc, out = _run_capture(
            ["cmd", "/c", "mklink", "/J", str(dest), str(shared)],
            timeout=30,
            cancel_event=ctx.cancel_event,
        )
        if rc != 0:
            mklink_error = _tail(out, 300)
    except InstallerError as exc:
        if ctx.cancel_event.is_set():
            raise
        mklink_error = str(exc)
    if mklink_error is None:
        ctx.log(f"[ OK ] {dest} → {shared}（junction）")
    else:
        ctx.log(f"提示：mklink 建链接不可用（{mklink_error}），改用复制")
        try:
            _retry_io(shutil.copytree, shared, dest, cancel_event=ctx.cancel_event)
        except OSError as exc:
            ctx.log(f"[FAIL] 建链接与复制都失败：{dest}（{exc}）")
            failures.append(f"{dest}：{exc}")
            return
        ctx.log(f"[ OK ] {dest}（junction 不可用，已复制）")


def _load_agent_home_module(root: Path):
    """动态加载 ``<安装根>/adapters/agent_home.py``（b-1310：与插件共用同一逻辑/模板源）。"""
    candidates = [
        root / "adapters" / "agent_home.py",
        Path(__file__).resolve().parents[3] / "adapters" / "agent_home.py",
    ]
    for candidate in candidates:
        try:
            if not candidate.is_file():
                continue
            spec = importlib.util.spec_from_file_location(
                "toxlib_agent_home_installer", candidate
            )
            if spec is None or spec.loader is None:
                continue
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module
        except Exception:  # noqa: BLE001 - 加载失败按缺失处理，不阻断安装
            continue
    return None


def ensure_agent_home(ctx: Context) -> dict | None:
    """安装根 Agent 主目录 ensure（b-1310）：CLAUDE.md / settings.json / 三 provider skill 挂载。

    幂等；只更新缺失或未被手改的文件；用户手改冲突只在日志标 WARN，不覆盖、不记失败。
    """
    module = _load_agent_home_module(ctx.root)
    if module is None:
        ctx.log("[WARN] 找不到 adapters/agent_home.py，跳过 Agent 主目录 ensure")
        return None
    try:
        result = module.ensure_agent_home(ctx.root, skill_source_dir=ctx.skill_source_dir)
    except Exception as exc:  # noqa: BLE001 - ensure 失败不拖垮 skill 步骤
        ctx.log(f"[WARN] Agent 主目录 ensure 失败：{exc}")
        return None
    for rel in result.get("created") or []:
        ctx.log(f"[ OK ] Agent 主目录创建：{rel}")
    for rel in result.get("updated") or []:
        ctx.log(f"[ OK ] Agent 主目录更新：{rel}")
    for rel in result.get("unchanged") or []:
        ctx.log(f"[ OK ] Agent 主目录已就绪：{rel}")
    for item in result.get("conflicts") or []:
        path = item.get("path") if isinstance(item, dict) else str(item)
        reason = item.get("reason") if isinstance(item, dict) else ""
        ctx.log(f"[WARN] Agent 主目录冲突（保留用户内容，不覆盖）：{path}（{reason}）")
    for item in result.get("errors") or []:
        path = item.get("path") if isinstance(item, dict) else str(item)
        reason = item.get("reason") if isinstance(item, dict) else ""
        ctx.log(f"[WARN] Agent 主目录写入失败：{path}（{reason}）")
    return result


def step_skill(ctx: Context) -> list[str]:
    """6/6 skill：复制到共享源；安装根 Agent 主目录 ensure；项目级用 junction（免提权）或复制。"""
    ctx.begin(6, "安装 skill")
    if ctx.no_skill:
        ctx.log("--no-skill：跳过共享源与链接")
        ctx.end(6)
        return []
    source = ctx.root / "tools" / "mac" / "skill" / "toxlib"
    _install_skill_source(source, ctx.skill_source_dir, ctx)
    ensure_agent_home(ctx)
    failures: list[str] = []
    for project in ctx.projects:
        _link_project_skill(
            Path(project).expanduser(), ctx.skill_source_dir, ctx.create_claude, ctx, failures
        )
    if not ctx.projects:
        ctx.log("未指定 --project：skill 只装到共享源，没有建项目级链接")
    ctx.end(6)
    return failures


# --------------------------------------------------------------------------- #
# 应用设置（settings.json）合并（b-1084）
# --------------------------------------------------------------------------- #
def default_skill_source_dir(data_dir: Path | str) -> Path:
    """数据根下的 skill 共享源默认位置：``<data_root>/skill-source/toxlib``。"""
    return Path(data_dir).expanduser() / "skill-source" / "toxlib"


def legacy_data_notice(data_dir: Path | str) -> str | None:
    """旧 ``~/.toxlocal`` 兼容状态提示（安装器写日志 / 报告用，不修改旧数据）。

    b-1084 attempt-2：
    - 数据根指向旧根 ``~/.toxlocal``：运行时按旧根布局读取（状态直接在旧根根目录，
      而不是 ``~/.toxlocal/state``）；
    - 数据根为默认 ``~/.toxlib`` 且新状态目录尚无数据、旧根存在：运行时继续兼容读取
      旧根（原样保留、不删除不迁移）。
    """
    home = Path.home()
    legacy = home / ".toxlocal"
    default = home / ".toxlib"
    chosen = Path(os.path.expandvars(str(data_dir))).expanduser()

    def _norm(path: Path) -> str:
        return os.path.normcase(os.path.normpath(os.path.abspath(str(path))))

    if _norm(chosen) == _norm(legacy):
        return (
            f"数据根沿用旧版 {legacy}：运行时按旧根布局兼容读取"
            f"（状态位于旧根根目录，不删除旧数据）"
        )
    if _norm(chosen) == _norm(default) and legacy.exists():
        new_state = chosen / "state"
        has_new = False
        if new_state.exists():
            if new_state.is_dir():
                try:
                    has_new = any(new_state.iterdir())
                except OSError:
                    has_new = True
            else:
                has_new = True
        if not has_new:
            return (
                f"检测到旧数据目录 {legacy} 且新数据根尚无状态数据："
                "运行时将兼容读取旧数据（原样保留、不删除不迁移）"
            )
    return None


def resolve_gui_skill_source_for_data_root(
    data_dir: Path | str,
    configured_skill_source_dir: Path | str | None = None,
    explicit: bool = False,
) -> Path:
    """b-1084 attempt-3：GUI 数据根变更后的 skill 共享源解析（纯决策，可测试）。

    未显式自定义（explicit=False）→ 始终 ``<数据根>/skill-source/toxlib``；
    显式自定义（explicit=True 且有配置路径）→ 保留该路径不被数据根变更覆盖。
    """
    if explicit and configured_skill_source_dir:
        raw = os.path.expandvars(str(configured_skill_source_dir))
        return Path(raw).expanduser()
    raw_data = os.path.expandvars(str(data_dir))
    return default_skill_source_dir(Path(raw_data).expanduser())


def resolve_gui_start_selection(
    *,
    data_root_raw: str,
    skill_source_explicit: bool,
    configured_skill_source_dir: Path | str | None = None,
    python_choice: str = "",
    python_candidates: list | None = None,
    r_choice: str = "",
    r_candidates: list | None = None,
    scan_root_raw: str = "",
) -> dict:
    """抽出 tkinter「开始安装」/ 数据根回调里的纯决策（不依赖 Tk，可测试）。

    返回解析后的数据根与共享源、依赖复用/下载选择、扫描根以及 legacy 提示文本。
    """
    raw_data = (data_root_raw or "").strip() or DEFAULT_DATA_DIR
    data_dir = Path(os.path.expandvars(raw_data)).expanduser()
    skill_source_dir = resolve_gui_skill_source_for_data_root(
        data_dir, configured_skill_source_dir, explicit=skill_source_explicit
    )
    py_sel = resolve_gui_dependency_choice(
        python_choice, list(python_candidates or []), "python"
    )
    r_sel = resolve_gui_dependency_choice(
        r_choice, list(r_candidates or []), "r"
    )
    notice = legacy_data_notice(data_dir)
    return {
        "data_dir": data_dir,
        "skill_source_dir": skill_source_dir,
        "skill_source_explicit": bool(skill_source_explicit),
        "use_python": py_sel["executable"],
        "download_python": py_sel["download"],
        "use_rscript": r_sel["executable"],
        "download_r": r_sel["download"],
        "scan_root": (scan_root_raw or "").strip() or DEFAULT_SCAN_ROOT,
        "legacy_notice": notice or "",
    }


def default_settings_path() -> Path:
    """运行时 settings.json 的默认位置（与 ``adapters.ui.settings`` 同口径）。

    ``TOXLIB_SETTINGS`` 可覆盖（测试 / 非默认安装）；OS 配置根按平台：
    Windows ``%APPDATA%/toxlib/settings.json``、macOS Application Support、Linux XDG。
    """
    raw = os.environ.get("TOXLIB_SETTINGS")
    if raw:
        return Path(raw).expanduser()
    if os.name == "nt":
        base = os.environ.get("APPDATA")
        root = (
            Path(base)
            if base
            else Path.home() / "AppData" / "Roaming"
        )
        return root / "toxlib" / "settings.json"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "toxlib" / "settings.json"
    base = os.environ.get("XDG_CONFIG_HOME")
    return (Path(base) if base else Path.home() / ".config") / "toxlib" / "settings.json"


def merge_runtime_settings(
    data_dir: Path | str,
    *,
    settings_path: Path | None = None,
    dependencies: dict | None = None,
) -> Path:
    """把安装器选择的数据根 / 依赖选择合并写入运行时 settings.json（不覆盖其它键）。

    只写 ``paths.data_root``（以及可选 ``dependencies.python`` / ``dependencies.r``）；
    用户已有的显式 ``paths.state_home`` / ``paths.cache_home`` 保持优先（不覆盖）。
    返回写入的 settings.json 路径。
    """
    path = Path(settings_path) if settings_path else default_settings_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, ValueError):
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    paths = raw.get("paths")
    if not isinstance(paths, dict):
        paths = {}
    paths["data_root"] = str(Path(data_dir).expanduser())
    raw["paths"] = paths
    if isinstance(dependencies, dict) and dependencies:
        deps = raw.get("dependencies")
        if not isinstance(deps, dict):
            deps = {}
        for key in ("python", "r"):
            if key in dependencies:
                deps[key] = dependencies[key]
        raw["dependencies"] = deps
    raw.setdefault("version", 1)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(
        json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    os.replace(temp, path)
    return path


def write_installer_config(
    ctx: Context, version: str, *, shortcut: Path | None = None
) -> Path:
    """写 ``~/.toxlib/installer.json``（不写的话软件内更新不知道装在哪、从哪更新）。"""
    path = config_path()
    skill_links = [
        str(Path(project).expanduser() / ".claude" / "skills" / "toxlib")
        for project in ctx.projects
    ]
    plan = getattr(ctx, "dependency_plan", None) or {}
    result = getattr(ctx, "dependency_result", None) or {"python": {}, "r": {}}
    dep_record: dict = {}
    python_info = {**(plan.get("python") or {}), **(result.get("python") or {})}
    r_info = {**(plan.get("r") or {}), **(result.get("r") or {})}
    for key, info in (("python", python_info), ("r", r_info)):
        if info:
            dep_record[key] = info
    prefs = getattr(ctx, "dependency_preferences", None)
    if isinstance(prefs, dict) and prefs:
        dep_record["mode"] = {
            key: (
                prefs.get(key)
                if prefs.get(key) in ("auto", "download", "reuse")
                else "auto"
            )
            for key in ("python", "r")
        }
    skill_dir = ctx.root / "tools" / "mac" / "skill" / "toxlib"
    config = {
        "source": ctx.source,
        "install_dir": str(ctx.root),
        "data_dir": str(ctx.data_dir),
        "skill_source_dir": str(ctx.skill_source_dir),
        "scan_root": str(Path(getattr(ctx, "scan_root", DEFAULT_SCAN_ROOT)).expanduser()),
        "version": version,
        "installed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        # b-1216：skill 指纹（源目录哈希 + 清单版本），供启动幂等同步判是否过期。
        "skill_version": _skill_version_at(skill_dir, version),
        "skill_hash": _skill_tree_digest(skill_dir) if skill_dir.is_dir() else "",
    }
    if dep_record:
        config["dependencies"] = dep_record
        py_info = dep_record.get("python") or {}
        if py_info.get("mode") == "reuse" and py_info.get("executable"):
            config["python"] = str(py_info["executable"])
        r_dep = dep_record.get("r") or {}
        if r_dep.get("mode") == "reuse":
            real_r = r_dep.get("real_rscript") or r_dep.get("executable")
            if real_r:
                config["rscript"] = str(real_r)
            if r_dep.get("shim"):
                config["r_shim"] = str(r_dep["shim"])
    if ctx.projects:
        config["project_roots"] = [
            str(Path(project).expanduser()) for project in ctx.projects
        ]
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


class _ArpRegistryStore:
    """b-1481 W3：HKCU ARP 卸载项读写（纯标准库 winreg）。"""

    def __init__(self, subkey: str = ARP_UNINSTALL_SUBKEY) -> None:
        self.subkey = subkey

    def write(self, values: dict) -> None:
        import winreg

        with winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER, self.subkey, 0, winreg.KEY_SET_VALUE
        ) as key:
            for name, value in values.items():
                if isinstance(value, int):
                    winreg.SetValueEx(key, name, 0, winreg.REG_DWORD, int(value))
                else:
                    winreg.SetValueEx(key, name, 0, winreg.REG_SZ, str(value))


def _arp_install_version(root: Path) -> str:
    """b-1481 W3：DisplayVersion 取安装根 core/version.py，回退 INSTALLER_VERSION。"""
    return _read_install_version(root) or INSTALLER_VERSION


def build_arp_uninstall_values(root: Path, *, version: str | None = None) -> dict:
    """b-1481 W3：ARP 卸载项值（纯函数，便于离线测试）。"""
    root_abs = Path(os.path.abspath(str(root)))
    resolved_version = version or _arp_install_version(root_abs)
    uninstaller = root_abs / "uninstaller.exe"
    return {
        "DisplayName": ARP_DISPLAY_NAME,
        "DisplayVersion": resolved_version,
        "InstallLocation": str(root_abs),
        "DisplayIcon": str(root_abs / LAUNCHER_EXE_NAME),
        "UninstallString": f'"{uninstaller}"',
        "QuietUninstallString": f'"{uninstaller}" --yes',
        "NoModify": 1,
        "NoRepair": 1,
    }


def register_arp_uninstall_entry(
    root: Path,
    *,
    log=None,
    registry=None,
    platform: str | None = None,
) -> dict:
    """b-1481 W3：安装成功后写/刷新 HKCU ARP 卸载项；失败只 WARN 不影响安装。"""
    result = {"written": False, "skipped": False, "values": None, "warning": None}
    plat = os.name if platform is None else platform
    if plat != "nt":
        result["skipped"] = True
        if log is not None:
            log("跳过 ARP 卸载项注册（非 Windows）")
        return result
    root_abs = Path(os.path.abspath(str(root)))
    if not (root_abs / "uninstaller.exe").is_file():
        result["skipped"] = True
        if log is not None:
            log("提示：未找到 uninstaller.exe，跳过 ARP 卸载项注册")
        return result
    values = build_arp_uninstall_values(root_abs)
    result["values"] = values
    store = registry if registry is not None else _ArpRegistryStore()
    try:
        store.write(values)
    except Exception as exc:  # noqa: BLE001 - 写注册表失败不阻塞安装
        result["warning"] = f"写入 ARP 卸载项失败（不影响安装）：{exc}"
        if log is not None:
            log(f"[WARN] {result['warning']}")
        return result
    result["written"] = True
    if log is not None:
        log(
            f"已注册 ARP 卸载项：HKCU\\{ARP_UNINSTALL_SUBKEY}"
            f"（版本 {values['DisplayVersion']}）"
        )
    return result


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


def _runtime_dependency_update(ctx: Context) -> dict:
    """按依赖计划生成要合并进 settings.json 的 dependencies 更新。"""
    plan = getattr(ctx, "dependency_plan", None) or {}
    result = getattr(ctx, "dependency_result", None) or {"python": {}, "r": {}}
    update: dict = {}
    py_plan = plan.get("python") or {}
    py_mode = py_plan.get("mode")
    if py_mode == "reuse":
        exe = (result.get("python") or {}).get("executable") or py_plan.get("executable")
        if exe:
            update["python"] = str(exe)
    elif py_mode == "download":
        update["python"] = None
    r_plan = plan.get("r") or {}
    r_mode = r_plan.get("mode")
    if r_mode == "reuse":
        info = result.get("r") or {}
        shim = info.get("shim") or info.get("rscript")
        if shim:
            update["r"] = str(shim)
    elif r_mode == "download":
        update["r"] = None
    return update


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
            "（跳过 Python 运行时与 R/目标 R 包下载）"
        )
    elif any(
        existing.get(key)
        for key in (
            "python_runtime_ok",
            "venv_ok",
            "rscript_ok",
            "drc_ok",
            "r_packages_ok",
            "shell_ok",
        )
    ):
        ctx.log("检测到部分已有环境，仅补齐缺失或损坏的依赖")
    else:
        ctx.log("未检测到可复用的已有环境，执行完整安装")
    # b-1086：探测本机 Python/R 候选并决定复用 / 下载分支（不联网）。
    plan = getattr(ctx, "dependency_plan", None) or build_dependency_plan(ctx, existing)
    ctx.dependency_plan = plan
    log_dependency_plan(ctx, plan)
    package = step_package(ctx)
    ctx.check()
    step_python(ctx, existing=existing)
    ctx.check()
    step_r(ctx, existing=existing)
    ctx.check()
    step_shell(ctx)
    ctx.check()
    # b-1481 W1：只读检测 WebView2 Runtime 并记日志（缺失只 WARN 提示，不下载、不阻断）。
    log_webview2_status(ctx)
    step_cli(ctx)
    ctx.check()
    failures = step_skill(ctx)
    config = write_installer_config(ctx, package["version"])
    ctx.log(f"安装器配置已写入：{config}")
    try:
        settings_file = merge_runtime_settings(
            ctx.data_dir, dependencies=_runtime_dependency_update(ctx)
        )
        ctx.log(f"应用设置已合并写入：{settings_file}")
        notice = legacy_data_notice(ctx.data_dir)
        if notice:
            ctx.log(notice)
    except OSError as exc:
        ctx.log(f"提示：写入应用设置失败（{exc}）；安装不受影响")
    _install_uninstaller(ctx)
    # b-1481 W3：写/刷新 HKCU ARP 卸载项（失败只 WARN，不影响安装结果）。
    try:
        register_arp_uninstall_entry(ctx.root, log=ctx.log)
    except Exception as exc:  # noqa: BLE001 - 兜底：注册表异常不影响安装
        ctx.log(f"[WARN] 注册 ARP 卸载项异常（不影响安装）：{exc}")
    if failures:
        raise InstallerNonFatalError(
            "核心安装已完成（Python / R / R 包 / 薄壳 / CLI 已就位，settings 与 installer.json 已写入），"
            "但非核心步骤失败：skill 链接："
            + "；".join(failures)
            + "。可稍后手动处理或重试建链。"
        )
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


def _launch_blocked_by_test_seam() -> bool:
    """测试缝（b-936 / b-1205）：不实际拉起 toxlib GUI（避免 pytest / 隔离探针占端口）。"""
    return _env_truthy("TOXLIB_INSTALLER_TEST_START") or _env_truthy(
        "TOXLIB_INSTALLER_TEST_AUTO_CLOSE"
    )


def _log_launch_failure(log, message: str, exe: Path) -> None:
    if log is None:
        return
    try:
        log(f"提示：{message}；可手动双击 {exe} 启动")
    except Exception:  # noqa: BLE001 - 日志回调异常不影响安装结果
        pass


#: b-1213：拉起子程序时剥离的环境变量（Windows 环境键大小写不敏感，按 upper() 匹配）。
_CHILD_ENV_STRIP_KEYS = frozenset(
    {
        "TCL_LIBRARY",
        "TK_LIBRARY",
        "TCLPATH",
        "TK_PATH",
        "TCL_DATA",
        "TK_DATA",
        "_PYI_APPLICATION_HOME_DIR",
        "_PYI_ARCHIVE_FILE",
        "_PYI_PARENT_PROCESS_LEVEL",
    }
)


def _sanitize_child_env(env, extra_keys=()) -> dict[str, str]:
    """去掉 Tcl/Tk 与 PyInstaller 残留键后的环境变量副本（b-1213）。"""
    strip = _CHILD_ENV_STRIP_KEYS | {str(key).upper() for key in extra_keys}
    return {key: value for key, value in env.items() if key.upper() not in strip}


def launch_installed_app(root, log=None) -> tuple[bool, str]:
    """安装完成后分离启动 ``<root>\\toxlib.exe``（b-1205）。

    ``DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP`` + DEVNULL、不 wait（薄壳常驻等 UI
    子进程）；启动失败返回 ``(False, 原因)``，不抛异常、不改安装退出码。
    b-1213：Popen 传清洗后的 env，避免安装器（PyInstaller 内嵌 Tcl/Tk）的
    ``TCL_LIBRARY``/``TK_LIBRARY`` 等污染 toxlib 进程。
    """
    base = Path(os.path.expandvars(str(root))).expanduser()
    exe = base / LAUNCHER_EXE_NAME
    try:
        present = exe.is_file()
    except OSError:
        present = False
    if not present:
        message = f"未找到启动器：{exe}"
        _log_launch_failure(log, message, exe)
        return False, message
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
        subprocess, "CREATE_NEW_PROCESS_GROUP", 0
    )
    env = _sanitize_child_env(os.environ)
    try:
        proc = subprocess.Popen(
            [str(exe)],
            cwd=str(base),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=flags,
        )
    except OSError as exc:
        message = f"自动启动失败：{exc}"
        _log_launch_failure(log, message, exe)
        return False, message
    time.sleep(0.3)
    try:
        returncode = proc.poll()
    except Exception:  # noqa: BLE001 - 查询失败按仍在运行处理
        returncode = None
    if returncode not in (None, 0):
        message = f"自动启动失败（退出码 {returncode}）"
        _log_launch_failure(log, message, exe)
        return False, message
    message = f"已启动 toxlib：{exe}"
    if log is not None:
        try:
            log(message)
        except Exception:  # noqa: BLE001
            pass
    return True, message


def run_skill_only(ctx: Context, log) -> int:
    """``--skill-only``：只跑 skill 共享源 + 可选项目链接，不下载、不写 installer.json。

    对齐 Mac ``--skill-only install`` 语义；源取本地已有安装根
    ``<install_root>/tools/mac/skill/toxlib``，不存在直接报错退 1。
    """
    ctx._log_fn = log  # type: ignore[attr-defined]
    ctx._progress_fn = lambda done, total: None  # type: ignore[attr-defined]
    source = ctx.root / "tools" / "mac" / "skill" / "toxlib"
    if not (source / "SKILL.md").is_file():
        log(
            f"[FAIL] 找不到本地 skill 源：{source}"
            "（请先完成安装或更新到带 skill 的版本）",
            err=True,
        )
        return EXIT_FAIL
    log("只跑 skill 步骤（--skill-only）")
    try:
        failures = step_skill(ctx)
    except InstallerError as exc:
        log(f"\n[FAIL] {exc}", err=True)
        return EXIT_FAIL
    except Exception as exc:  # noqa: BLE001 - 黑框里不甩 traceback
        log(f"\n[FAIL] 意外错误：{exc}", err=True)
        return EXIT_FAIL
    log("\n（--skill-only：安装器配置未写入）")
    return EXIT_FAIL if failures else EXIT_OK


def run_cli(ctx: Context, log, *, launch: bool = False) -> int:
    """``--yes``：进度走 ``log``（stdout + ``--log-file``），不依赖 stdout 重定向。

    ``launch=True``（b-1205，``--yes --launch``）：核心安装完成（成功或仅非核心步骤失败）
    后启动 toxlib；硬失败不启动；启动失败只记日志、退出码不变。
    """
    ctx._log_fn = log  # type: ignore[attr-defined]
    ctx._progress_fn = lambda done, total: None  # type: ignore[attr-defined]
    ctx._byte_progress_fn = _make_byte_progress_logger(log)  # type: ignore[attr-defined]

    def maybe_launch() -> None:
        if not launch or _launch_blocked_by_test_seam():
            return
        try:
            launch_installed_app(ctx.root, log)
        except Exception as exc:  # noqa: BLE001 - 启动失败不影响安装结果
            log(f"提示：自动启动失败：{exc}")

    try:
        result = run_steps(ctx)
    except InstallerNonFatalError as exc:
        log(f"\n[WARN] {exc}", err=True)
        maybe_launch()
        return EXIT_FAIL
    except InstallerError as exc:
        log(f"\n[FAIL] {exc}", err=True)
        return EXIT_FAIL
    except Exception as exc:  # noqa: BLE001 - 黑框里不甩 traceback
        log(f"\n[FAIL] 意外错误：{exc}", err=True)
        return EXIT_FAIL
    log(f"\n安装完成：toxlib {result['version']} → {result['root']}")
    maybe_launch()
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


def _validate_data_root(text: str) -> str | None:
    """选项页数据目录校验（b-1084）：非空、展开后为绝对路径、若存在须是目录。"""
    raw = (text or "").strip()
    if not raw:
        return "数据目录不能为空。"
    path = Path(os.path.expandvars(raw)).expanduser()
    if not path.is_absolute():
        return f"数据目录必须是绝对路径（可用 ~ 开头，例如 ~/.toxlib）：{raw}"
    if path.exists() and not path.is_dir():
        return f"数据目录已存在但不是文件夹：{path}"
    return None


def run_gui(ctx: Context, write_line, start_log=None) -> int:
    import tkinter as tk
    import webbrowser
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
    # b-1477：运行时选 CJK 安全字体并显式设到所有 Text/ScrolledText（不让 TkFixedFont
    # 在缺中文字形的机器上回退挤压中文笔画）。
    ui_font_family, ui_font_fallback = _resolve_cjk_font(app)
    # b-1205：按屏幕逻辑尺寸自适应初始几何，避免 125% DPI 缩放下窗口超出 1080p 屏幕。
    screen_w = app.winfo_screenwidth()
    screen_h = app.winfo_screenheight()
    win_w = min(900, max(700, screen_w - 40))
    win_h = min(900, max(560, screen_h - 100))
    app.geometry(f"{win_w}x{win_h}")
    app.minsize(min(760, win_w), min(620, win_h))
    # --windowed 构建没有控制台，无需再隐藏任何窗口（b-929）。

    state = {
        "code": EXIT_FAIL,
        "running": False,
        "started": False,
        "ui_font": ui_font_family,
        "ui_font_fallback": ui_font_fallback,
    }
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

    # b-1205：底部操作区先 pack(side="bottom") 固定可见，不被中间内容挤出；
    # 中间内容放入 Canvas + ttk.Scrollbar 可滚动区（顶部标题保持固定）。
    bottom = tk.Frame(options)
    bottom.pack(side="bottom", fill="x", padx=14, pady=(10, 12))
    start_button = tk.Button(bottom, text="开始安装", width=12)
    start_button.pack(side="left")
    exit_button = tk.Button(bottom, text="退出", width=12, command=lambda: close())
    exit_button.pack(side="left", padx=(8, 0))

    options_scroll = tk.Frame(options)
    options_scroll.pack(side="top", fill="both", expand=True)
    options_canvas = tk.Canvas(options_scroll, highlightthickness=0)
    options_scrollbar = ttk.Scrollbar(
        options_scroll, orient="vertical", command=options_canvas.yview
    )
    options_canvas.configure(yscrollcommand=options_scrollbar.set)
    options_canvas.pack(side="left", fill="both", expand=True)
    options_scrollbar.pack(side="right", fill="y")
    options_inner = tk.Frame(options_canvas)
    options_window = options_canvas.create_window(
        (0, 0), window=options_inner, anchor="nw"
    )

    def _sync_options_scrollregion(_event: object = None) -> None:
        options_canvas.configure(scrollregion=options_canvas.bbox("all"))

    def _sync_options_inner_width(event) -> None:
        options_canvas.itemconfigure(options_window, width=event.width)

    options_inner.bind("<Configure>", _sync_options_scrollregion)
    options_canvas.bind("<Configure>", _sync_options_inner_width)

    def _is_descendant_or_self(widget: object, ancestor: object) -> bool:
        current = widget
        try:
            while current is not None:
                if current is ancestor:
                    return True
                current = getattr(current, "master", None)
        except Exception:  # noqa: BLE001
            return False
        return False

    def _on_options_mousewheel(event) -> None:
        delta = getattr(event, "delta", 0) or 0
        if delta == 0:
            return
        steps = int(-delta / 120)
        if steps == 0:
            steps = -1 if delta > 0 else 1
        target = getattr(event, "widget", None)
        if target is not None and _is_descendant_or_self(target, proj_canvas):
            proj_canvas.yview_scroll(steps, "units")
            return
        options_canvas.yview_scroll(steps, "units")

    def _bind_options_mousewheel(_event: object = None) -> None:
        app.bind_all("<MouseWheel>", _on_options_mousewheel)

    def _unbind_options_mousewheel(_event: object = None) -> None:
        app.unbind_all("<MouseWheel>")

    def _on_options_scroll_leave(_event: object = None) -> None:
        def check() -> None:
            try:
                if not options.winfo_ismapped():
                    return
                hovered = app.winfo_containing(*app.winfo_pointerxy())
            except Exception:  # noqa: BLE001
                hovered = None
            if not _is_descendant_or_self(hovered, options_scroll):
                _unbind_options_mousewheel()

        try:
            app.after_idle(check)
        except Exception:  # noqa: BLE001
            pass

    options_scroll.bind("<Enter>", _bind_options_mousewheel)
    options_scroll.bind("<Leave>", _on_options_scroll_leave)

    box = tk.LabelFrame(options_inner, text="安装参数", padx=10, pady=8)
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

    # b-1205：常驻提示 + 旧安装检测状态（后台线程 / 防抖扫描，事件经 events 队列回主线程）。
    tk.Label(
        box,
        text="如果之前已经下载过软件，请指定当时的安装目录来更新",
        anchor="w",
        fg="#666666",
    ).pack(fill="x", pady=(0, 4))
    existing_hint_var = tk.StringVar(value="")
    existing_hint_label = tk.Label(
        box, textvariable=existing_hint_var, anchor="w", fg="#2b579a",
        wraplength=820, justify="left",
    )
    existing_hint_label.pack(fill="x", pady=(0, 4))

    # b-1084：数据目录（数据根，默认 ~/.toxlib；可修改 / 浏览 / 恢复默认）。
    default_data = str(Path(os.path.expandvars(DEFAULT_DATA_DIR)).expanduser())
    data_row = tk.Frame(box)
    data_row.pack(fill="x", pady=(0, 6))
    tk.Label(data_row, text="数据目录：", width=10, anchor="w").pack(side="left")
    data_var = tk.StringVar(value=str(ctx.data_dir))
    data_entry = tk.Entry(data_row, textvariable=data_var)
    data_entry.pack(side="left", fill="x", expand=True)

    def browse_data() -> None:
        chosen = filedialog.askdirectory(
            title="选择数据目录", initialdir=data_var.get().strip() or default_data
        )
        if chosen:
            data_var.set(chosen)

    tk.Button(data_row, text="浏览…", width=8, command=browse_data).pack(
        side="left", padx=(6, 0)
    )
    tk.Button(
        data_row, text="恢复默认", width=10, command=lambda: data_var.set(default_data)
    ).pack(side="left", padx=(6, 0))

    # b-1084 attempt-3：数据根变更后实时显示 skill 共享源跟随结果与 legacy 提示
    # （走与「开始安装」相同的纯解析函数，控件回调可测）。
    skill_source_hint_var = tk.StringVar(value="")
    legacy_hint_var = tk.StringVar(value="")
    tk.Label(box, textvariable=skill_source_hint_var, anchor="w", fg="#666666").pack(
        fill="x", pady=(0, 2)
    )
    tk.Label(
        box, textvariable=legacy_hint_var, anchor="w", fg="#b00020", wraplength=820,
        justify="left",
    ).pack(fill="x", pady=(0, 4))

    def refresh_data_root_hints(*_args: object) -> None:
        selection = resolve_gui_start_selection(
            data_root_raw=data_var.get(),
            skill_source_explicit=getattr(ctx, "skill_source_explicit", True),
            configured_skill_source_dir=getattr(ctx, "skill_source_dir", None),
        )
        skill_source_hint_var.set(f"skill 共享源：{selection['skill_source_dir']}")
        legacy_hint_var.set(selection["legacy_notice"])

    data_var.trace_add("write", refresh_data_root_hints)
    refresh_data_root_hints()

    # b-1205：旧版本检测（只两条途径：桌面快捷方式 / 指定安装目录只读扫描）。
    # 不调用 detect_existing_environment（探活子进程最长 180s），不阻塞 Tk 主线程。
    existing_state: dict = {
        "root_edited": False,
        "data_edited": False,
        "setting_root": False,
        "setting_data": False,
        "generation": 0,
        "debounce_id": None,
        "current_info": None,
    }

    def maybe_prefill_existing_data(info: dict) -> None:
        cfg_data = (info or {}).get("config_data_dir")
        if not cfg_data or existing_state.get("data_edited"):
            return
        if data_var.get().strip() == cfg_data:
            return
        existing_state["setting_data"] = True
        try:
            data_var.set(cfg_data)
        finally:
            existing_state["setting_data"] = False

    def prefill_existing_root(info: dict) -> bool:
        if existing_state.get("root_edited"):
            return False
        target = str(info.get("root") or "")
        if not target:
            return False
        existing_state["setting_root"] = True
        try:
            root_var.set(target)
        finally:
            existing_state["setting_root"] = False
        # 作废预填前针对旧 root 的扫描结果
        existing_state["generation"] = existing_state.get("generation", 0) + 1
        debounce_id = existing_state.get("debounce_id")
        if debounce_id is not None:
            try:
                app.after_cancel(debounce_id)
            except Exception:  # noqa: BLE001
                pass
            existing_state["debounce_id"] = None
        return True

    def format_existing_hint(info: dict, *, prefilled: bool) -> str:
        if prefilled:
            text = (
                f"检测到已安装的 toxlib {info.get('version') or '未知版本'}："
                f"{info.get('root')}；继续将复用已有 Python/R 依赖，仅更新程序文件"
            )
        else:
            text = (
                f"另检测到已安装的 toxlib {info.get('version') or '未知版本'}："
                f"{info.get('root')}（可改用该目录来更新）"
            )
        if info.get("layout") == "legacy":
            text += "（旧版子目录布局，安装时将迁移到根级）"
        return text

    def show_existing_hint(text: str, color: str = "#2b579a") -> None:
        try:
            existing_hint_label.configure(fg=color)
            existing_hint_var.set(text)
        except Exception:  # noqa: BLE001
            pass

    def handle_existing_event(payload: dict) -> None:
        kind = payload.get("kind")
        if kind == "shortcut":
            info = payload.get("info")
            if not info:
                return
            existing_state["shortcut_info"] = info
            if not existing_state.get("root_edited"):
                prefill_existing_root(info)
                maybe_prefill_existing_data(info)
                existing_state["current_info"] = info
                show_existing_hint(format_existing_hint(info, prefilled=True))
            elif existing_state.get("current_info") is None:
                # 用户已手改目录：只提示，不覆盖输入
                show_existing_hint(format_existing_hint(info, prefilled=False))
            return
        if payload.get("generation") != existing_state.get("generation"):
            return
        raw = str(payload.get("root") or "")
        info = payload.get("info")
        shortcut_info = existing_state.get("shortcut_info")
        shortcut_note = (
            format_existing_hint(shortcut_info, prefilled=False)
            if shortcut_info and existing_state.get("root_edited")
            else ""
        )
        if info:
            existing_state["current_info"] = info
            maybe_prefill_existing_data(info)
            show_existing_hint(format_existing_hint(info, prefilled=True))
        elif payload.get("nonempty"):
            existing_state["current_info"] = None
            text = f"该目录不是 toxlib 安装目录，将按全新安装处理：{raw}"
            if shortcut_note:
                text += "\n" + shortcut_note
            show_existing_hint(text, "#b06000")
        else:
            existing_state["current_info"] = None
            show_existing_hint(shortcut_note)

    def scan_root_async() -> None:
        existing_state["debounce_id"] = None
        raw = root_var.get().strip()
        generation = existing_state.get("generation", 0)

        def worker_existing_scan() -> None:
            info = None
            nonempty = False
            if raw:
                path = Path(os.path.expandvars(raw)).expanduser()
                try:
                    is_dir = path.is_dir()
                    nonempty = bool(is_dir and any(path.iterdir()))
                except OSError:
                    is_dir, nonempty = False, False
                if nonempty:
                    try:
                        info = inspect_install_dir(path)
                    except Exception:  # noqa: BLE001
                        info = None
                    if info is not None:
                        info["config_data_dir"] = _same_root_config_data_dir(info["root"])
            events.put(
                (
                    "existing",
                    {
                        "kind": "scan",
                        "generation": generation,
                        "root": raw,
                        "info": info,
                        "nonempty": nonempty,
                    },
                )
            )

        threading.Thread(target=worker_existing_scan, daemon=True).start()

    def schedule_root_scan() -> None:
        existing_state["generation"] = existing_state.get("generation", 0) + 1
        existing_state["current_info"] = None
        debounce_id = existing_state.get("debounce_id")
        if debounce_id is not None:
            try:
                app.after_cancel(debounce_id)
            except Exception:  # noqa: BLE001
                pass
        existing_state["debounce_id"] = app.after(400, scan_root_async)

    def on_root_change(*_args: object) -> None:
        if existing_state.get("setting_root"):
            return
        existing_state["root_edited"] = True
        schedule_root_scan()

    def on_data_change(*_args: object) -> None:
        if existing_state.get("setting_data"):
            return
        existing_state["data_edited"] = True

    root_var.trace_add("write", on_root_change)
    data_var.trace_add("write", on_data_change)

    def detect_existing_shortcut_async() -> None:
        def worker_existing_shortcut() -> None:
            info = None
            try:
                info = discover_existing_install_via_shortcut()
            except Exception:  # noqa: BLE001 - 快捷方式途径失败静默跳过
                info = None
            events.put(("existing", {"kind": "shortcut", "info": info}))

        threading.Thread(target=worker_existing_shortcut, daemon=True).start()

    # b-1086：依赖探测与复用 / 下载选择；b-1192 三态（自动 / 候选 / 下载官方）+
    # 读取 settings.json / installer.json 预填 + 按来源分组去重 + 非阻塞扫描。
    dep_box = tk.LabelFrame(options_inner, text="Python / R 依赖（自动探测本机已有环境）", padx=8, pady=6)
    dep_box.pack(fill="x", padx=14, pady=(8, 0))
    tk.Label(
        dep_box,
        text="Python 仅 3.12.x 适用、R 需 >=4.2；三态选择：自动（复用首个适用候选，"
        "无候选则下载官方）/ 指定候选 / 下载官方。",
        anchor="w",
        fg="#666666",
    ).pack(fill="x")
    dep_saved_var = tk.StringVar(value="")
    tk.Label(
        dep_box, textvariable=dep_saved_var, anchor="w", fg="#555555", justify="left",
        wraplength=820,
    ).pack(fill="x", pady=(2, 0))
    dep_python_frame = tk.Frame(dep_box)
    dep_python_frame.pack(fill="x", pady=(4, 0))
    dep_r_frame = tk.Frame(dep_box)
    dep_r_frame.pack(fill="x", pady=(4, 0))
    initial_prefs = read_dependency_preferences()
    dep_state = {
        "python": [],
        "r": [],
        "scanned": False,
        "scanning": False,
        "done": None,
        "result": None,
        "rendered": None,
        "preferences": initial_prefs,
        "user_touched": {"python": False, "r": False},
    }
    py_choice_var = tk.StringVar(value=initial_prefs["python"]["choice"])
    r_choice_var = tk.StringVar(value=initial_prefs["r"]["choice"])

    def describe_saved_preferences() -> str:
        prefs = dep_state.get("preferences") or {}
        parts = []
        for kind, label in (("python", "Python"), ("r", "R")):
            item = prefs.get(kind) or {}
            saved = item.get("saved")
            pref = item.get("preference") or "auto"
            if saved:
                parts.append(f"{label} 已保存：{saved}（复用）")
            elif pref == "download":
                parts.append(f"{label} 已保存：自动；上次偏好：下载官方")
            elif pref == "reuse":
                parts.append(f"{label} 已保存：自动；上次偏好：复用（路径已失效，按自动处理）")
            else:
                parts.append(f"{label} 已保存：自动")
        return "当前设置（settings.json / installer.json）：" + "；".join(parts)

    dep_saved_var.set(describe_saved_preferences())

    def render_dependencies(result: dict) -> None:
        dep_state["python"] = dedupe_dependency_candidates(
            "python", list(result.get("python") or [])
        )
        dep_state["r"] = dedupe_dependency_candidates(
            "r", list(result.get("r") or [])
        )
        dep_state["scanned"] = True
        dep_state["rendered"] = result
        dep_state["error"] = result.get("error")
        dep_state["module_missing"] = bool(result.get("module_missing"))
        for frame in (dep_python_frame, dep_r_frame):
            for child in frame.winfo_children():
                child.destroy()
        specs = (
            ("python", py_choice_var, dep_python_frame, "Python（复用需 3.12.x）",
             "下载官方 Python 3.12（python-build-standalone）"),
            ("r", r_choice_var, dep_r_frame, "R（复用需 >=4.2）",
             "下载官方 R 4.6.2（CRAN 安装器）"),
        )
        for kind, var, frame, title, download_label in specs:
            tk.Label(frame, text=title, anchor="w", font=("Microsoft YaHei UI", 9, "bold")).pack(anchor="w")
            candidates = list(dep_state[kind])
            current = (var.get() or "").strip() or "auto"
            # 已保存但不在扫描结果里的复用路径也展示（避免静默丢失当前选择）。
            if current.startswith("reuse:"):
                saved_path = current.split(":", 1)[1].lstrip(":")
                if saved_path and not any(
                    str(c.get("executable")) == saved_path for c in candidates
                ):
                    candidates = [
                        {
                            "kind": kind,
                            "executable": saved_path,
                            "path": saved_path,
                            "version": "未知版本",
                            "source": "settings",
                            "applicable": True,
                            "reason": "当前保存的选择（未在本次扫描结果中）",
                        },
                        *candidates,
                    ]
            applicable = [item for item in candidates if item.get("applicable")]
            if not dep_state["user_touched"].get(kind):
                if current == "auto" and not applicable and result.get("module_missing"):
                    # 模块缺失/扫描为空：默认下载官方（状态显示仍保留 auto 语义）
                    pass
            # 三态：自动 / 每个候选（按来源分组）/ 下载官方
            effective_label = tk.Label(frame, anchor="w", fg="#2b579a")
            effective_label.pack(fill="x", padx=(10, 0))

            def refresh_effective(_kind=kind, _var=var, _cands=candidates,
                                  _label=effective_label) -> None:
                dep_state["user_touched"][_kind] = True
                resolved = resolve_gui_dependency_choice(_var.get(), _cands, _kind)
                if resolved.get("mode") == "reuse":
                    _label.configure(text=f"生效：复用 {resolved.get('executable')}")
                else:
                    _label.configure(text="生效：下载官方依赖（安装时下载）")

            auto_radio = tk.Radiobutton(
                frame,
                text="自动选择（复用首个适用候选；无适用候选则下载官方）",
                variable=var,
                value="auto",
                anchor="w",
                justify="left",
                command=refresh_effective,
            )
            auto_radio.pack(fill="x", padx=(10, 0))
            groups = group_dependency_candidates(candidates)
            for source, items in groups.items():
                tk.Label(
                    frame, text=f"来源：{source}", anchor="w", fg="#666666"
                ).pack(fill="x", padx=(20, 0))
                for cand in items:
                    text = (
                        f"{cand.get('version') or '未知版本'} · "
                        f"{cand.get('executable')}"
                    )
                    if not cand.get("applicable"):
                        text += f"（不适用：{cand.get('reason')}）"
                    radio = tk.Radiobutton(
                        frame,
                        text=text,
                        variable=var,
                        value="reuse::" + str(cand.get("executable")),
                        anchor="w",
                        justify="left",
                        command=refresh_effective,
                    )
                    if not cand.get("applicable"):
                        radio.configure(state="disabled")
                    radio.pack(fill="x", padx=(30, 0))
            tk.Radiobutton(
                frame, text=download_label, variable=var, value="download", anchor="w",
                command=refresh_effective,
            ).pack(fill="x", padx=(10, 0))
            refresh_effective()
            if result.get("error"):
                tk.Label(
                    frame, text=f"扫描提示：{result['error']}", fg="#b00020", anchor="w",
                    wraplength=800, justify="left",
                ).pack(fill="x")
            if not candidates:
                hint = (
                    "未发现本机可用 Python/R 候选，默认按「自动选择」下载官方依赖；"
                    "可点「重新扫描本机依赖」或手动选择候选。"
                )
                tk.Label(
                    frame, text=hint, fg="#b00020", anchor="w", wraplength=800,
                    justify="left",
                ).pack(fill="x", padx=(10, 0))
            elif not applicable:
                tk.Label(
                    frame, text="本机候选均不适用对应版本范围，将按「自动选择」下载官方依赖。",
                    fg="#b06000", anchor="w", wraplength=800, justify="left",
                ).pack(fill="x", padx=(10, 0))

    def rescan_dependencies() -> None:
        for frame in (dep_python_frame, dep_r_frame):
            for child in frame.winfo_children():
                child.destroy()
            tk.Label(frame, text="正在扫描本机已有 Python / R…", anchor="w").pack(anchor="w")
        # b-1086 attempt-2：记录扫描完成事件与结果，start() 在点击早于扫描完成时
        # 等待它落地并重新解析候选，避免空 py_choice_var 被强制成 download。
        done = threading.Event()
        dep_state["scanned"] = False
        dep_state["scanning"] = True
        dep_state["done"] = done
        dep_state["result"] = None

        def worker_scan() -> None:
            try:
                result = scan_dependencies()
            except Exception as exc:  # noqa: BLE001
                result = {"python": [], "r": [], "error": str(exc)}
            dep_state["result"] = result
            dep_state["scanning"] = False
            done.set()
            events.put(("deps", result))

        threading.Thread(target=worker_scan, daemon=True).start()

    tk.Button(
        dep_box, text="重新扫描本机依赖", command=rescan_dependencies
    ).pack(anchor="w", pady=(4, 0))

    skill_var = tk.BooleanVar(value=not ctx.no_skill)
    tk.Checkbutton(
        box, text="安装 skill（toxlib 的 Claude skill，推荐）", variable=skill_var, anchor="w"
    ).pack(fill="x")
    shortcut_var = tk.BooleanVar(value=getattr(ctx, "shortcuts", "none") == "desktop")
    tk.Checkbutton(
        box, text="创建桌面快捷方式", variable=shortcut_var, anchor="w"
    ).pack(fill="x")
    # b-1205：安装完成后分离启动 <root>\toxlib.exe（默认勾选；测试缝下不实际启动）。
    launch_var = tk.BooleanVar(value=True)
    tk.Checkbutton(
        box, text="安装完成后运行 toxlib", variable=launch_var, anchor="w"
    ).pack(fill="x")

    # b-1086：项目级 skill 扫描 / 勾选（对齐 Mac：markers、最多 2 层、跳过隐藏/排除目录）。
    skill_box = tk.LabelFrame(options_inner, text="项目 skill 链接（可选）", padx=8, pady=6)
    skill_box.pack(fill="x", padx=14, pady=(8, 0))
    scan_row = tk.Frame(skill_box)
    scan_row.pack(fill="x", pady=(0, 4))
    tk.Label(scan_row, text="扫描根：", width=10, anchor="w").pack(side="left")
    scan_root_var = tk.StringVar(value=str(getattr(ctx, "scan_root", DEFAULT_SCAN_ROOT) or DEFAULT_SCAN_ROOT))
    tk.Entry(scan_row, textvariable=scan_root_var).pack(side="left", fill="x", expand=True)

    def browse_scan_root() -> None:
        chosen = filedialog.askdirectory(
            title="选择项目扫描根",
            initialdir=str(Path(os.path.expandvars(scan_root_var.get().strip() or "~")).expanduser()),
        )
        if chosen:
            scan_root_var.set(chosen)

    tk.Button(scan_row, text="浏览…", width=8, command=browse_scan_root).pack(side="left", padx=(6, 0))
    rescan_projects_button = tk.Button(scan_row, text="重新扫描", width=10)
    rescan_projects_button.pack(side="left", padx=(6, 0))
    create_claude_var = tk.BooleanVar(value=bool(getattr(ctx, "create_claude", False)))
    tk.Checkbutton(
        skill_box,
        text="项目没有 .claude 时允许新建（--create-claude）",
        variable=create_claude_var,
        anchor="w",
    ).pack(fill="x")
    proj_wrap = tk.Frame(skill_box)
    proj_wrap.pack(fill="x", pady=(4, 0))
    proj_canvas = tk.Canvas(proj_wrap, height=100, highlightthickness=0)
    proj_scroll = tk.Scrollbar(proj_wrap, orient="vertical", command=proj_canvas.yview)
    projects_frame = tk.Frame(proj_canvas)
    projects_frame.bind(
        "<Configure>",
        lambda _event: proj_canvas.configure(scrollregion=proj_canvas.bbox("all")),
    )
    proj_canvas.create_window((0, 0), window=projects_frame, anchor="nw")
    proj_canvas.configure(yscrollcommand=proj_scroll.set)
    proj_canvas.pack(side="left", fill="x", expand=True)
    proj_scroll.pack(side="right", fill="y")
    others_label = tk.Label(skill_box, text="其它 agent 技能目录：尚未扫描", anchor="w", fg="#666666", justify="left")
    others_label.pack(fill="x")
    project_state: dict = {"items": [], "vars": {}}

    def render_projects(payload: dict) -> None:
        for child in projects_frame.winfo_children():
            child.destroy()
        project_state["vars"] = {}
        items = list(payload.get("projects") or [])
        project_state["items"] = items
        selected_existing = {
            os.path.normcase(os.path.abspath(os.path.expanduser(str(item))))
            for item in (getattr(ctx, "projects", []) or [])
        }
        if not items:
            tk.Label(
                projects_frame,
                text="（未发现含 .git / study.toxproj / .claude 的项目）",
                anchor="w",
            ).pack(fill="x")
        for item in items:
            root_path = str(item.get("root") or "")
            key = os.path.normcase(os.path.abspath(root_path))
            var = tk.BooleanVar(value=key in selected_existing)
            project_state["vars"][root_path] = var
            suffix = "（含 .claude）" if item.get("has_claude") else "（无 .claude，需允许新建）"
            tk.Checkbutton(
                projects_frame, text=root_path + suffix, variable=var, anchor="w"
            ).pack(fill="x", padx=(10, 0))
        others = list(payload.get("other_agent_dirs") or [])
        if others:
            others_label.configure(
                text="其它 agent 技能目录（仅探测，不建链）：\n" + "\n".join(others)
            )
        else:
            others_label.configure(text="其它 agent 技能目录：未探测到")

    def rescan_projects() -> None:
        scan_root_text = scan_root_var.get().strip() or DEFAULT_SCAN_ROOT

        def worker_projects() -> None:
            try:
                found = discover_project_claudes(scan_root_text, home=Path.home())
                payload = {
                    "scan_root": scan_root_text,
                    "projects": found,
                    "other_agent_dirs": other_agent_skill_dirs(found),
                }
            except Exception as exc:  # noqa: BLE001
                payload = {"projects": [], "other_agent_dirs": [], "error": str(exc)}
            events.put(("projects", payload))

        threading.Thread(target=worker_projects, daemon=True).start()

    rescan_projects_button.configure(command=rescan_projects)

    advanced_button = tk.Button(options_inner, text="显示高级设置", width=14)
    advanced_button.pack(anchor="w", padx=14, pady=(10, 0))

    advanced = tk.LabelFrame(options_inner, text="高级", padx=10, pady=8)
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

    # b-1168：网络代理（可选，仅 http/https；留空跟随环境变量/系统代理）。
    proxy_row = tk.Frame(advanced)
    proxy_row.pack(fill="x", pady=(6, 0))
    tk.Label(proxy_row, text="网络代理（可选）：", width=16, anchor="w").pack(side="left")
    proxy_var = tk.StringVar(value=getattr(ctx, "proxy", "") or "")
    tk.Entry(proxy_row, textvariable=proxy_var).pack(side="left", fill="x", expand=True)
    tk.Label(
        advanced,
        text="例如 http://127.0.0.1:代理端口；留空跟随 HTTP_PROXY/HTTPS_PROXY/系统代理；"
        "仅支持 http/https（可含用户名密码，日志与错误不显示凭据）；"
        "localhost/127.0.0.1/::1 直连。",
        anchor="w",
        fg="#666666",
        wraplength=820,
        justify="left",
    ).pack(fill="x", pady=(2, 0))

    # b-1168：Python 运行时候选网址只读展示（复制 / 浏览器打开）+ 本地包选择。
    runtime_box = tk.LabelFrame(
        advanced, text="Python 运行时（python-build-standalone）", padx=6, pady=4
    )
    runtime_box.pack(fill="x", pady=(8, 0))
    pbs_urls_now = pbs_download_urls(os.environ.get("TOXLIB_PBS_URL"))
    urls_text = tk.Text(
        runtime_box,
        height=min(4, len(pbs_urls_now)),
        wrap="none",
        font=_cjk_font_option(ui_font_family),
    )
    urls_text.pack(fill="x")
    urls_text.insert("end", "\n".join(pbs_urls_now))
    urls_text.configure(state="disabled")
    url_buttons = tk.Frame(runtime_box)
    url_buttons.pack(fill="x", pady=(4, 0))

    def copy_pbs_urls() -> None:
        try:
            app.clipboard_clear()
            app.clipboard_append("\n".join(pbs_urls_now))
        except Exception:  # noqa: BLE001 - 剪贴板不可用不影响使用
            pass

    def open_pbs_url() -> None:
        if pbs_urls_now:
            try:
                webbrowser.open(pbs_urls_now[0])
            except Exception:  # noqa: BLE001
                pass

    tk.Button(url_buttons, text="复制网址", width=10, command=copy_pbs_urls).pack(
        side="left"
    )
    tk.Button(
        url_buttons, text="浏览器打开首个网址", width=18, command=open_pbs_url
    ).pack(side="left", padx=(6, 0))
    cache_label = tk.Label(
        runtime_box,
        text=f"缓存路径：{Path(ctx.data_dir) / 'cache' / PYTHON_TARBALL_NAME}（随数据目录变化）",
        anchor="w",
        fg="#666666",
    )
    cache_label.pack(fill="x", pady=(2, 0))
    archive_row = tk.Frame(runtime_box)
    archive_row.pack(fill="x", pady=(4, 0))
    tk.Label(archive_row, text="本地运行时包：", width=14, anchor="w").pack(side="left")
    python_archive_var = tk.StringVar(value=getattr(ctx, "python_archive", "") or "")
    tk.Entry(archive_row, textvariable=python_archive_var).pack(
        side="left", fill="x", expand=True
    )

    def choose_python_archive() -> None:
        chosen = filedialog.askopenfilename(
            title="选择本地 Python 运行时包",
            filetypes=[("Python 运行时压缩包", "*.tar.gz"), ("所有文件", "*.*")],
        )
        if chosen:
            python_archive_var.set(chosen)

    tk.Button(
        archive_row,
        text="选择本地 Python 运行时包…",
        width=24,
        command=choose_python_archive,
    ).pack(side="left", padx=(6, 0))
    tk.Label(
        runtime_box,
        text="本地包使用前会校验大小与 sha256，不匹配会拒绝；下载失败时可按上方网址手动下载后放到缓存路径，或改用本机 Python 3.12。",
        anchor="w",
        fg="#666666",
        wraplength=820,
        justify="left",
    ).pack(fill="x", pady=(2, 0))

    def refresh_runtime_cache_label(*_args: object) -> None:
        raw = data_var.get().strip() or DEFAULT_DATA_DIR
        data_path = Path(os.path.expandvars(raw)).expanduser()
        cache_label.configure(
            text=f"缓存路径：{data_path / 'cache' / PYTHON_TARBALL_NAME}（随数据目录变化）"
        )

    data_var.trace_add("write", refresh_runtime_cache_label)

    def toggle_advanced() -> None:
        if advanced.winfo_manager():
            advanced.pack_forget()
            advanced_button.configure(text="显示高级设置")
        else:
            advanced.pack(fill="x", padx=14, pady=(6, 0))
            advanced_button.configure(text="隐藏高级设置")

    advanced_button.configure(command=toggle_advanced)

    # ---------------------------- 进度页 ---------------------------- #
    tk.Label(
        progress, text="toxlib 首装下载器", font=("Microsoft YaHei UI", 15, "bold"), anchor="w"
    ).pack(fill="x", padx=14, pady=(12, 2))
    info_root = tk.Label(progress, text=f"安装根：{ctx.root}", anchor="w")
    info_root.pack(fill="x", padx=14)
    info_data = tk.Label(progress, text=f"数据目录：{ctx.data_dir}", anchor="w")
    info_data.pack(fill="x", padx=14)
    info_source = tk.Label(progress, text=f"发布源：{ctx.source}", anchor="w")
    info_source.pack(fill="x", padx=14, pady=(0, 8))

    bar = ttk.Progressbar(progress, mode="determinate", maximum=6)
    bar.pack(fill="x", padx=14, pady=(4, 4))

    status = tk.Label(progress, text="准备开始…", anchor="w")
    status.pack(fill="x", padx=14)

    byte_status = tk.Label(progress, text="下载进度：—", anchor="w", fg="#555555")
    byte_status.pack(fill="x", padx=14)

    log_box = scrolledtext.ScrolledText(
        progress,
        height=18,
        state="disabled",
        wrap="word",
        font=_cjk_font_option(ui_font_family),
    )
    log_box.pack(fill="both", expand=True, padx=14, pady=8)

    log_note = tk.Label(progress, text="", anchor="w", fg="#333333")
    log_note.pack(fill="x", padx=14)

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
    copy_log_button = tk.Button(buttons, text="复制日志", width=12)
    open_log_button = tk.Button(buttons, text="打开日志目录", width=14)
    close_button = tk.Button(buttons, text="关闭", width=12, state="disabled")
    cancel_button.pack(side="left")
    copy_log_button.pack(side="left", padx=(8, 0))
    open_log_button.pack(side="left", padx=(8, 0))
    close_button.pack(side="right")

    def append(message: str) -> None:
        write_line(message)  # 界面里看到的每行都同时进日志文件（点开始后才打开）
        log_box.configure(state="normal")
        log_box.insert("end", message + "\n")
        log_box.see("end")
        log_box.configure(state="disabled")

    def copy_log() -> None:
        """b-1481 W4：复制日志文本到剪贴板并给可见反馈；失败不崩。"""
        try:
            content = log_box.get("1.0", "end-1c")
            app.clipboard_clear()
            app.clipboard_append(content)
            app.update_idletasks()
        except Exception as exc:  # noqa: BLE001
            try:
                log_note.configure(text=f"复制日志失败：{exc}")
            except Exception:  # noqa: BLE001
                pass
            return
        try:
            log_note.configure(text="日志已复制到剪贴板")
        except Exception:  # noqa: BLE001
            pass

    def open_log_dir() -> None:
        """b-1481 W4：用系统文件管理器打开安装根/日志所在目录；失败不崩。"""
        target = Path(ctx.root)
        try:
            ok = _open_directory(target)
        except Exception:  # noqa: BLE001
            ok = False
        try:
            if ok:
                log_note.configure(text=f"已打开日志目录：{target}")
            else:
                log_note.configure(
                    text=f"打开日志目录失败：{target}；请手动打开该目录查看日志"
                )
        except Exception:  # noqa: BLE001
            pass

    def worker() -> None:
        try:
            result = run_steps(ctx)
        except InstallerNonFatalError as exc:
            events.put(("partial", str(exc)))
        except InstallerError as exc:
            events.put(("error", str(exc)))
        except Exception as exc:  # noqa: BLE001
            events.put(("error", f"意外错误：{exc}"))
        else:
            events.put(("done", result))
        finally:
            done_event = state.get("worker_done")
            if done_event is not None:
                done_event.set()

    def ensure_dependency_scan_ready() -> bool:
        """非阻塞检查扫描是否完成（b-1192）：完成则渲染并返回 True，未完成立即返回 False。

        不再在 Tk 主线程阻塞等待扫描（旧实现最长 120s）；未完成时由 start() 登记待开始并
        ``app.after`` 轮询（超时 120s 给出提示，不冻结界面）。
        """
        done = dep_state.get("done")
        if done is not None and not done.is_set():
            return False
        result = dep_state.get("result")
        if result is not None and dep_state.get("rendered") is not result:
            render_dependencies(result)
        return True

    def poll_pending_start(elapsed: float = 0.0) -> None:
        if not state.get("pending_start"):
            return
        if ensure_dependency_scan_ready():
            state["pending_start"] = False
            start_button.configure(state="normal")
            start()
            return
        if elapsed >= 120.0:
            state["pending_start"] = False
            start_button.configure(state="normal")
            dep_saved_var.set(
                "依赖扫描超过 120s 仍未完成：已取消本次开始；可点「重新扫描本机依赖」或重试。"
            )
            return
        app.after(100, lambda: poll_pending_start(elapsed + 0.1))

    def start() -> None:
        if state["started"]:
            return
        retry_mode = bool(state.get("retrying"))
        raw = root_var.get().strip()
        problem = _validate_install_root(raw)
        if problem is not None:
            state.pop("retrying", None)
            append(f"[FAIL] {problem}")
            if test_start:
                state["code"] = EXIT_FAIL
                app.after(100, app.destroy)  # 校验失败必须退 1，不能走 close() 的“未开始=0”
                return
            messagebox.showerror("安装目录不可用", problem, parent=app)
            return
        raw_data = data_var.get().strip() or DEFAULT_DATA_DIR
        data_problem = _validate_data_root(raw_data)
        if data_problem is not None:
            state.pop("retrying", None)
            append(f"[FAIL] {data_problem}")
            if test_start:
                state["code"] = EXIT_FAIL
                app.after(100, app.destroy)
                return
            messagebox.showerror("数据目录不可用", data_problem, parent=app)
            return
        try:
            proxy_value = _normalize_proxy_url(proxy_var.get())
        except InstallerError as exc:
            state.pop("retrying", None)
            append(f"[FAIL] {exc}")
            if test_start:
                state["code"] = EXIT_FAIL
                app.after(100, app.destroy)
                return
            messagebox.showerror("代理地址无效", str(exc), parent=app)
            return
        data_dir = Path(os.path.expandvars(raw_data)).expanduser()
        root = Path(os.path.expandvars(raw)).expanduser()
        try:
            existing = root.is_dir() and any(root.iterdir())
        except OSError:
            existing = False
        install_info = None
        if existing:
            try:
                install_info = inspect_install_dir(root)
            except Exception:  # noqa: BLE001
                install_info = None
        if existing and not test_start and not retry_mode:
            if install_info is not None:
                legacy_note = (
                    "（旧版子目录布局，继续将迁移到根级）"
                    if install_info.get("layout") == "legacy"
                    else ""
                )
                proceed = messagebox.askyesno(
                    "更新已有安装",
                    f"检测到已安装的 toxlib {install_info.get('version') or '未知版本'}：\n"
                    f"{root}\n"
                    "继续将更新程序文件并复用已有 Python/R 依赖（保留数据目录，"
                    f"不删除其它用户文件）。{legacy_note}\n"
                    "是否继续？",
                    parent=app,
                )
            else:
                proceed = messagebox.askyesno(
                    "目录非空",
                    f"{root} 已经存在且不是空的。\n"
                    "继续会在该目录里解包，不删除其它文件。是否继续？",
                    parent=app,
                )
            if not proceed:
                return
        source = source_var.get().strip()
        # b-1192：扫描未完成不阻塞主线程——登记待开始、禁用按钮、app.after 轮询。
        if not ensure_dependency_scan_ready():
            if not state.get("pending_start"):
                state["pending_start"] = True
                start_button.configure(state="disabled")
                dep_saved_var.set(
                    "正在后台扫描本机依赖…完成后自动继续安装（界面不阻塞）。"
                )
                app.after(100, poll_pending_start)
            return
        selection = resolve_gui_start_selection(
            data_root_raw=raw_data,
            skill_source_explicit=getattr(ctx, "skill_source_explicit", True),
            configured_skill_source_dir=getattr(ctx, "skill_source_dir", None),
            python_choice=py_choice_var.get(),
            python_candidates=dep_state.get("python", []),
            r_choice=r_choice_var.get(),
            r_candidates=dep_state.get("r", []),
            scan_root_raw=scan_root_var.get(),
        )
        ctx.root = root
        ctx.data_dir = selection["data_dir"]
        ctx.skill_source_dir = selection["skill_source_dir"]
        if source:
            ctx.source = normalize_source(source)
        ctx.no_skill = not bool(skill_var.get())
        ctx.shortcuts = "desktop" if shortcut_var.get() else "none"
        ctx.proxy = proxy_value
        archive_choice = python_archive_var.get().strip()
        if archive_choice:
            ctx.python_archive = archive_choice
        # b-1086：依赖选择（候选复用 / 下载官方）与 skill 项目勾选。
        ctx.use_python = selection["use_python"]
        ctx.download_python = selection["download_python"]
        ctx.use_rscript = selection["use_rscript"]
        ctx.download_r = selection["download_r"]
        # b-1192：记录显式偏好（auto / download / reuse）供下次预填。
        ctx.dependency_preferences = {
            "python": dependency_preference_from_choice(py_choice_var.get()),
            "r": dependency_preference_from_choice(r_choice_var.get()),
        }
        ctx.scan_root = selection["scan_root"]
        ctx.create_claude = bool(create_claude_var.get())
        ctx.projects = [
            root_path for root_path, var in project_state["vars"].items() if var.get()
        ]

        # b-1480 F1：每次真正启动 worker 前复位取消事件（threading.Event.clear 线程安全、
        # 幂等），避免用户点过取消后点「重试」时新 worker 进 run_steps 立即被 ctx.check()
        # 判为「已取消」而重复弹窗。
        ctx.cancel_event.clear()
        state["started"] = True
        state["running"] = True
        state.pop("retrying", None)
        state["worker_done"] = threading.Event()
        if start_log is not None:
            start_log(ctx.root)
        info_root.configure(text=f"安装根：{ctx.root}")
        info_data.configure(text=f"数据目录：{ctx.data_dir}")
        info_source.configure(text=f"发布源：{ctx.source}")
        options.pack_forget()
        _unbind_options_mousewheel()
        progress.pack(fill="both", expand=True)
        cancel_button.configure(state="normal")
        status.configure(text="安装中…")
        append("开始安装…")
        append(f"界面字体：{ui_font_family}")
        if ui_font_fallback:
            append("[WARN] 未找到候选 CJK 字体，界面回退 TkDefaultFont")
        if test_cancel_after is not None:
            app.after(int(test_cancel_after * 1000), cancel)
        threading.Thread(target=worker, daemon=True).start()

    def cancel() -> None:
        ctx.cancel_event.set()
        try:
            cancel_button.configure(state="disabled")
        except Exception:  # noqa: BLE001
            pass
        append("正在取消…（立即中断当前下载 / 安装并清理临时文件）")

    def _wait_worker_then_destroy(elapsed: float = 0.0) -> None:
        done_event = state.get("worker_done")
        if done_event is None or done_event.is_set():
            app.destroy()
            return
        if elapsed >= 30.0:
            append("提示：后台任务 30s 内未退出；仍关闭窗口，残留临时文件会在下次启动时清理/覆盖")
            app.destroy()
            return
        app.after(100, lambda: _wait_worker_then_destroy(elapsed + 0.1))

    def close() -> None:
        if state.get("running"):
            if state.get("closing"):
                return
            if not test_start and not messagebox.askyesno(
                "安装进行中",
                "正在安装 / 下载。关闭会先请求取消当前操作并等待后台清理临时文件，"
                "确定退出？",
                parent=app,
            ):
                return
            state["closing"] = True
            cancel()
            try:
                close_button.configure(state="disabled")
            except Exception:  # noqa: BLE001
                pass
            append("等待后台任务退出并清理后关闭窗口…")
            app.after(100, _wait_worker_then_destroy)
            return
        if not state["started"]:
            state["code"] = EXIT_OK  # 未点开始就关窗：什么都没发生，不算失败
        app.destroy()

    def simulate_click() -> None:
        """测试缝：模拟用户点「开始安装」（只在 TOXLIB_INSTALLER_TEST_START 时被调度）。"""
        start()

    def show_result_dialog(kind: str, message: str) -> None:
        try:
            app.lift()
            app.attributes("-topmost", True)
            app.after(10, lambda: app.attributes("-topmost", False))
        except Exception:  # noqa: BLE001
            pass
        if kind == "done":
            messagebox.showinfo("安装完成", message, parent=app)
        elif kind == "partial":
            messagebox.showwarning("安装完成（非核心步骤有失败）", message, parent=app)
        else:
            messagebox.showerror("安装失败", message, parent=app)

    def show_error_retry_dialog(message: str) -> bool:
        """b-1477：错误弹窗带「重试」与「关闭」；返回 True 表示用户点「重试」。"""
        try:
            app.lift()
            app.attributes("-topmost", True)
            app.after(10, lambda: app.attributes("-topmost", False))
        except Exception:  # noqa: BLE001
            pass
        dialog = tk.Toplevel(app)
        dialog.title("安装失败")
        dialog.transient(app)
        result = {"retry": False}

        def choose(retry: bool) -> None:
            result["retry"] = retry
            try:
                dialog.grab_release()
            except Exception:  # noqa: BLE001
                pass
            dialog.destroy()

        tk.Label(
            dialog,
            text=message,
            justify="left",
            anchor="w",
            wraplength=560,
            font=_cjk_font_option(ui_font_family),
        ).pack(fill="both", expand=True, padx=16, pady=(14, 8))
        button_row = tk.Frame(dialog)
        button_row.pack(fill="x", padx=16, pady=(0, 12))
        tk.Button(
            button_row, text="关闭", width=10, command=lambda: choose(False)
        ).pack(side="right")
        tk.Button(
            button_row, text="重试", width=10, command=lambda: choose(True)
        ).pack(side="right", padx=(0, 8))
        dialog.protocol("WM_DELETE_WINDOW", lambda: choose(False))
        try:
            dialog.grab_set()
        except Exception:  # noqa: BLE001
            pass
        try:
            app.wait_window(dialog)
        except Exception:  # noqa: BLE001
            pass
        return result["retry"]

    def retry_installation() -> None:
        """b-1477/b-1480：错误后点「重试」——等后台线程退出，复位取消位/状态后重跑幂等步骤。"""
        done_event = state.get("worker_done")
        if done_event is not None and not done_event.is_set():
            app.after(100, retry_installation)
            return
        state["started"] = False
        state["running"] = False
        state["closing"] = False
        state["retrying"] = True
        state.pop("worker_done", None)
        # b-1480 F1：清掉上一轮取消位（线程安全、幂等），否则新 worker 进入 run_steps()
        # 会在首个 ctx.check() 立即再抛「已取消（用户请求停止）」并重复弹窗。
        ctx.cancel_event.clear()
        try:
            close_button.configure(state="disabled")
        except Exception:  # noqa: BLE001
            pass
        append("正在重试安装…")
        start()

    def auto_launch_note() -> str:
        """done / partial：按勾选分离启动 toxlib；测试缝不实际启动（b-1205）。"""
        if test_start or test_quiet:
            return ""
        if not launch_var.get():
            return ""
        ok, detail = launch_installed_app(ctx.root, append)
        if ok:
            return "已启动 toxlib。"
        return f"提示：{detail}；可手动双击 {Path(ctx.root) / LAUNCHER_EXE_NAME} 启动。"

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
                elif kind == "deps":
                    if dep_state.get("rendered") is not item[1]:
                        render_dependencies(item[1])
                elif kind == "projects":
                    render_projects(item[1])
                elif kind == "existing":
                    handle_existing_event(item[1])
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
                    elif not state.get("closing"):
                        launch_note = auto_launch_note()
                        dialog = (
                            f"toxlib {item[1]['version']} 已安装到：\n{item[1]['root']}\n\n"
                        )
                        if launch_note:
                            dialog += launch_note + "\n"
                        dialog += "请点「关闭」退出。"
                        show_result_dialog("done", dialog)
                elif kind == "partial":
                    state["code"] = EXIT_FAIL
                    state["running"] = False
                    status.configure(text="安装完成（非核心步骤有失败）")
                    append(f"[WARN] {item[1]}")
                    cancel_button.configure(state="disabled")
                    close_button.configure(state="normal")
                    if test_quiet:
                        app.after(50, close)
                    elif not state.get("closing"):
                        launch_note = auto_launch_note()
                        dialog = item[1] + "\n\n"
                        if launch_note:
                            dialog += launch_note + "\n"
                        dialog += "请点「关闭」退出。"
                        show_result_dialog("partial", dialog)
                elif kind == "error":
                    state["code"] = EXIT_FAIL
                    state["running"] = False
                    status.configure(text="安装失败")
                    append(f"[FAIL] {item[1]}")
                    cancel_button.configure(state="disabled")
                    close_button.configure(state="normal")
                    if test_quiet:
                        app.after(50, close)
                    elif not state.get("closing"):
                        dialog_text = f"{item[1]}\n\n安装失败，请点「关闭」退出。"
                        if show_error_retry_dialog(dialog_text):
                            retry_installation()
        except queue.Empty:
            pass
        except Exception as exc:  # noqa: BLE001 - drain 异常不能阻止后续调度
            try:
                append(f"[WARN] 界面刷新异常：{exc}")
            except Exception:  # noqa: BLE001
                pass
        finally:
            try:
                if app.winfo_exists():
                    app.after(100, drain)
            except Exception:  # noqa: BLE001
                pass

    start_button.configure(command=start)
    cancel_button.configure(command=cancel)
    copy_log_button.configure(command=copy_log)
    open_log_button.configure(command=open_log_dir)
    close_button.configure(command=close)
    app.protocol("WM_DELETE_WINDOW", close)

    options.pack(fill="both", expand=True)
    app.after(100, drain)
    rescan_dependencies()
    rescan_projects()
    detect_existing_shortcut_async()
    schedule_root_scan()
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
        help=(
            f"数据根（默认 {DEFAULT_DATA_DIR}；含 state/cache/r_portable/skill-source，"
            "旧 ~/.toxlocal 仍兼容读取）"
        ),
    )
    task.add_argument(
        "--skill-source-dir",
        default=None,
        help=(
            "skill 共享源目录（默认 <数据根>/skill-source/toxlib，"
            f"即 {DEFAULT_SKILL_SOURCE_DIR}）"
        ),
    )
    task.add_argument(
        "--project", action="append", default=[], help="要链接 skill 的项目根；可重复"
    )
    task.add_argument(
        "--create-claude", action="store_true", help="项目没有 .claude 时允许新建"
    )
    task.add_argument("--no-skill", action="store_true", help="不安装 skill")
    task.add_argument(
        "--skill-only",
        action="store_true",
        help=(
            "只刷新 skill 共享源并按 --project / --create-claude 建项目链接；"
            "不下载、不写 installer.json（源取本地 <安装根>\\tools\\mac\\skill\\toxlib）"
        ),
    )
    task.add_argument(
        "--scan-root",
        default=DEFAULT_SCAN_ROOT,
        help=f"探测项目级 .claude 的扫描根（默认 {DEFAULT_SCAN_ROOT}，即用户主目录）",
    )
    task.add_argument(
        "--scan-projects",
        action="store_true",
        help="只扫描并列出项目级 .claude / 其它 agent 目录（不安装）；配合 --json 输出 JSON",
    )
    task.add_argument(
        "--json", action="store_true", help="--scan-projects 时输出机器可读 JSON"
    )
    task.add_argument(
        "--python",
        default=None,
        help="复用指定 Python 解释器（需 3.12.x；用它在安装根创建隔离 .venv）",
    )
    task.add_argument(
        "--rscript",
        default=None,
        help="复用指定 Rscript（需 R >= 4.2；drc 装私有库并写 R_LIBS shim）",
    )
    task.add_argument(
        "--download-python",
        action="store_true",
        help="即使本机有适用 Python 候选也下载官方 Python 3.12",
    )
    task.add_argument(
        "--download-r",
        action="store_true",
        help="即使本机有适用 R 候选也下载官方 R 4.6.2",
    )
    task.add_argument(
        "--proxy",
        default=None,
        help=(
            "网络代理（可选，仅 http/https，如 http://127.0.0.1:端口）；"
            "留空跟随 HTTP_PROXY/HTTPS_PROXY/系统代理；localhost 直连"
        ),
    )
    task.add_argument(
        "--python-archive",
        default=None,
        help=(
            "本地 Python 运行时包（.tar.gz）；使用前校验大小与 sha256"
            "（也可设环境变量 TOXLIB_PBS_FILE）"
        ),
    )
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
        "--launch",
        action="store_true",
        help="配合 --yes：核心安装完成后启动 toxlib（默认不启动；硬失败不启动）",
    )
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
    if args.skill_only and args.no_skill:
        print(
            "[FAIL] --skill-only 与 --no-skill 互斥，不能同时指定",
            file=sys.stderr,
        )
        return EXIT_USAGE
    if args.scan_projects:
        scan_root = Path(os.path.expandvars(args.scan_root)).expanduser()
        projects = discover_project_claudes(scan_root, home=Path.home())
        payload = {
            "scan_root": str(scan_root),
            "projects": projects,
            "other_agent_dirs": other_agent_skill_dirs(projects),
        }
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(f"扫描根：{scan_root}")
            if not projects:
                print("未发现含 .git / study.toxproj / .claude 的项目")
            for item in projects:
                markers = ",".join(item.get("markers") or []) or "无 marker"
                print(f"- {item['root']}（{markers}；有 .claude={item['has_claude']}）")
            others = payload["other_agent_dirs"]
            if others:
                print("其它 agent 技能目录（仅探测，不建链）：")
                for path in others:
                    print(f"  {path}")
        return EXIT_OK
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

    raw_data_dir = args.data_dir or DEFAULT_DATA_DIR
    data_dir = Path(os.path.expandvars(raw_data_dir)).expanduser()
    skill_explicit = bool(args.skill_source_dir)
    skill_source_dir = (
        Path(os.path.expandvars(args.skill_source_dir)).expanduser()
        if skill_explicit
        else default_skill_source_dir(data_dir)
    )
    try:
        proxy = _normalize_proxy_url(args.proxy)
    except InstallerError as exc:
        log(str(exc), err=True)
        return EXIT_FAIL
    ctx = Context(
        root=Path(args.install_root),
        data_dir=data_dir,
        skill_source_dir=skill_source_dir,
        source=args.source,
        projects=args.project,
        create_claude=args.create_claude,
        no_skill=args.no_skill,
        launcher=args.launcher,
        shortcuts=args.shortcuts,
        skill_source_explicit=skill_explicit,
        use_python=args.python,
        use_rscript=args.rscript,
        download_python=args.download_python,
        download_r=args.download_r,
        scan_root=args.scan_root,
        proxy=proxy,
        python_archive=args.python_archive,
    )

    def start_log(root: Path) -> None:
        """GUI 点「开始安装」后：日志进显式 --log-file，否则进所选安装根的 install.log。"""
        path = Path(args.log_file).expanduser() if args.log_file else root / "install.log"
        open_log(path)
        log(f"日志文件：{path}")

    try:
        if args.skill_only:
            if args.log_file:
                explicit_log = Path(args.log_file).expanduser()
                open_log(explicit_log)
                log(f"日志文件：{explicit_log}")
            return run_skill_only(ctx, log)
        if args.yes:
            open_log(log_path)
            log(f"日志文件：{log_path}")
            return run_cli(ctx, log, launch=args.launch)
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
