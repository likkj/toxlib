"""toxlib 命令行适配器（M3）。

入口：``python -m adapters.cli`` 或 ``adapters.cli.app.main(argv)``。
CLI 只做参数解析、信封、退出码与人类视图；计算 / 板投影 / 序列化一律调用
``core/`` 与 ``adapters/storage/`` 的既有函数（11 §7）。
"""

from .app import main

__all__ = ["main"]
