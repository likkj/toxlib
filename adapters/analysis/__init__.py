"""分析后端（b-596 阶段 2b）。

- 契约与注册表在 ``core.design.analysis``；
- 内置实现：``backends``（六项 Python 统计）+ ``r_engine``（R drc 剂量效应）；
- 图：``figure.render_grouped_bar`` 产出 SVG 字符串；
- 产物落盘：``storage.write_analysis``；
- 插件入口只调 ``ensure_builtin_analyses``，重依赖留在本包（PyInstaller 可静态分析）。

本包不碰 ``core`` 的指标语义，也不替用户选检验：每个后端由 ``method`` key 单独调用。
"""

from __future__ import annotations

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


def analysis_methods() -> list[dict[str, str]]:
    """全部可用分析后端（key / version / description / formula）。

    ``formula`` 是给人看的公式文案，**不参与求值**；与 ``description``（界面标签）
    分开，因为标签要求短，公式要能说明实际算法。
    """
    ensure_builtin_analyses()
    return [
        {
            "key": backend.key,
            "version": backend.version,
            "description": str(getattr(backend, "description", "") or ""),
            "formula": str(getattr(backend, "formula", "") or ""),
        }
        for backend in registered_analysis_backends()
    ]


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
    "run_analysis",
    "render_grouped_bar",
    "render_dose_response",
    "new_analysis_id",
    "write_analysis",
    "read_manifest",
    "list_analyses",
    "read_analysis",
]
