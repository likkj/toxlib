"""S4：``QpcrResult`` → toxfig A / B / C 三份投影表（纯函数 + 写文件出口）。

三份表分别对应 ``reference/qpcr/pipeline/原始数据导出的后处理/toxfig_需求{A,B,C}_*.config.json``：

- **A 多系列折线（扩增曲线）**：长表 ``series, x, y``，``x`` = 循环数、``y`` = ΔRn；
  **缺测 / 未扩增的孔整条不出现**（不补 0、不插值）。可选列 ``threshold`` / ``ct``
  以及追溯用的 孔位/组别/基因/稀释度/重复。
- **B 96 孔状态矩阵**：8 行（A–H）× 12 列（1–12）的**离散状态文字**；
  **没上样的孔留空**；**绝不把 Ct 数值放进格值**。
- **C 标准曲线与效率 E**：一行一个观测点，``X = log10(稀释倍数)``（已取对数）、
  ``Y = Ct``；按（基因, 稀释度）分组拟合，给出斜率 b、截距、``E = 10^(−1/b) − 1``、
  R²、残差、动态范围与 95% 预测区间。**< 5 个稀释度或每点 < 2 重复时不出拟合**，
  在 ``issues`` 里写清原因。

**输入形态**：接受 :class:`~core.calculators.qpcr.aggregate.QpcrResult` 对象，
也接受它 ``to_dict()`` 后的 dict（即 ``qpcr-results.json`` 的内容），两者逐字段同构。

**A 的第二输入**：仪器逐循环的 ΔRn 不在 ``QpcrResult`` 里（S3 只保留每孔汇总）。
A 的 x/y 由 ``amplification`` 提供——``{孔位: [(循环, ΔRn), ...]}``，可用
:func:`core.calculators.plate.adapters.quantstudio_xls.read_amplification` 从
``.xls`` 读出。投影本身仍是纯函数：``(result, amplification)`` 相同则输出逐字节相同。

**纯函数**：``project_amplification`` / ``project_plate_matrix`` /
``project_standard_curve`` 不读写文件、不用时间或随机数。
"""

from __future__ import annotations

import csv
import io
import math
import statistics
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from .aggregate import QpcrResult  # noqa: F401  （docstring / 类型说明用）
from .join import JOIN_MISSING_IN_DESIGN
from .model import STATUS_VALID

# ── 投影表头（与 config 逐条对齐）────────────────────────────────────── #
AMPLIFICATION_HEADER = (
    "series", "x", "y", "threshold", "ct",
    "孔位", "组别", "基因", "稀释度", "重复",
)
PLATE_ROWS = "ABCDEFGH"
PLATE_COLS = tuple(range(1, 13))
MATRIX_HEADER = ("行",) + tuple(str(col) for col in PLATE_COLS)
STANDARD_CURVE_HEADER = ("X", "Y", "孔位", "基因", "稀释度")

# ── B 视图额外状态标签（仪器四类状态之外）────────────────────────────── #
STATUS_NTC = "NTC"
STATUS_NRT = "NRT"
STATUS_SC = "SC"
STATUS_UNREGISTERED = "未登记"

# ── C 视图门槛（MIQE 2009）───────────────────────────────────────────── #
MIN_DILUTIONS = 5
MIN_TECHNICAL_REPLICATES = 2
EFFICIENCY_MIN = 0.90
EFFICIENCY_MAX = 1.10
PREDICTION_LEVEL = 0.95


# ══════════════════════════ 输入归一（对象 / dict 同构）══════════════════ #
def _object_well(item: Any) -> Dict[str, Any]:
    """``JoinedWell`` → 归一字段（QpcrResult.wells 的元素）。"""
    result = item.result
    design = item.design
    return {
        "well": result.well,
        "ct": result.ct,
        "status": result.status,
        "ct_threshold": result.ct_threshold,
        "group": getattr(design, "group_label", None) if design is not None else None,
        "gene": getattr(design, "gene", None) if design is not None else None,
        "dilution": getattr(design, "dilution", None) if design is not None else None,
        "repeat": getattr(design, "repeat", None) if design is not None else None,
        "well_type": getattr(design, "well_type", None) if design is not None else None,
        "design_present": design is not None,
    }


def _dict_well(data: Mapping[str, Any]) -> Dict[str, Any]:
    """``JoinedWell.to_dict()`` 的一行 → 归一字段（``qpcr-results.json``）。"""
    join_status = data.get("join_status")
    if join_status is not None:
        present = join_status != JOIN_MISSING_IN_DESIGN
    else:
        present = any(
            data.get(key) for key in ("group_label", "gene", "well_type")
        )
    return {
        "well": data.get("well") or "",
        "ct": data.get("ct"),
        "status": data.get("status") or "",
        "ct_threshold": data.get("ct_threshold"),
        "group": data.get("group_label"),
        "gene": data.get("gene"),
        "dilution": data.get("dilution"),
        "repeat": data.get("repeat"),
        "well_type": data.get("well_type"),
        "design_present": present,
    }


def _wells_of(result: Any) -> List[Dict[str, Any]]:
    if isinstance(result, Mapping):
        return [_dict_well(item) for item in result.get("wells", [])]
    wells = getattr(result, "wells", None)
    if wells is None:
        raise TypeError("result 既不是 QpcrResult 也不是 qpcr-results.json 的 dict")
    return [_object_well(item) for item in wells]


# ══════════════════════════ 小工具 ══════════════════════════════════════ #
def _text(value: Any) -> str:
    return "" if value is None else str(value)


def _number(value: Any) -> str:
    """数值 → CSV 原串；None → 空。整数浮点不带 ``.0``。"""
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(int(value))
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return repr(value) if isinstance(value, float) else str(value)


def _starts(value: Any, prefix: str) -> bool:
    return bool(value) and str(value).strip().upper().startswith(prefix)


def _control_kind(well: Mapping[str, Any]) -> Optional[str]:
    """NTC / NRT 以类型或组别识别（与 S3 聚合的 ``_control_label`` 同口径）。"""
    for value in (well.get("well_type"), well.get("group")):
        if _starts(value, "NTC"):
            return STATUS_NTC
        if _starts(value, "NRT"):
            return STATUS_NRT
    return None


def _is_sc(well: Mapping[str, Any]) -> bool:
    for value in (well.get("well_type"), well.get("group")):
        if _starts(value, "SC"):
            return True
    return False


def _series_label(well: Mapping[str, Any]) -> str:
    """系列名 = 组别·基因·孔位（缺项跳过），图例里能分清是哪一孔。"""
    parts = [part for part in (well.get("group"), well.get("gene")) if part]
    parts.append(well.get("well") or "")
    return "·".join(str(part) for part in parts)


# ══════════════════════════ A：多系列折线（扩增曲线）════════════════════ #
def project_amplification(
    result: Any,
    amplification: Mapping[str, Sequence[Tuple[float, float]]],
) -> List[List[str]]:
    """A 视图行（首行是表头）。

    只收 **状态 = 有效且扩增表里有逐循环点** 的孔；其余（零扩增 / Ct伪值 /
    未检出 / 无逐循环数据）**整条不出现**——不补 0、不插值。
    """
    rows: List[List[str]] = [list(AMPLIFICATION_HEADER)]
    for well in _wells_of(result):
        if well["status"] != STATUS_VALID:
            continue
        points = amplification.get(well["well"])
        if not points:
            continue
        series = _series_label(well)
        threshold = _number(well["ct_threshold"])
        ct = _number(well["ct"])
        for cycle, delta_rn in points:
            rows.append(
                [
                    series,
                    _number(cycle),
                    _number(delta_rn),
                    threshold,
                    ct,
                    well["well"],
                    _text(well["group"]),
                    _text(well["gene"]),
                    _number(well["dilution"]),
                    _text(well["repeat"]),
                ]
            )
    return rows


# ══════════════════════════ B：96 孔状态矩阵 ════════════════════════════ #
def _matrix_label(well: Mapping[str, Any]) -> str:
    control = _control_kind(well)
    if control is not None:
        return control
    if _is_sc(well):
        return STATUS_SC
    if not well["design_present"]:
        return STATUS_UNREGISTERED
    status = well.get("status")
    return str(status) if status else ""


def project_plate_matrix(result: Any) -> List[List[str]]:
    """B 视图 8×12 矩阵（首行是表头；空格 = 没上样，格值只有离散文字）。"""
    cells: Dict[str, str] = {}
    for well in _wells_of(result):
        if well["well"] in cells:
            continue
        cells[well["well"]] = _matrix_label(well)

    rows: List[List[str]] = [list(MATRIX_HEADER)]
    for row in PLATE_ROWS:
        rows.append(
            [row] + [cells.get(f"{row}{col}", "") for col in PLATE_COLS]
        )
    return rows


# ══════════════════════════ C：标准曲线与效率 E ═════════════════════════ #
def _t_cdf(t: float, df: int) -> float:
    """Student t 的 CDF（正则化不完全 Beta，Numerical Recipes 口径）。"""
    x = df / (df + t * t)
    tail = 0.5 * _betai(df / 2.0, 0.5, x)
    return 1.0 - tail if t >= 0 else tail


def _betacf(a: float, b: float, x: float) -> float:
    max_iter, eps, fpmin = 200, 3e-14, 1e-300
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    if abs(d) < fpmin:
        d = fpmin
    d = 1.0 / d
    h = d
    for m in range(1, max_iter + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < eps:
            break
    return h


def _betai(a: float, b: float, x: float) -> float:
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    bt = math.exp(
        math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
        + a * math.log(x) + b * math.log(1.0 - x)
    )
    if x < (a + 1.0) / (a + b + 2.0):
        return bt * _betacf(a, b, x) / a
    return 1.0 - bt * _betacf(b, a, 1.0 - x) / b


def _t_critical(df: int, level: float = PREDICTION_LEVEL) -> float:
    """双侧区间 ``level`` 的 t 临界值（bisection 反解 CDF）。"""
    target = (1.0 + level) / 2.0
    low, high = 0.0, 200.0
    for _ in range(200):
        mid = (low + high) / 2.0
        if _t_cdf(mid, df) < target:
            low = mid
        else:
            high = mid
    return (low + high) / 2.0


def _fit_linear(observations: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Y = a + b·X 的最小二乘拟合 + E + R² + 残差 + 95% 预测区间。"""
    n = len(observations)
    if n < 3:
        return None
    xs = [item["x"] for item in observations]
    ys = [item["y"] for item in observations]
    xbar = statistics.fmean(xs)
    ybar = statistics.fmean(ys)
    sxx = sum((x - xbar) ** 2 for x in xs)
    if sxx == 0:
        return None
    sxy = sum((x - xbar) * (y - ybar) for x, y in zip(xs, ys))
    slope = sxy / sxx
    intercept = ybar - slope * xbar

    predicted = [intercept + slope * x for x in xs]
    residuals = [y - fit for y, fit in zip(ys, predicted)]
    sse = sum(res * res for res in residuals)
    sst = sum((y - ybar) ** 2 for y in ys)
    r_squared = 1.0 - sse / sst if sst else 1.0
    df = n - 2
    adjusted = 1.0 - (1.0 - r_squared) * (n - 1) / df if df > 0 else None
    rmse = math.sqrt(sse / df) if df > 0 else None

    efficiency: Optional[float]
    if slope == 0:
        efficiency = None
    else:
        efficiency = 10.0 ** (-1.0 / slope) - 1.0
    efficiency_pct = efficiency * 100.0 if efficiency is not None else None
    efficient_ok = (
        efficiency_pct is not None
        and EFFICIENCY_MIN * 100.0 <= efficiency_pct <= EFFICIENCY_MAX * 100.0
    )
    efficiency_warning = None
    if efficiency_pct is not None and not efficient_ok:
        efficiency_warning = (
            f"E={efficiency_pct:.2f}% 超出 90–110% 接受区间；"
            "请复查稀释范围、引物浓度与模板抑制"
        )

    # 每个稀释度的点数 / 均值 / SD。
    by_dilution: Dict[float, List[float]] = {}
    for item in observations:
        by_dilution.setdefault(float(item["dilution"]), []).append(float(item["y"]))
    per_dilution = []
    for dilution in sorted(by_dilution):
        values = by_dilution[dilution]
        per_dilution.append(
            {
                "dilution": dilution,
                "log10_dilution": math.log10(dilution),
                "n": len(values),
                "mean_ct": statistics.fmean(values),
                "sd_ct": statistics.stdev(values) if len(values) > 1 else None,
            }
        )

    # 95% 预测区间（MIQE 2.0）：每个稀释度给预测 Ct 与 PI。
    prediction_interval = []
    if df > 0 and rmse is not None:
        tcrit = _t_critical(df)
        for item in per_dilution:
            x0 = item["log10_dilution"]
            fit_ct = intercept + slope * x0
            se = rmse * math.sqrt(1.0 + 1.0 / n + (x0 - xbar) ** 2 / sxx)
            prediction_interval.append(
                {
                    "dilution": item["dilution"],
                    "x": x0,
                    "predicted_ct": fit_ct,
                    "pi_low": fit_ct - tcrit * se,
                    "pi_high": fit_ct + tcrit * se,
                    "level": PREDICTION_LEVEL,
                }
            )

    low_dilution = per_dilution[0]["dilution"]
    high_dilution = per_dilution[-1]["dilution"]
    ct_span = abs(
        statistics.fmean(by_dilution[low_dilution])
        - statistics.fmean(by_dilution[high_dilution])
    )

    # 离群点只列不剔（config：用全部点拟合）。
    outliers = []
    if rmse:
        for item, fit, res in zip(observations, predicted, residuals):
            if abs(res) > 2.0 * rmse:
                outliers.append(
                    {
                        "well": item["well"],
                        "x": item["x"],
                        "y": item["y"],
                        "residual": res,
                    }
                )

    # 低拷贝端（最高稀释度）Ct 偏高 → 提示低端不可信（只提示，不改拟合）。
    high_dilution_residuals = [
        res for item, res in zip(observations, residuals)
        if float(item["dilution"]) == high_dilution
    ]
    low_end_suspect = bool(
        high_dilution_residuals
        and statistics.fmean(high_dilution_residuals) > 0.5
    )
    low_end_note = None
    if low_end_suspect:
        low_end_note = (
            f"最高稀释度 {high_dilution:g} 的平均残差 "
            f"{statistics.fmean(high_dilution_residuals):+.2f} Ct，低拷贝端可能不可信"
        )

    return {
        "gene": observations[0]["gene"],
        "n": n,
        "n_dilutions": len(per_dilution),
        "slope": slope,
        "intercept": intercept,
        "efficiency": efficiency,
        "efficiency_pct": efficiency_pct,
        "efficiency_ok": efficient_ok,
        "efficiency_warning": efficiency_warning,
        "r_squared": r_squared,
        "adjusted_r_squared": adjusted,
        "sse": sse,
        "rmse": rmse,
        "residuals": [
            {
                "well": item["well"],
                "x": item["x"],
                "y": item["y"],
                "predicted": fit,
                "residual": res,
            }
            for item, fit, res in zip(observations, predicted, residuals)
        ],
        "per_dilution": per_dilution,
        "dynamic_range": {
            "min_dilution": low_dilution,
            "max_dilution": high_dilution,
            "fold_range": high_dilution / low_dilution,
            "ct_span": ct_span,
            "n_low_end": len(by_dilution[low_dilution]),
            "n_high_end": len(by_dilution[high_dilution]),
        },
        "prediction_interval": prediction_interval,
        "outliers": outliers,
        "low_end_suspect": low_end_suspect,
        "low_end_note": low_end_note,
    }


def project_standard_curve(result: Any) -> Dict[str, Any]:
    """C 视图：观测点行 + 每个基因的拟合结果 + 不满足门槛的原因。

    返回 ``{"header", "rows", "fits", "issues", "observations"}``：

    - ``rows``：CSV 内容（首行表头）。只含**通过门槛的基因**的观测点；
      ``X = log10(稀释度)``、``Y = Ct``，一行一个观测点；
    - ``fits``：``{基因: 拟合结果}``；
    - ``issues``：``[{"gene", "reason"}]``——稀释度 < 5 或每点重复 < 2 等，
      此时**不硬出拟合**。
    """
    observations: List[Dict[str, Any]] = []
    for well in _wells_of(result):
        if not _is_sc(well):
            continue
        if well["status"] != STATUS_VALID:
            continue
        if well["ct"] is None or well["dilution"] is None or not well["gene"]:
            continue
        dilution = float(well["dilution"])
        if dilution <= 0:
            continue
        observations.append(
            {
                "well": well["well"],
                "gene": str(well["gene"]),
                "dilution": dilution,
                "x": math.log10(dilution),
                "y": float(well["ct"]),
            }
        )

    by_gene: Dict[str, List[Dict[str, Any]]] = {}
    for item in observations:
        by_gene.setdefault(item["gene"], []).append(item)

    fits: Dict[str, Dict[str, Any]] = {}
    issues: List[Dict[str, Any]] = []
    passed: set[str] = set()

    if not observations:
        issues.append({"gene": None, "reason": "没有状态为「有效」的标准曲线孔"})

    for gene in sorted(by_gene):
        items = by_gene[gene]
        counts: Dict[float, int] = {}
        for item in items:
            counts[item["dilution"]] = counts.get(item["dilution"], 0) + 1
        n_dilutions = len(counts)
        min_replicates = min(counts.values())
        if n_dilutions < MIN_DILUTIONS:
            issues.append(
                {
                    "gene": gene,
                    "reason": (
                        f"稀释度不足：只有 {n_dilutions} 个，"
                        f"要求 ≥ {MIN_DILUTIONS}；不硬出标准曲线"
                    ),
                }
            )
            continue
        if min_replicates < MIN_TECHNICAL_REPLICATES:
            short = sorted(d for d, n in counts.items() if n < MIN_TECHNICAL_REPLICATES)
            issues.append(
                {
                    "gene": gene,
                    "reason": (
                        f"技术重复不足：稀释度 {short} 少于 "
                        f"{MIN_TECHNICAL_REPLICATES} 个重复；不硬出标准曲线"
                    ),
                }
            )
            continue
        fit = _fit_linear(items)
        if fit is None:
            issues.append({"gene": gene, "reason": "拟合失败（点数不足或 X 无变异）"})
            continue
        fits[gene] = fit
        passed.add(gene)

    rows: List[List[str]] = [list(STANDARD_CURVE_HEADER)]
    for item in sorted(observations, key=lambda o: (o["gene"], o["x"], o["well"])):
        if item["gene"] not in passed:
            continue
        rows.append(
            [
                _number(round(item["x"], 6)),
                _number(item["y"]),
                item["well"],
                item["gene"],
                _number(item["dilution"]),
            ]
        )

    return {
        "header": list(STANDARD_CURVE_HEADER),
        "rows": rows,
        "fits": fits,
        "issues": issues,
        "observations": observations,
    }


# ══════════════════════════ 写文件出口（唯一 I/O）════════════════════════ #
def render_csv(rows: Sequence[Sequence[str]]) -> str:
    """行列表 → CSV 文本（LF 行尾、末尾换行、UTF-8 由写文件方负责）。"""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerows(rows)
    return buffer.getvalue()


def _write(path: str, rows: Sequence[Sequence[str]]) -> None:
    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.write(render_csv(rows))


def write_amplification_csv(
    path: str,
    result: Any,
    amplification: Mapping[str, Sequence[Tuple[float, float]]],
) -> List[List[str]]:
    rows = project_amplification(result, amplification)
    _write(path, rows)
    return rows


def write_plate_matrix_csv(path: str, result: Any) -> List[List[str]]:
    rows = project_plate_matrix(result)
    _write(path, rows)
    return rows


def write_standard_curve_csv(path: str, result: Any) -> Dict[str, Any]:
    projection = project_standard_curve(result)
    _write(path, projection["rows"])
    return projection


def write_projections(
    directory: str,
    result: Any,
    amplification: Mapping[str, Sequence[Tuple[float, float]]],
) -> Dict[str, Any]:
    """一次写三份投影 CSV；返回各自的行 / 拟合结果（供调用方落 fit JSON）。"""
    import os

    os.makedirs(directory, exist_ok=True)
    return {
        "amplification": write_amplification_csv(
            os.path.join(directory, "A_扩增曲线.csv"), result, amplification
        ),
        "plate_matrix": write_plate_matrix_csv(
            os.path.join(directory, "B_96孔状态矩阵.csv"), result
        ),
        "standard_curve": write_standard_curve_csv(
            os.path.join(directory, "C_标准曲线.csv"), result
        ),
    }


__all__ = [
    "AMPLIFICATION_HEADER",
    "MATRIX_HEADER",
    "PLATE_COLS",
    "PLATE_ROWS",
    "STANDARD_CURVE_HEADER",
    "MIN_DILUTIONS",
    "MIN_TECHNICAL_REPLICATES",
    "STATUS_NTC",
    "STATUS_NRT",
    "STATUS_SC",
    "STATUS_UNREGISTERED",
    "project_amplification",
    "project_plate_matrix",
    "project_standard_curve",
    "render_csv",
    "write_amplification_csv",
    "write_plate_matrix_csv",
    "write_projections",
    "write_standard_curve_csv",
]
