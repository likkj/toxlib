"""宿主能力端口：文件选择器与「打开 / 显示文件」。

core 只声明能力，实现由平台层在导入时注册（与 ``core/design/ports.py`` 的
``register_project_store`` 同构：显式 dict、重复 key 报错、不做自动扫描）。
core 本模块不 import 任何平台实现，保持宿主无关。

两个端口：

- ``FileDialogPort``：原生「选目录 / 选文件 / 另存为」；拿不到选择器时抛
  ``DialogUnavailable``，用户取消返回 ``None`` / ``[]``（不是异常）。
- ``RevealPort``：``reveal`` 在文件管理器里选中文件（目录则打开它），
  ``open_path`` 用默认程序打开（打印成 PDF 走它）。失败返回 ``False``。
- ``TrashPort``：把文件或目录送进操作系统回收站。成功 ``True``，不可用 / 失败
  ``False``（**不抛**）——破坏性动作「拿不到就抛」会诱导调用方降级成物理删除，
  返回 ``False`` 让调用方保留在项目回收站，形成两级兜底（b-799）。
"""

from __future__ import annotations

from typing import Protocol, Sequence


class FileDialogPort(Protocol):
    """原生文件选择器。取消返回空值，不可用抛 ``DialogUnavailable``。"""

    def open_folder(
        self, initial: str | None = None, title: str = "选择目录"
    ) -> str | None:
        ...

    def open_files(
        self,
        initial: str | None = None,
        filetypes: Sequence[tuple[str, str]] | None = None,
        title: str = "选择文件",
    ) -> list[str]:
        ...

    def save_file(
        self,
        suggested_name: str = "",
        initial: str | None = None,
        filetypes: Sequence[tuple[str, str]] | None = None,
        title: str = "另存为",
    ) -> str | None:
        """用户选定要保存到的绝对路径；取消返回 ``None``。

        路径**只来自宿主对话框**，调用方不得把它当作可被外部指定的写目标
        （见 ``docs/architecture/24_宿主能力端口.md`` 的信任模型）。
        """
        ...


class RevealPort(Protocol):
    """文件管理器 / 默认程序打开。成功 ``True``，失败 ``False``。"""

    def reveal(self, path: str) -> bool:
        ...

    def open_path(self, path: str) -> bool:
        ...


class TrashPort(Protocol):
    """操作系统回收站。成功 ``True``，不可用 / 失败 ``False``（不抛）。"""

    def send_to_trash(self, path: str) -> bool:
        ...


class DialogUnavailable(RuntimeError):
    """当前平台或会话拿不到原生文件选择器（无显示 / 未装 / 无 GUI 会话）。"""


#: 不带 ``key`` 取用时的默认实现键；平台层按 ``sys.platform`` 以它注册。
HOST_KEY = "default"


class UnknownHost(LookupError):
    """``key`` 没有对应的宿主实现。"""

    def __init__(self, key: str, registered: list[str]) -> None:
        self.key = key
        self.registered = list(registered)
        super().__init__(
            f"未注册的宿主实现 {key!r}；已注册：{', '.join(self.registered) or '（无）'}"
        )


class _NoTrash:
    """平台没提供 trash 实现时的空实现：永远表示「送不进系统回收站」。"""

    def send_to_trash(self, path: str) -> bool:
        return False


_HOSTS: dict[str, tuple[FileDialogPort, RevealPort, TrashPort]] = {}


def register_host(
    key: str,
    dialog: FileDialogPort,
    reveal: RevealPort,
    trash: TrashPort | None = None,
    *,
    replace: bool = False,
) -> None:
    """显式注册；默认重复 key 立即报错（避免后注册静默覆盖）。

    ``trash`` 是 b-799 新增的可选能力：不传时注册一个恒返回 ``False`` 的空实现，
    ``get_host`` 的二元返回保持不变（既有调用点与断言不受影响）。
    """
    if not key:
        raise ValueError("宿主实现必须有非空 key")
    if key in _HOSTS and not replace:
        raise ValueError(f"宿主实现 {key!r} 已注册，不能重复注册")
    _HOSTS[key] = (dialog, reveal, trash if trash is not None else _NoTrash())


def registered_hosts() -> list[str]:
    """已注册实现的键（排序）。"""
    return sorted(_HOSTS)


def get_host(key: str = HOST_KEY) -> tuple[FileDialogPort, RevealPort]:
    """按 ``key`` 取实现；未注册抛 ``UnknownHost``。

    返回值保持**二元组**（b-799 起注册表内部存三元组，trash 走
    :func:`get_trash_port`），既有 ``dialog, reveal = get_host()`` 调用点不变。
    """
    try:
        dialog, reveal, _trash = _HOSTS[key]
    except KeyError:
        raise UnknownHost(key, registered_hosts()) from None
    return dialog, reveal


def get_trash_port(key: str = HOST_KEY) -> TrashPort:
    """按 ``key`` 取系统回收站端口；未注册抛 ``UnknownHost``。"""
    try:
        return _HOSTS[key][2]
    except KeyError:
        raise UnknownHost(key, registered_hosts()) from None


__all__ = [
    "FileDialogPort",
    "RevealPort",
    "TrashPort",
    "DialogUnavailable",
    "HOST_KEY",
    "UnknownHost",
    "register_host",
    "registered_hosts",
    "get_host",
    "get_trash_port",
]
