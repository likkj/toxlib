"""注册来源追踪与「同一 key 多实现」裁决（b-603 阶段 2c）。

**为什么需要**：后端有 12 个「二选一」型扩展点（assay / experiment_type /
calculator / exporter / koc_method / run_artifact / record_channel / doi_checker /
external_tool / analysis / figure_renderer / service），内置与插件可能注册同一个 key。以前 ``register_*`` 只有
``replace`` 一个开关、且不留来源，冲突既看不见也无法让用户选。

**本模块只做簿记与裁决，不碰 IO、不 import adapters**（原则 1 判据④）。用户选择
存在 ``settings.json``，由 adapters 在启动时经 :func:`set_choices` 注入。

形状（三方）：

- **候选**：同一 ``(registry, key)`` 下每个**来源**（内置 ``builtin`` / 插件
  ``plugin_id``）各一条，保留实现对象、版本、注册时间。只登记**实际调用过
  ``register_*`` 的实现**——manifest ``provides`` 只是声明，声明了没注册不产生候选。
- **生效者**：注册表字典里真正被 ``get_*`` 取到的那个来源。
- **用户选择**：``{registry: {key: source_id}}``，``source_id`` 是 ``builtin`` 或
  ``plugin_id``。

裁决规则（:func:`adjudicate` 的返回值，调用方据此决定是否写进注册表字典）：

============================  =========================================
情形                            结果
============================  =========================================
该 key 首次注册                 ``apply``（成为生效者）
同来源重复 + replace            ``apply``（代码层显式覆盖，旧行为）
同来源重复 + 无 replace          ``duplicate``（调用方抛原有 ValueError）
不同来源重复 + 用户选了新来源     ``apply``（顶替）
不同来源重复 + 用户选了旧来源     ``skip``（登记候选，不生效）
不同来源重复 + 用户未选           ``skip``（保持内置/先注册者生效，登记候选）
============================  =========================================

「同来源重复」保留旧的「重复注册立即报错」语义，既有测试与内置触发路径不受影响；
跨来源重复不再报错，而是登记候选、等用户选择——这就是「内置默认打开、插件可顶替」。
"""

from __future__ import annotations

import contextlib
import contextvars
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Iterator, Mapping, Optional

#: 内置来源标识。插件来源标识用 ``plugin_id``（见 :class:`RegistrationSource`）。
BUILTIN_SOURCE = "builtin"

#: 纳入选择机制的 12 个后端扩展点。前端 slot / command / context_menu 是「并存」型，
#: 不同 id 挂同一 host 是合法扩展，不参与本机制（见插件制作指南 §9.1）。
#: b-1092 起 ``service`` 加入：key 是服务键（design.read / reagent.library / ...）。
REGISTRY_NAMES: tuple[str, ...] = (
    "assay",
    "experiment_type",
    "calculator",
    "exporter",
    "koc_method",
    "run_artifact",
    "record_channel",
    "doi_checker",
    "external_tool",
    "analysis",
    "figure_renderer",
    "service",
)

#: :func:`adjudicate` 的返回值闭集。
APPLY = "apply"
SKIP = "skip"
DUPLICATE = "duplicate"


@dataclass(frozen=True)
class RegistrationSource:
    """一次注册的来源。``plugin_id`` 非空时来源标识就是它，否则是 ``builtin``。"""

    source: str = BUILTIN_SOURCE
    plugin_id: str = ""
    version: str = ""

    @property
    def ident(self) -> str:
        """存进 ``registry_choices`` 的值：插件 id，内置为 ``builtin``。"""
        return self.plugin_id or self.source or BUILTIN_SOURCE


@dataclass
class Candidate:
    registry: str
    key: str
    impl: object
    source: RegistrationSource
    registered_at: str


# (registry, key) -> {来源标识: 候选}；每个来源只保留最近一次实现。
_candidates: dict[tuple[str, str], dict[str, Candidate]] = {}
# (registry, key) -> 当前生效的来源标识
_active: dict[tuple[str, str], str] = {}
# {registry: {key: source_id}}，由 adapters 从 settings.json 注入。
_choices: dict[str, dict[str, str]] = {}
# 注册表字典归各 registry 模块所有；reset() 清空簿记后由这些钩子按仍在字典里的
# 实现恢复来源追踪，避免「注册表有实现、来源簿记却是空」的脱节状态。
_resync_hooks: dict[str, Callable[[], None]] = {}

_current: contextvars.ContextVar[Optional[RegistrationSource]] = contextvars.ContextVar(
    "toxlib_registration_source", default=None
)


def _now_iso() -> str:
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


# --------------------------------------------------------------------------- #
# 来源上下文：adapters 在 import 某个插件前设置，加载后复位
# --------------------------------------------------------------------------- #
def current_source() -> RegistrationSource:
    """当前注册来源；没有显式设置时视为内置。"""
    return _current.get() or RegistrationSource()


@contextlib.contextmanager
def registration_source(
    *, source: str = BUILTIN_SOURCE, plugin_id: str = "", version: str = ""
) -> Iterator[RegistrationSource]:
    """在 ``with`` 块内的 ``register_*`` 都记到这个来源上。"""
    value = RegistrationSource(source=source, plugin_id=plugin_id, version=version)
    token = _current.set(value)
    try:
        yield value
    finally:
        _current.reset(token)


# --------------------------------------------------------------------------- #
# 用户选择（adapters 注入；core 不读文件）
# --------------------------------------------------------------------------- #
def set_choices(choices: Optional[Mapping[str, Any]]) -> None:
    """注入用户选择。形状不对的项直接忽略，不让坏配置把进程带下去。"""
    global _choices
    clean: dict[str, dict[str, str]] = {}
    if isinstance(choices, Mapping):
        for registry, keys in choices.items():
            if not isinstance(registry, str) or not isinstance(keys, Mapping):
                continue
            inner: dict[str, str] = {}
            for key, source in keys.items():
                if isinstance(key, str) and key and isinstance(source, str) and source:
                    inner[key] = source
            if inner:
                clean[registry] = inner
    _choices = clean


def get_choices() -> dict[str, dict[str, str]]:
    return {registry: dict(keys) for registry, keys in _choices.items()}


def choice_for(registry: str, key: str) -> Optional[str]:
    return _choices.get(registry, {}).get(key)


# --------------------------------------------------------------------------- #
# 裁决
# --------------------------------------------------------------------------- #
def adjudicate(
    registry: str,
    key: str,
    impl: object,
    *,
    replace: bool = False,
    existing: object = None,
) -> str:
    """登记一次注册并返回裁决（``apply`` / ``skip`` / ``duplicate``）。

    ``existing`` 是注册表字典里该 key 现有的实现（没有则 ``None``）。用途：像
    ``experiment_types.REGISTRY`` 那样字面量预置、没经过 ``register_*`` 的项，第一次
    被注册时补登成内置候选，这样「重复注册报错 / 插件顶替」的判定与真实字典一致。

    调用方：``apply`` → 写进注册表字典；``skip`` → 什么都不做（候选已登记）；
    ``duplicate`` → 抛它原有的「已注册，不能重复注册」错误。
    """
    source = current_source()
    sid = source.ident
    bucket = _candidates.setdefault((registry, key), {})
    active = _active.get((registry, key))
    if active is None and existing is not None:
        # 注册表里已有、但追踪里没有：当作内置项补登（保留现有实现对象）。
        bucket.setdefault(
            BUILTIN_SOURCE,
            Candidate(registry, key, existing, RegistrationSource(), _now_iso()),
        )
        _active[(registry, key)] = BUILTIN_SOURCE
        active = BUILTIN_SOURCE

    if active is None:
        bucket[sid] = Candidate(registry, key, impl, source, _now_iso())
        _active[(registry, key)] = sid
        return APPLY

    if active == sid:
        if replace:
            bucket[sid] = Candidate(registry, key, impl, source, _now_iso())
            return APPLY
        # 同来源重复注册、且没声明 replace：保留既有报错语义（无论实现是否同一对象）。
        return DUPLICATE

    # 不同来源：登记候选（即使这次不生效），再按用户选择裁决。
    bucket[sid] = Candidate(registry, key, impl, source, _now_iso())
    choice = choice_for(registry, key)
    if choice is not None:
        if choice == sid:
            _active[(registry, key)] = sid
            return APPLY
        return SKIP
    # 用户未选：保持当前生效者不动，新来的记为「候选但未选中」。
    return SKIP


# --------------------------------------------------------------------------- #
# 查询：候选 / 生效者 / 冲突 / 自省快照
# --------------------------------------------------------------------------- #
def active_source(registry: str, key: str) -> Optional[str]:
    return _active.get((registry, key))


def candidates_for(registry: str, key: str) -> list[Candidate]:
    bucket = _candidates.get((registry, key), {})
    return list(bucket.values())


def _label(impl: object) -> str:
    for attr in ("display_name", "description", "name", "title"):
        try:
            value = getattr(impl, attr, None)
        except Exception:  # 属性访问不应把自省端点带崩
            continue
        if isinstance(value, str) and value:
            return value
    return ""


def _candidate_dict(candidate: Candidate) -> dict[str, Any]:
    return {
        "source": candidate.source.ident,
        "plugin_id": candidate.source.plugin_id,
        "version": candidate.source.version,
        "registered_at": candidate.registered_at,
        "label": _label(candidate.impl),
    }


def conflicts() -> list[dict[str, Any]]:
    """未决冲突：同一 ``(registry, key)`` 有 ≥2 个来源、且用户尚未选择。"""
    result: list[dict[str, Any]] = []
    for (registry, key), bucket in sorted(_candidates.items()):
        if len(bucket) < 2 or choice_for(registry, key) is not None:
            continue
        result.append(
            {
                "registry": registry,
                "key": key,
                "active": _active.get((registry, key)),
                "candidates": [
                    _candidate_dict(item) for item in bucket.values()
                ],
            }
        )
    return result


def snapshot() -> dict[str, Any]:
    """供 ``GET /api/registrations`` 的自省快照（纯数据，不含实现对象）。

    ``registries`` 预置全部已知注册表（无候选的给空对象），这样 ``toxlib plugin
    registrations`` 能一次列出「所有注册表与可替换键」，不用调用方再拼清单。
    """
    registries: dict[str, dict[str, Any]] = {name: {} for name in REGISTRY_NAMES}
    for (registry, key), bucket in sorted(_candidates.items()):
        active = _active.get((registry, key))
        choice = choice_for(registry, key)
        candidates = [_candidate_dict(item) for item in bucket.values()]
        registries.setdefault(registry, {})[key] = {
            "active": active,
            "choice": choice,
            "candidates": candidates,
            "conflict": len(bucket) > 1 and choice is None,
            # 用户已选，但本进程生效者还是旧的——要重启才切换。
            "pending_restart": bool(choice and active != choice),
        }
    return {
        "registries": registries,
        "conflicts": conflicts(),
        "choices": get_choices(),
        "registries_known": list(REGISTRY_NAMES),
    }


def snapshot_state(registry: str) -> dict[str, Any]:
    """截取单个注册表的候选 / 生效者簿记（b-1092 attempt-2：用于失败回滚）。"""
    return {
        "candidates": {
            key: dict(bucket)
            for key, bucket in _candidates.items()
            if key[0] == registry
        },
        "active": {
            key: value
            for key, value in _active.items()
            if key[0] == registry
        },
    }


def restore_state(state: Mapping[str, Any], registry: str) -> None:
    """把单个注册表的候选 / 生效者簿记还原成 :func:`snapshot_state` 的快照。"""
    for key in [key for key in _candidates if key[0] == registry]:
        del _candidates[key]
    for key, bucket in (state.get("candidates") or {}).items():
        _candidates[key] = dict(bucket)
    for key in [key for key in _active if key[0] == registry]:
        del _active[key]
    for key, value in (state.get("active") or {}).items():
        _active[key] = value


def register_resync(registry: str, hook: Callable[[], None]) -> None:
    """登记注册表模块的重同步钩子：``reset()`` 清空簿记后调用，按注册表字典重建来源。"""
    if not isinstance(registry, str) or not registry or not callable(hook):
        raise ValueError("register_resync 需要非空 registry 与可调用 hook")
    _resync_hooks[registry] = hook


def reset() -> None:
    """清空追踪状态（**不动各注册表字典本身**；测试隔离用）。

    清空后调用已登记的 :func:`register_resync` 钩子，让仍留在注册表字典里的实现
    重新登记来源（如已加载的 analysis 内置/插件后端），保证 ``active_source`` 与
    注册表状态一致，不因调用顺序不同而返回 None。
    """
    _candidates.clear()
    _active.clear()
    _choices.clear()
    for hook in list(_resync_hooks.values()):
        hook()


__all__ = [
    "BUILTIN_SOURCE",
    "REGISTRY_NAMES",
    "APPLY",
    "SKIP",
    "DUPLICATE",
    "RegistrationSource",
    "Candidate",
    "current_source",
    "registration_source",
    "set_choices",
    "get_choices",
    "choice_for",
    "adjudicate",
    "active_source",
    "candidates_for",
    "conflicts",
    "snapshot",
    "snapshot_state",
    "restore_state",
    "register_resync",
    "reset",
]
