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

import copy
import hashlib
import json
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
    "date_end",
    "operator",
    "purpose",
    "summary",
    "timepoint",
    "notes",
    "method",
    "instrument",
    "photos",
    "refs",
    # b-1535：记录页新增字段（标题 / 四部分富文本正文 / LC50 参数）在复制与项目包导入时一并保留。
    "title",
    "objective_text",
    "materials_text",
    "results_text",
    "analysis_text",
    "lc50",
    # b-1554：抗氧化酶活性对象（含 imports[]）一并保留；protein_record_id 按 record_map 重映射。
    "antioxidant",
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
    #: 源项目 library 里被实验 / 记录引用的试剂与化合物 JSON（纯数据快照）。
    reagents: list[dict[str, Any]] = field(default_factory=list)
    compounds: list[dict[str, Any]] = field(default_factory=list)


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
    #: 复制到目标项目 library 的试剂 / 化合物 JSON（仅新增或重命名后的条目）。
    reagents: list[dict[str, Any]] = field(default_factory=list)
    compounds: list[dict[str, Any]] = field(default_factory=list)
    #: 源 id → 目标 id（复用 / 新 ID 重映射）。
    reagent_ids: dict[str, str] = field(default_factory=dict)
    compound_ids: dict[str, str] = field(default_factory=dict)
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
                "reagents": len(self.reagents),
                "compounds": len(self.compounds),
            },
            "reagent_ids": dict(self.reagent_ids),
            "compound_ids": dict(self.compound_ids),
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


def referenced_reagent_ids(
    experiment: Mapping[str, Any],
    records: Iterable[Mapping[str, Any]] = (),
) -> list[str]:
    """实验 + 记录引用到的试剂 id（按首次出现顺序去重）。

    扫描面：``experiment.reagents_used``、``design.reagent_refs[]``（含快照里的
    ``parent_id``）、``design.groups[].reagent_refs[]``（含 ``parent_id``）与每条
    记录 ``refs.reagents``。``records`` 既接受 ``{payload, ...}`` 闭包项，也接受
    裸 payload。
    """
    ids: list[str] = []

    def add(value: Any) -> None:
        text = str(value or "").strip()
        if text and text not in ids:
            ids.append(text)

    if isinstance(experiment, Mapping):
        for reagent_id in _string_ids(experiment.get("reagents_used")):
            add(reagent_id)
        design = experiment.get("design")
        if isinstance(design, Mapping):
            for ref in design.get("reagent_refs") or []:
                if isinstance(ref, Mapping):
                    add(ref.get("id"))
                    add(ref.get("parent_id"))
                else:
                    add(ref)
            for group in design.get("groups") or []:
                if not isinstance(group, Mapping):
                    continue
                for ref in group.get("reagent_refs") or []:
                    if isinstance(ref, Mapping):
                        add(ref.get("id"))
                        add(ref.get("parent_id"))
                    else:
                        add(ref)
    for record in records or []:
        payload = (
            record.get("payload")
            if isinstance(record, Mapping) and record.get("payload") is not None
            else record
        )
        if not isinstance(payload, Mapping):
            continue
        refs = payload.get("refs")
        if isinstance(refs, Mapping):
            for reagent_id in _string_ids(refs.get("reagents")):
                add(reagent_id)
    return ids


def referenced_compound_ids(
    experiment: Mapping[str, Any],
    records: Iterable[Mapping[str, Any]] = (),
    reagents: Iterable[Mapping[str, Any]] = (),
) -> list[str]:
    """实验 / 记录 / 试剂引用到的化合物 id（按首次出现顺序去重）。

    来源：``design.vehicle.entity_id``、顶层 ``compound.entity_id``、各试剂条目
    ``entity_id`` 与记录 ``refs.entities``。
    """
    ids: list[str] = []

    def add(value: Any) -> None:
        text = str(value or "").strip()
        if text and text not in ids:
            ids.append(text)

    if isinstance(experiment, Mapping):
        design = experiment.get("design")
        if isinstance(design, Mapping):
            vehicle = design.get("vehicle")
            if isinstance(vehicle, Mapping):
                add(vehicle.get("entity_id"))
        compound = experiment.get("compound")
        if isinstance(compound, Mapping):
            add(compound.get("entity_id"))
        solvent = experiment.get("solvent")
        if isinstance(solvent, Mapping):
            add(solvent.get("entity_id"))
    for reagent in reagents or []:
        if isinstance(reagent, Mapping):
            add(reagent.get("entity_id"))
    for record in records or []:
        payload = (
            record.get("payload")
            if isinstance(record, Mapping) and record.get("payload") is not None
            else record
        )
        if not isinstance(payload, Mapping):
            continue
        refs = payload.get("refs")
        if isinstance(refs, Mapping):
            for compound_id in _string_ids(refs.get("entities")):
                add(compound_id)
    return ids


def remap_experiment(
    experiment: Mapping[str, Any],
    new_exp_id: str,
    title: Optional[str],
    plate_map: Mapping[str, str],
    *,
    reagent_map: Optional[Mapping[str, str]] = None,
    compound_map: Optional[Mapping[str, str]] = None,
) -> dict[str, Any]:
    """实验对象：改 ``exp_id`` / ``title``，重写板与试剂 / 化合物引用。"""
    reagent_ids = dict(reagent_map or {})
    compound_ids = dict(compound_map or {})
    out = copy.deepcopy(dict(experiment))
    out["exp_id"] = new_exp_id
    if title is not None:
        out["title"] = title
    out["plate_ids"] = [
        plate_map[pid] for pid in _string_ids(experiment.get("plate_ids")) if pid in plate_map
    ]
    if reagent_ids and isinstance(out.get("reagents_used"), (list, tuple)):
        out["reagents_used"] = [
            reagent_ids.get(str(item), str(item))
            for item in _string_ids(out.get("reagents_used"))
        ]
    if compound_ids:
        compound = out.get("compound")
        if isinstance(compound, dict) and compound.get("entity_id") is not None:
            compound["entity_id"] = compound_ids.get(
                str(compound["entity_id"]), compound["entity_id"]
            )
        solvent = out.get("solvent")
        if isinstance(solvent, dict) and solvent.get("entity_id") is not None:
            solvent["entity_id"] = compound_ids.get(
                str(solvent["entity_id"]), solvent["entity_id"]
            )
    design = out.get("design")
    if isinstance(design, dict) and (reagent_ids or compound_ids):
        def remap_refs(refs: Any) -> list[Any]:
            mapped: list[Any] = []
            for ref in refs or []:
                if isinstance(ref, Mapping):
                    item = copy.deepcopy(dict(ref))
                    if item.get("id") is not None:
                        item["id"] = reagent_ids.get(str(item["id"]), item["id"])
                    if item.get("parent_id") is not None:
                        item["parent_id"] = reagent_ids.get(
                            str(item["parent_id"]), item["parent_id"]
                        )
                    mapped.append(item)
                else:
                    text = str(ref)
                    mapped.append(reagent_ids.get(text, text))
            return mapped

        if isinstance(design.get("reagent_refs"), list):
            design["reagent_refs"] = remap_refs(design.get("reagent_refs"))
        groups = design.get("groups")
        if isinstance(groups, list):
            for group in groups:
                if isinstance(group, dict) and isinstance(group.get("reagent_refs"), list):
                    group["reagent_refs"] = remap_refs(group.get("reagent_refs"))
        vehicle = design.get("vehicle")
        if isinstance(vehicle, dict) and vehicle.get("entity_id") is not None:
            vehicle["entity_id"] = compound_ids.get(
                str(vehicle["entity_id"]), vehicle["entity_id"]
            )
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
    reagent_map: Optional[Mapping[str, str]] = None,
    compound_map: Optional[Mapping[str, str]] = None,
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

    reagent_ids = dict(reagent_map or {})
    compound_ids = dict(compound_map or {})
    for key in ("reagents", "entities", "samples"):
        values = _string_ids(refs.get(key))
        if key == "reagents":
            values = [reagent_ids.get(value, value) for value in values]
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
            values = [compound_ids.get(value, value) for value in values]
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

    # b-1554 / b-1557：antioxidant 深拷贝并按映射重写嵌套引用：
    # imports[].plate 按 plate_map（未知 id 保持原值）；顶层与 imports[].protein_record_id
    # 按 record_map（未知 / 缺省回退原值）。
    if isinstance(meta.get("antioxidant"), Mapping):
        antioxidant = copy.deepcopy(dict(meta["antioxidant"]))

        def _remap_plate(value: Any) -> Any:
            if not isinstance(value, str) or not value:
                return value
            return plate_map.get(value, value)

        def _remap_protein(value: Any) -> Any:
            if not isinstance(value, str) or not value.strip():
                return value
            return record_map.get(value.strip(), value)

        if "protein_record_id" in antioxidant:
            antioxidant["protein_record_id"] = _remap_protein(
                antioxidant.get("protein_record_id")
            )
        imports = antioxidant.get("imports")
        if isinstance(imports, list):
            for item in imports:
                if isinstance(item, dict):
                    if "plate" in item:
                        item["plate"] = _remap_plate(item.get("plate"))
                    if "protein_record_id" in item:
                        item["protein_record_id"] = _remap_protein(
                            item.get("protein_record_id")
                        )
        meta["antioxidant"] = antioxidant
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


def _unique_compound_id(
    old_id: str, payload: Mapping[str, Any], taken: set[str]
) -> str:
    """为重名不同内容的化合物生成确定的 ``cmp-<8hex>`` 新 ID。"""
    seed = old_id + json.dumps(dict(payload), ensure_ascii=False, sort_keys=True)
    for index in range(1000):
        digest = hashlib.sha256(f"{seed}:{index}".encode("utf-8")).hexdigest()[:8]
        candidate = f"cmp-{digest}"
        if candidate not in taken:
            return candidate
    raise RuntimeError(f"无法为化合物 {old_id} 分配新 ID")


def _library_plans(
    source: CopySource,
    conflicts: list[CopyConflict],
    *,
    new_exp_id: str,
    available_reagents: Iterable[str],
    available_entities: Iterable[str],
    existing_reagents: Optional[Mapping[str, Mapping[str, Any]]],
    existing_compounds: Optional[Mapping[str, Mapping[str, Any]]],
    reagent_id_map: Optional[Mapping[str, str]] = None,
    compound_id_map: Optional[Mapping[str, str]] = None,
) -> tuple[
    list[dict[str, Any]],
    list[dict[str, Any]],
    dict[str, str],
    dict[str, str],
]:
    """收集源闭包引用的试剂 / 化合物，决定复用或重映射并生成待写入条目。"""
    existing_reagent_map = {
        str(key): dict(value)
        for key, value in (existing_reagents or {}).items()
        if isinstance(value, Mapping)
    }
    existing_compound_map = {
        str(key): dict(value)
        for key, value in (existing_compounds or {}).items()
        if isinstance(value, Mapping)
    }
    source_reagents: dict[str, dict[str, Any]] = {}
    for item in source.reagents:
        if isinstance(item, Mapping) and item.get("id"):
            source_reagents.setdefault(str(item["id"]), copy.deepcopy(dict(item)))
    source_compounds: dict[str, dict[str, Any]] = {}
    for item in source.compounds:
        if isinstance(item, Mapping) and item.get("id"):
            source_compounds.setdefault(str(item["id"]), copy.deepcopy(dict(item)))
    preset_reagent_map = {
        str(key): str(value)
        for key, value in (reagent_id_map or {}).items()
        if str(key) and str(value)
    }
    preset_compound_map = {
        str(key): str(value)
        for key, value in (compound_id_map or {}).items()
        if str(key) and str(value)
    }

    taken_reagents = {str(item) for item in available_reagents} | set(existing_reagent_map)
    taken_compounds = {str(item) for item in available_entities} | set(existing_compound_map)

    record_payloads = [
        record.get("payload") or {}
        for record in source.records
    ]
    reagent_refs = referenced_reagent_ids(source.experiment, record_payloads)
    # 快照里的 parent_id 也必须在闭包内（母液 → 工作液链）。
    index = 0
    while index < len(reagent_refs):
        parent = source_reagents.get(reagent_refs[index], {}).get("parent_id")
        parent_text = str(parent or "").strip()
        if parent_text and parent_text not in reagent_refs:
            reagent_refs.append(parent_text)
        index += 1
    source_reagent_dicts = [
        source_reagents[rid] for rid in reagent_refs if rid in source_reagents
    ]
    compound_refs = referenced_compound_ids(
        source.experiment, record_payloads, source_reagent_dicts
    )

    compound_map: dict[str, str] = {}
    compounds_out: list[dict[str, Any]] = []
    for compound_id in compound_refs:
        if compound_id in preset_compound_map:
            compound_map[compound_id] = preset_compound_map[compound_id]
            continue
        payload = source_compounds.get(compound_id)
        if payload is None:
            if compound_id in taken_compounds:
                compound_map[compound_id] = compound_id
            else:
                conflicts.append(
                    CopyConflict(
                        "compound",
                        compound_id,
                        f"实验 / 记录引用的化合物 {compound_id} 不在源项目库也不在目标项目中，保留为悬空引用",
                    )
                )
            continue
        if compound_id in taken_compounds:
            existing = existing_compound_map.get(compound_id)
            if existing is not None and existing != payload:
                new_id = _unique_compound_id(compound_id, payload, taken_compounds)
                taken_compounds.add(new_id)
                cloned = copy.deepcopy(payload)
                cloned["id"] = new_id
                compounds_out.append(cloned)
                compound_map[compound_id] = new_id
                conflicts.append(
                    CopyConflict(
                        "compound",
                        compound_id,
                        f"目标项目已有同名但内容不同的化合物 {compound_id}；复制使用新 ID {new_id}",
                    )
                )
            else:
                compound_map[compound_id] = compound_id
        else:
            cloned = copy.deepcopy(payload)
            cloned["id"] = compound_id
            compounds_out.append(cloned)
            compound_map[compound_id] = compound_id
            taken_compounds.add(compound_id)

    reagent_map: dict[str, str] = {}
    reagents_out: list[dict[str, Any]] = []
    planned_reagents: list[tuple[str, dict[str, Any]]] = []
    for reagent_id in reagent_refs:
        if reagent_id in preset_reagent_map:
            reagent_map[reagent_id] = preset_reagent_map[reagent_id]
            continue
        payload = source_reagents.get(reagent_id)
        if payload is None:
            if reagent_id in taken_reagents:
                reagent_map[reagent_id] = reagent_id
            else:
                conflicts.append(
                    CopyConflict(
                        "reagent",
                        reagent_id,
                        f"实验 / 记录引用的试剂 {reagent_id} 不在源项目库也不在目标项目中，保留为悬空引用",
                    )
                )
            continue
        if reagent_id in taken_reagents:
            existing = existing_reagent_map.get(reagent_id)
            if existing is not None and existing != payload:
                new_id = _unique(f"{new_exp_id}-{reagent_id}", taken_reagents)
                cloned = copy.deepcopy(payload)
                cloned["id"] = new_id
                reagents_out.append(cloned)
                planned_reagents.append((reagent_id, cloned))
                reagent_map[reagent_id] = new_id
                conflicts.append(
                    CopyConflict(
                        "reagent",
                        reagent_id,
                        f"目标项目已有同名但内容不同的试剂 {reagent_id}；复制使用新 ID {new_id}",
                    )
                )
            else:
                reagent_map[reagent_id] = reagent_id
        else:
            cloned = copy.deepcopy(payload)
            cloned["id"] = reagent_id
            reagents_out.append(cloned)
            planned_reagents.append((reagent_id, cloned))
            reagent_map[reagent_id] = reagent_id
            taken_reagents.add(reagent_id)

    for _old_id, item in planned_reagents:
        if item.get("parent_id") is not None:
            item["parent_id"] = reagent_map.get(
                str(item["parent_id"]), item["parent_id"]
            )
        if item.get("entity_id") is not None:
            item["entity_id"] = compound_map.get(
                str(item["entity_id"]), item["entity_id"]
            )
    return compounds_out, reagents_out, compound_map, reagent_map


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
    existing_reagents: Optional[Mapping[str, Mapping[str, Any]]] = None,
    existing_compounds: Optional[Mapping[str, Mapping[str, Any]]] = None,
    reagent_id_map: Optional[Mapping[str, str]] = None,
    compound_id_map: Optional[Mapping[str, str]] = None,
) -> CopyPlan:
    """分配新 ID、重写引用，返回可落盘的 ``CopyPlan``（纯函数）。

    调用方（UI / 将来的 zip 导入）只需把源闭包读成 ``CopySource``，再把目标项目
    已有的 ID 集合传进来；干跑（预览冲突）与真正写入用的是**同一份计划**。
    源闭包里的 ``reagents`` / ``compounds`` 随实验携带：目标已有同 id 同内容则复用，
    同 id 不同内容则分配新 ID 并重写所有引用（实验设计 / 记录 / 试剂 entity_id）。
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

    compounds_out, reagents_out, compound_map, reagent_map = _library_plans(
        source,
        conflicts,
        new_exp_id=str(new_exp_id),
        available_reagents=available_reagents,
        available_entities=available_entities,
        existing_reagents=existing_reagents,
        existing_compounds=existing_compounds,
        reagent_id_map=reagent_id_map,
        compound_id_map=compound_id_map,
    )
    experiment = remap_experiment(
        source.experiment,
        new_exp_id,
        title,
        plate_map,
        reagent_map=reagent_map,
        compound_map=compound_map,
    )
    known_reagents = (
        {str(item) for item in available_reagents}
        | set((existing_reagents or {}).keys())
        | set(reagent_map.values())
    )
    known_entities = (
        {str(item) for item in available_entities}
        | set((existing_compounds or {}).keys())
        | set(compound_map.values())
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
            available_reagents=known_reagents,
            available_entities=known_entities,
            reagent_map=reagent_map,
            compound_map=compound_map,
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
        reagents=reagents_out,
        compounds=compounds_out,
        reagent_ids=reagent_map,
        compound_ids=compound_map,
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
    "referenced_compound_ids",
    "referenced_reagent_ids",
    "remap_analysis",
    "remap_experiment",
    "remap_plate",
    "remap_record_meta",
]
