#!/usr/bin/env python3
"""toxlib 独立卸载器（Windows，b-1074 补充项 7）。

由 ``build-installer.py`` 一并构建为 ``uninstaller.exe``（PyInstaller ``--windowed``），
安装完成时由 ``installer.py`` 复制到安装根 ``<root>\\uninstaller.exe``。**只放安装目录内**，
不建开始菜单 / 桌面快捷方式。

行为（用户已定范围）：

- 确认页列出将删除的内容；``<root>`` 下只删安装器创建的程序文件与安装产物；
- 删除项目级 skill junction 链接（仅移除链接，绝不删共享 skill 源）；
- 删除 ``~/.toxlib/installer.json`` 与安装器创建的桌面 ``toxlib.lnk``；
- **用户数据（数据根，默认 ``~/.toxlib``；旧 ``~/.toxlocal`` 仍兼容读取）默认保留**，
  界面勾选「同时删除用户数据」才删除；
- 删除限指定路径并做存在性 / 越界校验；失败给中文提示并允许重试；
- ``uninstaller.exe`` 自身在退出后由隐藏 PowerShell 延迟删除，不在运行时强删。

纯标准库 + tkinter（与 installer.py 同口径）。可导入的纯函数（``build_uninstall_plan`` /
``execute_uninstall`` 等）供定向测试使用，不依赖窗口。
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

APP_NAME = "toxlib"
DESKTOP_LINK_NAME = "toxlib.lnk"
DEFAULT_CONFIG_PATH = "~/.toxlib/installer.json"
DEFAULT_DATA_DIR = "~/.toxlib"
DEFAULT_SKILL_SOURCE_DIR = "~/.toxlib/skill-source/toxlib"
#: b-1216：Windows CLI shim（安装器在 ~/.local/bin 创建）。
CLI_SHIM_NAME = "toxlib.cmd"
CLI_SHIM_MARKER = "rem toxlib cli shim"

#: 安装器在安装根创建的程序目录（包内容 + 运行时）。根内用户自建的其它文件不删。
#: ``.toxlib-update`` 是 b-1120 方案 A 的更新产物目录（staging/backup/rollback 与
#: applied-manifest.json 都在其内），卸载时整目录清理。
ROOT_DIR_NAMES = (
    ".python",
    ".venv",
    ".toxlib-update",
    "r_portable",
    "_internal",
    "toxlib",
    "adapters",
    "core",
    "plugins",
    "contracts",
    "tests",
    "tools",
    "docs",
)
#: 安装器在安装根创建的文件（b-1120 A1：toxlib.exe 摊平到根，与 uninstaller.exe 同级）。
ROOT_FILE_NAMES = (
    "toxlib.exe",
    "uv.exe",
    "uninstaller.exe",
    "install.log",
    "installdir.txt",
    "pyproject.toml",
    "README.md",
)

FILE_RETRY_INITIAL = 0.1
FILE_RETRY_MAX_DELAY = 1.6
FILE_RETRY_TOTAL_SECONDS = 60.0
PS_TIMEOUT = 30


class UninstallError(Exception):
    """卸载失败（中文文案）。"""


@dataclass(frozen=True)
class UninstallTarget:
    path: Path
    kind: str  # "dir" | "file" | "link"
    label: str


def _norm(path) -> str:
    return os.path.normcase(os.path.abspath(os.path.expanduser(str(path))))


def _same_path(left, right) -> bool:
    return _norm(left) == _norm(right)


def _is_within(child: Path, base: Path) -> bool:
    try:
        child_abs = os.path.abspath(os.path.expanduser(str(child)))
        base_abs = os.path.abspath(os.path.expanduser(str(base)))
        common = os.path.commonpath([base_abs, child_abs])
    except (ValueError, OSError):
        return False
    return os.path.normcase(common) == os.path.normcase(base_abs)


def _is_protected(path: Path) -> bool:
    """拒绝驱动器根 / 用户主目录 / Windows 系统目录这类危险目标。"""
    norm = _norm(path)
    if len(Path(norm).parts) <= 1:
        return True
    if norm == _norm(Path.home()):
        return True
    sysroot = os.environ.get("SystemRoot") or os.environ.get("WINDIR")
    if sysroot:
        root_norm = _norm(sysroot)
        if norm == root_norm or norm.startswith(root_norm + os.sep):
            return True
    return False


def validate_root(root: Path) -> Path:
    raw = Path(os.path.expanduser(str(root)))
    if not raw.is_absolute():
        raise UninstallError(f"安装根必须是绝对路径：{root}")
    resolved = Path(os.path.abspath(str(raw)))
    if _is_protected(resolved):
        raise UninstallError(f"拒绝卸载到受保护路径：{resolved}")
    if resolved.exists() and not resolved.is_dir():
        raise UninstallError(f"安装根不是文件夹：{resolved}")
    return resolved


def assert_within(base: Path, child: Path) -> Path:
    """确认 ``child`` 严格位于 ``base`` 内；越界抛 ``UninstallError``。"""
    base_abs = os.path.abspath(os.path.expanduser(str(base)))
    child_abs = os.path.abspath(os.path.expanduser(str(child)))
    try:
        common = os.path.commonpath([base_abs, child_abs])
    except ValueError as exc:
        raise UninstallError(f"路径越界，拒绝删除：{child}（不在 {base} 内）") from exc
    if os.path.normcase(common) != os.path.normcase(base_abs):
        raise UninstallError(f"路径越界，拒绝删除：{child}（不在 {base} 内）")
    if os.path.normcase(child_abs) == os.path.normcase(base_abs):
        raise UninstallError(f"路径越界，拒绝删除目录本身：{child}")
    return Path(child_abs)


def _is_link(path: Path) -> bool:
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


def _remove_link_only(path: Path) -> None:
    """只移除 junction / symlink 自身，不进入目标目录删内容。"""
    isjunction = getattr(os.path, "isjunction", None)
    if isjunction is not None:
        try:
            if isjunction(path):
                os.rmdir(path)
                return
        except OSError:
            pass
    if path.is_symlink():
        os.unlink(path)
        return
    # 兜底：Windows 目录 junction 也可用 rmdir 移除重解析点
    os.rmdir(path)


def _is_busy_error(exc: BaseException) -> bool:
    if isinstance(exc, PermissionError):
        return True
    if isinstance(exc, OSError):
        if exc.errno in (13, 1, 16):  # EACCES / EPERM / EBUSY
            return True
        if getattr(exc, "winerror", None) in (5, 32):
            return True
    return False


def _retry_fs(func, *args, total_seconds: float = FILE_RETRY_TOTAL_SECONDS, **kwargs):
    start = time.monotonic()
    delay = FILE_RETRY_INITIAL
    while True:
        try:
            return func(*args, **kwargs)
        except OSError as exc:
            if not _is_busy_error(exc):
                raise
            elapsed = time.monotonic() - start
            if elapsed >= total_seconds:
                raise
            wait = min(delay, max(0.0, total_seconds - elapsed))
            time.sleep(wait)
            delay = min(delay * 2, FILE_RETRY_MAX_DELAY)


def read_install_config(path: Path | None = None) -> dict:
    config_path = Path(
        os.path.expanduser(
            str(path or os.environ.get("TOXLIB_INSTALLER_CONFIG") or DEFAULT_CONFIG_PATH)
        )
    )
    try:
        raw = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def resolve_default_data_dir(config: dict | None = None) -> Path:
    value = (config or {}).get("data_dir") or os.environ.get(
        "TOXLIB_DATA_DIR"
    ) or DEFAULT_DATA_DIR
    return Path(os.path.expanduser(str(value)))


def resolve_default_config_path() -> Path:
    return Path(
        os.path.expanduser(
            os.environ.get("TOXLIB_INSTALLER_CONFIG") or DEFAULT_CONFIG_PATH
        )
    )


def _desktop_dir() -> Path | None:
    if os.name != "nt":
        return None
    try:
        import ctypes

        buffer = ctypes.create_unicode_buffer(260)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 0x0010, None, 0, buffer) != 0:
            return None
        text = buffer.value
        return Path(text) if text else None
    except Exception:  # noqa: BLE001
        return None


def _ps_quote(text: str) -> str:
    return "'" + str(text).replace("'", "''") + "'"


def _shortcut_target_path(lnk: Path) -> str | None:
    script = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$sc = $ws.CreateShortcut({_ps_quote(str(lnk))}); "
        "Write-Output $sc.TargetPath"
    )
    try:
        completed = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            text=True,
            timeout=PS_TIMEOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if completed.returncode != 0:
        return None
    target = (completed.stdout or "").strip()
    return target or None


def discover_desktop_shortcut(root: Path, config: dict | None = None) -> Path | None:
    """找安装器创建的桌面 toxlib.lnk：优先配置记录的路径，否则校验 .lnk 目标。"""
    config = config or {}
    recorded = config.get("shortcut")
    if recorded:
        candidate = Path(os.path.expanduser(str(recorded)))
        if candidate.is_file() and candidate.name.lower() == DESKTOP_LINK_NAME:
            return candidate
    folder = _desktop_dir()
    if folder is None:
        return None
    candidate = folder / DESKTOP_LINK_NAME
    if not candidate.is_file() or candidate.name.lower() != DESKTOP_LINK_NAME:
        return None
    target = _shortcut_target_path(candidate)
    # b-1120 A1：根级 toxlib.exe；旧布局 toxlib\toxlib.exe 也兼容识别。
    if target and (
        _same_path(target, Path(root) / "toxlib.exe")
        or _same_path(target, Path(root) / "toxlib" / "toxlib.exe")
    ):
        return candidate
    return None


def _default_cli_shim_path() -> Path:
    return Path(os.path.expanduser(f"~/.local/bin/{CLI_SHIM_NAME}"))


def _is_own_cli_shim(path: Path, root: Path) -> bool:
    """只认安装器生成的 toxlib.cmd（含标记或指向本安装根），不误删他物。"""
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False
    if CLI_SHIM_MARKER in text:
        return True
    root_norm = os.path.normcase(str(root))
    return bool(root_norm) and root_norm in os.path.normcase(text)


def _default_skill_links(config: dict | None) -> list[Path]:
    links = (config or {}).get("skill_links")
    if not isinstance(links, list):
        return []
    return [Path(os.path.expanduser(str(item))) for item in links if item]


def build_uninstall_plan(
    root: Path,
    *,
    data_dir: Path | None = None,
    config_path: Path | None = None,
    remove_user_data: bool = False,
    shortcut_path: Path | None = None,
    skill_links: list[Path] | None = None,
    skill_source_dir: Path | None = None,
    cli_shim_path: Path | None = None,
) -> list[UninstallTarget]:
    """生成卸载目标清单（不执行删除）；所有路径先做存在性与越界校验。"""
    root = validate_root(root)
    config_file = Path(
        os.path.expanduser(
            str(config_path or os.environ.get("TOXLIB_INSTALLER_CONFIG") or DEFAULT_CONFIG_PATH)
        )
    )
    config = read_install_config(config_file) if config_file.is_file() else {}
    shared = Path(
        os.path.expanduser(
            str(skill_source_dir or config.get("skill_source_dir") or DEFAULT_SKILL_SOURCE_DIR)
        )
    )
    if data_dir is None:
        data_dir = resolve_default_data_dir(config)
    if shortcut_path is None and config.get("shortcut"):
        shortcut_path = Path(os.path.expanduser(str(config["shortcut"])))
    if skill_links is None:
        skill_links = _default_skill_links(config)

    plan: list[UninstallTarget] = []

    for name in ROOT_DIR_NAMES:
        candidate = root / name
        if not candidate.exists() and not _is_link(candidate):
            continue
        safe = assert_within(root, candidate)
        kind = "link" if _is_link(safe) else ("dir" if safe.is_dir() else "file")
        plan.append(UninstallTarget(safe, kind, f"安装目录内容：{name}"))
    for name in ROOT_FILE_NAMES:
        candidate = root / name
        if not candidate.exists() and not _is_link(candidate):
            continue
        safe = assert_within(root, candidate)
        kind = "link" if _is_link(safe) else "file"
        plan.append(UninstallTarget(safe, kind, f"安装文件：{name}"))

    # 项目级 skill 链接：只删 junction/symlink 且必须指向共享 skill 源。
    shared_real = _norm(os.path.realpath(str(shared)))
    seen_links: set[str] = set()
    for link in skill_links:
        candidate = Path(os.path.expanduser(str(link)))
        if not _is_link(candidate):
            continue
        if candidate.name.lower() != "toxlib":
            continue
        if candidate.parent.name.lower() != "skills":
            continue
        if candidate.parent.parent.name.lower() != ".claude":
            continue
        key = _norm(candidate)
        if key in seen_links:
            continue
        try:
            link_real = _norm(os.path.realpath(str(candidate)))
        except OSError:
            continue
        if link_real != shared_real:
            continue
        if _is_protected(candidate) or _is_within(candidate, root):
            continue
        seen_links.add(key)
        plan.append(
            UninstallTarget(
                Path(os.path.abspath(str(candidate))),
                "link",
                "项目级 skill 链接（仅移除链接，保留共享源）",
            )
        )

    # b-1216：只移除安装器自己生成的 CLI shim；同名但内容不符的文件不动。
    shim_candidate = Path(cli_shim_path) if cli_shim_path is not None else _default_cli_shim_path()
    if (
        shim_candidate.is_file()
        and not _is_link(shim_candidate)
        and shim_candidate.name.lower() == CLI_SHIM_NAME
        and _is_own_cli_shim(shim_candidate, root)
        and not _is_protected(shim_candidate)
    ):
        plan.append(
            UninstallTarget(
                Path(os.path.abspath(str(shim_candidate))),
                "file",
                "CLI shim（toxlib.cmd）",
            )
        )

    if shortcut_path is not None:
        candidate = Path(os.path.expanduser(str(shortcut_path)))
        if (
            candidate.is_file()
            and candidate.name.lower() == DESKTOP_LINK_NAME
            and not _is_protected(candidate)
        ):
            plan.append(
                UninstallTarget(
                    Path(os.path.abspath(str(candidate))), "file", "桌面快捷方式 toxlib.lnk"
                )
            )

    if remove_user_data:
        user_data = Path(os.path.expanduser(str(data_dir)))
        if not user_data.is_absolute():
            raise UninstallError(f"用户数据目录必须是绝对路径：{user_data}")
        user_data = Path(os.path.abspath(str(user_data)))
        if _is_protected(user_data):
            raise UninstallError(f"拒绝删除受保护的用户数据路径：{user_data}")
        user_norm = _norm(user_data)
        root_norm = _norm(root)
        if user_norm == root_norm or root_norm.startswith(user_norm + os.sep):
            raise UninstallError(f"拒绝删除包含安装根的路径：{user_data}")
        if user_data.exists() or _is_link(user_data):
            kind = "link" if _is_link(user_data) else (
                "dir" if user_data.is_dir() else "file"
            )
            plan.append(
                UninstallTarget(
                    user_data, kind, f"用户数据（{data_dir}，含项目与示例）"
                )
            )

    if config_file.exists() and config_file.is_file():
        if config_file.name.lower() != "installer.json":
            raise UninstallError(f"配置文件名不合法，拒绝删除：{config_file}")
        if _is_protected(config_file):
            raise UninstallError(f"拒绝删除受保护的配置文件：{config_file}")
        plan.append(
            UninstallTarget(
                Path(os.path.abspath(str(config_file))),
                "file",
                "安装器配置（~/.toxlib/installer.json）",
            )
        )
    return plan


def remove_target(target: UninstallTarget) -> None:
    path = Path(target.path)
    if not path.exists() and not _is_link(path):
        return
    if target.kind == "link" or _is_link(path):
        _retry_fs(_remove_link_only, path)
        return
    if path.is_dir():
        _retry_fs(shutil.rmtree, path)
    else:
        _retry_fs(path.unlink)


def execute_uninstall(
    plan: list[UninstallTarget],
    *,
    current_exe: Path | None = None,
    on_progress=None,
) -> dict:
    """执行删除；返回成功/失败/待退出后删除清单，不因单项失败半途崩溃。"""
    succeeded: list[UninstallTarget] = []
    failed: list[tuple[UninstallTarget, str]] = []
    deferred: list[UninstallTarget] = []
    for target in plan:
        if current_exe is not None and _same_path(target.path, current_exe):
            deferred.append(target)
            continue
        if on_progress is not None:
            on_progress(target)
        try:
            remove_target(target)
        except (OSError, UninstallError) as exc:
            failed.append((target, str(exc)))
        else:
            succeeded.append(target)
    return {"succeeded": succeeded, "failed": failed, "deferred": deferred}


def _encode_powershell(script: str) -> str:
    return base64.b64encode(script.encode("utf-16le")).decode("ascii")


def schedule_self_delete(exe: Path, root: Path, *, wait_pid: int | None = None) -> bool:
    """启动隐藏 PowerShell：等待本进程退出后删 ``uninstaller.exe``，再删空安装根。"""
    exe_q = _ps_quote(str(exe))
    root_q = _ps_quote(str(root))
    wait_line = ""
    if wait_pid:
        wait_line = (
            f"try {{ Wait-Process -Id {int(wait_pid)} -Timeout 15 "
            "-ErrorAction SilentlyContinue } catch {}"
        )
    script = (
        f"{wait_line}; Start-Sleep -Milliseconds 500; "
        f"Remove-Item -LiteralPath {exe_q} -Force -ErrorAction SilentlyContinue; "
        f"if (Test-Path -LiteralPath {root_q}) {{ "
        f"try {{ Remove-Item -LiteralPath {root_q} -Force -ErrorAction Stop }} catch {{}} }}"
    )
    command = [
        "powershell",
        "-NoProfile",
        "-NonInteractive",
        "-EncodedCommand",
        _encode_powershell(script),
    ]
    try:
        subprocess.Popen(
            command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return True
    except OSError:
        return False


def _existing_self_exe() -> Path | None:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve()
    return None


def resolve_install_root(explicit: str | None = None) -> Path:
    if explicit:
        return Path(os.path.expanduser(explicit)).resolve()
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    env = os.environ.get("TOXLIB_INSTALL_DIR")
    if env:
        return Path(os.path.expanduser(env)).resolve()
    config = read_install_config()
    install_dir = config.get("install_dir")
    if install_dir:
        return Path(os.path.expanduser(str(install_dir))).resolve()
    return Path(__file__).resolve().parent


def plan_lines(plan: list[UninstallTarget]) -> list[str]:
    if not plan:
        return ["没有找到需要删除的安装内容。"]
    lines = []
    for target in plan:
        lines.append(f"• {target.label}\n  {target.path}")
    return lines


def run_yes(
    root: Path, *, remove_user_data: bool = False, config_path: Path | None = None
) -> int:
    cfg_file = config_path or resolve_default_config_path()
    config = read_install_config(cfg_file)
    shortcut = discover_desktop_shortcut(root, config)
    try:
        plan = build_uninstall_plan(
            root,
            data_dir=resolve_default_data_dir(config),
            config_path=cfg_file,
            shortcut_path=shortcut,
            remove_user_data=remove_user_data,
        )
    except UninstallError as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1
    print(f"安装根：{root}")
    for line in plan_lines(plan):
        print(line)
    result = execute_uninstall(plan, current_exe=_existing_self_exe())
    for target, message in result["failed"]:
        print(f"[FAIL] 删除失败：{target.path}（{message}）", file=sys.stderr)
    if result["deferred"]:
        exe = _existing_self_exe()
        for target in result["deferred"]:
            if exe is not None and _same_path(target.path, exe):
                schedule_self_delete(exe, root, wait_pid=os.getpid())
    if result["failed"]:
        print("部分内容删除失败，请关闭占用后重试。", file=sys.stderr)
        return 1
    print("卸载完成。")
    return 0


def run_gui(root: Path, *, config_path: Path | None = None) -> int:
    import tkinter as tk
    from tkinter import messagebox, scrolledtext

    config_file = config_path or resolve_default_config_path()
    config = read_install_config(config_file)
    data_dir = resolve_default_data_dir(config)
    shortcut_path = discover_desktop_shortcut(root, config)
    events: "queue.Queue[tuple]" = queue.Queue()

    try:
        root = validate_root(root)
    except UninstallError as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1

    app = tk.Tk()
    app.title("toxlib 卸载器")
    app.geometry("680x560")
    app.minsize(560, 460)

    tk.Label(
        app, text="toxlib 卸载器", font=("Microsoft YaHei UI", 15, "bold"), anchor="w"
    ).pack(fill="x", padx=14, pady=(12, 2))
    tk.Label(app, text=f"安装根：{root}", anchor="w").pack(fill="x", padx=14)
    tk.Label(
        app,
        text="请确认以下将删除的内容。程序文件与安装产物会被移除；用户项目数据默认保留。",
        anchor="w",
        wraplength=640,
    ).pack(fill="x", padx=14, pady=(4, 8))

    list_box = scrolledtext.ScrolledText(app, height=16, state="disabled", wrap="word")
    list_box.pack(fill="both", expand=True, padx=14, pady=(0, 8))

    data_var = tk.BooleanVar(value=False)
    data_check = tk.Checkbutton(
        app,
        text=f"同时删除用户数据（{data_dir}，含项目与示例）",
        variable=data_var,
        anchor="w",
    )
    data_check.pack(fill="x", padx=14)
    tk.Label(
        app,
        text="默认保留用户数据。勾选后会永久删除上述用户数据目录。",
        anchor="w",
        fg="#666666",
    ).pack(fill="x", padx=14, pady=(0, 8))

    status = tk.Label(app, text="准备就绪", anchor="w")
    status.pack(fill="x", padx=14)

    buttons = tk.Frame(app)
    buttons.pack(fill="x", padx=14, pady=(8, 12))
    uninstall_button = tk.Button(buttons, text="卸载", width=12)
    exit_button = tk.Button(buttons, text="退出", width=12, command=app.destroy)
    retry_button = tk.Button(buttons, text="重试", width=12, state="disabled")
    uninstall_button.pack(side="left")
    retry_button.pack(side="left", padx=(8, 0))
    exit_button.pack(side="right")

    state: dict = {"busy": False}

    def current_plan() -> list[UninstallTarget]:
        return build_uninstall_plan(
            root,
            data_dir=data_dir,
            config_path=config_file,
            remove_user_data=bool(data_var.get()),
            shortcut_path=shortcut_path,
        )

    def refresh_list() -> None:
        try:
            plan = current_plan()
        except UninstallError as exc:
            plan = []
            status.configure(text=f"计划生成失败：{exc}")
        list_box.configure(state="normal")
        list_box.delete("1.0", "end")
        list_box.insert("end", "\n".join(plan_lines(plan)) + "\n")
        list_box.configure(state="disabled")

    def on_toggle(*_args) -> None:
        if not state["busy"]:
            refresh_list()

    data_var.trace_add("write", on_toggle)

    def worker() -> None:
        try:
            plan = current_plan()
            result = execute_uninstall(plan, current_exe=_existing_self_exe())
        except Exception as exc:  # noqa: BLE001 - 界面不甩 traceback
            events.put(("error", str(exc)))
        else:
            events.put(("done", result))

    def start() -> None:
        if state["busy"]:
            return
        state["busy"] = True
        uninstall_button.configure(state="disabled")
        retry_button.configure(state="disabled")
        data_check.configure(state="disabled")
        status.configure(text="正在卸载…")
        threading.Thread(target=worker, daemon=True).start()

    def close_after_success(result: dict) -> None:
        deferred = result.get("deferred") or []
        exe = _existing_self_exe()
        if exe is not None:
            for target in deferred:
                if _same_path(target.path, exe):
                    schedule_self_delete(exe, root, wait_pid=os.getpid())
                    break
        app.destroy()

    def drain() -> None:
        try:
            while True:
                item = events.get_nowait()
                kind = item[0]
                if kind == "done":
                    result = item[1]
                    failures = result.get("failed") or []
                    state["busy"] = False
                    data_check.configure(state="normal")
                    if failures:
                        details = "\n".join(
                            f"{target.path}（{message}）" for target, message in failures
                        )
                        status.configure(text=f"有 {len(failures)} 项删除失败")
                        uninstall_button.configure(state="normal")
                        retry_button.configure(state="normal")
                        messagebox.showerror(
                            "卸载未完成",
                            "以下内容删除失败，请关闭占用它们的程序后点「重试」：\n"
                            + details,
                        )
                    else:
                        status.configure(text="卸载完成")
                        close_after_success(result)
                        return
                elif kind == "error":
                    state["busy"] = False
                    data_check.configure(state="normal")
                    uninstall_button.configure(state="normal")
                    status.configure(text="卸载失败")
                    messagebox.showerror("卸载失败", item[1])
        except queue.Empty:
            pass
        if app.winfo_exists():
            app.after(100, drain)

    uninstall_button.configure(command=start)
    retry_button.configure(command=start)
    refresh_list()
    app.after(100, drain)
    app.mainloop()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="toxlib-uninstaller",
        description="toxlib 独立卸载器（Windows）：删除安装器创建的程序文件与产物。",
    )
    parser.add_argument("--root", default=None, help="安装根目录（默认按 exe 位置 / 配置推导）")
    parser.add_argument(
        "--config", default=None, help="installer.json 路径（默认 ~/.toxlib/installer.json）"
    )
    parser.add_argument("--yes", "-y", action="store_true", help="非交互模式")
    parser.add_argument(
        "--remove-data",
        action="store_true",
        help="同时删除用户数据（数据根默认 ~/.toxlib；仅 --yes 模式；GUI 里由复选框控制）",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(list(sys.argv[1:] if argv is None else argv))
    root = resolve_install_root(args.root)
    config_path = Path(os.path.expanduser(args.config)) if args.config else None
    if args.yes:
        return run_yes(
            root,
            remove_user_data=args.remove_user_data,
            config_path=config_path,
        )
    return run_gui(root, config_path=config_path)


if __name__ == "__main__":
    raise SystemExit(main())
