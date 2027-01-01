"""``python -m adapters.ui``：先起服务、再在界面里打开 / 初始化项目。

``--project`` 可选；``--port`` 默认 8765（固定端口，双击 ``start-ui.bat`` 即用）；
``--open-browser`` 用标准库 ``webbrowser`` 打开。pywebview 可用且未指定 ``--open-browser``
时仍可开窗。只绑回环地址，不监听 ``0.0.0.0``。

启动前先探端口：若被**旧版 toxlib 界面**占用（历史 bug：旧进程内存白名单缺新文件，
页面 404 点不动），自动关闭旧实例再起新服务；被别的程序占用则报错退出，不静默共存。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from urllib.parse import quote

# b-1220：启动自愈（清安装根 __pycache__ + 刷新自有 CLI shim）必须早于重型模块
# import，否则旧字节码可能已被加载；开发态 / 无 installer.json 时 no-op，失败不阻断。
try:
    from adapters import updater as _startup_updater

    _startup_updater.repair_install_on_startup()
except Exception:
    pass

from . import settings as settings_store
from . import ui_runtime
from adapters.plugins import load_plugins
from adapters.resource_paths import bundle_root
from .server import (
    _build_stamp,
    consume_restart_request,
    make_server,
    set_app_icon_refresher,
    set_restart_window_closer,
)


def _port_in_use(host: str, port: int, timeout: float = 0.3) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        try:
            sock.connect((host, int(port)))
            return True
        except OSError:
            return False


def _served_by_toxlib(host: str, port: int) -> bool:
    """问 ``/api/health``：旧版 toxlib 服务也认这个接口（早于 ``/api/ui-version``）。"""
    try:
        with urllib.request.urlopen(f"http://{host}:{int(port)}/api/health", timeout=1.0) as resp:
            body = json.load(resp)
    except Exception:
        return False
    data = body.get("data") if isinstance(body, dict) else None
    return isinstance(data, dict) and str(data.get("tool_version", "")).startswith("toxlib")


def _listener_pids(port: int) -> list[int]:
    """解析 ``netstat`` / ``lsof`` 找监听该端口的 PID（Windows / macOS / 其它 Unix）。"""
    if sys.platform == "darwin":
        return _listener_pids_darwin(port)
    try:
        out = subprocess.run(
            ["netstat", "-ano"] if os.name == "nt" else ["netstat", "-tlnp"],
            capture_output=True,
            text=True,
            timeout=5,
        ).stdout
    except Exception:
        return []
    pids: set[int] = set()
    for line in out.splitlines():
        parts = line.split()
        if os.name == "nt":
            if len(parts) >= 5 and parts[0].upper() == "TCP" and parts[3].upper() == "LISTENING":
                if parts[1].endswith(f":{port}"):
                    try:
                        pids.add(int(parts[4]))
                    except ValueError:
                        pass
        elif f":{port}" in line and "LISTEN" in line:
            tail = line.split()[-1].split("/")[0]
            if tail.isdigit():
                pids.add(int(tail))
    return sorted(pids)


def _listener_pids_darwin(port: int) -> list[int]:
    """macOS 的 netstat 没有 ``-p``；用 ``lsof -t`` 只取 PID。

    Finder 启动的 .app PATH 只有 ``/usr/bin:/bin:/usr/sbin:/sbin``（PyInstaller 文档），
    所以 ``shutil.which`` 落空时退回系统绝对路径。
    """
    lsof = shutil.which("lsof") or "/usr/sbin/lsof"
    try:
        out = subprocess.run(
            [lsof, "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-t"],
            capture_output=True,
            text=True,
            timeout=5,
        ).stdout
    except Exception:
        return []
    pids: set[int] = set()
    for line in out.splitlines():
        line = line.strip()
        if line.isdigit():
            pids.add(int(line))
    return sorted(pids)


def _terminate(pid: int) -> None:
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/F", "/PID", str(pid)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        pass


def _wait_port_free(host: str, port: int, timeout: float = 5.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not _port_in_use(host, port):
            return True
        time.sleep(0.1)
    return False


def _takeover_stale(host: str, port: int) -> bool:
    """端口被旧版 toxlib 占用时尝试关闭它。返回 True 表示端口已可再用。

    进程可能以更高权限运行（``taskkill`` 报拒绝访问），所以这里只尽力而为：
    关不掉时由调用方回退到下一个可用端口，绝不静默共存到旧进程上。
    """
    if not _port_in_use(host, port):
        return True
    if not _served_by_toxlib(host, port):
        return False
    pids = [pid for pid in _listener_pids(port) if pid != os.getpid()]
    print(f"检测到旧版 toxlib 界面占用 {host}:{port}（PID {pids or '未知'}），尝试关闭后重启…")
    for pid in pids:
        _terminate(pid)
    return _wait_port_free(host, port)


def _resolve_server(host: str, requested: int) -> tuple[object | None, int, str]:
    """选端口起服务：优先原端口，关不掉的旧实例 / 被占用则顺延到空闲端口。

    返回 ``(server, port, note)``；``server`` 为 None 表示无可用端口。
    """
    if requested == 0:
        try:
            return make_server(host, 0), 0, ""
        except OSError:
            return None, 0, ""
    note = ""
    if _port_in_use(host, requested):
        if _served_by_toxlib(host, requested) and _takeover_stale(host, requested):
            note = "已关闭旧实例并在原端口重启"
        elif _served_by_toxlib(host, requested):
            note = f"旧实例无法关闭（权限不足），改在备用端口启动；旧窗口可手动关掉"
        else:
            note = f"端口 {requested} 被其它程序占用，改在备用端口启动"
    candidates = [requested] + list(range(requested + 1, requested + 21))
    for port in candidates:
        if _port_in_use(host, port):
            continue
        try:
            return make_server(host, port), port, note
        except OSError:
            continue
    return None, requested, note


def _restart_command(argv_list: list[str]) -> list[str]:
    """按**当前启动方式**重建「再启动一次自己」的命令行（b-655）。

    三种形态（按顺序判定）：

    1. 冻结态（PyInstaller 等 ``sys.frozen``）：``[sys.executable, *args]``；
    2. 显式启动器 ``TOXLIB_LAUNCHER``（安装器 / .app 设置）：重新拉起它，
       参数原样转发；
    3. ``sys.argv[0]`` 是一个**可执行文件**（薄壳 .app 的 Mach-O、控制台脚本）：
       直接重新拉起它——薄壳自己会把参数转给 ``python -m adapters.ui``；
    4. 开发态 ``python -m adapters.ui``（``argv[0]`` 是 ``__main__.py``）：
       darwin 上先试 Toxlib.app 薄壳（b-1700 P6，身份归 toxlib），找不到才用
       ``[sys.executable, "-m", "adapters.ui", *args]``。

    以前无条件用第 4 种：薄壳下 ``sys.executable`` 是 app 自己，``-m adapters.ui``
    变成普通参数 → 旧进程已退出、新进程 argparse 退 2，表现出来就是「点重启应用消失」。
    """
    if getattr(sys, "frozen", False):
        return [sys.executable, *argv_list]
    launcher = os.environ.get("TOXLIB_LAUNCHER")
    if launcher:
        return [launcher, *argv_list]
    argv0 = sys.argv[0] if sys.argv else ""
    if (
        argv0
        and not argv0.endswith(".py")
        and os.path.isfile(argv0)
        and os.access(argv0, os.X_OK)
    ):
        return [argv0, *argv_list]
    # b-1700 F1（P6）：darwin 且能定位 Toxlib.app 薄壳时优先拉起薄壳（身份归 toxlib），
    # 不再裸 python 拉起（Dock 会显示 python3.12）。
    if sys.platform == "darwin":
        app_launcher = ui_runtime.find_macos_app_launcher()
        if app_launcher:
            return [app_launcher, *argv_list]
    return [sys.executable, "-m", "adapters.ui", *argv_list]


#: b-1213：重启子进程前的环境清洗集合（Tcl/Tk + Python + PyInstaller 残留）。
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


def _spawn_restart(argv_list: list[str]) -> None:
    """另起一个新实例（``POST /api/plugins/restart`` 用）。

    旧的监听端口已在 ``server.server_close()`` 释放；新进程沿用原命令行。端口若被
    旧实例短暂占住，由启动时的 ``_takeover_stale`` 接管。
    """
    command = _restart_command(argv_list)
    repo_root = bundle_root()
    subprocess.Popen(
        command, cwd=str(repo_root), close_fds=True, env=_sanitize_child_env()
    )


def _serve_in_background(server: object) -> threading.Thread:
    """把 ``serve_forever`` 放进 daemon 线程（b-655）。

    pywebview 的 ``start()`` **必须在主线程**且阻塞（GUI 事件循环）；HTTP 服务只能
    在工作线程里跑。关窗后由主线程 ``shutdown()`` 停掉这个线程。
    """
    thread = threading.Thread(
        target=server.serve_forever, name="toxlib-http", daemon=True
    )
    thread.start()
    return thread


def _apply_macos_app_icon() -> None:
    """窗口模式：把图标也设成当前进程的 Dock 图标（b-694）。

    只在 macOS 生效；其它平台直接返回（no-op，不会 import objc/AppKit）。
    从 ``TOXLIB_LAUNCHER`` 反推 .app 内的 Resources，或退回源码仓的 AppIcon.png。
    pyobjc 缺失 / 图片读不到都静默——图标只是锦上添花，不能影响开窗。

    〔未在 macOS 实测〕这里只写了代码路径，本机（Windows）无法运行验证。
    """
    if sys.platform != "darwin":
        return
    try:
        from AppKit import NSApplication, NSImage  # type: ignore[import-not-found]
    except Exception:
        return
    candidates: list[str] = []
    launcher = os.environ.get("TOXLIB_LAUNCHER")
    if launcher:
        resources = os.path.join(os.path.dirname(os.path.dirname(launcher)), "Resources")
        candidates += [
            os.path.join(resources, "AppIcon.icns"),
            os.path.join(resources, "AppIcon.png"),
        ]
    candidates.append(
        os.path.join(str(bundle_root()), "tools", "mac", "launcher", "AppIcon.png")
    )
    for candidate in candidates:
        if not os.path.isfile(candidate):
            continue
        try:
            image = NSImage.alloc().initWithContentsOfFile_(candidate)
        except Exception:
            image = None
        if image is not None:
            try:
                NSApplication.sharedApplication().setApplicationIconImage_(image)
            except Exception:
                pass
            return


def _windows_icon_candidates() -> list[str]:
    """窗口图标的候选路径（b-960）：环境变量优先，再找构建产物 / 随包装交付的 ico。

    b-962：安装布局里没有 ``dist/``（``pack_dist`` 排除）也没有根级 ico，
    所以再加一条 ``tools/win/Toxlib.ico``——它是仓内文件、随源码包交付，
    首装解包与软件内更新（整根换新）后都会落到 ``<安装根>\\tools\\win\\``。
    b-1033：自定义应用图标（``<state_home>/app-icon.ico``）插在环境变量之后、构建产物之前。
    """
    candidates: list[str] = []
    env = os.environ.get("TOXLIB_ICON")
    if env:
        candidates.append(env)
    try:
        candidates.append(str(settings_store.state_home() / "app-icon.ico"))
    except Exception:  # noqa: BLE001 - 读状态目录失败不能阻断候选链
        pass
    root = str(bundle_root())
    candidates += [
        os.path.join(root, "dist", "Toxlib.ico"),
        os.path.join(root, "tools", "win", "Toxlib.ico"),
        os.path.join(root, "Toxlib.ico"),
    ]
    exe = sys.executable or ""
    if exe:
        exe_dir = os.path.dirname(exe)
        candidates += [
            os.path.join(exe_dir, "Toxlib.ico"),
            os.path.join(exe_dir, "_internal", "Toxlib.ico"),
            os.path.join(exe_dir, os.pardir, "Toxlib.ico"),
        ]
    return candidates


#: 载入的 HICON 句柄要保持存活，否则窗口会退回默认图标。
_WINDOW_ICON_HANDLES: list[int] = []
#: 串行化图标句柄登记与 WM_SETICON 发送（启动设置与上传后刷新可能并发）。
_WINDOW_ICON_LOCK = threading.Lock()


def _apply_windows_window_icon(title: str = "toxlib", timeout: float = 15.0) -> None:
    """窗口模式：把顶层窗口图标设成自定义图标（标题栏 / 任务栏）——b-960。

    只用标准库 ctypes 调 user32：等窗口出现后 ``WM_SETICON``。图标来源是可定位的
    ``Toxlib.ico``（构建产物 ``dist/`` 或安装根）；找不到 / 取不到窗口都**静默降级**，
    绝不影响开窗（图标是锦上添花）。非 Windows 直接返回。
    """
    if os.name != "nt":
        return
    icon_path = next((p for p in _windows_icon_candidates() if os.path.isfile(p)), None)
    if not icon_path:
        return
    try:
        import ctypes
        from ctypes import wintypes
    except Exception:
        return

    def work() -> None:
        try:
            user32 = ctypes.windll.user32
            user32.FindWindowW.restype = wintypes.HWND
            user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
            user32.LoadImageW.restype = wintypes.HANDLE
            user32.LoadImageW.argtypes = [
                wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                ctypes.c_int, ctypes.c_int, wintypes.UINT,
            ]
            user32.SendMessageW.restype = ctypes.c_ssize_t
            user32.SendMessageW.argtypes = [
                wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
            ]
            deadline = time.time() + timeout
            hwnd = None
            while time.time() < deadline:
                hwnd = user32.FindWindowW(None, title)
                if hwnd:
                    break
                time.sleep(0.2)
            if not hwnd:
                return
            LR_LOADFROMFILE = 0x10
            LR_DEFAULTSIZE = 0x40
            IMAGE_ICON = 1
            WM_SETICON = 0x80
            ICON_SMALL = 0
            ICON_BIG = 1
            cx = user32.GetSystemMetrics(49)  # SM_CXSMICON
            cy = user32.GetSystemMetrics(50)  # SM_CYSMICON
            small = user32.LoadImageW(None, icon_path, IMAGE_ICON, cx, cy, LR_LOADFROMFILE)
            big = user32.LoadImageW(
                None, icon_path, IMAGE_ICON, 0, 0, LR_LOADFROMFILE | LR_DEFAULTSIZE
            )
            with _WINDOW_ICON_LOCK:
                if small:
                    _WINDOW_ICON_HANDLES.append(small)
                    user32.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, small)
                if big:
                    _WINDOW_ICON_HANDLES.append(big)
                    user32.SendMessageW(hwnd, WM_SETICON, ICON_BIG, big)
        except Exception:  # noqa: BLE001 - 设图标失败必须静默，不能影响开窗
            pass

    threading.Thread(target=work, name="toxlib-win-icon", daemon=True).start()


#: 启动检查延迟，避开启动时的资源竞争。
UPDATE_CHECK_DELAY_SECONDS = 5.0


def _start_startup_update_check(stop_event: threading.Event) -> None:
    """启动后延迟几秒查一次版（24h 节流在 updater 里），失败静默。"""

    def work() -> None:
        # 用 Event.wait 而不是 sleep：退出时 set 一下就能干净收尾。
        if stop_event.wait(UPDATE_CHECK_DELAY_SECONDS):
            return
        try:
            from adapters import updater

            updater.maybe_check_and_prefetch(stop_event=stop_event)
        except Exception:  # noqa: BLE001 - 检查失败必须静默，不进问题面板
            pass

    threading.Thread(
        target=work, name="toxlib-update-check", daemon=True
    ).start()


def _staged_failure_matches(last_error: object, info: dict) -> bool:
    """``last_apply_error`` 是否就是这次 staged 的失败记录（防启动自动重试死循环）。"""
    if not isinstance(last_error, dict):
        return False
    return (
        str(last_error.get("version") or "") == str(info.get("version") or "")
        and str(last_error.get("path") or "") == str(info.get("path") or "")
    )


def _record_staged_failure(info: dict, exc: Exception) -> None:
    try:
        from adapters import updater

        updater.record_apply_failure(
            version=info.get("version"),
            staged_path=info.get("path"),
            error=exc,
        )
    except Exception:  # noqa: BLE001 - 记录失败不能反过来阻断启动
        pass


def _maybe_sync_skill_on_startup() -> None:
    """新版本启动时幂等同步 skill 共享源（b-1216）；任何失败都吞掉，不阻断启动。"""
    try:
        from adapters import updater

        updater.sync_skill_on_startup()
    except Exception:
        pass


def _handle_staged_on_startup(argv_list: list[str]) -> bool:
    """普通启动发现 staged 时安全消费（b-1081）。返回 True = 当前进程应退出。

    - ``last_apply_error`` 与当前 staged 匹配 → 不自动重试（避免失败-重启死循环），
      保留旧版继续启动，错误已写进 update.log / update-state，界面可见；
    - Windows：把切换交给安装目录外的 PowerShell helper（等本 PID 退出后交换目录
      并拉起新版本），本进程直接退出；
    - 其它平台：沿用 POSIX rename 直接应用后重启。
    """
    try:
        from adapters import updater

        info = updater.inspect_staged_update()
    except Exception as exc:  # noqa: BLE001 - 检查失败不能让软件打不开
        try:
            from adapters import updater as _updater

            _updater.append_update_log("startup", "inspect_failed", error=exc)
        except Exception:
            pass
        return False
    if info.get("state") == "invalid":
        # b-1177：只清 update-state 里失效的悬挂记录（不删用户磁盘文件，b-1042）。
        cleared = False
        try:
            cleared = updater.clear_invalid_staged_state(info)
        except Exception:
            cleared = False
        try:
            updater.append_update_log(
                "startup",
                "staged_invalid",
                version=info.get("version"),
                message=str(info.get("message") or info.get("reason") or ""),
                details={
                    "reason": info.get("reason"),
                    "staged_path": info.get("path"),
                },
            )
            if cleared:
                updater.append_update_log(
                    "startup",
                    "staged_cleared",
                    version=info.get("version"),
                    details={
                        "reason": info.get("reason"),
                        "staged_path": info.get("path"),
                    },
                )
        except Exception:
            pass
        return False
    if info.get("state") != "ready":
        return False
    try:
        state = updater.load_update_state()
    except Exception:  # noqa: BLE001
        state = {}
    last_error = state.get("last_apply_error")
    if _staged_failure_matches(last_error, info):
        updater.append_update_log(
            "startup",
            "skip_after_failure",
            version=info.get("version"),
            message="发现暂存更新但上次应用失败，保留旧版并提示用户；详见更新日志",
            details={
                "staged_path": info.get("path"),
                "error_type": last_error.get("error_type")
                if isinstance(last_error, dict)
                else None,
            },
        )
        return False
    if os.name == "nt":
        try:
            spawned = updater.spawn_windows_apply_helper(
                staged=info.get("staged"),
                launch_command=_restart_command(argv_list),
                launch_cwd=str(bundle_root()),
                old_pid=os.getpid(),
            )
        except Exception as exc:  # noqa: BLE001
            if getattr(exc, "code", None) == "E_UPDATE_HELPER_BUSY":
                try:
                    updater.append_update_log(
                        "startup",
                        "helper_busy",
                        version=info.get("version"),
                        message="已有更新切换 helper 在运行，本进程退出等待其完成",
                    )
                except Exception:
                    pass
                return True
            _record_staged_failure(info, exc)
            try:
                print(
                    f"启动时应用暂存更新失败：{exc}（详见 {updater.update_log_path()}）",
                    file=sys.stderr,
                )
            except Exception:
                pass
            return False
        try:
            updater.append_update_log(
                "startup",
                "helper_spawned",
                version=info.get("version"),
                details={
                    "helper_pid": spawned.get("pid"),
                    "staged_path": info.get("path"),
                },
            )
        except Exception:
            pass
        try:
            print(f"检测到暂存更新 {info.get('version')}，正在切换并重启…")
        except Exception:
            pass
        return True
    try:
        updater.apply_staged(
            install_dir=info.get("install_dir"), staged=info.get("staged")
        )
    except Exception as exc:  # noqa: BLE001 - 失败保留旧版继续启动
        try:
            print(
                f"启动时应用暂存更新失败：{exc}（详见 {updater.update_log_path()}）",
                file=sys.stderr,
            )
        except Exception:
            pass
        return False
    try:
        updater.append_update_log(
            "startup", "applied", version=info.get("version")
        )
    except Exception:
        pass
    _spawn_restart(argv_list)
    return True


def _finish_restart(argv_list: list[str]) -> None:
    """退出前处理「重启」请求：有 staged 先切换，再拉起新实例（b-1081）。

    Windows 上切换交给安装目录外的 helper，本进程退出后由 helper 等待 PID 消失、
    交换目录并拉起新版本；其它平台保持原流程（进程内 apply_staged + spawn）。
    """
    try:
        from adapters import updater

        info = updater.inspect_staged_update()
    except Exception as exc:  # noqa: BLE001
        try:
            from adapters import updater as _updater

            _updater.append_update_log("restart", "inspect_failed", error=exc)
        except Exception:
            pass
        info = {"state": "none"}
    if info.get("state") == "ready":
        if os.name == "nt":
            try:
                updater.spawn_windows_apply_helper(
                    staged=info.get("staged"),
                    launch_command=_restart_command(argv_list),
                    launch_cwd=str(bundle_root()),
                    old_pid=os.getpid(),
                )
                return
            except Exception as exc:  # noqa: BLE001 - 失败回退旧版直接重启
                if getattr(exc, "code", None) == "E_UPDATE_HELPER_BUSY":
                    try:
                        updater.append_update_log(
                            "restart",
                            "helper_busy",
                            version=info.get("version"),
                            message="已有更新切换 helper 在运行，不重复派发",
                        )
                    except Exception:
                        pass
                    return
                _record_staged_failure(info, exc)
                try:
                    print(
                        f"应用暂存更新失败：{exc}（详见 {updater.update_log_path()}）",
                        file=sys.stderr,
                    )
                except Exception:
                    pass
        else:
            try:
                updater.apply_staged(
                    install_dir=info.get("install_dir"), staged=info.get("staged")
                )
            except Exception as exc:  # noqa: BLE001 - 失败保留旧版重启
                try:
                    print(
                        f"应用暂存更新失败：{exc}（详见 {updater.update_log_path()}）",
                        file=sys.stderr,
                    )
                except Exception:
                    pass
    _spawn_restart(argv_list)


def main(argv: list[str] | None = None) -> int:
    original_argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(
        prog="python -m adapters.ui",
        description="toxlib 最小 GUI 壳（13 §1 / §3）",
    )
    parser.add_argument("--project", metavar="PATH", default=None, help="项目根（可选，启动后也可在界面里打开）")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址（默认回环）")
    parser.add_argument("--port", type=int, default=None, help="端口（默认取设置里的 8765）")
    parser.add_argument("--settings", metavar="PATH", default=None, help="settings.json 路径（优先于环境变量与默认根）")
    parser.add_argument("--open-browser", action="store_true", help="启动后用系统浏览器打开界面")
    parser.add_argument("--no-window", action="store_true", help="不开 pywebview 窗口")
    args = parser.parse_args(argv)

    if args.settings:
        settings_path = os.path.abspath(os.path.expanduser(str(args.settings)))
        settings_store.set_settings_path(settings_path)
        # 纯标准库路径解析（helper/finalize 子进程）也跟随 --settings。
        os.environ["TOXLIB_SETTINGS"] = settings_path

    # 插件在这里加载（make_server 里也会幂等调一次）：必须在服务开始处理请求前完成
    # 后端 import；--settings 要先生效，state_home 才知道插件目录在哪。
    try:
        load_plugins()
    except Exception:
        pass

    saved = settings_store.load_settings()["settings"]
    requested_port = args.port if args.port is not None else int(saved["server"]["port"])
    open_browser = bool(args.open_browser or saved["server"]["open_browser"])

    server, port, note = _resolve_server(args.host, requested_port)
    if server is None:
        print(f"无法监听 {args.host}:{args.port} 及其后 20 个端口，均被占用。")
        print("换一个端口再试：python -m adapters.ui --port 9000")
        return 1
    # b-1082：单实例/端口检查之后再派发 helper，避免多实例在端口占用前并发切换。
    if _handle_staged_on_startup(original_argv):
        try:
            server.server_close()
        except Exception:
            pass
        return 0
    # b-1216：覆盖「旧版进程做切换」场景（Mac 旧进程 apply_staged 不含新钩子）；
    # 启动轻量校验，指纹一致则 no-op，失败不阻断启动。
    _maybe_sync_skill_on_startup()
    if note:
        print(note)

    host, port = server.server_address[:2]
    url = f"http://{host}:{port}/"
    if args.project:
        url += "?project=" + quote(str(args.project))
    print(f"toxlib GUI 已启动：{url}（界面版本 {_build_stamp()['display']}）")
    print("Ctrl+C 退出")

    # b-670：启动后延迟查一次版（24h 节流、失败静默）。放在 app 入口而不是
    # make_server：测试/嵌入方起服务不该触发外网检查。
    update_stop = threading.Event()
    _start_startup_update_check(update_stop)

    webview = None
    if not open_browser and not args.no_window:
        try:
            import webview  # type: ignore[import-not-found]
        except Exception:
            webview = None
        else:
            # b-667：pywebview 默认 ALLOW_DOWNLOADS=False，WKWebView 里所有
            # <a download> 静默无反应（导出 HTML/MD/CSV/zip 全坏）。只改设置，
            # 失败不影响浏览器模式。
            try:
                webview.settings["ALLOW_DOWNLOADS"] = True
            except Exception:
                pass

    # b-1611：写运行时实例文件（<state_home>/run/ui-server-<pid>.json），供 CLI 发现与鉴权；
    # 退出时在 finally 删除。写失败不阻断启动。
    open_mode = (
        "webview" if webview is not None else ("browser" if open_browser else "no-window")
    )
    instance_file = None
    try:
        instance_file = ui_runtime.write_instance_file(
            server, host, port, open_mode=open_mode
        )
    except Exception:
        instance_file = None

    if webview is not None:
        # b-655：pywebview 的 start() 占主线程（GUI 循环阻塞），服务放后台线程。
        # 以前这个分支根本没调 serve_forever，窗口里打开的是一个不处理请求的空服务。
        _serve_in_background(server)
        _apply_macos_app_icon()
        try:
            # b-1432：pywebview 默认 text_select=False 会注入 body { user-select: none }，
            # 导致所有标签页正文文字不可选；显式打开原生选择（逐区仍由 CSS user-select 控制）。
            window = webview.create_window(
                "toxlib", url, width=1200, height=800, text_select=True
            )
            # b-670：重启时先关服务再关窗口，webview.start() 才会返回，
            # 主线程才能切换暂存版本并拉起新进程。
            set_restart_window_closer(lambda: window.destroy())
            # b-1033：上传 / 重置应用图标后重刷窗口图标（WM_SETICON）。
            set_app_icon_refresher(
                lambda: _apply_windows_window_icon("toxlib", timeout=1.0)
            )
            _apply_windows_window_icon("toxlib")
            try:
                webview.start()
            except KeyboardInterrupt:
                pass
            except Exception as exc:  # noqa: BLE001 - 窗口后端不可用时降级浏览器提示
                print(f"窗口模式启动失败（{exc}），请用浏览器打开：{url}")
                try:
                    webbrowser.open(url)
                except Exception:
                    pass
        except KeyboardInterrupt:
            pass
        finally:
            update_stop.set()
            if instance_file is not None:
                ui_runtime.remove_instance_file(instance_file)
            server.shutdown()
            server.server_close()
        if consume_restart_request():
            _finish_restart(original_argv)
        return 0

    if open_browser:
        webbrowser.open(url)
    else:
        print("（未检测到 pywebview，也未指定 --open-browser，请手动打开上面的 URL）")

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        update_stop.set()
        if instance_file is not None:
            ui_runtime.remove_instance_file(instance_file)
        server.server_close()
    if consume_restart_request():
        print("正在重启（重新加载插件）…")
        _finish_restart(original_argv)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
