"""板级撤销快照栈（b-902）：``.toxlocal/undo-plate/<plate>.json``。

与设计态 :mod:`undo` **分开存放、互不覆盖**：设计态存 ``design`` 字典（``.toxlocal/undo/``），
本模块存**整块 plate 字典**（``.toxlocal/undo-plate/``）。两套栈、两个端点，设计态的
Ctrl+Z / redo 不受影响。

与设计态的关键差别：**快照在写操作之前记**（粘贴开始前调 :func:`record`），不是写成功后。
因此栈顶 ``undo[-1]`` 是「写前状态」＝一次 Ctrl+Z 的目标（设计态是 ``undo[-2]``）。
撤销 / 重做时由调用方把**当前磁盘上的板**交给 :func:`commit_undo` / :func:`commit_redo`，
它把当前态压进另一栈——粘贴中途失败留下的半成品也会被完整记下，再撤一次即可回到更早。

文件形状::

    {"plate_id": "plate-1", "undo": [{"saved_at": "...", "plate": {...}}],
     "redo": [...]}

``undo[-1]`` = 按一次 Ctrl+Z 会恢复的写前状态；`redo[-1]` = 按一次重做会恢复的写后状态。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Optional

from .atomic import utc_iso, write_json_atomic

#: 设置项缺省值（与 ``adapters/ui/settings.py`` 的 DEFAULTS 一致）。
DEFAULT_LIMIT = 3


def undo_path(root: Path | str, plate_id: str) -> Path:
    """板级撤销栈文件：板 id 只保留安全字符，避免路径穿越。"""
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(plate_id)) or "plate"
    return Path(root) / ".toxlocal" / "undo-plate" / f"{safe}.json"


def _read(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, ValueError):
        return {"plate_id": None, "undo": [], "redo": []}
    if not isinstance(data, dict):
        return {"plate_id": None, "undo": [], "redo": []}
    undo = [item for item in data.get("undo") or [] if isinstance(item, dict)]
    redo = [item for item in data.get("redo") or [] if isinstance(item, dict)]
    return {"plate_id": data.get("plate_id"), "undo": undo, "redo": redo}


def _write(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    write_json_atomic(path, data)


def _entry(plate: dict[str, Any], when: Optional[str] = None) -> dict[str, Any]:
    return {"saved_at": when or utc_iso(), "plate": plate}


def _same(left: Optional[dict[str, Any]], right: Optional[dict[str, Any]]) -> bool:
    return json.dumps(left, sort_keys=True, ensure_ascii=False) == json.dumps(
        right, sort_keys=True, ensure_ascii=False
    )


def _summary(entry: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    if not entry:
        return None
    plate = entry.get("plate") or {}
    return {
        "saved_at": entry.get("saved_at"),
        "groups": len(plate.get("groups") or []),
        "wells": len(plate.get("wells") or []),
    }


def load(root: Path | str, plate_id: str) -> dict[str, Any]:
    return _read(undo_path(root, plate_id))


def clear_project(root: Path | str) -> int:
    """清空项目下所有板的撤销栈（打开项目时调用）；返回删除的文件数。"""
    directory = Path(root) / ".toxlocal" / "undo-plate"
    if not directory.is_dir():
        return 0
    removed = 0
    for path in directory.glob("*.json"):
        try:
            path.unlink()
            removed += 1
        except OSError:
            continue
    return removed


def record(
    root: Path | str,
    plate_id: str,
    plate: dict[str, Any],
    *,
    limit: int = DEFAULT_LIMIT,
) -> dict[str, Any]:
    """写前记一次快照：把**即将被改写的板**压进 undo 栈，并清空 redo。"""
    path = undo_path(root, plate_id)
    data = _read(path)
    stack = data["undo"]
    if not stack or not _same(stack[-1].get("plate"), plate):
        stack.append(_entry(plate))
    limit = max(1, int(limit))
    data["undo"] = stack[-limit:]
    data["redo"] = []
    data["plate_id"] = plate_id
    _write(path, data)
    return data


def preview_undo(root: Path | str, plate_id: str) -> dict[str, Any]:
    """不动文件：返回能否撤销与目标/当前快照摘要。"""
    data = load(root, plate_id)
    stack = data["undo"]
    return {
        "can_undo": bool(stack),
        "can_redo": bool(data["redo"]),
        "target": _summary(stack[-1] if stack else None),
        "current": None,
    }


def preview_redo(root: Path | str, plate_id: str) -> dict[str, Any]:
    data = load(root, plate_id)
    redo = data["redo"]
    return {
        "can_undo": bool(data["undo"]),
        "can_redo": bool(redo),
        "target": _summary(redo[-1] if redo else None),
        "current": None,
    }


def commit_undo(
    root: Path | str,
    plate_id: str,
    current: dict[str, Any],
    *,
    limit: int = DEFAULT_LIMIT,
) -> dict[str, Any]:
    """写回目标快照之后调用：弹掉目标，把写前磁盘态（``current``）压进 redo。"""
    path = undo_path(root, plate_id)
    data = _read(path)
    stack = data["undo"]
    if not stack:
        raise ValueError("没有可回退的板快照")
    data["undo"] = stack[:-1]
    limit = max(1, int(limit))
    data["redo"] = (data["redo"] + [_entry(current)])[-limit:]
    data["plate_id"] = plate_id
    _write(path, data)
    return data


def commit_redo(
    root: Path | str,
    plate_id: str,
    current: dict[str, Any],
    *,
    limit: int = DEFAULT_LIMIT,
) -> dict[str, Any]:
    """重做写回之后调用：弹掉 redo 顶，把重做前的磁盘态（``current``）压回 undo。"""
    path = undo_path(root, plate_id)
    data = _read(path)
    redo = data["redo"]
    if not redo:
        raise ValueError("没有可重做的板快照")
    data["redo"] = redo[:-1]
    limit = max(1, int(limit))
    data["undo"] = (data["undo"] + [_entry(current)])[-limit:]
    data["plate_id"] = plate_id
    _write(path, data)
    return data


def target_plate(
    root: Path | str, plate_id: str, *, redo: bool = False
) -> Optional[dict[str, Any]]:
    """取即将写回的板（undo / redo 各取自己栈顶）。"""
    data = load(root, plate_id)
    stack = data["redo"] if redo else data["undo"]
    return stack[-1].get("plate") if stack else None


__all__ = [
    "DEFAULT_LIMIT",
    "clear_project",
    "commit_redo",
    "commit_undo",
    "load",
    "preview_redo",
    "preview_undo",
    "record",
    "target_plate",
    "undo_path",
]
