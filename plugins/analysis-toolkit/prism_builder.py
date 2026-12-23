"""analysis-toolkit：从 toxlib 分析结果构建含数据表 + 分析节点的 ``.prism``。

**为什么在这个插件里**：宿主（``adapters/ui`` / ``core``）不得出现 Prism 字样
（``tests/plugins/test_host_no_prism.py``）。数据表构建沿用 ``analysis_toolkit_export``
的布局，分析节点来自本插件自带固定资产 ``prism_models/``（已核模板的分析节点 JSON，
不含 ``data.bin`` / 图 / 旧结果），运行时不依赖外部仓库。

行为约定（b-1376）：

- ``method_support(method, params, siblings)`` 是纯函数二级判定：按
  ``(method, params)`` 决定按钮是否可用与中文原因。
- ``build_analysis_prism(manifest, rows, siblings=...)`` 是纯构建：返回 ``.prism`` 字节，
  含且仅含 1 张数据表 + 1 个分析节点，不含图节点。
- ``handle_build_prism(payload, opener=...)``：读项目清单为真源 → 构建 → 写入宿主
  另存为路径（``_save_path``）→ 同名 ``.json`` 旁注 → 系统文件关联打开。
  打开失败不删除已写文件，返回 ``opened=False`` + 中文原因供前端 notice 展示。
- 父分析节点内嵌选项：toxlib 当前分析 params 或同 experiment/record_ids 下已有的
  ``normality`` / ``variance_homogeneity`` / ``multiple_comparison`` 分析 params
  能映射就写入 Prism 内嵌字段；映射不了的保留 Prism 默认并在 notes 标【未核】。
"""

from __future__ import annotations

import copy
import io
import json
import re
import uuid
import zipfile
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from adapters.analysis.storage import (
    AnalysisNotFoundError,
    AnalysisStorageError,
    list_analyses,
    read_manifest,
)
from adapters.storage.dir_manifest.atomic import write_atomic
from adapters.ui.plugin_actions import PluginActionError

from analysis_toolkit_export import (
    BUILD_PRISM,
    ExportError,
    _data_set,
    _default_opener,
    _document,
    _fmt,
    _json_bytes,
    _project_root,
    _relative_file,
    _safe,
    _sheet_common,
    _sidecar,
    _sidecar_label,
    _with_suffix,
)

#: 模型资产目录（运行时不读外部仓库）。
MODELS_DIR = Path(__file__).resolve().parent / "prism_models"

#: 会内嵌进父分析节点、但独立结果页本期置灰的三类方法。
PARENT_ONLY_METHODS = ("normality", "variance_homogeneity", "multiple_comparison")

#: 父分析结果页可构建的方法 → 需要回头找的同数据兄弟分析。
_SIBLING_METHOD_LABEL = {
    "normality": "正态性检验",
    "variance_homogeneity": "方差齐性检验",
    "multiple_comparison": "多重比较",
}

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
_T_TEST_NEW_KEYS = (
    "design",
    "distribution",
    "alternative",
    "difference_order",
    "ci",
    "effect_sizes",
    "aicc",
    "residuals",
    "residual_diagnostics",
)

#: ordinary ANOVA（等方差）ALL_VS_ALL 已核事后检验白名单（b-1339 回读 accepted）。
_ORDINARY_ALL_TESTS = {
    "tukey": "TUKEY",
    "bonferroni": "BONFERRONI_DUNN",
    "sidak": "BONFERRONI_SIDAK",
    "holm_sidak": "HOLM_SIDAK",
    "newman_keuls": "NEWMAN_KEULS",
}
#: ordinary CONTROL_VS_ALL 已核测试：模板 oneway_dunnett（DUNNET）。
_ORDINARY_CONTROL_TESTS = {"dunnett": "DUNNET"}
#: FDR 算法：bh/by 已在 b-1339 a10/a11 回读 accepted；tsbky 未核。
_FDR_TESTS = {
    "bh": "BENJAMINI_HOCHBERG",
    "by": "BENJAMINI_YEKUTIELI",
}
#: Welch（BROWN_FORSYTHE_ANOVA）模板默认是 CONTROL_VS_ALL + DUNNET_T3。
_WELCH_CONTROL_TESTS = {"dunnett_t3": "DUNNET_T3", "dunnett": "DUNNET_T3"}
#: Welch 的 all-vs-all 已核仅 Games-Howell（b-1339 a15 在 BROWN_FORSYTHE + DUNNET_T3 模板
#: 上 patch GAMES_HOWELL accepted；ALL_VS_ALL 组合待隔离实测，由 probe 证据决定）。
_WELCH_ALL_TESTS = {"games_howell": "GAMES_HOWELL"}

_TEST_REASON_GROUP = {
    "mannwhitney": "Mann-Whitney U",
    "wilcoxon": "Wilcoxon 配对符号秩",
    "kolmogorov_smirnov": "Kolmogorov-Smirnov",
}


def _flag(value: Any, default: bool = False) -> bool:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in ("true", "1", "yes", "y", "on"):
        return True
    if text in ("false", "0", "no", "n", "off"):
        return False
    return default


def _u() -> str:
    return str(uuid.uuid4()).upper()


def _idx_letter(index: int) -> str:
    letters = ""
    n = int(index)
    while n >= 0:
        letters = chr(ord("A") + (n % 26)) + letters
        n = n // 26 - 1
    return letters


def _ok(**extra: Any) -> dict[str, Any]:
    out = {"open": True, "code": "OK", "reason": ""}
    out.update(extra)
    return out


def _closed(code: str, reason: str, **extra: Any) -> dict[str, Any]:
    out = {"open": False, "code": str(code), "reason": str(reason)}
    out.update(extra)
    return out


# --------------------------------------------------------------------------- #
# 支持矩阵（纯函数）
# --------------------------------------------------------------------------- #
def effective_t_test(params: Mapping[str, Any] | None) -> dict[str, Any]:
    """按 toxlib ``statistics.t_test`` 的口径解析有效检验、设计与分布。"""
    p = dict(params or {})
    test = str(p.get("test") or "").strip().lower()
    design = str(p.get("design") or "").strip().lower()
    distribution = str(p.get("distribution") or "").strip().lower()
    new_explicit = any(p.get(key) is not None for key in _T_TEST_NEW_KEYS)
    if not test:
        if not design and not distribution and not new_explicit:
            test = "student"
        else:
            test = _T_TEST_RESOLVED.get(
                (design or "unpaired", distribution or "normal"), ""
            )
    compat = _T_TEST_COMPAT.get(test)
    if compat is None:
        return {"test": test, "design": design, "distribution": distribution, "known": False}
    resolved_design, resolved_dist = compat
    if design and design != resolved_design:
        return {
            "test": test, "design": design, "distribution": resolved_dist, "known": False,
        }
    if distribution and distribution != resolved_dist:
        return {
            "test": test, "design": resolved_design, "distribution": distribution,
            "known": False,
        }
    return {
        "test": test,
        "design": resolved_design,
        "distribution": resolved_dist,
        "known": True,
    }


def _normalize_siblings(siblings: Mapping[str, Any] | None) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    if not isinstance(siblings, Mapping):
        return out
    for method, value in siblings.items():
        if isinstance(value, Mapping):
            if isinstance(value.get("params"), Mapping):
                out[str(method)] = dict(value["params"])
            else:
                out[str(method)] = dict(value)
    return out


def _mc_plan(
    params: Mapping[str, Any],
    siblings: Mapping[str, Any],
    *,
    equal_var: bool,
) -> dict[str, Any]:
    """当前 ANOVA params 或同数据兄弟 multiple_comparison → 统一事后检验计划。"""
    p = dict(params or {})
    question = str(p.get("mc_question") or "").strip().lower()
    if question and question != "none":
        approach = str(p.get("mc_approach") or "hypothesis").strip().lower()
        test = str(p.get("mc_test") or "").strip().lower()
        if approach == "hypothesis" and not test:
            if question == "all":
                test = "tukey" if equal_var else "games_howell"
            elif question == "control":
                test = "dunnett" if equal_var else "dunnett_t3"
        return {
            "present": True,
            "source": "current",
            "question": question,
            "approach": approach,
            "test": test,
            "fdr_method": str(p.get("mc_fdr_method") or "bh").strip().lower(),
            "fdr_q": _to_float(p.get("mc_fdr_q"), 5.0),
            "control": str(p.get("mc_control") or p.get("control") or "").strip(),
            "adjusted_p": _flag(p.get("mc_adjusted_p"), True),
            "swap": _flag(p.get("mc_swap_direction"), False),
            "alpha": _to_float(p.get("mc_alpha"), _to_float(p.get("alpha"), 0.05)),
        }
    sibling = _normalize_siblings(siblings).get("multiple_comparison")
    if not sibling:
        return {"present": False, "source": None}
    test = str(sibling.get("test") or "tukey").strip().lower()
    question = str(sibling.get("mc_question") or "").strip().lower()
    if not question:
        question = "control" if test in ("dunnett", "dunnett_t3") else "all"
    approach = str(sibling.get("mc_approach") or "hypothesis").strip().lower()
    return {
        "present": True,
        "source": "sibling",
        "question": question,
        "approach": approach,
        "test": test,
        "fdr_method": str(sibling.get("mc_fdr_method") or "bh").strip().lower(),
        "fdr_q": _to_float(sibling.get("mc_fdr_q"), 5.0),
        "control": str(sibling.get("control") or sibling.get("mc_control") or "").strip(),
        "adjusted_p": _flag(sibling.get("mc_adjusted_p"), True),
        "swap": _flag(sibling.get("mc_swap_direction"), False),
        "alpha": _to_float(sibling.get("mc_alpha"), _to_float(sibling.get("alpha"), 0.05)),
    }


def _to_float(value: Any, default: float) -> float:
    if value is None or value == "":
        return float(default)
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _ordinary_mc_mapping(plan: Mapping[str, Any]) -> dict[str, Any]:
    if not plan.get("present"):
        return {
            "ok": True,
            "model": "anova_ordinary_tukey",
            "applied": False,
            "mapping": None,
            "notes": [
                "toxlib 未指定事后多重比较，保留 Prism 模板默认（ordinary ANOVA + Tukey 全配对）"
            ],
        }
    q = str(plan.get("question") or "")
    approach = str(plan.get("approach") or "hypothesis")
    test = str(plan.get("test") or "")
    if q == "all":
        if approach == "hypothesis":
            enum = _ORDINARY_ALL_TESTS.get(test)
            if not enum:
                if test == "dunn":
                    return _mc_fail(
                        "ANOVA_POSTHOC_PENDING",
                        "Dunn 只用于 Kruskal-Wallis（Prism 会把 ordinary ANOVA 的 DUNN "
                        "静默归一化为 Holm-Šídák），本期置灰",
                    )
                return _mc_fail(
                    "ANOVA_POSTHOC_PENDING",
                    f"ANOVA 事后检验 {test or '（空）'} 未在已核白名单"
                    f"（{' / '.join(_ORDINARY_ALL_TESTS)}）内，本期置灰",
                )
            return _mc_ok("anova_ordinary_tukey", {
                "design": "ALL_VS_ALL",
                "mc_type": "STATISTICAL",
                "test": enum,
                "adjusted_p": bool(plan.get("adjusted_p", True)),
                "swap": bool(plan.get("swap", False)),
                "alpha": float(plan.get("alpha") or 0.05),
            })
        if approach == "fdr":
            fdr = _FDR_TESTS.get(str(plan.get("fdr_method") or "bh"))
            if not fdr:
                return _mc_fail(
                    "ANOVA_POSTHOC_PENDING",
                    f"FDR 算法 {plan.get('fdr_method')} 未核，本期置灰（已开放 bh / by）",
                )
            notes = []
            q_value = _to_float(plan.get("fdr_q"), 5.0)
            notes.append(
                "FDR discoveryLevel 按 toxlib mc_fdr_q 百分比换算为 "
                f"{q_value / 100.0:g}（自定义 q 值的回读未核【未核】）"
            )
            return _mc_ok("anova_ordinary_tukey", {
                "design": "ALL_VS_ALL",
                "mc_type": "FDR",
                "fdr_test": fdr,
                "fdr_q": q_value,
                "swap": bool(plan.get("swap", False)),
            }, notes=notes)
        if approach == "none":
            return _mc_ok("anova_ordinary_tukey", {
                "design": "ALL_VS_ALL",
                "mc_type": "NO_CORRECTION",
                "swap": bool(plan.get("swap", False)),
                "alpha": float(plan.get("alpha") or 0.05),
            })
        return _mc_fail("ANOVA_POSTHOC_PENDING", f"未知多重比较路线 {approach}，本期置灰")
    if q == "control":
        if approach == "hypothesis":
            enum = _ORDINARY_CONTROL_TESTS.get(test)
            if not enum:
                return _mc_fail(
                    "ANOVA_POSTHOC_PENDING",
                    f"ANOVA 控制组事后检验 {test or '（空）'} 未核；本期只开放 Dunnett",
                )
            return _mc_ok("anova_ordinary_dunnett", {
                "design": "CONTROL_VS_ALL",
                "mc_type": "STATISTICAL",
                "test": enum,
                "control": str(plan.get("control") or ""),
                "adjusted_p": bool(plan.get("adjusted_p", True)),
                "swap": bool(plan.get("swap", False)),
                "alpha": float(plan.get("alpha") or 0.05),
            })
        return _mc_fail(
            "ANOVA_POSTHOC_PENDING",
            "ANOVA 控制组事后检验的 FDR / 不校正路线尚未核实，本期置灰",
        )
    if q == "pairs":
        return _mc_fail(
            "ANOVA_POSTHOC_PAIRS_PENDING",
            "多重比较「指定配对（pairs）」的 Prism selectedPairIDList 形状未核，本期置灰",
        )
    if q == "trend":
        return _mc_fail(
            "ANOVA_POSTHOC_TREND_PENDING", "多重比较「线性趋势（trend）」本期未开放，置灰",
        )
    return _mc_fail("ANOVA_POSTHOC_PENDING", f"未知多重比较目标 {q!r}，本期置灰")


def _welch_mc_mapping(plan: Mapping[str, Any]) -> dict[str, Any]:
    if not plan.get("present"):
        return {
            "ok": True,
            "model": "anova_welch",
            "applied": False,
            "mapping": None,
            "notes": [
                "toxlib 未指定事后多重比较，保留 Prism 模板默认"
                "（Brown-Forsythe/Welch ANOVA + Dunnett T3 对照比较）"
            ],
        }
    q = str(plan.get("question") or "")
    approach = str(plan.get("approach") or "hypothesis")
    test = str(plan.get("test") or "")
    if approach != "hypothesis":
        return _mc_fail(
            "ANOVA_POSTHOC_PENDING",
            "Welch ANOVA 的 FDR / 不校正事后检验路线尚未核实，本期置灰",
        )
    if q == "all":
        enum = _WELCH_ALL_TESTS.get(test)
        if not enum:
            return _mc_fail(
                "ANOVA_POSTHOC_PENDING",
                f"Welch ANOVA 全配对事后检验 {test or '（空）'} 未核；本期只开放 Games-Howell",
            )
        return _mc_ok("anova_welch", {
            "design": "ALL_VS_ALL",
            "mc_type": "STATISTICAL",
            "test": enum,
            "adjusted_p": bool(plan.get("adjusted_p", True)),
            "swap": bool(plan.get("swap", False)),
            "alpha": float(plan.get("alpha") or 0.05),
            "note": "Welch + Games-Howell 全配对（ALL_VS_ALL）已在本轮 Prism 11.2 "
                    "隔离实测回读 VALID（method=Games-Howell, comparisonCount=3）",
        })
    if q == "control":
        enum = _WELCH_CONTROL_TESTS.get(test)
        if not enum:
            return _mc_fail(
                "ANOVA_POSTHOC_PENDING",
                f"Welch ANOVA 对照比较 {test or '（空）'} 未核；本期只开放 Dunnett T3",
            )
        return _mc_ok("anova_welch", {
            "design": "CONTROL_VS_ALL",
            "mc_type": "STATISTICAL",
            "test": enum,
            "control": str(plan.get("control") or ""),
            "adjusted_p": bool(plan.get("adjusted_p", True)),
            "swap": bool(plan.get("swap", False)),
            "alpha": float(plan.get("alpha") or 0.05),
        })
    if q == "pairs":
        return _mc_fail(
            "ANOVA_POSTHOC_PAIRS_PENDING",
            "多重比较「指定配对（pairs）」的 Prism selectedPairIDList 形状未核，本期置灰",
        )
    if q == "trend":
        return _mc_fail(
            "ANOVA_POSTHOC_TREND_PENDING", "多重比较「线性趋势（trend）」本期未开放，置灰",
        )
    return _mc_fail("ANOVA_POSTHOC_PENDING", f"未知多重比较目标 {q!r}，本期置灰")


def _mc_ok(model: str, mapping: dict[str, Any], *, notes: Optional[list[str]] = None) -> dict[str, Any]:
    items = list(notes or [])
    if mapping.get("note"):
        items.append(str(mapping["note"]))
    return {
        "ok": True,
        "model": model,
        "applied": True,
        "mapping": mapping,
        "notes": items,
    }


def _mc_fail(code: str, reason: str) -> dict[str, Any]:
    return {"ok": False, "code": code, "reason": reason, "applied": False, "mapping": None, "notes": []}


def method_support(
    method: Any,
    params: Mapping[str, Any] | None = None,
    siblings: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """（method, params 二级）判定能否构建；返回 ``{open, code, reason}``（纯函数）。"""
    name = str(method or "").strip().lower()
    p = dict(params or {})
    sib = _normalize_siblings(siblings)

    if name == "t_test":
        eff = effective_t_test(p)
        if not eff.get("known"):
            return _closed(
                "T_TEST_INVALID_PARAMS",
                f"t 检验参数无法解析（test={eff.get('test')!r} / design={eff.get('design')!r} / "
                f"distribution={eff.get('distribution')!r}）",
            )
        test = eff["test"]
        if test == "student":
            return _ok(test="student", design="unpaired")
        if test == "paired":
            return _ok(test="paired", design="paired")
        if test == "welch":
            return _closed(
                "T_TEST_WELCH_PENDING",
                "Welch t 检验（不等方差）的 Prism 节点参数尚未核实，本期置灰；"
                "可改用 Student t 检验或配对 t 检验",
            )
        if test in ("mannwhitney", "kolmogorov_smirnov"):
            return _closed(
                "T_TEST_NONPARAMETRIC_PENDING",
                f"非参数 t 检验扩展（{_TEST_REASON_GROUP.get(test, test)}）本期置灰",
            )
        if test == "wilcoxon":
            return _closed(
                "T_TEST_WILCOXON_PENDING", "Wilcoxon 配对符号秩检验的 Prism 模板尚未核实，本期置灰",
            )
        if test in ("lognormal_welch", "lognormal_t", "ratio_paired"):
            return _closed(
                "T_TEST_LOGNORMAL_PENDING",
                f"对数正态 / 比值扩展 t 检验（{test}）本期置灰",
            )
        return _closed("T_TEST_EXTENDED_PENDING", f"t 检验类型 {test!r} 尚未接入 Prism 构建器，本期置灰")

    if name == "rank_test":
        test = str(p.get("test") or "mannwhitney").strip().lower()
        if test == "kruskal":
            return _ok(test="kruskal")
        if test == "mannwhitney":
            return _closed(
                "RANK_TEST_MANNWHITNEY_PENDING",
                "Mann-Whitney U 秩和检验的 Prism 模板尚未核实，本期置灰；"
                "Kruskal-Wallis + Dunn 已开放",
            )
        return _closed("RANK_TEST_EXTENDED_PENDING", f"秩检验类型 {test!r} 本期置灰")

    if name == "anova":
        design = str(p.get("design") or "unpaired").strip().lower()
        distribution = str(p.get("distribution") or "normal").strip().lower()
        equal_var = _flag(p.get("equal_var"), True)
        if design in ("paired", "matched", "repeated"):
            if distribution != "normal":
                return _closed(
                    "ANOVA_RM_DISTRIBUTION_PENDING",
                    f"重复测量 ANOVA 仅支持正态分布假设（当前 {distribution!r}），本期置灰",
                )
            return _ok(design="rm", equal_var=equal_var)
        if design not in ("unpaired", "unmatched", "independent", ""):
            return _closed("ANOVA_DESIGN_PENDING", f"未知实验设计 {design!r}，本期置灰")
        if distribution == "lognormal":
            return _closed("ANOVA_LOGNORMAL_PENDING", "对数正态 ANOVA 的 Prism 模板尚未核实，本期置灰")
        if distribution == "nonparametric":
            return _closed(
                "ANOVA_NONPARAMETRIC_PENDING",
                "非参数 ANOVA 本期置灰；请改用秩检验（Kruskal-Wallis + Dunn）",
            )
        if distribution != "normal":
            return _closed("ANOVA_DISTRIBUTION_PENDING", f"分布假设 {distribution!r} 本期置灰")
        plan = _mc_plan(p, sib, equal_var=equal_var)
        mapping = _ordinary_mc_mapping(plan) if equal_var else _welch_mc_mapping(plan)
        if not mapping.get("ok"):
            return _closed(mapping["code"], mapping["reason"])
        return _ok(design="unpaired", equal_var=equal_var, mc=_compact_plan(plan))

    if name == "linear_regression":
        return _ok()

    if name in PARENT_ONLY_METHODS:
        label = _SIBLING_METHOD_LABEL[name]
        return _closed(
            "METHOD_PARENT_ONLY",
            f"{label}已内嵌在父分析节点（ANOVA / t 检验 / 秩检验等）的选项里，"
            "请到父分析结果页点「进入 Prism 修改图」",
        )

    if name == "describe":
        return _closed("METHOD_DESCRIBE_PENDING", "描述统计没有对应的 Prism 分析节点，本期置灰")
    if name == "one_sample_test":
        return _closed(
            "METHOD_ONE_SAMPLE_PENDING", "单样本 t 检验 / Wilcoxon 的 Prism 模板尚未核实，本期置灰",
        )
    if name == "dose_response":
        return _closed(
            "METHOD_DOSE_RESPONSE_PENDING", "剂量-效应曲线拟合的 Prism 模板尚未核实，本期置灰",
        )
    if name == "probit":
        return _closed("METHOD_PROBIT_PENDING", "Probit / LC50 的 Prism 模板尚未核实，本期置灰")
    if name == "qpcr_figures":
        return _closed(
            "METHOD_QPCR_PENDING", "qPCR 扩增 / 熔解曲线不在 Prism 分析节点范围，本期置灰",
        )
    return _closed("UNKNOWN_METHOD", "当前分析方法没有对应的 Prism 节点构建器，本期置灰")


def _compact_plan(plan: Mapping[str, Any]) -> dict[str, Any]:
    if not plan.get("present"):
        return {"present": False}
    return {
        "present": True,
        "source": plan.get("source"),
        "question": plan.get("question"),
        "approach": plan.get("approach"),
        "test": plan.get("test"),
    }


# --------------------------------------------------------------------------- #
# 模型资产
# --------------------------------------------------------------------------- #
def _load_model(model_key: str) -> dict[str, Any]:
    base = MODELS_DIR / model_key
    if not (base / "sheet.json").is_file():
        raise PrismBuildError("MODEL_MISSING", f"模型资产缺失：{model_key}")
    views: dict[str, dict[str, Any]] = {}
    views_dir = base / "result_sheets"
    if views_dir.is_dir():
        for path in sorted(views_dir.glob("*.json")):
            obj = json.loads(path.read_text(encoding="utf-8"))
            views[str(obj.get("uid") or path.stem)] = obj
    return {
        "sheet": json.loads((base / "sheet.json").read_text(encoding="utf-8")),
        "parameters": json.loads((base / "parameters.json").read_text(encoding="utf-8")),
        "constants": (base / "constants.json").read_bytes(),
        "views": views,
    }


class PrismBuildError(ValueError):
    """构建失败（带稳定 reason_code，中文 message 直接给界面）。"""

    def __init__(self, reason_code: str, message: str, *, details: Optional[dict[str, Any]] = None):
        super().__init__(message)
        self.reason_code = str(reason_code)
        self.message = str(message)
        self.details = dict(details or {})


# --------------------------------------------------------------------------- #
# 表布局
# --------------------------------------------------------------------------- #
def _groups_from_rows(manifest: Mapping[str, Any], rows: Sequence[Mapping[str, Any]]):
    """用 toxlib 自己的分组口径（含 group_by）把长表投影成 ``OrderedDict``。"""
    from core.design.analysis import AnalysisRequest, AnalysisRequestInvalid
    from adapters.analysis.rows import select_groups

    params = dict(manifest.get("params") or {})
    request = AnalysisRequest(
        method=str(manifest.get("method") or ""),
        rows=[dict(row) for row in (rows or []) if isinstance(row, Mapping)],
        params=params,
    )
    try:
        series, groups, unit = select_groups(request)
    except AnalysisRequestInvalid as exc:
        raise PrismBuildError("ROW_PROJECTION_FAILED", f"无法从数据行分组：{exc}") from None
    except Exception as exc:  # noqa: BLE001
        raise PrismBuildError("ROW_PROJECTION_FAILED", f"数据行无法投影成 Prism 数据表：{exc}") from None
    return series, groups, unit


def _linear_rows(manifest: Mapping[str, Any], rows: Sequence[Mapping[str, Any]]):
    from core.design.analysis import AnalysisRequest, AnalysisRequestInvalid
    from adapters.analysis.rows import select_regression_rows

    params = dict(manifest.get("params") or {})
    request = AnalysisRequest(
        method="linear_regression",
        rows=[dict(row) for row in (rows or []) if isinstance(row, Mapping)],
        params=params,
    )
    try:
        series, curve_rows, unit = select_regression_rows(request)
    except AnalysisRequestInvalid as exc:
        raise PrismBuildError("ROW_PROJECTION_FAILED", f"无法从数据行取回归数据：{exc}") from None
    except Exception as exc:  # noqa: BLE001
        raise PrismBuildError("ROW_PROJECTION_FAILED", f"数据行无法投影成 XY 表：{exc}") from None
    return series, curve_rows, unit


def _column_table(groups: Mapping[str, Sequence[float]], title: str) -> dict[str, Any]:
    names = [str(name) for name in groups]
    values = [[float(v) for v in groups[name]] for name in names]
    if not names:
        raise PrismBuildError("ROW_PROJECTION_FAILED", "没有可写入的数据组")
    height = max((len(item) for item in values), default=0)
    if height <= 0:
        raise PrismBuildError("ROW_PROJECTION_FAILED", "分组没有任何数值")
    set_uids = [_u() for _ in names]
    sets = []
    for index, (uid, name, vals) in enumerate(zip(set_uids, names, values)):
        sets.append(
            _data_set(
                uid, index, name, "y_single", max(len(vals) - 1, 0),
                attributes=["DS_ATTR_Y"], replicated=False,
            )
        )
    sheet_uid = _u()
    table_uid = _u()
    sheet_table = {
        "@class": "DataTable",
        "$id": "sheets/data_sheet/data_table/data_table.schema.json",
        "uid": table_uid,
        "format": "column",
        "dataFormat": "y_single",
        "dataSets": set_uids,
    }
    content = {
        "$id": "sheets/data_sheet/data_table/data_table_storage.schema.json",
        "numberOfColumns": len(names),
        "numberOfRows": height,
        "version": 1,
    }
    lines = []
    for row in range(height):
        cells = [_fmt(values[col][row]) if row < len(values[col]) else "" for col in range(len(names))]
        lines.append(",".join(cells))
    csv_text = "\n".join(lines) + "\n"
    datasets = [
        {"uid": uid, "title": name, "idx": _idx_letter(index)}
        for index, (uid, name) in enumerate(zip(set_uids, names))
    ]
    sidecar_table = {
        "header": names,
        "subheader": [],
        "rows": [
            [values[col][row] if row < len(values[col]) else None for col in range(len(names))]
            for row in range(height)
        ],
        "unit": "",
    }
    return {
        "shape": "wide",
        "sheet_uid": sheet_uid,
        "table_uid": table_uid,
        "sheet_table": sheet_table,
        "content": content,
        "sets": sets,
        "csv_text": csv_text,
        "datasets": datasets,
        "sidecar_table": sidecar_table,
        "groups": names,
    }


def _xy_table(series: str, curve_rows: Sequence[Mapping[str, Any]], title: str) -> dict[str, Any]:
    grouped: dict[str, list[tuple[float, float]]] = {}
    for item in curve_rows:
        sample = str(item.get("sample") or "curve1")
        grouped.setdefault(sample, []).append(
            (float(item["concentration"]), float(item["response"]))
        )
    if not grouped:
        raise PrismBuildError("ROW_PROJECTION_FAILED", "线性回归没有可写入的 (X, Y) 数据")
    samples = list(grouped)
    xs0 = [pair[0] for pair in grouped[samples[0]]]
    for sample in samples[1:]:
        xs = [pair[0] for pair in grouped[sample]]
        if len(xs) != len(xs0) or any(abs(a - b) > 1e-12 for a, b in zip(xs, xs0)):
            raise PrismBuildError(
                "LINEAR_REGRESSION_X_MISMATCH",
                "线性回归含多条曲线且 X 取值不一致，Prism 单张 XY 表无法对齐；"
                "请一次只导出单条曲线（本期未核多曲线异 X 布局）",
            )
    n = len(xs0)
    if n <= 0:
        raise PrismBuildError("ROW_PROJECTION_FAILED", "线性回归没有数据行")
    x_uid = _u()
    y_uids = [_u() for _ in samples]
    sets = [
        _data_set(
            x_uid, 27, "X", "y_single", n - 1,
            attributes=["DS_ATTR_X"], replicated=False, extra=["NOTCONV"],
        )
    ]
    datasets = []
    for index, (uid, sample) in enumerate(zip(y_uids, samples)):
        label = sample if sample and sample != "curve1" else (series or "Y")
        if len(samples) > 1 and sample != "curve1":
            label = sample
        sets.append(
            _data_set(
                uid, 28 + index, label, "y_single", n - 1,
                attributes=["DS_ATTR_Y"], replicated=False,
            )
        )
        datasets.append({"uid": uid, "title": label, "idx": _idx_letter(index)})
    table_uid = _u()
    sheet_uid = _u()
    sheet_table = {
        "@class": "XYDataTable",
        "$id": "sheets/data_sheet/data_table/data_table.schema.json",
        "uid": table_uid,
        "format": "xy",
        "dataFormat": "y_single",
        "dataSets": y_uids,
        "xDataSetFormat": "y_single",
        "xDataSet": x_uid,
    }
    content = {
        "$id": "sheets/data_sheet/data_table/data_table_storage.schema.json",
        "numberOfColumns": 1 + len(y_uids),
        "numberOfRows": n,
        "version": 1,
    }
    lines = []
    for row in range(n):
        cells = [_fmt(xs0[row])] + [
            _fmt(grouped[sample][row][1]) for sample in samples
        ]
        lines.append(",".join(cells))
    csv_text = "\n".join(lines) + "\n"
    sidecar_table = {
        "header": ["X"] + [item["title"] for item in datasets],
        "subheader": [],
        "rows": [
            [xs0[row]] + [grouped[sample][row][1] for sample in samples]
            for row in range(n)
        ],
        "unit": "",
    }
    return {
        "shape": "xy",
        "sheet_uid": sheet_uid,
        "table_uid": table_uid,
        "sheet_table": sheet_table,
        "content": content,
        "sets": sets,
        "csv_text": csv_text,
        "datasets": datasets,
        "sidecar_table": sidecar_table,
        "samples": samples,
        "series": series,
    }


# --------------------------------------------------------------------------- #
# 内嵌选项映射
# --------------------------------------------------------------------------- #
def _diag_tokens(value: Any) -> Optional[list[str]]:
    if value is None or value == "":
        return None
    if isinstance(value, str):
        raw = [part for part in re.split(r"[,，;；\s]+", value.strip()) if part]
    elif isinstance(value, Mapping):
        raw = [str(key) for key, item in value.items() if _flag(item, False)]
    elif isinstance(value, (list, tuple, set)):
        raw = [str(item) for item in value if str(item).strip()]
    else:
        return None
    aliases = {
        "heteroscedastic": "heteroscedastic",
        "heteroscedasticity": "heteroscedastic",
        "hetero": "heteroscedastic",
        "variance": "heteroscedastic",
        "normality": "normality",
        "normal": "normality",
        "gaussian": "normality",
    }
    out = []
    for item in raw:
        token = aliases.get(str(item).strip().lower().replace("-", "_").replace(" ", "_"))
        if token and token not in out:
            out.append(token)
    return out


def _diagnostic_intent(
    params: Mapping[str, Any],
    siblings: Mapping[str, Any],
    kind: str,
) -> dict[str, Any]:
    """返回 ``{value: bool|None, source, detail}``；None 表示保留 Prism 默认。"""
    p = dict(params or {})
    sib = _normalize_siblings(siblings)
    if kind == "normality":
        sibling = sib.get("normality")
    else:
        sibling = sib.get("variance_homogeneity")
    if sibling is not None:
        return {
            "value": True,
            "source": "sibling",
            "test": str(sibling.get("test") or ""),
        }
    tokens = _diag_tokens(p.get("residual_diagnostics"))
    explicit: Optional[bool] = None
    if tokens is not None:
        explicit = kind in tokens
    if kind == "normality" and "residual_normality" in p:
        explicit = _flag(p.get("residual_normality"), False)
    if kind == "heteroscedastic" and "residual_heteroscedastic" in p:
        explicit = _flag(p.get("residual_heteroscedastic"), True)
    if explicit is None:
        return {"value": None, "source": None}
    return {"value": bool(explicit), "source": "current", "test": ""}


def _apply_diagnostics(
    content: dict[str, Any],
    *,
    params: Mapping[str, Any],
    siblings: Mapping[str, Any],
    notes: list[str],
    support_hetero: bool = True,
) -> dict[str, Any]:
    applied: dict[str, Any] = {}
    diag = content.setdefault("residuals", {}).setdefault("diagnostics", {})
    norm = _diagnostic_intent(params, siblings, "normality")
    if norm.get("value") is not None:
        diag["normalityTests"] = bool(norm["value"])
        applied["normalityTests"] = bool(norm["value"])
        if norm.get("source") == "sibling":
            test = norm.get("test") or "未记录"
            notes.append(
                f"同数据正态性分析（test={test}）已映射为父节点 residuals.diagnostics."
                "normalityTests=true；Prism 布尔开关不能指定具体正态性检验，实际运行哪一种【未核】"
            )
    hetero = _diagnostic_intent(params, siblings, "heteroscedastic")
    if support_hetero:
        if hetero.get("value") is not None:
            diag["heteroscedasticityTests"] = bool(hetero["value"])
            applied["heteroscedasticityTests"] = bool(hetero["value"])
            if hetero.get("source") == "sibling":
                test = hetero.get("test") or "未记录"
                notes.append(
                    f"同数据方差齐性分析（test={test}）已映射为父节点 residuals.diagnostics."
                    "heteroscedasticityTests=true；Prism 只暴露布尔开关（同时给 "
                    "Brown-Forsythe / Bartlett），无法指定 toxlib 的检验类型【未核】"
                )
    elif hetero.get("value") is True:
        notes.append("Prism 该父节点没有异方差诊断字段，toxlib 方差齐性/异方差诊断未写入【未核】")
    return applied


def _apply_output_and_p_style(
    content: dict[str, Any],
    params: Mapping[str, Any],
    notes: list[str],
) -> None:
    output = content.setdefault("output", {})
    if "p_digits" in params and params.get("p_digits") not in (None, ""):
        try:
            digits = int(float(params["p_digits"]))
        except (TypeError, ValueError):
            digits = None
        if digits is not None:
            style = output.setdefault("pValueStyle", {})
            style["decimalDigitCount"] = digits
            notes.append("toxlib p_digits 映射到 Prism pValueStyle.decimalDigitCount（小数位）【未核】")
    style_code = str(params.get("p_style") or "").strip().lower()
    if style_code == "gp":
        output.setdefault("pValueStyle", {})["type"] = "P_VALUE_STYLE_GP"
    elif style_code in ("apa", "nejm"):
        notes.append(
            f"toxlib p_style={style_code} 的 Prism 枚举未核，保留模板默认 P_VALUE_STYLE_GP【未核】"
        )


def _apply_significance(content: dict[str, Any], mapping: Mapping[str, Any]) -> None:
    post = content.setdefault("postTests", {}).setdefault("pairwiseTests", {})
    pairwise = post.setdefault("pairwiseDesign", {})
    if mapping.get("design"):
        pairwise["type"] = mapping["design"]
    multiple = post.setdefault("multipleComparisons", {})
    mc_type = mapping.get("mc_type") or "STATISTICAL"
    multiple["type"] = mc_type
    if mc_type == "STATISTICAL":
        statistical = multiple.setdefault("statistical", {})
        statistical["test"] = mapping.get("test") or statistical.get("test") or "TUKEY"
        report = statistical.setdefault("report", {})
        report["adjustedPValues"] = bool(mapping.get("adjusted_p", True))
        options = statistical.setdefault("options", {})
        options["significanceLevel"] = float(mapping.get("alpha") or 0.05)
    elif mc_type == "FDR":
        fdr = multiple.setdefault("fdr", {})
        fdr["test"] = mapping.get("fdr_test") or fdr.get("test") or "BENJAMINI_HOCHBERG"
        options = fdr.setdefault("options", {})
        options["discoveryLevel"] = float(mapping.get("fdr_q") or 5.0) / 100.0
    elif mc_type == "NO_CORRECTION":
        no_corr = multiple.setdefault("noCorrection", {})
        options = no_corr.setdefault("options", {})
        options["significanceLevel"] = float(mapping.get("alpha") or 0.05)
    if "swap" in mapping:
        post.setdefault("options", {})["swapDirection"] = bool(mapping["swap"])


def _set_control_group(content: dict[str, Any], groups_meta: Sequence[Mapping[str, Any]], control_name: str) -> None:
    if not groups_meta:
        return
    target = None
    wanted = str(control_name or "").strip()
    if wanted:
        for item in groups_meta:
            if str(item.get("title") or "") == wanted:
                target = item
                break
        if target is None:
            raise PrismBuildError("CONTROL_GROUP_NOT_FOUND", f"对照组 {wanted!r} 不在分组里")
    if target is None:
        target = groups_meta[0]
    pairwise = (
        content.setdefault("postTests", {})
        .setdefault("pairwiseTests", {})
        .setdefault("pairwiseDesign", {})
    )
    pairwise["controlID"] = {
        "col": {
            "idx": _group_index(groups_meta, target["uid"]),
            "title": target.get("title") or "",
            "uid": target["uid"],
        }
    }


def _group_index(groups_meta: Sequence[Mapping[str, Any]], uid: str) -> int:
    for index, item in enumerate(groups_meta):
        if item.get("uid") == uid:
            return index
    return 0


# --------------------------------------------------------------------------- #
# 分析节点构建
# --------------------------------------------------------------------------- #
def _analysis_title(model_key: str, sheet_title: str) -> str:
    prefix = {
        "ttest_student": "Unpaired t test",
        "ttest_paired": "Paired t test",
        "kw_dunn": "Kruskal-Wallis test",
        "anova_ordinary_tukey": "Ordinary one-way ANOVA",
        "anova_ordinary_dunnett": "Ordinary one-way ANOVA",
        "anova_welch": "Brown-Forsythe and Welch ANOVA",
        "anova_rm": "RM one-way ANOVA",
        "linear_reg": "Simple linear regression",
    }.get(model_key, "Analysis")
    return f"{prefix} of {sheet_title}"


def _clone_analysis(
    model_key: str,
    *,
    analysis_title: str,
    input_datasets: Sequence[Mapping[str, Any]],
    input_sheets: Sequence[Mapping[str, Any]],
    parameters: dict[str, Any],
) -> dict[str, Any]:
    model = _load_model(model_key)
    sheet = copy.deepcopy(model["sheet"])
    views_src = model["views"]
    view_map = {old_uid: _u() for old_uid in views_src}
    new_uid = _u()
    sheet["uid"] = new_uid
    sheet["fenID"] = 0
    sheet["title"] = analysis_title
    sheet["isCustomTitle"] = True
    sheet["isCalculated"] = False
    sheet.pop("floatingNotes", None)
    sheet.pop("pairwiseComparisonsDataUid", None)
    for key in ("currentResultSheet", "preferredResultSheet"):
        if sheet.get(key) in view_map:
            sheet[key] = view_map[sheet[key]]
    result_sheets = []
    for item in sheet.get("resultSheets") or []:
        old = item.get("uid") if isinstance(item, dict) else None
        if old in view_map:
            item = dict(item)
            item["uid"] = view_map[old]
        result_sheets.append(item)
    if result_sheets:
        sheet["resultSheets"] = result_sheets
    sheet["inputDataSets"] = [dict(item) for item in input_datasets]
    sheet["inputSheets"] = [dict(item) for item in input_sheets]

    views: dict[str, dict[str, Any]] = {}
    for old_uid, obj in views_src.items():
        view = copy.deepcopy(obj)
        view["uid"] = view_map[old_uid]
        views[view_map[old_uid]] = view
    return {
        "model_key": model_key,
        "analysis_uid": new_uid,
        "sheet": sheet,
        "parameters": parameters,
        "constants": model["constants"],
        "views": views,
    }


def _parameters_from_model(model_key: str) -> dict[str, Any]:
    model = _load_model(model_key)
    return copy.deepcopy(model["parameters"])


def _set(content: dict[str, Any], path: str, value: Any) -> None:
    keys = path.split(".")
    cur = content
    for key in keys[:-1]:
        cur = cur.setdefault(key, {})
    cur[keys[-1]] = value


def _apply_t_test_content(
    content: dict[str, Any],
    eff: Mapping[str, Any],
    params: Mapping[str, Any],
    notes: list[str],
) -> None:
    content["experimentalDesign"] = (
        "PAIRED_T_TEST" if eff.get("test") == "paired" else "UNPAIRED_T_TEST"
    )
    alpha = _to_float(params.get("alpha"), 0.05)
    _set(content, "options.significanceLevel", alpha)
    alternative = str(params.get("alternative") or "two-sided").strip().lower()
    order = str(params.get("difference_order") or "first_minus_second").strip().lower()
    # b-1376 隔离实测：swapDirection=true 时 Prism 按 B−A 报差值；false 对应 toxlib
    # 默认 first_minus_second（A−B）。单尾时该开关同时决定单侧方向，方向语义【未核】。
    _set(content, "options.swapDirection", order == "second_minus_first")
    if alternative in ("less", "greater"):
        _set(content, "options.pValueTailType", "P_VALUE_ONE_TAILED")
        notes.append(
            "t 检验单尾 p 值方向（toxlib alternative / difference_order → Prism "
            "pValueTailType=P_VALUE_ONE_TAILED + swapDirection）的对应关系【未核】"
        )
    elif alternative == "two-sided":
        _set(content, "options.pValueTailType", "P_VALUE_TWO_TAILED")
    else:
        notes.append(f"未知 alternative={alternative!r}，保留模板默认双侧【未核】")
    if _flag(params.get("ci"), False):
        notes.append("toxlib t 检验 ci（差值置信区间）在 Prism 模板已默认给 CI，未单独写字段")
    if _flag(params.get("effect_sizes"), False):
        notes.append("toxlib t 检验 effect_sizes 在 Prism 节点头无独立字段，未写入【未核】")
    if _flag(params.get("aicc"), False):
        _set(content, "calc.modelComparisonAIC", True)
        notes.append("toxlib aicc 映射到 calc.modelComparisonAIC=true【未核】")
    if _flag(params.get("residuals"), False):
        notes.append("toxlib residuals 数据输出在 Prism 节点无等价字段，未写入【未核】")
    _apply_output_and_p_style(content, params, notes)


def _apply_anova_content(
    content: dict[str, Any],
    *,
    params: Mapping[str, Any],
    siblings: Mapping[str, Any],
    mapping: Mapping[str, Any],
    groups_meta: Sequence[Mapping[str, Any]],
    notes: list[str],
    is_rm: bool = False,
) -> dict[str, Any]:
    if mapping and mapping.get("applied"):
        _apply_significance(content, mapping["mapping"])
        if (mapping["mapping"].get("design") == "CONTROL_VS_ALL"
                or "control" in mapping["mapping"]):
            _set_control_group(
                content,
                groups_meta,
                str(mapping["mapping"].get("control") or ""),
            )
        else:
            _set_control_group(content, groups_meta, "")
    else:
        _set_control_group(content, groups_meta, "")
    if is_rm:
        assume = _flag(params.get("assume_sphericity"), True)
        _set(content, "repeatedMeasures.assumeSphericity", bool(assume))
        notes.append(
            "toxlib assume_sphericity 映射到 repeatedMeasures.assumeSphericity"
            "（true 已在本轮 Prism 11.2 隔离实测回读通过）；"
            "RM 节点的球形校正枚举（GG/HF）与混合模型自由度法在 Prism 模板中无已核字段【未核】"
        )
        spher = str(params.get("sphericity_correction") or "gg").strip().lower()
        if spher != "gg":
            notes.append("sphericity_correction=hf 未写入 Prism 节点，保留模板默认【未核】")
        rm_post = _flag(params.get("rm_post_hoc"), False)
        rm_adjust = str(params.get("rm_post_hoc_adjust") or "tukey").strip().lower()
        if not rm_post:
            notes.append(
                "toxlib 未开启 RM 事后检验，但 Prism RM 模板默认含 Dunnett 对照比较"
                "（pairwiseDesign=NO_TESTS 实测不可用），保留模板默认【未核】"
            )
        elif rm_adjust != "dunnett":
            notes.append(
                f"toxlib RM 事后校正 {rm_adjust} 在 Prism RM 节点无已核映射，"
                "保留模板默认 Dunnett【未核】"
            )
    alpha = _to_float(params.get("alpha"), 0.05)
    if not mapping or not mapping.get("applied"):
        # 模板默认 postTests 也按 toxlib alpha / swap 写；adj 默认 true
        if not is_rm:
            _set(content, "postTests.pairwiseTests.options.swapDirection",
                 _flag(params.get("mc_swap_direction"), False))
            _set(content, "postTests.pairwiseTests.multipleComparisons.statistical.options.significanceLevel",
                 _to_float(params.get("mc_alpha"), alpha))
    if _flag(params.get("aicc"), False):
        _set(content, "calc.modelComparisonAIC", True)
    if _flag(params.get("effect_sizes"), False):
        _set(content, "report.effectSizes", True)
        notes.append("toxlib effect_sizes 映射到 report.effectSizes=true（b-1339 只回读接受，结果输出未核）")
    if _flag(params.get("residuals"), False):
        notes.append("toxlib residuals 数据输出在 Prism 节点无等价字段，未写入【未核】")
    applied = _apply_diagnostics(
        content, params=params, siblings=siblings, notes=notes,
        support_hetero=True,
    )
    _apply_output_and_p_style(content, params, notes)
    return applied


def _apply_kw_content(
    content: dict[str, Any],
    *,
    params: Mapping[str, Any],
    siblings: Mapping[str, Any],
    groups_meta: Sequence[Mapping[str, Any]],
    notes: list[str],
) -> None:
    sib = _normalize_siblings(siblings)
    mc = sib.get("multiple_comparison")
    alpha = _to_float(params.get("alpha"), 0.05)
    if mc:
        test = str(mc.get("test") or "tukey").strip().lower()
        if test == "dunn":
            approach = str(mc.get("mc_approach") or "hypothesis").strip().lower()
            mapping: dict[str, Any] = {
                "design": "ALL_VS_ALL",
                "mc_type": "STATISTICAL" if approach == "hypothesis" else (
                    "FDR" if approach == "fdr" else "NO_CORRECTION"
                ),
                "test": "DUNN",
                "adjusted_p": _flag(mc.get("mc_adjusted_p"), True),
                "swap": _flag(mc.get("mc_swap_direction"), False),
                "alpha": _to_float(mc.get("mc_alpha"), _to_float(mc.get("alpha"), alpha)),
                "fdr_q": _to_float(mc.get("mc_fdr_q"), 5.0),
            }
            if mapping["mc_type"] == "FDR":
                mapping["fdr_test"] = _FDR_TESTS.get(str(mc.get("mc_fdr_method") or "bh"))
                if not mapping["fdr_test"]:
                    notes.append("同数据多重比较 FDR 算法未核，保留模板统计路线【未核】")
                    mapping["mc_type"] = "STATISTICAL"
                    mapping.pop("fdr_test", None)
            _apply_significance(content, mapping)
            notes.append(
                "同数据 multiple_comparison（test=dunn）已写入 Kruskal-Wallis 节点的 "
                "postTests（DUNN）"
            )
        else:
            notes.append(
                f"同数据 multiple_comparison（test={test}）与 Kruskal-Wallis 节点内嵌 "
                "Dunn 不匹配，未写入；保留模板默认 Dunn【未核】"
            )
    else:
        _set(content, "postTests.pairwiseTests.options.swapDirection", False)
        _set(content, "postTests.pairwiseTests.multipleComparisons.statistical.options.significanceLevel", alpha)
    _set_control_group(content, groups_meta, "")
    _apply_diagnostics(content, params=params, siblings=siblings, notes=notes, support_hetero=True)
    _apply_output_and_p_style(content, params, notes)


def _apply_linear_content(
    content: dict[str, Any],
    *,
    params: Mapping[str, Any],
    notes: list[str],
) -> None:
    alpha = _to_float(params.get("alpha"), 0.05)
    _set(content, "graph.regressionLineBands.level", round((1.0 - alpha) * 100.0, 4))
    invert_raw = params.get("invert_y")
    invert_values: list[float] = []
    if invert_raw not in (None, ""):
        if isinstance(invert_raw, bool):
            notes.append(f"invert_y={invert_raw!r} 不是数值，保留模板默认【未核】")
        else:
            parts = (
                re.split(r"[,，;；\s]+", str(invert_raw).strip())
                if isinstance(invert_raw, str) else
                list(invert_raw) if isinstance(invert_raw, (list, tuple)) else [invert_raw]
            )
            for part in parts:
                try:
                    invert_values.append(float(part))
                except (TypeError, ValueError):
                    pass
    if invert_values:
        _set(content, "calc.xCI.enabled", True)
        _set(content, "calc.xCI.y", float(invert_values[0]))
        notes.append(
            "toxlib invert_y 映射到 Prism calc.xCI（由 Y 反推 X）首个值"
            "（本轮 Prism 11.2 隔离实测已产出 X value when Y 行）；多值反推【未核】"
        )
        if len(invert_values) > 1:
            notes.append(
                "toxlib invert_y 给了多个值，Prism 模板 calc.xCI 只支持一个 y；"
                "其余值未写入【未核】"
            )
    _apply_output_and_p_style(content, params, notes)


def _model_and_mapping_for(
    manifest: Mapping[str, Any],
    siblings: Mapping[str, Any],
) -> dict[str, Any]:
    method = str(manifest.get("method") or "").strip().lower()
    params = dict(manifest.get("params") or {})
    support = method_support(method, params, siblings)
    if not support.get("open"):
        raise PrismBuildError(support["code"], support["reason"])
    sib = _normalize_siblings(siblings)
    if method == "t_test":
        eff = effective_t_test(params)
        model_key = "ttest_paired" if eff["test"] == "paired" else "ttest_student"
        return {"method": method, "model_key": model_key, "eff": eff, "mapping": None, "mc_plan": None}
    if method == "rank_test":
        return {"method": method, "model_key": "kw_dunn", "mapping": None, "mc_plan": None}
    if method == "linear_regression":
        return {"method": method, "model_key": "linear_reg", "mapping": None, "mc_plan": None}
    if method == "anova":
        design = str(params.get("design") or "unpaired").strip().lower()
        distribution = str(params.get("distribution") or "normal").strip().lower()
        equal_var = _flag(params.get("equal_var"), True)
        if design in ("paired", "matched", "repeated"):
            return {"method": method, "model_key": "anova_rm", "mapping": None, "mc_plan": None}
        if distribution != "normal":
            raise PrismBuildError("ANOVA_DISTRIBUTION_PENDING", f"分布假设 {distribution!r} 本期置灰")
        plan = _mc_plan(params, sib, equal_var=equal_var)
        mapping = _ordinary_mc_mapping(plan) if equal_var else _welch_mc_mapping(plan)
        if not mapping.get("ok"):
            raise PrismBuildError(mapping["code"], mapping["reason"])
        return {
            "method": method,
            "model_key": mapping["model"],
            "mapping": mapping,
            "mc_plan": plan,
        }
    raise PrismBuildError("UNKNOWN_METHOD", "当前分析方法没有对应的 Prism 节点构建器")


def _build_zip(
    *,
    model_key: str,
    analysis_title: str,
    sheet_title: str,
    table: Mapping[str, Any],
    parameters: dict[str, Any],
    groups_meta_or_datasets: Sequence[Mapping[str, Any]],
    notes: list[str],
    mapping_meta: dict[str, Any],
) -> bytes:
    analysis = _clone_analysis(
        model_key,
        analysis_title=analysis_title,
        input_datasets=groups_meta_or_datasets,
        input_sheets=[{"uid": table["sheet_uid"], "title": sheet_title}],
        parameters=parameters,
    )
    document = _document(table["sheet_uid"], sheet_title)
    document["sheets"]["data"] = [table["sheet_uid"]]
    document["sheets"]["analyses"] = [analysis["analysis_uid"]]
    document["sheets"]["graphs"] = []
    document["sheetAttributesMap"][analysis["analysis_uid"]] = {
        "title": analysis_title,
        "highlightColor": "#ffffffff",
    }
    sheet = _sheet_common(table["sheet_uid"], sheet_title, table["sheet_table"])
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("document.json", _json_bytes(document))
        archive.writestr(f"data/sheets/{table['sheet_uid']}/", b"")
        archive.writestr(
            f"data/sheets/{table['sheet_uid']}/sheet.json", _json_bytes(sheet)
        )
        for item in table["sets"]:
            archive.writestr(f"data/sets/{item['uid']}.json", _json_bytes(item))
        archive.writestr(f"data/tables/{table['table_uid']}/", b"")
        archive.writestr(
            f"data/tables/{table['table_uid']}/content.json",
            _json_bytes(table["content"]),
        )
        archive.writestr(
            f"data/tables/{table['table_uid']}/data.csv",
            table["csv_text"].encode("utf-8"),
        )
        aid = analysis["analysis_uid"]
        archive.writestr(f"analyses/{aid}/sheet.json", _json_bytes(analysis["sheet"]))
        archive.writestr(
            f"analyses/{aid}/parameters.json", _json_bytes(analysis["parameters"])
        )
        archive.writestr(f"analyses/{aid}/constants.json", analysis["constants"])
        archive.writestr(
            f"analyses/{aid}/results.json", _json_bytes({"@class": "AnalysisResults"})
        )
        for view_uid, view in analysis["views"].items():
            archive.writestr(
                f"analyses/{aid}/result_sheets/{view_uid}.json", _json_bytes(view)
            )
    return buffer.getvalue()


def build_analysis_prism(
    manifest: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
    *,
    siblings: Mapping[str, Any] | None = None,
    title: str | None = None,
    _meta: Optional[dict[str, Any]] = None,
) -> bytes:
    """构建含 1 张数据表 + 1 个分析节点、不含图节点的 ``.prism`` 字节。"""
    siblings_map = _normalize_siblings(siblings)
    picked = _model_and_mapping_for(manifest, siblings_map)
    method = picked["method"]
    model_key = picked["model_key"]
    params = dict(manifest.get("params") or {})
    notes: list[str] = []
    embedded: dict[str, Any] = {}

    raw_title = str(title or "").strip()
    exp = str(manifest.get("experiment") or "").strip()
    sheet_title = raw_title or (f"{_safe(exp)} 数据表" if exp else "toxlib 数据表")
    analysis_title = _analysis_title(model_key, sheet_title)

    if method == "linear_regression":
        series, curve_rows, unit = _linear_rows(manifest, rows)
        table = _xy_table(series, curve_rows, sheet_title)
        table["sidecar_table"]["unit"] = unit or ""
        datasets_meta = table["datasets"]
    else:
        series, groups, unit = _groups_from_rows(manifest, rows)
        names = list(groups)
        if method == "t_test" and len(names) != 2:
            raise PrismBuildError(
                "T_TEST_REQUIRES_TWO_GROUPS",
                f"t 检验需要恰好 2 组，当前分组为 {len(names)} 组（{', '.join(names)}）",
            )
        if method in ("rank_test", "anova") and len(names) < 2:
            raise PrismBuildError(
                "ANOVA_NEEDS_GROUPS", f"该分析至少需要 2 组，当前只有 {len(names)} 组",
            )
        table = _column_table(groups, sheet_title)
        table["sidecar_table"]["unit"] = unit or ""
        datasets_meta = table["datasets"]

    content = _parameters_from_model(model_key)["content"]
    if method == "t_test":
        _apply_t_test_content(content, picked["eff"], params, notes)
        embedded["diagnostics"] = _apply_diagnostics(
            content, params=params, siblings=siblings_map, notes=notes,
            support_hetero=False,
        )
        if siblings_map.get("multiple_comparison"):
            mc_test = str((siblings_map.get("multiple_comparison") or {}).get("test") or "")
            notes.append(
                f"同数据 multiple_comparison（test={mc_test or '未记录'}）未写入："
                "Prism t 检验节点没有内嵌多重比较字段【未核】"
            )
    elif method == "rank_test":
        _apply_kw_content(
            content, params=params, siblings=siblings_map,
            groups_meta=datasets_meta, notes=notes,
        )
        embedded["diagnostics"] = {
            k: content.get("residuals", {}).get("diagnostics", {}).get(k)
            for k in ("normalityTests", "heteroscedasticityTests")
        }
    elif method == "anova":
        design = str(params.get("design") or "unpaired").strip().lower()
        is_rm = design in ("paired", "matched", "repeated")
        mapping = picked.get("mapping")
        embedded["diagnostics"] = _apply_anova_content(
            content, params=params, siblings=siblings_map,
            mapping=mapping or {}, groups_meta=datasets_meta,
            notes=notes, is_rm=is_rm,
        )
        if mapping:
            embedded["posthoc"] = {
                "applied": bool(mapping.get("applied")),
                "model": mapping.get("model"),
                "mapping": mapping.get("mapping"),
                "source": (picked.get("mc_plan") or {}).get("source"),
            }
            notes.extend(mapping.get("notes") or [])
    elif method == "linear_regression":
        _apply_linear_content(content, params=params, notes=notes)

    parameters = _parameters_from_model(model_key)
    parameters["content"] = content
    body = _build_zip(
        model_key=model_key,
        analysis_title=analysis_title,
        sheet_title=sheet_title,
        table=table,
        parameters=parameters,
        groups_meta_or_datasets=datasets_meta,
        notes=notes,
        mapping_meta=embedded,
    )
    if _meta is not None:
        _meta.update({
            "model": model_key,
            "method": method,
            "sheet_title": sheet_title,
            "analysis_title": analysis_title,
            "analysis_uid": None,
            "table": table,
            "embedded": embedded,
            "notes": notes,
            "series": series,
            "title": sheet_title,
        })
    return body


# --------------------------------------------------------------------------- #
# 落盘 / 打开（插件动作）
# --------------------------------------------------------------------------- #
def _siblings_for_manifest(root: Path, manifest: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    exp = manifest.get("experiment")
    current_id = str(manifest.get("analysis_id") or "")
    target = {str(item) for item in (manifest.get("record_ids") or [])}
    try:
        items = list_analyses(root, experiment=exp)
    except AnalysisStorageError:
        return {}
    out: dict[str, dict[str, Any]] = {}
    for item in items:
        if str(item.get("analysis_id") or "") == current_id:
            continue
        method = str(item.get("method") or "")
        if method not in PARENT_ONLY_METHODS or method in out:
            continue
        if item.get("experiment") != exp:
            continue
        if {str(x) for x in (item.get("record_ids") or [])} != target:
            continue
        params = item.get("params")
        if isinstance(params, Mapping):
            out[method] = dict(params)
    return out


def _require_save_target(payload: Mapping[str, Any]) -> Path:
    raw = payload.get("_save_path")
    if not isinstance(raw, str) or not raw.strip():
        raise PrismBuildError(
            "MISSING_SAVE_PATH",
            "缺少另存为目标：请在「另存为」对话框里选择保存位置",
        )
    target = Path(raw).expanduser()
    if not target.is_absolute():
        raise PrismBuildError(
            "INVALID_SAVE_PATH", "另存为路径必须是宿主对话框返回的绝对路径",
        )
    if target.suffix.lower() == ".json":
        raise PrismBuildError(
            "INVALID_SAVE_PATH",
            "另存为不能用 .json 后缀：旁注是同名的 .json，会覆盖工程文件本身；请用 .prism 后缀",
        )
    return _with_suffix(target, "prism")


def _build_sidecar(
    payload: Mapping[str, Any],
    *,
    fmt: str,
    shape: str,
    table: Mapping[str, Any],
    name: str,
    extra: Mapping[str, Any],
) -> dict[str, Any]:
    return _sidecar(
        dict(payload), fmt=fmt, shape=shape, table=dict(table), name=name,
        extra=dict(extra),
    )


def handle_build_prism(payload: Mapping[str, Any], *, opener=None) -> dict[str, Any]:
    """插件动作：按当前分析结果构建 .prism → 写另存为目标 → 系统关联打开。"""
    data = dict(payload or {})
    try:
        root = _project_root(data)
    except ExportError as exc:
        raise PrismBuildError("MISSING_PROJECT", str(exc)) from None
    analysis_id = str(data.get("analysis_id") or "").strip()
    if not analysis_id:
        raise PrismBuildError("MISSING_ANALYSIS_ID", "缺少 analysis_id：没有可构建的分析结果")
    try:
        manifest = read_manifest(root, analysis_id)
    except AnalysisNotFoundError:
        raise PrismBuildError(
            "ANALYSIS_NOT_FOUND", f"找不到这次分析：{analysis_id}",
        ) from None
    except AnalysisStorageError as exc:
        raise PrismBuildError("ANALYSIS_UNREADABLE", f"分析清单不可读：{exc}") from None

    siblings = _siblings_for_manifest(root, manifest)
    rows = data.get("rows")
    if not isinstance(rows, list):
        rows = []
    meta: dict[str, Any] = {}
    try:
        body = build_analysis_prism(
            manifest, rows, siblings=siblings,
            title=str(data.get("title") or "").strip() or None,
            _meta=meta,
        )
    except PrismBuildError:
        raise
    except ExportError as exc:
        raise PrismBuildError("RENDER_FAILED", str(exc)) from None
    except Exception as exc:  # noqa: BLE001
        raise PrismBuildError("RENDER_FAILED", f"构建 .prism 失败：{exc}") from None

    target = _require_save_target(data)
    try:
        write_atomic(target, body)
    except Exception as exc:  # noqa: BLE001
        raise PrismBuildError(
            "WRITE_FAILED", f"写入 {target} 失败：{exc}",
            details={"target": str(target)},
        ) from None
    sidecar_path = target.with_suffix(".json")
    sidecar_label = _sidecar_label(sidecar_path, root)
    sidecar_warning = ""
    try:
        table_info = meta.get("table") or {}
        sidecar_doc = _build_sidecar(
            {**data, "record_ids": list(manifest.get("record_ids") or []),
             "analysis_id": analysis_id},
            fmt="prism",
            shape=str(table_info.get("shape") or "wide"),
            table=table_info.get("sidecar_table") or {},
            name=target.name,
            extra={
                "analysis_id": analysis_id,
                "method": meta.get("method"),
                "analysis_title": meta.get("analysis_title"),
                "model": meta.get("model"),
                "embedded": meta.get("embedded") or {},
                "mapping_notes": meta.get("notes") or [],
            },
        )
        write_atomic(
            sidecar_path,
            (json.dumps(sidecar_doc, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
        )
    except Exception as exc:  # noqa: BLE001
        sidecar_warning = f"旁注写入失败：{exc}"

    result: dict[str, Any] = {
        "format": "prism",
        "method": meta.get("method"),
        "analysis_id": analysis_id,
        "model": meta.get("model"),
        "file": _relative_file(target, root),
        "absolute_path": str(target),
        "name": target.name,
        "bytes": len(body),
        "sidecar": sidecar_label,
        "embedded": meta.get("embedded") or {},
        "mapping_notes": meta.get("notes") or [],
        "opened": False,
        "open_error": "",
    }
    if sidecar_warning:
        result["sidecar_warning"] = sidecar_warning

    opener_fn = opener if opener is not None else _default_opener()
    if opener_fn is None:
        result["open_error"] = "当前系统没有可用的文件关联打开方式"
        return result
    try:
        opener_fn(str(target))
    except Exception as exc:  # noqa: BLE001
        result["open_error"] = f"文件已写入，但无法用系统文件关联打开：{exc}"
        return result
    result["opened"] = True
    return result


__all__ = [
    "BUILD_PRISM",
    "MODELS_DIR",
    "PARENT_ONLY_METHODS",
    "PrismBuildError",
    "build_analysis_prism",
    "effective_t_test",
    "handle_build_prism",
    "method_support",
]
