"""设计撤销快照栈（b-434）：``.toxlocal/undo/<exp>.json``。

与 ``.toxlocal/backups/`` 分开：备份是**覆盖写之前的恢复手段**（按文件轮转 5 份），
撤销栈是**设计态的 undo / redo 历史**（每条一个完整 ``design`` 字典）。撤销栈不进
``runs/``，不影响 run 的不可变性。

**会话级语义（b-435）**：撤销栈不在项目间持久保留。每次打开项目（``project_open``）
调用 :func:`clear_project` 清空该项目下所有实验的栈；同一项目内切换实验不清空；
重新打开项目后 Ctrl+Z 提示无可回退快照。保留份数（``general.design_undo_limit``）不变。

文件形状::

    {"exp_id": "exp-a", "undo": [{"saved_at": "...", "design": {...}}],
     "redo": [...]}

``undo`` 最后一个 = 当前设计；``undo[-2]`` = 按一次 Ctrl+Z 会回到的状态。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Optional

from .atomic import utc_iso, write_json_atomic

#: 设置项缺省值（与 ``adapters/ui/settings.py`` 的 DEFAULTS 一致）。
DEFAULT_LIMIT = 3


def undo_path(root: Path | str, exp_id: str) -> Path:
    """撤销栈文件：实验 id 只保留安全字符，避免路径穿越。"""
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(exp_id)) or "exp"
    return Path(root) / ".toxlocal" / "undo" / f"{safe}.json"


def _read(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, ValueError):
        return {"exp_id": None, "undo": [], "redo": []}
    if not isinstance(data, dict):
        return {"exp_id": None, "undo": [], "redo": []}
    undo = [item for item in data.get("undo") or [] if isinstance(item, dict)]
    redo = [item for item in data.get("redo") or [] if isinstance(item, dict)]
    return {"exp_id": data.get("exp_id"), "undo": undo, "redo": redo}


def _write(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    write_json_atomic(path, data)


def _entry(design: dict[str, Any], when: Optional[str] = None) -> dict[str, Any]:
    return {"saved_at": when or utc_iso(), "design": design}


def _same(left: Optional[dict[str, Any]], right: Optional[dict[str, Any]]) -> bool:
    return json.dumps(left, sort_keys=True, ensure_ascii=False) == json.dumps(
        right, sort_keys=True, ensure_ascii=False
    )


def _summary(entry: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    if not entry:
        return None
    design = entry.get("design") or {}
    return {
        "saved_at": entry.get("saved_at"),
        "groups": len(design.get("groups") or []),
        "treatnum": len(design.get("groups") or []),
        "biological": (design.get("replicates") or {}).get("biological"),
        "technical": (design.get("replicates") or {}).get("technical"),
    }


def load(root: Path | str, exp_id: str) -> dict[str, Any]:
    return _read(undo_path(root, exp_id))


def clear_project(root: Path | str) -> int:
    """清空项目下所有实验的撤销栈（打开项目时调用）；返回删除的文件数。"""
    directory = Path(root) / ".toxlocal" / "undo"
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
    exp_id: str,
    design: dict[str, Any],
    *,
    limit: int = DEFAULT_LIMIT,
    baseline: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """记一次成功保存；第一次保存时把 ``baseline``（写前设计）垫在栈底。"""
    path = undo_path(root, exp_id)
    data = _read(path)
    stack = data["undo"]
    if not stack and baseline is not None:
        stack.append(_entry(baseline))
    if stack and _same(stack[-1].get("design"), design):
        data["redo"] = []
        return data
    stack.append(_entry(design))
    limit = max(1, int(limit))
    if len(stack) > limit:
        stack = stack[-limit:]
    data["undo"] = stack
    data["redo"] = []
    data["exp_id"] = exp_id
    _write(path, data)
    return data


def preview_undo(root: Path | str, exp_id: str) -> dict[str, Any]:
    """不动文件：返回能否撤销与目标/当前快照摘要。"""
    data = load(root, exp_id)
    stack = data["undo"]
    can = len(stack) >= 2
    return {
        "can_undo": can,
        "can_redo": bool(data["redo"]),
        "target": _summary(stack[-2] if can else None),
        "current": _summary(stack[-1] if stack else None),
    }


def preview_redo(root: Path | str, exp_id: str) -> dict[str, Any]:
    data = load(root, exp_id)
    redo = data["redo"]
    return {
        "can_undo": len(data["undo"]) >= 2,
        "can_redo": bool(redo),
        "target": _summary(redo[-1] if redo else None),
        "current": _summary(data["undo"][-1] if data["undo"] else None),
    }


def commit_undo(root: Path | str, exp_id: str, *, limit: int = DEFAULT_LIMIT) -> dict[str, Any]:
    """写回目标快照之后调用：当前态进 redo，undo 退一格。"""
    path = undo_path(root, exp_id)
    data = _read(path)
    stack = data["undo"]
    if len(stack) < 2:
        raise ValueError("没有可回退的快照")
    current = stack.pop()
    redo = data["redo"] + [current]
    limit = max(1, int(limit))
    data["undo"] = stack[-limit:]
    data["redo"] = redo[-limit:]
    data["exp_id"] = exp_id
    _write(path, data)
    return data


def commit_redo(root: Path | str, exp_id: str, *, limit: int = DEFAULT_LIMIT) -> dict[str, Any]:
    path = undo_path(root, exp_id)
    data = _read(path)
    redo = data["redo"]
    if not redo:
        raise ValueError("没有可回退撤销的快照")
    target = redo.pop()
    undo = data["undo"] + [target]
    limit = max(1, int(limit))
    data["undo"] = undo[-limit:]
    data["redo"] = redo[-limit:]
    data["exp_id"] = exp_id
    _write(path, data)
    return data


def target_design(root: Path | str, exp_id: str, *, redo: bool = False) -> Optional[dict[str, Any]]:
    """取即将写回的设计（undo 取倒数第二，redo 取 redo 栈顶）。"""
    data = load(root, exp_id)
    if redo:
        return (data["redo"][-1].get("design") if data["redo"] else None)
    return data["undo"][-2].get("design") if len(data["undo"]) >= 2 else None


__all__ = [
    "DEFAULT_LIMIT",
    "clear_project",
    "commit_redo",
    "commit_undo",
    "load",
    "preview_redo",
    "preview_undo",
    "record",
    "target_design",
    "undo_path",
]
