"""工作台可打开视图清单与分类（b-1611，方案 B：HTTP + SSE）。

单一真源：CLI ``toxlib ui open <view>`` 的本地校验、服务端 ``/api/ui/open-tab`` 的
视图白名单、以及测试里与前端 ``view_*.mjs`` 注册表的 25 视图一致性断言都读这里。

分类决定允许的对象参数（与前端 ``workbench_open.mjs`` 的 ``VIEW_PARAMS`` 一一对应）：

- ``board``：需要 ``--exp`` + ``--plate``（前端 ``openBoard``）；
- ``run``：需要 ``--run``（run id）；
- ``records``：可选 ``--record``（带则记录标签 ``record:<id>``，不带是记录概览）；
- ``analysis-result``：需要 ``--analysis-id``；
- ``exp``：实验级视图，可选 ``--exp``（省略用界面当前实验）；
- ``global``：全局视图，无对象参数。
"""

from __future__ import annotations

from typing import Optional

#: 视图 → 分类（25 个内置视图，与 ``adapters/ui/web/view_*.mjs`` 的 ``id`` 一致）。
OPENABLE_VIEWS: dict[str, str] = {
    "board": "board",
    "run": "run",
    "records": "records",
    "analysis-result": "analysis-result",
    "design": "exp",
    "overview": "exp",
    "acute": "exp",
    "analysis": "exp",
    "qpcr": "exp",
    "rna": "exp",
    "reagent": "exp",
    "project": "global",
    "welcome": "global",
    "solution": "global",
    "reagents": "global",
    "assets": "global",
    "entities": "global",
    "reference": "global",
    "settings": "global",
    "trash": "global",
    "exposure": "global",
    "exposure-register": "global",
    "exposure-convert": "global",
    "exposure-reference": "global",
    "empty": "global",
}

#: 稳定排序的视图清单（错误提示 / 文档用）。
OPENABLE_VIEW_LIST: tuple[str, ...] = tuple(sorted(OPENABLE_VIEWS))

VIEW_CATEGORIES: tuple[str, ...] = (
    "board",
    "run",
    "records",
    "analysis-result",
    "exp",
    "global",
)


def is_openable_view(view: object) -> bool:
    """``view`` 是否为已登记的可打开视图名。"""
    return isinstance(view, str) and view in OPENABLE_VIEWS


def view_category(view: str) -> Optional[str]:
    """返回视图分类；未知视图返回 ``None``。"""
    return OPENABLE_VIEWS.get(str(view))


__all__ = [
    "OPENABLE_VIEWS",
    "OPENABLE_VIEW_LIST",
    "VIEW_CATEGORIES",
    "is_openable_view",
    "view_category",
]
