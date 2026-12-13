"""macOS 宿主实现：osascript 原生面板 + ``open`` / ``open -R``。

要点（b-666 外部资料 + b-667）：

- ``choose folder`` / ``choose file`` / ``choose file name`` 属 Standard Additions，
  不驱动 Finder，不需要 Automation / Accessibility 授权；但 **ssh / launchd 会话没有 GUI**，
  osascript 会报 ``-1713`` 或可能挂住——这里一律返回空值，绝不抛异常拖垮服务。
- 用户取消是退出码 1 + stderr ``-128``，同样按「空选择」处理。
- 参数（prompt / 起始目录 / 默认文件名）走 ``argv``，不拼进 AppleScript 源码，避免转义问题。
- 文件类型过滤器在 AppleScript 里不做（``choose file`` / ``choose file name``
  没有等价参数）；调用方仍可用手输路径兜底，``save_file`` 至少让默认文件名带上扩展名。
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Sequence

from core.design.host import DialogUnavailable

#: 外部经验：无 GUI 会话里 osascript 可能挂住而不是立刻失败。
_DIALOG_TIMEOUT = 120.0
#: ``open`` 正常立即返回；给个上限避免极端情况下卡住。
_OPEN_TIMEOUT = 20.0
#: 送回收站要驱动 Finder；ssh / launchd 会话里可能挂住（见模块开头），给个上限。
#: 比对话框的 120s 短：删除是批量动作，挂住时宁可降级也不能卡住整个请求。
_TRASH_TIMEOUT = 30.0

_TRASH_SCRIPT = """on run argv
    tell application "Finder" to delete (POSIX file (item 1 of argv) as alias)
    return "ok"
end run"""

_FOLDER_SCRIPT = """on run argv
    set promptText to item 1 of argv
    set startPath to item 2 of argv
    if startPath is "" then
        set chosen to choose folder with prompt promptText
    else
        set chosen to choose folder with prompt promptText default location (POSIX file startPath)
    end if
    return POSIX path of chosen
end run"""

_FILES_SCRIPT = """on run argv
    set promptText to item 1 of argv
    set startPath to item 2 of argv
    if startPath is "" then
        set chosen to choose file with prompt promptText with multiple selections allowed
    else
        set chosen to choose file with prompt promptText default location (POSIX file startPath) with multiple selections allowed
    end if
    set out to ""
    repeat with f in chosen
        set out to out & (POSIX path of f) & linefeed
    end repeat
    return out
end run"""


_SAVE_SCRIPT = """on run argv
    set promptText to item 1 of argv
    set defaultName to item 2 of argv
    set startPath to item 3 of argv
    if startPath is "" then
        if defaultName is "" then
            set chosen to choose file name with prompt promptText
        else
            set chosen to choose file name with prompt promptText default name defaultName
        end if
    else
        if defaultName is "" then
            set chosen to choose file name with prompt promptText default location (POSIX file startPath)
        else
            set chosen to choose file name with prompt promptText default name defaultName default location (POSIX file startPath)
        end if
    end if
    return POSIX path of chosen
end run"""


def _initial_dir(initial: str | None) -> str:
    if initial and Path(str(initial)).expanduser().is_dir():
        return str(Path(str(initial)).expanduser())
    return ""


def _run_dialog(script: str, *args: str) -> str | None:
    """跑一次 osascript；取消 / 无 GUI / 超时都返回 ``None``。"""
    command = ["osascript", "-e", script, *args]
    try:
        proc = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=_DIALOG_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        return None
    except OSError as exc:  # osascript 不存在
        raise DialogUnavailable(f"文件选择器不可用：{exc}") from None
    if proc.returncode != 0:
        return None
    return proc.stdout


class FileDialog:
    def open_folder(
        self, initial: str | None = None, title: str = "选择目录"
    ) -> str | None:
        out = _run_dialog(_FOLDER_SCRIPT, title, _initial_dir(initial))
        if not out:
            return None
        path = out.strip().rstrip("/")
        return path or "/"

    def open_files(
        self,
        initial: str | None = None,
        filetypes: Sequence[tuple[str, str]] | None = None,
        title: str = "选择文件",
    ) -> list[str]:
        out = _run_dialog(_FILES_SCRIPT, title, _initial_dir(initial))
        if not out:
            return []
        return [line.strip() for line in out.splitlines() if line.strip()]

    def save_file(
        self,
        suggested_name: str = "",
        initial: str | None = None,
        filetypes: Sequence[tuple[str, str]] | None = None,
        title: str = "另存为",
    ) -> str | None:
        """``choose file name``：默认文件名与目录走 argv；取消 / 无 GUI 返回 ``None``。

        ``filetypes`` 在 AppleScript 侧没有对应参数，不参与拼装（默认文件名的
        扩展名已能提示类型）。
        """
        out = _run_dialog(
            _SAVE_SCRIPT, title, suggested_name or "", _initial_dir(initial)
        )
        if not out:
            return None
        # osascript 只在末尾补换行；文件名本身可能含前导 / 尾随空格，不 strip。
        return out.rstrip("\r\n") or None


def _open_command() -> str:
    return shutil.which("open") or "/usr/bin/open"


class Reveal:
    def _run(self, *args: str) -> bool:
        try:
            proc = subprocess.run(
                list(args), capture_output=True, text=True, timeout=_OPEN_TIMEOUT
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
        return proc.returncode == 0

    def reveal(self, path: str) -> bool:
        if Path(path).is_file():
            return self._run(_open_command(), "-R", path)
        return self._run(_open_command(), path)

    def open_path(self, path: str) -> bool:
        return self._run(_open_command(), path)


class Trash:
    """osascript 驱动 Finder 的 ``delete``（用户拍板，不装 PyObjC）。

    - 需要用户授予「Finder 自动化」权限；拒绝授权时 osascript 退出码非 0 → ``False``。
    - ssh / launchd 会话里可能挂住或报 ``-1713``：超时 / 失败一律 ``False``，不抛。
    - 用户取消（``-128``）同样按失败处理——宁可留在项目回收站。
    """

    def send_to_trash(self, path: str) -> bool:
        if not Path(path).exists():
            return False
        try:
            proc = subprocess.run(
                ["osascript", "-e", _TRASH_SCRIPT, str(path)],
                capture_output=True,
                text=True,
                timeout=_TRASH_TIMEOUT,
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
        return proc.returncode == 0


__all__ = ["FileDialog", "Reveal", "Trash"]
