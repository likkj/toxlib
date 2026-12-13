"""实验目的（purpose）与检测指标（assays）的两层定义（b-387）。

用户 2026-12-03 拍板：**实验类型按目的划分，不按指标**。
本模块只有数据与纯函数，不 import ``objects``（``objects`` 反向 import 它，避免循环）。

- ``PURPOSES``：实验目的（b-812 起含慢性毒性）；
- ``ALLOWED_ASSAYS`` / ``REQUIRED_ASSAYS``：每个目的下用户可勾选 / 由目的派生的必测指标；
- ``LEGACY_TYPE_MAP``：v1 ``type`` → 新目的 + 指标（迁移用；``bca`` 并入抗氧化能力）。

``required_assays`` **不写进文件**：文件里只有用户勾选的 ``assays``；计算输入用
``effective_assays = assays ∪ required_assays``。
"""

from __future__ import annotations

from typing import Iterable, Optional

from .assay_registry import ensure_builtin_assays, get_assay, registered_assays

# 触发内置比色法 assay 描述符注册；本模块的指标集合由注册表派生。
ensure_builtin_assays()

#: 内置实验目的（兼容常量；运行期全集见 ``purposes()``）。
PURPOSES = ("acute_toxicity", "antioxidant_capacity", "qpcr", "other", "chronic_toxicity")

#: qPCR 不是比色法 assay，不进注册表；规范位置固定为指标全集末尾，
#: 目的归属由 ``experiment_types`` 的注册项显式声明。
_QPCR = "qPCR"


def _goal_assay_keys() -> tuple[str, ...]:
    """可被目的勾选的比色法指标（注册顺序，运行期现算）。"""
    ensure_builtin_assays()
    return tuple(
        key for key in registered_assays() if get_assay(key).capabilities.goal_selectable
    )


def all_assays() -> tuple[str, ...]:
    """检测指标全集的规范顺序：比色法（运行期现算）+ qPCR。"""
    return _goal_assay_keys() + (_QPCR,)


def purposes() -> tuple[str, ...]:
    """已注册的实验目的（注册顺序，运行期现算）。"""
    from .experiment_types import REGISTRY

    return tuple(REGISTRY)


def _belongs(key: str, purpose: str, *, required: bool) -> bool:
    return any(
        spec.purpose == purpose and spec.required == required
        for spec in get_assay(key).purposes
    )


def _descriptor_assays(purpose: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """由 assay 描述符派生的 ``(allowed, required)``；运行期现算。

    qPCR 不在 assay 注册表里，它的目的归属由 ``ExperimentTypeInfo`` 显式声明
    （见 ``experiment_types``），本函数因此不为任何目的开特例。
    """
    keys = _goal_assay_keys()
    return (
        tuple(key for key in keys if _belongs(key, purpose, required=False)),
        tuple(key for key in keys if _belongs(key, purpose, required=True)),
    )


def _declared_assays(purpose: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """实验目的注册项显式声明的 ``(allowed, required)``；未注册返回空。"""
    try:
        from .experiment_types import get_type

        info = get_type(purpose)
    except LookupError:
        return (), ()
    return (
        tuple(getattr(info, "allowed_assays", ()) or ()),
        tuple(getattr(info, "required_assays", ()) or ()),
    )


def _purpose_assay_sets(purpose: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """目的的可选 / 必测集合：描述符派生 ∪ 注册项声明（运行期现算）。"""
    allowed, required = _descriptor_assays(purpose)
    declared_allowed, declared_required = _declared_assays(purpose)
    return (
        tuple(dict.fromkeys(allowed + declared_allowed)),
        tuple(dict.fromkeys(required + declared_required)),
    )


#: 兼容快照里 qPCR 的唯一指标（qPCR 不在比色法注册表；新代码读注册项）。
_BUILTIN_ALLOWED_EXTRA: dict[str, tuple[str, ...]] = {"qpcr": (_QPCR,)}


def _builtin_purpose_sets() -> tuple[
    dict[str, tuple[str, ...]], dict[str, tuple[str, ...]]
]:
    allowed: dict[str, tuple[str, ...]] = {}
    required: dict[str, tuple[str, ...]] = {}
    for purpose in PURPOSES:
        derived_allowed, required[purpose] = _descriptor_assays(purpose)
        allowed[purpose] = tuple(
            dict.fromkeys(derived_allowed + _BUILTIN_ALLOWED_EXTRA.get(purpose, ()))
        )
    return allowed, required


#: 兼容快照（内置项）；生产代码与校验层一律读 ``all_assays()`` / ``allowed_assays()``。
ALL_ASSAYS = _goal_assay_keys() + (_QPCR,)
ALLOWED_ASSAYS, REQUIRED_ASSAYS = _builtin_purpose_sets()

#: v1 旧 ``type`` → (目的, 默认指标)。``bca`` 按要求并入抗氧化能力（不保留独立蛋白定量目的）。
LEGACY_TYPE_MAP: dict[str, tuple[str, tuple[str, ...]]] = {
    "acute_toxicity": ("acute_toxicity", ()),
    "bca": ("antioxidant_capacity", ("BCA",)),
    "mda": ("antioxidant_capacity", ("MDA",)),
    "sod": ("antioxidant_capacity", ("SOD",)),
    "gpx": ("antioxidant_capacity", ("GPx",)),
    "cat": ("antioxidant_capacity", ("CAT",)),
    "qpcr": ("qpcr", ("qPCR",)),
}

#: 默认选中的指标（CLI / GUI 不显式给出时的行为）
DEFAULT_ASSAYS: dict[str, tuple[str, ...]] = {
    "acute_toxicity": (),
    "antioxidant_capacity": (),  # BCA 由 required_assays 派生
    "qpcr": ("qPCR",),
    "other": (),
}


def default_assays(purpose: str) -> tuple[str, ...]:
    """目的的默认勾选指标：注册项声明优先，否则退回内置默认表。"""
    try:
        from .experiment_types import get_type

        declared = tuple(getattr(get_type(purpose), "default_assays", ()) or ())
    except LookupError:
        declared = ()
    if declared:
        return declared
    return tuple(DEFAULT_ASSAYS.get(purpose or "", ()))


def is_purpose(value: object) -> bool:
    return isinstance(value, str) and value in purposes()


def is_legacy_type(value: object) -> bool:
    return isinstance(value, str) and value in LEGACY_TYPE_MAP and value not in purposes()


def normalize_assays(values: Optional[Iterable[str]]) -> list[str]:
    """去重并按 ``all_assays()`` 的规范顺序排序；未知值原样保留（交给校验层报错）。"""
    if values is None:
        return []
    seen = {str(item) for item in values}
    canonical = all_assays()
    ordered = [assay for assay in canonical if assay in seen]
    ordered.extend(sorted(seen - set(canonical)))
    return ordered


def allowed_assays(purpose: Optional[str]) -> tuple[str, ...]:
    return _purpose_assay_sets(purpose or "")[0]


def required_assays(purpose: Optional[str]) -> tuple[str, ...]:
    return _purpose_assay_sets(purpose or "")[1]


def effective_assays(purpose: Optional[str], assays: Optional[Iterable[str]]) -> list[str]:
    """计算器输入：``assays ∪ required_assays``，去重排序。"""
    return normalize_assays(list(assays or []) + list(required_assays(purpose)))


def resolve_input(value: str, assays: Optional[Iterable[str]] = None) -> tuple[str, list[str]]:
    """把 CLI / API 入参解析成 ``(purpose, assays)``。

    - 新目的键：直接采用（``assays`` 缺省取 ``default_assays``）；
    - 旧 ``type`` 键：按 ``LEGACY_TYPE_MAP`` 迁移；旧文件同时给了指标时保留它们。

    未注册的值抛 ``ValueError``，由出口层翻译成 ``E_TYPE_UNKNOWN``。
    """
    key = str(value)
    given = normalize_assays(assays)
    if is_purpose(key):
        return key, given or list(default_assays(key))
    if key in LEGACY_TYPE_MAP:
        purpose, default = LEGACY_TYPE_MAP[key]
        return purpose, given or list(default)
    raise ValueError(f"未注册的实验目的 {value!r}；已注册：{', '.join(purposes())}")


def migrate_legacy_type(
    type_key: Optional[str], assays: Optional[Iterable[str]] = None
) -> tuple[str, list[str]]:
    """读旧文件：由旧 ``type``（可带旧 ``assays``）派生 ``(purpose, assays)``。"""
    key = str(type_key or "")
    given = normalize_assays(assays)
    if key in LEGACY_TYPE_MAP:
        purpose, default = LEGACY_TYPE_MAP[key]
        return purpose, given or list(default)
    if key in purposes():
        return key, given
    raise ValueError(f"未知实验类型 {type_key!r}")


def assay_errors(purpose: Optional[str], assays: Optional[Iterable[str]]) -> list[str]:
    """校验 ``assays``：必须是已知指标且属于该目的（可勾选 ∪ 必测）。"""
    errors: list[str] = []
    if not is_purpose(purpose):
        return [f"实验目的 {purpose!r} 不在 {list(purposes())} 内"]
    permitted = set(allowed_assays(purpose)) | set(required_assays(purpose))
    canonical = all_assays()
    for assay in assays or []:
        if assay not in canonical:
            errors.append(f"检测指标 {assay!r} 不在 {list(canonical)} 内")
        elif assay not in permitted:
            errors.append(f"检测指标 {assay!r} 不属于实验目的 {purpose!r}")
    return errors


__all__ = [
    "ALL_ASSAYS",
    "PURPOSES",
    "ALLOWED_ASSAYS",
    "REQUIRED_ASSAYS",
    "LEGACY_TYPE_MAP",
    "DEFAULT_ASSAYS",
    "all_assays",
    "purposes",
    "default_assays",
    "is_purpose",
    "is_legacy_type",
    "normalize_assays",
    "allowed_assays",
    "required_assays",
    "effective_assays",
    "resolve_input",
    "migrate_legacy_type",
    "assay_errors",
]
