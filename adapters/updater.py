"""toxlib 更新器（b-663）。

**一份实现，两个入口**：CLI 的 ``toxlib update`` 与主体 app GUI 的「检查更新」
都调用本模块。Swift 安装器不再做更新（只负责首次安装 / doctor / uninstall）。

只用标准库（urllib / hashlib / tarfile / json / shutil / subprocess）；
外部工具 ``uv`` 通过 subprocess 调用（安装器已保证装好）。

版本与更新目录布局（b-1120 方案 A：薄壳/运行时不动，源码就地覆写，上限一版 zip）::

    <install-dir>/                     # 安装根（例 ~/toxlib）
      .toxlib-update/
        staging/<新版本>/               # 解包 + 清单校验（准备阶段只碰这里）
        backup/<时间戳>/                # 事务备份（受影响旧文件 + manifest）
        rollback/<上一版>.zip           # 上一版 zip，供手动回滚
        applied-manifest.json          # 上次成功应用的文件集清单
      .venv/ .python/ r_portable/      # 运行时：源码覆写不改动、不重建、不复制；r_portable 只增不删，更新后仅补装缺失 R 目标包
      toxlib.exe / _internal/          # Windows 薄壳：A1 起与 uninstaller.exe 同级

更新流程（任何一步失败都按备份 + 清单回滚，旧版未被替换）::

    查清单 → 下载 → 校验 sha256+size → 解包到 <install-dir>/.toxlib-update/staging/<版本>
    → 生成文件集清单（新增/覆盖/删除）
    → 进程退出后由外部 helper（%TEMP%）调用新版本代码：
      备份受影响旧文件到 backup/<stamp>/ → 逐文件覆写/删除源码集
      → 仅在 pyproject.toml 依赖声明变化（忽略 version 行/无关字段）时对既有 .venv 做增量 uv pip install
      → 写回版本记录 → 保留上一版 zip 到 rollback/ → 清理 staging/backup 与旧兄弟 -staging/-versions

Windows 旧布局（b-930 的 ``<root>\\toxlib\\toxlib.exe``）在应用更新前自动迁移到
根级 A1 布局（``<root>\\toxlib.exe`` + ``<root>\\_internal\\`` + ``<root>\\installdir.txt``），
桌面快捷方式目标同步改写；失败则迁移本身回滚。
"""

from __future__ import annotations

import hashlib
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Optional

__all__ = [
    "DEFAULT_SOURCE",
    "R_TARGET_PACKAGES",
    "UpdateError",
    "append_update_log",
    "ensure_r_packages",
    "app_running",
    "apply_staged",
    "check_update",
    "finalize_applied_update",
    "host_platform",
    "inspect_staged_update",
    "is_newer",
    "join_url",
    "load_update_state",
    "mark_feedback_resolved",
    "maybe_check_and_prefetch",
    "parse_version",
    "version_sort_key",
    "prefetch_after_check",
    "prefetch_enabled",
    "prepare_update",
    "proxy_url_from_settings",
    "read_version_at",
    "rebuild_app",
    "ensure_app_launcher_synced",
    "app_needs_launcher_upgrade",
    "record_apply_failure",
    "repair_install_on_startup",
    "record_apply_failure_from_result",
    "record_check_error",
    "record_check_result",
    "resolve_install_dir",
    "run_local_update",
    "run_update",
    "save_update_state",
    "select_asset",
    "skill_file_hashes",
    "skill_tree_digest",
    "read_skill_manifest",
    "sync_app_plist_version",
    "sync_skill_source",
    "sync_skill_on_startup",
    "should_check_for_update",
    "should_show_badge",
    "spawn_windows_apply_helper",
    "set_state_home_override",
    "update_log_path",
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
DEFAULT_DATA_DIR = "~/.toxlib"
DEFAULT_CONFIG_PATH = "~/.toxlib/installer.json"
#: b-1216：随包 skill 在安装根内的相对路径；共享源默认在数据根下 skill-source/toxlib。
SKILL_SOURCE_REL = Path("tools") / "mac" / "skill" / "toxlib"
SKILL_MANIFEST_NAME = "skill-manifest.json"
SKILL_BACKUP_DIR_NAME = ".backup"
#: b-1220：CLI shim（与 Windows 安装器 CLI_SHIM_NAME / CLI_SHIM_MARKER 同口径）。
CLI_SHIM_NAME = "toxlib.cmd"
CLI_SHIM_MARKER = "rem toxlib cli shim"
#: 判断一个目录是不是 toxlib 安装根（与 Windows 薄壳 ``ToxlibLauncher.py`` 同一判据）。
INSTALL_ROOT_MARKER = Path("adapters") / "ui" / "server.py"
PYWEBVIEW_VERSION = "6.2.1"
#: 平台分派（b-925）：只有 Windows 会因某个进程的 CWD 停在目标目录里而拒绝改名；
#: POSIX 允许 rename 被 CWD 占用的目录，所以 chdir 重试只在 Windows 上启用。
IS_WINDOWS = os.name == "nt"
TUNA_PYPI = "https://pypi.tuna.tsinghua.edu.cn/simple"
ALIYUN_PYPI = "https://mirrors.aliyun.com/pypi/simple"
#: R 目标包（b-1140；b-1470 加 estimability 为 6 包，与 r_engine.R_TARGET_PACKAGES /
#: Windows 安装器 / Mac Swift 安装器同清单）与 CRAN 镜像。
R_TARGET_PACKAGES = ("drc", "lme4", "pbkrtest", "lmerTest", "emmeans", "estimability")
R_PROBE_PACKAGES = R_TARGET_PACKAGES
TUNA_CRAN = "https://mirrors.tuna.tsinghua.edu.cn/CRAN"
USTC_CRAN = "https://mirrors.ustc.edu.cn/CRAN"

#: 本机更新状态（上次检查、预下载、暂存版本）；放 ``state_home()``，不放安装目录。
UPDATE_STATE_NAME = "update-state.json"
#: b-1081：持久更新日志（JSON Lines）；放 ``state_home()``，不依赖控制台 stderr。
UPDATE_LOG_NAME = "update.log"
#: b-1081/b-1082：日志大小上限与轮转份数（超过上限先轮转 ``update.log.1``…）。
UPDATE_LOG_MAX_BYTES = 2 * 1024 * 1024
UPDATE_LOG_MAX_ENTRY_CHARS = 16000
UPDATE_LOG_BACKUP_COUNT = 2
#: b-1081：Windows 外部切换 helper 的临时目录前缀（必须在安装目录之外）。
UPDATE_HELPER_PREFIX = "toxlib-update-helper-"
#: b-1082：helper 单实例锁文件（state_home 下）与陈旧判定。
UPDATE_HELPER_LOCK_NAME = "update-helper.lock"
UPDATE_HELPER_LOCK_STALE_SECONDS = 600
#: 启动检查节流：24 小时内只查一次。
CHECK_INTERVAL_SECONDS = 24 * 60 * 60
#: ``last_check_at`` 比现在晚超过这个量 → 视为时钟回拨 / 手改，按损坏重查。
CHECK_FUTURE_TOLERANCE_SECONDS = 60 * 60
#: 更新目录（b-1120 方案 A）：全部更新暂存/备份/回滚目录都在安装根内部。
UPDATE_DIR_NAME = ".toxlib-update"
UPDATE_STAGING_DIR_NAME = "staging"
UPDATE_BACKUP_DIR_NAME = "backup"
UPDATE_ROLLBACK_DIR_NAME = "rollback"
UPDATE_MANIFEST_SCHEMA = "toxlib.update-manifest/1"
UPDATE_MANIFEST_SUFFIX = ".manifest.json"
UPDATE_BACKUP_MANIFEST_NAME = "manifest.json"
UPDATE_APPLIED_MANIFEST_NAME = "applied-manifest.json"
#: 源码集根目录与已知顶层文件：只在这些范围里判断「旧版有、新版没有 → 删除」。
UPDATE_SOURCE_ROOTS = (
    "adapters",
    "core",
    "plugins",
    "contracts",
    "themes",
    "tests",
    "docs",
    "tools",
)
UPDATE_KNOWN_TOP_FILES = (
    "pyproject.toml",
    "README.md",
    "start-ui.bat",
    "LICENSE",
    ".gitignore",
)
#: b-1310：安装根 Agent 主目录（toxlib 自动维护、用户可手改；更新既不删除也不覆盖）。
AGENT_HOME_PROTECTED_FILES = ("CLAUDE.md", "AGENTS.md")
AGENT_HOME_PROTECTED_DIRS = (".claude", ".agents")
_AGENT_HOME_PROTECTED_FILES_FOLDED = frozenset(name.casefold() for name in AGENT_HOME_PROTECTED_FILES)
_AGENT_HOME_PROTECTED_DIRS_FOLDED = frozenset(name.casefold() for name in AGENT_HOME_PROTECTED_DIRS)


def _is_agent_home_path(rel: str) -> bool:
    """是否为安装根 Agent 主目录受保护路径（CLAUDE.md/AGENTS.md/.claude/.agents）。

    b-1322：统一分隔符并 casefold，覆盖 Windows 大小写不敏感文件系统的变体
    （``claude.md`` / ``.Claude/settings.json`` / ``.AGENTS\\...`` 等）。
    """
    text = str(rel).replace("\\", "/").strip()
    while text.startswith("./"):
        text = text[2:]
    parts = PurePosixPath(text).parts
    if not parts:
        return False
    folded = [part.casefold() for part in parts]
    if len(folded) == 1 and folded[0] in _AGENT_HOME_PROTECTED_FILES_FOLDED:
        return True
    return folded[0] in _AGENT_HOME_PROTECTED_DIRS_FOLDED
#: 不属于源码集、更新绝不动的目录/文件（运行时、薄壳、更新自身、安装器产物）。
#: b-1140：r_portable 仍在源码覆写/回滚之外；更新成功后仅由 ``ensure_r_packages``
#: 往 ``r_portable/library`` 补装缺失的 R 目标包（只增不改，失败只记 warning）。
UPDATE_RUNTIME_NAMES = (
    ".venv",
    ".python",
    "r_portable",
    "_internal",
    "toxlib",
    "toxlib.exe",
    "uninstaller.exe",
    "uv.exe",
    "installdir.txt",
    "install.log",
    "launcher.log",
    "toxlib.egg-info",
    UPDATE_DIR_NAME,
)
_UPDATE_IGNORE_PARTS = {"__pycache__", UPDATE_DIR_NAME, ".venv", ".python", "r_portable", "toxlib.egg-info"}
#: b-1220：清安装根 __pycache__ 时跳过的目录（运行时 / 更新自身）。
PYCACHE_SKIP_PARTS = frozenset({".venv", ".python", "r_portable", UPDATE_DIR_NAME})
#: 旧版（b-1120 前）兄弟目录后缀：成功后清理，不再新建。
STAGING_SUFFIX = "-staging"
#: b-930 旧薄壳布局：子目录 ``<root>\\toxlib\\toxlib.exe``（A1 迁移目标为根级）。
LEGACY_LAUNCHER_DIR_NAME = "toxlib"
LAUNCHER_EXE_NAME = "toxlib.exe"
LAUNCHER_INTERNAL_NAME = "_internal"
LAUNCHER_POINTER_NAME = "installdir.txt"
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


def _normalize_extra_sources(values: list[Any], primary: str) -> list[str]:
    """归一、去重、剔除与主源相同的附源（保持原顺序）。"""
    cleaned: list[str] = []
    primary_norm = normalize_source(primary)
    for item in values:
        if not isinstance(item, str) or not item.strip():
            continue
        source = normalize_source(item)
        if source and source != primary_norm and source not in cleaned:
            cleaned.append(source)
    return cleaned


def load_config() -> dict[str, Any]:
    """读 ``installer.json``，缺字段用默认值；环境变量优先于文件。"""
    config: dict[str, Any] = {
        "source": DEFAULT_SOURCE,
        "extra_sources": [],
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
        raw_extra = raw.get("extra_sources")
        if isinstance(raw_extra, list):
            config["extra_sources"] = raw_extra
    # b-1026：installer.json 里的历史默认 source 单向迁到 DEFAULT_SOURCE；
    # 不写盘（load_config 有只读调用方），显式 TOXLIB_SOURCE 仍在下面覆盖。
    # 附源不做历史源迁移，只做主源去重。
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
    extra_values = list(config.get("extra_sources") or [])
    env_extra = os.environ.get("TOXLIB_EXTRA_SOURCES")
    if env_extra:
        extra_values.extend(env_extra.split(","))
    config["extra_sources"] = _normalize_extra_sources(
        extra_values, config.get("source") or DEFAULT_SOURCE
    )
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


#: 测试版后缀：绑定在核心号末尾（``-test`` 或 ``-test.N``）。
_TEST_SUFFIX_RE = re.compile(r"-test(?:\.(\d+))?$", re.IGNORECASE)


def version_sort_key(
    text: Optional[str],
) -> tuple[tuple[int, ...], int, tuple[int, ...]]:
    """版本排序键：``(核心数字元组, 阶段, 测试序号)``。

    - 核心数字优先（``1.8.2*`` > ``1.8.1``）；
    - 同核心下正式版（阶段 2）> 任意 ``-test``（阶段 1）；
    - ``-test`` 之间按序号：无序号 ``()`` < ``-test.1`` < ``-test.2``；
    - 兼容旧行为：``v``/``V`` 前缀、``1.1.10 > 1.1.2``、``1.1 == 1.1.0``（尾部 0 归一）。
    """
    if not text:
        return ((), 0, ())
    core = str(text).strip().lstrip("vV")
    stage = 2
    serial: tuple[int, ...] = ()
    match = _TEST_SUFFIX_RE.search(core)
    if match:
        stage = 1
        core = core[: match.start()]
        if match.group(1):
            serial = (int(match.group(1)),)
    nums = [int(part) for part in re.findall(r"\d+", core)]
    while nums and nums[-1] == 0:
        nums.pop()
    return (tuple(nums), stage, serial)


def parse_version(text: Optional[str]) -> tuple[int, ...]:
    """把 ``v1.2.3`` / 带 ``-test`` 后缀的版本号归一成可比较的核心数字元组。

    只返回核心数字（不含测试版语义）；完整比较请用 :func:`version_sort_key`。
    """
    return version_sort_key(text)[0]


def is_newer(latest: Optional[str], current: Optional[str]) -> bool:
    if not latest:
        return False
    if not current:
        return True
    return version_sort_key(latest) > version_sort_key(current)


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


def update_root_dir(install_dir: Path | str) -> Path:
    """安装根内的更新专属目录：``<install-dir>/.toxlib-update``（b-1120）。"""
    return Path(_expand(str(install_dir))) / UPDATE_DIR_NAME


def staging_root(install_dir: Path | str) -> Path:
    """更新暂存根：``<install-dir>/.toxlib-update/staging``（在安装根内部）。"""
    return update_root_dir(install_dir) / UPDATE_STAGING_DIR_NAME


def backup_root(install_dir: Path | str) -> Path:
    """事务备份根：``<install-dir>/.toxlib-update/backup``。"""
    return update_root_dir(install_dir) / UPDATE_BACKUP_DIR_NAME


def rollback_root(install_dir: Path | str) -> Path:
    """上一版 zip 留存目录：``<install-dir>/.toxlib-update/rollback``。"""
    return update_root_dir(install_dir) / UPDATE_ROLLBACK_DIR_NAME


def applied_manifest_path(install_dir: Path | str) -> Path:
    """上次成功应用的文件集清单：``<install-dir>/.toxlib-update/applied-manifest.json``。"""
    return update_root_dir(install_dir) / UPDATE_APPLIED_MANIFEST_NAME


def staging_manifest_path(staged_dir: Path | str) -> Path:
    """某次暂存树的清单文件：``staging/<版本>.manifest.json``（与暂存目录同级）。"""
    staged = Path(staged_dir)
    return staged.with_name(staged.name + UPDATE_MANIFEST_SUFFIX)


def legacy_staging_root(install_dir: Path | str) -> Path:
    """旧布局兄弟暂存目录 ``<install-dir>-staging``（只用于成功后清理）。"""
    return Path(str(_expand(str(install_dir))) + STAGING_SUFFIX)


def versions_dir(install_dir: Path | str) -> Path:
    """旧布局兄弟版本目录 ``<install-dir>-versions``（仅兼容清理；新备份在安装根内）。"""
    return Path(str(_expand(str(install_dir))) + "-versions")


def _safe_label(version: Optional[str]) -> str:
    label = (version or "unknown").strip()
    label = re.sub(r"[^A-Za-z0-9._+-]", "_", label)
    return label or "unknown"


def _prune_versions(root: Path) -> None:
    """兼容旧调用：清空旧兄弟版本目录内容（新流程不再生成该目录）。"""
    if not root.is_dir():
        return
    for child in root.iterdir():
        if child.is_dir():
            shutil.rmtree(child, ignore_errors=True)
        else:
            try:
                child.unlink()
            except OSError:
                pass


def _copy_python(backup_dir: Path, install_dir: Path) -> bool:
    """把旧版的独立 Python 复制进新目录（旧方案辅助；方案 A 不再调用）。没有就返回 False。"""
    source = backup_dir / ".python"
    target = install_dir / ".python"
    if not source.is_dir() or target.exists():
        return False
    shutil.copytree(source, target, symlinks=True)
    return True


#: Windows 安装根里的运行时落位物（A1 起薄壳摊平到根级，与 uninstaller.exe 同级）。
#: b-1120 方案 A：运行时（薄壳 / .venv / .python / r_portable / uv.exe）在更新时
#: **完全不动**——不重建 venv、不复制大运行目录、不换 exe；清单仅作口径说明。
WINDOWS_ROOT_RUNTIME = ("toxlib.exe", "_internal", "installdir.txt", "uv.exe", "r_portable")
#: b-930 旧薄壳布局（存量安装仍是 ``<root>\\toxlib\\toxlib.exe``）；更新应用前自动迁移。
LEGACY_WINDOWS_ROOT_RUNTIME = ("toxlib", "toxlib.exe", "installdir.txt")


# --------------------------------------------------------------------------- #
# b-1120 方案 A：源码集清单 / 备份 / 回滚 / 旧版薄壳布局迁移
# --------------------------------------------------------------------------- #
def _sha256_file_or_none(path: Path) -> Optional[str]:
    try:
        digest = hashlib.sha256()
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return None


def _is_safe_rel_path(rel: str) -> bool:
    """清单里只允许相对 POSIX 路径，拒绝绝对路径 / 盘符 / ``..`` / 反斜杠。"""
    if not rel or rel.startswith("/") or "\\" in rel or _DRIVE_RE.match(rel):
        return False
    parts = PurePosixPath(rel).parts
    if not parts or any(part in ("", ".", "..") for part in parts):
        return False
    return True


def _iter_source_files(root: Path) -> list[str]:
    """枚举源码集文件（相对 POSIX 路径，排除 __pycache__/.pyc 与更新目录）。"""
    found: list[str] = []
    root = Path(root)
    if not root.is_dir():
        return found
    for current, dirnames, filenames in os.walk(root):
        current_path = Path(current)
        rel_dir = current_path.relative_to(root)
        if any(part in _UPDATE_IGNORE_PARTS for part in rel_dir.parts):
            dirnames[:] = []
            continue
        dirnames[:] = sorted(
            name for name in dirnames if name not in _UPDATE_IGNORE_PARTS
        )
        for name in sorted(filenames):
            if name.endswith((".pyc", ".pyo")):
                continue
            rel = (rel_dir / name).as_posix()
            if rel.startswith("./"):
                rel = rel[2:]
            if _is_safe_rel_path(rel) and not _is_agent_home_path(rel):
                found.append(rel)
    return sorted(found)


def _build_update_manifest(root: Path, version: Optional[str] = None) -> dict[str, Any]:
    """生成源码集清单：文件相对路径 + sha256 + size（用于覆盖/删除/校验/回滚）。"""
    files: list[dict[str, Any]] = []
    for rel in _iter_source_files(root):
        path = Path(root) / rel
        digest = _sha256_file_or_none(path)
        if digest is None:
            continue
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        files.append({"path": rel, "sha256": digest, "size": size})
    return {
        "schema": UPDATE_MANIFEST_SCHEMA,
        "version": str(version or (read_version_at(root) or "")),
        "files": files,
        "created_at": _now_utc(),
    }


def _write_json_atomic(path: Path, payload: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    os.replace(temp, path)


def _load_json_file(path: Path) -> Optional[dict[str, Any]]:
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return raw if isinstance(raw, dict) else None


def _verify_staged_manifest(staged: Path) -> tuple[dict[str, Any], Optional[Path]]:
    """校验暂存目录文件集与清单：清单存在则逐文件校验 sha256+size 且文件集一致；
    清单缺失（手工/旧测试夹具）时按目录现生成一份。"""
    manifest_path = staging_manifest_path(staged)
    raw = _load_json_file(manifest_path)
    if raw is not None:
        entries = raw.get("files")
        if not isinstance(entries, list):
            raise UpdateError(
                "E_UPDATE_STAGED",
                "暂存清单格式非法（缺少 files 列表）",
                details={"manifest": str(manifest_path)},
            )
        listed: set[str] = set()
        for entry in entries:
            if not isinstance(entry, dict):
                raise UpdateError(
                    "E_UPDATE_STAGED",
                    "暂存清单条目格式非法",
                    details={"manifest": str(manifest_path)},
                )
            rel = str(entry.get("path") or "")
            if not _is_safe_rel_path(rel):
                raise UpdateError(
                    "E_UPDATE_STAGED",
                    f"暂存清单含不安全路径，拒绝应用：{rel}",
                    details={"manifest": str(manifest_path), "path": rel},
                )
            target = staged / rel
            if not target.is_file():
                raise UpdateError(
                    "E_UPDATE_STAGED",
                    f"暂存目录缺少清单内文件：{rel}",
                    hint="重新在设置 → 关于里点「立即更新」",
                    details={"staged": str(staged), "path": rel},
                )
            digest = _sha256_file_or_none(target)
            if digest != str(entry.get("sha256") or ""):
                raise UpdateError(
                    "E_UPDATE_STAGED",
                    f"暂存文件校验失败（sha256 不一致）：{rel}",
                    hint="重新在设置 → 关于里点「立即更新」",
                    details={"staged": str(staged), "path": rel},
                )
            listed.add(rel)
        actual = set(_iter_source_files(staged))
        if actual != listed:
            missing = sorted(listed - actual)
            extra = sorted(actual - listed)
            raise UpdateError(
                "E_UPDATE_STAGED",
                "暂存目录文件集与清单不一致",
                hint="重新在设置 → 关于里点「立即更新」",
                details={
                    "staged": str(staged),
                    "missing": missing[:20],
                    "extra": extra[:20],
                },
            )
        return raw, manifest_path
    return _build_update_manifest(staged), None


def _previous_source_files(install: Path) -> set[str]:
    """旧版源码集候选：上次应用清单 + 源码根目录现存文件 + 已知顶层文件。

    只在这些范围里删除「旧版有、新版没有」的文件；运行时、用户文件、未知顶层
    文件一律不删。
    """
    paths: set[str] = set()
    previous = _load_json_file(applied_manifest_path(install))
    if previous is not None and isinstance(previous.get("files"), list):
        for entry in previous["files"]:
            if isinstance(entry, dict):
                rel = str(entry.get("path") or "")
                if _is_safe_rel_path(rel) and not _is_agent_home_path(rel):
                    paths.add(rel)
    for root_name in UPDATE_SOURCE_ROOTS:
        base = install / root_name
        if base.is_dir() and not base.is_symlink():
            for rel in _iter_source_files(base):
                key = f"{root_name}/{rel}"
                if not _is_agent_home_path(key):
                    paths.add(key)
    for name in UPDATE_KNOWN_TOP_FILES:
        if _is_agent_home_path(name):
            continue
        try:
            if (install / name).is_file():
                paths.add(name)
        except OSError:
            continue
    return paths


def _new_backup_dir(install: Path) -> Path:
    root = backup_root(install)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    candidate = root / stamp
    index = 1
    while candidate.exists():
        candidate = root / f"{stamp}-{index}"
        index += 1
    candidate.mkdir(parents=True, exist_ok=True)
    return candidate


def _create_backup(
    install: Path,
    *,
    new_paths: set[str],
    delete_paths: list[str],
    version_from: Optional[str],
    version_to: str,
    staged: Path,
) -> tuple[Path, dict[str, Any]]:
    """备份所有受影响旧文件（覆盖目标 + 将删除文件）并写备份清单。"""
    backup_dir = _new_backup_dir(install)
    records: list[dict[str, Any]] = []
    for rel in sorted(set(new_paths) | set(delete_paths)):
        source = install / rel
        existed = False
        digest: Optional[str] = None
        size = 0
        try:
            if source.is_file():
                existed = True
                digest = _sha256_file_or_none(source)
                size = source.stat().st_size
                destination = backup_dir / rel
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, destination)
        except OSError as exc:
            raise UpdateError(
                "E_UPDATE_INSTALL",
                f"备份旧文件失败：{rel}",
                hint="检查安装目录可写与磁盘空间后重试",
                details={"path": rel, "error": str(exc)},
            ) from exc
        records.append(
            {
                "path": rel,
                "existed": existed,
                "sha256": digest,
                "size": size,
                "backed_up": existed,
            }
        )
    manifest = {
        "schema": "toxlib.update-backup/1",
        "version_from": version_from,
        "version_to": version_to,
        "staged_path": str(staged),
        "install_dir": str(install),
        "created_at": _now_utc(),
        "files": records,
        "rolled_back": False,
    }
    _write_json_atomic(backup_dir / UPDATE_BACKUP_MANIFEST_NAME, manifest)
    return backup_dir, manifest


def _copy_file_atomic(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp = destination.with_name(
        destination.name + f".toxlib-new-{os.getpid()}"
    )
    try:
        shutil.copyfile(source, temp)
        try:
            # b-1220：只复制权限位（保留可执行位），不把发布包的固定 mtime 复制到安装根；
            # 新写入源码带当前 mtime，旧 __pycache__ 不会因同秒+同字节数命中。
            shutil.copymode(source, temp)
        except OSError:
            pass
        os.replace(str(temp), str(destination))
    except BaseException:
        # 失败路径不留 ``*.toxlib-new-<pid>`` 临时文件（成功走 os.replace 已被移走）。
        try:
            temp.unlink()
        except OSError:
            pass
        raise


def _rollback_files(
    install: Path, backup_dir: Optional[Path], manifest: Optional[dict[str, Any]]
) -> list[str]:
    """按备份清单回滚：曾存在的文件拷回，本次新增的文件删除。返回错误列表。"""
    errors: list[str] = []
    if manifest is None or backup_dir is None:
        return errors
    for record in manifest.get("files") or []:
        if not isinstance(record, dict):
            continue
        rel = str(record.get("path") or "")
        if not _is_safe_rel_path(rel):
            continue
        destination = install / rel
        try:
            if record.get("existed"):
                backed = backup_dir / rel
                if backed.is_file():
                    _copy_file_atomic(backed, destination)
                else:
                    errors.append(f"{rel}: 备份文件缺失")
            else:
                if destination.is_file():
                    destination.unlink()
        except OSError as exc:
            errors.append(f"{rel}: {exc}")
    return errors


def _dependency_declaration(path: Path) -> Optional[str]:
    """依赖声明指纹（b-1563）：只取会影响依赖安装的字段，忽略 ``version`` 等。

    比较 ``[project]`` 的 dependencies / optional-dependencies / requires-python、
    ``[project.optional-dependencies]``、``[build-system]`` 与 ``[dependency-groups]``。
    旧实现按 pyproject.toml 整文件 sha 比较，发布包只改 ``version`` 行（如测试版
    覆盖）也会触发增量 ``uv pip install``；这里只看依赖声明本身。读不到返回 None。
    """
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    try:
        import tomllib
    except ImportError:  # Python 3.10 无 tomllib：文本归一回退
        return _dependency_declaration_text(text)
    try:
        data = tomllib.loads(text)
    except Exception:  # noqa: BLE001 - 损坏的 TOML 视为无声明
        return None
    project = data.get("project") if isinstance(data.get("project"), dict) else {}
    picked = {
        "dependencies": project.get("dependencies"),
        "optional-dependencies": project.get("optional-dependencies"),
        "requires-python": project.get("requires-python"),
        "build-system": data.get("build-system"),
        "dependency-groups": data.get("dependency-groups"),
    }
    return json.dumps(picked, sort_keys=True, ensure_ascii=False)


_DEPENDENCY_FALLBACK_TABLES = frozenset(
    {"project", "project.optional-dependencies", "build-system", "dependency-groups"}
)


def _dependency_declaration_text(text: str) -> str:
    """``_dependency_declaration`` 的 Python 3.10 回退：去 ``[project]`` 的 version 行。"""
    lines: list[str] = []
    table = ""
    for raw in text.replace("\r\n", "\n").split("\n"):
        stripped = raw.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            table = stripped[1:-1].strip()
            lines.append(stripped)
            continue
        if table not in _DEPENDENCY_FALLBACK_TABLES:
            continue
        if table == "project" and re.match(r"^version\s*=", stripped):
            continue
        lines.append(re.sub(r"\s+", " ", stripped))
    return "\n".join(lines)


def _venv_python(install: Path) -> Optional[Path]:
    for candidate in (
        install / ".venv" / "Scripts" / "python.exe",
        install / ".venv" / "bin" / "python",
    ):
        if candidate.is_file():
            return candidate
    return None


def _install_dependencies(install: Path) -> None:
    """依赖声明变化时在既有 ``.venv`` 上增量安装（不重建 venv）。"""
    uv = _find_uv(install)
    if uv is None:
        raise UpdateError(
            "E_UPDATE_INSTALL",
            "找不到 uv，无法增量安装依赖",
            hint="把 uv 放进 PATH、保留安装根内的 uv.exe，或设 TOXLIB_UV",
        )
    python = _venv_python(install)
    if python is None:
        raise UpdateError(
            "E_UPDATE_INSTALL",
            "找不到既有 .venv 的解释器，无法增量安装依赖",
            hint="重新运行安装器补回虚拟环境",
            details={"venv": str(install / ".venv")},
        )
    proxy_env = _subprocess_env()
    failures: list[str] = []
    for index in (TUNA_PYPI, ALIYUN_PYPI):
        installed = _run(
            [
                uv,
                "pip",
                "install",
                "--python",
                str(python),
                "--index-url",
                index,
                "-e",
                ".[analysis]",
                f"pywebview=={PYWEBVIEW_VERSION}",
            ],
            cwd=install,
            env=proxy_env,
        )
        if installed.returncode == 0:
            return
        failures.append(
            f"{index}：{(installed.stderr or installed.stdout or '')[-800:]}"
        )
    raise UpdateError(
        "E_UPDATE_INSTALL",
        "增量安装依赖失败（所有源）",
        details={"failures": failures},
    )


def _archive_matches_version(name: str, version: str) -> bool:
    if not version:
        return False
    # 版本号后不能紧跟字母数字/点，也不能紧跟测试版后缀段：
    # 查正式版时不得命中同核心的测试版文件名。
    pattern = r"(?<![0-9A-Za-z.])" + re.escape(version) + r"(?![0-9A-Za-z.]|-test)"
    return re.search(pattern, name) is not None


def _find_previous_archive(
    install: Path, version: Optional[str], data_dir: Optional[str] = None
) -> Optional[Path]:
    """在安装根 rollback 目录或数据根 cache 里找当前（将被替换）版本的 zip/tar。"""
    if not version:
        return None
    directories: list[Path] = []
    cache = None
    if data_dir:
        cache = Path(_expand(str(data_dir))) / "cache"
    if cache is not None:
        directories.append(cache)
    directories.append(rollback_root(install))
    for directory in directories:
        try:
            if not directory.is_dir():
                continue
            for item in sorted(directory.iterdir()):
                if (
                    item.is_file()
                    and _archive_matches_version(item.name, version)
                    and (
                        item.suffix.lower() in {".zip", ".gz", ".tgz"}
                        or item.name.lower().endswith(".tar.gz")
                    )
                ):
                    return item
        except OSError:
            continue
    return None


def _save_rollback_zip(
    install: Path,
    version_from: Optional[str],
    archive_hint: Optional[str],
    data_dir: Optional[str],
) -> Optional[Path]:
    """成功后把「上一版」（本次被替换的版本）zip 留一份到安装根内 rollback/。

    同时清掉更早的 zip（rollback 目录始终只留一份）。找不到上一版 zip（首个迁移
    版本或缓存已清）时清空该目录、不报错。
    """
    target_dir = rollback_root(install)
    found: Optional[Path] = None
    if archive_hint:
        candidate = Path(_expand(str(archive_hint)))
        if (
            candidate.is_file()
            and _archive_matches_version(candidate.name, version_from or "")
        ):
            found = candidate
    if found is None:
        found = _find_previous_archive(install, version_from, data_dir)
    if target_dir.exists():
        for child in target_dir.iterdir():
            try:
                if child.is_dir() and not child.is_symlink():
                    shutil.rmtree(child, ignore_errors=True)
                else:
                    child.unlink()
            except OSError:
                pass
    if found is None:
        append_update_log(
            "apply",
            "rollback_zip_missing",
            version=version_from,
            message="未找到上一版 zip（首个迁移版本或缓存已清），不保留手动回滚包",
            details={"rollback_dir": str(target_dir)},
        )
        return None
    target_dir.mkdir(parents=True, exist_ok=True)
    destination = target_dir / found.name
    try:
        shutil.copy2(found, destination)
    except OSError as exc:
        append_update_log(
            "apply",
            "rollback_zip_failed",
            version=version_from,
            error=exc,
            details={"source": str(found), "destination": str(destination)},
        )
        return None
    append_update_log(
        "apply",
        "rollback_zip_saved",
        version=version_from,
        details={"path": str(destination)},
    )
    return destination


def _cleanup_legacy_update_dirs(install: Path) -> list[str]:
    """成功后清掉旧版方案留下的兄弟 ``-staging`` / ``-versions``（仅本安装根的）。"""
    removed: list[str] = []
    install = Path(install)
    for legacy in (legacy_staging_root(install), versions_dir(install)):
        try:
            if (
                legacy.exists()
                and legacy.is_dir()
                and not legacy.is_symlink()
                and legacy.parent == install.parent
                and legacy != install
            ):
                shutil.rmtree(legacy, ignore_errors=True)
                if not legacy.exists():
                    removed.append(str(legacy))
        except OSError:
            continue
    return removed


def _cleanup_update_artifacts(install: Path, staged: Path, backup_dir: Path) -> None:
    """成功后清理本次 staging / backup（空目录一并删除；rollback 与清单保留）。"""
    for path in (staged, staging_manifest_path(staged)):
        try:
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path, ignore_errors=True)
            elif path.is_file() or path.is_symlink():
                path.unlink()
        except OSError:
            pass
    try:
        staging_root(install).rmdir()
    except OSError:
        pass
    try:
        if backup_dir.is_dir():
            shutil.rmtree(backup_dir, ignore_errors=True)
        backup_root(install).rmdir()
    except OSError:
        pass


def _clear_install_pycache(install: Path) -> int:
    """清理安装根源码根下的 ``__pycache__`` 目录，返回删除个数（b-1220）。

    importlib 判断 ``.pyc`` 是否新鲜只看「源文件整数秒 mtime + 字节数」；发布 tar
    把文件 mtime 固定为 2000-01-01，同字节数改动会命中旧字节码。参照
    ``adapters/plugins/manager.py`` 的 ``_clear_plugin_pycache`` 先例：只清源码根，
    跳过 ``.venv`` / ``.python`` / ``r_portable`` / ``.toxlib-update``（运行时缓存不动）。
    任何失败都忽略，不拖垮更新 / 启动。
    """
    install = Path(install)
    if not install.is_dir():
        return 0
    cleared = 0
    try:
        for current, dirnames, _filenames in os.walk(install, topdown=True):
            current_path = Path(current)
            try:
                rel_parts = current_path.relative_to(install).parts
            except ValueError:
                dirnames[:] = []
                continue
            if any(part in PYCACHE_SKIP_PARTS for part in rel_parts):
                dirnames[:] = []
                continue
            keep: list[str] = []
            for name in dirnames:
                if name in PYCACHE_SKIP_PARTS:
                    continue
                if name == "__pycache__":
                    cache = current_path / name
                    try:
                        if not cache.is_symlink():
                            shutil.rmtree(cache, ignore_errors=True)
                            if not cache.exists():
                                cleared += 1
                    except OSError:
                        pass
                    continue
                keep.append(name)
            dirnames[:] = keep
    except OSError:
        pass
    return cleared


def _ps_single_quote(text: str) -> str:
    return "'" + str(text).replace("'", "''") + "'"


def _update_desktop_shortcut_target(
    old_exe: Path, new_exe: Path, shortcut_path: Optional[Path] = None
) -> bool:
    """桌面 toxlib.lnk 目标从旧子目录 exe 改到根级 exe（无快捷方式/未命中返回 False）。"""
    old_text = str(old_exe)
    new_text = str(new_exe)
    if shortcut_path is not None:
        lnk = str(shortcut_path)
        prefix = ""
    else:
        prefix = (
            "$desktop = [Environment]::GetFolderPath('Desktop'); "
            "$lnk = Join-Path $desktop 'toxlib.lnk'; "
        )
    script = (
        prefix
        + f"$lnk = {_ps_single_quote(lnk) if shortcut_path is not None else '$lnk'}; "
        + "if (-not (Test-Path -LiteralPath $lnk -PathType Leaf)) { exit 0 }; "
        + "$ws = New-Object -ComObject WScript.Shell; "
        + "$sc = $ws.CreateShortcut($lnk); "
        + f"$target = [string]$sc.TargetPath; "
        + f"if ($target -ieq {_ps_single_quote(old_text)}) {{ "
        + f"$sc.TargetPath = {_ps_single_quote(new_text)}; $sc.Save(); Write-Output 'UPDATED' "
        + f"}} elseif ($target -ieq {_ps_single_quote(new_text)}) {{ Write-Output 'OK' }} "
        + "else { Write-Output 'UNCHANGED' }"
    )
    powershell = _find_powershell()
    if not powershell:
        return False
    try:
        completed = subprocess.run(
            [powershell, "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            text=True,
            timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    if completed.returncode != 0:
        return False
    return "UPDATED" in (completed.stdout or "") or "OK" in (completed.stdout or "")


def migrate_legacy_launcher_layout(
    install: Path | str, *, shortcut_path: Optional[Path] = None
) -> dict[str, Any]:
    """把 b-930 旧布局 ``<root>\\toxlib\\toxlib.exe`` 迁移到根级 A1 布局。

    - 移动 ``toxlib.exe`` / ``_internal`` 到安装根（与 ``uninstaller.exe`` 同级）；
    - 根级 ``installdir.txt`` 重写为安装根，清掉旧子目录里的指针与空目录；
    - 更新桌面快捷方式目标（旧子目录 exe → 根级 exe，失败只记日志）；
    - 任一步失败按已移动项逆序恢复、恢复原指针，再抛 ``E_UPDATE_MIGRATE``。
    - 非 Windows / 已是新布局 / 无旧布局 → 原样空操作（Mac .app 结构不动）。
    """
    install = Path(install)
    result: dict[str, Any] = {
        "migrated": False,
        "moved": [],
        "shortcut_updated": False,
    }
    if os.name != "nt":
        return result
    legacy_dir = install / LEGACY_LAUNCHER_DIR_NAME
    legacy_exe = legacy_dir / LAUNCHER_EXE_NAME
    legacy_internal = legacy_dir / LAUNCHER_INTERNAL_NAME
    root_exe = install / LAUNCHER_EXE_NAME
    root_internal = install / LAUNCHER_INTERNAL_NAME
    root_pointer = install / LAUNCHER_POINTER_NAME
    move_exe = legacy_exe.is_file() and not root_exe.exists()
    move_internal = legacy_internal.is_dir() and not root_internal.exists()
    if not move_exe and not move_internal:
        return result
    pointer_old = root_pointer.read_bytes() if root_pointer.is_file() else None
    moved: list[tuple[Path, Path]] = []
    try:
        if move_exe:
            os.replace(str(legacy_exe), str(root_exe))
            moved.append((legacy_exe, root_exe))
        if move_internal:
            os.replace(str(legacy_internal), str(root_internal))
            moved.append((legacy_internal, root_internal))
        root_pointer.write_text(str(install) + "\n", encoding="utf-8")
        legacy_pointer = legacy_dir / LAUNCHER_POINTER_NAME
        if legacy_pointer.is_file():
            try:
                legacy_pointer.unlink()
            except OSError:
                pass
        if legacy_dir.is_dir():
            try:
                if not any(legacy_dir.iterdir()):
                    legacy_dir.rmdir()
            except OSError:
                pass
    except Exception as exc:  # noqa: BLE001 - 迁移失败必须恢复旧布局
        for source, destination in reversed(moved):
            try:
                if destination.exists() and not source.exists():
                    os.replace(str(destination), str(source))
            except OSError:
                pass
        try:
            if pointer_old is None:
                if root_pointer.exists():
                    root_pointer.unlink()
            else:
                root_pointer.write_bytes(pointer_old)
        except OSError:
            pass
        raise UpdateError(
            "E_UPDATE_MIGRATE",
            f"迁移旧版薄壳布局失败：{exc}",
            hint=f"关闭占用 {legacy_dir} 的程序后重试",
            details={
                "install_dir": str(install),
                "legacy_dir": str(legacy_dir),
                "error": str(exc),
            },
        ) from exc
    result["migrated"] = True
    result["moved"] = [str(destination) for _source, destination in moved]
    try:
        result["shortcut_updated"] = bool(
            _update_desktop_shortcut_target(
                legacy_exe, root_exe, shortcut_path=shortcut_path
            )
        )
    except Exception:  # noqa: BLE001 - 快捷方式失败不影响更新
        result["shortcut_updated"] = False
    append_update_log(
        "apply",
        "legacy_layout_migrated",
        details={
            "install_dir": str(install),
            "moved": result["moved"],
            "shortcut_updated": result["shortcut_updated"],
        },
    )
    return result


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
    timeout: Optional[float] = None,
) -> subprocess.CompletedProcess:
    return subprocess.run(
        command,
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        env=env,
        timeout=timeout,
    )


def _r_package_probe_code(
    packages: tuple[str, ...] = R_PROBE_PACKAGES,
    library: Path | str | None = None,
) -> str:
    """逐包探活 R 代码：每行输出 ``包名=版本``，缺包输出 ``包名=missing``。

    b-1470（与 b-1467 Windows 安装器同语义）：包目录存在但载入失败时，额外输出
    ``! 包名: 错误原因``，并递归该包 DESCRIPTION 的 Depends/Imports/LinkingTo 闭包，
    把导致失败的依赖也列成 ``! 依赖: 原因``；解析侧把 ``!`` 行与版本行分开。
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
    """解析探针 ``! 包名: 错误原因`` 诊断行（b-1470，与 b-1467 同语义）。"""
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
    """把探针诊断拼成单行中文/原文摘要（b-1470）。"""
    return "；".join(f"{name}: {message}" for name, message in diagnostics.items())


def _r_broken_dependency_names(diagnostics: dict[str, str], targets) -> list[str]:
    """诊断里载入失败且不是目标包自身的包名 = 需要修复/重装的依赖（b-1470）。"""
    target_set = set(targets)
    return [name for name in diagnostics if name not in target_set]


def _locate_r_runtime(
    install: Path, data_dir: Optional[str]
) -> tuple[Optional[Path], Optional[Path]]:
    """找一个既有 ``r_portable``（Windows 在安装根，Mac 在数据根）+ library。

    两者任一缺失返回 ``(None, None)``：没有 r_portable 的安装不归 updater 管，
    不新建、不重建。
    """
    roots: list[Path] = [install / "r_portable"]
    if data_dir:
        roots.append(Path(_expand(str(data_dir))) / "r_portable")
    for root in roots:
        library = root / "library"
        if not library.is_dir():
            continue
        for rel in (
            "bin/x64/Rscript.exe",
            "bin/x64/Rscript.cmd",
            "bin/Rscript.exe",
            "bin/Rscript",
            "bin/Rscript.cmd",
        ):
            candidate = root / rel
            if not candidate.is_file():
                continue
            if os.name != "nt" and not os.access(candidate, os.X_OK):
                continue
            return candidate, library
    return None, None


def _probe_r_packages_full(
    rscript: Path, *, library: Path | str | None = None, timeout: float = 120.0
) -> tuple[dict[str, str], str, dict[str, str]]:
    """探测目标 R 包并返回 ``(版本表, 错误文本, 诊断表)``（b-1470）。

    诊断表来自探针 ``! 包名: 错误原因`` 行（含递归 DESCRIPTION 闭包查出的坏依赖）。
    """
    command = [
        str(rscript),
        "--vanilla",
        "-e",
        _r_package_probe_code(library=library),
    ]
    try:
        proc = _run(command, env=_subprocess_env(), timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        return {}, str(exc), {}
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()[-400:]
        return {}, f"退出码 {proc.returncode}：{detail}", {}
    text = proc.stdout or ""
    return (
        _parse_r_package_versions(text),
        "",
        _parse_r_probe_diagnostics(text),
    )


def _probe_r_packages_for_update(
    rscript: Path, *, timeout: float = 120.0
) -> tuple[dict[str, str], str]:
    """兼容包装：保持原 2-tuple ``(版本表, 错误文本)``（b-1470）。"""
    versions, error, _diagnostics = _probe_r_packages_full(rscript, timeout=timeout)
    return versions, error


def _is_macos(platform: str | None = None) -> bool:
    return (platform or sys.platform) == "darwin"


def _remove_r_library_entry(
    entry: Path, warnings: list[str] | None, label: str
) -> None:
    """删除私有库内的一个直接子项（仅限私有库；b-1470）。"""
    if warnings is not None:
        warnings.append(f"{label}：{entry}")
    try:
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry, ignore_errors=True)
        else:
            entry.unlink()
    except OSError:
        pass


def _snapshot_r_library(library: Path) -> set[str]:
    """私有库直接子项名称快照（b-1470：切镜像/超时前按差分清本轮新增）。"""
    try:
        return {entry.name for entry in library.iterdir()}
    except OSError:
        return set()


def _r_library_so_state(
    library: Path,
) -> dict[str, tuple[tuple[str, int, int], ...]]:
    """私有库直接子包目录 → 其下全部 .so 的 (相对路径, mtime_ns, 大小) 指纹（b-1472）。

    安装前后差分用：本轮 ``install.packages`` 新增或重新写入的包目录（含传递依赖）
    才有变化；只读私有 library，不碰 R 自身库。
    """
    state: dict[str, tuple[tuple[str, int, int], ...]] = {}
    try:
        entries = list(library.iterdir())
    except OSError:
        return state
    for entry in entries:
        if not entry.is_dir() or entry.is_symlink():
            continue
        items: list[tuple[str, int, int]] = []
        try:
            for so in sorted(entry.rglob("*.so")):
                try:
                    stat = so.stat()
                except OSError:
                    continue
                items.append(
                    (
                        so.relative_to(entry).as_posix(),
                        stat.st_mtime_ns,
                        stat.st_size,
                    )
                )
        except OSError:
            continue
        state[entry.name] = tuple(items)
    return state


def _changed_r_library_packages(
    library: Path, before: dict[str, tuple[tuple[str, int, int], ...]]
) -> list[str]:
    """本轮新增/变更且带 ``.so`` 的私有库包名（b-1472：补丁覆盖传递依赖，跳过未变化旧包）。"""
    after = _r_library_so_state(library)
    return [
        name
        for name, items in sorted(after.items())
        if items and before.get(name) != items
    ]


def _rollback_r_install_round(
    library: Path,
    snapshot: set[str],
    packages: list[str],
    warnings: list[str] | None,
) -> None:
    """切下一镜像前清理本轮半装：新增条目 + 仍缺目标目录 + ``00LOCK*``。

    只动私有库 ``library`` 的直接子项；不触碰 R 自身库。
    """
    try:
        entries = list(library.iterdir())
    except OSError:
        entries = []
    for entry in entries:
        if entry.name in snapshot:
            continue
        _remove_r_library_entry(entry, warnings, "切镜像前清理本轮新增的半装条目")
    for name in packages:
        target = library / name
        if target.exists() or target.is_symlink():
            _remove_r_library_entry(target, warnings, "切镜像前删除仍缺的目标 R 包目录")
    try:
        locks = list(library.glob("00LOCK*"))
    except OSError:
        locks = []
    for entry in locks:
        _remove_r_library_entry(entry, warnings, "切镜像前清理 R 包锁目录")


def _macos_tool(name: str) -> Optional[str]:
    """定位 macOS 工具：PATH 优先，再试 /usr/bin（b-1470）。"""
    found = shutil.which(name)
    if found:
        return found
    candidate = f"/usr/bin/{name}"
    if Path(candidate).is_file():
        return candidate
    return None


def _macos_brew() -> Optional[str]:
    found = _macos_tool("brew")
    if found:
        return found
    for candidate in ("/opt/homebrew/bin/brew", "/usr/local/bin/brew"):
        if Path(candidate).is_file():
            return candidate
    return None


def _brew_prefix(brew: str, formula: str, timeout: float = 30.0) -> str:
    try:
        proc = _run(
            [brew, "--prefix", formula], env=_subprocess_env(), timeout=timeout
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if proc.returncode != 0:
        return ""
    return (proc.stdout or "").strip()


def _resolve_macos_binary_contrib(
    rscript: Path,
    repo: str,
    packages: list[str],
    *,
    timeout: float = 180.0,
) -> Optional[str]:
    """按 R major.minor + macosx flavor 解析 CRAN macOS 二进制仓库（b-1470）。

    与 Swift 安装器 resolveCranPackages 同口径：依次试 sonoma/ventura/big-sur-arm64
    的 ``contrib/<major.minor>``，要求待装包都在该仓库；解析失败返回 ``None``（调用方
    退回默认 repos 安装，不拖垮更新）。
    """
    names = ", ".join(f'"{name}"' for name in packages)
    repo_text = repo.replace("'", "\\'")
    code = (
        f"pkgs <- c({names}); "
        "ver <- paste(R.version$major, "
        "strsplit(R.version$minor, '.', fixed=TRUE)[[1]][1], sep='.'); "
        "flavors <- c('sonoma-arm64','ventura-arm64','big-sur-arm64'); "
        "for (fl in flavors) { "
        f"cand <- paste0('{repo_text}', '/bin/macosx/', fl, '/contrib/', ver); "
        "ap <- tryCatch(available.packages(contriburl=cand, type='mac.binary'), "
        "error=function(e) NULL); "
        "if (!is.null(ap) && all(pkgs %in% rownames(ap))) { "
        "cat('#CONTRIB#', cand, '\\n', sep=''); quit(save='no', status=0) } }; "
        "quit(save='no', status=1)"
    )
    try:
        proc = _run(
            [str(rscript), "--vanilla", "-e", code],
            env=_subprocess_env(),
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    for line in (proc.stdout or "").splitlines():
        if line.startswith("#CONTRIB#"):
            url = line[len("#CONTRIB#") :].strip()
            return url or None
    return None


def _patch_macos_r_library(
    rscript: Path,
    library: Path,
    package_names: list[str],
    *,
    warnings: list[str] | None = None,
    timeout: float = 300.0,
) -> int:
    """对新增 R 包 .so 做 install_name_tool + codesign 补丁（b-1470；b-1472 改由调用方传入
    本轮新增/变更的私有库包名，含传递依赖）。

    与 Swift patchLibraries 同规则：libR/libRlapack → ``R.home("lib")``；
    libRblas → brew openblas 或 R 自带；libgfortran/libquadmath → brew gcc。
    缺工具/失败只记 warning，不破坏 ``ensure_r_packages`` 永不抛异常契约。
    """

    def warn(message: str) -> None:
        if warnings is not None:
            warnings.append(message)

    otool = _macos_tool("otool")
    install_name_tool = _macos_tool("install_name_tool")
    codesign = _macos_tool("codesign")
    if not (otool and install_name_tool and codesign):
        warn(
            "缺少 otool / install_name_tool / codesign（需 Xcode Command Line Tools），"
            "跳过 macOS R 包 dylib 补丁"
        )
        return 0
    try:
        proc = _run(
            [str(rscript), "--vanilla", "-e", 'cat(R.home("lib"))'],
            env=_subprocess_env(),
            timeout=min(timeout, 60.0),
        )
        r_lib_home = (proc.stdout or "").strip() if proc.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        r_lib_home = ""
    if not r_lib_home or not Path(r_lib_home).is_dir():
        warn(
            f"无法定位 R.home(\"lib\")（{r_lib_home or '空'}），"
            "跳过 macOS R 包 dylib 补丁"
        )
        return 0

    base_dir = r_lib_home.rstrip("/\\")
    blas_path: Optional[str] = None
    gcc_dir: Optional[str] = None
    brew = _macos_brew()
    if brew:
        openblas_prefix = _brew_prefix(brew, "openblas", timeout=min(timeout, 30.0))
        if openblas_prefix:
            candidate = openblas_prefix + "/lib/libopenblas.0.dylib"
            if Path(candidate).is_file():
                blas_path = candidate
        gcc_prefix = _brew_prefix(brew, "gcc", timeout=min(timeout, 30.0))
        if gcc_prefix:
            candidate = gcc_prefix + "/lib/gcc/current/libgfortran.5.dylib"
            if Path(candidate).is_file():
                gcc_dir = gcc_prefix + "/lib/gcc/current"
    if blas_path is None:
        candidate = base_dir + "/libRblas.dylib"
        if Path(candidate).is_file():
            blas_path = candidate
    if blas_path is None:
        warn("找不到 openblas / libRblas，libRblas 引用保持原样")
    if gcc_dir is None:
        warn("找不到 brew gcc 的 libgfortran，相关引用保持原样")

    def replacement(path: str) -> Optional[str]:
        base = Path(path).name
        if base == "libR.dylib":
            candidate = base_dir + "/libR.dylib"
            return candidate if Path(candidate).is_file() else None
        if base == "libRlapack.dylib":
            candidate = base_dir + "/libRlapack.dylib"
            return candidate if Path(candidate).is_file() else None
        if base == "libRblas.dylib":
            return blas_path
        if base == "libgfortran.5.dylib":
            if not gcc_dir:
                return None
            candidate = gcc_dir + "/libgfortran.5.dylib"
            return candidate if Path(candidate).is_file() else None
        if base == "libquadmath.0.dylib":
            if not gcc_dir:
                return None
            candidate = gcc_dir + "/libquadmath.0.dylib"
            return candidate if Path(candidate).is_file() else None
        return None

    def run_tool(command: list[str], step: float = 120.0) -> subprocess.CompletedProcess:
        return _run(
            command, env=_subprocess_env(), timeout=min(timeout, step)
        )

    patched = 0
    for package in package_names:
        package_dir = library / package
        if not package_dir.is_dir():
            continue
        for so in sorted(package_dir.rglob("*.so")):
            so_path = str(so)
            try:
                listing = run_tool([otool, "-L", so_path])
            except (OSError, subprocess.SubprocessError) as exc:
                warn(f"otool -L 失败：{so_path}：{exc}")
                continue
            if listing.returncode != 0:
                detail = (listing.stderr or listing.stdout or "").strip()[-200:]
                warn(f"otool -L 失败：{so_path}：{detail}")
                continue
            changed = False
            for index, raw_line in enumerate((listing.stdout or "").splitlines()):
                if index == 0:
                    continue
                line = raw_line.strip()
                if not line:
                    continue
                old_path = line.split()[0]
                if not (
                    old_path.startswith("/") or old_path.startswith("@rpath")
                ):
                    continue
                new_path = replacement(old_path)
                if not new_path or new_path == old_path:
                    continue
                try:
                    change = run_tool(
                        [install_name_tool, "-change", old_path, new_path, so_path]
                    )
                except (OSError, subprocess.SubprocessError) as exc:
                    warn(f"install_name_tool 失败：{so_path}：{exc}")
                    break
                if change.returncode != 0:
                    detail = (change.stderr or change.stdout or "").strip()[-200:]
                    warn(
                        f"install_name_tool 失败：{so_path}（{old_path} → "
                        f"{new_path}）：{detail}"
                    )
                    break
                changed = True
            if changed:
                try:
                    sign = run_tool([codesign, "-f", "-s", "-", so_path])
                    if sign.returncode != 0:
                        detail = (sign.stderr or sign.stdout or "").strip()[-200:]
                        warn(f"codesign 失败：{so_path}：{detail}")
                except (OSError, subprocess.SubprocessError) as exc:
                    warn(f"codesign 失败：{so_path}：{exc}")
                patched += 1
    return patched


def _r_install_code(
    packages: list[str],
    library: Path,
    repo: str,
    mac_contrib: Optional[str],
) -> str:
    packages_r = ", ".join(f'"{name}"' for name in packages)
    lib = str(library).replace("\\", "/").replace('"', '\\"')
    if mac_contrib:
        contrib = mac_contrib.replace('"', '\\"')
        return (
            f'install.packages(c({packages_r}), lib="{lib}", '
            f'contriburl="{contrib}", type="mac.binary", '
            'dependencies=c("Depends","Imports","LinkingTo"))'
        )
    return (
        f'install.packages(c({packages_r}), lib="{lib}", '
        f'repos="{repo}", '
        'dependencies=c("Depends","Imports","LinkingTo"))'
    )


def _install_missing_r_packages(
    rscript: Path,
    library: Path,
    missing: list[str],
    *,
    timeout: float = 1800.0,
    diagnostics: list[str] | None = None,
    warnings: list[str] | None = None,
    platform: str | None = None,
    result: dict[str, Any] | None = None,
) -> str:
    """对缺失包调 ``install.packages``（带 Depends/Imports/LinkingTo 闭包）。

    成功返回空串，失败返回中文错误文本。b-1464：``diagnostics`` 给出时，即使
    ``rc == 0`` 也把安装输出尾收集进去（R 的 ``install.packages`` 遇单包失败常只发
    warning 仍退 0，供调用方在补装后仍缺时附进警告，诊断口径与安装器一致）。
    b-1470：对齐 b-1467 Windows 语义——每镜像安装后立即复检；``rc == 0`` 但仍缺且
    诊断出非目标坏依赖时删除私有库坏依赖目录并显式重装，同镜像最多重试 1 次；切镜像/
    超时前按快照差分清理本轮半装并补回本轮请求过被回滚的目标包；macOS 分支按
    ``mac.binary`` 解析二进制仓库，``rc == 0`` 后、post-probe 前对安装前后差分出的
    新装/变更包（含传递依赖）全部 .so 做 install_name_tool + codesign（b-1472）。
    """
    repos = [os.environ.get("TOXLIB_CRAN_REPO") or TUNA_CRAN, USTC_CRAN]
    targets = tuple(R_TARGET_PACKAGES)
    failures: list[str] = []
    remaining = [name for name in targets if name in set(missing)]
    repaired: set[str] = set()
    force_install: list[str] = []
    macos = _is_macos(platform)
    for repo in repos:
        if not remaining:
            break
        mac_contrib: Optional[str] = None
        if macos:
            resolve_names = list(
                dict.fromkeys(
                    list(remaining)
                    + [name for name in force_install if name not in remaining]
                )
            )
            mac_contrib = _resolve_macos_binary_contrib(
                rscript, repo, resolve_names, timeout=min(timeout, 180.0)
            )
            if not mac_contrib and warnings is not None:
                warnings.append(
                    f"无法解析 CRAN macOS 二进制仓库（{repo}），退回默认仓库安装"
                )
        for attempt_no in range(2):  # b-1470：正常尝试 + 最多 1 次坏依赖修复重试
            if not remaining:
                break
            snapshot = _snapshot_r_library(library)
            # b-1472：安装前私有库 .so 指纹快照，供 rc==0 后、post-probe 前的补丁差分。
            so_state_before = _r_library_so_state(library) if macos else {}
            requested_targets = list(remaining)
            install_names = list(remaining) + [
                name for name in force_install if name not in remaining
            ]
            code = _r_install_code(install_names, library, repo, mac_contrib)
            try:
                proc = _run(
                    [str(rscript), "--vanilla", "-e", code],
                    env=_subprocess_env(),
                    timeout=timeout,
                )
            except subprocess.TimeoutExpired:
                failures.append(f"{repo}：超时（{int(timeout)}s）")
                _rollback_r_install_round(library, snapshot, remaining, warnings)
                remaining = list(
                    dict.fromkeys(
                        remaining
                        + [t for t in requested_targets if t not in snapshot]
                    )
                )
                break
            except (OSError, subprocess.SubprocessError) as exc:
                failures.append(f"{repo}：{exc}")
                _rollback_r_install_round(library, snapshot, remaining, warnings)
                remaining = list(
                    dict.fromkeys(
                        remaining
                        + [t for t in requested_targets if t not in snapshot]
                    )
                )
                break
            output_text = (
                (proc.stderr or "") + (proc.stdout or "")
            ).strip()
            if proc.returncode == 0 and diagnostics is not None:
                diagnostics.append(output_text[-800:])
            if macos and proc.returncode == 0:
                # b-1472（F1/F2）：补丁必须在 post-probe 之前执行——需要 dylib 重写才能
                # 加载的 CRAN 二进制若先探针会直接失败并被回滚，补丁永远来不及跑；扫描
                # 对象取安装前后差分出的新装/变更包（含传递依赖 .so），不碰未变化旧包。
                try:
                    changed_packages = _changed_r_library_packages(
                        library, so_state_before
                    )
                    if changed_packages:
                        _patch_macos_r_library(
                            rscript,
                            library,
                            changed_packages,
                            warnings=warnings,
                            timeout=min(timeout, 300.0),
                        )
                except Exception as exc:  # noqa: BLE001 - 补丁失败只 warning
                    if warnings is not None:
                        warnings.append(f"macOS R 包 dylib 补丁异常：{exc}")
            versions_after, error_after, diag_after = _probe_r_packages_full(
                rscript, library=library, timeout=min(120.0, timeout)
            )
            if result is not None:
                result["versions"] = versions_after
                result["diagnostics"] = diag_after
            if error_after:
                failures.append(f"{repo}：安装后探针失败：{error_after}")
                _rollback_r_install_round(library, snapshot, remaining, warnings)
                remaining = list(
                    dict.fromkeys(
                        remaining
                        + [t for t in requested_targets if t not in snapshot]
                    )
                )
                break
            remaining = [name for name in targets if not versions_after.get(name)]
            if proc.returncode == 0 and not remaining:
                return ""
            diag_text = _r_probe_diagnostics_text(diag_after)
            broken = [
                name
                for name in _r_broken_dependency_names(diag_after, targets)
                if name not in repaired
            ]
            if proc.returncode == 0 and remaining and broken and attempt_no == 0:
                repaired.update(broken)
                detail_lines = "；".join(
                    f"{name}: {diag_after.get(name, '')}" for name in broken
                )
                if warnings is not None:
                    warnings.append(
                        f"R 包加载失败原因：{detail_lines}；"
                        f"清理/重装坏依赖 {', '.join(broken)} 后重试当前镜像：{repo}"
                    )
                for dep in broken:
                    entry = library / dep
                    if entry.exists() or entry.is_symlink():
                        _remove_r_library_entry(
                            entry, warnings, "删除加载失败的 R 依赖包目录以便重装"
                        )
                    if dep not in force_install:
                        force_install.append(dep)
                _rollback_r_install_round(library, snapshot, remaining, warnings)
                remaining = list(
                    dict.fromkeys(
                        remaining
                        + [t for t in requested_targets if t not in snapshot]
                    )
                )
                continue
            reason = (
                f"退出码 {proc.returncode}；"
                f"仍不可加载：{'、'.join(remaining) if remaining else '无'}；"
                f"加载错误：{diag_text or '无'}；"
                f"安装输出：{output_text[-600:] or '无'}"
            )
            failures.append(f"{repo}：{reason}")
            _rollback_r_install_round(library, snapshot, remaining, warnings)
            remaining = list(
                dict.fromkeys(
                    remaining
                    + [t for t in requested_targets if t not in snapshot]
                )
            )
            break
    return "R 包补装失败（所有 CRAN 镜像）：" + "；".join(failures)


def ensure_r_packages(
    install_dir: Path | str,
    data_dir: Optional[str] = None,
    *,
    timeout: float = 1800.0,
    platform: str | None = None,
) -> dict[str, Any]:
    """更新后检查缺失的 R 目标包并补装（b-1140；b-1470 加坏依赖自愈/重试/Mac 补丁）。

    只增不改：已有健康包目录不动、不重建 r_portable；全部已装时不跑 install.packages。
    任何失败都转成 ``warnings`` 返回，**永不抛异常**，不拖垮更新。返回::

        {
          "checked": bool,          # 找到 r_portable + library 才检查
          "rscript": str | None,
          "library": str | None,
          "missing": [...],         # 检测时缺的目标包
          "installed": [...],       # 本次补装成功的包
          "packages": {包名: 实际版本 | None},
          "warnings": [...],
        }
    """
    outcome: dict[str, Any] = {
        "checked": False,
        "rscript": None,
        "library": None,
        "missing": [],
        "installed": [],
        "packages": {},
        "warnings": [],
    }
    try:
        install = Path(install_dir)
        rscript, library = _locate_r_runtime(install, data_dir)
        if rscript is None or library is None:
            return outcome
        outcome["checked"] = True
        outcome["rscript"] = str(rscript)
        outcome["library"] = str(library)
        versions, error, initial_diag = _probe_r_packages_full(
            rscript, library=library, timeout=min(120.0, timeout)
        )
        if error:
            outcome["warnings"].append(f"R 包检测失败（{rscript}）：{error}")
            return outcome
        outcome["packages"] = {
            name: versions.get(name) for name in R_PROBE_PACKAGES
        }
        missing = [name for name in R_TARGET_PACKAGES if not versions.get(name)]
        outcome["missing"] = missing
        if not missing:
            return outcome
        diagnostics: list[str] = []
        result: dict[str, Any] = {}
        failure = _install_missing_r_packages(
            rscript,
            library,
            missing,
            timeout=timeout,
            diagnostics=diagnostics,
            warnings=outcome["warnings"],
            platform=platform,
            result=result,
        )
        versions_after = result.get("versions")
        diag_after = result.get("diagnostics") or {}
        if versions_after is None:
            versions_after = versions
            diag_after = initial_diag
        if failure:
            outcome["warnings"].append(failure)
            still_missing = [
                name for name in R_TARGET_PACKAGES if not versions_after.get(name)
            ]
            if still_missing:
                diag_text = _r_probe_diagnostics_text(diag_after)
                detail = diagnostics[-1] if diagnostics and diagnostics[-1] else ""
                message = (
                    "R 包补装后仍缺：" + "、".join(still_missing)
                    + f"；加载错误：{diag_text or '无'}"
                )
                if detail:
                    message += f"（安装输出尾部：{detail}）"
                outcome["warnings"].append(message)
            return outcome
        outcome["packages"] = {
            name: versions_after.get(name) for name in R_PROBE_PACKAGES
        }
        still_missing = [
            name for name in R_TARGET_PACKAGES if not versions_after.get(name)
        ]
        outcome["installed"] = [
            name for name in missing if name not in still_missing
        ]
        if still_missing:
            detail = diagnostics[-1] if diagnostics and diagnostics[-1] else ""
            diag_text = _r_probe_diagnostics_text(diag_after)
            outcome["warnings"].append(
                "R 包补装后仍缺：" + "、".join(still_missing)
                + f"；加载错误：{diag_text or '无'}"
                + (f"（安装命令退出码 0；安装输出尾部：{detail}）" if detail else "")
            )
        return outcome
    except Exception as exc:  # noqa: BLE001 - 补包失败不能拖垮更新
        outcome["warnings"].append(f"R 包补装异常：{exc}")
        return outcome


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
# skill 共享源同步（b-1216）
# --------------------------------------------------------------------------- #
def _is_skill_link(path: Path) -> bool:
    """目标是不是软链 / Windows 目录 junction（两者都不跟随覆盖）。"""
    try:
        if path.is_symlink():
            return True
    except OSError:
        pass
    isjunction = getattr(os.path, "isjunction", None)
    if isjunction is not None:
        try:
            return bool(isjunction(path))
        except OSError:
            return False
    return False


def skill_file_hashes(root: Path | str) -> dict[str, str]:
    """逐文件 sha256（键为相对 POSIX 路径，排序后返回）；不含目录与 ``__pycache__``。"""
    base = Path(root)
    result: dict[str, str] = {}
    if not base.is_dir():
        return result
    paths: list[Path] = []
    for path in base.rglob("*"):
        try:
            if "__pycache__" in path.parts:
                continue
            if path.is_symlink() or not path.is_file():
                continue
        except OSError:
            continue
        paths.append(path)
    paths.sort(key=lambda p: p.relative_to(base).as_posix())
    for path in paths:
        rel = path.relative_to(base).as_posix()
        try:
            result[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            continue
    return result


def skill_tree_digest(root_or_hashes: Path | str | dict[str, str]) -> str:
    """目录整体指纹：按相对路径排序的 ``rel\\0sha\\n`` 串的 sha256。

    Windows 安装器里有一份同算法的副本（首装时 import 不到项目代码），两处必须一致。
    """
    hashes = (
        root_or_hashes
        if isinstance(root_or_hashes, dict)
        else skill_file_hashes(root_or_hashes)
    )
    payload = "".join(
        f"{rel}\0{digest}\n" for rel, digest in sorted(hashes.items())
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def read_skill_manifest(skill_dir: Path | str) -> dict[str, Any]:
    """读 ``skill-manifest.json``；缺失 / 损坏返回空 dict。"""
    path = Path(skill_dir) / SKILL_MANIFEST_NAME
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _skill_version_for(source: Path, install_dir: Path, fallback: Optional[str]) -> str:
    manifest = read_skill_manifest(source)
    version = manifest.get("version")
    if isinstance(version, str) and version.strip():
        return version.strip()
    return (
        (str(fallback).strip() if fallback else "")
        or read_version_at(install_dir)
        or ""
    )


def resolve_skill_target(
    config: dict[str, Any],
    *,
    data_dir: Optional[str | Path] = None,
    target: Optional[str | Path] = None,
) -> Path:
    """按 installer.json 的 ``skill_source_explicit`` / ``skill_source_dir`` / ``data_dir`` 解析目标。"""
    if target:
        return Path(_expand(str(target)))
    explicit = config.get("skill_source_explicit")
    recorded = config.get("skill_source_dir")
    has_recorded = isinstance(recorded, str) and bool(recorded.strip())
    if explicit is True and has_recorded:
        return Path(_expand(recorded))
    if explicit is not False and has_recorded:
        return Path(_expand(recorded))
    base = data_dir or config.get("data_dir") or DEFAULT_DATA_DIR
    return Path(_expand(str(base))) / "skill-source" / "toxlib"


def _backup_skill_dir(target: Path) -> Path:
    """刷新前把旧目录复制到 ``<target.parent>/.backup/toxlib-<stamp>``（不覆盖已有备份）。"""
    backup_root = target.parent / SKILL_BACKUP_DIR_NAME
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    candidate = backup_root / f"toxlib-{stamp}"
    index = 1
    while candidate.exists():
        candidate = backup_root / f"toxlib-{stamp}-{index}"
        index += 1
    backup_root.mkdir(parents=True, exist_ok=True)
    shutil.copytree(target, candidate)
    return candidate


def _replace_dir_from_source(source: Path, target: Path) -> None:
    """先复制到同目录临时树再换入；复制失败不动旧目录。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.parent / (
        f".{target.name}.new-{os.getpid()}-{int(time.time() * 1000)}"
    )
    if temp.exists():
        shutil.rmtree(temp, ignore_errors=True)
    try:
        shutil.copytree(source, temp)
        if target.exists():
            shutil.rmtree(target)
        os.replace(temp, target)
    except Exception:
        shutil.rmtree(temp, ignore_errors=True)
        raise


def _update_skill_config_fields(
    config_file: Path, skill_version: str, skill_hash: str
) -> bool:
    """把 skill_version / skill_hash 写回 installer.json（保留其它字段）；无变化不落盘。"""
    try:
        raw = json.loads(config_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    if (
        raw.get("skill_version") == skill_version
        and raw.get("skill_hash") == skill_hash
    ):
        return False
    raw["skill_version"] = skill_version
    raw["skill_hash"] = skill_hash
    config_file.parent.mkdir(parents=True, exist_ok=True)
    temp = config_file.with_name(config_file.name + ".tmp")
    temp.write_text(
        json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    os.replace(temp, config_file)
    return True


def sync_skill_source(
    *,
    install_dir: Optional[str | Path] = None,
    data_dir: Optional[str | Path] = None,
    config: Optional[dict[str, Any]] = None,
    config_file: Optional[str | Path] = None,
    source: Optional[str | Path] = None,
    target: Optional[str | Path] = None,
    version: Optional[str] = None,
) -> dict[str, Any]:
    """把 ``<install_dir>/tools/mac/skill/toxlib`` 同步到 skill 共享源（b-1216）。

    - 逐文件 sha256 比较，一致则 no-op（不写文件、不刷新 mtime）；
    - 目标为软链 / junction，或存在但缺 ``SKILL.md``：只 warning 跳过；
    - 刷新前把旧目录备份到 ``skill-source/.backup/toxlib-<stamp>/``；
    - ``installer.json`` 的真实目录副本（``skill_links`` 非链接项）仅当内容指纹等于
      刷新前共享源指纹时覆盖，否则 warning 跳过；
    - 任何异常都收敛成 warning，绝不抛出到更新 / 启动流程。
    """
    result: dict[str, Any] = {
        "changed": False,
        "shared_changed": False,
        "source": None,
        "target": None,
        "backup_path": None,
        "skipped": None,
        "warnings": [],
        "project_copies": [],
        "skill_version": "",
        "skill_hash": "",
    }
    try:
        if config is None:
            cfg_path: Optional[Path] = (
                Path(config_file) if config_file else config_path()
            )
            try:
                raw = json.loads(cfg_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raw = {}
            config = raw if isinstance(raw, dict) else {}
        else:
            config = dict(config)
            cfg_path = Path(config_file) if config_file else None

        install = Path(
            _expand(str(install_dir or config.get("install_dir") or DEFAULT_INSTALL_DIR))
        )
        src = Path(_expand(str(source))) if source else install / SKILL_SOURCE_REL
        dst = resolve_skill_target(config, data_dir=data_dir, target=target)
        result["source"] = str(src)
        result["target"] = str(dst)
        if not (src / "SKILL.md").is_file():
            result["skipped"] = "source_missing"
            return result

        src_hashes = skill_file_hashes(src)
        src_digest = skill_tree_digest(src_hashes)
        skill_version = _skill_version_for(src, install, version)
        result["skill_version"] = skill_version
        result["skill_hash"] = src_digest

        if _is_skill_link(dst):
            msg = f"skill 共享源是软链 / junction，不覆盖：{dst}"
            result["warnings"].append(msg)
            result["skipped"] = "target_link"
            return result
        if dst.exists() and not dst.is_dir():
            msg = f"skill 共享源已存在但不是目录，不覆盖：{dst}"
            result["warnings"].append(msg)
            result["skipped"] = "target_not_dir"
            return result
        if dst.exists() and not (dst / "SKILL.md").is_file():
            msg = f"skill 共享源缺 SKILL.md，视为非 toxlib 目录，不覆盖：{dst}"
            result["warnings"].append(msg)
            result["skipped"] = "not_toxlib_dir"
            return result

        target_existed = dst.is_dir()
        old_hashes = skill_file_hashes(dst) if target_existed else {}
        old_digest = skill_tree_digest(old_hashes) if target_existed else None
        needs_refresh = (not target_existed) or (old_hashes != src_hashes)

        if needs_refresh:
            backup_path: Optional[Path] = None
            if target_existed:
                try:
                    backup_path = _backup_skill_dir(dst)
                    result["backup_path"] = str(backup_path)
                except OSError as exc:
                    result["warnings"].append(f"备份旧 skill 共享源失败：{exc}")
            try:
                _replace_dir_from_source(src, dst)
            except Exception as exc:  # noqa: BLE001 - 同步失败不能拖垮更新
                result["warnings"].append(f"刷新 skill 共享源失败：{dst}（{exc}）")
                if backup_path is not None and not dst.exists():
                    try:
                        shutil.copytree(backup_path, dst)
                    except OSError:
                        pass
                result["skipped"] = "refresh_failed"
                return result
            result["changed"] = True
            result["shared_changed"] = True

        # 项目级复制回退副本：仅当内容指纹等于刷新前共享源指纹时覆盖。
        links = config.get("skill_links")
        if isinstance(links, list):
            try:
                dst_real = os.path.normcase(os.path.realpath(str(dst)))
            except OSError:
                dst_real = ""
            for item in links:
                if not item:
                    continue
                copy_path = Path(_expand(str(item)))
                if _is_skill_link(copy_path):
                    result["project_copies"].append(
                        {"path": str(copy_path), "action": "skipped_link"}
                    )
                    continue
                if not copy_path.is_dir():
                    continue
                try:
                    if (
                        dst_real
                        and os.path.normcase(os.path.realpath(str(copy_path)))
                        == dst_real
                    ):
                        continue
                except OSError:
                    pass
                if not (copy_path / "SKILL.md").is_file():
                    result["warnings"].append(
                        f"项目级 skill 路径缺 SKILL.md，不覆盖：{copy_path}"
                    )
                    result["project_copies"].append(
                        {"path": str(copy_path), "action": "skipped_not_toxlib"}
                    )
                    continue
                copy_digest = skill_tree_digest(skill_file_hashes(copy_path))
                if copy_digest == src_digest:
                    result["project_copies"].append(
                        {"path": str(copy_path), "action": "up_to_date"}
                    )
                    continue
                if old_digest is not None and copy_digest == old_digest:
                    try:
                        _replace_dir_from_source(src, copy_path)
                    except Exception as exc:  # noqa: BLE001
                        result["warnings"].append(
                            f"刷新项目级 skill 副本失败：{copy_path}（{exc}）"
                        )
                        result["project_copies"].append(
                            {"path": str(copy_path), "action": "refresh_failed"}
                        )
                        continue
                    result["changed"] = True
                    result["project_copies"].append(
                        {"path": str(copy_path), "action": "updated"}
                    )
                else:
                    result["warnings"].append(
                        f"项目级 skill 副本内容与刷新前共享源不一致，保留不覆盖：{copy_path}"
                    )
                    result["project_copies"].append(
                        {"path": str(copy_path), "action": "skipped_conflict"}
                    )

        if cfg_path is not None:
            try:
                _update_skill_config_fields(cfg_path, skill_version, src_digest)
            except OSError as exc:
                result["warnings"].append(f"写入 skill 指纹字段失败：{exc}")
        return result
    except Exception as exc:  # noqa: BLE001 - skill 同步永远不阻断主流程
        result["warnings"].append(f"skill 同步异常：{exc}")
        result["skipped"] = "error"
        return result


def sync_skill_on_startup(
    *,
    config_file: Optional[str | Path] = None,
    code_root: Optional[str | Path] = None,
) -> dict[str, Any]:
    """新版本启动时的轻量幂等同步（b-1216）；任何失败都只 warning、不抛出。

    无 installer.json / 安装根不匹配当前运行代码（开发态）/ 源目录不存在时直接跳过；
    目标与源一致且指纹字段已写入时不写任何文件（不刷新 mtime）。
    """
    result: dict[str, Any] = {
        "changed": False,
        "skipped": None,
        "warnings": [],
    }
    try:
        cfg_file = Path(config_file) if config_file else config_path()
        if not cfg_file.is_file():
            result["skipped"] = "no_config"
            return result
        try:
            raw = json.loads(cfg_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            result["skipped"] = "invalid_config"
            return result
        if not isinstance(raw, dict):
            result["skipped"] = "invalid_config"
            return result
        install_raw = raw.get("install_dir")
        if not isinstance(install_raw, str) or not install_raw.strip():
            result["skipped"] = "no_install_dir"
            return result
        install = Path(_expand(install_raw))
        if not install.is_dir():
            result["skipped"] = "install_missing"
            return result
        running_root = (
            Path(code_root)
            if code_root is not None
            else Path(__file__).resolve().parents[1]
        )
        try:
            same_root = os.path.normcase(
                os.path.realpath(str(install))
            ) == os.path.normcase(os.path.realpath(str(running_root)))
        except OSError:
            same_root = False
        if not same_root:
            # 开发态（仓库里跑 CLI/UI，但 installer.json 指向另一份已装实例）跳过。
            result["skipped"] = "dev_mode"
            return result
        source = install / SKILL_SOURCE_REL
        if not (source / "SKILL.md").is_file():
            result["skipped"] = "source_missing"
            return result
        outcome = sync_skill_source(
            install_dir=install, config=raw, config_file=cfg_file
        )
        result.update(outcome)
        if outcome.get("changed") or outcome.get("warnings"):
            try:
                append_update_log(
                    "startup",
                    "skill_sync",
                    details={
                        "changed": bool(outcome.get("changed")),
                        "target": outcome.get("target"),
                        "backup_path": outcome.get("backup_path"),
                        "skipped": outcome.get("skipped"),
                        "warnings": outcome.get("warnings") or [],
                    },
                )
            except Exception:
                pass
        return result
    except Exception as exc:  # noqa: BLE001 - 启动同步失败不能阻断 CLI / UI
        msg = f"启动时同步 skill 失败：{exc}"
        result["warnings"] = list(result.get("warnings") or []) + [msg]
        result["skipped"] = "error"
        try:
            append_update_log("startup", "skill_sync_failed", error=exc)
        except Exception:
            pass
        return result


def _sync_skill_after_update(
    install: Path,
    data_dir: Optional[str],
    version: str,
    *,
    emit: Optional[ProgressFn] = None,
) -> dict[str, Any]:
    """更新提交后同步 skill 共享源（失败只 warning，不拖垮更新）。"""
    if emit is not None:
        try:
            emit("同步 skill 共享源")
        except Exception:
            pass
    try:
        return sync_skill_source(
            install_dir=str(install),
            data_dir=str(data_dir) if data_dir else None,
            version=str(version),
            config_file=config_path(),
        )
    except Exception as exc:  # noqa: BLE001
        return {
            "changed": False,
            "warnings": [f"skill 同步异常：{exc}"],
            "skipped": "error",
        }


# --------------------------------------------------------------------------- #
# CLI shim 刷新 / 启动自愈（b-1220）
# --------------------------------------------------------------------------- #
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


def _ensure_user_path_entry(bin_dir: Path, *, registry: Any = None) -> dict[str, Any]:
    """把 ``bin_dir`` 幂等追加到 HKCU\\Environment\\Path（不覆盖已有值，失败只 warning）。"""
    result: dict[str, Any] = {
        "changed": False,
        "bin_dir": str(bin_dir),
        "backup": None,
        "warning": None,
    }
    store = registry if registry is not None else _WinRegStore()
    try:
        old = store.read_user_path()
    except Exception as exc:  # noqa: BLE001 - 读不到用户 PATH 不阻断更新
        result["warning"] = f"读取用户 PATH 失败，未追加：{exc}"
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
    except Exception as exc:  # noqa: BLE001 - 写 PATH 失败不阻断更新
        result["warning"] = f"写入用户 PATH 失败：{exc}"
        return result
    result["changed"] = True
    return result


def _cli_shim_text(cli_exe: Path) -> str:
    return f'@{CLI_SHIM_MARKER}\r\n@"{cli_exe}" %*\r\n'


def _strip_win_extended_prefix(path: str) -> str:
    if os.name == "nt" and path.startswith("\\\\?\\"):
        stripped = path[4:]
        if stripped.startswith("UNC\\"):
            return "\\\\" + stripped[4:]
        return stripped
    return path


def _same_link_target(link: Path, source: Path) -> bool:
    try:
        raw = os.readlink(str(link))
    except OSError:
        return False
    resolved = raw if os.path.isabs(raw) else os.path.join(str(link.parent), raw)
    try:
        return os.path.normcase(
            _strip_win_extended_prefix(os.path.realpath(resolved))
        ) == os.path.normcase(
            _strip_win_extended_prefix(os.path.realpath(str(source)))
        )
    except OSError:
        return False


def _refresh_cli_shim_posix(
    install: Path, bin_dir: Path, info: dict[str, Any]
) -> dict[str, Any]:
    source = install / "tools" / "mac" / "toxlib"
    info["source"] = str(source)
    if not source.is_file():
        info["action"] = "source_missing"
        info["warnings"].append(f"CLI shim 源文件缺失：{source}")
        return info
    try:
        if (os.stat(source).st_mode & 0o777) != 0o755:
            os.chmod(source, 0o755)
            info["source_chmod"] = True
    except OSError as exc:
        info["warnings"].append(f"设置 CLI shim 源可执行位失败：{exc}")
    target = bin_dir / "toxlib"
    info["shim"] = str(target)
    try:
        bin_dir.mkdir(parents=True, exist_ok=True)
        if target.is_symlink():
            if _same_link_target(target, source):
                info["action"] = "noop"
                return info
            temp = bin_dir / f".toxlib.new-{os.getpid()}"
            try:
                if temp.is_symlink() or temp.exists():
                    temp.unlink()
            except OSError:
                pass
            os.symlink(str(source), str(temp))
            os.replace(str(temp), str(target))
            info["action"] = "relinked"
            info["changed"] = True
            return info
        if target.exists():
            info["action"] = "kept_foreign_file"
            info["warnings"].append(f"CLI shim 目标是普通文件，保留不覆盖：{target}")
            return info
        os.symlink(str(source), str(target))
        info["action"] = "created"
        info["changed"] = True
        return info
    except OSError as exc:
        info["action"] = "error"
        info["warnings"].append(f"刷新 CLI shim 失败（{target}）：{exc}")
        return info


def _refresh_cli_shim_windows(
    install: Path, bin_dir: Path, info: dict[str, Any], *, registry: Any = None
) -> dict[str, Any]:
    cli = install / ".venv" / "Scripts" / "toxlib.exe"
    info["source"] = str(cli)
    if not cli.is_file():
        info["action"] = "cli_missing"
        return info
    shim = bin_dir / CLI_SHIM_NAME
    info["shim"] = str(shim)
    expected = _cli_shim_text(cli)
    try:
        bin_dir.mkdir(parents=True, exist_ok=True)
        if shim.exists() and shim.is_dir():
            info["action"] = "kept_foreign_entry"
            info["warnings"].append(f"CLI shim 路径是目录，保留不覆盖：{shim}")
            return info
        old_text: Optional[str] = None
        if shim.is_file():
            try:
                old_text = shim.read_bytes().decode("utf-8", errors="ignore")
            except OSError:
                old_text = None
        if old_text is not None and CLI_SHIM_MARKER not in old_text:
            info["action"] = "kept_foreign_file"
            info["warnings"].append(f"CLI shim 不是 toxlib 自有文件，保留不覆盖：{shim}")
            return info
        if old_text == expected:
            info["action"] = "noop"
        else:
            temp = shim.with_name(f"{shim.name}.tmp-{os.getpid()}")
            try:
                temp.write_bytes(expected.encode("utf-8"))
                os.replace(str(temp), str(shim))
            except OSError:
                try:
                    temp.unlink()
                except OSError:
                    pass
                raise
            info["action"] = "created" if old_text is None else "refreshed"
            info["changed"] = True
        path_result = _ensure_user_path_entry(bin_dir, registry=registry)
        info["path"] = path_result
        if path_result.get("warning"):
            info["warnings"].append(str(path_result["warning"]))
        return info
    except OSError as exc:
        info["action"] = "error"
        info["warnings"].append(f"刷新 CLI shim 失败（{shim}）：{exc}")
        return info


def _refresh_cli_shim(
    install: Path, *, registry: Any = None
) -> dict[str, Any]:
    """更新后 / 启动自愈刷新用户 CLI 入口（b-1220）；永不抛出，失败只 warning。

    POSIX：确保 ``<install>/tools/mac/toxlib`` 存在且 0o755，维护
    ``~/.local/bin/toxlib`` 软链（缺失创建、旧/悬空/指向别处原子改指、正确 no-op、
    普通文件保留不覆盖）。Windows：维护自有 ``~/.local/bin/toxlib.cmd``（缺失创建、
    内容不同原子刷新、非自有不覆盖；``.venv/Scripts/toxlib.exe`` 不存在则跳过），
    并幂等追加 ``~/.local/bin`` 到 HKCU Path。
    """
    info: dict[str, Any] = {
        "platform": "windows" if IS_WINDOWS else "posix",
        "shim": None,
        "source": None,
        "action": "skipped",
        "changed": False,
        "path": None,
        "warnings": [],
    }
    try:
        install = Path(install)
        home = Path.home()
        bin_dir = home / ".local" / "bin"
        if IS_WINDOWS:
            return _refresh_cli_shim_windows(install, bin_dir, info, registry=registry)
        return _refresh_cli_shim_posix(install, bin_dir, info)
    except Exception as exc:  # noqa: BLE001 - CLI shim 刷新失败不能拖垮更新 / 启动
        info["action"] = "error"
        info["warnings"].append(f"刷新 CLI shim 异常：{exc}")
        return info


#: b-1707：每进程只跑一次启动自愈——``python -m adapters.ui`` / ``adapters.cli`` 会先
#: 执行包 ``__init__`` 再执行 ``__main__``，两处各调一次 repair_install_on_startup()
#: （b-1700 误判 old-launcher 时每次启动因此重建两次 .app）。测试用
#: ``_reset_repair_once_for_tests()`` 重置。
_REPAIR_ON_STARTUP_DONE = False


def _reset_repair_once_for_tests() -> None:
    global _REPAIR_ON_STARTUP_DONE
    _REPAIR_ON_STARTUP_DONE = False


def repair_install_on_startup(
    *,
    config_file: Optional[str | Path] = None,
    code_root: Optional[str | Path] = None,
    registry: Any = None,
) -> dict[str, Any]:
    """启动自愈（b-1220）：清安装根 ``__pycache__`` + 刷新自有 CLI shim；永不抛出。

    守卫与 ``sync_skill_on_startup`` 一致：无 ``installer.json`` / 配置无效 /
    运行根不是安装根（开发态）跳过。用于覆盖「旧版进程执行 apply_staged」首跳
    （Mac 1.5.x→1.6.0）场景——新入口在重型模块 import 之前调用本函数。

    b-1707：每进程只执行一次；同进程后续调用返回 ``skipped="already-ran"``。
    """
    global _REPAIR_ON_STARTUP_DONE
    if _REPAIR_ON_STARTUP_DONE:
        return {
            "changed": False,
            "skipped": "already-ran",
            "pycache_cleared": 0,
            "cli_shim": None,
            "app_plist": None,
            "app_launcher": None,
            "warnings": [],
        }
    _REPAIR_ON_STARTUP_DONE = True
    result: dict[str, Any] = {
        "changed": False,
        "skipped": None,
        "pycache_cleared": 0,
        "cli_shim": None,
        "app_plist": None,
        "app_launcher": None,
        "warnings": [],
    }
    try:
        cfg_file = Path(config_file) if config_file else config_path()
        if not cfg_file.is_file():
            result["skipped"] = "no_config"
            return result
        try:
            raw = json.loads(cfg_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            result["skipped"] = "invalid_config"
            return result
        if not isinstance(raw, dict):
            result["skipped"] = "invalid_config"
            return result
        install_raw = raw.get("install_dir")
        if not isinstance(install_raw, str) or not install_raw.strip():
            result["skipped"] = "no_install_dir"
            return result
        install = Path(_expand(install_raw))
        if not install.is_dir():
            result["skipped"] = "install_missing"
            return result
        running_root = (
            Path(code_root)
            if code_root is not None
            else Path(__file__).resolve().parents[1]
        )
        try:
            same_root = os.path.normcase(
                os.path.realpath(str(install))
            ) == os.path.normcase(os.path.realpath(str(running_root)))
        except OSError:
            same_root = False
        if not same_root:
            result["skipped"] = "dev_mode"
            return result
        try:
            result["pycache_cleared"] = _clear_install_pycache(install)
        except Exception as exc:  # noqa: BLE001
            result["warnings"].append(f"清理安装根 __pycache__ 失败：{exc}")
        try:
            shim = _refresh_cli_shim(install, registry=registry)
        except Exception as exc:  # noqa: BLE001
            shim = {"action": "error", "warnings": [f"刷新 CLI shim 异常：{exc}"]}
        result["cli_shim"] = shim
        warnings = [str(item) for item in (shim.get("warnings") or [])]
        result["warnings"] = list(result.get("warnings") or []) + warnings
        # b-1234：已装 Toxlib.app 的 Info.plist 版本跟随安装根 core/version.py；
        # 旧版更新器不碰 .app，新版本启动时在这里补同步（Mac 上生效，其它平台无 plist 时跳过）。
        try:
            app_dir_raw = raw.get("app_dir")
            plist_app_dir = app_dir_raw if isinstance(app_dir_raw, str) and app_dir_raw.strip() else "~/Applications"
            plist_sync = sync_app_plist_version(
                read_version_at(install), app_dir=plist_app_dir
            )
        except Exception as exc:  # noqa: BLE001
            plist_sync = {"synced": False, "changed": False, "reason": "error", "error": str(exc)}
        result["app_plist"] = plist_sync
        if plist_sync.get("reason") in ("write-failed", "error"):
            result["warnings"] = list(result.get("warnings") or []) + [
                f"同步 Toxlib.app Info.plist 版本失败：{plist_sync.get('error') or plist_sync.get('reason')}"
            ]
        # b-1700 F1（P6）：已装 Toxlib.app 若是旧薄壳 / 缺 Contents/MacOS/toxlib-py 软链，
        # 启动自愈时自动重建（复用 build-app.sh）；无 swiftc 降级保持旧行为并给 warning。
        app_sync = ensure_app_launcher_synced(
            app_dir=plist_app_dir,
            install_dir=str(install),
            version=read_version_at(install),
        )
        result["app_launcher"] = app_sync
        for item in app_sync.get("warnings") or []:
            result["warnings"] = list(result.get("warnings") or []) + [str(item)]
        result["changed"] = bool(
            result.get("pycache_cleared")
            or shim.get("changed")
            or (shim.get("path") or {}).get("changed")
            or plist_sync.get("changed")
            or app_sync.get("rebuilt")
        )
        try:
            append_update_log(
                "startup",
                "repair",
                details={
                    "skipped": None,
                    "pycache_cleared": result["pycache_cleared"],
                    "cli_shim_action": shim.get("action"),
                    "cli_shim_changed": bool(shim.get("changed")),
                    "app_plist": plist_sync,
                    "app_launcher": {
                        "action": app_sync.get("action"),
                        "reason": app_sync.get("reason"),
                        "rebuilt": bool(app_sync.get("rebuilt")),
                    },
                    "warnings": result["warnings"],
                },
            )
        except Exception:
            pass
        return result
    except Exception as exc:  # noqa: BLE001 - 启动自愈失败不能阻断 CLI / UI
        result["warnings"] = list(result.get("warnings") or []) + [
            f"启动自愈失败：{exc}"
        ]
        result["skipped"] = "error"
        try:
            append_update_log("startup", "repair_failed", error=exc)
        except Exception:
            pass
        return result


# --------------------------------------------------------------------------- #
# 本机更新状态（b-670）
# --------------------------------------------------------------------------- #
_STATE_HOME_OVERRIDE: Optional[Path] = None
_STATE_HOME_ENV = "TOXLIB_UI_HOME"
_SETTINGS_PATH_ENV = "TOXLIB_SETTINGS"


def set_state_home_override(path: Optional[Path | str]) -> None:
    """进程内显式锁定 state_home（helper finalize 用，避免子进程设置漂移）。"""
    global _STATE_HOME_OVERRIDE
    _STATE_HOME_OVERRIDE = Path(path).expanduser() if path else None


def _default_settings_path_pure() -> Path:
    """与 ``adapters.ui.settings.settings_path()`` 同口径，但不导入 UI / 分析依赖。"""
    raw = os.environ.get(_SETTINGS_PATH_ENV)
    if raw:
        return Path(raw).expanduser()
    if os.name == "nt":
        base = os.environ.get("APPDATA")
        root = Path(base) if base else Path.home() / "AppData" / "Roaming"
        return root / "toxlib" / "settings.json"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "toxlib" / "settings.json"
    base = os.environ.get("XDG_CONFIG_HOME")
    return (Path(base) if base else Path.home() / ".config") / "toxlib" / "settings.json"


def _settings_paths_pure() -> dict[str, Any]:
    """纯标准库读 settings.json 的 ``paths`` 节（绕过 adapters.ui 的导入链）。"""
    try:
        raw = json.loads(_default_settings_path_pure().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    paths = raw.get("paths")
    return dict(paths) if isinstance(paths, dict) else {}


def state_home_dir() -> Path:
    """状态文件所在目录：与 settings.state_home() 同优先级，但不导入 UI/分析依赖。

    b-1082：旧实现 ``from adapters.ui.settings import state_home`` 会先执行
    ``adapters/ui/__init__.py`` → server → analysis → matplotlib；在只有独立
    ``.python`` 的 finalize 进程里触发 ImportError 后静默回退 ``~/.toxlocal``，
    导致活跃 ``update-state.json`` 不更新、日志写错目录。现在纯标准库读
    settings.json + 复用纯标准库 ``adapters.data_root`` 契约。
    """
    if _STATE_HOME_OVERRIDE is not None:
        return _STATE_HOME_OVERRIDE
    paths = _settings_paths_pure()
    env_state = os.environ.get(_STATE_HOME_ENV)
    try:
        from adapters import data_root as data_root_contract

        resolved = data_root_contract.resolve_data_paths(
            paths,
            env_data_root=os.environ.get(data_root_contract.DATA_ROOT_ENV),
            env_state_home=env_state,
        )
        return resolved["state_home"]
    except Exception:  # noqa: BLE001 - 纯标准库兜底，仍按显式覆盖 → 数据根契约
        explicit_state = env_state or paths.get("state_home")
        if explicit_state:
            return Path(str(explicit_state)).expanduser()
        home = Path.home()
        default_root = home / ".toxlib"
        legacy = home / ".toxlocal"

        def _norm(path: Path) -> str:
            return os.path.normcase(os.path.normpath(os.path.abspath(str(path))))

        def _has_content(path: Path) -> bool:
            try:
                if not path.exists():
                    return False
                if path.is_dir():
                    return next(path.iterdir(), None) is not None
                return True
            except OSError:
                return True

        explicit_root = os.environ.get("TOXLIB_DATA_ROOT") or paths.get("data_root")
        if explicit_root:
            root = Path(str(explicit_root)).expanduser()
            if _norm(root) == _norm(legacy):
                return legacy
            if _norm(root) == _norm(default_root):
                candidate = root / "state"
                if legacy.exists() and not _has_content(candidate):
                    return legacy
            return root / "state"
        candidate = default_root / "state"
        if legacy.exists() and not _has_content(candidate):
            return legacy
        return candidate


def update_state_path() -> Path:
    return state_home_dir() / UPDATE_STATE_NAME


def _now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def update_log_path() -> Path:
    """持久更新日志路径：``<state_home>/update.log``（b-1081）。"""
    return state_home_dir() / UPDATE_LOG_NAME


def _exception_details(error: Any) -> tuple[str, str]:
    """``(error_type, traceback_text)``；接受异常实例或字符串错误类型。"""
    if isinstance(error, BaseException):
        text = "".join(
            traceback.format_exception(type(error), error, error.__traceback__)
        ).strip()
        return type(error).__name__, text
    if error:
        return str(error), ""
    return "", ""


def _truncate_text(value: str, limit: int) -> str:
    if limit <= 0 or len(value) <= limit:
        return value
    return value[:limit] + "\n...[truncated]"


def _rotate_update_log_if_needed(target: Path, incoming_bytes: int) -> None:
    """超过上限时轮转 ``update.log`` → ``update.log.1`` → ``.2``（b-1082）。"""
    try:
        if not target.is_file():
            return
        if target.stat().st_size + incoming_bytes <= UPDATE_LOG_MAX_BYTES:
            return
        backups = max(0, int(UPDATE_LOG_BACKUP_COUNT))
        for index in range(backups, 1, -1):
            source = target.with_name(f"{target.name}.{index - 1}")
            destination = target.with_name(f"{target.name}.{index}")
            if source.exists():
                os.replace(source, destination)
        if backups >= 1:
            os.replace(target, target.with_name(f"{target.name}.1"))
        else:
            target.unlink()
    except OSError:
        pass


def append_update_log(
    phase: str,
    event: str,
    *,
    version: Optional[str] = None,
    error: Any = None,
    message: str = "",
    traceback_text: Optional[str] = None,
    details: Optional[dict[str, Any]] = None,
    path: Optional[Path | str] = None,
) -> Optional[Path]:
    """追加一条 JSONL 更新日志（时间 / 阶段 / 版本 / 错误类型 / 堆栈）。

    b-1082：单条 message/traceback 截断，整文件超过 ``UPDATE_LOG_MAX_BYTES``
    先轮转再写；写失败绝不抛出——更新主流程不能被日志权限/磁盘满阻断。
    """
    error_type, exc_traceback = _exception_details(error)
    record: dict[str, Any] = {
        "time": _now_utc(),
        "phase": str(phase or ""),
        "event": str(event or ""),
        "version": str(version) if version is not None else None,
        "pid": os.getpid(),
    }
    if message:
        record["message"] = _truncate_text(str(message), min(UPDATE_LOG_MAX_ENTRY_CHARS, 4000))
    elif isinstance(error, BaseException):
        record["message"] = _truncate_text(
            str(error), min(UPDATE_LOG_MAX_ENTRY_CHARS, 4000)
        )
    if error_type:
        record["error_type"] = error_type
        winerror = getattr(error, "winerror", None)
        if winerror is not None:
            record["winerror"] = winerror
    final_traceback = traceback_text if traceback_text is not None else exc_traceback
    if final_traceback:
        record["traceback"] = _truncate_text(
            str(final_traceback), UPDATE_LOG_MAX_ENTRY_CHARS
        )
    if details:
        record["details"] = details
    target = Path(path) if path is not None else update_log_path()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(record, ensure_ascii=False) + "\n"
        line_bytes = len(line.encode("utf-8"))
        _rotate_update_log_if_needed(target, line_bytes)
        with target.open("a", encoding="utf-8") as handle:
            handle.write(line)
        return target
    except OSError:
        return None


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


def _startup_install_context() -> tuple[Optional[str], Optional[str]]:
    """启动检查的安装上下文：(磁盘上的实际当前版本, installer.json installed_at)。

    b-1219：只有运行中的代码根与解析出的安装根一致（生产已安装态），或显式给了
    ``TOXLIB_INSTALL_DIR`` / ``TOXLIB_HOME`` / ``TOXLIB_INSTALLER_CONFIG``（测试 /
    自定义安装）时才启用；开发态与无关的 ``installer.json`` 返回 ``(None, None)``，
    保持原 24h 节流行为。
    """
    explicit = any(
        os.environ.get(key)
        for key in ("TOXLIB_INSTALL_DIR", "TOXLIB_HOME", "TOXLIB_INSTALLER_CONFIG")
    )
    running_root = Path(__file__).resolve().parents[1]
    try:
        install = resolve_install_dir()
    except Exception:  # noqa: BLE001 - 读不到安装上下文就按无上下文处理
        return None, None
    if install is None:
        return None, None
    try:
        install_resolved = install.resolve()
    except OSError:
        install_resolved = install
    if not explicit and install_resolved != running_root:
        return None, None
    version = read_version_at(install_resolved)
    if not version:
        return None, None
    installed_at: Optional[str] = None
    try:
        raw = load_config().get("installed_at")
        if isinstance(raw, str) and raw:
            installed_at = raw
    except Exception:  # noqa: BLE001 - installed_at 缺失不影响按版本判陈旧
        installed_at = None
    return version, installed_at


def _stale_state_requires_check(
    state: dict[str, Any],
    *,
    actual_version: Optional[str],
    installed_at: Optional[str],
) -> bool:
    """b-1219：即使 ``last_check_at`` 在 24h 内，状态已明显过期就强制重查。

    判据（``actual_version`` 存在时）：
    (a) ``last_result.current_version`` 为空或 != 实际当前版本；
    (b) ``release_notes`` 为空且 ``max(last_applied.applied_at, installed_at)``
        晚于 ``last_check_at``（切版 / 覆盖安装后才有的新说明）；
    (c) ``last_result.latest_version`` 比实际当前版本旧。
    """
    if not actual_version:
        return False
    last = state.get("last_result")
    last_result: dict[str, Any] = last if isinstance(last, dict) else {}
    last_current = str(last_result.get("current_version") or "")
    if not last_current or last_current != str(actual_version):
        return True
    latest = str(last_result.get("latest_version") or "")
    if not latest or is_newer(str(actual_version), latest):
        return True
    if not (last_result.get("release_notes") or ""):
        applied = state.get("last_applied")
        applied_at = (
            applied.get("applied_at") if isinstance(applied, dict) else None
        )
        stamps = [
            parsed
            for parsed in (_parse_utc(applied_at), _parse_utc(installed_at))
            if parsed is not None
        ]
        checked = _parse_utc(state.get("last_check_at"))
        if checked is not None and stamps and max(stamps) > checked:
            return True
    return False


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
    # b-1177：检查成功写新结论时，若旧 last_apply_error 的版本已不高于当前版本，
    # 说明它已过期（例如重装/升级后残留），清掉避免关于页继续显示旧失败。
    apply_err = state.get("last_apply_error")
    if isinstance(apply_err, dict) and current:
        err_version = apply_err.get("version")
        if err_version and not is_newer(str(err_version), str(current)):
            state.pop("last_apply_error", None)
    state["last_result"] = {
        "current_version": current,
        "latest_version": latest,
        "update_available": available,
        "notes": release_notes,
        "release_notes": release_notes,
        "checked_at": state["last_check_at"],
        # 多源探测：胜出源与逐源结果（单源与老状态缺字段时前端忽略即可）。
        "source": result.get("source"),
        "sources": list(result.get("sources") or []),
        "warnings": list(result.get("warnings") or []),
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
        # b-1219：切版 / 覆盖安装后 last_result 可能仍停在旧版本或说明被清空，
        # 此时即使 24h 节流未过也强制重查一次（仅在拿到安装上下文时生效）。
        actual_version, installed_at = _startup_install_context()
        if not _stale_state_requires_check(
            state,
            actual_version=actual_version,
            installed_at=installed_at,
        ):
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
    # b-1219 D1：检查失败覆盖 last_result 时保留上一次非空的更新说明，避免一次
    # 网络失败让关于页从有说明变「无更新说明」。
    prior = state.get("last_result")
    prior_result: dict[str, Any] = prior if isinstance(prior, dict) else {}
    notes = str(
        prior_result.get("release_notes") or prior_result.get("notes") or ""
    )
    state["last_check_at"] = _now_utc()
    last_result: dict[str, Any] = {
        "update_available": False,
        "error": exc.code,
        "message": exc.message,
        "checked_at": state["last_check_at"],
    }
    if notes:
        last_result["notes"] = notes
        last_result["release_notes"] = notes
    state["last_result"] = last_result


# --------------------------------------------------------------------------- #
# 准备 / 应用分离（b-670；b-1120 方案 A：暂存/备份/回滚均在安装根内）
# --------------------------------------------------------------------------- #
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


def _prepare_update_impl(
    result: dict[str, Any],
    *,
    data_dir: Optional[str] = None,
    archive: Optional[Path] = None,
    stage: Optional[ProgressFn] = None,
) -> dict[str, Any]:
    """下载（如需）+ 校验 + 解包到安装根内暂存目录，并生成文件集清单。

    b-1120 方案 A：**不碰运行目录、不重建 venv、不复制运行时/薄壳**——只准备
    ``<install>/.toxlib-update/staging/<版本>`` 与清单，切换留给进程退出后。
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
    manifest_path = staging_manifest_path(target)
    current_version = result.get("current_version")
    append_update_log(
        "prepare",
        "start",
        version=latest or None,
        details={
            "install_dir": str(install),
            "staged_path": str(target),
            "current_version": current_version,
        },
    )
    emit("准备暂存目录")
    root.mkdir(parents=True, exist_ok=True)
    _prune_staging(root, target)
    if target.exists():
        shutil.rmtree(target)
    if manifest_path.exists():
        manifest_path.unlink()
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
    target.mkdir(parents=True, exist_ok=True)
    if is_zip:
        _extract_zip(archive_path, target)
    else:
        _extract_archive(archive_path, target)
    disk_version = read_version_at(target)
    if not disk_version:
        raise UpdateError(
            "E_UPDATE_ARCHIVE",
            "安装包缺少 core/version.py，无法校验版本",
            details={"staged": str(target)},
        )
    if latest and disk_version != latest:
        raise UpdateError(
            "E_UPDATE_VERSION_MISMATCH",
            f"安装包版本 {disk_version} 与清单版本 {latest} 不一致",
            details={"staged": str(target), "disk_version": disk_version, "expected": latest},
        )
    emit("生成更新清单")
    manifest = _build_update_manifest(target, version=latest or disk_version)
    _write_json_atomic(manifest_path, manifest)
    previous_archive = _find_previous_archive(
        install,
        str(current_version) if current_version else None,
        str(data_dir) if data_dir else None,
    )
    result["staged"] = {
        "version": latest,
        "path": str(target),
        "staging_root": str(root),
        "manifest": str(manifest_path),
        "file_count": len(manifest["files"]),
        "previous_version": current_version,
        "previous_archive": str(previous_archive) if previous_archive else "",
        "prepared_at": _now_utc(),
        # b-712：版本清单随包携带「已解决的反馈 id」，切换后由 apply_staged 应用。
        "resolved_feedback_ids": [
            str(item).strip()
            for item in (result.get("resolved_feedback_ids") or [])
            if isinstance(item, str) and item.strip()
        ],
        # b-1218/b-1219：暂存记录同时带上本次发布说明，应用后写入 last_result。
        "release_notes": str(result.get("release_notes") or ""),
    }
    result["pending_apply"] = True
    result["updated"] = False
    append_update_log(
        "prepare",
        "staged",
        version=latest or None,
        details={
            "staged_path": str(target),
            "staging_root": str(root),
            "manifest": str(manifest_path),
            "file_count": len(manifest["files"]),
        },
    )
    return result


def prepare_update(
    result: dict[str, Any],
    *,
    data_dir: Optional[str] = None,
    archive: Optional[Path] = None,
    stage: Optional[ProgressFn] = None,
) -> dict[str, Any]:
    """下载/校验/解包到安装根内暂存目录（不重建 venv）；任何失败都写 ``update.log`` 再抛。"""
    try:
        return _prepare_update_impl(
            result, data_dir=data_dir, archive=archive, stage=stage
        )
    except Exception as exc:
        append_update_log(
            "prepare",
            "failed",
            version=(
                str(result.get("latest_version"))
                if isinstance(result, dict) and result.get("latest_version")
                else None
            ),
            error=exc,
        )
        raise


# --------------------------------------------------------------------------- #
# b-1081：更新失败落盘、普通启动消费 staged、Windows 外部 helper 切换
# --------------------------------------------------------------------------- #
def record_apply_failure(
    *,
    version: Optional[str] = None,
    staged_path: Optional[str] = None,
    error_type: str = "",
    message: str = "",
    traceback_text: str = "",
    error: Optional[BaseException] = None,
    log: bool = True,
) -> dict[str, Any]:
    """记录一次应用/切换失败：写 ``update.log`` + ``update-state.json.last_apply_error``。

    只增诊断信息，不改 ``staged`` / ``last_applied`` / 安装根：旧版本仍可用、
    已暂存的新版本仍保留，用户可重试。
    """
    exc_type, exc_traceback = _exception_details(error)
    resolved_type = error_type or exc_type or "UpdateError"
    resolved_traceback = traceback_text or exc_traceback
    if not message and isinstance(error, BaseException):
        message = str(error)
    entry: dict[str, Any] = {
        "time": _now_utc(),
        "version": str(version) if version is not None else None,
        "path": str(staged_path) if staged_path is not None else None,
        "error_type": resolved_type,
        "message": str(message or resolved_type),
        "traceback": str(resolved_traceback or ""),
    }
    log_file: Optional[Path] = None
    if log:
        log_file = append_update_log(
            "apply",
            "failed",
            version=entry["version"],
            error=resolved_type,
            message=entry["message"],
            traceback_text=entry["traceback"],
            details={"staged_path": entry["path"]},
        )
    entry["log_path"] = str(log_file) if log_file is not None else str(update_log_path())
    try:
        mutate_update_state(lambda state: state.__setitem__("last_apply_error", entry))
    except Exception as state_exc:  # noqa: BLE001 - 失败记录本身不能再次中断恢复路径
        append_update_log(
            "apply",
            "state_write_failed",
            version=entry["version"],
            error=state_exc,
            message="写入 last_apply_error 失败",
        )
    return entry


#: b-1213：重启/更新拉起新进程前的环境清洗集合（Tcl/Tk + Python + PyInstaller 残留）。
_CHILD_ENV_STRIP_KEYS = frozenset(
    {
        "TCL_LIBRARY",
        "TK_LIBRARY",
        "TCLPATH",
        "TK_PATH",
        "TCL_DATA",
        "TK_DATA",
        "PYTHONHOME",
        "PYTHONPATH",
        "_PYI_APPLICATION_HOME_DIR",
        "_PYI_ARCHIVE_FILE",
        "_PYI_PARENT_PROCESS_LEVEL",
    }
)


def _sanitize_child_env(base=None) -> dict[str, str]:
    """去掉 Tcl/Tk、PYTHONHOME/PYTHONPATH 与 _PYI_* 后的环境变量副本（b-1213）。"""
    source = os.environ if base is None else base
    return {
        key: value
        for key, value in source.items()
        if key.upper() not in _CHILD_ENV_STRIP_KEYS
    }


def _launch_process(
    command: Any,
    cwd: Any = None,
    *,
    phase: str = "launch",
    version: Optional[str] = None,
) -> Optional[int]:
    """在 helper/finalize 进程里另起新版本或回退旧版；不抛异常，只写日志。"""
    if not isinstance(command, (list, tuple)) or not command:
        return None
    argv = [str(item) for item in command if str(item)]
    if not argv:
        return None
    kwargs: dict[str, Any] = {
        "cwd": str(cwd) if cwd else None,
        "env": _sanitize_child_env(),
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if os.name == "nt":
        # 不用 DETACHED_PROCESS：实测 Windows 上带 DETACHED_PROCESS 的 PowerShell
        # 子进程会立即以 0 退出而不执行；CREATE_NO_WINDOW + 新进程组即可隐藏并存活。
        kwargs["creationflags"] = (
            getattr(subprocess, "CREATE_NO_WINDOW", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        )
    try:
        proc = subprocess.Popen(argv, **kwargs)
    except Exception as exc:  # noqa: BLE001 - 启动失败只记日志，版本切换本身已完成
        append_update_log(
            phase,
            "launch_failed",
            version=version,
            error=exc,
            details={"command": argv},
        )
        return None
    append_update_log(
        phase,
        "launched",
        version=version,
        message=f"pid={proc.pid}",
        details={"command": argv, "cwd": kwargs["cwd"]},
    )
    return proc.pid


def record_apply_failure_from_result(
    config: dict[str, Any], result: dict[str, Any]
) -> dict[str, Any]:
    """helper 失败模式调用：登记失败详情并尝试拉起回退后的旧版本。"""
    payload = result if isinstance(result, dict) else {}
    entry = record_apply_failure(
        version=payload.get("version") or config.get("staged_version"),
        staged_path=payload.get("staged_path") or config.get("staged_path"),
        error_type=str(payload.get("error_type") or "HelperError"),
        message=str(payload.get("message") or "更新切换失败"),
        traceback_text=str(payload.get("traceback") or ""),
    )
    _launch_process(
        config.get("launch_command"),
        config.get("launch_cwd") or config.get("install_dir"),
        phase="failure",
        version=str(config.get("staged_version") or ""),
    )
    return entry


def inspect_staged_update(install_dir: Optional[str] = None) -> dict[str, Any]:
    """检查 ``update-state.json`` 里的 staged 是否可安全应用（只读，不碰目录）。

    返回 ``state``：``none``（无 staged）/ ``ready``（可应用）/ ``invalid``（缺失、
    版本不符或过期）；``ready`` 时附带 ``staged`` 原始记录，供 helper / apply 使用。
    """
    staged = load_update_state().get("staged")
    if not isinstance(staged, dict) or not staged:
        return {"state": "none"}
    version = str(staged.get("version") or "")
    raw_path = str(staged.get("path") or "")
    path = Path(raw_path) if raw_path else None
    base: dict[str, Any] = {
        "state": "invalid",
        "version": version,
        "path": raw_path,
        "staged": staged,
    }
    if not version or path is None or not path.is_dir():
        base["reason"] = "staged_missing"
        base["message"] = "暂存目录不存在或不完整"
        return base
    disk_version = read_version_at(path)
    if not disk_version:
        base["reason"] = "staged_version_missing"
        base["message"] = "暂存目录缺少 core/version.py"
        return base
    if disk_version != version:
        base["reason"] = "staged_version_mismatch"
        base["message"] = f"暂存目录版本 {disk_version} 与状态记录 {version} 不一致"
        return base
    install = resolve_install_dir(install_dir)
    if install is None or not install.is_dir():
        base["reason"] = "install_missing"
        base["message"] = "找不到 toxlib 安装目录"
        return base
    current = read_version_at(install)
    is_local = staged.get("source_kind") == "local"
    if current and not is_local and not is_newer(version, current):
        base["reason"] = "stale"
        base["message"] = f"暂存版本 {version} 不高于当前版本 {current}"
        base["current_version"] = current
        return base
    return {
        "state": "ready",
        "version": version,
        "path": str(path),
        "disk_version": disk_version,
        "current_version": current,
        "install_dir": str(install),
        "staged": staged,
    }


_INVALID_STAGED_CLEAR_REASONS = frozenset(
    {"staged_missing", "staged_version_missing", "staged_version_mismatch", "stale"}
)


def clear_invalid_staged_state(info: Optional[dict[str, Any]]) -> bool:
    """b-1177：启动发现无效 staged 时清掉 update-state 里的悬挂记录（只清状态，不删磁盘）。

    仅对 :func:`inspect_staged_update` 的 ``staged_missing`` / ``staged_version_missing`` /
    ``staged_version_mismatch`` / ``stale`` 生效；``install_missing`` 是环境问题而非记录失效，
    不处理。``mutate_update_state`` 只 pop 与 ``info`` 版本 / 路径匹配的 ``staged`` 与
    ``last_apply_error``；不删除任何磁盘目录（b-1042「不删用户文件」）。返回是否改动了状态。
    """
    if not isinstance(info, dict) or info.get("state") != "invalid":
        return False
    if str(info.get("reason") or "") not in _INVALID_STAGED_CLEAR_REASONS:
        return False
    staged_info = info.get("staged") if isinstance(info.get("staged"), dict) else {}
    info_version = str(info.get("version") or staged_info.get("version") or "")
    info_path = str(info.get("path") or staged_info.get("path") or "")
    if not info_version and not info_path:
        return False
    changed = False

    def _matches(record: dict[str, Any]) -> bool:
        record_version = str(record.get("version") or "")
        record_path = str(record.get("path") or "")
        if info_path and record_path == info_path:
            return not info_version or not record_version or record_version == info_version
        if info_version and record_version == info_version:
            return not info_path or not record_path or record_path == info_path
        return False

    def change(state: dict[str, Any]) -> None:
        nonlocal changed
        staged = state.get("staged")
        if isinstance(staged, dict) and _matches(staged):
            state.pop("staged", None)
            changed = True
        apply_err = state.get("last_apply_error")
        if isinstance(apply_err, dict) and _matches(apply_err):
            state.pop("last_apply_error", None)
            changed = True

    mutate_update_state(change)
    return changed


def _restore_file_bytes(path: Path, old: Optional[bytes]) -> None:
    try:
        if old is None:
            if path.exists():
                path.unlink()
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(old)
    except OSError:
        pass


def _commit_applied_version(
    version: str,
    *,
    resolved_feedback_ids: Optional[list[Any]] = None,
    release_notes: Optional[str] = None,
    log_phase: str = "apply",
) -> list[str]:
    """切换成功后落 ``installer.json`` 与 ``update-state.json``（失败则回滚配置）。

    两处都只在目录切换 + venv 路径重写成功之后调用；状态写失败时把 installer.json
    恢复原字节，避免再次出现记录版本与安装根 ``core/version.py`` 不一致。
    """
    config_file = config_path()
    try:
        old_config: Optional[bytes] = config_file.read_bytes()
    except OSError:
        old_config = None
    _write_config_version(str(version))
    stamp = _now_utc()

    def change(state: dict[str, Any]) -> None:
        state.pop("staged", None)
        state.pop("predownload", None)
        state.pop("last_apply_error", None)
        prior = state.get("last_result")
        prior_result: dict[str, Any] = prior if isinstance(prior, dict) else {}
        notes = str(release_notes or "")
        if not notes and str(prior_result.get("latest_version") or "") == str(version):
            notes = str(
                prior_result.get("release_notes") or prior_result.get("notes") or ""
            )
        state["last_applied"] = {"version": str(version), "applied_at": stamp}
        # b-672 F1：更新成功后清掉「有新版本」结论，否则角标常亮、关于页一直显示
        # 旧 current_version（重启后的 24h 节流还会挡住自动重查）。
        # b-1219：保留本次应用版本的 release_notes，不再硬编码清空；兜底是旧
        # last_result.latest_version 正指向本次版本时沿用其说明。
        state["last_result"] = {
            "current_version": str(version),
            "latest_version": str(version),
            "update_available": False,
            "notes": notes,
            "release_notes": notes,
            "checked_at": stamp,
        }

    try:
        mutate_update_state(change)
    except Exception:
        _restore_file_bytes(config_file, old_config)
        raise

    # b-712：新版本清单可能带「已解决反馈 id」——切换成功后按 id 自动标。
    # 字段缺失（老包 / 老清单）或标记失败都静默跳过：版本已经切好了，不能因此判失败。
    marked: list[str] = []
    if isinstance(resolved_feedback_ids, list) and resolved_feedback_ids:
        try:
            marked = mark_feedback_resolved(resolved_feedback_ids)["updated"]
        except Exception:  # noqa: BLE001 - 反馈标记失败不阻断更新
            marked = []
    try:
        plist_sync = sync_app_plist_version(str(version))
    except Exception as exc:  # noqa: BLE001 - plist 同步失败不阻断更新
        plist_sync = {"synced": False, "changed": False, "reason": "error", "error": str(exc)}
    append_update_log(
        log_phase,
        "state_committed",
        version=str(version),
        details={"marked_feedback": len(marked), "app_plist": plist_sync},
    )
    return marked


def _apply_update_in_place(
    install: Path,
    staged: Path,
    version: str,
    *,
    emit: Optional[ProgressFn] = None,
    previous_version: Optional[str] = None,
    previous_archive: Optional[str] = None,
    data_dir: Optional[str] = None,
    resolved_feedback_ids: Optional[list[Any]] = None,
    release_notes: Optional[str] = None,
    shortcut_path: Optional[Path] = None,
) -> dict[str, Any]:
    """方案 A 事务应用：迁移旧薄壳布局 → 备份 → 覆写/删除源码集 → 增量依赖 → 提交。

    失败时用备份 + 清单回滚文件并恢复 applied-manifest，抛 ``E_UPDATE_INSTALL``
    （消息含「已回滚」）；回滚本身不完整时抛 ``E_UPDATE_ROLLBACK`` 并保留备份目录。
    运行时（.venv/.python/r_portable/薄壳/uv.exe/uninstaller.exe）不在源码覆写与回滚
    范围内；依赖声明（pyproject.toml，忽略 version 行/无关字段）变化且既有 .venv 存在时才增量 ``uv pip install``。
    更新成功后（b-1140）``ensure_r_packages`` 只检测并补装缺失 R 目标包到既有
    ``r_portable/library``（只增不改；失败只记 warning，不拖垮更新）。
    """
    emit = emit or (lambda _message: None)
    install = Path(install)
    staged = Path(staged)
    if not install.is_dir():
        raise UpdateError(
            "E_UPDATE_NOT_INSTALLED",
            f"安装目录不存在：{install}",
            details={"install_dir": str(install)},
        )
    if not staged.is_dir():
        raise UpdateError(
            "E_UPDATE_STAGED",
            "暂存更新目录不存在",
            hint="重新在设置 → 关于里点「立即更新」",
            details={"staged": str(staged)},
        )
    disk_version = read_version_at(staged)
    if not version or not disk_version or disk_version != version:
        raise UpdateError(
            "E_UPDATE_VERSION_MISMATCH",
            f"暂存目录版本 {disk_version or '缺失'} 与记录 {version or '缺失'} 不一致",
            hint="重新在设置 → 关于里点「立即更新」",
            details={"staged": str(staged), "disk_version": disk_version, "version": version},
        )
    manifest, manifest_path = _verify_staged_manifest(staged)
    files = manifest.get("files") or []
    new_entries = [entry for entry in files if isinstance(entry, dict)]
    new_paths = {str(entry.get("path")) for entry in new_entries}
    emit("检查旧版薄壳布局")
    migration = migrate_legacy_launcher_layout(install, shortcut_path=shortcut_path)
    if migration.get("migrated"):
        emit("已迁移旧版薄壳到根级")
    old_version = read_version_at(install) or previous_version
    delete_paths = sorted(
        rel
        for rel in _previous_source_files(install)
        if rel and rel not in new_paths and not _is_agent_home_path(rel)
    )
    protected_new_entries = [
        entry for entry in new_entries if _is_agent_home_path(str(entry.get("path") or ""))
    ]
    if protected_new_entries:
        emit(
            "跳过发布包里的 Agent 主目录路径（不覆盖安装根用户文件）："
            + ", ".join(sorted(str(entry.get("path")) for entry in protected_new_entries)[:10])
        )
        new_entries = [
            entry for entry in new_entries
            if not _is_agent_home_path(str(entry.get("path") or ""))
        ]
    applied_path = applied_manifest_path(install)
    old_applied_bytes = (
        applied_path.read_bytes() if applied_path.is_file() else None
    )
    backup_dir: Optional[Path] = None
    backup_manifest: Optional[dict[str, Any]] = None
    old_deps_fp = _dependency_declaration(install / "pyproject.toml")
    staged_pyproject = staged / "pyproject.toml"
    new_deps_fp = (
        _dependency_declaration(staged_pyproject) if staged_pyproject.is_file() else None
    )
    try:
        emit("备份受影响的旧文件")
        backup_dir, backup_manifest = _create_backup(
            install,
            new_paths=new_paths,
            delete_paths=delete_paths,
            version_from=old_version,
            version_to=version,
            staged=staged,
        )
        append_update_log(
            "apply",
            "backup_created",
            version=version,
            details={
                "backup_dir": str(backup_dir),
                "files": len(backup_manifest.get("files") or []),
                "delete_count": len(delete_paths),
            },
        )
        emit(f"覆写源码文件（{len(new_entries)} 个）")
        for entry in new_entries:
            rel = str(entry.get("path") or "")
            _copy_file_atomic(staged / rel, install / rel)
        for rel in delete_paths:
            target = install / rel
            try:
                if target.is_file() or target.is_symlink():
                    target.unlink()
            except OSError as exc:
                raise UpdateError(
                    "E_UPDATE_INSTALL",
                    f"删除旧版文件失败：{rel}",
                    details={"path": rel, "error": str(exc)},
                ) from exc
        applied_version = read_version_at(install)
        if applied_version != version:
            raise UpdateError(
                "E_UPDATE_VERSION_MISMATCH",
                f"覆写后安装目录版本 {applied_version or '缺失'} 与目标 {version} 不一致",
                details={"install_dir": str(install), "applied": applied_version},
            )
        append_update_log(
            "apply",
            "files_written",
            version=version,
            details={
                "written": len(new_entries),
                "deleted": len(delete_paths),
                "deleted_paths": delete_paths[:50],
            },
        )
        # b-1220：清安装根源码根 __pycache__（发布 tar 固定 mtime 会让旧 pyc 命中
        # 同字节数的新文件）；跳过 .venv/.python/r_portable/.toxlib-update。
        emit("清理旧字节码缓存")
        pycache_cleared = _clear_install_pycache(install)
        append_update_log(
            "apply",
            "pycache_cleared",
            version=version,
            details={"cleared": pycache_cleared},
        )
        deps_updated = False
        # b-1563：只看依赖声明本身，仅 version 行变化（测试版打包覆盖）不触发重装。
        pyproject_changed = (
            old_deps_fp != new_deps_fp and new_deps_fp is not None
        )
        if pyproject_changed and (install / ".venv").is_dir():
            emit("依赖声明已变化，增量更新虚拟环境")
            _install_dependencies(install)
            deps_updated = True
            append_update_log(
                "deps",
                "installed",
                version=version,
                message="pyproject.toml 依赖声明变化 → 既有 .venv 上增量安装",
            )
        else:
            emit("依赖声明未变，保留现有虚拟环境")
            append_update_log(
                "deps",
                "skipped",
                version=version,
                details={
                    "deps_changed": bool(pyproject_changed),
                    "venv_exists": (install / ".venv").is_dir(),
                },
            )
        _write_json_atomic(applied_path, manifest)
        emit("写回版本记录")
        marked = _commit_applied_version(
            str(version),
            resolved_feedback_ids=resolved_feedback_ids,
            release_notes=release_notes,
        )
    except Exception as exc:  # noqa: BLE001 - 统一回滚文件后按 UpdateError 抛
        emit("应用失败，按备份回滚")
        rollback_errors = _rollback_files(install, backup_dir, backup_manifest)
        try:
            if old_applied_bytes is None:
                if applied_path.exists():
                    applied_path.unlink()
            else:
                applied_path.parent.mkdir(parents=True, exist_ok=True)
                applied_path.write_bytes(old_applied_bytes)
        except OSError:
            rollback_errors.append("applied-manifest.json: 恢复失败")
        if backup_manifest is not None and backup_dir is not None:
            backup_manifest["rolled_back"] = True
            backup_manifest["rollback_errors"] = rollback_errors
            try:
                _write_json_atomic(
                    backup_dir / UPDATE_BACKUP_MANIFEST_NAME, backup_manifest
                )
            except OSError:
                pass
        if rollback_errors:
            append_update_log(
                "rollback",
                "files_restore_failed",
                version=version,
                error=exc,
                details={"errors": rollback_errors, "backup_dir": str(backup_dir)},
            )
            raise UpdateError(
                "E_UPDATE_ROLLBACK",
                f"应用更新失败且回滚不完整：{exc}；未恢复：{'；'.join(rollback_errors[:5])}",
                hint=f"备份保留在 {backup_dir}，可手工恢复",
                details={
                    "error": str(exc),
                    "backup_dir": str(backup_dir),
                    "rollback_errors": rollback_errors,
                    "install_dir": str(install),
                },
            ) from exc
        append_update_log(
            "rollback",
            "files_restored",
            version=version,
            error=exc,
            details={"backup_dir": str(backup_dir)},
        )
        if isinstance(exc, UpdateError):
            message = str(exc)
            if "已回滚" not in message:
                message = f"应用更新失败，已回滚：{message}"
            raise UpdateError(
                str(exc.code or "E_UPDATE_INSTALL"),
                message,
                hint=str(exc.hint or ""),
                details=dict(exc.details or {}),
            ) from exc
        raise UpdateError(
            "E_UPDATE_INSTALL",
            f"应用更新失败，已回滚：{exc}",
            hint="旧版本保持不变；可查看更新日志后重试",
            details={"error": str(exc), "backup_dir": str(backup_dir)},
        ) from exc

    emit("保留上一版 zip 供手动回滚")
    try:
        _save_rollback_zip(
            install,
            old_version,
            previous_archive,
            data_dir,
        )
    except Exception as exc:  # noqa: BLE001 - 回滚包失败不否定已完成更新
        append_update_log(
            "apply", "rollback_zip_failed", version=old_version, error=exc
        )
    emit("清理更新暂存与备份")
    if backup_dir is not None:
        _cleanup_update_artifacts(install, staged, backup_dir)
    removed_legacy = _cleanup_legacy_update_dirs(install)
    if removed_legacy:
        append_update_log(
            "apply",
            "legacy_dirs_removed",
            version=version,
            details={"paths": removed_legacy},
        )
    emit("检查 R 目标包（缺失时补装，不重建 r_portable）")
    try:
        r_packages = ensure_r_packages(install, data_dir)
    except Exception as exc:  # noqa: BLE001 - 补包失败不能拖垮已完成的更新
        r_packages = {
            "checked": False,
            "rscript": None,
            "library": None,
            "missing": [],
            "installed": [],
            "packages": {},
            "warnings": [f"R 包补装异常：{exc}"],
        }
    if r_packages.get("checked"):
        append_update_log(
            "apply",
            "r_packages",
            version=version,
            details={
                "missing": r_packages.get("missing") or [],
                "installed": r_packages.get("installed") or [],
                "warnings": r_packages.get("warnings") or [],
                "packages": r_packages.get("packages") or {},
            },
        )
    # b-1216：更新提交后同步 skill 共享源（含项目级复制回退副本）；失败只 warning。
    skill_sync = _sync_skill_after_update(
        install, data_dir, str(version), emit=emit
    )
    append_update_log(
        "apply",
        "skill_sync",
        version=version,
        details={
            "changed": bool(skill_sync.get("changed")),
            "shared_changed": bool(skill_sync.get("shared_changed")),
            "backup_path": skill_sync.get("backup_path"),
            "skipped": skill_sync.get("skipped"),
            "warnings": skill_sync.get("warnings") or [],
            "project_copies": skill_sync.get("project_copies") or [],
        },
    )
    # b-1220：更新提交后刷新用户 CLI shim（POSIX 软链 / Windows toxlib.cmd + PATH）；
    # 失败只 warning，不拖垮已完成的更新。
    cli_shim = _refresh_cli_shim(install)
    append_update_log(
        "apply",
        "cli_shim",
        version=version,
        details={
            "action": cli_shim.get("action"),
            "changed": bool(cli_shim.get("changed")),
            "shim": cli_shim.get("shim"),
            "warnings": cli_shim.get("warnings") or [],
        },
    )
    # b-1700 F1（P6）：已装 Toxlib.app 若是旧薄壳 / 缺 toxlib-py 软链，更新后自动重建
    # （无 swiftc 或重建失败只降级 + warning，不拖垮已完成的更新）。
    app_launcher = ensure_app_launcher_synced(
        install_dir=str(install), version=str(version)
    )
    append_update_log(
        "apply",
        "app_launcher",
        version=version,
        details={
            "action": app_launcher.get("action"),
            "reason": app_launcher.get("reason"),
            "rebuilt": bool(app_launcher.get("rebuilt")),
            "warnings": app_launcher.get("warnings") or [],
        },
    )
    append_update_log(
        "apply",
        "applied",
        version=version,
        details={
            "install_dir": str(install),
            "backup_dir": str(backup_dir) if backup_dir else "",
            "deps_updated": bool(deps_updated),
            "r_packages_installed": r_packages.get("installed") or [],
            "r_package_warnings": r_packages.get("warnings") or [],
            "skill_sync_changed": bool(skill_sync.get("changed")),
            "skill_sync_warnings": skill_sync.get("warnings") or [],
            "pycache_cleared": pycache_cleared,
            "cli_shim": cli_shim.get("action"),
            "app_launcher": app_launcher.get("action"),
            "manifest": str(manifest_path) if manifest_path else "",
        },
    )
    return {
        "updated": True,
        "version": str(version),
        "backup_dir": str(backup_dir) if backup_dir else "",
        "pending_apply": False,
        "resolved_feedback_ids": marked,
        "deps_updated": deps_updated,
        "migrated_layout": bool(migration.get("migrated")),
        "r_packages": r_packages,
        "skill_sync": skill_sync,
        "pycache_cleared": pycache_cleared,
        "cli_shim": cli_shim,
        "app_launcher": app_launcher,
    }


def finalize_applied_update(config: dict[str, Any]) -> dict[str, Any]:
    """Windows helper 完成等待后调用（跑在临时目录里的新版本更新器代码）。

    校验暂存目录版本 → 方案 A 就地覆写（备份/回滚/增量依赖/提交/清理）→
    校验安装根版本 → 拉起新版本。
    """
    install = Path(str(config.get("install_dir") or ""))
    staged_path = Path(str(config.get("staged_path") or ""))
    latest = str(config.get("staged_version") or "")
    if not install.is_dir():
        raise UpdateError(
            "E_UPDATE_INSTALL", f"安装目录不存在：{install}", details={"install_dir": str(install)}
        )
    if not staged_path.is_dir():
        # b-1177：1.3.0 旧 Windows helper 采用 swap 协议——先把 staged 目录换进安装根
        # 再调用本函数；此时 staged_path 已不存在而安装根版本已是 latest。仅在安装根
        # 版本确实等于 latest 时按「已换入」提交；否则仍是真缺失，保持原报错。
        installed_now = read_version_at(install)
        if latest and installed_now == latest:
            append_update_log(
                "finalize",
                "legacy_swap_accepted",
                version=latest,
                details={
                    "install_dir": str(install),
                    "staged_path": str(staged_path),
                    "installed_version": installed_now,
                },
            )
            _relocate_venv(install / ".venv", staged_path, install)
            resolved_ids = config.get("resolved_feedback_ids")
            if not isinstance(resolved_ids, list):
                staged_state = load_update_state().get("staged")
                resolved_ids = (
                    staged_state.get("resolved_feedback_ids")
                    if isinstance(staged_state, dict)
                    else None
                )
            notes = config.get("release_notes")
            if not isinstance(notes, str):
                staged_state = load_update_state().get("staged")
                notes = (
                    str(staged_state.get("release_notes") or "")
                    if isinstance(staged_state, dict)
                    else ""
                )
            marked = _commit_applied_version(
                str(latest),
                resolved_feedback_ids=resolved_ids,
                release_notes=notes,
                log_phase="finalize",
            )
            try:
                _save_rollback_zip(
                    install,
                    str(config.get("current_version") or "") or None,
                    str(config.get("previous_archive") or ""),
                    str(config.get("data_dir") or "") or None,
                )
            except Exception as exc:  # noqa: BLE001 - 回滚包失败不否定已完成更新
                append_update_log(
                    "finalize",
                    "rollback_zip_failed",
                    version=config.get("current_version"),
                    error=exc,
                )
            removed_legacy = _cleanup_legacy_update_dirs(install)
            if removed_legacy:
                append_update_log(
                    "finalize",
                    "legacy_dirs_removed",
                    version=latest,
                    details={"paths": removed_legacy},
                )
            try:
                r_packages = ensure_r_packages(
                    install, str(config.get("data_dir") or "") or None
                )
            except Exception as exc:  # noqa: BLE001 - 补包失败不能拖垮已完成的更新
                r_packages = {"checked": False, "warnings": [f"R 包补装异常：{exc}"]}
            # b-1220：legacy_swap 分支同样清安装根 __pycache__ 并刷新 CLI shim。
            legacy_pycache_cleared = _clear_install_pycache(install)
            append_update_log(
                "finalize",
                "pycache_cleared",
                version=latest,
                details={"cleared": legacy_pycache_cleared},
            )
            legacy_cli_shim = _refresh_cli_shim(install)
            append_update_log(
                "finalize",
                "cli_shim",
                version=latest,
                details={
                    "action": legacy_cli_shim.get("action"),
                    "changed": bool(legacy_cli_shim.get("changed")),
                    "warnings": legacy_cli_shim.get("warnings") or [],
                },
            )
            # b-1216：legacy_swap 分支同样刷新 skill 共享源（失败只 warning）。
            skill_sync = _sync_skill_after_update(
                install, str(config.get("data_dir") or "") or None, str(latest)
            )
            append_update_log(
                "finalize",
                "skill_sync",
                version=latest,
                details={
                    "changed": bool(skill_sync.get("changed")),
                    "shared_changed": bool(skill_sync.get("shared_changed")),
                    "backup_path": skill_sync.get("backup_path"),
                    "skipped": skill_sync.get("skipped"),
                    "warnings": skill_sync.get("warnings") or [],
                    "project_copies": skill_sync.get("project_copies") or [],
                },
            )
            append_update_log("finalize", "applied", version=str(latest))
            _launch_process(
                config.get("launch_command"),
                config.get("launch_cwd") or str(install),
                phase="launch",
                version=str(latest),
            )
            return {
                "updated": True,
                "version": str(latest),
                "legacy_swap": True,
                "backup_dir": None,
                "pending_apply": False,
                "resolved_feedback_ids": marked,
                "deps_updated": False,
                "r_packages": r_packages,
                "skill_sync": skill_sync,
                "pycache_cleared": legacy_pycache_cleared,
                "cli_shim": legacy_cli_shim,
            }
        raise UpdateError(
            "E_UPDATE_STAGED",
            "暂存更新目录不存在",
            hint="重新在设置 → 关于里点「立即更新」",
            details={"staged": str(staged_path)},
        )
    staged_disk = read_version_at(staged_path)
    if not staged_disk or (latest and staged_disk != latest):
        raise UpdateError(
            "E_UPDATE_VERSION_MISMATCH",
            f"暂存目录版本 {staged_disk or '缺失'} 与记录 {latest} 不一致",
            details={"staged": str(staged_path), "disk_version": staged_disk, "staged_version": latest},
        )
    append_update_log(
        "finalize",
        "start",
        version=latest or staged_disk,
        details={"install_dir": str(install), "staged_path": str(staged_path)},
    )
    resolved_ids = config.get("resolved_feedback_ids")
    if not isinstance(resolved_ids, list):
        staged_state = load_update_state().get("staged")
        resolved_ids = (
            staged_state.get("resolved_feedback_ids")
            if isinstance(staged_state, dict)
            else None
        )
    release_notes = config.get("release_notes")
    if not isinstance(release_notes, str):
        staged_state = load_update_state().get("staged")
        release_notes = (
            str(staged_state.get("release_notes") or "")
            if isinstance(staged_state, dict)
            else ""
        )
    outcome = _apply_update_in_place(
        install,
        staged_path,
        str(latest or staged_disk),
        previous_version=str(config.get("current_version") or "") or None,
        previous_archive=str(config.get("previous_archive") or "") or None,
        data_dir=str(config.get("data_dir") or "") or None,
        resolved_feedback_ids=resolved_ids,
        release_notes=release_notes,
    )
    installed = read_version_at(install)
    if not installed or (latest and installed != latest):
        raise UpdateError(
            "E_UPDATE_VERSION_MISMATCH",
            f"安装目录版本 {installed or '缺失'} 与暂存版本 {latest} 不一致",
            details={"install_dir": str(install), "installed_version": installed, "staged_version": latest},
        )
    append_update_log("finalize", "applied", version=installed)
    _launch_process(
        config.get("launch_command"),
        config.get("launch_cwd") or str(install),
        phase="launch",
        version=str(installed),
    )
    return {
        "updated": True,
        "version": str(installed),
        "legacy_swap": False,
        "backup_dir": outcome.get("backup_dir"),
        "pending_apply": False,
        "resolved_feedback_ids": outcome.get("resolved_feedback_ids", []),
        "deps_updated": outcome.get("deps_updated", False),
        "r_packages": outcome.get("r_packages", {}),
        "skill_sync": outcome.get("skill_sync", {}),
        "pycache_cleared": outcome.get("pycache_cleared", 0),
        "cli_shim": outcome.get("cli_shim", {}),
    }


_WINDOWS_HELPER_PS1 = r'''param(
    [Parameter(Mandatory = $true)][string]$ConfigPath
)

$ErrorActionPreference = 'Stop'
$script:LogPath = ''
$script:LogMaxBytes = 2097152
$script:BundleDir = ''
$script:LockPath = ''
$script:Version = ''
$script:Config = $null

function Write-UpdateLog {
    param(
        [string]$Phase,
        [string]$Event,
        [string]$Message = '',
        [string]$ErrorType = '',
        [string]$Traceback = ''
    )
    try {
        $entry = [ordered]@{
            time = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
            phase = $Phase
            event = $Event
            version = $script:Version
            pid = $PID
        }
        if ($Message) { $entry.message = $Message }
        if ($ErrorType) { $entry.error_type = $ErrorType }
        if ($Traceback) { $entry.traceback = $Traceback }
        if ($script:LogPath) {
            $line = ($entry | ConvertTo-Json -Compress -Depth 6) + "`n"
            $lineBytes = (New-Object System.Text.UTF8Encoding($false)).GetByteCount($line)
            try {
                if (Test-Path -LiteralPath $script:LogPath -PathType Leaf) {
                    $item = Get-Item -LiteralPath $script:LogPath -ErrorAction Stop
                    if (($item.Length + $lineBytes) -gt $script:LogMaxBytes) {
                        for ($index = 2; $index -gt 1; $index--) {
                            $src = $script:LogPath + '.' + ($index - 1)
                            $dst = $script:LogPath + '.' + $index
                            if (Test-Path -LiteralPath $src) {
                                Move-Item -LiteralPath $src -Destination $dst -Force -ErrorAction SilentlyContinue
                            }
                        }
                        Move-Item -LiteralPath $script:LogPath -Destination ($script:LogPath + '.1') -Force -ErrorAction SilentlyContinue
                    }
                }
            } catch { }
            [System.IO.File]::AppendAllText(
                $script:LogPath,
                $line,
                (New-Object System.Text.UTF8Encoding($false))
            )
        }
    } catch { }
}

function Move-DirectoryWithRetry {
    param(
        [string]$Source,
        [string]$Destination,
        [int]$TimeoutSeconds = 60
    )
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    $delay = 200
    while ($true) {
        try {
            [System.IO.Directory]::Move($Source, $Destination)
            return
        } catch {
            if ((Get-Date) -ge $deadline) { throw }
            Start-Sleep -Milliseconds $delay
            if ($delay -lt 2000) { $delay = $delay * 2 }
        }
    }
}

function Remove-PathWithRetry {
    param(
        [string]$Target,
        [int]$TimeoutSeconds = 60
    )
    if (-not (Test-Path -LiteralPath $Target)) { return }
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    $delay = 200
    while ($true) {
        try {
            Remove-Item -LiteralPath $Target -Recurse -Force -ErrorAction Stop
            return
        } catch {
            if ((Get-Date) -ge $deadline) { throw }
            Start-Sleep -Milliseconds $delay
            if ($delay -lt 2000) { $delay = $delay * 2 }
        }
    }
}

function Get-InstallPython {
    param([string]$Root)
    # b-1082：优先 .venv（已装 matplotlib 等分析依赖），裸 .python 只作兜底。
    $candidates = @(
        (Join-Path $Root '.venv\Scripts\python.exe'),
        (Join-Path $Root '.python\python.exe')
    )
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate -PathType Leaf) { return $candidate }
    }
    return $null
}

function Get-DirectoryVersion {
    param([string]$Root)
    $versionFile = Join-Path $Root 'core\version.py'
    if (-not (Test-Path -LiteralPath $versionFile -PathType Leaf)) { return '' }
    try {
        $text = [System.IO.File]::ReadAllText($versionFile, [System.Text.Encoding]::UTF8)
        if ($text -match 'TOOL_VERSION_NUMBER\s*=\s*["'']([^"'']+)["'']') {
            return [string]$Matches[1]
        }
    } catch { }
    return ''
}

function Remove-HelperLock {
    if ($script:LockPath) {
        try {
            if (Test-Path -LiteralPath $script:LockPath -PathType Leaf) {
                Remove-Item -LiteralPath $script:LockPath -Force -ErrorAction SilentlyContinue
            }
        } catch { }
    }
}

function Cleanup-HelperBundle {
    if ($script:BundleDir) {
        try {
            Remove-PathWithRetry -Target $script:BundleDir -TimeoutSeconds 15
        } catch { }
    }
}

function Invoke-Finalizer {
    param(
        [string]$Mode,
        [string]$Root,
        [string]$ResultPath
    )
    $candidates = @()
    if ($script:Config.python_exe_override) {
        $overridePath = [string]$script:Config.python_exe_override
        if (Test-Path -LiteralPath $overridePath -PathType Leaf) {
            $candidates += $overridePath
        }
    }
    foreach ($relative in @('.venv\Scripts\python.exe', '.python\python.exe')) {
        $candidatePath = Join-Path $Root $relative
        if ((Test-Path -LiteralPath $candidatePath -PathType Leaf) -and ($candidates -notcontains $candidatePath)) {
            $candidates += $candidatePath
        }
    }
    if ($candidates.Count -eq 0) {
        Write-UpdateLog 'finalize' 'python_missing' ("root=" + $Root)
        return -1
    }
    $lastCode = 1
    foreach ($python in $candidates) {
        $argsList = @('-I', [string]$script:Config.finalize_script, $Mode, $ConfigPath)
        if ($ResultPath) { $argsList += $ResultPath }
        $previous = $ErrorActionPreference
        $code = 1
        try {
            $ErrorActionPreference = 'Continue'
            & $python @argsList 2>&1 | Out-Null
            $code = $LASTEXITCODE
        } catch {
            Write-UpdateLog 'finalize' 'python_error' $_.Exception.Message $_.Exception.GetType().FullName $_.Exception.ToString()
            $code = 1
        } finally {
            $ErrorActionPreference = $previous
        }
        if ($code -eq 0) { return 0 }
        $lastCode = $code
        if (($Mode -eq 'apply') -and (Test-Path -LiteralPath ([string]$script:Config.result_path) -PathType Leaf)) {
            return $code
        }
        Write-UpdateLog 'finalize' 'python_failed' ("python=" + $python + ";code=" + $code)
    }
    return $lastCode
}

try {
    $rawConfig = [System.IO.File]::ReadAllText($ConfigPath, [System.Text.Encoding]::UTF8)
    $script:Config = $rawConfig | ConvertFrom-Json
} catch {
    exit 2
}

$script:LogPath = [string]$script:Config.log_path
if ($script:Config.log_max_bytes) { $script:LogMaxBytes = [int]$script:Config.log_max_bytes }
$script:BundleDir = [string]$script:Config.bundle_dir
$script:LockPath = [string]$script:Config.lock_path
$script:Version = [string]$script:Config.staged_version
$install = [string]$script:Config.install_dir
$staged = [string]$script:Config.staged_path
$versions = [string]$script:Config.versions_dir
$backup = [string]$script:Config.backup_dir
$failed = [string]$script:Config.failed_dir
$resultPath = [string]$script:Config.result_path
$oldPid = 0
if ($script:Config.pid) { $oldPid = [int]$script:Config.pid }

Write-UpdateLog 'helper' 'start' ("config=" + $ConfigPath)

$installedVersion = Get-DirectoryVersion -Root $install
if ((-not (Test-Path -LiteralPath $staged)) -and ($installedVersion -eq $script:Version)) {
    Write-UpdateLog 'helper' 'already_applied' ("install=" + $install + ";version=" + $installedVersion)
    Remove-HelperLock
    Cleanup-HelperBundle
    exit 0
}

if ($oldPid -gt 0) {
    $timeout = 120
    if ($script:Config.wait_timeout_seconds) {
        $timeout = [int]$script:Config.wait_timeout_seconds
    }
    $deadline = (Get-Date).AddSeconds($timeout)
    Write-UpdateLog 'helper' 'wait_pid' ("pid=" + $oldPid)
    while ($true) {
        $proc = Get-Process -Id $oldPid -ErrorAction SilentlyContinue
        if (-not $proc) { break }
        if ((Get-Date) -ge $deadline) {
            Write-UpdateLog 'helper' 'failed' 'timeout waiting for old process' 'TimeoutError'
            Remove-HelperLock
            Cleanup-HelperBundle
            exit 3
        }
        Start-Sleep -Milliseconds 200
    }
    Start-Sleep -Milliseconds 400
}

try {
    Write-UpdateLog 'apply' 'start' ("install=" + $install + ";staged=" + $staged)
    $code = Invoke-Finalizer -Mode 'apply' -Root $install -ResultPath ''
    Write-UpdateLog 'finalize' 'exit' ("code=" + $code)
    if ($code -ne 0) {
        $detailMessage = "apply failed with exit code " + $code
        $detailType = 'FinalizeError'
        $detailTraceback = ''
        if (Test-Path -LiteralPath $resultPath -PathType Leaf) {
            try {
                $detail = [System.IO.File]::ReadAllText($resultPath, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
                if ($detail.message) { $detailMessage = [string]$detail.message }
                if ($detail.error_type) { $detailType = [string]$detail.error_type }
                if ($detail.traceback) { $detailTraceback = [string]$detail.traceback }
            } catch { }
        }
        Write-UpdateLog 'apply' 'failed' $detailMessage $detailType $detailTraceback
        throw ("apply failed with exit code " + $code + ": " + $detailMessage)
    }
    Write-UpdateLog 'helper' 'done' 'update applied'
    Remove-HelperLock
    Cleanup-HelperBundle
    exit 0
} catch {
    $err = $_
    $errorMessage = $err.Exception.Message
    $errorType = $err.Exception.GetType().FullName
    $errorTraceback = $err.Exception.ToString()
    Write-UpdateLog 'apply' 'failed' $errorMessage $errorType $errorTraceback
}

if (-not (Test-Path -LiteralPath $resultPath)) {
    try {
        $failureRecord = [ordered]@{
            ok = $false
            error_type = $errorType
            message = $errorMessage
            traceback = $errorTraceback
            version = $script:Version
            staged_path = $staged
        }
        [System.IO.File]::WriteAllText(
            $resultPath,
            ($failureRecord | ConvertTo-Json -Depth 8),
            (New-Object System.Text.UTF8Encoding($false))
        )
    } catch {
        Write-UpdateLog 'helper' 'result_write_failed' $_.Exception.Message $_.Exception.GetType().FullName $_.Exception.ToString()
    }
}

$failureCode = Invoke-Finalizer -Mode 'failure' -Root $install -ResultPath $resultPath
Write-UpdateLog 'helper' 'failure_recorded' ("code=" + $failureCode)
Remove-HelperLock
Cleanup-HelperBundle
exit 1
'''


_FINALIZE_PY = r'''import json
import sys
import traceback
from pathlib import Path


def _write_result(path, payload):
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def main():
    if len(sys.argv) < 3:
        return 2
    mode = sys.argv[1]
    config_path = Path(sys.argv[2])
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except Exception:
        return 2
    result_path = Path(str(config.get("result_path") or ""))
    install = Path(str(config.get("install_dir") or ""))
    staged = Path(str(config.get("staged_path") or ""))
    # b-1120 方案 A：应用逻辑来自**新版本**暂存目录（旧安装根此刻仍是旧代码）；
    # 暂存缺失（失败重试场景）才回退到安装根。
    code_root = staged if staged.is_dir() else install
    sys.path.insert(0, str(code_root))
    try:
        from adapters import updater
    except Exception as exc:
        _write_result(
            result_path,
            {
                "ok": False,
                "error_type": type(exc).__name__,
                "message": "导入更新器失败：" + str(exc),
                "traceback": traceback.format_exc(),
                "version": config.get("staged_version"),
                "staged_path": config.get("staged_path"),
            },
        )
        return 1
    try:
        if config.get("state_home") and hasattr(updater, "set_state_home_override"):
            updater.set_state_home_override(config.get("state_home"))
    except Exception:
        pass
    if mode == "apply":
        try:
            outcome = updater.finalize_applied_update(config)
        except BaseException as exc:
            tb = traceback.format_exc()
            try:
                updater.append_update_log(
                    "finalize",
                    "failed",
                    version=config.get("staged_version"),
                    error=type(exc).__name__,
                    message=str(exc),
                    traceback_text=tb,
                )
            except Exception:
                pass
            _write_result(
                result_path,
                {
                    "ok": False,
                    "error_type": type(exc).__name__,
                    "message": str(exc),
                    "traceback": tb,
                    "version": config.get("staged_version"),
                    "staged_path": config.get("staged_path"),
                },
            )
            return 1
        _write_result(
            result_path,
            {
                "ok": True,
                "version": config.get("staged_version"),
                "staged_path": config.get("staged_path"),
                "result": outcome,
            },
        )
        return 0
    if mode == "failure":
        source = Path(sys.argv[3]) if len(sys.argv) > 3 else result_path
        try:
            payload = json.loads(source.read_text(encoding="utf-8"))
        except Exception:
            payload = {
                "error_type": "HelperError",
                "message": "更新切换失败且没有错误详情",
                "traceback": "",
                "version": config.get("staged_version"),
                "staged_path": config.get("staged_path"),
            }
        try:
            updater.record_apply_failure_from_result(config, payload)
        except Exception as exc:
            try:
                updater.append_update_log(
                    "failure",
                    "record_failed",
                    version=config.get("staged_version"),
                    error=exc,
                )
            except Exception:
                pass
            return 1
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
'''


def _find_powershell() -> Optional[str]:
    system_root = os.environ.get("SystemRoot") or os.environ.get("WINDIR") or r"C:\Windows"
    candidates = [
        Path(system_root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe",
        Path(system_root) / "Sysnative" / "WindowsPowerShell" / "v1.0" / "powershell.exe",
    ]
    for name in ("powershell.exe", "pwsh.exe", "pwsh"):
        found = shutil.which(name)
        if found:
            candidates.append(Path(found))
    for candidate in candidates:
        try:
            if candidate.is_file():
                return str(candidate)
        except OSError:
            continue
    return None


def _helper_lock_path() -> Path:
    return state_home_dir() / UPDATE_HELPER_LOCK_NAME


def _pid_alive(pid: int) -> bool:
    """进程是否仍在运行（b-1082：释放陈旧 helper 锁用）。"""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            kernel32 = ctypes.windll.kernel32
            kernel32.OpenProcess.restype = wintypes.HANDLE
            kernel32.OpenProcess.argtypes = [
                wintypes.DWORD,
                wintypes.BOOL,
                wintypes.DWORD,
            ]
            kernel32.GetExitCodeProcess.argtypes = [
                wintypes.HANDLE,
                ctypes.POINTER(wintypes.DWORD),
            ]
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            handle = kernel32.OpenProcess(0x1000, False, pid)
            if not handle:
                return False
            try:
                code = wintypes.DWORD()
                if kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                    return code.value == 259  # STILL_ACTIVE
                return False
            finally:
                kernel32.CloseHandle(handle)
        except Exception:  # noqa: BLE001 - 查不到按不存活处理，交给时间宽限
            return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _helper_lock_is_stale(lock_path: Path) -> bool:
    try:
        stat = lock_path.stat()
    except OSError:
        return True
    age = time.time() - stat.st_mtime
    if age > UPDATE_HELPER_LOCK_STALE_SECONDS:
        return True
    try:
        data = json.loads(lock_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return age > 2.0
    if not isinstance(data, dict):
        return age > 2.0
    pid = data.get("helper_pid") or data.get("spawn_pid")
    if not pid:
        return age > 2.0
    if _pid_alive(int(pid)):
        return False
    return age > 2.0


def _acquire_helper_lock(lock_path: Path) -> None:
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"spawn_pid": os.getpid(), "time": _now_utc()}
    for attempt in range(2):
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            if attempt == 0 and _helper_lock_is_stale(lock_path):
                try:
                    lock_path.unlink()
                except OSError:
                    pass
                continue
            raise UpdateError(
                "E_UPDATE_HELPER_BUSY",
                "已有更新切换 helper 正在运行，拒绝重复启动",
                hint=f"等待当前更新完成；如确认卡死可删除锁文件 {lock_path}",
                details={"lock_path": str(lock_path)},
            ) from None
        try:
            os.write(fd, json.dumps(payload, ensure_ascii=False).encode("utf-8"))
        finally:
            os.close(fd)
        return


def _update_helper_lock(lock_path: Path, payload: dict[str, Any]) -> None:
    try:
        lock_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def _release_helper_lock(lock_path: Path) -> None:
    try:
        lock_path.unlink()
    except OSError:
        pass


def _write_helper_bundle(
    install: Path,
    staged: dict[str, Any],
    current_version: str,
    *,
    launch_command: Optional[list[str]],
    launch_cwd: Optional[str],
    old_pid: Optional[int],
    python_exe: Optional[str] = None,
    lock_path: Optional[Path] = None,
    data_dir: Optional[str] = None,
) -> tuple[Path, Path, Path]:
    """在安装目录之外写 helper 脚本 / finalize 脚本 / 配置，返回 (config, script, bundle)。"""
    install_resolved = install.resolve()
    temp_root = Path(tempfile.gettempdir())
    try:
        temp_root.resolve().relative_to(install_resolved)
        raise UpdateError(
            "E_UPDATE_HELPER",
            "临时目录位于安装目录内，无法放置外部更新 helper",
            hint="把 TEMP/TMP 指到安装目录之外",
            details={"temp_dir": str(temp_root), "install_dir": str(install_resolved)},
        )
    except ValueError:
        pass
    bundle = Path(tempfile.mkdtemp(prefix=UPDATE_HELPER_PREFIX, dir=str(temp_root)))
    try:
        bundle.resolve().relative_to(install_resolved)
        raise UpdateError(
            "E_UPDATE_HELPER",
            "更新 helper 临时目录落在安装目录内，拒绝继续",
            details={"bundle": str(bundle), "install_dir": str(install_resolved)},
        )
    except ValueError:
        pass

    staged_path = Path(str(staged.get("path") or ""))
    staged_version = str(staged.get("version") or "")
    ps1_path = bundle / "apply_update.ps1"
    finalize_path = bundle / "finalize_update.py"
    config_path = bundle / "config.json"
    result_path = bundle / "result.json"
    resolved_ids = staged.get("resolved_feedback_ids")
    if not isinstance(resolved_ids, list):
        resolved_ids = []
    config = {
        "install_dir": str(install),
        "staged_path": str(staged_path),
        "staged_version": staged_version,
        "current_version": current_version,
        "update_dir": str(update_root_dir(install)),
        "staging_root": str(staging_root(install)),
        "backup_root": str(backup_root(install)),
        "rollback_dir": str(rollback_root(install)),
        "previous_archive": str(staged.get("previous_archive") or ""),
        "data_dir": str(data_dir or ""),
        "pid": int(old_pid) if old_pid else 0,
        "wait_timeout_seconds": 120,
        "log_path": str(update_log_path()),
        "log_max_bytes": int(UPDATE_LOG_MAX_BYTES),
        "bundle_dir": str(bundle),
        "lock_path": str(lock_path or _helper_lock_path()),
        "state_home": str(state_home_dir()),
        "finalize_script": str(finalize_path),
        "result_path": str(result_path),
        "launch_command": [str(item) for item in (launch_command or [])],
        "launch_cwd": str(launch_cwd) if launch_cwd else str(install),
        "python_exe_override": str(python_exe) if python_exe else "",
        "resolved_feedback_ids": resolved_ids,
        "release_notes": str(staged.get("release_notes") or ""),
    }
    try:
        ps1_path.write_text(_WINDOWS_HELPER_PS1, encoding="utf-8-sig")
        finalize_path.write_text(_FINALIZE_PY, encoding="utf-8")
        config_path.write_text(
            json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    except Exception:
        shutil.rmtree(bundle, ignore_errors=True)
        raise
    return config_path, ps1_path, bundle


def spawn_windows_apply_helper(
    *,
    install_dir: Optional[str] = None,
    staged: Optional[dict[str, Any]] = None,
    launch_command: Optional[list[str]] = None,
    launch_cwd: Optional[str] = None,
    old_pid: Optional[int] = None,
    python_exe: Optional[str] = None,
    wait: bool = False,
) -> dict[str, Any]:
    """在安装目录外启动 PowerShell helper：等旧 PID 退出 → 由新版本代码就地覆写。

    运行中进程绝不自己改安装根源码文件。``wait=True`` 仅用于测试（等待 helper 退出），
    生产路径立即返回，由 helper 独立完成迁移/备份/覆写/回滚并拉起新版本。
    """
    if os.name != "nt":
        raise UpdateError(
            "E_UPDATE_HELPER", "外部更新 helper 仅在 Windows 上使用"
        )
    config = load_config()
    install = resolve_install_dir(install_dir)
    if install is None or not install.is_dir():
        raise UpdateError(
            "E_UPDATE_NOT_INSTALLED",
            "找不到 toxlib 安装目录，无法启动更新切换 helper",
            hint="设置 TOXLIB_HOME / TOXLIB_INSTALL_DIR 指向安装根，或重新运行安装器",
        )
    if staged is None:
        staged = inspect_staged_update(str(install)).get("staged") or {}
    if not isinstance(staged, dict) or not staged:
        raise UpdateError(
            "E_UPDATE_STAGED",
            "没有可应用的暂存更新",
            hint="先在设置 → 关于里点「立即更新」",
        )
    staged_path = Path(str(staged.get("path") or ""))
    staged_version = str(staged.get("version") or "")
    if not staged_version or not staged_path.is_dir():
        raise UpdateError(
            "E_UPDATE_STAGED",
            "暂存更新目录不存在或缺少版本号",
            details={"staged": staged},
        )
    staged_disk_version = read_version_at(staged_path)
    if not staged_disk_version or staged_disk_version != staged_version:
        raise UpdateError(
            "E_UPDATE_STAGED",
            f"暂存目录版本 {staged_disk_version or '缺失'} 与记录 {staged_version} 不一致",
            hint="重新在设置 → 关于里点「立即更新」",
            details={"staged": staged, "disk_version": staged_disk_version},
        )
    powershell = _find_powershell()
    if not powershell:
        raise UpdateError(
            "E_UPDATE_HELPER",
            "找不到 PowerShell，无法启动外部更新切换 helper",
            hint="确认系统自带 Windows PowerShell 可用",
        )
    lock_path = _helper_lock_path()
    _acquire_helper_lock(lock_path)
    bundle: Optional[Path] = None
    launched = False
    try:
        current_version = read_version_at(install) or str(config.get("version") or "unknown")
        config_path, script_path, bundle = _write_helper_bundle(
            install,
            staged,
            current_version,
            launch_command=launch_command,
            launch_cwd=launch_cwd,
            old_pid=old_pid,
            python_exe=python_exe,
            lock_path=lock_path,
            data_dir=str(config.get("data_dir") or "") or None,
        )
        append_update_log(
            "helper",
            "spawn",
            version=staged_version,
            details={
                "install_dir": str(install),
                "staged_path": str(staged_path),
                "old_pid": int(old_pid) if old_pid else 0,
                "helper": str(script_path),
            },
        )
        command = [
            powershell,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-WindowStyle",
            "Hidden",
            "-File",
            str(script_path),
            str(config_path),
        ]
        creationflags = (
            getattr(subprocess, "CREATE_NO_WINDOW", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        )
        try:
            proc = subprocess.Popen(
                command,
                cwd=str(Path(tempfile.gettempdir())),
                env=_sanitize_child_env(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                creationflags=creationflags,
            )
        except Exception as exc:
            append_update_log(
                "helper",
                "spawn_failed",
                version=staged_version,
                error=exc,
                details={"helper": str(script_path)},
            )
            raise UpdateError(
                "E_UPDATE_HELPER",
                f"启动外部更新切换 helper 失败：{exc}",
                hint=f"确认临时目录可写并查看更新日志 {update_log_path()}",
                details={"error": str(exc), "helper": str(script_path)},
            ) from exc
        launched = True
        _update_helper_lock(
            lock_path,
            {
                "spawn_pid": os.getpid(),
                "helper_pid": proc.pid,
                "version": staged_version,
                "time": _now_utc(),
            },
        )
        if wait:
            try:
                proc.wait(timeout=120)
            except subprocess.TimeoutExpired:
                pass
        append_update_log(
            "helper",
            "spawned",
            version=staged_version,
            message=f"pid={proc.pid}",
            details={"helper": str(script_path), "config": str(config_path)},
        )
        return {
            "spawned": True,
            "pid": proc.pid,
            "version": staged_version,
            "helper": str(script_path),
            "config": str(config_path),
            "bundle": str(bundle),
            "lock": str(lock_path),
            "result": str(Path(config_path).with_name("result.json")),
            "log": str(update_log_path()),
        }
    except Exception:
        if not launched:
            _release_helper_lock(lock_path)
            if bundle is not None:
                shutil.rmtree(bundle, ignore_errors=True)
        raise


def _apply_staged_inner(
    *,
    install_dir: Optional[str],
    staged: Optional[dict[str, Any]],
    stage: Optional[ProgressFn],
) -> dict[str, Any]:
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
    outcome = _apply_update_in_place(
        install,
        target,
        str(latest),
        emit=emit,
        previous_version=(
            str(staged.get("previous_version") or "") or read_version_at(install)
        ),
        previous_archive=str(staged.get("previous_archive") or "") or None,
        data_dir=str(config.get("data_dir") or "") or None,
        resolved_feedback_ids=(
            staged.get("resolved_feedback_ids")
            if isinstance(staged, dict)
            else None
        ),
        release_notes=(
            staged.get("release_notes")
            if isinstance(staged, dict)
            else None
        ),
    )
    return {
        "updated": True,
        "version": str(latest),
        "backup_dir": outcome.get("backup_dir", ""),
        "pending_apply": False,
        "resolved_feedback_ids": outcome.get("resolved_feedback_ids", []),
        "deps_updated": outcome.get("deps_updated", False),
        "r_packages": outcome.get("r_packages", {}),
        "skill_sync": outcome.get("skill_sync", {}),
        "pycache_cleared": outcome.get("pycache_cleared", 0),
        "cli_shim": outcome.get("cli_shim", {}),
    }


def apply_staged(
    *,
    install_dir: Optional[str] = None,
    staged: Optional[dict[str, Any]] = None,
    stage: Optional[ProgressFn] = None,
) -> dict[str, Any]:
    """进程退出后调用：把安装根内暂存的新版本源码就地覆写到安装根（b-1120 方案 A）。

    只覆写/删除源码集并备份受影响旧文件；不重建 venv、不搬运运行时/薄壳、不整根
    改名、不保留旧版整目录（在 rollback/ 留上一版 zip）。Windows 运行中的软件内更新
    由 :func:`spawn_windows_apply_helper` 放在安装目录外的 PowerShell helper 执行
    （helper 会以新版本暂存代码调用 :func:`finalize_applied_update`）；本函数保留给
    POSIX / CLI / 测试与直接调用路径，逻辑与 Windows 共用同一份事务实现。
    """
    staged_for_log = staged
    if staged_for_log is None:
        raw = load_update_state().get("staged")
        if isinstance(raw, dict):
            staged_for_log = raw
    log_version = (
        str(staged_for_log.get("version"))
        if isinstance(staged_for_log, dict) and staged_for_log.get("version")
        else None
    )
    log_path = (
        str(staged_for_log.get("path"))
        if isinstance(staged_for_log, dict) and staged_for_log.get("path")
        else None
    )
    append_update_log(
        "apply",
        "start",
        version=log_version,
        details={"install_dir": str(install_dir or ""), "staged_path": log_path or ""},
    )
    try:
        result = _apply_staged_inner(install_dir=install_dir, staged=staged, stage=stage)
    except Exception as exc:
        record_apply_failure(
            version=log_version,
            staged_path=log_path,
            error=exc,
        )
        raise
    append_update_log(
        "apply",
        "success",
        version=result.get("version"),
        details={"backup_dir": result.get("backup_dir")},
    )
    return result


# --------------------------------------------------------------------------- #
# 重建应用程序（b-694）：只重建 ~/Applications/Toxlib.app，不动源码与 venv
# --------------------------------------------------------------------------- #
APP_BUNDLE_NAME = "Toxlib.app"
#: 构建期间与换入时的同目录临时名（同卷 rename 才是原子的）。
APP_BUNDLE_TEMP = ".Toxlib.app.new"
APP_BUNDLE_BACKUP = ".Toxlib.app.bak"

_APP_PLIST_VERSION_RE = re.compile(
    r"(<key>\s*CFBundleShortVersionString\s*</key>\s*<string>)([^<]*)(</string>)"
)


def sync_app_plist_version(
    version: Optional[str] = None, *, app_dir: Optional[str] = None
) -> dict[str, Any]:
    """把已装 ``Toxlib.app`` 的 ``Info.plist`` 版本同步到版本真源（b-1234）。

    更新器只换源码头、不重建 .app；若首次安装写下旧版本号，Finder / 版本探测会一直
    读到旧号。这里只改写 ``CFBundleShortVersionString`` 的值（不动其它键与二进制），
    不重建 bundle；plist 不存在 / 字段缺失 / 写入失败都如实返回，不抛异常、不阻断更新。
    """
    config = load_config()
    app_home = Path(_expand(app_dir or config.get("app_dir") or "~/Applications"))
    plist = app_home / APP_BUNDLE_NAME / "Contents" / "Info.plist"
    resolved = str(version or "").strip()
    if not resolved:
        install_raw = config.get("install_dir")
        if isinstance(install_raw, str) and install_raw:
            resolved = str(read_version_at(Path(_expand(install_raw))) or "").strip()
        if not resolved:
            resolved = str(config.get("version") or "").strip()
    result: dict[str, Any] = {
        "synced": False,
        "changed": False,
        "plist": str(plist),
        "version": resolved,
        "reason": "",
    }
    if not resolved:
        result["reason"] = "no-version"
        return result
    try:
        text = plist.read_text(encoding="utf-8")
    except OSError:
        result["reason"] = "missing"
        return result
    match = _APP_PLIST_VERSION_RE.search(text)
    if not match:
        result["reason"] = "no-version-key"
        return result
    previous = match.group(2)
    if previous == resolved:
        result["synced"] = True
        result["reason"] = "up-to-date"
        result["previous"] = previous
        return result
    try:
        updated = _APP_PLIST_VERSION_RE.sub(
            lambda m: m.group(1) + resolved + m.group(3), text, count=1
        )
        temp = plist.with_name(plist.name + ".tmp")
        temp.write_text(updated, encoding="utf-8")
        os.replace(temp, plist)
    except OSError as exc:
        result["reason"] = "write-failed"
        result["error"] = str(exc)
        return result
    result.update(synced=True, changed=True, previous=previous, reason="updated")
    return result


def _find_swiftc() -> Optional[str]:
    """swiftc 来自 Xcode Command Line Tools；Finder 启动的 PATH 只有系统目录。"""
    found = shutil.which("swiftc")
    if found:
        return found
    for candidate in ("/usr/bin/swiftc", "/opt/homebrew/bin/swiftc"):
        if Path(candidate).is_file() and os.access(candidate, os.X_OK):
            return candidate
    return None


# b-1700 F1（P6）：薄壳 Contents/MacOS/toxlib-py → <install_dir>/.venv/bin/python 软链。
APP_PYTHON_LINK_NAME = "toxlib-py"
# b-1707（b-1706 根因 A）：新薄壳标记改读 Info.plist 的 ToxlibLauncherProtocol 键。
# b-1700 用二进制字节串 b"toxlib-py" 判新薄壳，但 Swift 小字符串（≤15 字节）内联进指令、
# 编译产物不含该字面量 → 新薄壳永远被判 old-launcher、每次启动都自动重建。plist 键是
# build-app.sh / ToxlibInstaller.swift 都写的确定性标记；旧 .app 无键 → 只重建一次。
APP_LAUNCHER_PROTOCOL_KEY = "ToxlibLauncherProtocol"
APP_LAUNCHER_PROTOCOL_VALUE = "p6-execv"
# 自动重建时默认自定义图标（与 server.app_rebuild 的 state_png 同文件；见 _default_app_icon）。
APP_ICON_FILENAME = "app-icon.png"
#: b-1702（b-1701 C2）：自动重建失败 / 无 swiftc 的节流标记，放在 .app 旁（不写进已签名的 bundle，
#: 也不污染 state 数据）；记录已尝试的版本与原因，同版本不再每次启动/更新重跑 swiftc。
APP_LAUNCHER_SYNC_MARKER = ".Toxlib.app.launcher-sync.json"


def _launcher_sync_marker_path(app_home: Path) -> Path:
    return Path(app_home) / APP_LAUNCHER_SYNC_MARKER


def _read_launcher_sync_marker(app_home: Path) -> dict[str, Any]:
    try:
        raw = json.loads(_launcher_sync_marker_path(app_home).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _write_launcher_sync_marker(app_home: Path, *, reason: str, version: str) -> None:
    try:
        path = _launcher_sync_marker_path(app_home)
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(path.name + ".tmp")
        temp.write_text(
            json.dumps(
                {"reason": str(reason), "version": str(version), "at": _now_utc()},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        os.replace(temp, path)
    except OSError:
        pass


def _clear_launcher_sync_marker(app_home: Path) -> None:
    try:
        _launcher_sync_marker_path(app_home).unlink()
    except OSError:
        pass


def app_needs_launcher_upgrade(
    app_home: Path | str,
    *,
    is_link: Optional[Callable[[Path], bool]] = None,
) -> tuple[bool, str]:
    """已装 ``Toxlib.app`` 是否需要按 b-1700 P6 重建（纯检查，不抛异常）。

    返回 ``(needs, reason)``：
    - ``no-app``：没装 .app（不建、不动）；
    - ``missing-python-link``：缺 ``Contents/MacOS/toxlib-py`` 软链；
    - ``missing-launcher`` / ``old-launcher``：薄壳缺失，或 Info.plist 缺
      ``ToxlibLauncherProtocol=p6-execv``（旧薄壳，见 b-1707）；
    - ``ok``：已是新薄壳 + 软链。
    """
    bundle = Path(app_home) / APP_BUNDLE_NAME
    if not bundle.exists():
        return False, "no-app"
    macos = bundle / "Contents" / "MacOS"
    link = macos / APP_PYTHON_LINK_NAME
    link_check = is_link or (lambda p: p.is_symlink())
    try:
        if not link_check(link):
            return True, "missing-python-link"
    except OSError:
        return True, "missing-python-link"
    launcher = macos / "toxlib"
    try:
        if not launcher.is_file():
            return True, "missing-launcher"
    except OSError:
        return True, "missing-launcher"
    try:
        info = plistlib.loads((bundle / "Contents" / "Info.plist").read_bytes())
    except Exception:  # noqa: BLE001 - 缺文件 / 坏 plist 一律按缺键（旧薄壳）处理
        info = {}
    if not isinstance(info, dict) or (
        info.get(APP_LAUNCHER_PROTOCOL_KEY) != APP_LAUNCHER_PROTOCOL_VALUE
    ):
        return True, "old-launcher"
    return False, "ok"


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
    # b-1700 P6：新 bundle 必须带 Contents/MacOS/toxlib-py → <install>/.venv/bin/python
    # 软链。build-app.sh 已负责创建；若复用旧构建脚本没建（或软链失败）而 .venv 在，则在此补建。
    python_link = temp / "Contents" / "MacOS" / APP_PYTHON_LINK_NAME
    python_target = install / ".venv" / "bin" / "python"
    if python_target.is_file() and not python_link.is_symlink():
        try:
            python_link.unlink()
        except OSError:
            pass
        try:
            os.symlink(str(python_target), str(python_link))
        except OSError:
            pass  # 补建失败不阻断；新薄壳启动时会尝试 ln -sf 自愈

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
    # b-1702：重建成功 → 清掉失败节流标记（下次判定恢复 ok）。
    _clear_launcher_sync_marker(app_home)
    return {
        "rebuilt": True,
        "path": str(final),
        "version": str(resolved_version),
        "restart_required": True,
        "message": "已重建应用程序（含图标）；请退出并重新打开 Toxlib 生效",
    }


def _default_app_icon(config: dict[str, Any]) -> Optional[str]:
    """b-1707（b-1706 根因 B）：自动重建时的默认自定义图标路径，没有就返回 None。

    先看 ``<state_home>/app-icon.png``（与 ``server.app_rebuild`` 的 ``state_png`` 同文件，
    用纯标准库 ``state_home_dir()``，不导入 ``adapters.ui`` 以免触发 repair 递归），
    再看 installer.json 的 ``data_dir``/app-icon.png。文件不存在 → None（构建脚本回退默认图标）。
    """
    candidates: list[Path] = []
    try:
        candidates.append(state_home_dir() / APP_ICON_FILENAME)
    except Exception:  # noqa: BLE001 - 状态目录解析失败只跳过该候选
        pass
    data_dir = config.get("data_dir")
    if isinstance(data_dir, str) and data_dir:
        candidates.append(Path(_expand(data_dir)) / APP_ICON_FILENAME)
    for candidate in candidates:
        try:
            if candidate.is_file():
                return str(candidate)
        except OSError:
            continue
    return None


def ensure_app_launcher_synced(
    *,
    app_dir: Optional[str] = None,
    install_dir: Optional[str] = None,
    version: Optional[str] = None,
    icon: Optional[str] = None,
    stage: Optional[ProgressFn] = None,
) -> dict[str, Any]:
    """b-1700 F1（P6）：更新 / 启动修复时让已装 ``Toxlib.app`` 跟上新薄壳 + 软链。

    - 没装 ``Toxlib.app`` → ``action="none"``（不建、不动）；
    - 已是新薄壳（Info.plist 含 ``ToxlibLauncherProtocol=p6-execv``）且软链在 → ``action="ok"``；
    - 旧薄壳 / 缺 ``Contents/MacOS/toxlib-py`` 软链 → 自动 ``rebuild_app``（复用 build-app.sh）；
    - b-1707（b-1706 根因 B）：``icon`` 缺省（启动 / 更新自愈）时自动取
      ``_default_app_icon(config)``（``<state_home>/app-icon.png``），保住用户自定义图标；
      显式传 ``icon`` 时优先用它；
    - b-1702（b-1701 C2）：缺软链且安装根没有 ``.venv/bin/python`` 可链接 → 重建也建不出软链，
      直接跳过（``action="skipped-no-venv"``，不调用 swiftc）；
    - 没有 ``swiftc`` → 降级保持旧行为（``action="skipped-no-swiftc"``），warning 提示
      用户在「设置 → 关于」点「重建应用」；
    - 重建失败 / 无 swiftc 写 ``.Toxlib.app.launcher-sync.json``（.app 旁，记录版本与原因）节流：
      版本变化或显式重建前不再每次启动重跑 swiftc（``action="skipped-recent-failure"``）；
      重建成功后清标记，下次判定恢复 ``ok``；
    - 重建失败同样只降级 + warning；**永不抛异常**（不能拖垮更新 / 启动）。
    """
    result: dict[str, Any] = {
        "action": "none",
        "reason": "no-app",
        "rebuilt": False,
        "warnings": [],
    }
    attempted = False
    app_home: Optional[Path] = None
    resolved_version = ""
    try:
        config = load_config()
        app_home = Path(_expand(app_dir or config.get("app_dir") or "~/Applications"))
        needs, reason = app_needs_launcher_upgrade(app_home)
        result["reason"] = reason
        if not needs:
            result["action"] = "ok" if reason == "ok" else "none"
            if reason == "ok":
                _clear_launcher_sync_marker(app_home)
            return result
        install = Path(_expand(install_dir or config.get("install_dir") or "~/toxlib"))
        resolved_version = str(
            version or read_version_at(install) or config.get("version") or "0.0.0"
        )
        # b-1702（b-1701 C2）：安装根存在但没有 .venv/bin/python 时，build-app.sh 与
        # rebuild_app 都建不出 toxlib-py 软链 → 跳过重建，不把降级形态误判为「需重建」。
        if (
            reason == "missing-python-link"
            and install.is_dir()
            and not (install / ".venv" / "bin" / "python").is_file()
        ):
            result["action"] = "skipped-no-venv"
            result["warnings"].append(
                "Toxlib.app 缺 toxlib-py 软链，但安装根没有 .venv/bin/python 可链接，已跳过自动重建；"
                "建好 .venv 后薄壳启动时会自愈软链，或在 设置 → 关于 点「重建应用」。"
            )
            return result
        marker = _read_launcher_sync_marker(app_home)
        if (
            marker.get("reason") == "rebuild-failed"
            and str(marker.get("version") or "") == resolved_version
        ):
            result["action"] = "skipped-recent-failure"
            result["warnings"].append(
                f"Toxlib.app 自动重建此前已失败（版本 {resolved_version}），不再重复尝试；"
                "升级到新版本后会自动重试，或现在到 设置 → 关于 点「重建应用」。"
            )
            return result
        if _find_swiftc() is None:
            result["action"] = "skipped-no-swiftc"
            _write_launcher_sync_marker(
                app_home, reason="no-swiftc", version=resolved_version
            )
            result["warnings"].append(
                "Toxlib.app 仍是旧版薄壳（缺 toxlib-py 软链或旧启动方式），且本机没有可用的 "
                "swiftc，已保持旧行为；请安装 Xcode Command Line Tools 后在 设置 → 关于 "
                "点「重建应用」重建应用。"
            )
            return result
        attempted = True
        resolved_icon = icon or _default_app_icon(config)
        rebuilt = rebuild_app(
            app_dir=str(app_home),
            install_dir=str(install),
            version=resolved_version,
            icon=resolved_icon,
            stage=stage,
        )
        _clear_launcher_sync_marker(app_home)
        result.update(
            action="rebuilt",
            rebuilt=True,
            path=rebuilt.get("path"),
            version=rebuilt.get("version"),
        )
    except Exception as exc:  # noqa: BLE001 - 自动同步失败不能拖垮更新 / 启动
        result["action"] = "rebuild-failed" if attempted else "error"
        if attempted and app_home is not None:
            _write_launcher_sync_marker(
                app_home, reason="rebuild-failed", version=resolved_version
            )
        result["warnings"].append(
            f"自动重建 Toxlib.app 失败（保持旧行为）：{exc}；"
            "可在 设置 → 关于 点「重建应用」手动重试。"
        )
    return result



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


def _path_within(child: Path, root: Path) -> bool:
    try:
        child.resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False


def _is_self_install(install: Path) -> bool:
    """当前进程的代码/解释器是否就在目标安装根内（b-1082，Windows CLI 判断）。

    只有进程自己跑在安装根里才必须把切换交给外部 helper；源码仓测试 / 从
    别处对另一安装根操作仍走原 apply_staged。
    """
    candidates: list[Path] = [Path(__file__).resolve()]
    try:
        if sys.executable:
            candidates.append(Path(sys.executable).resolve())
    except OSError:
        pass
    try:
        candidates.append(Path(sys.prefix).resolve())
    except OSError:
        pass
    return any(_path_within(candidate, install) for candidate in candidates)


def _persist_staged_before_helper(
    staged: dict[str, Any], version: str, archive: Optional[Path | str] = None
) -> None:
    """启动 helper 前把 staged 落进活跃 update-state（失败时状态/重试仍可见）。"""

    def change(state: dict[str, Any]) -> None:
        state["staged"] = staged
        state.pop("last_apply_error", None)
        if archive is not None:
            state["predownload"] = {
                "version": version,
                "state": "downloaded",
                "archive": str(archive),
                "at": _now_utc(),
            }

    mutate_update_state(change)


def _spawn_self_install_helper(
    install: Path,
    staged: dict[str, Any],
    version: str,
    archive: Optional[Path | str] = None,
) -> dict[str, Any]:
    """Windows 进程内自更新（CLI 等）改走外部 helper：先落 staged 再起 helper。"""
    _persist_staged_before_helper(staged, version, archive=archive)
    return spawn_windows_apply_helper(
        install_dir=str(install),
        staged=staged,
        launch_command=[],
        launch_cwd=str(install),
        old_pid=os.getpid(),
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
            state.pop("last_apply_error", None)
            state["predownload"] = {
                "version": version,
                "state": "downloaded",
                "archive": archive_path,
                "at": _now_utc(),
            }

        mutate_update_state(change)
        result["notes"] = f"已准备好 {version}，重启后生效"
        return result
    if os.name == "nt" and _is_self_install(resolved_install):
        helper = _spawn_self_install_helper(
            resolved_install, result["staged"], version, archive=path
        )
        result.update(
            {
                "updated": False,
                "pending_apply": True,
                "defer_apply": False,
                "helper": helper,
                "notes": f"已准备好 {version}，将由外部 helper 在当前进程退出后切换",
            }
        )
        result.pop("staged", None)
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

    ``defer_apply=True`` 只做「准备」（安装根内暂存目录里下载/校验/解包，不重建 venv），
    把切换留给进程退出后的 :func:`apply_staged`；GUI 的 job 用这个模式。默认
    （``defer_apply=False``）立即切换，CLI ``toxlib update`` 用这个模式。

    ``platform`` / ``arch`` 缺省时用 :func:`host_platform` 的检测值；测试与跨平台
    发布验收可显式指定（不改变 ``select_asset`` 的默认 mac/arm64）。
    """
    emit = stage or (lambda _message: None)
    config = load_config()
    if source:
        # 显式 source（CLI --source / payload.source）仍是单源，语义不变。
        candidate_sources = [normalize_source(source)]
    else:
        primary = normalize_source(config["source"])
        candidate_sources = [primary]
        for extra in config.get("extra_sources") or []:
            normalized = normalize_source(extra)
            if normalized and normalized not in candidate_sources:
                candidate_sources.append(normalized)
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

    source_entries: list[dict[str, Any]] = []
    warnings: list[str] = []
    first_error: Optional[UpdateError] = None
    chosen: Optional[tuple[str, dict[str, Any], dict[str, Any]]] = None
    for candidate_source in candidate_sources:
        emit(f"获取版本清单：{join_url(candidate_source, MANIFEST_NAME)}")
        try:
            fetched_manifest = fetch_manifest(candidate_source)
            fetched_asset = select_asset(
                fetched_manifest["assets"], platform=asset_platform, arch=asset_arch
            )
            if fetched_asset is None:
                names = ", ".join(
                    str(item.get("name")) for item in fetched_manifest["assets"]
                )
                raise UpdateError(
                    "E_UPDATE_ASSET",
                    f"清单里没有 {asset_platform}/{asset_arch} 资产（有：{names}）",
                    details={
                        "assets": names,
                        "platform": asset_platform,
                        "arch": asset_arch,
                    },
                )
        except UpdateError as exc:
            if first_error is None:
                first_error = exc
            source_entries.append(
                {
                    "source": candidate_source,
                    "ok": False,
                    "error": exc.code,
                    "message": exc.message,
                }
            )
            warnings.append(f"{candidate_source}：{exc.message}")
            continue
        source_entries.append(
            {
                "source": candidate_source,
                "ok": True,
                "version": fetched_manifest["version"],
            }
        )
        if chosen is None or version_sort_key(fetched_manifest["version"]) > version_sort_key(
            chosen[1]["version"]
        ):
            chosen = (candidate_source, fetched_manifest, fetched_asset)

    if chosen is None:
        assert first_error is not None
        if len(candidate_sources) == 1:
            raise first_error
        raise UpdateError(
            first_error.code,
            f"所有发布源都失败：{first_error.message}",
            hint=first_error.hint,
            details={
                "failures": [
                    entry for entry in source_entries if not entry.get("ok")
                ],
                "first_error": first_error.details,
            },
        )

    resolved_source, manifest, asset = chosen
    latest = manifest["version"]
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
        "sources": source_entries,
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
        "warnings": warnings,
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
            state.pop("last_apply_error", None)
            state["predownload"] = {
                "version": latest,
                "state": "downloaded",
                "archive": str(archive),
                "at": _now_utc(),
            }

        mutate_update_state(change)
        result["notes"] = f"已准备好 {latest}，重启后生效"
        return result

    if os.name == "nt" and _is_self_install(resolved_install):
        helper = _spawn_self_install_helper(
            resolved_install, result["staged"], latest, archive=archive
        )
        result.update(
            {
                "updated": False,
                "pending_apply": True,
                "defer_apply": False,
                "helper": helper,
                "notes": f"已准备好 {latest}，将由外部 helper 在当前进程退出后切换",
            }
        )
        result.pop("staged", None)
        return result

    applied = apply_staged(install_dir=str(resolved_install), staged=result["staged"], stage=emit)
    result.update(applied)
    result.pop("staged", None)
    result["notes"] = f"已更新：{current or '未知'} → {latest}"
    return result
