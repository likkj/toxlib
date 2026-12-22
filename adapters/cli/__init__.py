"""toxlib 命令行适配器（M3）。

入口：``python -m adapters.cli`` 或 ``adapters.cli.app.main(argv)``。
CLI 只做参数解析、信封、退出码与人类视图；计算 / 板投影 / 序列化一律调用
``core/`` 与 ``adapters/storage/`` 的既有函数（11 §7）。
"""

# b-1220：``python -m adapters.cli`` 会先执行本包 __init__，启动自愈必须早于 .app 导入。
try:
    from adapters.updater import repair_install_on_startup as _repair_install_on_startup

    _repair_install_on_startup()
except Exception:
    pass

from .app import main

__all__ = ["main"]
