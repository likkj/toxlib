"""实验目的 → 可选 / 必测检测指标（GUI 与 CLI 共用的动态投影）。

前端「新建实验」对话框需要「某个目的允许勾选哪些指标、哪些必测」，而单个实验的
``GET /api/experiment`` 要求实验已存在，故本模块直接读 assay 注册表派生：

- 按描述符能力位 ``goal_selectable`` 筛出可被目的勾选的项；
- 按描述符的 ``purposes``（``required`` 布尔）分到 allowed / required；
- qPCR 不是比色法 assay、不在注册表里，单独追加到 ``qpcr`` 的可选集。

运行期新注册的检测项因此会自动出现，不存 import 时快照。
"""

from __future__ import annotations

from core.design.assays import allowed_assays, purposes, required_assays


def purpose_assay_sets() -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """返回 ``(allowed, required)``：目的 → 可勾选 / 必测指标（注册顺序）。

    目的集合与指标集合都运行期现算：新注册的目的自动出现，运行期注册的检测项
    自动落到它声明的目的下。
    """
    allowed: dict[str, list[str]] = {}
    required: dict[str, list[str]] = {}
    for purpose in purposes():
        allowed[purpose] = list(allowed_assays(purpose))
        required[purpose] = list(required_assays(purpose))
    return allowed, required


__all__ = ["purpose_assay_sets"]
