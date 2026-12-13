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
from typing import Mapping, Sequence

from ._platform_compat import seed_platform_cache

seed_platform_cache()

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import scikit_posthocs as sp  # noqa: E402
from scipy import stats  # noqa: E402
from statsmodels.stats.multicomp import pairwise_tukeyhsd  # noqa: E402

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


def t_test(groups: Mapping[str, Sequence[float]], test: str = "student") -> dict:
    """两样本 t 检验：``student`` / ``welch`` / ``paired``。"""
    test = str(test or "student").lower()
    if test not in ("student", "welch", "paired"):
        raise AnalysisRequestInvalid(f"未知 t 检验类型：{test}")
    first, second = _require_two(groups, "t 检验")
    a = _clean(groups[first])
    b = _clean(groups[second])
    if test == "paired":
        if len(a) != len(b):
            raise AnalysisRequestInvalid("配对 t 检验要求两组样本数相同")
        result = stats.ttest_rel(a, b)
        df = len(a) - 1
    else:
        result = stats.ttest_ind(a, b, equal_var=(test == "student"))
        if test == "welch":
            # Welch–Satterthwaite 近似自由度由 scipy 算好放在 result.df；
            # 用 n1+n2-2 只在等方差/等 n 时才对（b-601）。
            df = float(result.df)
        else:
            df = len(a) + len(b) - 2
    statistic = _finite_or_none(result.statistic)
    p_value = _finite_or_none(result.pvalue)
    data = {
        "test": test,
        "groups": [first, second],
        "n": [len(a), len(b)],
        "mean": [float(np.mean(a)), float(np.mean(b))],
        # b-611：结果摘要表要各组 SD；由同一批数据算出，不改变检验本身。
        "sd": [float(np.std(a, ddof=1)), float(np.std(b, ddof=1))],
        "statistic": statistic,
        "p_value": p_value,
        "df": df,
    }
    if statistic is None or p_value is None:
        reason = _degenerate_reason([a, b]) or "数值退化"
        data["warnings"] = [f"{reason}，t 检验的统计量与 p 值不可计算"]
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
        result = stats.kruskal(*arrays)
        statistic = _finite_or_none(result.statistic)
        p_value = _finite_or_none(result.pvalue)
        data = {
            "test": test,
            "groups": names,
            "n": [len(item) for item in arrays],
            "mean": means,
            "sd": sds,
            "statistic": statistic,
            "p_value": p_value,
            "df": len(names) - 1,
        }
        if statistic is None or p_value is None:
            reason = _degenerate_reason(arrays) or "数值退化"
            data["warnings"] = [
                f"{reason}，Kruskal-Wallis 的统计量与 p 值不可计算"
            ]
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


def multiple_comparison(
    groups: Mapping[str, Sequence[float]],
    test: str = "tukey",
    alpha: float = 0.05,
    control: str | None = None,
) -> dict:
    """多重比较：``tukey`` / ``dunn`` / ``games_howell`` / ``dunnett``。

    返回成对 p 值矩阵、成对结果、显著性字母（Dunnett 只有对照比较，不给字母）。
    """
    test = str(test or "tukey").lower()
    names = list(groups)
    if len(names) < 2:
        raise AnalysisRequestInvalid("多重比较至少需要两个组")
    arrays = [_clean(groups[name]) for name in names]
    long_values = [value for item in arrays for value in item]
    long_labels = [name for name, item in zip(names, arrays) for _ in item]
    frame = pd.DataFrame({"value": long_values, "group": long_labels})
    letters: dict[str, str] | None = None

    if test == "tukey":
        result = pairwise_tukeyhsd(long_values, long_labels, alpha=alpha)
        table = result.summary().data
        frame_out = pd.DataFrame(
            np.nan, index=names, columns=names, dtype=float
        )
        for index, name in enumerate(names):
            frame_out.iloc[index, index] = 1.0
        for row in table[1:]:
            first, second, diff, p_adj, lower, upper, reject = row
            first, second = str(first), str(second)
            p_value = float(p_adj)
            frame_out.loc[first, second] = p_value
            frame_out.loc[second, first] = p_value
        letters = _letters(frame_out, names, alpha)
    elif test == "dunn":
        frame_out = _matrix_frame(
            sp.posthoc_dunn(frame, val_col="value", group_col="group", p_adjust="holm"),
            names,
        )
        letters = _letters(frame_out, names, alpha)
    elif test == "games_howell":
        frame_out = _matrix_frame(
            sp.posthoc_games_howell(frame, val_col="value", group_col="group"), names
        )
        letters = _letters(frame_out, names, alpha)
    elif test == "dunnett":
        reference = str(control or names[0])
        if reference not in names:
            raise AnalysisRequestInvalid(f"对照 {reference!r} 不在分组里")
        result = sp.posthoc_dunnett(
            frame, val_col="value", group_col="group", control=reference
        )
        frame_out = _matrix_frame(result, names)
    else:
        raise AnalysisRequestInvalid(f"未知多重比较类型：{test}")

    pairs = _pairs_from_matrix(frame_out, names, alpha)
    # b-611：结果摘要素描各组 n / mean / SD（真实值，不影响比较逻辑）。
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


def anova(
    groups: Mapping[str, Sequence[float]],
    equal_var: bool = True,
    alpha: float = 0.05,
) -> dict:
    """单因素 ANOVA（b-614）：默认经典等方差 ANOVA；``equal_var=False`` 时
    同时给 Welch 与 Brown–Forsythe 两组「不假设等方差」的结果（Prism 口径）。

    **不是**多重比较：只回答「各组均值是否整体有差异」，成对比较走
    ``multiple_comparison``。
    """
    names = list(groups)
    if len(names) < 2:
        raise AnalysisRequestInvalid("单因素 ANOVA 至少需要两个组")
    arrays = [_clean(groups[name]) for name in names]
    for name, values in zip(names, arrays):
        if len(values) < 2:
            raise AnalysisRequestInvalid(
                f"{name} 只有 {len(values)} 个样本；ANOVA 每组至少需要 2 个"
            )
    k = len(names)
    total = sum(len(item) for item in arrays)
    data: dict = {
        "alpha": alpha,
        "equal_var": bool(equal_var),
        "groups": names,
        "summary": _group_summary(names, arrays),
        "df_between": k - 1,
    }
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
            data["warnings"] = [f"{reason}，单因素 ANOVA 的 F 与 p 值不可计算"]
        return data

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
        curves.append(
            {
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
        )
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


__all__ = [
    "describe",
    "t_test",
    "rank_test",
    "variance_homogeneity",
    "normality",
    "multiple_comparison",
    "anova",
    "linear_regression",
]
