"""试剂计划的导出渲染（b-399）：GUI 与 CLI 同源。

输入一律是 ``build_reagent_plan`` 产出的同一份结构（``core.presentation.reagent_plan``），
``glossary`` 由调用方注入（术语定义在界面标签表里，core 不读文件）。因此
``/api/reagent/export`` 与 ``toxlib reagent plan --format md|html`` 输出的是同一份内容。

两种格式：

- ``render_plan_md``：Markdown（原有 ``--format md`` 的等价实现，CLI 仍从
  ``adapters.cli.format_text`` 导入薄包装）；
- ``render_plan_html``：独立 HTML，自带 A4 打印样式（``@media print`` 去工具栏、
  表格行不跨页断行、标题不孤行），可直接在浏览器里打印 / 另存为 PDF。
"""

from __future__ import annotations

import html as _html
from typing import Any

from core.design.assay_registry import (
    ensure_builtin_assays,
    get_assay,
    registered_assays,
)
from core.presentation.reagent_plan import GLOSSARY_CODES


# --------------------------------------------------------------------------- #
# 小工具（两种格式共用）
# --------------------------------------------------------------------------- #
def glossary_entries(
    glossary: list[dict[str, Any]] | None, codes: tuple[str, ...] = GLOSSARY_CODES
) -> list[dict[str, Any]]:
    """按 ``GLOSSARY_CODES`` 顺序取术语条目；缺条目跳过，不补空行。"""
    by_code = {
        str(entry.get("code")): entry
        for entry in (glossary or [])
        if isinstance(entry, dict)
    }
    return [by_code[code] for code in codes if code in by_code]


def _num(value: Any) -> str:
    if value is None or value == "":
        return "—"
    number = float(value)
    return str(int(number)) if number.is_integer() else f"{number:.1f}"


def _ul(value: Any) -> str:
    return "—" if value is None or value == "" else f"{_num(value)} μL"


def _per_value(entry: dict[str, Any]) -> str:
    measure = entry.get("measure")
    if measure == "fixed":
        return "固定量"
    if measure == "manual":
        return "按说明书"
    if measure == "per_tube":
        return f"{_num(entry.get('per_well_ul'))} μL/管"
    return _ul(entry.get("per_well_ul"))


def _context_line(plan: dict[str, Any]) -> str:
    return "处理数 {treat} × 生物学重复 {bio} = {units} 个实验单元 × 技术重复 {tech}".format(
        treat=plan.get("treatnum"),
        bio=plan.get("bio_repeats"),
        units=plan.get("units"),
        tech=plan.get("tche"),
    )


def _detection_roles(det: dict[str, Any]) -> tuple[list, list, list]:
    reagents = det.get("reagents") or []
    take = [entry for entry in reagents if entry.get("role") == "standalone"]
    prepare = [entry for entry in reagents if entry.get("role") == "working"]
    components = [entry for entry in reagents if entry.get("role") == "component"]
    return take, prepare, components


def _role_lines(det: dict[str, Any]) -> list[str]:
    """b-406：孔位角色分解的一行说明（GUI / CLI 共用）。"""
    roles = det.get("well_roles") or {}
    if not roles:
        return []
    treatment = roles.get("treatment_wells")
    control = roles.get("design_control_wells")
    if roles.get("design_included"):
        treatment_text = f"处理孔 {treatment}（含实验设计空白对照组 {control}）"
    else:
        treatment_text = f"处理孔 {treatment}（未按实验设计细分）"
    line = (
        f"孔位角色：标准孔 {roles.get('standard_wells')} · "
        f"背景空白孔 {roles.get('background_blank_wells')} · "
        f"{treatment_text} · 损耗孔 {roles.get('loss_wells')} · "
        f"合计 {roles.get('total_wells')} 孔。"
    )
    basis = det.get("well_roles_basis") or {}
    if basis.get("source") or basis.get("note"):
        line += f" 依据：{basis.get('source', '')}（{basis.get('note', '')}）。"
    return [line]


def _hint_lines(det: dict[str, Any]) -> list[str]:
    return [f"提示：{item.get('text', '')}" for item in det.get("hints") or []]


def _lysate_values(plan: dict[str, Any]) -> dict[str, Any]:
    lysate = plan.get("lysate") or {}
    return {
        "per_unit": plan.get("lysate_per_unit_ul", lysate.get("per_unit_ul")),
        "total": plan.get("lysate_total_ul", lysate.get("total_ul")),
        "units": lysate.get("units", plan.get("units")),
        "loss_per_unit": plan.get(
            "lysate_loss_per_unit_ul", lysate.get("loss_per_unit_ul")
        ),
        "loss_total": plan.get("lysate_loss_total_ul", lysate.get("loss_total_ul")),
        "sod_blank": plan.get("sod_blank_total_ul", lysate.get("sod_blank_total_ul")),
        "folds": plan.get("folds", lysate.get("folds")),
        "tubes": plan.get("tubes", lysate.get("tubes")),
        "buffer_total": plan.get(
            "lysis_buffer_total_ul", lysate.get("lysis_buffer_total_ul")
        ),
    }


def _pooled_once_assay_key() -> str:
    """描述符里声明「每管合并上清只测一次」的检测项（如蛋白浓度）；无则空串。"""
    ensure_builtin_assays()
    for key in registered_assays():
        if get_assay(key).pooled_measure_once:
            return key
    return ""


def _why_bca_lines(plan: dict[str, Any]) -> list[str]:
    lysate = plan.get("lysate") or {}
    key = _pooled_once_assay_key()
    entry = next(
        (item for item in lysate.get("breakdown") or [] if item.get("assay") == key),
        None,
    )
    per_unit = entry.get("per_unit_ul") if entry else "—"
    return [
        "当每单元上清需求超过 80 μL 时，会把同一单元的几管裂解上清合并成一管再分装；"
        f"蛋白浓度在这管合并液上只测一次。{key} 的技术复孔是复孔，不是重复提取，"
        f"所以 {key} 取样量不乘每管折叠。",
        f"本次每单元需求 {_ul(_lysate_values(plan)['per_unit'])} → 每管折叠 "
        f"{plan.get('folds')}；{key} 仍只取 {_ul(per_unit)}/单元。",
    ]


# --------------------------------------------------------------------------- #
# Markdown
# --------------------------------------------------------------------------- #
def render_plan_md(plan: dict[str, Any], glossary: list[dict[str, Any]] | None = None) -> str:
    """试剂计划的 Markdown 版：按检测分块，取用 / 配制分栏，上清双量纲。"""
    data = plan
    assays = "/".join(data.get("assay") or [])
    lines = [
        f"# 试剂方案：{assays}",
        _context_line(data),
        "",
    ]
    if data.get("blank_note"):
        lines += [data["blank_note"], ""]
    lines += [
        "## 总览",
        "| 检测 | 总孔数 | 每孔工作液 | 工作液总量 |",
        "|---|---:|---:|---:|",
    ]
    for item in data.get("detections") or []:
        summary = item.get("block_summary") or {}
        lines.append(
            "| {name} | {wells} | {per} | {total} |".format(
                name=item.get("assay"),
                wells=summary.get("total_wells", item.get("total_wells")),
                per=_ul(summary.get("per_well_ul")),
                total=_ul(summary.get("total_reagent_ul", item.get("total_reagent_ul"))),
            )
        )

    for item in data.get("detections") or []:
        meta = item.get("meta") or {}
        summary = item.get("block_summary") or {}
        lines += ["", f"## {item.get('assay')} {meta.get('title', '')}".strip()]
        if meta.get("purpose"):
            lines.append(meta["purpose"])
        lines.append(
            "本指标 {total} 孔（反应 {reaction} + 损耗 {loss}），每孔工作液 {per}，"
            "合计 {work}；其中标准/对照孔 {standard} 个。".format(
                total=summary.get("total_wells", item.get("total_wells")),
                reaction=summary.get("reaction_wells", item.get("reaction_wells")),
                loss=summary.get("loss_wells", item.get("loss_wells")),
                per=_ul(summary.get("per_well_ul")),
                work=_ul(summary.get("total_reagent_ul", item.get("total_reagent_ul"))),
                standard=summary.get("standard_wells"),
            )
        )
        lines += _role_lines(item)
        lines += _hint_lines(item)

        take, prepare, components = _detection_roles(item)
        lines += ["", "### 需要取用的试剂", "| 试剂 | 每孔用量 | 本实验总量 | 说明 |", "|---|---:|---:|---|"]
        if take:
            for entry in take:
                lines.append(
                    "| {name} | {per} | {total} | {note} |".format(
                        name=entry.get("name"),
                        per=_per_value(entry),
                        total=_ul(entry.get("total_ul")),
                        note=entry.get("prepare_note") or entry.get("recipe") or "",
                    )
                )
        else:
            lines.append("| — | — | — | 全部为配制试剂 |")

        lines += ["", "### 需要配制的试剂", "| 成品 | 配比 | 成品总量 | 怎么配 |", "|---|---|---:|---|"]
        for entry in prepare:
            lines.append(
                "| {name} | {recipe} | {total} | {note} |".format(
                    name=entry.get("name"),
                    recipe=entry.get("recipe") or "",
                    total=_ul(entry.get("total_ul")),
                    note=entry.get("prepare_note") or "",
                )
            )
        if components:
            lines.append(
                "组分折算（本实验总量）："
                + " · ".join(
                    f"{entry.get('name')} {_ul(entry.get('total_ul'))}"
                    for entry in components
                )
            )
        extra = item.get("extra_reagents") or []
        if extra:
            lines.append(
                "另需（按说明书补足）："
                + "；".join(f"{entry.get('name')}（{entry.get('recipe')}）" for entry in extra)
            )
        lines += [
            "",
            "<details><summary>三栏明细（μL）</summary>",
            "",
            "| 试剂 | 反应孔所需 | 额外损耗 | 合计 |",
            "|---|---:|---:|---:|",
        ]
        for entry in item.get("reagents") or []:
            lines.append(
                "| {name} | {req} | {loss} | {total} |".format(
                    name=entry.get("name"),
                    req=_num(entry.get("required_ul")),
                    loss=_num(entry.get("loss_ul")),
                    total=_num(entry.get("total_ul")),
                )
            )
        lines += ["", "</details>"]

    values = _lysate_values(data)
    lysate = data.get("lysate") or {}
    lines += [
        "",
        "## 上清液需求",
        f"每实验单元 {_ul(values['per_unit'])} × {values['units']} 个实验单元 = "
        f"{_ul(values['total'])}（全实验）",
        "",
        "| 检测 | 每孔取样 | 每单元 | 全实验 |",
        "|---|---:|---:|---:|",
    ]
    for entry in lysate.get("breakdown") or []:
        note = f"（{entry['note']}）" if entry.get("note") else ""
        lines.append(
            "| {name}{note} | {well} | {unit} | {total} |".format(
                name=entry.get("assay"),
                note=note,
                well=_ul(entry.get("sample_ul_per_well")),
                unit=_ul(entry.get("per_unit_ul")),
                total=_ul(entry.get("total_ul")),
            )
        )
    lines += [
        "",
        "每管折叠：{per} ÷ 80 → {folds} 管/单元；共 {tubes} 管。".format(
            per=_ul(values["per_unit"]),
            folds=values["folds"],
            tubes=values["tubes"],
        ),
        f"裂解液总量：{_ul(values['buffer_total'])}（每管 100 μL）。",
    ]
    for entry in lysate.get("lysis_reagents") or []:
        lines.append(f"{entry.get('name')}：{_ul(entry.get('total_ul'))}")
    lines += [
        "额外损耗：孔损耗 {unit} /单元 × {units} = {total}；SOD 空白3 {sod}（全实验）。".format(
            unit=_ul(values["loss_per_unit"]),
            units=values["units"],
            total=_ul(values["loss_total"]),
            sod=_ul(values["sod_blank"]),
        ),
        "折叠按需求算、未含损耗；要按合计备料需另算折叠。",
        "",
        "<details><summary>名词解释</summary>",
        "",
    ]
    for entry in glossary_entries(glossary):
        lines.append(f"- **{entry.get('zh')}**：{entry.get('definition')}")
    lines += ["", "</details>"]

    lines += ["", "## 为什么蛋白浓度只测一次"] + _why_bca_lines(data)
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# HTML（自带 A4 打印样式）
# --------------------------------------------------------------------------- #
_HTML_STYLE = """
:root { --ink:#1f2328; --muted:#57606a; --line:#d0d7de; --bg:#fff; --band:#f6f8fa; }
* { box-sizing: border-box; }
body { margin:0; color:var(--ink); background:var(--band);
  font: 14px/1.55 "Microsoft YaHei", "PingFang SC", "Noto Sans SC", sans-serif; }
.sheet { max-width: 900px; margin: 16px auto; padding: 28px 32px; background:var(--bg);
  box-shadow: 0 1px 4px rgba(0,0,0,.12); }
h1 { font-size: 22px; margin: 0 0 6px; }
h2 { font-size: 17px; margin: 26px 0 8px; padding-bottom: 4px; border-bottom: 1px solid var(--line); }
h3 { font-size: 15px; margin: 18px 0 6px; }
h4 { font-size: 13px; margin: 12px 0 4px; color: var(--muted); }
p { margin: 6px 0; }
.meta { color: var(--muted); font-size: 12px; }
.caption { font-size: 13px; color: var(--muted); margin: 4px 0 14px; }
table { width: 100%; border-collapse: collapse; margin: 6px 0 10px; font-size: 13px; }
th, td { border: 1px solid var(--line); padding: 5px 7px; text-align: left; vertical-align: top; }
th { background: var(--band); font-weight: 600; }
td.num, th.num { text-align: right; white-space: nowrap; }
.hint { color: var(--muted); font-size: 12px; }
dl.meta-list { display: grid; grid-template-columns: max-content 1fr; gap: 4px 14px; margin: 8px 0; }
dl.meta-list dt { color: var(--muted); }
dl.meta-list dd { margin: 0; }
.toolbar { position: sticky; top: 0; z-index: 2; display: flex; gap: 8px; align-items: center;
  padding: 8px 0; background: var(--bg); border-bottom: 1px solid var(--line); }
.toolbar button { font: inherit; padding: 5px 14px; border: 1px solid var(--line);
  border-radius: 6px; background: var(--bg); cursor: pointer; }
.toolbar button.primary { background: #1f6feb; border-color: #1f6feb; color: #fff; }
.glossary dt { font-weight: 600; margin-top: 4px; }
.glossary dd { margin: 0 0 4px 0; color: var(--muted); }
@page { size: A4; margin: 14mm; }
@media print {
  body { background: #fff; }
  .sheet { max-width: none; margin: 0; padding: 0; box-shadow: none; }
  .no-print { display: none !important; }
  a { color: inherit; text-decoration: none; }
  table { page-break-inside: auto; }
  tr { page-break-inside: avoid; break-inside: avoid; }
  thead { display: table-header-group; }
  h1, h2, h3, h4 { page-break-after: avoid; break-after: avoid; }
  .section { page-break-inside: auto; }
}
"""


def _e(value: Any) -> str:
    return _html.escape("" if value is None else str(value))


def _table(headers: list[str], rows: list[list[str]], numeric: set[int] | None = None) -> str:
    numeric = numeric or set()
    head = "".join(
        f'<th class="{"num" if index in numeric else ""}">{_e(text)}</th>'
        for index, text in enumerate(headers)
    )
    body = []
    for row in rows:
        cells = "".join(
            f'<td class="{"num" if index in numeric else ""}">{cell}</td>'
            for index, cell in enumerate(row)
        )
        body.append(f"<tr>{cells}</tr>")
    return (
        f'<table><thead><tr>{head}</tr></thead><tbody>{"".join(body)}</tbody></table>'
    )


def render_plan_html(
    plan: dict[str, Any],
    glossary: list[dict[str, Any]] | None = None,
    *,
    title: str | None = None,
    subtitle: str | None = None,
    generated_at: str | None = None,
    auto_print: bool = False,
) -> str:
    """试剂计划的独立 HTML（带去实验台 / 浏览器打印成 PDF）。"""
    data = plan
    assays = "/".join(data.get("assay") or [])
    heading = title or f"试剂方案：{assays}"
    parts: list[str] = []
    parts.append(f"<h1>{_e(heading)}</h1>")
    if subtitle:
        parts.append(f'<p class="meta">{_e(subtitle)}</p>')
    parts.append(f'<p class="caption">{_e(_context_line(data))}</p>')
    if data.get("blank_note"):
        parts.append(f'<p class="hint">{_e(data["blank_note"])}</p>')

    toolbar = (
        '<div class="toolbar no-print">'
        '<button type="button" class="primary" onclick="window.print()">打印 / 另存为 PDF</button>'
        '<span class="hint">打印样式已按 A4 设置：去掉本栏、表格行不跨页断开。</span>'
        "</div>"
    )
    parts.insert(0, toolbar)

    # 总览
    overview_rows = []
    for item in data.get("detections") or []:
        summary = item.get("block_summary") or {}
        overview_rows.append(
            [
                _e(item.get("assay")),
                _e(_num(summary.get("total_wells", item.get("total_wells")))),
                _e(_ul(summary.get("per_well_ul"))),
                _e(_ul(summary.get("total_reagent_ul", item.get("total_reagent_ul")))),
            ]
        )
    parts.append("<h2>总览</h2>")
    parts.append(_table(["检测", "总孔数", "每孔工作液", "工作液总量"], overview_rows, {1, 2, 3}))

    # 各指标块
    for item in data.get("detections") or []:
        meta = item.get("meta") or {}
        summary = item.get("block_summary") or {}
        parts.append('<section class="section">')
        parts.append(
            f"<h2>{_e(item.get('assay'))} {_e(meta.get('title', ''))}</h2>"
        )
        if meta.get("purpose"):
            parts.append(f"<p>{_e(meta.get('purpose'))}</p>")
        parts.append(
            '<p class="caption">本指标 {total} 孔（反应 {reaction} + 损耗 {loss}），'
            "每孔工作液 {per}，合计 {work}；其中标准/对照孔 {standard} 个。</p>".format(
                total=_e(_num(summary.get("total_wells", item.get("total_wells")))),
                reaction=_e(_num(summary.get("reaction_wells", item.get("reaction_wells")))),
                loss=_e(_num(summary.get("loss_wells", item.get("loss_wells")))),
                per=_e(_ul(summary.get("per_well_ul"))),
                work=_e(_ul(summary.get("total_reagent_ul", item.get("total_reagent_ul")))),
                standard=_e(_num(summary.get("standard_wells"))),
            )
        )
        for line in _role_lines(item):
            parts.append(f'<p class="caption">{_e(line)}</p>')
        for line in _hint_lines(item):
            parts.append(f'<p class="hint">{_e(line)}</p>')

        take, prepare, components = _detection_roles(item)
        parts.append("<h3>需要取用的试剂</h3>")
        take_rows = [
            [
                _e(entry.get("name")),
                _e(_per_value(entry)),
                _e(_ul(entry.get("total_ul"))),
                _e(entry.get("prepare_note") or entry.get("recipe") or ""),
            ]
            for entry in take
        ] or [["—", "—", "—", "全部为配制试剂"]]
        parts.append(_table(["试剂", "每孔用量", "本实验总量", "说明"], take_rows, {1, 2}))

        parts.append("<h3>需要配制的试剂</h3>")
        prepare_rows = [
            [
                _e(entry.get("name")),
                _e(entry.get("recipe") or ""),
                _e(_ul(entry.get("total_ul"))),
                _e(entry.get("prepare_note") or ""),
            ]
            for entry in prepare
        ] or [["—", "—", "—", "本指标无需配制"]]
        parts.append(_table(["成品", "配比", "成品总量", "怎么配"], prepare_rows, {2}))

        if components:
            parts.append(
                '<p class="hint">组分折算（本实验总量）：'
                + _e(" · ".join(f"{x.get('name')} {_ul(x.get('total_ul'))}" for x in components))
                + "</p>"
            )
        extra = item.get("extra_reagents") or []
        if extra:
            parts.append(
                '<p class="hint">另需（按说明书补足）：'
                + _e("；".join(f"{x.get('name')}（{x.get('recipe')}）" for x in extra))
                + "</p>"
            )

        parts.append("<h4>三栏明细（μL）</h4>")
        detail_rows = [
            [
                _e(entry.get("name")),
                _e(_num(entry.get("required_ul"))),
                _e(_num(entry.get("loss_ul"))),
                _e(_num(entry.get("total_ul"))),
            ]
            for entry in item.get("reagents") or []
        ]
        parts.append(_table(["试剂", "反应孔所需", "额外损耗", "合计"], detail_rows, {1, 2, 3}))
        parts.append("</section>")

    # 上清液
    values = _lysate_values(data)
    lysate = data.get("lysate") or {}
    parts.append("<h2>上清液需求</h2>")
    parts.append(
        f"<p>每实验单元 <strong>{_e(_ul(values['per_unit']))}</strong> × "
        f"{_e(_num(values['units']))} 个实验单元 = "
        f"<strong>{_e(_ul(values['total']))}</strong>（全实验）</p>"
    )
    breakdown_rows = []
    for entry in lysate.get("breakdown") or []:
        name = _e(entry.get("assay"))
        if entry.get("note"):
            name += f' <span class="hint">（{_e(entry["note"])}）</span>'
        breakdown_rows.append(
            [
                name,
                _e(_ul(entry.get("sample_ul_per_well"))),
                _e(_ul(entry.get("per_unit_ul"))),
                _e(_ul(entry.get("total_ul"))),
            ]
        )
    parts.append(_table(["检测", "每孔取样", "每单元", "全实验"], breakdown_rows, {1, 2, 3}))
    parts.append('<dl class="meta-list">')
    parts.append(
        f"<dt>每管折叠</dt><dd>{_e(_num(values['folds']))} 管/单元"
        f"（{_e(_ul(values['per_unit']))} ÷ 80）</dd>"
    )
    parts.append(f"<dt>管数</dt><dd>{_e(_num(values['tubes']))} 管</dd>")
    parts.append(f"<dt>裂解液总量</dt><dd>{_e(_ul(values['buffer_total']))}</dd>")
    for entry in lysate.get("lysis_reagents") or []:
        parts.append(
            f"<dt>{_e(entry.get('name'))}</dt><dd>{_e(_ul(entry.get('total_ul')))}</dd>"
        )
    parts.append(
        "<dt>额外损耗</dt><dd>孔损耗 "
        f"{_e(_ul(values['loss_per_unit']))}/单元 × {_e(_num(values['units']))} = "
        f"{_e(_ul(values['loss_total']))}；SOD 空白3 {_e(_ul(values['sod_blank']))}（全实验）</dd>"
    )
    parts.append("</dl>")
    parts.append('<p class="hint">折叠按需求算、未含损耗；要按合计备料需另算折叠。</p>')

    # 名词解释
    parts.append("<h2>名词解释</h2>")
    parts.append('<dl class="meta-list glossary">')
    for entry in glossary_entries(glossary):
        parts.append(
            f"<dt>{_e(entry.get('zh'))}</dt><dd>{_e(entry.get('definition'))}</dd>"
        )
    parts.append("</dl>")

    # 为什么「只测一次」的检测项只测一次
    parts.append("<h2>为什么蛋白浓度只测一次</h2>")
    for paragraph in _why_bca_lines(data):
        parts.append(f"<p>{_e(paragraph)}</p>")

    if generated_at:
        parts.append(f'<p class="meta">导出于 {_e(generated_at)}</p>')

    script = (
        "<script>if(location.hash==='#print'){window.addEventListener('load',"
        "function(){window.print();});}</script>"
        if auto_print
        else ""
    )
    return (
        "<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{_e(heading)}</title><style>{_HTML_STYLE}</style></head>"
        f'<body><main class="sheet">{"".join(parts)}</main>{script}</body></html>'
    )


__all__ = ["glossary_entries", "render_plan_md", "render_plan_html"]
