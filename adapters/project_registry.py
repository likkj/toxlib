"""多项目注册表与随包示例项目（b-976 / b-994）：UI 与 CLI 共用一份实现。

注册表 ``<state_home>/projects.json`` 是多项目树的数据源；示例项目落在
``<state_home>/projects/sample``。两者原先只写在 ``adapters/ui/server.py`` 里，
CLI 要补 ``project list`` / ``project reset-sample`` / ``init`` 自动注册时若反向
import ``adapters.ui.server``，既拖进整个 HTTP 后端也容易绕成环，故抽到本模块。

``state_home()`` 来自 ``adapters.ui.settings``；延迟到函数内导入，避免本模块在
``adapters.ui`` 包初始化（它先导 server）中途被反向导入。
"""

from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from adapters.resource_paths import resource_path
from adapters.storage.dir_manifest.atomic import utc_stamp, write_json_atomic

PROJECT_FILE = "study.toxproj"
#: 注册表条目上限（与 recent.json 分开存）。
PROJECTS_LIMIT = 50
#: 随包示例项目在 state_home 下的固定目录名。
SAMPLE_PROJECT_DIRNAME = "sample"


def ui_home() -> Path:
    """本机 UI 态目录：``TOXLIB_UI_HOME`` > 设置 > ``~/.toxlocal``。"""
    from adapters.ui import settings as settings_store

    return settings_store.state_home()


def _read_json_file(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        return default


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _trash_destination(trash_root: Path) -> Path:
    """``<trash_root>/sample-<utc>``；同一秒已有同名目录时加 -2/-3 后缀，避免覆盖。"""
    base = f"sample-{utc_stamp()}"
    destination = trash_root / base
    suffix = 2
    while destination.exists():
        destination = trash_root / f"{base}-{suffix}"
        suffix += 1
    return destination


# --------------------------------------------------------------------------- #
# 注册表
# --------------------------------------------------------------------------- #
def project_summary(root: Path) -> dict:
    """轻量摘要：直接读 study.toxproj，不取锁（树只展示，不做写前校验）。"""
    doc = _read_json_file(root / PROJECT_FILE, {})
    if not isinstance(doc, dict):
        doc = {}
    experiments = doc.get("experiments")
    return {
        "study_id": doc.get("study_id"),
        "experiment_count": len(experiments) if isinstance(experiments, list) else 0,
    }


def project_path_key(value: Any) -> str:
    """注册表里的路径键：统一 expanduser + resolve，避免同一项目两种写法各存一条。"""
    try:
        return str(Path(str(value)).expanduser().resolve())
    except OSError:
        return str(value)


def read_projects() -> list[dict]:
    """读注册表；文件缺失 / 损坏 / 非列表一律返回空列表（不报错）。"""
    raw = _read_json_file(ui_home() / "projects.json", [])
    if not isinstance(raw, list):
        return []
    items: list[dict] = []
    seen: set[str] = set()
    for entry in raw:
        if not isinstance(entry, dict) or not entry.get("path"):
            continue
        value = project_path_key(entry["path"])
        if value in seen:
            continue
        seen.add(value)
        items.append(
            {
                "path": value,
                "name": entry.get("name") or Path(value).name,
                "added_at": entry.get("added_at"),
                "last_opened_at": entry.get("last_opened_at"),
                "sample": bool(entry.get("sample")),
            }
        )
    return items


def write_projects(entries: list[dict]) -> None:
    home = ui_home()
    home.mkdir(parents=True, exist_ok=True)
    write_json_atomic(home / "projects.json", entries[:PROJECTS_LIMIT])


def register_project(root: Path, *, sample: bool = False) -> None:
    """登记项目（置顶）；已存在则更新并保留 ``added_at`` / ``sample``，不重复追加。"""
    value = project_path_key(root)
    entries = read_projects()
    existing = next((item for item in entries if item["path"] == value), None)
    entries = [item for item in entries if item["path"] != value]
    entries.insert(
        0,
        {
            "path": value,
            "name": Path(value).name,
            "added_at": (existing or {}).get("added_at") or _utc_now(),
            "last_opened_at": _utc_now(),
            "sample": bool(sample or (existing or {}).get("sample")),
        },
    )
    write_projects(entries)


def unregister_project(root: Path) -> bool:
    value = project_path_key(root)
    entries = read_projects()
    kept = [item for item in entries if item["path"] != value]
    if len(kept) == len(entries):
        return False
    write_projects(kept)
    return True


# --------------------------------------------------------------------------- #
# 示例项目
# --------------------------------------------------------------------------- #
def sample_source() -> Path:
    return resource_path("adapters", "ui", "sample_project")


def sample_project_path() -> Path:
    return (ui_home() / "projects" / SAMPLE_PROJECT_DIRNAME).resolve()


def copy_sample_tree(source: Path, target: Path, *, dry_run: bool = False) -> None:
    """复制示例项目；``.toxlocal`` / ``__pycache__`` 是本机锁与缓存，不随复制。"""

    def ignore(_directory: str, names: list[str]) -> set[str]:
        return {name for name in names if name in {".toxlocal", "__pycache__"}}

    if dry_run:
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        raise FileExistsError(f"示例项目目录已存在：{target}")
    try:
        shutil.copytree(source, target, ignore=ignore)
    except Exception:
        shutil.rmtree(target, ignore_errors=True)
        raise


def _installed_sample_revision(root: Path) -> Any:
    manifest = _read_json_file(root / "sample_manifest.json", {})
    if not isinstance(manifest, dict):
        return None
    return manifest.get("sample_revision")


def _sample_plates_missing_alias(root: Path) -> bool:
    """已安装示例的板是否还有组缺 alias（旧版示例数据，b-1639）。"""
    plates_dir = root / "plates"
    if not plates_dir.is_dir():
        return False
    for path in sorted(plates_dir.glob("*.json")):
        doc = _read_json_file(path, {})
        groups = doc.get("groups") if isinstance(doc, dict) else None
        if not isinstance(groups, list) or not groups:
            continue
        for group in groups:
            alias = group.get("alias") if isinstance(group, dict) else None
            if not isinstance(alias, str) or not alias.strip():
                return True
    return False


def _installed_sample_outdated(target: Path, source: Path) -> bool:
    """b-1639：已安装示例是否旧版（缺 sample_revision / 版本与随包不一致 / 板组缺 alias）。

    随包示例没有 sample_revision（旧包）时一律视为「无可比版本」→ 不替换，保持旧行为。
    """
    bundled_revision = _installed_sample_revision(source)
    if bundled_revision is None:
        return False
    if _installed_sample_revision(target) != bundled_revision:
        return True
    return _sample_plates_missing_alias(target)


def ensure_sample_project() -> dict:
    """首启把随包示例复制到可写目录并注册；已存在则只补注册（可重复调用）。

    b-1639：已安装示例为旧版（缺 sample_revision / 版本不同 / 板组缺 alias）时，
    先把旧示例整体移进 ``<state_home>/trash/sample-<utc>``（不静默删除），再复制
    随包新示例并注册；新版示例后续启动不再反复替换。
    目标目录已存在但没有 ``study.toxproj`` 时抛 ``FileExistsError``（与旧
    ``ApiError(E_PROJECT_EXISTS)`` 对应，由 UI 层翻译）。
    """
    source = sample_source()
    if not (source / PROJECT_FILE).is_file():
        return {"available": False, "reason": "sample_source_missing", "path": str(source)}
    target = sample_project_path()
    created = False
    replaced = False
    trashed: str | None = None
    if not (target / PROJECT_FILE).is_file():
        copy_sample_tree(source, target)
        created = True
    elif _installed_sample_outdated(target, source):
        trash_root = ui_home() / "trash"
        destination = _trash_destination(trash_root)
        trash_root.mkdir(parents=True, exist_ok=True)
        shutil.move(str(target), str(destination))
        trashed = str(destination)
        copy_sample_tree(source, target)
        created = True
        replaced = True
    register_project(target, sample=True)
    return {
        "available": True,
        "created": created,
        "replaced": replaced,
        "trashed": trashed,
        "path": str(target),
    }


def reset_sample(*, dry_run: bool = False) -> dict:
    """旧示例整体移进 ``<state_home>/trash/sample-<utc>``，再复制一份干净示例。

    ``dry_run`` 只算路径、零写盘；``would_write`` 按「先移动后复制」的真实顺序给出。
    """
    source = sample_source()
    if not (source / PROJECT_FILE).is_file():
        raise FileNotFoundError("随包示例项目缺失")
    target = sample_project_path()
    trash_root = ui_home() / "trash"
    destination = _trash_destination(trash_root)
    trashed = None
    if target.exists():
        trashed = str(destination)
        if not dry_run:
            trash_root.mkdir(parents=True, exist_ok=True)
            shutil.move(str(target), trashed)
    would_write = ([trashed] if trashed else []) + [str(target)]
    if not dry_run:
        copy_sample_tree(source, target)
        register_project(target, sample=True)
    return {
        "path": str(target),
        "trashed": trashed,
        "dry_run": dry_run,
        "would_write": would_write,
    }


__all__ = [
    "PROJECT_FILE",
    "PROJECTS_LIMIT",
    "SAMPLE_PROJECT_DIRNAME",
    "ui_home",
    "project_summary",
    "project_path_key",
    "read_projects",
    "write_projects",
    "register_project",
    "unregister_project",
    "sample_source",
    "sample_project_path",
    "copy_sample_tree",
    "ensure_sample_project",
    "reset_sample",
]
