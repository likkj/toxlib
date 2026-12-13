"""``ProjectStore`` 的「目录 + 清单」实现（12 §1）。

目录布局是实现的私事（09 §6）；入口是 ``DirManifestStore``。
方法签名对齐 ``core/design/ports.ProjectStore``，另加锁与项目初始化。
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from core.design.objects import AssetRef, Plate, Project, Study
from core.design.ports import RunBundle
from core.design.validation import validate_plate

from .atomic import (
    backup_before_overwrite,
    cleanup_stale_tmp,
    sha256_file,
    write_atomic,
    write_json_atomic,
)
from .errors import BoardIntegrityError, NotFound, PathEscape, ProjectLocked, StorageError
from .lock import ProjectLock
from .paths import resolve_inside
from .runlog import read_run as _read_run
from .runlog import write_run as _write_run
from .schema import check_major

STUDY_FILE = "study.toxproj"
PLATES_DIR = "plates"
PLATE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
PROJECT_DIRS = (
    "experiments",
    PLATES_DIR,
    "library/compounds",
    "library/reagents",
    "library/designs",
    "assets",
    "runs",
    ".toxlocal/backups",
)
GITIGNORE = ".gitignore"


def init_project(
    root: Path | str,
    study: Optional[Study] = None,
    *,
    overwrite: bool = False,
) -> "DirManifestStore":
    """建目录树 + ``.gitignore``（P5-1）；给了 ``study`` 就写 ``study.toxproj``。

    模块级入口（b-505）：``register_project_initializer`` 引用它，消费方不再
    直绑 ``DirManifestStore`` 这个具体类。该类的同名类方法保留为兼容委托。
    """
    root_path = Path(root).resolve()
    root_path.mkdir(parents=True, exist_ok=True)
    for rel in PROJECT_DIRS:
        (root_path / rel).mkdir(parents=True, exist_ok=True)
    gitignore = root_path / GITIGNORE
    if not gitignore.exists():
        write_atomic(gitignore, b".toxlocal/\n*.tmp-*\ntrash/\n")

    store = DirManifestStore(root_path)
    if study is not None:
        if (root_path / STUDY_FILE).exists() and not overwrite:
            raise StorageError(f"{STUDY_FILE} 已存在（overwrite=False）")
        store.save(Project(study=study, root=str(root_path)))
    return store


class DirManifestStore:
    """项目根目录 + 清单文件的 ``ProjectStore`` 实现。"""

    def __init__(self, root: Path | str, read_only: bool = False):
        self.root = Path(root).resolve()
        self._read_only = bool(read_only)
        self._lock = ProjectLock(self.root)
        self.lock_holder: dict[str, Any] = {}

    # ------------------------------------------------------------------ #
    # 生命周期 / 锁
    # ------------------------------------------------------------------ #
    @classmethod
    def init_project(
        cls,
        root: Path | str,
        study: Optional[Study] = None,
        *,
        overwrite: bool = False,
    ) -> "DirManifestStore":
        """兼容入口：委托模块级 ``init_project``（b-505）。"""
        return init_project(root, study, overwrite=overwrite)

    @property
    def read_only(self) -> bool:
        return self._read_only

    def open(self) -> "DirManifestStore":
        """获取锁并返回自身；被别人持有时进入只读。"""
        self.acquire()
        return self

    def acquire(self) -> Optional[ProjectLock]:
        """成功持有返回锁句柄；已有未 stale 的锁 → 置只读并返回 ``None``。"""
        if self._read_only:
            return None
        handle = self._lock.acquire()
        if handle is None:
            self._read_only = True
            self.lock_holder = dict(self._lock.holder)
            return None
        return handle

    def release(self) -> None:
        self._lock.release()

    def __enter__(self) -> "DirManifestStore":
        self.acquire()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.release()

    def _require_writable(self) -> None:
        if self._read_only:
            raise ProjectLocked(self.lock_holder or self._lock.holder)

    # ------------------------------------------------------------------ #
    # 项目读写
    # ------------------------------------------------------------------ #
    def load(self) -> Project:
        """读 ``study.toxproj``；MAJOR 不匹配抛 ``SchemaMajorMismatch``，不改文件。"""
        cleanup_stale_tmp(self.root)
        path = self.root / STUDY_FILE
        if not path.is_file():
            raise NotFound(str(path))
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        check_major(data, STUDY_FILE)
        return Project(study=Study.from_dict(data), root=str(self.root))

    def save(self, project: Project) -> None:
        """覆盖写项目清单：先备份（保留 5 份），再原子写。"""
        self._require_writable()
        path = self.root / STUDY_FILE
        backup_before_overwrite(path, self.root)
        write_json_atomic(path, project.study.to_dict())

    # ------------------------------------------------------------------ #
    # 板（plates/<plate_id>.json，2026-12-03 起独立成对象）
    # ------------------------------------------------------------------ #
    def _plate_rel(self, plate_id: str) -> str:
        if not isinstance(plate_id, str) or not PLATE_ID_RE.match(plate_id):
            raise PathEscape(repr(plate_id))
        return f"{PLATES_DIR}/{plate_id}.json"

    def list_plates(self) -> list[Plate]:
        """按文件名序返回项目内全部板对象。"""
        directory = self.root / PLATES_DIR
        if not directory.is_dir():
            return []
        plates: list[Plate] = []
        for path in sorted(directory.glob("*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            plates.append(Plate.from_dict(data))
        return plates

    def load_plate(self, plate_id: str) -> Plate:
        """读 ``plates/<plate_id>.json``；不存在抛 ``NotFound``。"""
        rel = self._plate_rel(plate_id)
        path = resolve_inside(self.root, rel)
        if not path.is_file():
            raise NotFound(str(path))
        data = json.loads(path.read_text(encoding="utf-8"))
        return Plate.from_dict(data)

    def save_plate(self, plate: Plate) -> str:
        """原子写板文件（先备份保留 5 份）；返回相对路径。"""
        self._require_writable()
        rel = self._plate_rel(getattr(plate, "id", ""))
        issues = validate_plate(plate)
        if issues:
            raise BoardIntegrityError("; ".join(issue.message for issue in issues))
        path = resolve_inside(self.root, rel)
        backup_before_overwrite(path, self.root)
        write_json_atomic(path, plate.to_dict())
        return rel

    # ------------------------------------------------------------------ #
    # 资产
    # ------------------------------------------------------------------ #
    def list_assets(self, verify: bool = False) -> Any:
        """``verify=False`` → ``list[AssetRef]``（port 契约）。

        ``verify=True`` → ``{"checked_at", "missing", "modified"}``（12 §6）；
        只报告，不删除、不改文件。
        """
        project = self.load()
        refs = list(project.study.assets or [])
        if not verify:
            return refs

        checked_at = datetime.now().astimezone().isoformat(timespec="seconds")
        report: dict[str, Any] = {"checked_at": checked_at, "missing": [], "modified": []}
        for ref in refs:
            try:
                full = resolve_inside(self.root, ref.path)
            except PathEscape:
                report["missing"].append(
                    {"path": ref.path, "sha256": ref.sha256, "reason": "path_escape"}
                )
                continue
            if not full.is_file():
                report["missing"].append(
                    {"path": ref.path, "sha256": ref.sha256, "reason": "not_found"}
                )
                continue
            actual = sha256_file(full)
            if actual != ref.sha256:
                report["modified"].append(
                    {
                        "path": ref.path,
                        "expected_sha256": ref.sha256,
                        "actual_sha256": actual,
                    }
                )
        return report

    def resolve_asset(self, ref: AssetRef | str) -> Optional[bytes]:
        """解析资产为字节；缺失返回 ``None``，路径逃逸抛 ``PathEscape``。"""
        rel = ref.path if isinstance(ref, AssetRef) else str(ref)
        full = resolve_inside(self.root, rel)
        if not full.is_file():
            return None
        return full.read_bytes()

    # ------------------------------------------------------------------ #
    # run
    # ------------------------------------------------------------------ #
    def write_run(
        self,
        bundle: RunBundle | str | None = None,
        manifest: Any = None,
        outputs: Optional[dict[str, bytes]] = None,
    ) -> str:
        """兼容两种调用：``write_run(RunBundle)`` 或 ``write_run(exp_id, manifest, outputs)``。"""
        self._require_writable()
        if isinstance(bundle, RunBundle):
            payload = bundle
        else:
            if bundle is None:
                raise StorageError("write_run 需要 RunBundle 或 exp_id")
            payload = RunBundle(manifest=manifest, outputs=dict(outputs or {}))
        return _write_run(self.root, payload)

    def read_run(self, run_id: str) -> Optional[RunBundle]:
        return _read_run(self.root, run_id)


__all__ = ["DirManifestStore", "init_project", "STUDY_FILE", "PLATES_DIR", "PROJECT_DIRS"]
