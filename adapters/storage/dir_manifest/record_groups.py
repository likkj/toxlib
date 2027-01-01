"""实验记录的归类文件夹（b-1535）。

项目根 sidecar 文件 ``record_groups.json``：单层文件夹，按实验作用域。

    {
      "schema_version": "1.0",
      "groups": [{"id": "g-...", "experiment": "exp_id", "name": "名称", "order": 0}],
      "assignments": {"<record_id>": "<group_id>"}
    }

- 记录本身不可变（只增不改），归类不进 ``record.json``，单独存这个文件；
- 修订（revise）产生新 record_id 时由 ``inherit_record_group`` 把旧 id 的归类
  继承给新 id，旧 id 的 assignment 移除；
- 删除文件夹时其内记录回未分类（移除对应 assignments）；
- 空/缺失/坏文件按空归类处理；未知 assignment（指向不存在文件夹）读侧丢弃。
"""

from __future__ import annotations

import json
import secrets
from pathlib import Path
from typing import Any, Optional

from .atomic import write_json_atomic

GROUPS_FILE = "record_groups.json"
GROUPS_SCHEMA_VERSION = "1.0"
GROUP_NAME_MAX = 100


def _empty() -> dict[str, Any]:
    return {"schema_version": GROUPS_SCHEMA_VERSION, "groups": [], "assignments": {}}


def _clean_text(value: Any) -> str:
    return str(value or "").strip()


def normalize_record_groups(raw: Any) -> dict[str, Any]:
    """把读到的/提交的归类数据归一成固定形状；非法项丢弃。"""
    if not isinstance(raw, dict):
        return _empty()
    groups: list[dict[str, Any]] = []
    seen: set[str] = set()
    raw_groups = raw.get("groups")
    if isinstance(raw_groups, (list, tuple)):
        for index, item in enumerate(raw_groups):
            if not isinstance(item, dict):
                continue
            gid = _clean_text(item.get("id"))
            exp = _clean_text(item.get("experiment"))
            name = _clean_text(item.get("name"))
            if not gid or gid in seen or not exp or not name:
                continue
            seen.add(gid)
            order = item.get("order")
            try:
                order_value = int(order)
            except (TypeError, ValueError):
                order_value = index
            groups.append(
                {
                    "id": gid,
                    "experiment": exp,
                    "name": name[:GROUP_NAME_MAX],
                    "order": order_value,
                }
            )
    assignments: dict[str, str] = {}
    raw_assign = raw.get("assignments")
    if isinstance(raw_assign, dict):
        for rid, gid in raw_assign.items():
            record_id = _clean_text(rid)
            group_id = _clean_text(gid)
            if record_id and group_id and group_id in seen:
                assignments[record_id] = group_id
    groups.sort(key=lambda g: (g["experiment"], g["order"], g["id"]))
    return {
        "schema_version": GROUPS_SCHEMA_VERSION,
        "groups": groups,
        "assignments": assignments,
    }


def groups_path(root: Path | str) -> Path:
    return Path(root) / GROUPS_FILE


def read_record_groups(root: Path | str) -> dict[str, Any]:
    path = groups_path(root)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _empty()
    return normalize_record_groups(raw)


def write_record_groups(root: Path | str, data: Any) -> dict[str, Any]:
    normalized = normalize_record_groups(data)
    write_json_atomic(groups_path(root), normalized)
    return normalized


def _new_group_id(existing: set[str]) -> str:
    for _ in range(16):
        candidate = f"g-{secrets.token_hex(5)}"
        if candidate not in existing:
            return candidate
    raise ValueError("无法生成唯一归类 id")


def create_group(root: Path | str, experiment: str, name: str) -> tuple[dict[str, Any], dict[str, Any]]:
    exp = _clean_text(experiment)
    label = _clean_text(name)
    if not exp:
        raise ValueError("归类必须指定所属实验")
    if not label:
        raise ValueError("归类名称不能为空")
    if len(label) > GROUP_NAME_MAX:
        raise ValueError(f"归类名称不能超过 {GROUP_NAME_MAX} 字")
    data = read_record_groups(root)
    existing_ids = {g["id"] for g in data["groups"]}
    same_exp = [g for g in data["groups"] if g["experiment"] == exp]
    # b-1715 F6：同一实验下归类不允许重名（去空白后比较），失败不写盘。
    if any(g["name"] == label for g in same_exp):
        raise ValueError(f"实验 {exp!r} 下已有同名归类：{label!r}")
    order = max((g["order"] for g in same_exp), default=-1) + 1
    group = {
        "id": _new_group_id(existing_ids),
        "experiment": exp,
        "name": label,
        "order": order,
    }
    data["groups"].append(group)
    saved = write_record_groups(root, data)
    return saved, group


def rename_group(root: Path | str, group_id: str, name: str) -> dict[str, Any]:
    gid = _clean_text(group_id)
    label = _clean_text(name)
    if not label:
        raise ValueError("归类名称不能为空")
    if len(label) > GROUP_NAME_MAX:
        raise ValueError(f"归类名称不能超过 {GROUP_NAME_MAX} 字")
    data = read_record_groups(root)
    target = next((g for g in data["groups"] if g["id"] == gid), None)
    if target is None:
        raise ValueError(f"归类不存在：{gid!r}")
    # b-1715 F6：改名同样拒绝同实验同名（剔除自身，改成自己旧名视为不变）。
    if any(
        g["id"] != gid
        and g["experiment"] == target["experiment"]
        and g["name"] == label
        for g in data["groups"]
    ):
        raise ValueError(
            f"实验 {target['experiment']!r} 下已有同名归类：{label!r}"
        )
    target["name"] = label
    return write_record_groups(root, data)


def delete_group(root: Path | str, group_id: str) -> dict[str, Any]:
    gid = _clean_text(group_id)
    data = read_record_groups(root)
    target = next((g for g in data["groups"] if g["id"] == gid), None)
    if target is None:
        raise ValueError(f"归类不存在：{gid!r}")
    experiment = target["experiment"]
    data["groups"] = [g for g in data["groups"] if g["id"] != gid]
    # b-1715 F6：同实验剩余归类按原相对顺序重写 order 0..n-1；其他实验不动。
    rest = [g for g in data["groups"] if g["experiment"] == experiment]
    for index, group in enumerate(rest):
        group["order"] = index
    data["assignments"] = {
        rid: assign for rid, assign in data["assignments"].items() if assign != gid
    }
    return write_record_groups(root, data)


def assign_record(root: Path | str, record_id: str, group_id: Optional[str]) -> dict[str, Any]:
    rid = _clean_text(record_id)
    if not rid:
        raise ValueError("缺少记录 id")
    data = read_record_groups(root)
    gid = _clean_text(group_id)
    if not gid:
        data["assignments"].pop(rid, None)
        return write_record_groups(root, data)
    if not any(g["id"] == gid for g in data["groups"]):
        raise ValueError(f"归类不存在：{gid!r}")
    data["assignments"][rid] = gid
    return write_record_groups(root, data)


def reorder_groups(
    root: Path | str, experiment: str, ids: Any
) -> dict[str, Any]:
    """重排同一实验的归类文件夹顺序（b-1543）。

    ``ids`` 必须是该实验现有全部归类的一个排列（不重不漏）；按给定顺序
    重写为连续 ``order`` 0..n-1，其他实验的归类保持原样。非法输入抛
    ``ValueError``（服务端翻为 ``E_USAGE``）。
    """
    exp = _clean_text(experiment)
    if not exp:
        raise ValueError("重排归类需要指定所属实验")
    if not isinstance(ids, (list, tuple)):
        raise ValueError("ids 必须是归类 id 数组")
    ordered = [_clean_text(item) for item in ids]
    if any(not item for item in ordered):
        raise ValueError("ids 不能含空值")
    if len(set(ordered)) != len(ordered):
        raise ValueError("ids 不能重复")
    data = read_record_groups(root)
    same_exp = [g for g in data["groups"] if g["experiment"] == exp]
    existing = {g["id"] for g in same_exp}
    if set(ordered) != existing:
        raise ValueError(
            f"ids 必须恰好是该实验全部 {len(existing)} 个归类的一个排列"
        )
    order_by_id = {gid: index for index, gid in enumerate(ordered)}
    for group in same_exp:
        group["order"] = order_by_id[group["id"]]
    return write_record_groups(root, data)


def inherit_record_group(root: Path | str, old_id: str, new_id: str) -> bool:
    """修订产生新 id 后，把旧 id 的归类继承给新 id（旧 id 不再占归类）。"""
    old = _clean_text(old_id)
    new = _clean_text(new_id)
    if not old or not new or old == new:
        return False
    path = groups_path(root)
    if not path.is_file():
        return False
    data = read_record_groups(root)
    gid = data["assignments"].get(old)
    if not gid:
        return False
    data["assignments"].pop(old, None)
    data["assignments"][new] = gid
    write_record_groups(root, data)
    return True


def forget_record(root: Path | str, record_id: str) -> bool:
    """移除某条记录的归类（实验回收站等清理场景用）。"""
    rid = _clean_text(record_id)
    path = groups_path(root)
    if not rid or not path.is_file():
        return False
    data = read_record_groups(root)
    if rid not in data["assignments"]:
        return False
    data["assignments"].pop(rid, None)
    write_record_groups(root, data)
    return True


__all__ = [
    "GROUPS_FILE",
    "GROUPS_SCHEMA_VERSION",
    "normalize_record_groups",
    "read_record_groups",
    "write_record_groups",
    "create_group",
    "rename_group",
    "delete_group",
    "assign_record",
    "reorder_groups",
    "inherit_record_group",
    "forget_record",
]
