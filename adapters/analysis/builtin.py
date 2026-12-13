"""内置分析后端注册（b-596）。

插件 ``plugins/analysis-toolkit`` 的入口只调用本函数；实现与重依赖都在宿主模块
（``adapters.analysis.backends`` / ``r_engine``），PyInstaller 静态分析能扫到。
"""

from __future__ import annotations

from core.design.analysis import register_analysis
from core.design.registry_sources import registration_source

from .backends import PYTHON_BACKENDS
from .r_engine import DoseResponseBackend


def register_builtin_analyses() -> None:
    """注册六项 Python 统计 + R 剂量效应；``replace=True`` 保证幂等。

    显式标成 ``builtin`` 来源：本函数可能由插件入口（``plugins/analysis-toolkit``）
    触发，但实现是宿主的，来源不该被记成插件。
    """
    with registration_source(source="builtin"):
        for backend in (*PYTHON_BACKENDS, DoseResponseBackend()):
            register_analysis(backend, replace=True)


__all__ = ["register_builtin_analyses"]
