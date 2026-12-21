#!/usr/bin/env python3
"""toxlib 薄壳启动器（Windows，b-915；b-941 改 GUI 子系统）。

对标 ``tools/mac/launcher/ToxlibLauncher.swift``。只做「把已装好的软件本体启动
起来」，不下载、不查版、不打包、不装依赖——那些是首装下载器（批②）的事。

做的事：

1. 找仓库根：``TOXLIB_HOME`` > exe 同级 ``installdir.txt`` > ``%LOCALAPPDATA%\\toxlib``
   > ``<exe 目录>``（b-1120 A1 根级薄壳） > ``<exe 目录>\\..``（旧子目录布局）；
   判据是 ``adapters/ui/server.py`` 存在；
2. 用 ``<仓库>\\.venv\\Scripts\\python.exe``（或 ``TOXLIB_PYTHON``）跑 ``-m adapters.ui``；
3. 命令行参数原样转发，cwd 设为仓库根；
4. 注入 ``TOXLIB_LAUNCHER``（本 exe 的绝对路径），供软件内「重启」重新拉起；
5. 等子进程退出，原样返回它的退出码；
6. 致命错误（找不到根 / 缺 .venv / 起子进程失败）：写 ``launcher.log`` + MessageBox。

**GUI 子系统（b-941）**：本壳用 PyInstaller ``--windowed`` 构建，Windows 不会给它
分配控制台，双击后 GUI 背后不会多一个常驻终端窗口。子进程必须用
``CREATE_NO_WINDOW`` 起——``python.exe`` 是 Console 子系统，父进程没有控制台时它
会自己新建一个可见窗口（b-940 实测）。因此本壳**不再转发 Ctrl+C / Ctrl+Break**
（b-941 拍板放弃：GUI 子系统下没有控制台接收这些事件）。

**纯标准库**：不 import 第三方、不 import 项目代码——``.venv`` 还没建好时它
也要能跑，才能给出中文提示。缺环境时弹 MessageBox、写日志并退 2（Mac 安装器口径：
0 成功 / 1 失败 / 2 用法错误），绝不甩 traceback。

构建见同目录 ``build-launcher.py``。
"""

from __future__ import annotations

import ctypes
import datetime
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

#: 判断一个目录是不是 toxlib 源码根。
ROOT_MARKER = Path("adapters") / "ui" / "server.py"

#: Windows 退出码：控制台用法错误（沿用 Mac 安装器口径）。
EXIT_USAGE = 2

#: 最近一次解析出的安装根，供顶层异常兜底写日志用（找不到根时为 None）。
_ROOT: Path | None = None


def _say(message: str) -> None:
    """尽力写到可见流：GUI 子系统下 stderr 可能是 None 或黑洞，绝不因此崩溃。"""
    stream = sys.stderr
    if stream is None:
        return
    try:
        print(f"toxlib: {message}", file=stream)
    except (OSError, ValueError):
        pass


def _debug(message: str) -> None:
    """排障用：设 ``TOXLIB_LAUNCHER_DEBUG=<文件>`` 才写，默认零开销。"""
    path = os.environ.get("TOXLIB_LAUNCHER_DEBUG")
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(message + "\n")
    except OSError:
        pass


def _log_path(root: Path | None) -> Path | None:
    """致命错误的日志落点（b-941）。

    能定位安装根时写 ``<root>\\launcher.log``，让排障信息跟着安装走；定位不到时
    退回 ``%LOCALAPPDATA%\\toxlib\\launcher.log``。两者都拿不到（无 LOCALAPPDATA）
    时返回 None，只靠 MessageBox。
    """
    if root is not None:
        return root / "launcher.log"
    base = os.environ.get("LOCALAPPDATA")
    if not base:
        return None
    return Path(base) / "toxlib" / "launcher.log"


def _write_log(path: Path | None, message: str) -> bool:
    """追加一条带时间的日志；目录不存在就建。失败返回 False，绝不抛出。"""
    if path is None:
        return False
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(f"[{stamp}] {message}\n")
        return True
    except OSError:
        return False


def _message_box(text: str) -> None:
    """GUI 子系统下唯一可靠的可见出口（双击场景没有控制台可打印）。"""
    try:
        # MB_OK | MB_ICONERROR = 0x0 | 0x10
        ctypes.windll.user32.MessageBoxW(None, text, "toxlib 启动失败", 0x10)
    except Exception:  # noqa: BLE001 - 弹窗失败也不能再抛
        pass


def _fail(message: str, root: Path | None, code: int) -> int:
    """致命错误统一出口：中文提示 + 日志文件 + MessageBox，返回退出码。

    b-1120：版本口径取 ``core/version.py``（薄壳 exe 更新时不重建，FileVersion 滞后）。
    """
    version = _source_version(root)
    if version:
        message = f"{message}\n版本：{version}"
    _say(message)
    path = _log_path(root)
    if _write_log(path, message):
        text = f"{message}\n\n日志：{path}"
    elif path is not None:
        text = f"{message}\n\n日志写入失败：{path}"
    else:
        text = message
    _message_box(text)
    return code


def _exe_dir() -> Path:
    """本 exe 所在目录；开发态直接跑 .py 时退回脚本目录。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def _pointer_dir() -> Path | None:
    """读 exe 同级的 ``installdir.txt`` 指针文件（等价 Mac 的 Resources/installdir）。"""
    pointer = _exe_dir() / "installdir.txt"
    try:
        text = pointer.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return Path(text) if text else None


def _local_appdata_dir() -> Path | None:
    base = os.environ.get("LOCALAPPDATA")
    return Path(base) / "toxlib" if base else None


def _find_root() -> Path | None:
    # 显式覆盖优先且是权威的：TOXLIB_HOME 指向的目录不合法就直接报错，
    # 不再回退到指针文件 / 默认目录——否则「指错目录」会静默启动另一个安装。
    home = os.environ.get("TOXLIB_HOME")
    if home:
        candidate = Path(home)
        try:
            if (candidate / ROOT_MARKER).is_file():
                return candidate.resolve()
        except OSError:
            pass
        return None

    candidates: list[Path] = []
    pointer = _pointer_dir()
    if pointer is not None:
        candidates.append(pointer)
    local = _local_appdata_dir()
    if local is not None:
        candidates.append(local)
    # b-1120 A1：根级 toxlib.exe 的 exe 目录本身就是安装根；旧布局
    # ``<root>\toxlib\toxlib.exe`` 仍在 parent。两者都列，根级优先。
    candidates.append(_exe_dir())
    candidates.append(_exe_dir().parent)

    for candidate in candidates:
        try:
            if (candidate / ROOT_MARKER).is_file():
                return candidate.resolve()
        except OSError:
            continue
    return None


def _source_version(root: Path | None) -> str:
    """版本真源：``<root>/core/version.py`` 的 TOOL_VERSION_NUMBER（不读 exe 资源）。"""
    if root is None:
        return ""
    try:
        text = (root / "core" / "version.py").read_text(encoding="utf-8")
    except OSError:
        return ""
    match = re.search(r"TOOL_VERSION_NUMBER\s*=\s*[\"']([^\"']+)[\"']", text)
    return match.group(1) if match else ""


def _settings_path() -> Path:
    """与 ``adapters.ui.settings`` 同口径的 settings.json 位置（纯标准库）。"""
    raw = os.environ.get("TOXLIB_SETTINGS")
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


def _selected_python() -> Path | None:
    """设置页保存的 Python 解释器选择（``dependencies.python``）；不存在则 None。"""
    try:
        raw = json.loads(_settings_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    deps = raw.get("dependencies") if isinstance(raw, dict) else None
    value = deps.get("python") if isinstance(deps, dict) else None
    if not value:
        return None
    try:
        path = Path(str(value)).expanduser()
    except (OSError, ValueError):
        return None
    return path if path.is_file() else None


def _find_python(root: Path) -> Path | None:
    override = os.environ.get("TOXLIB_PYTHON")
    if override:
        python = Path(override)
        return python if python.is_file() else None
    venv_python = root / ".venv" / "Scripts" / "python.exe"
    if venv_python.is_file():
        return venv_python
    # b-1086：隔离 .venv 缺失时，回退到设置页保存的依赖解释器（下次启动生效）。
    selected = _selected_python()
    if selected is not None:
        return selected
    # 安装器内置 Python（复用/下载均可用；仍需 .venv 里装好依赖）。
    bundled = root / ".python" / "python.exe"
    return bundled if bundled.is_file() else None


def _exit_status(code: int) -> int:
    """把 Windows 的无符号退出码换成 C long 能接受的 signed 值。

    ``sys.exit()`` 在 Windows 上拒绝大于 ``2**31-1`` 的整数（OverflowError，
    进程最后以 -1 退出）。子进程被 Ctrl+Break 终止时退出码是 ``0xC000013A``
    （大于 2**31），必须转成有符号数才能原样传给 ExitProcess。
    """
    unsigned = int(code) & 0xFFFFFFFF
    return unsigned - 0x100000000 if unsigned >= 0x80000000 else unsigned


#: b-1213：传给 UI 子进程前剥离的环境变量（Windows 环境键大小写不敏感）。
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
        "TOXLIB_INSTALLER_TEST_START",
        "TOXLIB_INSTALLER_TEST_AUTO_CLOSE",
    }
)


def _child_environment(base: dict[str, str] | None = None) -> dict[str, str]:
    """构造 UI 子进程环境：剥离 Tcl/Tk、Python 与 PyInstaller 污染键后
    注入 ``TOXLIB_LAUNCHER``（b-1213）。不改 ``TOXLIB_NO_DIALOG`` / 其它
    ``TOXLIB_*`` / ``SSL_*``。"""
    source = os.environ if base is None else base
    environment = {
        key: value
        for key, value in source.items()
        if key.upper() not in _CHILD_ENV_STRIP_KEYS
    }
    environment["TOXLIB_LAUNCHER"] = (
        str(Path(sys.executable).resolve())
        if getattr(sys, "frozen", False)
        else str(Path(sys.argv[0]).resolve())
    )
    return environment


def main(argv: list[str] | None = None) -> int:
    global _ROOT
    args = list(sys.argv[1:] if argv is None else argv)

    root = _find_root()
    if root is None:
        home = os.environ.get("TOXLIB_HOME")
        if home:
            message = (
                f"TOXLIB_HOME 指向的目录不是 toxlib 源码根：{home}"
                "（缺 adapters\\ui\\server.py）。请指向已装目录，或去掉 TOXLIB_HOME。"
            )
        else:
            message = (
                "未找到 toxlib 源码目录。请先用首装下载器完成安装，"
                "或把 TOXLIB_HOME 指向已装目录（判据：adapters\\ui\\server.py 存在）。"
            )
        return _fail(message, None, EXIT_USAGE)
    _ROOT = root
    _debug(f"root={root} version={_source_version(root)} launcher={sys.executable}")

    python = _find_python(root)
    if python is None:
        return _fail(
            f"未找到已安装的运行环境 {root}\\.venv\\Scripts\\python.exe。"
            "请先用首装下载器完成安装，或把 TOXLIB_HOME 指向已装目录；"
            "也可以用 TOXLIB_PYTHON 指定解释器。",
            root,
            EXIT_USAGE,
        )

    environment = _child_environment()
    command = [str(python), "-m", "adapters.ui", *args]

    # b-925：本壳是常驻父进程（下面 child.wait()）。它自己的 CWD 若停在安装根内，
    # 子进程做软件内更新（updater.apply_staged 改名安装根）会 WinError 32
    # （b-924 Q1-m 实测：任一进程的 CWD 在根内即失败）。启动前把自身 CWD 移出
    # 安装根；子进程仍以 cwd=str(root) 启动，root 解析全走绝对路径，其余行为不变。
    try:
        os.chdir(tempfile.gettempdir())
    except OSError:
        pass

    try:
        child = subprocess.Popen(
            command,
            cwd=str(root),
            env=environment,
            # b-941：GUI 子系统下本壳没有控制台；python.exe 是 Console 子系统，
            # 不屏蔽就会自建一个可见控制台窗口（b-940 实测）。CREATE_NO_WINDOW
            # 让子进程带一个隐藏控制台，GUI 正常且无可见窗口。
            creationflags=(
                subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
            ),
        )
    except OSError as exc:
        return _fail(f"启动失败：{exc}", root, 1)

    code = child.wait()
    _debug(f"child exit {code}")
    if code != 0:
        # b-1213：子进程非 0 退出不再静默；写 launcher.log + 弹窗，仍返回原退出码。
        message = (
            f"toxlib 异常退出（退出码 {code}），命令行：{' '.join(command)}。"
            "关闭后从桌面快捷方式重新启动；仍失败请重跑安装器。"
        )
        return _fail(message, root, _exit_status(code))
    return _exit_status(code)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001 - 无控制台时不甩 traceback
        raise SystemExit(_fail(f"启动失败：{exc}", _ROOT, 1))
