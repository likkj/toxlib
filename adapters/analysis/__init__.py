"""分析后端（b-596 阶段 2b）。

- 契约与注册表在 ``core.design.analysis``；
- 内置实现：``backends``（六项 Python 统计）+ ``r_engine``（R drc 剂量效应）；
- 图：``figure.render_grouped_bar`` 产出 SVG 字符串；
- 产物落盘：``storage.write_analysis``；
- 插件入口只调 ``ensure_builtin_analyses``，重依赖留在本包（PyInstaller 可静态分析）。

本包不碰 ``core`` 的指标语义，也不替用户选检验：每个后端由 ``method`` key 单独调用。
"""

from __future__ import annotations

from typing import Any

from core.design.analysis import (
    AnalysisRequest,
    AnalysisRequestInvalid,
    AnalysisResult,
    AnalysisUnavailable,
    UnknownAnalysis,
    get_analysis,
    registered_analysis_backends,
    validate_request,
)

from . import plot_stage
from .errors import AnalysisFailed
from .figure import render_dose_response, render_grouped_bar
from .storage import (
    ANALYSIS_DIR,
    AnalysisIntegrityError,
    AnalysisNotFoundError,
    AnalysisStorageError,
    list_analyses,
    new_analysis_id,
    read_analysis,
    read_manifest,
    write_analysis,
)

_READY = False

#: b-895：这两个是「附加图」后端（绘图插件注册进 analysis 表），不进左侧分析库。
#: b-1112：``multiple_comparison`` 也不再作为左侧分析库条目，改成 ANOVA 参数区里的
#: 可选项（与 Prism 官方 one-way ANOVA 对话框一致）；它的注册 key / CLI / 插件声明仍
#: 保留，只是标 ``library=false``，由 UI 决定不放进分析库选择器。
LIBRARY_HIDDEN = frozenset({"boxplot", "line_chart", "multiple_comparison"})

#: b-1112 / b-1134：ANOVA 内嵌多重比较可选问题的值域与各问题允许的具体检验。
#: 旧调用（all/control + 旧检验 + 无新参数）走 statistics 旧路径，结果逐字不变。
_OLD_MC_TESTS = ("tukey", "dunn", "games_howell", "dunnett")
_ANOVA_MC_QUESTIONS = ("all", "control", "pairs", "trend")
_EQUAL_VAR_MC_TESTS = {
    "all": ("tukey", "dunn", "bonferroni", "sidak", "holm_sidak", "newman_keuls"),
    "control": ("dunnett", "bonferroni", "sidak", "holm_sidak"),
    "pairs": ("bonferroni", "sidak", "holm_sidak"),
    "trend": (),
}
_UNEQUAL_VAR_MC_TESTS = {
    "all": ("games_howell", "dunnett_t3", "tamhane_t2", "dunn"),
    "control": ("dunnett_t3", "tamhane_t2"),
    "pairs": ("games_howell", "dunnett_t3", "tamhane_t2"),
    "trend": (),
}
_ANOVA_MC_TESTS = {
    "all": _EQUAL_VAR_MC_TESTS["all"] + tuple(
        item for item in _UNEQUAL_VAR_MC_TESTS["all"] if item not in _EQUAL_VAR_MC_TESTS["all"]
    ),
    "control": _EQUAL_VAR_MC_TESTS["control"] + tuple(
        item for item in _UNEQUAL_VAR_MC_TESTS["control"]
        if item not in _EQUAL_VAR_MC_TESTS["control"]
    ),
    "pairs": _EQUAL_VAR_MC_TESTS["pairs"] + tuple(
        item for item in _UNEQUAL_VAR_MC_TESTS["pairs"]
        if item not in _EQUAL_VAR_MC_TESTS["pairs"]
    ),
    "trend": (),
}
_ANOVA_MC_DEFAULT_TESTS = {
    ("all", True): "tukey",
    ("all", False): "games_howell",
    ("control", True): "dunnett",
    ("control", False): "dunnett_t3",
    ("pairs", True): "bonferroni",
    ("pairs", False): "games_howell",
}


def _anova_allowed_mc_tests(question: str, equal_var: bool) -> tuple[str, ...]:
    """ANOVA 内嵌某问题 + 等方差取值下允许的检验（与 GUI schema 同口径）。"""
    table = _EQUAL_VAR_MC_TESTS if equal_var else _UNEQUAL_VAR_MC_TESTS
    return tuple(table.get(question, ()))


def _anova_default_mc_test(question: str, equal_var: bool) -> str:
    """某问题 + 等方差取值下的缺省检验。"""
    return _ANOVA_MC_DEFAULT_TESTS.get((question, bool(equal_var)), "")


def _bool_param(value: Any, default: bool = True) -> bool:
    """把 checkbox / ``--param`` 传上来的 true/false/字符串解析成布尔。"""
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip().lower() not in ("false", "0", "no", "off", "")
    return bool(value)


def run_analysis_composed(
    request: AnalysisRequest,
) -> tuple[AnalysisResult, dict[str, Any]]:
    """跑一次分析；单因素 ANOVA 选了多重比较时用同一批 rows 组合执行（b-1112/b-1134）。

    返回 ``(result, manifest_params)``：

    - 非 ANOVA、或 ANOVA 不带 ``mc_question`` / 为 ``none``：``result`` 与
      ``request.params`` 原样返回（旧请求 / 旧结果 / 旧 manifest 逐字不变）；
    - ANOVA 且 ``mc_question`` 为 ``all`` / ``control`` / ``pairs`` / ``trend``：
      先跑 ANOVA，再用同一批 rows 跑 ``multiple_comparison``（``figure=False``，
      透传 alpha / 路线 / FDR / 选项 / 枚举 / series / group_by），成功把结果挂到
      ``result.data["multiple_comparisons"]`` 并把 MC warnings 并入
      ``result.warnings``；``manifest_params`` 补规范化后的 ``mc_test`` /
      ``mc_question``（control 留空时按第一组并把生效对照记进 ``mc_control``）；
    - MC 任何校验或执行失败只进 ``warnings``，不拖垮 ANOVA（照 b-895 附加图口径）。
    """
    result = run_analysis(request)
    params = dict(request.params or {})
    if request.method != "anova":
        return result, params

    from .annotations import build_annotations_for_figure
    from .graph_meta import (
        auto_graph_enabled,
        resolve_annotation_configs,
        resolve_render_options,
    )

    auto_diff = auto_graph_enabled(params, "difference_ci")
    _ann_pair, _ann_cld, _ann_order = resolve_annotation_configs(params, "method")
    question = str(params.get("mc_question") or "").strip().lower()
    if question in ("", "none"):
        if auto_diff or _ann_pair is not None or _ann_cld is not None:
            extra: list[str] = []
            if auto_diff:
                extra.append("差异 CI 图未生成：未选择多重比较（mc_question 为空或 none）")
            if _ann_pair is not None or _ann_cld is not None:
                extra.append(
                    "显著性标注未挂：未选择多重比较（mc_question 为空或 none）"
                )
            return AnalysisResult(
                method=result.method,
                version=result.version,
                data=dict(result.data),
                figure=result.figure,
                warnings=list(result.warnings) + extra,
                schema_version=result.schema_version,
            ), params
        return result, params

    def with_warning(message: str, data: dict | None = None) -> AnalysisResult:
        messages = list(result.warnings) + [message]
        if auto_diff:
            messages.append(
                "差异 CI 图未生成：当前没有可用的多重比较结果（或该路线不提供置信区间）"
            )
        return AnalysisResult(
            method=result.method,
            version=result.version,
            data=dict(result.data) if data is None else data,
            figure=result.figure,
            warnings=messages,
            schema_version=result.schema_version,
        )

    if question not in _ANOVA_MC_QUESTIONS:
        return with_warning(
            f"多重比较（{question}）生成失败：不支持的多重比较问题 {question!r}"
            "（支持：all / control / pairs / trend / none）"
        ), params

    equal_var = _bool_param(params.get("equal_var"), True)
    approach = str(params.get("mc_approach") or "hypothesis").strip().lower()
    if approach not in ("hypothesis", "fdr", "none"):
        return with_warning(
            f"多重比较（{question}）生成失败：未知多重比较路线 {approach!r}"
            "（支持 hypothesis / fdr / none）"
        ), params

    normalized = dict(params)
    normalized["mc_question"] = question
    test = ""
    control = ""
    problem = ""

    if question == "trend":
        # 线性趋势只有一个 1 自由度检验：不需要具体两两检验选择。
        normalized["mc_test"] = "linear_trend"
    elif approach == "hypothesis":
        allowed = _anova_allowed_mc_tests(question, equal_var)
        test = str(params.get("mc_test") or "").strip().lower()
        if not test:
            test = _anova_default_mc_test(question, equal_var)
        normalized["mc_test"] = test
        if test not in allowed:
            if question == "all" and test == "tukey":
                problem = (
                    "Tukey HSD 需要假设方差相等（equal_var=true）；"
                    "不等方差请改用 games_howell / dunnett_t3 / tamhane_t2 / dunn"
                )
            elif question == "all" and test == "games_howell":
                problem = (
                    "Games-Howell 用于不假设方差相等（equal_var=false）；"
                    "等方差请改用 tukey / bonferroni / sidak / holm_sidak / newman_keuls"
                )
            elif question == "control":
                allowed_text = " / ".join(allowed)
                problem = f"未知多重比较类型：{test}（control 支持：{allowed_text}）"
            else:
                allowed_text = " / ".join(allowed)
                problem = f"未知多重比较类型：{test}（{question} 支持：{allowed_text}）"
        elif question == "control":
            control = str(params.get("mc_control") or "").strip()
            if control:
                normalized["mc_control"] = control
        elif question == "pairs":
            spec = params.get("mc_pairs")
            if not str(spec or "").strip():
                problem = "预选配对为空：请填写 A-B 或 A vs B（最多 40 对）"
    else:
        # FDR / 不校正：具体检验由 base 口径决定，忽略 mc_test。
        normalized.pop("mc_test", None)

    if problem:
        return with_warning(f"多重比较（{test or question}）生成失败：{problem}"), normalized

    mc_params: dict[str, Any] = {
        "test": test or "tukey",
        "alpha": params.get("alpha", 0.05),
        "figure": False,
    }
    for key in ("series", "group_by"):
        value = params.get(key)
        if value not in (None, "", [], ()):
            mc_params[key] = value
    if question == "control" and control:
        mc_params["control"] = control

    # b-1134：新路线 / 选项 / 目标只在确实非默认或需要时传给 MC，旧请求的
    # mc_params 与旧结果形状保持逐字不变。
    # b-1149：新图/标注参数（Format Pairwise/CLD、auto_graphs difference_ci）需要
    # 扩展 MC 路径提供的 difference/CI 字段；只在显式给新键时触发（旧请求不变）。
    graph_needs_mc = (
        _ann_pair is not None
        or _ann_cld is not None
        or _ann_order is not None
        or auto_diff
    )
    needs_question = (
        question in ("pairs", "trend")
        or approach != "hypothesis"
        or test not in _OLD_MC_TESTS
        or graph_needs_mc
    )
    if needs_question:
        mc_params["mc_question"] = question
    if approach != "hypothesis":
        mc_params["mc_approach"] = approach
        for key in ("mc_fdr_method", "mc_fdr_q", "mc_swap_direction", "mc_adjusted_p", "mc_alpha"):
            if key in params and params.get(key) not in (None, ""):
                mc_params[key] = params.get(key)
        if "distribution" in params and params.get("distribution") not in (None, ""):
            mc_params["distribution"] = params.get("distribution")
        mc_params["equal_var"] = equal_var
    else:
        for key in ("mc_swap_direction", "mc_adjusted_p", "mc_alpha"):
            if key in params and params.get(key) not in (None, ""):
                mc_params[key] = params.get(key)
        if needs_question:
            mc_params["equal_var"] = equal_var
        if "distribution" in params and params.get("distribution") not in (None, ""):
            mc_params["distribution"] = params.get("distribution")
    if question == "pairs" and params.get("mc_pairs") not in (None, ""):
        mc_params["mc_pairs"] = params.get("mc_pairs")
    # b-1151：显式 cld_sort 或 format_cld/graph_specs 标注里的排序口径要透传给内嵌
    # MC（legacy 默认 / semantic opt-in），否则 semantic 会被静默忽略；缺省不传，
    # 旧请求的 mc_params 与旧结果逐字不变。
    if _ann_order is not None:
        mc_params["cld_sort"] = _ann_order

    try:
        mc_result = run_analysis(
            AnalysisRequest(
                method="multiple_comparison", rows=request.rows, params=mc_params
            )
        )
    except (UnknownAnalysis, AnalysisRequestInvalid, AnalysisUnavailable, AnalysisFailed) as exc:
        return with_warning(f"多重比较（{test or question}）生成失败：{exc}"), normalized
    except Exception as exc:  # 多重比较后端自身异常同样不拖垮 ANOVA
        return with_warning(
            f"多重比较（{test or question}）生成失败：{type(exc).__name__}: {exc}"
        ), normalized

    data = dict(result.data)
    data["multiple_comparisons"] = dict(mc_result.data)
    actual_test = str(mc_result.data.get("test") or test or "").strip()
    if actual_test:
        normalized["mc_test"] = actual_test
    if question == "control" and not control:
        # 留空 = 第一组：把统计函数实际选用的对照组规范化进 manifest.params。
        effective = str(mc_result.data.get("control") or "").strip()
        if effective:
            normalized["mc_control"] = effective

    composed_warnings = list(result.warnings) + list(mc_result.warnings)
    figure_override = None
    pair_cfg, cld_cfg, _order = resolve_annotation_configs(params, "method")
    if pair_cfg is not None or cld_cfg is not None:
        design = str(params.get("design") or "unpaired").strip().lower()
        if design in ("paired", "matched", "repeated"):
            composed_warnings.append(
                "ANOVA 重复测量图暂不挂显著性标注（经验近似边界；GLM/混合模型路线）"
            )
        elif result.figure is not None and params.get("figure", True) is not False:
            try:
                from .rows import select_groups

                _series, groups_sel, unit = select_groups(request)
                ann, ann_warnings = build_annotations_for_figure(
                    params, mc_result.data, list(groups_sel), "method"
                )
                composed_warnings.extend(ann_warnings)
                if ann is not None:
                    fmt, axes_spec = resolve_render_options(params, "method")
                    from core.design.analysis import get_analysis

                    figure_override = plot_stage.render_plot(
                        {
                            "plot": "grouped_bar",
                            "data": {"groups": groups_sel},
                            "spec": {
                                "format": fmt,
                                "axes": axes_spec,
                                "annotations": ann,
                                "meta": {"alpha": params.get("alpha", 0.05)},
                            },
                            "labels": {
                                "title": str(
                                    getattr(get_analysis("anova"), "description", "")
                                    or "anova"
                                ),
                                "y": unit or "值",
                            },
                        },
                        params=params,
                    )
            except Exception as exc:
                composed_warnings.append(f"ANOVA 图挂显著性标注失败：{exc}")

    figures_data = (
        dict(data.get("figures"))
        if isinstance(data.get("figures"), dict)
        else {}
    )
    if auto_diff:
        pairs = mc_result.data.get("pairs") or []
        fmt, axes_spec = resolve_render_options(params, "method")
        try:
            figures_data["difference_ci"] = plot_stage.render_plot(
                {
                    "plot": "difference_ci",
                    "data": {"pairs": pairs},
                    "spec": {
                        "format": fmt,
                        "axes": axes_spec,
                        "meta": {
                            "alpha": params.get("alpha", 0.05),
                            "name": "difference_ci",
                        },
                    },
                    "labels": {"title": "均值差 95% CI"},
                },
                params=params,
            )
        except Exception as exc:
            composed_warnings.append(f"差异 CI 图（difference_ci）未生成：{exc}")
    if figures_data:
        data["figures"] = figures_data

    composed = AnalysisResult(
        method=result.method,
        version=result.version,
        data=data,
        figure=figure_override if figure_override is not None else result.figure,
        warnings=composed_warnings,
        schema_version=result.schema_version,
    )
    return composed, normalized


def ensure_builtin_analyses() -> None:
    """导入并注册内置分析后端；依赖缺失时抛 ``AnalysisUnavailable``。"""
    global _READY
    if _READY:
        return
    try:
        from .builtin import register_builtin_analyses
    except ImportError as exc:  # 可选 extra ``analysis`` 没装
        raise AnalysisUnavailable(f"分析依赖未安装：{exc}") from exc
    register_builtin_analyses()
    _READY = True


def analysis_methods() -> list[dict[str, Any]]:
    """全部可用分析后端（key / version / description / formula）。

    ``formula`` 是给人看的公式文案，**不参与求值**；与 ``description``（界面标签）
    分开，因为标签要求短，公式要能说明实际算法。

    b-987：额外给 ``purpose``（分析库分组，UI 据此分组，不再硬编码方法白名单）、
    ``library``（是否进分析库；附加图后端为 false）、以及注册来源自省
    ``source`` / ``active`` / ``choice`` / ``conflict``——CLI 与 UI 看到同一套能力视图。
    """
    from core.design import registry_sources

    ensure_builtin_analyses()
    methods: list[dict[str, Any]] = []
    for backend in registered_analysis_backends():
        key = backend.key
        choice = registry_sources.choice_for("analysis", key)
        candidates = registry_sources.candidates_for("analysis", key)
        methods.append(
            {
                "key": key,
                "version": backend.version,
                "description": str(getattr(backend, "description", "") or ""),
                "formula": str(getattr(backend, "formula", "") or ""),
                "purpose": str(getattr(backend, "purpose", "") or ""),
                "library": bool(getattr(backend, "library", True))
                and key not in LIBRARY_HIDDEN,
                "source": registry_sources.active_source("analysis", key),
                "active": True,
                "choice": choice,
                "conflict": len(candidates) > 1 and choice is None,
            }
        )
    return methods


def run_analysis(request: AnalysisRequest) -> AnalysisResult:
    """按 ``request.method`` 取后端并执行。"""
    ensure_builtin_analyses()
    validate_request(request)
    from .dialog_schema import validate_dialog_params

    validate_dialog_params(request.method, request.params)
    return get_analysis(request.method).analyze(request)


__all__ = [
    "AnalysisRequest",
    "AnalysisResult",
    "AnalysisUnavailable",
    "AnalysisFailed",
    "AnalysisStorageError",
    "AnalysisNotFoundError",
    "AnalysisIntegrityError",
    "ANALYSIS_DIR",
    "ensure_builtin_analyses",
    "analysis_methods",
    "LIBRARY_HIDDEN",
    "run_analysis",
    "run_analysis_composed",
    "render_grouped_bar",
    "render_dose_response",
    "new_analysis_id",
    "write_analysis",
    "read_manifest",
    "list_analyses",
    "read_analysis",
]
