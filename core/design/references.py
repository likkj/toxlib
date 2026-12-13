"""引用扫描（b-762）：只读，回答「项目里哪些文件引用了某个 id」。

A7＝③：本轮只建**纯读**扫描函数，**不做删除 / 改名阻断**（delete / rename 动词还不存在）。
将来加动词时，删除/改名之前先调 ``references_to()`` 拿阻断依据即可。

扫七个面（`issues/design/项目信息与实验设计职责重划_已解决.md` §2.4）：

1. ``study.toxproj`` → ``reagents[]``
2. ``experiments/*.toxj`` → ``reagents_used[]``
3. ``experiments/*.toxj`` → ``design.reagent_refs[]``（b-762 新增）
4. ``experiments/*.toxj`` → ``design.groups[].reagent_refs[]``（b-762 新增）
5. ``records/*/record.json`` → ``refs.reagents[]``
6. ``library/reagents/*.json`` → ``entity_id``（试剂指向实体库某条）
7. ``experiments/*.toxj`` → ``design.vehicle.entity_id``

**core 不许 import 宿主**：这里只用标准库按目录约定读 JSON；读不动的文件跳过，不抛异常
（纯读函数不该因为一个坏文件让调用方整体失败）。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator, Optional, Union

STUDY_FILE = "study.toxproj"
EXPERIMENT_DIR = "experiments"
RECORD_DIR = "records"
REAGENT_DIR = "library/reagents"


@dataclass(frozen=True)
class Reference:
    """一条引用：``path`` 是项目内相对路径（``/`` 分隔），``field`` 是引用所在字段。"""

    path: str
    field: str
    id: str


def _load(path: Path) -> Optional[dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _iter_strings(value: Any) -> Iterator[str]:
    """字符串数组里的非空 id（``reagents`` / ``reagents_used`` / ``refs.reagents``）。"""
    if isinstance(value, str):
        text = value.strip()
        if text:
            yield text
    elif isinstance(value, (list, tuple)):
        for item in value:
            if isinstance(item, str) and item.strip():
                yield item.strip()


def _iter_ref_ids(value: Any) -> Iterator[str]:
    """``reagent_refs`` 数组里的 id：对象取 ``id``，裸字符串也容忍（读侧不硬失败）。"""
    if not isinstance(value, (list, tuple)):
        return
    for item in value:
        if isinstance(item, str):
            if item.strip():
                yield item.strip()
        elif isinstance(item, dict):
            ref_id = item.get("id")
            if isinstance(ref_id, str) and ref_id.strip():
                yield ref_id.strip()


def _experiment_references(rel: str, data: dict[str, Any]) -> Iterator[Reference]:
    """单个 ``experiments/*.toxj`` 里的四个面（②③④⑦）。"""
    for ref_id in _iter_strings(data.get("reagents_used")):
        yield Reference(rel, "reagents_used[]", ref_id)

    design = data.get("design")
    if not isinstance(design, dict):
        return
    for ref_id in _iter_ref_ids(design.get("reagent_refs")):
        yield Reference(rel, "design.reagent_refs[]", ref_id)

    groups = design.get("groups")
    if isinstance(groups, (list, tuple)):
        for index, group in enumerate(groups):
            if not isinstance(group, dict):
                continue
            field = f"design.groups[{index}].reagent_refs[]"
            for ref_id in _iter_ref_ids(group.get("reagent_refs")):
                yield Reference(rel, field, ref_id)

    vehicle = design.get("vehicle")
    if isinstance(vehicle, dict):
        entity_id = vehicle.get("entity_id")
        if isinstance(entity_id, str) and entity_id.strip():
            yield Reference(rel, "design.vehicle.entity_id", entity_id.strip())


def scan(root: Union[str, Path]) -> list[Reference]:
    """扫七个面，返回全部引用（按 ``path`` / ``field`` / ``id`` 排序，结果稳定）。"""
    base = Path(root)
    references: list[Reference] = []

    study = _load(base / STUDY_FILE)
    if study is not None:
        for ref_id in _iter_strings(study.get("reagents")):
            references.append(Reference(STUDY_FILE, "reagents[]", ref_id))

    exp_dir = base / EXPERIMENT_DIR
    if exp_dir.is_dir():
        for path in sorted(exp_dir.glob("*.toxj")):
            data = _load(path)
            if data is None:
                continue
            references.extend(
                _experiment_references(path.relative_to(base).as_posix(), data)
            )

    record_dir = base / RECORD_DIR
    if record_dir.is_dir():
        # ``records/.staging-*`` 是写入中的临时目录，不算项目里的引用。
        for record_path in sorted(record_dir.glob("*/record.json")):
            if record_path.parent.name.startswith("."):
                continue
            record = _load(record_path)
            if record is None:
                continue
            refs = record.get("refs")
            if not isinstance(refs, dict):
                continue
            rel = record_path.relative_to(base).as_posix()
            for ref_id in _iter_strings(refs.get("reagents")):
                references.append(Reference(rel, "refs.reagents[]", ref_id))

    reagent_dir = base / REAGENT_DIR
    if reagent_dir.is_dir():
        for path in sorted(reagent_dir.glob("*.json")):
            data = _load(path)
            if data is None:
                continue
            entity_id = data.get("entity_id")
            if isinstance(entity_id, str) and entity_id.strip():
                references.append(
                    Reference(
                        path.relative_to(base).as_posix(), "entity_id", entity_id.strip()
                    )
                )

    references.sort(key=lambda ref: (ref.path, ref.field, ref.id))
    return references


def references_to(root: Union[str, Path], ref_id: str) -> list[Reference]:
    """引用 ``ref_id`` 的清单（删除 / 改名动词的阻断依据；本轮只读，不阻断）。"""
    target = str(ref_id or "").strip()
    if not target:
        return []
    return [ref for ref in scan(root) if ref.id == target]


def reference_index(root: Union[str, Path]) -> dict[str, list[Reference]]:
    """``id → 引用清单`` 的索引（一次扫描看全项目）。"""
    index: dict[str, list[Reference]] = {}
    for ref in scan(root):
        index.setdefault(ref.id, []).append(ref)
    return index


__all__ = [
    "STUDY_FILE",
    "EXPERIMENT_DIR",
    "RECORD_DIR",
    "REAGENT_DIR",
    "Reference",
    "scan",
    "references_to",
    "reference_index",
]
