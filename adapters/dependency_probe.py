"""本机 Python / R 候选自动探测与版本适用性判定（b-1086）。

**纯标准库、不联网、不写系统环境**：只读扫描已知安装来源，并运行
``python -c`` / ``Rscript --version`` 读取版本号。探测失败（权限、超时、
输出无法解析）只影响该条候选，不中断整次扫描。

适用性口径（双端共享，安装器与设置页同一判据）：

* Python：仅 ``3.12.x`` 适用（其它 3.x 标不适用，**不是**按 pyproject 的
  ``>=3.10`` 放宽）；
* R：``>=4.2`` 适用（语义版本比较）。

候选结构（Windows 安装器 / 设置页 / Mac Swift 同口径）::

    {
      "kind": "python" | "r",
      "path": "...",          # 可执行文件路径（与 executable 相同，兼容读侧）
      "executable": "...",
      "version": "3.12.12" | None,
      "source": "path" | "registry-pep514" | "registry-pythoncore" |
                "standard" | "conda" | "pyenv" | "mise" | "asdf" | "uv" |
                "homebrew" | "r-framework" | "r-core-registry" | "toxlib" |
                "selected",
      "applicable": True | False,
      "reason": "3.12.x 适用" / "仅 3.12.x 适用（检测到 3.11.9）" / ...
    }
"""

from __future__ import annotations

import glob
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Optional

KIND_PYTHON = "python"
KIND_R = "r"

#: Python 唯一适用系列：3.12.x。
PYTHON_APPLICABLE_MAJOR = 3
PYTHON_APPLICABLE_MINOR = 12
PYTHON_COMPAT_LABEL = "3.12.x"

#: R 最低适用版本：>= 4.2。
R_MIN_VERSION = (4, 2)
R_COMPAT_LABEL = ">=4.2"

DEFAULT_PROBE_TIMEOUT = 5.0

#: 本批注册的依赖类型（只含 Python / R 运行时；R 包、uv、外部工具不在内）。
KINDS = (KIND_PYTHON, KIND_R)

#: 选择协议（设置页 / 下载器 / 后续 provider 共用）：
#: ``auto``（空串 / null 等价）、``download``（显式下载官方）、``reuse:<可执行路径>``
#: （兼容下载器历史 ``reuse::<路径>``）。
CHOICE_AUTO = "auto"
CHOICE_DOWNLOAD = "download"

#: 来源标签（双端一致）。
SOURCE_PATH = "path"
SOURCE_STANDARD = "standard"
SOURCE_CONDA = "conda"
SOURCE_PYENV = "pyenv"
SOURCE_MISE = "mise"
SOURCE_ASDF = "asdf"
SOURCE_UV = "uv"
SOURCE_HOMEBREW = "homebrew"
SOURCE_R_FRAMEWORK = "r-framework"
SOURCE_R_REGISTRY = "r-core-registry"
SOURCE_PEP514 = "registry-pep514"
SOURCE_PYTHONCORE = "registry-pythoncore"
SOURCE_TOXLIB = "toxlib"
SOURCE_SELECTED = "selected"

#: 扫描根下跳过的目录（与 Mac 安装器 kScanSkipNames 同口径，供扫描复用）。
SCAN_SKIP_NAMES = frozenset(
    {
        "Library",
        ".Trash",
        "node_modules",
        ".git",
        ".venv",
        "venv",
        "__pycache__",
        ".cache",
        ".npm",
        ".cargo",
        ".rustup",
        ".toxlocal",
        "Applications",
        "Pictures",
        "Music",
        "Movies",
        "Public",
    }
)

_PY_VERSION_RE = re.compile(r"Python\s+(\d+\.\d+(?:\.\d+)?)", re.IGNORECASE)
_PY_FALLBACK_RE = re.compile(r"(\d+\.\d+(?:\.\d+)?)")
_R_VERSION_RE = re.compile(r"R\s+version\s+(\d+\.\d+(?:\.\d+)?)", re.IGNORECASE)
_R_SCRIPT_RE = re.compile(r"version\s+(\d+\.\d+(?:\.\d+)?)", re.IGNORECASE)


# --------------------------------------------------------------------------- #
# 版本解析与适用性
# --------------------------------------------------------------------------- #
def parse_version(text: Any) -> Optional[tuple[int, int, int]]:
    """从任意版本串提取 ``(major, minor, patch)``；解析失败返回 None。"""
    if text is None:
        return None
    raw = str(text).strip()
    if not raw:
        return None
    match = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", raw)
    if not match:
        return None
    major = int(match.group(1))
    minor = int(match.group(2))
    patch = int(match.group(3) or 0)
    return (major, minor, patch)


def classify_python_version(version_text: Any) -> tuple[bool, str]:
    """Python 适用性：仅 ``3.12.x``。返回 ``(applicable, reason)``。"""
    parsed = parse_version(version_text)
    if parsed is None:
        return False, f"无法解析 Python 版本（{version_text!r}）"
    major, minor, _patch = parsed
    version = f"{major}.{minor}.{parsed[2]}"
    if (major, minor) == (PYTHON_APPLICABLE_MAJOR, PYTHON_APPLICABLE_MINOR):
        return True, f"{version} 适用（{PYTHON_COMPAT_LABEL}）"
    return False, f"{version} 不适用（仅 {PYTHON_COMPAT_LABEL} 适用）"


def classify_r_version(version_text: Any) -> tuple[bool, str]:
    """R 适用性：语义版本 ``>= 4.2``。返回 ``(applicable, reason)``。"""
    parsed = parse_version(version_text)
    if parsed is None:
        return False, f"无法解析 R 版本（{version_text!r}）"
    version = ".".join(str(part) for part in parsed[: 3 if parsed[2] else 2])
    if parsed[:2] >= R_MIN_VERSION:
        return True, f"R {version} 适用（{R_COMPAT_LABEL}）"
    return False, f"R {version} 不适用（需 {R_COMPAT_LABEL}）"


def is_applicable_python(version_text: Any) -> bool:
    return classify_python_version(version_text)[0]


def is_applicable_r(version_text: Any) -> bool:
    return classify_r_version(version_text)[0]


# --------------------------------------------------------------------------- #
# 版本探测（可注入 runner 供测试）
# --------------------------------------------------------------------------- #
Runner = Callable[[str, str], tuple[int, str]]


def _default_runner(kind: str, executable: str, timeout: float) -> tuple[int, str]:
    """实际起子进程读版本；不联网、不写文件。"""
    if kind == KIND_PYTHON:
        argv = [
            executable,
            "-c",
            "import sys; print('%d.%d.%d' % sys.version_info[:3])",
        ]
    else:
        argv = [executable, "--version"]
    kwargs: dict[str, Any] = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout,
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    completed = subprocess.run(argv, **kwargs)
    output = (completed.stdout or "") + "\n" + (completed.stderr or "")
    return completed.returncode, output


def _run_version(
    kind: str,
    executable: str,
    runner: Optional[Runner] = None,
    timeout: float = DEFAULT_PROBE_TIMEOUT,
) -> tuple[int, str]:
    if runner is not None:
        return runner(executable, kind)
    return _default_runner(kind, executable, timeout)


def parse_python_output(output: str) -> Optional[str]:
    match = _PY_VERSION_RE.search(output or "")
    if match:
        return match.group(1)
    fallback = _PY_FALLBACK_RE.search(output or "")
    return fallback.group(1) if fallback else None


def parse_r_output(output: str) -> Optional[str]:
    match = _R_VERSION_RE.search(output or "")
    if match:
        return match.group(1)
    match = _R_SCRIPT_RE.search(output or "")
    if match:
        return match.group(1)
    fallback = _PY_FALLBACK_RE.search(output or "")
    return fallback.group(1) if fallback else None


def read_python_version(
    executable: str | Path,
    runner: Optional[Runner] = None,
    timeout: float = DEFAULT_PROBE_TIMEOUT,
) -> Optional[str]:
    rc, output = _run_version(
        KIND_PYTHON, str(executable), runner=runner, timeout=timeout
    )
    if rc != 0 and not output.strip():
        return None
    return parse_python_output(output)


def read_r_version(
    executable: str | Path,
    runner: Optional[Runner] = None,
    timeout: float = DEFAULT_PROBE_TIMEOUT,
) -> Optional[str]:
    rc, output = _run_version(KIND_R, str(executable), runner=runner, timeout=timeout)
    if rc != 0 and not output.strip():
        return None
    return parse_r_output(output)


def probe_candidate(
    kind: str,
    executable: str | Path,
    source: str = SOURCE_SELECTED,
    *,
    runner: Optional[Runner] = None,
    timeout: float = DEFAULT_PROBE_TIMEOUT,
) -> dict[str, Any]:
    """探测单个可执行文件并返回结构化候选；任何异常只体现在该条结果。"""
    path = Path(executable).expanduser()
    candidate: dict[str, Any] = {
        "kind": kind,
        "path": str(path),
        "executable": str(path),
        "version": None,
        "source": source,
        "applicable": False,
        "reason": "",
    }
    try:
        if not path.is_file():
            candidate["reason"] = "路径不存在或不是文件"
            return candidate
    except OSError as exc:
        candidate["reason"] = f"无法访问：{exc}"
        return candidate
    try:
        rc, output = _run_version(kind, str(path), runner=runner, timeout=timeout)
        if rc != 0 and not (output or "").strip():
            candidate["reason"] = f"版本探测失败（退出码 {rc}）"
            return candidate
        version = (
            parse_python_output(output)
            if kind == KIND_PYTHON
            else parse_r_output(output)
        )
    except Exception as exc:  # noqa: BLE001 - 单条探测失败不影响整次扫描
        candidate["reason"] = f"版本探测失败：{exc}"
        return candidate
    if not version:
        candidate["reason"] = "输出中无法解析版本"
        return candidate
    candidate["version"] = version
    applicable, reason = (
        classify_python_version(version)
        if kind == KIND_PYTHON
        else classify_r_version(version)
    )
    candidate["applicable"] = applicable
    candidate["reason"] = reason
    return candidate


def inspect_dependency(
    kind: str,
    executable: str | Path,
    *,
    source: str = SOURCE_SELECTED,
    runner: Optional[Runner] = None,
) -> dict[str, Any]:
    """探测用户当前选择（设置页 / 校验用）。"""
    return probe_candidate(kind, executable, source, runner=runner)


# --------------------------------------------------------------------------- #
# 来源枚举：Windows 注册表
# --------------------------------------------------------------------------- #
_PEP514_KEYS = (
    r"Software\Python\PythonCore",
    r"Software\Python\ContinuumAnalytics",
)


def _read_registry_value(winreg_mod, key, value_name):
    try:
        value, _kind = winreg_mod.QueryValueEx(key, value_name)
        return value
    except OSError:
        return None


def _default_reg_text(winreg_mod, key) -> str:
    try:
        value, _kind = winreg_mod.QueryValueEx(key, "")
        return str(value) if value else ""
    except OSError:
        return ""


def _open_reg_key(winreg_mod, root, path):
    try:
        return winreg_mod.OpenKey(root, path)
    except OSError:
        return None


def _enum_reg_subkeys(winreg_mod, key) -> list[str]:
    names: list[str] = []
    index = 0
    while True:
        try:
            names.append(winreg_mod.EnumKey(key, index))
        except OSError:
            break
        index += 1
        if index > 256:
            break
    return names


def _tag_python_executable(winreg_mod, root, tag_path) -> str:
    """按真实 PEP 514 布局读取单个 Python tag 的可执行文件。

    标准布局是 ``Software\\Python\\<Company>\\<Tag>`` 下的 ``InstallPath`` **子键**：
    其默认值 = 安装目录、``ExecutablePath`` 值 = python.exe（PythonCore 3.12 这类
    旧安装可能只有默认值）。同时兼容历史/其它布局（安装在 tag 键默认值、tag 键的
    ``InstallPath`` / ``ExecutablePath`` 值上）。
    """
    install_path = ""
    executable = ""
    install_key = _open_reg_key(winreg_mod, root, tag_path + r"\InstallPath")
    if install_key is not None:
        install_path = _default_reg_text(winreg_mod, install_key)
        executable = str(
            _read_registry_value(winreg_mod, install_key, "ExecutablePath") or ""
        )
    tag_key = _open_reg_key(winreg_mod, root, tag_path)
    if tag_key is None:
        return executable
    if not install_path:
        install_path = _default_reg_text(winreg_mod, tag_key)
    if not install_path:
        install_path = str(
            _read_registry_value(winreg_mod, tag_key, "InstallPath") or ""
        )
    if not executable:
        executable = str(
            _read_registry_value(winreg_mod, tag_key, "ExecutablePath") or ""
        )
    if executable:
        return executable
    if install_path:
        return str(Path(install_path) / "python.exe")
    return ""


def _registry_python_entries(winreg_module=None) -> list[tuple[str, str]]:
    """读取 PEP 514 / PythonCore 注册表项，返回 ``[(exe, source)]``。

    布局（PEP 514）：``Software\\Python\\<Company>\\<Tag>`` → 子键 ``InstallPath``，
    其默认值为安装目录、值 ``ExecutablePath`` 为解释器路径；未提供
    ``ExecutablePath`` 时退回 ``<InstallPath>\\python.exe``。旧版平铺布局继续兼容。
    任何读取失败都降级为空（不抛错），其它来源继续。
    """
    try:
        winreg_mod = winreg_module
        if winreg_mod is None:
            import winreg as winreg_mod  # type: ignore[no-redef]
    except Exception:
        return []
    entries: list[tuple[str, str]] = []
    roots = []
    for name in ("HKEY_CURRENT_USER", "HKEY_LOCAL_MACHINE"):
        root = getattr(winreg_mod, name, None)
        if root is not None:
            roots.append(root)
    for root in roots:
        base = _open_reg_key(winreg_mod, root, r"Software\Python")
        if base is None:
            continue
        try:
            companies = _enum_reg_subkeys(winreg_mod, base)
        except Exception:
            companies = []
        for company in companies:
            company_key = _open_reg_key(winreg_mod, root, rf"Software\Python\{company}")
            if company_key is None:
                continue
            for tag in _enum_reg_subkeys(winreg_mod, company_key):
                executable = _tag_python_executable(
                    winreg_mod, root, rf"Software\Python\{company}\{tag}"
                )
                if not executable:
                    continue
                source = (
                    SOURCE_PYTHONCORE if company == "PythonCore" else SOURCE_PEP514
                )
                entries.append((executable, source))
    return entries


def _registry_r_entries(winreg_module=None) -> list[tuple[str, str]]:
    """读取 ``Software\\R-core\\R`` / ``R64`` 注册表项，返回 ``[(Rscript全路径, source)]``。"""
    try:
        winreg_mod = winreg_module
        if winreg_mod is None:
            import winreg as winreg_mod  # type: ignore[no-redef]
    except Exception:
        return []
    entries: list[tuple[str, str]] = []
    roots = []
    for name in ("HKEY_LOCAL_MACHINE", "HKEY_CURRENT_USER"):
        root = getattr(winreg_mod, name, None)
        if root is not None:
            roots.append(root)
    seen: set[str] = set()
    for root in roots:
        for base_path in (r"Software\R-core\R", r"Software\R-core\R64"):
            base = _open_reg_key(winreg_mod, root, base_path)
            if base is None:
                continue
            keys = [base]
            for sub in _enum_reg_subkeys(winreg_mod, base):
                sub_key = _open_reg_key(winreg_mod, root, base_path + "\\" + sub)
                if sub_key is not None:
                    keys.append(sub_key)
            for key in keys:
                install_path = _default_reg_text(winreg_mod, key)
                if not install_path:
                    install_path = str(
                        _read_registry_value(winreg_mod, key, "InstallPath") or ""
                    )
                if not install_path:
                    continue
                for rel in ("bin/x64/Rscript.exe", "bin/Rscript.exe", "bin/Rscript"):
                    candidate = str(Path(install_path) / rel)
                    key_text = candidate.lower()
                    if key_text not in seen:
                        seen.add(key_text)
                        entries.append((candidate, SOURCE_R_REGISTRY))
    return entries


# --------------------------------------------------------------------------- #
# 各平台已知安装位置
# --------------------------------------------------------------------------- #
def _env_get(env: Mapping[str, str], name: str, default: str = "") -> str:
    if name in env:
        return str(env[name])
    lowered = name.lower()
    for key, value in env.items():
        if str(key).lower() == lowered:
            return str(value)
    return default


def _home_dir(home: Optional[Path]) -> Path:
    if home is not None:
        return Path(home).expanduser()
    return Path.home()


def _glob_paths(patterns: Iterable[str]) -> list[Path]:
    found: list[Path] = []
    for pattern in patterns:
        try:
            matches = glob.glob(pattern)
        except Exception:
            continue
        for item in sorted(matches):
            found.append(Path(item))
    return found


def _conda_roots(home: Path, env: Mapping[str, str], platform: str) -> list[Path]:
    roots: list[Path] = []
    local_app = Path(_env_get(env, "LOCALAPPDATA", str(home / "AppData" / "Local")))
    suffixes = (
        "miniconda3",
        "miniforge3",
        "mambaforge",
        "anaconda3",
        "miniconda",
    )
    if platform.startswith("win"):
        bases = [
            home,
            home / "AppData" / "Local",
            local_app,
            Path(_env_get(env, "ProgramData", r"C:\ProgramData")),
            Path("C:/"),
        ]
        for base in bases:
            for name in suffixes:
                roots.append(base / name)
            roots.append(base / "tools" / "miniconda3")
    else:
        bases = [home, home / ".local", Path("/opt"), Path("/usr/local")]
        if platform == "darwin":
            bases += [
                Path("/opt/homebrew/Caskroom/miniconda/base"),
                Path("/opt/homebrew/Caskroom/miniforge/base"),
            ]
        for base in bases:
            for name in suffixes:
                roots.append(base / name)
    unique: list[Path] = []
    seen: set[str] = set()
    for root in roots:
        key = os.path.normcase(str(root))
        if key not in seen:
            seen.add(key)
            unique.append(root)
    return unique


def _python_entries_for_platform(
    platform: str,
    home: Path,
    env: Mapping[str, str],
    which: Callable[[str], Optional[str]],
    registry_python: Optional[list[tuple[str, str]]],
) -> list[tuple[str, str]]:
    entries: list[tuple[str, str]] = []

    # 1) PATH
    for name in ("python", "python3", "python.exe", "python3.exe"):
        try:
            hit = which(name)
        except Exception:
            hit = None
        if hit:
            entries.append((hit, SOURCE_PATH))

    if platform.startswith("win"):
        # 2) 注册表（PEP 514 / PythonCore）
        reg = (
            registry_python
            if registry_python is not None
            else _registry_python_entries()
        )
        for exe, source in reg:
            entries.append((str(exe), source))

        # 3) 标准目录 / 管理器目录
        local_app = Path(_env_get(env, "LOCALAPPDATA", str(home / "AppData" / "Local")))
        profile = Path(_env_get(env, "USERPROFILE", str(home)))
        program_files = _env_get(env, "ProgramFiles", r"C:\Program Files")
        program_files_x86 = _env_get(env, "ProgramFiles(x86)", r"C:\Program Files (x86)")
        standard_patterns = [
            str(local_app / "Programs" / "Python" / "Python3*" / "python.exe"),
            str(profile / "AppData" / "Local" / "Programs" / "Python" / "Python3*" / "python.exe"),
            str(Path(program_files) / "Python3*" / "python.exe"),
            str(Path(program_files) / "Python" / "Python3*" / "python.exe"),
            str(Path(program_files_x86) / "Python3*" / "python.exe"),
            str(Path("C:/Python3*") / "python.exe"),
        ]
        for path in _glob_paths(standard_patterns):
            entries.append((str(path), SOURCE_STANDARD))

        conda_patterns: list[str] = []
        for root in _conda_roots(home, env, platform):
            conda_patterns.append(str(root / "python.exe"))
            conda_patterns.append(str(root / "envs" / "*" / "python.exe"))
        for path in _glob_paths(conda_patterns):
            entries.append((str(path), SOURCE_CONDA))

        pyenv_patterns = [
            str(profile / ".pyenv" / "pyenv-win" / "versions" / "*" / "python.exe"),
            str(profile / ".pyenv" / "versions" / "*" / "python.exe"),
            str(profile / ".pyenv" / "pyenv-win" / "versions" / "*" / "Scripts" / "python.exe"),
        ]
        for path in _glob_paths(pyenv_patterns):
            entries.append((str(path), SOURCE_PYENV))

        uv_patterns = [
            str(local_app / "uv" / "python" / "*" / "python.exe"),
            str(profile / ".local" / "share" / "uv" / "python" / "*" / "python.exe"),
            str(profile / ".local" / "share" / "uv" / "python" / "*" / "bin" / "python3"),
        ]
        for path in _glob_paths(uv_patterns):
            entries.append((str(path), SOURCE_UV))

        mise_patterns = [
            str(local_app / "mise" / "installs" / "python" / "*" / "python.exe"),
            str(profile / "AppData" / "Local" / "mise" / "installs" / "python" / "*" / "python.exe"),
            str(profile / ".local" / "share" / "mise" / "installs" / "python" / "*" / "bin" / "python3"),
        ]
        for path in _glob_paths(mise_patterns):
            entries.append((str(path), SOURCE_MISE))

        asdf_patterns = [
            str(profile / ".asdf" / "installs" / "python" / "*" / "python.exe"),
            str(profile / ".asdf" / "installs" / "python" / "*" / "bin" / "python3"),
        ]
        for path in _glob_paths(asdf_patterns):
            entries.append((str(path), SOURCE_ASDF))

        # toxlib 自带/数据根（当前可复用候选）
        for data_root in (
            profile / ".toxlib",
            profile / ".toxlocal",
        ):
            entries.append((str(data_root / "python" / "python.exe"), SOURCE_TOXLIB))
        return entries

    # macOS / Linux
    fixed = [
        "/usr/bin/python3",
        "/usr/local/bin/python3",
        "/opt/homebrew/bin/python3",
        "/opt/local/bin/python3",
    ]
    for item in fixed:
        entries.append((item, SOURCE_STANDARD if "homebrew" not in item else SOURCE_HOMEBREW))
    for pattern in (
        "/opt/homebrew/bin/python3.*",
        "/opt/homebrew/opt/python@*/bin/python3*",
        "/usr/local/bin/python3.*",
        "/Library/Frameworks/Python.framework/Versions/*/bin/python3",
    ):
        for path in _glob_paths([pattern]):
            entries.append(
                (str(path), SOURCE_HOMEBREW if "homebrew" in pattern else SOURCE_STANDARD)
            )
    for pattern in (
        str(home / ".pyenv" / "versions" / "*" / "bin" / "python3"),
        str(home / ".pyenv" / "versions" / "*" / "bin" / "python"),
    ):
        for path in _glob_paths([pattern]):
            entries.append((str(path), SOURCE_PYENV))
    for root in _conda_roots(home, env, platform):
        for pattern in (
            str(root / "bin" / "python3"),
            str(root / "bin" / "python"),
            str(root / "envs" / "*" / "bin" / "python3"),
        ):
            for path in _glob_paths([pattern]):
                entries.append((str(path), SOURCE_CONDA))
    for pattern in (
        str(home / ".local" / "share" / "uv" / "python" / "*" / "bin" / "python3"),
        str(home / ".local" / "share" / "mise" / "installs" / "python" / "*" / "bin" / "python3"),
        str(home / ".asdf" / "installs" / "python" / "*" / "bin" / "python3"),
    ):
        source = (
            SOURCE_UV
            if "uv" in pattern
            else (SOURCE_MISE if "mise" in pattern else SOURCE_ASDF)
        )
        for path in _glob_paths([pattern]):
            entries.append((str(path), source))
    for data_root in (home / ".toxlib", home / ".toxlocal"):
        entries.append((str(data_root / "python" / "bin" / "python3"), SOURCE_TOXLIB))
    return entries


def _r_entries_for_platform(
    platform: str,
    home: Path,
    env: Mapping[str, str],
    which: Callable[[str], Optional[str]],
    registry_r: Optional[list[tuple[str, str]]],
) -> list[tuple[str, str]]:
    entries: list[tuple[str, str]] = []
    for name in ("Rscript", "Rscript.exe"):
        try:
            hit = which(name)
        except Exception:
            hit = None
        if hit:
            entries.append((hit, SOURCE_PATH))

    if platform.startswith("win"):
        reg = registry_r if registry_r is not None else _registry_r_entries()
        for exe, source in reg:
            entries.append((str(exe), source))
        profile = Path(_env_get(env, "USERPROFILE", str(home)))
        local_app = Path(_env_get(env, "LOCALAPPDATA", str(home / "AppData" / "Local")))
        program_files = _env_get(env, "ProgramFiles", r"C:\Program Files")
        for pattern in (
            str(Path(program_files) / "R" / "R-*" / "bin" / "x64" / "Rscript.exe"),
            str(Path(program_files) / "R" / "R-*" / "bin" / "Rscript.exe"),
            str(local_app / "Programs" / "R" / "R-*" / "bin" / "x64" / "Rscript.exe"),
            str(local_app / "Programs" / "R" / "R-*" / "bin" / "Rscript.exe"),
            str(profile / "AppData" / "Local" / "Programs" / "R" / "R-*" / "bin" / "x64" / "Rscript.exe"),
        ):
            for path in _glob_paths([pattern]):
                entries.append((str(path), SOURCE_STANDARD))
        for root in _conda_roots(home, env, platform):
            for pattern in (
                str(root / "Scripts" / "Rscript.exe"),
                str(root / "Library" / "bin" / "Rscript.exe"),
                str(root / "envs" / "*" / "Scripts" / "Rscript.exe"),
                str(root / "envs" / "*" / "Library" / "bin" / "Rscript.exe"),
            ):
                for path in _glob_paths([pattern]):
                    entries.append((str(path), SOURCE_CONDA))
        return entries

    # macOS / Linux
    fixed = [
        ("/opt/homebrew/bin/Rscript", SOURCE_HOMEBREW),
        ("/usr/local/bin/Rscript", SOURCE_STANDARD),
        ("/Library/Frameworks/R.framework/Resources/bin/Rscript", SOURCE_R_FRAMEWORK),
    ]
    for path, source in fixed:
        entries.append((path, source))
    for pattern, source in (
        ("/opt/homebrew/opt/r/bin/Rscript", SOURCE_HOMEBREW),
        ("/Library/Frameworks/R.framework/Versions/*/Resources/bin/Rscript", SOURCE_R_FRAMEWORK),
        (str(home / ".local" / "bin" / "Rscript"), SOURCE_STANDARD),
    ):
        for path in _glob_paths([pattern]):
            entries.append((str(path), source))
    for root in _conda_roots(home, env, platform):
        for pattern in (
            str(root / "bin" / "Rscript"),
            str(root / "envs" / "*" / "bin" / "Rscript"),
        ):
            for path in _glob_paths([pattern]):
                entries.append((str(path), SOURCE_CONDA))
    return entries


# --------------------------------------------------------------------------- #
# 对外入口
# --------------------------------------------------------------------------- #
def _default_platform() -> str:
    if os.name == "nt":
        return "win32"
    if sys.platform == "darwin":
        return "darwin"
    return sys.platform or "linux"


def discover_candidates(
    kind: str,
    *,
    platform: Optional[str] = None,
    home: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
    runner: Optional[Runner] = None,
    registry_python: Optional[list[tuple[str, str]]] = None,
    registry_r: Optional[list[tuple[str, str]]] = None,
    which: Optional[Callable[[str], Optional[str]]] = None,
    timeout: float = DEFAULT_PROBE_TIMEOUT,
) -> list[dict[str, Any]]:
    """枚举并探测某一类（python / r）候选，返回结构化列表。"""
    plat = platform or _default_platform()
    home_dir = _home_dir(home)
    env_map = os.environ if env is None else env
    if which is None:
        path_env = _env_get(env_map, "PATH", "")

        def which(name: str) -> Optional[str]:
            return shutil.which(name, path=path_env)

    if kind == KIND_PYTHON:
        entries = _python_entries_for_platform(
            plat, home_dir, env_map, which, registry_python
        )
    elif kind == KIND_R:
        entries = _r_entries_for_platform(
            plat, home_dir, env_map, which, registry_r
        )
    else:
        raise ValueError(f"未知依赖类型：{kind}")

    results: list[dict[str, Any]] = []
    seen: set[str] = set()
    for exe, source in entries:
        try:
            exe_path = Path(str(exe)).expanduser()
            key = os.path.normcase(os.path.abspath(str(exe_path)))
        except Exception:
            continue
        if key in seen:
            continue
        seen.add(key)
        try:
            candidate = probe_candidate(
                kind, exe_path, source, runner=runner, timeout=timeout
            )
        except Exception as exc:  # noqa: BLE001 - 单条失败不中断
            candidate = {
                "kind": kind,
                "path": str(exe_path),
                "executable": str(exe_path),
                "version": None,
                "source": source,
                "applicable": False,
                "reason": f"探测异常：{exc}",
            }
        # 只把真实存在或探测有结果的条目留下（不存在的由 probe_candidate 标 reason）
        if candidate.get("version") is None and not exe_path.is_file():
            continue
        results.append(candidate)
    return results


def discover_dependencies(
    *,
    platform: Optional[str] = None,
    home: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
    runner: Optional[Runner] = None,
    registry_python: Optional[list[tuple[str, str]]] = None,
    registry_r: Optional[list[tuple[str, str]]] = None,
    which: Optional[Callable[[str], Optional[str]]] = None,
    timeout: float = DEFAULT_PROBE_TIMEOUT,
) -> list[dict[str, Any]]:
    """扫描本机全部 Python / R 候选（先 Python 后 R，各自去重）。"""
    python = discover_candidates(
        KIND_PYTHON,
        platform=platform,
        home=home,
        env=env,
        runner=runner,
        registry_python=registry_python,
        which=which,
        timeout=timeout,
    )
    r_candidates = discover_candidates(
        KIND_R,
        platform=platform,
        home=home,
        env=env,
        runner=runner,
        registry_r=registry_r,
        which=which,
        timeout=timeout,
    )
    return python + r_candidates


def scan_dependencies(**kwargs: Any) -> dict[str, Any]:
    """扫描并按类型分组返回：``{python:[...], r:[...], candidates:[...]}``。"""
    candidates = discover_dependencies(**kwargs)
    return {
        "python": [item for item in candidates if item["kind"] == KIND_PYTHON],
        "r": [item for item in candidates if item["kind"] == KIND_R],
        "candidates": candidates,
    }


_R_INSTALL_RE = re.compile(
    r"^(.*?)/(?:bin/(?:x64/)?rscript(?:\.exe|\.cmd)?|resources/bin/rscript)$",
    re.IGNORECASE,
)


def _normalize_path_key(path: Any) -> str:
    raw = str(path or "").strip()
    if not raw:
        return ""
    try:
        expanded = os.path.expanduser(raw)
        return os.path.normcase(os.path.abspath(expanded)).replace("\\", "/")
    except OSError:
        return raw.replace("\\", "/").lower()


def _candidate_identity(kind: str, executable: Any) -> tuple[str, str]:
    """候选去重键：同一可执行文件；R 同一安装的 ``bin/x64/Rscript.exe`` 与
    ``bin/Rscript(.exe|.cmd)`` 视为同一安装（避免重复列出）。"""
    norm = _normalize_path_key(executable)
    if not norm:
        return (kind, "")
    if kind == KIND_R:
        match = _R_INSTALL_RE.match(norm)
        if match:
            return (kind, "install:" + match.group(1))
    return (kind, "exe:" + norm)


def dedupe_candidates(
    candidates: Iterable[Mapping[str, Any]], kind: Optional[str] = None
) -> list[dict[str, Any]]:
    """按安装/可执行文件去重，保留首次出现顺序（不改变候选内容）。"""
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for item in candidates or []:
        if not isinstance(item, Mapping):
            continue
        item_kind = str(item.get("kind") or kind or "")
        exe = item.get("executable") or item.get("path") or ""
        key = _candidate_identity(item_kind, exe)
        if not key[1] or key in seen:
            continue
        seen.add(key)
        out.append(dict(item))
    return out


def _find_candidate(
    candidates: Iterable[Mapping[str, Any]], executable: Any
) -> Optional[dict[str, Any]]:
    target = _normalize_path_key(executable)
    if not target:
        return None
    for item in candidates or []:
        if _normalize_path_key(item.get("executable") or item.get("path")) == target:
            return dict(item)
    return None


def normalize_choice(choice: Any) -> str:
    """把设置页 / 下载器 / CLI 的选择串归一为 ``auto`` / ``download`` / ``reuse:<路径>``。"""
    raw = "" if choice is None else str(choice).strip()
    if not raw or raw.lower() in (CHOICE_AUTO, "null"):
        return CHOICE_AUTO
    if raw.lower() == CHOICE_DOWNLOAD:
        return CHOICE_DOWNLOAD
    for prefix in ("reuse::", "reuse:"):
        if raw.startswith(prefix):
            path = raw[len(prefix):].strip()
            return f"reuse:{path}" if path else CHOICE_AUTO
    return f"reuse:{raw}"


def choice_to_preference(choice: Any) -> str:
    """持久化偏好口径：``auto`` / ``download`` / ``reuse``（可区分显式下载与自动）。"""
    normalized = normalize_choice(choice)
    if normalized == CHOICE_DOWNLOAD:
        return CHOICE_DOWNLOAD
    if normalized.startswith("reuse:"):
        return "reuse"
    return CHOICE_AUTO


def resolve_selection(
    kind: str, choice: Any, candidates: Iterable[Mapping[str, Any]]
) -> dict[str, Any]:
    """共享选择解析（纯函数）：``auto`` 复用首个适用候选，无候选则下载官方；
    ``download`` 显式下载官方；``reuse:<路径>`` 复用指定候选。"""
    deduped = dedupe_candidates(candidates, kind=kind)
    normalized = normalize_choice(choice)
    if normalized == CHOICE_DOWNLOAD:
        return {
            "kind": kind,
            "choice": CHOICE_DOWNLOAD,
            "mode": "download",
            "executable": None,
            "download": True,
            "auto": False,
            "reason": "用户选择下载官方依赖",
        }
    if normalized.startswith("reuse:"):
        path = normalized[len("reuse:"):]
        matched = _find_candidate(deduped, path)
        reason = str((matched or {}).get("reason") or "显式选择候选")
        return {
            "kind": kind,
            "choice": f"reuse:{path}",
            "mode": "reuse",
            "executable": path,
            "download": False,
            "auto": False,
            "reason": reason,
        }
    picked = pick_default_candidate(deduped, kind)
    if picked is not None:
        return {
            "kind": kind,
            "choice": CHOICE_AUTO,
            "mode": "reuse",
            "executable": str(picked.get("executable")),
            "download": False,
            "auto": True,
            "reason": str(picked.get("reason") or "自动复用首个适用候选"),
        }
    return {
        "kind": kind,
        "choice": CHOICE_AUTO,
        "mode": "download",
        "executable": None,
        "download": True,
        "auto": True,
        "reason": "未找到适用的本机候选，下载官方依赖",
    }


def pick_default_candidate(
    candidates: Iterable[Mapping[str, Any]], kind: Optional[str] = None
) -> Optional[dict[str, Any]]:
    """默认复用的候选：去重后第一条 ``applicable=True``（可选按 kind 过滤）。"""
    for item in dedupe_candidates(candidates, kind=kind):
        if kind is not None and item.get("kind") != kind:
            continue
        if item.get("applicable"):
            return dict(item)
    return None


def group_by_source(
    candidates: Iterable[Mapping[str, Any]]
) -> dict[str, list[dict[str, Any]]]:
    """按来源分组（设置页 / 下载器展示用；保持发现顺序；调用方先套 dedupe）。"""
    groups: dict[str, list[dict[str, Any]]] = {}
    for item in candidates:
        source = str(item.get("source") or "unknown")
        groups.setdefault(source, []).append(dict(item))
    return groups


# --------------------------------------------------------------------------- #
# Provider / kind 注册表（插件友好：后续可扩展新 kind，不改选择/分组契约）
# --------------------------------------------------------------------------- #
_PROVIDERS: dict[str, dict[str, Any]] = {}


def register_provider(
    kind: str,
    *,
    label: str,
    discover: Callable[..., list[dict[str, Any]]] = None,  # type: ignore[assignment]
    classify: Optional[Callable[[Any], tuple[bool, str]]] = None,
    inspect: Optional[Callable[..., dict[str, Any]]] = None,
) -> dict[str, Any]:
    """注册/覆盖一个依赖提供者描述（纯元数据，不触发扫描）。"""
    if not isinstance(kind, str) or not kind.strip():
        raise ValueError("provider kind 必须是非空字符串")
    entry = {
        "kind": kind.strip(),
        "label": str(label or kind),
        "discover": discover or discover_candidates,
        "classify": classify,
        "inspect": inspect or inspect_dependency,
    }
    _PROVIDERS[entry["kind"]] = entry
    return dict(entry)


def get_provider(kind: str) -> Optional[dict[str, Any]]:
    return _PROVIDERS.get(str(kind))


def list_providers() -> list[str]:
    return list(_PROVIDERS)


__all__ = [
    "KIND_PYTHON",
    "KIND_R",
    "KINDS",
    "CHOICE_AUTO",
    "CHOICE_DOWNLOAD",
    "PYTHON_APPLICABLE_MAJOR",
    "PYTHON_APPLICABLE_MINOR",
    "PYTHON_COMPAT_LABEL",
    "R_MIN_VERSION",
    "R_COMPAT_LABEL",
    "DEFAULT_PROBE_TIMEOUT",
    "SCAN_SKIP_NAMES",
    "parse_version",
    "classify_python_version",
    "classify_r_version",
    "is_applicable_python",
    "is_applicable_r",
    "parse_python_output",
    "parse_r_output",
    "read_python_version",
    "read_r_version",
    "probe_candidate",
    "inspect_dependency",
    "discover_candidates",
    "discover_dependencies",
    "scan_dependencies",
    "pick_default_candidate",
    "group_by_source",
    "dedupe_candidates",
    "normalize_choice",
    "choice_to_preference",
    "resolve_selection",
    "register_provider",
    "get_provider",
    "list_providers",
]


# 内置 provider：本批只注册现有 Python / R 运行时（不扩 R 包 / uv / 外部工具）。
register_provider(
    KIND_PYTHON,
    label="Python",
    discover=discover_candidates,
    classify=classify_python_version,
    inspect=inspect_dependency,
)
register_provider(
    KIND_R,
    label="R",
    discover=discover_candidates,
    classify=classify_r_version,
    inspect=inspect_dependency,
)
