"""内置绘图插件后端入口（b-882 / b-885）。

注册两个 analysis 后端：``boxplot``（b-882）与 ``line_chart``（b-885）。
宿主 ``adapters/ui/web/analysis.js`` 的「绘图」分组负责把两者接到对话框。

纪律（插件制作指南 §8）：先完成全部构造与校验，最后一次性注册；不在可能抛异常
的流程里边走边注册。``replace=True`` 让同一进程内的重复 import 幂等（与内置分析
插件 ``ensure_builtin_analyses`` 同口径）。
"""

from core.design.analysis import register_analysis

from plot_backends import BoxplotBackend, LineChartBackend

register_analysis(BoxplotBackend(), replace=True)
register_analysis(LineChartBackend(), replace=True)
