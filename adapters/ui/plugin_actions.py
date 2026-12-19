"""通用「插件操作」通道（b-615）。

宿主**不认识任何具体外部工具**：它只提供一个按 action id 分发的入口，处理函数
由插件后端在加载时注册。这样「导出到某个外部工具 / 打开某个外部程序」这类能力
完全待在插件目录里，宿主代码不出现工具名、格式名或进程名。

形状与现有注册表一致：显式 dict、``register_plugin_action`` / ``get_plugin_action`` /
``UnknownPluginAction``，重复 id 抛错（插件 id 前缀由插件自己负责）。
本模块只做内存分发，不碰文件、不起进程；真正的落盘 / 打开由插件处理器完成。

信任模型与插件其它能力一致：插件 = 完全信任，同进程运行。
"""

from __future__ import annotations

from typing import Any, Callable, Optional

#: 处理器签名：``(payload: dict) -> JSON-able``；抛 ``ValueError`` 会被转成 E_USAGE。
PluginAction = Callable[[dict], Any]

_ACTIONS: dict[str, PluginAction] = {}


class UnknownPluginAction(LookupError):
    """按 id 取不到插件操作。"""

    def __init__(self, action_id: str, registered: list[str]) -> None:
        self.action_id = action_id
        self.registered = list(registered)
        super().__init__(
            f"未注册的插件操作 {action_id!r}；已注册：{', '.join(self.registered)}"
        )


class PluginActionError(ValueError):
    """插件操作可携带稳定错误码的失败（b-1187）。

    继承 ``ValueError`` 保持既有捕获兼容；宿主 ``_post_plugin_action`` 优先按本类
    转成带 code / hint / details 的 API 错误信封（CLI 同样得到可读错误码）。
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        hint: str = "",
        action: str = "",
        details: Optional[dict] = None,
    ) -> None:
        super().__init__(message)
        self.code = str(code)
        self.message = str(message)
        self.hint = str(hint)
        self.action = str(action)
        self.details = dict(details or {})


def register_plugin_action(action_id: str, handler: PluginAction) -> None:
    """注册一个插件操作；重复 id 直接报错（不做静默覆盖）。"""
    if not isinstance(action_id, str) or not action_id.strip():
        raise ValueError("插件操作 id 必须是非空字符串")
    if not callable(handler):
        raise ValueError(f"插件操作 {action_id!r} 的处理器必须可调用")
    if action_id in _ACTIONS:
        raise ValueError(f"插件操作 {action_id!r} 已注册，不能重复注册")
    _ACTIONS[action_id] = handler


def get_plugin_action(action_id: str) -> PluginAction:
    try:
        return _ACTIONS[str(action_id)]
    except KeyError:
        raise UnknownPluginAction(str(action_id), registered_plugin_actions()) from None


def registered_plugin_actions() -> list[str]:
    return sorted(_ACTIONS)


__all__ = [
    "PluginAction",
    "UnknownPluginAction",
    "PluginActionError",
    "register_plugin_action",
    "get_plugin_action",
    "registered_plugin_actions",
]
