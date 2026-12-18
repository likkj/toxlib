"""图规格元数据读取器（b-1149 阶段三后端单 A）。

单一真源是 ``adapters/ui/web/graph_meta_schema.mjs``（前端直接 import，后端从同一
文件解析 JSON 主体）。提供：

- ``graph_meta_schema()``：8 族骨架（仅 Column/XY 已核字段；未核项标
  ``verified: false`` / ``approx: true``）+ 格式/轴/显著标注/自动图控件表；
- ``legacy_alias(name)`` / ``legacy_graph_spec(name)``：旧 ``figure_type`` / 渲染
  函数名 → graph_spec 的别名映射（不改变旧输出，只用于元数据与重绘口径）；
- ``normalize_graph_spec(spec)`` / ``validate_graph_specs(value)``；
- ``validate_format_graph`` / ``validate_format_axes`` / ``validate_format_pairwise`` /
  ``validate_format_cld`` / ``validate_auto_graphs``：参数校验（被 dialog_schema 复用）；
- ``resolve_render_options(params, figure_name)``：把 ``graph_specs`` 与顶层
  ``format_graph`` / ``format_axes`` 合并成 renderer 用的 format/axes 覆盖值。

遵循调研口径：已核（b-1124/b-1127）可当依据，未核项只作经验近似并在 schema 标注。
本模块不导入 matplotlib / 统计库，纯数据读取。
"""

from __future__ import annotations

import copy
import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping

_SCHEMA_PATH = (
    Path(__file__).resolve().parents[1] / "ui" / "web" / "graph_meta_schema.mjs"
)
_FIGURE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

NEW_GRAPH_PARAM_KEYS = (
    "graph_specs",
    "format_graph",
    "format_axes",
    "format_pairwise",
    "format_cld",
    "cld_sort",
    "auto_graphs",
)


class GraphSpecInvalid(ValueError):
    """图规格 / 格式参数不合法。"""


@lru_cache(maxsize=1)
def graph_meta_schema() -> dict[str, Any]:
    """解析同源 schema 文件（主体为严格 JSON 对象字面量）。"""
    raw = _SCHEMA_PATH.read_text(encoding="utf-8")
    start = raw.find("{")
    end = raw.rfind("}")
    if start < 0 or end <= start:
        raise RuntimeError("graph_meta_schema.mjs 缺少 JSON 对象主体")
    data = json.loads(raw[start : end + 1])
    if not isinstance(data, dict) or not isinstance(data.get("families"), dict):
        raise RuntimeError("graph_meta_schema.mjs 结构不合法")
    return data


def spec_schema_id() -> str:
    return str(graph_meta_schema().get("spec_schema") or "toxlib.graph/1")


def family_ids() -> list[str]:
    return list(graph_meta_schema()["families"])


def legacy_alias(name: str | None) -> dict[str, Any] | None:
    if not name:
        return None
    entry = graph_meta_schema().get("legacy_aliases", {}).get(str(name))
    return copy.deepcopy(entry) if isinstance(entry, dict) else None


def legacy_graph_spec(name: str | None) -> dict[str, Any] | None:
    alias = legacy_alias(name)
    if not alias:
        return None
    return {
        "schema": spec_schema_id(),
        "family": alias.get("family"),
        "subtype": alias.get("subtype"),
        "plot": alias.get("plot"),
    }


def deep_merge(base: Any, override: Any) -> Any:
    """递归合并两个 dict；override 的非 dict 值覆盖 base。"""
    if not isinstance(base, Mapping) or not isinstance(override, Mapping):
        return copy.deepcopy(override)
    out = {str(key): copy.deepcopy(value) for key, value in base.items()}
    for key, value in override.items():
        key = str(key)
        if key in out and isinstance(out[key], Mapping) and isinstance(value, Mapping):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


# ── 校验 ─────────────────────────────────────────────────────────────── #


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _check_field(key: str, value: Any, spec: Mapping[str, Any], path: str) -> None:
    if value is None:
        return
    kind = spec.get("type")
    if kind == "string":
        if not isinstance(value, str):
            raise GraphSpecInvalid(f"{path}.{key} 必须是字符串：{value!r}")
    elif kind == "number":
        if not _is_number(value):
            raise GraphSpecInvalid(f"{path}.{key} 必须是数字：{value!r}")
        low = spec.get("min")
        high = spec.get("max")
        if low is not None and float(value) < float(low):
            raise GraphSpecInvalid(f"{path}.{key} 不能小于 {low}：{value!r}")
        if high is not None and float(value) > float(high):
            raise GraphSpecInvalid(f"{path}.{key} 不能大于 {high}：{value!r}")
    elif kind == "bool":
        if not isinstance(value, bool):
            raise GraphSpecInvalid(f"{path}.{key} 必须是布尔值：{value!r}")
    elif kind == "string_list":
        if not isinstance(value, (list, tuple)) or any(not isinstance(item, str) for item in value):
            raise GraphSpecInvalid(f"{path}.{key} 必须是字符串列表：{value!r}")
    elif kind == "enum":
        allowed = [str(item) for item in (spec.get("values") or [])]
        if str(value) not in allowed:
            raise GraphSpecInvalid(
                f"{path}.{key} 的取值 {value!r} 不在可选值（{' / '.join(allowed)}）内"
            )
    elif kind == "object":
        if not isinstance(value, Mapping):
            raise GraphSpecInvalid(f"{path}.{key} 必须是对象：{value!r}")
        _check_fields(value, spec.get("props") or {}, f"{path}.{key}")
    elif kind == "any":
        return
    else:
        return


def _check_fields(value: Any, fields: Mapping[str, Any], path: str) -> None:
    if not isinstance(value, Mapping):
        raise GraphSpecInvalid(f"{path} 必须是对象")
    for key, item in value.items():
        if key not in fields:
            allowed = " / ".join(sorted(fields))
            raise GraphSpecInvalid(f"{path} 含未知字段 {key!r}（允许：{allowed}）")
        _check_field(str(key), item, fields[key], path)


def validate_format_graph(value: Any) -> dict[str, Any]:
    """校验 Format Graph 覆盖值（支持 ``{global, datasets}`` 或平铺字段）。"""
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise GraphSpecInvalid("format_graph 必须是对象")
    fields = graph_meta_schema()["format"]["fields"]
    if "global" in value or "datasets" in value:
        unknown = set(value) - {"global", "datasets"}
        if unknown:
            raise GraphSpecInvalid(f"format_graph 含未知字段：{sorted(unknown)}")
        out: dict[str, Any] = {}
        if "global" in value and value.get("global") is not None:
            _check_fields(value["global"], fields, "format_graph.global")
            out["global"] = copy.deepcopy(dict(value["global"]))
        if "datasets" in value and value.get("datasets") is not None:
            datasets = value["datasets"]
            if not isinstance(datasets, Mapping):
                raise GraphSpecInvalid("format_graph.datasets 必须是对象")
            out["datasets"] = {}
            for name, item in datasets.items():
                _check_fields(item, fields, f"format_graph.datasets.{name}")
                out["datasets"][str(name)] = copy.deepcopy(dict(item))
        return out
    _check_fields(value, fields, "format_graph")
    return copy.deepcopy(dict(value))


def validate_format_axes(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise GraphSpecInvalid("format_axes 必须是对象")
    fields = graph_meta_schema()["axes"]["fields"]
    _check_fields(value, fields, "format_axes")
    return copy.deepcopy(dict(value))


def validate_format_pairwise(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise GraphSpecInvalid("format_pairwise 必须是对象")
    fields = graph_meta_schema()["pairwise"]["fields"]
    _check_fields(value, fields, "format_pairwise")
    return copy.deepcopy(dict(value))


def validate_format_cld(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise GraphSpecInvalid("format_cld 必须是对象")
    fields = dict(graph_meta_schema()["cld"]["fields"])
    # 渲染配置可由后端填 letters（组名 → 字母），允许出现在 annotations 里。
    if "letters" in value:
        if not isinstance(value["letters"], Mapping):
            raise GraphSpecInvalid("format_cld.letters 必须是对象")
        fields = {"letters": {"type": "any"}, **fields}
    _check_fields(value, fields, "format_cld")
    return copy.deepcopy(dict(value))


def validate_auto_graphs(value: Any) -> Any:
    if value is None:
        return None
    keys = set(graph_meta_schema()["auto_graphs"]["keys"])
    if isinstance(value, bool):
        return value
    if isinstance(value, Mapping):
        for key, item in value.items():
            if str(key) not in keys:
                raise GraphSpecInvalid(
                    f"auto_graphs 含未知键 {key!r}（允许：{' / '.join(sorted(keys))}）"
                )
            if not isinstance(item, bool):
                raise GraphSpecInvalid(f"auto_graphs.{key} 必须是布尔值：{item!r}")
        return {str(key): bool(item) for key, item in value.items()}
    raise GraphSpecInvalid(f"auto_graphs 必须是布尔值或对象：{value!r}")


def normalize_graph_spec(spec: Any, *, figure_name: str | None = None) -> dict[str, Any]:
    """校验并规范化单条 graph_spec；缺省补 ``schema`` 标识。"""
    path = f"graph_specs.{figure_name}" if figure_name else "graph_spec"
    if not isinstance(spec, Mapping):
        raise GraphSpecInvalid(f"{path} 必须是对象")
    allowed = {
        "schema",
        "family",
        "subtype",
        "plot",
        "data",
        "format",
        "axes",
        "annotations",
        "meta",
    }
    unknown = set(spec) - allowed
    if unknown:
        raise GraphSpecInvalid(f"{path} 含未知字段：{sorted(unknown)}")
    out = copy.deepcopy(dict(spec))
    schema_id = str(out.get("schema") or spec_schema_id())
    if schema_id != spec_schema_id():
        raise GraphSpecInvalid(f"{path}.schema 必须是 {spec_schema_id()!r}：{schema_id!r}")
    out["schema"] = schema_id
    family = out.get("family")
    families = graph_meta_schema()["families"]
    if not isinstance(family, str) or not family:
        raise GraphSpecInvalid(f"{path}.family 必须是 8 族之一：{' / '.join(families)}")
    if family not in families:
        raise GraphSpecInvalid(
            f"{path}.family 的取值 {family!r} 不在 8 族（{' / '.join(families)}）内"
        )
    subtype = out.get("subtype")
    if subtype is not None:
        if not isinstance(subtype, str) or not subtype:
            raise GraphSpecInvalid(f"{path}.subtype 必须是非空字符串")
        family_schema = families[family]
        subtypes = family_schema.get("subtypes") or {}
        if subtypes and subtype not in subtypes:
            raise GraphSpecInvalid(
                f"{path}.subtype 的取值 {subtype!r} 不在 {family} 已核子类型"
                f"（{' / '.join(subtypes)}）内"
            )
    if "plot" in out and out.get("plot") is not None:
        if not isinstance(out["plot"], str) or not out["plot"]:
            raise GraphSpecInvalid(f"{path}.plot 必须是非空字符串")
    if "format" in out and out.get("format") is not None:
        out["format"] = validate_format_graph(out["format"])
    if "axes" in out and out.get("axes") is not None:
        out["axes"] = validate_format_axes(out["axes"])
    annotations = out.get("annotations")
    if annotations is not None:
        if not isinstance(annotations, Mapping):
            raise GraphSpecInvalid(f"{path}.annotations 必须是对象")
        unknown_ann = set(annotations) - {"pairwise", "cld", "letters"}
        if unknown_ann:
            raise GraphSpecInvalid(f"{path}.annotations 含未知字段：{sorted(unknown_ann)}")
        if annotations.get("pairwise") is not None:
            validate_format_pairwise(annotations["pairwise"])
        if annotations.get("cld") is not None:
            validate_format_cld(annotations["cld"])
    if "data" in out and out["data"] is not None and not isinstance(out["data"], Mapping):
        raise GraphSpecInvalid(f"{path}.data 必须是对象")
    if "meta" in out and out["meta"] is not None and not isinstance(out["meta"], Mapping):
        raise GraphSpecInvalid(f"{path}.meta 必须是对象")
    return out


def validate_graph_specs(value: Any) -> dict[str, dict[str, Any]]:
    """校验 ``{图名: graph_spec}`` 映射。"""
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise GraphSpecInvalid("graph_specs 必须是 {图名: 图规格} 对象")
    out: dict[str, dict[str, Any]] = {}
    for name, spec in value.items():
        key = str(name)
        if not _FIGURE_NAME_RE.match(key):
            raise GraphSpecInvalid(f"非法图名：{key!r}（只允许字母数字._-）")
        out[key] = normalize_graph_spec(spec, figure_name=key)
    return out


# ── 解析 / 合并 ────────────────────────────────────────────────────────── #


def graph_spec_for_figure(
    params: Mapping[str, Any] | None, figure_name: str = "method"
) -> dict[str, Any] | None:
    """按逻辑图名从 ``params.graph_specs`` 取规格（兼容单图 ``figure`` 键）。"""
    if not isinstance(params, Mapping):
        return None
    specs = params.get("graph_specs")
    if not isinstance(specs, Mapping):
        return None
    candidates = [str(figure_name)]
    if str(figure_name) == "method":
        candidates += ["method", "figure"]
    else:
        candidates += ["figure"]
    for key in candidates:
        value = specs.get(key)
        if isinstance(value, Mapping):
            return dict(value)
    return None


def _canonical_format(value: Mapping[str, Any] | None) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        return {"global": {}, "datasets": {}}
    if "global" in value or "datasets" in value:
        return {
            "global": copy.deepcopy(dict(value.get("global") or {})),
            "datasets": {
                str(name): copy.deepcopy(dict(item or {}))
                for name, item in (value.get("datasets") or {}).items()
            },
        }
    return {"global": copy.deepcopy(dict(value)), "datasets": {}}


def resolve_render_options(
    params: Mapping[str, Any] | None, figure_name: str = "method"
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """把 ``graph_specs`` 与顶层 ``format_graph`` / ``format_axes`` 合并。

    合并优先级（覆盖值）：顶层 format_graph → spec.format.global →
    spec.format.datasets[dataset]（datasets 由 renderer 按数据集再合并）。
    axes：顶层 format_axes → spec.axes（spec 覆盖顶层）。
    """
    if not isinstance(params, Mapping):
        return None, None
    spec = graph_spec_for_figure(params, figure_name) or {}
    top_format = params.get("format_graph") if isinstance(params.get("format_graph"), Mapping) else None
    spec_format = spec.get("format") if isinstance(spec.get("format"), Mapping) else None

    format_out: dict[str, Any] | None = None
    if top_format is not None or spec_format is not None:
        top_c = _canonical_format(top_format)
        spec_c = _canonical_format(spec_format)
        merged = {
            "global": deep_merge(top_c["global"], spec_c["global"]),
            "datasets": deep_merge(top_c["datasets"], spec_c["datasets"]),
        }
        if merged["global"] or merged["datasets"]:
            format_out = merged

    top_axes = params.get("format_axes") if isinstance(params.get("format_axes"), Mapping) else None
    spec_axes = spec.get("axes") if isinstance(spec.get("axes"), Mapping) else None
    axes_out: dict[str, Any] | None = None
    if top_axes is not None or spec_axes is not None:
        merged_axes = deep_merge(top_axes or {}, spec_axes or {})
        if merged_axes:
            axes_out = merged_axes
    return format_out, axes_out


def resolve_annotation_configs(
    params: Mapping[str, Any] | None, figure_name: str = "method"
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, str | None]:
    """合并顶层 ``format_pairwise`` / ``format_cld`` / ``cld_sort`` 与 spec 内配置。

    返回 ``(pairwise_cfg, cld_cfg, cld_order)``；都未出现时返回 ``(None, None, None)``。
    """
    if not isinstance(params, Mapping):
        return None, None, None
    spec = graph_spec_for_figure(params, figure_name) or {}
    annotations = spec.get("annotations") if isinstance(spec.get("annotations"), Mapping) else {}

    pairwise: dict[str, Any] | None = None
    top_pair = params.get("format_pairwise") if isinstance(params.get("format_pairwise"), Mapping) else None
    spec_pair = annotations.get("pairwise") if isinstance(annotations.get("pairwise"), Mapping) else None
    if top_pair is not None or spec_pair is not None:
        pairwise = deep_merge(top_pair or {}, spec_pair or {})

    cld: dict[str, Any] | None = None
    top_cld = params.get("format_cld") if isinstance(params.get("format_cld"), Mapping) else None
    spec_cld = annotations.get("cld") if isinstance(annotations.get("cld"), Mapping) else None
    if top_cld is not None or spec_cld is not None:
        cld = deep_merge(top_cld or {}, spec_cld or {})

    order = params.get("cld_sort")
    if order in (None, "") and isinstance(cld, Mapping):
        order = cld.get("order")
    if order is not None:
        order = str(order).strip().lower()
        if order not in ("legacy", "semantic"):
            raise GraphSpecInvalid(f"cld_sort 的取值 {order!r} 不在可选值（legacy / semantic）内")
    if cld is not None and order and "order" not in cld:
        cld["order"] = order
    return pairwise, cld, order


def auto_graph_enabled(params: Mapping[str, Any] | None, key: str) -> bool:
    """``auto_graphs`` 是否开启某个自动图键（默认关闭）。"""
    if not isinstance(params, Mapping):
        return False
    value = params.get("auto_graphs")
    if value is True:
        return True
    if isinstance(value, Mapping):
        return bool(value.get(key))
    return False


def auto_graph_any(params: Mapping[str, Any] | None, keys: tuple[str, ...]) -> bool:
    return any(auto_graph_enabled(params, key) for key in keys)


def has_new_graph_params(params: Mapping[str, Any] | None) -> bool:
    if not isinstance(params, Mapping):
        return False
    for key in NEW_GRAPH_PARAM_KEYS:
        value = params.get(key)
        if value in (None, "", {}, []):
            continue
        return True
    return False


__all__ = [
    "NEW_GRAPH_PARAM_KEYS",
    "GraphSpecInvalid",
    "graph_meta_schema",
    "spec_schema_id",
    "family_ids",
    "legacy_alias",
    "legacy_graph_spec",
    "deep_merge",
    "validate_format_graph",
    "validate_format_axes",
    "validate_format_pairwise",
    "validate_format_cld",
    "validate_auto_graphs",
    "normalize_graph_spec",
    "validate_graph_specs",
    "graph_spec_for_figure",
    "resolve_render_options",
    "resolve_annotation_configs",
    "auto_graph_enabled",
    "auto_graph_any",
    "has_new_graph_params",
]
