"""示例插件后端（P6c / b-538）。

它只做一件事：往计算器注册表里加一个**没有被任何内置目的引用**的演示计算器。
这样示例展示了后端扩展点的形状，又不会改变试剂计划 / 计数 / 术语表等任何内置口径。

插件入口的纪律（P6a §10）：先完成全部构造与校验，最后一次性注册；不要在可能
抛异常的流程里边走边注册——加载器不做事务回滚。
"""

from core.calculators.registry import register_calculator


class DemoCalculator:
    """把请求原样回显的演示计算器；key 不与内置 ``count`` / ``qpcr`` 冲突。"""

    key = "demo-calculator"
    version = "1.0.0"

    def compute(self, request):
        return {"plugin": "demo-overview", "echo": dict(request or {})}


register_calculator(DemoCalculator())
