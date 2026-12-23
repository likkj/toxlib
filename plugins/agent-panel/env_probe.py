"""环境探测（agent-panel，1.6.0）：Node / npm / Claude / Codex / dsh / Hermes。

纯标准库、只读：

- Windows：PATH、``%ProgramFiles%\\nodejs\\node.exe``、注册表/安装落点、npm 全局
  ``%APPDATA%\\npm``、``~/.local/bin``、``~/.claude/local``、Codex 原生安装目录；
- macOS：``~/.nvm/versions/node/*/bin/node`` + ``~/.nvm/alias/default`` 解析（不依赖
  非交互 PATH，不启动 zsh）、``~/.local/bin``、VS Code 扩展原生二进制等；
- npm：先看 ``<node_dir>/node_modules/npm/bin/npm-cli.js``（POSIX 再看
  ``<prefix>/lib/node_modules/npm/...``），再看插件状态目录 ``tools/`` 下的独立 npm；
- dsh：只认 npm 全局安装的 ``@deepseek-ai/dsh``（运行形态强制 0.3.0-rc.4），Desktop /
  DSH NEXT 仅报告只读存在性，不作为运行形态；**不接 cc-switch**；
- Hermes：PATH / HERMES_HOME / 平台默认（``%LOCALAPPDATA%\\hermes``、``~/.hermes``）/
  ``~/.local/bin`` 下的 hermes(.exe/.cmd) 与 hermes-acp(.exe/.cmd)；版本优先读
  ``install-stamp.json``（baseVersion → displayVersion），其次 ``hermes-acp --version``；
  **不调用 ``hermes --version``**（带被动联网更新检查）；Desktop 仅只读存在性；
- 不读取任何真实凭据正文。

测试可注入 ``runner`` / ``which`` / 路径覆盖，全部离线。
"""

from __future__ import annotations

import glob
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Optional

DSH_VERSION_PIN = "0.3.0-rc.4"
DSH_NODE_ENGINE = "^24.22.3 || >=26.13.1"
NODE_TARGET_VERSION = "24.22.3"
NODE_ROLLBACK_VERSION = "24.18.0"
NPM_STANDALONE_VERSION = "11.19.1"
CLI_IDS = ("claude", "codex", "dsh", "hermes")
ENV_CACHE_TTL_MS = 5000

_VERSION_FULL_RE = re.compile(r"v?(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)")
_SEMVER_DIR_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)")
_CRLF_RE = re.compile(r"[\x00\r\n]")

Runner = Callable[..., tuple[int, str, str]]
Which = Callable[[str, Optional[str]], Optional[str]]

_TARGET_BIN_NAMES = {
    "claude": ("claude", "claude.exe", "claude.cmd"),
    "codex": ("codex", "codex.exe", "codex.cmd"),
    "dsh": ("dsh", "dsh.exe", "dsh.cmd"),
    "hermes": (
        "hermes",
        "hermes.exe",
        "hermes.cmd",
        "hermes-acp",
        "hermes-acp.exe",
        "hermes-acp.cmd",
    ),
}


# --------------------------------------------------------------------------- #
# 版本工具
# --------------------------------------------------------------------------- #
def extract_version(text: Any) -> str:
    """从版本输出/路径中取第一个 semver 串（去 v 前缀）；取不到返回空串。"""
    if not text:
        return ""
    match = _VERSION_FULL_RE.search(str(text))
    return match.group(1) if match else ""


def parse_version(text: Any) -> tuple[int, int, int]:
    """解析为 (major, minor, patch)；失败返回 (0, 0, 0)。"""
    version = extract_version(text)
    if not version:
        return (0, 0, 0)
    base = version.split("-", 1)[0]
    parts = base.split(".")
    try:
        return (int(parts[0]), int(parts[1]), int(parts[2]))
    except (ValueError, IndexError):
        return (0, 0, 0)


def _semver_key(version: str) -> tuple[int, int, int]:
    return parse_version(version)


def _compare(a: tuple[int, int, int], b: tuple[int, int, int]) -> int:
    return (a > b) - (a < b)


def _parse_clause(clause: str) -> list[tuple[str, tuple[int, int, int]]]:
    tokens = clause.replace(",", " ").split()
    out: list[tuple[str, tuple[int, int, int]]] = []
    for token in tokens:
        token = token.strip()
        if not token:
            continue
        match = re.match(r"^(>=|<=|>|<|=|\^)?\s*v?(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)$", token)
        if not match:
            raise ValueError(f"无法解析的引擎约束：{token!r}")
        op = match.group(1) or "="
        out.append((op, parse_version(match.group(2))))
    return out


def satisfies_engine(version: Any, expr: str = DSH_NODE_ENGINE) -> bool:
    """判断 Node 版本是否满足引擎表达式（支持 ``||``、``^``、``>=`` 等）。

    例：``satisfies_engine('v24.22.3', '^24.22.3 || >=26.13.1') is True``。
    """
    parsed = parse_version(version)
    if parsed == (0, 0, 0) and not re.search(r"\d+\.\d+\.\d+", str(version or "")):
        return False
    if not str(expr or "").strip():
        return True
    for raw_clause in str(expr).split("||"):
        clause = raw_clause.strip()
        if not clause:
            continue
        try:
            constraints = _parse_clause(clause)
        except ValueError:
            return False
        ok = True
        for op, target in constraints:
            cmp = _compare(parsed, target)
            if op == "=":
                ok = cmp == 0
            elif op == ">=":
                ok = cmp >= 0
            elif op == ">":
                ok = cmp > 0
            elif op == "<=":
                ok = cmp <= 0
            elif op == "<":
                ok = cmp < 0
            elif op == "^":
                major = target[0]
                if major > 0:
                    ok = cmp >= 0 and parsed[0] == major
                elif target[1] > 0:
                    ok = cmp >= 0 and parsed[0] == 0 and parsed[1] == target[1]
                else:
                    ok = cmp >= 0 and parsed[:2] == (0, 0)
            if not ok:
                break
        if ok:
            return True
    return False


# --------------------------------------------------------------------------- #
# 默认子进程 runner（可注入替换）
# --------------------------------------------------------------------------- #
def default_runner(
    argv: list[str], *, timeout: float = 8.0, env: Optional[dict[str, str]] = None
) -> tuple[int, str, str]:
    """运行只读探测命令：无 shell、无 CR/LF 注入、Windows 无窗口、超时杀进程。"""
    args = [str(item) for item in argv]
    for item in args:
        if _CRLF_RE.search(item) or not item:
            raise ValueError("探测命令参数含控制字符")
    kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "timeout": max(0.1, float(timeout)),
        "shell": False,
    }
    if env is not None:
        kwargs["env"] = {str(k): str(v) for k, v in env.items()}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(args, **kwargs)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return (127, "", str(exc))
    return (
        int(proc.returncode if proc.returncode is not None else 127),
        (proc.stdout or b"").decode("utf-8", "replace"),
        (proc.stderr or b"").decode("utf-8", "replace"),
    )


def _run(runner: Optional[Runner], argv: list[str], *, timeout: float = 8.0,
         env: Optional[dict[str, str]] = None) -> tuple[int, str, str]:
    fn = runner or default_runner
    try:
        code, out, err = fn(list(argv), timeout=timeout, env=env)
    except Exception as exc:  # noqa: BLE001 - 探测失败不应抛出
        return (127, "", str(exc))
    return int(code), str(out or ""), str(err or "")


def _which(name: str, path: Optional[str] = None) -> Optional[str]:
    try:
        if path is not None:
            return shutil.which(name, path=path)
        return shutil.which(name)
    except Exception:  # noqa: BLE001
        return None


def _norm(path: Any) -> str:
    try:
        return os.path.normcase(os.path.normpath(str(path)))
    except Exception:  # noqa: BLE001
        return str(path)


def _dedupe_candidates(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for item in items:
        key = _norm(item.get("path", ""))
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


def _read_json(path: Path) -> Optional[dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError, UnicodeDecodeError):
        return None


def _read_plist_version(path: Path) -> Optional[str]:
    try:
        with path.open("rb") as handle:
            data = plistlib.load(handle)
        if isinstance(data, dict):
            value = data.get("CFBundleShortVersionString")
            if isinstance(value, str) and value:
                return value
    except (OSError, ValueError, plistlib.InvalidFileException):
        return None
    return None


def _is_file(path: Optional[Path]) -> bool:
    try:
        return bool(path) and path.is_file()
    except OSError:
        return False


# --------------------------------------------------------------------------- #
# Node 探测
# --------------------------------------------------------------------------- #
def _nvm_root(home: Path, env: dict[str, str]) -> Path:
    raw = str(env.get("NVM_DIR") or "").strip()
    if raw:
        return Path(raw).expanduser()
    return home / ".nvm"


def _resolve_nvm_alias(nvm_root: Path, alias_name: str = "default") -> Optional[str]:
    """解析 ``alias/<name>``：支持版本号、主/次版本前缀与别名跳转（最多 5 跳）。"""
    name = alias_name
    for _ in range(5):
        try:
            raw = (nvm_root / "alias" / name).read_text(encoding="utf-8").strip()
        except OSError:
            return None
        if not raw:
            return None
        raw = raw.split()[0].strip() if raw.split() else raw
        if raw.startswith("v") and _SEMVER_DIR_RE.match(raw):
            return raw.lstrip("v")
        if re.fullmatch(r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?", raw):
            return raw
        if re.fullmatch(r"\d+(?:\.\d+)?", raw):
            # 24 / 24.22 → 已安装的最高匹配版本
            versions = _nvm_versions(nvm_root)
            prefix = raw.split(".")
            matches = []
            for ver in versions:
                parts = ver.split("-", 1)[0].split(".")
                if len(parts) >= len(prefix) and parts[: len(prefix)] == prefix:
                    matches.append(ver)
            if matches:
                return max(matches, key=_semver_key)
            return None
        # 其他别名名（如 lts/*）继续跳转；避免自环
        if raw == name:
            return None
        name = raw
    return None


def _nvm_versions(nvm_root: Path) -> list[str]:
    base = nvm_root / "versions" / "node"
    versions: list[str] = []
    try:
        for entry in base.iterdir():
            name = entry.name
            match = _SEMVER_DIR_RE.match(name)
            if entry.is_dir() and match:
                versions.append(name.lstrip("v"))
    except OSError:
        return []
    versions.sort(key=_semver_key, reverse=True)
    return versions


def _read_windows_registry_node_paths(env: dict[str, str]) -> list[str]:
    """只读读取 HKLM Node.js InstallPath（真实 Windows 调用；测试传 env 时跳过）。"""
    if os.name != "nt":
        return []
    out: list[str] = []
    try:
        import winreg  # type: ignore

        for root, subkey, value_name in (
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Node.js", "InstallPath"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Node.js", "InstallPath"),
            (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Node.js", "InstallPath"),
        ):
            try:
                with winreg.OpenKey(root, subkey) as key:
                    value, _kind = winreg.QueryValueEx(key, value_name)
                if isinstance(value, str) and value.strip():
                    out.append(str(Path(value.strip()) / "node.exe"))
            except OSError:
                continue
    except Exception:  # noqa: BLE001
        return []
    return out


def _node_candidates(
    platform: str,
    *,
    env: dict[str, str],
    home: Path,
    appdata: Path,
    localappdata: Path,
    program_files: Path,
    registry_paths: Optional[list[str]] = None,
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []

    def add(path: Any, source: str, **extra: Any) -> None:
        if path:
            items.append({"path": str(path), "source": source, **extra})

    path_env = str(env.get("PATH") or "")
    if platform == "win32":
        found = _which("node", path_env)
        if found:
            add(found, "path")
        add(program_files / "nodejs" / "node.exe", "program_files", install_kind="msi")
        for reg_path in registry_paths or []:
            add(reg_path, "registry", install_kind="msi")
        program_files_x86 = str(env.get("ProgramFiles(x86)") or "").strip()
        if program_files_x86:
            add(Path(program_files_x86) / "nodejs" / "node.exe", "program_files_x86", install_kind="msi")
        nvm_home_raw = str(env.get("NVM_HOME") or "").strip()
        for nvm_base in (Path(nvm_home_raw) if nvm_home_raw else None, appdata / "nvm"):
            if not nvm_base:
                continue
            for version_dir in sorted(nvm_base.glob("v*"), reverse=True):
                if version_dir.is_dir():
                    add(version_dir / "node.exe", "nvm", install_kind="nvm")
        add(localappdata / "Programs" / "nodejs" / "node.exe", "local_programs")
        # winget 链接目录常见形态（只读存在性）
        add(localappdata / "Microsoft" / "WinGet" / "Links" / "node.exe", "winget_link")
    elif platform == "darwin":
        found = _which("node", path_env)
        if found:
            add(found, "path", install_kind="unknown")
        nvm_root = _nvm_root(home, env)
        default_version = _resolve_nvm_alias(nvm_root, "default")
        versions = _nvm_versions(nvm_root)
        if default_version and default_version in versions:
            versions = [default_version] + [v for v in versions if v != default_version]
        elif default_version:
            versions = [default_version] + versions
        for ver in versions:
            add(
                nvm_root / "versions" / "node" / f"v{ver}" / "bin" / "node",
                "nvm",
                install_kind="nvm",
                is_default=(ver == default_version),
            )
        add(home / ".local" / "bin" / "node", "local_bin")
        add(Path("/opt/homebrew/bin/node"), "homebrew")
        add(Path("/usr/local/bin/node"), "usr_local")
    else:
        found = _which("node", path_env)
        if found:
            add(found, "path")
    return _dedupe_candidates(items)


def find_node_candidates(platform: str, **kwargs: Any) -> list[Path]:
    """返回已存在且可执行的 node 候选绝对路径（供安装后/会话选择使用）。"""
    out: list[Path] = []
    for item in _node_candidates(platform, **kwargs):
        path = Path(item["path"])
        if _is_file(path):
            out.append(path)
    return out


def probe_node(
    platform: str,
    *,
    arch: str = "x64",
    env: Optional[dict[str, str]] = None,
    home: Optional[Path] = None,
    appdata: Optional[Path] = None,
    localappdata: Optional[Path] = None,
    program_files: Optional[Path] = None,
    runner: Optional[Runner] = None,
    registry_paths: Optional[list[str]] = None,
) -> dict[str, Any]:
    real_env = env is None
    env_map = dict(os.environ if env is None else env)
    home_path = Path(home) if home is not None else Path(env_map.get("HOME") or env_map.get("USERPROFILE") or Path.home())
    appdata_path = Path(appdata) if appdata is not None else Path(env_map.get("APPDATA") or (home_path / "AppData" / "Roaming"))
    local_path = Path(localappdata) if localappdata is not None else Path(env_map.get("LOCALAPPDATA") or (home_path / "AppData" / "Local"))
    program_path = Path(program_files) if program_files is not None else Path(env_map.get("ProgramFiles") or "C:/Program Files")

    reg_paths = registry_paths
    if reg_paths is None and platform == "win32" and real_env:
        reg_paths = _read_windows_registry_node_paths(env_map)
    raw_candidates = _node_candidates(
        platform,
        env=env_map,
        home=home_path,
        appdata=appdata_path,
        localappdata=local_path,
        program_files=program_path,
        registry_paths=reg_paths,
    )
    evaluated: list[dict[str, Any]] = []
    for item in raw_candidates:
        path = Path(item["path"])
        if not _is_file(path):
            continue
        code, out, _err = _run(runner, [str(path), "--version"], timeout=5.0)
        version = extract_version(out) or extract_version(_err)
        if code != 0 and not version:
            continue
        if not version:
            continue
        evaluated.append(
            {
                "path": str(path),
                "version": version,
                "source": item.get("source", ""),
                "install_kind": item.get("install_kind", "unknown"),
                "is_default": bool(item.get("is_default", False)),
            }
        )

    selected = evaluated[0] if evaluated else None
    # 去掉内部 install_kind 后作为公开 candidates
    public_candidates = [
        {
            "path": item["path"],
            "version": item["version"],
            "source": item["source"],
            "is_default": item["is_default"],
        }
        for item in evaluated
    ]
    version = selected["version"] if selected else None
    nvm_root = _nvm_root(home_path, env_map) if platform == "darwin" else None

    if platform == "win32":
        package_manager = "winget" if _which("winget", str(env_map.get("PATH") or "")) else "none"
    elif platform == "darwin":
        if nvm_root is not None and (nvm_root / "nvm.sh").is_file():
            package_manager = "nvm"
        elif _which("brew", str(env_map.get("PATH") or "")):
            package_manager = "brew"
        else:
            package_manager = "none"
    else:
        package_manager = "none"

    install_kind = selected.get("install_kind", "unknown") if selected else "unknown"
    if platform == "win32" and selected and install_kind == "unknown":
        lowered = selected["path"].replace("\\", "/").lower()
        if "program files/nodejs" in lowered:
            install_kind = "msi"
        elif "/nvm/" in lowered or "/.nvm/" in lowered:
            install_kind = "nvm"

    return {
        "found": selected is not None,
        "path": selected["path"] if selected else None,
        "version": version,
        "install_kind": install_kind,
        "package_manager": package_manager,
        "satisfies_dsh": bool(version and satisfies_engine(version, DSH_NODE_ENGINE)),
        "engine_required": DSH_NODE_ENGINE,
        "candidates": public_candidates,
        "nvm_dir": str(nvm_root) if nvm_root else None,
        "nvm_default_alias": (
            _resolve_nvm_alias(nvm_root, "default") if nvm_root is not None else None
        ),
    }


# --------------------------------------------------------------------------- #
# npm 探测
# --------------------------------------------------------------------------- #
def _npm_cli_for_node(node_path: Optional[str], platform: str) -> list[Path]:
    if not node_path:
        return []
    node_dir = Path(node_path).parent
    candidates: list[Path] = []
    if platform == "win32":
        candidates.append(node_dir / "node_modules" / "npm" / "bin" / "npm-cli.js")
        candidates.append(node_dir.parent / "lib" / "node_modules" / "npm" / "bin" / "npm-cli.js")
    else:
        # nvm POSIX：<prefix>/bin/node → <prefix>/lib/node_modules/npm/bin/npm-cli.js
        candidates.append(node_dir.parent / "lib" / "node_modules" / "npm" / "bin" / "npm-cli.js")
        candidates.append(node_dir / "node_modules" / "npm" / "bin" / "npm-cli.js")
        candidates.append(node_dir.parent / "libexec" / "lib" / "node_modules" / "npm" / "bin" / "npm-cli.js")
    return candidates


def _standalone_npm_clis(state_dir: Optional[Path]) -> list[tuple[str, Path]]:
    if state_dir is None:
        return []
    out: list[tuple[str, Path]] = []
    tools = state_dir / "tools"
    try:
        entries = sorted(tools.iterdir(), key=lambda item: item.name, reverse=True)
    except OSError:
        return []
    for entry in entries:
        name = entry.name
        if not name.startswith("npm-"):
            continue
        cli = entry / "package" / "bin" / "npm-cli.js"
        if cli.is_file():
            out.append((name[len("npm-"):], cli))
    return out


def probe_npm(
    node: dict[str, Any],
    *,
    platform: str,
    env: Optional[dict[str, str]] = None,
    home: Optional[Path] = None,
    appdata: Optional[Path] = None,
    state_dir: Optional[Path] = None,
    runner: Optional[Runner] = None,
) -> dict[str, Any]:
    env_map = dict(os.environ if env is None else env)
    home_path = Path(home) if home is not None else Path(env_map.get("HOME") or env_map.get("USERPROFILE") or Path.home())
    appdata_path = Path(appdata) if appdata is not None else Path(env_map.get("APPDATA") or (home_path / "AppData" / "Roaming"))
    node_path = node.get("path") if isinstance(node, dict) else None
    node_version = node.get("version") if isinstance(node, dict) else None

    source = "missing"
    cli_js: Optional[Path] = None
    for candidate in _npm_cli_for_node(node_path, platform):
        if candidate.is_file():
            cli_js = candidate
            source = "node_bundled"
            break
    if cli_js is None:
        standalone = _standalone_npm_clis(Path(state_dir) if state_dir else None)
        if standalone:
            _ver, cli_js = standalone[0]
            source = "standalone"

    version: Optional[str] = None
    if cli_js is not None and node_path:
        code, out, _err = _run(runner, [str(node_path), str(cli_js), "--version"], timeout=8.0)
        if code == 0:
            version = extract_version(out)
        if not version:
            # 版本读不出时用 package.json 兜底（npm 包根 package.json）
            pkg = _read_json(cli_js.parent.parent / "package.json")
            if pkg and isinstance(pkg.get("version"), str):
                version = extract_version(pkg["version"])

    path_env = str(env_map.get("PATH") or "")
    path_in_env = bool(_which("npm", path_env) or _which("npm.cmd", path_env))

    # prefix：npm 全局安装根（nvm 为版本目录；Windows 为 %APPDATA%/npm）
    prefix: Optional[str] = None
    prefix_override = False
    if cli_js is not None and source == "node_bundled":
        if platform == "win32":
            prefix = str(appdata_path / "npm")
        else:
            # <prefix>/lib/node_modules/npm/bin/npm-cli.js → prefix = cli_js.parents[4]
            try:
                prefix = str(cli_js.parents[4])
            except IndexError:
                prefix = None
    elif node_path:
        if platform == "win32":
            prefix = str(appdata_path / "npm")
        else:
            node_dir = Path(node_path).parent
            prefix = str(node_dir.parent if node_dir.name == "bin" else node_dir)
    env_prefix = str(env_map.get("NPM_CONFIG_PREFIX") or "").strip()
    if env_prefix:
        prefix = env_prefix
        prefix_override = True

    found = cli_js is not None and bool(version) and bool(node_path)
    return {
        "found": bool(found),
        "version": version if found else None,
        "path": str(cli_js) if cli_js else None,
        "cli_js": str(cli_js) if cli_js else None,
        "prefix": prefix,
        "source": source if found else ("standalone" if cli_js else "missing"),
        "path_in_env": path_in_env,
        "node_path": node_path,
        "node_version": node_version,
        "prefix_override": prefix_override,
    }


def npm_global_package_dir(npm: dict[str, Any], package: str, platform: str) -> Optional[Path]:
    """npm 全局 node_modules 下某个包的目录（Windows ``prefix/node_modules``，POSIX 视 prefix 形态）。"""
    prefix = npm.get("prefix")
    if not prefix:
        return None
    base = Path(prefix)
    candidates: list[Path] = []
    if platform == "win32":
        candidates.append(base / "node_modules" / package)
    else:
        candidates.append(base / "lib" / "node_modules" / package)
        candidates.append(base / "node_modules" / package)
    # 若 prefix 本身以 lib 结尾（极端情况）
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    return candidates[0] if candidates else None


# --------------------------------------------------------------------------- #
# CLI 探测
# --------------------------------------------------------------------------- #
def _npm_roots(npm: dict[str, Any], platform: str) -> list[Path]:
    prefix = npm.get("prefix") if isinstance(npm, dict) else None
    if not prefix:
        return []
    base = Path(prefix)
    roots: list[Path] = []
    if platform == "win32":
        roots.append(base / "node_modules")
    else:
        roots.append(base / "lib" / "node_modules")
        roots.append(base / "node_modules")
    return roots


def _cli_version_from_package(pkg_dir: Path) -> Optional[str]:
    data = _read_json(pkg_dir / "package.json")
    if data and isinstance(data.get("version"), str):
        return extract_version(data["version"]) or None
    return None


def _cli_candidates(
    cli_id: str,
    platform: str,
    *,
    arch: str,
    env: dict[str, str],
    home: Path,
    localappdata: Path,
    appdata: Path,
    npm: dict[str, Any],
    configured_path: str,
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []

    def add(path: Any, source: str, **extra: Any) -> None:
        if path:
            items.append({"path": str(path), "source": source, **extra})

    # 1) 配置的显式 cliPath
    if configured_path:
        cfg = Path(configured_path).expanduser()
        if cfg.is_file():
            add(cfg, "configured")

    # 2) 包管理器 / npm 全局落点
    npm_roots = _npm_roots(npm, platform)
    path_env = str(env.get("PATH") or "")
    if cli_id == "claude":
        for root in npm_roots:
            pkg_dir = root / "@anthropic-ai" / "claude-code"
            version = _cli_version_from_package(pkg_dir)
            for candidate in (
                pkg_dir / "bin" / "claude.exe",
                pkg_dir / "bin" / "claude",
            ):
                if candidate.is_file():
                    add(candidate, "npm", version_hint=version, package_root=pkg_dir)
            if platform == "darwin":
                # nvm 下 <prefix>/bin/claude 软链
                if len(root.parents) > 1:
                    prefix_bin = root.parents[1] / "bin" / "claude"
                    if prefix_bin.is_file() and version:
                        add(prefix_bin, "npm", version_hint=version, package_root=pkg_dir)
            elif platform == "win32":
                add(root.parent / "claude.cmd", "npm_wrapper", version_hint=version, package_root=pkg_dir)
        local_bin = home / ".local" / "bin" / ("claude.exe" if platform == "win32" else "claude")
        add(local_bin, "local_bin")
        if platform == "win32":
            add(home / ".claude" / "local" / "claude.exe", "local_claude")
            add(home / ".claude" / "local" / "claude", "local_claude")
        else:
            for base in (Path("/usr/local/bin/claude"), Path("/opt/homebrew/bin/claude")):
                add(base, "system")
            try:
                for ext in sorted((home / ".vscode" / "extensions").glob("anthropic.claude-code-*"), reverse=True):
                    for rel in (
                        ("resources", "native-binary", "claude"),
                        ("resources", "native-binary", "claude.exe"),
                    ):
                        add(ext.joinpath(*rel), "vscode_extension")
            except OSError:
                pass
    elif cli_id == "codex":
        for root in npm_roots:
            pkg_dir = root / "@openai" / "codex"
            version = _cli_version_from_package(pkg_dir)
            if platform == "win32":
                arch_pkg = (
                    "@openai/codex-win32-arm64/vendor/aarch64-pc-windows-msvc/bin/codex.exe"
                    if arch == "arm64"
                    else "@openai/codex-win32-x64/vendor/x86_64-pc-windows-msvc/bin/codex.exe"
                )
                add(root / arch_pkg, "npm", version_hint=version, package_root=pkg_dir)
                add(pkg_dir / "bin" / "codex.exe", "npm", version_hint=version, package_root=pkg_dir)
                add(pkg_dir / "bin" / "codex.js", "npm_node", version_hint=version, package_root=pkg_dir)
                add(root.parent / "codex.cmd", "npm_wrapper", version_hint=version, package_root=pkg_dir)
            else:
                arch_pkg = (
                    "@openai/codex-darwin-arm64/vendor/aarch64-apple-darwin/bin/codex"
                    if arch == "arm64"
                    else "@openai/codex-darwin-x64/vendor/x86_64-apple-darwin/bin/codex"
                )
                add(root / arch_pkg, "npm", version_hint=version, package_root=pkg_dir)
                add(root / "@openai" / "codex" / "bin" / "codex.js", "npm_node", version_hint=version, package_root=pkg_dir)
                if len(root.parents) > 1:
                    prefix_bin = root.parents[1] / "bin" / "codex"
                    if prefix_bin.is_file():
                        add(prefix_bin, "npm", version_hint=version, package_root=pkg_dir)
        local_bin = home / ".local" / "bin" / ("codex.exe" if platform == "win32" else "codex")
        add(local_bin, "local_bin")
        if platform == "win32":
            codex_install_dir = str(env.get("CODEX_INSTALL_DIR") or "").strip()
            if codex_install_dir:
                # 按 b-1225：该目录要求同时存在 codex.exe 与 codex-code-mode-host.exe
                base = Path(codex_install_dir)
                add(base / "codex.exe", "codex_install_dir")
            add(localappdata / "Programs" / "OpenAI" / "Codex" / "bin" / "codex.exe", "native_windows")
            add(localappdata / "Programs" / "Codex" / "bin" / "codex.exe", "native_windows")
            try:
                version_dirs = [
                    p for p in (localappdata / "OpenAI" / "Codex" / "bin").glob("*") if p.is_dir()
                ]
                version_dirs.sort(key=lambda p: p.stat().st_mtime, reverse=True)
                for vdir in version_dirs[:4]:
                    add(vdir / "codex.exe", "native_windows")
            except OSError:
                pass
        else:
            for rel in (
                ("Applications", "Codex.app", "Contents", "Resources", "codex"),
                ("Applications", "Codex.app", "Contents", "Resources", "codex-cli", "bin", "codex"),
                ("Applications", "ChatGPT.app", "Contents", "Resources", "codex"),
                ("Applications", "ChatGPT.app", "Contents", "Resources", "codex-cli", "bin", "codex"),
                ("Applications", "ChatGPT.app", "Contents", "Resources", "codex-cli", "CodexCLI.app", "Contents", "MacOS", "codex"),
            ):
                add(home.joinpath(*rel), "native_mac")
            for rel in (
                ("Applications", "Codex.app", "Contents", "Resources", "codex"),
                ("Applications", "ChatGPT.app", "Contents", "Resources", "codex"),
            ):
                add(Path("/").joinpath(*rel), "native_mac")
    elif cli_id == "dsh":
        for root in npm_roots:
            pkg_dir = root / "@deepseek-ai" / "dsh"
            version = _cli_version_from_package(pkg_dir)
            entry = pkg_dir / "lib" / "bin.js"
            if entry.is_file():
                add(entry, "npm", version_hint=version, package_root=pkg_dir, kind="dsh_npm")
            if platform == "darwin":
                if len(root.parents) > 1:
                    prefix_bin = root.parents[1] / "bin" / "dsh"
                    if prefix_bin.is_file():
                        add(prefix_bin, "npm_wrapper", version_hint=version, package_root=pkg_dir)
            elif platform == "win32":
                add(root.parent / "dsh.cmd", "npm_wrapper", version_hint=version, package_root=pkg_dir)
        # 不接 Desktop/DSH NEXT 作为运行形态；Desktop 仅另由 probe_desktop_dsh 报告只读信息
    elif cli_id == "hermes":
        # Hermes：HERMES_HOME / 平台默认安装目录（%LOCALAPPDATA%\hermes 或 ~/.hermes）+
        # ~/.local/bin；版本优先读 install-stamp.json，其次 hermes-acp --version（不跑 hermes --version）
        bin_names = (
            ("hermes.exe", "hermes.cmd", "hermes-acp.exe", "hermes-acp.cmd")
            if platform == "win32"
            else ("hermes", "hermes-acp")
        )
        for base in _hermes_home_dirs(
            platform, env=env, home=home, localappdata=localappdata
        ):
            for name in bin_names:
                add(base / "bin" / name, "hermes_home")
        for name in bin_names:
            add(home / ".local" / "bin" / name, "local_bin")

    # 3) PATH 查找（dsh 的 PATH 可执行文件仍映射到 bundle 入口）
    for name in _TARGET_BIN_NAMES[cli_id]:
        found = _which(name, path_env)
        if found:
            add(found, "path")
            break
    return _dedupe_candidates(items)


def _evaluate_cli_candidate(
    cli_id: str,
    item: dict[str, Any],
    *,
    platform: str,
    arch: str,
    env: dict[str, str],
    home: Path,
    runner: Optional[Runner],
) -> Optional[dict[str, Any]]:
    path = Path(item["path"])
    if not path.is_file():
        return None
    source = str(item.get("source") or "")
    version_hint = item.get("version_hint")
    kind = item.get("kind", "")
    package_root = item.get("package_root")

    # 由 npm 包元数据直接确定入口与版本（避免执行 .cmd）
    if cli_id == "dsh" and source == "npm":
        if not version_hint:
            return None
        return {
            "path": str(path),
            "version": version_hint,
            "source": "npm",
            "kind": "dsh_npm",
            "package_root": str(package_root) if package_root else str(path.parents[1]),
        }
    if cli_id == "dsh" and source in ("path", "configured", "npm_wrapper"):
        # 找到 dsh.cmd / PATH shim：尝试回溯到 npm 包的 lib/bin.js + package.json
        resolved = _resolve_dsh_bin_from_wrapper(path, platform=platform, env=env, home=home)
        if resolved is not None:
            return resolved
        if source == "configured":
            # 显式配置的可执行文件：运行 --version 获取版本（不假定 npm 包）
            code, out, err = _run(runner, _probe_argv(path, platform), timeout=8.0)
            version = extract_version(out) or extract_version(err)
            if version:
                return {
                    "path": str(path),
                    "version": version,
                    "source": "configured",
                    "kind": "dsh_bin",
                    "package_root": None,
                }
        return None

    if cli_id == "hermes":
        # 版本优先读 HERMES_HOME / 安装目录 install-stamp.json；其次 hermes-acp --version。
        # 明确不调用 `hermes --version`（会触发被动联网更新检查，可能很慢）。
        local = Path(env.get("LOCALAPPDATA") or (home / "AppData" / "Local"))
        version, stamp_path = _hermes_stamp_version(
            platform, env=env, home=home, localappdata=local, candidate=path
        )
        if not version:
            acp = _hermes_acp_candidate(path)
            if acp is not None:
                code, out, err = _run(runner, _probe_argv(acp, platform), timeout=8.0)
                version = extract_version(out) or extract_version(err)
        if not version:
            return None
        return {
            "path": str(path),
            "version": version,
            "source": source,
            "kind": "hermes_acp" if path.name.lower().startswith("hermes-acp") else "executable",
            "package_root": str(stamp_path.parent) if stamp_path else None,
        }

    if cli_id == "dsh" and kind == "dsh_npm":
        if version_hint:
            return {
                "path": str(path),
                "version": version_hint,
                "source": source,
                "kind": "dsh_npm",
                "package_root": str(package_root) if package_root else None,
            }
        return None

    # claude / codex
    if source == "npm_node":
        # .js 入口需 Node 运行，不能直接当可执行文件探测版本；用它做兜底入口。
        if not version_hint:
            return None
        return {
            "path": str(path),
            "version": version_hint,
            "source": "npm",
            "kind": "node_entry",
            "package_root": str(package_root) if package_root else None,
        }
    version = version_hint
    if not version:
        code, out, err = _run(runner, _probe_argv(path, platform), timeout=8.0)
        if code != 0 and not out.strip():
            # 有些可执行文件 --version 退出码非 0 但 stderr 带版本；再取一次
            version = extract_version(err)
            if not version:
                return None
        else:
            version = extract_version(out) or extract_version(err)
    if not version:
        return None
    return {
        "path": str(path),
        "version": version,
        "source": source,
        "kind": "executable",
        "package_root": str(package_root) if package_root else None,
    }


def _probe_argv(path: Path, platform: str) -> list[str]:
    if platform == "win32" and path.suffix.lower() in (".cmd", ".bat"):
        return [str(env_comspec()), "/d", "/s", "/c", f'"{path}" --version']
    return [str(path), "--version"]


def env_comspec() -> str:
    return os.environ.get("ComSpec") or "cmd.exe"


def _resolve_dsh_bin_from_wrapper(
    wrapper: Path, *, platform: str, env: dict[str, str], home: Path
) -> Optional[dict[str, Any]]:
    """从 dsh.cmd / PATH shim 回溯 ``@deepseek-ai/dsh/lib/bin.js``。"""
    roots: list[Path] = []
    if platform == "win32":
        appdata = Path(env.get("APPDATA") or (home / "AppData" / "Roaming"))
        roots.append(appdata / "npm" / "node_modules")
        roots.append(wrapper.parent / "node_modules")
        roots.append(wrapper.parent.parent / "node_modules")
    else:
        roots.append(wrapper.parent.parent / "lib" / "node_modules")
        nvm_root = _nvm_root(home, env)
        for ver in _nvm_versions(nvm_root):
            roots.append(nvm_root / "versions" / "node" / f"v{ver}" / "lib" / "node_modules")
    seen: set[str] = set()
    for root in roots:
        key = _norm(root)
        if key in seen:
            continue
        seen.add(key)
        pkg_dir = root / "@deepseek-ai" / "dsh"
        entry = pkg_dir / "lib" / "bin.js"
        version = _cli_version_from_package(pkg_dir)
        if entry.is_file() and version:
            return {
                "path": str(entry),
                "version": version,
                "source": "npm",
                "kind": "dsh_npm",
                "package_root": str(pkg_dir),
            }
    return None


def probe_desktop_dsh(
    platform: str,
    *,
    env: dict[str, str],
    home: Path,
    localappdata: Path,
    runner: Optional[Runner] = None,
) -> dict[str, Any]:
    """只读报告 Desktop / DSH NEXT 存在性（不作为运行形态、不修改/不卸载）。"""
    if platform == "win32":
        candidates = [
            localappdata / "Programs" / "DeepSeek Harness" / "resources" / "runtime" / "cli" / "bin" / "dsh.cmd",
            localappdata / "Programs" / "DeepSeek Harness" / "DeepSeek Harness.exe",
        ]
        for path in candidates:
            if path.is_file():
                version: Optional[str] = None
                if path.suffix.lower() == ".cmd":
                    code, out, err = _run(runner, _probe_argv(path, platform), timeout=10.0)
                    version = extract_version(out) or extract_version(err) or None
                return {
                    "found": True,
                    "path": str(path),
                    "version": version,
                    "note": "Desktop 仅只读展示；agent-panel 运行形态固定为 npm @deepseek-ai/dsh@0.3.0-rc.4",
                }
        return {"found": False, "path": None, "version": None}
    if platform == "darwin":
        for app_path in (
            home / "Applications" / "DSH NEXT.app",
            home / "Applications" / "DeepSeek Harness.app",
            Path("/Applications/DeepSeek Harness.app"),
            Path("/Applications/DSH NEXT.app"),
        ):
            if app_path.is_dir():
                version = _read_plist_version(app_path / "Contents" / "Info.plist")
                return {
                    "found": True,
                    "path": str(app_path),
                    "version": version,
                    "note": "DSH NEXT/Desktop 仅只读展示；运行形态固定为 npm @deepseek-ai/dsh@0.3.0-rc.4",
                }
        return {"found": False, "path": None, "version": None}
    return {"found": False, "path": None, "version": None}


def _winreg_query_value(winreg_mod: Any, root: Any, subkey: str, value_name: str) -> str:
    try:
        with winreg_mod.OpenKey(root, subkey) as key:
            value, _kind = winreg_mod.QueryValueEx(key, value_name)
        return str(value) if isinstance(value, (str, int)) and str(value).strip() else ""
    except OSError:
        return ""


def _winreg_enum_subkeys(winreg_mod: Any, root: Any, subkey: str) -> list[str]:
    names: list[str] = []
    try:
        with winreg_mod.OpenKey(root, subkey) as key:
            index = 0
            while True:
                try:
                    names.append(winreg_mod.EnumKey(key, index))
                except OSError:
                    break
                index += 1
    except OSError:
        return []
    return names


def _read_cc_switch_registry_entries() -> list[dict[str, Any]]:
    """只读读取 Windows 注册表：CC Switch 卸载项 + App Paths（不读配置/数据库）。"""
    if os.name != "nt":
        return []
    try:
        import winreg  # type: ignore
    except ImportError:
        return []
    entries: list[dict[str, Any]] = []
    try:
        roots = [
            ("HKCU", winreg.HKEY_CURRENT_USER),
            ("HKLM", winreg.HKEY_LOCAL_MACHINE),
        ]
        uninstall_bases = (
            r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
            r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
        )
        for root_name, root in roots:
            for base in uninstall_bases:
                for sub in _winreg_enum_subkeys(winreg, root, base):
                    key_path = base + "\\" + sub
                    display_name = _winreg_query_value(winreg, root, key_path, "DisplayName").strip()
                    if not display_name:
                        continue
                    lowered = display_name.casefold()
                    if not (lowered == "cc switch" or lowered.startswith("cc switch")):
                        continue
                    entries.append(
                        {
                            "source": "registry",
                            "registry_root": root_name,
                            "registry_key": key_path,
                            "display_name": display_name,
                            "display_version": _winreg_query_value(
                                winreg, root, key_path, "DisplayVersion"
                            ).strip(),
                            "install_location": _winreg_query_value(
                                winreg, root, key_path, "InstallLocation"
                            ).strip(),
                            "display_icon": _winreg_query_value(
                                winreg, root, key_path, "DisplayIcon"
                            ).strip(),
                            "uninstall_string": _winreg_query_value(
                                winreg, root, key_path, "UninstallString"
                            ).strip(),
                        }
                    )
        app_path_templates = (
            r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe}",
            r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\App Paths\{exe}",
        )
        for root_name, root in roots:
            for template in app_path_templates:
                for exe_name in ("cc-switch.exe", "CC Switch.exe"):
                    subkey = template.format(exe=exe_name)
                    value = _winreg_query_value(winreg, root, subkey, "").strip()
                    if not value:
                        value = _winreg_query_value(winreg, root, subkey, "Path").strip()
                    if value:
                        entries.append(
                            {
                                "source": "app_paths",
                                "registry_root": root_name,
                                "registry_key": subkey,
                                "path": value,
                                "display_name": "CC Switch",
                            }
                        )
    except Exception:  # noqa: BLE001 - 注册表读取失败不影响其它候选
        return entries
    return entries


def _strip_registry_exe(raw: Any) -> Optional[Path]:
    """解析注册表里的 DisplayIcon / UninstallString / App Paths 路径（去引号、参数与 ",0"）。"""
    text = str(raw or "").strip()
    if not text:
        return None
    if text.startswith('"'):
        end = text.find('"', 1)
        if end > 1:
            text = text[1:end]
    else:
        match = re.match(r"([A-Za-z]:\\[^,]*?\.exe)(?:$|[\s,])", text, flags=re.I)
        if match:
            text = match.group(1)
        else:
            text = text.split(",", 1)[0].strip()
    text = text.strip().strip('"')
    if not text.lower().endswith(".exe"):
        return None
    return Path(text)


def _cc_switch_registry_candidates(
    entries: list[dict[str, Any]],
) -> list[tuple[Path, str, Optional[str]]]:
    """把注册表条目解析为 (exe 路径, source, 预取版本) 候选（不执行 GUI exe）。"""
    out: list[tuple[Path, str, Optional[str]]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        source = "app_paths" if str(entry.get("source") or "") == "app_paths" else "registry"
        display_name = str(entry.get("display_name") or "").strip().casefold()
        if source == "registry" and display_name and not (
            display_name == "cc switch" or display_name.startswith("cc switch")
        ):
            continue
        version_raw = str(entry.get("display_version") or "").strip()
        version = extract_version(version_raw) or (version_raw or None)
        if source == "app_paths":
            path = _strip_registry_exe(entry.get("path"))
            if path and _is_file(path):
                out.append((path, "app_paths", version))
            continue
        install_location = str(entry.get("install_location") or "").strip().strip('"')
        found: Optional[Path] = None
        if install_location:
            base = Path(install_location)
            for name in ("cc-switch.exe", "CC Switch.exe"):
                cand = base / name
                if _is_file(cand):
                    found = cand
                    break
            if found is None and base.suffix.lower() == ".exe" and _is_file(base):
                found = base
        if found is None:
            for field, allow_any in (("display_icon", True), ("uninstall_string", False)):
                path = _strip_registry_exe(entry.get(field))
                if not path or not _is_file(path):
                    continue
                lowered = path.name.casefold()
                if "unins" in lowered:
                    continue
                if allow_any or "cc-switch" in lowered or "cc switch" in lowered:
                    found = path
                    break
        if found is not None:
            out.append((found, source, version))
    return out


def probe_cc_switch(
    platform: str,
    *,
    env: Optional[dict[str, str]] = None,
    home: Optional[Path] = None,
    appdata: Optional[Path] = None,
    localappdata: Optional[Path] = None,
    program_files: Optional[Path] = None,
    runner: Optional[Runner] = None,
    registry_entries: Optional[list[dict[str, Any]]] = None,
    read_registry: Optional[bool] = None,
) -> dict[str, Any]:
    """只读检测 CC Switch 本体是否安装（不启动、不改其数据，不读取 ~/.cc-switch）。

    候选：``CC_SWITCH_PATH`` 显式路径、PATH 中 ``cc-switch`` / ``CC Switch``、
    Windows 常见安装目录 + 只读注册表（Uninstall 的 DisplayName/InstallLocation/
    DisplayIcon/UninstallString 与 App Paths）、macOS Applications。版本号优先取
    注册表 ``DisplayVersion``（命中时不执行 GUI exe），否则取 ``--version`` 输出或
    app 的 plist；读不到版本时保留 None，不伪造。
    """
    env_map = dict(os.environ if env is None else env)
    home_path = Path(home) if home is not None else Path(env_map.get("HOME") or env_map.get("USERPROFILE") or Path.home())
    local_path = Path(localappdata) if localappdata is not None else Path(env_map.get("LOCALAPPDATA") or (home_path / "AppData" / "Local"))
    program_path = Path(program_files) if program_files is not None else Path(env_map.get("ProgramFiles") or "C:/Program Files")
    candidates: list[tuple[Path, str, Optional[str]]] = []
    explicit = str(env_map.get("CC_SWITCH_PATH") or "").strip()
    if explicit:
        candidates.append((Path(explicit).expanduser(), "configured", None))
    path_var = env_map.get("PATH") or env_map.get("Path")
    for name in ("cc-switch", "cc-switch.exe", "CC Switch.exe", "cc-switch.cmd"):
        found = _which(name, path=path_var) if path_var else _which(name)
        if found:
            candidates.append((Path(found), "path", None))
            break
    if platform == "win32":
        candidates.extend(
            [
                (program_path / "CC Switch" / "CC Switch.exe", "install_dir", None),
                (program_path / "cc-switch" / "cc-switch.exe", "install_dir", None),
                (local_path / "Programs" / "CC Switch" / "CC Switch.exe", "install_dir", None),
                (local_path / "Programs" / "cc-switch" / "cc-switch.exe", "install_dir", None),
            ]
        )
        if registry_entries is not None:
            entries = list(registry_entries)
        else:
            has_fs_overrides = any(
                value is not None for value in (env, home, appdata, localappdata, program_files)
            )
            should_read = bool(read_registry) if read_registry is not None else (not has_fs_overrides)
            entries = _read_cc_switch_registry_entries() if should_read else []
        candidates.extend(_cc_switch_registry_candidates(entries))
    elif platform == "darwin":
        candidates.extend(
            [
                (Path("/Applications/CC Switch.app"), "applications", None),
                (home_path / "Applications" / "CC Switch.app", "applications", None),
            ]
        )
    seen: set[str] = set()
    for path, source, pre_version in candidates:
        key = _norm(str(path))
        if key in seen:
            continue
        seen.add(key)
        if not path.exists():
            continue
        if path.is_dir() and path.suffix.lower() == ".app":
            version = _read_plist_version(path / "Contents" / "Info.plist")
            return {
                "found": True,
                "path": str(path),
                "version": version,
                "source": source,
                "note": "CC Switch 仅只读检测/打开官网入口；插件不读写其数据库与配置",
            }
        if not path.is_file():
            continue
        version = pre_version
        if not version:
            code, out, err = _run(runner, _probe_argv(path, platform), timeout=5.0)
            if code == 0:
                version = extract_version(out) or extract_version(err) or None
        return {
            "found": True,
            "path": str(path),
            "version": version,
            "source": source,
            "note": "CC Switch 仅只读检测/打开官网入口；插件不读写其数据库与配置",
        }
    return {
        "found": False,
        "path": None,
        "version": None,
        "source": "not_found",
        "note": "未检测到 CC Switch；可通过官网入口下载安装",
    }


def _hermes_home_dirs(
    platform: str,
    *,
    env: dict[str, str],
    home: Path,
    localappdata: Path,
    candidate: Optional[Path] = None,
) -> list[Path]:
    """Hermes 安装根候选：HERMES_HOME → 平台默认 → 候选二进制上两级（<home>/bin/x → <home>）。"""
    dirs: list[Path] = []
    raw = str(env.get("HERMES_HOME") or "").strip()
    if raw:
        dirs.append(Path(raw).expanduser())
    if platform == "win32":
        dirs.append(localappdata / "hermes")
    else:
        dirs.append(home / ".hermes")
    if candidate is not None:
        try:
            if candidate.parent.name.lower() in ("bin", "scripts"):
                dirs.append(candidate.parent.parent)
        except Exception:  # noqa: BLE001
            pass
    seen: set[str] = set()
    out: list[Path] = []
    for path in dirs:
        key = _norm(str(path))
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(path)
    return out


def _hermes_stamp_version(
    platform: str,
    *,
    env: dict[str, str],
    home: Path,
    localappdata: Path,
    candidate: Optional[Path] = None,
) -> tuple[Optional[str], Optional[Path]]:
    """从 install-stamp.json 读 Hermes 版本（baseVersion 优先，其次 displayVersion）。"""
    for base in _hermes_home_dirs(
        platform, env=env, home=home, localappdata=localappdata, candidate=candidate
    ):
        for rel in (("hermes-agent", "install-stamp.json"), ("install-stamp.json",)):
            stamp = base.joinpath(*rel)
            data = _read_json(stamp)
            if not data:
                continue
            for key in ("baseVersion", "displayVersion"):
                raw = data.get(key)
                if isinstance(raw, str) and raw.strip():
                    version = extract_version(raw) or raw.strip()
                    if version:
                        return version, stamp
    return None, None


def _hermes_acp_candidate(path: Path) -> Optional[Path]:
    """版本兜底只允许 hermes-acp（绝不调用 `hermes --version`：带被动联网更新检查）。"""
    name = path.name.lower()
    if name.startswith("hermes-acp"):
        return path
    for cand_name in ("hermes-acp.exe", "hermes-acp.cmd", "hermes-acp"):
        cand = path.parent / cand_name
        if _is_file(cand):
            return cand
    return None


def probe_desktop_hermes(
    platform: str,
    *,
    env: dict[str, str],
    home: Path,
    localappdata: Path,
) -> dict[str, Any]:
    """只读报告 Hermes Desktop 存在性（不启动 GUI、不改其数据）。"""
    if platform == "win32":
        candidates = [
            localappdata / "Programs" / "Hermes" / "Hermes.exe",
            localappdata / "Programs" / "Hermes" / "hermes.exe",
            localappdata / "Programs" / "Hermes Agent" / "Hermes.exe",
            localappdata / "Hermes" / "Hermes.exe",
        ]
    elif platform == "darwin":
        candidates = [
            home / "Applications" / "Hermes.app",
            Path("/Applications/Hermes.app"),
        ]
    else:
        candidates = []
    for path in candidates:
        try:
            if not path.exists():
                continue
            version: Optional[str] = None
            if path.is_dir() and path.suffix.lower() == ".app":
                version = _read_plist_version(path / "Contents" / "Info.plist")
            return {
                "found": True,
                "path": str(path),
                "version": version,
                "note": "Hermes Desktop 仅只读检测；不启动、不改写其配置",
            }
        except OSError:
            continue
    return {"found": False, "path": None, "version": None}


def probe_cli(
    cli_id: str,
    *,
    platform: str,
    arch: str = "x64",
    node: Optional[dict[str, Any]] = None,
    npm: Optional[dict[str, Any]] = None,
    env: Optional[dict[str, str]] = None,
    home: Optional[Path] = None,
    appdata: Optional[Path] = None,
    localappdata: Optional[Path] = None,
    runner: Optional[Runner] = None,
    configured_path: str = "",
) -> dict[str, Any]:
    if cli_id not in CLI_IDS:
        raise ValueError(f"未知 CLI：{cli_id!r}")
    env_map = dict(os.environ if env is None else env)
    home_path = Path(home) if home is not None else Path(env_map.get("HOME") or env_map.get("USERPROFILE") or Path.home())
    appdata_path = Path(appdata) if appdata is not None else Path(env_map.get("APPDATA") or (home_path / "AppData" / "Roaming"))
    local_path = Path(localappdata) if localappdata is not None else Path(env_map.get("LOCALAPPDATA") or (home_path / "AppData" / "Local"))
    npm_info = npm if isinstance(npm, dict) else {}
    node_info = node if isinstance(node, dict) else {}

    raw = _cli_candidates(
        cli_id,
        platform,
        arch=arch,
        env=env_map,
        home=home_path,
        localappdata=local_path,
        appdata=appdata_path,
        npm=npm_info,
        configured_path=configured_path,
    )
    evaluated: list[dict[str, Any]] = []
    for item in raw:
        resolved = _evaluate_cli_candidate(
            cli_id,
            item,
            platform=platform,
            arch=arch,
            env=env_map,
            home=home_path,
            runner=runner,
        )
        if resolved is not None:
            resolved["source"] = resolved.get("source") or item.get("source", "")
            evaluated.append(resolved)

    selected = evaluated[0] if evaluated else None
    version = selected["version"] if selected else None
    required = DSH_VERSION_PIN if cli_id == "dsh" else None
    if cli_id == "claude":
        # Claude 任何已安装版本均可；PIN 仅展示当前实测基线
        required = None
    pinned_ok = bool(selected) and (version == required if required else bool(version))
    desktop = None
    if cli_id == "dsh":
        desktop = probe_desktop_dsh(
            platform, env=env_map, home=home_path, localappdata=local_path, runner=runner
        )
    elif cli_id == "hermes":
        try:
            desktop = probe_desktop_hermes(
                platform, env=env_map, home=home_path, localappdata=local_path
            )
        except Exception:  # noqa: BLE001 - 只读展示，失败不阻塞
            desktop = {"found": False, "path": None, "version": None}

    return {
        "id": cli_id,
        "found": selected is not None,
        "path": selected["path"] if selected else None,
        "version": version,
        "source": selected["source"] if selected else "not_found",
        "kind": selected.get("kind", "") if selected else "",
        "package_root": selected.get("package_root") if selected else None,
        "required_version": required,
        "pinned_ok": pinned_ok,
        "node_path": node_info.get("path"),
        "desktop": desktop,
        "candidates": [
            {
                "path": item["path"],
                "version": item["version"],
                "source": item["source"],
            }
            for item in evaluated
        ],
    }


# --------------------------------------------------------------------------- #
# 顶层快照
# --------------------------------------------------------------------------- #
_CACHE: dict[str, Any] = {"at": 0.0, "data": None}


def clear_probe_cache() -> None:
    _CACHE["at"] = 0.0
    _CACHE["data"] = None


def normalize_arch(value: Any) -> str:
    text = str(value or "").strip().lower()
    if text in ("amd64", "x86_64", "x64"):
        return "x64"
    if text in ("aarch64", "arm64"):
        return "arm64"
    if text in ("x86", "i386", "i686"):
        return "ia32"
    return text or "x64"


def probe_environment(
    *,
    fresh: bool = False,
    platform: Optional[str] = None,
    arch: Optional[str] = None,
    env: Optional[dict[str, str]] = None,
    home: Optional[Path] = None,
    appdata: Optional[Path] = None,
    localappdata: Optional[Path] = None,
    program_files: Optional[Path] = None,
    state_dir: Optional[Path] = None,
    runner: Optional[Runner] = None,
    configured_cli_paths: Optional[dict[str, str]] = None,
    registry_entries: Optional[list[dict[str, Any]]] = None,
) -> dict[str, Any]:
    """探测环境快照；默认 5s 内存缓存（传 ``fresh=True`` 或任意覆盖参数绕过缓存）。

    传入文件系统/runner 覆盖参数时（测试/自定义环境）默认不读取本机 Windows 注册表；
    真实探测（仅 configured_cli_paths / fresh 覆盖）才读取 CC Switch 注册表项。
    """
    explicit_fs_overrides = any(
        value is not None
        for value in (env, home, appdata, localappdata, program_files, state_dir, runner)
    )
    is_default = all(
        value is None
        for value in (
            platform,
            arch,
            env,
            home,
            appdata,
            localappdata,
            program_files,
            state_dir,
            runner,
            configured_cli_paths,
            registry_entries,
        )
    )
    now = time.time()
    if is_default and not fresh and _CACHE["data"] is not None:
        if (now - float(_CACHE["at"])) * 1000.0 < ENV_CACHE_TTL_MS:
            return json.loads(json.dumps(_CACHE["data"], ensure_ascii=False))

    plat = platform or sys.platform
    if plat.startswith("win"):
        plat = "win32"
    elif plat in ("mac", "macos", "osx"):
        plat = "darwin"
    arch_norm = normalize_arch(
        arch
        or os.environ.get("PROCESSOR_ARCHITECTURE")
        or (os.uname().machine if hasattr(os, "uname") else "x64")
    )
    env_map = {str(k): str(v) for k, v in (os.environ if env is None else env).items()}
    home_path = Path(home) if home is not None else Path(env_map.get("HOME") or env_map.get("USERPROFILE") or Path.home())
    appdata_path = Path(appdata) if appdata is not None else Path(env_map.get("APPDATA") or (home_path / "AppData" / "Roaming"))
    local_path = Path(localappdata) if localappdata is not None else Path(env_map.get("LOCALAPPDATA") or (home_path / "AppData" / "Local"))
    program_path = Path(program_files) if program_files is not None else Path(env_map.get("ProgramFiles") or "C:/Program Files")
    state_path = Path(state_dir) if state_dir is not None else _default_state_dir()

    node = probe_node(
        plat,
        arch=arch_norm,
        env=env_map,
        home=home_path,
        appdata=appdata_path,
        localappdata=local_path,
        program_files=program_path,
        runner=runner,
    )
    npm = probe_npm(
        node,
        platform=plat,
        env=env_map,
        home=home_path,
        appdata=appdata_path,
        state_dir=state_path,
        runner=runner,
    )
    configured_map = configured_cli_paths or {}
    clis = []
    for cli_id in CLI_IDS:
        try:
            clis.append(
                probe_cli(
                    cli_id,
                    platform=plat,
                    arch=arch_norm,
                    node=node,
                    npm=npm,
                    env=env_map,
                    home=home_path,
                    appdata=appdata_path,
                    localappdata=local_path,
                    runner=runner,
                    configured_path=str(configured_map.get(cli_id) or ""),
                )
            )
        except Exception:  # noqa: BLE001 - 单个 CLI 探测失败不阻塞其它目标与页面
            clis.append(
                {
                    "id": cli_id,
                    "found": False,
                    "path": None,
                    "version": None,
                    "source": "error",
                    "kind": "",
                    "package_root": None,
                    "required_version": None,
                    "pinned_ok": False,
                    "node_path": node.get("path"),
                    "desktop": None,
                    "candidates": [],
                }
            )
    cc_switch = probe_cc_switch(
        plat,
        env=env_map,
        home=home_path,
        appdata=appdata_path,
        localappdata=local_path,
        program_files=program_path,
        runner=runner,
        registry_entries=registry_entries,
        read_registry=not explicit_fs_overrides,
    )
    snapshot = {
        "schemaVersion": 1,
        "platform": plat,
        "arch": arch_norm,
        "node": node,
        "npm": npm,
        "clis": clis,
        "ccSwitch": cc_switch,
        "checkedAt": int(time.time() * 1000),
        "cacheTtlMs": ENV_CACHE_TTL_MS,
        "dshPinnedVersion": DSH_VERSION_PIN,
        "nodeTargetVersion": NODE_TARGET_VERSION,
        "npmStandaloneVersion": NPM_STANDALONE_VERSION,
    }
    if is_default:
        _CACHE["at"] = now
        _CACHE["data"] = json.loads(json.dumps(snapshot, ensure_ascii=False))
    return snapshot


def _default_state_dir() -> Path:
    try:
        from adapters.ui import plugin_state

        return plugin_state.plugin_state_dir("agent-panel")
    except Exception:  # noqa: BLE001
        return Path(os.environ.get("TOXLIB_UI_HOME") or ".") / "plugin-state" / "agent-panel"


def cli_by_id(snapshot: dict[str, Any], cli_id: str) -> Optional[dict[str, Any]]:
    for item in snapshot.get("clis") or []:
        if isinstance(item, dict) and item.get("id") == cli_id:
            return item
    return None


def find_satisfying_node(
    snapshot: dict[str, Any], expr: str = DSH_NODE_ENGINE
) -> Optional[dict[str, Any]]:
    """在当前快照/候选里找满足引擎的最优 Node（优先已检测主版本）。"""
    node = snapshot.get("node") or {}
    if node.get("found") and satisfies_engine(node.get("version"), expr):
        return {"path": node.get("path"), "version": node.get("version")}
    for item in node.get("candidates") or []:
        if isinstance(item, dict) and satisfies_engine(item.get("version"), expr):
            return {"path": item.get("path"), "version": item.get("version")}
    # 保守模式：Mac nvm 固定的 24.22.3 目录
    platform = snapshot.get("platform")
    if platform == "darwin":
        alias = node.get("nvm_default_alias")
        if alias and satisfies_engine(alias, expr):
            nvm_dir = node.get("nvm_dir")
            if nvm_dir:
                candidate = Path(nvm_dir) / "versions" / "node" / f"v{alias}" / "bin" / "node"
                if candidate.is_file():
                    return {"path": str(candidate), "version": alias}
    return None


# 兼容 b-1231 骨架命名
probe_env = probe_environment


__all__ = [
    "DSH_VERSION_PIN",
    "DSH_NODE_ENGINE",
    "NODE_TARGET_VERSION",
    "NODE_ROLLBACK_VERSION",
    "NPM_STANDALONE_VERSION",
    "CLI_IDS",
    "extract_version",
    "parse_version",
    "satisfies_engine",
    "normalize_arch",
    "default_runner",
    "probe_node",
    "probe_npm",
    "probe_cli",
    "probe_desktop_dsh",
    "probe_desktop_hermes",
    "probe_cc_switch",
    "probe_environment",
    "probe_env",
    "clear_probe_cache",
    "find_node_candidates",
    "npm_global_package_dir",
    "cli_by_id",
    "find_satisfying_node",
]
