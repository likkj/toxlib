"""模块/插件正式服务扩展点（b-1092 · 插件化批次 3）。

**定位**：模块与插件之间的正式能力通信走「服务注册表 + 解析」，纯协议与簿记放
本模块（不 import adapters、不碰 IO，原则 1 判据④）；内置 provider 在
``adapters/services/builtin.py`` 导入时以 ``source='builtin'`` 注册；插件后端在
入口 ``plugin.py`` import 期（``adapters.plugins.manager`` 已设置
``registry_sources.registration_source``）调用 :func:`register_service`。

**候选 / 冲突 / 裁决**复用 :mod:`core.design.registry_sources`（``registry='service'``）：

============================  =========================================
情形                            结果
============================  =========================================
该 key 首次注册                 ``apply``（成为生效者）
同来源重复 + replace            ``apply``（显式覆盖）
同来源重复 + 无 replace          ``duplicate`` → 抛 ``ValueError``
不同来源重复 + 用户选了新来源     ``apply``（顶替）
不同来源重复 + 用户选了旧来源     ``skip``（候选已登记）
不同来源重复 + 用户未选           ``skip``（先注册者继续生效，登记候选）
============================  =========================================

用户选择存 ``settings.json`` 的 ``registry_choices.service.<key> = <source_id>``，
跨来源顶替重启后生效（不承诺热卸载）。manifest 的
``provides: [{"registry": "service", "key": "design.read", "replace": ...}]`` 只是
*声明*，声明了但代码没调用 :func:`register_service` 不产生候选（与其它后端扩展点
同口径）。

首批契约（内置 provider 全部实现，插件可用同 key 提供替代实现）：

- ``design.read``：实验设计只读视图（快照 / 组投影 / 展示名）
- ``reagent.library``：试剂库列表 / 单项 / 引用快照 / 差异 / 引用扫描
- ``compound.library``：化合物库列表 / 单项 / 显示名
- ``record.query``：实验记录列表 / 单项 / 分析行展开（含设计组名归并）

自定义服务键同样可注册（如 ``my-plugin.capability``），宿主只做类型/来源簿记，
接口语义由提供方与使用方约定。
"""

from __future__ import annotations

import contextlib
import re
from pathlib import Path
from typing import Any, Iterator, Mapping, Optional, Protocol, runtime_checkable

from . import registry_sources

SERVICE_REGISTRY = "service"
SERVICE_API_VERSION = "1.0"

DESIGN_READ = "design.read"
REAGENT_LIBRARY = "reagent.library"
COMPOUND_LIBRARY = "compound.library"
RECORD_QUERY = "record.query"

#: 首批内置服务键（顺序稳定，供文档 / 自省 / 测试引用）。
SERVICE_KEYS: tuple[str, ...] = (
    DESIGN_READ,
    REAGENT_LIBRARY,
    COMPOUND_LIBRARY,
    RECORD_QUERY,
)

_KEY_RE = re.compile(r"^[a-z][a-z0-9_.-]*$")
_VERSION_RE = re.compile(r"^[0-9]+(?:\.[0-9]+)*$")


class ServiceError(Exception):
    """服务层稳定错误基类（带机器码与消息）。"""

    def __init__(self, code: str, message: str, *, details: Optional[dict] = None) -> None:
        self.code = code
        self.message = message
        self.details = details or {}
        super().__init__(message)


class UnknownService(ServiceError, LookupError):
    """按 key 取不到服务（未注册 / 被停用插件未加载）。"""

    def __init__(self, key: str, registered: list[str]) -> None:
        self.key = key
        self.registered = list(registered)
        super().__init__(
            "E_SERVICE_UNAVAILABLE",
            f"未注册的服务 {key!r}；已注册：{', '.join(self.registered) or '（无）'}",
            details={"key": key, "registered": list(self.registered)},
        )


class ServiceVersionMismatch(ServiceError, LookupError):
    """服务已注册但 api_version 低于调用方要求。"""

    def __init__(self, key: str, required: str, actual: str) -> None:
        self.key = key
        self.required = required
        self.actual = actual
        super().__init__(
            "E_SERVICE_VERSION_MISMATCH",
            f"服务 {key!r} 版本 {actual!r} 低于要求的 {required!r}",
            details={"key": key, "required": required, "actual": actual},
        )


class ServiceDataError(ServiceError):
    """内置 provider 读不到目标数据时的稳定错误（服务层包装存储异常）。"""


@runtime_checkable
class DesignReadService(Protocol):
    """``design.read``：实验设计只读契约（b-1092）。"""

    key: str
    api_version: str

    def get_design(self, project_root: Any, exp_id: str) -> dict[str, Any]:
        """读项目里某实验的设计快照。"""
        ...

    def snapshot_from_experiment(self, experiment: Any) -> dict[str, Any]:
        """把内存中的 Experiment 对象投影成设计快照（不读盘）。"""
        ...

    def group_infos(self, source: Any) -> Optional[tuple[dict[str, Any], ...]]:
        """设计组 → ``core.calculators.count`` design_groups port（``[{id, role, n}]``）。"""
        ...

    def group_displays(self, source: Any) -> dict[str, str]:
        """``{组编号: 显示名}``（旧记录组名分析归并口径）。"""
        ...

    def group_display_name(self, group: Any) -> str:
        """单个设计组的显示名（组编号 + 空格 + 组标签）。"""
        ...


@runtime_checkable
class ReagentLibraryService(Protocol):
    """``reagent.library``：试剂库只读 + 引用快照契约（b-1092）。"""

    key: str
    api_version: str

    def list(
        self, project_root: Any, q: str = "", *, project_only: bool = False
    ) -> list[dict[str, Any]]:
        ...

    def get(self, project_root: Any, reagent_id: str) -> Optional[dict[str, Any]]:
        ...

    def snapshot(
        self, project_root: Any, reagent_id: str
    ) -> Optional[dict[str, Any]]:
        ...

    def snapshot_from_item(self, item: Any) -> Optional[dict[str, Any]]:
        ...

    def diff(self, snapshot: Any, current: Any) -> list[dict[str, Any]]:
        ...

    def scan_references(
        self, project_root: Any, ref_id: Optional[str] = None
    ) -> list[dict[str, Any]]:
        ...

    def stored_dicts(self, project_root: Any) -> dict[str, dict[str, Any]]:
        """库内存量条目（``{id: 落盘字典}``，实验复制计划输入）。"""
        ...


@runtime_checkable
class CompoundLibraryService(Protocol):
    """``compound.library``：化合物库只读契约（b-1092）。"""

    key: str
    api_version: str

    def list(
        self,
        project_root: Any,
        q: str = "",
        *,
        include_archived: bool = False,
    ) -> list[dict[str, Any]]:
        ...

    def get(self, project_root: Any, compound_id: str) -> Optional[dict[str, Any]]:
        ...

    def display_name(self, project_root: Any, compound_id: str) -> Optional[str]:
        ...

    def stored_dicts(self, project_root: Any) -> dict[str, dict[str, Any]]:
        ...


@runtime_checkable
class RecordQueryService(Protocol):
    """``record.query``：实验记录查询契约（b-1092）。"""

    key: str
    api_version: str

    def list(
        self,
        project_root: Any,
        *,
        exp: Optional[str] = None,
        kind: Optional[str] = None,
        since: Optional[str] = None,
        until: Optional[str] = None,
        q: Optional[str] = None,
        history: Any = None,
    ) -> list[dict[str, Any]]:
        ...

    def get(self, project_root: Any, record_id: str) -> Optional[dict[str, Any]]:
        ...

    def rows(
        self,
        project_root: Any,
        record_ids: list[str],
        wanted_exp: Optional[str] = None,
        warnings: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        ...


#: 已知服务键 → 必须实现的方法名（对象式契约校验）。
CONTRACT_METHODS: dict[str, tuple[str, ...]] = {
    DESIGN_READ: (
        "get_design",
        "snapshot_from_experiment",
        "group_infos",
        "group_displays",
        "group_display_name",
    ),
    REAGENT_LIBRARY: (
        "list",
        "get",
        "snapshot",
        "snapshot_from_item",
        "diff",
        "scan_references",
        "stored_dicts",
    ),
    COMPOUND_LIBRARY: ("list", "get", "display_name", "stored_dicts"),
    RECORD_QUERY: ("list", "get", "rows"),
}

_SERVICES: dict[str, Any] = {}
# key -> 注册时来源（b-1424：``registry_sources.reset()`` 清簿记后据此恢复追踪）
_SERVICE_SOURCES: dict[str, registry_sources.RegistrationSource] = {}


def _version_tuple(value: Any, *, label: str) -> tuple[int, ...]:
    text = str(value or "").strip()
    if not _VERSION_RE.match(text):
        raise ValueError(f"{label} 必须是点分隔数字版本（如 1.0 或 1.2.3）：{value!r}")
    parts = [int(part) for part in text.split(".")]
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def _require_service_shape(service: Any) -> tuple[str, str]:
    key = getattr(service, "key", None)
    if not isinstance(key, str) or not _KEY_RE.match(key):
        raise ValueError(
            "服务对象的 key 必须是非空小写标识（a-z / 0-9 / _ / . / -，字母开头）："
            f"{key!r}"
        )
    api_version = getattr(service, "api_version", None)
    if not isinstance(api_version, str) or not _VERSION_RE.match(api_version.strip()):
        raise ValueError(
            f"服务 {key!r} 必须有 api_version（点分隔数字版本，如 1.0）：{api_version!r}"
        )
    required = CONTRACT_METHODS.get(key)
    if required:
        missing = [
            name
            for name in required
            if not callable(getattr(service, name, None))
        ]
        if missing:
            raise ValueError(
                f"服务 {key!r} 不符合契约，缺少方法：{', '.join(missing)}"
            )
    return key, api_version.strip()


def register_service(service: Any, *, replace: bool = False) -> Any:
    """注册一个服务提供者；返回 ``service``。

    - ``service.key`` 非空小写标识、``service.api_version`` 点分隔版本；
    - 已知服务键按 :data:`CONTRACT_METHODS` 检查方法齐全；
    - 同来源重复 + ``replace=False`` → ``ValueError``；同来源 + ``replace=True`` 覆盖；
    - 跨来源按 :func:`registry_sources.adjudicate` 裁决（默认保留先注册者并登记候选，
      用户经 ``registry_choices.service.<key>`` 选定后重启顶替）。
    """
    key, _api_version = _require_service_shape(service)
    verdict = registry_sources.adjudicate(
        SERVICE_REGISTRY,
        key,
        service,
        replace=bool(replace),
        existing=_SERVICES.get(key),
    )
    if verdict == registry_sources.DUPLICATE:
        raise ValueError(f"服务 {key!r} 已注册，不能重复注册（replace=True 可显式覆盖）")
    if verdict == registry_sources.APPLY:
        _SERVICES[key] = service
        _SERVICE_SOURCES[key] = registry_sources.current_source()
    return service


def _resync_sources() -> None:
    """按已注册服务重建 service 来源追踪（``registry_sources.reset()`` 钩子）。

    ``reset()`` 只清簿记、不动 ``_SERVICES``；这里把仍在字典里的每个服务按注册时
    记录的来源重新登记，保证任何调用顺序下 ``active_source("service", key)`` 非空。
    """
    for key in sorted(_SERVICES):
        if registry_sources.active_source(SERVICE_REGISTRY, key) is not None:
            continue
        source = _SERVICE_SOURCES.get(key) or registry_sources.RegistrationSource()
        with registry_sources.registration_source(
            source=source.source, plugin_id=source.plugin_id, version=source.version
        ):
            registry_sources.adjudicate(
                SERVICE_REGISTRY, key, _SERVICES[key], replace=True
            )


registry_sources.register_resync(SERVICE_REGISTRY, _resync_sources)


def get_service(key: str, *, version_min: Optional[str] = None) -> Any:
    """按 key 取当前生效服务；未注册抛 :class:`UnknownService`。

    ``version_min`` 给出时要求生效服务的 ``api_version >= version_min``（点分隔数字
    逐段比较），否则抛 :class:`ServiceVersionMismatch`。
    """
    text = str(key or "").strip()
    service = _SERVICES.get(text)
    if service is None:
        raise UnknownService(text, registered_services())
    if version_min is not None:
        required = _version_tuple(version_min, label="version_min")
        actual_text = str(getattr(service, "api_version", "0"))
        actual = _version_tuple(actual_text, label="api_version")
        if actual < required:
            raise ServiceVersionMismatch(text, str(version_min), actual_text)
    return service


def has_service(key: str) -> bool:
    return str(key or "").strip() in _SERVICES


def registered_services() -> list[str]:
    return sorted(_SERVICES)


@contextlib.contextmanager
def registration_transaction() -> Iterator[None]:
    """包住一次插件 import 的服务注册：块内抛异常时回滚服务生效表与来源簿记。

    只回滚 ``service`` 注册表（``_SERVICES`` 与 ``registry_sources`` 的 service 段）；
    插件 import 期间若还直接改动了其它注册表 / 事件订阅，不在此事务范围，由调用方
    自行清理（manager 目前只承诺服务注册不残留）。
    """
    services_before = dict(_SERVICES)
    sources_before = dict(_SERVICE_SOURCES)
    registry_before = registry_sources.snapshot_state(SERVICE_REGISTRY)
    try:
        yield
    except BaseException:
        _SERVICES.clear()
        _SERVICES.update(services_before)
        _SERVICE_SOURCES.clear()
        _SERVICE_SOURCES.update(sources_before)
        registry_sources.restore_state(registry_before, SERVICE_REGISTRY)
        raise


def active_source(key: str) -> Optional[str]:
    """当前生效来源标识（``builtin`` 或插件 id）；未追踪到返回 ``None``。"""
    return registry_sources.active_source(SERVICE_REGISTRY, str(key))


def snapshot() -> dict[str, Any]:
    """服务注册自省快照（``GET /api/services``）。

    纯数据，不含实现对象：每个 key 的生效来源 / 版本 / 候选 / 冲突 / pending_restart，
    外加已知契约方法表。与 ``GET /api/registrations`` 的 ``service`` 段同源。
    """
    registry_snapshot = registry_sources.snapshot()["registries"].get(
        SERVICE_REGISTRY, {}
    )
    keys = sorted(set(_SERVICES) | set(registry_snapshot))
    services: dict[str, dict[str, Any]] = {}
    for key in keys:
        entry = dict(registry_snapshot.get(key) or {})
        impl = _SERVICES.get(key)
        entry.setdefault("active", active_source(key))
        entry.setdefault("choice", registry_sources.choice_for(SERVICE_REGISTRY, key))
        entry.setdefault(
            "candidates",
            [
                {
                    "source": item.source.ident,
                    "plugin_id": item.source.plugin_id,
                    "version": item.source.version,
                    "registered_at": item.registered_at,
                    "label": "",
                }
                for item in registry_sources.candidates_for(SERVICE_REGISTRY, key)
            ],
        )
        entry.setdefault("conflict", False)
        entry.setdefault("pending_restart", False)
        entry["api_version"] = (
            str(getattr(impl, "api_version", "")) if impl is not None else ""
        )
        services[key] = entry
    conflicts = [
        item
        for item in registry_sources.conflicts()
        if item.get("registry") == SERVICE_REGISTRY
    ]
    return {
        "services": services,
        "registered": registered_services(),
        "conflicts": conflicts,
        "contracts": {
            key: {
                "api_version": SERVICE_API_VERSION,
                "methods": list(methods),
            }
            for key, methods in CONTRACT_METHODS.items()
        },
    }


__all__ = [
    "SERVICE_REGISTRY",
    "SERVICE_API_VERSION",
    "DESIGN_READ",
    "REAGENT_LIBRARY",
    "COMPOUND_LIBRARY",
    "RECORD_QUERY",
    "SERVICE_KEYS",
    "CONTRACT_METHODS",
    "ServiceError",
    "UnknownService",
    "ServiceVersionMismatch",
    "ServiceDataError",
    "DesignReadService",
    "ReagentLibraryService",
    "CompoundLibraryService",
    "RecordQueryService",
    "register_service",
    "get_service",
    "has_service",
    "registered_services",
    "registration_transaction",
    "active_source",
    "snapshot",
]
