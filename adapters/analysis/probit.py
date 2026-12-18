"""急性 probit / LCx 的 Python 主实现（阶段 2a · b-745）。

口径照 b-744 的实测结论，**不重新发明**：

- 拟合：``GLM(Binomial(Probit), add_constant(log_base(dose)))``，``endog`` 用两列
  ``[ndead, ntested-ndead]``；``LDx = base ** ((Φ⁻¹(p) − b0) / b1)``。
- 概率档：固定 35 档 —— 0.01–0.10 步长 0.01（10）+ 0.15–0.90 步长 0.05（16）+
  0.91–0.99 步长 0.01（9）。档位与 SPSS 产物对齐，别改。
- 置信区间：**Fieller**。在 ``u = log_base(dose)`` 上把
  ``(b0 + b1·u − z_p)² ≤ z²·(1,u)·Cov·(1,u)ᵀ`` 展开成 u 的二次方程，取两根再
  ``base ** u`` 还原。u 是 dose 的单调变换，所以这等价于原尺度上的 Fieller 区间。
  实测（真实 SPSS 35 档）Fieller 最大相对差 0.26%；delta 会偏到 9.6%，不用。
- 低死亡率：**照 SPSS** —— 最高档死亡率 ≤10% 时点估计照给、CI 全部置 ``None``
  并给警告（SPSS 在这几格输出 ``.``）。

本模块是纯计算（numpy / scipy / statsmodels），不读文件、不画图；出图在
``figure.render_dose_response``，后端封装在 ``backends.ProbitBackend``。
"""

from __future__ import annotations

import math

import numpy as np
import statsmodels.api as sm
from scipy.stats import chi2 as chi2_dist
from scipy.stats import norm
from statsmodels.genmod.families import Binomial
from statsmodels.genmod.families.links import Probit

from core.design.analysis import AnalysisRequestInvalid

#: 35 档概率集合（b-744 §④：与 SPSS 产物对齐的关键，别改步长）。
PROBABILITY_LEVELS: tuple[float, ...] = tuple(
    [round(0.01 * index, 2) for index in range(1, 11)]
    + [round(0.15 + 0.05 * index, 2) for index in range(16)]
    + [round(0.91 + 0.01 * index, 2) for index in range(9)]
)

#: SPSS 在最高档死亡率 ≤10% 时不输出置信区间（实测边界 10% / 12%，b-744 §⑥）。
LOW_MORTALITY_THRESHOLD = 0.10

#: 本实现用的 CI 方法（SPSS 那侧没记录，恒为 None；我们知道了就如实写）。
CI_METHOD = "fieller"

DEFAULT_LEVEL = 0.5


def normalize_log_base(value) -> int | float | str:
    """``10`` / 字符串 ``'10'`` → ``10``；``'e'`` / ``'ln'`` → ``'e'``；
    其余大于 1 的数（如 ``2``）按该数为底（b-1109 attempt-2：录入参数可持久化）。"""
    if value is None:
        return 10
    if isinstance(value, bool):
        raise AnalysisRequestInvalid(f"log_base 必须是大于 1 的数或 'e'，收到 {value!r}")
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("10", "log10", "base10"):
            return 10
        if text in ("e", "ln", "natural"):
            return "e"
        try:
            number = float(text)
        except ValueError:
            raise AnalysisRequestInvalid(
                f"log_base 必须是大于 1 的数或 'e'，收到 {value!r}"
            ) from None
    else:
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise AnalysisRequestInvalid(
                f"log_base 必须是大于 1 的数或 'e'，收到 {value!r}"
            ) from None
    if not math.isfinite(number) or number <= 1:
        raise AnalysisRequestInvalid(f"log_base 必须是大于 1 的数或 'e'，收到 {value!r}")
    if number == 10:
        return 10
    if abs(number - math.e) < 1e-12:
        return "e"
    return int(number) if float(number).is_integer() else number


def _to_log(values: np.ndarray, base: int | float | str) -> np.ndarray:
    if base == 10:
        return np.log10(values)
    if base == "e":
        return np.log(values)
    return np.log(values) / math.log(float(base))


def _from_log(values, base: int | float | str):
    if base == 10:
        return 10.0 ** np.asarray(values, dtype=float)
    if base == "e":
        return np.exp(np.asarray(values, dtype=float))
    return float(base) ** np.asarray(values, dtype=float)


def _as_float_array(values, name: str) -> np.ndarray:
    try:
        array = np.asarray([float(item) for item in values], dtype=float)
    except (TypeError, ValueError):
        raise AnalysisRequestInvalid(f"probit 的 {name} 必须都是数字") from None
    if array.ndim != 1 or array.size == 0:
        raise AnalysisRequestInvalid(f"probit 的 {name} 不能为空")
    return array


def _validate_inputs(doses, ntested, ndead) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    dose = _as_float_array(doses, "dose")
    tested = _as_float_array(ntested, "ntested")
    dead = _as_float_array(ndead, "ndead")
    if not (dose.size == tested.size == dead.size):
        raise AnalysisRequestInvalid("probit 的 dose / ntested / ndead 长度必须一致")
    if dose.size < 3:
        # 两参数模型至少要有 3 个剂量档，剩 1 个残差自由度。
        raise AnalysisRequestInvalid("probit 至少需要 3 个剂量档（df > 0）")
    if np.any(dose <= 0):
        raise AnalysisRequestInvalid("probit 的 dose 必须全部为正（要对数转换）")
    if np.any(tested <= 0):
        raise AnalysisRequestInvalid("probit 的 ntested 必须全部为正")
    if np.any(dead < 0) or np.any(dead > tested):
        raise AnalysisRequestInvalid("probit 的 ndead 必须在 [0, ntested] 内")
    return dose, tested, dead


def fit_probit(
    doses, ntested, ndead, *, log_base: int | float | str = 10, alpha: float = 0.05
) -> dict:
    """拟合二项 probit，返回系数、协方差、拟合优度与迭代信息。

    ``log_base`` 是**先对 dose 取的对数底**（SPSS 的 ``/LOG 10`` → ``10``）。
    """
    base = normalize_log_base(log_base)
    dose, tested, dead = _validate_inputs(doses, ntested, ndead)

    x = _to_log(dose, base)
    design = sm.add_constant(x)
    endog = np.column_stack([dead, tested - dead])
    try:
        result = sm.GLM(endog, design, family=Binomial(link=Probit())).fit()
    except Exception as exc:  # noqa: BLE001 —— 数值失败要变成可回传的错误
        raise AnalysisRequestInvalid(f"probit 拟合失败：{exc}") from None

    params = np.asarray(result.params, dtype=float)
    intercept, slope = float(params[0]), float(params[1])
    covariance = np.asarray(result.cov_params(), dtype=float)
    expected = np.clip(np.asarray(result.fittedvalues, dtype=float), 1e-12, 1 - 1e-12)

    # Pearson χ² = Σ (o − n·p)² / (n·p·(1−p))，df = 档数 − 2（b-744 §④ 实测 0.663/2）。
    observed = dead
    pearson = float(
        np.sum((observed - tested * expected) ** 2 / (tested * expected * (1 - expected)))
    )
    degrees = int(dose.size - 2)
    gof_p = float(chi2_dist.sf(pearson, degrees)) if degrees > 0 else None

    zcrit = float(norm.ppf(1 - alpha / 2))
    coefficients = {}
    for name, estimate in (("dose", slope), ("intercept", intercept)):
        se = float(result.bse[0] if name == "intercept" else result.bse[1])
        z_value = estimate / se if se else None
        p_value = (
            float(2 * norm.sf(abs(z_value))) if z_value is not None else None
        )
        coefficients[name] = {
            "estimate": estimate,
            "se": se,
            "z": z_value,
            "p": p_value,
            "ci_low": estimate - zcrit * se,
            "ci_high": estimate + zcrit * se,
        }

    iterations = 0
    history = getattr(result, "fit_history", None) or {}
    if isinstance(history, dict) and "iteration" in history:
        iterations = int(history["iteration"])

    return {
        "log_base": base,
        "intercept": intercept,
        "slope": slope,
        "covariance": covariance,
        "coefficients": coefficients,
        "goodness_of_fit": {
            "test": "皮尔逊拟合优度检验",
            "chi_square": pearson,
            "df": degrees,
            "p": gof_p,
        },
        "iterations": iterations,
        "converged": bool(result.converged),
        "doses_used": [
            {
                "dose": float(dose[index]),
                "ntested": float(tested[index]),
                "ndead": float(dead[index]),
                "p": float(dead[index] / tested[index]),
            }
            for index in range(dose.size)
        ],
    }


def _fieller_bounds(
    intercept: float,
    slope: float,
    covariance: np.ndarray,
    z_score: float,
    zcrit: float,
) -> tuple[float, float] | None:
    """解 ``(b0 + b1·u − z)² ≤ zc²·(1,u)ᵀCov(1,u)`` 的 u 区间（Fieller）。

    返回有限的 ``(u_low, u_high)``；无实根 / 区间无界时返回 ``None``（CI 置空）。
    """
    a0 = intercept - z_score
    zc2 = float(zcrit) ** 2
    var00 = float(covariance[0, 0])
    var01 = float(covariance[0, 1])
    var11 = float(covariance[1, 1])

    quad_a = slope * slope - zc2 * var11
    quad_b = 2 * a0 * slope - 2 * zc2 * var01
    quad_c = a0 * a0 - zc2 * var00

    if abs(quad_a) < 1e-12:
        # 退化成直线，区间是无界的半轴 → 不可给有限 CI。
        return None
    discriminant = quad_b * quad_b - 4 * quad_a * quad_c
    if discriminant < 0 or quad_a <= 0:
        # 无实根，或开口向下（满足 ≤0 的区域在两根之外，无界）。
        return None
    root = math.sqrt(discriminant)
    first = (-quad_b - root) / (2 * quad_a)
    second = (-quad_b + root) / (2 * quad_a)
    return (min(first, second), max(first, second))


def lcx_table(
    fit: dict,
    *,
    levels=PROBABILITY_LEVELS,
    alpha: float = 0.05,
) -> list[dict]:
    """按 35 档概率反解剂量与 Fieller 95% CI（CI 不可算时为 ``None``）。"""
    intercept = float(fit["intercept"])
    slope = float(fit["slope"])
    covariance = np.asarray(fit["covariance"], dtype=float)
    base = fit["log_base"]
    zcrit = float(norm.ppf(1 - alpha / 2))

    table: list[dict] = []
    for probability in levels:
        z_score = float(norm.ppf(float(probability)))
        log_dose = (z_score - intercept) / slope
        estimate = float(_from_log(log_dose, base))
        bounds = _fieller_bounds(intercept, slope, covariance, z_score, zcrit)
        if bounds is None:
            ci_low = ci_high = None
        else:
            ci_low = float(_from_log(bounds[0], base))
            ci_high = float(_from_log(bounds[1], base))
        table.append(
            {
                "probability": float(probability),
                "estimate": estimate,
                "ci_low": ci_low,
                "ci_high": ci_high,
            }
        )
    return table


def probit_analysis(
    doses,
    ntested,
    ndead,
    *,
    log_base=10,
    level: float = DEFAULT_LEVEL,
    alpha: float = 0.05,
) -> dict:
    """一次完整的 probit 分析：拟合 + 35 档 LCx + LCx(level) + 警告。

    返回的 dict 直接作为 ``AnalysisResult.data``（键名见 b-745 §三）。
    """
    base = normalize_log_base(log_base)
    try:
        level = float(level)
    except (TypeError, ValueError):
        raise AnalysisRequestInvalid(f"level 必须是 0 到 1 之间的数，收到 {level!r}") from None
    if not 0 < level < 1:
        raise AnalysisRequestInvalid(f"level 必须是 0 到 1 之间的数，收到 {level!r}")

    fit = fit_probit(doses, ntested, ndead, log_base=base, alpha=alpha)
    table = lcx_table(fit, alpha=alpha)
    warnings: list[str] = []

    # 低死亡率：照 SPSS，点估计照给，CI 全部置空（b-744 §⑥ / 用户 2026-12-07 拍板）。
    max_rate = max(row["p"] for row in fit["doses_used"])
    low_mortality = max_rate <= LOW_MORTALITY_THRESHOLD + 1e-12
    if low_mortality:
        for row in table:
            row["ci_low"] = None
            row["ci_high"] = None
        warnings.append("死亡率过低，置信区间不可靠")

    missing_ci = sum(1 for row in table if row["ci_low"] is None)
    if missing_ci and not low_mortality:
        warnings.append(f"{missing_ci} 个概率档的 Fieller 置信区间无有限解，已置空")

    if not fit["converged"]:
        warnings.append("迭代未收敛，结果不可靠")

    gof_p = fit["goodness_of_fit"]["p"]
    if gof_p is not None and gof_p < 0.15:
        warnings.append(
            f"拟合优度偏低（P={gof_p:.3g}），剂量-反应关系可能不成立，结果仅供参考"
        )

    # LCx(level)：取最接近 level 的概率档（与 SPSS job.py 的 argmin 同口径）。
    lc50_row = min(table, key=lambda row: abs(row["probability"] - level))
    lc50 = {
        "estimate": lc50_row["estimate"],
        "ci_low": lc50_row["ci_low"],
        "ci_high": lc50_row["ci_high"],
        "level": level,
        "probability": lc50_row["probability"],
    }

    spec = {
        "procedure": "PROBIT ndead OF ntested WITH dose",
        "model": "PROBIT",
        "dose_column": "dose",
        "log_base": base,
        "natural_response_rate": None,
        "ci_method": CI_METHOD,
        "doses_used": fit["doses_used"],
        "coefficients": fit["coefficients"],
        "goodness_of_fit": fit["goodness_of_fit"],
        "iterations": fit["iterations"],
        "converged": fit["converged"],
        "case_processing": {
            "有效": len(fit["doses_used"]),
            "已拒绝": {"缺失": 0, "无法执行对数转换": 0, "响应数 > 主体数": 0},
            "控制组": 0,
        },
    }

    return {
        "probabilities": [float(value) for value in PROBABILITY_LEVELS],
        "lcx": table,
        "lc50": lc50,
        "log_base": base,
        "ci_method": CI_METHOD,
        "doses_used": fit["doses_used"],
        "coefficients": fit["coefficients"],
        "goodness_of_fit": fit["goodness_of_fit"],
        "iterations": fit["iterations"],
        "converged": fit["converged"],
        "probit": spec,
        "warnings": warnings,
    }


__all__ = [
    "PROBABILITY_LEVELS",
    "LOW_MORTALITY_THRESHOLD",
    "CI_METHOD",
    "DEFAULT_LEVEL",
    "normalize_log_base",
    "fit_probit",
    "lcx_table",
    "probit_analysis",
]
