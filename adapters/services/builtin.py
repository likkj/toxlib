"""内置服务 provider（b-1092 · 插件化批次 3）。

实现 ``core.design.services`` 的首批四个契约（``design.read`` / ``reagent.library`` /
``compound.library`` / ``record.query``），数据形状与既有 server / 前端消费完全兼容：

- 读盘仍走现有的 ``ProjectStore`` / ``ExperimentRecordChannel`` / 试剂化合物仓储
  （core 的 port，不另造一套存储）；
- 本模块只在 adapters 层做投影，不把实现塞进 core（原则 1）；
- 导入时以 ``source='builtin'`` 注册；插件在 ``plugin.py`` 里调用
  ``core.design.services.register_service``（manager 已设置来源上下文）。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping, Optional

import adapters.storage.dir_manifest  # noqa: F401  导入即注册默认 port 实现
from adapters.reagent_view import reagent_view
from adapters.storage.dir_manifest.paths import resolve_inside
from adapters.storage.dir_manifest.schema import check_major
from core.design import references as reference_scan
from core.design.entity import get_compound_repository, get_reagent_repository
from core.design.objects import Experiment
from core.design.ports import get_project_store
from core.design.record_channels import get_record_channel
from core.design.services import (
    COMPOUND_LIBRARY,
    DESIGN_READ,
    RECORD_QUERY,
    REAGENT_LIBRARY,
    SERVICE_API_VERSION,
    ServiceDataError,
    get_service,
    register_service,
)

PROJECT_FILE = "study.toxproj"
_RECORD_CHANNEL_KEY = "experiment_records"
_DIFF_FIELDS = ("target_conc", "target_unit", "solvent", "batch")


# --------------------------------------------------------------------------- #
# 公共小工具
# --------------------------------------------------------------------------- #
def _root(project_root: Any) -> Path:
    if project_root is None or str(project_root).strip() == "":
        raise ServiceDataError("E_USAGE", "缺少项目根（project_root）")
    root = Path(project_root).expanduser().resolve()
    if not (root / PROJECT_FILE).is_file():
        raise ServiceDataError(
            "E_PROJECT_NOT_FOUND", f"未在 {root} 找到 {PROJECT_FILE}"
        )
    return root


def _shared_library() -> Optional[Path]:
    try:
        from adapters.ui import settings as settings_store

        return settings_store.shared_library_path()
    except Exception:  # 设置文件坏了 / 未配置共享库：按未配置处理
        return None


def _reagent_repository(root: Path):
    return get_reagent_repository(root, shared_root=_shared_library())


def _compound_repository(root: Path):
    return get_compound_repository(root, shared_root=_shared_library())


def _find_experiment(root: Path, exp_id: str) -> Experiment:
    try:
        store = get_project_store(root)
        project = store.load()
    except Exception as exc:  # noqa: BLE001 - 存储异常统一翻译成服务层稳定错误
        raise ServiceDataError(
            "E_PROJECT_NOT_FOUND", f"项目读取失败：{exc}"
        ) from None
    entry = next(
        (item for item in project.study.experiments if item.exp_id == exp_id), None
    )
    if entry is None:
        raise ServiceDataError("E_EXP_NOT_FOUND", f"实验不存在：{exp_id}")
    try:
        path = resolve_inside(root, entry.file)
    except Exception as exc:  # noqa: BLE001
        raise ServiceDataError("E_EXP_NOT_FOUND", f"实验文件路径非法：{entry.file}") from None
    if not path.is_file():
        raise ServiceDataError("E_EXP_NOT_FOUND", f"实验文件不存在：{entry.file}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise ServiceDataError(
            "E_EXP_NOT_FOUND", f"实验文件读取失败（{entry.file}）：{exc}"
        ) from None
    try:
        check_major(data, entry.file)
    except Exception as exc:  # noqa: BLE001
        raise ServiceDataError("E_SCHEMA_MAJOR", str(exc)) from None
    return Experiment.from_dict(data)


def _groups_of(source: Any) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """从快照 dict / Design / Experiment 对象里取出 ``(groups, replicates)``。"""
    if source is None:
        return [], {"biological": None, "technical": None}
    if isinstance(source, Mapping):
        if "design" in source and "groups" not in source:
            design = source.get("design")
            return _groups_of(design)
        groups = source.get("groups")
        if isinstance(groups, list):
            normalized = [item for item in groups if isinstance(item, Mapping)]
        else:
            normalized = []
        replicates = source.get("replicates")
        if isinstance(replicates, Mapping):
            reps = {
                "biological": replicates.get("biological"),
                "technical": replicates.get("technical"),
            }
        else:
            reps = {"biological": None, "technical": None}
        return [dict(item) for item in normalized], reps
    to_dict = getattr(source, "to_dict", None)
    if callable(to_dict):
        try:
            return _groups_of(to_dict())
        except Exception:  # noqa: BLE001
            return [], {"biological": None, "technical": None}
    return [], {"biological": None, "technical": None}


# --------------------------------------------------------------------------- #
# design.read
# --------------------------------------------------------------------------- #
class BuiltinDesignReadService:
    """``design.read`` 内置 provider：从 ``Experiment.design`` 投影只读快照。"""

    key = DESIGN_READ
    api_version = SERVICE_API_VERSION

    def snapshot_from_experiment(self, experiment: Any) -> dict[str, Any]:
        design_obj = getattr(experiment, "design", None)
        design_dict = design_obj.to_dict() if design_obj is not None else None
        if isinstance(design_dict, dict):
            raw_groups = design_dict.get("groups")
            groups = (
                [dict(item) for item in raw_groups if isinstance(item, Mapping)]
                if isinstance(raw_groups, list)
                else []
            )
            replicates_obj = design_dict.get("replicates")
            if isinstance(replicates_obj, Mapping):
                replicates = {
                    "biological": replicates_obj.get("biological"),
                    "technical": replicates_obj.get("technical"),
                }
            else:
                replicates = {"biological": None, "technical": None}
        else:
            groups = []
            replicates = {"biological": None, "technical": None}
        return {
            "api_version": self.api_version,
            "exp_id": getattr(experiment, "exp_id", None),
            "purpose": getattr(experiment, "purpose", None)
            or getattr(experiment, "type", None),
            "assays": list(getattr(experiment, "assays", []) or []),
            "groups": groups,
            "replicates": replicates,
            "design": design_dict,
        }

    def get_design(self, project_root: Any, exp_id: str) -> dict[str, Any]:
        root = _root(project_root)
        experiment = _find_experiment(root, str(exp_id))
        return self.snapshot_from_experiment(experiment)

    def group_infos(self, source: Any) -> Optional[tuple[dict[str, Any], ...]]:
        groups, replicates = _groups_of(source)
        if not groups:
            return None
        raw_bio = replicates.get("biological")
        try:
            units_per_group = int(raw_bio or 1)
        except (TypeError, ValueError):
            units_per_group = 1
        return tuple(
            {
                "id": str(group.get("id") or ""),
                "role": str(group.get("role") or "test"),
                "n": units_per_group,
            }
            for group in groups
        )

    def group_display_name(self, group: Any) -> str:
        if isinstance(group, Mapping):
            group_id = str(group.get("id") or "").strip()
            label = str(group.get("label") or "").strip()
        else:
            group_id = str(getattr(group, "id", "") or "").strip()
            label = str(getattr(group, "label", "") or "").strip()
        if not group_id:
            return label
        if not label or label == group_id:
            return group_id
        return f"{group_id} {label}"

    def group_displays(self, source: Any) -> dict[str, str]:
        groups, _replicates = _groups_of(source)
        displays: dict[str, str] = {}
        for group in groups:
            group_id = str(group.get("id") or "").strip()
            if group_id:
                displays[group_id] = self.group_display_name(group)
        return displays


# --------------------------------------------------------------------------- #
# reagent.library
# --------------------------------------------------------------------------- #
def _js_string(value: Any) -> str:
    """与前端 ``String(value)`` / ``refValueText`` 对齐的展示文本。"""
    if value is None:
        return "—"
    if isinstance(value, str):
        return value if value != "" else "—"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        if isinstance(value, float) and value.is_integer():
            return str(int(value))
        return str(value)
    return str(value)


def _ref_value_text(value: Any) -> str:
    if value is None or value == "":
        return "—"
    if isinstance(value, Mapping):
        name = value.get("name")
        if name is None or name == "":
            return "—"
        return _js_string(name)
    return _js_string(value)


def _snapshot_from_item(item: Any) -> Optional[dict[str, Any]]:
    """与前端 ``reagentRefSnapshot`` 逐字段一致的引用快照。"""
    if not item or not isinstance(item, Mapping):
        return None
    solvent = item.get("solvent")
    if isinstance(solvent, Mapping):
        solvent_snapshot: Any = {
            "name": solvent.get("name") if "name" in solvent else None
        }
        if "concentration" in solvent:
            solvent_snapshot["concentration"] = solvent.get("concentration")
        if "unit" in solvent:
            solvent_snapshot["unit"] = solvent.get("unit")
    else:
        solvent_snapshot = solvent
    return {
        "id": item.get("id"),
        "name": item.get("name") or item.get("id"),
        "target_conc": item.get("target_conc"),
        "target_unit": item.get("target_unit"),
        "solvent": solvent_snapshot,
        "batch": item.get("batch"),
    }


class BuiltinReagentLibraryService:
    """``reagent.library`` 内置 provider：分层试剂库只读 + 引用快照 / 差异。"""

    key = REAGENT_LIBRARY
    api_version = SERVICE_API_VERSION

    def _entity_name(self, root: Path, entity_id: Optional[str]) -> Optional[str]:
        if not entity_id:
            return None
        # 模块间通信走服务：化合物显示名经 compound.library，而不是直接摸仓储。
        try:
            compound_service = get_service(COMPOUND_LIBRARY)
            return compound_service.display_name(root, entity_id)
        except Exception:  # noqa: BLE001 - 名称解析失败不拖垮试剂列表
            return None

    def _row(self, root: Path, reagent: Any, source: str) -> dict[str, Any]:
        item = reagent_view(
            reagent,
            source,
            self._entity_name(root, reagent.entity_id),
        )
        # b-693：修订记录随列表下发，详情弹窗不用再单独请求。
        item["revisions"] = list(reagent.extras.get("revisions") or [])
        # b-867：从溶液配制产物导入的条目带来源记录 id，详情可追溯。
        item["source_record_id"] = reagent.extras.get("source_record_id")
        return item

    def list(
        self, project_root: Any, q: str = "", *, project_only: bool = False
    ) -> list[dict[str, Any]]:
        root = _root(project_root)
        repository = _reagent_repository(root)
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        for reagent in repository.list(project_only=project_only):
            source = repository.layer_of(reagent.id) or "project"
            items.append(self._row(root, reagent, source))
            seen.add(reagent.id)
        try:
            study = get_project_store(root).load().study
            refs = list(study.reagents or [])
        except Exception:  # noqa: BLE001 - 读不到 study 时只展示库内条目
            refs = []
        for ref in refs:
            ref = str(ref)
            if ref in seen:
                continue
            reagent = repository.get(ref)
            if reagent is not None:
                items.append(
                    self._row(root, reagent, repository.layer_of(ref) or "project")
                )
            else:
                # 旧数据把显示名称当引用；没有对应文件时按只读行展示，不伪造字段。
                items.append(
                    {
                        "id": ref,
                        "name": ref,
                        "reagent_type": None,
                        "target_conc": None,
                        "target_unit": None,
                        "solvent": {},
                        "volume_ml": None,
                        "batch": None,
                        "prepared_on": None,
                        "expires_on": None,
                        "entity_id": None,
                        "entity_name": None,
                        "notes": None,
                        "revisions": [],
                        "source": "legacy",
                    }
                )
            seen.add(ref)
        if q:
            needle = str(q)
            items = [
                item for item in items if needle in json.dumps(item, ensure_ascii=False)
            ]
        return items

    def get(self, project_root: Any, reagent_id: str) -> Optional[dict[str, Any]]:
        target = str(reagent_id or "").strip()
        if not target:
            return None
        for item in self.list(project_root):
            if str(item.get("id")) == target:
                return item
        return None

    def snapshot_from_item(self, item: Any) -> Optional[dict[str, Any]]:
        return _snapshot_from_item(item)

    def snapshot(
        self, project_root: Any, reagent_id: str
    ) -> Optional[dict[str, Any]]:
        row = self.get(project_root, reagent_id)
        return _snapshot_from_item(row) if row is not None else None

    def diff(self, snapshot: Any, current: Any) -> list[dict[str, Any]]:
        if not snapshot or not current:
            return []
        rows: list[dict[str, Any]] = []
        for field in _DIFF_FIELDS:
            before = _ref_value_text(
                snapshot.get(field) if isinstance(snapshot, Mapping) else None
            )
            after = _ref_value_text(
                current.get(field) if isinstance(current, Mapping) else None
            )
            if before != after:
                rows.append({"field": field, "before": before, "after": after})
        return rows

    def scan_references(
        self, project_root: Any, ref_id: Optional[str] = None
    ) -> list[dict[str, Any]]:
        root = _root(project_root)
        if ref_id:
            found = reference_scan.references_to(root, str(ref_id))
        else:
            found = reference_scan.scan(root)
        return [
            {"path": item.path, "field": item.field, "id": item.id}
            for item in found
        ]

    def stored_dicts(self, project_root: Any) -> dict[str, dict[str, Any]]:
        root = _root(project_root)
        repository = _reagent_repository(root)
        return {item.id: item.to_dict() for item in repository.list()}

    def get_stored(
        self, project_root: Any, reagent_id: str
    ) -> Optional[dict[str, Any]]:
        root = _root(project_root)
        reagent = _reagent_repository(root).get(str(reagent_id))
        return reagent.to_dict() if reagent is not None else None


# --------------------------------------------------------------------------- #
# compound.library
# --------------------------------------------------------------------------- #
def _compound_row(compound: Any, source: str) -> dict[str, Any]:
    inchikey = (compound.pubchem or {}).get("inchikey")
    return {
        "id": compound.id,
        "name": compound.name,
        "iupac_name": compound.iupac_name,
        "cas": compound.cas,
        "formula": compound.formula,
        "mw": compound.mw,
        "inchikey": inchikey,
        "pubchem": compound.pubchem or {},
        "properties": compound.properties or {},
        "provenance": compound.provenance or {},
        "archived": bool(compound.archived),
        "source": source,
    }


class BuiltinCompoundLibraryService:
    """``compound.library`` 内置 provider：分层实体库只读投影。"""

    key = COMPOUND_LIBRARY
    api_version = SERVICE_API_VERSION

    def _repository(self, project_root: Any):
        return _compound_repository(_root(project_root))

    def list(
        self,
        project_root: Any,
        q: str = "",
        *,
        include_archived: bool = False,
    ) -> list[dict[str, Any]]:
        root = _root(project_root)
        repository = _compound_repository(root)
        items: list[dict[str, Any]] = []
        for compound in repository.list(include_archived=include_archived):
            if q:
                inchikey = (compound.pubchem or {}).get("inchikey")
                haystack = " ".join(
                    [
                        json.dumps(compound.name, ensure_ascii=False),
                        str(compound.cas or ""),
                        str(inchikey or ""),
                        str(compound.formula or ""),
                    ]
                )
                if str(q) not in haystack:
                    continue
            items.append(
                _compound_row(compound, repository.layer_of(compound.id) or "project")
            )
        return items

    def get(self, project_root: Any, compound_id: str) -> Optional[dict[str, Any]]:
        root = _root(project_root)
        repository = _compound_repository(root)
        compound = repository.get(str(compound_id))
        if compound is None:
            return None
        return _compound_row(
            compound, repository.layer_of(compound.id) or "project"
        )

    def display_name(self, project_root: Any, compound_id: str) -> Optional[str]:
        if not compound_id:
            return None
        root = _root(project_root)
        compound = _compound_repository(root).get(str(compound_id))
        if compound is None:
            return None
        name = compound.name or {}
        return name.get("zh") or name.get("en")

    def stored_dicts(self, project_root: Any) -> dict[str, dict[str, Any]]:
        root = _root(project_root)
        repository = _compound_repository(root)
        return {item.id: item.to_dict() for item in repository.list()}

    def get_stored(
        self, project_root: Any, compound_id: str
    ) -> Optional[dict[str, Any]]:
        root = _root(project_root)
        compound = _compound_repository(root).get(str(compound_id))
        return compound.to_dict() if compound is not None else None


# --------------------------------------------------------------------------- #
# record.query
# --------------------------------------------------------------------------- #
class BuiltinRecordQueryService:
    """``record.query`` 内置 provider：实验记录只读查询与分析行展开。"""

    key = RECORD_QUERY
    api_version = SERVICE_API_VERSION

    def _root(self, project_root: Any) -> Path:
        return _root(project_root)

    def list(
        self,
        project_root: Any,
        *,
        exp: Optional[str] = None,
        kind: Optional[str] = None,
        since: Optional[str] = None,
        until: Optional[str] = None,
        q: Optional[str] = None,
        history: Any = None,
    ) -> list[dict[str, Any]]:
        root = self._root(project_root)
        wanted_exp = str(exp or "").strip()
        channel = get_record_channel(root, key=_RECORD_CHANNEL_KEY)
        items = channel.list(
            include_history=str(history or "").strip().lower()
            in ("1", "true", "yes")
        )
        if wanted_exp and wanted_exp != "all":
            items = [item for item in items if item.get("experiment") == wanted_exp]
        if kind:
            items = [item for item in items if item.get("kind") == kind]
        if since or until:
            filtered = []
            for item in items:
                item_date = str(item.get("date") or "")
                if not item_date:
                    continue
                # b-1535 attempt-3：日期区间按「与 [since, until] 有交集」匹配：
                # 开始日 <= until 且 结束日（date_end 缺失取开始日）>= since。
                item_end = str(item.get("date_end") or item_date)
                if since and item_end < str(since):
                    continue
                if until and item_date > str(until):
                    continue
                filtered.append(item)
            items = filtered
        if q:
            needle = str(q)
            items = [
                item
                for item in items
                if needle in json.dumps(item, ensure_ascii=False)
            ]
        return items

    def get(self, project_root: Any, record_id: str) -> Optional[dict[str, Any]]:
        root = self._root(project_root)
        channel = get_record_channel(root, key=_RECORD_CHANNEL_KEY)
        return channel.read(str(record_id))

    def rows(
        self,
        project_root: Any,
        record_ids: list[str],
        wanted_exp: Optional[str] = None,
        warnings: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        # b-1092 attempt-2：行展开 / 派生现算 / 数据禁用 / 组名归并的实现在独立共享
        # 模块 adapters/services/record_rows.py（不反向 import adapters.ui.server）。
        from adapters.services import record_rows

        measured, derived, exps = record_rows.record_rows_split(
            project_root, list(record_ids), wanted_exp, warnings
        )
        return {
            "measured": measured,
            "derived": derived,
            "exps": sorted(str(item) for item in exps),
        }


_BUILTIN_SERVICES = (
    BuiltinDesignReadService,
    BuiltinReagentLibraryService,
    BuiltinCompoundLibraryService,
    BuiltinRecordQueryService,
)


def register_builtin_services(*, replace: bool = False) -> list[str]:
    """注册内置 provider；返回注册的服务键。``replace=True`` 覆盖同名生效项（测试）。"""
    keys: list[str] = []
    for factory in _BUILTIN_SERVICES:
        service = factory()
        register_service(service, replace=replace)
        keys.append(service.key)
    return keys


def ensure_builtin_services() -> None:
    """确保内置 provider 已注册（幂等；从当前生效者可见性 / 标志判断）。"""
    if getattr(ensure_builtin_services, "_done", False):
        return
    from core.design.services import registered_services

    if all(key in registered_services() for key in (
        DESIGN_READ,
        REAGENT_LIBRARY,
        COMPOUND_LIBRARY,
        RECORD_QUERY,
    )):
        setattr(ensure_builtin_services, "_done", True)
        return
    # 缺哪个补哪个：直接逐个尝试注册（已存在同来源会 duplicate → 忽略）
    for factory in _BUILTIN_SERVICES:
        service = factory()
        try:
            register_service(service)
        except ValueError:
            pass
    setattr(ensure_builtin_services, "_done", True)


__all__ = [
    "BuiltinDesignReadService",
    "BuiltinReagentLibraryService",
    "BuiltinCompoundLibraryService",
    "BuiltinRecordQueryService",
    "register_builtin_services",
    "ensure_builtin_services",
]
