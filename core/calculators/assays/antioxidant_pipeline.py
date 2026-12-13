"""读数 → 各 assay 结果的组装层（纯函数，b-741 阶段 1d）。

**分工**：``antioxidant.py`` 只做单个 assay 的标量计算；本模块把「按组编号对齐后的
读数」组织成各计算器的输入，并汇总警告。组编号是跨板对齐的钥匙（用户 2026-12-07
拍板）——BCA 板算出每组的蛋白浓度后，按组编号分发给其它 assay 做归一。

**输入**（全部显式，不读全局、不做 I/O）：

- ``readings_by_assay``：``{assay: {组编号: [读数条目, ...]}}``。读数条目与
  ``feyond_a300.join.JoinOutcome.matched`` 的每一元素同形：``well`` / ``group`` /
  ``group_type`` / ``replicate`` / ``dilution`` / ``values``（``values`` 的键是
  series 名）。本模块**只读**这个结构，不依赖 adapters 层。
- ``params_by_assay``：``{assay: {计算参数}}``。参数原样传给对应计算器
  （体积 / 时间 / 稀释倍数 / ``k`` / ``b`` 等）；另有一个只属于本模块的键：
  ``reading_key``（``values`` 里取哪一列；缺省要求每个孔只有一列）。
- ``controls_by_assay``：``{assay: {名称: 读数}}``。名称按计算器口径：
  ``blank``（BCA/MDA/GPx/CAT）、``blank1``/``blank2``/``blank3``（SOD）。
  对照孔从板设计来，由调用方给，本模块不自己找。
- ``protein_by_group``：可选，显式覆盖 BCA 算出的蛋白浓度（``{组编号: mg/mL}``）。
- ``bca_assay``：哪块板算蛋白浓度，默认 ``"BCA"``（大小写不敏感）。

**输出**：``PipelineOutcome(results, warnings)``。

- ``results``：``{assay: {组编号: AssayResult}}``，复用 ``antioxidant.AssayResult``。
- ``warnings``：各 assay 警告的合并，每条带 assay（与能定位时的组编号），例如
  ``"GPx [2]: 取样蛋白量 ..."``；跨组的配置/缺组警告只带 assay。

**技术重复怎么合**：算术平均（``mean``），默认 3 个技术重复。**标准曲线点逐点配对**
——浓度相同的标准孔先各自取均值，再与浓度配成 ``(浓度, 吸光度)``；绝不把不同浓度
的标准孔混在一起平均。样品孔同理：同一组编号的重复取均值后喂给计算器。

**BC/VC 怎么处理**：``BC`` / ``VC`` 不是样品，不参与蛋白归一，结果里也不输出；
它们的 OD 通过 ``controls_by_assay``（``blank``）作为空白扣除的来源被消费。
若某 assay **没给对照参数**，则 BC/VC 按普通样品组处理，并给一条「对照缺失」警告
（不静默跳过）。

**缺组怎么报**：BCA 板上没有的组 → 该组在其它 assay 上不做蛋白归一，警告后跳过；
BCA 板有、某 assay 板没有的组 → 警告说明该 assay 未出该组结果。

纯函数边界：不落盘、不写记录、不做 UI、不碰全局状态。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from statistics import fmean
from typing import Any, Callable, Mapping, Sequence

from core.calculators.assays.antioxidant import (
    AssayResult,
    bca_concentration,
    cat_activity,
    gpx_activity,
    mda_concentration,
    sod_activity,
)
from core.design.assay_registry import (
    UnknownAssay,
    ensure_builtin_assays,
    get_assay,
)

#: 不是样品、只作为对照被消费的组编号。
NON_SAMPLE_GROUPS = frozenset({"BC", "VC"})

#: 计算器必需、缺失就无法计算的对照（名称按 ``controls_by_assay`` 的键）。
_REQUIRED_CONTROLS: Mapping[str, tuple[str, ...]] = {
    "SOD": ("blank1", "blank2"),
    "GPX": ("blank",),
    "CAT": ("blank",),
}

#: 需要标准曲线的 assay（计算器签名带标准点）。
_WITH_STANDARD_CURVE = frozenset({"BCA", "MDA"})

_CALCULATORS: Mapping[str, Callable[..., AssayResult]] = {
    "BCA": bca_concentration,
    "MDA": mda_concentration,
    "SOD": sod_activity,
    "GPX": gpx_activity,
    "CAT": cat_activity,
}


@dataclass(frozen=True)
class PipelineOutcome:
    """组装结果：每个 assay 每个组的结果 + 合并后的警告 + 公式文案。

    ``formulas``：``{assay: 描述符里的 calculation}``（b-743）。公式属于「这个
    检测项是什么」，不随结果变化；放在产出里，将来结果页可直接显示。
    """

    results: Mapping[str, Mapping[str, AssayResult]] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()
    formulas: Mapping[str, str] = field(default_factory=dict)


def _assay_formula(assay: str) -> str:
    """取描述符里的公式文案；未注册的 assay 返回空串（不影响计算）。"""
    try:
        ensure_builtin_assays()
        return str(get_assay(assay).calculation or "")
    except UnknownAssay:
        return ""


def _extract(entry: Mapping[str, Any], reading_key: str | None) -> float:
    """取一个读数条目的标量：指定 ``reading_key``，否则要求只有一列。"""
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
        f"读数条目 {entry.get('well')!r} 有 {len(values)} 个 series，"
        "需在 params 里给 reading_key"
    )


def _standard_series(
    entries: Sequence[Mapping[str, Any]], reading_key: str | None
) -> tuple[list[float], list[float]]:
    """标准曲线：按浓度逐点配对，浓度相同的重复取均值。"""
    buckets: dict[float, list[float]] = {}
    for entry in entries:
        if entry.get("group_type") != "SC":
            continue
        dilution = entry.get("dilution")
        if dilution is None:
            continue
        buckets.setdefault(float(dilution), []).append(_extract(entry, reading_key))
    concentrations = sorted(buckets)
    responses = [fmean(buckets[concentration]) for concentration in concentrations]
    return concentrations, responses


def _entries(
    assay_readings: Mapping[str, Sequence[Mapping[str, Any]]]
    | Sequence[Mapping[str, Any]],
) -> list[Mapping[str, Any]]:
    """把 ``{组编号: [条目...]}`` 摊平成条目列表；缺 ``group`` 时用桶的键补上。"""
    if isinstance(assay_readings, Mapping):
        flattened: list[Mapping[str, Any]] = []
        for label, items in assay_readings.items():
            for item in items:
                flattened.append(item if "group" in item else {**item, "group": label})
        return flattened
    return list(assay_readings)


def _group_labels(entries: Sequence[Mapping[str, Any]]) -> list[str]:
    """非标准孔的组编号，按首次出现顺序。"""
    labels: list[str] = []
    seen: set[str] = set()
    for entry in entries:
        if entry.get("group_type") == "SC":
            continue
        label = entry.get("group")
        if label is not None and label not in seen:
            seen.add(label)
            labels.append(label)
    return labels


def _params(params: Mapping[str, Any] | None) -> dict[str, Any]:
    """计算器参数：去掉本模块专用的键。"""
    return {key: value for key, value in (params or {}).items() if key != "reading_key"}


def _blank_kwarg(controls: Mapping[str, float] | None) -> dict[str, float]:
    """BCA/MDA 的样品空白：``blank``（也接受 ``BC``）。"""
    c = controls or {}
    blank = c.get("blank", c.get("BC"))
    return {} if blank is None else {"blank_od": float(blank)}


def _call_calculator(
    assay: str,
    concentrations: Sequence[float],
    responses: Sequence[float],
    sample_od: float,
    params: Mapping[str, Any],
    controls: Mapping[str, float] | None,
    protein_conc_mg_ml: float,
) -> AssayResult:
    """按 assay 的计算器签名组织参数（对照在 SOD/GPx/CAT 上是位置参数）。"""
    kwargs = _params(params)
    if assay in _WITH_STANDARD_CURVE:
        if assay != "BCA":
            kwargs["protein_conc_mg_ml"] = protein_conc_mg_ml
        kwargs.update(_blank_kwarg(controls))
        return _CALCULATORS[assay](concentrations, responses, sample_od, **kwargs)
    kwargs["protein_conc_mg_ml"] = protein_conc_mg_ml
    c = controls or {}
    if assay == "SOD":
        blank3 = c.get("blank3")
        return sod_activity(
            float(c["blank1"]),
            float(c["blank2"]),
            sample_od,
            blank3_od=None if blank3 is None else float(blank3),
            **kwargs,
        )
    return _CALCULATORS[assay](float(c["blank"]), sample_od, **kwargs)


def _sample_labels(
    assay: str,
    entries: Sequence[Mapping[str, Any]],
    controls: Mapping[str, float] | None,
    warnings: list[str],
) -> list[str]:
    labels = _group_labels(entries)
    if controls is None:
        missing = [label for label in labels if label in NON_SAMPLE_GROUPS]
        if missing:
            warnings.append(
                f"{assay}: 未提供对照参数，{'、'.join(missing)} 按普通样品组处理"
                "（对照缺失）"
            )
        else:
            warnings.append(
                f"{assay}: 未提供对照/空白参数（BC/VC 缺失），结果按未扣空白计算"
            )
        return labels
    return [label for label in labels if label not in NON_SAMPLE_GROUPS]


def assemble_assay_results(
    readings_by_assay: Mapping[str, Mapping[str, Sequence[Mapping[str, Any]]]],
    params_by_assay: Mapping[str, Mapping[str, Any]] | None = None,
    controls_by_assay: Mapping[str, Mapping[str, float]] | None = None,
    *,
    protein_by_group: Mapping[str, float] | None = None,
    bca_assay: str = "BCA",
) -> PipelineOutcome:
    """把按组对齐的读数组装成 ``{assay: {组: AssayResult}}`` 与警告汇总。

    流程：先由 BCA 板算每组蛋白浓度（或采用显式覆盖），再按组编号分发给其它
    assay；每个 assay、每组先取技术重复均值，再调用对应计算器。
    """
    params_by_assay = params_by_assay or {}
    controls_by_assay = controls_by_assay or {}
    results: dict[str, dict[str, AssayResult]] = {}
    warnings: list[str] = []

    bca_key = next(
        (key for key in readings_by_assay if key.upper() == bca_assay.upper()), None
    )

    # ---- 1. 蛋白浓度：BCA 板先算，按组编号分发 ---------------------------- #
    protein: dict[str, float] | None = (
        None
        if protein_by_group is None
        else {str(key): float(value) for key, value in protein_by_group.items()}
    )
    if bca_key is not None:
        bca_entries = _entries(readings_by_assay[bca_key])
        bca_params = params_by_assay.get(bca_key, {})
        reading_key = bca_params.get("reading_key")
        controls = controls_by_assay.get(bca_key)
        concentrations, responses = _standard_series(bca_entries, reading_key)
        bca_results: dict[str, AssayResult] = {}
        if len(concentrations) < 2:
            warnings.append(
                f"{bca_key}: 标准点不足 2 个（{concentrations}），无法拟合并算蛋白浓度"
            )
        else:
            labels = _sample_labels(bca_key, bca_entries, controls, warnings)
            means: dict[str, list[float]] = {label: [] for label in labels}
            for entry in bca_entries:
                label = entry.get("group")
                if label in means:
                    means[label].append(_extract(entry, reading_key))
            for label, values in means.items():
                if not values:
                    continue
                try:
                    result = _call_calculator(
                        "BCA",
                        concentrations,
                        responses,
                        fmean(values),
                        bca_params,
                        controls,
                        1.0,  # BCA 自己不需要蛋白归一；占位值会被忽略
                    )
                except ValueError as exc:
                    warnings.append(f"{bca_key} [{label}]: {exc}")
                    continue
                bca_results[label] = result
                warnings.extend(
                    f"{bca_key} [{label}]: {message}" for message in result.warnings
                )
        results[bca_key] = bca_results
        if protein is None:
            protein = {label: result.value for label, result in bca_results.items()}
    elif protein is None:
        warnings.append(
            f"{bca_assay}: 没有 BCA 读数，也没有给 protein_by_group；"
            "其它 assay 不做蛋白归一"
        )
        protein = {}

    # ---- 2. 其它 assay：按组编号取均值 → 计算器 ----------------------------- #
    for assay, assay_readings in readings_by_assay.items():
        if assay == bca_key:
            continue
        normalized = assay.upper()
        if normalized not in _CALCULATORS:
            warnings.append(f"{assay}: 没有对应的计算器，跳过")
            continue

        entries = _entries(assay_readings)
        params = params_by_assay.get(assay, {})
        reading_key = params.get("reading_key")
        controls = controls_by_assay.get(assay)

        missing_controls = [
            name
            for name in _REQUIRED_CONTROLS.get(normalized, ())
            if controls is None or controls.get(name) is None
        ]
        if missing_controls:
            warnings.append(
                f"{assay}: 缺必需对照 {'、'.join(missing_controls)}，未计算"
            )
            continue

        labels = _sample_labels(assay, entries, controls, warnings)
        means: dict[str, list[float]] = {label: [] for label in labels}
        for entry in entries:
            label = entry.get("group")
            if label in means:
                means[label].append(_extract(entry, reading_key))

        concentrations: list[float] = []
        responses: list[float] = []
        if normalized in _WITH_STANDARD_CURVE:
            concentrations, responses = _standard_series(entries, reading_key)
            if len(concentrations) < 2:
                warnings.append(
                    f"{assay}: 标准点不足 2 个（{concentrations}），无法计算；"
                    "该 assay 未出结果"
                )
                continue

        assay_results: dict[str, AssayResult] = {}
        for label, values in means.items():
            if not values:
                continue
            if label not in protein:
                warnings.append(
                    f"{assay} [{label}]: BCA 板上没有该组，无法做蛋白归一，未出结果"
                )
                continue
            try:
                result = _call_calculator(
                    normalized,
                    concentrations,
                    responses,
                    fmean(values),
                    params,
                    controls,
                    protein[label],
                )
            except ValueError as exc:
                warnings.append(f"{assay} [{label}]: {exc}")
                continue
            assay_results[label] = result
            warnings.extend(
                f"{assay} [{label}]: {message}" for message in result.warnings
            )

        # BCA 有、本 assay 板没有的组：报告出来，不静默跳过。
        for label in protein:
            if label not in means:
                warnings.append(
                    f"{assay} [{label}]: BCA 板有该组、本 assay 板无读数，未出结果"
                )
        results[assay] = assay_results

    formulas = {
        key: text
        for key in readings_by_assay
        if (text := _assay_formula(key))
    }
    return PipelineOutcome(
        results=results, warnings=tuple(warnings), formulas=formulas
    )


__all__ = [
    "NON_SAMPLE_GROUPS",
    "PipelineOutcome",
    "assemble_assay_results",
]
