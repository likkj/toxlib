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

from . import statistics  # noqa: E402
from core.design.figure_renderer import get_figure_renderer  # noqa: E402
from .figure import ensure_default_figure_renderer  # noqa: E402,F401  导入即注册默认渲染器
from .probit import DEFAULT_LEVEL, probit_analysis  # noqa: E402
from .rows import select_groups, select_regression_rows, triplets_from_long_rows  # noqa: E402

VERSION = "1.0.0"


#: 后端直接吃的「已规整三元组」行键（UI 录入层先把宽表投影成这三列）。
_PROBIT_TRIPLET_KEYS = ("dose", "ntested", "ndead")


def _probit_triplets(rows, params) -> list[dict]:
    """取 probit 的三元组输入：已是三元组行 → 直接用；否则按 params 从长表取。"""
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


class _GroupedBackend:
    """按 series / group 取值的后端基类；子类只实现 ``compute``。"""

    key = ""
    version = VERSION
    description = ""
    #: 分析库分组（UI 按注册表给的 purpose 分组，不再硬编码方法白名单）。
    purpose = ""
    #: 本后端接受的 params 键；CLI ``--param`` 据此拒绝拼错的参数。
    param_keys = ("alpha", "series", "test", "control", "equal_var", "group_by", "figure")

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
        data = {"series": series, "unit": unit, **data}
        figure = None
        if params.get("figure", True) is not False:
            figure = get_figure_renderer().grouped_bar(
                groups,
                annotations=annotations,
                alpha=alpha,
                title=self.description or self.key,
                ylabel=unit or "值",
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
    purpose = "compare"
    # 公式文案只给人看，不参与求值；照 statistics.describe 的实现写。
    formula = (
        "每组按 numpy 计算：均值 x̄=Σx/n，样本标准差 s=√(Σ(x−x̄)²/(n−1))，"
        "标准误 SEM=s/√n，并列中位数与极值；不做检验、不给 p 值。"
    )

    def compute(self, groups, params, alpha):
        return statistics.describe(groups), None


class TTestBackend(_GroupedBackend):
    key = "t_test"
    description = "t 检验"
    purpose = "compare"
    # 照 statistics.t_test：ttest_ind(equal_var=...) / ttest_rel。
    formula = (
        "两组均值比较：t=(x̄₁−x̄₂)/SE。Student 用合并方差与 df=n₁+n₂−2；"
        "Welch 用 SE=√(s₁²/n₁+s₂²/n₂) 与 Welch–Satterthwaite 近似 df"
        "（两者均为 scipy.stats.ttest_ind）；配对用 t=d̄/(s_d/√n)、df=n−1"
        "（scipy.stats.ttest_rel）；p 值双侧。"
    )

    def compute(self, groups, params, alpha):
        data = statistics.t_test(groups, test=params.get("test", "student"))
        p_value = data.get("p_value")
        mark = "*" if p_value is not None and p_value < alpha else ""
        return data, [mark, mark]


class RankTestBackend(_GroupedBackend):
    key = "rank_test"
    description = "秩检验（Mann-Whitney / Kruskal-Wallis）"
    purpose = "compare"
    # 照 statistics.rank_test：mannwhitneyu(alternative=two-sided) / kruskal。
    formula = (
        "Mann-Whitney U：两组秩和检验（scipy.stats.mannwhitneyu，双侧）；"
        "Kruskal-Wallis：多组秩的 H 检验（scipy.stats.kruskal，df=k−1）。"
        "不依赖正态假设。"
    )

    def compute(self, groups, params, alpha):
        data = statistics.rank_test(groups, test=params.get("test", "mannwhitney"))
        p_value = data.get("p_value")
        mark = "*" if p_value is not None and p_value < alpha else ""
        return data, [mark for _ in data["groups"]]


class VarianceBackend(_GroupedBackend):
    key = "variance_homogeneity"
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
    description = "多重比较（Tukey / Dunn / Games-Howell / Dunnett）"
    purpose = "compare"
    # 照 statistics.multiple_comparison 的四条分支与 compact_letter_display。
    formula = (
        "两两比较的校正 p 值与显著性字母：Tukey HSD"
        "（statsmodels pairwise_tukeyhsd）；Dunn 秩和 + Holm 校正"
        "（scikit-posthocs posthoc_dunn）；Games-Howell（不等方差，"
        "posthoc_games_howell）；Dunnett 仅与对照比较（posthoc_dunnett）。"
        "字母由 compact_letter_display 生成（Piepho 2004）。"
    )

    def compute(self, groups, params, alpha):
        data = statistics.multiple_comparison(
            groups,
            test=params.get("test", "tukey"),
            alpha=alpha,
            control=params.get("control"),
        )
        letters = data.get("letters")
        annotations = (
            [letters.get(name, "") for name in data["groups"]] if letters else None
        )
        return data, annotations


class AnovaBackend(_GroupedBackend):
    key = "anova"
    description = "单因素 ANOVA（等方差 / Welch + Brown-Forsythe）"
    purpose = "compare"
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
        data = statistics.anova(
            groups,
            equal_var=_flag(params.get("equal_var"), True),
            alpha=alpha,
        )
        return data, None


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
    param_keys = ("alpha", "series", "group_by", "invert_y")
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
        data = statistics.linear_regression(
            rows, invert_y=params.get("invert_y"), alpha=alpha
        )
        warnings = [str(item) for item in (data.get("warnings") or [])]
        data = {"series": series, "unit": unit, **data}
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

    输出对齐 SPSS 产物契约：``lcx``（35 档）+ ``lc50`` + 拟合系数/优度/迭代，
    CI 用 Fieller（``ci_method='fieller'``），见 ``adapters.analysis.probit``。
    """

    key = "probit"
    version = VERSION
    description = "急性 probit / LCx（LC50 与置信区间）"
    purpose = "dose"
    param_keys = (
        "alpha", "figure", "series", "group_by",
        "ndead_series", "ntested_series", "ntested_constant", "dose_column",
        "log_base", "level",
    )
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
            figure = get_figure_renderer().dose_response(
                data["lcx"],
                data["doses_used"],
                level=float(data["lc50"]["level"]),
                title=self.description,
                gof=data["goodness_of_fit"],
                note=note,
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
    param_keys = ("raw_files", "figure", "series")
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
        figures["relative_expression"] = get_figure_renderer().relative_expression(
            groups, title="相对表达量（2^(−ΔΔCt)）", note=note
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

        figures["melt_curves"] = get_figure_renderer().melt_curves(
            melt_curves,
            title="熔解曲线（−dF/dT，自算差分）",
            note="曲线 = 荧光对温度中心差分取负 + 3 点平滑；只画有效孔；不用仪器「导数」列",
        )
        threshold_values = sorted({round(value, 6) for value in thresholds.values()})
        figures["amplification_curves"] = get_figure_renderer().amplification_curves(
            amplification,
            thresholds=thresholds,
            cts=cts,
            title="扩增曲线（ΔRn 与 Ct 阈值）",
            note="ΔRn 用仪器已算好的值（不做二次归一化）；缺测点不补 0、不插值",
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


PYTHON_BACKENDS = (
    DescribeBackend(),
    TTestBackend(),
    RankTestBackend(),
    VarianceBackend(),
    NormalityBackend(),
    MultipleComparisonBackend(),
    AnovaBackend(),
    LinearRegressionBackend(),
    ProbitBackend(),
    QpcrFiguresBackend(),
)

__all__ = [
    "VERSION",
    "PYTHON_BACKENDS",
    "DescribeBackend",
    "TTestBackend",
    "RankTestBackend",
    "VarianceBackend",
    "NormalityBackend",
    "MultipleComparisonBackend",
    "AnovaBackend",
    "LinearRegressionBackend",
    "ProbitBackend",
    "QpcrFiguresBackend",
]
