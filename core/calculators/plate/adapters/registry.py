"""板布局导出器注册表（b-397 扩展位 ②）。

原来服务端用 ``if parsed.path == "/api/board.svg" ... /api/plate/export.csv`` 硬编码
两种格式；新增格式要改分发代码。这里改成**格式名 → 导出器**查表：

- ``ExportFormat``：格式元数据（名字 / 后缀 / MIME）；
- ``BoardExporter``：``format`` + ``render(subject) -> bytes``；
- ``register_exporter`` / ``get_exporter`` / ``export_plate`` / ``registered_formats``。

加一个导出格式 = 写一个实现 + ``register_exporter(...)`` 一行；服务端只按 URL 选格式名。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from core.design import registry_sources


@dataclass(frozen=True)
class ExportFormat:
    """一种导出格式的元数据。"""

    name: str
    suffix: str
    media_type: str


class BoardExporter(Protocol):
    """一种板布局导出器；``subject`` 是 ``Plate`` 或 ``BoardView``。"""

    format: ExportFormat

    def render(self, subject: Any) -> bytes:
        ...


class UnknownExporter(LookupError):
    """按格式名取不到导出器。"""

    def __init__(self, name: str, registered: list[str]) -> None:
        self.name = name
        self.registered = list(registered)
        super().__init__(
            f"未注册的导出格式 {name!r}；已注册：{', '.join(self.registered)}"
        )


_EXPORTERS: dict[str, BoardExporter] = {}


def register_exporter(exporter: BoardExporter, *, replace: bool = False) -> None:
    """显式注册；默认重复格式名立即报错。

    ``replace=True``：同格式名换掉旧导出器，``get_exporter`` / ``export_plate``
    立即用新实现。
    """
    name = getattr(getattr(exporter, "format", None), "name", "")
    if not name:
        raise ValueError("导出器必须有 format.name")
    verdict = registry_sources.adjudicate(
        "exporter", name, exporter, replace=replace, existing=_EXPORTERS.get(name)
    )
    if verdict == registry_sources.DUPLICATE:
        raise ValueError(f"导出格式 {name!r} 已注册，不能重复注册")
    if verdict == registry_sources.APPLY:
        _EXPORTERS[name] = exporter


def registered_formats() -> list[str]:
    return sorted(_EXPORTERS)


def get_exporter(name: str) -> BoardExporter:
    try:
        return _EXPORTERS[str(name)]
    except KeyError:
        raise UnknownExporter(str(name), registered_formats()) from None


def export_plate(name: str, subject: Any) -> bytes:
    """按格式名导出；返回字节（调用方负责写文件 / 发 HTTP）。"""
    return get_exporter(name).render(subject)


__all__ = [
    "ExportFormat",
    "BoardExporter",
    "UnknownExporter",
    "register_exporter",
    "registered_formats",
    "get_exporter",
    "export_plate",
]
