"""板 → SVG 的唯一渲染实现（G-9 / ``05`` §6 / b-401）。

屏幕网格（``/api/board.svg``）与导出共用这一份拼串逻辑：一个输入板对象，
一条渲染路径，不写第二套绘制。纯 Python 拼 XML，无图形库、无 I/O。

输入可以是 ``BoardView``（有 ``rows()``）或 ``core.design.objects.Plate``；后者会被
包成 ``PlateBoard`` 视图。每个孔带 ``data-well`` / ``data-group`` / ``data-row`` /
``data-col``，供前端点选与框选回调；行头 / 列头带 ``data-row-head`` / ``data-col-head``
供「点表头选整行整列」。

b-401：孔内显示**完整标签**（``BC-A-GAPDH-2-1``），标签过长时优先按 “-” 断点
折成两行，仍放不下才缩字号（最小 4px）；**不再截断可见文字**。完整标签始终写进
``<title>`` 与 ``aria-label``。板下方加图例：组色块 + 前缀 + 完整标签范围、
逐位注释表（含系统固定的生物学 / 技术重复两位），占位段（``null`` / ``空``）标出并以
``—`` 显示。

尺寸参数走 ``SizeProfile``（b-401 第二轮）：屏幕模式固定 40px 孔宽；导出模式按
本板最长完整标签自动放大孔宽（矢量不失真），整体按比例缩放到纸面可打印区。
屏幕与导出仍共用这一份渲染函数（G-9），只是传入不同的 profile。

b-402：导出模式的纸面可调 —— ``paper``（A5/A4/A3/A2/A1/Letter）、``orientation``
（竖版 / 横版）、``font_pt``（孔内目标物理字号，3–24 pt）。孔径由「最长完整标签在
目标字号下的宽度」推出，整板（含图例）按比例缩放到纸面可用区（四周 10mm 页边距）；
装不下时自动缩小，并把**实际字号**写进 ``<svg data-font-actual>`` 等属性，供界面读数。
不传 ``paper`` / ``font_pt`` 时沿用 b-401 的「A4 打印区 + 自动字号」行为。
"""

from __future__ import annotations

from dataclasses import dataclass
from html import escape
from typing import Any, Optional

from core.calculators.plate.model import PlateBoard
from core.design.objects import (
    AUTO_SEGMENT_NAMES,
    display_label,
    full_label,
    is_placeholder_segment,
    split_segments,
)

ROWS = "ABCDEFGH"
CELL = 40
PAD = 30
GAP = 4
#: 图例区参考宽度（A4 竖版可打印）；板比它宽时以板宽为准
LEGEND_WIDTH = 620
LEGEND_LINE = 16
#: A4 竖版可打印区（mm，四周留 10mm 边距）
A4_PRINT_WIDTH_MM = 190.0
A4_PRINT_HEIGHT_MM = 267.0
#: 无衬线字体平均字宽（em）
CHAR_EM = 0.58

#: 纸面尺寸（mm，竖版宽 × 高）；导出参数 ``paper`` 的合法取值。
PAPER_SIZES_MM: dict[str, tuple[float, float]] = {
    "A5": (148.0, 210.0),
    "A4": (210.0, 297.0),
    "A3": (297.0, 420.0),
    "A2": (420.0, 594.0),
    "A1": (594.0, 841.0),
    "Letter": (215.9, 279.4),
}
#: 页边距（mm，四周），可打印区 = 纸面尺寸 − 2 × 页边距。
PAGE_MARGIN_MM = 10.0
#: 导出孔内字号范围（pt）与默认值（9 pt ≈ b-401 的 12px）。
FONT_PT_MIN = 3.0
FONT_PT_MAX = 24.0
DEFAULT_EXPORT_FONT_PT = 9.0
#: CSS px → mm（96 dpi）。
MM_PER_PX = 25.4 / 96.0


def resolve_paper(paper: Optional[str], orientation: Optional[str] = None) -> tuple[float, float]:
    """``paper`` + ``orientation`` → 纸面宽高（mm）。不认得时报中文错误并列出可选值。"""
    key = next(
        (name for name in PAPER_SIZES_MM if name.lower() == str(paper).strip().lower()),
        None,
    )
    if key is None:
        options = "、".join(PAPER_SIZES_MM)
        raise ValueError(f"不认识的纸张尺寸 {paper!r}；可选：{options}")
    width, height = PAPER_SIZES_MM[key]
    facing = (orientation or "portrait").strip().lower()
    if facing in ("portrait", "竖版", "竖"):
        return width, height
    if facing in ("landscape", "横版", "横"):
        return height, width
    raise ValueError(f"方向只能是「竖版」或「横版」，收到 {orientation!r}")


def resolve_font_pt(font_pt: Any) -> float:
    """目标字号 → pt；缺省 9 pt，越界报中文错误。"""
    if font_pt is None or str(font_pt).strip() == "":
        return DEFAULT_EXPORT_FONT_PT
    try:
        value = float(font_pt)
    except (TypeError, ValueError):
        raise ValueError(f"目标字号必须是数字，收到 {font_pt!r}") from None
    if not FONT_PT_MIN <= value <= FONT_PT_MAX:
        raise ValueError(
            f"目标字号必须在 {FONT_PT_MIN:g}–{FONT_PT_MAX:g} pt 之间，收到 {value:g}"
        )
    return value


def _mm(value: float) -> str:
    """mm 数值 → 属性串；整数不带小数点（210 → ``210``）。"""
    text = f"{value:.2f}".rstrip("0").rstrip(".")
    return text or "0"


@dataclass(frozen=True)
class SizeProfile:
    """渲染尺寸策略。``cell=0`` 表示按本板最长完整标签自动放大孔宽。"""

    cell: float
    max_font: float
    min_font: float
    max_lines: int
    fit_a4: bool


#: 屏幕交互用（尺寸不变）与导出参考图用（孔宽自适应 + A4 缩放）
PROFILES = {
    "screen": SizeProfile(cell=CELL, max_font=13, min_font=4, max_lines=2, fit_a4=False),
    "export": SizeProfile(cell=0, max_font=12, min_font=4, max_lines=2, fit_a4=True),
}

#: 组未设颜色时的调色板（按组序取，与 09 I-5 一致）
_PALETTE = (
    "#4E79A7", "#E15759", "#59A14F", "#F28E2B", "#76B7B2",
    "#B07AA1", "#EDC948", "#FF9DA7", "#9C755F", "#BAB0AC",
)


def _as_board(plate):
    """``Plate`` → ``PlateBoard``；已经是 ``BoardView`` 就原样返回。"""
    if hasattr(plate, "rows") and hasattr(plate, "well"):
        return plate
    return PlateBoard(plate)


def _split_two_lines(text: str) -> Optional[list[str]]:
    """按 “-” 断点把标签折成两行，取最长行最短的切法。

    第一行保留断点处的 ``-``，两行直接拼接即还原完整标签（tspan 的 textContent
    仍等于完整标签）。
    """
    segments = text.split("-")
    if len(segments) < 2:
        return None
    best: Optional[tuple[tuple[int, int], list[str]]] = None
    for index in range(1, len(segments)):
        first = "-".join(segments[:index]) + "-"
        second = "-".join(segments[index:])
        score = (max(len(first), len(second)), abs(len(first) - len(second)))
        if best is None or score < best[0]:
            best = (score, [first, second])
    return best[1] if best else None


def _min_line_chars(text: str, max_lines: int) -> int:
    """该标签折行后最长行的字符数；用于反推孔宽。"""
    if max_lines >= 2:
        split = _split_two_lines(text)
        if split is not None:
            return max(len(line) for line in split)
    return len(text)


def _label_lines(
    text: str, max_width: float, profile: SizeProfile
) -> tuple[list[str], float]:
    """把完整标签排成 ≤ ``profile.max_lines`` 行；放不下才缩字号（≥ min_font）。

    **不截断可见文字**：最坏情况是字号压到 min_font 后仍略溢出孔宽。
    """
    if not text:
        return [], profile.max_font
    split = _split_two_lines(text) if profile.max_lines >= 2 else None
    lines = [text]
    if split is not None and max_width >= (
        max(len(line) for line in split) * profile.max_font * CHAR_EM
    ):
        lines = split
    longest = max(len(line) for line in lines)
    size = min(profile.max_font, max_width / max(longest, 1) / CHAR_EM)
    if size >= profile.min_font:
        # 字号缩小后单行也许就放得下，优先少折一行
        if len(lines) > 1 and max_width >= len(text) * size * CHAR_EM:
            return [text], size
        return lines, size
    return lines, profile.min_font


def _auto_cell(labels: list[str], profile: SizeProfile) -> int:
    """导出模式：按本板最长完整标签反推孔宽（至少保持屏幕孔宽）。"""
    padding = 8
    needed = CELL
    for label in labels:
        chars = _min_line_chars(label, profile.max_lines)
        needed = max(needed, chars * profile.max_font * CHAR_EM + padding)
    return int(needed) + 1


def _well_full_label(board: Any, well: str, group) -> Optional[str]:
    """孔 → 完整标签；与 ``core.calculators.plate.labels`` 同一派生口径。"""
    resolver = getattr(board, "full_label", None)
    if callable(resolver):
        value = resolver(well)
        if value:
            return value
    if group is None:
        return None
    alias = group.alias or group.name
    roles = (
        board.replicate_roles(well) if hasattr(board, "replicate_roles") else None
    )
    if roles is not None:
        return full_label(alias, roles[0], roles[1])
    index = board.replicate_index(well) if hasattr(board, "replicate_index") else None
    return f"{alias}-{index}" if index is not None else alias


def _group_label_range(board: Any, group) -> tuple[list[str], str]:
    """组的完整标签清单（按组内方向排序）与人读范围文案。"""
    members = board.members(group.id) if hasattr(board, "members") else list(group.members)
    labels = [
        label
        for label in (_well_full_label(board, well, group) for well in members)
        if label
    ]
    if not labels:
        return [], ""
    if labels[0] == labels[-1]:
        return labels, display_label(labels[0])
    return labels, f"{display_label(labels[0])} … {display_label(labels[-1])}"


def _segment_notes(board: Any, count: int) -> list[str]:
    resolver = getattr(board, "segment_notes", None)
    notes = list(resolver()) if callable(resolver) else []
    return (notes + [""] * count)[:count]


def _segment_count(board: Any) -> int:
    resolver = getattr(board, "segment_count", None)
    return int(resolver()) if callable(resolver) else 0


def _render_legend(
    board: Any,
    groups: list[Any],
    sub: list[str],
    start_y: float,
    width: int,
    legend_items: Optional[list[dict[str, Any]]] = None,
) -> float:
    """板下方图例：组色块 / 前缀 / 标签范围 + 逐位注释 + 占位段标记。

    ``legend_items`` 非 None 时用它替换「按组」的色块条目（qPCR 结果页按状态
    着色），逐位注释等其余内容照旧。
    """
    count = _segment_count(board)
    notes = _segment_notes(board, count)
    positions: list[tuple[int, str, bool]] = [
        (index + 1, notes[index], False) for index in range(count)
    ]
    positions.extend(
        (count + offset + 1, name, True)
        for offset, name in enumerate(AUTO_SEGMENT_NAMES)
    )

    placeholder_positions: list[int] = []
    for index in range(count):
        for group in groups:
            alias = getattr(group, "alias", None)
            if not alias:
                continue
            segments = split_segments(alias)
            if index < len(segments) and is_placeholder_segment(segments[index]):
                if index + 1 not in placeholder_positions:
                    placeholder_positions.append(index + 1)

    y = start_y
    sub.append('<g class="legend" role="note" aria-label="板图图例">')
    sub.append(
        f'<text x="{PAD}" y="{y:.1f}" font-size="13" font-weight="bold" fill="#333">图例</text>'
    )
    y += LEGEND_LINE + 2

    last_y = y
    if legend_items is not None:
        for item in legend_items:
            color = str(item.get("color") or "#b8c2cc")
            text = str(item.get("label") or item.get("text") or "")
            sub.append(
                f'<rect x="{PAD}" y="{y - 10:.1f}" width="10" height="10" rx="2" '
                f'fill="{escape(color)}" stroke="#ffffff" stroke-width="1"/>'
                f'<text x="{PAD + 16}" y="{y:.1f}" font-size="11" fill="#333">'
                f"{escape(text)}</text>"
            )
            last_y = y
            y += LEGEND_LINE
    else:
        for index, group in enumerate(groups):
            color = group.color or _PALETTE[index % len(_PALETTE)]
            labels, span = _group_label_range(board, group)
            prefix = display_label(group.alias or group.name)
            text = f"{prefix}（{len(labels)} 孔）"
            if span:
                text += f"：{span}"
            sub.append(
                f'<rect x="{PAD}" y="{y - 10:.1f}" width="10" height="10" rx="2" '
                f'fill="{color}" stroke="#ffffff" stroke-width="1"/>'
                f'<text x="{PAD + 16}" y="{y:.1f}" font-size="11" fill="#333">'
                f"{escape(text)}</text>"
            )
            last_y = y
            y += LEGEND_LINE

    y += 4
    sub.append(
        f'<text x="{PAD}" y="{y:.1f}" font-size="12" font-weight="bold" fill="#333">'
        f"逐位注释</text>"
    )
    last_y = y
    y += LEGEND_LINE
    for position, note, auto in positions:
        label = note.strip() if note.strip() else "未命名"
        suffix = "（自动）" if auto else ""
        line = f"第 {position} 位 · {label}{suffix}"
        sub.append(
            f'<text x="{PAD + 8}" y="{y:.1f}" font-size="11" fill="#444">'
            f"{escape(line)}</text>"
        )
        last_y = y
        y += LEGEND_LINE

    if placeholder_positions:
        listed = "、".join(f"第 {position} 位" for position in placeholder_positions)
        sub.append(
            f'<text x="{PAD + 8}" y="{y:.1f}" font-size="11" fill="#8a5a00">'
            f"占位段：{escape(listed)}（null / 空，显示为 —）</text>"
        )
        last_y = y
        y += LEGEND_LINE

    sub.append(
        f'<text x="{PAD + 8}" y="{y:.1f}" font-size="10" fill="#777">'
        f"孔内为完整标签（前缀-生物学重复-技术重复）；空位以 — 显示。</text>"
    )
    last_y = y
    sub.append("</g>")
    return last_y + 8


def render_plate_svg(
    plate,
    mode: str = "screen",
    paper: Optional[str] = None,
    orientation: Optional[str] = None,
    font_pt: Optional[Any] = None,
    well_fills: Optional[dict[str, str]] = None,
    well_labels: Optional[dict[str, str]] = None,
    legend_items: Optional[list[dict[str, Any]]] = None,
) -> str:
    """把一块板渲染成 SVG 字符串（屏幕与导出同源，尺寸策略由参数选）。

    ``mode="screen"``：孔宽固定 40px，供交互点选（尺寸与上一轮一致）。
    ``mode="export"``：孔宽按本板最长完整标签与目标字号自动放大；显式给 ``paper``
    时整图缩放进该纸面的可打印区（页边距 10mm），SVG 的宽高就是纸面宽高（mm）；
    不给 ``paper`` 时沿用 b-401 的 A4 打印区缩放。

    ``well_fills`` / ``well_labels`` / ``legend_items`` 是可选的**逐孔覆盖**（b-469）：
    默认全为 ``None`` 时输出与既有板编辑器 / 导出逐字一致（组色填充、完整标签、
    组图例）。传了映射时按孔换填充色与孔内文字，图例换成传入条目；aria-label /
    title 带上该孔的状态文字。
    """
    export_mode = mode == "export"
    profile = PROFILES.get(mode, PROFILES["screen"])
    target_pt = DEFAULT_EXPORT_FONT_PT
    page: Optional[tuple[float, float]] = None
    # 纸面参数只作用于导出；但显式传了不认得的纸张仍然报错，不静默忽略。
    if paper is not None:
        resolved = resolve_paper(paper, orientation)
        if export_mode:
            page = resolved
    if export_mode:
        target_pt = resolve_font_pt(font_pt)
        font_px = target_pt * 96.0 / 72.0
        profile = SizeProfile(
            cell=0,
            max_font=font_px,
            min_font=min(4.0, font_px),
            max_lines=2,
            fit_a4=page is None,
        )
    board = _as_board(plate)
    rows = board.rows()
    cols = board.cols()
    groups = board.groups()

    cell_px = float(profile.cell)
    if cell_px <= 0:
        all_labels = [
            display_label(label)
            for group in groups
            for label in (
                _well_full_label(board, well, group)
                for well in (
                    board.members(group.id) if hasattr(board, "members") else group.members
                )
            )
            if label
        ]
        cell_px = float(_auto_cell(all_labels, profile))

    board_width = PAD + cols * cell_px + GAP
    board_height = PAD + rows * cell_px + GAP

    by_id = {group.id: group for group in groups}
    index = {group.id: i for i, group in enumerate(groups)}

    has_legend = bool(groups) or _segment_count(board) > 0 or bool(legend_items)
    width = max(board_width, LEGEND_WIDTH) if has_legend else board_width
    height = board_height + (140 if has_legend else 0)

    parts: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:.0f}" height="{height:.0f}" '
        f'viewBox="0 0 {width:.0f} {height:.0f}" class="plate-svg" role="grid" tabindex="0" '
        f'aria-label="96 孔板网格，方向键移动，Shift 加方向键扩选">',
        f'<rect class="grid-bg" x="0" y="0" width="{width:.0f}" height="{height:.0f}" fill="#ffffff"/>',
    ]

    # 列号（1..12）与行号（A..H），点表头选整行 / 整列
    for col in range(cols):
        x = PAD + col * cell_px + cell_px / 2
        parts.append(
            f'<text class="col-head" data-col-head="{col}" role="columnheader" '
            f'tabindex="-1" x="{x:.1f}" y="18" text-anchor="middle" font-size="12" '
            f'fill="#555"><title>第 {col + 1} 列</title>{col + 1}</text>'
        )
    for row in range(rows):
        y = PAD + row * cell_px + cell_px / 2 + 4
        parts.append(
            f'<text class="row-head" data-row-head="{row}" role="rowheader" '
            f'tabindex="-1" x="12" y="{y:.1f}" text-anchor="middle" font-size="12" '
            f'fill="#555"><title>第 {ROWS[row]} 行</title>{ROWS[row]}</text>'
        )

    for row in range(rows):
        for col in range(cols):
            well = f"{ROWS[row]}{col + 1}"
            cell = board.well(row, col)
            x = PAD + col * cell_px
            y = PAD + row * cell_px
            group = by_id.get(cell.group_id) if cell is not None else None
            label_lines: list[str] = []
            label_size = profile.max_font
            if group is None:
                fill = "#f4f4f4"
                stroke = "#cccccc"
                aria = f"{well}，空孔"
                title = f"{well} · 空孔"
            else:
                fill = group.color or _PALETTE[index[group.id] % len(_PALETTE)]
                stroke = "#ffffff"
                kind = group.type or "样品"
                full = _well_full_label(board, well, group)
                roles = (
                    board.replicate_roles(well) if hasattr(board, "replicate_roles") else None
                )
                if full:
                    shown = display_label(full)
                    label_lines, label_size = _label_lines(
                        shown, cell_px - 6, profile
                    )
                    prefix = display_label(group.alias or group.name)
                    if roles is not None:
                        bio, tech = roles
                        aria = (
                            f"{well}，{kind}，组 {prefix}，完整标签 {full}，"
                            f"生物重复 {bio}，技术重复 {tech}"
                        )
                    else:
                        aria = f"{well}，{kind}，组 {prefix}，完整标签 {full}"
                    title = f"{well} · {full} · {kind}"
                else:
                    repeat = board.replicate_index(well)
                    order = f"，组内序号 {repeat}" if repeat is not None else ""
                    aria = f"{well}，{kind}，组 {group.name}{order}"
                    title = f"{well} · {group.name} · {kind}{order}"
                    fallback = str(repeat) if repeat is not None else (group.name or "")
                    if fallback:
                        label_lines, label_size = _label_lines(
                            fallback, cell_px - 6, profile
                        )
            gid = cell.group_id if cell is not None else ""
            if well_fills is not None and well_fills.get(well):
                fill = well_fills[well]
            if well_labels is not None and well_labels.get(well):
                shown_label = str(well_labels[well])
                label_lines, label_size = _label_lines(
                    shown_label, cell_px - 6, profile
                )
                aria = f"{aria}，状态 {shown_label}"
                title = f"{title} · {shown_label}"
            parts.append(
                f'<rect class="well" data-well="{well}" data-group="{escape(gid)}" '
                f'data-row="{row}" data-col="{col}" role="gridcell" tabindex="-1" '
                f'aria-label="{escape(aria)}" x="{x:.1f}" y="{y:.1f}" '
                f'width="{cell_px:.1f}" height="{cell_px:.1f}" rx="3" fill="{fill}" '
                f'stroke="{stroke}" stroke-width="1"><title>{escape(title)}</title></rect>'
            )
            if label_lines:
                step = label_size * 1.05
                first_y = (
                    y + cell_px / 2 - (len(label_lines) - 1) * step / 2 + label_size * 0.36
                )
                spans = "".join(
                    f'<tspan x="{x + cell_px / 2:.1f}" y="{first_y + i * step:.1f}">'
                    f"{escape(line)}</tspan>"
                    for i, line in enumerate(label_lines)
                )
                parts.append(
                    f'<text class="well-label" text-anchor="middle" '
                    f'font-size="{label_size:.1f}" fill="#ffffff" '
                    f'pointer-events="none" aria-hidden="true">{spans}</text>'
                )

    total_height = (
        _render_legend(
            board,
            groups,
            parts,
            board_height + 10,
            width,
            legend_items=legend_items,
        )
        if has_legend
        else board_height
    )
    if page is not None:
        # 显式纸面：SVG 宽高就是纸面宽高（mm），内容按比例缩放进可打印区并居中。
        page_w, page_h = page
        avail_w = page_w - 2 * PAGE_MARGIN_MM
        avail_h = page_h - 2 * PAGE_MARGIN_MM
        content_w_mm = width * MM_PER_PX
        content_h_mm = total_height * MM_PER_PX
        scale = min(1.0, avail_w / content_w_mm, avail_h / content_h_mm)
        actual_pt = target_pt * scale
        px_to_mm = MM_PER_PX * scale
        offset_x = (page_w - content_w_mm * scale) / 2
        offset_y = (page_h - content_h_mm * scale) / 2
        facing = "landscape" if page_w > page_h else "portrait"
        attrs = (
            f' data-paper="{escape(str(paper).strip())}" data-orientation="{facing}"'
            f' data-font-target="{target_pt:g}" data-font-actual="{actual_pt:.2f}"'
            f' data-content-width-mm="{_mm(content_w_mm * scale)}"'
            f' data-content-height-mm="{_mm(content_h_mm * scale)}"'
            f' data-page-width-mm="{_mm(page_w)}" data-page-height-mm="{_mm(page_h)}"'
            f' data-fit="{"page" if scale < 0.999 else "exact"}"'
        )
        parts[0] = (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{_mm(page_w)}mm" '
            f'height="{_mm(page_h)}mm" viewBox="0 0 {_mm(page_w)} {_mm(page_h)}" '
            f'class="plate-svg" role="grid" tabindex="0"{attrs} '
            f'aria-label="96 孔板网格，方向键移动，Shift 加方向键扩选">'
        )
        parts[1] = (
            f'<rect class="page-bg" x="0" y="0" width="{_mm(page_w)}" '
            f'height="{_mm(page_h)}" fill="#ffffff"/>'
        )
        parts.insert(
            2,
            f'<g class="plate-content" transform="translate({offset_x:.2f} '
            f'{offset_y:.2f}) scale({px_to_mm:.6f})">',
        )
        parts.append("</g>")
    else:
        # 高度按图例实际行数回填（A4 打印不裁切）。
        parts[0] = parts[0].replace(
            f'height="{height:.0f}"', f'height="{total_height:.0f}"', 1
        ).replace(
            f'viewBox="0 0 {width:.0f} {height:.0f}"',
            f'viewBox="0 0 {width:.0f} {total_height:.0f}"',
            1,
        )
        parts[1] = parts[1].replace(
            f'height="{height:.0f}"', f'height="{total_height:.0f}"', 1
        )
        if profile.fit_a4:
            # 矢量整体按比例缩放到 A4 可打印区：viewBox 保持原 px，宽高改成 mm。
            w_mm = width * 25.4 / 96.0
            h_mm = total_height * 25.4 / 96.0
            scale = min(1.0, A4_PRINT_WIDTH_MM / w_mm, A4_PRINT_HEIGHT_MM / h_mm)
            parts[0] = parts[0].replace(
                f'width="{width:.0f}"', f'width="{w_mm * scale:.1f}mm"', 1
            ).replace(
                f'height="{total_height:.0f}"', f'height="{h_mm * scale:.1f}mm"', 1
            )
    parts.append("</svg>")
    return "".join(parts)


__all__ = [
    "render_plate_svg",
    "resolve_paper",
    "resolve_font_pt",
    "PAPER_SIZES_MM",
    "PAGE_MARGIN_MM",
    "FONT_PT_MIN",
    "FONT_PT_MAX",
    "DEFAULT_EXPORT_FONT_PT",
    "CELL",
    "PAD",
    "PROFILES",
    "SizeProfile",
]
