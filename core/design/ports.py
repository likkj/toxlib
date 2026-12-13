"""M2a 四个 port（``typing.Protocol``）与配套的只读视图类型。

签名依据 ``docs/architecture/09_对象模型与板模型.md`` §6 / §7。port 只声明能力，
实现放在提供方一侧（存储、core/design/adapters、core/calculators/plate/adapters）。

本模块不含实现，只保证类型可被后续层 import。

``BoardView`` / ``WellCell`` / ``GroupView`` 的声明在 ``core/calculators/plate/ports.py``
（09 §6 的归属），这里 re-export 以保持原有导入面。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional, Protocol

from .objects import AssetRef, DesignGroup, Plate, Project, Run
from core.calculators.plate.ports import BoardView, GroupView, WellCell

#: JSON 值（任意嵌套可序列化值）
JsonValue = Any
#: run 目录名（08 §1.4）
RunId = str
#: 规则集 / 计算器 / 方法模板的描述符引用（D-36 / D-09：仅参考，可为 None）
RuleSetRef = str
CalculatorRef = str
MethodTemplateRef = str


@dataclass
class RunBundle:
    """``ProjectStore.write_run`` 的入参：manifest + 产物字节。"""

    manifest: Run
    outputs: dict[str, bytes] = field(default_factory=dict)


@dataclass
class CheckableFields:
    """``CheckableExperiment`` 的封闭字段集（01 §4.3 定稿的 7 组字段）。"""

    purity_pct: Optional[float] = None
    nominal_conc: Optional[float] = None
    measured_conc: Optional[float] = None
    solvent: Optional[dict[str, Any]] = None
    solubility_limit: Optional[float] = None
    n_per_group: Optional[int] = None
    groups: list[DesignGroup] = field(default_factory=list)
    replicates: Optional[dict[str, Any]] = None


@dataclass
class FieldSpec:
    """``EditableExperiment.describe`` 的字段描述。"""

    name: str
    type: str
    required: bool = False
    enum: Optional[list[str]] = None
    unit: Optional[str] = None


@dataclass
class FieldIssue:
    """``EditableExperiment.issues``：只查类型 / 范围，不做规范校验（D-36）。"""

    path: str
    message: str


class ProjectStore(Protocol):
    """项目读写。目录布局是实现的私事（09 §6）。

    锁生命周期（``read_only`` / ``acquire`` / ``release``）是消费方（CLI / UI 的
    写会话）实际依赖的能力，故一并写进协议（b-503）。
    """

    @property
    def read_only(self) -> bool:
        ...

    #: 只读时记录持锁者（``{}`` = 无锁 / 未知），供 ``ProjectLocked`` 报告。
    lock_holder: dict[str, Any]

    def acquire(self) -> Any:
        """尝试取写锁；已被他人持有时转只读并返回 ``None``。"""
        ...

    def release(self) -> None:
        ...

    def load(self) -> Project:
        ...

    def save(self, project: Project) -> None:
        ...

    def list_plates(self) -> list[Plate]:
        ...

    def load_plate(self, plate_id: str) -> Plate:
        ...

    def save_plate(self, plate: Plate) -> str:
        ...

    def list_assets(self) -> list[AssetRef]:
        ...

    def resolve_asset(self, ref: AssetRef) -> Optional[bytes]:
        """``None`` = 缺失，不抛（09 §8.2）。"""
        ...

    def write_run(self, bundle: RunBundle) -> RunId:
        ...

    def read_run(self, run_id: RunId) -> Optional[RunBundle]:
        ...


class CheckableExperiment(Protocol):
    """规则 / 方法层可读的最小字段视图。"""

    @property
    def exp_id(self) -> str:
        ...

    @property
    def type(self) -> str:
        ...

    def fields(self) -> CheckableFields:
        ...


class EditableExperiment(Protocol):
    """呈现读 / 写侧视图。"""

    def describe(self) -> list[FieldSpec]:
        ...

    def get(self, path: str) -> JsonValue:
        ...

    def set(self, path: str, value: JsonValue) -> None:
        ...

    def issues(self) -> list[FieldIssue]:
        ...


class ExperimentType(Protocol):
    """实验类型注册项（09 §7）：一个 ``type_key`` 一个实现。"""

    type_key: str

    def ruleset(self) -> Optional[RuleSetRef]:
        ...

    def calculator(self) -> Optional[CalculatorRef]:
        ...

    def method_template(self) -> Optional[MethodTemplateRef]:
        ...


# --------------------------------------------------------------------------- #
# ProjectStore 注册表（b-503）
#
# 实现方在导入时 ``register_project_store(...)`` 登记，消费方只经
# ``get_project_store(root)`` 取用——换实现不需要改 UI / CLI。风格同
# ``core.calculators.registry``：显式 dict、重复 key 报错、不做自动扫描。
# --------------------------------------------------------------------------- #

ProjectStoreFactory = Callable[..., ProjectStore]

#: 不带 ``key`` 取用时的默认实现键；``adapters.storage.dir_manifest`` 以它注册。
DEFAULT_PROJECT_STORE_KEY = "default"


class UnknownProjectStore(LookupError):
    """``key`` 没有对应的 ``ProjectStore`` 实现。"""

    def __init__(self, key: str, registered: list[str]) -> None:
        self.key = key
        self.registered = list(registered)
        super().__init__(
            f"未注册的 ProjectStore {key!r}；已注册：{', '.join(self.registered) or '（无）'}"
        )


_PROJECT_STORES: dict[str, ProjectStoreFactory] = {}


def register_project_store(
    key: str, factory: ProjectStoreFactory, *, replace: bool = False
) -> None:
    """显式注册；默认重复 key 立即报错（避免后注册静默覆盖）。

    ``replace=True``：同 key 换掉旧实现（P6 插件覆盖语义），之后
    ``get_project_store`` 立即构造新实现。
    """
    if not key:
        raise ValueError("ProjectStore 必须有非空 key")
    if key in _PROJECT_STORES and not replace:
        raise ValueError(f"ProjectStore {key!r} 已注册，不能重复注册")
    _PROJECT_STORES[key] = factory


def registered_project_stores() -> list[str]:
    """已注册实现的键（排序）。"""
    return sorted(_PROJECT_STORES)


def get_project_store(
    root: Path | str,
    read_only: bool = False,
    *,
    key: str = DEFAULT_PROJECT_STORE_KEY,
) -> ProjectStore:
    """按 ``key`` 取实现并构造；未注册抛 ``UnknownProjectStore``。"""
    try:
        factory = _PROJECT_STORES[key]
    except KeyError:
        raise UnknownProjectStore(key, registered_project_stores()) from None
    return factory(root, read_only=read_only)


# --------------------------------------------------------------------------- #
# 项目初始化器注册表（b-505）
#
# 「建目录树 + 写 study.toxproj」与「读写已有项目」是两种能力：混进
# ``ProjectStore`` 会让协议比任何消费方需要的都宽，故单独一个 seam。
# 形状与上面的 ProjectStore 注册表一致。
# --------------------------------------------------------------------------- #

#: 初始化器：可调用 ``init_project(root, study=None, *, overwrite=False) -> ProjectStore``。
ProjectInitializer = Callable[..., ProjectStore]

#: 不带 ``key`` 取用时的默认实现键；``adapters.storage.dir_manifest`` 以它注册。
DEFAULT_PROJECT_INITIALIZER_KEY = "default"


class UnknownProjectInitializer(LookupError):
    """``key`` 没有对应的项目初始化器实现。"""

    def __init__(self, key: str, registered: list[str]) -> None:
        self.key = key
        self.registered = list(registered)
        super().__init__(
            f"未注册的 ProjectInitializer {key!r}；"
            f"已注册：{', '.join(self.registered) or '（无）'}"
        )


_PROJECT_INITIALIZERS: dict[str, ProjectInitializer] = {}


def register_project_initializer(
    key: str, initializer: ProjectInitializer, *, replace: bool = False
) -> None:
    """显式注册；默认重复 key 立即报错（避免后注册静默覆盖）。

    ``replace=True``：同 key 换掉旧实现，``get_project_initializer`` 立即生效。
    """
    if not key:
        raise ValueError("ProjectInitializer 必须有非空 key")
    if key in _PROJECT_INITIALIZERS and not replace:
        raise ValueError(f"ProjectInitializer {key!r} 已注册，不能重复注册")
    _PROJECT_INITIALIZERS[key] = initializer


def registered_project_initializers() -> list[str]:
    """已注册实现的键（排序）。"""
    return sorted(_PROJECT_INITIALIZERS)


def get_project_initializer(
    *, key: str = DEFAULT_PROJECT_INITIALIZER_KEY
) -> ProjectInitializer:
    """按 ``key`` 取初始化器；未注册抛 ``UnknownProjectInitializer``。"""
    try:
        return _PROJECT_INITIALIZERS[key]
    except KeyError:
        raise UnknownProjectInitializer(
            key, registered_project_initializers()
        ) from None


__all__ = [
    "JsonValue",
    "RunId",
    "RuleSetRef",
    "CalculatorRef",
    "MethodTemplateRef",
    "RunBundle",
    "CheckableFields",
    "FieldSpec",
    "FieldIssue",
    "WellCell",
    "GroupView",
    "ProjectStore",
    "ProjectStoreFactory",
    "UnknownProjectStore",
    "DEFAULT_PROJECT_STORE_KEY",
    "register_project_store",
    "registered_project_stores",
    "get_project_store",
    "ProjectInitializer",
    "UnknownProjectInitializer",
    "DEFAULT_PROJECT_INITIALIZER_KEY",
    "register_project_initializer",
    "registered_project_initializers",
    "get_project_initializer",
    "CheckableExperiment",
    "EditableExperiment",
    "BoardView",
    "ExperimentType",
]
