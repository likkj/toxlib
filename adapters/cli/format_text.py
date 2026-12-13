"""人类视图渲染（11 §3 / §7）。

只接收 core / CLI 已经算好的 ``data`` 对象，**不重算**任何数值或投影。
JSON 信封由 ``app.py`` 直接输出；这里只负责默认文本视图与 ``--format md|html``。

b-399：Markdown / HTML 的渲染实现移进 ``core.presentation.reagent_export``，
GUI（``/api/reagent/export``）与 CLI 共用同一份；本模块只负责加载术语表并转交。
"""

from __future__ import annotations

import json
from typing import Any

from core.presentation import GLOSSARY_CODES
from core.presentation.reagent_export import (
    glossary_entries,
    render_plan_html as _render_plan_html,
    render_plan_md as _render_plan_md,
)

from adapters.resource_paths import resource_path
from adapters.solution_view import display_unit


def _scalar(value: Any) -> str:
    if isinstance(value, (list, dict)):
        return f"<{len(value)} 项>"
    return str(value)


#: 溶解度显示口径（与 GUI ``adapters/ui/web/solubility.mjs`` 四档一致，14 §5.1）。
LEGACY_UNIT_TEXT = "旧数据，单位未知"
NO_UNIT_TEXT = "原文未给单位"


def _plain_number(value: float) -> str:
    """``1000000.0`` → ``1000000``；与 JS 模板字符串的数字写法对齐。"""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def format_solubility(value: Any) -> str:
    """溶解度四档：空 / 历史纯数值 / 新形状无单位 / 新形状带单位。"""
    if value is None or value == "":
        return "—"
    if isinstance(value, dict):
        number = value.get("value")
        if isinstance(number, (int, float)) and not isinstance(number, bool):
            unit = value.get("unit")
            if unit:
                return f"{_plain_number(number)} {unit}"
            return f"{_plain_number(number)}（{NO_UNIT_TEXT}）"
        return "—"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f"{_plain_number(value)}（{LEGACY_UNIT_TEXT}）"
    return str(value)


def render_compound(data: dict[str, Any]) -> str:
    """``compound show`` 的人类视图：``properties`` 展开一层，溶解度带口径标注。

    ``--json`` 不走这里，原样保留 ``number`` / ``{value, unit}`` 的形状。
    """
    lines: list[str] = []
    for key, value in data.items():
        if key == "properties" and isinstance(value, dict):
            if not value:
                lines.append("properties: (空)")
                continue
            lines.append("properties:")
            for prop_key, prop_value in value.items():
                shown = (
                    format_solubility(prop_value)
                    if prop_key == "solubility"
                    else _scalar(prop_value)
                )
                lines.append(f"  {prop_key}: {shown}")
        else:
            lines.append(f"{key}: {_scalar(value)}")
    return "\n".join(lines)


def render_record_show(data: dict[str, Any]) -> str:
    """``record show`` 的文本输出：一条记录按表分段，标出表名与指标名（b-844）。"""
    record = data.get("record") or {}
    head = "  ".join(
        str(part)
        for part in (
            record.get("record_id"),
            record.get("experiment"),
            record.get("date"),
            record.get("summary"),
        )
        if part
    )
    lines = [head or "实验记录"]
    tables = data.get("tables") or []
    for table in tables:
        name = table.get("name") or "—"
        series = "、".join(str(item) for item in (table.get("series") or [])) or "—"
        lines.append(
            f"表{table.get('index')} · {name}（指标 {series}）"
            f"  {table.get('row_count')} 行"
        )
    lines.append(
        f"共 {data.get('row_count')} 行；预览 {len(data.get('preview') or [])} 行"
    )
    damaged = data.get("damaged") or []
    if damaged:
        lines.append(f"损坏：{'、'.join(str(item) for item in damaged)}")
    return "\n".join(lines)


def render_human(data: Any) -> str:
    """简短文本：字典逐键、列表逐条，嵌套容器只报数量。"""
    if isinstance(data, list):
        if not data:
            return "(空)"
        return "\n".join(_render_item(item) for item in data)
    if isinstance(data, dict):
        return "\n".join(f"{key}: {_scalar(value)}" for key, value in data.items())
    return str(data)


def _render_item(item: Any) -> str:
    if isinstance(item, dict):
        parts = [
            f"{key}={_scalar(value)}"
            for key, value in item.items()
            if not isinstance(value, (list, dict))
        ]
        return " ".join(parts) if parts else "(空)"
    return str(item)


def _num(value: float) -> str:
    return f"{value:g}"


def _qty(pair: dict | None) -> str:
    if not pair:
        return "—"
    return f"{_num(pair['value'])} {display_unit(pair['unit'])}"


def render_solution(data: dict[str, Any]) -> str:
    """溶液计算的人类视图：与 ``--json`` 同一个 data 对象，不重算。"""
    mode = data.get("mode")
    inp = data.get("input") or {}
    if mode == "prepare":
        conc = _num(inp.get("target_conc", 0))
        conc_unit = display_unit(inp.get("conc_unit", ""))
        volume = _num(inp.get("target_vol", 0))
        vol_unit = display_unit(inp.get("vol_unit", ""))
        lines = [f"母液配制：{conc} {conc_unit} × {volume} {vol_unit}"]
        if data.get("solute_mass"):
            lines.append(f"需要溶质：{_qty(data['solute_mass'])}")
        if data.get("solute_volume"):
            lines.append(f"需要溶质：{_qty(data['solute_volume'])}（液体）")
        purity = inp.get("purity_pct")
        if purity is not None and float(purity) < 100.0:
            lines.append(f"纯度：{_num(float(purity))}%（用量已按纯度折算）")
        if data.get("cosolvent_volume"):
            name = inp.get("cosolvent_name") or "助溶剂"
            lines.append(f"{name}（助溶剂）：{_qty(data['cosolvent_volume'])}")
        solvent_name = inp.get("solvent_name")
        solvent_label = f"溶剂（{solvent_name}）" if solvent_name else "溶剂"
        lines.append(f"{solvent_label}：{_qty(data.get('solvent_volume'))}，定容至 {volume} {vol_unit}")
        return "\n".join(lines)
    if mode == "convert":
        from_unit = display_unit(data.get("from_unit", ""))
        to_unit = display_unit(data.get("to_unit", ""))
        value = _num(inp.get("value", 0))
        return f"{value} {from_unit} = {_num(data.get('value', 0))} {to_unit}"
    if mode == "dilute":
        if "cumulative_factor" in data and data.get("steps"):
            steps = data["steps"]
            lines = [f"连续稀释（{len(steps)} 步，每步定容至 {_qty(data.get('final_volume'))}）："]
            for step in steps:
                lines.append(
                    f"第 {step.get('index', '?')} 步（{step.get('ratio')}）："
                    f"取液 {_qty(step.get('stock_volume'))}，"
                    f"加稀释剂 {_qty(step.get('diluent_volume'))}，"
                    f"定容至 {_qty(step.get('final_volume'))}"
                )
            lines.append(f"累计稀释：{data.get('cumulative_factor')}")
            if data.get("final_concentration"):
                lines.append(f"最终浓度：{_qty(data['final_concentration'])}")
            purity = inp.get("purity_pct")
            if purity is not None and float(purity) < 100.0:
                lines.append(f"纯度：{_num(float(purity))}%（仅第一步取液量按纯度折算）")
            return "\n".join(lines)
        lines = [
            f"取母液：{_qty(data.get('stock_volume'))}",
            f"加稀释剂：{_qty(data.get('diluent_volume'))}",
            f"定容至：{_qty(data.get('final_volume'))}"
            f"（稀释倍数 {data.get('dilution_factor', '—')}）",
        ]
        purity = inp.get("purity_pct")
        if purity is not None and float(purity) < 100.0:
            lines.append(f"纯度：{_num(float(purity))}%（取液量已按纯度折算）")
        return "\n".join(lines)
    return render_human(data)


def _glossary() -> list[dict[str, Any]]:
    path = resource_path("adapters", "ui", "labels.json")
    try:
        entries = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [entry for entry in entries if isinstance(entry, dict)]


def render_plan_md(data: dict[str, Any]) -> str:
    """``reagent plan --format md``：委托 core 的共用渲染。"""
    return _render_plan_md(data, _glossary())


def render_plan_html(
    data: dict[str, Any], *, title: str | None = None, auto_print: bool = False
) -> str:
    """``reagent plan --format html``：委托 core 的共用渲染。"""
    return _render_plan_html(data, _glossary(), title=title, auto_print=auto_print)


__all__ = [
    "GLOSSARY_CODES",
    "LEGACY_UNIT_TEXT",
    "NO_UNIT_TEXT",
    "format_solubility",
    "render_compound",
    "glossary_entries",
    "render_human",
    "render_plan_md",
    "render_plan_html",
    "render_solution",
]
