"""项目包导出 / 导入的存储实现（b-981）。

职责边界：

- **纯数据模型**在 :mod:`core.design.project_package`（清单形状 / 依赖闭包 / 路径安全）；
- **ID 重映射**复用 :mod:`core.design.experiment_copy` 的 ``plan_copy``——
  本模块只负责「把项目读成成员 → 打包成 zip」与「解包 → 把计划落盘」，
  不另写一套板 / 记录 / 分析的 ID 分配；
- zip 条目安全校验复用 :mod:`adapters.plugins.manager` 的 ``_normalize_entry`` /
  ``_is_symlink`` 与同一套大小上限（禁绝对路径 / ``..`` / 符号链接 / 加密 / 重复名）。

包内布局见 ``core.design.project_package`` 模块文档。
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import posixpath
import shutil
import zipfile
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional

from adapters.analysis.storage import list_analyses
from adapters.plugins.manager import (
    MAX_FILES,
    MAX_FILE_BYTES,
    MAX_TOTAL_BYTES,
    _is_symlink,
    _normalize_entry,
)
from adapters.storage.dir_manifest.atomic import sha256_bytes, utc_iso, write_atomic, write_json_atomic
from adapters.storage.dir_manifest.errors import PathEscape, StorageError
from adapters.storage.dir_manifest.experiment_records import (
    list_experiment_records,
    read_experiment_record,
    table_file_name,
    write_experiment_record,
)
from adapters.storage.dir_manifest.paths import resolve_inside
from core.design.entity import get_compound_repository, get_reagent_repository
from core.design.experiment_copy import (
    OBJECT_ID_RE,
    SEVERITY_BLOCKING,
    SEVERITY_WARNING,
    CopyConflict,
    CopySource,
    plan_copy,
    referenced_compound_ids,
    referenced_reagent_ids,
)
from core.design.objects import AssetRef, Experiment, ExperimentIndex, Plate
from core.design.ports import get_project_store
from core.design.project_package import (
    MANIFEST_NAME,
    PACKAGE_FORMAT,
    PACKAGE_VERSION,
    PackageManifestError,
    expand_closure,
    member_key,
    normalize_manifest,
    required_by,
    safe_member_id,
    safe_member_path,
    summarize,
)
from core.design.validation import validate_experiment
from adapters.storage.dir_manifest.atomic import sha256_bytes

#: 与 ``adapters.plugins.manager._check_zip`` 同一套上限（b-981 复用口径）。
PACKAGE_MAX_FILES = MAX_FILES
PACKAGE_MAX_TOTAL_BYTES = MAX_TOTAL_BYTES
PACKAGE_MAX_FILE_BYTES = MAX_FILE_BYTES

PROJECT_FILE = "study.toxproj"
PLATES_DIR = "plates"
RECORDS_DIR = "records"
ANALYSIS_DIR = "analysis"
EXPERIMENTS_DIR = "experiments"
REAGENTS_DIR = "library/reagents"
COMPOUNDS_DIR = "library/compounds"
#: b-1535：记录归类文件夹 sidecar（项目根）；随实验成员进包。
RECORD_GROUPS_FILE = "record_groups.json"
#: b-1543：素材库归类 sidecar 与素材库文件目录；随项目包收口。
ASSET_FOLDERS_FILE = "asset_folders.json"
ASSET_LIBRARY_DIR = "assets/library"
ASSET_LIBRARY_PREFIX = "assets/library/"


class PackageError(StorageError):
    """项目包无法导出 / 解析 / 落盘。"""

    code = "E_USAGE"


# --------------------------------------------------------------------------- #
# 读项目 → 成员清单
# --------------------------------------------------------------------------- #
def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PackageError(f"读不了 {path.name}：{exc}") from None


def _file_list_for_record(root: Path, record_id: str) -> list[str]:
    directory = root / RECORDS_DIR / record_id
    rels = []
    # 带上 manifest.json：导入侧用 ``read_experiment_record`` 读回长表要按清单
    # 校验 sha256；真正落盘时按新 ID 重新生成，旧清单不会被直接复用。
    for name in ("record.json", "manifest.json", "data.csv"):
        if (directory / name).is_file():
            rels.append(f"{RECORDS_DIR}/{record_id}/{name}")
    for path in sorted(directory.glob("data.*.csv")):
        if path.name != "data.csv" and path.is_file():
            rels.append(f"{RECORDS_DIR}/{record_id}/{path.name}")
    return rels


def _file_list_for_analysis(root: Path, analysis_id: str, manifest: Mapping[str, Any]) -> list[str]:
    rels = []
    for item in manifest.get("artifacts") or []:
        name = str(item.get("path") or item.get("name") or "")
        if name:
            rels.append(f"{ANALYSIS_DIR}/{analysis_id}/{safe_member_path(name)}")
    manifest_rel = f"{ANALYSIS_DIR}/{analysis_id}/manifest.json"
    if (root / ANALYSIS_DIR / analysis_id / "manifest.json").is_file():
        rels.append(manifest_rel)
    return rels


def _asset_deps(record: Mapping[str, Any]) -> list[str]:
    payload = record.get("payload") or {}
    refs = payload.get("refs") or {}
    assets: list[str] = []
    for item in payload.get("photos") or []:
        rel = item.get("path") if isinstance(item, Mapping) else None
        if rel:
            assets.append(str(rel))
    for rel in refs.get("raw") or []:
        if rel:
            assets.append(str(rel))
    return assets


def _project_library(root: Path) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """读项目层 ``library/{reagents,compounds}`` → ``(reagents, compounds)`` 映射。"""
    reagents: dict[str, dict[str, Any]] = {}
    compounds: dict[str, dict[str, Any]] = {}
    for directory, target in (
        (root / REAGENTS_DIR, reagents),
        (root / COMPOUNDS_DIR, compounds),
    ):
        if not directory.is_dir():
            continue
        for path in sorted(directory.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(data, dict) and data.get("id"):
                target[str(data["id"])] = data
    return reagents, compounds


def _library_file_rels(
    root: Path,
    experiment: Mapping[str, Any],
    record_payloads: list[Mapping[str, Any]],
    *,
    reagents: Mapping[str, Mapping[str, Any]],
    compounds: Mapping[str, Mapping[str, Any]],
) -> list[str]:
    """实验 / 记录引用、且项目里实际存在的 library 文件（项目内相对路径）。"""
    reagent_dicts = [reagents[rid] for rid in referenced_reagent_ids(experiment, record_payloads) if rid in reagents]
    rels: list[str] = []
    for reagent_id in referenced_reagent_ids(experiment, record_payloads):
        rel = f"{REAGENTS_DIR}/{reagent_id}.json"
        if reagent_id in reagents and (root / rel).is_file() and rel not in rels:
            rels.append(rel)
    for compound_id in referenced_compound_ids(experiment, record_payloads, reagent_dicts):
        rel = f"{COMPOUNDS_DIR}/{compound_id}.json"
        if compound_id in compounds and (root / rel).is_file() and rel not in rels:
            rels.append(rel)
    return rels


def _existing_library_ids(target: Path) -> tuple[set[str], set[str]]:
    """目标项目已有的试剂 / 化合物 id：避免把正常的引用误报成悬空。"""
    try:
        reagents = {item.id for item in get_reagent_repository(target).list()}
    except Exception:
        reagents = set()
    try:
        compounds = {item.id for item in get_compound_repository(target).list()}
    except Exception:
        compounds = set()
    return reagents, compounds


def collect_package(root: Path | str) -> tuple[dict[str, Any], dict[str, list[str]], list[str]]:
    """扫描项目，返回 ``(manifest, files_by_key, warnings)``。

    只读项目目录（不加锁）；回收站 ``trash/`` 与 ``.toxlocal/`` 不进入成员。
    """
    root_path = Path(root).resolve()
    if not (root_path / PROJECT_FILE).is_file():
        raise PackageError(f"不是 toxlib 项目：{root_path}")
    store = get_project_store(root_path, read_only=True)
    project = store.load()
    members: list[dict[str, Any]] = []
    files_by_key: dict[str, list[str]] = {}
    warnings: list[str] = []

    plates_by_id: dict[str, dict[str, Any]] = {}
    for plate in store.list_plates():
        data = plate.to_dict()
        plates_by_id[str(data.get("id"))] = data

    records = list_experiment_records(root_path)
    records_by_id = {str(item["record_id"]): item for item in records}
    analyses = list_analyses(root_path)
    library_reagents, library_compounds = _project_library(root_path)

    used_assets: dict[str, str] = {}
    for record in records:
        detail = read_experiment_record(root_path, record["record_id"]) or {}
        for rel in _asset_deps(detail):
            if rel not in used_assets:
                used_assets[rel] = str(record["record_id"])

    # b-1543：素材库目录 assets/library/** 全部随包（不只收被记录引用的附件）。
    library_asset_rels: list[str] = []
    library_dir = root_path / ASSET_LIBRARY_DIR
    if library_dir.is_dir():
        for path in sorted(library_dir.rglob("*")):
            if path.is_file():
                rel = path.relative_to(root_path).as_posix()
                if rel not in library_asset_rels:
                    library_asset_rels.append(rel)

    # 先放实验与板。
    experiments: list[dict[str, Any]] = []
    for entry_index in project.study.experiments:
        exp_id = str(entry_index.exp_id)
        exp_path = resolve_inside(root_path, entry_index.file)
        if not exp_path.is_file():
            warnings.append(f"实验文件缺失，跳过：{entry_index.file}")
            continue
        exp = _read_json(exp_path)
        if not isinstance(exp, dict):
            warnings.append(f"实验文件不是对象，跳过：{entry_index.file}")
            continue
        experiments.append(exp)
        exp_files = [f"{EXPERIMENTS_DIR}/{exp_id}.toxj"]
        # b-1535：记录归类 sidecar 随实验成员进包（导出可还原，导入侧合并）。
        if (root_path / RECORD_GROUPS_FILE).is_file():
            exp_files.append(RECORD_GROUPS_FILE)
        # b-1543：素材库归类 sidecar 随实验成员进包。
        if (root_path / ASSET_FOLDERS_FILE).is_file():
            exp_files.append(ASSET_FOLDERS_FILE)
        for rel in _library_file_rels(
            root_path,
            exp,
            [],
            reagents=library_reagents,
            compounds=library_compounds,
        ):
            if rel not in exp_files:
                exp_files.append(rel)
        member = {
            "key": member_key("experiment", exp_id),
            "type": "experiment",
            "id": exp_id,
            "title": exp.get("title"),
            "deps": [
                member_key("plate", str(pid))
                for pid in (exp.get("plate_ids") or [])
                if str(pid) in plates_by_id
            ]
            + [member_key("asset", rel) for rel in library_asset_rels],
            "files": exp_files,
        }
        members.append(member)
        files_by_key[member["key"]] = list(member["files"])

    for exp in experiments:
        for pid in exp.get("plate_ids") or []:
            plate_id = str(pid)
            if plate_id in {m["id"] for m in members if m["type"] == "plate"}:
                continue
            if plate_id not in plates_by_id:
                warnings.append(f"实验 {exp.get('exp_id')} 引用的板缺失，跳过：{plate_id}")
                continue
            owner = [
                str(item.get("exp_id"))
                for item in experiments
                if plate_id in [str(p) for p in item.get("plate_ids") or []]
            ]
            member = {
                "key": member_key("plate", plate_id),
                "type": "plate",
                "id": plate_id,
                "title": plates_by_id[plate_id].get("name"),
                "deps": [member_key("experiment", oid) for oid in owner],
                "files": [f"{PLATES_DIR}/{plate_id}.json"],
            }
            members.append(member)
            files_by_key[member["key"]] = list(member["files"])

    # 记录（含 qPCR：kind 只是成员字段，不是一个独立存储）。
    for record in records:
        record_id = str(record["record_id"])
        detail = read_experiment_record(root_path, record_id) or {}
        payload = detail.get("payload") or {}
        refs = payload.get("refs") or {}
        exp_id = payload.get("experiment")
        deps: list[str] = []
        if exp_id and exp_id in {m["id"] for m in members if m["type"] == "experiment"}:
            deps.append(member_key("experiment", str(exp_id)))
        for pid in refs.get("plates") or []:
            if str(pid) in plates_by_id:
                deps.append(member_key("plate", str(pid)))
        for rid in refs.get("records") or []:
            if str(rid) in records_by_id:
                deps.append(member_key("record", str(rid)))
        for rel in _asset_deps(detail):
            deps.append(member_key("asset", rel))
        record_files = _file_list_for_record(root_path, record_id)
        for rel in _library_file_rels(
            root_path,
            {},
            [payload],
            reagents=library_reagents,
            compounds=library_compounds,
        ):
            if rel not in record_files:
                record_files.append(rel)
        member = {
            "key": member_key("record", record_id),
            "type": "record",
            "id": record_id,
            "kind": record.get("kind"),
            "experiment": str(exp_id) if exp_id else None,
            "deps": deps,
            "files": record_files,
        }
        members.append(member)
        files_by_key[member["key"]] = list(member["files"])

    # 分析。
    for manifest in analyses:
        analysis_id = str(manifest.get("analysis_id") or "")
        if not analysis_id:
            continue
        exp_id = manifest.get("experiment")
        deps = []
        if exp_id and exp_id in {m["id"] for m in members if m["type"] == "experiment"}:
            deps.append(member_key("experiment", str(exp_id)))
        for rid in manifest.get("record_ids") or []:
            if str(rid) in records_by_id:
                deps.append(member_key("record", str(rid)))
        files = _file_list_for_analysis(root_path, analysis_id, manifest)
        if not files:
            warnings.append(f"分析没有任何产物，跳过：{analysis_id}")
            continue
        member = {
            "key": member_key("analysis", analysis_id),
            "type": "analysis",
            "id": analysis_id,
            "experiment": str(exp_id) if exp_id else None,
            "deps": deps,
            "files": files,
        }
        members.append(member)
        files_by_key[member["key"]] = list(files)

    # 附件（照片 / raw / 素材库文件）：被记录引用的附件 + assets/library/** 全部。
    asset_rels = list(used_assets.keys())
    for rel in library_asset_rels:
        if rel not in asset_rels:
            asset_rels.append(rel)
    for rel in sorted(asset_rels):
        try:
            safe = safe_member_path(rel)
            path = resolve_inside(root_path, safe)
        except (PackageManifestError, PathEscape, StorageError):
            warnings.append(f"记录引用的附件路径非法，跳过：{rel}")
            continue
        if not path.is_file():
            warnings.append(f"记录引用的附件不存在，跳过：{rel}")
            continue
        member = {
            "key": member_key("asset", safe),
            "type": "asset",
            "id": safe,
            "deps": [],
            "files": [safe],
        }
        members.append(member)
        files_by_key[member["key"]] = list(member["files"])

    doc = {
        "format": PACKAGE_FORMAT,
        "version": PACKAGE_VERSION,
        "created_at": None,
        "project": {
            "name": root_path.name,
            "study_id": (project.study.to_dict() or {}).get("study_id"),
        },
        "members": members,
    }
    return doc, files_by_key, warnings


# --------------------------------------------------------------------------- #
# 导出
# --------------------------------------------------------------------------- #
def _select_keys(
    doc: Mapping[str, Any],
    *,
    keys: Optional[Iterable[str]] = None,
    types: Optional[Iterable[str]] = None,
    exp_ids: Optional[Iterable[str]] = None,
    include_assets: bool = True,
) -> set[str]:
    all_keys = [str(item["key"]) for item in doc.get("members") or []]
    if keys:
        selected = {str(key) for key in keys if str(key) in set(all_keys)}
    else:
        allowed = {str(item) for item in (types or ("experiment", "plate", "record", "analysis", "asset"))}
        if exp_ids:
            wanted = {str(item) for item in exp_ids}
            selected = set()
            for item in doc.get("members") or []:
                if item["type"] == "experiment" and item["id"] in wanted:
                    selected.add(item["key"])
                elif item.get("experiment") in wanted:
                    selected.add(item["key"])
        else:
            selected = {str(item["key"]) for item in doc.get("members") or [] if item["type"] in allowed}
    closure = expand_closure(selected, doc)
    if not include_assets:
        index = {str(item["key"]): item for item in doc.get("members") or []}
        closure = {key for key in closure if index[key]["type"] != "asset"}
    return closure


def _prepare_package(
    root_path: Path,
    *,
    keys: Optional[Iterable[str]] = None,
    types: Optional[Iterable[str]] = None,
    exp_ids: Optional[Iterable[str]] = None,
    include_assets: bool = True,
) -> tuple[dict[str, Any], dict[str, list[str]], list[str], dict[str, Any], list[dict[str, Any]]]:
    """扫描 + 选成员 + 校验子清单；导出与 dry-run 预览共用。"""
    doc, files_by_key, warnings = collect_package(root_path)
    closure = _select_keys(
        doc,
        keys=keys,
        types=types,
        exp_ids=exp_ids,
        include_assets=include_assets,
    )
    if not closure:
        raise PackageError("没有可导出的内容（选择为空）")
    selected_members = []
    for item in doc.get("members") or []:
        if item["key"] not in closure:
            continue
        selected_members.append(
            {
                **item,
                "deps": [dep for dep in item.get("deps") or [] if dep in closure],
            }
        )
    sub_manifest = {
        "format": PACKAGE_FORMAT,
        "version": PACKAGE_VERSION,
        "created_at": _utc_now(),
        "project": doc.get("project") or {},
        "members": selected_members,
    }
    # 校验子清单（依赖必须闭合）。
    sub_manifest = normalize_manifest(sub_manifest)
    return doc, files_by_key, warnings, sub_manifest, selected_members


def preview_package(
    root: Path | str,
    *,
    keys: Optional[Iterable[str]] = None,
    types: Optional[Iterable[str]] = None,
    exp_ids: Optional[Iterable[str]] = None,
    include_assets: bool = True,
) -> dict[str, Any]:
    """只读预览：返回将导出的成员 / 依赖 / 计数，**不写任何文件**。"""
    root_path = Path(root).resolve()
    _doc, _files, warnings, sub_manifest, _selected = _prepare_package(
        root_path,
        keys=keys,
        types=types,
        exp_ids=exp_ids,
        include_assets=include_assets,
    )
    summary = summarize(sub_manifest)
    summary["zip"] = None
    summary["warnings"] = warnings
    return summary


def build_package(
    root: Path | str,
    out_path: Path | str,
    *,
    keys: Optional[Iterable[str]] = None,
    types: Optional[Iterable[str]] = None,
    exp_ids: Optional[Iterable[str]] = None,
    include_assets: bool = True,
) -> dict[str, Any]:
    """把项目（或其子集）写成 zip 包；返回写入的清单摘要。"""
    root_path = Path(root).resolve()
    _doc, files_by_key, warnings, sub_manifest, selected_members = _prepare_package(
        root_path,
        keys=keys,
        types=types,
        exp_ids=exp_ids,
        include_assets=include_assets,
    )

    written: set[str] = set()
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(
                MANIFEST_NAME,
                json.dumps(sub_manifest, ensure_ascii=False, indent=2),
            )
            for item in selected_members:
                for rel in files_by_key.get(item["key"]) or []:
                    if rel in written:
                        continue
                    source = resolve_inside(root_path, rel)
                    if not source.is_file():
                        warnings.append(f"导出时文件缺失，跳过：{rel}")
                        continue
                    archive.writestr(rel, source.read_bytes())
                    written.add(rel)
    except OSError as exc:
        raise PackageError(f"写 zip 失败：{exc}") from None
    summary = summarize(sub_manifest)
    summary["zip"] = str(out)
    summary["warnings"] = warnings
    return summary


def _utc_now() -> str:
    from adapters.storage.dir_manifest.atomic import utc_iso

    return utc_iso()


# --------------------------------------------------------------------------- #
# 解包 + 安全校验
# --------------------------------------------------------------------------- #
def _check_package_zip(zf: zipfile.ZipFile) -> list[tuple[zipfile.ZipInfo, str]]:
    """逐条校验条目名 / 符号链接 / 大小上限（口径同 ``plugins.manager._check_zip``）。

    只把插件清单 ``plugin.json`` 换成项目包清单 ``package.json``。
    """
    entries: list[tuple[zipfile.ZipInfo, str]] = []
    total = 0
    for info in zf.infolist():
        if _is_symlink(info):
            raise PackageError(f"zip 含符号链接条目：{info.filename!r}")
        if info.flag_bits & 0x1:
            raise PackageError(f"zip 含加密条目：{info.filename!r}")
        if info.is_dir():
            continue
        try:
            rel = _normalize_entry(info.filename)
        except Exception as exc:  # PluginInstallError → PackageError
            raise PackageError(str(exc)) from None
        if info.file_size > PACKAGE_MAX_FILE_BYTES:
            raise PackageError(
                f"单文件超过上限（{info.file_size} > {PACKAGE_MAX_FILE_BYTES} 字节）：{rel}"
            )
        total += info.file_size
        if total > PACKAGE_MAX_TOTAL_BYTES:
            raise PackageError(f"解压总量超过上限（{PACKAGE_MAX_TOTAL_BYTES} 字节）")
        entries.append((info, rel))
    if not entries:
        raise PackageError("zip 是空的")
    if len(entries) > PACKAGE_MAX_FILES:
        raise PackageError(f"条目数超过上限（{PACKAGE_MAX_FILES}）")
    names = [rel for _, rel in entries]
    if len(set(names)) != len(names):
        raise PackageError("zip 含重复条目名")
    if names.count(MANIFEST_NAME) != 1:
        raise PackageError(f"zip 根目录必须恰好有一个 {MANIFEST_NAME}")
    return entries


def scan_package(zip_path: Path | str, work_dir: Path | str) -> dict[str, Any]:
    """校验 zip 并解到 ``work_dir``；返回归一后的清单。"""
    path = Path(zip_path)
    if not path.is_file():
        raise PackageError(f"zip 文件不存在：{path}")
    work = Path(work_dir)
    unpacked = work / "unpacked"
    if unpacked.exists():
        shutil.rmtree(unpacked, ignore_errors=True)
    unpacked.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(path) as zf:
            entries = _check_package_zip(zf)
            manifest_info = next(info for info, rel in entries if rel == MANIFEST_NAME)
            try:
                doc = json.loads(zf.read(manifest_info).decode("utf-8"))
            except (UnicodeDecodeError, ValueError) as exc:
                raise PackageError(f"{MANIFEST_NAME} 不是合法 UTF-8 JSON：{exc}") from None
            try:
                manifest = normalize_manifest(doc)
            except PackageManifestError as exc:
                raise PackageError(str(exc)) from None
            listed = {rel for _, rel in entries}
            for item in manifest["members"]:
                for rel in item["files"]:
                    if rel not in listed:
                        raise PackageError(
                            f"清单列出的文件不在 zip 里：{rel}（成员 {item['key']}）"
                        )
            for info, rel in entries:
                if rel == MANIFEST_NAME:
                    continue
                destination = resolve_inside(unpacked, rel)
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(zf.read(info))
    except zipfile.BadZipFile as exc:
        raise PackageError(f"不是合法 zip：{exc}") from None
    return manifest


# --------------------------------------------------------------------------- #
# 导入计划（复用 core.experiment_copy.plan_copy）
# --------------------------------------------------------------------------- #
def _safe_id(member_type: str, value: Any, label: str) -> str:
    try:
        return safe_member_id(member_type, value)
    except PackageManifestError as exc:
        raise PackageError(f"{label}：{exc}") from None


def _source_path(root: Path, rel: str, label: str) -> Path:
    try:
        return resolve_inside(root, rel)
    except (PathEscape, StorageError):
        raise PackageError(f"{label} 路径非法：{rel!r}") from None


def _validate_record_refs(record_id: str, payload: Mapping[str, Any]) -> None:
    refs = payload.get("refs") or {}
    try:
        for pid in refs.get("plates") or []:
            safe_member_id("plate", str(pid))
        for rid in refs.get("records") or []:
            safe_member_id("record", str(rid))
    except PackageManifestError as exc:
        raise PackageError(f"记录 {record_id} 的引用 id 非法：{exc}") from None


def _read_source(unpacked: Path, exp_id: str, selection: set[str], manifest: Mapping[str, Any]) -> CopySource:
    members = {str(item["key"]): item for item in manifest["members"]}
    exp_id = _safe_id("experiment", exp_id, f"实验 {exp_id}")
    exp_path = _source_path(unpacked, f"{EXPERIMENTS_DIR}/{exp_id}.toxj", f"实验 {exp_id}")
    experiment = _read_json(exp_path)
    if not isinstance(experiment, dict):
        raise PackageError(f"实验文件不是对象：{exp_id}")

    plates: list[dict[str, Any]] = []
    for pid in experiment.get("plate_ids") or []:
        pid = _safe_id("plate", str(pid), f"实验 {exp_id} 的板")
        key = member_key("plate", pid)
        if key not in selection:
            continue
        plate_path = _source_path(unpacked, f"{PLATES_DIR}/{pid}.json", f"板 {pid}")
        if not plate_path.is_file():
            continue
        plate = _read_json(plate_path)
        if isinstance(plate, dict):
            plates.append(plate)

    records: list[dict[str, Any]] = []
    for key in sorted(selection):
        item = members.get(key)
        if not item or item["type"] != "record" or item.get("experiment") != exp_id:
            continue
        detail = read_experiment_record(unpacked, item["id"])
        if not detail:
            continue
        payload = detail.get("payload") or {}
        _validate_record_refs(item["id"], payload)
        records.append(
            {
                "record_id": item["id"],
                "payload": payload,
                "tables": [
                    {"name": table.get("name"), "rows": list(table.get("rows") or [])}
                    for table in detail.get("tables") or []
                ],
            }
        )

    analyses: list[dict[str, Any]] = []
    for key in sorted(selection):
        item = members.get(key)
        if not item or item["type"] != "analysis" or item.get("experiment") != exp_id:
            continue
        analysis_manifest = _source_path(
            unpacked,
            f"{ANALYSIS_DIR}/{item['id']}/manifest.json",
            f"分析 {item['id']}",
        )
        if analysis_manifest.is_file():
            data = _read_json(analysis_manifest)
            if isinstance(data, dict):
                manifest_id = _safe_id(
                    "analysis", data.get("analysis_id"), f"分析 {item['id']} 的清单 id"
                )
                if manifest_id != item["id"]:
                    raise PackageError(
                        f"分析清单 id {manifest_id!r} 与成员 id {item['id']!r} 不一致"
                    )
                exp_ref = data.get("experiment")
                if exp_ref:
                    _safe_id("experiment", str(exp_ref), f"分析 {item['id']} 的实验引用")
                for rid in data.get("record_ids") or []:
                    _safe_id("record", str(rid), f"分析 {item['id']} 的记录引用")
                analyses.append(data)

    selected_files: set[str] = set()
    for key in selection:
        item = members.get(key)
        if not item:
            continue
        selected_files.update(str(rel) for rel in item.get("files") or [])
    payloads = [record.get("payload") or {} for record in records]
    reagents: list[dict[str, Any]] = []
    for reagent_id in referenced_reagent_ids(experiment, payloads):
        if not OBJECT_ID_RE.fullmatch(reagent_id):
            continue
        rel = f"{REAGENTS_DIR}/{reagent_id}.json"
        if rel not in selected_files:
            continue
        path = _source_path(unpacked, rel, f"试剂 {reagent_id}")
        if not path.is_file():
            continue
        data = _read_json(path)
        if isinstance(data, dict):
            data.setdefault("id", reagent_id)
            reagents.append(data)
    compounds: list[dict[str, Any]] = []
    for compound_id in referenced_compound_ids(experiment, payloads, reagents):
        if not OBJECT_ID_RE.fullmatch(compound_id):
            continue
        rel = f"{COMPOUNDS_DIR}/{compound_id}.json"
        if rel not in selected_files:
            continue
        path = _source_path(unpacked, rel, f"化合物 {compound_id}")
        if not path.is_file():
            continue
        data = _read_json(path)
        if isinstance(data, dict):
            data.setdefault("id", compound_id)
            compounds.append(data)

    return CopySource(
        exp_id=exp_id,
        experiment=experiment,
        plates=plates,
        records=records,
        analyses=analyses,
        reagents=reagents,
        compounds=compounds,
    )


def _unique_id(base: str, taken: set[str]) -> str:
    candidate = base
    index = 1
    while candidate in taken:
        index += 1
        candidate = f"{base}-{index}"
    taken.add(candidate)
    return candidate


def _available_ids(target: Path) -> tuple[set[str], set[str]]:
    """目标项目已有的试剂 / 化合物 id：避免把正常的引用误报成悬空。"""
    try:
        reagents = {item.id for item in get_reagent_repository(target).list()}
    except Exception:
        reagents = set()
    try:
        compounds = {item.id for item in get_compound_repository(target).list()}
    except Exception:
        compounds = set()
    return reagents, compounds


def _existing_library(target: Path) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """目标项目已有 library JSON（含共享 / 内置层 id 占位）用于内容比对与去重。"""
    reagents, compounds = _project_library(target)
    try:
        reagent_repo = get_reagent_repository(target)
        for item in reagent_repo.list():
            if item.id not in reagents:
                reagents[item.id] = item.to_dict()
    except Exception:
        pass
    try:
        compound_repo = get_compound_repository(target)
        for item in compound_repo.list():
            if item.id not in compounds:
                compounds[item.id] = item.to_dict()
    except Exception:
        pass
    return reagents, compounds


def _bump_asset_rel(rel: str, index: int) -> str:
    directory, base = posixpath.split(rel)
    stem, ext = posixpath.splitext(base)
    candidate = f"{stem}-{index}{ext}"
    return posixpath.join(directory, candidate) if directory else candidate


def _unique_asset_rel(rel: str, taken: set[str], target_root: Path) -> str:
    index = 1
    while True:
        index += 1
        candidate = _bump_asset_rel(rel, index)
        if candidate not in taken and not (target_root / candidate).exists():
            return candidate


def _apply_asset_rewrites(plan: Any, rewrites: Mapping[str, str]) -> None:
    """把改名映射写回计划的记录引用（photos / refs.raw）与 ``raw_files``。"""
    for record in plan.records:
        meta = record.get("meta") or {}
        photos = meta.get("photos")
        if isinstance(photos, list):
            for item in photos:
                if isinstance(item, dict) and item.get("path") in rewrites:
                    item["path"] = rewrites[item["path"]]
        refs = meta.get("refs")
        if isinstance(refs, dict) and isinstance(refs.get("raw"), list):
            refs["raw"] = [rewrites.get(str(rel), rel) for rel in refs["raw"]]
    plan.raw_files = [rewrites.get(rel, rel) for rel in plan.raw_files]
    for item in plan.photo_files or []:
        if item.get("path") in rewrites:
            item["path"] = rewrites[item["path"]]


def _resolve_assets(
    plan: Any,
    unpacked: Path,
    target_root: Path,
    *,
    on_conflict: str = "ask",
    asset_actions: Optional[Mapping[str, str]] = None,
) -> tuple[list[dict[str, Any]], list[CopyConflict], list[dict[str, Any]]]:
    """计划里记录引用的附件：包内文件 → 目标项目相对路径。

    冲突（目标已有同名但内容不同）逐项处理：``asset_actions[rel]`` 优先；
    否则用 ``on_conflict``：``skip`` 保留目标已有、不导入该附件；``rename``
    生成新相对路径并重写记录引用；``ask`` 仍报 blocking。同内容复用不冲突。

    返回 ``(待写入附件, 冲突, 目标已有同字节而复用的附件)``。复用项不在待写列表里
    （字节已一致，不需要再写），但 commit_import 要据此补登记照片的 AssetRef。
    """
    actions = {str(k): str(v) for k, v in (asset_actions or {}).items()}
    for rel, action in actions.items():
        if action not in ("skip", "rename"):
            raise PackageError(f"附件 {rel} 的冲突动作只能是 skip / rename：{action!r}")

    rels: list[str] = []
    for record in plan.records:
        for item in (record.get("meta") or {}).get("photos") or []:
            rel = item.get("path") if isinstance(item, dict) else None
            if rel and rel not in rels:
                rels.append(str(rel))
    for rel in plan.raw_files:
        if rel not in rels:
            rels.append(str(rel))

    assets: list[dict[str, Any]] = []
    conflicts: list[CopyConflict] = []
    reused: list[dict[str, Any]] = []
    rewrites: dict[str, str] = {}
    taken: set[str] = set()
    for rel in rels:
        try:
            safe = safe_member_path(rel)
        except PackageManifestError as exc:
            conflicts.append(CopyConflict("asset", str(rel), str(exc), SEVERITY_BLOCKING))
            continue
        source = _source_path(unpacked, safe, f"附件 {safe}")
        if not source.is_file():
            conflicts.append(
                CopyConflict("asset", safe, f"包内缺少记录引用的附件 {safe}，导入后该引用会悬空")
            )
            continue
        target = target_root / safe
        if target.is_file():
            if sha256_bytes(target.read_bytes()) == sha256_bytes(source.read_bytes()):
                conflicts.append(
                    CopyConflict("asset", safe, f"目标项目已有相同附件 {safe}，复用")
                )
                taken.add(safe)
                reused.append({"source": source, "target": target, "rel": safe})
                continue
            action = actions.get(safe) or ""
            if not action:
                action = on_conflict if on_conflict in ("skip", "rename") else "ask"
            if action == "skip":
                conflicts.append(
                    CopyConflict(
                        "asset",
                        safe,
                        f"目标项目已有同名不同内容的附件 {safe}，已跳过（保留目标已有）",
                    )
                )
                taken.add(safe)
                continue
            if action == "rename":
                new_rel = _unique_asset_rel(safe, taken, target_root)
                taken.add(new_rel)
                rewrites[safe] = new_rel
                assets.append(
                    {"source": source, "target": target_root / new_rel, "rel": new_rel}
                )
                conflicts.append(
                    CopyConflict(
                        "asset", safe, f"目标项目已有同名不同内容的附件 {safe}，改名为 {new_rel}"
                    )
                )
                continue
            conflicts.append(
                CopyConflict(
                    "asset",
                    safe,
                    f"目标项目已存在同名但内容不同的附件 {safe}，不覆盖",
                    SEVERITY_BLOCKING,
                )
            )
            taken.add(safe)
            continue
        taken.add(safe)
        assets.append({"source": source, "target": target, "rel": safe})
    if rewrites:
        _apply_asset_rewrites(plan, rewrites)
    return assets, conflicts, reused


def _resolve_library_assets(
    rels: Iterable[str],
    unpacked: Path,
    target_root: Path,
    *,
    on_conflict: str = "ask",
    asset_actions: Optional[Mapping[str, str]] = None,
) -> tuple[list[dict[str, Any]], list[CopyConflict], list[dict[str, Any]], dict[str, str]]:
    """素材库文件（``assets/library/**``）导入：冲突口径与 :func:`_resolve_assets` 一致。"""
    actions = {str(k): str(v) for k, v in (asset_actions or {}).items()}
    assets: list[dict[str, Any]] = []
    conflicts: list[CopyConflict] = []
    reused: list[dict[str, Any]] = []
    rewrites: dict[str, str] = {}
    taken: set[str] = set()
    for raw in rels:
        try:
            safe = safe_member_path(str(raw))
        except PackageManifestError as exc:
            conflicts.append(CopyConflict("asset", str(raw), str(exc), SEVERITY_BLOCKING))
            continue
        if not safe.startswith(ASSET_LIBRARY_PREFIX):
            continue
        source = _source_path(unpacked, safe, f"素材库文件 {safe}")
        if not source.is_file():
            conflicts.append(
                CopyConflict("asset", safe, f"包内缺少素材库文件 {safe}")
            )
            continue
        target = target_root / safe
        if target.is_file():
            if sha256_bytes(target.read_bytes()) == sha256_bytes(source.read_bytes()):
                conflicts.append(
                    CopyConflict("asset", safe, f"目标项目已有相同素材库文件 {safe}，复用")
                )
                taken.add(safe)
                reused.append({"source": source, "target": target, "rel": safe})
                continue
            action = actions.get(safe) or ""
            if not action:
                action = on_conflict if on_conflict in ("skip", "rename") else "ask"
            if action == "skip":
                conflicts.append(
                    CopyConflict("asset", safe, f"目标已有同名不同内容的素材库文件 {safe}，已跳过")
                )
                taken.add(safe)
                continue
            if action == "rename":
                new_rel = _unique_asset_rel(safe, taken, target_root)
                taken.add(new_rel)
                rewrites[safe] = new_rel
                assets.append(
                    {"source": source, "target": target_root / new_rel, "rel": new_rel}
                )
                conflicts.append(
                    CopyConflict(
                        "asset", safe, f"目标已有同名不同内容的素材库文件 {safe}，改名为 {new_rel}"
                    )
                )
                continue
            conflicts.append(
                CopyConflict(
                    "asset",
                    safe,
                    f"目标项目已存在同名但内容不同的素材库文件 {safe}，不覆盖",
                    SEVERITY_BLOCKING,
                )
            )
            taken.add(safe)
            continue
        taken.add(safe)
        assets.append({"source": source, "target": target, "rel": safe})
    return assets, conflicts, reused, rewrites


def _library_asset_rels(
    members: Mapping[str, Mapping[str, Any]], closure: set[str]
) -> list[str]:
    rels: list[str] = []
    for member in members.values():
        if member.get("type") != "asset" or member.get("key") not in closure:
            continue
        rel = str(member.get("id") or "")
        if rel.startswith(ASSET_LIBRARY_PREFIX) and rel not in rels:
            rels.append(rel)
    return rels


def plan_import(
    manifest: Mapping[str, Any],
    unpacked: Path | str,
    target_root: Path | str,
    *,
    selection: Optional[Iterable[str]] = None,
    exp_id_map: Optional[Mapping[str, str]] = None,
    on_conflict: str = "ask",
    skip: Optional[Iterable[str]] = None,
    asset_actions: Optional[Mapping[str, str]] = None,
) -> dict[str, Any]:
    """生成导入计划（纯读，不写盘）：逐项冲突 + 依赖闭包 + 新 ID 映射。

    返回 ``{closure, experiments, conflicts, blocking, assets, required_by}``。
    ``on_conflict``：``ask`` 同名实验按 blocking 抛给用户；``skip`` 跳过；
    ``rename`` 自动加 ``-2`` 后缀。板 / 记录 / 分析一律重新分配 ID（warning）。
    """
    unpacked_path = Path(unpacked)
    target = Path(target_root).resolve()
    members = {str(item["key"]): item for item in manifest["members"]}
    selected = list(selection) if selection is not None else list(members.keys())
    closure = expand_closure(selected, manifest)
    skip_set = {str(item) for item in skip or ()}
    exp_map = {str(k): str(v) for k, v in (exp_id_map or {}).items()}
    if on_conflict not in ("ask", "skip", "rename"):
        raise PackageError(f"on_conflict 只能是 ask / skip / rename：{on_conflict!r}")

    store = get_project_store(target, read_only=True)
    project = store.load()
    taken = {
        "experiments": {entry.exp_id for entry in project.study.experiments},
        "plates": {plate.id for plate in store.list_plates()},
        "records": {item["record_id"] for item in list_experiment_records(target)},
        "analyses": {
            str(item.get("analysis_id"))
            for item in list_analyses(target)
            if item.get("analysis_id")
        },
    }

    conflicts: list[CopyConflict] = []
    experiments: list[dict[str, Any]] = []
    all_assets: list[dict[str, Any]] = []
    handled_rels: set[str] = set()
    existing_reagents, existing_compounds = _existing_library(target)
    shared_reagent_ids: dict[str, str] = {}
    shared_compound_ids: dict[str, str] = {}
    exp_members = [
        item for item in members.values() if item["type"] == "experiment" and item["key"] in closure
    ]
    plate_members = [
        item for item in members.values() if item["type"] == "plate" and item["key"] in closure
    ]
    if not exp_members:
        if not plate_members:
            raise PackageError("所选内容不包含任何实验；导入需要至少一条实验（板 / 记录 / 分析都挂在实验下）")
        # b-1549：纯板项目包（无实验成员、闭包含板成员）——逐板重分配 id 后落盘。
        plate_plans: list[dict[str, Any]] = []
        for member in plate_members:
            source_id = str(member["id"])
            if member["key"] in skip_set:
                plate_plans.append(
                    {
                        "source_plate_id": source_id,
                        "new_plate_id": None,
                        "skipped": True,
                        "title": member.get("title") or "",
                    }
                )
                continue
            safe = _safe_id("plate", source_id, f"板 {source_id}")
            plate_path = _source_path(unpacked_path, f"{PLATES_DIR}/{safe}.json", f"板 {safe}")
            if not plate_path.is_file():
                raise PackageError(f"包内缺少板文件：{PLATES_DIR}/{safe}.json")
            raw_plate = _read_json(plate_path)
            if not isinstance(raw_plate, dict):
                raise PackageError(f"板文件不是对象：{safe}")
            Plate.from_dict(raw_plate)
            if safe in taken["plates"]:
                new_id = _unique_id(safe, taken["plates"])
                conflicts.append(
                    CopyConflict("plate", source_id, f"目标项目已有板 {safe}，导入为 {new_id}")
                )
            else:
                taken["plates"].add(safe)
                new_id = safe
            plate_plans.append(
                {
                    "source_plate_id": source_id,
                    "new_plate_id": new_id,
                    "skipped": False,
                    "title": member.get("title") or raw_plate.get("name") or new_id,
                }
            )
        return {
            "closure": sorted(closure),
            "required_by": required_by(selected, manifest),
            "experiments": [],
            "plates": plate_plans,
            "conflicts": [item.to_dict() for item in conflicts],
            "blocking": [item.to_dict() for item in conflicts if item.blocking],
            "assets": [],
        }

    for member in exp_members:
        source_id = str(member["id"])
        if member["key"] in skip_set:
            experiments.append(
                {"source_exp_id": source_id, "new_exp_id": None, "skipped": True, "plan": None}
            )
            continue
        requested = exp_map.get(source_id) or source_id
        if not OBJECT_ID_RE.fullmatch(str(requested)):
            conflicts.append(
                CopyConflict("experiment", source_id, f"非法实验编号：{requested!r}", SEVERITY_BLOCKING)
            )
            experiments.append(
                {"source_exp_id": source_id, "new_exp_id": None, "skipped": True, "plan": None}
            )
            continue
        if requested in taken["experiments"]:
            if on_conflict == "skip":
                conflicts.append(
                    CopyConflict("experiment", source_id, f"目标项目已有实验 {requested}，已跳过")
                )
                experiments.append(
                    {"source_exp_id": source_id, "new_exp_id": None, "skipped": True, "plan": None}
                )
                continue
            if on_conflict == "rename":
                requested = _unique_id(requested, taken["experiments"])
                conflicts.append(
                    CopyConflict("experiment", source_id, f"同名实验已存在，导入为 {requested}")
                )
            else:
                conflicts.append(
                    CopyConflict(
                        "experiment",
                        source_id,
                        f"目标项目里已有实验 {requested}，请改名或跳过",
                        SEVERITY_BLOCKING,
                    )
                )
                experiments.append(
                    {"source_exp_id": source_id, "new_exp_id": None, "skipped": True, "plan": None}
                )
                continue

        source = _read_source(unpacked_path, source_id, closure, manifest)
        plan = plan_copy(
            source,
            new_exp_id=requested,
            # rename 时 _unique_id 已把新 id 写进 taken；plan_copy 要的是「已占用」集合，
            # 新 id 自己的占位不能算冲突，否则会把刚选的新名字判成重名。
            taken_experiments=taken["experiments"] - {requested},
            taken_plates=taken["plates"],
            taken_records=taken["records"],
            taken_analyses=taken["analyses"],
            available_reagents=set(existing_reagents),
            available_entities=set(existing_compounds),
            existing_reagents=existing_reagents,
            existing_compounds=existing_compounds,
            reagent_id_map=shared_reagent_ids,
            compound_id_map=shared_compound_ids,
        )
        # 同批多条实验共享 library：按源 id → 目标 id 的共享映射复用，避免每个
        # 实验各自重映射出多个同内容副本（目标已有同 id 不同内容时尤其明显）。
        shared_compound_ids.update(plan.compound_ids)
        shared_reagent_ids.update(plan.reagent_ids)
        for item in plan.compounds:
            existing_compounds[str(item["id"])] = item
        for item in plan.reagents:
            existing_reagents[str(item["id"])] = item
        # 预留新 ID，避免同一批里的两条实验互相撞名。
        taken["experiments"].add(requested)
        taken["plates"].update(plan.plate_ids.values())
        taken["records"].update(plan.record_ids.values())
        taken["analyses"].update(plan.analysis_ids.values())
        assets, asset_conflicts, reused_assets = _resolve_assets(
            plan,
            unpacked_path,
            target,
            on_conflict=on_conflict,
            asset_actions=asset_actions,
        )
        all_assets.extend(assets)
        handled_rels.update(item["rel"] for item in assets)
        handled_rels.update(item["rel"] for item in reused_assets)
        conflicts.extend(plan.conflicts)
        conflicts.extend(asset_conflicts)
        experiments.append(
            {
                "source_exp_id": source_id,
                "new_exp_id": requested,
                "skipped": False,
                "summary": plan.summary(),
            }
        )

    # b-1543：素材库文件随实验闭包导入（已被记录引用处理过的不重复）。
    if any(not item["skipped"] for item in experiments):
        library_rels = [
            rel for rel in _library_asset_rels(members, closure) if rel not in handled_rels
        ]
        lib_assets, lib_conflicts, _lib_reused, _lib_rewrites = _resolve_library_assets(
            library_rels,
            unpacked_path,
            target,
            on_conflict=on_conflict,
            asset_actions=asset_actions,
        )
        all_assets.extend(lib_assets)
        conflicts.extend(lib_conflicts)

    return {
        "closure": sorted(closure),
        "required_by": required_by(selected, manifest),
        "experiments": experiments,
        "conflicts": [item.to_dict() for item in conflicts],
        "blocking": [item.to_dict() for item in conflicts if item.blocking],
        "assets": [item["rel"] for item in all_assets],
    }


def commit_import(
    manifest: Mapping[str, Any],
    unpacked: Path | str,
    target_root: Path | str,
    *,
    selection: Optional[Iterable[str]] = None,
    exp_id_map: Optional[Mapping[str, str]] = None,
    on_conflict: str = "ask",
    skip: Optional[Iterable[str]] = None,
    asset_actions: Optional[Mapping[str, str]] = None,
) -> dict[str, Any]:
    """在同一计划上落盘；调用方负责持目标项目写锁。

    任一对象失败 → 回滚本次写出的全部内容，不留半条实验。
    """
    unpacked_path = Path(unpacked)
    target = Path(target_root).resolve()
    members = {str(item["key"]): item for item in manifest["members"]}
    selected = list(selection) if selection is not None else list(members.keys())
    closure = expand_closure(selected, manifest)
    skip_set = {str(item) for item in skip or ()}
    exp_map = {str(k): str(v) for k, v in (exp_id_map or {}).items()}

    store = get_project_store(target)
    project = store.load()
    taken = {
        "experiments": {entry.exp_id for entry in project.study.experiments},
        "plates": {plate.id for plate in store.list_plates()},
        "records": {item["record_id"] for item in list_experiment_records(target)},
        "analyses": {
            str(item.get("analysis_id"))
            for item in list_analyses(target)
            if item.get("analysis_id")
        },
    }

    written: dict[str, list[Any]] = {
        "experiments": [],
        "plates": [],
        "records": [],
        "analyses": [],
        "assets": [],
        "reagents": [],
        "compounds": [],
    }
    written_counts = {key: 0 for key in written}
    existing_reagents, existing_compounds = _existing_library(target)
    shared_reagent_ids: dict[str, str] = {}
    shared_compound_ids: dict[str, str] = {}
    created = {
        "experiments": [],
        "plates": [],
        "records": [],
        "analyses": [],
        "assets": [],
        "reagents": [],
        "compounds": [],
    }
    # 记录照片的 AssetRef 在全部对象落盘成功后统一登记（失败回滚时不会留下悬空引用）。
    photo_asset_refs: list[AssetRef] = []
    # b-1535：收集旧→新 实验 / 记录映射，落盘成功后合并记录归类。
    group_exp_map: dict[str, str] = {}
    group_record_map: dict[str, str] = {}
    imported_any = False
    handled_rels: set[str] = set()
    library_rewrites: dict[str, str] = {}
    library_asset_refs: list[AssetRef] = []
    exp_members = [
        item for item in members.values() if item["type"] == "experiment" and item["key"] in closure
    ]
    try:
        if not exp_members:
            plate_members = [
                item for item in members.values() if item["type"] == "plate" and item["key"] in closure
            ]
            if not plate_members:
                raise PackageError(
                    "所选内容不包含任何实验；导入需要至少一条实验（板 / 记录 / 分析都挂在实验下）"
                )
            # b-1549：纯板导入（无实验成员）：保存板并记录到 created['plates']（失败可回滚）。
            for member in plate_members:
                source_id = str(member["id"])
                if member["key"] in skip_set:
                    continue
                safe = _safe_id("plate", source_id, f"板 {source_id}")
                plate_path = _source_path(unpacked_path, f"{PLATES_DIR}/{safe}.json", f"板 {safe}")
                if not plate_path.is_file():
                    raise PackageError(f"包内缺少板文件：{PLATES_DIR}/{safe}.json")
                raw_plate = _read_json(plate_path)
                if not isinstance(raw_plate, dict):
                    raise PackageError(f"板文件不是对象：{safe}")
                plate = Plate.from_dict(raw_plate)
                if safe in taken["plates"]:
                    new_id = _unique_id(safe, taken["plates"])
                else:
                    taken["plates"].add(safe)
                    new_id = safe
                plate.id = new_id
                store.save_plate(plate)
                created["plates"].append(new_id)
                imported_any = True
        for member in exp_members:
            source_id = str(member["id"])
            if member["key"] in skip_set:
                continue
            requested = exp_map.get(source_id) or source_id
            if requested in taken["experiments"]:
                if on_conflict == "skip":
                    continue
                if on_conflict == "rename":
                    requested = _unique_id(requested, taken["experiments"])
                else:
                    raise PackageError(f"目标项目里已有实验 {requested}，请改名或跳过")
            source = _read_source(unpacked_path, source_id, closure, manifest)
            plan = plan_copy(
                source,
                new_exp_id=requested,
                taken_experiments=taken["experiments"] - {requested},
                taken_plates=taken["plates"],
                taken_records=taken["records"],
                taken_analyses=taken["analyses"],
                available_reagents=set(existing_reagents),
                available_entities=set(existing_compounds),
                existing_reagents=existing_reagents,
                existing_compounds=existing_compounds,
                reagent_id_map=shared_reagent_ids,
                compound_id_map=shared_compound_ids,
            )
            if plan.blocking:
                raise PackageError("; ".join(item.message for item in plan.blocking))
            group_exp_map[source_id] = requested
            for record in plan.records:
                src_rid = str(record.get("source_record_id") or "")
                dst_rid = str(record.get("record_id") or "")
                if src_rid and dst_rid:
                    group_record_map[src_rid] = dst_rid
            shared_compound_ids.update(plan.compound_ids)
            shared_reagent_ids.update(plan.reagent_ids)
            for item in plan.compounds:
                existing_compounds[str(item["id"])] = item
            for item in plan.reagents:
                existing_reagents[str(item["id"])] = item
            # 附件冲突先按逐项动作定下来（rename 会重写记录引用），再写记录。
            assets, asset_conflicts, reused_assets = _resolve_assets(
                plan,
                unpacked_path,
                target,
                on_conflict=on_conflict,
                asset_actions=asset_actions,
            )
            for conflict in asset_conflicts:
                if conflict.blocking:
                    raise PackageError(conflict.message)
            taken["experiments"].add(requested)
            taken["plates"].update(plan.plate_ids.values())
            taken["records"].update(plan.record_ids.values())
            taken["analyses"].update(plan.analysis_ids.values())

            for plate_dict in plan.plates:
                store.save_plate(Plate.from_dict(plate_dict))
                created["plates"].append(str(plate_dict["id"]))
            experiment_path = resolve_inside(target, f"{EXPERIMENTS_DIR}/{requested}.toxj")
            if experiment_path.exists():
                raise PackageError(f"实验文件已存在：{requested}.toxj")
            experiment = Experiment.from_dict(plan.experiment)
            issues = validate_experiment(experiment, filename=experiment_path.name)
            if issues:
                raise PackageError("; ".join(issue.message for issue in issues))
            write_json_atomic(experiment_path, experiment.to_dict())
            created["experiments"].append(requested)
            imported_any = True
            project.study.experiments.append(
                ExperimentIndex(
                    exp_id=requested,
                    type=experiment.purpose or experiment.type,
                    file=f"{EXPERIMENTS_DIR}/{requested}.toxj",
                    title=experiment.title,
                )
            )
            for item in plan.compounds:
                compound_id = _safe_id("reagent", item.get("id"), "化合物 id")
                rel = safe_member_path(f"{COMPOUNDS_DIR}/{compound_id}.json")
                destination = resolve_inside(target, rel)
                if destination.exists():
                    raise PackageError(f"化合物文件已存在：{compound_id}")
                write_json_atomic(destination, dict(item))
                created["compounds"].append(compound_id)
            reagent_refs = list(project.study.reagents or [])
            for item in plan.reagents:
                reagent_id = _safe_id("reagent", item.get("id"), "试剂 id")
                rel = safe_member_path(f"{REAGENTS_DIR}/{reagent_id}.json")
                destination = resolve_inside(target, rel)
                if destination.exists():
                    raise PackageError(f"试剂文件已存在：{reagent_id}")
                write_json_atomic(destination, dict(item))
                created["reagents"].append(reagent_id)
                if reagent_id not in reagent_refs:
                    reagent_refs.append(reagent_id)
            project.study.reagents = reagent_refs or None
            store.save(project)
            for record in plan.records:
                tables = record.get("tables") or []
                meta = record.get("meta") or {}
                record_id = write_experiment_record(
                    target,
                    meta,
                    tables[0]["rows"] if len(tables) == 1 else None,
                    record_id=record["record_id"],
                    variables=record.get("variables"),
                    formulas=record.get("formulas"),
                    tables=tables if len(tables) > 1 else None,
                    exclusions=record.get("exclusions"),
                    # b-1554：项目包导入保留 lc50 与 antioxidant（含 imports[]）。
                    lc50=meta.get("lc50"),
                    antioxidant=meta.get("antioxidant"),
                )
                created["records"].append(record_id)
            for analysis in plan.analyses:
                analysis_manifest = analysis["manifest"]
                _copy_analysis_directory(
                    unpacked_path,
                    target,
                    str(analysis["source_analysis_id"]),
                    analysis_manifest,
                )
                created["analyses"].append(str(analysis_manifest["analysis_id"]))
            photo_rels: set[str] = set()
            for record in plan.records:
                for item in (record.get("meta") or {}).get("photos") or []:
                    rel = item.get("path") if isinstance(item, dict) else None
                    if rel:
                        try:
                            photo_rels.add(safe_member_path(rel))
                        except PackageManifestError:
                            pass
            for asset in assets:
                asset["target"].parent.mkdir(parents=True, exist_ok=True)
                data = asset["source"].read_bytes()
                write_atomic(asset["target"], data)
                created["assets"].append(str(asset["target"]))
                if asset["rel"] in photo_rels:
                    photo_asset_refs.append(
                        AssetRef(
                            path=asset["rel"],
                            sha256=sha256_bytes(data),
                            kind="record_photo",
                            added_at=utc_iso(),
                        )
                    )
            # 目标已有同字节照片（复用分支）不重写文件，但仍要补登记 AssetRef，
            # 否则「文件在、引用丢」会与整条复制路径口径不一致（b-986）。重复追加
            # 由下方按 path 去重的落盘块挡住，保证幂等。
            for asset in reused_assets:
                handled_rels.add(asset["rel"])
                if asset["rel"] in photo_rels:
                    photo_asset_refs.append(
                        AssetRef(
                            path=asset["rel"],
                            sha256=sha256_bytes(asset["target"].read_bytes()),
                            kind="record_photo",
                            added_at=utc_iso(),
                        )
                    )
            for asset in assets:
                handled_rels.add(asset["rel"])
        # b-1543：素材库文件随实验导入（未被记录引用处理过的补齐）。
        if imported_any:
            library_rels = [
                rel for rel in _library_asset_rels(members, closure) if rel not in handled_rels
            ]
            lib_assets, lib_conflicts, lib_reused, lib_rewrites = _resolve_library_assets(
                library_rels,
                unpacked_path,
                target,
                on_conflict=on_conflict,
                asset_actions=asset_actions,
            )
            for conflict in lib_conflicts:
                if conflict.blocking:
                    raise PackageError(conflict.message)
            for asset in lib_assets:
                asset["target"].parent.mkdir(parents=True, exist_ok=True)
                data = asset["source"].read_bytes()
                write_atomic(asset["target"], data)
                created["assets"].append(str(asset["target"]))
                library_asset_refs.append(
                    AssetRef(
                        path=asset["rel"],
                        sha256=sha256_bytes(data),
                        kind="library_asset",
                        added_at=utc_iso(),
                    )
                )
            for asset in lib_reused:
                library_asset_refs.append(
                    AssetRef(
                        path=asset["rel"],
                        sha256=sha256_bytes(asset["target"].read_bytes()),
                        kind="library_asset",
                        added_at=utc_iso(),
                    )
                )
            library_rewrites.update(lib_rewrites)
    except BaseException:
        _rollback(target, store, created)
        raise

    # b-1535：把包内 record_groups.json 的归类按新实验 / 记录 id 合并进目标项目。
    groups_source = unpacked_path / RECORD_GROUPS_FILE
    if groups_source.is_file() and group_record_map:
        from . import record_groups as groups_store

        source_groups = groups_store.normalize_record_groups(_read_json(groups_source))
        target_groups = groups_store.read_record_groups(target)
        existing_ids = {g["id"] for g in target_groups["groups"]}
        group_id_map: dict[str, str] = {}
        import secrets as _secrets

        def _fresh_gid() -> str:
            while True:
                candidate = f"g-{_secrets.token_hex(5)}"
                if candidate not in existing_ids:
                    existing_ids.add(candidate)
                    return candidate

        for group in source_groups["groups"]:
            new_exp = group_exp_map.get(group["experiment"])
            if not new_exp:
                continue
            new_gid = _fresh_gid()
            group_id_map[group["id"]] = new_gid
            same_exp = [g for g in target_groups["groups"] if g["experiment"] == new_exp]
            target_groups["groups"].append(
                {
                    "id": new_gid,
                    "experiment": new_exp,
                    "name": group["name"],
                    "order": max((g["order"] for g in same_exp), default=-1) + 1,
                }
            )
        for old_rid, old_gid in source_groups["assignments"].items():
            new_rid = group_record_map.get(old_rid)
            new_gid = group_id_map.get(old_gid)
            if new_rid and new_gid:
                target_groups["assignments"][new_rid] = new_gid
        if group_id_map:
            groups_store.write_record_groups(target, target_groups)

    # b-1543：合并包内 asset_folders.json（素材库归类 / 别名 / 移出）；文件夹 id 重新分配。
    folders_source = unpacked_path / ASSET_FOLDERS_FILE
    if folders_source.is_file() and imported_any:
        from . import asset_folders as asset_folders_store

        source_sidecar = asset_folders_store.normalize_asset_folders(
            _read_json(folders_source)
        )
        target_sidecar = asset_folders_store.read_asset_folders(target)
        existing_folder_ids = {f["id"] for f in target_sidecar["folders"]}
        folder_id_map: dict[str, str] = {}
        for folder in source_sidecar["folders"]:
            new_id = asset_folders_store._new_folder_id(existing_folder_ids)
            existing_folder_ids.add(new_id)
            folder_id_map[folder["id"]] = new_id
            same_cat = [
                f for f in target_sidecar["folders"] if f["category"] == folder["category"]
            ]
            target_sidecar["folders"].append(
                {
                    "id": new_id,
                    "name": folder["name"],
                    "category": folder["category"],
                    "order": max((f["order"] for f in same_cat), default=-1) + 1,
                }
            )
        for rel, folder_id in source_sidecar["assignments"].items():
            mapped = folder_id_map.get(folder_id)
            new_rel = library_rewrites.get(rel, rel)
            if mapped and new_rel:
                target_sidecar["assignments"][new_rel] = mapped
        for rel, alias in source_sidecar["aliases"].items():
            target_sidecar["aliases"][library_rewrites.get(rel, rel)] = alias
        for rel in source_sidecar["removed"]:
            new_rel = library_rewrites.get(rel, rel)
            if new_rel not in target_sidecar["removed"]:
                target_sidecar["removed"].append(new_rel)
        if folder_id_map or source_sidecar["aliases"] or source_sidecar["removed"]:
            asset_folders_store.write_asset_folders(target, target_sidecar)

    photo_asset_refs.extend(library_asset_refs)
    if photo_asset_refs:
        project = store.load()
        existing = list(project.study.assets or [])
        known = {getattr(item, "path", None) for item in existing}
        changed = False
        for ref in photo_asset_refs:
            if ref.path not in known:
                existing.append(ref)
                known.add(ref.path)
                changed = True
        if changed:
            project.study.assets = existing
            store.save(project)

    for key in written_counts:
        written_counts[key] = len(created[key])
    return {
        "written": True,
        "written_counts": written_counts,
        "experiments": created["experiments"],
        "plates": created["plates"],
        "records": created["records"],
        "analyses": created["analyses"],
        "reagents": created["reagents"],
        "compounds": created["compounds"],
    }


def _copy_analysis_directory(
    source_root: Path,
    target_root: Path,
    source_id: str,
    manifest: Mapping[str, Any],
) -> None:
    source_id = _safe_id("analysis", source_id, "分析 source id")
    target_id = _safe_id("analysis", manifest.get("analysis_id"), "分析目标 id")
    analysis_dir = target_root / ANALYSIS_DIR
    destination = analysis_dir / target_id
    if destination.exists():
        raise PackageError(f"分析目录已存在：{target_id}")
    staging = analysis_dir / f".staging-{target_id}"
    _remove_tree_force(staging)
    staging.mkdir(parents=True, exist_ok=True)
    try:
        for item in manifest.get("artifacts") or []:
            relative = safe_member_path(item.get("path") or item.get("name") or "")
            source_file = _source_path(
                source_root,
                f"{ANALYSIS_DIR}/{source_id}/{relative}",
                f"分析 {source_id} 的产物",
            )
            target = staging / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(source_file.read_bytes())
        write_json_atomic(staging / "manifest.json", dict(manifest))
        os.rename(staging, destination)
    except BaseException:
        _remove_tree_force(staging)
        raise


def _remove_tree_force(path: Path) -> None:
    if not path.exists():
        return
    for base, _dirs, files in os.walk(path):
        for name in files:
            try:
                os.chmod(os.path.join(base, name), 0o666)
            except OSError:
                pass
    shutil.rmtree(path, ignore_errors=True)


def _rollback(target: Path, store: Any, created: Mapping[str, list[Any]]) -> None:
    for reagent_id in created.get("reagents") or []:
        try:
            resolved = resolve_inside(target, f"{REAGENTS_DIR}/{reagent_id}.json")
            resolved.unlink(missing_ok=True)
        except (OSError, StorageError, PathEscape):
            pass
    for compound_id in created.get("compounds") or []:
        try:
            resolved = resolve_inside(target, f"{COMPOUNDS_DIR}/{compound_id}.json")
            resolved.unlink(missing_ok=True)
        except (OSError, StorageError, PathEscape):
            pass
    for path in created.get("assets") or []:
        try:
            Path(path).unlink(missing_ok=True)
        except OSError:
            pass
    for analysis_id in created.get("analyses") or []:
        _remove_tree_force(target / ANALYSIS_DIR / str(analysis_id))
    for record_id in created.get("records") or []:
        _remove_tree_force(target / RECORDS_DIR / str(record_id))
    for plate_id in created.get("plates") or []:
        try:
            (target / PLATES_DIR / f"{plate_id}.json").unlink(missing_ok=True)
        except OSError:
            pass
    for exp_id in created.get("experiments") or []:
        try:
            (target / EXPERIMENTS_DIR / f"{exp_id}.toxj").unlink(missing_ok=True)
        except OSError:
            pass
    try:
        project = store.load()
        before_exps = len(project.study.experiments)
        done = set(created.get("experiments") or [])
        project.study.experiments = [
            entry for entry in project.study.experiments if entry.exp_id not in done
        ]
        done_reagents = set(created.get("reagents") or [])
        prior_reagents = list(project.study.reagents or [])
        project.study.reagents = [
            item for item in prior_reagents if str(item) not in done_reagents
        ] or None
        changed = (
            len(project.study.experiments) != before_exps
            or len(project.study.reagents or []) != len(prior_reagents)
        )
        if changed:
            store.save(project)
    except Exception:
        pass


__all__ = [
    "PackageError",
    "build_package",
    "collect_package",
    "commit_import",
    "plan_import",
    "preview_package",
    "scan_package",
]
