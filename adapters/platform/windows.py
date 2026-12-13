"""Windows 宿主实现：tkinter 选择器 + ``explorer /select,`` / ``os.startfile``。"""

from __future__ import annotations

import os
import subprocess

from .tkdialog import TkFileDialog


class FileDialog(TkFileDialog):
    pass


class Reveal:
    def reveal(self, path: str) -> bool:
        try:
            if os.path.isfile(path):
                subprocess.Popen(["explorer", "/select,", path])
            else:
                os.startfile(path)  # type: ignore[attr-defined]
        except OSError:
            return False
        return True

    def open_path(self, path: str) -> bool:
        try:
            os.startfile(path)  # type: ignore[attr-defined]
        except OSError:
            return False
        return True


class Trash:
    """``SHFileOperationW`` + ``FO_DELETE`` + ``FOF_ALLOWUNDO`` → 系统回收站。

    不新增依赖：ctypes 在 ``lock.py`` 已有先例。失败一律返回 ``False``（不抛）；
    用户把回收站设成「不保留」时系统会直接删——那是用户设置，不是本端口的行为。
    """

    def send_to_trash(self, path: str) -> bool:
        if not os.path.exists(path):
            return False
        try:
            import ctypes
            from ctypes import wintypes

            class SHFILEOPSTRUCTW(ctypes.Structure):
                _fields_ = [
                    ("hwnd", wintypes.HWND),
                    ("wFunc", wintypes.UINT),
                    ("pFrom", wintypes.LPCWSTR),
                    ("pTo", wintypes.LPCWSTR),
                    ("fFlags", ctypes.c_uint16),
                    ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p),
                    ("lpszProgressTitle", wintypes.LPCWSTR),
                ]

            fo_delete = 3
            fof_allowundo = 0x0040
            fof_noconfirmation = 0x0010
            fof_silent = 0x0004
            operation = SHFILEOPSTRUCTW()
            # pFrom 是双 NUL 结尾的路径列表（单个路径）。
            operation.pFrom = os.path.abspath(path) + "\0\0"
            operation.wFunc = fo_delete
            operation.fFlags = fof_allowundo | fof_noconfirmation | fof_silent
            result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(operation))
        except Exception:
            return False
        return result == 0 and not operation.fAnyOperationsAborted


__all__ = ["FileDialog", "Reveal", "Trash"]
