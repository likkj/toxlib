"""live-follow 插件后端（b-1187，E1/E5）。

注册两条插件自有只读 HTTP 路由（挂到 ``/api/plugins/live-follow/...``）：

- ``GET /api/plugins/live-follow/events?path=<项目根>``：SSE 只读事件流，复用
  ``adapters.ui.event_stream``（EventHub 订阅 / watcher / design_events 桥接 /
  stream_messages / SSE 响应头 / 心跳 / 并发上限 / 断开清理）；
- ``GET /api/plugins/live-follow/tasks?path=<项目根>``：跨进程任务状态快照，复用
  ``adapters.storage.task_status.list_task_statuses``。

宿主不内置任何实时端点；停用本插件（重启后）即不加载入口、不注册路由。
"""

from adapters.storage.task_status import STALE_AFTER_SECONDS, list_task_statuses
from adapters.ui import event_stream
from adapters.ui.plugin_http import (
    PluginRouteError,
    get_event_hub,
    register_plugin_route,
    resolve_project_root,
)


def _tasks(ctx):
    root = resolve_project_root(ctx.query)
    return {
        "tasks": list_task_statuses(root),
        "stale_after_seconds": STALE_AFTER_SECONDS,
    }


def _events(ctx):
    root = resolve_project_root(ctx.query)
    hub = get_event_hub()
    try:
        sub = hub.subscribe(root)
    except event_stream.StreamLimitError as exc:
        raise PluginRouteError("E_USAGE", str(exc)) from None
    try:
        ctx.write(b"retry: 1000\n\n")
        for chunk in event_stream.stream_messages(
            hub, sub, is_gone=ctx.is_closed
        ):
            ctx.write(chunk)
    finally:
        hub.unsubscribe(sub)


register_plugin_route("GET", "events", _events, stream=True)
register_plugin_route("GET", "tasks", _tasks)
