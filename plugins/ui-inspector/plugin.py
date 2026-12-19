"""ui-inspector 插件后端（b-1187）。

注册三个通用插件操作（宿主经 ``POST /api/plugin-action`` 或 CLI 调用）：

- ``ui-inspector.report``：前端状态上报（按 window_id 分桶原子合并）；
- ``ui-inspector.state``：读取多窗口状态 JSON（``--window`` / ``--all``）；
- ``ui-inspector.screenshot``：显式截图（``out`` 必填，目录不自动创建）。

状态与截图实现都在本插件目录的模块里；宿主只认插件操作通道，不认识具体实现。
"""

from adapters.ui.plugin_actions import PluginActionError, register_plugin_action

import ui_inspector_screenshot as screenshot_impl
import ui_inspector_state as state_impl

ACTION_REPORT = "ui-inspector.report"
ACTION_STATE = "ui-inspector.state"
ACTION_SCREENSHOT = "ui-inspector.screenshot"


def _report(payload):
    if not isinstance(payload, dict):
        raise PluginActionError("E_SCHEMA_INVALID", "ui-inspector.report 需要 JSON 对象")
    return state_impl.report_state(payload)


def _state(payload):
    payload = payload if isinstance(payload, dict) else {}
    return state_impl.state_snapshot(
        payload,
        window=payload.get("window"),
        all_windows=bool(payload.get("all")),
    )


def _screenshot(payload):
    if not isinstance(payload, dict):
        raise PluginActionError("E_SCHEMA_INVALID", "ui-inspector.screenshot 需要 JSON 对象")
    if not str(payload.get("op") or "").strip():
        # 保持与文档示例一致的显式 op，但缺省也允许按 action 语义执行。
        payload = dict(payload)
        payload["op"] = "screenshot"
    return screenshot_impl.screenshot(payload)


register_plugin_action(ACTION_REPORT, _report)
register_plugin_action(ACTION_STATE, _state)
register_plugin_action(ACTION_SCREENSHOT, _screenshot)
