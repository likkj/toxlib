"""分析参数对话框 schema 的后端读取器（b-1128）。

单一真源是 ``adapters/ui/web/analysis_dialog_schema.mjs``（前端直接 import 渲染，
后端从同一文件解析 JSON 主体），提供：

- ``method_schema(method)``：某方法的页签 / 控件 / 选项 / 默认值 / 联动声明；
- ``dialog_param_keys(method)``：该方法可接受的 params 键（CLI ``--param`` 与后端
  ``param_keys`` 白名单）；
- ``dialog_defaults(method)``：控件缺省值（不改变旧 manifest.params 落盘口径）；
- ``validate_dialog_params(method, params)``：按 schema 校验已知严格键的值域
  （p_style / p_digits 等；历史宽松键保持原行为，避免改变既有错误码）。

本模块不导入 matplotlib / 统计库，纯数据读取。
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping

from core.design.analysis import AnalysisRequestInvalid

_SCHEMA_PATH = (
    Path(__file__).resolve().parents[1] / "ui" / "web" / "analysis_dialog_schema.mjs"
)

_BASE_KEYS = (
    "alpha",
    "series",
    "test",
    "control",
    "equal_var",
    "group_by",
    "figure",
    "figure_type",
    "timeout",
    "p_style",
    "p_digits",
)


@lru_cache(maxsize=1)
def dialog_schema() -> dict[str, Any]:
    """解析同源 schema 文件（主体为严格 JSON 对象字面量）。"""
    raw = _SCHEMA_PATH.read_text(encoding="utf-8")
    start = raw.find("{")
    end = raw.rfind("}")
    if start < 0 or end <= start:
        raise RuntimeError("analysis_dialog_schema.mjs 缺少 JSON 对象主体")
    data = json.loads(raw[start : end + 1])
    if not isinstance(data, dict) or not isinstance(data.get("methods"), dict):
        raise RuntimeError("analysis_dialog_schema.mjs 结构不合法")
    return data


def method_schema(method: str) -> dict[str, Any] | None:
    entry = dialog_schema()["methods"].get(str(method))
    return entry if isinstance(entry, dict) else None


def dialog_methods() -> list[str]:
    return sorted(dialog_schema()["methods"])


def _iter_controls(method: str):
    entry = method_schema(method) or {}
    for tab in entry.get("tabs") or []:
        for control in tab.get("controls") or []:
            if isinstance(control, dict):
                yield control


def dialog_param_keys(method: str) -> tuple[str, ...]:
    """方法可接受的 params 键（schema 声明 + 全局扩展键 + 旧兼容基础键）。"""
    entry = method_schema(method)
    if entry is None:
        keys = set(_BASE_KEYS)
    else:
        keys = set(entry.get("param_keys") or [])
        keys.update(_BASE_KEYS)
    # b-1149：graph_specs / format_* / cld_sort / auto_graphs 对所有方法生效
    # （含插件 boxplot / line_chart / dose_response）。
    keys.update(dialog_schema().get("param_keys_extra") or [])
    return tuple(sorted(keys))


def dialog_defaults(method: str) -> dict[str, Any]:
    """控件缺省值（键为控件声明的 params key；内部占位键跳过）。"""
    defaults: dict[str, Any] = {}
    for control in _iter_controls(method):
        key = control.get("key")
        if not key or str(key).startswith("__"):
            continue
        if "default" in control:
            defaults[str(key)] = control["default"]
    return defaults


def effective_dialog_params(method: str, params: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """缺省值 + 显式 params 合并出的生效值（供校验联动 / 调用方复用）。"""
    values = dialog_defaults(method)
    if isinstance(params, Mapping):
        values.update({key: value for key, value in params.items() if value is not None})
    return values


def _find_control(method: str, key: str) -> dict[str, Any] | None:
    for control in _iter_controls(method):
        if control.get("key") == key:
            return control
    return None


def _option_values(control: dict[str, Any], values: Mapping[str, Any]) -> list[str]:
    """按 options_when / values / options 计算某选择控件当前可用值列表。"""
    rules = control.get("options_when")
    if isinstance(rules, list):
        for rule in rules:
            if not isinstance(rule, dict):
                continue
            if condition_holds(rule.get("when"), values):
                return [str(item) for item in (rule.get("values") or [])]
        return []
    if isinstance(control.get("values"), list):
        return [str(item) for item in control["values"]]
    options = control.get("options")
    if isinstance(options, list):
        return [str(item.get("value")) for item in options if isinstance(item, dict)]
    return []


def condition_holds(condition: Any, values: Mapping[str, Any]) -> bool:
    """解释 schema 的结构化条件（eq / in / all / any）。"""
    if not isinstance(condition, dict):
        return True
    if "all" in condition:
        return all(condition_holds(item, values) for item in condition["all"])
    if "any" in condition:
        return any(condition_holds(item, values) for item in condition["any"])
    key = str(condition.get("key") or "")
    current = values.get(key)
    if "eq" in condition:
        expected = condition["eq"]
        if isinstance(expected, bool):
            return bool(current) is expected if current is not None else False
        return str(current) == str(expected)
    if "in" in condition:
        allowed = [str(item) for item in condition["in"]]
        return str(current) in allowed
    return True


def validate_dialog_params(method: str, params: Mapping[str, Any] | None) -> None:
    """按 schema 校验「严格键」（缺省仅 p_style / p_digits）的值域。

    历史宽松键（mc_test / test / model 等）保持既有后端 / 组合路径行为，
    避免改变既有失败路径的错误码与 warnings 口径。
    """
    entry = method_schema(method)
    if entry is None or not params:
        return
    strict = set(dialog_schema().get("strict_param_keys") or [])
    if not strict:
        return
    values = effective_dialog_params(method, params)
    for key in strict:
        if key not in params or params.get(key) in (None, ""):
            continue
        control = _find_control(method, key)
        if control is None:
            continue
        value = params.get(key)
        if control.get("type") == "select":
            allowed = _option_values(control, values)
            if allowed and str(value) not in allowed:
                raise AnalysisRequestInvalid(
                    f"参数 {key} 的取值 {value!r} 不在可选值（{' / '.join(allowed)}）内"
                )
        elif control.get("type") == "number":
            try:
                number = float(value)
            except (TypeError, ValueError):
                raise AnalysisRequestInvalid(f"参数 {key} 必须是数字：{value!r}") from None
            low = control.get("min")
            high = control.get("max")
            if low is not None and number < float(low):
                raise AnalysisRequestInvalid(f"参数 {key} 不能小于 {low}：{value!r}")
            if high is not None and number > float(high):
                raise AnalysisRequestInvalid(f"参数 {key} 不能大于 {high}：{value!r}")
            if key == "p_digits" and number != int(number):
                raise AnalysisRequestInvalid(f"参数 {key} 必须是整数：{value!r}")
    if "p_style" in params and params.get("p_style") not in (None, ""):
        params_style = str(params.get("p_style")).strip().lower()
        if params_style not in {"gp", "apa", "nejm"}:
            raise AnalysisRequestInvalid(
                f"参数 p_style 的取值 {params.get('p_style')!r} 不在可选值（gp / apa / nejm）内"
            )
    # b-1149：图规格 / 格式 / 轴 / 显著性 / 自动图参数（同源 schema 校验）。
    from .graph_meta import (
        GraphSpecInvalid,
        validate_auto_graphs,
        validate_format_axes,
        validate_format_cld,
        validate_format_graph,
        validate_format_pairwise,
        validate_graph_specs,
    )

    validators = {
        "graph_specs": validate_graph_specs,
        "format_graph": validate_format_graph,
        "format_axes": validate_format_axes,
        "format_pairwise": validate_format_pairwise,
        "format_cld": validate_format_cld,
        "auto_graphs": validate_auto_graphs,
    }
    for key, validator in validators.items():
        if key not in params or params.get(key) in (None, ""):
            continue
        try:
            validator(params.get(key))
        except GraphSpecInvalid as exc:
            raise AnalysisRequestInvalid(str(exc)) from None
    if "cld_sort" in params and params.get("cld_sort") not in (None, ""):
        value = str(params.get("cld_sort")).strip().lower()
        if value not in {"legacy", "semantic"}:
            raise AnalysisRequestInvalid(
                f"参数 cld_sort 的取值 {params.get('cld_sort')!r} 不在可选值（legacy / semantic）内"
            )


__all__ = [
    "condition_holds",
    "dialog_defaults",
    "dialog_methods",
    "dialog_param_keys",
    "dialog_schema",
    "effective_dialog_params",
    "method_schema",
    "validate_dialog_params",
]
