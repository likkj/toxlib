"""ui-inspector 截图实现（b-1187）。

支持三种方法（``--method auto|window|render``）：

- ``window``：截取 toxlib 自身窗口。
  * Windows：调用同目录 ``window_capture.ps1``（PowerShell + .NET System.Drawing
    + user32 PrintWindow / DWM 扩展边框，DPI-aware；PrintWindow 不可用时退回屏幕
    抓取并如实记 ``mode=screen``）；只匹配标题含 ``toxlib``、属于 toxlib 进程
    （python / pythonw / python3 / toxlib）的可见非最小化窗口；浏览器 / 其它进程
    标题含 toxlib 的窗口不会入选；
  * macOS：经 ``osascript`` 取窗口位置尺寸后调用系统 ``screencapture -x -R``
    （需「屏幕录制」权限；当前开发机为 Windows，**未实机核验**）；
  * 其它平台：报错 ``E_SCREENSHOT_FAILED``。
- ``render``：本机 Chrome / Edge 无头模式重渲染 UI 页面（磁盘态，不含未保存草稿 /
  打开中的对话框），输出 PNG 与元数据；找不到浏览器报 ``E_BROWSER_UNAVAILABLE``。
  Windows 上浏览器启动器会异步返回，输出文件轮询到稳定 PNG 或超时报
  ``E_SCREENSHOT_FAILED``（超时同时清理残留浏览器子进程与临时目录）。
  ``--url`` 显式指向实际服务端口（默认读设置端口，不跟随启动参数 ``--port``）。
- ``auto``：Windows / macOS 走 ``window``，其它平台走 ``render``。

通用约定：
- ``out`` 必填；父目录必须已存在（**不自动创建**）；输出用原子写；临时文件在系统
  临时目录创建并在 finally 清理；除显式 ``out`` 与插件状态目录外不写任何文件。
- 只接受命令显式触发，不自动上传；截图内容可能含草稿 / 屏幕敏感信息，由用户自行
  保管输出文件。
- 错误码：``E_WINDOW_NOT_FOUND`` / ``E_CAPTURE_DENIED`` / ``E_BROWSER_UNAVAILABLE`` /
  ``E_SCREENSHOT_FAILED`` / ``E_OUTPUT_DIR_NOT_FOUND`` / ``E_USAGE``。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from adapters.storage.dir_manifest.atomic import write_atomic
from adapters.ui.plugin_actions import PluginActionError

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
SCREENSHOT_METHODS = ("auto", "window", "render")
DEFAULT_RENDER_SIZE = (1280, 800)
CAPTURE_TIMEOUT_SECONDS = 30.0
#: Windows 上 msedge 启动器会先返回（rc=0），PNG 异步落盘（b-1234：实测约 +0.5s）。
#: 因此 subprocess 返回后轮询输出文件到稳定且带 PNG 签名，最长等这么久。
RENDER_POLL_TIMEOUT_SECONDS = 10.0
RENDER_POLL_INTERVAL_SECONDS = 0.05


def _now_iso() -> str:
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def _prepare_out(raw: Any) -> Path:
    text = str(raw or "").strip()
    if not text:
        raise PluginActionError(
            "E_USAGE",
            "截图需要 --out 输出路径",
            hint="例：toxlib ui screenshot --out D:/tmp/shot.png --json",
        )
    if text == "-":
        raise PluginActionError("E_USAGE", "--out 必须是文件路径（不支持 -）")
    path = Path(text).expanduser()
    try:
        path = path.resolve()
    except OSError:
        path = Path(text).expanduser().absolute()
    parent = path.parent
    if not parent.exists() or not parent.is_dir():
        raise PluginActionError(
            "E_OUTPUT_DIR_NOT_FOUND",
            f"输出目录不存在（不会自动创建）：{parent}",
            hint="先创建目录，或换到已存在目录下的输出路径",
        )
    if path.exists() and path.is_dir():
        raise PluginActionError("E_USAGE", f"--out 指向的是目录：{path}")
    return path


def _parse_png(data: bytes) -> tuple[int, int]:
    if len(data) < 33 or not data.startswith(PNG_SIGNATURE):
        raise PluginActionError("E_SCREENSHOT_FAILED", "输出不是合法 PNG 文件")
    if data[12:16] != b"IHDR":
        raise PluginActionError("E_SCREENSHOT_FAILED", "PNG 缺少 IHDR 块")
    width = int.from_bytes(data[16:20], "big")
    height = int.from_bytes(data[20:24], "big")
    if width <= 0 or height <= 0:
        raise PluginActionError("E_SCREENSHOT_FAILED", f"PNG 尺寸非法：{width}x{height}")
    return width, height


def _png_metadata(data: bytes) -> dict[str, Any]:
    width, height = _parse_png(data)
    return {
        "width": width,
        "height": height,
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def _powershell() -> str:
    for name in ("powershell.exe", "powershell", "pwsh", "pwsh.exe"):
        found = shutil.which(name)
        if found:
            return found
    raise PluginActionError(
        "E_SCREENSHOT_FAILED",
        "找不到 PowerShell（无法执行 Windows 窗口截图）",
    )


def _title_match(payload: dict[str, Any]) -> str:
    """决定 OS 窗口标题匹配串；只允许匹配 toxlib 自身窗口。"""
    raw = payload.get("title")
    if raw is None and payload.get("window"):
        window_val = str(payload.get("window")).strip()
        if "toxlib" in window_val.lower():
            raw = window_val
        else:
            # --window 可传 UI 状态里的窗口 id：从状态文件取标题 / 项目信息。
            try:
                from ui_inspector_state import state_snapshot

                snapshot = state_snapshot({"window": window_val})
                selected = snapshot.get("front") or {}
                state = selected.get("state") or {}
                window_meta = state.get("window") if isinstance(state, dict) else {}
                raw = (window_meta or {}).get("title") or "toxlib"
            except PluginActionError:
                raise
            except Exception:
                raw = "toxlib"
    text = str(raw if raw is not None else "toxlib").strip() or "toxlib"
    if "toxlib" not in text.lower():
        raise PluginActionError(
            "E_USAGE",
            f"只允许截取 toxlib 自身窗口（标题匹配必须包含 toxlib）：{text!r}",
            hint="省略标题或传包含 toxlib 的窗口标题 / 窗口 id",
        )
    return text


def _windows_capture(tmp_png: Path, title_match: str) -> dict[str, Any]:
    script = Path(__file__).resolve().with_name("window_capture.ps1")
    if not script.is_file():
        raise PluginActionError("E_SCREENSHOT_FAILED", f"缺少截图脚本：{script}")
    ps = _powershell()
    try:
        proc = subprocess.run(
            [
                ps,
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(script),
                "-Out",
                str(tmp_png),
                "-TitleMatch",
                title_match,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=CAPTURE_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        raise PluginActionError("E_SCREENSHOT_FAILED", "窗口截图超时") from None
    except OSError as exc:
        raise PluginActionError("E_SCREENSHOT_FAILED", f"无法启动 PowerShell：{exc}") from None
    payload: dict[str, Any] = {}
    for line in reversed((proc.stdout or "").splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            payload = parsed
            break
    if not payload:
        detail = ((proc.stderr or proc.stdout or "").strip())[-300:]
        raise PluginActionError(
            "E_SCREENSHOT_FAILED",
            f"窗口截图脚本没有返回结果（退出码 {proc.returncode}）：{detail}",
        )
    if not payload.get("ok"):
        code = str(payload.get("code") or "E_SCREENSHOT_FAILED")
        message = str(payload.get("message") or "窗口截图失败")
        raise PluginActionError(code, message)
    return {
        "window_title": payload.get("title") or "",
        "hwnd": payload.get("hwnd"),
        "capture_mode": payload.get("mode") or "printwindow",
    }


def _mac_capture(tmp_png: Path, title_match: str) -> dict[str, Any]:
    """macOS 路径：osascript 取窗口位置尺寸 + screencapture -R。

    当前开发机为 Windows，本路径**未实机核验**（需屏幕录制权限）。
    """
    script = (
        'tell application "System Events" to tell process "toxlib" '
        'to get {position, size} of front window'
    )
    try:
        info = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=10.0,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PluginActionError(
            "E_CAPTURE_DENIED",
            f"无法通过 System Events 读取 toxlib 窗口（需辅助功能/屏幕录制权限）：{exc}",
        ) from None
    if info.returncode != 0:
        raise PluginActionError(
            "E_CAPTURE_DENIED",
            f"读取 toxlib 窗口位置失败（需辅助功能/屏幕录制权限）：{(info.stderr or '').strip()}",
        )
    parts = [part.strip() for part in (info.stdout or "").replace(",", " ").split() if part.strip()]
    try:
        x, y, width, height = (int(float(value)) for value in parts[:4])
    except (TypeError, ValueError):
        raise PluginActionError("E_SCREENSHOT_FAILED", f"窗口几何解析失败：{info.stdout!r}") from None
    if width <= 0 or height <= 0:
        raise PluginActionError("E_WINDOW_NOT_FOUND", "toxlib 窗口不可见或尺寸为 0")
    try:
        shot = subprocess.run(
            ["/usr/sbin/screencapture", "-x", "-R", f"{x},{y},{width},{height}", str(tmp_png)],
            capture_output=True,
            text=True,
            timeout=CAPTURE_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PluginActionError("E_SCREENSHOT_FAILED", f"screencapture 启动失败：{exc}") from None
    if shot.returncode != 0 or not tmp_png.is_file():
        raise PluginActionError(
            "E_CAPTURE_DENIED",
            f"screencapture 失败（需屏幕录制权限）：{(shot.stderr or '').strip()}",
        )
    if "toxlib" not in title_match.lower():
        raise PluginActionError("E_USAGE", "只允许截取 toxlib 自身窗口")
    return {"window_title": "toxlib", "capture_mode": "screencapture", "window_rect": [x, y, width, height]}


def find_browser() -> str:
    """查找本机 Chrome / Edge 可执行文件（无头渲染用；无则 E_BROWSER_UNAVAILABLE）。"""
    env = str(os.environ.get("TOXLIB_BROWSER") or "").strip()
    candidates: list[str] = []
    if env:
        candidates.append(env)
    if os.name == "nt":
        for base in (
            os.environ.get("PROGRAMFILES", r"C:\Program Files"),
            os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
            os.environ.get("LOCALAPPDATA", ""),
        ):
            if not base:
                continue
            candidates.extend(
                [
                    os.path.join(base, "Google", "Chrome", "Application", "chrome.exe"),
                    os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"),
                ]
            )
    elif sys.platform == "darwin":
        candidates.extend(
            [
                "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            ]
        )
    else:
        for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge"):
            found = shutil.which(name)
            if found:
                candidates.append(found)
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return str(candidate)
    raise PluginActionError(
        "E_BROWSER_UNAVAILABLE",
        "找不到可用的 Chrome / Edge（无头渲染方法不可用）",
        hint="设置 TOXLIB_BROWSER=<浏览器 exe 路径>，或用 --method window",
    )


def _render_url(payload: dict[str, Any]) -> str:
    raw = str(payload.get("url") or "").strip()
    if raw:
        return raw
    port = 8765
    try:
        from adapters.ui import settings as settings_store

        server_settings = settings_store.load_settings()["settings"].get("server") or {}
        port = int(server_settings.get("port") or 8765)
    except Exception:
        port = 8765
    url = f"http://127.0.0.1:{port}/"
    project = str(payload.get("project") or "").strip()
    if project:
        from urllib.parse import quote

        url += f"?project={quote(project, safe='')}"
    return url


def _wait_for_render_output(
    path: Path,
    *,
    timeout: float | None = None,
    interval: float = RENDER_POLL_INTERVAL_SECONDS,
) -> bool:
    """等无头浏览器把 PNG 异步写完：文件存在、非空、带 PNG 签名且大小稳定。"""
    budget = RENDER_POLL_TIMEOUT_SECONDS if timeout is None else max(0.0, timeout)
    deadline = time.monotonic() + budget
    last_size = -1
    while True:
        try:
            if path.is_file():
                size = path.stat().st_size
                # 至少覆盖 PNG 签名 + IHDR 头（33 字节），避免把写到一半的文件当成品。
                if size >= 33:
                    with path.open("rb") as handle:
                        signature = handle.read(len(PNG_SIGNATURE))
                    if signature == PNG_SIGNATURE and size == last_size:
                        return True
                    last_size = size
        except OSError:
            pass
        if time.monotonic() >= deadline:
            return False
        time.sleep(interval)


def _terminate_render_browser(profile: Path) -> None:
    """超时/失败时清掉仍占用本次临时 profile 目录的浏览器子进程（仅 Windows）。"""
    if os.name != "nt":
        return
    try:
        ps = _powershell()
    except PluginActionError:
        return
    needle = str(profile).replace("'", "''")
    script = (
        "$p = '" + needle + "'; "
        "Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | "
        "Where-Object { $_.CommandLine -and $_.CommandLine.Contains($p) } | "
        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
    )
    try:
        subprocess.run(
            [ps, "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            timeout=15.0,
        )
    except (OSError, subprocess.TimeoutExpired):
        pass


def _cleanup_temp_dir(path: Path) -> None:
    """临时目录清理；Windows 上浏览器退出瞬间仍可能占文件，短暂重试。"""
    for attempt in range(3):
        try:
            shutil.rmtree(path)
            return
        except FileNotFoundError:
            return
        except OSError:
            if attempt == 2:
                break
            time.sleep(0.1 * (attempt + 1))
    shutil.rmtree(path, ignore_errors=True)


def _render_capture(tmp_png: Path, payload: dict[str, Any]) -> dict[str, Any]:
    browser = find_browser()
    url = _render_url(payload)
    width = int(payload.get("width") or DEFAULT_RENDER_SIZE[0])
    height = int(payload.get("height") or DEFAULT_RENDER_SIZE[1])
    if width < 64 or width > 10000 or height < 64 or height > 10000:
        raise PluginActionError("E_USAGE", f"渲染窗口尺寸非法：{width}x{height}")
    profile = tmp_png.parent / "profile"
    profile.mkdir(parents=True, exist_ok=True)
    cmd = [
        browser,
        "--headless=new",
        "--disable-gpu",
        "--hide-scrollbars",
        "--no-first-run",
        "--no-default-browser-check",
        f"--user-data-dir={profile}",
        f"--window-size={width},{height}",
        f"--screenshot={tmp_png}",
        "--virtual-time-budget=3000",
        url,
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=CAPTURE_TIMEOUT_SECONDS + 15.0,
        )
    except subprocess.TimeoutExpired:
        _terminate_render_browser(profile)
        raise PluginActionError("E_SCREENSHOT_FAILED", "无头浏览器渲染超时") from None
    except OSError as exc:
        _terminate_render_browser(profile)
        raise PluginActionError("E_BROWSER_UNAVAILABLE", f"无法启动浏览器：{exc}") from None
    if not _wait_for_render_output(tmp_png):
        _terminate_render_browser(profile)
        detail = ((proc.stderr or proc.stdout or "").strip())[-300:]
        raise PluginActionError(
            "E_SCREENSHOT_FAILED",
            f"无头浏览器未产出截图（退出码 {proc.returncode}）：{detail}",
        )
    return {
        "browser": browser,
        "url": url,
        "requested_size": [width, height],
        "capture_mode": "headless-render",
    }


def _resolve_method(raw: Any) -> str:
    method = str(raw or "auto").strip().lower()
    if method not in SCREENSHOT_METHODS:
        raise PluginActionError(
            "E_USAGE",
            f"未知截图方法 {method!r}（可用：{' / '.join(SCREENSHOT_METHODS)}）",
        )
    if method == "auto":
        if os.name == "nt" or sys.platform == "darwin":
            return "window"
        return "render"
    return method


def screenshot(payload: dict[str, Any]) -> dict[str, Any]:
    """执行一次截图并原子写到显式 --out；返回 PNG 元数据。"""
    payload = payload or {}
    out = _prepare_out(payload.get("out"))
    method = _resolve_method(payload.get("method"))
    temp_dir = Path(tempfile.mkdtemp(prefix="toxlib-ui-shot-"))
    tmp_png = temp_dir / "capture.png"
    try:
        details: dict[str, Any]
        if method == "window":
            title_match = _title_match(payload)
            if os.name == "nt":
                details = _windows_capture(tmp_png, title_match)
            elif sys.platform == "darwin":
                details = _mac_capture(tmp_png, title_match)
            else:
                raise PluginActionError(
                    "E_SCREENSHOT_FAILED",
                    "window 截图方法当前只支持 Windows / macOS；其它平台请用 --method render",
                )
        else:
            details = _render_capture(tmp_png, payload)
        if not tmp_png.is_file():
            raise PluginActionError("E_SCREENSHOT_FAILED", "截图未生成文件")
        data = tmp_png.read_bytes()
        meta = _png_metadata(data)
        write_atomic(out, data)
    finally:
        _cleanup_temp_dir(temp_dir)
    result: dict[str, Any] = {
        "op": "screenshot",
        "method": method,
        "out": str(out),
        "captured_at": _now_iso(),
        "platform": sys.platform,
    }
    result.update(meta)
    result.update(details)
    return result


__all__ = [
    "PNG_SIGNATURE",
    "SCREENSHOT_METHODS",
    "find_browser",
    "screenshot",
]
