"""试剂库：项目内 ``library/reagents/`` + 共享库 / 内置库（b-408）。

查找顺序与实体库一致：**项目内 → 共享库 → 内置库**；同 id 时前层遮蔽后层。
写入规则不同：试剂没有导入器，**本轮只允许写项目层**；共享库与内置库对试剂只读。
共享库结构（``library/{compounds,reagents}``）与项目内一致，因此直接复用同一套
原子写、备份与路径校验（``atomic`` / ``paths``）。

实现 ``core.design.entity.ReagentRepository``。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from core.design.entity import Reagent

from .atomic import backup_before_overwrite, write_json_atomic
from .errors import StorageError
from .paths import resolve_inside

REAGENT_DIR = "library/reagents"


class DirManifestReagentRepository:
    """分层试剂库读写：项目内（必要）+ 共享库 / 内置库（可选，只读）。"""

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
        raise StorageError(f"未知试剂层：{layer}")

    def _directory(self, layer: str = "project") -> Path:
        return self._root_for(layer) / REAGENT_DIR

    def _path_in(self, layer: str, reagent_id: str) -> Path:
        return resolve_inside(
            self._root_for(layer), f"{REAGENT_DIR}/{reagent_id}.json"
        )

    def _locate(self, reagent_id: str) -> tuple[Optional[Path], Optional[str]]:
        for layer, _root in self._layers():
            path = self._path_in(layer, reagent_id)
            if path.is_file():
                return path, layer
        return None, None

    def layer_of(self, reagent_id: str) -> Optional[str]:
        """``"project"`` / ``"shared"`` / ``"builtin"`` / ``None``（供 UI 标注来源）。"""
        _path, layer = self._locate(reagent_id)
        return layer

    # ------------------------------------------------------------------ #
    # 读
    # ------------------------------------------------------------------ #
    def list(self, *, project_only: bool = False) -> list[Reagent]:
        """默认按层合并（项目内覆盖共享 / 内置）；``project_only`` 只读项目层。"""
        layers = self._layers()
        if project_only:
            layers = [item for item in layers if item[0] == "project"]
        merged: dict[str, Reagent] = {}
        # 从低优先级到高优先级遍历，项目内最后覆盖。
        for layer, _root in reversed(layers):
            directory = self._directory(layer)
            if not directory.is_dir():
                continue
            for path in sorted(directory.glob("*.json")):
                reagent = self._load(path)
                if reagent is None:
                    continue
                merged[reagent.id] = reagent
        reagents = list(merged.values())
        reagents.sort(key=lambda reagent: reagent.id)
        return reagents

    def get(self, reagent_id: str) -> Optional[Reagent]:
        try:
            path, _layer = self._locate(reagent_id)
        except StorageError:
            return None
        return self._load(path) if path is not None and path.is_file() else None

    def _load(self, path: Path) -> Optional[Reagent]:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict):
            return None
        if data.get("kind") not in (None, "reagent"):
            return None
        reagent = Reagent.from_dict(data)
        return reagent if reagent.id else None

    # ------------------------------------------------------------------ #
    # 写
    # ------------------------------------------------------------------ #
    def save(self, reagent: Reagent) -> None:
        """只写项目层；共享 / 内置层的同 id 试剂只读，不覆盖。"""
        if not reagent.id:
            raise StorageError("试剂缺少 id，无法落盘")
        layer = self.layer_of(reagent.id)
        if layer in ("shared", "builtin"):
            label = "共享" if layer == "shared" else "内置"
            raise StorageError(f"{label}层试剂只读，不能覆盖：{reagent.id}")
        path = self._path_in("project", reagent.id)
        backup_before_overwrite(path, self.root)
        write_json_atomic(path, reagent.to_dict())


__all__ = ["DirManifestReagentRepository", "REAGENT_DIR"]
