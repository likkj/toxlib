"""分析产物的项目内落盘（b-596）。

落点：``<项目根>/analysis/<analysis_id>/``，与实验记录**同层**的顶层目录；
不进运行归档、不写记录目录（记录写完置只读）、不写 CLI 数据根。宿主在项目锁内调用。

目录形状::

    analysis/<analysis_id>/
      manifest.json   # 方法 / 版本 / 输入记录 id / 参数 / 产物 sha256
      stats.json      # 分析结果（JSON）
      figure.svg      # 可选：后端返回的 SVG 字符串

写入方式：先写 ``analysis/.staging-<id>/``，再整目录 rename 成最终目录。
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

from adapters.json_safe import json_safe
from adapters.storage.dir_manifest.atomic import sha256_bytes

ANALYSIS_DIR = "analysis"
STAGING_PREFIX = ".staging-"
MANIFEST_NAME = "manifest.json"
STATS_NAME = "stats.json"
FIGURE_NAME = "figure.svg"
FIGURES_DIR = "figures"
SCHEMA_VERSION = 1

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_FIGURE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


class AnalysisStorageError(RuntimeError):
    """分析产物落盘失败。"""


class AnalysisNotFoundError(AnalysisStorageError):
    """分析目录 / manifest 不存在（读侧翻 ``E_NOT_FOUND``）。"""


class AnalysisIntegrityError(AnalysisStorageError):
    """产物与 manifest 记录的 sha256 / 存在性不一致（b-735）。

    读侧**不静默返回**：以实际落盘的为唯一依据，算哈希比对，对不上就抛这个。
    """


def new_analysis_id() -> str:
    """``an-YYYYMMDD-HHMMSS-<6 hex>``；只含 ASCII 安全字符。"""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return f"an-{stamp}-{secrets.token_hex(3)}"


def validate_analysis_id(analysis_id: str) -> str:
    if not isinstance(analysis_id, str) or not _ID_RE.match(analysis_id):
        raise AnalysisStorageError(f"非法分析 id：{analysis_id!r}")
    return analysis_id


def _json_bytes(data: Any) -> bytes:
    # 08 §1.2：JSON 不写 NaN/Infinity；非有限值先清洗成 null 再序列化（b-630）。
    return json.dumps(json_safe(data), ensure_ascii=False, indent=2).encode("utf-8")


def _normalize_figures(
    figure: str | Mapping[str, str] | None,
    figures: Mapping[str, str] | None,
) -> tuple[str | None, dict[str, str]]:
    """把「单图字符串 / 多图映射」归一成 ``(单图, 多图)``；两者不能并存。"""
    multi: dict[str, str] = {}
    if figures:
        if not isinstance(figures, Mapping):
            raise AnalysisStorageError("figures 必须是 {名称: SVG 字符串} 映射")
        if figure:
            raise AnalysisStorageError("figure 与 figures 只能给一个")
        multi = {str(name): str(svg) for name, svg in figures.items()}
        for name in multi:
            if not _FIGURE_NAME_RE.match(name):
                raise AnalysisStorageError(f"非法图名：{name!r}（只允许字母数字._-）")
        return None, multi
    if figure is None or figure == "":
        return None, {}
    if isinstance(figure, Mapping):
        return _normalize_figures(None, figure)
    if not isinstance(figure, str):
        raise AnalysisStorageError("figure 必须是 SVG 字符串或 {名称: SVG} 映射")
    return figure, {}


def write_analysis(
    root: Path | str,
    analysis_id: str,
    *,
    method: str,
    method_version: str,
    experiment: str | None = None,
    record_ids: Sequence[str] = (),
    params: Mapping[str, Any] | None = None,
    data: Mapping[str, Any] | None = None,
    figure: str | Mapping[str, str] | None = None,
    figures: Mapping[str, str] | None = None,
    warnings: Sequence[str] = (),
    graph_specs: Mapping[str, Any] | None = None,
    rerendered_from: str | None = None,
    engine: str | None = None,
    figure_engine: str | None = None,
) -> dict[str, Any]:
    """落一份分析产物并返回 manifest；同 id 已存在时拒绝（由调用方换 id）。

    图的两种形态（b-754，向后兼容）：

    - ``figure=<SVG 字符串>``：单图，落 ``figure.svg``（旧调用方一个字都不用改）；
    - ``figure={名称: SVG}`` 或 ``figures={名称: SVG}``：多图，落
      ``figures/<名称>.svg``，每张在 ``artifacts[]`` 里各占一条。
    """
    validate_analysis_id(analysis_id)
    single_figure, multi_figures = _normalize_figures(figure, figures)
    root_path = Path(root).resolve()
    analysis_dir = root_path / ANALYSIS_DIR
    final_dir = analysis_dir / analysis_id
    if final_dir.exists():
        raise AnalysisStorageError(f"分析目录已存在：{analysis_id}")
    staging = analysis_dir / f"{STAGING_PREFIX}{analysis_id}"
    if staging.exists():
        shutil.rmtree(staging, ignore_errors=True)
    analysis_dir.mkdir(parents=True, exist_ok=True)
    staging.mkdir(parents=True)

    artifacts: list[dict[str, Any]] = []
    try:
        stats_bytes = _json_bytes(dict(data or {}))
        (staging / STATS_NAME).write_bytes(stats_bytes)
        artifacts.append(
            {
                "name": STATS_NAME,
                "path": STATS_NAME,
                "sha256": sha256_bytes(stats_bytes),
                "size": len(stats_bytes),
            }
        )
        if single_figure:
            figure_bytes = single_figure.encode("utf-8")
            (staging / FIGURE_NAME).write_bytes(figure_bytes)
            artifacts.append(
                {
                    "name": FIGURE_NAME,
                    "path": FIGURE_NAME,
                    "sha256": sha256_bytes(figure_bytes),
                    "size": len(figure_bytes),
                }
            )
        if multi_figures:
            figures_dir = staging / FIGURES_DIR
            figures_dir.mkdir()
            for name, svg in multi_figures.items():
                relative = f"{FIGURES_DIR}/{name}.svg"
                figure_bytes = svg.encode("utf-8")
                (figures_dir / f"{name}.svg").write_bytes(figure_bytes)
                artifacts.append(
                    {
                        "name": relative,
                        "path": relative,
                        "sha256": sha256_bytes(figure_bytes),
                        "size": len(figure_bytes),
                    }
                )
        manifest: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "analysis_id": analysis_id,
            "created_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            "method": str(method),
            "method_version": str(method_version),
            "experiment": experiment or None,
            "record_ids": [str(item) for item in record_ids],
            "params": dict(params or {}),
            "warnings": [str(item) for item in warnings],
            "has_figure": bool(single_figure or multi_figures),
            "artifacts": artifacts,
        }
        if multi_figures:
            # 顺序即落盘顺序，读侧与前端按它排图。
            manifest["figures"] = list(multi_figures)
        # b-1149：可选图规格（不传不写，旧 manifest 逐字兼容）。
        if graph_specs:
            manifest["graph_specs"] = dict(graph_specs)
        # b-1581：可选引擎元数据（不传不写，旧 manifest 逐字兼容；缺省 figure_engine=builtin）。
        if engine is not None:
            if not isinstance(engine, str) or not engine.strip():
                raise AnalysisStorageError("engine 必须是非空字符串")
            manifest["engine"] = engine.strip()
        if figure_engine is not None:
            if not isinstance(figure_engine, str) or not figure_engine.strip():
                raise AnalysisStorageError("figure_engine 必须是非空字符串")
            manifest["figure_engine"] = figure_engine.strip()
        if rerendered_from:
            manifest["rerendered_from"] = str(rerendered_from)
        (staging / MANIFEST_NAME).write_bytes(_json_bytes(manifest))
        os.replace(staging, final_dir)
        return manifest
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def read_manifest(root: Path | str, analysis_id: str) -> dict[str, Any]:
    validate_analysis_id(analysis_id)
    path = Path(root).resolve() / ANALYSIS_DIR / analysis_id / MANIFEST_NAME
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise AnalysisNotFoundError(f"分析不存在：{analysis_id}") from None
    except (OSError, json.JSONDecodeError) as exc:
        raise AnalysisStorageError(f"分析清单不可读：{exc}") from None


def list_analyses(
    root: Path | str,
    *,
    experiment: str | None = None,
    warnings: list[str] | None = None,
) -> list[dict[str, Any]]:
    """扫 ``analysis/`` 返回各份 manifest（新的在前）。

    - 跳过 ``.staging-*`` 目录；
    - ``experiment`` 非空时只回 ``manifest["experiment"]`` 相等的；
    - 读不出来的目录**跳过**：给了 ``warnings`` 列表就追加一条，不让整个扫描炸掉。
    """
    analysis_dir = Path(root).resolve() / ANALYSIS_DIR
    if not analysis_dir.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for entry in sorted(analysis_dir.iterdir()):
        if not entry.is_dir() or entry.name.startswith(STAGING_PREFIX):
            continue
        # b-1655 F4：空目录（旧示例 / 复制残留的空壳）静默跳过，不当损坏告警；
        # 非空目录缺 / 坏 manifest 仍记 warning。
        try:
            if next(entry.iterdir(), None) is None:
                continue
        except OSError:
            pass
        try:
            manifest = json.loads((entry / MANIFEST_NAME).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            if warnings is not None:
                warnings.append(f"跳过无法读取的分析目录 {entry.name}：{exc}")
            continue
        if not isinstance(manifest, dict):
            if warnings is not None:
                warnings.append(f"跳过清单不是对象的分析目录 {entry.name}")
            continue
        if experiment is not None and manifest.get("experiment") != experiment:
            continue
        items.append(manifest)
    # created_at 是 UTC ISO（秒精度）；字面倒序即时间倒序。缺失的排最后。
    items.sort(key=lambda item: str(item.get("created_at") or ""), reverse=True)
    return items


def read_analysis(root: Path | str, analysis_id: str) -> dict[str, Any]:
    """读回一份已落盘的分析：manifest + result（stats.json）+ figure（SVG 字符串）。

    返回形状与 GUI 的 ``run`` 响应同形（``analysis_id`` / ``method`` /
    ``method_version`` / ``manifest`` / ``result`` / ``figure`` / ``warnings``），
    前端 ``resultHtml`` 直接能吃。

    完整性：按 ``manifest["artifacts"]`` 逐项**重算 sha256** 比对；产物缺失、
    哈希不一致、``figure.svg`` 的存在性与 ``has_figure`` 不符，一律抛
    :class:`AnalysisIntegrityError`（不静默返回）。分析不存在抛
    :class:`AnalysisNotFoundError`。
    """
    validate_analysis_id(analysis_id)
    root_path = Path(root).resolve()
    manifest = read_manifest(root_path, analysis_id)
    if not isinstance(manifest, dict):
        raise AnalysisIntegrityError(f"分析清单不是对象：{analysis_id}")
    analysis_dir = root_path / ANALYSIS_DIR / analysis_id

    verified: dict[str, Path] = {}
    for item in manifest.get("artifacts") or []:
        name = item.get("name") if isinstance(item, dict) else None
        if not name:
            raise AnalysisIntegrityError("清单里的产物条目缺少 name")
        parts = str(name).replace("\\", "/").split("/")
        if (
            str(name).startswith(("/", "\\"))
            or ":" in parts[0]
            or ".." in parts
        ):
            raise AnalysisIntegrityError(f"非法产物路径：{name!r}")
        path = analysis_dir / str(name).replace("\\", "/")
        if not path.is_file():
            raise AnalysisIntegrityError(f"分析产物缺失：{name}")
        actual = sha256_bytes(path.read_bytes())
        expected = item.get("sha256")
        if actual != expected:
            raise AnalysisIntegrityError(
                f"分析产物 sha256 不一致：{name}（清单 {expected}，实际 {actual}）"
            )
        verified[name] = path

    stats_path = verified.get(STATS_NAME)
    if stats_path is None:
        raise AnalysisIntegrityError(f"分析清单缺少 {STATS_NAME} 产物")
    try:
        result = json.loads(stats_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AnalysisIntegrityError(f"{STATS_NAME} 不可读：{exc}") from None

    has_figure = bool(manifest.get("has_figure"))
    figure = ""
    figures: dict[str, str] = {}
    figure_names = list(manifest.get("figures") or [])
    if figure_names:
        for name in figure_names:
            name = str(name)
            if not _FIGURE_NAME_RE.match(name):
                raise AnalysisIntegrityError(f"非法图名：{name!r}")
            relative = f"{FIGURES_DIR}/{name}.svg"
            path = verified.get(relative)
            if path is None:
                raise AnalysisIntegrityError(
                    f"清单声明有图，但产物列表里没有 {relative}"
                )
            try:
                figures[name] = path.read_text(encoding="utf-8")
            except OSError as exc:
                raise AnalysisIntegrityError(f"{relative} 不可读：{exc}") from None
        # 多图时 ``figure`` 保留旧语义（第一张），既不消失也不让旧消费者拿空串。
        figure = next(iter(figures.values()), "")
    elif has_figure:
        if FIGURE_NAME not in verified:
            raise AnalysisIntegrityError("清单声明有图，但产物列表里没有 figure.svg")
        try:
            figure = verified[FIGURE_NAME].read_text(encoding="utf-8")
        except OSError as exc:
            raise AnalysisIntegrityError(f"figure.svg 不可读：{exc}") from None
    else:
        if FIGURE_NAME in verified or (analysis_dir / FIGURE_NAME).exists():
            raise AnalysisIntegrityError("清单声明无图，但 figure.svg 存在")

    return {
        "analysis_id": manifest.get("analysis_id") or analysis_id,
        "method": manifest.get("method"),
        "method_version": manifest.get("method_version"),
        "manifest": manifest,
        "result": result,
        "figure": figure,
        "figures": figures,
        "warnings": [str(item) for item in (manifest.get("warnings") or [])],
        # b-1581：可选引擎元数据（旧 manifest 无此键 → None；缺省绘图引擎 builtin）。
        "engine": manifest.get("engine"),
        "figure_engine": manifest.get("figure_engine"),
    }


__all__ = [
    "ANALYSIS_DIR",
    "MANIFEST_NAME",
    "STATS_NAME",
    "FIGURE_NAME",
    "AnalysisStorageError",
    "AnalysisNotFoundError",
    "AnalysisIntegrityError",
    "new_analysis_id",
    "validate_analysis_id",
    "write_analysis",
    "read_manifest",
    "list_analyses",
    "read_analysis",
]
