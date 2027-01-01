"""运行中 toxlib UI 实例的运行时文件与发现（b-1611，方案 B）。

- 每个 GUI 进程在 ``<state_home>/run/ui-server-<pid>.json`` 写一份实例文件
  （schema 1：host / port / pid / token / instance_id / started_at / tool_version /
  open_mode），退出时删除；POSIX 下 chmod 0600。
- CLI ``toxlib ui open`` 扫描该目录、用 ``GET /api/ui/state``（带 ``X-Tox-Token``）
  逐个探测（同时验证「端口上是 toxlib + 令牌仍然有效」）；连接被拒且进程已不在时
  尽力清理陈旧文件。
- 只用标准库 + ``adapters.ui.settings.state_home``；不写项目数据。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Optional

RUN_DIRNAME = "run"
INSTANCE_PREFIX = "ui-server-"
INSTANCE_SUFFIX = ".json"
TOKEN_HEADER = "X-Tox-Token"
INSTANCE_SCHEMA = 1
_PROBE_DEFAULT_TIMEOUT = 0.8

#: 与 ``adapters/ui/__main__._CHILD_ENV_STRIP_KEYS`` 同口径（避免 import __main__ 触发启动自愈）。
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


def _now_iso() -> str:
    from adapters.ui.ui_events import now_iso

    return now_iso()


def run_dir() -> Path:
    """运行时实例文件目录：``<state_home>/run``。"""
    from adapters.ui import settings as settings_store

    return settings_store.state_home() / RUN_DIRNAME


def instance_file_name(pid: int) -> str:
    return f"{INSTANCE_PREFIX}{int(pid)}{INSTANCE_SUFFIX}"


def normalize_project_path(value: Any) -> str:
    """跨平台比较项目路径：反斜杠归一为正斜杠、去尾斜杠、小写。"""
    if value is None:
        return ""
    text = str(value).strip().replace("\\", "/")
    while len(text) > 1 and text.endswith("/"):
        text = text[:-1]
    return text.lower()


def write_instance_file(
    server: Any,
    host: str,
    port: int,
    *,
    open_mode: str = "webview",
    pid: Optional[int] = None,
) -> Path:
    """原子写当前进程的实例文件；返回落盘路径。"""
    from adapters.storage.dir_manifest.atomic import write_json_atomic
    from adapters.ui.server import TOOL_VERSION

    directory = run_dir()
    directory.mkdir(parents=True, exist_ok=True)
    own_pid = int(pid if pid is not None else os.getpid())
    doc = {
        "schema": INSTANCE_SCHEMA,
        "host": str(host or "127.0.0.1"),
        "port": int(port),
        "pid": own_pid,
        "token": str(getattr(server, "ui_token", "") or ""),
        "instance_id": str(getattr(server, "instance_id", "") or ""),
        "started_at": str(getattr(server, "started_at", "") or _now_iso()),
        "tool_version": f"toxlib {TOOL_VERSION}",
        "open_mode": str(open_mode or "webview"),
    }
    path = directory / instance_file_name(own_pid)
    write_json_atomic(path, doc)
    if os.name != "nt":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    return path


def remove_instance_file(path: Optional[Path] = None, *, pid: Optional[int] = None) -> None:
    """尽力删除实例文件（默认按当前 PID 找自己的那份）；失败静默。"""
    target = Path(path) if path is not None else run_dir() / instance_file_name(
        int(pid if pid is not None else os.getpid())
    )
    try:
        target.unlink()
    except OSError:
        pass


def _remove_stale(path_value: Any) -> None:
    if not path_value:
        return
    candidate = Path(str(path_value))
    try:
        base = run_dir().resolve()
        resolved = candidate.resolve()
        if resolved.parent != base or not resolved.name.startswith(INSTANCE_PREFIX):
            return
        resolved.unlink()
    except OSError:
        pass


def iter_instance_records() -> list[dict[str, Any]]:
    """扫描实例目录；坏 JSON / 缺字段 / 非本目录文件名跳过。"""
    directory = run_dir()
    if not directory.is_dir():
        return []
    records: list[dict[str, Any]] = []
    try:
        paths = sorted(directory.glob(f"{INSTANCE_PREFIX}*{INSTANCE_SUFFIX}"))
    except OSError:
        return []
    for path in paths:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(raw, dict):
            continue
        token = raw.get("token")
        if not isinstance(token, str) or not token.strip():
            continue
        try:
            port = int(raw.get("port"))
        except (TypeError, ValueError):
            continue
        if port <= 0 or port > 65535:
            continue
        try:
            pid = int(raw.get("pid"))
        except (TypeError, ValueError):
            pid = 0
        host = str(raw.get("host") or "127.0.0.1")
        records.append(
            {
                **raw,
                "host": host,
                "port": port,
                "pid": pid,
                "token": token,
                "_path": str(path),
            }
        )
    return records


def _http_error_code(exc: urllib.error.HTTPError) -> str:
    try:
        body = json.loads(exc.read().decode("utf-8") or "{}")
    except Exception:  # noqa: BLE001
        return ""
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict):
            return str(error.get("code") or "")
    return ""


def probe_instance(record: dict[str, Any], timeout: float = _PROBE_DEFAULT_TIMEOUT) -> dict[str, Any]:
    """用实例文件里的令牌问 ``GET /api/ui/state``。

    返回 ``{"ok": True, "state": {...}}`` 或
    ``{"ok": False, "reason": "auth"|"unreachable"|"http"|"invalid"|"pid_mismatch", ...}``。
    """
    host = str(record.get("host") or "127.0.0.1")
    port = int(record["port"])
    url = f"http://{host}:{port}/api/ui/state"
    request = urllib.request.Request(
        url,
        headers={TOKEN_HEADER: str(record["token"]), "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            body = json.load(resp)
    except urllib.error.HTTPError as exc:
        code = _http_error_code(exc)
        try:
            exc.close()
        except Exception:  # noqa: BLE001
            pass
        return {
            "ok": False,
            "status": int(exc.code),
            "reason": "auth" if int(exc.code) == 403 else "http",
            "code": code,
        }
    except Exception:  # noqa: BLE001 - 连接拒绝 / 超时 / 非 HTTP
        return {"ok": False, "status": 0, "reason": "unreachable"}
    if not isinstance(body, dict) or not body.get("ok") or not isinstance(body.get("data"), dict):
        return {"ok": False, "status": 200, "reason": "invalid"}
    state = body["data"]
    reported_pid = state.get("pid")
    if reported_pid is not None and int(record.get("pid") or 0) and int(reported_pid) != int(record["pid"]):
        return {"ok": False, "status": 200, "reason": "pid_mismatch"}
    return {"ok": True, "state": state}


def pid_alive(pid: int) -> bool:
    """判断进程是否还活着；无法判断时返回 True（宁可不删陈旧文件）。"""
    if not pid or int(pid) <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel32.OpenProcess.restype = wintypes.HANDLE
            kernel32.GetExitCodeProcess.argtypes = [
                wintypes.HANDLE,
                ctypes.POINTER(wintypes.DWORD),
            ]
            kernel32.GetExitCodeProcess.restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL
            handle = kernel32.OpenProcess(
                PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid)
            )
            if not handle:
                # ERROR_ACCESS_DENIED(5) 说明进程存在但无权查询。
                return int(ctypes.get_last_error()) == 5
            try:
                code = wintypes.DWORD()
                if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                    return True
                return int(code.value) == STILL_ACTIVE
            finally:
                kernel32.CloseHandle(handle)
        except Exception:  # noqa: BLE001
            return True
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def discover_instances(
    *,
    port: Optional[int] = None,
    pid: Optional[int] = None,
    timeout: float = _PROBE_DEFAULT_TIMEOUT,
    prune: bool = True,
) -> list[dict[str, Any]]:
    """发现可用的运行中实例（已用令牌探测通过）；按 started_at 新→旧排序。"""
    found: list[dict[str, Any]] = []
    for record in iter_instance_records():
        if port is not None and int(record["port"]) != int(port):
            continue
        if pid is not None and int(record["pid"]) != int(pid):
            continue
        probe = probe_instance(record, timeout=timeout)
        if probe.get("ok"):
            state = probe["state"]
            host = record["host"]
            found.append(
                {
                    "host": host,
                    "port": int(record["port"]),
                    "pid": int(record["pid"]),
                    "token": record["token"],
                    "instance_id": state.get("instance_id") or record.get("instance_id"),
                    "started_at": state.get("started_at") or record.get("started_at"),
                    "tool_version": state.get("tool_version") or record.get("tool_version"),
                    "open_mode": record.get("open_mode"),
                    "project": state.get("project"),
                    "connections": state.get("connections") or [],
                    "url": f"http://{host}:{int(record['port'])}",
                    "state_file": record.get("_path"),
                }
            )
            continue
        if (
            prune
            and probe.get("reason") == "unreachable"
            and not pid_alive(int(record["pid"] or 0))
        ):
            _remove_stale(record.get("_path"))
    found.sort(
        key=lambda item: (str(item.get("started_at") or ""), int(item["port"])),
        reverse=True,
    )
    return found


def select_instance(
    instances: list[dict[str, Any]], project_root: Optional[Path | str]
) -> Optional[dict[str, Any]]:
    """多实例选择：优先当前项目 == 目标项目的实例，否则取最新（已按新→旧排序）。"""
    if not instances:
        return None
    target = normalize_project_path(project_root)
    if target:
        for item in instances:
            if normalize_project_path(item.get("project")) == target:
                return item
    return instances[0]


# -- 拉起桌面 GUI（--launch / 默认无界面时） -------------------------------- #
def desktop_webview_available() -> bool:
    """当前环境是否可用 pywebview（仅浏览器可用时 CLI 不回退浏览器）。"""
    import importlib.util

    try:
        return importlib.util.find_spec("webview") is not None
    except Exception:  # noqa: BLE001
        return False


def macos_app_launcher_candidates() -> list[Path]:
    """darwin：可能的 Toxlib.app 路径（installer.json 的 app_dir → ~/Applications → /Applications）。"""
    candidates: list[Path] = []
    app_dir_raw: Any = None
    try:
        from adapters import updater

        app_dir_raw = (updater.load_config() or {}).get("app_dir")
    except Exception:  # noqa: BLE001 - 配置读不到就只按默认目录找
        app_dir_raw = None
    if isinstance(app_dir_raw, str) and app_dir_raw.strip():
        candidates.append(Path(os.path.expanduser(app_dir_raw.strip())) / "Toxlib.app")
    candidates.append(Path(os.path.expanduser("~/Applications/Toxlib.app")))
    candidates.append(Path("/Applications/Toxlib.app"))
    return candidates


def find_macos_app_launcher() -> Optional[str]:
    """b-1700 F1（P6）：定位可执行的 ``Toxlib.app/Contents/MacOS/toxlib`` 薄壳。

    返回薄壳路径（存在且可执行）或 None。薄壳自己 execv ``Contents/MacOS/toxlib-py``，
    进程身份归 Toxlib.app（Dock 显示 toxlib 而不是 python3.12）；无 .app 时回退裸 python。
    """
    seen: set[str] = set()
    for bundle in macos_app_launcher_candidates():
        launcher = bundle / "Contents" / "MacOS" / "toxlib"
        key = str(launcher)
        if key in seen:
            continue
        seen.add(key)
        try:
            if launcher.is_file() and os.access(launcher, os.X_OK):
                return str(launcher)
        except OSError:
            continue
    return None


def build_launch_command(project_root: Optional[Path | str] = None) -> list[str]:
    """拉起重启/启动命令行：冻结态 / TOXLIB_LAUNCHER / macOS 已装 .app 薄壳 / 开发态。

    不传 ``--open-browser``、不传 ``--no-window``：桌面模式（pywebview）。
    b-1700 F1（P6）：darwin 且无 ``TOXLIB_LAUNCHER`` 时优先直接拉起 Toxlib.app 薄壳
    （薄壳 execv 软链，Dock 身份归 toxlib）；找不到 .app 才回退裸 python。
    """
    args: list[str] = []
    if project_root is not None:
        args += ["--project", str(project_root)]
    if getattr(sys, "frozen", False):
        return [sys.executable, *args]
    launcher = os.environ.get("TOXLIB_LAUNCHER")
    if launcher:
        return [launcher, *args]
    if sys.platform == "darwin":
        app_launcher = find_macos_app_launcher()
        if app_launcher:
            return [app_launcher, *args]
    return [sys.executable, "-m", "adapters.ui", *args]


def sanitized_child_env(base: Optional[dict[str, str]] = None) -> dict[str, str]:
    source = os.environ if base is None else base
    return {
        key: value
        for key, value in source.items()
        if key.upper() not in _CHILD_ENV_STRIP_KEYS
    }


def spawn_desktop_gui(project_root: Optional[Path | str] = None) -> subprocess.Popen:
    """detached 启动桌面 GUI 进程（不打开浏览器）。"""
    from adapters.resource_paths import bundle_root

    command = build_launch_command(project_root)
    kwargs: dict[str, Any] = {
        "cwd": str(bundle_root()),
        "close_fds": True,
        "env": sanitized_child_env(),
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen(command, **kwargs)


__all__ = [
    "RUN_DIRNAME",
    "INSTANCE_PREFIX",
    "INSTANCE_SUFFIX",
    "TOKEN_HEADER",
    "run_dir",
    "instance_file_name",
    "normalize_project_path",
    "write_instance_file",
    "remove_instance_file",
    "iter_instance_records",
    "probe_instance",
    "pid_alive",
    "discover_instances",
    "select_instance",
    "desktop_webview_available",
    "macos_app_launcher_candidates",
    "find_macos_app_launcher",
    "build_launch_command",
    "sanitized_child_env",
    "spawn_desktop_gui",
]
