"""toxlib 最小 GUI 壳（``13`` §1）：标准库本地服务 + 原生前端 + 可选 pywebview 窗口。

- ``server``：``http.server`` 后端与 JSON API；
- ``render_svg``：板 → SVG 的唯一渲染实现（屏幕 / 导出同源，G-9）；
- ``web/``：原生 HTML / JS / CSS；
- ``python -m adapters.ui --project <dir>`` 起服务（有 pywebview 就开窗口，没有就打印 URL）。
"""

from __future__ import annotations

# b-1220：``python -m adapters.ui`` 会先执行本包 __init__，启动自愈必须早于
# .render_svg / .server 导入（重型模块 + 旧字节码风险）；开发态 / 无配置时 no-op。
try:
    from adapters.updater import repair_install_on_startup as _repair_install_on_startup

    _repair_install_on_startup()
except Exception:
    pass

from .render_svg import render_plate_svg
from .server import make_server

__all__ = ["make_server", "render_plate_svg"]
