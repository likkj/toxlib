"""板标签映射的落盘与读取（b-401）。

映射本体由 ``core.calculators.plate.labels.build_label_map`` 生成——CLI、GUI、
测试读到的是同一份口径。本模块只做文件 I/O：

- ``labels_filename(plate)`` → ``<板名>-labels.json``；
- ``write_label_map(plate, target)`` → 写 UTF-8 JSON（原子写，末尾换行）；
- ``read_label_map(path)`` → 读回字典（供后续分析脚本 / ``reference`` 使用）。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from adapters.storage.dir_manifest.atomic import write_atomic
from core.calculators.plate.labels import build_label_map, label_map_json


def labels_filename(plate: Any) -> str:
    """与导出的 SVG / CSV 同目录的映射文件名。"""
    name = getattr(plate, "id", None) or (plate if isinstance(plate, str) else "plate")
    return f"{name}-labels.json"


def write_label_map(plate: Any, target: Path | str) -> Path:
    """把映射写到 ``target``（UTF-8、末尾换行、原子写）。"""
    path = Path(target)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(path, label_map_json(plate).encode("utf-8"))
    return path


def read_label_map(path: Path | str) -> dict[str, Any]:
    """读回映射 JSON（坏文件直接抛 ``json.JSONDecodeError``，不静默吞）。"""
    return json.loads(Path(path).read_text(encoding="utf-8"))


__all__ = [
    "build_label_map",
    "label_map_json",
    "labels_filename",
    "write_label_map",
    "read_label_map",
]
