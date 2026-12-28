"""项目级素材库的归类 / 别名 / 移出登记（b-1543）。

项目根 sidecar 文件 ``asset_folders.json``：不改 ``study.toxproj`` schema，
素材本身仍登记在 ``study.assets``（AssetRef）。本文件只放库视图的附加信息：

    {
      "schema_version": "1.0",
      "folders": [{"id": "af-...", "name": "名称", "category": "image|excel|other", "order": 0}],
      "assignments": {"assets/library/excel/x.xls": "af-..."},
      "aliases": {"assets/library/excel/x.xls": "显示别名"},
      "removed": ["assets/library/other/old.bin"]
    }

规则：

- **类别**由扩展名派生（不落盘覆盖）：
  - ``image`` 图片：png / jpg / jpeg / gif / webp / bmp / svg；
  - ``excel`` Excel / 表格：xls / xlsx / xlsm / csv / tsv；
  - ``other`` 其他：其余扩展名。
- **归类文件夹**为单层、按类别作用域（``folder.category`` 必须是三类之一）；
  文件夹只能归入同类别素材，跨类别 assign 抛 ``ValueError``（服务端 E_USAGE）。
- **别名**只改显示名，不改盘上文件名、不破坏记录引用。
- **移出素材库**只写进 ``removed`` 隐藏于库视图（树 / 列表），不删磁盘文件，
  也不从 ``study.assets`` 注销，已引用它的记录保持可用。
- 空 / 缺失 / 坏文件按空库处理；未知归属 / 指向已删文件夹的 assignment 丢弃。
"""

from __future__ import annotations

import json
import secrets
from pathlib import Path
from typing import Any, Optional

from .atomic import write_json_atomic

ASSET_FOLDERS_FILE = "asset_folders.json"
ASSET_FOLDERS_SCHEMA_VERSION = "1.0"
FOLDER_NAME_MAX = 100
ALIAS_MAX = 200

CATEGORIES: tuple[str, ...] = ("image", "excel", "other")
CATEGORY_LABELS: dict[str, str] = {
    "image": "图片",
    "excel": "Excel",
    "other": "其他",
}
IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg"})
EXCEL_EXTS = frozenset({".xls", ".xlsx", ".xlsm", ".csv", ".tsv"})


def asset_category(path: Any) -> str:
    """按扩展名派生素材类别：image / excel / other。"""
    suffix = Path(str(path or "")).suffix.lower()
    if suffix in IMAGE_EXTS:
        return "image"
    if suffix in EXCEL_EXTS:
        return "excel"
    return "other"


def _clean_text(value: Any) -> str:
    return str(value or "").strip()


def _clean_path(value: Any) -> str:
    return _clean_text(value).replace("\\", "/").lstrip("/")


def _empty() -> dict[str, Any]:
    return {
        "schema_version": ASSET_FOLDERS_SCHEMA_VERSION,
        "folders": [],
        "assignments": {},
        "aliases": {},
        "removed": [],
    }


def normalize_asset_folders(raw: Any) -> dict[str, Any]:
    """归一归类 sidecar：非法项丢弃，未知归属清理。"""
    if not isinstance(raw, dict):
        return _empty()
    folders: list[dict[str, Any]] = []
    seen: set[str] = set()
    raw_folders = raw.get("folders")
    if isinstance(raw_folders, (list, tuple)):
        for index, item in enumerate(raw_folders):
            if not isinstance(item, dict):
                continue
            fid = _clean_text(item.get("id"))
            name = _clean_text(item.get("name"))
            category = _clean_text(item.get("category"))
            if not fid or fid in seen or not name or category not in CATEGORIES:
                continue
            seen.add(fid)
            try:
                order = int(item.get("order"))
            except (TypeError, ValueError):
                order = index
            folders.append(
                {
                    "id": fid,
                    "name": name[:FOLDER_NAME_MAX],
                    "category": category,
                    "order": order,
                }
            )
    folders.sort(
        key=lambda f: (CATEGORIES.index(f["category"]), f["order"], f["id"])
    )
    assignments: dict[str, str] = {}
    raw_assign = raw.get("assignments")
    if isinstance(raw_assign, dict):
        for key, value in raw_assign.items():
            asset_path = _clean_path(key)
            folder_id = _clean_text(value)
            if asset_path and folder_id in seen:
                assignments[asset_path] = folder_id
    aliases: dict[str, str] = {}
    raw_aliases = raw.get("aliases")
    if isinstance(raw_aliases, dict):
        for key, value in raw_aliases.items():
            asset_path = _clean_path(key)
            alias = _clean_text(value)
            if asset_path and alias:
                aliases[asset_path] = alias[:ALIAS_MAX]
    removed: list[str] = []
    raw_removed = raw.get("removed")
    if isinstance(raw_removed, (list, tuple)):
        for item in raw_removed:
            asset_path = _clean_path(item)
            if asset_path and asset_path not in removed:
                removed.append(asset_path)
    removed_set = set(removed)
    assignments = {
        path: fid for path, fid in assignments.items() if path not in removed_set
    }
    aliases = {
        path: alias for path, alias in aliases.items() if path not in removed_set
    }
    return {
        "schema_version": ASSET_FOLDERS_SCHEMA_VERSION,
        "folders": folders,
        "assignments": assignments,
        "aliases": aliases,
        "removed": removed,
    }


def folders_path(root: Path | str) -> Path:
    return Path(root) / ASSET_FOLDERS_FILE


def read_asset_folders(root: Path | str) -> dict[str, Any]:
    path = folders_path(root)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _empty()
    return normalize_asset_folders(raw)


def write_asset_folders(root: Path | str, data: Any) -> dict[str, Any]:
    normalized = normalize_asset_folders(data)
    write_json_atomic(folders_path(root), normalized)
    return normalized


def _new_folder_id(existing: set[str]) -> str:
    for _ in range(16):
        candidate = f"af-{secrets.token_hex(5)}"
        if candidate not in existing:
            return candidate
    raise ValueError("无法生成唯一归类 id")


def create_folder(
    root: Path | str, category: str, name: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    cat = _clean_text(category)
    label = _clean_text(name)
    if cat not in CATEGORIES:
        raise ValueError(f"归类类别非法：{category!r}（可用：{', '.join(CATEGORIES)}）")
    if not label:
        raise ValueError("归类名称不能为空")
    if len(label) > FOLDER_NAME_MAX:
        raise ValueError(f"归类名称不能超过 {FOLDER_NAME_MAX} 字")
    data = read_asset_folders(root)
    existing_ids = {f["id"] for f in data["folders"]}
    same_cat = [f for f in data["folders"] if f["category"] == cat]
    order = max((f["order"] for f in same_cat), default=-1) + 1
    folder = {
        "id": _new_folder_id(existing_ids),
        "name": label,
        "category": cat,
        "order": order,
    }
    data["folders"].append(folder)
    saved = write_asset_folders(root, data)
    return saved, folder


def rename_folder(root: Path | str, folder_id: str, name: str) -> dict[str, Any]:
    fid = _clean_text(folder_id)
    label = _clean_text(name)
    if not label:
        raise ValueError("归类名称不能为空")
    if len(label) > FOLDER_NAME_MAX:
        raise ValueError(f"归类名称不能超过 {FOLDER_NAME_MAX} 字")
    data = read_asset_folders(root)
    target = next((f for f in data["folders"] if f["id"] == fid), None)
    if target is None:
        raise ValueError(f"归类不存在：{fid!r}")
    target["name"] = label
    return write_asset_folders(root, data)


def delete_folder(root: Path | str, folder_id: str) -> dict[str, Any]:
    fid = _clean_text(folder_id)
    data = read_asset_folders(root)
    before = len(data["folders"])
    data["folders"] = [f for f in data["folders"] if f["id"] != fid]
    if len(data["folders"]) == before:
        raise ValueError(f"归类不存在：{fid!r}")
    data["assignments"] = {
        path: assign for path, assign in data["assignments"].items() if assign != fid
    }
    return write_asset_folders(root, data)


def assign_asset(
    root: Path | str, asset_path: str, folder_id: Optional[str]
) -> dict[str, Any]:
    path = _clean_path(asset_path)
    if not path:
        raise ValueError("缺少素材路径")
    data = read_asset_folders(root)
    if path in set(data["removed"]):
        raise ValueError(f"素材已移出素材库：{path}")
    fid = _clean_text(folder_id)
    if not fid:
        data["assignments"].pop(path, None)
        return write_asset_folders(root, data)
    target = next((f for f in data["folders"] if f["id"] == fid), None)
    if target is None:
        raise ValueError(f"归类不存在：{fid!r}")
    category = asset_category(path)
    if target["category"] != category:
        raise ValueError(
            f"归类属于类别 {target['category']!r}，素材属于 {category!r}；"
            "只能把素材归入同一类别的归类"
        )
    data["assignments"][path] = fid
    return write_asset_folders(root, data)


def reorder_folders(root: Path | str, category: str, ids: Any) -> dict[str, Any]:
    cat = _clean_text(category)
    if cat not in CATEGORIES:
        raise ValueError(f"归类类别非法：{category!r}（可用：{', '.join(CATEGORIES)}）")
    if not isinstance(ids, (list, tuple)):
        raise ValueError("ids 必须是归类 id 数组")
    ordered = [_clean_text(item) for item in ids]
    if any(not item for item in ordered):
        raise ValueError("ids 不能含空值")
    if len(set(ordered)) != len(ordered):
        raise ValueError("ids 不能重复")
    data = read_asset_folders(root)
    same_cat = [f for f in data["folders"] if f["category"] == cat]
    existing = {f["id"] for f in same_cat}
    if set(ordered) != existing:
        raise ValueError(
            f"ids 必须恰好是类别 {cat!r} 全部 {len(existing)} 个归类的一个排列"
        )
    order_by_id = {fid: index for index, fid in enumerate(ordered)}
    for folder in same_cat:
        folder["order"] = order_by_id[folder["id"]]
    return write_asset_folders(root, data)


def set_alias(root: Path | str, asset_path: str, alias: str) -> dict[str, Any]:
    path = _clean_path(asset_path)
    if not path:
        raise ValueError("缺少素材路径")
    text = _clean_text(alias)
    if len(text) > ALIAS_MAX:
        raise ValueError(f"素材别名不能超过 {ALIAS_MAX} 字")
    data = read_asset_folders(root)
    if text:
        data["aliases"][path] = text
    else:
        data["aliases"].pop(path, None)
    return write_asset_folders(root, data)


def remove_asset(root: Path | str, asset_path: str) -> dict[str, Any]:
    """把素材移出素材库视图：记 removed，清归属 / 别名；不删磁盘文件。"""
    path = _clean_path(asset_path)
    if not path:
        raise ValueError("缺少素材路径")
    data = read_asset_folders(root)
    if path not in data["removed"]:
        data["removed"].append(path)
    data["assignments"].pop(path, None)
    data["aliases"].pop(path, None)
    return write_asset_folders(root, data)


def restore_asset(root: Path | str, asset_path: str) -> dict[str, Any]:
    """把已移出的素材恢复回素材库视图（上传同名素材时用）。"""
    path = _clean_path(asset_path)
    data = read_asset_folders(root)
    data["removed"] = [item for item in data["removed"] if item != path]
    return write_asset_folders(root, data)


__all__ = [
    "ASSET_FOLDERS_FILE",
    "ASSET_FOLDERS_SCHEMA_VERSION",
    "FOLDER_NAME_MAX",
    "ALIAS_MAX",
    "CATEGORIES",
    "CATEGORY_LABELS",
    "asset_category",
    "normalize_asset_folders",
    "read_asset_folders",
    "write_asset_folders",
    "create_folder",
    "rename_folder",
    "delete_folder",
    "assign_asset",
    "reorder_folders",
    "set_alias",
    "remove_asset",
    "restore_asset",
]
