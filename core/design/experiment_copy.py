"""整条实验复制：源实验闭包 → ID 重映射 → 目标项目写入计划（b-978）。

本模块**只做纯数据变换**：不 import adapters、不碰 IO、不写盘（原则 1 判据④）。
读源闭包（实验 / 板 / 记录 / 分析）与把计划落盘由宿主（UI 服务端）负责；
zip 导入后续复用同一套 ``plan_copy`` / ``remap_*`` 函数，只是把「读项目目录」
换成「读包内清单」。

复制语义（用户已拍板）：

- 新实验用调用方给的新 ``exp_id`` / ``title``；
- 板 / 记录 / 分析**全部重新分配 ID**，并重写所有引用：
  实验的 ``plate_ids``、记录的 ``refs.plates`` / ``refs.records``、
  分析的 ``experiment`` / ``record_ids``；
- 只复制闭包内的对象，不把源项目的绝对路径写进目标项目；
- 源项目里缺失的依赖（悬空板 / 记录间引用）逐项记冲突，不静默丢。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Optional

#: 实验 / 板 ID 与 ``server.experiment_create`` / ``PLATE_ID_RE`` 同口径。
OBJECT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")

#: 分析 ID 与 ``adapters.analysis.storage._ID_RE`` 同口径（最长 64）。
ANALYSIS_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

#: 记录里按 ID 引用、需要重映射的字段（``refs.records`` 单独处理）。
REF_ID_FIELDS = ("plates", "reagents", "entities", "samples")

SEVERITY_BLOCKING = "blocking"
SEVERITY_WARNING = "warning"

_META_KEYS = (
    "experiment",
    "kind",
    "date",
    "operator",
    "purpose",
    "summary",
    "timepoint",
    "notes",
    "method",
    "instrument",
    "photos",
    "refs",
)
_RECORD_PAYLOAD_KEYS = ("variables", "formulas", "exclusions")


@dataclass
class CopyConflict:
    """一条逐项冲突 / 警告。``blocking`` 只用于无法安全写入的情况（如实验 ID 已存在）。"""

    kind: str
    id: str
    message: str
    severity: str = SEVERITY_WARNING

    @property
    def blocking(self) -> bool:
        return self.severity == SEVERITY_BLOCKING

    def to_dict(self) -> dict[str, str]:
        return {
            "kind": self.kind,
            "id": self.id,
            "message": self.message,
            "severity": self.severity,
        }


@dataclass
class CopySource:
    """源实验闭包（宿主读盘后的纯数据快照）。"""

    exp_id: str
    experiment: dict[str, Any]
    plates: list[dict[str, Any]] = field(default_factory=list)
    #: ``[{"record_id", "payload", "tables": [{name, rows}]}]``
    records: list[dict[str, Any]] = field(default_factory=list)
    #: 分析 manifest 列表（``analysis/<id>/manifest.json``）。
    analyses: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class CopyPlan:
    """可直接交给宿主落盘的复制计划。"""

    new_exp_id: str
    title: Optional[str]
    plate_ids: dict[str, str]
    record_ids: dict[str, str]
    analysis_ids: dict[str, str]
    experiment: dict[str, Any]
    plates: list[dict[str, Any]]
    records: list[dict[str, Any]]
    analyses: list[dict[str, Any]]
    #: 记录 ``refs.raw`` 指向的项目内相对路径（去重）；宿主负责一并复制。
    raw_files: list[str] = field(default_factory=list)
    #: 记录 ``photos`` 指向的项目内相对路径 + sha256（``[{path, sha256}]``，按 path 去重）；
    #: 宿主负责一并复制字节并在目标项目登记 AssetRef。
    photo_files: list[dict[str, str]] = field(default_factory=list)
    conflicts: list[CopyConflict] = field(default_factory=list)

    @property
    def blocking(self) -> list[CopyConflict]:
        return [item for item in self.conflicts if item.blocking]

    def summary(self) -> dict[str, Any]:
        return {
            "new_exp_id": self.new_exp_id,
            "title": self.title,
            "plate_ids": dict(self.plate_ids),
            "record_ids": dict(self.record_ids),
            "analysis_ids": dict(self.analysis_ids),
            "counts": {
                "plates": len(self.plates),
                "records": len(self.records),
                "analyses": len(self.analyses),
            },
            "raw_files": list(self.raw_files),
            "photo_files": [dict(item) for item in self.photo_files],
            "conflicts": [item.to_dict() for item in self.conflicts],
            "blocking": [item.to_dict() for item in self.blocking],
        }


def _unique(base: str, taken: set[str]) -> str:
    candidate = base
    index = 1
    while candidate in taken:
        index += 1
        candidate = f"{base}-{index}"
    taken.add(candidate)
    return candidate


def _string_ids(value: Any) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    return [str(item) for item in value if str(item).strip()]


def _experiment_reagent_ids(experiment: Mapping[str, Any]) -> list[str]:
    """实验层引用到的试剂 id：``reagents_used`` + 设计组 ``reagent_refs[].id``。"""
    ids: list[str] = []
    for reagent_id in _string_ids(experiment.get("reagents_used")):
        if reagent_id not in ids:
            ids.append(reagent_id)
    design = experiment.get("design")
    groups = design.get("groups") if isinstance(design, Mapping) else None
    for group in groups or []:
        if not isinstance(group, Mapping):
            continue
        for ref in group.get("reagent_refs") or []:
            reagent_id = str(ref.get("id") if isinstance(ref, Mapping) else ref or "").strip()
            if reagent_id and reagent_id not in ids:
                ids.append(reagent_id)
    return ids


def remap_experiment(
    experiment: Mapping[str, Any],
    new_exp_id: str,
    title: Optional[str],
    plate_map: Mapping[str, str],
) -> dict[str, Any]:
    """实验对象：改 ``exp_id`` / ``title``，把 ``plate_ids`` 换成新板 ID。"""
    out = dict(experiment)
    out["exp_id"] = new_exp_id
    if title is not None:
        out["title"] = title
    out["plate_ids"] = [
        plate_map[pid] for pid in _string_ids(experiment.get("plate_ids")) if pid in plate_map
    ]
    return out


def remap_plate(plate: Mapping[str, Any], new_plate_id: str) -> dict[str, Any]:
    """板对象：只换 ID（组 / 孔 / 注释原样保留）。"""
    out = dict(plate)
    out["id"] = new_plate_id
    return out


def remap_record_meta(
    payload: Mapping[str, Any],
    *,
    new_record_id: str,
    new_exp_id: str,
    plate_map: Mapping[str, str],
    record_map: Mapping[str, str],
    available_reagents: Iterable[str] = (),
    available_entities: Iterable[str] = (),
    conflicts: Optional[list[CopyConflict]] = None,
) -> dict[str, Any]:
    """记录过程信息：换 ``record_id`` / ``experiment``，重写 ``refs``。

    引用口径：

    - ``plates``：按 ``plate_map`` 换成新板 ID；源板不在闭包里 → 逐项警告并丢弃；
    - ``records``：按 ``record_map`` 换；闭包外引用 → 逐项警告并丢弃；
    - ``reagents`` / ``entities``：按 ID 保留（“按 ID 映射”）；目标项目里不存在
      的对象逐项警告，不硬失败（记录层本身就允许悬空引用）；
    - ``samples``：自由字符串，原样保留；
    - ``raw``：项目内相对路径，原样保留（宿主负责把源文件一并复制）。
    """
    refs = dict(payload.get("refs") or {})
    remapped: dict[str, Any] = {}
    issues = conflicts if conflicts is not None else []

    plates: list[str] = []
    for plate_id in _string_ids(refs.get("plates")):
        mapped = plate_map.get(plate_id)
        if mapped is None:
            issues.append(
                CopyConflict(
                    "plate",
                    plate_id,
                    f"记录 {new_record_id} 引用的板 {plate_id} 不在源实验闭包里，复制后该引用被移除",
                )
            )
            continue
        plates.append(mapped)
    remapped["plates"] = plates

    for key in ("reagents", "entities", "samples"):
        values = _string_ids(refs.get(key))
        if key == "reagents":
            known = {str(item) for item in available_reagents}
            for value in values:
                if value not in known:
                    issues.append(
                        CopyConflict(
                            "reagent",
                            value,
                            f"记录 {new_record_id} 引用的试剂 {value} 不在目标项目中，保留为悬空引用",
                        )
                    )
        elif key == "entities":
            known = {str(item) for item in available_entities}
            for value in values:
                if value not in known:
                    issues.append(
                        CopyConflict(
                            "entity",
                            value,
                            f"记录 {new_record_id} 引用的对象 {value} 不在目标项目中，保留为悬空引用",
                        )
                    )
        remapped[key] = values

    records: list[str] = []
    for record_id in _string_ids(refs.get("records")):
        mapped = record_map.get(record_id)
        if mapped is None:
            issues.append(
                CopyConflict(
                    "record",
                    record_id,
                    f"记录 {new_record_id} 引用的记录 {record_id} 不在源实验闭包里，复制后该引用被移除",
                )
            )
            continue
        records.append(mapped)
    if "records" in refs:
        remapped["records"] = records
    if "raw" in refs:
        remapped["raw"] = _string_ids(refs.get("raw"))

    meta: dict[str, Any] = {}
    for key in _META_KEYS:
        if key in payload:
            meta[key] = payload.get(key)
    meta["experiment"] = new_exp_id
    meta["refs"] = remapped
    return meta


def remap_analysis(
    manifest: Mapping[str, Any],
    *,
    new_analysis_id: str,
    new_exp_id: str,
    record_map: Mapping[str, str],
) -> dict[str, Any]:
    """分析 manifest：换 ID / 实验 / ``record_ids``；产物清单与哈希原样保留。"""
    out = dict(manifest)
    out["analysis_id"] = new_analysis_id
    out["experiment"] = new_exp_id
    out["record_ids"] = [
        record_map[rid] for rid in _string_ids(manifest.get("record_ids")) if rid in record_map
    ]
    return out


def plan_copy(
    source: CopySource,
    *,
    new_exp_id: str,
    title: Optional[str] = None,
    taken_experiments: Iterable[str] = (),
    taken_plates: Iterable[str] = (),
    taken_records: Iterable[str] = (),
    taken_analyses: Iterable[str] = (),
    available_reagents: Iterable[str] = (),
    available_entities: Iterable[str] = (),
) -> CopyPlan:
    """分配新 ID、重写引用，返回可落盘的 ``CopyPlan``（纯函数）。

    调用方（UI / 将来的 zip 导入）只需把源闭包读成 ``CopySource``，再把目标项目
    已有的 ID 集合传进来；干跑（预览冲突）与真正写入用的是**同一份计划**。
    """
    conflicts: list[CopyConflict] = []

    if not OBJECT_ID_RE.fullmatch(str(new_exp_id or "")):
        conflicts.append(
            CopyConflict(
                "experiment",
                str(new_exp_id or ""),
                f"非法实验编号：{new_exp_id!r}（只用字母、数字、下划线、点、连字符，且以字母或数字开头）",
                SEVERITY_BLOCKING,
            )
        )
    taken_exp = {str(item) for item in taken_experiments}
    if str(new_exp_id) in taken_exp:
        conflicts.append(
            CopyConflict(
                "experiment",
                str(new_exp_id),
                f"目标项目里已有实验 {new_exp_id}，请换一个编号",
                SEVERITY_BLOCKING,
            )
        )

    plate_taken = {str(item) for item in taken_plates}
    record_taken = {str(item) for item in taken_records}
    analysis_taken = {str(item) for item in taken_analyses}
    # 目标里已有同名对象不阻塞（本模块一律重新分配 ID），但要逐项告诉用户
    # 「这个名字被占了，本次用的是新 ID」。
    existing_plates = set(plate_taken)
    existing_records = set(record_taken)
    existing_analyses = set(analysis_taken)

    plate_map: dict[str, str] = {}
    for index, plate in enumerate(source.plates, start=1):
        source_id = str(plate.get("id") or "")
        if not source_id or source_id in plate_map:
            continue
        plate_map[source_id] = _unique(f"{new_exp_id}-PLATE-{index}", plate_taken)
    for source_id, new_id in plate_map.items():
        if source_id in existing_plates:
            conflicts.append(
                CopyConflict(
                    "plate",
                    source_id,
                    f"目标项目已有同名板 {source_id}；本次复制使用新 ID {new_id}",
                )
            )

    for plate_id in _string_ids(source.experiment.get("plate_ids")):
        if plate_id not in plate_map:
            conflicts.append(
                CopyConflict(
                    "plate",
                    plate_id,
                    f"实验 {source.exp_id} 引用的板 {plate_id} 不在源项目闭包里，复制后该引用被移除",
                )
            )

    record_map: dict[str, str] = {}
    for index, record in enumerate(source.records, start=1):
        source_id = str(record.get("record_id") or "")
        if not source_id or source_id in record_map:
            continue
        record_map[source_id] = _unique(f"{new_exp_id}-REC-{index}", record_taken)
    for source_id, new_id in record_map.items():
        if source_id in existing_records:
            conflicts.append(
                CopyConflict(
                    "record",
                    source_id,
                    f"目标项目已有同名记录 {source_id}；本次复制使用新 ID {new_id}",
                )
            )

    analysis_map: dict[str, str] = {}
    for index, manifest in enumerate(source.analyses, start=1):
        source_id = str(manifest.get("analysis_id") or "")
        if not source_id or source_id in analysis_map:
            continue
        analysis_map[source_id] = _unique(f"{new_exp_id}-AN-{index}", analysis_taken)
    for source_id, new_id in analysis_map.items():
        if source_id in existing_analyses:
            conflicts.append(
                CopyConflict(
                    "analysis",
                    source_id,
                    f"目标项目已有同名分析 {source_id}；本次复制使用新 ID {new_id}",
                )
            )

    experiment = remap_experiment(source.experiment, new_exp_id, title, plate_map)
    for reagent_id in _experiment_reagent_ids(source.experiment):
        if reagent_id not in {str(item) for item in available_reagents}:
            conflicts.append(
                CopyConflict(
                    "reagent",
                    reagent_id,
                    f"实验 {source.exp_id} 引用的试剂 {reagent_id} 不在目标项目中，保留为悬空引用",
                )
            )
    plates = [
        remap_plate(plate, plate_map[str(plate.get("id"))])
        for plate in source.plates
        if str(plate.get("id")) in plate_map
    ]

    records: list[dict[str, Any]] = []
    for record in source.records:
        source_id = str(record.get("record_id") or "")
        if source_id not in record_map:
            continue
        payload = record.get("payload") or {}
        meta = remap_record_meta(
            payload,
            new_record_id=record_map[source_id],
            new_exp_id=new_exp_id,
            plate_map=plate_map,
            record_map=record_map,
            available_reagents=available_reagents,
            available_entities=available_entities,
            conflicts=conflicts,
        )
        entry = {
            "source_record_id": source_id,
            "record_id": record_map[source_id],
            "meta": meta,
            "tables": [
                {"name": item.get("name"), "rows": list(item.get("rows") or [])}
                for item in (record.get("tables") or [])
            ]
            or [{"name": None, "rows": []}],
        }
        for key in _RECORD_PAYLOAD_KEYS:
            if payload.get(key) is not None:
                entry[key] = payload.get(key)
        records.append(entry)

    analyses: list[dict[str, Any]] = []
    for manifest in source.analyses:
        source_id = str(manifest.get("analysis_id") or "")
        if source_id not in analysis_map:
            continue
        remapped = remap_analysis(
            manifest,
            new_analysis_id=analysis_map[source_id],
            new_exp_id=new_exp_id,
            record_map=record_map,
        )
        dropped = [
            rid
            for rid in _string_ids(manifest.get("record_ids"))
            if rid not in record_map
        ]
        if dropped:
            conflicts.append(
                CopyConflict(
                    "analysis",
                    source_id,
                    f"分析 {source_id} 引用的记录 {', '.join(dropped)} 不在源实验闭包里，复制后该引用被移除",
                )
            )
        if not remapped["record_ids"]:
            conflicts.append(
                CopyConflict(
                    "analysis",
                    source_id,
                    f"分析 {source_id} 的所有输入记录都不在闭包里，跳过该分析",
                )
            )
            continue
        analyses.append(
            {
                "source_analysis_id": source_id,
                "manifest": remapped,
            }
        )

    raw_files: list[str] = []
    for record in source.records:
        payload = record.get("payload") or {}
        for relative in _string_ids((payload.get("refs") or {}).get("raw")):
            if relative not in raw_files:
                raw_files.append(relative)

    # 记录照片（``photos: [{path, sha256}]``）：按 path 去重收集，宿主与 ``raw_files``
    # 一样负责复制字节；与 raw 不同的是照片还要在目标项目登记 AssetRef（记录照片预览）。
    photo_files: list[dict[str, str]] = []
    seen_photos: set[str] = set()
    for record in source.records:
        payload = record.get("payload") or {}
        for item in payload.get("photos") or []:
            if not isinstance(item, Mapping):
                continue
            relative = str(item.get("path") or "").strip()
            if not relative or relative in seen_photos:
                continue
            seen_photos.add(relative)
            photo_files.append({"path": relative, "sha256": str(item.get("sha256") or "")})

    return CopyPlan(
        new_exp_id=str(new_exp_id),
        title=title,
        plate_ids=plate_map,
        record_ids=record_map,
        analysis_ids=analysis_map,
        experiment=experiment,
        plates=plates,
        records=records,
        analyses=analyses,
        raw_files=raw_files,
        photo_files=photo_files,
        conflicts=conflicts,
    )


__all__ = [
    "ANALYSIS_ID_RE",
    "CopyConflict",
    "CopyPlan",
    "CopySource",
    "OBJECT_ID_RE",
    "REF_ID_FIELDS",
    "SEVERITY_BLOCKING",
    "SEVERITY_WARNING",
    "plan_copy",
    "remap_analysis",
    "remap_experiment",
    "remap_plate",
    "remap_record_meta",
]
