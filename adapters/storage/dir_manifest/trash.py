"""实验删除与两级回收站（b-799）。

设计口径（用户 2026-12-08 拍板「全量两级回收站」）：

- **一级**：项目内 ``<root>/trash/<trash_id>/``。删除 = 把实验本体与勾选的关联项
  ``os.rename`` 进这里，并写 ``trash.json`` 清单。**永不自动清理**，可恢复。
- **二级**：操作系统回收站。只有用户在回收站视图点「删除所选」时才把整个
  ``trash/<trash_id>/`` 目录送进系统回收站（``TrashPort``）。送不进去就留在项目
  回收站，**应用内没有物理删除路径**。

为什么放项目根内：``resolve_inside`` / ``to_posix_rel`` 以项目根为硬边界
（08 §1.4），放项目旁只能存绝对路径或 ``..``，会被路径校验拒绝。放项目内还让
``os.rename`` 天然同卷（不会 ``OSError EXDEV``）。

失败顺序：**文件先进 trash、索引后改**（:func:`trash_experiment` 只改内存里的
``Project``，由调用方在文件就位后 ``store.save``）。中途失败最坏是「实验已不在树里
但文件安全躺在 trash」，可恢复；反序会留下「索引有项、文件没了」的硬悬空。

失败路径**绝不物理删除用户数据**（b-802）：写清单 / 改名中途异常时，先把已移入的
项搬回原位；搬不回去（磁盘满 / 占用）就把 staging 留成**可见**的 partial 条目，
清单尽力写，连清单都写不动也让 ``list_entries`` 按残留目录把它列出来。恢复成功也
**不在 save 之前删条目**——调用方 ``store.save`` 成功后再调 :func:`finalize_restored`
清清单与空壳目录；save 失败则调 :func:`rollback_restore` 把文件搬回 trash。

清单里**原路径与 trash 内路径都显式写出**，恢复时两边都过 ``resolve_inside``，
不靠剥前缀反推原位。
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Callable, Optional

from core.design.objects import AssetRef, ExperimentIndex

from .atomic import sha256_file, utc_iso, utc_stamp, write_atomic, write_json_atomic
from .errors import PathEscape, StorageError
from .experiment_records import list_experiment_records, read_experiment_record
from .paths import resolve_inside
from .undo import undo_path

TRASH_DIR = "trash"
MANIFEST_NAME = "trash.json"
SCHEMA_VERSION = "1.0"
KIND = "trash_entry"

EXPERIMENTS_DIR = "experiments"
PLATES_DIR = "plates"
RECORDS_DIR = "records"
RUNS_DIR = "runs"
ANALYSIS_DIR = "analysis"
ASSETS_DIR = "assets"
RAW_DIR = "assets/raw"
EXPORTS_DIR = "assets/exports"

#: run 清单文件名（08 §5 / 12 §8 用 ``manifest.json``；读侧两种都认）。
_RUN_MANIFESTS = ("manifest.json", "run.manifest.json")

_TRASH_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
#: 目录名；比 ``trash_id`` 多允许一个前导点，好让失败残留的 ``.staging-*``
#: 也能被列出 / 恢复 / 送系统回收站（b-802）。
_ENTRY_NAME_RE = re.compile(r"^\.?[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_EXP_COMPONENT_RE = re.compile(r"[^A-Za-z0-9_.-]+")


class TrashError(StorageError):
    """回收站操作的输入错误（非法 trash_id / 清单损坏）。"""

    code = "E_USAGE"


# --------------------------------------------------------------------------- #
# 路径 / 清单基础
# --------------------------------------------------------------------------- #
def trash_root(root: Path | str) -> Path:
    return Path(root).resolve() / TRASH_DIR


def validate_trash_id(trash_id: Any) -> str:
    if not isinstance(trash_id, str) or not _TRASH_ID_RE.match(trash_id):
        raise TrashError(f"非法回收站条目 id：{trash_id!r}")
    return trash_id


def _resolve_entry_dir(root_path: Path, name: Any) -> Path:
    """把条目目录名解析成 trash 下的路径；允许 ``.staging-*`` 失败残留。"""
    if not isinstance(name, str) or not _ENTRY_NAME_RE.match(name) or name in (".", ".."):
        raise TrashError(f"非法回收站条目 id：{name!r}")
    return resolve_inside(root_path, f"{TRASH_DIR}/{name}")


def _read_json(path: Path) -> Optional[Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _exp_component(exp_id: str) -> str:
    return _EXP_COMPONENT_RE.sub("_", str(exp_id)) or "exp"


def ensure_gitignore(root: Path | str) -> None:
    """把 ``trash/`` 加进项目 ``.gitignore``（用户拍板：回收站不进版本库）。

    只追加、不改写已有行；已存在则不动作。老项目首次删除时惰性执行。
    """
    path = Path(root).resolve() / ".gitignore"
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        text = ""
    except OSError:
        return
    lines = {line.strip() for line in text.splitlines()}
    if "trash/" in lines or "/trash/" in lines:
        return
    if text and not text.endswith(("\n", "\r")):
        text += "\n"
    write_atomic(path, (text + "trash/\n").encode("utf-8"))


def read_entry(root: Path | str, trash_id: str) -> Optional[dict[str, Any]]:
    """读 ``trash/<id>/trash.json``；不存在 / 坏清单返回 ``None``。"""
    try:
        directory = _resolve_entry_dir(Path(root).resolve(), trash_id)
    except (PathEscape, TrashError):
        return None
    manifest = _read_json(directory / MANIFEST_NAME)
    return manifest if isinstance(manifest, dict) else None


def _find_entry(project: Any, exp_id: str) -> ExperimentIndex:
    entry = next((e for e in project.study.experiments if e.exp_id == exp_id), None)
    if entry is None:
        raise TrashError(f"实验不存在：{exp_id}")
    return entry


def _read_experiment_data(root: Path, entry: ExperimentIndex) -> dict[str, Any]:
    try:
        path = resolve_inside(root, entry.file)
    except PathEscape:
        return {}
    data = _read_json(path)
    return data if isinstance(data, dict) else {}


# --------------------------------------------------------------------------- #
# 关联项扫描（弹窗与删除共用）
# --------------------------------------------------------------------------- #
def _record_details(root: Path) -> list[dict[str, Any]]:
    """全部记录（含历史版本）的关键字段与引用，供交叉引用判断。"""
    current = {item["record_id"] for item in list_experiment_records(root)}
    details: list[dict[str, Any]] = []
    for item in list_experiment_records(root, include_history=True):
        record_id = item["record_id"]
        record = read_experiment_record(root, record_id) or {}
        payload = record.get("payload") or {}
        refs = payload.get("refs") if isinstance(payload.get("refs"), dict) else {}
        details.append(
            {
                "record_id": record_id,
                "experiment": item.get("experiment"),
                "is_current": record_id in current,
                "path": f"{RECORDS_DIR}/{record_id}",
                "refs_records": [str(x) for x in refs.get("records") or []],
                # 用整段 payload 做包含判断：refs.raw / photos / 未知字段都能命中。
                "payload_text": json.dumps(payload, ensure_ascii=False),
            }
        )
    return details


def _collect_plates(
    root: Path, project: Any, entry: ExperimentIndex
) -> list[dict[str, Any]]:
    exp_data = _read_experiment_data(root, entry)
    plate_ids = [str(pid) for pid in exp_data.get("plate_ids") or [] if pid]
    owners: dict[str, set[str]] = {}
    for other in project.study.experiments:
        other_data = _read_experiment_data(root, other)
        for pid in other_data.get("plate_ids") or []:
            owners.setdefault(str(pid), set()).add(str(other.exp_id))
    plates: list[dict[str, Any]] = []
    for pid in plate_ids:
        rel = f"{PLATES_DIR}/{pid}.json"
        referenced_by = sorted(owners.get(pid, set()) - {str(entry.exp_id)})
        plates.append(
            {
                "id": pid,
                "path": rel,
                "exists": resolve_inside(root, rel).is_file(),
                "referenced_by": referenced_by,
                "shared": bool(referenced_by),
            }
        )
    return plates


def _collect_runs(root: Path, exp_id: str) -> list[dict[str, Any]]:
    runs_dir = root / RUNS_DIR
    if not runs_dir.is_dir():
        return []
    runs: list[dict[str, Any]] = []
    for path in sorted(runs_dir.iterdir()):
        if not path.is_dir() or path.name.startswith("."):
            continue
        manifest = None
        for name in _RUN_MANIFESTS:
            manifest = _read_json(path / name)
            if isinstance(manifest, dict):
                break
        if not isinstance(manifest, dict):
            continue
        if str(manifest.get("exp_id") or "") != exp_id:
            continue
        runs.append({"run_id": path.name, "path": f"{RUNS_DIR}/{path.name}"})
    return runs


def _run_belongs_to(root: Path, run_id: str, exp_id: str) -> bool:
    """``runs/<run_id>/manifest.json`` 的 ``exp_id`` 是否等于该实验（b-802）。

    运行目录可能已被移走（此时清单读不到）；调用方再用 ``trashed_runs`` 兜底。
    """
    try:
        base = resolve_inside(root, f"{RUNS_DIR}/{run_id}")
    except PathEscape:
        return False
    for name in _RUN_MANIFESTS:
        manifest = _read_json(base / name)
        if isinstance(manifest, dict):
            return str(manifest.get("exp_id") or "") == exp_id
    return False


def _collect_analysis(root: Path, exp_id: str) -> list[dict[str, Any]]:
    directory = root / ANALYSIS_DIR
    if not directory.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for path in sorted(directory.iterdir()):
        if not path.is_dir() or path.name.startswith("."):
            continue
        manifest = _read_json(path / "manifest.json")
        if not isinstance(manifest, dict):
            continue
        if str(manifest.get("experiment") or "") != exp_id:
            continue
        items.append(
            {
                "analysis_id": path.name,
                "path": f"{ANALYSIS_DIR}/{path.name}",
                "record_ids": [str(x) for x in manifest.get("record_ids") or []],
            }
        )
    return items


def _collect_assets(root: Path, exp_id: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    raw_dir = root / ASSETS_DIR / "raw" / exp_id
    if raw_dir.is_dir():
        for path in sorted(raw_dir.rglob("*")):
            if path.is_file():
                items.append(
                    {"path": path.relative_to(root).as_posix(), "kind": "raw"}
                )
    exports_dir = root / EXPORTS_DIR
    if exports_dir.is_dir():
        for path in sorted(exports_dir.glob(f"{exp_id}-*")):
            if path.is_file():
                items.append(
                    {"path": path.relative_to(root).as_posix(), "kind": "export"}
                )
    return items


def experiment_attachments(
    root: Path | str, project: Any, exp_id: str
) -> dict[str, Any]:
    """删除弹窗要列的全部关联项：计数 + 明细 + 交叉引用标记。"""
    root_path = Path(root).resolve()
    entry = _find_entry(project, exp_id)
    experiment_path = resolve_inside(root_path, entry.file)

    plates = _collect_plates(root_path, project, entry)
    records = [item for item in _record_details(root_path) if item["experiment"] == exp_id]
    record_ids = {item["record_id"] for item in records}
    runs = _collect_runs(root_path, exp_id)
    analyses = _collect_analysis(root_path, exp_id)
    assets = _collect_assets(root_path, exp_id)
    undo_file = undo_path(root_path, exp_id)

    # 交叉引用：别的记录引用本实验的记录 / 资产；别的分析引用本实验的记录。
    other_records = [
        item for item in _record_details(root_path) if item["experiment"] != exp_id
    ]
    for record in records:
        armed = [
            other["record_id"]
            for other in other_records
            if record["record_id"] in other["refs_records"]
        ]
        armed += [
            analysis["analysis_id"]
            for analysis in analyses
            if record["record_id"] in analysis["record_ids"]
        ]
        record["referenced_by"] = armed
        record.pop("payload_text", None)
    for asset in assets:
        asset["referenced_by"] = [
            other["record_id"]
            for other in other_records
            if asset["path"] in other["payload_text"]
        ]

    return {
        "exp_id": entry.exp_id,
        "exp_title": entry.title,
        "file": entry.file,
        "file_exists": experiment_path.is_file(),
        "plates": plates,
        "records": records,
        "runs": runs,
        "analysis": analyses,
        "assets": assets,
        "undo": {"path": _relative(root_path, undo_file), "exists": undo_file.is_file()},
        "counts": {
            "plates": len(plates),
            "records_current": sum(1 for item in records if item["is_current"]),
            "records_history": sum(1 for item in records if not item["is_current"]),
            "runs": len(runs),
            "analysis": len(analyses),
            "assets": len(assets),
            "undo": 1 if undo_file.is_file() else 0,
        },
    }


def _relative(root: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return ""


# --------------------------------------------------------------------------- #
# 删除
# --------------------------------------------------------------------------- #
def _new_trash_id(root: Path, exp_id: str) -> str:
    base = f"{utc_stamp()}-{_exp_component(exp_id)}"
    for _attempt in range(16):
        trash_id = base if _attempt == 0 else f"{base}-{os.urandom(3).hex()}"
        if not (root / TRASH_DIR / trash_id).exists():
            return trash_id
    raise StorageError("回收站条目 id 连续冲突，放弃删除")


def _remove_manifest_and_empty_dirs(directory: Path) -> None:
    """只删清单文件与**空目录**——清单是本模块派生状态，空目录不含用户数据。

    非空目录（还有用户文件）一律原样保留；连清单都在这里只是 ``unlink``，不递归。
    """
    if not directory.is_dir():
        return
    manifest = directory / MANIFEST_NAME
    try:
        if manifest.is_file():
            manifest.unlink()
    except OSError:
        return  # 清单删不掉就别继续动目录
    for path in sorted(directory.rglob("*"), key=lambda item: len(item.parts), reverse=True):
        try:
            if path.is_dir():
                path.rmdir()  # 非空会抛 OSError，捕获后保留
        except OSError:
            continue
    try:
        directory.rmdir()
    except OSError:
        pass


def _rollback_moves(
    root_path: Path, staging_rel: str, moved: list[dict[str, Any]]
) -> list[str]:
    """把已移入 staging 的项搬回原位；返回搬不回去的项（``path: reason``）。

    :func:`trash_experiment` 失败时先走这条：只要都搬得回去，trash 里就只剩空壳，
    删空壳不会碰到用户数据。
    """
    errors: list[str] = []
    for item in reversed(moved):
        try:
            src = resolve_inside(root_path, f"{staging_rel}/{item['path']}")
            dst = resolve_inside(root_path, item["path"])
        except (PathEscape, KeyError, TypeError) as exc:
            errors.append(f"{item.get('path', '?')}: {exc}")
            continue
        try:
            if not src.exists():
                errors.append(f"{item['path']}: staging_missing")
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            os.rename(src, dst)
        except OSError as exc:
            errors.append(f"{item['path']}: {exc}")
    return errors


def _finalize_partial(
    root_path: Path,
    staging: Path,
    staging_rel: str,
    trash_id: str,
    manifest: Optional[dict[str, Any]],
    entry: ExperimentIndex,
    position: int,
    project: Any,
    moved: list[dict[str, Any]],
    rollback_errors: list[str],
) -> None:
    """回滚搬不回去时，把 staging 留成**可见**的 partial 条目（b-802）。

    数据必须留在某处且能被 ``list_entries`` 列出。清单尽力写；写不成也把目录改成
    非点开头（可见）；连改名都不行就保持 ``.staging-*``，``list_entries`` 会按内容
    把它列出来。
    """
    if not isinstance(manifest, dict):
        manifest = {
            "schema_version": SCHEMA_VERSION,
            "kind": KIND,
            "trash_id": trash_id,
            "deleted_at": utc_iso(),
            "deleted_by": "toxlib",
            "exp_id": entry.exp_id,
            "exp_title": entry.title,
            "exp_index": entry.to_dict(),
            "exp_position": position,
            "study_latest_run_id_before": project.study.latest_run_id,
            "items": [],
            "assets_removed": [],
            "status": "partial",
            "pending_moves": [],
            "restored_at": None,
        }
    kept: list[dict[str, Any]] = []
    for item in moved:
        try:
            still_there = resolve_inside(root_path, f"{staging_rel}/{item['path']}").exists()
        except PathEscape:
            still_there = False
        if still_there:
            kept.append(item)
    manifest["items"] = kept
    manifest["status"] = "partial"
    manifest["aborted"] = True
    manifest["rollback_errors"] = rollback_errors
    try:
        write_json_atomic(staging / MANIFEST_NAME, manifest)
    except BaseException:
        pass  # 清单写不动也要让目录可见；list_entries 会按内容列出
    final = resolve_inside(root_path, f"{TRASH_DIR}/{trash_id}")
    try:
        os.rename(staging, final)
    except OSError:
        # 连改名都不行：把清单里的 trashed 指回 .staging-* 实位，保证还能恢复。
        for item in kept:
            item["trashed"] = f"{staging_rel}/{item['path']}"
        try:
            write_json_atomic(staging / MANIFEST_NAME, manifest)
        except BaseException:
            pass


def trash_experiment(
    root: Path | str,
    project: Any,
    exp_id: str,
    *,
    include_plates: Optional[list[str]] = None,
    records: str = "current",
    runs: bool = False,
    analysis: bool = False,
    assets: bool = False,
    undo: bool = True,
    deleted_by: str = "",
) -> tuple[Any, dict[str, Any]]:
    """把实验（本体 + 勾选的关联项）移进项目回收站。

    返回 ``(project, report)``；``project`` 是**内存里已移除该实验**的对象，调用方
    负责 ``store.save(project)``（文件已经先就位，这是提交点）。
    """
    root_path = Path(root).resolve()
    entry = _find_entry(project, exp_id)
    position = next(
        (
            index
            for index, item in enumerate(project.study.experiments)
            if item.exp_id == exp_id
        ),
        0,
    )
    attachments = experiment_attachments(root_path, project, exp_id)

    selected_plates = [str(pid) for pid in (include_plates or [])]
    record_mode = (records or "current").lower()
    if record_mode not in ("current", "all", "none"):
        raise TrashError(f"records 只能是 current / all / none：{records!r}")

    # (type, path, is_dir) —— 实验本体固定第一项。
    planned: list[dict[str, Any]] = [
        {"type": "experiment", "path": entry.file, "is_dir": False}
    ]
    plate_paths = {item["id"]: item["path"] for item in attachments["plates"]}
    for plate_id in selected_plates:
        if plate_id not in plate_paths:
            raise TrashError(f"板不属于该实验：{plate_id}")
        planned.append(
            {"type": "plate", "path": plate_paths[plate_id], "is_dir": False}
        )
    if record_mode != "none":
        for item in attachments["records"]:
            if record_mode == "current" and not item["is_current"]:
                continue
            planned.append(
                {"type": "record", "path": item["path"], "is_dir": True}
            )
    if runs:
        for item in attachments["runs"]:
            planned.append({"type": "run", "path": item["path"], "is_dir": True})
    if analysis:
        for item in attachments["analysis"]:
            planned.append(
                {"type": "analysis", "path": item["path"], "is_dir": True}
            )
    asset_paths: set[str] = set()
    if assets:
        for item in attachments["assets"]:
            asset_paths.add(item["path"])
            planned.append(
                {"type": "asset", "path": item["path"], "is_dir": False, "kind": item["kind"]}
            )
    undo_rel = attachments["undo"]["path"]
    if undo and attachments["undo"]["exists"]:
        planned.append({"type": "undo", "path": undo_rel, "is_dir": False})

    ensure_gitignore(root_path)
    trash_id = _new_trash_id(root_path, exp_id)
    staging_rel = f"{TRASH_DIR}/.staging-{trash_id}"
    staging = resolve_inside(root_path, staging_rel)
    staging.mkdir(parents=True, exist_ok=True)

    moved: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []
    trashed_runs: set[str] = set()
    manifest: Optional[dict[str, Any]] = None
    try:
        for item in planned:
            src_rel = item["path"]
            try:
                src = resolve_inside(root_path, src_rel)
            except PathEscape as exc:
                pending.append({"type": item["type"], "path": src_rel, "reason": str(exc)})
                continue
            if not src.exists():
                pending.append(
                    {"type": item["type"], "path": src_rel, "reason": "not_found"}
                )
                continue
            # 清单写**最终**位置（staging 只是过程目录，rename 后就是 trash/<id>/）。
            trashed_rel = f"{TRASH_DIR}/{trash_id}/{src_rel}"
            dst = resolve_inside(root_path, f"{staging_rel}/{src_rel}")
            dst.parent.mkdir(parents=True, exist_ok=True)
            digest = None
            if not item["is_dir"] and src.is_file():
                try:
                    digest = sha256_file(src)
                except OSError:
                    digest = None
            try:
                os.rename(src, dst)
            except OSError as exc:
                # 目录被占用 / 杀软扫描 / 只读文件：逐项转 partial，不拖垮整次。
                pending.append(
                    {"type": item["type"], "path": src_rel, "reason": str(exc)}
                )
                continue
            record_item: dict[str, Any] = {
                "type": item["type"],
                "path": src_rel,
                "trashed": trashed_rel,
                "is_dir": bool(item["is_dir"]),
            }
            if digest:
                record_item["sha256"] = digest
            if item.get("kind"):
                record_item["kind"] = item["kind"]
            moved.append(record_item)
            if item["type"] == "run":
                trashed_runs.add(src.name)

        assets_removed = [
            asset.to_dict()
            for asset in (project.study.assets or [])
            if asset.path in asset_paths
        ]
        manifest: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "kind": KIND,
            "trash_id": trash_id,
            "deleted_at": utc_iso(),
            "deleted_by": deleted_by or "toxlib",
            "exp_id": entry.exp_id,
            "exp_title": entry.title,
            "exp_index": entry.to_dict(),
            "exp_position": position,
            "study_latest_run_id_before": project.study.latest_run_id,
            "items": moved,
            "assets_removed": assets_removed,
            "status": "partial" if pending or len(moved) < len(planned) else "complete",
            "pending_moves": pending,
            "restored_at": None,
        }
        write_json_atomic(staging / MANIFEST_NAME, manifest)
        final = resolve_inside(root_path, f"{TRASH_DIR}/{trash_id}")
        os.rename(staging, final)
    except BaseException:
        # **失败路径绝不物理删除用户数据**（b-802）：先尝试把已移入的项搬回原位。
        rollback_errors = _rollback_moves(root_path, staging_rel, moved)
        if not rollback_errors:
            # 全部搬回 → staging 只剩清单/空壳，删清单 + 空目录不会碰到用户数据。
            _remove_manifest_and_empty_dirs(staging)
            raise
        # 搬不回去（磁盘满 / 占用）：留成可见 partial 条目，保证可列出、可恢复。
        _finalize_partial(
            root_path,
            staging,
            staging_rel,
            trash_id,
            manifest,
            entry,
            position,
            project,
            moved,
            rollback_errors,
        )
        raise

    # 提交点：索引后改（文件已安全在 trash）。
    project.study.experiments = [
        item for item in project.study.experiments if item.exp_id != exp_id
    ]
    # b-802：按**实验归属**清 latest_run_id，而不是按 run 是否被带走。
    # GUI 默认不勾运行，旧逻辑会让 study.latest_run_id 指向已删实验的 run。
    latest = project.study.latest_run_id
    if latest and (
        latest in trashed_runs
        or latest == getattr(entry, "latest_run_id", None)
        or _run_belongs_to(root_path, latest, exp_id)
    ):
        project.study.latest_run_id = None
    if asset_paths and project.study.assets:
        project.study.assets = [
            asset for asset in project.study.assets if asset.path not in asset_paths
        ]

    report = {
        "trash_id": trash_id,
        "status": manifest["status"],
        "moved": [item["path"] for item in moved],
        "pending": pending,
        "items": len(moved),
    }
    return project, report


# --------------------------------------------------------------------------- #
# 恢复
# --------------------------------------------------------------------------- #
def restore_entries(
    root: Path | str, project: Any, trash_ids: list[str]
) -> tuple[Any, dict[str, Any]]:
    """按清单把条目移回原位并重建索引。冲突的条目**整条不动**、不覆盖。"""
    root_path = Path(root).resolve()
    restored: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    missing: list[str] = []

    for raw_id in trash_ids or []:
        try:
            trash_id = str(raw_id)
            _resolve_entry_dir(root_path, trash_id)
        except (TrashError, PathEscape):
            missing.append(str(raw_id))
            continue
        manifest = read_entry(root_path, trash_id)
        if manifest is None:
            missing.append(trash_id)
            continue
        exp_id = str(manifest.get("exp_id") or "")
        existing_index = next(
            (item for item in project.study.experiments if item.exp_id == exp_id), None
        )
        replace_dangling = False
        if existing_index is not None:
            try:
                dangling = not resolve_inside(root_path, existing_index.file).is_file()
            except (PathEscape, OSError):
                dangling = True
            if dangling:
                # 索引有项、文件没了（提交点失败留下的硬悬空）：恢复时替换坏索引，
                # 而不是把用户挡在 exp_exists 外面（b-802）。
                replace_dangling = True
            else:
                conflicts.append(
                    {
                        "trash_id": trash_id,
                        "reason": "exp_exists",
                        "message": f"实验已在项目里：{exp_id}；先改名或删除现有实验再恢复",
                    }
                )
                continue

        items = manifest.get("items") or []
        problems: list[dict[str, Any]] = []
        for item in items:
            try:
                src = resolve_inside(root_path, item["trashed"])
                dst = resolve_inside(root_path, item["path"])
            except (PathEscape, KeyError, TypeError):
                problems.append({"path": str(item), "reason": "invalid_path"})
                continue
            if not src.exists():
                problems.append({"path": item["path"], "reason": "trashed_missing"})
            elif dst.exists():
                problems.append({"path": item["path"], "reason": "target_exists"})
        if problems:
            conflicts.append(
                {"trash_id": trash_id, "reason": "conflict", "items": problems}
            )
            continue

        moved: list[str] = []
        try:
            for item in items:
                src = resolve_inside(root_path, item["trashed"])
                dst = resolve_inside(root_path, item["path"])
                dst.parent.mkdir(parents=True, exist_ok=True)
                os.rename(src, dst)
                moved.append(item["path"])
        except OSError as exc:
            # 中途失败：把已移动的尽量搬回去，保持条目完整可重试。
            rollback_errors: list[str] = []
            for rel in reversed(moved):
                try:
                    item = next(x for x in items if x["path"] == rel)
                    os.rename(
                        resolve_inside(root_path, item["path"]),
                        resolve_inside(root_path, item["trashed"]),
                    )
                except (OSError, StopIteration, PathEscape) as rollback_exc:
                    rollback_errors.append(f"{rel}: {rollback_exc}")
            conflicts.append(
                {
                    "trash_id": trash_id,
                    "reason": "move_failed",
                    "message": str(exc),
                    "rollback_errors": rollback_errors,
                }
            )
            continue

        index = manifest.get("exp_index") or {}
        new_entry = ExperimentIndex.from_dict(dict(index))
        if replace_dangling:
            project.study.experiments = [
                item for item in project.study.experiments if item.exp_id != exp_id
            ]
        position = int(manifest.get("exp_position") or 0)
        position = max(0, min(position, len(project.study.experiments)))
        project.study.experiments.insert(position, new_entry)
        if (
            not project.study.latest_run_id
            and manifest.get("study_latest_run_id_before")
        ):
            project.study.latest_run_id = manifest.get("study_latest_run_id_before")
        restored_assets = [
            AssetRef.from_dict(asset)
            for asset in manifest.get("assets_removed") or []
            if isinstance(asset, dict) and asset.get("path")
        ]
        if restored_assets:
            existing = {asset.path for asset in (project.study.assets or [])}
            revived = [a for a in restored_assets if a.path not in existing]
            if revived:
                project.study.assets = list(project.study.assets or []) + revived

        # 条目**先不删**：调用方 ``store.save`` 是提交点，save 成功后再
        # :func:`finalize_restored` 清清单与空壳；save 失败则 :func:`rollback_restore`
        # 把文件搬回 trash。这样坏不了「索引已恢复、条目却没了」。
        restored.append(
            {
                "trash_id": trash_id,
                "exp_id": exp_id,
                "moved": moved,
            }
        )

    return project, {"restored": restored, "conflicts": conflicts, "missing": missing}


def rollback_trash(root: Path | str, trash_id: str) -> dict[str, Any]:
    """提交点（``store.save``）失败后回滚删除：把条目里的项搬回原位。

    只有全部搬回才删清单与空壳；否则条目**原样保留**，用户仍可从回收站恢复。
    返回 ``{trash_id, rolled_back, errors}``。
    """
    root_path = Path(root).resolve()
    manifest = read_entry(root_path, trash_id)
    if manifest is None:
        return {"trash_id": str(trash_id), "rolled_back": [], "errors": ["manifest_missing"]}
    rolled_back: list[str] = []
    errors: list[str] = []
    for item in reversed(manifest.get("items") or []):
        try:
            src = resolve_inside(root_path, item["trashed"])
            dst = resolve_inside(root_path, item["path"])
        except (PathEscape, KeyError, TypeError) as exc:
            errors.append(f"{item.get('path', '?')}: {exc}")
            continue
        try:
            if not src.exists():
                errors.append(f"{item['path']}: trashed_missing")
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            os.rename(src, dst)
            rolled_back.append(item["path"])
        except OSError as exc:
            errors.append(f"{item['path']}: {exc}")
    if not errors:
        try:
            _remove_manifest_and_empty_dirs(_resolve_entry_dir(root_path, trash_id))
        except (TrashError, PathEscape):
            pass
    return {"trash_id": str(trash_id), "rolled_back": rolled_back, "errors": errors}


def rollback_restore(root: Path | str, trash_ids: list[str]) -> dict[str, Any]:
    """提交点（``store.save``）失败后回滚恢复：把刚搬回原位的项搬回 trash。

    条目清单一直在（:func:`restore_entries` 不再提前删），所以直接按清单搬回即可。
    ``exp_exists`` / 冲突等未恢复的条目不受影响。
    """
    root_path = Path(root).resolve()
    rolled_back: list[str] = []
    errors: list[str] = []
    for raw_id in trash_ids or []:
        manifest = read_entry(root_path, raw_id)
        if manifest is None:
            errors.append(f"{raw_id}: manifest_missing")
            continue
        for item in reversed(manifest.get("items") or []):
            try:
                src = resolve_inside(root_path, item["path"])
                dst = resolve_inside(root_path, item["trashed"])
            except (PathEscape, KeyError, TypeError) as exc:
                errors.append(f"{item.get('path', '?')}: {exc}")
                continue
            try:
                if not src.exists():
                    errors.append(f"{item['path']}: original_missing")
                    continue
                dst.parent.mkdir(parents=True, exist_ok=True)
                os.rename(src, dst)
                rolled_back.append(item["path"])
            except OSError as exc:
                errors.append(f"{item['path']}: {exc}")
    return {"rolled_back": rolled_back, "errors": errors}


def finalize_restored(root: Path | str, trash_ids: list[str]) -> dict[str, Any]:
    """恢复成功且 ``store.save`` 成功后调用：删清单与空目录，条目消失。

    只删清单文件（派生状态）与空目录；条目里若还有用户文件，目录原样保留。
    """
    root_path = Path(root).resolve()
    removed: list[str] = []
    for raw_id in trash_ids or []:
        try:
            directory = _resolve_entry_dir(root_path, raw_id)
        except (TrashError, PathEscape):
            continue
        _remove_manifest_and_empty_dirs(directory)
        removed.append(str(raw_id))
    return {"removed": removed}


# --------------------------------------------------------------------------- #
# 彻底删除（送系统回收站）
# --------------------------------------------------------------------------- #
def purge_entries(
    root: Path | str,
    trash_ids: list[str],
    send_to_trash: Callable[[str], bool],
) -> dict[str, Any]:
    """逐条把 ``trash/<id>/`` 整个目录送进系统回收站。

    ``send_to_trash`` 返回 ``True`` → 目录归系统回收站所有（应用内不再管）；
    ``False`` → 条目原样保留（第二级兜底），记 warning。**没有物理删除路径**。
    """
    root_path = Path(root).resolve()
    purged: list[str] = []
    kept: list[dict[str, Any]] = []
    missing: list[str] = []
    for raw_id in trash_ids or []:
        try:
            trash_id = str(raw_id)
            directory = _resolve_entry_dir(root_path, trash_id)
        except (TrashError, PathEscape):
            missing.append(str(raw_id))
            continue
        if not directory.is_dir():
            missing.append(trash_id)
            continue
        try:
            ok = bool(send_to_trash(str(directory)))
        except Exception:  # 端口约定不抛，这里再兜一层
            ok = False
        if ok:
            purged.append(trash_id)
        else:
            kept.append({"trash_id": trash_id, "reason": "system_trash_unavailable"})
    return {"purged": purged, "kept": kept, "missing": missing}


# --------------------------------------------------------------------------- #
# 列举
# --------------------------------------------------------------------------- #
def _directory_size(directory: Path) -> int:
    total = 0
    for path in directory.rglob("*"):
        try:
            if path.is_file():
                total += path.stat().st_size
        except OSError:
            continue
    return total


def _summarize(directory: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    items = manifest.get("items") or []
    by_type: dict[str, int] = {}
    for item in items:
        kind = str(item.get("type") or "unknown")
        by_type[kind] = by_type.get(kind, 0) + 1
    return {
        "trash_id": manifest.get("trash_id") or directory.name,
        "exp_id": manifest.get("exp_id"),
        "exp_title": manifest.get("exp_title"),
        "deleted_at": manifest.get("deleted_at"),
        "deleted_by": manifest.get("deleted_by"),
        "status": manifest.get("status") or "complete",
        "item_count": len(items),
        "types": by_type,
        "size": _directory_size(directory),
        "restored_at": manifest.get("restored_at"),
    }


def _summarize_unlisted(directory: Path) -> dict[str, Any]:
    """没有清单的残留目录（失败中止的 ``.staging-*`` 等）也列出来。

    标 ``status=partial`` + ``manifest_missing``；不猜实验归属，用户能看见、
    能手动处理就是目的。b-802。
    """
    item_count = sum(1 for path in directory.rglob("*") if path.is_file())
    return {
        "trash_id": directory.name,
        "exp_id": None,
        "exp_title": None,
        "deleted_at": None,
        "deleted_by": None,
        "status": "partial",
        "item_count": item_count,
        "types": {},
        "size": _directory_size(directory),
        "restored_at": None,
        "manifest_missing": True,
    }


def list_entries(root: Path | str) -> list[dict[str, Any]]:
    """扫 ``trash/*/``；有清单的正常列，无清单但有内容的残留目录按 partial 列。

    失败中止留下的 ``.staging-*`` 目录（清单可能都写不动）也必须能被看见，
    否则用户的数据存在却无处可找（b-802）。
    """
    base = trash_root(root)
    if not base.is_dir():
        return []
    entries: list[dict[str, Any]] = []
    for directory in base.iterdir():
        if not directory.is_dir():
            continue
        manifest = _read_json(directory / MANIFEST_NAME)
        if isinstance(manifest, dict):
            entries.append(_summarize(directory, manifest))
            continue
        try:
            has_content = any(directory.iterdir())
        except OSError:
            has_content = False
        if has_content:
            entries.append(_summarize_unlisted(directory))
    entries.sort(key=lambda item: str(item.get("deleted_at") or ""), reverse=True)
    return entries


__all__ = [
    "TRASH_DIR",
    "MANIFEST_NAME",
    "SCHEMA_VERSION",
    "KIND",
    "TrashError",
    "trash_root",
    "validate_trash_id",
    "ensure_gitignore",
    "read_entry",
    "experiment_attachments",
    "trash_experiment",
    "restore_entries",
    "rollback_trash",
    "rollback_restore",
    "finalize_restored",
    "purge_entries",
    "list_entries",
]
