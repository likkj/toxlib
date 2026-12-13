"""可选记录通道协议：只增不改的修订（b-562）。

``RecordChannel``（``core.design.record_channels``）只声明 write / read / list；
不是所有通道都需要「修订」。把 ``revise`` 直接加到 ``RecordChannel`` 上会强迫
``exposure_baselines`` 等既有通道跟着实现——它们是结构性实现、不继承 Protocol，
默认方法体兜不住〔推断，依据 b-562 任务书对 ``typing.Protocol`` 的说明〕。

所以修订能力独立成一个**可选协议**：provider 按结构实现它（有 ``revise`` 方法即算），
调用方用 ``hasattr(channel, "revise")`` 判断；不支持时明确报「该通道不支持修订」，
而不是让 ``AttributeError`` 漏出去。既有通道因此零改动。

语义（provider 必须遵守，细则见 ``docs/architecture/12_存储与run.md`` §8.4）：

- **只增不改**：``revise(record_id, payload)`` 产生一条**新记录**并返回新 id；
  被修订的旧记录目录一个字都不改（含 sha256 与只读属性）；
- 新记录的 manifest 记 ``supersedes = record_id``，用它在读侧建修订链；
- **只允许修订当前版本**（b-572）：``record_id`` 已是历史版本（被别的记录
  ``supersedes`` 指向）时必须拒绝，不允许从历史版本分叉；「当前版本」由 provider
  解析，「没有其它记录的 supersedes 指向它」是唯一判据。拒绝要带稳定错误码
  （``E_STALE_REVISION``）与「当前版本是 <id>」的可读消息；
- 读侧 ``list`` 默认只给「当前版本」（没有别的记录 supersede 它的末端），
  历史版本按 id 仍可 ``read``。因不允许分叉，末端恒唯一。
"""

from __future__ import annotations

from typing import Protocol, TypeVar, runtime_checkable

TRecord = TypeVar("TRecord")


@runtime_checkable
class RevisableRecordChannel(Protocol[TRecord]):
    """在 ``RecordChannel`` 之上追加修订能力的通道（可选协议）。"""

    def revise(self, record_id: str, payload: TRecord) -> str:
        """以 ``record_id``（必须是当前版本）为旧版本写新记录；返回新记录 id。"""
        ...


__all__ = ["RevisableRecordChannel", "TRecord"]
