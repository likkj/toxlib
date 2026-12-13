"""Linux 宿主实现：tkinter 选择器 + ``xdg-open``。"""

from __future__ import annotations

import os
import subprocess

from .tkdialog import TkFileDialog

#: 送系统回收站正常情况下秒回；给上限避免异常时卡住。
_TRASH_TIMEOUT = 30.0


class FileDialog(TkFileDialog):
    pass


class Reveal:
    def reveal(self, path: str) -> bool:
        try:
            subprocess.Popen(["xdg-open", path])
        except OSError:
            return False
        return True

    def open_path(self, path: str) -> bool:
        return self.reveal(path)


class Trash:
    """``gio trash``（GLib，桌面环境通常自带）→ ``trash-put``（trash-cli）→ ``False``。"""

    def send_to_trash(self, path: str) -> bool:
        if not os.path.exists(path):
            return False
        for command in (["gio", "trash", path], ["trash-put", path]):
            try:
                proc = subprocess.run(
                    command, capture_output=True, text=True, timeout=_TRASH_TIMEOUT
                )
            except (OSError, subprocess.TimeoutExpired):
                continue
            if proc.returncode == 0:
                return True
        return False


__all__ = ["FileDialog", "Reveal", "Trash"]
