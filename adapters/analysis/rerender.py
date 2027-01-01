"""受控重绘（rerender）：读既有 analysis_id → 不重算统计 → 按新图规格重绘 → 写新 analysis_id（b-1149）。

边界：

- **不重算统计**：新目录的 ``stats.json`` 是源 ``stats.json`` 的逐字拷贝（同一 dict
  经同一序列化写回）；只从记录的原始长表重新投影绘图所需的组/曲线（不改任何检验量）。
- **不覆写旧目录**：旧 ``analysis/<id>/`` 只读；新产物写到另一个 ``analysis_id``
  （``write_analysis`` 目录已存在即拒绝，天然保证）。
- 方法图、boxplot/line_chart 附加图、auto_graphs 自动图（残差/QQ/差异 CI/回归残差）
  可按新 ``graph_specs`` / ``format_*`` 重绘；不支持的图（如 R drc 图 / 熔解扩增曲线）
  沿用源 SVG 并写 warning，不伪造、不重算。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from . import plot_stage, statistics
from .annotations import build_annotations_for_figure
from .graph_meta import (
    GraphSpecInvalid,
    auto_graph_enabled,
    resolve_annotation_configs,
    resolve_render_options,
    validate_auto_graphs,
    validate_format_axes,
    validate_format_cld,
    validate_format_graph,
    validate_format_pairwise,
    validate_graph_specs,
)
from .storage import (
    AnalysisStorageError,
    new_analysis_id as _allocate_analysis_id,
    read_analysis,
    validate_analysis_id,
    write_analysis,
)

_AUTO_FIGURE_NAMES = ("residual_plot", "qq_plot", "difference_ci", "regression_residuals")
_AUTO_FIGURE_KEYS = _AUTO_FIGURE_NAMES


def _auto_graph_override_map(value: Any) -> dict[str, bool]:
    """把本次 ``auto_graphs`` 覆盖归一成 {键: 布尔}；未提及的键不出现。"""
    if value is True:
        return {key: True for key in _AUTO_FIGURE_KEYS}
    if value is False:
        return {key: False for key in _AUTO_FIGURE_KEYS}
    if isinstance(value, Mapping):
        return {
            str(key): bool(item)
            for key, item in value.items()
            if str(key) in _AUTO_FIGURE_KEYS
        }
    return {}


# b-1711 C1 / b-1713 C1：自动图 warning 文案前缀 → auto_graphs 候选键集合的集中映射
# （前缀锚定在文案开头）。两个来源一视同仁：
# - rerender 自己产出「自动图 <key> 未生成：…」/「自动图 <key> 暂不支持受控重绘（沿用源图）」，
#   前缀由 _AUTO_FIGURE_NAMES 拼出，不在此表；
# - analysis_run（GUI/CLI 同源 run_analysis_composed）写入源 manifest.warnings 的文案：
#   adapters/analysis/__init__.py:146/165/386（差异 CI 图）、
#   adapters/analysis/backends.py:126/132（残差图，residual_plot 与 qq_plot 请求共用同一条
#   文案 → 候选 ("residual_plot", "qq_plot")）、153（残差图带键名）、170（Q-Q 图）、
#   763（回归残差图）。
# 只做开头匹配，避免误伤「混合模型路径暂不返回残差数据…」等非自动图 warning。
AUTO_WARNING_KEY_PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("回归残差图", ("regression_residuals",)),
    ("差异 CI 图", ("difference_ci",)),
    ("残差图未生成", ("residual_plot", "qq_plot")),
    ("残差图", ("residual_plot",)),
    ("Q-Q 图", ("qq_plot",)),
    ("QQ 图", ("qq_plot",)),
)


def _auto_warning_keys(text: str) -> tuple[str, ...]:
    """自动图类 warning → 候选 auto_graphs 键集合（空元组 = 非自动图）。

    b-1713 C1：共享文案「残差图未生成：…」归属不确定，返回
    ``("residual_plot", "qq_plot")``；带键名/单一来源文案仍是单键。
    """
    stripped = str(text).lstrip()
    for key in _AUTO_FIGURE_NAMES:
        if stripped.startswith(f"自动图 {key}"):
            return (key,)
    for prefix, keys in AUTO_WARNING_KEY_PATTERNS:
        if stripped.startswith(prefix):
            return keys
    return ()


def _auto_warning_key(text: str) -> str | None:
    """兼容入口：返回候选集合的首个键，非自动图返回 None。"""
    keys = _auto_warning_keys(text)
    return keys[0] if keys else None


def _warn_key(text: str) -> str:
    return " ".join(str(text).split())


def _combined_warnings(
    source_warnings: Any,
    new_warnings: list[str],
    new_params: Mapping[str, Any],
    attempted_auto_keys: set[str],
) -> list[str]:
    """语义重建 warnings（b-1709 F2）：[保留的源 warning] + 本次 new_warnings。

    - 自动图类源 warning（「自动图 <key> …」与 analysis_run 的「差异 CI 图 / 残差图 /
      Q-Q 图 / 回归残差图 …」两种文案，见 ``AUTO_WARNING_KEY_PATTERNS``）：按候选键集合
      判断（b-1713 C1，共享文案「残差图未生成：…」→ {residual_plot, qq_plot}）——至少一个
      候选键在新 ``auto_graphs`` 中仍开启且本次未重算 → 保留（去重）；全部候选键关闭或
      全部已在本次重算（无论成败，以 ``new_warnings`` 为准）→ 丢弃。
    - 非自动图类源 warning：本次未复现（规范化文本不在 ``new_warnings``）才保留，
      按规范化文本去重保序。
    """
    new_keys = {_warn_key(item) for item in new_warnings}
    kept: list[str] = []
    seen: set[str] = set()
    for raw in source_warnings or []:
        text = str(raw)
        key = _warn_key(text)
        if not key or key in seen or key in new_keys:
            continue
        auto_keys = _auto_warning_keys(text)
        if auto_keys:
            if not any(
                auto_graph_enabled(new_params, candidate)
                and candidate not in attempted_auto_keys
                for candidate in auto_keys
            ):
                continue
        seen.add(key)
        kept.append(text)
    return kept + list(new_warnings)


def _merge_auto_graphs(base: Any, override: Any) -> dict[str, bool]:
    """源 ``params.auto_graphs`` 与本次覆盖逐键合并（未给键沿用源值）。"""
    merged: dict[str, bool] = {}
    if base is True:
        merged.update({key: True for key in _AUTO_FIGURE_KEYS})
    elif isinstance(base, Mapping):
        merged.update(
            {
                str(key): bool(item)
                for key, item in base.items()
                if str(key) in _AUTO_FIGURE_KEYS
            }
        )
    if override is True:
        merged.update({key: True for key in _AUTO_FIGURE_KEYS})
    elif override is False:
        merged.update({key: False for key in _AUTO_FIGURE_KEYS})
    elif isinstance(override, Mapping):
        merged.update({str(key): bool(item) for key, item in override.items()})
    return merged


_ALLOWED_OVERRIDE_KEYS = {
    "graph_specs",
    "format_graph",
    "format_axes",
    "format_pairwise",
    "format_cld",
    "cld_sort",
    "auto_graphs",
    "p_style",
    "p_digits",
    "alpha",
    "plot_engine",
}


def _validate_overrides(overrides: Mapping[str, Any]) -> dict[str, Any]:
    unknown = set(overrides) - _ALLOWED_OVERRIDE_KEYS
    if unknown:
        raise GraphSpecInvalid(
            f"rerender 不接受这些参数：{sorted(unknown)}（只允许图规格/格式/标注覆盖）"
        )
    cleaned: dict[str, Any] = {}
    for key, value in overrides.items():
        if value in (None, ""):
            continue
        try:
            if key == "graph_specs":
                cleaned[key] = validate_graph_specs(value)
            elif key == "format_graph":
                cleaned[key] = validate_format_graph(value)
            elif key == "format_axes":
                cleaned[key] = validate_format_axes(value)
            elif key == "format_pairwise":
                cleaned[key] = validate_format_pairwise(value)
            elif key == "format_cld":
                cleaned[key] = validate_format_cld(value)
            elif key == "auto_graphs":
                cleaned[key] = validate_auto_graphs(value)
            elif key == "cld_sort":
                normalized = str(value).strip().lower()
                if normalized not in ("legacy", "semantic"):
                    raise GraphSpecInvalid(
                        f"cld_sort 的取值 {value!r} 不在可选值（legacy / semantic）内"
                    )
                cleaned[key] = normalized
            else:
                cleaned[key] = value
        except GraphSpecInvalid:
            raise
    return cleaned


def _rows_for_records(root: Path, manifest: Mapping[str, Any]):
    record_ids = [str(item) for item in (manifest.get("record_ids") or [])]
    if not record_ids:
        return [], []
    from adapters.ui.server import _analysis_record_rows_split
    from core.presentation.stats_input import build_stats_input

    load_warnings: list[str] = []
    measured, derived, _exps = _analysis_record_rows_split(
        str(root), record_ids, manifest.get("experiment"), load_warnings
    )
    stats = build_stats_input(measured, derived_rows=derived)
    return list(stats["rows"]), list(load_warnings)


def _method_description(method: str) -> str:
    try:
        from adapters.analysis import ensure_builtin_analyses
        from core.design.analysis import get_analysis

        ensure_builtin_analyses()
        backend = get_analysis(method)
        return str(getattr(backend, "description", "") or method)
    except Exception:
        return str(method)


def _groups_for_method(method: str, rows, params):
    """只做数据投影（不跑检验）：返回 (groups OrderedDict, unit)。"""
    from core.design.analysis import AnalysisRequest
    from .rows import select_groups

    request = AnalysisRequest(method=method, rows=rows, params=params)
    design = str(params.get("design") or "").strip().lower()
    if method == "anova" and design in ("paired", "matched", "repeated"):
        try:
            from . import repeated_r
            from .rows import pick_series

            series = pick_series(request)
            observations, _pairing, unit = repeated_r.prepare_repeated_rows(
                rows,
                series=series,
                condition_column="group",
                subject_columns=repeated_r.DEFAULT_SUBJECT_COLUMNS,
                allow_unbalanced=True,
            )
            groups: dict[str, list[float]] = {}
            for item in observations:
                groups.setdefault(str(item["condition"]), []).append(float(item["value"]))
            return groups, unit
        except Exception:
            pass
    _series, groups, unit = select_groups(request)
    return dict(groups), unit


def _legacy_annotations(method: str, result_data: Mapping[str, Any], names):
    if method == "multiple_comparison":
        letters = result_data.get("letters")
        if isinstance(letters, Mapping):
            return [letters.get(name, "") for name in names]
        return None
    if method == "t_test":
        p_value = result_data.get("p_value")
        alpha = float(result_data.get("alpha", 0.05)) if result_data.get("alpha") is not None else 0.05
        mark = "*" if p_value is not None and float(p_value) < alpha else ""
        return [mark, mark][: len(names)] or None
    if method == "one_sample_test":
        results = result_data.get("results") or []
        alpha = float(result_data.get("alpha", 0.05)) if result_data.get("alpha") is not None else 0.05
        marks = [
            "*" if row.get("p_value") is not None and float(row["p_value"]) < alpha else ""
            for row in results
        ]
        if len(marks) != len(names):
            marks = [""] * len(names)
        return marks
    if method == "rank_test":
        p_value = result_data.get("p_value")
        alpha = float(result_data.get("alpha", 0.05)) if result_data.get("alpha") is not None else 0.05
        mark = "*" if p_value is not None and float(p_value) < alpha else ""
        return [mark for _name in names]
    return None


def _semantic_and_legacy_mc_letters(
    mc_data: Mapping[str, Any], params: Mapping[str, Any]
) -> dict[str, Any]:
    """cld_sort=semantic 时从存储的 matrix/means 自算语义字母（不重算检验）。"""
    matrix = mc_data.get("matrix")
    groups = mc_data.get("groups")
    if not isinstance(matrix, list) or not isinstance(groups, list):
        return dict(mc_data)
    order = str(params.get("cld_sort") or "").strip().lower()
    if order != "semantic":
        return dict(mc_data)
    summary = mc_data.get("summary") or []
    means = {
        str(row.get("group")): row.get("mean")
        for row in summary
        if isinstance(row, Mapping) and row.get("mean") is not None
    }
    try:
        semantic = statistics.compact_letters_semantic(
            matrix,
            [str(name) for name in groups],
            float(mc_data.get("mc_alpha", mc_data.get("alpha", 0.05))),
            means=means or None,
            identifier="upper",
        )
        out = dict(mc_data)
        out["letters"] = semantic
        return out
    except Exception:
        return dict(mc_data)


def _method_annotations(method: str, result_data: Mapping[str, Any], params: Mapping[str, Any], names):
    pair_cfg, cld_cfg, _order = resolve_annotation_configs(params, "method")
    if method in ("multiple_comparison", "anova"):
        source = result_data if method == "multiple_comparison" else (result_data.get("multiple_comparisons") or {})
        mc_data = _semantic_and_legacy_mc_letters(source, params)
        if pair_cfg is not None or cld_cfg is not None:
            ann, warnings = build_annotations_for_figure(params, mc_data, list(names), "method")
            return ann, warnings
        order = str(params.get("cld_sort") or "").strip().lower()
        if method == "multiple_comparison":
            if order == "semantic" and isinstance(mc_data.get("letters"), Mapping):
                return [mc_data["letters"].get(name, "") for name in names], []
            return _legacy_annotations(method, result_data, names), []
        if order == "semantic" and isinstance(mc_data.get("letters"), Mapping):
            return [mc_data["letters"].get(name, "") for name in names], []
        return None, []
    if pair_cfg is not None or cld_cfg is not None:
        # 无多重比较数据的方法：显式降级（不造数）。
        ann, warnings = build_annotations_for_figure(params, {}, list(names), "method")
        return ann, warnings
    return _legacy_annotations(method, result_data, names), []


def _render_grouped_method(
    method, rows, params, result_data, figure_name="method", engine=None
):
    groups, unit = _groups_for_method(method, rows, params)
    if not groups:
        raise ValueError("没有可画的组")
    annotations, warnings = _method_annotations(method, result_data, params, list(groups))
    fmt, axes_spec = resolve_render_options(params, figure_name)
    title = params.get("title") or _method_description(method)
    svg = plot_stage.render_plot(
        {
            "plot": "grouped_bar",
            "data": {"groups": groups},
            "spec": {
                "format": fmt,
                "axes": axes_spec,
                "annotations": annotations,
                "meta": {"alpha": params.get("alpha", 0.05)},
            },
            "labels": {"title": title, "y": unit or "值"},
        },
        engine=engine,
    )
    return svg, warnings


def _render_probit_figure(rows, params, result_data, figure_name="method", engine=None):
    lcx = result_data.get("lcx") or []
    doses = result_data.get("doses_used") or []
    if not lcx:
        raise ValueError("结果里没有 LCx 数据，无法重绘概率单位图")
    lc50 = result_data.get("lc50") or {}
    level = float(lc50.get("level", params.get("level", 0.5)))
    note = None
    if any(row.get("ci_low") is None for row in lcx):
        raw_warnings = [str(item) for item in (result_data.get("warnings") or [])]
        note = (
            "死亡率过低，置信区间不可靠"
            if "死亡率过低，置信区间不可靠" in raw_warnings
            else "部分概率档的置信区间不可用"
        )
    fmt, axes_spec = resolve_render_options(params, figure_name)
    svg = plot_stage.render_plot(
        {
            "plot": "dose_response",
            "data": {
                "lcx": lcx,
                "doses": doses,
                "gof": result_data.get("goodness_of_fit"),
            },
            "spec": {
                "format": fmt,
                "axes": axes_spec,
                "meta": {"level": level},
            },
            "labels": {
                "title": params.get("title") or _method_description("probit"),
                "note": note,
            },
        },
        engine=engine,
    )
    return svg, []


def _render_boxplot_extra(rows, params, figure_name="boxplot", engine=None):
    request = plot_stage.build_extra_plot_request("boxplot", rows, params)
    return plot_stage.render_plot(request, engine=engine)


def _render_line_chart_extra(rows, params, figure_name="line_chart", engine=None):
    request = plot_stage.build_extra_plot_request("line_chart", rows, params)
    return plot_stage.render_plot(request, engine=engine)


def _regression_residual_curves(rows, params, result_data):
    from core.design.analysis import AnalysisRequest
    from .rows import select_regression_rows

    request = AnalysisRequest(method="linear_regression", rows=rows, params=params)
    _series, input_rows, _unit = select_regression_rows(request)
    stored = {
        str(curve.get("sample")): curve
        for curve in (result_data.get("curves") or [])
        if isinstance(curve, Mapping)
    }
    grouped: dict[str, list[tuple[float, float]]] = {}
    for item in input_rows:
        sample = str(item.get("sample") or "curve1")
        grouped.setdefault(sample, []).append(
            (float(item["concentration"]), float(item["response"]))
        )
    curves = []
    for sample, pairs in grouped.items():
        curve = stored.get(sample)
        if not curve:
            continue
        slope = float(curve.get("slope"))
        intercept = float(curve.get("intercept"))
        xs = [item[0] for item in pairs]
        ys = [item[1] for item in pairs]
        fitted = [slope * value + intercept for value in xs]
        curves.append(
            {
                "sample": sample,
                "residuals": {
                    "x": xs,
                    "fitted": fitted,
                    "values": [y - fit for y, fit in zip(ys, fitted)],
                },
            }
        )
    if not curves:
        raise ValueError("结果里没有可用的回归系数，无法重绘回归残差")
    return curves


def _render_auto_figure(name, params, result_data, rows, figure_name=None, engine=None):
    key = figure_name or name
    fmt, axes_spec = resolve_render_options(params, key)
    if name == "difference_ci":
        mc = result_data.get("multiple_comparisons") or {}
        pairs = mc.get("pairs") or result_data.get("pairs") or []
        request = {
            "plot": "difference_ci",
            "data": {"pairs": pairs},
            "spec": {
                "format": fmt,
                "axes": axes_spec,
                "meta": {
                    "alpha": params.get("alpha", 0.05),
                    "name": name,
                },
            },
            "labels": {"title": "均值差 95% CI"},
        }
        return plot_stage.render_plot(request, engine=engine)
    if name in ("residual_plot", "qq_plot"):
        residuals = result_data.get("residuals")
        if not isinstance(residuals, Mapping):
            raise ValueError("结果里没有残差数据（如混合模型路径或残差未生成）")
        title = "残差图" if name == "residual_plot" else "Q-Q 图"
        request = {
            "plot": name,
            "data": {"residuals": residuals},
            "spec": {
                "format": fmt,
                "axes": axes_spec,
                "meta": {"name": name},
            },
            "labels": {"title": title},
        }
        return plot_stage.render_plot(request, engine=engine)
    if name == "regression_residuals":
        curves = _regression_residual_curves(rows, params, result_data)
        request = {
            "plot": "regression_residuals",
            "data": {"curves": curves},
            "spec": {
                "format": fmt,
                "axes": axes_spec,
                "meta": {"name": name},
            },
            "labels": {"title": "回归残差"},
        }
        return plot_stage.render_plot(request, engine=engine)
    raise ValueError(f"未知自动图：{name}")


def _render_method_figure(method, rows, params, result_data, figure_name="method", engine=None):
    grouped_methods = {
        "describe",
        "t_test",
        "rank_test",
        "one_sample_test",
        "variance_homogeneity",
        "normality",
        "multiple_comparison",
        "anova",
    }
    if method in grouped_methods:
        return _render_grouped_method(
            method, rows, params, result_data, figure_name, engine=engine
        )
    if method == "probit":
        return _render_probit_figure(
            rows, params, result_data, figure_name, engine=engine
        )
    if method == "boxplot":
        return _render_boxplot_extra(rows, params, figure_name, engine=engine), []
    if method == "line_chart":
        return _render_line_chart_extra(rows, params, figure_name, engine=engine), []
    if method == "linear_regression":
        return None, []
    return None, [f"方法 {method} 的图不支持受控重绘（沿用原图）"]


def rerender_analysis(
    root: Path | str,
    analysis_id: str,
    overrides: Mapping[str, Any] | None = None,
    *,
    new_analysis_id: str | None = None,
) -> dict[str, Any]:
    """受控重绘主入口；返回与 ``read_analysis`` 同形的结果（附 figure_names / rerendered_from）。"""
    validate_analysis_id(analysis_id)
    root_path = Path(root).resolve()
    source = read_analysis(root_path, analysis_id)
    manifest = dict(source.get("manifest") or {})
    result_data = source.get("result")
    if not isinstance(result_data, dict):
        raise AnalysisStorageError("源分析的 stats.json 不是对象，无法重绘")
    result_data = dict(result_data)
    source_figures = dict(source.get("figures") or {})
    source_figure = source.get("figure") or ""
    method = str(manifest.get("method") or "")
    source_id = str(manifest.get("analysis_id") or analysis_id)

    cleaned = _validate_overrides(dict(overrides or {}))
    source_params = dict(manifest.get("params") or {})
    new_params = dict(source_params)
    for key, value in cleaned.items():
        new_params[key] = value
    has_auto_override = "auto_graphs" in cleaned
    auto_override_map = (
        _auto_graph_override_map(cleaned.get("auto_graphs")) if has_auto_override else {}
    )
    if has_auto_override:
        # 逐键合并：未给键沿用源 auto_graphs（不丢源设置），给 false 的键关闭。
        new_params["auto_graphs"] = _merge_auto_graphs(
            source_params.get("auto_graphs"), cleaned.get("auto_graphs")
        )

    # 绘图引擎选择：本次覆盖的 plot_engine > 源 manifest.figure_engine > builtin。
    engine = plot_stage.resolve_engine(params=new_params, manifest=manifest)

    target_id = str(new_analysis_id) if new_analysis_id else _allocate_analysis_id()
    validate_analysis_id(target_id)
    if target_id == source_id:
        raise AnalysisStorageError("新 analysis_id 不能与源分析相同（旧目录不可覆写）")

    new_warnings: list[str] = []
    attempted_auto_keys: set[str] = set()
    rows: list[dict[str, Any]] = []
    try:
        rows, load_warnings = _rows_for_records(root_path, manifest)
        new_warnings.extend(load_warnings)
    except Exception as exc:
        new_warnings.append(f"重绘读取源记录失败：{exc}")

    original_names = [str(name) for name in (manifest.get("figures") or [])]
    had_single = bool(manifest.get("has_figure")) and not original_names

    method_svg = None
    try:
        method_svg, method_warnings = _render_method_figure(
            method, rows, new_params, result_data, "method", engine=engine
        )
        new_warnings.extend(method_warnings or [])
    except Exception as exc:
        new_warnings.append(f"方法图重绘失败（{method}）：{exc}")
        method_svg = None

    figures_out: dict[str, str] | None = None
    figure_out: str | None = None
    if original_names:
        produced: dict[str, str] = {}
        for name in original_names:
            if name == "method":
                if method_svg:
                    produced["method"] = method_svg
                elif source_figures.get("method"):
                    produced["method"] = source_figures["method"]
                    new_warnings.append("方法图重绘不可用，沿用源图")
            elif name in ("boxplot", "line_chart"):
                try:
                    renderer = (
                        _render_boxplot_extra if name == "boxplot" else _render_line_chart_extra
                    )
                    produced[name] = renderer(rows, new_params, name, engine=engine)
                except Exception as exc:
                    new_warnings.append(f"图 {name}（{method}）暂不支持受控重绘（沿用源图）")
                    if source_figures.get(name):
                        produced[name] = source_figures[name]
            elif name in _AUTO_FIGURE_NAMES:
                if auto_override_map.get(name) is False:
                    # 本次覆盖显式关闭该自动图：不重绘、不出现在新结果。
                    continue
                attempted_auto_keys.add(name)
                try:
                    produced[name] = _render_auto_figure(
                        name, new_params, result_data, rows, name, engine=engine
                    )
                except Exception as exc:
                    new_warnings.append(f"自动图 {name} 暂不支持受控重绘（沿用源图）")
                    if source_figures.get(name):
                        produced[name] = source_figures[name]
            else:
                if source_figures.get(name):
                    produced[name] = source_figures[name]
                new_warnings.append(f"图 {name} 暂不支持受控重绘（沿用源图）")
        figures_out = produced or None
        figure_out = None
    elif had_single:
        if method_svg:
            figure_out = method_svg
        else:
            figure_out = source_figure or None
            new_warnings.append("方法图重绘不可用，沿用源图")
    else:
        figure_out = None

    # 新请求的 auto_graphs（源分析没有这些图时追加；已有则由上面的原图名循环重绘）。
    auto_figures: dict[str, str] = {}
    for name in _AUTO_FIGURE_NAMES:
        if not auto_graph_enabled(new_params, name):
            continue
        if figures_out and name in figures_out:
            continue
        if not had_single and not original_names and name != "difference_ci":
            # 只有本次覆盖显式开启该自动图键才为原本无图的分析新增图。
            if auto_override_map.get(name) is not True:
                continue
        attempted_auto_keys.add(name)
        try:
            auto_figures[name] = _render_auto_figure(
                name, new_params, result_data, rows, name, engine=engine
            )
        except Exception as exc:
            new_warnings.append(f"自动图 {name} 未生成：{exc}")
    if auto_figures:
        merged = dict(figures_out or {})
        if figure_out:
            merged["method"] = figure_out
            figure_out = None
        merged.update(auto_figures)
        figures_out = merged

    graph_specs_out = None
    if new_params.get("graph_specs"):
        graph_specs_out = validate_graph_specs(new_params.get("graph_specs"))

    combined_warnings = _combined_warnings(
        manifest.get("warnings"), new_warnings, new_params, attempted_auto_keys
    )
    source_engine = manifest.get("engine")
    engine_out = (
        str(source_engine).strip()
        if isinstance(source_engine, str) and source_engine.strip()
        else None
    )
    source_figure_engine = manifest.get("figure_engine")
    figure_engine_out = plot_stage.explicit_engine_name(new_params) or (
        str(source_figure_engine).strip()
        if isinstance(source_figure_engine, str) and source_figure_engine.strip()
        else None
    )
    manifest_out = write_analysis(
        root_path,
        target_id,
        method=manifest.get("method") or "",
        method_version=manifest.get("method_version") or "",
        experiment=manifest.get("experiment"),
        record_ids=manifest.get("record_ids") or [],
        params=new_params,
        data=result_data,
        figure=figure_out,
        figures=figures_out,
        warnings=combined_warnings,
        graph_specs=graph_specs_out,
        rerendered_from=source_id,
        engine=engine_out,
        figure_engine=figure_engine_out,
    )
    read_back = read_analysis(root_path, target_id)
    read_back["figure_names"] = (
        list(figures_out) if figures_out else (["figure"] if figure_out else [])
    )
    read_back["rerendered_from"] = source_id
    read_back["manifest"] = manifest_out
    read_back["warnings"] = combined_warnings
    return read_back


__all__ = ["rerender_analysis"]
