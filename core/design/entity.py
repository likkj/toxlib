"""实体库抽象（``14`` §2 / §7）。

``Compound`` 对象本身定义在 ``core/design/objects.py``（``08`` §7.1 的字段表），
这里补三样东西：

- ``CompoundDraft``：导入器 / 手动新增交给 repository 的候选实体（尚无 id）。
- ``MergeResult``：``merge`` 的返回值（新建 / 合并 / 补了哪些字段 / 哪些冲突）。
- ``CompoundRepository``（``typing.Protocol``）：项目内 / 全局两级的共同接口。

``MERGE_FIELDS`` 是逐字段合并时的唯一字段清单（13 个化学字段 + ``name.zh`` /
``name.en`` + ``pubchem.cid``）。core 不认识路径与文件格式，读写由 adapter 负责。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional, Protocol

from .objects import Compound, Reagent

#: 试剂种类闭集（``08`` §7.2 的 ``reagent_type``；CLI 用 ``--kind`` 表达）。
REAGENT_TYPES: tuple[str, ...] = ("stock", "working", "kit", "buffer")

#: ``merge`` 逐字段比较的路径（点号分隔；值可以是标量或嵌套 dict 的键）。
MERGE_FIELDS: tuple[str, ...] = (
    "formula",
    "mw",
    "properties.xlogp3",
    "cas",
    "pubchem.smiles",
    "pubchem.inchikey",
    "iupac_name",
    "properties.melting_point",
    "properties.boiling_point",
    "properties.density",
    "properties.solubility",
    "properties.hbd",
    "properties.hba",
    "name.zh",
    "name.en",
    "pubchem.cid",
)


def get_field(target: Any, path: str) -> Any:
    """按点号路径取值（对象属性 + dict 键混用）；缺失返回 ``None``。"""
    current = target
    for part in path.split("."):
        if current is None:
            return None
        if isinstance(current, dict):
            current = current.get(part)
        else:
            current = getattr(current, part, None)
    return current


def set_field(target: Any, path: str, value: Any) -> None:
    """按点号路径写值；中间缺失的 dict 容器会被创建。"""
    parts = path.split(".")
    current = target
    for part in parts[:-1]:
        if isinstance(current, dict):
            nxt = current.get(part)
            if not isinstance(nxt, dict):
                nxt = {}
                current[part] = nxt
        else:
            nxt = getattr(current, part, None)
            if not isinstance(nxt, dict):
                nxt = {}
                setattr(current, part, nxt)
        current = nxt
    if isinstance(current, dict):
        current[parts[-1]] = value
    else:
        setattr(current, parts[-1], value)


def values_equivalent(path: str, existing: Any, incoming: Any) -> tuple[bool, Any]:
    """同一字段路径的两个值是否「同值」；返回 ``(同值, 应保留/存入的值)``。

    默认按字段值 ``==`` 比较（保持 §7「逐字段比较、不整体比较」）。唯一特例是
    ``properties.solubility``：b-696 之后新数据是 ``{value, unit}``，b-696 之前入库的
    是纯 number（单位未知）。两者**数值相同、只是形状不同**时视为同值——新数据带了
    单位就采信单位（属**补全**，不是冲突）；数值真不同仍判不同，交给调用方记 conflict。
    两边都已是 ``{value, unit}`` 时不走桥接，按整值比较（单位不同 → 仍算冲突）。
    """
    if path == "properties.solubility":
        bridged = _bridge_solubility(existing, incoming)
        if bridged is not None:
            return bridged
    return existing == incoming, existing


def _solubility_pair(value: Any) -> Optional[tuple[float, Any]]:
    """纯 number / ``{value, unit}`` → ``(数值, 单位)``；其它形状返回 ``None``。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value), None
    if isinstance(value, dict):
        number = value.get("value")
        if isinstance(number, (int, float)) and not isinstance(number, bool):
            return float(number), value.get("unit")
    return None


def _bridge_solubility(
    existing: Any, incoming: Any
) -> Optional[tuple[bool, Any]]:
    """历史纯 number ↔ 新 ``{value, unit}`` 的同值判定；不适用返回 ``None``。"""
    if isinstance(existing, dict) and isinstance(incoming, dict):
        return None
    old = _solubility_pair(existing)
    new = _solubility_pair(incoming)
    if old is None or new is None:
        return None
    if old[0] != new[0]:
        return False, existing
    unit = old[1] or new[1]
    if not unit or isinstance(existing, dict):
        # 没有新单位信息，或旧数据已是新形状：原样保留，不重建（避免丢额外键）。
        return True, existing
    return True, {"value": old[0], "unit": unit}


@dataclass
class CompoundDraft:
    """导入器 / 手动新增的候选实体（没有 id，由 repository 决定）。"""

    name: dict[str, Any] = field(default_factory=dict)
    provenance: dict[str, Any] = field(default_factory=dict)
    iupac_name: Optional[str] = None
    cas: Optional[str] = None
    formula: Optional[str] = None
    mw: Optional[float] = None
    pubchem: Optional[dict[str, Any]] = None
    properties: Optional[dict[str, Any]] = None

    @property
    def cid(self) -> Optional[int]:
        return (self.pubchem or {}).get("cid")

    @property
    def inchikey(self) -> Optional[str]:
        return (self.pubchem or {}).get("inchikey")

    def to_dict(self) -> dict[str, Any]:
        """便于逐字段比较的扁平化视图（不含 id / provenance）。"""
        return {
            "name": dict(self.name or {}),
            "iupac_name": self.iupac_name,
            "cas": self.cas,
            "formula": self.formula,
            "mw": self.mw,
            "pubchem": dict(self.pubchem or {}),
            "properties": dict(self.properties or {}),
        }


@dataclass
class MergeResult:
    """``CompoundRepository.merge`` 的结果。"""

    compound: Compound
    created: bool = False
    merged: bool = False
    filled: list[str] = field(default_factory=list)
    conflicts: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


class CompoundRepository(Protocol):
    """分层实体库的共同接口（b-397 补全；14 §2 / D-10）。

    查找顺序固定为 **项目内 → 共享库 → 内置库**（后两层可选）；同 id 时前层遮蔽后层。
    ``list`` 的 ``include_archived`` 语义明确：假值只返回未归档实体，真值连归档一起返回。
    """

    def list(self, *, include_archived: bool = False) -> list[Compound]:
        ...

    def get(self, id: str) -> Optional[Compound]:
        ...

    def save(self, compound: Compound) -> None:
        ...

    def merge(
        self, draft: CompoundDraft, *, overwrite: bool = False
    ) -> MergeResult:
        ...

    def find_by_inchikey(self, inchikey: str) -> Optional[Compound]:
        ...

    def find_by_cid(self, cid: Optional[int]) -> Optional[Compound]:
        ...

    def layer_of(self, id: str) -> Optional[str]:
        """``"project"`` / ``"shared"`` / ``"builtin"`` / ``None``（供 UI 标注来源）。"""
        ...


class ReagentRepository(Protocol):
    """分层试剂库的共同接口（b-408；``08`` §7.2）。

    查找顺序与实体库一致：**项目内 → 共享库 → 内置库**（后两层可选），同 id 前层遮蔽后层。
    写入规则不同：**只允许写项目层**——共享库 / 内置库对试剂是只读的（没有导入器）。
    """

    def list(self, *, project_only: bool = False) -> list[Reagent]:
        ...

    def get(self, id: str) -> Optional[Reagent]:
        ...

    def save(self, reagent: Reagent) -> None:
        ...

    def layer_of(self, id: str) -> Optional[str]:
        """``"project"`` / ``"shared"`` / ``"builtin"`` / ``None``（供 UI 标注来源）。"""
        ...


# --------------------------------------------------------------------------- #
# 实体库 / 试剂库注册表（b-505）
#
# 与 ``ports`` 里的 ProjectStore 注册表同一形状：实现方在导入时
# ``register_*_repository(...)`` 登记，消费方只经 ``get_*_repository(...)``
# 取用——换实现不需要改 UI / CLI 的任何一行。显式 dict、重复 key 报错、
# 不做自动扫描。
# --------------------------------------------------------------------------- #

CompoundRepositoryFactory = Callable[..., CompoundRepository]
ReagentRepositoryFactory = Callable[..., ReagentRepository]

#: 不带 ``key`` 取用时的默认实现键；``adapters.storage.dir_manifest`` 以它注册。
DEFAULT_COMPOUND_REPOSITORY_KEY = "default"
DEFAULT_REAGENT_REPOSITORY_KEY = "default"


class UnknownCompoundRepository(LookupError):
    """``key`` 没有对应的 ``CompoundRepository`` 实现。"""

    def __init__(self, key: str, registered: list[str]) -> None:
        self.key = key
        self.registered = list(registered)
        super().__init__(
            f"未注册的 CompoundRepository {key!r}；"
            f"已注册：{', '.join(self.registered) or '（无）'}"
        )


class UnknownReagentRepository(LookupError):
    """``key`` 没有对应的 ``ReagentRepository`` 实现。"""

    def __init__(self, key: str, registered: list[str]) -> None:
        self.key = key
        self.registered = list(registered)
        super().__init__(
            f"未注册的 ReagentRepository {key!r}；"
            f"已注册：{', '.join(self.registered) or '（无）'}"
        )


_COMPOUND_REPOSITORIES: dict[str, CompoundRepositoryFactory] = {}
_REAGENT_REPOSITORIES: dict[str, ReagentRepositoryFactory] = {}


def register_compound_repository(
    key: str, factory: CompoundRepositoryFactory, *, replace: bool = False
) -> None:
    """显式注册；默认重复 key 立即报错（避免后注册静默覆盖）。

    ``replace=True``：同 key 换掉旧实现，``get_compound_repository`` 立即生效。
    """
    if not key:
        raise ValueError("CompoundRepository 必须有非空 key")
    if key in _COMPOUND_REPOSITORIES and not replace:
        raise ValueError(f"CompoundRepository {key!r} 已注册，不能重复注册")
    _COMPOUND_REPOSITORIES[key] = factory


def registered_compound_repositories() -> list[str]:
    """已注册实现的键（排序）。"""
    return sorted(_COMPOUND_REPOSITORIES)


def get_compound_repository(
    root: Path | str,
    shared_root: Path | str | None = None,
    builtin_root: Path | str | None = None,
    *,
    key: str = DEFAULT_COMPOUND_REPOSITORY_KEY,
) -> CompoundRepository:
    """按 ``key`` 取实现并构造；未注册抛 ``UnknownCompoundRepository``。"""
    try:
        factory = _COMPOUND_REPOSITORIES[key]
    except KeyError:
        raise UnknownCompoundRepository(
            key, registered_compound_repositories()
        ) from None
    return factory(root, shared_root=shared_root, builtin_root=builtin_root)


def register_reagent_repository(
    key: str, factory: ReagentRepositoryFactory, *, replace: bool = False
) -> None:
    """显式注册；默认重复 key 立即报错（避免后注册静默覆盖）。

    ``replace=True``：同 key 换掉旧实现，``get_reagent_repository`` 立即生效。
    """
    if not key:
        raise ValueError("ReagentRepository 必须有非空 key")
    if key in _REAGENT_REPOSITORIES and not replace:
        raise ValueError(f"ReagentRepository {key!r} 已注册，不能重复注册")
    _REAGENT_REPOSITORIES[key] = factory


def registered_reagent_repositories() -> list[str]:
    """已注册实现的键（排序）。"""
    return sorted(_REAGENT_REPOSITORIES)


def get_reagent_repository(
    root: Path | str,
    shared_root: Path | str | None = None,
    builtin_root: Path | str | None = None,
    *,
    key: str = DEFAULT_REAGENT_REPOSITORY_KEY,
) -> ReagentRepository:
    """按 ``key`` 取实现并构造；未注册抛 ``UnknownReagentRepository``。"""
    try:
        factory = _REAGENT_REPOSITORIES[key]
    except KeyError:
        raise UnknownReagentRepository(
            key, registered_reagent_repositories()
        ) from None
    return factory(root, shared_root=shared_root, builtin_root=builtin_root)


__all__ = [
    "MERGE_FIELDS",
    "REAGENT_TYPES",
    "get_field",
    "set_field",
    "values_equivalent",
    "CompoundDraft",
    "MergeResult",
    "CompoundRepository",
    "ReagentRepository",
    "CompoundRepositoryFactory",
    "ReagentRepositoryFactory",
    "UnknownCompoundRepository",
    "UnknownReagentRepository",
    "DEFAULT_COMPOUND_REPOSITORY_KEY",
    "DEFAULT_REAGENT_REPOSITORY_KEY",
    "register_compound_repository",
    "registered_compound_repositories",
    "get_compound_repository",
    "register_reagent_repository",
    "registered_reagent_repositories",
    "get_reagent_repository",
    "Compound",
    "Reagent",
]
