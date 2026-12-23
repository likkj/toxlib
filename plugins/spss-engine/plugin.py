"""spss-engine 插件后端入口（b-1413）。

注册两件事（先完成构造 / 校验，最后一次性注册）：

1. analysis 后端 ``spss_probit``（SPSS 外部引擎做 LC50 probit）；
2. 插件自有 E1 路由 ``GET /api/plugins/spss-engine/status``：检测本机 SPSS
   可用性（找到路径 / 未找到 / 不可执行），供设置页「SPSS 引擎设置」展示与刷新。

全部 SPSS 路径 / 语法 / 进程名只在本插件目录内；宿主代码不认识 SPSS。
"""

from adapters.ui.plugin_http import register_plugin_route
from core.design.analysis import register_analysis

from spss_engine_backend import SpssProbitBackend
from spss_engine_proc import detect_spss


def _status(ctx):
    """只读检测：不启动 SPSS、不下网络；返回设置页需要的状态对象。"""
    return detect_spss()


_BACKEND = SpssProbitBackend()

register_plugin_route("GET", "status", _status)
register_analysis(_BACKEND, replace=True)
