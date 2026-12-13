"""项目级独立记录通道的注册表（b-509）。

与 run 产物（``core.design.run_outputs``）分属两层，不要混：

- run 是「软件跑了一次」的不可变产物，**强制绑定 experiment**，经 ``RunArtifact`` 注册；
- 记录通道是「项目级独立记录」（环境暴露换算记录是第一个实例，后续实验记录 /
  RNA 提取记录照同一形状），**不要求先有实验**、不注册 ``RunArtifact``、不进 ``runs``。

通道以 key 标识，每条通道自己的记录长什么样由实现方决定；core 只声明三件现在
真的在用的能力——写入返回 id、按 id 读回、列表。``TRecord`` 保持不透明，core
不假设记录是 dict 还是别的类型。

形状与 ``core.design.entity`` 的 Compound / Reagent 注册表一致：显式 dict、
重复 key 报错、不做自动扫描。取用经 ``get_record_channel(root, key=...)``。
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional, Protocol, TypeVar

from . import registry_sources

TRecord = TypeVar("TRecord")


class RecordChannel(Protocol[TRecord]):
    """一条记录通道的最小接口（现在只有读取 / 写入 / 列表三件事）。"""

    def write(self, payload: TRecord) -> str:
        """落一条记录，返回它的 id。"""
        ...

    def read(self, record_id: str) -> Optional[TRecord]:
        """按 id 读回；不存在返回 ``None``。"""
        ...

    def list(self) -> list[TRecord]:
        """列出通道内的记录。"""
        ...


RecordChannelFactory = Callable[..., RecordChannel]


class UnknownRecordChannel(LookupError):
    """``key`` 没有对应的 ``RecordChannel`` 实现。"""

    def __init__(self, key: str, registered: list[str]) -> None:
        self.key = key
        self.registered = list(registered)
        super().__init__(
            f"未注册的 RecordChannel {key!r}；"
            f"已注册：{', '.join(self.registered) or '（无）'}"
        )


_RECORD_CHANNELS: dict[str, RecordChannelFactory] = {}


def register_record_channel(
    key: str, factory: RecordChannelFactory, *, replace: bool = False
) -> None:
    """显式注册；默认重复 key 立即报错（避免后注册静默覆盖）。

    ``replace=True``：同 key 换掉旧通道实现，``get_record_channel`` 立即生效。
    """
    if not key:
        raise ValueError("RecordChannel 必须有非空 key")
    verdict = registry_sources.adjudicate(
        "record_channel", key, factory, replace=replace, existing=_RECORD_CHANNELS.get(key)
    )
    if verdict == registry_sources.DUPLICATE:
        raise ValueError(f"RecordChannel {key!r} 已注册，不能重复注册")
    if verdict == registry_sources.APPLY:
        _RECORD_CHANNELS[key] = factory


def registered_record_channels() -> list[str]:
    """已注册通道的键（排序）。"""
    return sorted(_RECORD_CHANNELS)


def get_record_channel(root: Path | str, *, key: str) -> RecordChannel:
    """按 ``key`` 取通道并构造；未注册抛 ``UnknownRecordChannel``。

    通道的构造参数只有 ``root``：现有记录函数都吃 root，通道自己决定文件落在
    root 下的哪里。
    """
    try:
        factory = _RECORD_CHANNELS[key]
    except KeyError:
        raise UnknownRecordChannel(key, registered_record_channels()) from None
    return factory(root)


__all__ = [
    "RecordChannel",
    "RecordChannelFactory",
    "TRecord",
    "UnknownRecordChannel",
    "register_record_channel",
    "registered_record_channels",
    "get_record_channel",
]
