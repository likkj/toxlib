"""环境基准库：项目内 ``library/environments/`` + 共享库 / 内置库（b-425）。

查找顺序与实体库一致：**项目内 → 共享库 → 内置库**（同 id 前层遮蔽后层）。
写入落 ``_target_layer()``：有共享库 → 共享库；否则项目内。内置库只读。

**append-only**：``add`` 只新建；同 id 已存在（任一层）一律拒绝，不覆盖、不去重。
实现 ``core.design.environment.BaselineRepository``；复用同一套原子写与路径校验。
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Optional

from core.design.environment import EnvironmentalBaseline

from .atomic import write_json_atomic
from .errors import DuplicateEntity, StorageError
from .paths import resolve_inside

ENVIRONMENT_DIR = "library/environments"
MAX_ID_ATTEMPTS = 5


class DirManifestEnvironmentRepository:
    """分层环境基准库：项目内（必要）+ 共享库 / 内置库（可选）。"""

    def __init__(
        self,
        root: Path | str,
        shared_root: Path | str | None = None,
        builtin_root: Path | str | None = None,
    ):
        self.root = Path(root).resolve()
        self.shared_root = Path(shared_root).resolve() if shared_root else None
        self.builtin_root = Path(builtin_root).resolve() if builtin_root else None

    # ------------------------------------------------------------------ #
    # 路径 / 层
    # ------------------------------------------------------------------ #
    def _layers(self) -> list[tuple[str, Path]]:
        layers: list[tuple[str, Path]] = [("project", self.root)]
        if self.shared_root is not None:
            layers.append(("shared", self.shared_root))
        if self.builtin_root is not None:
            layers.append(("builtin", self.builtin_root))
        return layers

    def _root_for(self, layer: str) -> Path:
        for name, root in self._layers():
            if name == layer:
                return root
        raise StorageError(f"未知环境基准层：{layer}")

    def _target_layer(self) -> str:
        """新基准写到哪层：有共享库 → 共享库；否则项目内。内置库只读。"""
        return "shared" if self.shared_root is not None else "project"

    def _directory(self, layer: str = "project") -> Path:
        return self._root_for(layer) / ENVIRONMENT_DIR

    def _path_in(self, layer: str, baseline_id: str) -> Path:
        return resolve_inside(
            self._root_for(layer), f"{ENVIRONMENT_DIR}/{baseline_id}.json"
        )

    def _locate(self, baseline_id: str) -> tuple[Optional[Path], Optional[str]]:
        for layer, _root in self._layers():
            path = self._path_in(layer, baseline_id)
            if path.is_file():
                return path, layer
        return None, None

    def layer_of(self, baseline_id: str) -> Optional[str]:
        _path, layer = self._locate(baseline_id)
        return layer

    # ------------------------------------------------------------------ #
    # 读
    # ------------------------------------------------------------------ #
    def list(self, *, include_archived: bool = False) -> list[EnvironmentalBaseline]:
        merged: dict[str, EnvironmentalBaseline] = {}
        for layer, _root in reversed(self._layers()):
            directory = self._directory(layer)
            if not directory.is_dir():
                continue
            for path in sorted(directory.glob("*.json")):
                baseline = self._load(path)
                if baseline is None:
                    continue
                merged[baseline.id] = baseline
        items = [
            baseline
            for baseline in merged.values()
            if include_archived or not baseline.archived
        ]
        items.sort(key=lambda baseline: baseline.id)
        return items

    def get(self, baseline_id: str) -> Optional[EnvironmentalBaseline]:
        try:
            path, _layer = self._locate(baseline_id)
        except StorageError:
            return None
        return self._load(path) if path is not None and path.is_file() else None

    def _load(self, path: Path) -> Optional[EnvironmentalBaseline]:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict):
            return None
        if data.get("kind") not in (None, "environmental_baseline"):
            return None
        try:
            baseline = EnvironmentalBaseline.from_dict(data)
        except (TypeError, ValueError):
            return None
        return baseline if baseline.id else None

    # ------------------------------------------------------------------ #
    # 写（append-only）
    # ------------------------------------------------------------------ #
    def add(self, baseline: EnvironmentalBaseline) -> EnvironmentalBaseline:
        """新建一条；同 id 已存在则 ``DuplicateEntity``，绝不覆盖。"""
        if not baseline.id:
            baseline.id = self._unique_id()
        baseline.validate()
        if self._locate(baseline.id)[0] is not None:
            raise DuplicateEntity(f"环境基准已存在，append-only 不覆盖：{baseline.id}")
        layer = self._target_layer()
        if layer == "builtin":
            raise StorageError("内置环境基准库只读，不能写入")
        directory = self._directory(layer)
        directory.mkdir(parents=True, exist_ok=True)
        write_json_atomic(self._path_in(layer, baseline.id), baseline.to_dict())
        return baseline

    def _unique_id(self) -> str:
        for _ in range(MAX_ID_ATTEMPTS):
            candidate = f"env-{uuid.uuid4().hex[:8]}"
            if self._locate(candidate)[0] is None:
                return candidate
        raise StorageError("无法生成唯一环境基准 id（连续撞车 5 次）")


__all__ = ["DirManifestEnvironmentRepository", "ENVIRONMENT_DIR"]
