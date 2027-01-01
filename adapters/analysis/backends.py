"""内置 Python 分析后端（b-596）。

六项能力各自一个后端、各自可单独调用：描述统计 / t 检验 / 秩检验 / 方差齐性 /
正态性 / 多重比较。每个后端只读 ``AnalysisRequest`` 的 rows 与 params，返回
``AnalysisResult``（含 SVG 柱图）。**不替用户选检验**。

本模块是宿主静态可分析模块：重依赖 import 写在顶层，插件只调
``register_builtin_analyses()``，PyInstaller 才能把这些包收进构建。
"""

from __future__ import annotations

from pathlib import Path

from ._platform_compat import seed_platform_cache

seed_platform_cache()

from core.calculators.plate.adapters.quantstudio_xls.reader import (  # noqa: E402
    parse as parse_quantstudio_xls,
    read_amplification,
    read_melt_curves,
)
from core.calculators.qpcr.aggregate import per_well_relative_expression  # noqa: E402
from core.calculators.qpcr.model import STATUS_VALID  # noqa: E402
from core.calculators.qpcr.record_rows import rows_to_result  # noqa: E402
from core.design.analysis import (  # noqa: E402
    AnalysisRequest,
    AnalysisResult,
    validate_request,
)

from . import plot_stage  # noqa: E402
from . import statistics  # noqa: E402
from .annotations import build_annotations_for_figure  # noqa: E402
from .figure import ensure_default_figure_renderer  # noqa: E402,F401  导入即注册默认 figure_renderer（向后兼容）
from .graph_meta import (  # noqa: E402
    auto_graph_any,
    auto_graph_enabled,
    resolve_render_options,
)
from .probit import DEFAULT_LEVEL, probit_analysis  # noqa: E402
from .dialog_schema import dialog_param_keys  # noqa: E402
from .rows import (  # noqa: E402
    pick_series,
    select_contingency_table,
    select_dose_rows,
    select_groups,
    select_paired_series,
    select_regression_rows,
    select_series_wide,
    triplets_from_long_rows,
)

VERSION = "1.0.0"


#: 后端直接吃的「已规整三元组」行键（UI 录入层先把宽表投影成这三列）。
_PROBIT_TRIPLET_KEYS = ("dose", "ntested", "ndead")


def _probit_triplets(rows, params) -> list[dict]:
    """取 probit 的三元组输入：已是三元组行 → 直接用；否则按 params 从长表取。

    长表可以是逐重复（replicate=1..n）或旧记录每剂量两行：``triplets_from_long_rows``
    校验每个 (dose, replicate) 受试数 / 死亡数成对出现后按剂量聚合（092252）。
    """
    from core.design.analysis import AnalysisRequestInvalid

    rows = list(rows)
    if rows and all(all(key in row for key in _PROBIT_TRIPLET_KEYS) for row in rows):
        triplets: list[dict] = []
        for index, row in enumerate(rows):
            try:
                triplets.append(
                    {
                        "dose": float(row["dose"]),
                        "ntested": float(row["ntested"]),
                        "ndead": float(row["ndead"]),
                    }
                )
            except (TypeError, ValueError):
                raise AnalysisRequestInvalid(
                    f"rows[{index}] 的 dose / ntested / ndead 必须是数字"
                ) from None
        return triplets

    # 长表取数：series 名由 UI 层通过 params 给（不硬编码任何具体名字）。
    ndead_series = params.get("ndead_series") or params.get("ndead_column")
    ntested_series = params.get("ntested_series") or params.get("ntested_column")
    if not ndead_series:
        raise AnalysisRequestInvalid(
            "probit 需要已规整的 (dose, ntested, ndead) 行，或 params 给 "
            "ndead_series + (ntested_series 或 ntested_constant) 从长表取数"
        )
    return triplets_from_long_rows(
        rows,
        ndead_series=str(ndead_series),
        ntested_series=str(ntested_series) if ntested_series else None,
        ntested_constant=params.get("ntested_constant"),
        dose_column=str(params.get("dose_column") or "group"),
    )



def _flag(value, default: bool = True) -> bool:
    """把 checkbox 传上来的 true/false/字符串解析成布尔。"""
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip().lower() not in ("false", "0", "no", "off", "")
    return bool(value)


_RESIDUAL_CAPABLE_KEYS = ("anova", "t_test", "one_sample_test")


def _auto_residual_figures(method_key: str, data: dict, params: dict):
    """auto_graphs 残差图（residual_plot / qq_plot）统一生成；缺残差降级 warning。"""
    requested = [
        key for key in ("residual_plot", "qq_plot") if auto_graph_enabled(params, key)
    ]
    if not requested:
        return [], {}
    if method_key not in _RESIDUAL_CAPABLE_KEYS:
        return ["残差图未生成：当前方法不提供残差数据"], {}
    residuals = data.get("residuals")
    if not isinstance(residuals, dict) or not (
        residuals.get("pooled") or residuals.get("groups")
    ):
        return [
            "残差图未生成：当前结果没有残差数据（如混合模型路径暂不返回残差；GLM 路线可用）"
        ], {}
    fmt, axes_spec = resolve_render_options(params, "method")
    figures: dict[str, str] = {}
    warnings: list[str] = []
    if "residual_plot" in requested:
        try:
            figures["residual_plot"] = plot_stage.render_plot(
                {
                    "plot": "residual_plot",
                    "data": {"residuals": residuals},
                    "spec": {
                        "format": fmt,
                        "axes": axes_spec,
                        "meta": {"name": "residual_plot"},
                    },
                    "labels": {"title": "残差图"},
                },
                params=params,
            )
        except Exception as exc:
            warnings.append(f"残差图（residual_plot）生成失败：{exc}")
    if "qq_plot" in requested:
        try:
            figures["qq_plot"] = plot_stage.render_plot(
                {
                    "plot": "qq_plot",
                    "data": {"residuals": residuals},
                    "spec": {
                        "format": fmt,
                        "axes": axes_spec,
                        "meta": {"name": "qq_plot"},
                    },
                    "labels": {"title": "Q-Q 图"},
                },
                params=params,
            )
        except Exception as exc:
            warnings.append(f"Q-Q 图（qq_plot）生成失败：{exc}")
    return warnings, figures


class _GroupedBackend:
    """按 series / group 取值的后端基类；子类只实现 ``compute``。"""

    key = ""
    version = VERSION
    description = ""
    #: 分析库分组（UI 按注册表给的 purpose 分组，不再硬编码方法白名单）。
    purpose = ""
    #: 本后端接受的 params 键；CLI ``--param`` 据此拒绝拼错的参数。
    #: b-1128：与对话框 schema 同源（含 p_style / p_digits / figure_type 等）。
    param_keys = dialog_param_keys("describe")

    def compute(self, groups, params, alpha):
        """返回 ``(data, annotations)``；annotations 是柱顶字母。"""
        raise NotImplementedError

    def analyze(self, request: AnalysisRequest) -> AnalysisResult:
        validate_request(request)
        series, groups, unit = select_groups(request)
        params = dict(request.params or {})
        try:
            alpha = float(params.get("alpha", 0.05))
        except (TypeError, ValueError):
            alpha = 0.05
        data, annotations = self.compute(groups, params, alpha)
        # b-630：统计层把「不可计算」的中文原因放在 data["warnings"]；提到
        # AnalysisResult.warnings，结果页才能把它当警告显示（且不丢在原始 JSON 里）。
        warnings = [str(item) for item in (data.get("warnings") or [])]
        auto_warnings, auto_figures = _auto_residual_figures(self.key, data, params)
        warnings.extend(auto_warnings)
        if auto_figures:
            data = {**data, "figures": auto_figures}
        data = {"series": series, "unit": unit, **data}
        figure = None
        if params.get("figure", True) is not False:
            fmt, axes_spec = resolve_render_options(params, "method")
            figure = plot_stage.render_plot(
                {
                    "plot": "grouped_bar",
                    "data": {"groups": groups},
                    "spec": {
                        "format": fmt,
                        "axes": axes_spec,
                        "annotations": annotations,
                        "meta": {"alpha": alpha},
                    },
                    "labels": {
                        "title": self.description or self.key,
                        "y": unit or "值",
                    },
                },
                params=params,
            )
        return AnalysisResult(
            method=self.key,
            version=self.version,
            data=data,
            figure=figure,
            warnings=warnings,
        )


class DescribeBackend(_GroupedBackend):
    key = "describe"
    description = "描述统计"
    purpose = "inspect"
    # 公式文案只给人看，不参与求值；照 statistics.describe 的实现写。
    formula = (
        "每组按 numpy 计算：均值 x̄=Σx/n，样本标准差 s=√(Σ(x−x̄)²/(n−1))，"
        "标准误 SEM=s/√n，并列中位数与极值；不做检验、不给 p 值。"
    )

    def compute(self, groups, params, alpha):
        return statistics.describe(groups), None


class TTestBackend(_GroupedBackend):
    key = "t_test"
    param_keys = dialog_param_keys("t_test")
    description = "t 检验"
    purpose = "compare"
    # 照 statistics.t_test：旧三检验 + b-1144 扩展检验矩阵与选项。
    formula = (
        "两组均值比较：t=(x̄₁−x̄₂)/SE。Student 用合并方差与 df=n₁+n₂−2；"
        "Welch 用 SE=√(s₁²/n₁+s₂²/n₂) 与 Welch–Satterthwaite 近似 df"
        "（两者均为 scipy.stats.ttest_ind）；配对用 t=d̄/(s_d/√n)、df=n−1"
        "（scipy.stats.ttest_rel，b-1587 起按 Prism 口径取 t 为正、差值/CI 仍按"
        "difference_order 默认 A−B）；p 值按 alternative 取双侧/单侧。"
        "b-1144 扩展（opt-in）：lognormal Welch / lognormal t（对 log 值做 t 检验 + 反变换几何均值比）、"
        "ratio paired（d_i=ln(y1_i/y2_i) 单样本 t）、Mann-Whitney（Hodges-Lehmann 中位数差）、"
        "Wilcoxon 配对符号秩、两样本 Kolmogorov-Smirnov；另给差值/置信区间"
        "（双侧 α/2、单侧 α）、difference_order 方向、效应量（Cohen d / Hedges g（精确 J）/ "
        "Glass Δ / R²）、AICc（通用最小二乘，经验近似）、残差与诊断（Brown-Forsythe=Levene "
        "center=median、Bartlett、D'Agostino/AD/Shapiro/KS）；近似项标经验近似（非官方确认）。"
    )

    def compute(self, groups, params, alpha):
        residuals_arg = params.get("residuals")
        if residuals_arg in (None, "") and auto_graph_any(
            params, ("residual_plot", "qq_plot")
        ):
            residuals_arg = True
        data = statistics.t_test(
            groups,
            test=params.get("test") or None,
            design=params.get("design"),
            distribution=params.get("distribution"),
            alpha=alpha,
            alternative=params.get("alternative"),
            difference_order=params.get("difference_order"),
            ci=params.get("ci"),
            effect_sizes=params.get("effect_sizes"),
            aicc=params.get("aicc"),
            residuals=residuals_arg,
            residual_diagnostics=params.get("residual_diagnostics"),
            control=params.get("control"),
        )
        p_value = data.get("p_value")
        mark = "*" if p_value is not None and p_value < alpha else ""
        return data, [mark, mark]


class OneSampleTestBackend(_GroupedBackend):
    key = "one_sample_test"
    param_keys = dialog_param_keys("one_sample_test")
    description = "单样本 t 检验 / Wilcoxon 检验（与假设值比较）"
    purpose = "compare"
    formula = (
        "单样本均值(或中位数)与假设值 μ₀ 比较（b-1144 新方法）：t 检验用 "
        "t=(x̄−μ₀)/(s/√n)、df=n−1（scipy.stats.ttest_1samp）；Wilcoxon 符号秩对 "
        "x_i−μ₀ 做检验（scipy.stats.wilcoxon）。按 alternative 取双侧/单侧 p；返回差值"
        "（x̄−μ₀ 或中位数差）与置信区间、可选效应量（Cohen d_z / Hedges g / R²）、"
        "AICc（经验近似）、残差（值−均值 / 值−中位数）与诊断（Brown-Forsythe/Bartlett、"
        "D'Agostino/Anderson-Darling/Shapiro-Wilk/Kolmogorov-Smirnov）；"
        "近似项标经验近似（非官方确认）。"
    )

    def compute(self, groups, params, alpha):
        residuals_arg = params.get("residuals")
        if residuals_arg in (None, "") and auto_graph_any(
            params, ("residual_plot", "qq_plot")
        ):
            residuals_arg = True
        data = statistics.one_sample_test(
            groups,
            test=params.get("test", "t"),
            pop_mean=params.get("pop_mean", 0.0),
            alpha=alpha,
            alternative=params.get("alternative"),
            effect_sizes=params.get("effect_sizes"),
            aicc=params.get("aicc"),
            residuals=residuals_arg,
            residual_diagnostics=params.get("residual_diagnostics"),
        )
        results = data.get("results") or []
        marks = [
            "*"
            if row.get("p_value") is not None and float(row["p_value"]) < alpha
            else ""
            for row in results
        ]
        if len(marks) != len(data.get("groups") or []):
            marks = [""] * len(data.get("groups") or [])
        return data, marks


class RankTestBackend(_GroupedBackend):
    key = "rank_test"
    param_keys = dialog_param_keys("rank_test")
    description = "秩检验（Mann-Whitney / Kruskal-Wallis）"
    purpose = "compare"
    # 照 statistics.rank_test：mannwhitneyu(alternative=two-sided) / kruskal。
    formula = (
        "Mann-Whitney U：两组秩和检验（scipy.stats.mannwhitneyu，双侧）；"
        "Kruskal-Wallis：多组秩的 H 检验（scipy.stats.kruskal 的 H，df=k−1）；"
        "主 p_value = 精确置换 p（Prism pValue/pValueExact 口径：观测秩在固定组大小间"
        "等可能分配，k=2/3 且状态表 ≤6e6、分配数 ≤2^53、总步数 total_n×状态数 ≤2e8 "
        "时整数 DP 计数，统计量用 Python 大整数避免溢出），同时给 p_value_approx = 渐近"
        "卡方 p（Prism pValueApproximate）；超出精确计数边界时 p_method=asymptotic 回退。"
        "不依赖正态假设。"
    )

    def compute(self, groups, params, alpha):
        data = statistics.rank_test(groups, test=params.get("test", "mannwhitney"))
        p_value = data.get("p_value")
        mark = "*" if p_value is not None and p_value < alpha else ""
        return data, [mark for _ in data["groups"]]


class VarianceBackend(_GroupedBackend):
    key = "variance_homogeneity"
    param_keys = dialog_param_keys("variance_homogeneity")
    description = "方差齐性（Levene / Bartlett / Fligner）"
    purpose = "inspect"
    # 照 statistics.variance_homogeneity：levene(center=median) / bartlett / fligner。
    formula = (
        "Levene：对 |x−中位数| 做单因素方差分析（scipy.stats.levene，"
        "center=median）；Bartlett：基于组方差的 χ² 检验（scipy.stats.bartlett）；"
        "Fligner-Killeen：基于秩的中位数检验（scipy.stats.fligner）。"
    )

    def compute(self, groups, params, alpha):
        return (
            statistics.variance_homogeneity(groups, test=params.get("test", "levene")),
            None,
        )


class NormalityBackend(_GroupedBackend):
    key = "normality"
    param_keys = dialog_param_keys("normality")
    description = "正态性（Shapiro / Normaltest / Anderson）"
    purpose = "inspect"
    # 照 statistics.normality：shapiro / normaltest（D'Agostino）/ anderson。
    formula = (
        "逐组正态性：Shapiro-Wilk 给 W 与 p（scipy.stats.shapiro，n≥3）；"
        "D'Agostino 给基于偏度/峰度的 K² 与 p（scipy.stats.normaltest，n≥8）；"
        "Anderson-Darling 给 A² 与各显著性水平临界值"
        "（scipy.stats.anderson，dist=norm，不输出 p）。"
    )

    def compute(self, groups, params, alpha):
        data = statistics.normality(groups, test=params.get("test", "shapiro"))
        return data, None


class MultipleComparisonBackend(_GroupedBackend):
    key = "multiple_comparison"
    param_keys = dialog_param_keys("multiple_comparison")
    description = "多重比较（Tukey / Dunn / Games-Howell / Dunnett）"
    purpose = "compare"
    # 照 statistics.multiple_comparison 的四条分支与 compact_letter_display。
    formula = (
        "两两比较的校正 p 值与显著性字母：Tukey HSD"
        "（statsmodels pairwise_tukeyhsd）；Dunn 秩和原始 p（scikit-posthocs "
        "posthoc_dunn p_adjust=None）+ Bonferroni 型校正（原始 p × 比较数，"
        "对齐 Prism Dunn pValueAdjusted）；Games-Howell（不等方差，"
        "posthoc_games_howell）；Dunnett 仅与对照比较（scipy.stats.dunnett 统计量/"
        "CI + multivariate_t.cdf maxpts=1e6 高精度 p，对齐 Prism 精确积分）。"
        "字母由 compact_letter_display 生成（Piepho 2004）。"
    )

    def compute(self, groups, params, alpha):
        data = statistics.multiple_comparison(
            groups,
            test=params.get("test", "tukey"),
            alpha=alpha,
            control=params.get("control"),
            question=params.get("mc_question"),
            approach=params.get("mc_approach", "hypothesis"),
            fdr_method=params.get("mc_fdr_method", "bh"),
            fdr_q=params.get("mc_fdr_q", 5.0),
            swap_direction=_flag(params.get("mc_swap_direction"), False),
            adjusted_p=_flag(params.get("mc_adjusted_p"), True),
            mc_alpha=params.get("mc_alpha"),
            mc_pairs=params.get("mc_pairs"),
            equal_var=_flag(params.get("equal_var"), True),
            distribution=params.get("distribution", "normal"),
            cld_sort=params.get("cld_sort"),
        )
        structured, ann_warnings = build_annotations_for_figure(
            params, data, data.get("groups") or list(groups), "method"
        )
        if ann_warnings:
            data["warnings"] = list(data.get("warnings") or []) + list(ann_warnings)
        if structured is not None:
            return data, structured
        letters = data.get("letters")
        annotations = (
            [letters.get(name, "") for name in data["groups"]] if letters else None
        )
        return data, annotations


class AnovaBackend(_GroupedBackend):
    key = "anova"
    description = "单因素 ANOVA（等方差 / Welch + Brown-Forsythe）"
    purpose = "compare"
    #: b-1112：ANOVA 参数区内嵌多重比较可选项；CLI ``--param mc_question=...``
    #: 与本后端共用 adapters.analysis.run_analysis_composed 的组合口径。
    param_keys = dialog_param_keys("anova")
    # 照 statistics.anova：f_oneway；不等方差时 f_oneway(equal_var=False)
    # + _brown_forsythe（Satterthwaite 近似分母自由度）。
    formula = (
        "单因素 ANOVA：F=组间均方/组内均方（scipy.stats.f_oneway，"
        "df=k−1、N−k）；不假设等方差时并列 Welch ANOVA"
        "（f_oneway equal_var=False，分母 df 用 Welch–Satterthwaite）"
        "与 Brown–Forsythe（F*=Σnᵢ(x̄ᵢ−x̄_w)²/Σ(1−nᵢ/N)sᵢ²，"
        "Satterthwaite 近似分母 df）。"
    )

    def compute(self, groups, params, alpha):
        residuals_arg = _flag(params.get("residuals"), False)
        if not residuals_arg and auto_graph_any(params, ("residual_plot", "qq_plot")):
            residuals_arg = True
        data = statistics.anova(
            groups,
            equal_var=_flag(params.get("equal_var"), True),
            alpha=alpha,
            distribution=params.get("distribution", "normal"),
            effect_sizes=_flag(params.get("effect_sizes"), False),
            aicc=_flag(params.get("aicc"), False),
            residuals=residuals_arg,
            residual_diagnostics=params.get("residual_diagnostics"),
        )
        return data, None

    def analyze(self, request: AnalysisRequest) -> AnalysisResult:
        params = dict(request.params or {})
        design = str(params.get("design") or "unpaired").strip().lower()
        if design in ("paired", "matched", "repeated"):
            validate_request(request)
            return self._analyze_matched(request, params)
        if design not in ("unpaired", "unmatched", "independent", ""):
            from core.design.analysis import AnalysisRequestInvalid
            raise AnalysisRequestInvalid(
                f"未知实验设计：{design!r}（支持 unpaired / paired）"
            )
        return super().analyze(request)

    def _analyze_matched(self, request: AnalysisRequest, params: dict) -> AnalysisResult:
        """Repeated Measures（b-1144 2c-stats-ui；b-1146 缺失/不平衡路由）。

        受试配对复用 ``repeated_r.prepare_repeated_rows(allow_unbalanced=True)``：
        ``sample`` → ``replicate`` 列优先且允许受试者集合不一致 / 各条件 n 不等（缺失格），
        无受试者列时按行序且保持等 n 约束与清晰中文错误。完整平衡数据走 GLM；缺失/不平衡
        数据 ``it_depends`` 自动转混合模型，显式 ``mixed`` 亦可处理；``glm`` 明确拒绝。
        """
        from core.design.analysis import AnalysisRequestInvalid, AnalysisUnavailable

        from . import repeated_r

        alpha = float(params.get("alpha", 0.05))
        distribution = str(params.get("distribution") or "normal").strip().lower()
        if distribution != "normal":
            raise AnalysisRequestInvalid(
                "重复测量目前仅支持正态（Gaussian）分布假设；"
                f"distribution={distribution!r} 暂未实现"
            )
        rm_method = str(params.get("rm_method") or "it_depends").strip().lower()
        if rm_method not in ("it_depends", "glm", "mixed"):
            raise AnalysisRequestInvalid(
                f"未知重复测量方法：{rm_method!r}（支持 it_depends / glm / mixed）"
            )
        rm_variance = str(params.get("rm_variance") or "restrict").strip().lower()
        if rm_variance not in (
            "restrict",
            "remove_term",
            "remove_interaction_only",
            "negative_variance",
        ):
            raise AnalysisRequestInvalid(
                f"未知随机效应方差处理：{rm_variance!r}"
            )
        rm_df = str(params.get("rm_df") or "satterthwaite").strip().lower()
        if rm_df not in ("satterthwaite", "kenward_roger", "asymptotic", "legacy"):
            raise AnalysisRequestInvalid(
                f"未知混合模型自由度法：{rm_df!r}"
                "（支持 satterthwaite / kenward_roger / asymptotic / legacy）"
            )
        assume_sphericity = _flag(params.get("assume_sphericity"), True)
        sphericity_correction = (
            str(params.get("sphericity_correction") or "gg").strip().lower()
        )
        if sphericity_correction not in ("gg", "hf"):
            raise AnalysisRequestInvalid(
                f"未知球形校正：{sphericity_correction!r}（支持 gg / hf）"
            )
        post_hoc = _flag(params.get("rm_post_hoc"), False)
        post_hoc_adjust = (
            str(params.get("rm_post_hoc_adjust") or "tukey").strip().lower()
        )
        if post_hoc_adjust not in ("tukey", "holm", "bonferroni", "sidak", "none"):
            raise AnalysisRequestInvalid(
                f"未知 post hoc 校正：{post_hoc_adjust!r}"
            )
        residuals_flag = _flag(params.get("residuals"), False)
        diag_raw = params.get("residual_diagnostics")

        series = pick_series(request)
        observations, pairing, unit = repeated_r.prepare_repeated_rows(
            request.rows,
            series=series,
            condition_column="group",
            subject_columns=repeated_r.DEFAULT_SUBJECT_COLUMNS,
            allow_unbalanced=True,
        )
        groups: dict[str, list[float]] = {}
        for item in observations:
            groups.setdefault(str(item["condition"]), []).append(float(item["value"]))
        group_names = list(groups)
        counts = {name: len(values) for name, values in groups.items()}
        subjects_by_condition: dict[str, set[str]] = {}
        for item in observations:
            subjects_by_condition.setdefault(str(item["condition"]), set()).add(
                str(item["subject"])
            )
        n_subjects = len(set().union(*subjects_by_condition.values()))
        complete = (
            len(set(counts.values())) == 1
            and all(count == n_subjects for count in counts.values())
            and len({frozenset(v) for v in subjects_by_condition.values()}) == 1
        )
        if rm_method == "glm":
            use_glm = True
            if not complete:
                raise AnalysisRequestInvalid(
                    "重复测量 ANOVA (GLM) 需要平衡完整数据（每个受试者在每个条件下都有观测）；"
                    "请改用混合效应模型（rm_method=mixed 或 it_depends）"
                )
        elif rm_method == "mixed":
            use_glm = False
        else:
            use_glm = complete

        extra_warnings: list[str] = []
        if use_glm:
            data = statistics.repeated_measures(
                observations,
                alpha=alpha,
                assume_sphericity=assume_sphericity,
                sphericity_correction=sphericity_correction,
                post_hoc=post_hoc,
                post_hoc_adjust=post_hoc_adjust,
                residuals=residuals_flag,
                residual_diagnostics=diag_raw,
                pairing=pairing,
            )
            if params.get("rm_df") not in (None, "", "satterthwaite"):
                extra_warnings.append(
                    "重复测量 ANOVA (GLM) 路线不使用混合模型自由度法（rm_df），已忽略"
                )
            if params.get("rm_variance") not in (None, "", "restrict"):
                extra_warnings.append(
                    "重复测量 ANOVA (GLM) 路线无随机效应方差选项（rm_variance），已忽略"
                )
            if params.get("rm_initial"):
                extra_warnings.append(
                    "重复测量 ANOVA (GLM) 路线不使用混合模型 GLM 初始值选项，已忽略"
                )
        else:
            # ── 混合效应模型：经 2c-R 的 repeated_r 桥（lme4 REML + lmerTest / pbkrtest + emmeans）──
            df_method = {
                "satterthwaite": "satterthwaite",
                "kenward_roger": "kenward-roger",
                "asymptotic": "satterthwaite",
                "legacy": "satterthwaite",
            }[rm_df]
            if rm_df in ("asymptotic", "legacy"):
                extra_warnings.append(
                    f"混合模型自由度法 {rm_df} 暂以 Satterthwaite 近似映射"
                    "（非 Prism 等价，经验近似）"
                )
            if rm_variance != "restrict":
                extra_warnings.append(
                    f"随机效应方差处理 {rm_variance} 暂无等价实现，按 Restrict（方差约束到 0）处理"
                )
            if _flag(params.get("rm_initial"), False):
                extra_warnings.append(
                    "混合模型 GLM 初始值选项暂不支持（lme4/lmerTest 无直接等价），已忽略"
                )
            timeout = params.get("timeout")
            data = repeated_r.repeated_r_analysis(
                observations,
                df_method=df_method,
                post_hoc=post_hoc,
                post_hoc_adjust=post_hoc_adjust,
                alpha=alpha,
                timeout=float(timeout) if timeout not in (None, "") else repeated_r.DEFAULT_TIMEOUT,
                pairing=pairing,
            )
            raw_summary = data.get("summary") or []
            data["summary"] = [
                {
                    "group": row.get("condition", row.get("group")),
                    "n": row.get("n"),
                    "mean": row.get("mean"),
                    "sd": row.get("sd"),
                }
                for row in raw_summary
            ]
            data["groups"] = list(data.get("conditions") or group_names)
            data["test"] = "mixed_model"
            data["design"] = "matched"
            data["rm_method"] = "mixed"
            data["df_method"] = df_method
            data["alpha"] = alpha
            data["assume_sphericity"] = None
            data["correction"] = "mixed"
            if residuals_flag or diag_raw:
                extra_warnings.append(
                    "混合模型路径暂不返回残差数据 / 残差诊断（R 桥契约未含残差；"
                    "GLM 路线可用）"
                )
            data_warnings = [str(item) for item in (data.get("warnings") or [])]
            data["warnings"] = data_warnings

        if extra_warnings:
            data["warnings"] = list(data.get("warnings") or []) + extra_warnings
        warnings = [str(item) for item in (data.get("warnings") or [])]
        auto_warnings, auto_figures = _auto_residual_figures(self.key, data, params)
        warnings.extend(auto_warnings)
        if auto_figures:
            data = {**data, "figures": auto_figures}
        result_data = {"series": series, "unit": unit, **data}
        figure = None
        if params.get("figure", True) is not False:
            fmt, axes_spec = resolve_render_options(params, "method")
            figure = plot_stage.render_plot(
                {
                    "plot": "grouped_bar",
                    "data": {"groups": groups},
                    "spec": {
                        "format": fmt,
                        "axes": axes_spec,
                        "annotations": None,
                        "meta": {"alpha": alpha},
                    },
                    "labels": {
                        "title": self.description or self.key,
                        "y": unit or "值",
                    },
                },
                params=params,
            )
        return AnalysisResult(
            method=self.key,
            version=self.version,
            data=result_data,
            figure=figure,
            warnings=warnings,
        )


class LinearRegressionBackend:
    """简单线性回归 + 标准曲线反推。

    X 取 ``group`` 的数值（剂量/浓度）、Y 取 ``value``，按 ``sample`` 分组；
    与剂量效应共用 ``select_regression_rows`` 的取值口径。不生成柱图（回归要看
    散点与拟合线，柱图会误导），结果只在摘要表与原始 JSON 里。
    """

    key = "linear_regression"
    version = VERSION
    description = "线性回归与标准曲线（含由 Y 反推 X）"
    purpose = "curve"
    param_keys = dialog_param_keys("linear_regression")
    # 照 statistics.linear_regression：stats.linregress + 反演区间。
    formula = (
        "最小二乘直线 y=a·x+b（scipy.stats.linregress），给斜率/截距 95% CI、"
        "R²、F 与 p（df=n−2）；由 Y 反推 X：x̂=(y−b)/a，95% CI 用 "
        "(s/|a|)·√(1+1/n+(x̂−x̄)²/Sxx) 的近似区间。"
    )

    def analyze(self, request: AnalysisRequest) -> AnalysisResult:
        validate_request(request)
        params = dict(request.params or {})
        try:
            alpha = float(params.get("alpha", 0.05))
        except (TypeError, ValueError):
            alpha = 0.05
        series, rows, unit = select_regression_rows(request)
        auto_residuals = auto_graph_enabled(params, "regression_residuals")
        data = statistics.linear_regression(
            rows,
            invert_y=params.get("invert_y"),
            alpha=alpha,
            residuals=auto_residuals,
        )
        warnings = [str(item) for item in (data.get("warnings") or [])]
        figures: dict[str, str] = {}
        if auto_residuals:
            fmt, axes_spec = resolve_render_options(params, "method")
            curves = data.get("curves") or []
            try:
                figures["regression_residuals"] = plot_stage.render_plot(
                    {
                        "plot": "regression_residuals",
                        "data": {"curves": curves},
                        "spec": {
                            "format": fmt,
                            "axes": axes_spec,
                            "meta": {"name": "regression_residuals"},
                        },
                        "labels": {"title": "回归残差"},
                    },
                    params=params,
                )
            except Exception as exc:
                warnings.append(f"回归残差图（regression_residuals）生成失败：{exc}")
        data = {"series": series, "unit": unit, **data}
        if figures:
            data["figures"] = figures
        return AnalysisResult(
            method=self.key,
            version=self.version,
            data=data,
            figure=None,
            warnings=warnings,
        )


class ProbitBackend:
    """急性 probit / LCx（Python 主实现，b-745 阶段 2a）。

    入参是**已规整的** ``(dose, ntested, ndead)`` 三元组行；也接受长表 +
    ``params`` 里的 series 映射（``ndead_series`` / ``ntested_series`` 或
    ``ntested_constant``）。宽表录入的 UI 是下一个 brief，后端不负责解析宽表。
    逐重复长表（replicate=1..n）按剂量聚合后拟合，结果与旧聚合口径逐位一致。

    输出对齐 SPSS 产物契约：``lcx``（35 档）+ ``lc50`` + 拟合系数/优度/迭代，
    CI 用 Fieller（``ci_method='fieller'``），见 ``adapters.analysis.probit``。
    """

    key = "probit"
    version = VERSION
    description = "急性 probit / LCx（LC50 与置信区间）"
    purpose = "dose"
    param_keys = dialog_param_keys("probit")
    # 照 probit.probit_analysis 的实现写。
    formula = (
        "对 dose 取 log_base（默认 log10）后拟合二项 probit："
        "p=Φ(b0+b1·log(dose))，用 GLM(Binomial, Probit)、endog=[死亡数, 存活数]。"
        "LCx 由 x_p=(Φ⁻¹(p)−b0)/b1、dose_p=base^x_p 反解；概率档固定 35 个"
        "（0.01–0.10 步 0.01、0.15–0.90 步 0.05、0.91–0.99 步 0.01）。"
        "95% CI 用 Fieller：在 log 轴把 (b0+b1·u−z_p)² ≤ z²·(1,u)·Cov·(1,u)ᵀ "
        "展开成二次方程取两根再 base^ 还原。拟合优度是 Pearson "
        "χ²=Σ(o−np)²/(np(1−p))，df=档数−2。最高档死亡率 ≤10% 时照 SPSS "
        "只给点估计、CI 置空。"
    )

    def analyze(self, request: AnalysisRequest) -> AnalysisResult:
        validate_request(request)
        params = dict(request.params or {})
        try:
            alpha = float(params.get("alpha", 0.05))
        except (TypeError, ValueError):
            alpha = 0.05
        triplets = _probit_triplets(request.rows, params)
        data = probit_analysis(
            [row["dose"] for row in triplets],
            [row["ntested"] for row in triplets],
            [row["ndead"] for row in triplets],
            log_base=params.get("log_base", 10),
            level=params.get("level", DEFAULT_LEVEL),
            alpha=alpha,
        )
        warnings = [str(item) for item in (data.get("warnings") or [])]

        figure = None
        if _flag(params.get("figure"), True):
            if any(row.get("ci_low") is None for row in data["lcx"]):
                note = (
                    "死亡率过低，置信区间不可靠"
                    if "死亡率过低，置信区间不可靠" in warnings
                    else "部分概率档的置信区间不可用"
                )
            else:
                note = None
            fmt, axes_spec = resolve_render_options(params, "method")
            figure = plot_stage.render_plot(
                {
                    "plot": "dose_response",
                    "data": {
                        "lcx": data["lcx"],
                        "doses": data["doses_used"],
                        "gof": data["goodness_of_fit"],
                    },
                    "spec": {
                        "format": fmt,
                        "axes": axes_spec,
                        "meta": {"level": float(data["lc50"]["level"])},
                    },
                    "labels": {"title": self.description, "note": note},
                },
                params=params,
            )

        return AnalysisResult(
            method=self.key,
            version=self.version,
            data=data,
            figure=figure,
            warnings=warnings,
        )


class QpcrFiguresBackend:
    """qPCR 三图（b-754）：相对表达量柱图 / 熔解曲线 / 扩增曲线。

    - **相对表达量**：记录长表 → ``rows_to_result`` 还原每孔 Ct/基因/组别，再由
      ``per_well_relative_expression`` 按**每孔展开**算 ΔCt/ΔΔCt/2^(−ΔΔCt)，组内
      取均值 ± SEM(n 孔)。与 ``aggregate`` 的「先聚合 Ct 再算 ΔCt」口径不同（指数
      非线性会有差异），差异量级写进结果 ``comparison`` 与图注。
    - **熔解 / 扩增**：从记录的 ``refs.raw`` 解析出的原始 ``.xls`` 只读（宿主在
      ``analysis_run`` 里做安全解析并把绝对路径放进 ``params['raw_files']``）；
      ``−dF/dT`` 由荧光对温度的中心差分取负再 3 点平滑自算，**不用仪器「导数」列**。

    三张图都是前端渲染的 SVG 字符串，统一放在 ``data['figures']`` 映射里，
    由宿主落盘成 ``figures/<名>.svg``（每张一条 sha256），前端再从磁盘读回。
    """

    key = "qpcr_figures"
    version = VERSION
    description = "qPCR 三图（相对表达量 / 熔解曲线 / 扩增曲线）"
    purpose = "qpcr"
    param_keys = dialog_param_keys("qpcr_figures")
    formula = (
        "① 相对表达量：ΔCt = Ct(靶基因) − mean(Ct(内参 GAPDH/RPL13))；"
        "ΔΔCt = ΔCt − 校准组同一基因的 ΔCt 均值；rel = 2^(−ΔΔCt)。"
        "柱高 = 组内每孔 rel 的均值，误差棒 = SEM(n 孔)，柱顶标 n。"
        "注意与 aggregate 的「先聚合 Ct 再算 ΔCt」（口径②）不同，两者因指数非线性有差异。"
        "② 熔解：−dF/dT = −(荧光对温度的中心差分)，再做 3 点移动平均；"
        "峰位 = Tm（不用仪器「导数」列）。"
        "③ 扩增：ΔRn 为仪器已算好的值（Rn=SYBR/ROX 与线性基线扣除，不做二次归一化）；"
        "阈值线 = 每孔 Ct 阈值；Ct 标记在 x=Ct、y=该孔阈值处；缺测点不补 0、不插值。"
    )

    def analyze(self, request: AnalysisRequest) -> AnalysisResult:
        validate_request(request)
        params = dict(request.params or {})
        warnings: list[str] = []
        figures: dict[str, str] = {}

        # ── ① 相对表达量：记录长表 → 每孔展开 ──────────────────────────────
        restored = rows_to_result(request.rows)
        per_well = per_well_relative_expression(restored)
        warnings.extend(str(item) for item in per_well.get("warnings") or [])
        groups = list(per_well.get("groups") or [])
        aggregate_rows, max_diff = _compare_aggregate_caliber(restored, groups)
        note = (
            "柱高 = 组内每孔 2^(−ΔΔCt) 的均值 ± SEM(n 孔)；"
            "与「先聚合 Ct 再算 ΔCt」口径并列，本数据两者最大相对差 "
            f"{max_diff:.1%}（详见结果 comparison）"
        )
        rel_fmt, rel_axes = resolve_render_options(params, "relative_expression")
        figures["relative_expression"] = plot_stage.render_plot(
            {
                "plot": "relative_expression",
                "data": {"groups": groups},
                "spec": {
                    "format": rel_fmt,
                    "axes": rel_axes,
                    "meta": {"name": "relative_expression"},
                },
                "labels": {"title": "相对表达量（2^(−ΔΔCt)）", "note": note},
            },
            params=params,
        )

        # ── ②③ 熔解 / 扩增：来自记录 refs.raw 落盘的原始 xls ────────────────
        raw_files = [str(item) for item in (params.get("raw_files") or []) if str(item)]
        melt_curves: dict = {}
        amplification: dict = {}
        thresholds: dict = {}
        cts: dict = {}
        valid_wells = 0
        if not raw_files:
            warnings.append(
                "这条记录的 refs.raw 为空：没有原始 .xls，熔解曲线与扩增曲线只能出占位图"
            )
        else:
            if len(raw_files) > 1:
                warnings.append(
                    f"给了 {len(raw_files)} 份原始 xls，只画第一份；多块板请分开跑分析"
                )
            source = raw_files[0]
            plate = parse_quantstudio_xls(source)
            valid = {well.well for well in plate.wells if well.status == STATUS_VALID}
            valid_wells = len(valid)
            thresholds = {
                well.well: float(well.ct_threshold)
                for well in plate.wells
                if well.status == STATUS_VALID and well.ct_threshold is not None
            }
            cts = {
                well.well: float(well.ct)
                for well in plate.wells
                if well.status == STATUS_VALID and well.ct is not None
            }
            amplification = {
                well: points
                for well, points in read_amplification(source).items()
                if well in valid
            }
            melt_curves = {
                well: points
                for well, points in read_melt_curves(source).items()
                if well in valid
            }
            if not valid_wells:
                warnings.append("原始 xls 里没有有效孔：熔解与扩增图没有可画的曲线")

        melt_fmt, melt_axes = resolve_render_options(params, "melt_curves")
        figures["melt_curves"] = plot_stage.render_plot(
            {
                "plot": "melt_curves",
                "data": {"curves": melt_curves},
                "spec": {
                    "format": melt_fmt,
                    "axes": melt_axes,
                    "meta": {"name": "melt_curves"},
                },
                "labels": {
                    "title": "熔解曲线（−dF/dT，自算差分）",
                    "note": "曲线 = 荧光对温度中心差分取负 + 3 点平滑；只画有效孔；不用仪器「导数」列",
                },
            },
            params=params,
        )
        threshold_values = sorted({round(value, 6) for value in thresholds.values()})
        amp_fmt, amp_axes = resolve_render_options(params, "amplification_curves")
        figures["amplification_curves"] = plot_stage.render_plot(
            {
                "plot": "amplification_curves",
                "data": {
                    "series": amplification,
                    "thresholds": thresholds,
                    "cts": cts,
                },
                "spec": {
                    "format": amp_fmt,
                    "axes": amp_axes,
                    "meta": {"name": "amplification_curves"},
                },
                "labels": {
                    "title": "扩增曲线（ΔRn 与 Ct 阈值）",
                    "note": "ΔRn 用仪器已算好的值（不做二次归一化）；缺测点不补 0、不插值",
                },
            },
            params=params,
        )

        data = {
            "source": "record+xls" if raw_files else "record",
            "raw_files": [_basename(item) for item in raw_files],
            "relative_expression": {
                "reference_genes": list(per_well.get("reference_genes") or []),
                "calibrators": list(per_well.get("calibrators") or []),
                "groups": groups,
            },
            "comparison": {
                "aggregate_caliber": aggregate_rows,
                "max_abs_relative_diff": max_diff,
            },
            "melt": {
                "valid_wells": len(melt_curves),
                "points_per_well": sorted(
                    {len(points) for points in melt_curves.values()}
                ),
            },
            "amplification": {
                "valid_wells": len(amplification),
                "thresholds": threshold_values,
                "ct_count": len(cts),
            },
            "figure_names": list(figures),
            # 宿主（/api/analysis/run）把 figures 落盘成 figures/<名>.svg 后从结果里摘掉；
            # 前端经 /api/analysis/read 从磁盘读回（D4）。
            "figures": figures,
        }
        return AnalysisResult(
            method=self.key,
            version=self.version,
            data=data,
            figure=None,
            warnings=warnings,
        )


def _basename(path: str) -> str:
    """只把文件名（不是绝对路径）写进 stats.json，避免机器路径泄露。"""
    return str(path).replace("\\", "/").rsplit("/", 1)[-1]


def _compare_aggregate_caliber(restored, groups) -> tuple[list[dict], float]:
    """比较两种口径：每孔展开均值 vs 「先聚合 Ct 再算 ΔCt」的相对表达量。"""
    aggregate: dict[tuple[str, str], float] = {}
    for entry in restored.get("groups") or []:
        if not isinstance(entry, dict):
            continue
        rel = entry.get("rel_expr")
        if rel is None:
            continue
        aggregate[(str(entry.get("group")), str(entry.get("gene")))] = float(rel)
    rows: list[dict] = []
    worst = 0.0
    for item in groups:
        for gene in item.get("genes") or []:
            key = (str(item.get("group")), str(gene.get("gene")))
            other = aggregate.get(key)
            mean = gene.get("mean")
            if other is None or mean is None:
                continue
            diff = abs(float(mean) - other) / other if other else 0.0
            worst = max(worst, diff)
            rows.append(
                {
                    "group": key[0],
                    "gene": key[1],
                    "per_well_mean": float(mean),
                    "aggregate_rel_expr": other,
                    "relative_diff": diff,
                }
            )
    return rows, worst




def _confidence_from_alpha(alpha: float) -> float:
    return (1.0 - float(alpha)) * 100.0


class _P1BackendBase:
    """P1 新方法公共部分：取 alpha / 包装 AnalysisResult（均不出方法自带图）。"""

    key = ""
    version = VERSION
    description = ""
    purpose = ""
    formula = ""
    param_keys: tuple[str, ...] = ()

    def _alpha(self, params: dict) -> float:
        try:
            return float(params.get("alpha", 0.05))
        except (TypeError, ValueError):
            return 0.05

    def _result(self, data: dict, warnings: list[str]) -> AnalysisResult:
        return AnalysisResult(
            method=self.key,
            version=self.version,
            data=data,
            figure=None,
            warnings=warnings,
        )


class CorrelationBackend(_P1BackendBase):
    key = "correlation"
    description = "相关（Pearson / Spearman）"
    purpose = "inspect"
    param_keys = dialog_param_keys("correlation")
    formula = (
        "多变量两两相关：Pearson r 与 p 用 scipy.stats.pearsonr，CI 用 Fisher z"
        "（pearsonr.confidence_interval）；Spearman ρ 与 p 用 scipy.stats.spearmanr，"
        "CI 用 Fisher z（方差 1.06/(n−3)，Bonett–Wright 经验式，与 Prism 样本一致；"
        "n≤10 仅近似）。缺失：exclude_incomplete=true 时按全部变量 listwise 删行，"
        "false 时按成对可用值。r 矩阵与 p 矩阵同时返回。"
    )

    def analyze(self, request: AnalysisRequest) -> AnalysisResult:
        validate_request(request)
        params = dict(request.params or {})
        alpha = self._alpha(params)
        variables, columns, unit = select_series_wide(request)
        data = statistics.correlation(
            columns,
            method=params.get("method") or params.get("test") or "pearson",
            variables=None,
            alternative=params.get("alternative") or "two-sided",
            confidence=_confidence_from_alpha(alpha),
            exclude_incomplete=_flag(params.get("exclude_incomplete"), True),
        )
        warnings = [str(item) for item in (data.pop("warnings", None) or [])]
        payload = {"series": list(variables), "unit": unit, **data}
        return self._result(payload, warnings)


class ContingencyBackend(_P1BackendBase):
    key = "contingency"
    description = "列联表（卡方 / Fisher 精确）"
    purpose = "compare"
    param_keys = dialog_param_keys("contingency")
    formula = (
        "列联表计数（group=行标签、series=列标签、value=非负整数计数）："
        "Pearson χ² 用 scipy.stats.chi2_contingency（2×2 默认不做 Yates 校正，"
        "correction=true 才做）；Fisher 精确检验 2×2 用 scipy.stats.fisher_exact，"
        "R×C 用 Freeman–Halton 固定边际精确枚举（自写最小实现）。2×2 另给 OR / RR / "
        "风险差 / NNT / 敏感度 / 特异度 / PPV / NPV / LR+（点估计与 Prism 一致；"
        "比例区间 Wilson、OR/RR 区间 statsmodels Table2x2 的 Woolf/log 近似，标经验近似）。"
    )

    def analyze(self, request: AnalysisRequest) -> AnalysisResult:
        validate_request(request)
        params = dict(request.params or {})
        alpha = self._alpha(params)
        row_labels, col_labels, grid = select_contingency_table(request)
        data = statistics.contingency(
            row_labels,
            col_labels,
            grid,
            test=params.get("test") or "chi_square",
            correction=_flag(params.get("correction"), False),
            alternative=params.get("alternative") or "two-sided",
            alpha=alpha,
        )
        warnings = [str(item) for item in (data.pop("warnings", None) or [])]
        payload = {"series": list(col_labels), "unit": None, **data}
        return self._result(payload, warnings)


class RocCurveBackend(_P1BackendBase):
    key = "roc_curve"
    description = "ROC 曲线（AUC / 阈值表）"
    purpose = "compare"
    param_keys = dialog_param_keys("roc_curve")
    formula = (
        "两组（series=指标、group=阴性组/阳性组）的 ROC：AUC=Mann–Whitney U/(n₁n₀)"
        "（含 0.5 tie，U 由 scipy.stats.mannwhitneyu 给出）；p 用 Mann–Whitney 正态近似"
        "（无连续性/并列校正，与 Prism 一致）。SE/CI 可选 wilson_brown（默认，经验 "
        "Hanley–McNeil 方差 + 正态 Wald；seed 12 逐位一致）/ delong / hanley_mcneil。"
        "阈值表取「排序观测值、相邻中点、观测值…」，按 score≥阈值判阳性；敏感度/特异度"
        "CI 用 Wilson score（经验近似）。AUC<0.5 时自动交换两组并置 is_swapped。"
    )

    def analyze(self, request: AnalysisRequest) -> AnalysisResult:
        validate_request(request)
        params = dict(request.params or {})
        alpha = self._alpha(params)
        series, groups, unit = select_groups(request)
        names = list(groups.keys())
        neg_name = str(params.get("negative_group") or "").strip()
        pos_name = str(params.get("positive_group") or "").strip()
        if not neg_name and not pos_name:
            if len(names) != 2:
                raise AnalysisRequestInvalid(
                    "ROC 需要恰好两组；当前分组：" + "、".join(names)
                    + "（可在 params.negative_group / params.positive_group 指定）"
                )
            neg_name, pos_name = names[0], names[1]
        elif not neg_name:
            others = [name for name in names if name != pos_name]
            if not others:
                raise AnalysisRequestInvalid(f"找不到阴性组：除了 {pos_name!r} 没有其它组")
            neg_name = others[0]
        elif not pos_name:
            others = [name for name in names if name != neg_name]
            if not others:
                raise AnalysisRequestInvalid(f"找不到阳性组：除了 {neg_name!r} 没有其它组")
            pos_name = others[0]
        if neg_name == pos_name:
            raise AnalysisRequestInvalid("阴性组与阳性组不能相同")
        for label, name in (("negative_group", neg_name), ("positive_group", pos_name)):
            if name not in groups:
                raise AnalysisRequestInvalid(
                    f"params.{label} {name!r} 不在分组里；可用：" + "、".join(names)
                )
        data = statistics.roc_curve(
            groups[neg_name],
            groups[pos_name],
            negative_group=neg_name,
            positive_group=pos_name,
            report_results_as=params.get("report_results_as") or "percentage",
            ci_method=params.get("ci_method") or "wilson_brown",
            confidence=_confidence_from_alpha(alpha),
        )
        warnings = [str(item) for item in (data.pop("warnings", None) or [])]
        payload = {"series": series, "unit": unit, **data}
        return self._result(payload, warnings)


class BlandAltmanBackend(_P1BackendBase):
    key = "bland_altman"
    description = "Bland–Altman 一致性"
    purpose = "compare"
    param_keys = dialog_param_keys("bland_altman")
    formula = (
        "成对双序列（method_a_series / method_b_series）：d=A−B（diff_order=a_minus_b，"
        "或 b_minus_a）；bias=mean(d)，SD=样本 SD（ddof=1），95% 一致性限 "
        "LoA=bias±1.96·SD（其他置信水平用正态分位数）。附加 bias 的 t 区间与 LoA 的 "
        "Bland–Altman 1986 近似区间（标经验近似）。"
    )

    def analyze(self, request: AnalysisRequest) -> AnalysisResult:
        validate_request(request)
        params = dict(request.params or {})
        alpha = self._alpha(params)
        a_name, b_name, pairs, unit = select_paired_series(request)
        data = statistics.bland_altman(
            pairs,
            method_a_series=a_name,
            method_b_series=b_name,
            difference_order=params.get("diff_order") or "a_minus_b",
            confidence=_confidence_from_alpha(alpha),
        )
        warnings = [str(item) for item in (data.pop("warnings", None) or [])]
        payload = {"series": [a_name, b_name], "unit": unit, **data}
        return self._result(payload, warnings)


class IdentifyOutliersBackend(_P1BackendBase):
    key = "identify_outliers"
    description = "离群值识别（ROUT / Grubbs / 迭代 Grubbs）"
    purpose = "inspect"
    param_keys = dialog_param_keys("identify_outliers")
    formula = (
        "逐组离群值：Grubbs 单点 G=max|x−x̄|/s（ddof=1），临界值 "
        "Gcrit=(n−1)/√n·√(t²/(n−2+t²))、t=t_{1−α/(2n),n−2}（闭式，与 Prism 一致）；"
        "迭代 Grubbs 每删一个最大值后重算至 G≤Gcrit；ROUT 用 statsmodels RLM（Tukey "
        "biweight）+ Studentized 残差 + BH-FDR(q%) 近似（【经验近似】，Prism 精确 ROUT "
        "算法未公开/未核）。输出每组离群索引（0 基）/值、G 与临界值、outlierCount。"
    )

    def analyze(self, request: AnalysisRequest) -> AnalysisResult:
        validate_request(request)
        params = dict(request.params or {})
        alpha = self._alpha(params)
        series, groups, unit = select_groups(request)
        data = statistics.identify_outliers(
            groups,
            method=params.get("method") or params.get("test") or "rout",
            alpha=alpha,
            q=params.get("q", 1.0),
            max_iterations=params.get("max_iterations", 10),
        )
        warnings = [str(item) for item in (data.pop("warnings", None) or [])]
        payload = {"series": series, "unit": unit, **data}
        return self._result(payload, warnings)


def _dose_curves(rows: list[dict]) -> list[tuple[str, list[float], list[float]]]:
    order: list[str] = []
    grouped: dict[str, tuple[list[float], list[float]]] = {}
    for row in rows:
        sample = str(row.get("sample") or "curve1")
        if sample not in grouped:
            grouped[sample] = ([], [])
            order.append(sample)
        xs, ys = grouped[sample]
        xs.append(float(row["concentration"]))
        ys.append(float(row["response"]))
    return [(sample, grouped[sample][0], grouped[sample][1]) for sample in order]


class SimpleLogisticRegressionBackend(_P1BackendBase):
    key = "simple_logistic_regression"
    description = "简单逻辑回归"
    purpose = "curve"
    param_keys = dialog_param_keys("simple_logistic_regression")
    formula = (
        "单变量 logistic 回归（group=数值 X、value=0/1 结果 Y）：statsmodels.api.Logit "
        "拟合 logit(p)=β₀+β₁X；系数/SE、OR、r2CS / r2TJ / r2N、deviance、似然比 χ²(1) "
        "检验与 Prism 一致。系数与 X when Y=50%（-β₀/β₁）的 CI 用 profile likelihood"
        "（χ²₁ 反演，scipy 一维嵌套优化），SE 用 delta 法；预测概率 ROC 用 "
        "roc_curve（Wilson/Brown 经验 SE）。"
    )

    def analyze(self, request: AnalysisRequest) -> AnalysisResult:
        validate_request(request)
        params = dict(request.params or {})
        alpha = self._alpha(params)
        series, rows, unit = select_dose_rows(
            request, what="简单逻辑回归", x_name="X", y_name="Y"
        )
        curves: list[dict] = []
        for sample, xs, ys in _dose_curves(rows):
            result = statistics.simple_logistic_regression(
                xs,
                ys,
                alpha=alpha,
                include_roc=_flag(params.get("roc_curve"), True),
            )
            curves.append({"sample": sample, **result})
        warnings: list[str] = []
        for item in curves:
            warnings.extend(str(text) for text in (item.pop("warnings", None) or []))
        payload: dict = {"series": series, "unit": unit}
        if len(curves) == 1:
            payload.update(curves[0])
        else:
            payload.update({"test": "simple_logistic_regression", "alpha": alpha, "curves": curves})
        return self._result(payload, warnings)


class DemingRegressionBackend(_P1BackendBase):
    key = "deming_regression"
    description = "Deming（Model II）回归"
    purpose = "curve"
    param_keys = dialog_param_keys("deming_regression")
    formula = (
        "Deming 回归（group=数值 X=MethodA、value=数值 Y=MethodB）：λ=(y_sd/x_sd)²"
        "（equal_sd 时 λ=1）；闭式 b=(Syy−λSxx+√((Syy−λSxx)²+4λSxy²))/(2Sxy)，"
        "a=ȳ−b·x̄（与 Prism seed 19 逐位一致）。SE 用留一 jackknife："
        "SE=√((n−1)/n·Σ(θᵢ−θ̄*)²)，CI=θ±t_{1−α/2,n−2}·SE；拟合优度沿用 Prism 字段："
        "lfv=OLS 残差平方和、syx=√(lfv/(n−2))、r²=Sxy²/(Sxx·Syy)、"
        "F=(r²/(1−r²))(n−2)。Y 预测区间用 jackknife SE（经验近似）。"
    )

    def analyze(self, request: AnalysisRequest) -> AnalysisResult:
        validate_request(request)
        params = dict(request.params or {})
        alpha = self._alpha(params)
        series, rows, unit = select_dose_rows(
            request, what="Deming 回归", x_name="X", y_name="Y"
        )
        curves: list[dict] = []
        for sample, xs, ys in _dose_curves(rows):
            result = statistics.deming_regression(
                xs,
                ys,
                sd_type=params.get("sd_type") or "equal_sd",
                x_sd=params.get("x_sd", 1.0),
                y_sd=params.get("y_sd", 1.0),
                alpha=alpha,
                y_ci=_flag(params.get("y_ci"), False),
                y_ci_x=params.get("y_ci_x", 0.0),
            )
            curves.append({"sample": sample, **result})
        warnings: list[str] = []
        for item in curves:
            warnings.extend(str(text) for text in (item.pop("warnings", None) or []))
        payload: dict = {"series": series, "unit": unit}
        if len(curves) == 1:
            payload.update(curves[0])
        else:
            payload.update({"test": "deming", "alpha": alpha, "curves": curves})
        return self._result(payload, warnings)


PYTHON_BACKENDS = (
    DescribeBackend(),
    TTestBackend(),
    RankTestBackend(),
    OneSampleTestBackend(),
    VarianceBackend(),
    NormalityBackend(),
    MultipleComparisonBackend(),
    AnovaBackend(),
    LinearRegressionBackend(),
    ProbitBackend(),
    QpcrFiguresBackend(),
    CorrelationBackend(),
    ContingencyBackend(),
    RocCurveBackend(),
    BlandAltmanBackend(),
    IdentifyOutliersBackend(),
    SimpleLogisticRegressionBackend(),
    DemingRegressionBackend(),
)

__all__ = [
    "VERSION",
    "PYTHON_BACKENDS",
    "DescribeBackend",
    "TTestBackend",
    "RankTestBackend",
    "OneSampleTestBackend",
    "VarianceBackend",
    "NormalityBackend",
    "MultipleComparisonBackend",
    "AnovaBackend",
    "LinearRegressionBackend",
    "ProbitBackend",
    "QpcrFiguresBackend",
    "CorrelationBackend",
    "ContingencyBackend",
    "RocCurveBackend",
    "BlandAltmanBackend",
    "IdentifyOutliersBackend",
    "SimpleLogisticRegressionBackend",
    "DemingRegressionBackend",
]
