"""JSON 序列化前的非有限值清洗（b-630）。

实现在 :mod:`core.json_safe`（纯函数，core 侧产物编码也要用）；本模块保持
``adapters.json_safe`` 这个公开导入路径不变。
"""

from __future__ import annotations

from core.json_safe import json_safe

__all__ = ["json_safe"]
