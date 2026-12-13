"""JSON 序列化前的非有限值清洗（b-630 / b-634）。

JSON 标准不允许 ``NaN`` / ``Infinity``（``docs/architecture/08`` §1.2）；Python 的
``json.dumps`` 默认 ``allow_nan=True`` 会写出裸 token，浏览器 ``JSON.parse`` 遇到
就抛 SyntaxError。所有 JSON 出口（HTTP 响应 / 各类 ``*.json`` 产物 / CLI ``--json``）
在序列化之前统一走 :func:`json_safe`：递归把 dict / list 里的非有限 float 换成
``None``（「不可计算」，与 §1.2「缺失用 null」一致）。

实现放在 ``core/``（纯函数、无 IO），``adapters/json_safe.py`` 再导出同一函数，
这样 core 侧产物编码不必反向 import adapters。
"""

from __future__ import annotations

import math
from typing import Any


def json_safe(value: Any) -> Any:
    """递归返回只含有限 float 的副本；非有限 float → ``None``。

    dict 的键不动，tuple 转 list（``json.dumps`` 本来也这么输出）。
    """
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {key: json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(item) for item in value]
    return value


__all__ = ["json_safe"]
