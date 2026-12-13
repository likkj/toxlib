"""toxlib 最小 GUI 壳（``13`` §1）：标准库本地服务 + 原生前端 + 可选 pywebview 窗口。

- ``server``：``http.server`` 后端与 JSON API；
- ``render_svg``：板 → SVG 的唯一渲染实现（屏幕 / 导出同源，G-9）；
- ``web/``：原生 HTML / JS / CSS；
- ``python -m adapters.ui --project <dir>`` 起服务（有 pywebview 就开窗口，没有就打印 URL）。
"""

from __future__ import annotations

from .render_svg import render_plate_svg
from .server import make_server

__all__ = ["make_server", "render_plate_svg"]
