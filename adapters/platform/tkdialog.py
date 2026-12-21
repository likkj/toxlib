"""Windows / Linux 共用的 tkinter 文件选择器。

tkinter 只能在有显示会话时用；导入或建窗口失败一律转成 ``DialogUnavailable``，
由服务层映射成 ``E_DIALOG_UNAVAILABLE``（保持旧语义）。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Sequence

from core.design.host import DialogUnavailable

#: b-1213：可能把 Tk 指向错误 Tcl/Tk 数据目录的环境变量（大小写不敏感）。
_TCL_ENV_KEYS = frozenset(
    {"TCL_LIBRARY", "TK_LIBRARY", "TCLPATH", "TK_PATH", "TCL_DATA", "TK_DATA"}
)


def _clear_tcl_env() -> list[str]:
    """从当前进程 ``os.environ`` 移除 Tcl/Tk 数据目录变量，返回被移除的键。"""
    removed = []
    for key in list(os.environ):
        if key.upper() in _TCL_ENV_KEYS:
            os.environ.pop(key, None)
            removed.append(key)
    return removed


def _create_root(tkinter):
    """创建 Tk 根；首次失败时清掉 Tcl/Tk 环境变量后重试一次（b-1213）。

    PBS 3.12.16 实测：同一进程里首次 ``Tk()`` 因 ``TCL_LIBRARY`` 指向
    8.6.13 数据而失败后，清理环境变量再 ``Tk()`` 可恢复为自带 8.6.15。
    """
    try:
        return tkinter.Tk()
    except Exception:
        if not _clear_tcl_env():
            raise
        return tkinter.Tk()


def _tk():
    try:
        import tkinter
        from tkinter import filedialog
    except Exception as exc:  # 未装 tkinter 的 Python
        raise DialogUnavailable(f"文件选择器不可用：{exc}") from None
    return tkinter, filedialog


def _initial_dir(initial: str | None) -> str | None:
    if initial and Path(str(initial)).expanduser().is_dir():
        return str(Path(str(initial)).expanduser())
    return None


class TkFileDialog:
    def open_folder(
        self, initial: str | None = None, title: str = "选择目录"
    ) -> str | None:
        tkinter, filedialog = _tk()
        root = None
        try:
            root = _create_root(tkinter)
            root.withdraw()
            root.attributes("-topmost", True)
            selected = filedialog.askdirectory(
                initialdir=_initial_dir(initial), title=title
            )
        except Exception as exc:
            raise DialogUnavailable(f"文件选择器不可用：{exc}") from None
        finally:
            if root is not None:
                try:
                    root.destroy()
                except Exception:
                    pass
        return str(selected) if selected else None

    def open_files(
        self,
        initial: str | None = None,
        filetypes: Sequence[tuple[str, str]] | None = None,
        title: str = "选择文件",
    ) -> list[str]:
        tkinter, filedialog = _tk()
        root = None
        try:
            root = _create_root(tkinter)
            root.withdraw()
            root.attributes("-topmost", True)
            selected = filedialog.askopenfilenames(
                initialdir=_initial_dir(initial),
                title=title,
                filetypes=list(filetypes) if filetypes else None,
            )
        except Exception as exc:
            raise DialogUnavailable(f"文件选择器不可用：{exc}") from None
        finally:
            if root is not None:
                try:
                    root.destroy()
                except Exception:
                    pass
        return [str(path) for path in (selected or [])]

    def save_file(
        self,
        suggested_name: str = "",
        initial: str | None = None,
        filetypes: Sequence[tuple[str, str]] | None = None,
        title: str = "另存为",
    ) -> str | None:
        tkinter, filedialog = _tk()
        root = None
        try:
            root = _create_root(tkinter)
            root.withdraw()
            root.attributes("-topmost", True)
            selected = filedialog.asksaveasfilename(
                initialdir=_initial_dir(initial),
                initialfile=suggested_name or None,
                title=title,
                filetypes=list(filetypes) if filetypes else None,
                defaultextension=Path(suggested_name).suffix or None,
            )
        except Exception as exc:
            raise DialogUnavailable(f"另存为对话框不可用：{exc}") from None
        finally:
            if root is not None:
                try:
                    root.destroy()
                except Exception:
                    pass
        return str(selected) if selected else None


__all__ = ["TkFileDialog"]
