"""六类统计检验的实现（b-596）。

每个函数只做一件可单独调用的事，返回 JSON 友好的 dict；**不判断该用哪个检验**，
检验类型由调用方（用户）通过 ``test`` 参数选择。字母标注用 scikit-posthocs 的
``compact_letter_display``（Piepho 2004）。

重依赖（pandas / statsmodels / scikit-posthocs）在模块顶层 import：插件目录里的
analysis 是**宿主模块**，PyInstaller 静态分析能扫到这些 import（见打包说明）。
"""

from __future__ import annotations

import math
import re
import warnings
from typing import Mapping, Sequence

from ._platform_compat import seed_platform_cache

seed_platform_cache()

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import scikit_posthocs as sp  # noqa: E402
from scipy import stats  # noqa: E402
from scipy.optimize import brentq, minimize_scalar  # noqa: E402
from scipy.special import gammaln  # noqa: E402
import statsmodels.api as sm  # noqa: E402
from statsmodels.stats.contingency_tables import Table2x2  # noqa: E402
from statsmodels.stats.multicomp import pairwise_tukeyhsd  # noqa: E402
from statsmodels.stats.proportion import proportion_confint  # noqa: E402

from core.design.analysis import AnalysisRequestInvalid  # noqa: E402


def _clean(values: Sequence[float]) -> list[float]:
    return [float(value) for value in values]


def _finite_or_none(value) -> float | None:
    """非有限统计量（NaN / Infinity）→ ``None``，表示「不可计算」（b-630）。

    与 ``docs/architecture/08`` §1.2「缺失用 null」一致；JSON 里不写裸 NaN。
    """
    if value is None:
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _degenerate_reason(arrays: Sequence[Sequence[float]]) -> str | None:
    """各组都无变异时返回中文原因（组内方差为 0），否则 ``None``。"""
    if all(
        len(values) < 2 or float(np.var(values, ddof=1)) == 0.0
        for values in arrays
    ):
        return "组内方差为 0（各重复值完全相同）"
    return None


def _mean_sd(values: Sequence[float]) -> tuple[float | None, float]:
    """一组样本的均值 / 样本标准差（b-764：结果摘要表的组表要用）。

    空组均值给 ``None``（JSON 不写 NaN），单样本 SD 记 0；与 ``t_test`` 的
    n / mean / sd 同一口径。
    """
    n = len(values)
    mean = _finite_or_none(np.mean(values)) if n else None
    sd = float(np.std(values, ddof=1)) if n > 1 else 0.0
    return mean, sd


# ── b-1587：与 Prism 对齐的公共口径（配对 t 符号 / KW 精确置换 p / Dunnett 积分精度）──
_KRUSKAL_EXACT_MAX_STATES = 6_000_000
_KRUSKAL_EXACT_MAX_PERMUTATIONS = 2 ** 53  # float64 计数精确上限
# b-1592：精确 DP 的代价 ≈ total_n × 状态数，再限制总步数避免大输入阻塞分析请求
_KRUSKAL_EXACT_MAX_OPS = 200_000_000
_DUNNETT_MAXPTS = 1_000_000


def _kruskal_pair_stats(
    smax: int, total_u: int, scale0: int, scale1: int
) -> np.ndarray:
    """k=2 的状态平方统计量，用 Python 大整数（object）精确计算。

    b-1592：``sums1 = total_u − sums0`` 可达 N(N+1)（N=60001 时约 3.6e9），
    平方后约 1.3e19 > int64 上限（9.22e18），int64 会溢出成负值并让
    ``stat >= observed_stat`` 误判得到 p=0.0。object 数组无上溢，规模由
    ``_KRUSKAL_EXACT_MAX_STATES`` / ``_KRUSKAL_EXACT_MAX_OPS`` 约束。
    """
    sums0 = np.arange(smax + 1, dtype=object)
    sums1 = total_u - sums0
    return sums0 * sums0 * scale0 + sums1 * sums1 * scale1


def _kruskal_triple_stats(
    smax_a: int,
    smax_b: int,
    total_u: int,
    scale_a: int,
    scale_b: int,
    scale_c: int,
) -> np.ndarray:
    """k=3 的状态平方统计量，同样用 Python 大整数（object）避免溢出。"""
    sums_a = np.arange(smax_a + 1, dtype=object)[:, None]
    sums_b = np.arange(smax_b + 1, dtype=object)[None, :]
    sums_c = total_u - sums_a - sums_b
    return (
        sums_a * sums_a * scale_a
        + sums_b * sums_b * scale_b
        + np.where(sums_c >= 0, sums_c * sums_c * scale_c, -1)
    )


def _kruskal_exact_p(arrays: Sequence[Sequence[float]]) -> float | None:
    """Kruskal-Wallis 精确置换 p（对齐 Prism ``pValueExact``）。

    原假设下把观测到的秩（并列取平均秩）在固定组大小的组间全部等可能分配，
    p = P(H_分配 >= H_观测) = 满足条件的分配数 / 总分配数（Prism 实测 883158 /
    17153136 = 0.05148667858751892）。仅当 k=2/3 且同时满足以下守卫时用整数 DP
    精确计数，否则返回 ``None``，由调用方回退到渐近卡方近似（``p_method=asymptotic``）：

    - 状态表 cells ≤ 6e6（``_KRUSKAL_EXACT_MAX_STATES``）；
    - 总分配数 ≤ 2^53（float64 计数精确上限，``_KRUSKAL_EXACT_MAX_PERMUTATIONS``）；
    - 总步数 total_n × cells ≤ 2e8（``_KRUSKAL_EXACT_MAX_OPS``，b-1592 新增，
      避免 DP 长时间阻塞分析请求）。
    """
    k = len(arrays)
    if k not in (2, 3):
        return None
    sizes = [len(values) for values in arrays]
    total_n = sum(sizes)
    if any(size < 1 for size in sizes) or total_n < 2:
        return None
    total_assignments = math.factorial(total_n)
    for size in sizes:
        total_assignments //= math.factorial(size)
    if total_assignments > _KRUSKAL_EXACT_MAX_PERMUTATIONS:
        return None
    pooled = np.concatenate([np.asarray(values, dtype=float) for values in arrays])
    ranks = stats.rankdata(pooled)
    # 2×平均秩（并列时是半整数）：全部转成整数，Q 比较用整数精确进行
    u = np.rint(ranks * 2.0).astype(np.int64)
    total_u = int(u.sum())
    sorted_u = np.sort(u)
    observed_sums: list[int] = []
    offset = 0
    for values in arrays:
        length = len(values)
        observed_sums.append(int(u[offset:offset + length].sum()))
        offset += length

    if k == 2:
        n0, n1 = sizes
        smax = int(sorted_u[-n0:].sum())
        cells = (n0 + 1) * (smax + 1)
        if (
            cells > _KRUSKAL_EXACT_MAX_STATES
            or total_n * cells > _KRUSKAL_EXACT_MAX_OPS
        ):
            return None
        scale0, scale1 = n1, n0
        observed_stat = (
            observed_sums[0] ** 2 * scale0 + observed_sums[1] ** 2 * scale1
        )
        dp = np.zeros((n0 + 1, smax + 1), dtype=np.float64)
        dp[0, 0] = 1.0
        for value in u:
            ivalue = int(value)
            nxt = dp.copy()  # 分给第二组（状态不变）
            if ivalue <= smax:
                nxt[1:, ivalue:] += dp[:-1, : smax + 1 - ivalue]
            dp = nxt
        stat = _kruskal_pair_stats(smax, total_u, scale0, scale1)
        counts = dp[n0]
        total = float(counts.sum())
        if total <= 0:
            return None
        return float(counts[stat >= observed_stat].sum() / total)

    n_a, n_b, n_c = sizes
    smax_a = int(sorted_u[-n_a:].sum())
    smax_b = int(sorted_u[-n_b:].sum())
    cells = (n_a + 1) * (n_b + 1) * (smax_a + 1) * (smax_b + 1)
    if (
        cells > _KRUSKAL_EXACT_MAX_STATES
        or total_n * cells > _KRUSKAL_EXACT_MAX_OPS
    ):
        return None
    denominator = n_a * n_b * n_c
    scale_a = denominator // n_a
    scale_b = denominator // n_b
    scale_c = denominator // n_c
    observed_stat = (
        observed_sums[0] ** 2 * scale_a
        + observed_sums[1] ** 2 * scale_b
        + observed_sums[2] ** 2 * scale_c
    )
    dp = np.zeros(
        (n_a + 1, n_b + 1, smax_a + 1, smax_b + 1), dtype=np.float64
    )
    dp[0, 0, 0, 0] = 1.0
    for value in u:
        ivalue = int(value)
        nxt = dp.copy()  # 分给第三组（状态不变）
        if ivalue <= smax_a:
            nxt[1:, :, ivalue:, :] += dp[:-1, :, : smax_a + 1 - ivalue, :]
        if ivalue <= smax_b:
            nxt[:, 1:, :, ivalue:] += dp[:, :-1, :, : smax_b + 1 - ivalue]
        dp = nxt
    final = dp[n_a, n_b]
    stat = _kruskal_triple_stats(
        smax_a, smax_b, total_u, scale_a, scale_b, scale_c
    )
    total = float(final.sum())
    if total <= 0:
        return None
    return float(final[stat >= observed_stat].sum() / total)


def _kruskal_wallis_core(arrays: Sequence[Sequence[float]]) -> dict:
    """Kruskal-Wallis H 与双口径 p：主 ``p_value`` = 精确置换 p（Prism pValue），
    ``p_value_approx`` = 渐近卡方 p（Prism pValueApproximate）；不可算时全 None。
    """
    statistic = None
    p_approx = None
    warnings: list[str] = []
    try:
        result = stats.kruskal(*arrays)
        statistic = _finite_or_none(result.statistic)
        p_approx = _finite_or_none(result.pvalue)
    except Exception as exc:  # noqa: BLE001 - 与旧路径一致的失败降级
        warnings.append(
            f"Kruskal-Wallis 不可计算（{type(exc).__name__}: {exc}）"
        )
    p_exact = None
    if statistic is not None and p_approx is not None:
        try:
            p_exact = _kruskal_exact_p(arrays)
        except Exception:  # noqa: BLE001 - 精确路径失败退回渐近
            p_exact = None
    if statistic is None or p_approx is None:
        if not warnings:
            reason = _degenerate_reason(arrays) or "数值退化"
            warnings.append(f"{reason}，Kruskal-Wallis 的统计量与 p 值不可计算")
    method = (
        "exact" if p_exact is not None
        else ("asymptotic" if p_approx is not None else None)
    )
    p_value = p_exact if p_exact is not None else p_approx
    return {
        "statistic": statistic,
        "p_value": p_value,
        "p_value_exact": p_exact,
        "p_value_approx": p_approx,
        "p_method": method,
        "warnings": warnings,
    }


def _dunnett_pvalues_high_precision(
    statistic,
    treat_arrays: Sequence[Sequence[float]],
    control_array: Sequence[float],
    df: int,
    *,
    alternative: str = "two-sided",
) -> list[float]:
    """Dunnett p 值：与 scipy.stats.dunnett 同一 multivariate_t.cdf 实现，但把
    积分点数 maxpts 从默认 2000（QMC 误差 ~1e-4）提到 1e6（误差 ~1e-8）并固定
    随机种子，对齐 Prism 的精确积分值（b-1587；b-1582 实测差 ~1.2e-4）。
    """
    stats_arr = np.atleast_1d(np.asarray(statistic, dtype=float))
    if not stats_arr.size:
        return []
    if stats_arr.size == 1:
        t_value = abs(float(stats_arr[0]))
        if alternative == "two-sided":
            return [float(2.0 * stats.t.sf(t_value, df))]
        if alternative == "greater":
            return [float(stats.t.sf(float(stats_arr[0]), df))]
        return [float(stats.t.cdf(float(stats_arr[0]), df))]
    n_control = float(len(control_array))
    n_samples = np.array([len(values) for values in treat_arrays], dtype=float)
    ratios = n_control / n_samples + 1.0
    rho = 1.0 / np.sqrt(ratios[:, None] * ratios[None, :])
    np.fill_diagonal(rho, 1.0)
    dim = len(stats_arr)
    out: list[float] = []
    for value in stats_arr:
        mvt = stats.multivariate_t(shape=rho, df=df, seed=0)
        if alternative == "two-sided":
            bound = np.full(dim, abs(float(value)))
            cdf = float(
                mvt.cdf(bound, lower_limit=-bound, maxpts=_DUNNETT_MAXPTS)
            )
            out.append(1.0 - cdf)
        elif alternative == "greater":
            bound = np.full(dim, float(value))
            cdf = float(
                mvt.cdf(bound, lower_limit=-np.inf, maxpts=_DUNNETT_MAXPTS)
            )
            out.append(1.0 - cdf)
        else:
            bound = np.full(dim, float(value))
            cdf = float(
                mvt.cdf(np.inf, lower_limit=bound, maxpts=_DUNNETT_MAXPTS)
            )
            out.append(1.0 - cdf)
    return out


def _require_two(groups: Mapping[str, Sequence[float]], test: str) -> tuple[str, str]:
    names = list(groups)
    if len(names) != 2:
        raise AnalysisRequestInvalid(f"{test} 需要恰好两个组；实际 {len(names)} 个")
    return names[0], names[1]


def describe(groups: Mapping[str, Sequence[float]]) -> dict:
    """描述统计：每组的 n / 均值 / 标准差 / 标准误 / 中位数 / 极值。"""
    rows = []
    for name, values in groups.items():
        nums = _clean(values)
        n = len(nums)
        mean = float(np.mean(nums)) if n else float("nan")
        sd = float(np.std(nums, ddof=1)) if n > 1 else 0.0
        rows.append(
            {
                "group": name,
                "n": n,
                "mean": mean,
                "sd": sd,
                "sem": sd / (n ** 0.5) if n else 0.0,
                "median": float(np.median(nums)) if n else float("nan"),
                "min": float(np.min(nums)) if n else float("nan"),
                "max": float(np.max(nums)) if n else float("nan"),
            }
        )
    return {"groups": rows}


_OLD_T_TESTS = ("student", "welch", "paired")
_T_TEST_DESIGNS = ("unpaired", "paired")
_T_TEST_DISTRIBUTIONS = ("normal", "lognormal", "nonparametric")
_T_TEST_COMPAT = {
    "student": ("unpaired", "normal"),
    "welch": ("unpaired", "normal"),
    "paired": ("paired", "normal"),
    "lognormal_welch": ("unpaired", "lognormal"),
    "lognormal_t": ("unpaired", "lognormal"),
    "ratio_paired": ("paired", "lognormal"),
    "mannwhitney": ("unpaired", "nonparametric"),
    "kolmogorov_smirnov": ("unpaired", "nonparametric"),
    "wilcoxon": ("paired", "nonparametric"),
}
_T_TEST_RESOLVED = {
    ("unpaired", "normal"): "welch",
    ("paired", "normal"): "paired",
    ("unpaired", "lognormal"): "lognormal_welch",
    ("paired", "lognormal"): "ratio_paired",
    ("unpaired", "nonparametric"): "mannwhitney",
    ("paired", "nonparametric"): "wilcoxon",
}
_ALTERNATIVES = ("two-sided", "less", "greater")
_DIFFERENCE_ORDERS = ("first_minus_second", "second_minus_first")


def _parse_alternative(value, default: str = "two-sided") -> str:
    alternative = str(value if value is not None else default).strip().lower()
    if alternative not in _ALTERNATIVES:
        raise AnalysisRequestInvalid(
            f"未知 alternative：{value!r}（支持 two-sided / less / greater）"
        )
    return alternative


def _mean_ci(estimate, se, df, alpha: float, alternative: str):
    """均值 / 均值差的区间：双侧用 α/2，单侧用 α（另一侧开放 → None）。"""
    if (
        se is None
        or df is None
        or not math.isfinite(float(se))
        or float(se) < 0
        or not math.isfinite(float(df))
        or float(df) <= 0
    ):
        return None, None
    if alternative == "two-sided":
        crit = float(stats.t.ppf(1.0 - alpha / 2.0, df))
        half = crit * float(se)
        return float(estimate) - half, float(estimate) + half
    crit = float(stats.t.ppf(1.0 - alpha, df))
    if alternative == "greater":
        return float(estimate) - crit * float(se), None
    return None, float(estimate) + crit * float(se)


def _hedges_j(df: float) -> float | None:
    """Hedges (1981) 精确小样本校正 J = Γ(df/2)/(√(df/2)·Γ((df−1)/2))。"""
    if df is None or df <= 1:
        return None
    try:
        return math.exp(
            math.lgamma(df / 2.0)
            - 0.5 * math.log(df / 2.0)
            - math.lgamma((df - 1.0) / 2.0)
        )
    except (ValueError, OverflowError):
        return None


def _effect_sizes_unpaired(
    x: Sequence[float],
    y: Sequence[float],
    statistic,
    df_stat,
    control_name: str | None,
    control_sd: float | None,
    *,
    log_scale: bool,
) -> dict:
    nx, ny = len(x), len(y)
    mean_x, mean_y = float(np.mean(x)), float(np.mean(y))
    vx = float(np.var(x, ddof=1)) if nx > 1 else 0.0
    vy = float(np.var(y, ddof=1)) if ny > 1 else 0.0
    pooled = (
        math.sqrt(((nx - 1) * vx + (ny - 1) * vy) / (nx + ny - 2))
        if nx + ny > 2
        else None
    )
    d = (mean_x - mean_y) / pooled if pooled and pooled > 0 else None
    j = _hedges_j(nx + ny - 2)
    g = d * j if d is not None and j is not None else None
    glass = (
        (mean_x - mean_y) / control_sd
        if control_sd is not None and control_sd > 0
        else None
    )
    r2 = None
    if statistic is not None and df_stat and df_stat > 0:
        t2 = float(statistic) ** 2
        r2 = t2 / (t2 + float(df_stat))
    return {
        "cohens_d": None if d is None else float(d),
        "hedges_g": None if g is None else float(g),
        "glass_delta": None if glass is None else float(glass),
        "r_squared": r2,
        "eta_squared": r2,
        "scale": "log" if log_scale else "raw",
        "hedges_correction": "exact_j_gamma",
        "control": control_name,
        "approx": True,
        "note": (
            "Cohen d / Glass Δ / R² 用标准文献式（Cohen 1988）；"
            "Hedges g 用 Hedges 1981 精确 J；Prism 精确式与 Glass Δ 对照组规则未核，"
            "按经验近似（默认以第二组 SD 为对照，可用 control 指定）"
        ),
    }


def _effect_sizes_paired(
    diffs: Sequence[float], statistic, df_stat, *, log_scale: bool
) -> dict:
    n = len(diffs)
    mean = float(np.mean(diffs))
    sd = float(np.std(diffs, ddof=1)) if n > 1 else 0.0
    dz = mean / sd if sd > 0 else None
    j = _hedges_j(n - 1)
    g = dz * j if dz is not None and j is not None else None
    r2 = None
    if statistic is not None and df_stat and df_stat > 0:
        t2 = float(statistic) ** 2
        r2 = t2 / (t2 + float(df_stat))
    return {
        "cohens_d": None if dz is None else float(dz),
        "cohens_dz": None if dz is None else float(dz),
        "hedges_g": None if g is None else float(g),
        "glass_delta": None,
        "r_squared": r2,
        "eta_squared": r2,
        "scale": "log" if log_scale else "raw",
        "hedges_correction": "exact_j_gamma",
        "control": None,
        "approx": True,
        "note": (
            "配对检验效应量用 Cohen's d_z = 差值均值/差值 SD；Hedges g = d_z·J（Hedges 1981 精确 J）；"
            "Prism 配对效应量定义未核，按经验近似"
        ),
    }


def _normality_free_effect_sizes(*, log_scale: bool = False) -> dict:
    return {
        "cohens_d": None,
        "hedges_g": None,
        "glass_delta": None,
        "r_squared": None,
        "eta_squared": None,
        "scale": "log" if log_scale else "raw",
        "approx": True,
        "note": "非参数检验不报告标准化效应量（未核 Prism 口径）",
    }


def _residuals_payload(
    named_residuals: Sequence[tuple[str, Sequence[float]]],
    predicted: Sequence[float],
    scale: str,
) -> dict:
    groups_out: list[dict] = []
    pooled: list[float] = []
    for name, values in named_residuals:
        vals = [float(item) for item in values]
        groups_out.append({"group": name, "values": vals})
        pooled.extend(vals)
    return {
        "groups": groups_out,
        "predicted": [float(item) for item in predicted],
        "pooled": pooled,
        "scale": scale,
    }


def _mannwhitney_difference(
    x: Sequence[float], y: Sequence[float], alpha: float, alternative: str
) -> dict:
    nx, ny = len(x), len(y)
    diffs = np.subtract.outer(np.asarray(x, dtype=float), np.asarray(y, dtype=float)).ravel()
    m = nx * ny
    estimate = float(np.median(diffs)) if m else None
    lower = upper = None
    if m:
        if alternative == "two-sided":
            z = float(stats.norm.ppf(1.0 - alpha / 2.0))
            k = int(round(m / 2.0 - z * math.sqrt(m * (nx + ny + 1) / 12.0)))
            k = max(1, k)
            if k * 2 <= m:
                ordered = np.sort(diffs)
                lower = float(ordered[k - 1])
                upper = float(ordered[m - k])
        else:
            z = float(stats.norm.ppf(1.0 - alpha))
            k = int(round(m / 2.0 - z * math.sqrt(m * (nx + ny + 1) / 12.0)))
            k = max(1, k)
            ordered = np.sort(diffs)
            if k <= m:
                if alternative == "greater":
                    lower = float(ordered[k - 1])
                else:
                    upper = float(ordered[m - k])
    return {
        "estimate": estimate,
        "lower": lower,
        "upper": upper,
        "approx": True,
        "method": "Hodges-Lehmann + 次序统计量正态近似",
    }


def _median_difference_ci(
    diffs: Sequence[float], alpha: float, alternative: str
) -> dict:
    arr = np.sort(np.asarray(diffs, dtype=float))
    n = len(arr)
    estimate = float(np.median(arr)) if n else None
    lower = upper = None
    if n >= 2:
        if alternative == "two-sided":
            z = float(stats.norm.ppf(1.0 - alpha / 2.0))
            k = max(1, int(math.floor(n / 2.0 - z * math.sqrt(n) / 2.0)))
            lower = float(arr[k - 1])
            upper = float(arr[n - k])
        else:
            z = float(stats.norm.ppf(1.0 - alpha))
            k = max(1, int(math.floor(n / 2.0 - z * math.sqrt(n) / 2.0)))
            if alternative == "greater":
                lower = float(arr[k - 1])
            else:
                upper = float(arr[n - k])
    return {
        "estimate": estimate,
        "lower": lower,
        "upper": upper,
        "approx": True,
        "method": "中位数差 + 次序统计量正态近似",
    }


def t_test(
    groups: Mapping[str, Sequence[float]],
    test: str | None = None,
    *,
    design: str | None = None,
    distribution: str | None = None,
    alpha: float = 0.05,
    alternative: str | None = None,
    difference_order: str | None = None,
    ci: bool | None = None,
    effect_sizes: bool | None = None,
    aicc: bool | None = None,
    residuals: bool | None = None,
    residual_diagnostics=None,
    control: str | None = None,
) -> dict:
    """两样本 t 检验及扩展检验矩阵（b-1144 阶段二 2b）。

    旧口径（``student`` / ``welch`` / ``paired``，且不给任何新参数）返回与 b-1134
    之前逐字一致的字段；新参数（``design`` / ``distribution`` / ``alternative`` /
    ``difference_order`` / ``ci`` / ``effect_sizes`` / ``aicc`` / ``residuals`` /
    ``residual_diagnostics``）或新检验码（``lognormal_welch`` / ``lognormal_t`` /
    ``ratio_paired`` / ``mannwhitney`` / ``wilcoxon`` / ``kolmogorov_smirnov``）
    才走扩展路径并附加效应量 / AICc / 残差与诊断（全部经验近似标注）；差值 / CI
    仅在显式 ``ci=True`` 时返回（opt-in；``ci=False`` 或未传时不返回 ``difference``）。
    """
    new_explicit = any(
        value is not None
        for value in (
            design,
            distribution,
            alternative,
            difference_order,
            ci,
            effect_sizes,
            aicc,
            residuals,
            residual_diagnostics,
        )
    )
    if test is None:
        if design is None and distribution is None and not new_explicit:
            test = "student"
        else:
            d = str(design or "unpaired").strip().lower()
            dist = str(distribution or "normal").strip().lower()
            if d not in _T_TEST_DESIGNS:
                raise AnalysisRequestInvalid(
                    f"未知实验设计：{design!r}（支持 unpaired / paired）"
                )
            if dist not in _T_TEST_DISTRIBUTIONS:
                raise AnalysisRequestInvalid(
                    f"未知分布假设：{distribution!r}（支持 normal / lognormal / nonparametric）"
                )
            test = _T_TEST_RESOLVED[(d, dist)]
    else:
        test = str(test or "student").strip().lower()
    if test not in _T_TEST_COMPAT:
        if test in _OLD_T_TESTS:
            pass
        else:
            raise AnalysisRequestInvalid(f"未知 t 检验类型：{test}")
    resolved_design, resolved_dist = _T_TEST_COMPAT[test]
    if design is not None:
        design_value = str(design).strip().lower()
        if design_value not in _T_TEST_DESIGNS:
            raise AnalysisRequestInvalid(
                f"未知实验设计：{design!r}（支持 unpaired / paired）"
            )
        if design_value != resolved_design:
            raise AnalysisRequestInvalid(
                f"检验 {test!r} 对应实验设计 {resolved_design!r}，与 design={design!r} 不一致"
            )
    if distribution is not None:
        dist_value = str(distribution).strip().lower()
        if dist_value not in _T_TEST_DISTRIBUTIONS:
            raise AnalysisRequestInvalid(
                f"未知分布假设：{distribution!r}（支持 normal / lognormal / nonparametric）"
            )
        if dist_value != resolved_dist:
            raise AnalysisRequestInvalid(
                f"检验 {test!r} 对应分布假设 {resolved_dist!r}，与 distribution={distribution!r} 不一致"
            )

    first, second = _require_two(groups, "t 检验")
    a = _clean(groups[first])
    b = _clean(groups[second])

    # ── 旧路径：旧三检验且无任何新参数，字段与旧实现逐字一致 ──
    if test in _OLD_T_TESTS and not new_explicit:
        if test == "paired":
            if len(a) != len(b):
                raise AnalysisRequestInvalid("配对 t 检验要求两组样本数相同")
            result = stats.ttest_rel(a, b)
            df = len(a) - 1
        else:
            result = stats.ttest_ind(a, b, equal_var=(test == "student"))
            if test == "welch":
                df = float(result.df)
            else:
                df = len(a) + len(b) - 2
        statistic = _finite_or_none(result.statistic)
        if test == "paired" and statistic is not None:
            # b-1587：Prism 口径配对 t 取正（meanDiff = 第一组−第二组 仍带符号）
            statistic = abs(statistic)
        p_value = _finite_or_none(result.pvalue)
        data = {
            "test": test,
            "groups": [first, second],
            "n": [len(a), len(b)],
            "mean": [float(np.mean(a)), float(np.mean(b))],
            "sd": [float(np.std(a, ddof=1)), float(np.std(b, ddof=1))],
            "statistic": statistic,
            "p_value": p_value,
            "df": df,
        }
        if statistic is None or p_value is None:
            reason = _degenerate_reason([a, b]) or "数值退化"
            data["warnings"] = [f"{reason}，t 检验的统计量与 p 值不可计算"]
        return data

    # ── 扩展路径（b-1144 / b-1131 落点）──
    try:
        alpha_value = float(alpha)
    except (TypeError, ValueError):
        raise AnalysisRequestInvalid(f"alpha 必须是数字：{alpha!r}") from None
    if not (0.0 < alpha_value < 1.0):
        raise AnalysisRequestInvalid(f"alpha 必须在 0 与 1 之间：{alpha!r}")
    alt = _parse_alternative(alternative)
    order = str(
        difference_order if difference_order is not None else "first_minus_second"
    ).strip().lower()
    if order not in _DIFFERENCE_ORDERS:
        raise AnalysisRequestInvalid(
            f"未知 difference_order：{difference_order!r}"
            "（支持 first_minus_second / second_minus_first）"
        )
    effect_sizes_flag = bool(effect_sizes)
    aicc_flag = bool(aicc)
    residuals_flag = bool(residuals)
    # b-1146：扩展路径仅在显式 ci=True 时返回 difference / CI（ci=False 或未传时不返回）。
    ci_flag = bool(ci)
    diag_requested = _normalize_residual_diagnostics(residual_diagnostics)
    if len(a) < 2 or len(b) < 2:
        raise AnalysisRequestInvalid("t 检验每组至少需要 2 个样本")
    if test in ("paired", "ratio_paired", "wilcoxon") and len(a) != len(b):
        raise AnalysisRequestInvalid("配对 t 检验要求两组样本数相同")

    original_names = [first, second]
    original_arrays = [a, b]
    if order == "second_minus_first":
        x, y = b, a
    else:
        x, y = a, b
    warnings: list[str] = []

    # 残差诊断会用到的变量
    analysis_x: list[float] = list(x)
    analysis_y: list[float] = list(y)
    log_scale = resolved_dist == "lognormal"

    if resolved_dist == "lognormal":
        for name, values in ((first, a), (second, b)):
            if any(float(value) <= 0 for value in values):
                raise AnalysisRequestInvalid(
                    f"分布假设 lognormal 要求所有观测值 > 0；{name} 含非正值"
                )
        analysis_x = [math.log(float(value)) for value in x]
        analysis_y = [math.log(float(value)) for value in y]

    p_value = None
    statistic = None
    df: float | None = None
    data: dict = {
        "test": test,
        "groups": original_names,
        "n": [len(a), len(b)],
        "mean": [float(np.mean(a)), float(np.mean(b))],
        "sd": [float(np.std(a, ddof=1)), float(np.std(b, ddof=1))],
        "design": resolved_design,
        "distribution": resolved_dist,
        "alternative": alt,
        "difference_order": order,
        "alpha": alpha_value,
    }
    if resolved_dist == "lognormal":
        data["geometric_means"] = [
            {
                "group": name,
                "n": len(values),
                "geometric_mean": float(np.exp(np.mean(np.log(values)))),
            }
            for name, values in zip(original_names, original_arrays)
        ]

    def p_from_result(result) -> float | None:
        return _finite_or_none(result.pvalue)

    if test in ("student", "welch"):
        result = stats.ttest_ind(
            analysis_x, analysis_y, equal_var=(test == "student"), alternative=alt
        )
        statistic = _finite_or_none(result.statistic)
        p_value = p_from_result(result)
        nx, ny = len(analysis_x), len(analysis_y)
        vx = float(np.var(analysis_x, ddof=1))
        vy = float(np.var(analysis_y, ddof=1))
        if test == "student":
            df = float(nx + ny - 2)
            se = math.sqrt(((nx - 1) * vx + (ny - 1) * vy) / df * (1.0 / nx + 1.0 / ny))
        else:
            df = float(result.df) if hasattr(result, "df") else None
            se = math.sqrt(vx / nx + vy / ny)
        if ci_flag:
            diff = float(np.mean(analysis_x) - np.mean(analysis_y))
            low, high = _mean_ci(diff, se, df, alpha_value, alt)
            data["difference"] = {
                "scale": "raw",
                "estimate": diff,
                "lower": low,
                "upper": high,
                "se": float(se),
                "df": df,
                "approx": False,
            }
        control_name = None
        control_sd = None
        if effect_sizes_flag:
            sd_first = float(np.std(a, ddof=1))
            sd_second = float(np.std(b, ddof=1))
            if control is not None and str(control) in original_names:
                control_name = str(control)
                control_sd = sd_first if control_name == first else sd_second
            else:
                if control is not None:
                    raise AnalysisRequestInvalid(
                        f"效应量对照 {control!r} 不在分组里（{first!r} / {second!r}）"
                    )
                control_name = second
                control_sd = sd_second
            data["effect_sizes"] = _effect_sizes_unpaired(
                analysis_x,
                analysis_y,
                statistic,
                df,
                control_name,
                control_sd,
                log_scale=False,
            )
    elif test == "paired":
        diffs = [float(u) - float(v) for u, v in zip(analysis_x, analysis_y)]
        result = stats.ttest_rel(analysis_x, analysis_y, alternative=alt)
        statistic = _finite_or_none(result.statistic)
        if statistic is not None:
            # b-1587：Prism 口径 t 取正；差值/CI 仍按 difference_order（默认 A−B）
            statistic = abs(statistic)
        p_value = p_from_result(result)
        n_pairs = len(diffs)
        df = float(n_pairs - 1)
        se = float(np.std(diffs, ddof=1)) / math.sqrt(n_pairs)
        if ci_flag:
            diff = float(np.mean(diffs))
            low, high = _mean_ci(diff, se, df, alpha_value, alt)
            data["difference"] = {
                "scale": "diff",
                "estimate": diff,
                "lower": low,
                "upper": high,
                "se": se,
                "df": df,
                "approx": False,
            }
        if effect_sizes_flag:
            data["effect_sizes"] = _effect_sizes_paired(
                diffs, statistic, df, log_scale=False
            )
    elif test in ("lognormal_welch", "lognormal_t"):
        equal_var = test == "lognormal_t"
        result = stats.ttest_ind(
            analysis_x, analysis_y, equal_var=equal_var, alternative=alt
        )
        statistic = _finite_or_none(result.statistic)
        p_value = p_from_result(result)
        nx, ny = len(analysis_x), len(analysis_y)
        vx = float(np.var(analysis_x, ddof=1))
        vy = float(np.var(analysis_y, ddof=1))
        if equal_var:
            df = float(nx + ny - 2)
            se = math.sqrt(((nx - 1) * vx + (ny - 1) * vy) / df * (1.0 / nx + 1.0 / ny))
        else:
            df = float(result.df) if hasattr(result, "df") else None
            se = math.sqrt(vx / nx + vy / ny)
        if ci_flag:
            diff_log = float(np.mean(analysis_x) - np.mean(analysis_y))
            low_log, high_log = _mean_ci(diff_log, se, df, alpha_value, alt)
            data["difference"] = {
                "scale": "log",
                "estimate": diff_log,
                "lower": low_log,
                "upper": high_log,
                "se": float(se),
                "df": df,
                "ratio": float(math.exp(diff_log)),
                "ratio_lower": None if low_log is None else float(math.exp(low_log)),
                "ratio_upper": None if high_log is None else float(math.exp(high_log)),
                "approx": True,
                "note": "log 尺度均值差与反变换的几何均值比；Prism 报告字段未核（经验近似）",
            }
        if effect_sizes_flag:
            control_name = None
            control_sd = None
            if control is not None and str(control) in original_names:
                control_name = str(control)
                base = (
                    [math.log(float(value)) for value in a]
                    if control_name == first
                    else [math.log(float(value)) for value in b]
                )
                control_sd = float(np.std(base, ddof=1))
            elif control is not None:
                raise AnalysisRequestInvalid(
                    f"效应量对照 {control!r} 不在分组里（{first!r} / {second!r}）"
                )
            else:
                control_name = second
                control_sd = float(np.std(analysis_y, ddof=1))
            data["effect_sizes"] = _effect_sizes_unpaired(
                analysis_x,
                analysis_y,
                statistic,
                df,
                control_name,
                control_sd,
                log_scale=True,
            )
    elif test == "ratio_paired":
        diffs = [float(u) - float(v) for u, v in zip(analysis_x, analysis_y)]
        result = stats.ttest_rel(analysis_x, analysis_y, alternative=alt)
        statistic = _finite_or_none(result.statistic)
        p_value = p_from_result(result)
        n_pairs = len(diffs)
        df = float(n_pairs - 1)
        se = float(np.std(diffs, ddof=1)) / math.sqrt(n_pairs)
        if ci_flag:
            diff_log = float(np.mean(diffs))
            low_log, high_log = _mean_ci(diff_log, se, df, alpha_value, alt)
            data["geometric_mean_ratio"] = float(math.exp(diff_log))
            data["difference"] = {
                "scale": "log_ratio",
                "estimate": diff_log,
                "lower": low_log,
                "upper": high_log,
                "se": se,
                "df": df,
                "ratio": float(math.exp(diff_log)),
                "ratio_lower": None if low_log is None else float(math.exp(low_log)),
                "ratio_upper": None if high_log is None else float(math.exp(high_log)),
                "approx": True,
                "note": "配对差 d_i=ln(y1_i/y2_i) 的单样本 t；比值为几何均值比，Prism 字段未核（经验近似）",
            }
        if effect_sizes_flag:
            data["effect_sizes"] = _effect_sizes_paired(
                diffs, statistic, df, log_scale=True
            )
    elif test == "mannwhitney":
        result = stats.mannwhitneyu(analysis_x, analysis_y, alternative=alt)
        statistic = _finite_or_none(result.statistic)
        p_value = p_from_result(result)
        df = None
        if ci_flag:
            diff_payload = _mannwhitney_difference(
                analysis_x, analysis_y, alpha_value, alt
            )
            data["difference"] = {
                "scale": "median",
                **diff_payload,
            }
        if effect_sizes_flag:
            data["effect_sizes"] = _normality_free_effect_sizes()
    elif test == "wilcoxon":
        diffs = [float(u) - float(v) for u, v in zip(analysis_x, analysis_y)]
        try:
            result = stats.wilcoxon(diffs, alternative=alt)
            statistic = _finite_or_none(result.statistic)
            p_value = p_from_result(result)
        except ValueError as exc:
            statistic = None
            p_value = None
            warnings.append(f"Wilcoxon 配对符号秩检验不可计算：{exc}")
        df = None
        if ci_flag:
            data["difference"] = {
                "scale": "median_diff",
                **_median_difference_ci(diffs, alpha_value, alt),
            }
        if effect_sizes_flag:
            data["effect_sizes"] = _normality_free_effect_sizes()
    elif test == "kolmogorov_smirnov":
        result = stats.ks_2samp(analysis_x, analysis_y, alternative=alt)
        statistic = _finite_or_none(result.statistic)
        p_value = p_from_result(result)
        df = None
        if ci_flag:
            data["difference"] = {
                "scale": "median",
                "estimate": float(np.median(analysis_x) - np.median(analysis_y)),
                "lower": None,
                "upper": None,
                "approx": True,
                "method": "K-S 比较分布形状，不提供差值置信区间（经验近似）",
            }
        if effect_sizes_flag:
            data["effect_sizes"] = _normality_free_effect_sizes()
    else:  # pragma: no cover - 上方已校验
        raise AnalysisRequestInvalid(f"未知 t 检验类型：{test}")

    data["statistic"] = statistic
    data["p_value"] = p_value
    data["df"] = df
    if statistic is None or p_value is None:
        reason = _degenerate_reason([a, b]) or "数值退化"
        warnings.append(f"{reason}，{test} 的统计量与 p 值不可计算")

    # ── AICc（经验近似）──
    if aicc_flag:
        if test in ("student", "welch", "lognormal_welch", "lognormal_t"):
            sse = sum(
                (float(v) - float(np.mean(analysis_x))) ** 2 for v in analysis_x
            ) + sum((float(v) - float(np.mean(analysis_y))) ** 2 for v in analysis_y)
            n_obs = len(analysis_x) + len(analysis_y)
            k_params = 3
            payload = _aicc_payload(n_obs, sse, k_params)
            payload["model"] = "two_group_means_plus_sigma"
        elif test in ("paired", "ratio_paired"):
            diffs_used = [
                float(u) - float(v) for u, v in zip(analysis_x, analysis_y)
            ]
            sse = sum((d - float(np.mean(diffs_used))) ** 2 for d in diffs_used)
            n_obs = len(diffs_used)
            k_params = 2
            payload = _aicc_payload(n_obs, sse, k_params)
            payload["model"] = "paired_difference_mean_plus_sigma"
        else:
            payload = _aicc_payload(len(a) + len(b), 0.0, 2)
            payload["value"] = None
            payload["model"] = "nonparametric_not_compared"
            warnings.append("非参数检验不比较 AICc")
        data["aicc"] = payload

    # ── 残差数据与诊断 ──
    if residuals_flag or diag_requested:
        # b-1146：残差标签必须与最终组顺序一致（direction 反转时不再错位）。
        diff_label = (
            f"{second}-{first}"
            if order == "second_minus_first"
            else f"{first}-{second}"
        )
        if test in ("student", "welch", "lognormal_welch", "lognormal_t"):
            if resolved_dist == "lognormal":
                res_first = [math.log(float(v)) for v in a]
                res_second = [math.log(float(v)) for v in b]
            else:
                res_first = a
                res_second = b
            mean_first = float(np.mean(res_first))
            mean_second = float(np.mean(res_second))
            rx = [float(v) - mean_first for v in res_first]
            ry = [float(v) - mean_second for v in res_second]
            resid = _residuals_payload(
                [(first, rx), (second, ry)],
                [mean_first] * len(rx) + [mean_second] * len(ry),
                "log" if log_scale else "raw",
            )
        elif test in ("paired", "ratio_paired"):
            diffs_used = [float(u) - float(v) for u, v in zip(analysis_x, analysis_y)]
            center = float(np.mean(diffs_used))
            resid = _residuals_payload(
                [(diff_label, [d - center for d in diffs_used])],
                [center] * len(diffs_used),
                "log_ratio" if test == "ratio_paired" else "diff",
            )
        elif test == "wilcoxon":
            diffs_used = [float(u) - float(v) for u, v in zip(analysis_x, analysis_y)]
            center = float(np.median(diffs_used))
            resid = _residuals_payload(
                [(diff_label, [d - center for d in diffs_used])],
                [center] * len(diffs_used),
                "median_diff",
            )
        else:
            # Mann-Whitney / K-S：各组值 − 该组中位数（b-1124；按原始组名/顺序标注）
            med_first = float(np.median(a))
            med_second = float(np.median(b))
            rx = [float(v) - med_first for v in a]
            ry = [float(v) - med_second for v in b]
            resid = _residuals_payload(
                [(first, rx), (second, ry)],
                [med_first] * len(rx) + [med_second] * len(ry),
                "median",
            )
        if residuals_flag:
            data["residuals"] = resid
        if diag_requested:
            diag = _residual_diagnostics_payload(
                [item["group"] for item in resid["groups"]], [], resid, diag_requested
            )
            data["diagnostics"] = diag
            for item in diag.get("warnings") or []:
                warnings.append(str(item))

    if warnings:
        data["warnings"] = warnings
    return data


def rank_test(groups: Mapping[str, Sequence[float]], test: str = "mannwhitney") -> dict:
    """秩检验：``mannwhitney``（两组）/ ``kruskal``（两组以上）。"""
    test = str(test or "mannwhitney").lower()
    names = list(groups)
    arrays = [_clean(groups[name]) for name in names]
    summaries = [_mean_sd(values) for values in arrays]
    means = [item[0] for item in summaries]
    sds = [item[1] for item in summaries]
    if test == "mannwhitney":
        if len(names) != 2:
            raise AnalysisRequestInvalid("Mann-Whitney 需要恰好两个组")
        result = stats.mannwhitneyu(arrays[0], arrays[1], alternative="two-sided")
        return {
            "test": test,
            "groups": names,
            "n": [len(item) for item in arrays],
            "mean": means,
            "sd": sds,
            "statistic": float(result.statistic),
            "p_value": float(result.pvalue),
        }
    if test == "kruskal":
        if len(names) < 2:
            raise AnalysisRequestInvalid("Kruskal-Wallis 至少需要两个组")
        core = _kruskal_wallis_core(arrays)
        data = {
            "test": test,
            "groups": names,
            "n": [len(item) for item in arrays],
            "mean": means,
            "sd": sds,
            "statistic": core["statistic"],
            "p_value": core["p_value"],
            "p_value_exact": core["p_value_exact"],
            "p_value_approx": core["p_value_approx"],
            "p_method": core["p_method"],
            "df": len(names) - 1,
        }
        if core["warnings"]:
            data["warnings"] = core["warnings"]
        return data
    raise AnalysisRequestInvalid(f"未知秩检验类型：{test}")


def variance_homogeneity(
    groups: Mapping[str, Sequence[float]], test: str = "levene"
) -> dict:
    """方差齐性：``levene`` / ``bartlett`` / ``fligner``（至少两组）。"""
    test = str(test or "levene").lower()
    names = list(groups)
    if len(names) < 2:
        raise AnalysisRequestInvalid("方差齐性检验至少需要两个组")
    arrays = [_clean(groups[name]) for name in names]
    summaries = [_mean_sd(values) for values in arrays]
    if test == "levene":
        result = stats.levene(*arrays, center="median")
    elif test == "bartlett":
        result = stats.bartlett(*arrays)
    elif test == "fligner":
        result = stats.fligner(*arrays)
    else:
        raise AnalysisRequestInvalid(f"未知方差齐性检验类型：{test}")
    statistic = _finite_or_none(result.statistic)
    p_value = _finite_or_none(result.pvalue)
    data = {
        "test": test,
        "groups": names,
        "n": [len(item) for item in arrays],
        "mean": [item[0] for item in summaries],
        "sd": [item[1] for item in summaries],
        "statistic": statistic,
        "p_value": p_value,
    }
    if statistic is None or p_value is None:
        reason = _degenerate_reason(arrays) or "数值退化"
        data["warnings"] = [f"{reason}，{test} 的统计量与 p 值不可计算"]
    return data


def normality(
    groups: Mapping[str, Sequence[float]], test: str = "shapiro"
) -> dict:
    """正态性：``shapiro`` / ``normaltest`` / ``anderson``（逐组）。"""
    test = str(test or "shapiro").lower()
    if test not in ("shapiro", "normaltest", "anderson"):
        raise AnalysisRequestInvalid(f"未知正态性检验类型：{test}")
    rows = []
    warnings: list[str] = []
    for name, values in groups.items():
        nums = _clean(values)
        n = len(nums)
        entry: dict = {"group": name, "n": n, "test": test}
        if n < 3:
            entry.update({"statistic": None, "p_value": None})
            warnings.append(f"{name} 只有 {n} 个样本，未做正态性检验")
            rows.append(entry)
            continue
        if test == "shapiro":
            result = stats.shapiro(nums)
            entry.update(
                {"statistic": float(result.statistic), "p_value": float(result.pvalue)}
            )
        elif test == "normaltest":
            if n < 8:
                entry.update({"statistic": None, "p_value": None})
                warnings.append(f"{name} 只有 {n} 个样本，D'Agostino 检验需要至少 8 个")
            else:
                result = stats.normaltest(nums)
                statistic = _finite_or_none(result.statistic)
                p_value = _finite_or_none(result.pvalue)
                entry.update({"statistic": statistic, "p_value": p_value})
                if statistic is None or p_value is None:
                    reason = _degenerate_reason([nums]) or "数值退化"
                    warnings.append(
                        f"{name}：{reason}，D'Agostino 检验的统计量与 p 值不可计算"
                    )
        else:
            result = stats.anderson(nums, dist="norm")
            statistic = _finite_or_none(result.statistic)
            critical = list(zip(
                [float(item) for item in result.critical_values],
                [float(item) for item in result.significance_level],
            ))
            entry.update(
                {
                    "statistic": statistic,
                    "critical_values": critical,
                    "significant_at_5pct": bool(
                        statistic is not None
                        and statistic > result.critical_values[2]
                    ),
                }
            )
            entry["p_value"] = None
            if statistic is None:
                warnings.append(
                    f"{name} 的组内方差为 0（各重复值完全相同），"
                    "Anderson-Darling 统计量不可计算"
                )
        rows.append(entry)
    return {"test": test, "groups": rows, "warnings": warnings}


def _matrix_frame(matrix: pd.DataFrame, names: list[str]) -> pd.DataFrame:
    frame = matrix.copy()
    frame.index = [str(item) for item in frame.index]
    frame.columns = [str(item) for item in frame.columns]
    return frame.reindex(index=names, columns=names).astype(float)


def _pairs_from_matrix(
    frame: pd.DataFrame, names: list[str], alpha: float
) -> list[dict]:
    pairs = []
    for i, first in enumerate(names):
        for second in names[i + 1 :]:
            p_value = frame.loc[first, second]
            if pd.isna(p_value):
                continue
            pairs.append(
                {
                    "group1": first,
                    "group2": second,
                    "p_value": float(p_value),
                    "significant": bool(float(p_value) < alpha),
                }
            )
    return pairs


def _matrix_json(frame: pd.DataFrame, names: list[str]) -> list[list[float | None]]:
    out: list[list[float | None]] = []
    for first in names:
        row: list[float | None] = []
        for second in names:
            value = frame.loc[first, second]
            row.append(None if pd.isna(value) else float(value))
        out.append(row)
    return out


def _letters(frame: pd.DataFrame, names: list[str], alpha: float) -> dict[str, str]:
    series = sp.compact_letter_display(frame, alpha=alpha, names=names)
    return {str(name): str(value).strip() for name, value in series.items()}


def _excel_label(index: int) -> str:
    """0→A, 1→B, …, 25→Z, 26→AA（CLD 字母标识扩展）。"""
    label = ""
    number = int(index) + 1
    while number > 0:
        number, remainder = divmod(number - 1, 26)
        label = chr(65 + remainder) + label
    return label


def _bron_kerbosch_cliques(adjacency: dict[int, set[int]]) -> list[set[int]]:
    """无向图全部极大团（Bron–Kerbosch + 枢轴）。纯 Python，无第三方依赖。"""
    cliques: list[set[int]] = []

    def visit(current: set[int], candidates: set[int], excluded: set[int]) -> None:
        if not candidates and not excluded:
            cliques.append(set(current))
            return
        union = candidates | excluded
        pivot = None
        pivot_gain = -1
        for vertex in union:
            gain = len(candidates & adjacency.get(vertex, set()))
            if gain > pivot_gain:
                pivot, pivot_gain = vertex, gain
        remaining = set(candidates)
        if pivot is not None:
            remaining -= adjacency.get(pivot, set())
        for vertex in sorted(remaining):
            visit(
                current | {vertex},
                candidates & adjacency.get(vertex, set()),
                excluded & adjacency.get(vertex, set()),
            )
            candidates = candidates - {vertex}
            excluded = excluded | {vertex}

    visit(set(), set(adjacency), set())
    return cliques


def compact_letters_semantic(
    matrix,
    names: Sequence[str] | None = None,
    alpha: float = 0.05,
    *,
    means: Mapping[str, float] | Sequence[float] | None = None,
    priority: Sequence[str] | None = None,
    identifier: str = "upper",
) -> dict[str, str]:
    """CLD 自研语义排序纯函数（b-1149 新 opt-in 路径；旧 ``_letters`` 不动）。

    输入对称 P 矩阵（``pandas.DataFrame`` 或按组顺序的二维列表）+ 组名 + alpha；
    输出 ``{组名: 字母串}``。语义等价类与 Piepho insert-and-absorb 一致：

    - 每组至少 1 个字母；
    - 两组共享字母 ⇔ 它们的 P ≥ alpha（非显著）；
    - 字母对应非显著极大团；多个字母按团排序先后拼接。

    排序口径（经验近似，official 字母分配/排序算法未公开）：非显著极大团按其成员
    在「均值降序（``means``）或显式 ``priority``，缺省为输入组顺序」中的名次元组升序
    排列，依次命名 A/B/C…（``identifier`` 可选 upper/lower/numbers）。提供均值/优先级
    时结果不随输入组顺序漂移；只给 P 矩阵时按输入顺序稳定排序。

    该函数不依赖 scikit-posthocs 的字母输出，仅用同义的极大团语义做自研命名。
    """
    resolved_names: list[str]
    getter = None
    has_frame = hasattr(matrix, "loc") and hasattr(matrix, "index")
    if has_frame:
        resolved_names = (
            [str(item) for item in names]
            if names is not None
            else [str(item) for item in list(matrix.index)]
        )

        def getter(row: str, column: str):
            try:
                return matrix.loc[row, column]
            except Exception:
                return None
    else:
        if names is None:
            raise AnalysisRequestInvalid("数组形式输入 P 矩阵需要 names")
        resolved_names = [str(item) for item in names]
        rows_data = list(matrix)

        def getter(row: str, column: str):
            i = resolved_names.index(row)
            j = resolved_names.index(column)
            try:
                return rows_data[i][j]
            except (IndexError, TypeError):
                return None

    k = len(resolved_names)
    if k == 0:
        return {}
    resolved_alpha = float(alpha)
    adjacency: dict[int, set[int]] = {index: set() for index in range(k)}
    for i in range(k):
        for j in range(i + 1, k):
            raw = getter(resolved_names[i], resolved_names[j])
            try:
                value = float(raw)
            except (TypeError, ValueError):
                continue
            if value != value:  # NaN 不视为非显著
                continue
            if value >= resolved_alpha:
                adjacency[i].add(j)
                adjacency[j].add(i)
    cliques = _bron_kerbosch_cliques(adjacency)
    if not cliques:
        return {name: "" for name in resolved_names}

    order: list[int] = []
    if priority is not None:
        priority_index = {str(name): pos for pos, name in enumerate(priority)}
        order = sorted(
            range(k),
            key=lambda idx: (
                0 if resolved_names[idx] in priority_index else 1,
                priority_index.get(resolved_names[idx], idx),
                idx,
            ),
        )
    elif means is not None:
        mean_values: dict[str, float] = {}
        if isinstance(means, Mapping):
            mean_values = {
                str(name): float(value)
                for name, value in means.items()
                if value is not None
            }
        else:
            for idx, value in enumerate(list(means)):
                if idx < k and value is not None:
                    mean_values[resolved_names[idx]] = float(value)
        order = sorted(
            range(k),
            key=lambda idx: (
                0 if resolved_names[idx] in mean_values else 1,
                -mean_values.get(resolved_names[idx], 0.0),
                idx,
            ),
        )
    else:
        order = list(range(k))
    rank = {idx: pos for pos, idx in enumerate(order)}
    ordered_cliques = sorted(
        cliques,
        key=lambda clique: tuple(sorted(rank[idx] for idx in clique)),
    )
    resolved_identifier = str(identifier or "upper").strip().lower()
    letters: dict[str, list[str]] = {name: [] for name in resolved_names}
    for position, clique in enumerate(ordered_cliques):
        if resolved_identifier == "numbers":
            label = str(position + 1)
        elif resolved_identifier == "lower":
            label = _excel_label(position).lower()
        else:
            label = _excel_label(position)
        for idx in sorted(clique):
            letters[resolved_names[idx]].append(label)
    return {name: "".join(letters[name]) for name in resolved_names}


_OLD_MC_TESTS = ("tukey", "dunn", "games_howell", "dunnett")
_ALL_MC_TESTS = (
    "tukey",
    "dunn",
    "games_howell",
    "dunnett",
    "bonferroni",
    "sidak",
    "holm_sidak",
    "newman_keuls",
    "dunnett_t3",
    "tamhane_t2",
    "lsd",
    "welch_t",
)
_FDR_METHODS = {"bh": "fdr_bh", "by": "fdr_by", "tsbky": "fdr_tsbky"}


def _as_bool(value, default: bool = False) -> bool:
    """checkbox / JSON / CLI 字符串布尔。"""
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip().lower() not in ("false", "0", "no", "off", "")
    return bool(value)


def _parse_mc_pairs(spec, names: Sequence[str]) -> list[tuple[str, str]]:
    """解析「预选配对」文本/列表：每项 ``A-B`` 或 ``A vs B``，分隔符换行/逗号/分号。

    最多 40 对；组名必须在分组里且两两不同（b-1134）。
    """
    if isinstance(spec, (list, tuple)):
        entries = [str(item).strip() for item in spec if str(item).strip()]
    else:
        text = str(spec or "").strip()
        entries = [
            part.strip()
            for part in re.split(r"[\n,，;；]+", text)
            if part.strip()
        ]
    if not entries:
        raise AnalysisRequestInvalid(
            "预选配对不能为空：每项写 A-B 或 A vs B，多项用换行 / 逗号 / 分号分隔"
        )
    if len(entries) > 40:
        raise AnalysisRequestInvalid(
            f"预选配对最多 40 对；实际 {len(entries)} 对"
        )
    known = set(names)
    pairs: list[tuple[str, str]] = []
    for entry in entries:
        left = right = None
        match = re.match(r"^\s*(.+?)\s+(?:vs\.?|VS\.?|versus)\s+(.+?)\s*$", entry)
        if match:
            left, right = match.group(1).strip(), match.group(2).strip()
        else:
            for sep in (" — ", " – ", " - ", "-", ":", "：", "→"):
                if sep in entry:
                    left, right = entry.split(sep, 1)
                    left, right = left.strip(), right.strip()
                    break
        if not left or not right:
            raise AnalysisRequestInvalid(
                f"预选配对格式不对：{entry!r}（应为 A-B 或 A vs B）"
            )
        if left not in known:
            raise AnalysisRequestInvalid(f"预选配对 {entry!r} 的组 {left!r} 不在分组里")
        if right not in known:
            raise AnalysisRequestInvalid(f"预选配对 {entry!r} 的组 {right!r} 不在分组里")
        if left == right:
            raise AnalysisRequestInvalid(f"预选配对 {entry!r} 不能是同一组")
        pairs.append((left, right))
    return pairs


def _family_pair_defs(
    names: Sequence[str],
    question: str,
    spec,
    control: str | None,
) -> tuple[list[tuple[str, str]], str | None]:
    k = len(names)
    if question == "pairs":
        return _parse_mc_pairs(spec, names), None
    if question == "control":
        reference = str(control or names[0]).strip()
        if reference not in names:
            raise AnalysisRequestInvalid(f"对照 {reference!r} 不在分组里")
        ordered = [
            (names[i], names[j])
            for i in range(k)
            for j in range(i + 1, k)
            if reference in (names[i], names[j])
        ]
        return ordered, reference
    ordered_all = [
        (names[i], names[j]) for i in range(k) for j in range(i + 1, k)
    ]
    return ordered_all, None


def _linear_trend_test(
    names: Sequence[str],
    arrays: Sequence[Sequence[float]],
    alpha: float,
    mc_alpha: float | None = None,
) -> dict:
    """线性趋势检验：组均值对列序（0..k-1）的加权线性回归 F（df=1, N-k）。"""
    from scipy.stats import f as f_dist

    k = len(names)
    n = np.array([len(item) for item in arrays], dtype=float)
    means = np.array([float(np.mean(item)) for item in arrays], dtype=float)
    total = float(n.sum())
    df_within = int(total - k)
    idx = np.arange(k, dtype=float)
    xbar = float((n * idx).sum() / total)
    ybar = float((n * means).sum() / total)
    sxx = float((n * (idx - xbar) ** 2).sum())
    sxy = float((n * (idx - xbar) * (means - ybar)).sum())
    ss_within = float(
        sum(
            float(((np.asarray(item, dtype=float) - float(np.mean(item))) ** 2).sum())
            for item in arrays
        )
    )
    warnings: list[str] = []
    slope = sxy / sxx if sxx > 0 else None
    ss_trend = (sxy * sxy / sxx) if sxx > 0 else None
    mse = ss_within / df_within if df_within > 0 else None
    if slope is None or mse is None or mse <= 0:
        statistic = None
        p_value = None
        warnings.append("组均值无趋势或组内方差为 0，线性趋势检验不可计算")
    else:
        statistic = float(ss_trend / mse)
        p_value = _finite_or_none(f_dist.sf(statistic, 1, df_within))
        if p_value is None:
            warnings.append("线性趋势检验的 p 值不可计算")
    effective_alpha = float(mc_alpha) if mc_alpha is not None else float(alpha)
    data: dict = {
        "test": "linear_trend",
        "approach": "hypothesis",
        "alpha": float(alpha),
        "mc_alpha": effective_alpha,
        "groups": list(names),
        "summary": _group_summary(names, arrays),
        "statistic": statistic,
        "p_value": p_value,
        "df_between": 1,
        "df_within": df_within,
        "slope": None if slope is None else float(slope),
        "pairs": [],
    }
    if warnings:
        data["warnings"] = warnings
    return data


def _pairs_from_matrix_extended(
    frame: pd.DataFrame,
    names: list[str],
    pair_defs: Sequence[tuple[str, str]],
    values: Sequence[dict],
    alpha: float,
) -> list[dict]:
    rows: list[dict] = []
    for (first, second), info in zip(pair_defs, values):
        p_value = frame.loc[first, second]
        if pd.isna(p_value):
            continue
        rows.append(
            {
                "group1": first,
                "group2": second,
                "p_value": float(p_value),
                "significant": bool(float(p_value) < alpha),
                **info,
            }
        )
    return rows


def multiple_comparison(
    groups: Mapping[str, Sequence[float]],
    test: str = "tukey",
    alpha: float = 0.05,
    control: str | None = None,
    *,
    question: str | None = None,
    approach: str = "hypothesis",
    fdr_method: str = "bh",
    fdr_q: float = 5.0,
    swap_direction: bool = False,
    adjusted_p: bool = True,
    mc_alpha: float | None = None,
    mc_pairs=None,
    equal_var: bool = True,
    distribution: str = "normal",
    cld_sort: str | None = None,
) -> dict:
    """多重比较：``tukey`` / ``dunn`` / ``games_howell`` / ``dunnett`` 及 b-1134 扩展。

    旧调用（只给 ``test`` / ``alpha`` / ``control``，且 test 在四个旧检验里）返回
    与改前逐字一致的形状；新目标（pairs / trend）、路线（fdr / none）、新检验
    （bonferroni / sidak / holm_sidak / newman_keuls / dunnett_t3 / tamhane_t2）
    与选项（mc_swap_direction / mc_adjusted_p / mc_alpha）才附加新字段。
    """
    test = str(test or "tukey").lower()
    approach = str(approach or "hypothesis").strip().lower()
    fdr_method = str(fdr_method or "bh").strip().lower()
    swap_direction = _as_bool(swap_direction, False)
    adjusted_p = _as_bool(adjusted_p, True)
    distribution = str(distribution or "normal").strip().lower()
    if approach not in ("hypothesis", "fdr", "none"):
        raise AnalysisRequestInvalid(
            f"未知多重比较路线：{approach}（支持 hypothesis / fdr / none）"
        )
    raw_cld_sort = str(cld_sort or "").strip().lower()
    if raw_cld_sort in ("", "legacy"):
        semantic_cld = False
    elif raw_cld_sort == "semantic":
        semantic_cld = True
    else:
        raise AnalysisRequestInvalid(
            f"未知 CLD 排序：{cld_sort!r}（支持 legacy / semantic）"
        )
    if fdr_method not in _FDR_METHODS:
        raise AnalysisRequestInvalid(
            f"未知 FDR 算法：{fdr_method}（支持 bh / by / tsbky）"
        )
    try:
        fdr_q_value = float(5.0 if fdr_q is None else fdr_q)
    except (TypeError, ValueError):
        raise AnalysisRequestInvalid(f"FDR 的 Q% 必须是数字：{fdr_q!r}") from None
    if not (0.0 < fdr_q_value <= 100.0):
        raise AnalysisRequestInvalid(f"FDR 的 Q% 必须在 0–100 之间：{fdr_q!r}")
    q_threshold = fdr_q_value / 100.0
    if mc_alpha is not None:
        try:
            effective_alpha = float(mc_alpha)
        except (TypeError, ValueError):
            raise AnalysisRequestInvalid(f"mc_alpha 必须是数字：{mc_alpha!r}") from None
        if not (0.0 < effective_alpha < 1.0):
            raise AnalysisRequestInvalid(f"mc_alpha 必须在 0–1 之间：{mc_alpha!r}")
    else:
        effective_alpha = float(alpha)

    old_extended = (
        question is not None
        or approach != "hypothesis"
        or fdr_method != "bh"
        or abs(fdr_q_value - 5.0) > 1e-12
        or swap_direction
        or not adjusted_p
        or (mc_alpha is not None and abs(effective_alpha - float(alpha)) > 1e-12)
        or bool(mc_pairs)
        or test not in _OLD_MC_TESTS
    )

    names = list(groups)
    if len(names) < 2:
        raise AnalysisRequestInvalid("多重比较至少需要两个组")
    arrays = [_clean(groups[name]) for name in names]
    long_values = [value for item in arrays for value in item]
    long_labels = [name for name, item in zip(names, arrays) for _ in item]
    frame = pd.DataFrame({"value": long_values, "group": long_labels})
    letters: dict[str, str] | None = None

    def choose_letters(
        frame_in: pd.DataFrame,
        alpha_value: float,
        mean_map: Mapping[str, float] | None = None,
    ) -> dict[str, str]:
        if semantic_cld:
            resolved = (
                mean_map
                if mean_map is not None
                else {
                    name: float(np.mean(values))
                    for name, values in zip(names, arrays)
                }
            )
            return compact_letters_semantic(
                frame_in,
                names,
                alpha_value,
                means=resolved,
                identifier="upper",
            )
        return _letters(frame_in, names, alpha_value)

    if not old_extended:
        # ── 旧路径逐字保留（b-1112/b-1114 契约）──
        if test == "tukey":
            result = pairwise_tukeyhsd(long_values, long_labels, alpha=alpha)
            table = result.summary().data
            frame_out = pd.DataFrame(np.nan, index=names, columns=names, dtype=float)
            for index, name in enumerate(names):
                frame_out.iloc[index, index] = 1.0
            for row in table[1:]:
                first, second, diff, p_adj, lower, upper, reject = row
                first, second = str(first), str(second)
                p_value = float(p_adj)
                frame_out.loc[first, second] = p_value
                frame_out.loc[second, first] = p_value
            letters = choose_letters(frame_out, alpha)
        elif test == "dunn":
            # b-1587：Prism 的 Dunn pValueAdjusted 是 Bonferroni 型（原始 p × 比较数），
            # 不是 Holm 逐步下降（b-1582 Prism 实测 A-C 0.608665 / B-C 0.799953）。
            raw_frame = _matrix_frame(
                sp.posthoc_dunn(
                    frame, val_col="value", group_col="group", p_adjust=None
                ),
                names,
            )
            pair_count = len(names) * (len(names) - 1) // 2
            frame_out = raw_frame.copy()
            for pos, first in enumerate(names):
                for second in names[pos + 1:]:
                    p_adj = min(
                        1.0, float(raw_frame.loc[first, second]) * pair_count
                    )
                    frame_out.loc[first, second] = p_adj
                    frame_out.loc[second, first] = p_adj
            letters = choose_letters(frame_out, alpha)
        elif test == "games_howell":
            frame_out = _matrix_frame(
                sp.posthoc_games_howell(frame, val_col="value", group_col="group"),
                names,
            )
            letters = choose_letters(frame_out, alpha)
        elif test == "dunnett":
            reference = str(control or names[0])
            if reference not in names:
                raise AnalysisRequestInvalid(f"对照 {reference!r} 不在分组里")
            ref_idx = names.index(reference)
            treat_names = [name for name in names if name != reference]
            res = stats.dunnett(
                *[arrays[names.index(name)] for name in treat_names],
                control=arrays[ref_idx],
                rng=0,
            )
            pvals = _dunnett_pvalues_high_precision(
                res.statistic,
                [arrays[names.index(name)] for name in treat_names],
                arrays[ref_idx],
                len(arrays[ref_idx])
                + sum(len(arrays[names.index(name)]) for name in treat_names)
                - len(treat_names)
                - 1,
            )
            frame_out = pd.DataFrame(
                np.nan, index=names, columns=names, dtype=float
            )
            for pos, name in enumerate(names):
                frame_out.iloc[pos, pos] = 1.0
            for treat, p_val in zip(treat_names, pvals):
                frame_out.loc[reference, treat] = p_val
                frame_out.loc[treat, reference] = p_val
        else:
            raise AnalysisRequestInvalid(f"未知多重比较类型：{test}")
        pairs = _pairs_from_matrix(frame_out, names, alpha)
        summary = [
            {
                "group": name,
                "n": len(values),
                "mean": float(np.mean(values)),
                "sd": float(np.std(values, ddof=1)) if len(values) > 1 else 0.0,
            }
            for name, values in zip(names, arrays)
        ]
        data: dict = {
            "test": test,
            "alpha": alpha,
            "groups": names,
            "summary": summary,
            "matrix": _matrix_json(frame_out, names),
            "pairs": pairs,
        }
        if test == "dunnett":
            data["control"] = str(control or names[0])
        if letters is not None:
            data["letters"] = letters
        return data

    # ── b-1134 扩展路径 ──
    k = len(names)
    if any(len(item) < 2 for item in arrays):
        raise AnalysisRequestInvalid("多重比较扩展检验要求每组至少 2 个样本")
    n = [len(item) for item in arrays]
    means = [float(np.mean(item)) for item in arrays]
    variances = [float(np.var(item, ddof=1)) for item in arrays]
    total = sum(n)
    df_within = total - k
    mse = (
        sum((n[i] - 1.0) * variances[i] for i in range(k)) / df_within
        if df_within > 0
        else float("nan")
    )

    target = str(question or ("control" if test == "dunnett" else "all")).lower()
    if target not in ("all", "control", "pairs", "trend"):
        raise AnalysisRequestInvalid(
            f"未知多重比较目标：{target}（支持 all / control / pairs / trend）"
        )
    if target == "trend":
        return _linear_trend_test(names, arrays, alpha, mc_alpha)

    pair_defs, reference = _family_pair_defs(names, target, mc_pairs, control)
    if not pair_defs:
        raise AnalysisRequestInvalid("多重比较没有可执行的配对")
    family_size = len(pair_defs)
    index_of = {name: idx for idx, name in enumerate(names)}

    def lsd_pair(first: str, second: str):
        i, j = index_of[first], index_of[second]
        se = math.sqrt(mse * (1.0 / n[i] + 1.0 / n[j])) if mse > 0 else 0.0
        if se <= 0 or not math.isfinite(se):
            return None, None, None
        t_value = (means[i] - means[j]) / se
        return t_value, float(2.0 * stats.t.sf(abs(t_value), df_within)), se

    def welch_pair(first: str, second: str):
        i, j = index_of[first], index_of[second]
        vi, vj = variances[i] / n[i], variances[j] / n[j]
        sum_v = vi + vj
        if sum_v <= 0:
            return None, None, None, None
        se = math.sqrt(sum_v)
        df = (sum_v * sum_v) / (
            (vi * vi) / (n[i] - 1.0) + (vj * vj) / (n[j] - 1.0)
        )
        t_value = (means[i] - means[j]) / se
        return t_value, float(2.0 * stats.t.sf(abs(t_value), df)), se, float(df)

    summary = [
        {
            "group": name,
            "n": n[idx],
            "mean": means[idx],
            "sd": math.sqrt(variances[idx]),
        }
        for idx, name in enumerate(names)
    ]
    warnings: list[str] = []

    # 各检验的原始 p 与校正 p、CI
    lsd_cache = {pair: lsd_pair(*pair) for pair in pair_defs}
    welch_cache = {pair: welch_pair(*pair) for pair in pair_defs}
    dunn_raw_frame = None
    if distribution == "nonparametric" or test == "dunn":
        raw_matrix = _matrix_frame(
            sp.posthoc_dunn(
                frame, val_col="value", group_col="group", p_adjust=None
            ),
            names,
        )
        dunn_raw_frame = raw_matrix
    dunnett_p: dict[tuple[str, str], float] = {}
    dunnett_ci: dict[tuple[str, str], tuple[float | None, float | None]] = {}
    if target == "control" and test in ("dunnett", "dunnett_t3", "tamhane_t2"):
        reference_name = reference or names[0]
        treat_names = [name for name in names if name != reference_name]
        if test == "dunnett":
            ref_idx = index_of[reference_name]
            res = stats.dunnett(
                *[groups[name] for name in treat_names],
                control=arrays[ref_idx],
                rng=0,
            )
            ci = res.confidence_interval(confidence_level=1.0 - effective_alpha)
            # b-1587：p 值用同一 multivariate_t.cdf 的高精度积分（maxpts=1e6），
            # 对齐 Prism 精确值；CI 仍沿用 scipy.confidence_interval。
            pvals = _dunnett_pvalues_high_precision(
                res.statistic,
                [groups[name] for name in treat_names],
                arrays[ref_idx],
                total - k,
            )
            for pos, treat in enumerate(treat_names):
                p_val = float(pvals[pos])
                low, high = float(ci.low[pos]), float(ci.high[pos])
                pair = (treat, reference_name)
                dunnett_p[pair] = p_val
                dunnett_p[(reference_name, treat)] = p_val
                # scipy 的 CI 是 treat − control；按 pair 方向映射
                dunnett_ci[(treat, reference_name)] = (low, high)
                dunnett_ci[(reference_name, treat)] = (-high, -low)

    # FDR 所需的全家族原始 p
    def base_raw(pair: tuple[str, str]) -> float | None:
        if dunn_raw_frame is not None:
            value = dunn_raw_frame.loc[pair[0], pair[1]]
            return None if pd.isna(value) else float(value)
        if equal_var:
            return lsd_cache[pair][1]
        return welch_cache[pair][1]

    family_raw_values = [base_raw(pair) for pair in pair_defs]
    fdr_adjusted: list[float | None] = list(family_raw_values)
    if approach == "fdr":
        if all(value is not None for value in family_raw_values):
            from statsmodels.stats.multitest import multipletests

            _, corrected, _, _ = multipletests(
                np.asarray(family_raw_values, dtype=float),
                method=_FDR_METHODS[fdr_method],
            )
            fdr_adjusted = [float(item) for item in corrected]
        else:
            warnings.append("存在不可计算的原始 p，FDR 校正不可计算")
            fdr_adjusted = [None for _ in family_raw_values]

    # Holm-Sidak 需要家族全部原始 p
    holm_sidak_adjusted: list[float | None] = [None] * family_size
    if approach == "hypothesis" and test == "holm_sidak":
        if all(value is not None for value in family_raw_values):
            from statsmodels.stats.multitest import multipletests

            _, corrected, _, _ = multipletests(
                np.asarray(family_raw_values, dtype=float), method="holm-sidak"
            )
            holm_sidak_adjusted = [float(item) for item in corrected]
        else:
            warnings.append("存在不可计算的原始 p，Holm-Sidak 校正不可计算")

    sorted_means_desc = sorted(range(k), key=lambda idx: (-means[idx], idx))
    rank_desc = {name: pos for pos, idx in enumerate(sorted_means_desc) for name in [names[idx]]}

    pair_rows: list[dict] = []
    actual_test = test
    if approach == "none":
        if distribution == "nonparametric":
            actual_test = "dunn"
        else:
            actual_test = "lsd" if equal_var else "welch_t"
    elif approach == "fdr":
        actual_test = "fdr"

    for pos, pair in enumerate(pair_defs):
        first, second = pair
        i, j = index_of[first], index_of[second]
        diff = means[i] - means[j]
        lsd_t, lsd_p, lsd_se = lsd_cache[pair]
        welch_t, welch_p, welch_se, welch_df = welch_cache[pair]
        raw_p: float | None = None
        adj_p: float | None = None
        q_value: float | None = None
        discovery: bool | None = None
        ci_low: float | None = None
        ci_high: float | None = None
        pair_test = actual_test

        if approach == "none":
            if distribution == "nonparametric":
                raw_p = base_raw(pair)
                p_value = raw_p
                adj_p = raw_p
            elif equal_var:
                raw_p = lsd_p
                p_value = raw_p
                adj_p = raw_p
                if lsd_t is not None and lsd_se is not None:
                    tcrit = float(stats.t.ppf(1.0 - effective_alpha / 2.0, df_within))
                    ci_low, ci_high = diff - tcrit * lsd_se, diff + tcrit * lsd_se
            else:
                raw_p = welch_p
                p_value = raw_p
                adj_p = raw_p
                if welch_t is not None and welch_se is not None and welch_df:
                    tcrit = float(stats.t.ppf(1.0 - effective_alpha / 2.0, welch_df))
                    ci_low, ci_high = diff - tcrit * welch_se, diff + tcrit * welch_se
        elif approach == "fdr":
            raw_p = base_raw(pair)
            q_value = fdr_adjusted[pos]
            adj_p = None
            p_value = q_value
            discovery = None if q_value is None else bool(q_value <= q_threshold)
        elif test in ("tukey", "bonferroni", "sidak", "holm_sidak", "newman_keuls", "lsd"):
            raw_p = lsd_p
            adj_p = None
            if test == "lsd":
                adj_p = lsd_p
                if lsd_t is not None and lsd_se is not None:
                    tcrit = float(stats.t.ppf(1.0 - effective_alpha / 2.0, df_within))
                    ci_low, ci_high = diff - tcrit * lsd_se, diff + tcrit * lsd_se
            elif test == "tukey":
                if lsd_se is not None and lsd_se > 0:
                    q_stat = abs(diff) / (lsd_se / math.sqrt(2.0))
                    adj_p = _finite_or_none(
                        stats.studentized_range.sf(q_stat, k, df_within)
                    )
                    qcrit = float(
                        stats.studentized_range.ppf(1.0 - effective_alpha, k, df_within)
                    )
                    half = qcrit * lsd_se / math.sqrt(2.0)
                    ci_low, ci_high = diff - half, diff + half
                else:
                    warnings.append(f"配对 {first}-{second} 标准误为 0，p 值不可计算")
            elif test == "bonferroni":
                if lsd_p is not None:
                    adj_p = min(1.0, float(lsd_p) * family_size)
                if lsd_se is not None:
                    tcrit = float(
                        stats.t.ppf(
                            1.0 - effective_alpha / (2.0 * family_size), df_within
                        )
                    )
                    half = tcrit * lsd_se
                    ci_low, ci_high = diff - half, diff + half
            elif test == "sidak":
                if lsd_p is not None:
                    adj_p = float(1.0 - (1.0 - float(lsd_p)) ** family_size)
                if lsd_se is not None:
                    alpha_s = 1.0 - (1.0 - effective_alpha) ** (1.0 / family_size)
                    tcrit = float(stats.t.ppf(1.0 - alpha_s / 2.0, df_within))
                    half = tcrit * lsd_se
                    ci_low, ci_high = diff - half, diff + half
            elif test == "holm_sidak":
                adj_p = holm_sidak_adjusted[pos]
            elif test == "newman_keuls":
                if lsd_se is not None and lsd_se > 0:
                    span = abs(rank_desc[first] - rank_desc[second]) + 1
                    q_stat = abs(diff) / (lsd_se / math.sqrt(2.0))
                    adj_p = _finite_or_none(
                        stats.studentized_range.sf(q_stat, span, df_within)
                    )
                else:
                    warnings.append(f"配对 {first}-{second} 标准误为 0，p 值不可计算")
            p_value = adj_p if (adjusted_p and adj_p is not None) else raw_p
        elif test in ("games_howell", "dunnett_t3", "tamhane_t2", "welch_t"):
            raw_p = welch_p
            adj_p = None
            if test == "welch_t":
                adj_p = welch_p
                if welch_t is not None and welch_se is not None and welch_df:
                    tcrit = float(stats.t.ppf(1.0 - effective_alpha / 2.0, welch_df))
                    ci_low, ci_high = diff - tcrit * welch_se, diff + tcrit * welch_se
            elif test == "games_howell":
                if welch_se is not None and welch_se > 0 and welch_df:
                    q_stat = abs(diff) / (welch_se / math.sqrt(2.0))
                    adj_p = _finite_or_none(
                        stats.studentized_range.sf(q_stat, k, welch_df)
                    )
                    qcrit = float(
                        stats.studentized_range.ppf(1.0 - effective_alpha, k, welch_df)
                    )
                    half = qcrit * welch_se / math.sqrt(2.0)
                    ci_low, ci_high = diff - half, diff + half
                else:
                    warnings.append(f"配对 {first}-{second} 标准误为 0，p 值不可计算")
            else:
                use_df = welch_df
                if test == "dunnett_t3" and welch_df:
                    use_df = float(np.round(welch_df))
                if welch_t is not None and welch_se is not None and use_df:
                    p_t = float(2.0 * stats.t.sf(abs(welch_t), use_df))
                    adj_p = float(1.0 - (1.0 - p_t) ** family_size)
                    alpha_s = 1.0 - (1.0 - effective_alpha) ** (1.0 / family_size)
                    tcrit = float(stats.t.ppf(1.0 - alpha_s / 2.0, use_df))
                    half = tcrit * welch_se
                    ci_low, ci_high = diff - half, diff + half
                else:
                    warnings.append(f"配对 {first}-{second} 自由度不可用，p 值不可计算")
            p_value = adj_p if (adjusted_p and adj_p is not None) else raw_p
        elif test == "dunnett":
            raw_p = lsd_p
            adj_p = dunnett_p.get(pair)
            p_value = adj_p if (adjusted_p and adj_p is not None) else raw_p
            ci_low, ci_high = dunnett_ci.get(pair, (None, None))
        elif test == "dunn":
            raw_p = base_raw(pair)
            if approach == "hypothesis":
                # b-1587：Prism 口径 Bonferroni 校正（原始 p × 比较数），对齐
                # Prism Dunn pValueAdjusted；raw_p 来自 posthoc_dunn(p_adjust=None)。
                adj_p = (
                    None
                    if raw_p is None
                    else min(1.0, float(raw_p) * family_size)
                )
                p_value = adj_p if (adjusted_p and adj_p is not None) else raw_p
            else:
                adj_p = raw_p
                p_value = raw_p
        else:
            raise AnalysisRequestInvalid(f"未知多重比较类型：{test}")

        if swap_direction:
            diff = -diff
            if ci_low is not None and ci_high is not None:
                ci_low, ci_high = -ci_high, -ci_low

        pair_test = actual_test if approach in ("none", "fdr") else test
        row: dict = {
            "group1": first,
            "group2": second,
            "p_value": None if p_value is None else float(p_value),
            "significant": bool(
                False
                if p_value is None
                else (
                    p_value <= q_threshold
                    if approach == "fdr"
                    else float(p_value) < effective_alpha
                )
            ),
            "raw_p": None if raw_p is None else float(raw_p),
            "adjusted_p": None if adj_p is None else float(adj_p),
            "q_value": None if q_value is None else float(q_value),
            "discovery": discovery,
            "difference": float(diff),
            "ci_low": None if ci_low is None else float(ci_low),
            "ci_high": None if ci_high is None else float(ci_high),
        }
        pair_rows.append(row)

    frame_out = pd.DataFrame(np.nan, index=names, columns=names, dtype=float)
    for index, name in enumerate(names):
        frame_out.iloc[index, index] = 1.0
    for row in pair_rows:
        val = row["p_value"]
        if val is None:
            continue
        frame_out.loc[row["group1"], row["group2"]] = val
        frame_out.loc[row["group2"], row["group1"]] = val

    if (
        approach == "hypothesis"
        and target == "all"
        and test not in ("dunnett", "dunn", "fdr")
        and len(pair_rows) == k * (k - 1) // 2
        and all(not pd.isna(frame_out.loc[a, b]) for a in names for b in names)
    ):
        try:
            letters = choose_letters(
                frame_out,
                effective_alpha,
                mean_map={name: float(mean) for name, mean in zip(names, means)},
            )
        except Exception:
            letters = None

    data = {
        "test": actual_test if approach in ("none", "fdr") else test,
        "approach": approach,
        "alpha": float(alpha),
        "mc_alpha": effective_alpha,
        "groups": names,
        "summary": summary,
        "matrix": _matrix_json(frame_out, names),
        "pairs": pair_rows,
        "question": target,
    }
    if approach == "fdr":
        data["fdr_method"] = fdr_method
        data["fdr_q"] = fdr_q_value
    if target == "control":
        data["control"] = reference or names[0]
    if letters is not None:
        data["letters"] = letters
    if warnings:
        data["warnings"] = warnings
    return data


def _group_summary(names: Sequence[str], arrays: Sequence[Sequence[float]]) -> list[dict]:
    """各组 n / mean / sd（与多重比较的 summary 同一口径，b-611）。"""
    rows = []
    for name, values in zip(names, arrays):
        n = len(values)
        rows.append(
            {
                "group": name,
                "n": n,
                "mean": float(np.mean(values)) if n else float("nan"),
                "sd": float(np.std(values, ddof=1)) if n > 1 else 0.0,
            }
        )
    return rows


def _require_variance(names: Sequence[str], arrays: Sequence[Sequence[float]]) -> None:
    for name, values in zip(names, arrays):
        if float(np.var(values, ddof=1)) <= 0:
            raise AnalysisRequestInvalid(
                f"{name} 的组内方差为 0（样本完全相同），Welch / Brown-Forsythe "
                "需要每组都有变异"
            )


def _welch_df_within(arrays: Sequence[Sequence[float]]) -> float:
    """Welch ANOVA 的分母自由度（Welch–Satterthwaite 近似）。

    ``scipy.stats.f_oneway(equal_var=False)`` 只返回 F 与 p，不返回 df，这里按
    Welch 1979 的公式自己算：``df2 = (k²-1) / (3 * Σ (1-w_i/W)²/(n_i-1))``，
    ``w_i = n_i / s_i²``。
    """
    k = len(arrays)
    n = np.array([len(item) for item in arrays], dtype=float)
    variances = np.array([np.var(item, ddof=1) for item in arrays], dtype=float)
    weights = n / variances
    total = float(weights.sum())
    lam = float(np.sum((1.0 - weights / total) ** 2 / (n - 1.0)))
    return (k * k - 1.0) / (3.0 * lam)


def _brown_forsythe(arrays: Sequence[Sequence[float]]) -> dict | None:
    """Brown–Forsythe（1974）均值检验：不假设等方差，对组均值做加权比较。

    统计量 ``F* = Σ n_i (x̄_i - x̄_w)² / Σ (1-n_i/N) s_i²``，
    ``x̄_w = Σ n_i x̄_i / N``；分组自由度 ``k-1``，分母自由度用 Satterthwaite
    近似。方差全为 0 时返回 ``None``（无法检验）。
    """
    k = len(arrays)
    n = np.array([len(item) for item in arrays], dtype=float)
    means = np.array([np.mean(item) for item in arrays], dtype=float)
    variances = np.array([np.var(item, ddof=1) for item in arrays], dtype=float)
    total = float(n.sum())
    grand = float((n * means).sum() / total)
    between = float((n * (means - grand) ** 2).sum())
    denom = float(((1.0 - n / total) * variances).sum())
    if denom <= 0:
        return None
    statistic = between / denom
    df_between = k - 1
    df_within = denom ** 2 / float(
        (((1.0 - n / total) ** 2) * variances ** 2 / (n - 1.0)).sum()
    )
    return {
        "test": "brown_forsythe",
        "statistic": float(statistic),
        "p_value": float(stats.f.sf(statistic, df_between, df_within)),
        "df_between": df_between,
        "df_within": float(df_within),
    }


def _normalize_residual_diagnostics(value) -> list[str]:
    """归一化 residual_diagnostics：list / 逗号串 / 单项 → 别名映射列表。"""
    if value is None or value == "":
        return []
    if isinstance(value, str):
        raw = [part for part in re.split(r"[,，;；\s]+", value.strip()) if part]
    elif isinstance(value, (list, tuple, set)):
        raw = [str(item) for item in value if str(item).strip()]
    else:
        raise AnalysisRequestInvalid(
            f"residual_diagnostics 必须是列表或逗号分隔字符串：{value!r}"
        )
    aliases = {
        "heteroscedastic": "heteroscedastic",
        "heteroscedasticity": "heteroscedastic",
        "hetero": "heteroscedastic",
        "variance": "heteroscedastic",
        "normality": "normality",
        "normal": "normality",
        "gaussian": "normality",
    }
    out: list[str] = []
    for item in raw:
        token = str(item).strip().lower().replace("-", "_").replace(" ", "_")
        canonical = aliases.get(token)
        if canonical is None:
            raise AnalysisRequestInvalid(
                f"未知残差诊断：{item!r}（支持 heteroscedastic / normality）"
            )
        if canonical not in out:
            out.append(canonical)
    return out


def _residual_payload(
    names: Sequence[str],
    arrays: Sequence[Sequence[float]],
) -> dict:
    """残差 / 预测值 / 合并残差（数据接口，不出 SVG，b-1134）。"""
    groups_out: list[dict] = []
    predicted: list[float] = []
    pooled: list[float] = []
    for name, values in zip(names, arrays):
        arr = np.asarray(values, dtype=float)
        center = float(np.mean(arr))
        resid = arr - center
        groups_out.append(
            {
                "group": name,
                "values": [float(item) for item in resid],
            }
        )
        predicted.extend([center] * len(arr))
        pooled.extend([float(item) for item in resid])
    return {
        "groups": groups_out,
        "predicted": predicted,
        "pooled": pooled,
    }


def _residual_diagnostics_payload(
    names: Sequence[str],
    arrays: Sequence[Sequence[float]],
    residuals: dict,
    requested: Sequence[str],
) -> dict:
    """残差诊断：异方差（Brown–Forsythe/Levene + Bartlett）与正态性（4 检验）。"""
    out: dict = {}
    warnings: list[str] = []
    groups_resid = [
        [float(item) for item in entry.get("values", [])]
        for entry in residuals.get("groups", [])
    ]
    if "heteroscedastic" in requested:
        entry: dict = {}
        nonzero_groups = [
            item for item in groups_resid if len(item) >= 2 and float(np.var(item, ddof=1)) > 0
        ]
        if len(nonzero_groups) < 2:
            entry["brown_forsythe"] = {"statistic": None, "p_value": None}
            entry["bartlett"] = {"statistic": None, "p_value": None}
            warnings.append(
                "残差组内方差为 0（或样本不足），Brown-Forsythe / Bartlett 异方差诊断不可计算"
            )
        else:
            try:
                lev = stats.levene(*groups_resid, center="median")
                entry["brown_forsythe"] = {
                    "statistic": _finite_or_none(lev.statistic),
                    "p_value": _finite_or_none(lev.pvalue),
                    "center": "median",
                }
            except Exception as exc:  # 退化输入
                entry["brown_forsythe"] = {"statistic": None, "p_value": None}
                warnings.append(
                    f"Brown–Forsythe 诊断不可计算（{type(exc).__name__}: {exc}）"
                )
            try:
                bar = stats.bartlett(*groups_resid)
                entry["bartlett"] = {
                    "statistic": _finite_or_none(bar.statistic),
                    "p_value": _finite_or_none(bar.pvalue),
                }
            except Exception:
                entry["bartlett"] = {"statistic": None, "p_value": None}
                warnings.append("Bartlett 诊断不可计算（残差退化或组内方差为 0）")
        out["heteroscedastic"] = entry

    if "normality" in requested:
        pooled = [float(item) for item in residuals.get("pooled", [])]
        n = len(pooled)
        normal_entry: dict = {"n": n}
        arr = np.asarray(pooled, dtype=float)
        constant = n < 2 or float(np.var(arr, ddof=1)) == 0.0
        if constant:
            for key in (
                "dagostino",
                "anderson_darling",
                "shapiro_wilk",
                "kolmogorov_smirnov",
            ):
                normal_entry[key] = {"statistic": None, "p_value": None}
            warnings.append(
                "合并残差为常量（或样本不足），正态性检验不可计算"
            )
        else:
            # D'Agostino（n≥8）
            if n >= 8:
                try:
                    res = stats.normaltest(pooled)
                    normal_entry["dagostino"] = {
                        "statistic": _finite_or_none(res.statistic),
                        "p_value": _finite_or_none(res.pvalue),
                        "n": n,
                    }
                except Exception:
                    normal_entry["dagostino"] = {"statistic": None, "p_value": None}
                    warnings.append("D'Agostino 正态性检验不可计算")
            else:
                normal_entry["dagostino"] = {"statistic": None, "p_value": None}
                warnings.append(f"合并残差只有 {n} 个（n<8），D'Agostino 检验不可计算")
            # Anderson-Darling（插值 p，近似）
            try:
                res = stats.anderson(pooled, dist="norm", method="interpolate")
                normal_entry["anderson_darling"] = {
                    "statistic": _finite_or_none(res.statistic),
                    "p_value": _finite_or_none(res.pvalue),
                    "method": "interpolate",
                    "approx": True,
                }
            except Exception:
                normal_entry["anderson_darling"] = {
                    "statistic": None,
                    "p_value": None,
                    "method": "interpolate",
                    "approx": True,
                }
                warnings.append("Anderson-Darling 正态性检验不可计算")
            # Shapiro-Wilk（n≥3）
            if n >= 3:
                try:
                    res = stats.shapiro(pooled)
                    normal_entry["shapiro_wilk"] = {
                        "statistic": _finite_or_none(res.statistic),
                        "p_value": _finite_or_none(res.pvalue),
                    }
                except Exception:
                    normal_entry["shapiro_wilk"] = {"statistic": None, "p_value": None}
                    warnings.append("Shapiro-Wilk 正态性检验不可计算")
            else:
                normal_entry["shapiro_wilk"] = {"statistic": None, "p_value": None}
                warnings.append(f"合并残差只有 {n} 个（n<3），Shapiro-Wilk 检验不可计算")
            # Kolmogorov-Smirnov（对标准化残差；参数由样本估计，未做 Lilliefors 校正）
            try:
                sd = float(np.std(arr, ddof=1))
                z = (arr - float(np.mean(arr))) / sd
                res = stats.kstest(z, "norm")
                normal_entry["kolmogorov_smirnov"] = {
                    "statistic": _finite_or_none(res.statistic),
                    "p_value": _finite_or_none(res.pvalue),
                    "approx": True,
                    "note": "参数由样本估计，未做 Lilliefors 校正（经验近似）",
                }
            except Exception:
                normal_entry["kolmogorov_smirnov"] = {
                    "statistic": None,
                    "p_value": None,
                    "approx": True,
                }
                warnings.append("Kolmogorov-Smirnov 正态性检验不可计算")
        out["normality"] = normal_entry

    if requested:
        out["approx"] = True
        out["note"] = (
            "Anderson-Darling 用 method='interpolate' 插值 p；Kolmogorov-Smirnov "
            "参数由样本估计、未做 Lilliefors 校正——均为经验近似，非 Prism 官方确认"
        )
    if warnings:
        out["warnings"] = warnings
    return out


def _effect_sizes_payload(
    arrays: Sequence[Sequence[float]],
) -> dict:
    """标准化效应量：SS 分解 + eta² / partial eta² / % 总变异 / Cohen f。"""
    k = len(arrays)
    grand = float(np.mean(np.concatenate([np.asarray(a, dtype=float) for a in arrays])))
    ss_between = 0.0
    ss_within = 0.0
    for values in arrays:
        arr = np.asarray(values, dtype=float)
        mean = float(np.mean(arr))
        ss_between += len(arr) * (mean - grand) ** 2
        ss_within += float(((arr - mean) ** 2).sum())
    ss_total = ss_between + ss_within
    eta_sq = ss_between / ss_total if ss_total > 0 else None
    partial = ss_between / (ss_between + ss_within) if (ss_between + ss_within) > 0 else None
    percent = None if eta_sq is None else 100.0 * eta_sq
    cohens_f = None
    if eta_sq is not None and 0.0 <= eta_sq < 1.0:
        cohens_f = math.sqrt(eta_sq / (1.0 - eta_sq))
    return {
        "ss_between": float(ss_between),
        "ss_within": float(ss_within),
        "ss_total": float(ss_total),
        "df_between": k - 1,
        "df_within": sum(len(a) for a in arrays) - k,
        "eta_squared": eta_sq,
        "partial_eta_squared": partial,
        "percent_variation": percent,
        "cohens_f": cohens_f,
        "note": "eta²=SS_between/SS_total；partial eta²（单因素下同值）；"
                "% of total variation=100·eta²；Cohen's f=√(eta²/(1−eta²))"
                "（Cohen 1988；Prism 精确口径未核，按标准公式）",
    }


def _aicc_payload(n: int, sse: float, k_params: int) -> dict:
    """通用最小二乘 AICc（Burnham & Anderson 2002）：经验近似。"""
    value = None
    if sse > 0 and n - k_params - 1 > 0:
        value = (
            n * math.log(sse / n)
            + 2.0 * k_params
            + 2.0 * k_params * (k_params + 1.0) / (n - k_params - 1.0)
        )
    return {
        "value": value,
        "n": int(n),
        "sse": float(sse),
        "k": int(k_params),
        "approx": True,
        "note": "通用最小二乘 AICc = n·ln(SSE/n) + 2k + 2k(k+1)/(n−k−1)"
                "（Burnham & Anderson 2002）；Prism 候选模型定义未核，非官方 1:1",
    }


def anova(
    groups: Mapping[str, Sequence[float]],
    equal_var: bool = True,
    alpha: float = 0.05,
    *,
    distribution: str = "normal",
    effect_sizes: bool = False,
    aicc: bool = False,
    residuals: bool = False,
    residual_diagnostics=None,
) -> dict:
    """单因素 ANOVA（b-614）：默认经典等方差 ANOVA；``equal_var=False`` 时
    同时给 Welch 与 Brown–Forsythe 两组「不假设等方差」的结果（Prism 口径）。

    b-1134 扩展（全部 opt-in，旧请求无新键时返回逐字不变）：
    - ``distribution``：``normal``（默认）/ ``lognormal``（对 log 值做方差分析并给
      几何均值）/ ``nonparametric``（Kruskal-Wallis H / df / p）；
    - ``effect_sizes``：eta² / partial eta² / % 总变异 / Cohen's f；
    - ``aicc``：通用最小二乘 AICc（经验近似）；
    - ``residuals`` / ``residual_diagnostics``：残差、预测值、合并残差与
      异方差 / 正态性诊断数据接口（不出图）。
    """
    distribution = str(distribution or "normal").strip().lower()
    if distribution not in ("normal", "lognormal", "nonparametric"):
        raise AnalysisRequestInvalid(
            f"未知分布假设：{distribution}（支持 normal / lognormal / nonparametric）"
        )
    effect_sizes = _as_bool(effect_sizes, False)
    aicc = _as_bool(aicc, False)
    residuals_flag = _as_bool(residuals, False)
    diag_requested = _normalize_residual_diagnostics(residual_diagnostics)
    names = list(groups)
    if len(names) < 2:
        raise AnalysisRequestInvalid("单因素 ANOVA 至少需要两个组")
    raw_arrays = [_clean(groups[name]) for name in names]
    for name, values in zip(names, raw_arrays):
        if len(values) < 2:
            raise AnalysisRequestInvalid(
                f"{name} 只有 {len(values)} 个样本；ANOVA 每组至少需要 2 个"
            )
    k = len(names)
    total = sum(len(item) for item in raw_arrays)
    warnings_extra: list[str] = []

    if distribution == "nonparametric":
        summary = _group_summary(names, raw_arrays)
        core = _kruskal_wallis_core(raw_arrays)
        statistic = core["statistic"]
        p_value = core["p_value"]
        kruskal_warn: list[str] = list(core["warnings"])
        data: dict = {
            "alpha": alpha,
            "equal_var": bool(equal_var),
            "distribution": "nonparametric",
            "groups": names,
            "summary": summary,
            "df_between": k - 1,
            "test": "kruskal_wallis",
            "statistic": statistic,
            "p_value": p_value,
            "p_value_exact": core["p_value_exact"],
            "p_value_approx": core["p_value_approx"],
            "p_method": core["p_method"],
            "df": k - 1,
        }
        if kruskal_warn:
            data["warnings"] = kruskal_warn
        if effect_sizes:
            data["effect_sizes"] = None
            warnings_extra.append("非参数 Kruskal-Wallis 不报告标准化效应量")
        if aicc:
            data["aicc"] = _aicc_payload(total, 0.0, k + 1)
            data["aicc"]["value"] = None
            warnings_extra.append("非参数 Kruskal-Wallis 不比较 AICc")
        if residuals_flag or diag_requested:
            # 非参数残差口径：各值 − 该组中位数（b-1124）
            groups_out = []
            predicted = []
            pooled = []
            for name, values in zip(names, raw_arrays):
                arr = np.asarray(values, dtype=float)
                center = float(np.median(arr))
                resid = arr - center
                groups_out.append(
                    {"group": name, "values": [float(item) for item in resid]}
                )
                predicted.extend([center] * len(arr))
                pooled.extend([float(item) for item in resid])
            resid_payload = {
                "groups": groups_out,
                "predicted": predicted,
                "pooled": pooled,
                "scale": "median",
            }
            if residuals_flag:
                data["residuals"] = resid_payload
            if diag_requested:
                diag = _residual_diagnostics_payload(
                    names, raw_arrays, resid_payload, diag_requested
                )
                data["diagnostics"] = diag
                for item in diag.get("warnings") or []:
                    warnings_extra.append(str(item))
        if warnings_extra:
            data.setdefault("warnings", [])
            data["warnings"] = list(data.get("warnings") or []) + warnings_extra
        return data

    arrays = raw_arrays
    if distribution == "lognormal":
        for name, values in zip(names, raw_arrays):
            if any(value <= 0 for value in values):
                raise AnalysisRequestInvalid(
                    f"分布假设 lognormal 要求所有观测值 > 0；{name} 含非正值"
                )
        arrays = [[float(math.log(value)) for value in values] for values in raw_arrays]

    data = {
        "alpha": alpha,
        "equal_var": bool(equal_var),
        "groups": names,
        "summary": _group_summary(names, raw_arrays),
        "df_between": k - 1,
    }
    if distribution == "lognormal":
        data["distribution"] = "lognormal"
        data["geometric_means"] = [
            {
                "group": name,
                "n": len(values),
                "geometric_mean": float(np.exp(np.mean(np.log(values)))),
            }
            for name, values in zip(names, raw_arrays)
        ]
    k_params = k + 1
    sse_analysis = float(
        sum(
            float(
                (
                    (np.asarray(values, dtype=float) - float(np.mean(values))) ** 2
                ).sum()
            )
            for values in arrays
        )
    )
    if equal_var:
        result = stats.f_oneway(*arrays)
        df_within = total - k
        statistic = _finite_or_none(result.statistic)
        p_value = _finite_or_none(result.pvalue)
        data.update(
            {
                "test": "one_way",
                "statistic": statistic,
                "p_value": p_value,
                "df_within": df_within,
                "df": f"{k - 1}, {df_within}",
            }
        )
        if statistic is None or p_value is None:
            reason = _degenerate_reason(arrays) or "数值退化"
            label = "对数尺度" if distribution == "lognormal" else "单因素 ANOVA"
            data["warnings"] = [f"{reason}，{label} 的 F 与 p 值不可计算"]
    else:
        # 不假设等方差：Prism 同时报 Welch 与 Brown–Forsythe 两组结果。
        _require_variance(names, arrays)
        welch = stats.f_oneway(*arrays, equal_var=False)
        df_within = _welch_df_within(arrays)
        variants = [
            {
                "test": "welch",
                "statistic": float(welch.statistic),
                "p_value": float(welch.pvalue),
                "df_between": k - 1,
                "df_within": float(df_within),
            }
        ]
        brown = _brown_forsythe(arrays)
        if brown is not None:
            variants.append(brown)
        data.update(
            {
                "test": "welch",
                "statistic": variants[0]["statistic"],
                "p_value": variants[0]["p_value"],
                "df_within": variants[0]["df_within"],
                "df": f"{k - 1}, {round(float(df_within), 4)}",
                "variants": variants,
            }
        )

    if effect_sizes:
        data["effect_sizes"] = _effect_sizes_payload(arrays)
    if aicc:
        data["aicc"] = _aicc_payload(total, sse_analysis, k_params)
        if data["aicc"]["value"] is None:
            warnings_extra.append("残差平方和/样本量不足，AICc 不可计算")
    if residuals_flag or diag_requested:
        resid_payload = _residual_payload(names, arrays)
        if distribution == "lognormal":
            resid_payload["scale"] = "log"
        if residuals_flag:
            data["residuals"] = resid_payload
        if diag_requested:
            diag = _residual_diagnostics_payload(
                names, arrays, resid_payload, diag_requested
            )
            data["diagnostics"] = diag
            for item in diag.get("warnings") or []:
                warnings_extra.append(str(item))
    if warnings_extra:
        data["warnings"] = list(data.get("warnings") or []) + warnings_extra
    return data


def one_sample_test(
    groups: Mapping[str, Sequence[float]],
    test: str = "t",
    pop_mean: float = 0.0,
    *,
    alpha: float = 0.05,
    alternative: str | None = None,
    effect_sizes: bool = False,
    aicc: bool = False,
    residuals: bool = False,
    residual_diagnostics=None,
) -> dict:
    """单样本 t 检验 / Wilcoxon 符号秩检验（与假设值 ``pop_mean`` 比较，b-1144）。

    每个选中分组各自与假设值比较；单组时顶层同时镜像首组统计量（statistic /
    p_value / df / difference 等），多组时完整结果在 ``results`` 里。新方法，始终
    返回差值、置信区间、optionally 效应量 / AICc / 残差与诊断（经验近似标注）。
    """
    test = str(test or "t").strip().lower()
    if test not in ("t", "wilcoxon"):
        raise AnalysisRequestInvalid(
            f"未知单样本检验类型：{test}（支持 t / wilcoxon）"
        )
    try:
        mu = float(pop_mean if pop_mean is not None else 0.0)
    except (TypeError, ValueError):
        raise AnalysisRequestInvalid(f"假设值 pop_mean 必须是数字：{pop_mean!r}") from None
    if not math.isfinite(mu):
        raise AnalysisRequestInvalid(f"假设值 pop_mean 不是有限数：{pop_mean!r}")
    try:
        alpha_value = float(alpha)
    except (TypeError, ValueError):
        raise AnalysisRequestInvalid(f"alpha 必须是数字：{alpha!r}") from None
    if not (0.0 < alpha_value < 1.0):
        raise AnalysisRequestInvalid(f"alpha 必须在 0 与 1 之间：{alpha!r}")
    alt = _parse_alternative(alternative)
    effect_sizes_flag = bool(effect_sizes)
    aicc_flag = bool(aicc)
    residuals_flag = bool(residuals)
    diag_requested = _normalize_residual_diagnostics(residual_diagnostics)

    names = list(groups)
    if not names:
        raise AnalysisRequestInvalid("单样本检验至少需要一个分组")
    arrays = [_clean(groups[name]) for name in names]
    warnings: list[str] = []
    rows: list[dict] = []
    for name, values in zip(names, arrays):
        n = len(values)
        arr = np.asarray(values, dtype=float)
        mean = float(np.mean(arr)) if n else float("nan")
        sd = float(np.std(arr, ddof=1)) if n > 1 else 0.0
        row: dict = {"group": name, "n": n, "mean": mean, "sd": sd, "test": test}
        if test == "t":
            if n < 2:
                raise AnalysisRequestInvalid(
                    f"组 {name!r} 只有 {n} 个样本；单样本 t 检验至少需要 2 个样本"
                )
            result = stats.ttest_1samp(values, mu, alternative=alt)
            statistic = _finite_or_none(result.statistic)
            p_value = _finite_or_none(result.pvalue)
            df = n - 1
            se = sd / math.sqrt(n)
            diff = mean - mu
            low, high = _mean_ci(diff, se, df, alpha_value, alt)
            row.update(
                {
                    "statistic": statistic,
                    "p_value": p_value,
                    "df": df,
                    "difference": {
                        "scale": "raw",
                        "estimate": float(diff),
                        "lower": low,
                        "upper": high,
                        "se": float(se),
                        "df": df,
                        "approx": False,
                    },
                }
            )
            if statistic is None or p_value is None:
                warnings.append(
                    f"{name}：数值退化，单样本 t 检验的统计量与 p 值不可计算"
                )
            if effect_sizes_flag:
                dz = diff / sd if sd > 0 else None
                j = _hedges_j(n - 1)
                g = dz * j if dz is not None and j is not None else None
                r2 = None
                if statistic is not None and df > 0:
                    t2 = float(statistic) ** 2
                    r2 = t2 / (t2 + df)
                row["effect_sizes"] = {
                    "cohens_d": None if dz is None else float(dz),
                    "cohens_dz": None if dz is None else float(dz),
                    "hedges_g": None if g is None else float(g),
                    "glass_delta": None,
                    "r_squared": r2,
                    "eta_squared": r2,
                    "scale": "raw",
                    "hedges_correction": "exact_j_gamma",
                    "control": None,
                    "approx": True,
                    "note": (
                        "单样本效应量用 Cohen's d_z = (均值−假设值)/SD；"
                        "Hedges g = d_z·J（精确 J）；Prism 精确式未核（经验近似）"
                    ),
                }
            if aicc_flag:
                sse = float(((arr - mean) ** 2).sum())
                payload = _aicc_payload(n, sse, 2)
                payload["model"] = "one_sample_mean_plus_sigma"
                row["aicc"] = payload
        else:
            if n < 1:
                raise AnalysisRequestInvalid(f"组 {name!r} 没有数据")
            diffs = [float(value) - mu for value in values]
            try:
                result = stats.wilcoxon(diffs, alternative=alt)
                statistic = _finite_or_none(result.statistic)
                p_value = _finite_or_none(result.pvalue)
            except ValueError as exc:
                statistic = None
                p_value = None
                warnings.append(f"{name}：Wilcoxon 单样本检验不可计算（{exc}）")
            row.update(
                {
                    "statistic": statistic,
                    "p_value": p_value,
                    "df": None,
                    "difference": {
                        "scale": "median_diff",
                        **_median_difference_ci(diffs, alpha_value, alt),
                    },
                }
            )
            if effect_sizes_flag:
                row["effect_sizes"] = _normality_free_effect_sizes()
            if aicc_flag:
                payload = _aicc_payload(n, 0.0, 2)
                payload["value"] = None
                payload["model"] = "nonparametric_not_compared"
                row["aicc"] = payload
                warnings.append("Wilcoxon 单样本检验不比较 AICc")
        rows.append(row)

    data: dict = {
        "test": test,
        "pop_mean": mu,
        "alternative": alt,
        "alpha": alpha_value,
        "groups": names,
        "summary": _group_summary(names, arrays),
        "results": rows,
    }
    if len(rows) == 1:
        single = rows[0]
        for key in (
            "n",
            "mean",
            "sd",
            "statistic",
            "p_value",
            "df",
            "difference",
            "effect_sizes",
            "aicc",
        ):
            if key in single:
                data[key] = single[key]

    if residuals_flag or diag_requested:
        named_residuals: list[tuple[str, list[float]]] = []
        predicted: list[float] = []
        for name, values in zip(names, arrays):
            arr = np.asarray(values, dtype=float)
            center = (
                float(np.median(arr)) if test == "wilcoxon" else float(np.mean(arr))
            )
            named_residuals.append(
                (name, [float(item) - center for item in arr])
            )
            predicted.extend([center] * len(arr))
        resid = _residuals_payload(
            named_residuals, predicted, "median" if test == "wilcoxon" else "raw"
        )
        if residuals_flag:
            data["residuals"] = resid
        if diag_requested:
            diag = _residual_diagnostics_payload(
                names, arrays, resid, diag_requested
            )
            data["diagnostics"] = diag
            for item in diag.get("warnings") or []:
                warnings.append(str(item))
    if warnings:
        data["warnings"] = warnings
    return data


def _gg_epsilon(cov: np.ndarray, k: int) -> float:
    """Greenhouse–Geisser ε（Greenhouse & Geisser 1959；手写公式，经验近似）。"""
    if k <= 1:
        return 1.0
    ones = np.ones(k, dtype=float)
    trace_s = float(np.trace(cov))
    s1 = float(ones @ cov @ ones)
    trace_s2 = float(np.trace(cov @ cov))
    s2 = float(ones @ cov @ cov @ ones)
    numerator = (trace_s - s1 / k) ** 2
    denominator = (k - 1.0) * (
        trace_s2 - 2.0 * s2 / k + (s1 ** 2) / (k ** 2)
    )
    if denominator <= 0 or not math.isfinite(denominator):
        return 1.0
    epsilon = numerator / denominator
    if not math.isfinite(epsilon):
        return 1.0
    return float(min(1.0, max(1.0 / (k - 1.0), epsilon)))


def _hf_epsilon(eps_gg: float, n: int, k: int) -> float:
    """Huynh–Feldt ε（Huynh & Feldt 1976；手写公式并夹在 [ε_GG, 1]，经验近似）。"""
    if k <= 1:
        return 1.0
    df = k - 1.0
    denominator = df * (n - 1.0 - df * eps_gg)
    if denominator <= 0:
        return 1.0
    epsilon = (n * df * eps_gg - 2.0) / denominator
    if not math.isfinite(epsilon):
        return eps_gg
    return float(min(1.0, max(eps_gg, epsilon)))


def repeated_measures(
    observations: Sequence[Mapping[str, float]],
    *,
    alpha: float = 0.05,
    assume_sphericity: bool = True,
    sphericity_correction: str = "gg",
    post_hoc: bool = False,
    post_hoc_adjust: str = "tukey",
    residuals: bool = False,
    residual_diagnostics=None,
    pairing: Mapping[str, object] | None = None,
) -> dict:
    """平衡 one-way 重复测量 ANOVA（GLM 路线，b-1144 2c-stats-ui）。

    SS / df / F、Mauchly 球形检验、GG / HF epsilon 与校正后 p 均为标准文献手写
    公式（Greenhouse & Geisser 1959；Huynh & Feldt 1976；Mauchly 1940），**按经验
    近似标注**（Prism 实现细节未核）。post hoc 用 RM 的合并误差项（MS_error，
    df=(k−1)(n−1)）做两两比较，按所选校正（tukey/holm/bonferroni/sidak/none）。
    """
    try:
        alpha_value = float(alpha)
    except (TypeError, ValueError):
        raise AnalysisRequestInvalid(f"alpha 必须是数字：{alpha!r}") from None
    if not (0.0 < alpha_value < 1.0):
        raise AnalysisRequestInvalid(f"alpha 必须在 0 与 1 之间：{alpha!r}")
    corr = str(sphericity_correction or "gg").strip().lower()
    if corr not in ("gg", "hf"):
        raise AnalysisRequestInvalid(
            f"未知球形校正：{sphericity_correction!r}（支持 gg / hf）"
        )
    adjust = str(post_hoc_adjust or "tukey").strip().lower()
    if adjust not in ("tukey", "holm", "bonferroni", "sidak", "none"):
        raise AnalysisRequestInvalid(
            f"未知 post hoc 校正：{post_hoc_adjust!r}"
            "（支持 tukey / holm / bonferroni / sidak / none）"
        )
    assume = bool(assume_sphericity)
    post_hoc_flag = bool(post_hoc)
    residuals_flag = bool(residuals)
    diag_requested = _normalize_residual_diagnostics(residual_diagnostics)

    if not observations:
        raise AnalysisRequestInvalid("重复测量 ANOVA 没有观测数据")
    conditions: list[str] = []
    subjects: list[str] = []
    clean: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for index, row in enumerate(observations):
        if not isinstance(row, Mapping):
            raise AnalysisRequestInvalid(f"observations[{index}] 不是对象")
        for key in ("condition", "subject", "value"):
            if key not in row:
                raise AnalysisRequestInvalid(f"observations[{index}] 缺少 {key!r}")
        condition = str(row["condition"]).strip()
        subject = str(row["subject"]).strip()
        if not condition or not subject:
            raise AnalysisRequestInvalid(
                f"observations[{index}] 的 condition / subject 不能为空"
            )
        try:
            value = float(row["value"])
        except (TypeError, ValueError):
            raise AnalysisRequestInvalid(
                f"observations[{index}].value 不是数字：{row['value']!r}"
            ) from None
        if not math.isfinite(value):
            raise AnalysisRequestInvalid(
                f"observations[{index}].value 不是有限数：{row['value']!r}"
            )
        key = (condition, subject)
        if key in seen:
            raise AnalysisRequestInvalid(
                f"条件 {condition!r} 内重复出现受试者 {subject!r}"
            )
        seen.add(key)
        if condition not in conditions:
            conditions.append(condition)
        if subject not in subjects:
            subjects.append(subject)
        clean.append({"condition": condition, "subject": subject, "value": value})
    k = len(conditions)
    n = len(subjects)
    if k < 2:
        raise AnalysisRequestInvalid("重复测量 ANOVA 至少需要 2 个条件")
    if n < 2:
        raise AnalysisRequestInvalid("重复测量 ANOVA 至少需要 2 个受试者")
    lookup = {(item["condition"], item["subject"]): item["value"] for item in clean}
    if len(lookup) != k * n or len(clean) != k * n:
        raise AnalysisRequestInvalid(
            "重复测量 ANOVA (GLM) 需要平衡完整数据：每个受试者在每个条件下都有观测；"
            "有缺失值时请使用混合效应模型（rm_method=mixed / it_depends）"
        )
    subject_order = list(subjects)
    matrix = np.array(
        [
            [lookup[(condition, subject)] for condition in conditions]
            for subject in subject_order
        ],
        dtype=float,
    )
    means = matrix.mean(axis=0)
    subject_means = matrix.mean(axis=1)
    grand = float(matrix.mean())
    ss_condition = float(n * np.sum((means - grand) ** 2))
    ss_subject = float(k * np.sum((subject_means - grand) ** 2))
    ss_total = float(np.sum((matrix - grand) ** 2))
    ss_error = float(ss_total - ss_condition - ss_subject)
    df_condition = k - 1
    df_subject = n - 1
    df_error = df_condition * df_subject
    ms_condition = ss_condition / df_condition if df_condition > 0 else None
    ms_error = ss_error / df_error if df_error > 0 else None
    warnings: list[str] = []
    statistic = None
    p_uncorrected = None
    if ms_condition is not None and ms_error is not None and ms_error > 0:
        statistic = float(ms_condition / ms_error)
        p_uncorrected = _finite_or_none(stats.f.sf(statistic, df_condition, df_error))
    else:
        warnings.append(
            "重复测量误差均方为 0（或样本不足），F 与 p 不可计算"
        )
    cov = np.cov(matrix, rowvar=False, ddof=1)
    eps_gg = _gg_epsilon(cov, k)
    eps_hf = _hf_epsilon(eps_gg, n, k)
    trace_s = float(np.trace(cov))
    determinant = float(np.linalg.det(cov))
    if k <= 2:
        mauchly: dict = {
            "w": None,
            "chi_square": None,
            "df": 0,
            "p_value": None,
            "auto": True,
            "note": "2 个条件自动满足球形假设（不计算 Mauchly）",
        }
    else:
        denom = (trace_s / k) ** k if trace_s > 0 else 0.0
        if denom > 0 and determinant > 0:
            w_val = determinant / denom
            w_clamped = min(1.0, max(0.0, w_val))
            chi2_df = k * (k - 1) // 2 - 1
            if w_clamped > 0:
                chi_square = -(
                    n - 1.0 - (2.0 * k * k + k + 2.0) / (6.0 * k)
                ) * math.log(w_clamped)
                p_m = _finite_or_none(stats.chi2.sf(chi_square, chi2_df))
            else:
                chi_square = None
                p_m = None
            mauchly = {
                "w": float(w_clamped),
                "chi_square": None if chi_square is None else float(chi_square),
                "df": chi2_df,
                "p_value": p_m,
                "auto": False,
            }
        else:
            mauchly = {
                "w": 0.0 if denom > 0 else None,
                "chi_square": None,
                "df": k * (k - 1) // 2 - 1,
                "p_value": None,
                "auto": False,
            }
            warnings.append(
                "条件协方差矩阵奇异（行列式为 0），Mauchly 球形检验不可计算"
            )
    if assume:
        correction = "none"
        epsilon_used = 1.0
        df_between_eff = float(df_condition)
        df_within_eff = float(df_error)
        p_effective = p_uncorrected
    else:
        correction = corr
        epsilon_used = eps_hf if corr == "hf" else eps_gg
        df_between_eff = epsilon_used * df_condition
        df_within_eff = epsilon_used * df_error
        p_effective = (
            _finite_or_none(stats.f.sf(statistic, df_between_eff, df_within_eff))
            if statistic is not None and df_between_eff > 0 and df_within_eff > 0
            else None
        )
        if p_effective is None and statistic is not None:
            warnings.append("球形校正后的 p 值不可计算")

    data: dict = {
        "test": "repeated_measures",
        "design": "matched",
        "rm_method": "glm",
        "alpha": alpha_value,
        "groups": conditions,
        "summary": _group_summary(
            conditions,
            [[lookup[(condition, subject)] for subject in subject_order] for condition in conditions],
        ),
        "n_obs": int(k * n),
        "n_subjects": int(n),
        "n_conditions": int(k),
        "statistic": statistic,
        "p_value": p_effective,
        "df_between": float(df_between_eff),
        "df_within": float(df_within_eff),
        "df": f"{round(float(df_between_eff), 4)}, {round(float(df_within_eff), 4)}",
        "ss_condition": ss_condition,
        "ss_subject": ss_subject,
        "ss_error": ss_error,
        "ss_total": ss_total,
        "ms_condition": ms_condition,
        "ms_error": ms_error,
        "df_condition": df_condition,
        "df_subject": df_subject,
        "df_error": df_error,
        "assume_sphericity": assume,
        "correction": correction,
        "epsilon": float(epsilon_used),
        "epsilon_gg": eps_gg,
        "epsilon_hf": eps_hf,
        "sphericity": {
            "mauchly": mauchly,
            "epsilon_gg": eps_gg,
            "epsilon_hf": eps_hf,
            "approx": True,
            "note": (
                "Mauchly W / GG ε / HF ε 按标准文献公式手写（Mauchly 1940；"
                "Greenhouse & Geisser 1959；Huynh & Feldt 1976）；"
                "Prism 实现与默认值未核，经验近似"
            ),
        },
        "uncorrected": {
            "statistic": statistic,
            "df_between": float(df_condition),
            "df_within": float(df_error),
            "p_value": p_uncorrected,
        },
    }
    if pairing is not None:
        data["pairing"] = dict(pairing)
    if statistic is None or p_effective is None:
        reason = _degenerate_reason(
            [[lookup[(condition, subject)] for subject in subject_order] for condition in conditions]
        ) or "数值退化"
        warnings.append(f"{reason}，重复测量 ANOVA 的 F 与 p 值不可计算")

    if post_hoc_flag:
        pair_defs = [
            (conditions[i], conditions[j])
            for i in range(k)
            for j in range(i + 1, k)
        ]
        m_pairs = len(pair_defs)
        raw_rows: list[dict] = []
        if ms_error is None or ms_error <= 0:
            warnings.append("误差均方为 0，post hoc 不可计算")
        else:
            se = math.sqrt(2.0 * ms_error / n)
            for first, second in pair_defs:
                diff = float(
                    means[conditions.index(first)] - means[conditions.index(second)]
                )
                t_val = diff / se if se > 0 else None
                raw_p = (
                    float(2.0 * stats.t.sf(abs(t_val), df_error))
                    if t_val is not None
                    else None
                )
                raw_rows.append(
                    {
                        "group1": first,
                        "group2": second,
                        "difference": diff,
                        "se": float(se),
                        "df": float(df_error),
                        "t_value": t_val,
                        "raw_p": raw_p,
                    }
                )
            if adjust == "holm" and all(row["raw_p"] is not None for row in raw_rows):
                ordered = sorted(range(m_pairs), key=lambda idx: raw_rows[idx]["raw_p"])
                running = 0.0
                for rank, idx in enumerate(ordered):
                    value = min(1.0, raw_rows[idx]["raw_p"] * (m_pairs - rank))
                    running = max(running, value)
                    raw_rows[idx]["adjusted_p"] = running
            elif adjust == "sidak" and all(row["raw_p"] is not None for row in raw_rows):
                for row in raw_rows:
                    row["adjusted_p"] = float(1.0 - (1.0 - row["raw_p"]) ** m_pairs)
            elif adjust == "bonferroni" and all(
                row["raw_p"] is not None for row in raw_rows
            ):
                for row in raw_rows:
                    row["adjusted_p"] = min(1.0, row["raw_p"] * m_pairs)
            else:
                for row in raw_rows:
                    row["adjusted_p"] = row["raw_p"]
            for row in raw_rows:
                diff = row["difference"]
                if adjust == "tukey":
                    q_stat = (
                        abs(diff) / math.sqrt(ms_error / n)
                        if ms_error > 0
                        else None
                    )
                    adj_p = (
                        _finite_or_none(
                            stats.studentized_range.sf(q_stat, k, df_error)
                        )
                        if q_stat is not None
                        else None
                    )
                    qcrit = float(
                        stats.studentized_range.ppf(1.0 - alpha_value, k, df_error)
                    )
                    half = qcrit * math.sqrt(ms_error / n)
                    row["adjusted_p"] = adj_p
                    row["p_value"] = adj_p
                    row["ci_low"] = diff - half
                    row["ci_high"] = diff + half
                    row["adjust"] = "tukey"
                else:
                    row["p_value"] = row["adjusted_p"]
                    row["adjust"] = adjust
                    if adjust == "sidak":
                        alpha_adj = 1.0 - (1.0 - alpha_value) ** (1.0 / m_pairs)
                    elif adjust == "bonferroni":
                        alpha_adj = alpha_value / m_pairs
                    else:
                        alpha_adj = alpha_value
                    if df_error > 0 and row["se"] is not None:
                        tcrit = float(stats.t.ppf(1.0 - alpha_adj / 2.0, df_error))
                        row["ci_low"] = diff - tcrit * row["se"]
                        row["ci_high"] = diff + tcrit * row["se"]
                    else:
                        row["ci_low"] = None
                        row["ci_high"] = None
        data["post_hoc"] = raw_rows
        data["post_hoc_adjust"] = adjust

    if residuals_flag or diag_requested:
        condition_index = {name: idx for idx, name in enumerate(conditions)}
        subject_index = {name: idx for idx, name in enumerate(subject_order)}
        named_residuals = [(name, []) for name in conditions]
        predicted: list[float] = []
        for item in clean:
            ci = condition_index[item["condition"]]
            si = subject_index[item["subject"]]
            pred = float(means[ci] + subject_means[si] - grand)
            predicted.append(pred)
            named_residuals[ci][1].append(item["value"] - pred)
        resid = _residuals_payload(named_residuals, predicted, "rm")
        if residuals_flag:
            data["residuals"] = resid
        if diag_requested:
            diag = _residual_diagnostics_payload(
                conditions, [], resid, diag_requested
            )
            data["diagnostics"] = diag
            for item in diag.get("warnings") or []:
                warnings.append(str(item))
    if warnings:
        data["warnings"] = warnings
    return data


def _parse_invert_y(value) -> list[float]:
    """把 ``invert_y`` 参数解析成数值列表（单值 / 列表 / 逗号 / 空白分隔）。"""
    if value is None or value == "":
        return []
    if isinstance(value, bool):
        raise AnalysisRequestInvalid(f"反推 Y 不是数值：{value!r}")
    if isinstance(value, (int, float)):
        return [float(value)]
    if isinstance(value, str):
        parts = [part for part in re.split(r"[,，;；\s]+", value.strip()) if part]
    elif isinstance(value, (list, tuple)):
        parts = list(value)
    else:
        raise AnalysisRequestInvalid(f"反推 Y 不是数值：{value!r}")
    out: list[float] = []
    for part in parts:
        try:
            out.append(float(part))
        except (TypeError, ValueError):
            raise AnalysisRequestInvalid(f"反推 Y 不是数值：{part!r}") from None
    return out


def linear_regression(
    rows: Sequence[Mapping[str, float]],
    invert_y=None,
    alpha: float = 0.05,
    *,
    residuals: bool = False,
) -> dict:
    """简单线性回归 + 标准曲线反推（b-614）。

    ``rows`` 是 ``[{sample, concentration, response}...]``（口径同剂量效应：
    ``group`` 当数值 X、``value`` 当 Y、``sample`` 当曲线名）。每条曲线给斜率 /
    截距 / R² / F / p / 斜率与截距的 95% CI；``invert_y`` 非空时由 Y 反推 X，
    并给 95% CI（反演回归的近似区间，见 docs/architecture）。
    """
    grouped: dict[str, list[tuple[float, float]]] = {}
    for item in rows:
        sample = str(item.get("sample") or "curve1")
        grouped.setdefault(sample, []).append(
            (float(item["concentration"]), float(item["response"]))
        )
    if not grouped:
        raise AnalysisRequestInvalid("线性回归没有数据行")
    invert_values = _parse_invert_y(invert_y)
    residuals_flag = _as_bool(residuals, False)
    curves: list[dict] = []
    inversions: list[dict] = []
    warnings: list[str] = []
    for sample, pairs in grouped.items():
        xs = np.array([item[0] for item in pairs], dtype=float)
        ys = np.array([item[1] for item in pairs], dtype=float)
        n = len(xs)
        if n < 3:
            raise AnalysisRequestInvalid(
                f"曲线 {sample!r} 只有 {n} 个点；线性回归至少需要 3 个点"
            )
        if len(set(xs.tolist())) < 2:
            raise AnalysisRequestInvalid(f"曲线 {sample!r} 的 X 全部相同，无法拟合直线")
        fit = stats.linregress(xs, ys)
        slope = float(fit.slope)
        intercept = float(fit.intercept)
        slope_se = _finite_or_none(fit.stderr)
        intercept_se = _finite_or_none(fit.intercept_stderr)
        r2 = _finite_or_none(float(fit.rvalue) ** 2)
        p_value = _finite_or_none(fit.pvalue)
        df = n - 2
        tcrit = float(stats.t.ppf(1.0 - alpha / 2.0, df))
        f_stat = None
        if r2 is not None and r2 < 1.0:
            f_stat = float((r2 / 1.0) / ((1.0 - r2) / df))
        curve_warnings: list[str] = []
        if None in (slope_se, intercept_se, r2, p_value):
            reason = (
                "响应值 Y 全部相同（无变异）"
                if float(np.var(ys, ddof=1)) == 0.0
                else "数值退化"
            )
            curve_warnings.append(
                f"曲线 {sample!r}：{reason}，R²、F、p 值与置信区间不可计算"
            )
        curve_entry: dict = {
            "sample": sample,
            "n": n,
            "slope": slope,
            "slope_se": slope_se,
            "slope_lower": (
                slope - tcrit * slope_se if slope_se is not None else None
            ),
            "slope_upper": (
                slope + tcrit * slope_se if slope_se is not None else None
            ),
            "intercept": intercept,
            "intercept_se": intercept_se,
            "intercept_lower": (
                intercept - tcrit * intercept_se
                if intercept_se is not None
                else None
            ),
            "intercept_upper": (
                intercept + tcrit * intercept_se
                if intercept_se is not None
                else None
            ),
            "r_squared": r2,
            "f_stat": f_stat,
            "p_value": p_value,
            "df": df,
        }
        if residuals_flag:
            fitted = slope * xs + intercept
            curve_entry["residuals"] = {
                "x": [float(value) for value in xs.tolist()],
                "fitted": [float(value) for value in fitted.tolist()],
                "values": [float(value) for value in (ys - fitted).tolist()],
            }
        curves.append(curve_entry)
        warnings.extend(curve_warnings)
        if not invert_values:
            continue
        if slope == 0:
            raise AnalysisRequestInvalid(
                f"曲线 {sample!r} 的斜率为 0，无法由 Y 反推 X"
            )
        mean_x = float(xs.mean())
        sxx = float(((xs - mean_x) ** 2).sum())
        # 残差标准差 s = 斜率标准误 × sqrt(Sxx)（linregress 的 stderr = s/√Sxx）。
        residual_sd = slope_se * math.sqrt(sxx)
        for y0 in invert_values:
            xhat = (y0 - intercept) / slope
            se = residual_sd / abs(slope) * math.sqrt(
                1.0 + 1.0 / n + (xhat - mean_x) ** 2 / sxx
            )
            inversions.append(
                {
                    "sample": sample,
                    "y": y0,
                    "x": xhat,
                    "x_se": se,
                    "x_lower": xhat - tcrit * se,
                    "x_upper": xhat + tcrit * se,
                }
            )

    data: dict = {
        "test": "linear",
        "alpha": alpha,
        "groups": list(grouped),
        "curves": curves,
        "inversions": inversions,
    }
    if warnings:
        data["warnings"] = warnings
    if len(curves) == 1:
        single = curves[0]
        data.update(
            {
                "slope": single["slope"],
                "intercept": single["intercept"],
                "r_squared": single["r_squared"],
                "statistic": single["f_stat"],
                "p_value": single["p_value"],
                "df": single["df"],
            }
        )
    return data




# ───────────────────────────────────────────────────────────────────────────
# b-1595 · P1 新方法（correlation / contingency / roc_curve / bland_altman /
# identify_outliers / simple_logistic_regression / deming_regression）
# 口径与开源底座：scipy / statsmodels；确无现成实现时的最小闭式公式在各自
# 注释里注明来源与经验近似点。
# ───────────────────────────────────────────────────────────────────────────


def _clean_variable_values(values) -> list[float | None]:
    """把一列值归一成 float 或 None（空 / NaN / inf 视作缺失）。"""
    out: list[float | None] = []
    for value in values:
        if value is None or (isinstance(value, str) and not value.strip()):
            out.append(None)
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise AnalysisRequestInvalid(f"变量里出现非数字值：{value!r}") from None
        out.append(number if math.isfinite(number) else None)
    return out


def _variable_selection(wide: Mapping[str, Sequence], variables) -> list[str]:
    names = list(wide.keys())
    if variables is None or variables == "" or variables == [] or variables == ():
        selected = names
    else:
        if isinstance(variables, str):
            selected = [item.strip() for item in re.split(r"[,，、;；\s]+", variables) if item.strip()]
        elif isinstance(variables, (list, tuple)):
            selected = [str(item).strip() for item in variables if str(item).strip()]
        else:
            raise AnalysisRequestInvalid("variables 必须是变量名数组")
        deduped: list[str] = []
        for item in selected:
            if item not in deduped:
                deduped.append(item)
        selected = deduped
    if len(selected) < 2:
        raise AnalysisRequestInvalid("相关分析至少需要两个变量")
    unknown = [name for name in selected if name not in wide]
    if unknown:
        raise AnalysisRequestInvalid("未知变量：" + "、".join(unknown))
    return selected


def correlation(
    wide: Mapping[str, Sequence],
    *,
    method: str = "pearson",
    variables=None,
    alternative: str = "two-sided",
    confidence: float = 95,
    exclude_incomplete: bool = True,
) -> dict:
    """相关矩阵（Pearson / Spearman）。

    r 与 p 直接调 scipy.stats.pearsonr / spearmanr（与 Prism 实测一致）；Pearson CI 用
    scipy 的 Fisher z 区间（confidence_interval）；Spearman CI 用 Fisher z + 方差
    1.06/(n−3)（Bonett–Wright 经验式，与 Prism 样本 24 逐位一致；n≤10 时仅近似，官网
    也注明仅 n>10 近似）。列表缺失：exclude_incomplete=True 时按全部选中变量 listwise
    删行，False 时按成对可用值。
    """
    method_key = str(method or "pearson").strip().lower()
    aliases = {"parametric": "pearson", "nonparametric": "spearman"}
    method_key = aliases.get(method_key, method_key)
    if method_key not in {"pearson", "spearman"}:
        raise AnalysisRequestInvalid("相关方法只能是 pearson 或 spearman")
    alt = str(alternative or "two-sided").strip().lower()
    alt_aliases = {"two_tailed": "two-sided", "two_tail": "two-sided", "双侧": "two-sided"}
    alt = alt_aliases.get(alt, alt)
    if alt not in {"two-sided", "less", "greater"}:
        raise AnalysisRequestInvalid("alternative 只能是 two-sided / less / greater")
    try:
        conf = float(confidence)
    except (TypeError, ValueError):
        raise AnalysisRequestInvalid(f"confidence 必须是数字：{confidence!r}") from None
    if not (0 < conf < 100):
        raise AnalysisRequestInvalid("confidence 必须在 0 到 100 之间")
    alpha = 1.0 - conf / 100.0
    selected = _variable_selection(wide, variables)
    columns = {name: _clean_variable_values(wide[name]) for name in selected}
    n_max = max(len(values) for values in columns.values())
    for name in selected:
        available = [value for value in columns[name] if value is not None]
        if len(available) < 3:
            raise AnalysisRequestInvalid(f"变量 {name!r} 的有效数据少于 3 个")
        if float(np.ptp(available)) == 0.0:
            raise AnalysisRequestInvalid(f"变量 {name!r} 为常量列，无法计算相关系数")

    def present(name: str, position: int) -> bool:
        values = columns[name]
        return position < len(values) and values[position] is not None

    k = len(selected)
    matrix_r: list[list[float | None]] = [[None] * k for _ in range(k)]
    matrix_p: list[list[float | None]] = [[None] * k for _ in range(k)]
    matrix_n: list[list[int | None]] = [[None] * k for _ in range(k)]
    pairs: list[dict] = []
    warnings: list[str] = []
    for i, left_name in enumerate(selected):
        assigned = [value for value in columns[left_name] if value is not None]
        matrix_r[i][i] = 1.0
        matrix_p[i][i] = 0.0
        matrix_n[i][i] = len(assigned)
        for j in range(i + 1, k):
            right_name = selected[j]
            positions: list[int] = []
            for position in range(n_max):
                if exclude_incomplete:
                    if all(present(name, position) for name in selected):
                        positions.append(position)
                elif present(left_name, position) and present(right_name, position):
                    positions.append(position)
            if len(positions) < 3:
                raise AnalysisRequestInvalid(
                    f"变量 {left_name!r} 与 {right_name!r} 的成对有效数据少于 3 个"
                )
            xs = np.array([columns[left_name][pos] for pos in positions], dtype=float)
            ys = np.array([columns[right_name][pos] for pos in positions], dtype=float)
            if float(np.ptp(xs)) == 0.0 or float(np.ptp(ys)) == 0.0:
                raise AnalysisRequestInvalid(
                    f"变量 {left_name!r} 或 {right_name!r} 在成对样本里为常量，无法计算相关"
                )
            if method_key == "pearson":
                result = stats.pearsonr(xs, ys, alternative=alt)
                r = float(result.statistic)
                p_value = _finite_or_none(result.pvalue)
                if abs(r) >= 1.0 - 1e-15:
                    ci_low = ci_high = r
                else:
                    interval = result.confidence_interval(confidence_level=conf / 100.0)
                    ci_low = float(interval.low)
                    ci_high = float(interval.high)
            else:
                result = stats.spearmanr(xs, ys, alternative=alt)
                r = float(result.statistic)
                p_value = _finite_or_none(result.pvalue)
                n_pair = len(xs)
                if abs(r) >= 1.0 - 1e-15:
                    ci_low = ci_high = r
                elif n_pair > 3:
                    z_value = math.atanh(r)
                    zcrit = float(stats.norm.ppf(1.0 - alpha / 2.0))
                    se_z = math.sqrt(1.06 / (n_pair - 3))
                    ci_low = math.tanh(z_value - zcrit * se_z)
                    ci_high = math.tanh(z_value + zcrit * se_z)
                    if n_pair <= 10:
                        warnings.append(
                            f"Spearman CI（{left_name}–{right_name}）n={n_pair}≤10，Fisher z 仅近似"
                        )
                else:
                    ci_low = ci_high = None
                    warnings.append(f"Spearman CI（{left_name}–{right_name}）n≤3 不可计算")
            pairs.append(
                {
                    "left": left_name,
                    "right": right_name,
                    "n": len(xs),
                    "r": r,
                    "r2": r * r,
                    "p_value": p_value,
                    "ci_low": ci_low,
                    "ci_high": ci_high,
                }
            )
            matrix_r[i][j] = matrix_r[j][i] = r
            matrix_p[i][j] = matrix_p[j][i] = p_value
            matrix_n[i][j] = matrix_n[j][i] = len(xs)
    return {
        "method": method_key,
        "variables": selected,
        "alternative": alt,
        "confidence": conf,
        "alpha": alpha,
        "exclude_incomplete": bool(exclude_incomplete),
        "pairs": pairs,
        "matrix_r": matrix_r,
        "matrix_p": matrix_p,
        "matrix_n": matrix_n,
        "notes": [
            "Pearson CI 用 Fisher z（scipy.stats.pearsonr.confidence_interval）；"
            "Spearman CI 用 Fisher z、方差 1.06/(n−3)（Bonett–Wright，n>10 才建议使用）"
        ],
        "warnings": warnings,
    }


def _fisher_exact_rxc(table, alternative: str = "two-sided") -> tuple[float, float | None]:
    """Fisher 精确检验：2×2 走 scipy.stats.fisher_exact；R×C 用 Freeman–Halton 精确枚举。

    2×2 的 p 与 Prism 逐位一致；R×C（如 2×3）对固定边际的列联表按多元超几何概率
    精确求和（P(table) ≤ P(observed) 的表累加），与 Prism 的 FISHER_EXACT_TEST 结果一致。
    表数上限 2,000,000 防爆；超出报可读错误（可用卡方近似）。
    """
    arr = np.asarray(table, dtype=float)
    if arr.ndim != 2 or min(arr.shape) < 2:
        raise AnalysisRequestInvalid("列联表至少需要 2 行 × 2 列")
    if np.any(arr < 0):
        raise AnalysisRequestInvalid("列联表计数不能为负")
    if np.any(np.abs(arr - np.round(arr)) > 1e-9):
        raise AnalysisRequestInvalid("Fisher 精确检验要求非负整数计数")
    arr = np.round(arr).astype(int)
    if arr.shape == (2, 2):
        result = stats.fisher_exact(arr, alternative=alternative)
        odds = float(result.statistic)
        return float(result.pvalue), (odds if math.isfinite(odds) else None)
    if alternative != "two-sided":
        raise AnalysisRequestInvalid("R×C Fisher 精确检验只支持双侧（two-sided）")
    row_sums = arr.sum(axis=1)
    col_sums = arr.sum(axis=0)
    total = int(arr.sum())
    if total <= 0:
        raise AnalysisRequestInvalid("列联表总计数为 0")
    const_log = (
        sum(gammaln(int(x) + 1) for x in row_sums)
        + sum(gammaln(int(x) + 1) for x in col_sums)
        - gammaln(total + 1)
    )

    def log_prob(rows_list) -> float:
        lp = const_log
        for row in rows_list:
            lp -= sum(gammaln(int(x) + 1) for x in row)
        return lp

    obs_lp = log_prob(arr)
    p_sum = 0.0
    tables_seen = 0
    row_count, col_count = arr.shape
    remaining_cols = col_sums.astype(int).copy()
    chosen: list[np.ndarray] = []
    cap = 2_000_000

    def recurse(row_index: int) -> None:
        nonlocal p_sum, tables_seen
        if tables_seen > cap:
            raise AnalysisRequestInvalid("R×C Fisher 精确枚举表数超过上限，请改用卡方近似")
        if row_index == row_count - 1:
            last_row = remaining_cols.copy()
            if np.any(last_row < 0) or int(last_row.sum()) != int(row_sums[row_index]):
                return
            chosen.append(last_row)
            lp = log_prob(chosen)
            tables_seen += 1
            prob = math.exp(lp)
            if lp <= obs_lp + 1e-9:
                p_sum += prob
            chosen.pop()
            return
        partial: list[int] = []

        def compose(col_index: int, remain: int) -> None:
            if col_index == col_count - 1:
                if 0 <= remain <= int(remaining_cols[col_index]):
                    row = np.array([*partial, remain], dtype=int)
                    for idx in range(col_count):
                        remaining_cols[idx] -= int(row[idx])
                    chosen.append(row)
                    recurse(row_index + 1)
                    chosen.pop()
                    for idx in range(col_count):
                        remaining_cols[idx] += int(row[idx])
                return
            upper = min(remain, int(remaining_cols[col_index]))
            for value in range(upper + 1):
                partial.append(value)
                compose(col_index + 1, remain - value)
                partial.pop()

        compose(0, int(row_sums[row_index]))

    recurse(0)
    return float(min(max(p_sum, 0.0), 1.0)), None


def _wilson_ci(count: float, total: float, alpha: float) -> tuple[float | None, float | None]:
    """Wilson score 比例的置信区间（statsmodels proportion_confint method='wilson'）。"""
    if total <= 0:
        return None, None
    low, high = proportion_confint(float(count), float(total), alpha=alpha, method="wilson")
    return float(low), float(high)


def contingency(
    row_labels: Sequence[str],
    col_labels: Sequence[str],
    matrix: Sequence[Sequence[float]],
    *,
    test: str = "chi_square",
    correction: bool = False,
    alternative: str = "two-sided",
    alpha: float = 0.05,
) -> dict:
    """列联表检验：Pearson χ²（scipy.stats.chi2_contingency）或 Fisher 精确检验。

    2×2 默认不做 Yates 校正（与 Prism CHI_SQUARE_TEST 实测 χ²=7.330316742081448 一致）；
    ``correction=True`` 只在 2×2 时应用 Yates。2×2 效应量：OR / RR / 风险差 / 归因危险度 /
    NNT / 敏感度 / 特异度 / PPV / NPV / LR+（点估计与 Prism 一致；区间：比例用 Wilson，
    OR/RR 用 statsmodels Table2x2 的 Woolf/log 区间，与 Prism 的 Baptista–Pike / Koopman
    精确区间不是同一算法，标为经验近似）。
    """
    labels_r = [str(item) for item in row_labels]
    labels_c = [str(item) for item in col_labels]
    arr = np.asarray(matrix, dtype=float)
    if arr.ndim != 2 or arr.shape != (len(labels_r), len(labels_c)):
        raise AnalysisRequestInvalid("列联表矩阵形状与行列标签不一致")
    if min(arr.shape) < 2:
        raise AnalysisRequestInvalid("列联表至少需要 2 行 × 2 列")
    if np.any(arr < 0) or np.any(~np.isfinite(arr)):
        raise AnalysisRequestInvalid("列联表计数必须是非负数字")
    if np.any(np.abs(arr - np.round(arr)) > 1e-9):
        raise AnalysisRequestInvalid("列联表计数必须是非负整数")
    if float(arr.sum()) <= 0:
        raise AnalysisRequestInvalid("列联表总计数为 0")
    if np.any(arr.sum(axis=1) <= 0) or np.any(arr.sum(axis=0) <= 0):
        raise AnalysisRequestInvalid("列联表行列合计必须为正")

    raw_test = str(test or "chi_square").strip().lower().replace("-", "_")
    test_aliases = {
        "chi_square": "chi_square",
        "chi2": "chi_square",
        "chi_square_test": "chi_square",
        "pearson": "chi_square",
        "fisher": "fisher",
        "fisher_exact": "fisher",
        "fisher_exact_test": "fisher",
    }
    if raw_test not in test_aliases:
        raise AnalysisRequestInvalid("test 只能是 chi_square 或 fisher")
    test_key = test_aliases[raw_test]
    alt = str(alternative or "two-sided").strip().lower()
    if alt not in {"two-sided", "less", "greater"}:
        raise AnalysisRequestInvalid("alternative 只能是 two-sided / less / greater")

    warnings: list[str] = []
    notes: list[str] = []
    data: dict = {
        "test": test_key,
        "row_labels": labels_r,
        "col_labels": labels_c,
        "observed": [[float(v) for v in row] for row in arr.tolist()],
        "n": float(arr.sum()),
        "alpha": float(alpha),
        "alternative": alt,
    }
    if test_key == "chi_square":
        use_correction = bool(correction) and arr.shape == (2, 2)
        chi2, p_value, df, expected = stats.chi2_contingency(
            arr, correction=use_correction, lambda_=None
        )
        data["chi_square"] = {
            "statistic": _finite_or_none(chi2),
            "df": int(df),
            "p_value": _finite_or_none(p_value),
            "yates_correction": bool(use_correction),
        }
        data["expected"] = [[float(v) for v in row] for row in expected.tolist()]
        if float(np.min(expected)) < 5.0:
            warnings.append("部分期望频数 < 5，卡方近似可能不稳，可改用 Fisher 精确检验")
        notes.append("Pearson χ² 由 scipy.stats.chi2_contingency 计算（2×2 默认不做 Yates 校正）")
    else:
        p_value, odds = _fisher_exact_rxc(arr, alternative=alt)
        data["fisher"] = {
            "p_value": _finite_or_none(p_value),
            "odds_ratio": _finite_or_none(odds) if odds is not None else None,
        }
        if arr.shape == (2, 2):
            notes.append("2×2 Fisher 精确检验由 scipy.stats.fisher_exact 计算")
        else:
            notes.append("R×C Fisher 精确检验用 Freeman–Halton 固定边际精确枚举（自写最小实现）")

    if arr.shape == (2, 2):
        a, b = float(arr[0, 0]), float(arr[0, 1])
        c, d = float(arr[1, 0]), float(arr[1, 1])
        r1, r2 = a + b, c + d
        col1, col2 = a + c, b + d
        total = r1 + r2

        def ratio(num: float, den: float) -> float | None:
            if den == 0:
                return None
            return _finite_or_none(num / den)

        odds_ratio = ratio(a * d, b * c)
        rr = ratio(a / r1 if r1 else float("nan"), c / r2 if r2 else float("nan"))
        risk_diff = _finite_or_none(a / r1 - c / r2) if r1 and r2 else None
        nnt = _finite_or_none(1.0 / abs(risk_diff)) if risk_diff not in (None, 0.0) else None
        sens = _finite_or_none(a / col1) if col1 else None
        spec = _finite_or_none(d / col2) if col2 else None
        ppv = _finite_or_none(a / r1) if r1 else None
        npv = _finite_or_none(d / r2) if r2 else None
        lr_pos = _finite_or_none(sens / (1.0 - spec)) if sens is not None and spec not in (None, 1.0) else None
        effects: dict = {
            "odds_ratio": {
                "estimate": odds_ratio,
                "lower": None,
                "upper": None,
                "ci_note": "Woolf/log 近似（statsmodels Table2x2）",
            },
            "relative_risk": {
                "estimate": rr,
                "lower": None,
                "upper": None,
                "ci_note": "log 近似（statsmodels Table2x2）",
            },
            "risk_difference": {
                "estimate": risk_diff,
                "lower": None,
                "upper": None,
                "ci_note": "未计算区间",
            },
            "attributable_risk": {"estimate": risk_diff},
            "nnt": {"estimate": nnt},
            "sensitivity": {"estimate": sens, "lower": None, "upper": None},
            "specificity": {"estimate": spec, "lower": None, "upper": None},
            "ppv": {"estimate": ppv, "lower": None, "upper": None},
            "npv": {"estimate": npv, "lower": None, "upper": None},
            "likelihood_ratio_positive": lr_pos,
        }
        try:
            table2 = Table2x2(arr)
            or_ci = table2.oddsratio_confint(alpha=alpha)
            rr_ci = table2.riskratio_confint(alpha=alpha)
            effects["odds_ratio"]["lower"] = _finite_or_none(or_ci[0])
            effects["odds_ratio"]["upper"] = _finite_or_none(or_ci[1])
            effects["relative_risk"]["lower"] = _finite_or_none(rr_ci[0])
            effects["relative_risk"]["upper"] = _finite_or_none(rr_ci[1])
        except Exception as exc:  # 零格等导致区间不可算
            warnings.append(f"OR/RR 区间不可计算：{exc}")
        for key, count, total_n in (
            ("sensitivity", a, col1),
            ("specificity", d, col2),
            ("ppv", a, r1),
            ("npv", d, r2),
        ):
            low, high = _wilson_ci(count, total_n, alpha)
            effects[key]["lower"] = low
            effects[key]["upper"] = high
        data["effect_sizes"] = effects
        notes.append(
            "2×2 效应量点估计与 Prism 一致；比例区间用 Wilson score，OR/RR 区间用 "
            "statsmodels Table2x2 的 Woolf/log 近似（Prism 用 Baptista–Pike / Koopman，"
            "标为经验近似）"
        )
    else:
        if test_key == "chi_square":
            chi2_value = data["chi_square"]["statistic"]
            total = float(arr.sum())
            expected_min = float(np.min(data["expected"]))
            # 关联强度（Prism Pro 字段，顺带给出）：Cramér's V、Phi。
            r_count, c_count = arr.shape
            denom = total * max(min(r_count - 1, c_count - 1), 1)
            cramers_v = math.sqrt(chi2_value / denom) if chi2_value is not None and denom > 0 else None
            data["association"] = {
                "cramers_v": _finite_or_none(cramers_v) if cramers_v is not None else None,
                "min_expected": expected_min,
            }
    data["warnings"] = warnings
    data["notes"] = notes
    return data


def _auc_wilson_brown_se(positive: np.ndarray, negative: np.ndarray, auc: float) -> float:
    """Wilson/Brown 口径的 AUC 标准误（自写最小闭式，seed 12 逐位一致）。

    经验 Hanley–McNeil 方差：
    SE² = [A(1−A) + (n₁−1)(Q₁−A²) + (n₂−1)(Q₂−A²)] / (n₁ n₂)，
    其中 Q₁ = mean_neg(P(pos>neg)+0.5·P(=))²，Q₂ = mean_pos(P(pos>neg)+0.5·P(=))²。
    与 GraphPad 文档所称 Wilson/Brown 方法在 seed 12（n₁=n₂=20）与 Prism 15 位一致；
    预测概率有并列时与 Prism 内部实现可能有细微差异（经验近似）。
    """
    n1 = len(positive)
    n2 = len(negative)
    if n1 == 0 or n2 == 0:
        return float("nan")
    s = (positive[:, None] > negative[None, :]).astype(float) + 0.5 * (
        positive[:, None] == negative[None, :]
    )
    q_neg = s.mean(axis=0)  # 每个阴性样本的平均
    q_pos = s.mean(axis=1)  # 每个阳性样本的平均
    q1 = float(np.mean(q_neg ** 2))
    q2 = float(np.mean(q_pos ** 2))
    var = (
        auc * (1.0 - auc)
        + (n1 - 1) * (q1 - auc * auc)
        + (n2 - 1) * (q2 - auc * auc)
    ) / (n1 * n2)
    return math.sqrt(max(var, 0.0))


def _auc_delong_se(positive: np.ndarray, negative: np.ndarray) -> float:
    """DeLong 标准误（scipy/statsmodels 无 ROC 包，用标准 U-统计量方差闭式）。"""
    n1 = len(positive)
    n2 = len(negative)
    s = (positive[:, None] > negative[None, :]).astype(float) + 0.5 * (
        positive[:, None] == negative[None, :]
    )
    v_pos = s.mean(axis=1)
    v_neg = s.mean(axis=0)
    if n1 < 2 or n2 < 2:
        return float("nan")
    var = float(np.var(v_pos, ddof=1)) / n1 + float(np.var(v_neg, ddof=1)) / n2
    return math.sqrt(max(var, 0.0))


def _auc_hanley_mcneil_se(positive: np.ndarray, negative: np.ndarray, auc: float) -> float:
    """Hanley–McNeil 1982 指数近似 SE（备选口径）。"""
    n1 = len(positive)
    n2 = len(negative)
    q1 = auc / (2.0 - auc)
    q2 = 2.0 * auc * auc / (1.0 + auc)
    var = (
        auc * (1.0 - auc)
        + (n1 - 1) * (q1 - auc * auc)
        + (n2 - 1) * (q2 - auc * auc)
    ) / (n1 * n2)
    return math.sqrt(max(var, 0.0))


def roc_curve(
    negative: Sequence[float],
    positive: Sequence[float],
    *,
    negative_group: str = "",
    positive_group: str = "",
    report_results_as: str = "percentage",
    ci_method: str = "wilson_brown",
    confidence: float = 95,
) -> dict:
    """ROC 曲线（AUC / SE / CI / 阈值表）。

    AUC = Mann–Whitney U/(n₁·n₀)（含 0.5 tie）；p 用
    scipy.stats.mannwhitneyu(method='asymptotic', use_continuity=False)
    （与 Prism seed 12 的 p=6.450519799611077e-07 一致；精确置换 p 不采用）。
    SE/CI：ci_method=wilson_brown（默认，经验 Hanley–McNeil 方差 + 正态 Wald；seed 12
    与 Prism 一致）/ delong / hanley_mcneil。AUC<0.5 时交换两组并置 is_swapped=true。
    阈值表：合并样本排序后依次取「观测值、相邻中点、观测值…」，按 score ≥ 阈值判阳性，
    敏感度/特异度按 Prism 的百分比或小数输出；敏感度/特异度的 CI 用 Wilson score
    （自写最小实现经 statsmodels proportion_confint method='wilson'；上界口径与 Prism
    的 Wilson/Brown 在极端比例略有差异，标为经验近似）。
    """
    neg = np.asarray([float(v) for v in negative], dtype=float)
    pos = np.asarray([float(v) for v in positive], dtype=float)
    if len(neg) < 2 or len(pos) < 2:
        raise AnalysisRequestInvalid("ROC 每组至少需要 2 个数值")
    if np.any(~np.isfinite(neg)) or np.any(~np.isfinite(pos)):
        raise AnalysisRequestInvalid("ROC 输入含非有限数值")
    combined = np.concatenate([pos, neg])
    if float(np.ptp(combined)) == 0.0:
        raise AnalysisRequestInvalid("两组数值全部相同（常量），无法计算 ROC")
    try:
        conf = float(confidence)
    except (TypeError, ValueError):
        raise AnalysisRequestInvalid(f"confidence 必须是数字：{confidence!r}") from None
    if not (0 < conf < 100):
        raise AnalysisRequestInvalid("confidence 必须在 0 到 100 之间")
    alpha = 1.0 - conf / 100.0
    method_key = str(ci_method or "wilson_brown").strip().lower().replace("-", "_")
    aliases = {
        "wilson_brown": "wilson_brown",
        "wilsonbrown": "wilson_brown",
        "delong": "delong",
        "hanley_mcneil": "hanley_mcneil",
        "hanleymcneil": "hanley_mcneil",
    }
    if method_key not in aliases:
        raise AnalysisRequestInvalid("ci_method 只能是 wilson_brown / delong / hanley_mcneil")
    method_key = aliases[method_key]
    as_key = str(report_results_as or "percentage").strip().lower()
    if as_key in {"percent", "percentage", "%"}:
        as_key = "percentage"
    elif as_key in {"decimal", "fraction", "proportion"}:
        as_key = "decimal"
    else:
        raise AnalysisRequestInvalid("report_results_as 只能是 percentage 或 decimal")

    neg_label = str(negative_group or "").strip()
    pos_label = str(positive_group or "").strip()
    is_swapped = False

    def compute_auc(p_arr: np.ndarray, n_arr: np.ndarray) -> float:
        s = (p_arr[:, None] > n_arr[None, :]).astype(float) + 0.5 * (
            p_arr[:, None] == n_arr[None, :]
        )
        return float(s.mean())

    auc = compute_auc(pos, neg)
    if auc < 0.5:
        pos, neg = neg, pos
        pos_label, neg_label = neg_label, pos_label
        is_swapped = True
        auc = compute_auc(pos, neg)

    u_result = stats.mannwhitneyu(
        pos, neg, alternative="two-sided", method="asymptotic", use_continuity=False
    )
    # Prism 的 ROC p 用 Mann–Whitney 正态近似：无连续性校正、无并列（tie）校正
    # （seed 12 无并列与 seed 07 预测概率有并列均逐位一致）；U 来自 scipy。
    u_stat = float(u_result.statistic)
    null_mean = len(pos) * len(neg) / 2.0
    null_sd = math.sqrt(len(pos) * len(neg) * (len(pos) + len(neg) + 1) / 12.0)
    z_null = abs(u_stat - null_mean) / null_sd if null_sd > 0 else 0.0
    p_value = _finite_or_none(2.0 * stats.norm.sf(z_null))
    if method_key == "wilson_brown":
        se = _auc_wilson_brown_se(pos, neg, auc)
    elif method_key == "delong":
        se = _auc_delong_se(pos, neg)
    else:
        se = _auc_hanley_mcneil_se(pos, neg, auc)
    se_value = _finite_or_none(se)
    zcrit = float(stats.norm.ppf(1.0 - alpha / 2.0))
    if se_value is None:
        ci_low = ci_high = None
    else:
        ci_low = max(0.0, auc - zcrit * se_value)
        ci_high = min(1.0, auc + zcrit * se_value)

    all_scores = np.sort(np.unique(np.concatenate([pos, neg])))
    thresholds: list[float] = []
    for idx, value in enumerate(all_scores):
        thresholds.append(float(value))
        if idx + 1 < len(all_scores):
            thresholds.append(float((value + all_scores[idx + 1]) / 2.0))
    scale = 100.0 if as_key == "percentage" else 1.0
    threshold_rows: list[dict] = []
    best_row: dict | None = None
    best_youden = -math.inf
    n1, n2 = len(pos), len(neg)
    for threshold in thresholds:
        true_pos = int(np.sum(pos >= threshold))
        true_neg = int(np.sum(neg < threshold))
        sens = true_pos / n1
        spec = true_neg / n2
        if sens <= 0.0 or spec >= 1.0:
            # 与 Prism 口径一致：极值阈值处若分母为 0 则 LR 记 null（Prism 在 spec=0 时给 1.0）
            lr = sens / (1.0 - spec) if (1.0 - spec) > 0 else None
        else:
            lr = sens / (1.0 - spec)
        sens_low, sens_high = _wilson_ci(true_pos, n1, alpha)
        spec_low, spec_high = _wilson_ci(true_neg, n2, alpha)
        youden = sens + spec - 1.0
        row = {
            "threshold": threshold,
            "sensitivity": sens * scale,
            "specificity": spec * scale,
            "sensitivity_ci_lower": None if sens_low is None else sens_low * scale,
            "sensitivity_ci_upper": None if sens_high is None else sens_high * scale,
            "specificity_ci_lower": None if spec_low is None else spec_low * scale,
            "specificity_ci_upper": None if spec_high is None else spec_high * scale,
            "likelihood_ratio": _finite_or_none(lr) if lr is not None else None,
            "youden": youden,
        }
        threshold_rows.append(row)
        if youden > best_youden:
            best_youden = youden
            best_row = row

    as_percent = as_key == "percentage"
    result: dict = {
        "test": "roc",
        "ci_method": method_key,
        "report_results_as": as_key,
        "confidence": conf,
        "alpha": alpha,
        "negative_group": neg_label,
        "positive_group": pos_label,
        "n_negative": n2,
        "n_positive": n1,
        "area": auc,
        "auc": auc,
        "se": se_value,
        "ci": {"lower": ci_low, "upper": ci_high, "level": conf},
        "ci_low": ci_low,
        "ci_high": ci_high,
        "p_value": p_value,
        "is_swapped": is_swapped,
        "youden_best": best_row,
        "thresholds": threshold_rows,
        "notes": [
            "AUC=Mann–Whitney U/(n₁n₀)（0.5 tie）；p=渐近 Mann–Whitney（无连续性校正）；",
            "wilson_brown SE 为 Wilson/Brown 经验 Hanley–McNeil 方差（自写最小闭式，"
            "seed 12 与 Prism 一致）；阈值表敏感度/特异度 CI 用 Wilson score（经验近似）",
        ],
        "warnings": [],
    }
    if as_percent and best_row is not None:
        result["youden_best"] = best_row
    return result


def bland_altman(
    pairs: Sequence[tuple[float, float]],
    *,
    method_a_series: str = "",
    method_b_series: str = "",
    difference_order: str = "a_minus_b",
    confidence: float = 95,
) -> dict:
    """Bland–Altman 一致性：bias、SD、95% 一致性限（LoA）。

    d = A−B（或 B−A）；bias=mean(d)，sd=样本 SD(ddof=1)；LoA=bias±1.96·sd（95% 时用
    1.96，与 Prism seed 13 逐位一致：bias=-1.5708, sd=3.96472878, LoA ±7.77086889）。
    其他置信水平用正态分位数。附加 bias 的 t 区间与 LoA 的近似区间（Bland–Altman
    1986 公式，标经验近似）。
    """
    data_pairs = [(float(a), float(b)) for a, b in pairs]
    if len(data_pairs) < 2:
        raise AnalysisRequestInvalid("Bland–Altman 至少需要 2 对数据")
    order = str(difference_order or "a_minus_b").strip().lower().replace("-", "_")
    if order in {"a_minus_b", "a_b", "ab"}:
        sign = 1.0
    elif order in {"b_minus_a", "b_a", "ba"}:
        sign = -1.0
    else:
        raise AnalysisRequestInvalid("difference_order 只能是 a_minus_b 或 b_minus_a")
    try:
        conf = float(confidence)
    except (TypeError, ValueError):
        raise AnalysisRequestInvalid(f"confidence 必须是数字：{confidence!r}") from None
    if not (0 < conf < 100):
        raise AnalysisRequestInvalid("confidence 必须在 0 到 100 之间")
    alpha = 1.0 - conf / 100.0
    a_vals = np.array([pair[0] for pair in data_pairs])
    b_vals = np.array([pair[1] for pair in data_pairs])
    diffs = sign * (a_vals - b_vals)
    n = len(diffs)
    bias = float(np.mean(diffs))
    sd = float(np.std(diffs, ddof=1))
    if sd == 0.0:
        raise AnalysisRequestInvalid("所有差值完全相同（SD=0），无法计算一致性限")
    if abs(conf - 95.0) < 1e-9:
        factor = 1.96
    else:
        factor = float(stats.norm.ppf(1.0 - alpha / 2.0))
    lower = bias - factor * sd
    upper = bias + factor * sd
    se_bias = sd / math.sqrt(n)
    tcrit = float(stats.t.ppf(1.0 - alpha / 2.0, n - 1))
    bias_ci_low = bias - tcrit * se_bias
    bias_ci_high = bias + tcrit * se_bias
    # Bland & Altman (1986) 推荐的一致性限近似区间（经验近似）
    se_loa = sd * math.sqrt(1.0 / n + (factor * factor) / (2.0 * (n - 1)))
    loa_ci_low = lower - tcrit * se_loa
    loa_ci_high = upper + tcrit * se_loa
    if sign < 0:
        method_a_series, method_b_series = method_b_series, method_a_series
    return {
        "test": "bland_altman",
        "method_a_series": str(method_a_series or ""),
        "method_b_series": str(method_b_series or ""),
        "difference_order": "a_minus_b" if sign > 0 else "b_minus_a",
        "n": n,
        "bias": bias,
        "sd": sd,
        "factor": factor,
        "lower": lower,
        "upper": upper,
        "ci": {"lower": lower, "upper": upper, "level": conf},
        "ci_low": lower,
        "ci_high": upper,
        "bias_ci": {"lower": bias_ci_low, "upper": bias_ci_high, "level": conf},
        "loa_ci": {
            "lower": loa_ci_low,
            "upper": loa_ci_high,
            "level": conf,
            "approx": True,
            "note": "Bland–Altman 1986 SE(LoA)=sd·√(1/n + 1.96²/(2(n−1)))（经验近似）",
        },
        "alpha": alpha,
        "confidence": conf,
        "warnings": [],
        "notes": [
            "d=A−B；bias=mean(d)；SD 用 ddof=1；95% LoA=bias±1.96·SD（Prism seed 13 逐位一致）"
        ],
    }


def identify_outliers(
    groups: Mapping[str, Sequence[float]],
    *,
    method: str = "rout",
    alpha: float = 0.05,
    q: float = 1.0,
    max_iterations: int = 10,
) -> dict:
    """离群值识别：ROUT（经验近似）/ Grubbs 单点 / 迭代 Grubbs。

    - Grubbs 单点：G=max|x−x̄|/s（s 用 ddof=1），临界值
      Gcrit=(n−1)/√n·√(t²/(n−2+t²))，t=t_{1−α/(2n), n−2}（闭式，与 Prism seed 16 一致）。
    - 迭代 Grubbs（GRUBBS_MULTIPLE）：每次删最大值后重算，直到 G≤Gcrit 或剩余 <3。
    - ROUT：已装库无现成实现，用 statsmodels RLM（Tukey biweight）+ Studentized 残差
      + Benjamini–Hochberg FDR（q%）近似（【经验近似】，Prism 精确算法未公开/未核）；
      seed 16（q=1.0, alpha=0.05）三组各检出 1 个离群值，与 Prism 总数 3 一致。
    拒算：任一组 n<3、方差为 0、alpha 不在 (0,1)、q 不在 (0,100)。
    """
    try:
        alpha_f = float(alpha)
    except (TypeError, ValueError):
        raise AnalysisRequestInvalid(f"alpha 必须是数字：{alpha!r}") from None
    if not (0 < alpha_f < 1):
        raise AnalysisRequestInvalid("alpha 必须在 0 到 1 之间")
    try:
        q_f = float(q)
    except (TypeError, ValueError):
        raise AnalysisRequestInvalid(f"q 必须是数字：{q!r}") from None
    if not (0 < q_f < 100):
        raise AnalysisRequestInvalid("q（ROUT 的 FDR 百分数）必须在 0 到 100 之间")
    try:
        max_iter = int(max_iterations)
    except (TypeError, ValueError):
        raise AnalysisRequestInvalid("max_iterations 必须是整数") from None
    if max_iter < 1:
        raise AnalysisRequestInvalid("max_iterations 至少为 1")
    raw_method = str(method or "rout").strip().lower().replace("-", "_").replace(" ", "_")
    method_aliases = {
        "rout": "rout",
        "grubbs": "grubbs",
        "grubbs_single": "grubbs",
        "grubbs_multiple": "grubbs_multiple",
        "grubbs_iterative": "grubbs_multiple",
        "iterative_grubbs": "grubbs_multiple",
        "iterativegrubbs": "grubbs_multiple",
    }
    if raw_method not in method_aliases:
        raise AnalysisRequestInvalid("method 只能是 rout / grubbs / grubbs_multiple")
    method_key = method_aliases[raw_method]
    display = {
        "rout": "ROUT",
        "grubbs": "Grubbs",
        "grubbs_multiple": "Iterative Grubbs",
    }[method_key]
    if not groups:
        raise AnalysisRequestInvalid("没有可检验的分组")

    def grubbs_critical(n_points: int) -> float:
        t_val = float(stats.t.ppf(1.0 - alpha_f / (2.0 * n_points), n_points - 2))
        return float((n_points - 1) / math.sqrt(n_points) * math.sqrt(t_val * t_val / (n_points - 2 + t_val * t_val)))

    results: list[dict] = []
    warnings: list[str] = []
    notes: list[str] = []
    if method_key == "rout":
        notes.append(
            "【经验近似】ROUT 用 statsmodels RLM（Tukey biweight）+ Studentized 残差 + "
            "BH-FDR(q%) 近似；Prism 精确 ROUT 算法未公开/未核"
        )
    for name, raw_values in groups.items():
        values = np.asarray([float(v) for v in raw_values], dtype=float)
        n = len(values)
        if n < 3:
            raise AnalysisRequestInvalid(f"组 {name!r} 只有 {n} 个点（至少 3 个）")
        if np.any(~np.isfinite(values)):
            raise AnalysisRequestInvalid(f"组 {name!r} 含非有限数值")
        mean = float(np.mean(values))
        sd = float(np.std(values, ddof=1))
        if sd == 0.0:
            raise AnalysisRequestInvalid(f"组 {name!r} 方差为 0（所有值相同），无法识别离群值")
        entry: dict = {
            "group": str(name),
            "point_count": n,
            "mean": mean,
            "sd": sd,
            "method": display,
        }
        if method_key == "grubbs":
            deviations = np.abs(values - mean)
            index = int(np.argmax(deviations))
            g_stat = float(deviations[index] / sd)
            g_crit = grubbs_critical(n)
            is_outlier = g_stat > g_crit
            entry.update(
                {
                    "grubbs_g": g_stat,
                    "grubbs_critical": g_crit,
                    "outlier_indices": [index] if is_outlier else [],
                    "outlier_values": [float(values[index])] if is_outlier else [],
                    "outlier_count": 1 if is_outlier else 0,
                }
            )
        elif method_key == "grubbs_multiple":
            remaining = list(range(n))
            removed: list[dict] = []
            steps: list[dict] = []
            for _ in range(max_iter):
                if len(remaining) < 3:
                    break
                subset = values[remaining]
                sub_mean = float(np.mean(subset))
                sub_sd = float(np.std(subset, ddof=1))
                if sub_sd == 0.0:
                    break
                deviations = np.abs(subset - sub_mean)
                local = int(np.argmax(deviations))
                g_stat = float(deviations[local] / sub_sd)
                g_crit = grubbs_critical(len(remaining))
                if g_stat <= g_crit:
                    break
                original_index = int(remaining.pop(local))
                removed.append(original_index)
                steps.append(
                    {
                        "n": len(remaining) + 1,
                        "grubbs_g": g_stat,
                        "grubbs_critical": g_crit,
                        "outlier_index": original_index,
                        "outlier_value": float(values[original_index]),
                    }
                )
            entry.update(
                {
                    "grubbs_critical": grubbs_critical(n),
                    "outlier_indices": removed,
                    "outlier_values": [float(values[idx]) for idx in removed],
                    "outlier_count": len(removed),
                    "steps": steps,
                }
            )
        else:  # rout
            design = np.ones((n, 1), dtype=float)
            try:
                rlm = sm.RLM(values, design, M=sm.robust.norms.TukeyBiweight()).fit()
                center = float(rlm.params[0])
                scale = float(rlm.scale)
                residuals = values - center
            except Exception as exc:
                raise AnalysisRequestInvalid(f"组 {name!r} 的 ROUT 稳健拟合失败：{exc}") from None
            if not math.isfinite(scale) or scale <= 0:
                med = float(np.median(values))
                mad = float(np.median(np.abs(values - med))) * 1.4826
                if mad <= 0:
                    raise AnalysisRequestInvalid(f"组 {name!r} 的稳健尺度为 0，无法计算 ROUT")
                center, scale = med, mad
                residuals = values - center
            t_stats = np.abs(residuals) / (scale * math.sqrt(1.0 - 1.0 / n))
            p_values = 2.0 * stats.t.sf(t_stats, df=n - 2)
            order = np.argsort(p_values)
            q_frac = q_f / 100.0
            kmax = 0
            for rank, idx in enumerate(order, start=1):
                if float(p_values[idx]) <= rank / n * q_frac:
                    kmax = rank
            outlier_indices = sorted(int(idx) for idx in order[:kmax])
            entry.update(
                {
                    "robust_center": center,
                    "robust_scale": scale,
                    "p_values": [float(p) for p in p_values.tolist()],
                    "outlier_indices": outlier_indices,
                    "outlier_values": [float(values[idx]) for idx in outlier_indices],
                    "outlier_count": len(outlier_indices),
                }
            )
        results.append(entry)
    out = {
        "test": "identify_outliers",
        "method": display,
        "method_key": method_key,
        "alpha": alpha_f,
        "q": q_f,
        "max_iterations": max_iter,
        "groups": results,
        "total_outlier_count": sum(item["outlier_count"] for item in results),
        "total_point_count": sum(item["point_count"] for item in results),
        "warnings": warnings,
        "notes": notes,
    }
    return out


def _profile_root(func, center: float, sign: int, init_step: float, limit: float = 200.0):
    """在 center 一侧寻找 func(v)=0 的第一个根（func(center)<0）。"""
    step = max(float(init_step), 1e-4)
    prev = float(center)
    for _ in range(80):
        current = prev + sign * step
        try:
            f_current = float(func(current))
        except (OverflowError, ValueError):
            f_current = -1.0
        if f_current >= 0.0:
            try:
                return float(brentq(func, min(prev, current), max(prev, current), xtol=1e-10))
            except ValueError:
                return None
        if abs(current - center) > limit:
            return None
        prev = current
        step *= 1.6
    return None


def simple_logistic_regression(
    x: Sequence[float],
    y: Sequence[float],
    *,
    alpha: float = 0.05,
    include_roc: bool = True,
) -> dict:
    """简单（单变量）logistic 回归：statsmodels Logit 拟合 + profile likelihood CI。

    拟合与 OR/伪 R²（r2CS / r2TJ）/ deviance / LR 检验用 statsmodels.api.Logit
    （与 Prism seed 07 一致：β₀=-3.39827, β₁=0.682258, r2CS=0.46189, r2TJ=0.52517,
    deviance=27.15225）。系数与「X when Y=50%」的 CI 用 profile likelihood（对 llf 反演
    χ²₁，scipy.optimize 一维嵌套优化）——与 Prism 的 profile CI 逐位一致；
    Wald z/p 也一并给出。X when Y=50% 的 SE 用 delta 法（与 Prism 逐位一致）。
    预测概率 ROC 的 AUC/CI 复用 roc_curve（Wilson/Brown 经验 SE）。
    """
    x_arr = np.asarray([float(v) for v in x], dtype=float)
    y_arr = np.asarray([float(v) for v in y], dtype=float)
    if len(x_arr) != len(y_arr):
        raise AnalysisRequestInvalid("X 与 Y 长度不一致")
    if len(x_arr) < 3:
        raise AnalysisRequestInvalid("简单逻辑回归至少需要 3 个观测")
    if np.any(~np.isfinite(x_arr)) or np.any(~np.isfinite(y_arr)):
        raise AnalysisRequestInvalid("输入含非有限数值")
    if not np.all(np.isin(y_arr, [0.0, 1.0])):
        raise AnalysisRequestInvalid("简单逻辑回归的 Y 必须是 0 / 1 二分类")
    if float(np.sum(y_arr == 1.0)) == 0 or float(np.sum(y_arr == 0.0)) == 0:
        raise AnalysisRequestInvalid("Y 必须同时包含 0 和 1 两类结果")
    if float(np.ptp(x_arr)) == 0.0:
        raise AnalysisRequestInvalid("X 为常量，无法拟合逻辑回归")
    try:
        alpha_f = float(alpha)
    except (TypeError, ValueError):
        raise AnalysisRequestInvalid(f"alpha 必须是数字：{alpha!r}") from None
    if not (0 < alpha_f < 1):
        raise AnalysisRequestInvalid("alpha 必须在 0 到 1 之间")
    level = (1.0 - alpha_f) * 100.0

    design = sm.add_constant(x_arr, has_constant="add")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            fitted = sm.Logit(y_arr, design).fit(disp=0, maxiter=200)
    except Exception as exc:
        raise AnalysisRequestInvalid(
            f"简单逻辑回归拟合失败（可能完全分离或共线）：{exc}"
        ) from None
    if not np.all(np.isfinite(fitted.params)):
        raise AnalysisRequestInvalid("简单逻辑回归拟合结果非有限（可能完全分离）")
    retvals = getattr(fitted, "mle_retvals", {}) or {}
    if retvals.get("converged") is False:
        raise AnalysisRequestInvalid("简单逻辑回归拟合未收敛（数据可能完全分离或共线）")
    beta = np.asarray(fitted.params, dtype=float)
    se = np.asarray(fitted.bse, dtype=float)
    if not np.all(np.isfinite(se)) or np.any(se > 1e6):
        raise AnalysisRequestInvalid(
            "简单逻辑回归标准误异常（数据可能完全分离或共线），无法给出可靠区间"
        )
    cov = np.asarray(fitted.cov_params(), dtype=float)
    ll_max = float(fitted.llf)
    ll_null = float(fitted.llnull)
    n = len(x_arr)
    crit = float(stats.chi2.ppf(1.0 - alpha_f, 1))
    zcrit = float(stats.norm.ppf(1.0 - alpha_f / 2.0))

    def best_ll_fixed(j: int, value: float) -> float:
        other = 1 - j

        def nll(other_value: float) -> float:
            b = [value if j == 0 else other_value, other_value if j == 0 else value]
            eta = b[0] + b[1] * x_arr
            return float(np.sum(np.logaddexp(0.0, eta) - y_arr * eta))

        result = minimize_scalar(nll, bounds=(-100.0, 100.0), method="bounded", options={"xatol": 1e-10})
        return -float(result.fun)

    def profile_ci(j: int) -> tuple[float | None, float | None]:
        def f(value: float) -> float:
            return 2.0 * (ll_max - best_ll_fixed(j, value)) - crit

        low = _profile_root(f, float(beta[j]), -1, float(se[j]) * 0.5)
        high = _profile_root(f, float(beta[j]), 1, float(se[j]) * 0.5)
        return low, high

    profile_bounds = [profile_ci(0), profile_ci(1)]
    coefficients: dict[str, dict] = {}
    for j, name in ((0, "intercept"), (1, "slope")):
        ci_low, ci_high = profile_bounds[j]
        if ci_low is None or ci_high is None:
            ci_low = float(beta[j] - zcrit * se[j])
            ci_high = float(beta[j] + zcrit * se[j])
            ci_method = "wald (profile 边界未收敛)"
        else:
            ci_method = "profile_likelihood"
        wald_z = float(beta[j] / se[j]) if se[j] > 0 else None
        wald_p = float(2.0 * stats.norm.sf(abs(wald_z))) if wald_z is not None else None
        coefficients[name] = {
            "estimate": float(beta[j]),
            "se": float(se[j]),
            "z": _finite_or_none(wald_z) if wald_z is not None else None,
            "p_value_wald": _finite_or_none(wald_p) if wald_p is not None else None,
            "ci_lower": _finite_or_none(ci_low),
            "ci_upper": _finite_or_none(ci_high),
            "ci": {
                "lower": _finite_or_none(ci_low),
                "upper": _finite_or_none(ci_high),
                "level": level,
                "method": ci_method,
            },
        }
    lr_stat = 2.0 * (ll_max - ll_null)
    lr_p = float(stats.chi2.sf(lr_stat, 1))
    coefficients["slope"]["significance_test"] = {
        "statistic": float(lr_stat),
        "df": 1,
        "p_value": _finite_or_none(lr_p),
    }
    odds_ratios = {
        name: {
            "estimate": _finite_or_none(math.exp(float(coefficients[name]["estimate"]))),
            "ci_lower": _finite_or_none(
                math.exp(float(coefficients[name]["ci_lower"]))
            ) if coefficients[name]["ci_lower"] is not None else None,
            "ci_upper": _finite_or_none(
                math.exp(float(coefficients[name]["ci_upper"]))
            ) if coefficients[name]["ci_upper"] is not None else None,
        }
        for name in ("intercept", "slope")
    }
    predictions = fitted.predict(design)
    y1 = predictions[y_arr == 1.0]
    y0 = predictions[y_arr == 0.0]
    r2_tj = float(np.mean(y1) - np.mean(y0))
    r2_cs = float(1.0 - math.exp(2.0 * (ll_null - ll_max) / n))
    denom = 1.0 - math.exp(2.0 * ll_null / n)
    r2_n = float(r2_cs / denom) if denom != 0 else None

    # X when Y=50%：-β0/β1；SE 用 delta 法（Prism 一致）；CI 用 profile likelihood。
    b0, b1 = float(beta[0]), float(beta[1])
    x50 = -b0 / b1 if b1 != 0 else None
    if x50 is not None:
        var_x50 = (
            float(cov[0, 0]) + x50 * x50 * float(cov[1, 1]) + 2.0 * x50 * float(cov[0, 1])
        ) / (b1 * b1)
        se_x50 = math.sqrt(max(var_x50, 0.0))

        def best_ll_x50(value: float) -> float:
            span = max(abs(b1), 0.1) * 50.0

            def nll(slope_value: float) -> float:
                eta = slope_value * (x_arr - value)
                return float(np.sum(np.logaddexp(0.0, eta) - y_arr * eta))

            result = minimize_scalar(
                nll, bounds=(b1 - span, b1 + span), method="bounded", options={"xatol": 1e-10}
            )
            return -float(result.fun)

        def f_x50(value: float) -> float:
            return 2.0 * (ll_max - best_ll_x50(value)) - crit

        x50_low = _profile_root(f_x50, x50, -1, max(se_x50, 0.1))
        x50_high = _profile_root(f_x50, x50, 1, max(se_x50, 0.1))
        x50_ci_method = "profile_likelihood"
        if x50_low is None or x50_high is None:
            x50_low = x50 - zcrit * se_x50
            x50_high = x50 + zcrit * se_x50
            x50_ci_method = "wald (profile 边界未收敛)"
        x50_payload = {
            "estimate": float(x50),
            "se": _finite_or_none(se_x50),
            "ci_lower": _finite_or_none(x50_low),
            "ci_upper": _finite_or_none(x50_high),
            "ci_method": x50_ci_method,
        }
    else:
        x50_payload = None

    equation = f"log odds = {b0:.4g}" + (
        f"+{b1:.4g}*X" if b1 >= 0 else f"{b1:.4g}*X"
    )
    data: dict = {
        "test": "simple_logistic_regression",
        "alpha": alpha_f,
        "equation": equation,
        "coefficients": coefficients,
        "odds_ratios": odds_ratios,
        "likelihood_ratio_test": {
            "statistic": float(lr_stat),
            "df": 1,
            "p_value": _finite_or_none(lr_p),
        },
        "goodness_of_fit": {
            "llf": float(ll_max),
            "llnull": float(ll_null),
            "deviance": float(-2.0 * ll_max),
            "r2_cs": _finite_or_none(r2_cs),
            "r2_tj": _finite_or_none(r2_tj),
            "r2_n": _finite_or_none(r2_n) if r2_n is not None else None,
            "aic": _finite_or_none(fitted.aic),
            "bic": _finite_or_none(fitted.bic),
        },
        "x_when_y50": x50_payload,
        "data_summary": {
            "rows_analyzed": n,
            "outcome1_count": int(np.sum(y_arr == 1.0)),
            "outcome0_count": int(np.sum(y_arr == 0.0)),
            "par_total": 2,
        },
        "warnings": [],
        "notes": [
            "拟合/OR/伪 R²/deviance/LR 检验由 statsmodels.api.Logit 提供；"
            "系数与 X when Y=50% 的 CI 用 profile likelihood（χ²₁ 反演），与 Prism 对齐；"
            "X when Y=50% 的 SE 用 delta 法"
        ],
    }
    if include_roc:
        if np.ptp(predictions) > 0:
            roc = roc_curve(
                predictions[y_arr == 0.0],
                predictions[y_arr == 1.0],
                negative_group="0",
                positive_group="1",
                report_results_as="decimal",
                ci_method="wilson_brown",
                confidence=level,
            )
            data["roc_analysis"] = {
                "status": "VALID",
                "area": roc["area"],
                "se": roc["se"],
                "ci": roc["ci"],
                "p_value": roc["p_value"],
                "ci_method": roc["ci_method"],
                "note": "预测概率 ROC；SE 用 Wilson/Brown 经验 Hanley–McNeil 方差（经验近似）",
            }
        else:
            data["warnings"].append("预测概率为常量，未生成 ROC 分析")
    return data


def deming_regression(
    x: Sequence[float],
    y: Sequence[float],
    *,
    sd_type: str = "equal_sd",
    x_sd: float = 1.0,
    y_sd: float = 1.0,
    alpha: float = 0.05,
    y_ci: bool = False,
    y_ci_x: float = 0.0,
) -> dict:
    """Deming（Model II）回归：闭式斜率/截距 + jackknife 标准误与 CI。

    闭式（已装库无 Deming 实现，最小自写，与 Prism seed 19 逐位一致）：
    λ=(y_sd/x_sd)²（equal_sd 时 λ=1）；
    b=(Syy−λSxx+√((Syy−λSxx)²+4λSxy²))/(2Sxy)，a=ȳ−b·x̄。
    SE 用留一 jackknife：SE=√((n−1)/n·Σ(θᵢ−θ̄*)²)，CI=θ±t_{1−α/2,n−2}·SE
    （与 Prism 一致：slope SE 0.0645175 / CI 0.84267–1.11376；Y 截距 CI 1.87941–14.62510）。
    拟合优度沿用 Prism 字段：lfv = OLS 残差平方和 Syy−Sxy²/Sxx，syx=√(lfv/(n−2))，
    r²=Sxy²/(Sxx·Syy)，Slope 的 F 与 p 用 r² 口径 F=(r²/(1−r²))(n−2)（与 Prism 一致）。
    Y 预测区间（y_ci）用 jackknife SE（【经验近似】）。
    """
    x_arr = np.asarray([float(v) for v in x], dtype=float)
    y_arr = np.asarray([float(v) for v in y], dtype=float)
    if len(x_arr) != len(y_arr):
        raise AnalysisRequestInvalid("X 与 Y 长度不一致")
    n = len(x_arr)
    if n < 3:
        raise AnalysisRequestInvalid("Deming 回归至少需要 3 个点")
    if np.any(~np.isfinite(x_arr)) or np.any(~np.isfinite(y_arr)):
        raise AnalysisRequestInvalid("输入含非有限数值")
    if float(np.ptp(x_arr)) == 0.0:
        raise AnalysisRequestInvalid("X 为常量，无法拟合 Deming 回归")
    try:
        alpha_f = float(alpha)
    except (TypeError, ValueError):
        raise AnalysisRequestInvalid(f"alpha 必须是数字：{alpha!r}") from None
    if not (0 < alpha_f < 1):
        raise AnalysisRequestInvalid("alpha 必须在 0 到 1 之间")
    raw_sd = str(sd_type or "equal_sd").strip().lower().replace("-", "_")
    sd_aliases = {
        "equal_sd": "equal_sd",
        "equal": "equal_sd",
        "ratio": "ratio",
        "from_replicates": "from_replicates",
        "replicates": "from_replicates",
    }
    if raw_sd not in sd_aliases:
        raise AnalysisRequestInvalid("sd_type 只能是 equal_sd / ratio / from_replicates")
    sd_key = sd_aliases[raw_sd]
    try:
        x_sd_f = float(x_sd)
        y_sd_f = float(y_sd)
    except (TypeError, ValueError):
        raise AnalysisRequestInvalid("x_sd / y_sd 必须是数字") from None
    if sd_key == "equal_sd":
        lam = 1.0
    else:
        if x_sd_f <= 0 or y_sd_f <= 0:
            raise AnalysisRequestInvalid("ratio / from_replicates 的 x_sd 与 y_sd 必须 > 0")
        lam = (y_sd_f / x_sd_f) ** 2

    def fit_slope_intercept(xs: np.ndarray, ys: np.ndarray) -> tuple[float, float]:
        mx = float(xs.mean())
        my = float(ys.mean())
        sxx = float(np.sum((xs - mx) ** 2))
        syy = float(np.sum((ys - my) ** 2))
        sxy = float(np.sum((xs - mx) * (ys - my)))
        if abs(sxy) < 1e-15:
            raise AnalysisRequestInvalid("Sxy=0（协方差为 0），Deming 斜率不可计算")
        diff = syy - lam * sxx
        slope = (diff + math.sqrt(diff * diff + 4.0 * lam * sxy * sxy)) / (2.0 * sxy)
        return float(slope), float(my - slope * mx)

    mx = float(x_arr.mean())
    my = float(y_arr.mean())
    sxx = float(np.sum((x_arr - mx) ** 2))
    syy = float(np.sum((y_arr - my) ** 2))
    sxy = float(np.sum((x_arr - mx) * (y_arr - my)))
    if syy <= 0:
        raise AnalysisRequestInvalid("Y 为常量，无法拟合 Deming 回归")
    slope, intercept = fit_slope_intercept(x_arr, y_arr)

    jack_slopes: list[float] = []
    jack_intercepts: list[float] = []
    for index in range(n):
        mask = np.ones(n, dtype=bool)
        mask[index] = False
        try:
            b_i, a_i = fit_slope_intercept(x_arr[mask], y_arr[mask])
        except AnalysisRequestInvalid:
            raise AnalysisRequestInvalid("留一 jackknife 时出现 Sxy=0，无法计算标准误") from None
        jack_slopes.append(b_i)
        jack_intercepts.append(a_i)
    js = np.asarray(jack_slopes)
    ja = np.asarray(jack_intercepts)
    se_slope = math.sqrt((n - 1) / n * float(np.sum((js - js.mean()) ** 2)))
    se_intercept = math.sqrt((n - 1) / n * float(np.sum((ja - ja.mean()) ** 2)))
    df = n - 2
    tcrit = float(stats.t.ppf(1.0 - alpha_f / 2.0, df))
    level = (1.0 - alpha_f) * 100.0
    lfv = float(syy - sxy * sxy / sxx)
    r2 = float(sxy * sxy / (sxx * syy))
    syx = math.sqrt(max(lfv, 0.0) / df) if df > 0 else None
    if r2 < 1.0:
        f_stat = (r2 / (1.0 - r2)) * df
        f_p = float(stats.f.sf(f_stat, 1, df))
    else:
        f_stat = None
        f_p = None
    x_intercept = -intercept / slope if slope != 0 else None
    equation = f"Y = {slope:.4g}*X " + (f"+ {intercept:.4g}" if intercept >= 0 else f"- {abs(intercept):.4g}")
    data: dict = {
        "test": "deming",
        "alpha": alpha_f,
        "confidence": level,
        "equation": equation,
        "sd_type": sd_key,
        "x_sd": x_sd_f,
        "y_sd": y_sd_f,
        "lambda": lam,
        "n": n,
        "slope": {
            "estimate": slope,
            "se": se_slope,
            "ci_lower": slope - tcrit * se_slope,
            "ci_upper": slope + tcrit * se_slope,
            "ci": {
                "lower": slope - tcrit * se_slope,
                "upper": slope + tcrit * se_slope,
                "level": level,
            },
            "f_stat": _finite_or_none(f_stat) if f_stat is not None else None,
            "df_numerator": 1,
            "df_denominator": df,
            "p_value": _finite_or_none(f_p) if f_p is not None else None,
        },
        "y_intercept": {
            "estimate": intercept,
            "se": se_intercept,
            "ci_lower": intercept - tcrit * se_intercept,
            "ci_upper": intercept + tcrit * se_intercept,
            "ci": {
                "lower": intercept - tcrit * se_intercept,
                "upper": intercept + tcrit * se_intercept,
                "level": level,
            },
        },
        "x_intercept": {
            "estimate": _finite_or_none(x_intercept) if x_intercept is not None else None,
            "se": None,
            "ci": {"lower": None, "upper": None, "level": level},
        },
        "goodness_of_fit": {
            "df": df,
            "lfv": lfv,
            "r2": r2,
            "syx": _finite_or_none(syx) if syx is not None else None,
        },
        "data_summary": {"points_analyzed": n, "x_values": n},
        "warnings": [],
        "notes": [
            "Deming 闭式斜率/截距 + 留一 jackknife SE（与 Prism seed 19 逐位一致）；"
            "lfv/syx/r²/F 沿用 Prism 的 OLS 残差口径"
        ],
    }
    if y_ci:
        try:
            x0 = float(y_ci_x if y_ci_x is not None else 0.0)
        except (TypeError, ValueError):
            raise AnalysisRequestInvalid("y_ci_x 必须是数字") from None
        yhat = intercept + slope * x0
        jack_pred = ja + js * x0
        se_pred = math.sqrt((n - 1) / n * float(np.sum((jack_pred - jack_pred.mean()) ** 2)))
        data["y_confidence_interval"] = {
            "x": x0,
            "estimate": float(yhat),
            "se": _finite_or_none(se_pred),
            "ci_lower": _finite_or_none(yhat - tcrit * se_pred),
            "ci_upper": _finite_or_none(yhat + tcrit * se_pred),
            "level": level,
            "approx": True,
            "note": "预测值 CI 用留一 jackknife SE 近似（经验近似）",
        }
    return data


__all__ = [
    "describe",
    "t_test",
    "rank_test",
    "variance_homogeneity",
    "normality",
    "multiple_comparison",
    "anova",
    "linear_regression",
    "one_sample_test",
    "repeated_measures",
    "compact_letters_semantic",
    "correlation",
    "contingency",
    "roc_curve",
    "bland_altman",
    "identify_outliers",
    "simple_logistic_regression",
    "deming_regression",
]
