"""进程内事件总线（b-1092 · 插件化批次 3）。

**定位**：事件是「变化已经发生」的进程内通知，**不是数据读路径**——没有回放、
晚订阅者会错过历史事件、事件 payload 不携带整份状态；消费方收到通知后仍必须
通过服务接口（``core.design.services`` / 前端 ``services.mjs``）查询当前状态。
这一点也写进 ``docs/插件制作指南.md`` 与测试守卫。

形状：

- ``subscribe(topic, handler, *, source="")`` → 返回 :class:`Subscription`
  （``dispose()`` 取消订阅；也支持 ``*`` 通配主题）；
- ``emit(topic, payload=None, *, source=None)`` → 构造事件信封
  ``{topic, version, source, payload}`` 逐个调用订阅者；
  ``source`` 缺省取 ``registry_sources.current_source().ident``（内置 ``builtin``
  或插件 id）；
- **异常隔离**：任一订阅者抛异常只记日志与本模块的 ``recent_errors()``，不阻断
  其它订阅者，也不把异常抛回发布者（服务端写接口不因通知失败而失败）。

首批稳定主题（命名空间 ``<领域>.<事件>``）：

- ``design.changed``：设计写回 / 撤销重做后 ``{project, exp_id}``
- ``reagents.changed``：试剂新增 / 编辑后 ``{project, id, action}``
- ``compounds.changed``：化合物归档 / 导入后 ``{project, ...}``
- ``records.changed``：实验记录新增 / 修订后 ``{project, record_id, experiment, action}``
- ``assets.changed``：素材库归类 / 别名 / 移出登记写回后 ``{project, action}``
- ``analysis.completed``：分析落盘后 ``{project, analysis_id, method, experiment}``
- ``project.opened``：项目切换打开后 ``{project}``

订阅处理函数收到的是同一份信封 dict（已浅拷贝 payload）。本模块只依赖标准库
与 ``registry_sources``，不 import adapters。
"""

from __future__ import annotations

import logging
import threading
from collections import deque
from typing import Any, Callable, Mapping, Optional

from . import registry_sources

EVENT_VERSION = "1.0"

DESIGN_CHANGED = "design.changed"
REAGENTS_CHANGED = "reagents.changed"
COMPOUNDS_CHANGED = "compounds.changed"
RECORDS_CHANGED = "records.changed"
ASSETS_CHANGED = "assets.changed"
ANALYSIS_COMPLETED = "analysis.completed"
PROJECT_OPENED = "project.opened"

EVENT_TOPICS: tuple[str, ...] = (
    DESIGN_CHANGED,
    REAGENTS_CHANGED,
    COMPOUNDS_CHANGED,
    RECORDS_CHANGED,
    ASSETS_CHANGED,
    ANALYSIS_COMPLETED,
    PROJECT_OPENED,
)

_WILDCARD = "*"
_MAX_ERRORS = 50
_lock = threading.RLock()
_handlers: dict[str, list["_Entry"]] = {}
_next_id = 1
_errors: deque[dict[str, Any]] = deque(maxlen=_MAX_ERRORS)
_logger = logging.getLogger("toxlib.events")


class _Entry:
    __slots__ = ("id", "handler", "source")

    def __init__(self, entry_id: int, handler: Callable[[dict[str, Any]], Any], source: str) -> None:
        self.id = entry_id
        self.handler = handler
        self.source = source


class Subscription:
    """订阅令牌：``dispose()`` 取消订阅（幂等）；也可直接当函数调用。"""

    def __init__(self, topic: str, entry: _Entry) -> None:
        self.topic = topic
        self.entry = entry
        self._active = True

    @property
    def active(self) -> bool:
        return self._active

    def dispose(self) -> bool:
        with _lock:
            if not self._active:
                return False
            self._active = False
            bucket = _handlers.get(self.topic)
            if bucket:
                _handlers[self.topic] = [
                    item for item in bucket if item.id != self.entry.id
                ]
                if not _handlers[self.topic]:
                    _handlers.pop(self.topic, None)
            return True

    unregister = dispose

    def __call__(self) -> bool:
        return self.dispose()


def subscribe(
    topic: str,
    handler: Callable[[dict[str, Any]], Any],
    *,
    source: str = "",
) -> Subscription:
    """订阅 ``topic``（``*`` 通配）；返回可 ``dispose()`` 的令牌。"""
    if not isinstance(topic, str) or not topic.strip():
        raise ValueError("事件主题必须是非空字符串")
    if not callable(handler):
        raise ValueError(f"事件 {topic!r} 的订阅者必须可调用")
    global _next_id
    with _lock:
        entry_id = _next_id
        _next_id += 1
        entry = _Entry(entry_id, handler, str(source or ""))
        _handlers.setdefault(topic.strip(), []).append(entry)
    return Subscription(topic.strip(), entry)


def emit(
    topic: str,
    payload: Optional[Mapping[str, Any]] = None,
    *,
    source: Optional[str] = None,
) -> int:
    """发布事件，返回成功调用的订阅者数量。

    ``payload`` 必须是映射（或 None → 空对象）；事件信封固定带
    ``topic`` / ``version`` / ``source`` / ``payload``。订阅者异常被捕获并记录，
    不影响其它订阅者与发布者。
    """
    if not isinstance(topic, str) or not topic.strip():
        raise ValueError("事件主题必须是非空字符串")
    if payload is None:
        data: dict[str, Any] = {}
    elif isinstance(payload, Mapping):
        data = dict(payload)
    else:
        raise TypeError("事件 payload 必须是对象（dict）")
    name = topic.strip()
    resolved_source = str(
        source if source is not None else registry_sources.current_source().ident
    )
    envelope = {
        "topic": name,
        "version": EVENT_VERSION,
        "source": resolved_source,
        "payload": data,
    }
    with _lock:
        listeners = list(_handlers.get(name, ()))
        if name != _WILDCARD:
            listeners.extend(_handlers.get(_WILDCARD, ()))
    delivered = 0
    for entry in listeners:
        try:
            entry.handler(dict(envelope))
            delivered += 1
        except Exception as exc:  # noqa: BLE001 - 订阅者异常绝不能拖垮发布者
            message = f"{type(exc).__name__}: {exc}"
            _logger.warning(
                "事件 %s 的订阅者（来源 %s）抛异常：%s",
                name,
                entry.source or "/",
                message,
            )
            with _lock:
                _errors.append(
                    {
                        "topic": name,
                        "event_source": resolved_source,
                        "subscriber_source": entry.source,
                        "error": message,
                    }
                )
    return delivered


#: 与前端 ``events.mjs`` 命名对齐的别名。
publish = emit


def subscriber_count(topic: Optional[str] = None) -> int:
    with _lock:
        if topic is None:
            return sum(len(items) for items in _handlers.values())
        return len(_handlers.get(str(topic), ()))


def recent_errors() -> list[dict[str, Any]]:
    """最近订阅者异常记录（最多 50 条，供自省 / 测试）。"""
    with _lock:
        return [dict(item) for item in _errors]


def event_topics() -> list[str]:
    return list(EVENT_TOPICS)


def reset() -> None:
    """清空订阅与错误记录（测试隔离用；不影响服务注册表）。"""
    global _next_id
    with _lock:
        _handlers.clear()
        _errors.clear()
        _next_id = 1


__all__ = [
    "EVENT_VERSION",
    "DESIGN_CHANGED",
    "REAGENTS_CHANGED",
    "COMPOUNDS_CHANGED",
    "RECORDS_CHANGED",
    "ASSETS_CHANGED",
    "ANALYSIS_COMPLETED",
    "PROJECT_OPENED",
    "EVENT_TOPICS",
    "Subscription",
    "subscribe",
    "emit",
    "publish",
    "subscriber_count",
    "recent_errors",
    "event_topics",
    "reset",
]
