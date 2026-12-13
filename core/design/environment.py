"""环境暴露基准（独立实体类型，b-425）。

环境毒理不是实验目的，而是实验的立足点：本模块只定义**可引用的环境实测基准**，
它不塞进 ``Compound.properties``、不参与 14 §7 的 ``MERGE_FIELDS`` 与 provenance
刷新，也不要求先有实验（记录走项目级 ``baselines/`` 通道）。

三个约定（用户 2026-12-04 拍板）：

1. **append-only**：同一点位多次采样各存一条，id 唯一，历史全留；不覆盖、不去重。
2. 单位与介质自由可选：水体用质量浓度（ng/L / µg/L / mg/L），沉积物用干重（或湿重）
   质量比（µg/kg dw、mg/kg dw），两者是不同介质，不互相换算。
3. DOI 只做**存在性**校验（格式在 core，网络在 ``adapters/citation``）；结论分
   ``exists`` / ``not_found`` / ``error`` 三态，校验结果不阻断保存，只标记。

core 只声明能力（``DoiChecker`` Protocol），不发网络、不做 I/O。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional, Protocol

from .objects import BaselineRef, _extras, _merge_extras, _put
from . import registry_sources

ENVIRONMENT_SCHEMA_VERSION = "1.0"

#: 介质闭集（可扩）：水体 / 沉积物 / 孔隙水 / 土壤 / 生物体。
MEDIA: tuple[str, ...] = ("water", "sediment", "pore_water", "soil", "biota")

#: 质量比基准：干重 / 湿重。只有单位后缀带 ``dw`` / ``ww`` 时才能区分。
BASES: tuple[str, ...] = ("dry", "wet")

#: DOI 格式（core 只校验格式；存在性由 adapters/citation 查网络）。
DOI_RE = re.compile(r"^10\.\d{4,9}/\S+$")

#: DOI 存在性三态。``error`` 与 ``not_found`` 必须分开展示。
DOI_VERDICTS: tuple[str, ...] = ("exists", "not_found", "error")

ID_RE = re.compile(r"^env-[a-z0-9][a-z0-9-]{1,62}$")


def normalize_doi(doi: Any) -> str:
    """DOI 归一：去 ``https://doi.org/`` 前缀、去首尾空白、转小写。"""
    text = str(doi or "").strip()
    for prefix in ("https://doi.org/", "http://doi.org/", "doi:"):
        if text.lower().startswith(prefix):
            text = text[len(prefix):]
            break
    return text.strip().lower()


def is_valid_doi(doi: Any) -> bool:
    """``^10\\.\\d{4,9}/\\S+$``（归一后）。只证格式，不证存在。"""
    return bool(DOI_RE.match(normalize_doi(doi)))


@dataclass
class Citation:
    """文献来源：DOI + 可选题名 / 年份。"""

    doi: str
    title: Optional[str] = None
    year: Optional[int] = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        _put(out, "doi", normalize_doi(self.doi), required=True)
        _put(out, "title", self.title)
        _put(out, "year", self.year)
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Citation":
        return cls(
            doi=str(data.get("doi") or ""),
            title=data.get("title"),
            year=data.get("year"),
        )


@dataclass
class DoiCheck:
    """一次 DOI 存在性校验的结论（落盘字段）。不保存原始响应体。"""

    doi: str
    verdict: str
    checked_at: str
    source: Optional[str] = None
    warnings: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.doi = normalize_doi(self.doi)
        if self.verdict not in DOI_VERDICTS:
            raise ValueError(f"未知的 DOI 校验结论：{self.verdict!r}")

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        _put(out, "doi", self.doi, required=True)
        _put(out, "verdict", self.verdict, required=True)
        _put(out, "checked_at", self.checked_at, required=True)
        _put(out, "source", self.source)
        _put(out, "warnings", list(self.warnings) if self.warnings else None)
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "DoiCheck":
        return cls(
            doi=data.get("doi") or "",
            verdict=data.get("verdict") or "error",
            checked_at=data.get("checked_at") or "",
            source=data.get("source"),
            warnings=list(data.get("warnings") or []),
        )


class DoiChecker(Protocol):
    """DOI 存在性校验能力（core 只声明；网络实现放 ``adapters/citation``）。"""

    def check(self, doi: str) -> DoiCheck:
        ...


# --------------------------------------------------------------------------- #
# DoiChecker 注册表（b-503）
#
# 实现方在导入时 ``register_doi_checker(...)`` 登记，消费方只经
# ``get_doi_checker()`` 取用——换实现（例如离线查本地缓存）不需要改调用方。
# 风格同 ``core.calculators.registry``：显式 dict、重复 key 报错、不做自动扫描。
# --------------------------------------------------------------------------- #

DoiCheckerFactory = Callable[[], DoiChecker]

#: 不带 ``key`` 取用时的默认实现键；``adapters.citation.doi`` 以它注册。
DEFAULT_DOI_CHECKER_KEY = "default"


class UnknownDoiChecker(LookupError):
    """``key`` 没有对应的 ``DoiChecker`` 实现。"""

    def __init__(self, key: str, registered: list[str]) -> None:
        self.key = key
        self.registered = list(registered)
        super().__init__(
            f"未注册的 DoiChecker {key!r}；已注册：{', '.join(self.registered) or '（无）'}"
        )


_DOI_CHECKERS: dict[str, DoiCheckerFactory] = {}


def register_doi_checker(
    key: str, factory: DoiCheckerFactory, *, replace: bool = False
) -> None:
    """显式注册；默认重复 key 立即报错（避免后注册静默覆盖）。

    ``replace=True``：同 key 换掉旧实现（例如换成离线缓存校验源），
    ``get_doi_checker`` 立即生效。
    """
    if not key:
        raise ValueError("DoiChecker 必须有非空 key")
    verdict = registry_sources.adjudicate(
        "doi_checker", key, factory, replace=replace, existing=_DOI_CHECKERS.get(key)
    )
    if verdict == registry_sources.DUPLICATE:
        raise ValueError(f"DoiChecker {key!r} 已注册，不能重复注册")
    if verdict == registry_sources.APPLY:
        _DOI_CHECKERS[key] = factory


def registered_doi_checkers() -> list[str]:
    """已注册实现的键（排序）。"""
    return sorted(_DOI_CHECKERS)


def get_doi_checker(*, key: str = DEFAULT_DOI_CHECKER_KEY) -> DoiChecker:
    """按 ``key`` 取实现并构造；未注册抛 ``UnknownDoiChecker``。"""
    try:
        factory = _DOI_CHECKERS[key]
    except KeyError:
        raise UnknownDoiChecker(key, registered_doi_checkers()) from None
    return factory()


@dataclass
class EnvironmentalBaseline:
    """``library/environments/<id>.json``：一条环境实测基准（append-only）。

    ``compound`` 是引用化合物实体 id + 名称快照（``{"id": "cmp-…", "name": "…"}``）；
    ``unit`` 与 ``basis`` 一起决定干 / 湿重口径；``source`` 记住文献 DOI，
    ``doi_check`` 是校验结论（可为空：离线也能先存）。
    """

    id: str
    compound: dict[str, Any]
    medium: str
    concentration: float
    unit: str
    schema_version: str = ENVIRONMENT_SCHEMA_VERSION
    site: Optional[str] = None
    sampled_at: Optional[str] = None
    basis: Optional[str] = None
    source: Optional[Citation] = None
    doi_check: Optional[DoiCheck] = None
    notes: Optional[str] = None
    archived: bool = False
    extras: dict[str, Any] = field(default_factory=dict)

    _KNOWN = (
        "schema_version", "kind", "id", "compound", "medium", "site",
        "sampled_at", "concentration", "unit", "basis", "source",
        "doi_check", "notes", "archived",
    )

    def validate(self) -> None:
        """结构校验（中文 ``ValueError``）；不查 DOI 存在性。"""
        if not isinstance(self.id, str) or not ID_RE.match(self.id):
            raise ValueError(f"环境基准 id 非法：{self.id!r}（应为 env-…）")
        if not isinstance(self.compound, dict) or not self.compound.get("id"):
            raise ValueError("环境基准必须引用化合物实体 id")
        if not isinstance(self.compound, dict) or not str(
            self.compound.get("name") or ""
        ).strip():
            raise ValueError("环境基准必须带化合物名称快照")
        if self.medium not in MEDIA:
            raise ValueError(f"未知介质：{self.medium!r}（可选：{', '.join(MEDIA)}）")
        if self.basis is not None and self.basis not in BASES:
            raise ValueError(f"未知质量基准：{self.basis!r}（可选：{', '.join(BASES)}）")
        if not str(self.unit or "").strip():
            raise ValueError("环境基准必须带浓度单位")
        try:
            value = float(self.concentration)
        except (TypeError, ValueError):
            raise ValueError("环境基准浓度必须是数值") from None
        if value < 0:
            raise ValueError("环境基准浓度不能为负")
        if self.source is not None and not is_valid_doi(self.source.doi):
            raise ValueError(f"DOI 格式不合法：{self.source.doi!r}")
        if self.doi_check is not None and not is_valid_doi(self.doi_check.doi):
            raise ValueError(f"DOI 校验记录里的 DOI 格式不合法：{self.doi_check.doi!r}")

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        _put(out, "schema_version", self.schema_version, required=True)
        _put(out, "kind", "environmental_baseline", required=True)
        _put(out, "id", self.id, required=True)
        _put(out, "compound", self.compound, required=True)
        _put(out, "medium", self.medium, required=True)
        _put(out, "site", self.site)
        _put(out, "sampled_at", self.sampled_at)
        _put(out, "concentration", self.concentration, required=True)
        _put(out, "unit", self.unit, required=True)
        _put(out, "basis", self.basis)
        _put(out, "source", self.source.to_dict() if self.source else None)
        _put(out, "doi_check", self.doi_check.to_dict() if self.doi_check else None)
        _put(out, "notes", self.notes)
        _put(out, "archived", bool(self.archived))
        return _merge_extras(out, self.extras)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "EnvironmentalBaseline":
        source = data.get("source")
        check = data.get("doi_check")
        return cls(
            id=data.get("id"),
            compound=dict(data.get("compound") or {}),
            medium=data.get("medium"),
            concentration=data.get("concentration"),
            unit=data.get("unit"),
            schema_version=data.get("schema_version", ENVIRONMENT_SCHEMA_VERSION),
            site=data.get("site"),
            sampled_at=data.get("sampled_at"),
            basis=data.get("basis"),
            source=Citation.from_dict(source) if isinstance(source, dict) else None,
            doi_check=DoiCheck.from_dict(check) if isinstance(check, dict) else None,
            notes=data.get("notes"),
            archived=bool(data.get("archived")),
            extras=_extras(data, cls._KNOWN),
        )


def _now_iso() -> str:
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def make_baseline_ref(
    baseline: EnvironmentalBaseline, captured_at: Optional[str] = None
) -> BaselineRef:
    """把一条环境基准冻结成 Study / Experiment 的引用快照（b-440）。

    语义按拍板 6：**存 id + 引用时快照**。以后实体追加新采样（append-only）不影响
    旧实验，旧实验按这份快照复现当时的浓度、单位、介质与 DOI 校验结论。
    """
    return BaselineRef(
        id=baseline.id,
        name=(baseline.compound or {}).get("name"),
        concentration=baseline.concentration,
        unit=baseline.unit,
        medium=baseline.medium,
        basis=baseline.basis,
        doi=baseline.source.doi if baseline.source else None,
        doi_verdict=baseline.doi_check.verdict if baseline.doi_check else None,
        captured_at=captured_at or _now_iso(),
    )


class BaselineRepository(Protocol):
    """环境基准的分层接口（项目内 → 共享库 → 内置库；写入落 ``_target_layer()``）。"""

    def list(self, *, include_archived: bool = False) -> list[EnvironmentalBaseline]:
        ...

    def get(self, id: str) -> Optional[EnvironmentalBaseline]:
        ...

    def add(self, baseline: EnvironmentalBaseline) -> EnvironmentalBaseline:
        """append-only：同 id 已存在则拒绝，不覆盖。"""
        ...

    def layer_of(self, id: str) -> Optional[str]:
        ...


# --------------------------------------------------------------------------- #
# 环境基准库注册表（b-507）
#
# 风格与 ``core.design.entity`` 的 Compound / Reagent 注册表一致：显式 dict、
# 重复 key 报错、不做自动扫描。消费方经 ``get_baseline_repository`` 取用——
# 换一个 BaselineRepository 实现不需要改 UI / CLI 的任何一行。
# --------------------------------------------------------------------------- #

BaselineRepositoryFactory = Callable[..., BaselineRepository]

#: 不带 ``key`` 取用时的默认实现键；``adapters.storage.dir_manifest`` 以它注册。
DEFAULT_BASELINE_REPOSITORY_KEY = "default"


class UnknownBaselineRepository(LookupError):
    """``key`` 没有对应的 ``BaselineRepository`` 实现。"""

    def __init__(self, key: str, registered: list[str]) -> None:
        self.key = key
        self.registered = list(registered)
        super().__init__(
            f"未注册的 BaselineRepository {key!r}；"
            f"已注册：{', '.join(self.registered) or '（无）'}"
        )


_BASELINE_REPOSITORIES: dict[str, BaselineRepositoryFactory] = {}


def register_baseline_repository(
    key: str, factory: BaselineRepositoryFactory, *, replace: bool = False
) -> None:
    """显式注册；默认重复 key 立即报错（避免后注册静默覆盖）。

    ``replace=True``：同 key 换掉旧实现，``get_baseline_repository`` 立即生效。
    """
    if not key:
        raise ValueError("BaselineRepository 必须有非空 key")
    if key in _BASELINE_REPOSITORIES and not replace:
        raise ValueError(f"BaselineRepository {key!r} 已注册，不能重复注册")
    _BASELINE_REPOSITORIES[key] = factory


def registered_baseline_repositories() -> list[str]:
    """已注册实现的键（排序）。"""
    return sorted(_BASELINE_REPOSITORIES)


def get_baseline_repository(
    root: Path | str,
    shared_root: Path | str | None = None,
    builtin_root: Path | str | None = None,
    *,
    key: str = DEFAULT_BASELINE_REPOSITORY_KEY,
) -> BaselineRepository:
    """按 ``key`` 取实现并构造；未注册抛 ``UnknownBaselineRepository``。"""
    try:
        factory = _BASELINE_REPOSITORIES[key]
    except KeyError:
        raise UnknownBaselineRepository(
            key, registered_baseline_repositories()
        ) from None
    return factory(root, shared_root=shared_root, builtin_root=builtin_root)


__all__ = [
    "ENVIRONMENT_SCHEMA_VERSION",
    "MEDIA",
    "BASES",
    "DOI_RE",
    "DOI_VERDICTS",
    "ID_RE",
    "normalize_doi",
    "is_valid_doi",
    "Citation",
    "DoiCheck",
    "DoiChecker",
    "DoiCheckerFactory",
    "UnknownDoiChecker",
    "DEFAULT_DOI_CHECKER_KEY",
    "register_doi_checker",
    "registered_doi_checkers",
    "get_doi_checker",
    "EnvironmentalBaseline",
    "BaselineRepository",
    "BaselineRepositoryFactory",
    "UnknownBaselineRepository",
    "DEFAULT_BASELINE_REPOSITORY_KEY",
    "register_baseline_repository",
    "registered_baseline_repositories",
    "get_baseline_repository",
    "make_baseline_ref",
]
