"""实体库：项目内 ``library/compounds/`` + 可选的跨项目共享库（``14`` / b-386）。

查找顺序：**项目内 → 共享库 → 内置库**（b-397 扩展位 ④）。同 id 时前层遮蔽后层。
共享库由用户设置 ``paths.shared_library`` 指定；未设置时由 server 禁止导入实体。
``builtin_root`` 是为将来随程序分发的内置实体库预留的只读层。
写入层：

- 导入（``merge`` 新建）写共享库（共享库已配置时）；未配置由 server 直接拒绝。
- 已存在的实体（归档 / 补字段）写回它原来所在的层，不搬移。
- 其它新建（无共享库）落项目内。

实现 ``core.design.entity.CompoundRepository``；同一套原子写、备份与路径校验。
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Optional

from core.design.entity import (
    MERGE_FIELDS,
    Compound,
    CompoundDraft,
    MergeResult,
    get_field,
    set_field,
    values_equivalent,
)

from .atomic import backup_before_overwrite, write_json_atomic
from .errors import PathEscape, StorageError
from .paths import resolve_inside

COMPOUND_DIR = "library/compounds"
#: 实体源文件在共享库内的留档目录（b-794）。``provenance.source_path`` 的相对基准是
#: **共享库根**，只允许落在这个前缀下。server 端生产路径时复用同一常量。
ENTITY_RAW_DIR = "assets/raw/entities"
#: 两套 id 撞车时最多重生成几次（14 §1）
MAX_ID_ATTEMPTS = 5


class DirManifestCompoundRepository:
    """分层实体库读写：项目内（必要）+ 共享库（可选）。"""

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
    #: 层优先级从高到低：项目内 → 共享库 → 内置库。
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
        raise StorageError(f"未知实体层：{layer}")

    def _target_layer(self) -> str:
        """新实体写到哪层：有共享库 → 共享库；否则项目内。内置库只读。"""
        return "shared" if self.shared_root is not None else "project"

    def _directory(self, layer: str = "project") -> Path:
        return self._root_for(layer) / COMPOUND_DIR

    def _path_in(self, layer: str, compound_id: str) -> Path:
        return resolve_inside(
            self._root_for(layer), f"{COMPOUND_DIR}/{compound_id}.json"
        )

    def _locate(self, compound_id: str) -> tuple[Optional[Path], Optional[str]]:
        for layer, _root in self._layers():
            path = self._path_in(layer, compound_id)
            if path.is_file():
                return path, layer
        return None, None

    def layer_of(self, compound_id: str) -> Optional[str]:
        """``"project"`` / ``"shared"`` / ``"builtin"`` / ``None``（供 UI 标注来源）。"""
        _path, layer = self._locate(compound_id)
        return layer

    # ------------------------------------------------------------------ #
    # 读
    # ------------------------------------------------------------------ #
    def list(self, *, include_archived: bool = False) -> list[Compound]:
        merged: dict[str, Compound] = {}
        # 从低优先级到高优先级遍历（builtin → shared → project），项目内最后覆盖。
        for layer, _root in reversed(self._layers()):
            directory = self._directory(layer)
            if not directory.is_dir():
                continue
            for path in sorted(directory.glob("*.json")):
                compound = self._load(path)
                if compound is None:
                    continue
                merged[compound.id] = compound
        compounds = [
            compound
            for compound in merged.values()
            if include_archived or not compound.archived
        ]
        compounds.sort(key=lambda compound: compound.id)
        return compounds

    def get(self, compound_id: str) -> Optional[Compound]:
        try:
            path, _shared = self._locate(compound_id)
        except StorageError:
            return None
        return self._load(path) if path is not None and path.is_file() else None

    def find_by_inchikey(self, inchikey: str) -> Optional[Compound]:
        if not inchikey:
            return None
        for compound in self.list(include_archived=True):
            if (compound.pubchem or {}).get("inchikey") == inchikey:
                return compound
        return None

    def find_by_cid(self, cid: Optional[int]) -> Optional[Compound]:
        if cid is None:
            return None
        for compound in self.list(include_archived=True):
            if (compound.pubchem or {}).get("cid") == cid:
                return compound
        return None

    def _load(self, path: Path) -> Optional[Compound]:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict):
            return None
        return Compound.from_dict(data)

    # ------------------------------------------------------------------ #
    # 写
    # ------------------------------------------------------------------ #
    def _save_at(self, compound: Compound, layer: str) -> None:
        if not compound.id:
            raise StorageError("实体缺少 id，无法落盘")
        if layer == "builtin":
            raise StorageError("内置实体库只读，不能写入")
        base = self._root_for(layer)
        if layer == "shared":
            # 共享库结构与项目内一致：library/{compounds,reagents}。
            (base / "library" / "reagents").mkdir(parents=True, exist_ok=True)
        path = self._path_in(layer, compound.id)
        backup_before_overwrite(path, base)
        write_json_atomic(path, compound.to_dict())

    def save(self, compound: Compound) -> None:
        """写回实体原来所在层；新 id 落在共享库（若有）。"""
        _path, layer = self._locate(compound.id)
        if layer is None:
            layer = self._target_layer()
        self._save_at(compound, layer)

    # ------------------------------------------------------------------ #
    # 幂等合并（14 §7）
    # ------------------------------------------------------------------ #
    def _valid_source_path(self, rel: str) -> bool:
        """``provenance.source_path`` 只收共享库 ``assets/raw/entities/`` 下的相对路径。

        server 的 ``_archive_entity_source`` 自己生成该路径，但 merge 是公开入口，
        插件 / 其它调用方传进来的 draft 不应被照单全收（b-800）。共享库未配置时
        （CLI ``--layer project``）仍做前缀 + 逃逸校验，只是没有物理根可解析。
        """
        if not rel.startswith(ENTITY_RAW_DIR + "/"):
            return False
        try:
            # 逃逸 / 盘符 / ``..`` / 反斜杠由 resolve_inside 统一拦；共享库未配置时
            # 用项目根做逃逸校验即可（前缀已限定在 entities 目录下）。
            resolve_inside(self.shared_root or self.root, rel)
        except PathEscape:
            return False
        return True

    def merge(
        self, draft: CompoundDraft, *, overwrite: bool = False
    ) -> MergeResult:
        # InChIKey 为主、CID 为辅；同 CID 不同 InChIKey 仍归到同一实体（14 §7）。
        existing = self.find_by_inchikey(draft.inchikey) if draft.inchikey else None
        if existing is None:
            existing = self.find_by_cid(draft.cid)
        if existing is not None:
            return self._merge_into(existing, draft, overwrite)
        return self._create(draft)

    def _merge_into(
        self, compound: Compound, draft: CompoundDraft, overwrite: bool
    ) -> MergeResult:
        old_inchikey = (compound.pubchem or {}).get("inchikey")
        filled: list[str] = []
        conflicts: list[dict] = []
        for path in MERGE_FIELDS:
            incoming = get_field(draft, path)
            if incoming is None or incoming == "":
                continue
            current = get_field(compound, path)
            if current is None or current == "":
                set_field(compound, path, incoming)
                filled.append(path)
                continue
            # b-698：溶解度历史纯 number 与新 {value, unit} 同值时不算冲突，
            # 新数据带单位则采信单位（补全记入 filled）；数值不同仍走 conflict。
            same, merged_value = values_equivalent(path, current, incoming)
            if same:
                if merged_value != current:
                    set_field(compound, path, merged_value)
                    filled.append(path)
                continue
            conflicts.append(
                {"field": path, "existing": current, "incoming": incoming}
            )
            if overwrite:
                set_field(compound, path, incoming)
                if path not in filled:
                    filled.append(path)

        revived = bool(compound.archived)
        if revived:
            compound.archived = False

        # b-795：副本已由调用方复制并校验成功，即便其它字段全同也要把 source_path
        # 写回——否则「重新导入可补上副本」的承诺落空，复制出的文件还会成为孤儿。
        # 实体所在层可以是 project（同 id 被项目层遮蔽）；source_path 的基准恒为
        # 共享库根，与层无关，故这里原样保留、不做按层换算。
        incoming_source = str((draft.provenance or {}).get("source_path") or "").strip()
        if incoming_source and not self._valid_source_path(incoming_source):
            # 不照单全收：形态不合规的来源路径直接忽略（不写入 provenance）。
            incoming_source = ""
        existing_source = str((compound.provenance or {}).get("source_path") or "").strip()
        source_updated = bool(incoming_source) and existing_source != incoming_source

        changed = bool(filled) or revived
        if changed or source_updated:
            if changed:
                compound.provenance = dict(draft.provenance or {})
                if not incoming_source:
                    # b-800：draft 不带 source_path（如 CLI 重导入，parser 只给
                    # source_file/sha256/parsed_at）时保留落盘实体已有的库内副本引用，
                    # 否则整体替换 provenance 会把 UI 导入留的 source_path 抹掉，
                    # entity_open 随之报「源文件未留档」，共享库副本成孤儿。
                    if existing_source:
                        compound.provenance["source_path"] = existing_source
                    else:
                        compound.provenance.pop("source_path", None)
            else:
                compound.provenance = dict(compound.provenance or {})
                compound.provenance["source_path"] = incoming_source
            self.save(compound)

        warnings = []
        if revived:
            warnings.append("已归档实体被重新导入并复活")
        if (
            old_inchikey
            and draft.inchikey
            and old_inchikey != draft.inchikey
        ):
            kept = draft.inchikey if overwrite else old_inchikey
            warnings.append(
                f"同一 CID {draft.cid} 的 InChIKey 不同：已有 {old_inchikey}，"
                f"本次 {draft.inchikey}；保留 {kept}"
            )
        return MergeResult(
            compound=compound,
            created=False,
            merged=True,
            filled=filled,
            conflicts=conflicts,
            warnings=warnings,
        )

    def _create(self, draft: CompoundDraft) -> MergeResult:
        warnings: list[str] = []
        if draft.cid is not None:
            compound_id = f"cmp-{draft.cid}"
            if self._locate(compound_id)[0] is not None:
                # cmp-<cid> 文件名已被占用但 find_by_cid 未命中（旧文件缺 pubchem.cid）：
                # 退回 uuid 形态并点名，避免覆盖。
                other = self.get(compound_id)
                warnings.append(
                    f"CID {draft.cid} 已被 {compound_id}"
                    f"（InChIKey {(other.pubchem or {}).get('inchikey') if other else '未知'}）占用，"
                    "改用新 id"
                )
                compound_id = self._unique_uuid_id()
        else:
            compound_id = self._unique_uuid_id()

        compound = Compound(
            id=compound_id,
            name=dict(draft.name or {}),
            provenance=dict(draft.provenance or {}),
            iupac_name=draft.iupac_name,
            cas=draft.cas,
            formula=draft.formula,
            mw=draft.mw,
            pubchem=dict(draft.pubchem) if draft.pubchem is not None else None,
            properties=dict(draft.properties) if draft.properties is not None else None,
            archived=False,
        )
        self._save_at(compound, self._target_layer())
        return MergeResult(
            compound=compound, created=True, merged=False, warnings=warnings
        )

    def _unique_uuid_id(self) -> str:
        for _ in range(MAX_ID_ATTEMPTS):
            candidate = f"cmp-{uuid.uuid4().hex[:8]}"
            if self._locate(candidate)[0] is None:
                return candidate
        raise StorageError("无法生成唯一实体 id（连续撞车 5 次）")


__all__ = ["DirManifestCompoundRepository", "COMPOUND_DIR"]
