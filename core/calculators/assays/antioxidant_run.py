"""读数 join 结果 → 单个抗氧化指标的计算入口（b-1550，纯函数）。

实验记录页的抗氧化酶活性面板与 ``POST /api/records/import-instrument/compute``
共用本模块：一次只算一个指标（一份文件 = 一个板 = 一个指标）。

流程：

1. 合并参数默认值（分析工作簿口径）并白名单校验；
2. 用 ``standard_concentrations`` 给 SC 条目补 / 覆盖浓度；
3. 按 ``control_groups`` 取空白组均值作对照，并把空白组从样品读数里剔除
   （SC 保留给标准曲线）；
4. CAT 的 k/b 由 SC 标准点拟合（或手填覆盖）；
5. 调 ``assemble_assay_results`` 算每组结果；
6. 返回结果表、标准曲线摘要、对照、蛋白来源与警告。

纯函数边界：不读盘、不写盘、不碰全局状态。
"""

from __future__ import annotations

from statistics import fmean
from typing import Any, Mapping, Sequence

from core.calculators.assays.antioxidant import fit_standard_curve
from core.calculators.assays.antioxidant_pipeline import (
    _call_calculator,
    assemble_assay_results,
)
from core.design.assay_registry import UnknownAssay, ensure_builtin_assays, get_assay

#: 指标规范名与顺序（与 ``antioxidant_pipeline`` 的注册顺序一致）。
ASSAY_KEYS = ("BCA", "MDA", "SOD", "GPx", "CAT")

#: 参数默认值：按分析工作簿口径（BCA 5 µL 样 + 15 µL PBS 4×；SOD 稀释 2×；
#: GPx 孵育 25 min；CAT 反应 5 min / 稀释 250；MDA 100 µL）。
PARAM_DEFAULTS: dict[str, dict[str, float]] = {
    "BCA": {
        "sample_volume_ul": 5.0,
        "total_volume_ul": 20.0,
        "dilution_factor": 1.0,
    },
    "MDA": {
        "sample_volume_ul": 100.0,
        "dilution_factor": 1.0,
    },
    "SOD": {
        "sample_volume_ul": 20.0,
        "total_volume_ml": 0.2,
        "dilution_factor": 2.0,
    },
    "GPx": {
        "sample_volume_ul": 3.0,
        "total_volume_ml": 0.2,
        "dilution_factor": 1.0,
        "incubation_min": 25.0,
        "epsilon_per_uM_cm": 0.0136,
        "path_length_cm": 0.552,
    },
    "CAT": {
        "sample_volume_ul": 5.0,
        "reaction_min": 5.0,
        "dilution_factor": 250.0,
    },
}

#: 每个指标允许自定义的参数键（面板每个参数都留输入框）。
PARAM_WHITELIST: dict[str, tuple[str, ...]] = {
    "BCA": ("sample_volume_ul", "total_volume_ul", "dilution_factor"),
    "MDA": ("sample_volume_ul", "dilution_factor"),
    "SOD": ("sample_volume_ul", "total_volume_ml", "dilution_factor"),
    "GPx": (
        "sample_volume_ul",
        "total_volume_ml",
        "dilution_factor",
        "incubation_min",
        "epsilon_per_uM_cm",
        "path_length_cm",
    ),
    "CAT": (
        "sample_volume_ul",
        "reaction_min",
        "dilution_factor",
        "k",
        "b",
    ),
}

#: 各指标的对照角色（``control_groups`` / ``controls`` 的键）。
#: 带 ``?`` 的为可选角色。
CONTROL_ROLES: dict[str, tuple[str, ...]] = {
    "BCA": ("blank",),
    "MDA": ("blank",),
    "SOD": ("blank1", "blank2", "blank3"),
    "GPx": ("blank",),
    "CAT": ("blank",),
}

#: 必需对照角色（缺了不出结果）。
REQUIRED_CONTROL_ROLES: dict[str, tuple[str, ...]] = {
    "BCA": (),
    "MDA": (),
    "SOD": ("blank1", "blank2"),
    "GPx": ("blank",),
    "CAT": ("blank",),
}

#: 空白组类型（板设计新增的组类型）。
BLANK_GROUP_TYPE = "空白"


def canonical_assay(assay: Any) -> str:
    """大小写不敏感地把指标归一成规范名；未知指标抛 ``ValueError``。"""
    text = str(assay or "").strip()
    for name in ASSAY_KEYS:
        if name.lower() == text.lower():
            return name
    raise ValueError(
        f"未知抗氧化指标：{assay!r}；可用：{', '.join(ASSAY_KEYS)}"
    )


def _number(value: Any, label: str) -> float:
    if isinstance(value, bool) or value is None:
        raise ValueError(f"{label} 必须是数字：{value!r}")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{label} 必须是数字：{value!r}") from None
    if number != number or number in (float("inf"), float("-inf")):
        raise ValueError(f"{label} 必须是有限数字：{value!r}")
    return number


def normalize_params(
    assay: str, params: Mapping[str, Any] | None
) -> dict[str, float]:
    """合并默认值并校验参数；未知键 / 非正数（k/b 除外）/ k=0 报错。"""
    merged = dict(PARAM_DEFAULTS[assay])
    allowed = set(PARAM_WHITELIST[assay])
    for key, raw in (params or {}).items():
        name = str(key).strip()
        if name not in allowed:
            raise ValueError(
                f"{assay} 不支持参数 {key!r}；可用：{', '.join(PARAM_WHITELIST[assay])}"
            )
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            continue
        value = _number(raw, f"params.{name}")
        if name not in ("k", "b") and value <= 0:
            raise ValueError(f"params.{name} 必须为正数：{value!r}")
        if name == "k" and value == 0:
            raise ValueError("params.k 不能为 0")
        merged[name] = value
    return merged


def _series_of(entry: Mapping[str, Any], reading_key: str | None) -> float:
    values = entry.get("values") or {}
    if reading_key is not None:
        if reading_key not in values:
            raise ValueError(
                f"读数条目 {entry.get('well')!r} 没有 series {reading_key!r}"
                f"（有 {sorted(values)}）"
            )
        return float(values[reading_key])
    if len(values) == 1:
        return float(next(iter(values.values())))
    raise ValueError(
        f"读数条目 {entry.get('well')!r} 有 {len(values)} 个 series，需指定 reading_key"
    )


def _resolve_reading_key(
    matched: Sequence[Mapping[str, Any]], reading_key: Any
) -> str | None:
    if reading_key is not None and str(reading_key).strip():
        return str(reading_key).strip()
    keys: set[str] = set()
    for entry in matched:
        keys.update((entry.get("values") or {}).keys())
    if not keys:
        return None
    if len(keys) == 1:
        return next(iter(keys))
    raise ValueError(
        f"读数有多个 series（{', '.join(sorted(keys))}），需指定 reading_key"
    )


def _role_groups(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        items = [value]
    elif isinstance(value, (list, tuple)):
        items = list(value)
    else:
        raise ValueError(f"control_groups 的值必须是组名或组名数组：{value!r}")
    return [str(item).strip() for item in items if str(item).strip()]


def _standard_series(
    entries: Sequence[Mapping[str, Any]], reading_key: str | None
) -> tuple[list[float], list[float]]:
    buckets: dict[float, list[float]] = {}
    for entry in entries:
        if entry.get("group_type") != "SC":
            continue
        dilution = entry.get("dilution")
        if dilution is None:
            continue
        buckets.setdefault(float(dilution), []).append(
            _series_of(entry, reading_key)
        )
    concentrations = sorted(buckets)
    responses = [fmean(buckets[concentration]) for concentration in concentrations]
    return concentrations, responses


def _formula(assay: str) -> str:
    try:
        ensure_builtin_assays()
        return str(get_assay(assay).calculation or "")
    except UnknownAssay:
        return ""


def compute_antioxidant_assay(
    assay: str,
    matched: Sequence[Mapping[str, Any]],
    *,
    params: Mapping[str, Any] | None = None,
    control_groups: Mapping[str, Any] | None = None,
    controls: Mapping[str, Any] | None = None,
    standard_concentrations: Mapping[str, Any] | None = None,
    protein_by_group: Mapping[str, Any] | None = None,
    reading_key: str | None = None,
    source_block: str | None = None,
) -> dict[str, Any]:
    """把 join 后的读数算成一个指标的结果表（纯函数，不写盘）。"""
    canonical = canonical_assay(assay)
    entries: list[dict[str, Any]] = [
        dict(entry) for entry in (matched or []) if isinstance(entry, Mapping)
    ]
    if not entries:
        raise ValueError(f"{canonical} 没有可计算的读数条目")
    resolved_key = _resolve_reading_key(entries, reading_key)
    if resolved_key is None:
        raise ValueError(f"{canonical} 的读数没有可用的 series")
    normalized_params = normalize_params(canonical, params)
    warnings: list[str] = []

    # 标准浓度：面板手填的浓度按组名覆盖 / 补齐 SC 条目的 dilution。
    overrides: dict[str, float] = {}
    for label, raw in (standard_concentrations or {}).items():
        name = str(label).strip()
        if not name:
            continue
        overrides[name] = _number(raw, f"standard_concentrations[{name}]")
    sc_labels = {
        entry.get("group")
        for entry in entries
        if entry.get("group_type") == "SC"
    }
    for entry in entries:
        if entry.get("group_type") != "SC":
            continue
        label = entry.get("group")
        if label in overrides:
            entry["dilution"] = overrides[label]
    for label in overrides:
        if label not in sc_labels:
            warnings.append(f"{canonical}: 标准浓度指定的组 {label!r} 不在 SC 条目里")

    roles = CONTROL_ROLES[canonical]
    control_labels: set[str] = set()
    group_control: dict[str, list[str]] = {}
    for role, raw in (control_groups or {}).items():
        if role not in roles:
            raise ValueError(
                f"{canonical} 不支持对照角色 {role!r}；可用：{', '.join(roles)}"
            )
        groups = _role_groups(raw)
        if groups:
            group_control[role] = groups
            control_labels.update(groups)

    # 对照均值：优先使用手填 controls 数值；否则按组取全部孔均值。
    resolved_controls: dict[str, float] = {}
    for role, raw in (controls or {}).items():
        if role not in roles:
            raise ValueError(
                f"{canonical} 不支持对照角色 {role!r}；可用：{', '.join(roles)}"
            )
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            continue
        resolved_controls[role] = _number(raw, f"controls.{role}")
    for role, groups in group_control.items():
        if role in resolved_controls:
            continue
        values = [
            _series_of(entry, resolved_key)
            for entry in entries
            if entry.get("group") in groups
        ]
        if values:
            resolved_controls[role] = fmean(values)
        else:
            warnings.append(
                f"{canonical}: 对照角色 {role} 的组 {'、'.join(groups)} 没有读数"
            )
    for role in REQUIRED_CONTROL_ROLES[canonical]:
        if role not in resolved_controls:
            warnings.append(f"{canonical}: 缺少必需对照 {role}")

    # 空白组 / 对照组从样品读数剔除；SC 保留给标准曲线。
    assay_entries = [
        entry
        for entry in entries
        if entry.get("group") not in control_labels
        and entry.get("group_type") != BLANK_GROUP_TYPE
    ]
    if not assay_entries:
        raise ValueError(f"{canonical} 剔除对照后没有可计算的样品读数")

    concentrations, responses = _standard_series(assay_entries, resolved_key)
    standard: dict[str, Any] = {}
    if concentrations:
        standard["concentrations"] = concentrations
        standard["responses"] = responses
    if len(concentrations) >= 2:
        try:
            fit = fit_standard_curve(concentrations, responses)
        except ValueError as exc:
            warnings.append(f"{canonical}: 标准曲线拟合失败：{exc}")
        else:
            standard["slope"] = fit.slope
            standard["intercept"] = fit.intercept
            standard["r_squared"] = fit.r_squared

    if canonical == "CAT":
        if "k" not in normalized_params or "b" not in normalized_params:
            if len(concentrations) >= 2:
                fit = fit_standard_curve(concentrations, responses)
                normalized_params.setdefault("k", fit.slope)
                normalized_params.setdefault("b", fit.intercept)
            elif "k" not in normalized_params or "b" not in normalized_params:
                missing = [
                    key for key in ("k", "b") if key not in normalized_params
                ]
                raise ValueError(
                    f"CAT 需要 {'/'.join(missing)}：请手填或提供至少 2 个 SC 标准点"
                )
        elif float(normalized_params["k"]) == 0:
            raise ValueError("CAT 的 k 不能为 0")

    protein: dict[str, float] | None = None
    if canonical != "BCA":
        if protein_by_group:
            protein = {
                str(label): _number(value, f"protein_by_group[{label}]")
                for label, value in protein_by_group.items()
            }
        else:
            warnings.append(
                f"{canonical}: 未提供 BCA 蛋白浓度，无法做蛋白归一"
            )

    outcome = assemble_assay_results(
        {canonical: assay_entries},
        params_by_assay={canonical: {**normalized_params, "reading_key": resolved_key}},
        controls_by_assay={canonical: resolved_controls} if resolved_controls else None,
        protein_by_group=protein if canonical != "BCA" else None,
    )
    warnings.extend(outcome.warnings)

    computed = outcome.results.get(canonical, {})
    results: dict[str, dict[str, Any]] = {}
    for label, item in computed.items():
        results[label] = {
            "value": float(item.value),
            "unit": item.unit,
            "warnings": list(item.warnings),
        }

    # b-1554：每个匹配样品孔的酶活性值（同一套公式 / 标准曲线 / 对照 / 参数 /
    # BCA 蛋白浓度，孔级 OD 代替组均值）；SC / 空白 / 无结果孔的组不出值。
    well_activities: dict[str, float] = {}
    controls_arg = resolved_controls if resolved_controls else None
    for entry in assay_entries:
        if entry.get("group_type") == "SC":
            continue
        label = entry.get("group")
        well = entry.get("well")
        if not well or label not in results:
            continue
        if canonical != "BCA":
            if not protein or label not in protein:
                continue
            protein_conc = float(protein[label])
        else:
            protein_conc = 1.0
        try:
            od = _series_of(entry, resolved_key)
            well_result = _call_calculator(
                canonical.upper(),
                concentrations,
                responses,
                od,
                normalized_params,
                controls_arg,
                protein_conc,
            )
        except ValueError:
            continue
        well_activities[str(well)] = float(well_result.value)

    payload_params = {
        key: float(value) for key, value in normalized_params.items()
    }
    return {
        "assay": canonical,
        "reading_key": resolved_key,
        "block": source_block,
        "params": payload_params,
        "standard": standard,
        "controls": resolved_controls,
        "protein_by_group": protein or {},
        "results": results,
        "well_activities": well_activities,
        "warnings": warnings,
        "formula": _formula(canonical),
    }


__all__ = [
    "ASSAY_KEYS",
    "PARAM_DEFAULTS",
    "PARAM_WHITELIST",
    "CONTROL_ROLES",
    "REQUIRED_CONTROL_ROLES",
    "canonical_assay",
    "normalize_params",
    "compute_antioxidant_assay",
]
