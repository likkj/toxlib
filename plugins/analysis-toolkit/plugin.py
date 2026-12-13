"""内置分析插件后端（b-596 / b-615）。

两件事：

1. 调用宿主模块 ``adapters.analysis.ensure_builtin_analyses()`` 注册九个分析后端。
   **重依赖与实现都在宿主模块**，这样 PyInstaller 的静态分析能扫到 scipy /
   statsmodels / scikit-posthocs / matplotlib 的 import。
2. b-615 / b-757：把「导出 / 在 Prism 里打开」两个操作注册进宿主的通用插件操作通道。
   导出格式只有 xlsx / prism / svg（b-757 下线了旧的兼容 XML 格式与剪贴板）。
   Prism 相关的格式、文件名、打开方式**只在本插件目录里**（``analysis_toolkit_export``），
   宿主代码不认识 Prism。
"""

from adapters.analysis import ensure_builtin_analyses

ensure_builtin_analyses()

from adapters.ui.plugin_actions import register_plugin_action  # noqa: E402

from analysis_toolkit_export import ACTION_IDS, HANDLERS  # noqa: E402

for _action_id in ACTION_IDS:
    register_plugin_action(_action_id, HANDLERS[_action_id])
