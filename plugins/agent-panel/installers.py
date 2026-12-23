"""一键安装 / 更新计划与执行器（agent-panel，1.6.0）。

目标：``node`` / ``npm`` / ``dsh`` / ``claude`` / ``codex`` / ``hermes``；动作：``install`` / ``update`` / ``repair``
（Hermes 仅支持 ``update``：已安装时生成 ``hermes update --yes`` 命令步骤；未安装时计划 blocked 并只给官网入口）。

流程严格两段：

1. :func:`build_plan` **纯计算 + 只读预检**，返回计划（含确认令牌 confirmToken、将执行的
   确切命令、落点、回滚提示、预检结果、blocked 原因）——不产生副作用；
2. :func:`start_plan` 校验 ``planId + confirmToken``、单任务互斥、预检未 blocked 后创建
   任务并执行：下载 → 校验 → 安装 → 复核；可取消 / 超时 / 杀进程树；日志经
   ``jobs.append_log`` 脱敏；状态只写 ``plugin_state_dir('agent-panel')``。

平台策略：

- Windows Node：官方/镜像 MSI（下载后 SHA256 双校验）→ ``msiexec /i <msi> /passive /norestart``
  （需管理员；未提升/失败返回 ``E_ELEVATION_REQUIRED`` + 手动命令/官方链接/winget 备选；
  **不**自动改用 zip 或 winget）。
- macOS Node：保守模式 ``zsh -c 'source ~/.nvm/nvm.sh; NVM_NODEJS_ORG_MIRROR=...;
  nvm install 24.22.3'``（**不带 --default**，不改全局 PATH；后续 dsh 用
  ``~/.nvm/versions/node/v24.22.3`` 绝对 node/npm-cli 路径）。
- npm 独立包：下载 ``npm-11.19.1.tgz``（registry integrity 校验）解压到
  ``<state>/tools/npm-11.19.1/``。
- dsh：强制 ``@deepseek-ai/dsh@0.3.0-rc.4``；先判 Node 引擎 ``^24.22.3 || >=26.13.1``，
  不满足不生成 npm 命令、只引导更新 Node；Desktop 只读共存、不卸载。
- Claude/Codex：npm registry 为主（``@anthropic-ai/claude-code@latest`` /
  ``@openai/codex@latest``），镜像候选自动回退；不改全局 npm registry 配置。
"""

from __future__ import annotations

import copy
import hashlib
import hmac
import json
import os
import re
import shlex
import shutil
import tarfile
import threading
import time
import uuid
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Iterable, Optional

import env_probe
import jobs
import proc_util
import sources
from adapters.ui import plugin_state
from downloads import DownloadError, download_with_fallback
from proc_util import CommandCancelled, CommandError, CommandTimeout, run_command
from redact import redact_text, sanitize_line
from sources import SourceError

PLUGIN_ID = "agent-panel"
TARGETS = ("node", "npm", "dsh", "claude", "codex", "hermes")
ACTIONS = ("install", "update", "repair")
PLAN_TTL_SECONDS = 900
MAX_PLANS = 32

_CLI_PACKAGES = {
    "dsh": sources.DSH_PACKAGE,
    "claude": sources.CLAUDE_PACKAGE,
    "codex": sources.CODEX_PACKAGE,
}

_PLANS: dict[str, dict[str, Any]] = {}
_PLANS_LOCK = threading.RLock()
_START_LOCK = threading.Lock()


class InstallError(Exception):
    """安装器业务错误（稳定错误码）。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        hint: str = "",
        details: Optional[dict[str, Any]] = None,
        exit_code: Optional[int] = None,
    ) -> None:
        super().__init__(message)
        self.code = str(code)
        self.message = str(message)
        self.hint = str(hint)
        self.details = dict(details or {})
        self.exit_code = exit_code


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def _now() -> int:
    return int(time.time())


def _state_dir() -> Path:
    return plugin_state.plugin_state_dir(PLUGIN_ID, create=True)


def _downloads_dir() -> Path:
    path = _state_dir() / "downloads"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _tools_dir() -> Path:
    path = _state_dir() / "tools"
    path.mkdir(parents=True, exist_ok=True)
    return path


def is_user_admin() -> bool:
    """Windows 当前进程是否已提升（非 Windows 恒 True）。"""
    if os.name != "nt":
        return True
    try:
        import ctypes  # noqa: PLC0415

        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        return False


def _admin_check(deps: Optional[dict[str, Any]]) -> bool:
    fn = (deps or {}).get("admin_check") or is_user_admin
    try:
        return bool(fn())
    except Exception:  # noqa: BLE001
        return False


def _default_secrets_material() -> tuple[str, ...]:
    try:
        from agent_config import redaction_material

        return tuple(redaction_material())
    except Exception:  # noqa: BLE001
        return ()


def _probe(deps: Optional[dict[str, Any]], settings: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    fn = (deps or {}).get("probe") or env_probe.probe_environment
    configured: dict[str, str] = {}
    if isinstance(settings, dict):
        for provider in ("claude", "codex", "dsh", "hermes"):
            block = (settings.get("providers") or {}).get(provider) or {}
            configured[provider] = str(block.get("cliPath") or "")
    try:
        return fn(fresh=True, configured_cli_paths=configured)
    except TypeError:
        try:
            return fn(fresh=True)
        except TypeError:
            return fn()


def _install_settings(settings: Optional[dict[str, Any]]) -> dict[str, Any]:
    install = (settings or {}).get("install") or {}
    return {
        "sourceMode": str(install.get("sourceMode") or "auto"),
        "sourceOrder": install.get("sourceOrder") if isinstance(install.get("sourceOrder"), dict) else {},
        "sourceId": install.get("sourceId") if isinstance(install.get("sourceId"), dict) else {},
        "proxyUrl": str(install.get("proxyUrl") or ""),
        "allowAdmin": bool(install.get("allowAdmin")),
    }


def _source_opts(
    settings: Optional[dict[str, Any]],
    target: str,
    source_id: str = "",
) -> dict[str, Any]:
    inst = _install_settings(settings)
    chosen = str(source_id or inst["sourceId"].get(target) or "")
    order = inst["sourceOrder"].get(target)
    return {
        "source_mode": inst["sourceMode"],
        "source_id": chosen,
        "source_order": list(order) if isinstance(order, list) else [],
        "proxy": inst["proxyUrl"],
    }


def _plan_opts(plan: dict[str, Any], target: str, source_id: str = "") -> dict[str, Any]:
    opts = plan.get("_opts") or {}
    chosen = str(source_id or (opts.get("sourceId") or {}).get(target) or "")
    order = (opts.get("sourceOrder") or {}).get(target)
    return {
        "source_mode": str(opts.get("sourceMode") or "auto"),
        "source_id": chosen,
        "source_order": list(order) if isinstance(order, list) else [],
        "proxy": str(opts.get("proxyUrl") or ""),
    }


def _precheck(check_id: str, ok: bool, detail: str) -> dict[str, Any]:
    return {"id": str(check_id), "ok": bool(ok), "detail": str(detail)}


def _cli_info(env: dict[str, Any], cli_id: str) -> dict[str, Any]:
    return env_probe.cli_by_id(env, cli_id) or {}


def _npm_cli_candidates_for_node(node_path: Optional[str], platform: str) -> list[Path]:
    if not node_path:
        return []
    node_dir = Path(node_path).parent
    if platform == "win32":
        return [
            node_dir / "node_modules" / "npm" / "bin" / "npm-cli.js",
            node_dir.parent / "lib" / "node_modules" / "npm" / "bin" / "npm-cli.js",
        ]
    return [
        node_dir.parent / "lib" / "node_modules" / "npm" / "bin" / "npm-cli.js",
        node_dir / "node_modules" / "npm" / "bin" / "npm-cli.js",
    ]


def _resolve_npm_cli(
    node_path: Optional[str],
    platform: str,
    state_dir: Optional[Path],
    npm_info: Optional[dict[str, Any]] = None,
) -> Optional[Path]:
    if not node_path:
        return None
    for candidate in _npm_cli_candidates_for_node(node_path, platform):
        if candidate.is_file():
            return candidate
    info = npm_info or {}
    if info.get("cli_js") and (not info.get("node_path") or info.get("node_path") == node_path):
        return Path(info["cli_js"])
    if state_dir is not None:
        tools = Path(state_dir) / "tools"
        try:
            for entry in sorted(tools.iterdir(), key=lambda p: p.name, reverse=True):
                cli = entry / "package" / "bin" / "npm-cli.js"
                if entry.name.startswith("npm-") and cli.is_file():
                    return cli
        except OSError:
            pass
    return None


def _npm_prefix_for_node(node_path: Optional[str], platform: str, env: dict[str, Any]) -> str:
    npm_info = env.get("npm") or {}
    if (
        npm_info.get("prefix")
        and (npm_info.get("source") != "standalone" or npm_info.get("prefix_override"))
        and (not npm_info.get("node_path") or npm_info.get("node_path") == node_path)
    ):
        return str(npm_info["prefix"])
    if platform == "win32":
        appdata = str(os.environ.get("APPDATA") or "")
        if appdata:
            return str(Path(appdata) / "npm")
        return str(Path.home() / "AppData" / "Roaming" / "npm")
    if node_path:
        parent = Path(node_path).parent
        if parent.name == "bin":
            return str(parent.parent)
        return str(parent)
    if npm_info.get("prefix"):
        return str(npm_info["prefix"])
    return str(Path.home() / ".npm-global")


def _global_node_modules(prefix: str, platform: str) -> Path:
    base = Path(prefix)
    return base / "node_modules" if platform == "win32" else base / "lib" / "node_modules"


def _npm_package_dir(prefix: str, platform: str, package: str) -> Path:
    return _global_node_modules(prefix, platform) / package


def _node_bin_dir(node_path: Optional[str]) -> Optional[str]:
    if not node_path:
        return None
    try:
        return str(Path(node_path).parent)
    except Exception:  # noqa: BLE001
        return None


# --------------------------------------------------------------------------- #
# 计划构建
# --------------------------------------------------------------------------- #
def _node_plan(
    action: str,
    env: dict[str, Any],
    opts: dict[str, Any],
    settings: dict[str, Any],
    deps: Optional[dict[str, Any]],
    version: Optional[str] = None,
) -> dict[str, Any]:
    platform = str(env.get("platform") or "win32")
    arch = str(env.get("arch") or "x64")
    target_version = str(version or env_probe.NODE_TARGET_VERSION).lstrip("v")
    if not re.fullmatch(r"\d+\.\d+\.\d+", target_version):
        raise InstallError("E_USAGE", f"Node 版本格式非法：{target_version!r}")
    asset = sources.node_asset_for(platform, arch, target_version)
    node = env.get("node") or {}
    old_version = node.get("version")
    configured_paths = {
        provider: str(((settings.get("providers") or {}).get(provider) or {}).get("cliPath") or "")
        for provider in ("claude", "codex", "dsh", "hermes")
    }
    order = sources.order_sources(
        "node",
        source_mode=opts["source_mode"],
        source_id=opts["source_id"],
        source_order=opts["source_order"],
    )
    source_ids = [item["id"] for item in order]
    pinned = sources.pinned_sha256(target_version, asset["filename"]) or ""

    prechecks: list[dict[str, Any]] = []
    steps: list[dict[str, Any]] = []
    warnings: list[str] = []
    manual: dict[str, Any] = {}
    rollback_commands: list[str] = []
    rollback_strategy = "none"
    rollback_old_sha = None
    expected_paths: list[str] = []
    requires_admin = platform == "win32"
    blocked = False
    blocked_code: Optional[str] = None
    blocked_message = ""
    expected_paths_detail: list[str] = []

    if platform == "win32":
        admin = _admin_check(deps)
        prechecks.append(
            _precheck(
                "admin",
                admin,
                "管理员权限已提升" if admin else "未提升：MSI 安装需要管理员（UAC）",
            )
        )
        official_url = sources.node_asset_url(
            {"base_url": "https://nodejs.org/dist"}, target_version, asset["filename"]
        )
        manual = {
            "url": official_url,
            "commands": [f'msiexec /i "{asset["filename"]}" /passive /norestart'],
            "wingetAlternative": (
                f"winget upgrade --id OpenJS.NodeJS.24 --exact --version {target_version} "
                "--accept-package-agreements --accept-source-agreements --disable-interactivity"
            ),
            "portableZip": {
                "filename": asset.get("zip", ""),
                "url": sources.node_asset_url(
                    {"base_url": "https://nodejs.org/dist"}, target_version, asset.get("zip", "")
                ),
                "sha256": sources.pinned_sha256(target_version, asset.get("zip", "")) or "",
                "note": "便携 zip 仅作手动降级；未经确认不改 PATH。",
            },
        }
        steps = [
            {
                "id": "download_node",
                "type": "download",
                "title": f"下载并校验 {asset['filename']}（SHASUMS256 + pin）",
                "cmd": ["download", asset["filename"], "sha256", pinned or "<同源 SHASUMS256.txt>"],
                "shell": "direct",
                "requires_admin": False,
                "timeout_s": 300,
            },
            {
                "id": "run_msi",
                "type": "command",
                "title": "运行 MSI 安装（/passive /norestart）",
                "cmd": ["msiexec.exe", "/i", f"<downloads>/{asset['filename']}", "/passive", "/norestart"],
                "shell": "direct",
                "requires_admin": True,
                "timeout_s": 900,
            },
            {
                "id": "verify_node",
                "type": "verify",
                "title": f"复核 Node 版本 {target_version}",
                "cmd": ["node.exe", "--version"],
                "shell": "direct",
                "requires_admin": False,
                "timeout_s": 30,
            },
        ]
        program_files = os.environ.get("ProgramFiles") or "C:/Program Files"
        expected_paths = [str(Path(program_files) / "nodejs" / "node.exe")]
        warnings.append(
            "Windows Node 使用 per-machine MSI，需要管理员权限；未提升时返回 E_ELEVATION_REQUIRED "
            "并给出手动命令 / 官方链接 / winget 备选，不自动改用 zip 或 winget。"
        )
        warnings.append("安装期间依赖 node 的其它终端/服务可能需重启后生效；不会自动修改全局 PATH。")
        if not admin:
            blocked = True
            blocked_code = "E_ELEVATION_REQUIRED"
            blocked_message = "Node MSI 安装需要管理员权限（当前进程未提升）"
        if old_version:
            rollback_strategy = "msi_uninstall_reinstall_old"
            old_tag = f"v{old_version}"
            old_msi = f"node-{old_tag}-x64.msi"
            old_url = f"https://nodejs.org/dist/{old_tag}/{old_msi}"
            rollback_commands = [
                'msiexec /x "<当前NodeMSI ProductCode>" /qn',
                f'msiexec /i "{old_url}" /passive /norestart',
            ]
            rollback_old_sha = None
            if old_version == env_probe.NODE_ROLLBACK_VERSION:
                rollback_old_sha = sources.pinned_sha256(old_version, old_msi) or None
    elif platform == "darwin":
        nvm_dir_raw = node.get("nvm_dir") or os.environ.get("NVM_DIR") or str(Path.home() / ".nvm")
        nvm_dir = Path(str(nvm_dir_raw))
        nvm_sh = nvm_dir / "nvm.sh"
        has_nvm = nvm_sh.is_file()
        prechecks.append(
            _precheck("nvm", has_nvm, f"nvm.sh 存在：{nvm_dir}" if has_nvm else f"未找到 {nvm_sh}")
        )
        mirror_base = order[0]["base_url"] if order else "https://nodejs.org/dist"
        script = (
            f"export NVM_DIR={shlex.quote(str(nvm_dir))}; . \"$NVM_DIR/nvm.sh\"; "
            f"export NVM_NODEJS_ORG_MIRROR={shlex.quote(str(mirror_base))}; nvm install {target_version}"
        )
        steps = [
            {
                "id": "nvm_install",
                "type": "command",
                "title": f"nvm install {target_version}（保守模式：不改 default）",
                "cmd": ["/bin/zsh", "-c", script],
                "shell": "zsh",
                "requires_admin": False,
                "timeout_s": 900,
            },
            {
                "id": "verify_node",
                "type": "verify",
                "title": f"复核 Node 版本 {target_version}",
                "cmd": [str(nvm_dir / "versions" / "node" / f"v{target_version}" / "bin" / "node"), "--version"],
                "shell": "direct",
                "requires_admin": False,
                "timeout_s": 30,
            },
        ]
        expected_paths = [str(nvm_dir / "versions" / "node" / f"v{target_version}" / "bin" / "node")]
        rollback_strategy = "nvm_uninstall"
        rollback_commands = [f"nvm uninstall {target_version}"]
        if old_version:
            rollback_commands.append(f"nvm alias default {old_version}")
        warnings.append(
            "macOS 采用保守模式：只执行 nvm install " + target_version
            + "，不切换 nvm default、不改全局 PATH；后续 dsh 使用该版本的绝对 node/npm-cli 路径。"
        )
        warnings.append("若手动切换 default，旧 Node 版本下全局安装的 claude 将不在新 PATH 中，需要在新版本下重装。")
        if not has_nvm:
            blocked = True
            blocked_code = "E_NVM_NOT_FOUND"
            blocked_message = f"未找到 nvm（{nvm_sh}），无法执行保守模式 Node 安装"
            manual = {
                "url": "https://github.com/nvm-sh/nvm",
                "commands": [f"nvm install {target_version}"],
            }
    else:
        prechecks.append(_precheck("platform", False, f"不支持的平台：{platform}"))
        blocked = True
        blocked_code = "E_UNSUPPORTED_PLATFORM"
        blocked_message = f"不支持的平台：{platform}"

    warnings.append("Desktop/DSH NEXT 只读共存，不会被自动卸载或改写。")
    return {
        "target": "node",
        "action": action,
        "platform": platform,
        "arch": arch,
        "resolvedVersion": target_version,
        "packageSpec": asset["filename"],
        "prechecks": prechecks,
        "steps": steps,
        "source_order": source_ids,
        "registries": [],
        "expected_paths": expected_paths + expected_paths_detail,
        "rollback": {
            "strategy": rollback_strategy,
            "commands": rollback_commands,
            "oldVersion": old_version,
            "oldSha256": rollback_old_sha,
        },
        "warnings": warnings,
        "requires_admin": requires_admin,
        "blocked": blocked,
        "blockedCode": blocked_code,
        "blockedMessage": blocked_message,
        "manual": manual,
        "asset": {"filename": asset["filename"], "kind": asset["kind"], "pinnedSha256": pinned, "zip": asset.get("zip")},
        "_opts": {
            "sourceMode": opts["source_mode"],
            "sourceId": {t: (opts["source_id"] if t == "node" else "") for t in ("node", "npm")},
            "sourceOrder": {t: (opts["source_order"] if t == "node" else []) for t in ("node", "npm")},
            "proxyUrl": opts["proxy"],
        },
        "_cliPaths": configured_paths,
    }


def _npm_plan(
    action: str,
    env: dict[str, Any],
    opts: dict[str, Any],
    settings: dict[str, Any],
    deps: Optional[dict[str, Any]],
    version: Optional[str] = None,
) -> dict[str, Any]:
    platform = str(env.get("platform") or "win32")
    arch = str(env.get("arch") or "x64")
    target_version = str(version or sources.NPM_STANDALONE_VERSION).lstrip("v")
    if not re.fullmatch(r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?", target_version):
        raise InstallError("E_USAGE", f"npm 版本格式非法：{target_version!r}")
    node = env.get("node") or {}
    node_found = bool(node.get("found") and node.get("path"))
    order = sources.order_sources(
        "npm",
        source_mode=opts["source_mode"],
        source_id=opts["source_id"],
        source_order=opts["source_order"],
    )
    source_ids = [item["id"] for item in order]
    state_dir = _state_dir()
    tools_target = state_dir / "tools" / f"npm-{target_version}"
    cli_js = tools_target / "package" / "bin" / "npm-cli.js"

    prechecks = [
        _precheck("node", node_found, str(node.get("path") or "未找到 Node")),
        _precheck("arch", True, arch),
    ]
    steps = [
        {
            "id": "download_npm",
            "type": "download",
            "title": f"下载并校验 npm-{target_version}.tgz（registry integrity）",
            "cmd": ["download", f"npm-{target_version}.tgz", "integrity"],
            "shell": "direct",
            "requires_admin": False,
            "timeout_s": 300,
        },
        {
            "id": "extract_npm",
            "type": "extract",
            "title": f"解压到 {tools_target}",
            "cmd": ["extract", f"npm-{target_version}.tgz", "->", str(tools_target)],
            "shell": "direct",
            "requires_admin": False,
            "timeout_s": 120,
        },
        {
            "id": "verify_npm",
            "type": "verify",
            "title": f"复核 npm 版本 {target_version}",
            "cmd": [str(node.get("path") or "node"), str(cli_js), "--version"],
            "shell": "direct",
            "requires_admin": False,
            "timeout_s": 30,
        },
    ]
    warnings = [
        "独立 npm 仅解压到插件状态目录 tools/，不写全局 PATH、不改系统 npm。",
        "优先通过更新/重装 Node（官方包自带 npm）修复缺失。",
    ]
    blocked = not node_found
    blocked_code = "E_NODE_NOT_FOUND" if not node_found else None
    blocked_message = "未找到 Node，无法确定独立 npm 运行环境" if not node_found else ""
    return {
        "target": "npm",
        "action": action,
        "platform": platform,
        "arch": arch,
        "resolvedVersion": target_version,
        "packageSpec": f"npm@{target_version}",
        "prechecks": prechecks,
        "steps": steps,
        "source_order": source_ids,
        "registries": [item["base_url"] for item in order],
        "expected_paths": [str(cli_js)],
        "rollback": {
            "strategy": "remove_tools_dir",
            "commands": [f'删除目录 "{tools_target}"'],
            "oldVersion": None,
        },
        "warnings": warnings,
        "requires_admin": False,
        "blocked": blocked,
        "blockedCode": blocked_code,
        "blockedMessage": blocked_message,
        "manual": {},
        "_opts": {
            "sourceMode": opts["source_mode"],
            "sourceId": {t: (opts["source_id"] if t == "npm" else "") for t in ("node", "npm")},
            "sourceOrder": {t: (opts["source_order"] if t == "npm" else []) for t in ("node", "npm")},
            "proxyUrl": opts["proxy"],
        },
        "_cliPaths": {},
    }


def _npm_runtime_for_plan(
    env: dict[str, Any],
    platform: str,
    state_dir: Path,
    require_satisfying_node: bool = False,
) -> dict[str, Any]:
    """解析可用于 npm 的 (node_path, node_version, npm_cli_js, prefix)。"""
    node = env.get("node") or {}
    if require_satisfying_node:
        sat = env_probe.find_satisfying_node(env, env_probe.DSH_NODE_ENGINE)
        if not sat:
            raise InstallError(
                "E_NODE_VERSION_UNSUPPORTED",
                f"Node 版本不满足 dsh 引擎要求（需要 {env_probe.DSH_NODE_ENGINE}，当前 {node.get('version') or '未安装'}）",
                hint="先更新 Node 到 24.22.3（Windows MSI / macOS nvm 保守模式）",
                details={
                    "current": node.get("version"),
                    "required": env_probe.DSH_NODE_ENGINE,
                    "nodeFound": bool(node.get("found")),
                },
            )
        node_path = sat["path"]
        node_version = sat.get("version")
    else:
        if not (node.get("found") and node.get("path")):
            raise InstallError(
                "E_NODE_NOT_FOUND",
                "未找到 Node，无法执行 npm 全局安装",
                hint="先安装/更新 Node 24.22.3",
            )
        node_path = node["path"]
        node_version = node.get("version")
    npm_cli = _resolve_npm_cli(node_path, platform, state_dir, env.get("npm"))
    if npm_cli is None:
        raise InstallError(
            "E_NPM_NOT_FOUND",
            "未找到 npm-cli.js（<node_dir>/node_modules/npm/bin/npm-cli.js 与插件 tools/ 均缺失）",
            hint="先更新/重装 Node，或先安装独立 npm 包",
            details={"nodePath": node_path},
        )
    prefix = _npm_prefix_for_node(node_path, platform, env)
    return {
        "node_path": node_path,
        "node_version": node_version,
        "npm_cli_js": str(npm_cli),
        "prefix": prefix,
    }


def _dsh_plan(
    action: str,
    env: dict[str, Any],
    opts: dict[str, Any],
    settings: dict[str, Any],
    deps: Optional[dict[str, Any]],
) -> dict[str, Any]:
    platform = str(env.get("platform") or "win32")
    arch = str(env.get("arch") or "x64")
    target_version = sources.DSH_PACKAGE_SPEC.rsplit("@", 1)[1]
    node = env.get("node") or {}
    cli = _cli_info(env, "dsh")
    old_version = cli.get("version") if cli.get("found") else None
    order = sources.order_sources(
        "npm",
        source_mode=opts["source_mode"],
        source_id=opts["source_id"],
        source_order=opts["source_order"],
    )
    source_ids = [item["id"] for item in order]
    registries = [item["base_url"] for item in order]
    state_dir = _state_dir()
    sat = env_probe.find_satisfying_node(env, env_probe.DSH_NODE_ENGINE)
    node_ok = sat is not None
    if node_ok:
        node_path = sat["path"]
        node_version = sat.get("version")
    else:
        node_path = node.get("path") if node.get("found") else None
        node_version = node.get("version")
    npm_cli = _resolve_npm_cli(node_path, platform, state_dir, env.get("npm")) if node_ok else None
    prefix = _npm_prefix_for_node(node_path, platform, env) if node_path else ""
    package_dir = _npm_package_dir(prefix, platform, sources.DSH_PACKAGE) if prefix else None
    package_json = package_dir / "package.json" if package_dir else None
    entry_js = package_dir / "lib" / "bin.js" if package_dir else None

    prechecks = [
        _precheck(
            "node_engine",
            node_ok,
            f"当前 {node_version or '未安装'}；要求 {env_probe.DSH_NODE_ENGINE}",
        ),
        _precheck("npm", npm_cli is not None, str(npm_cli) if npm_cli else "未找到 npm-cli.js"),
        _precheck(
            "already_pinned",
            bool(old_version == target_version),
            f"当前 dsh {old_version or '未安装'}；目标 {target_version}",
        ),
    ]
    steps: list[dict[str, Any]] = []
    if node_ok and npm_cli is not None:
        first_registry = registries[0] if registries else "https://registry.npmjs.org"
        steps = [
            {
                "id": "npm_install_dsh",
                "type": "command",
                "title": f"npm 安装 {sources.DSH_PACKAGE_SPEC}（--engine-strict，镜像自动回退）",
                "cmd": [
                    str(node_path),
                    str(npm_cli),
                    "install",
                    "-g",
                    sources.DSH_PACKAGE_SPEC,
                    f"--registry={first_registry}",
                    "--no-audit",
                    "--no-fund",
                    "--engine-strict",
                ],
                "shell": "direct",
                "requires_admin": False,
                "timeout_s": 900,
            },
            {
                "id": "verify_dsh",
                "type": "verify",
                "title": f"复核 dsh 版本 {target_version}",
                "cmd": [str(node_path), str(entry_js), "--version"],
                "shell": "direct",
                "requires_admin": False,
                "timeout_s": 30,
            },
        ]
    warnings = [
        "dsh 强制使用 npm 全局安装的 @deepseek-ai/dsh@0.3.0-rc.4；Desktop / DSH NEXT 仅只读共存，不卸载、不覆盖。",
        "不接 cc-switch，不读取/复制任何真实凭据文件。",
        f"npm 全局落点：{prefix or '（未确定）'}；安装不会修改全局 npm registry 配置（仅命令内 --registry）。",
    ]
    if not node_ok:
        warnings.append(
            f"Node 当前版本不满足 dsh 引擎要求（需要 {env_probe.DSH_NODE_ENGINE}，当前 {node_version or '未安装'}）："
            "已禁用 npm 安装命令，请先更新 Node 到 24.22.3（Windows MSI / macOS nvm 保守模式）。"
        )
    if old_version and old_version != target_version:
        warnings.append(f"将就地升级 dsh {old_version} → {target_version}；回滚命令见 rollback。")
    elif old_version == target_version:
        warnings.append(f"已是 {target_version}：本次为修复重装，不自动卸载 Desktop。")
    rollback_commands: list[str] = []
    rollback_strategy = "none"
    if prefix:
        if old_version and old_version != target_version:
            rollback_strategy = "npm_reinstall_old"
            reg = registries[0] if registries else "https://registry.npmjs.org"
            rollback_commands = [
                f"npm install -g @deepseek-ai/dsh@{old_version} --registry={reg}"
            ]
        else:
            rollback_strategy = "npm_reinstall_pinned"
            reg = registries[0] if registries else "https://registry.npmjs.org"
            rollback_commands = [
                f"npm install -g {sources.DSH_PACKAGE_SPEC} --registry={reg}"
            ]
    blocked = False
    blocked_code: Optional[str] = None
    blocked_message = ""
    if not node_ok:
        blocked = True
        blocked_code = "E_NODE_VERSION_UNSUPPORTED"
        blocked_message = (
            f"Node 不满足 dsh 引擎要求：当前 {node_version or '未安装'}，需要 {env_probe.DSH_NODE_ENGINE}"
        )
    elif npm_cli is None:
        blocked = True
        blocked_code = "E_NPM_NOT_FOUND"
        blocked_message = "未找到 npm-cli.js，无法安装 dsh"
    return {
        "target": "dsh",
        "action": action,
        "platform": platform,
        "arch": arch,
        "resolvedVersion": target_version,
        "packageSpec": sources.DSH_PACKAGE_SPEC,
        "prechecks": prechecks,
        "steps": steps,
        "source_order": source_ids,
        "registries": registries,
        "expected_paths": [str(p) for p in (package_json, entry_js) if p is not None],
        "rollback": {
            "strategy": rollback_strategy,
            "commands": rollback_commands,
            "oldVersion": old_version,
        },
        "warnings": warnings,
        "requires_admin": False,
        "blocked": blocked,
        "blockedCode": blocked_code,
        "blockedMessage": blocked_message,
        "manual": {},
        "runtime": {
            "nodePath": node_path,
            "nodeVersion": node_version,
            "npmCliJs": str(npm_cli) if npm_cli else None,
            "prefix": prefix,
            "engineRequired": env_probe.DSH_NODE_ENGINE,
        },
        "_opts": {
            "sourceMode": opts["source_mode"],
            "sourceId": {t: (opts["source_id"] if t == "npm" else "") for t in ("node", "npm")},
            "sourceOrder": {t: (opts["source_order"] if t == "npm" else []) for t in ("node", "npm")},
            "proxyUrl": opts["proxy"],
        },
        "_cliPaths": {
            provider: str(((settings.get("providers") or {}).get(provider) or {}).get("cliPath") or "")
            for provider in ("claude", "codex", "dsh", "hermes")
        },
    }


def _cli_plan(
    target: str,
    action: str,
    env: dict[str, Any],
    opts: dict[str, Any],
    settings: dict[str, Any],
    deps: Optional[dict[str, Any]],
) -> dict[str, Any]:
    platform = str(env.get("platform") or "win32")
    arch = str(env.get("arch") or "x64")
    package = _CLI_PACKAGES[target]
    spec = f"{package}@latest"
    node = env.get("node") or {}
    npm_info = env.get("npm") or {}
    cli = _cli_info(env, target)
    old_version = cli.get("version") if cli.get("found") else None
    order = sources.order_sources(
        "npm",
        source_mode=opts["source_mode"],
        source_id=opts["source_id"],
        source_order=opts["source_order"],
    )
    source_ids = [item["id"] for item in order]
    registries = [item["base_url"] for item in order]
    state_dir = _state_dir()
    node_found = bool(node.get("found") and node.get("path"))
    node_path = node.get("path") if node_found else None
    npm_cli = _resolve_npm_cli(node_path, platform, state_dir, npm_info) if node_found else None
    prefix = _npm_prefix_for_node(node_path, platform, env) if node_path else ""
    package_dir = _npm_package_dir(prefix, platform, package) if prefix else None
    package_json = package_dir / "package.json" if package_dir else None
    if prefix:
        shim = (
            str(Path(prefix) / f"{target}.cmd")
            if platform == "win32"
            else str(Path(prefix) / "bin" / target)
        )
    else:
        shim = ""

    prechecks = [
        _precheck("node", node_found, str(node.get("path") or "未找到 Node")),
        _precheck("npm", npm_cli is not None, str(npm_cli) if npm_cli else "未找到 npm-cli.js"),
    ]
    steps: list[dict[str, Any]] = []
    if node_found and npm_cli is not None:
        first_registry = registries[0] if registries else "https://registry.npmjs.org"
        steps = [
            {
                "id": f"npm_install_{target}",
                "type": "command",
                "title": f"npm 安装 {spec}（registry 候选自动回退）",
                "cmd": [
                    str(node_path),
                    str(npm_cli),
                    "install",
                    "-g",
                    spec,
                    f"--registry={first_registry}",
                    "--no-audit",
                    "--no-fund",
                ],
                "shell": "direct",
                "requires_admin": False,
                "timeout_s": 900,
            },
            {
                "id": f"verify_{target}",
                "type": "verify",
                "title": f"复核 {target} 安装（--version / package.json）",
                "cmd": [shim or target, "--version"],
                "shell": "direct",
                "requires_admin": False,
                "timeout_s": 30,
            },
        ]
    warnings = [
        f"npm 全局落点：{prefix or '（未确定）'}；安装/更新通过 --registry 切换候选镜像，不修改全局 npm registry 配置。",
        "官方安装脚本仅作备选说明，非必需；失败不会自动卸载已存在安装，只给出手动回滚命令。",
    ]
    rollback_commands: list[str] = []
    rollback_strategy = "none"
    if prefix:
        reg = registries[0] if registries else "https://registry.npmjs.org"
        if old_version:
            rollback_strategy = "npm_reinstall_old"
            rollback_commands = [f"npm install -g {package}@{old_version} --registry={reg}"]
        else:
            rollback_strategy = "npm_uninstall_hint"
            rollback_commands = [f"npm uninstall -g {package} --registry={reg}"]
    blocked = False
    blocked_code: Optional[str] = None
    blocked_message = ""
    if not node_found:
        blocked = True
        blocked_code = "E_NODE_NOT_FOUND"
        blocked_message = f"未找到 Node，无法安装 {target}"
    elif npm_cli is None:
        blocked = True
        blocked_code = "E_NPM_NOT_FOUND"
        blocked_message = f"未找到 npm-cli.js，无法安装 {target}"
    return {
        "target": target,
        "action": action,
        "platform": platform,
        "arch": arch,
        "resolvedVersion": "latest",
        "packageSpec": spec,
        "prechecks": prechecks,
        "steps": steps,
        "source_order": source_ids,
        "registries": registries,
        "expected_paths": [str(p) for p in (package_json, shim) if p],
        "rollback": {
            "strategy": rollback_strategy,
            "commands": rollback_commands,
            "oldVersion": old_version,
        },
        "warnings": warnings,
        "requires_admin": False,
        "blocked": blocked,
        "blockedCode": blocked_code,
        "blockedMessage": blocked_message,
        "manual": {},
        "_opts": {
            "sourceMode": opts["source_mode"],
            "sourceId": {t: (opts["source_id"] if t == "npm" else "") for t in ("node", "npm")},
            "sourceOrder": {t: (opts["source_order"] if t == "npm" else []) for t in ("node", "npm")},
            "proxyUrl": opts["proxy"],
        },
        "_cliPaths": {
            provider: str(((settings.get("providers") or {}).get(provider) or {}).get("cliPath") or "")
            for provider in ("claude", "codex", "dsh", "hermes")
        },
    }


def _hermes_update_bin(cli_path: Any, platform: str) -> str:
    """Hermes 升级命令入口：hermes(.exe/.cmd)；若探测到的是 hermes-acp 则用同目录 hermes。"""
    if cli_path:
        path = Path(str(cli_path))
        name = path.name.lower()
        if name in ("hermes", "hermes.exe", "hermes.cmd"):
            return str(path)
        for cand_name in (("hermes.exe", "hermes.cmd") if platform == "win32" else ("hermes",)):
            cand = path.parent / cand_name
            if cand.is_file():
                return str(cand)
    return "hermes"


def _hermes_plan(
    target: str,
    action: str,
    env: dict[str, Any],
    settings: dict[str, Any],
    deps: Optional[dict[str, Any]],
) -> dict[str, Any]:
    """Hermes：仅已安装时生成 `hermes update --yes` 命令步骤；未安装只给官网入口（不静默安装）。"""
    platform = str(env.get("platform") or "win32")
    arch = str(env.get("arch") or "x64")
    if action != "update":
        raise InstallError(
            "E_USAGE",
            "Hermes 只支持 update 动作（安装请通过官网下载入口 Hermes-Setup.exe，插件不自动静默安装）",
            hint="toxlib agent plan --target hermes --action update",
        )
    cli = _cli_info(env, "hermes")
    found = bool(cli.get("found"))
    old_version = cli.get("version") if found else None
    hermes_bin = _hermes_update_bin(cli.get("path"), platform) if found else ""
    prechecks = [
        _precheck("installed", found, str(cli.get("path") or "未检测到 Hermes")),
        _precheck("version", bool(old_version), str(old_version or "版本未知")),
    ]
    steps: list[dict[str, Any]] = []
    warnings: list[str] = []
    blocked = not found
    blocked_code: Optional[str] = None
    blocked_message = ""
    manual: dict[str, Any] = {}
    if found:
        if platform == "win32" and hermes_bin.lower().endswith((".cmd", ".bat")):
            update_cmd = [env_probe.env_comspec(), "/d", "/s", "/c", f'"{hermes_bin}" update --yes']
        else:
            update_cmd = [hermes_bin, "update", "--yes"]
        warnings.append("将运行 hermes update --yes 更新 Hermes（联网，沿用 Hermes 官方自更新通道）。")
        warnings.append("更新可用性未联网检查（未知）；本计划不判断是否真有新版本，由 Hermes 更新命令自行决定。")
        warnings.append("不自动静默安装 Hermes；未安装时仅提供官网下载入口。")
        steps = [
            {
                "id": "hermes_update",
                "type": "command",
                "title": "将运行 hermes update --yes 更新 Hermes",
                "cmd": update_cmd,
                "shell": "direct",
                "requires_admin": False,
                "timeout_s": 1800,
            },
            {
                "id": "verify_hermes",
                "type": "verify",
                "title": "复核 Hermes 版本（重新探测 install-stamp.json / hermes-acp --version）",
                "cmd": ["hermes-acp", "--version"],
                "shell": "direct",
                "requires_admin": False,
                "timeout_s": 30,
            },
        ]
    else:
        from updates import HERMES_DOWNLOAD_URL

        blocked_code = "E_HERMES_NOT_FOUND"
        blocked_message = (
            "未检测到 Hermes：不提供自动安装（静默安装参数未核），请通过官网入口下载 Hermes-Setup.exe"
        )
        manual = {"url": HERMES_DOWNLOAD_URL, "commands": []}
        warnings.append(
            "未安装 Hermes：插件不自动下载 / 静默安装 Hermes-Setup.exe（静默参数未核），仅提供官网入口。"
        )
    return {
        "target": target,
        "action": action,
        "platform": platform,
        "arch": arch,
        "resolvedVersion": "latest",
        "packageSpec": "hermes update --yes",
        "prechecks": prechecks,
        "steps": steps,
        "source_order": ["official"],
        "registries": [],
        "expected_paths": [str(cli.get("path"))] if found and cli.get("path") else [],
        "rollback": {
            "strategy": "none",
            "commands": [],
            "oldVersion": old_version,
        },
        "warnings": warnings,
        "requires_admin": False,
        "blocked": blocked,
        "blockedCode": blocked_code,
        "blockedMessage": blocked_message,
        "manual": manual,
        "updateCheck": "unknown",
        "_opts": {
            "sourceMode": "auto",
            "sourceId": {},
            "sourceOrder": {},
            "proxyUrl": "",
        },
        "_cliPaths": {},
    }


def _prune_plans_locked() -> None:
    now = _now()
    expired = [pid for pid, plan in _PLANS.items() if int(plan.get("expiresAt") or 0) <= now]
    for pid in expired:
        _PLANS.pop(pid, None)
    while len(_PLANS) > MAX_PLANS:
        oldest = min(_PLANS, key=lambda pid: int(_PLANS[pid].get("createdAt") or 0))
        _PLANS.pop(oldest, None)


def build_plan(
    target: Any,
    action: Any = "install",
    *,
    env: Optional[dict[str, Any]] = None,
    settings: Optional[dict[str, Any]] = None,
    source_id: str = "",
    version: Optional[str] = None,
    deps: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """生成安装计划（纯计算 + 只读检查，不落盘任何副作用）。"""
    target_s = str(target or "").strip()
    action_s = str(action or "install").strip() or "install"
    if target_s not in TARGETS:
        raise InstallError("E_USAGE", f"未知安装目标：{target_s!r}（允许：{', '.join(TARGETS)}）")
    if action_s not in ACTIONS:
        raise InstallError("E_USAGE", f"未知动作：{action_s!r}（允许：{', '.join(ACTIONS)}）")
    if settings is None:
        try:
            from agent_config import load_settings

            settings = load_settings()
        except Exception:  # noqa: BLE001
            settings = {}
    if env is None:
        env = _probe(deps, settings)
    opts = _source_opts(settings, "node" if target_s == "node" else "npm", source_id)
    if target_s == "node":
        plan = _node_plan(action_s, env, opts, settings, deps, version=version)
    elif target_s == "npm":
        plan = _npm_plan(action_s, env, opts, settings, deps, version=version)
    elif target_s == "dsh":
        plan = _dsh_plan(action_s, env, opts, settings, deps)
    elif target_s == "hermes":
        plan = _hermes_plan(target_s, action_s, env, settings, deps)
    else:
        plan = _cli_plan(target_s, action_s, env, opts, settings, deps)
    now = _now()
    plan.update(
        {
            "planId": uuid.uuid4().hex,
            "createdAt": now,
            "expiresAt": now + PLAN_TTL_SECONDS,
            "confirmToken": uuid.uuid4().hex + uuid.uuid4().hex[:8],
        }
    )
    with _PLANS_LOCK:
        _prune_plans_locked()
        _PLANS[plan["planId"]] = plan
        _persist_plan(plan["planId"], plan)
    return copy.deepcopy(plan)


def _plans_dir() -> Path:
    return plugin_state.plugin_state_dir(PLUGIN_ID) / "plans"


def _persist_plan(plan_id: str, plan: dict[str, Any]) -> None:
    """把待确认计划写盘，供跨进程 CLI（agent plan → agent start）读取；失败不影响内存计划。"""
    try:
        directory = _plans_dir()
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / f"{plan_id}.json"
        tmp = directory / f".{plan_id}.tmp"
        tmp.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
        os.replace(str(tmp), str(target))
    except (OSError, TypeError, ValueError):
        pass


def _read_persisted_plan(plan_id: str) -> Optional[dict[str, Any]]:
    path = _plans_dir() / f"{plan_id}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    if not isinstance(data, dict) or not data.get("planId") or data.get("_started"):
        return None
    if int(data.get("expiresAt") or 0) <= _now():
        _remove_persisted_plan(plan_id)
        return None
    return data


def _remove_persisted_plan(plan_id: str) -> None:
    try:
        (_plans_dir() / f"{plan_id}.json").unlink()
    except OSError:
        pass


def get_plan(plan_id: str) -> Optional[dict[str, Any]]:
    with _PLANS_LOCK:
        _prune_plans_locked()
        pid = str(plan_id)
        plan = _PLANS.get(pid)
        if plan is None:
            plan = _read_persisted_plan(pid)
            if plan is not None:
                _PLANS[pid] = plan
        return copy.deepcopy(plan) if plan is not None else None


def cleanup_plans_for_tests() -> None:
    with _PLANS_LOCK:
        _PLANS.clear()
        try:
            for entry in _plans_dir().glob("*.json"):
                try:
                    entry.unlink()
                except OSError:
                    pass
        except OSError:
            pass


# --------------------------------------------------------------------------- #
# tar.gz 安全解压（独立 npm 包）
# --------------------------------------------------------------------------- #
def extract_tgz_safe(archive: Path | str, dest_root: Path | str) -> Path:
    """解压 npm tgz 到 dest_root：拒绝绝对路径/.. /链接/设备；限额；临时目录后原子替换。"""
    src = Path(archive)
    dest = Path(dest_root)
    dest.parent.mkdir(parents=True, exist_ok=True)
    staging = dest.parent / f".staging-{dest.name}-{uuid.uuid4().hex[:8]}"
    max_total = 256 * 1024 * 1024
    max_entries = 20000
    total = 0
    count = 0
    try:
        staging.mkdir(parents=True, exist_ok=False)
        with tarfile.open(str(src), "r:gz") as tar:
            for member in tar.getmembers():
                count += 1
                if count > max_entries:
                    raise InstallError("E_INSTALL_FAILED", "npm 包条目数超过安全上限")
                raw_name = str(member.name or "").replace("\\", "/")
                if not raw_name or raw_name.startswith("/") or "\x00" in raw_name:
                    raise InstallError("E_INSTALL_FAILED", "npm 包包含非法路径条目")
                pure = PurePosixPath(raw_name)
                if ".." in pure.parts or (pure.parts and ":" in pure.parts[0]):
                    raise InstallError("E_INSTALL_FAILED", "npm 包包含越界路径条目")
                if member.issym() or member.islnk() or member.isdev() or member.isfifo():
                    raise InstallError("E_INSTALL_FAILED", "npm 包包含链接/设备条目，拒绝解压")
                target = staging.joinpath(*pure.parts)
                try:
                    target.resolve().relative_to(staging.resolve())
                except ValueError:
                    raise InstallError("E_INSTALL_FAILED", "npm 包路径逃逸") from None
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                if not member.isfile():
                    continue
                total += int(member.size or 0)
                if total > max_total:
                    raise InstallError("E_INSTALL_FAILED", "npm 包解压体积超过安全上限")
                target.parent.mkdir(parents=True, exist_ok=True)
                source_file = tar.extractfile(member)
                if source_file is None:
                    continue
                with source_file, target.open("wb") as handle:
                    shutil.copyfileobj(source_file, handle, length=1024 * 1024)
                mode = 0o755 if (int(member.mode or 0) & 0o111) else 0o644
                try:
                    os.chmod(str(target), mode)
                except OSError:
                    pass
        if dest.exists():
            if dest.is_dir():
                shutil.rmtree(dest)
            else:
                dest.unlink()
        os.replace(str(staging), str(dest))
        return dest
    except InstallError:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    except (OSError, tarfile.TarError, ValueError) as exc:
        shutil.rmtree(staging, ignore_errors=True)
        raise InstallError("E_INSTALL_FAILED", sanitize_line(f"解压失败：{exc}", limit=300)) from None


# --------------------------------------------------------------------------- #
# 执行
# --------------------------------------------------------------------------- #
def _jlog(job_id: str, deps: Optional[dict[str, Any]], text: Any, *, level: str = "info") -> None:
    secrets = (deps or {}).get("secrets")
    jobs.append_log(job_id, text, level=level, secrets=secrets or ())


def _check_cancel(cancel_event: Optional[threading.Event]) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise InstallError("E_CANCELLED", "操作已取消")


def _run_step_cmd(
    argv: list[str],
    *,
    job_id: str,
    deps: Optional[dict[str, Any]],
    timeout: float,
    cancel_event: Optional[threading.Event],
    env: Optional[dict[str, str]] = None,
    cwd: Optional[str] = None,
) -> dict[str, Any]:
    runner = (deps or {}).get("run_command") or run_command
    secrets = (deps or {}).get("secrets") or ()
    _jlog(job_id, deps, "$ " + " ".join(str(item) for item in argv))

    def on_line(stream: str, line: str) -> None:
        _jlog(job_id, deps, line, level="stderr" if stream == "stderr" else "info")

    try:
        result = runner(
            list(argv),
            env=env,
            cwd=cwd,
            timeout=timeout,
            cancel_event=cancel_event,
            on_line=on_line,
            secrets=secrets,
        )
    except CommandCancelled:
        raise InstallError("E_CANCELLED", "操作已取消") from None
    except CommandTimeout as exc:
        raise InstallError("E_COMMAND_TIMEOUT", str(exc), details={"argv": argv[:2]}) from None
    except CommandError as exc:
        raise InstallError(exc.code, exc.message, exit_code=exc.exit_code) from None
    except OSError as exc:
        raise InstallError("E_INSTALL_FAILED", sanitize_line(f"无法执行命令：{exc}", limit=300)) from None
    if not isinstance(result, dict):
        result = {"exit_code": 1, "stdout_tail": "", "stderr_tail": ""}
    return result


def _download_progress(job_id: str):
    state = {"last": 0.0, "done": 0, "total": 0}

    def callback(done: int, total: int) -> None:
        state["done"] = int(done)
        state["total"] = int(total)
        now = time.monotonic()
        if now - state["last"] >= 0.15 or (total and done >= total):
            state["last"] = now
            jobs.update_job(job_id, bytesDone=int(done), bytesTotal=int(total))

    return callback


def _download_node_asset(
    plan: dict[str, Any],
    job_id: str,
    cancel_event: Optional[threading.Event],
    deps: Optional[dict[str, Any]],
    secrets: tuple[str, ...],
) -> dict[str, Any]:
    platform = plan["platform"]
    arch = plan["arch"]
    version = plan["resolvedVersion"]
    opts = _plan_opts(plan, "node")
    asset = sources.node_asset_for(platform, arch, version)
    filename = asset["filename"]
    candidates = sources.node_candidates(
        platform=platform,
        arch=arch,
        version=version,
        source_mode=opts["source_mode"],
        source_id=opts["source_id"],
        source_order=opts["source_order"],
    )
    dest = _downloads_dir() / filename
    download_fn = (deps or {}).get("download_with_fallback") or download_with_fallback
    expected_fn = (deps or {}).get("expected_sha256_for") or sources.expected_sha256_for
    attempts: list[dict[str, Any]] = []
    saw_checksum = False
    proxy = opts["proxy"]
    for candidate in candidates:
        _check_cancel(cancel_event)
        source = {"id": candidate["sourceId"], "base_url": candidate["base_url"]}
        try:
            expected, origin = expected_fn(
                source, version, filename, proxy=proxy
            )
        except SourceError as exc:
            if exc.code == "E_CHECKSUM_MISMATCH":
                saw_checksum = True
            attempts.append(
                {"sourceId": candidate["sourceId"], "code": exc.code, "error": sanitize_line(exc.message, limit=200)}
            )
            _jlog(job_id, deps, f"来源 {candidate['sourceId']} 不可用：{exc.message}", level="warn")
            continue
        _jlog(
            job_id,
            deps,
            f"下载 {filename}（来源 {candidate['sourceId']}，校验 {origin}）",
        )
        jobs.update_job(job_id, bytesDone=0, bytesTotal=0)
        try:
            result = download_fn(
                [{"sourceId": candidate["sourceId"], "url": candidate["url"]}],
                dest,
                expected_sha256=expected,
                proxy=proxy,
                cancel_event=cancel_event,
                progress_cb=_download_progress(job_id),
                timeout=300.0,
                stall_timeout=15.0,
            )
            _jlog(
                job_id,
                deps,
                f"下载完成 {filename}：{result.get('bytes', 0)} 字节，sha256={result.get('sha256', '')}（{origin}）",
            )
            return {
                "path": Path(result["path"]),
                "filename": filename,
                "sha256": result.get("sha256", ""),
                "sourceId": candidate["sourceId"],
                "origin": origin,
                "attempts": result.get("attempts", []),
            }
        except DownloadError as exc:
            if exc.code == "E_CANCELLED":
                raise InstallError("E_CANCELLED", "下载已取消") from None
            if exc.code == "E_CHECKSUM_MISMATCH":
                saw_checksum = True
            attempts.append(
                {"sourceId": candidate["sourceId"], "code": exc.code, "error": sanitize_line(exc.message, limit=200)}
            )
            _jlog(job_id, deps, f"来源 {candidate['sourceId']} 下载失败：{exc.message}", level="warn")
    details = {"attempts": attempts}
    if saw_checksum:
        raise InstallError("E_CHECKSUM_MISMATCH", "所有来源下载均未通过 SHA256 校验", details=details)
    raise InstallError("E_DOWNLOAD_FAILED", "所有来源均下载失败", details=details)


def _download_tarball_from_registries(
    plan: dict[str, Any],
    job_id: str,
    cancel_event: Optional[threading.Event],
    deps: Optional[dict[str, Any]],
    package: str,
    version: str,
    dest_name: str,
    secrets: tuple[str, ...],
) -> dict[str, Any]:
    opts = _plan_opts(plan, "npm")
    candidates = sources.npm_candidates(
        package,
        version,
        source_mode=opts["source_mode"],
        source_id=opts["source_id"],
        source_order=opts["source_order"],
        probe_package=package,
    )
    dest = _downloads_dir() / dest_name
    download_fn = (deps or {}).get("download_with_fallback") or download_with_fallback
    fetch_meta = (deps or {}).get("fetch_npm_metadata") or sources.fetch_npm_metadata
    proxy = opts["proxy"]
    attempts: list[dict[str, Any]] = []
    saw_checksum = False
    for cand in candidates:
        _check_cancel(cancel_event)
        source = {
            "id": cand["sourceId"],
            "base_url": cand["base_url"],
            "label": cand.get("label", ""),
            "is_official": cand.get("is_official", False),
        }
        try:
            meta = fetch_meta(source, package, version, proxy=proxy)
        except SourceError as exc:
            if exc.code == "E_CHECKSUM_MISMATCH":
                saw_checksum = True
            attempts.append(
                {"sourceId": cand["sourceId"], "code": exc.code, "error": sanitize_line(exc.message, limit=200)}
            )
            _jlog(job_id, deps, f"registry {cand['sourceId']} 元数据失败：{exc.message}", level="warn")
            continue
        _jlog(
            job_id,
            deps,
            f"下载 {package}@{meta.get('version')} tarball（registry {cand['sourceId']}，integrity 校验）",
        )
        jobs.update_job(job_id, bytesDone=0, bytesTotal=0)
        try:
            result = download_fn(
                [{"sourceId": cand["sourceId"], "url": meta["tarball"]}],
                dest,
                expected_integrity=meta["integrity"],
                proxy=proxy,
                cancel_event=cancel_event,
                progress_cb=_download_progress(job_id),
                timeout=300.0,
                stall_timeout=15.0,
            )
            _jlog(
                job_id,
                deps,
                f"下载完成 {dest_name}：{result.get('bytes', 0)} 字节（integrity 匹配）",
            )
            return {
                "path": Path(result["path"]),
                "meta": meta,
                "sourceId": cand["sourceId"],
            }
        except DownloadError as exc:
            if exc.code == "E_CANCELLED":
                raise InstallError("E_CANCELLED", "下载已取消") from None
            if exc.code == "E_CHECKSUM_MISMATCH":
                saw_checksum = True
            attempts.append(
                {"sourceId": cand["sourceId"], "code": exc.code, "error": sanitize_line(exc.message, limit=200)}
            )
            _jlog(job_id, deps, f"registry {cand['sourceId']} 下载失败：{exc.message}", level="warn")
    if saw_checksum:
        raise InstallError("E_CHECKSUM_MISMATCH", "npm 包 integrity 校验失败", details={"attempts": attempts})
    raise InstallError("E_DOWNLOAD_FAILED", f"所有 registry 均无法下载 {package}@{version}", details={"attempts": attempts})


def _npm_install_registry_loop(
    plan: dict[str, Any],
    runtime: dict[str, Any],
    job_id: str,
    cancel_event: Optional[threading.Event],
    deps: Optional[dict[str, Any]],
    package_spec: str,
    *,
    engine_strict: bool,
    secrets: tuple[str, ...],
) -> dict[str, Any]:
    registries = list(plan.get("registries") or ["https://registry.npmjs.org"])
    node_path = runtime["node_path"]
    npm_cli = runtime["npm_cli_js"]
    env = proc_util.merged_env()
    bin_dir = _node_bin_dir(node_path)
    if bin_dir:
        env = proc_util.prepend_path(env, bin_dir)
    attempts: list[dict[str, Any]] = []
    for registry_url in registries:
        _check_cancel(cancel_event)
        argv = [node_path, npm_cli, "install", "-g", package_spec, f"--registry={registry_url}", "--no-audit", "--no-fund"]
        if engine_strict:
            argv.append("--engine-strict")
        _jlog(job_id, deps, f"使用 registry {registry_url} 执行 npm install -g {package_spec}")
        result = _run_step_cmd(
            argv,
            job_id=job_id,
            deps=deps,
            timeout=600.0,
            cancel_event=cancel_event,
            env=env,
        )
        code = int(result.get("exit_code") or 0)
        if code == 0:
            return {"registry": registry_url, "exit_code": 0}
        attempts.append({"registry": registry_url, "exitCode": code})
        _jlog(
            job_id,
            deps,
            f"registry {registry_url} 安装失败（exit {code}），尝试下一候选",
            level="warn",
        )
        if len(attempts) < len(registries):
            continue
    raise InstallError(
        "E_INSTALL_FAILED",
        f"npm install -g {package_spec} 在所有 registry 均失败",
        details={"attempts": attempts},
        exit_code=int(attempts[-1]["exitCode"]) if attempts else None,
    )


def _verify_node_command(
    node_path: str,
    expected_version: str,
    *,
    job_id: str,
    deps: Optional[dict[str, Any]],
    cancel_event: Optional[threading.Event],
) -> None:
    result = _run_step_cmd(
        [node_path, "--version"], job_id=job_id, deps=deps, timeout=30.0, cancel_event=cancel_event
    )
    code = int(result.get("exit_code") or 0)
    output = (result.get("stdout_tail") or "") + "\n" + (result.get("stderr_tail") or "")
    if code != 0 or expected_version not in output:
        raise InstallError(
            "E_VERIFY_FAILED",
            f"Node 版本复核失败：期望包含 {expected_version}，输出 {sanitize_line(output.strip(), limit=160)!r}",
            exit_code=code,
        )


def _verify_dsh(
    runtime: dict[str, Any],
    package_dir: Path,
    entry_js: Path,
    job_id: str,
    cancel_event: Optional[threading.Event],
    deps: Optional[dict[str, Any]],
) -> dict[str, Any]:
    pkg = {}
    try:
        pkg = json.loads((package_dir / "package.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pkg = {}
    version = str(pkg.get("version") or "")
    if version != sources.DSH_PACKAGE_SPEC.rsplit("@", 1)[1]:
        raise InstallError(
            "E_VERIFY_FAILED",
            f"dsh package.json 版本不是 {sources.DSH_PACKAGE_SPEC.rsplit('@', 1)[1]}（实际 {version or '缺失'}）",
        )
    result = _run_step_cmd(
        [runtime["node_path"], str(entry_js), "--version"],
        job_id=job_id,
        deps=deps,
        timeout=30.0,
        cancel_event=cancel_event,
    )
    code = int(result.get("exit_code") or 0)
    output = (result.get("stdout_tail") or "") + "\n" + (result.get("stderr_tail") or "")
    if code != 0 or version not in output:
        raise InstallError(
            "E_VERIFY_FAILED",
            f"dsh --version 复核失败（exit {code}，输出 {sanitize_line(output.strip(), limit=160)!r}）",
            exit_code=code,
        )
    return {"version": version, "entry": str(entry_js), "packageDir": str(package_dir)}


def _verify_cli_package(
    target: str,
    package_dir: Path,
    node_path: str,
    job_id: str,
    cancel_event: Optional[threading.Event],
    deps: Optional[dict[str, Any]],
) -> dict[str, Any]:
    try:
        pkg = json.loads((package_dir / "package.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise InstallError("E_VERIFY_FAILED", f"{target} package.json 不存在或无法解析") from None
    version = str(pkg.get("version") or "")
    if not version:
        raise InstallError("E_VERIFY_FAILED", f"{target} package.json 缺少 version")
    # 可用原生/入口二进制时追加 --version 复核（真实安装一定存在；纯包装缺失时仍以 package.json 为准）
    candidates: list[list[str]] = []
    if target == "claude":
        for bin_name in ("claude.exe", "claude"):
            binary = package_dir / "bin" / bin_name
            if binary.is_file():
                candidates.append([str(binary), "--version"])
                break
    elif target == "codex":
        host_arch = env_probe.normalize_arch(
            os.environ.get("PROCESSOR_ARCHITECTURE")
            or (os.uname().machine if hasattr(os, "uname") else "x64")
        )
        vendor_windows = package_dir.parent / (
            "codex-win32-arm64" if host_arch == "arm64" else "codex-win32-x64"
        ) / "vendor" / (
            "aarch64-pc-windows-msvc" if host_arch == "arm64" else "x86_64-pc-windows-msvc"
        ) / "bin" / "codex.exe"
        vendor_mac = package_dir.parent / (
            "codex-darwin-arm64" if host_arch == "arm64" else "codex-darwin-x64"
        ) / "vendor" / (
            "aarch64-apple-darwin" if host_arch == "arm64" else "x86_64-apple-darwin"
        ) / "bin" / "codex"
        js_entry = package_dir / "bin" / "codex.js"
        for candidate in (vendor_windows, vendor_mac):
            if candidate.is_file():
                candidates.append([str(candidate), "--version"])
                break
        if not candidates and js_entry.is_file():
            candidates.append([node_path, str(js_entry), "--version"])
    verified_by = "package.json"
    if candidates:
        result = _run_step_cmd(
            candidates[0], job_id=job_id, deps=deps, timeout=30.0, cancel_event=cancel_event
        )
        code = int(result.get("exit_code") or 0)
        output = (result.get("stdout_tail") or "") + "\n" + (result.get("stderr_tail") or "")
        if code != 0:
            raise InstallError(
                "E_VERIFY_FAILED",
                f"{target} --version 复核失败（exit {code}）：{sanitize_line(output.strip(), limit=160)}",
                exit_code=code,
            )
        verified_by = "--version"
    return {"version": version, "packageDir": str(package_dir), "verifiedBy": verified_by}


def _blocked_exception(plan: dict[str, Any]) -> InstallError:
    code = str(plan.get("blockedCode") or "E_INSTALL_FAILED")
    message = str(plan.get("blockedMessage") or "安装计划被预检阻止")
    details: dict[str, Any] = {}
    hint = ""
    if code == "E_ELEVATION_REQUIRED":
        manual = plan.get("manual") or {}
        details = {
            "manualCommands": manual.get("commands") or [],
            "url": manual.get("url") or "",
            "wingetAlternative": manual.get("wingetAlternative") or "",
            "portableZip": manual.get("portableZip") or {},
            "rollback": (plan.get("rollback") or {}).get("commands") or [],
        }
        hint = "以管理员身份运行 toxlib，或按手动命令/官方链接安装"
    elif code == "E_NODE_VERSION_UNSUPPORTED":
        details = {"required": env_probe.DSH_NODE_ENGINE}
        hint = "先更新 Node 到 24.22.3（Windows MSI / macOS nvm 保守模式）"
    elif code == "E_NPM_NOT_FOUND":
        hint = "先更新/重装 Node（自带 npm），或安装独立 npm 包"
    elif code == "E_NODE_NOT_FOUND":
        hint = "先安装 Node 24.22.3"
    elif code == "E_NVM_NOT_FOUND":
        hint = "先安装 nvm，或手动安装 Node 24.22.3"
    elif code == "E_HERMES_NOT_FOUND":
        manual = plan.get("manual") or {}
        details = {"url": manual.get("url") or ""}
        hint = "通过官网入口下载 Hermes-Setup.exe（插件不自动静默安装）"
    return InstallError(code, message, hint=hint, details=details)


def _confirm_tokens_match(expected: Any, provided: Any) -> bool:
    """恒定时间比较任意 Unicode confirmToken（先编码 UTF-8，避免 compare_digest 的 ASCII 限制）。"""
    if not isinstance(provided, str) or not provided:
        return False
    expected_text = str(expected or "")
    if not expected_text:
        return False
    left = expected_text.encode("utf-8", "surrogatepass")
    right = provided.encode("utf-8", "surrogatepass")
    return hmac.compare_digest(left, right)


def start_plan(
    plan_id: Any,
    confirm_token: Any,
    *,
    deps: Optional[dict[str, Any]] = None,
    background: bool = True,
) -> dict[str, Any]:
    """校验 planId + confirmToken 并启动/同步执行；返回 job 快照。"""
    pid = str(plan_id or "").strip()
    if not pid:
        raise InstallError("E_PLAN_EXPIRED", "缺少 planId，请重新生成安装计划")
    with _START_LOCK:
        with _PLANS_LOCK:
            _prune_plans_locked()
            plan = _PLANS.get(pid)
            if plan is None:
                plan = _read_persisted_plan(pid)
                if plan is not None:
                    _PLANS[pid] = plan
            if plan is None or plan.get("_started"):
                raise InstallError("E_PLAN_EXPIRED", "安装计划不存在、已使用或已过期，请重新生成计划")
            if not _confirm_tokens_match(plan.get("confirmToken"), confirm_token):
                raise InstallError("E_CONFIRM_INVALID", "confirmToken 不匹配（请重新确认安装计划）")
            if plan.get("blocked"):
                raise _blocked_exception(plan)
            if jobs.is_busy():
                raise InstallError(
                    "E_INSTALL_BUSY",
                    "已有安装任务在运行，请等待完成或先取消",
                    hint="调用 install/cancel 后重试",
                )
            plan["_started"] = True
            _PLANS.pop(pid, None)
            _remove_persisted_plan(pid)
        job = jobs.create_job(plan)
        job_id = job["id"]
        cancel_event = jobs.cancel_event_for(job_id)
        plan_copy = copy.deepcopy(plan)
    if background:
        thread = threading.Thread(
            target=_execute_thread,
            args=(plan_copy, job_id, cancel_event, deps),
            daemon=True,
            name=f"agent-panel-install-{job_id}",
        )
        thread.start()
        return jobs.get_job(job_id) or job
    return execute_plan(plan_copy, job_id, cancel_event, deps=deps)


def _execute_thread(
    plan: dict[str, Any],
    job_id: str,
    cancel_event: threading.Event,
    deps: Optional[dict[str, Any]],
) -> None:
    try:
        execute_plan(plan, job_id, cancel_event, deps=deps)
    except Exception as exc:  # noqa: BLE001 - 线程兜底，避免静默
        try:
            jobs.finish_job(
                job_id,
                "failed",
                error_code="E_INSTALL_FAILED",
                error_message=sanitize_line(f"安装线程异常：{exc}", limit=300),
                rollback_hint="\n".join((plan.get("rollback") or {}).get("commands") or []),
            )
        except Exception:  # noqa: BLE001
            pass


def execute_plan(
    plan: dict[str, Any],
    job_id: str,
    cancel_event: Optional[threading.Event],
    *,
    deps: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """同步执行计划（内部也由后台线程调用）；成功/失败/取消均落终态并返回 job。"""
    secrets = tuple((deps or {}).get("secrets") or _default_secrets_material())
    # 把当前凭据脱敏材料注入 deps，确保日志 / 进度 / 错误在整条执行链都用同一份字面替换表
    runtime_deps = dict(deps or {})
    runtime_deps["secrets"] = secrets
    deps = runtime_deps
    rollback_commands = list((plan.get("rollback") or {}).get("commands") or [])
    rollback_hint = "\n".join(rollback_commands)
    target = plan.get("target")
    step_by_id = {str(item.get("id")): item for item in plan.get("steps") or []}
    result: dict[str, Any] = {}
    try:
        _check_cancel(cancel_event)
        jobs.update_job(job_id, phase="precheck", stepIndex=-1)
        steps = list(plan.get("steps") or [])

        def step_phase(step: dict[str, Any]) -> str:
            kind = step.get("type")
            if kind == "download":
                return "downloading"
            if kind == "verify":
                return "postverify"
            return "installing"

        def begin_step(index: int) -> dict[str, Any]:
            _check_cancel(cancel_event)
            step = steps[index]
            jobs.set_step(job_id, index, "running")
            jobs.update_job(job_id, phase=step_phase(step))
            _jlog(job_id, deps, f"[{index + 1}/{len(steps)}] {step.get('title') or step.get('id')}")
            return step

        def end_step(index: int) -> None:
            jobs.set_step(job_id, index, "done")

        if target == "node":
            platform = plan["platform"]
            version = plan["resolvedVersion"]
            if platform == "win32":
                if not _admin_check(deps):
                    raise _blocked_exception(plan)
                # 1) 下载
                step_index = 0
                begin_step(step_index)
                downloaded = _download_node_asset(plan, job_id, cancel_event, deps, secrets)
                end_step(step_index)
                # 2) MSI
                step_index = 1
                step = begin_step(step_index)
                argv = list(step.get("cmd") or [])
                argv = [str(item) for item in argv]
                # 把占位 <downloads>/file 展开成真实路径
                argv = [
                    str(downloaded["path"]) if item.startswith("<downloads>/") else item
                    for item in argv
                ]
                cmd_result = _run_step_cmd(
                    argv, job_id=job_id, deps=deps, timeout=900.0, cancel_event=cancel_event
                )
                code = int(cmd_result.get("exit_code") or 0)
                if code not in (0, 3010):
                    manual = plan.get("manual") or {}
                    if code == 740:
                        raise InstallError(
                            "E_ELEVATION_REQUIRED",
                            "MSI 安装需要管理员权限（退出码 740）",
                            hint="以管理员身份运行 toxlib 或手动执行 MSI",
                            details={
                                "manualCommands": manual.get("commands") or [],
                                "url": manual.get("url") or "",
                                "wingetAlternative": manual.get("wingetAlternative") or "",
                                "portableZip": manual.get("portableZip") or {},
                            },
                            exit_code=code,
                        )
                    raise InstallError(
                        "E_INSTALL_FAILED",
                        f"msiexec 安装失败（退出码 {code}）",
                        hint="可查看日志或按手动命令/官方链接安装",
                        details={
                            "exitCode": code,
                            "manualCommands": manual.get("commands") or [],
                            "url": manual.get("url") or "",
                            "wingetAlternative": manual.get("wingetAlternative") or "",
                        },
                        exit_code=code,
                    )
                end_step(step_index)
                # 3) 复核
                step_index = 2
                begin_step(step_index)
                program_files = os.environ.get("ProgramFiles") or "C:/Program Files"
                node_path = str(Path(program_files) / "nodejs" / "node.exe")
                _verify_node_command(
                    node_path,
                    version,
                    job_id=job_id,
                    deps=deps,
                    cancel_event=cancel_event,
                )
                end_step(step_index)
                result = {
                    "target": "node",
                    "resolvedVersion": version,
                    "installedPath": node_path,
                    "oldVersion": (plan.get("rollback") or {}).get("oldVersion"),
                    "sourceId": downloaded.get("sourceId"),
                }
            elif platform == "darwin":
                # 1) nvm install（保守模式）
                step_index = 0
                step = begin_step(step_index)
                cmd_result = _run_step_cmd(
                    list(step.get("cmd") or []),
                    job_id=job_id,
                    deps=deps,
                    timeout=900.0,
                    cancel_event=cancel_event,
                )
                code = int(cmd_result.get("exit_code") or 0)
                if code != 0:
                    raise InstallError(
                        "E_INSTALL_FAILED",
                        f"nvm install 失败（退出码 {code}）",
                        hint="检查网络或手动执行 nvm install",
                        exit_code=code,
                    )
                end_step(step_index)
                # 2) 复核
                step_index = 1
                step = begin_step(step_index)
                node_path = str((step.get("cmd") or [""])[0])
                _verify_node_command(
                    node_path,
                    version,
                    job_id=job_id,
                    deps=deps,
                    cancel_event=cancel_event,
                )
                end_step(step_index)
                result = {
                    "target": "node",
                    "resolvedVersion": version,
                    "installedPath": node_path,
                    "oldVersion": (plan.get("rollback") or {}).get("oldVersion"),
                }
            else:
                raise InstallError("E_UNSUPPORTED_PLATFORM", f"不支持的平台：{platform}")

        elif target == "npm":
            version = plan["resolvedVersion"]
            step_index = 0
            begin_step(step_index)
            downloaded = _download_tarball_from_registries(
                plan,
                job_id,
                cancel_event,
                deps,
                "npm",
                version,
                f"npm-{version}.tgz",
                secrets,
            )
            end_step(step_index)
            step_index = 1
            begin_step(step_index)
            tools_target = _tools_dir() / f"npm-{version}"
            extract_fn = (deps or {}).get("extract_tgz") or extract_tgz_safe
            extract_fn(downloaded["path"], tools_target)
            _jlog(job_id, deps, f"已解压 npm 到 {tools_target}")
            end_step(step_index)
            step_index = 2
            begin_step(step_index)
            prechecks_now = plan.get("prechecks") or []
            node_path = ""
            if prechecks_now and prechecks_now[0].get("id") == "node":
                node_path = str(prechecks_now[0].get("detail") or "")
            if not node_path:
                env_now = _probe(deps)
                node_path = str((env_now.get("node") or {}).get("path") or "")
            npm_cli_js = tools_target / "package" / "bin" / "npm-cli.js"
            if not node_path:
                raise InstallError("E_NODE_NOT_FOUND", "复核时未找到 Node")
            cmd_result = _run_step_cmd(
                [node_path, str(npm_cli_js), "--version"],
                job_id=job_id,
                deps=deps,
                timeout=30.0,
                cancel_event=cancel_event,
            )
            code = int(cmd_result.get("exit_code") or 0)
            output = (cmd_result.get("stdout_tail") or "") + "\n" + (cmd_result.get("stderr_tail") or "")
            if code != 0 or version not in output:
                raise InstallError(
                    "E_VERIFY_FAILED",
                    f"npm --version 复核失败（exit {code}，输出 {sanitize_line(output.strip(), limit=160)!r}）",
                    exit_code=code,
                )
            end_step(step_index)
            result = {
                "target": "npm",
                "resolvedVersion": version,
                "installedPath": str(npm_cli_js),
                "sourceId": downloaded.get("sourceId"),
            }

        elif target == "dsh":
            env_now = _probe(deps)
            opts = _plan_opts(plan, "npm")
            # 在运行时按最新环境重新解析 Node/npm
            node = env_now.get("node") or {}
            sat = env_probe.find_satisfying_node(env_now, env_probe.DSH_NODE_ENGINE)
            if not sat:
                raise InstallError(
                    "E_NODE_VERSION_UNSUPPORTED",
                    f"Node 不满足 dsh 引擎要求（当前 {node.get('version') or '未安装'}，要求 {env_probe.DSH_NODE_ENGINE}）",
                    hint="先更新 Node 到 24.22.3",
                    details={"current": node.get("version"), "required": env_probe.DSH_NODE_ENGINE},
                )
            node_path = sat["path"]
            state_dir = _state_dir()
            npm_cli = _resolve_npm_cli(node_path, plan["platform"], state_dir, env_now.get("npm"))
            if npm_cli is None:
                raise InstallError("E_NPM_NOT_FOUND", "未找到 npm-cli.js，无法安装 dsh")
            runtime = {
                "node_path": node_path,
                "node_version": sat.get("version"),
                "npm_cli_js": str(npm_cli),
                "prefix": _npm_prefix_for_node(node_path, plan["platform"], env_now),
            }
            package_dir = _npm_package_dir(runtime["prefix"], plan["platform"], sources.DSH_PACKAGE)
            entry_js = package_dir / "lib" / "bin.js"
            step_index = 0
            begin_step(step_index)
            install_info = _npm_install_registry_loop(
                plan,
                runtime,
                job_id,
                cancel_event,
                deps,
                sources.DSH_PACKAGE_SPEC,
                engine_strict=True,
                secrets=secrets,
            )
            end_step(step_index)
            step_index = 1
            begin_step(step_index)
            verified = _verify_dsh(
                runtime, package_dir, entry_js, job_id, cancel_event, deps
            )
            end_step(step_index)
            result = {
                "target": "dsh",
                "resolvedVersion": verified["version"],
                "installedPath": verified["entry"],
                "packageDir": verified["packageDir"],
                "registry": install_info.get("registry"),
                "oldVersion": (plan.get("rollback") or {}).get("oldVersion"),
                "nodePath": node_path,
                "prefix": runtime["prefix"],
            }

        elif target in ("claude", "codex"):
            env_now = _probe(deps)
            node = env_now.get("node") or {}
            if not (node.get("found") and node.get("path")):
                raise InstallError("E_NODE_NOT_FOUND", "未找到 Node，无法执行 npm 安装")
            node_path = node["path"]
            state_dir = _state_dir()
            npm_cli = _resolve_npm_cli(node_path, plan["platform"], state_dir, env_now.get("npm"))
            if npm_cli is None:
                raise InstallError("E_NPM_NOT_FOUND", "未找到 npm-cli.js，无法执行 npm 安装")
            runtime = {
                "node_path": node_path,
                "node_version": node.get("version"),
                "npm_cli_js": str(npm_cli),
                "prefix": _npm_prefix_for_node(node_path, plan["platform"], env_now),
            }
            package = _CLI_PACKAGES[target]
            spec = f"{package}@latest"
            package_dir = _npm_package_dir(runtime["prefix"], plan["platform"], package)
            step_index = 0
            begin_step(step_index)
            install_info = _npm_install_registry_loop(
                plan,
                runtime,
                job_id,
                cancel_event,
                deps,
                spec,
                engine_strict=False,
                secrets=secrets,
            )
            end_step(step_index)
            step_index = 1
            begin_step(step_index)
            verified = _verify_cli_package(
                target, package_dir, node_path, job_id, cancel_event, deps
            )
            end_step(step_index)
            result = {
                "target": target,
                "resolvedVersion": verified["version"],
                "installedPath": str(package_dir),
                "packageDir": verified["packageDir"],
                "verifiedBy": verified["verifiedBy"],
                "registry": install_info.get("registry"),
                "oldVersion": (plan.get("rollback") or {}).get("oldVersion"),
                "prefix": runtime["prefix"],
            }
        elif target == "hermes":
            if not steps:
                raise InstallError("E_HERMES_NOT_FOUND", "未检测到 Hermes，无法执行更新")
            step = begin_step(0)
            cmd_result = _run_step_cmd(
                list(step.get("cmd") or []),
                job_id=job_id,
                deps=deps,
                timeout=float(step.get("timeout_s") or 1800),
                cancel_event=cancel_event,
            )
            code = int(cmd_result.get("exit_code") or 0)
            if code != 0:
                raise InstallError(
                    "E_INSTALL_FAILED",
                    f"hermes update 失败（退出码 {code}）",
                    hint="查看日志或手动运行 hermes update --yes",
                    exit_code=code,
                )
            end_step(0)
            begin_step(1)
            env_now = _probe(deps)
            cli_now = _cli_info(env_now, "hermes")
            new_version = str(cli_now.get("version") or "")
            if not cli_now.get("found") or not new_version:
                raise InstallError(
                    "E_VERIFY_FAILED",
                    "Hermes 更新后未检测到可读版本（install-stamp.json / hermes-acp --version）",
                )
            end_step(1)
            result = {
                "target": "hermes",
                "resolvedVersion": new_version,
                "installedPath": str(cli_now.get("path") or ""),
                "oldVersion": (plan.get("rollback") or {}).get("oldVersion"),
                "updateCheck": "unknown",
            }
        else:
            raise InstallError("E_USAGE", f"未知安装目标：{target!r}")

        return jobs.finish_job(job_id, "done", exit_code=0, result=result, secrets=secrets) or {}
    except InstallError as exc:
        if exc.code == "E_CANCELLED":
            _jlog(job_id, deps, "任务已取消", level="warn")
            return jobs.finish_job(
                job_id,
                "cancelled",
                exit_code=None,
                error_code="E_CANCELLED",
                error_message="已取消",
                rollback_hint=rollback_hint or None,
                secrets=secrets,
            ) or {}
        _jlog(job_id, deps, f"任务失败：{exc.code} {exc.message}", level="error")
        return jobs.finish_job(
            job_id,
            "failed",
            exit_code=exc.exit_code,
            error_code=exc.code,
            error_message=exc.message,
            rollback_hint=rollback_hint or None,
            secrets=secrets,
        ) or {}
    except DownloadError as exc:
        code = "E_CANCELLED" if exc.code == "E_CANCELLED" else exc.code
        if code == "E_CANCELLED":
            return jobs.finish_job(
                job_id,
                "cancelled",
                error_code="E_CANCELLED",
                error_message="已取消",
                rollback_hint=rollback_hint or None,
                secrets=secrets,
            ) or {}
        _jlog(job_id, deps, f"下载失败：{code} {exc.message}", level="error")
        return jobs.finish_job(
            job_id,
            "failed",
            error_code=code,
            error_message=exc.message,
            rollback_hint=rollback_hint or None,
            secrets=secrets,
        ) or {}
    except SourceError as exc:
        _jlog(job_id, deps, f"来源错误：{exc.code} {exc.message}", level="error")
        return jobs.finish_job(
            job_id,
            "failed",
            error_code=exc.code,
            error_message=exc.message,
            rollback_hint=rollback_hint or None,
            secrets=secrets,
        ) or {}
    except Exception as exc:  # noqa: BLE001
        _jlog(job_id, deps, f"未预期错误：{exc}", level="error")
        return jobs.finish_job(
            job_id,
            "failed",
            error_code="E_INSTALL_FAILED",
            error_message=sanitize_line(str(exc), limit=300),
            rollback_hint=rollback_hint or None,
            secrets=secrets,
        ) or {}


def cancel_job(job_id: Any) -> bool:
    return jobs.cancel_job(str(job_id or ""))


__all__ = [
    "TARGETS",
    "ACTIONS",
    "InstallError",
    "is_user_admin",
    "build_plan",
    "get_plan",
    "start_plan",
    "execute_plan",
    "cancel_job",
    "extract_tgz_safe",
    "cleanup_plans_for_tests",
]
