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
    AnalysisResult,
    AnalysisUnavailable,
    get_analysis,
    registered_analysis_backends,
    validate_request,
)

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
#: 它们是 registry 里真实存在的分析方法，所以 `/api/analysis/methods` 仍列出，
#: 只是标 ``library=false``，由 UI 决定不放进分析库选择器。
LIBRARY_HIDDEN = frozenset({"boxplot", "line_chart"})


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
    "render_grouped_bar",
    "render_dose_response",
    "new_analysis_id",
    "write_analysis",
    "read_manifest",
    "list_analyses",
    "read_analysis",
]
