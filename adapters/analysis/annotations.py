"""显著性标注：pairwise bracket（3 种经验近似样式）与 CLD 图上渲染（b-1149）。

Format Pairwise 控件字段来自 b-1124 已核对话框；3 种 bracket 的官方名称未核，
这里用经验近似名 ``full_bracket`` / ``capped_bracket`` / ``center_tick``（与
``graph_meta_schema.mjs`` 一致），几何与避让规则同样是经验近似。

标签文本由后端 ``p_format`` 按原始数值生成（与前端 ``p_format.mjs`` 同口径）：
星号模式用 ``p_stars``，数值模式用 ``format_p`` + 可选前缀。FDR 的 q 值星号规则
未核，按与 P 相同的经验近似处理（在文档/报告标明）。
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from .graph_meta import graph_meta_schema, resolve_annotation_configs
from .p_format import format_p, p_stars

_LINE_STYLES = {
    "solid": "-",
    "dashed": "--",
    "dotted": ":",
    "dashdot": "-.",
}


def is_structured_annotations(annotations: Any) -> bool:
    """区分新结构化标注 ``{pairwise/cld: {...}}`` 与旧 ``{组名: 字母}`` 映射。"""
    if not isinstance(annotations, Mapping):
        return False
    for key in ("pairwise", "cld"):
        if key in annotations:
            value = annotations[key]
            if value is None or isinstance(value, Mapping):
                return True
    return False


def _pairwise_defaults() -> dict[str, Any]:
    return dict(graph_meta_schema()["pairwise"]["defaults"])


def _pair_value(pair: Mapping[str, Any]) -> float | None:
    for key in ("p_value", "q_value", "adjusted_p", "raw_p"):
        value = pair.get(key)
        if value is None:
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if number == number:
            return number
    return None


def _comparison_selected(
    pair: Mapping[str, Any], selected: Any
) -> bool:
    if selected in (None, "", "all", "All"):
        return True
    if not isinstance(selected, (list, tuple)):
        return True
    first, second = str(pair.get("group1")), str(pair.get("group2"))
    for item in selected:
        if isinstance(item, Mapping):
            g1, g2 = str(item.get("group1")), str(item.get("group2"))
        elif isinstance(item, (list, tuple)) and len(item) == 2:
            g1, g2 = str(item[0]), str(item[1])
        else:
            continue
        if {g1, g2} == {first, second}:
            return True
    return False


def prepare_pairwise(
    config: Mapping[str, Any], names: Sequence[str]
) -> list[dict[str, Any]]:
    """把 Format Pairwise 配置与 pairs 数据归一成待画标签清单。"""
    options = _pairwise_defaults()
    for key, value in config.items():
        if key in ("pairs", "p_style", "p_digits", "alpha", "selected"):
            continue
        options[key] = value
    display = str(options.get("display") or "stars").strip().lower()
    prefix = str(options.get("prefix") or "")
    threshold_mode = str(options.get("threshold_mode") or "all").strip().lower()
    try:
        threshold = float(options.get("threshold", 0.05))
    except (TypeError, ValueError):
        threshold = 0.05
    style = str(options.get("bracket_style") or "full_bracket").strip().lower()
    if style not in ("full_bracket", "capped_bracket", "center_tick"):
        style = "full_bracket"
    p_style = str(config.get("p_style") or "gp")
    selected = config.get("comparisons")
    known = set(str(name) for name in names)
    items: list[dict[str, Any]] = []
    for pair in config.get("pairs") or []:
        if not isinstance(pair, Mapping):
            continue
        first, second = str(pair.get("group1")), str(pair.get("group2"))
        if first not in known or second not in known or first == second:
            continue
        if not _comparison_selected(pair, selected):
            continue
        value = _pair_value(pair)
        if value is None:
            continue
        if threshold_mode == "le" and value > threshold:
            continue
        if display == "numeric":
            label = prefix + format_p(value, p_style)
        else:
            label = p_stars(value, p_style)
        items.append(
            {
                "group1": first,
                "group2": second,
                "label": label,
                "value": value,
                "significant": bool(pair.get("significant", value < 0.05)),
            }
        )
    return items


def _style_option(config: Mapping[str, Any], key: str, default: Any) -> Any:
    options = _pairwise_defaults()
    options.update({k: v for k, v in config.items() if k not in ("pairs",)})
    value = options.get(key, default)
    return default if value is None else value


def draw_pairwise_brackets(
    axes: Any,
    positions: Mapping[str, float],
    tops: Mapping[str, float],
    config: Mapping[str, Any],
) -> int:
    """在坐标轴上画 pairwise bracket 与标签；返回画出的条数。"""
    names = list(positions)
    items = prepare_pairwise(config, names)
    if not items:
        return 0
    style = str(_style_option(config, "bracket_style", "full_bracket")).lower()
    thickness = float(_style_option(config, "thickness", 1.0))
    color = str(_style_option(config, "color", "#222222"))
    line_style = _LINE_STYLES.get(
        str(_style_option(config, "style", "solid")).lower(), "-"
    )
    label_direction = str(
        _style_option(config, "label_direction", "auto")
    ).lower()
    display = str(config.get("display") or "stars").strip().lower()
    if display == "numeric":
        font_size = float(_style_option(config, "label_font_size", 10))
    else:
        font_size = float(_style_option(config, "asterisk_size", 10))
    try:
        distance_cm = float(_style_option(config, "distance_cm", 0.15))
    except (TypeError, ValueError):
        distance_cm = 0.15
    rotation = 0.0
    if label_direction == "vertical_up":
        rotation = 90.0
    elif label_direction == "vertical_down":
        rotation = -90.0

    top_values = [float(value) for value in tops.values() if value is not None]
    base_top = max(top_values) if top_values else 1.0
    low_values = [float(value) for value in tops.values() if value is not None]
    span = (max(low_values) - min(low_values)) if len(low_values) > 1 else 0.0
    if span <= 0:
        span = abs(base_top) if base_top else 1.0
    step = max(span * 0.10, abs(base_top) * 0.06, 1e-6)
    cap = step * 0.20
    offset_points = max(2.0, distance_cm * 28.3465)

    index_of = {name: idx for idx, name in enumerate(names)}
    ordered = sorted(
        items,
        key=lambda item: (
            abs(index_of.get(item["group1"], 0) - index_of.get(item["group2"], 0)),
            index_of.get(item["group1"], 0),
            index_of.get(item["group2"], 0),
        ),
    )
    # 给括号/标签留出上方空间，避免多条比较被画布裁掉。
    needed_top = base_top + step * (len(ordered) + 0.8)
    current_low, current_high = axes.get_ylim()
    if needed_top > current_high:
        axes.set_ylim(current_low, needed_top)
    drawn = 0
    for level, item in enumerate(ordered):
        first, second = item["group1"], item["group2"]
        if first not in positions or second not in positions:
            continue
        x1, x2 = float(positions[first]), float(positions[second])
        t1, t2 = float(tops.get(first, base_top)), float(tops.get(second, base_top))
        if x1 > x2:
            x1, x2, t1, t2 = x2, x1, t2, t1
        y = base_top + step * (level + 1)
        if style == "full_bracket":
            xs = [x1, x1, x2, x2]
            ys = [t1, y, y, t2]
        elif style == "capped_bracket":
            xs = [x1, x1, x2, x2]
            ys = [y - cap, y, y, y - cap]
        else:  # center_tick
            xs = [x1, x2]
            ys = [y, y]
        axes.plot(
            xs,
            ys,
            color=color,
            linewidth=thickness,
            linestyle=line_style,
            solid_capstyle="round",
            clip_on=False,
            zorder=6,
        )
        if style == "center_tick":
            mid = (x1 + x2) / 2.0
            axes.plot(
                [mid, mid],
                [y - cap, y + cap],
                color=color,
                linewidth=thickness,
                linestyle=line_style,
                clip_on=False,
                zorder=6,
            )
        mid = (x1 + x2) / 2.0
        axes.annotate(
            item["label"],
            xy=(mid, y),
            xytext=(0, offset_points),
            textcoords="offset points",
            ha="center",
            va="bottom",
            rotation=rotation,
            fontsize=font_size,
            color=color,
            zorder=7,
            clip_on=False,
        )
        drawn += 1
    return drawn


def _letters_chars(letters: Mapping[str, Any], name: str, identifier: str) -> list[str]:
    raw = str(letters.get(name, "") or "")
    chars = [ch for ch in raw if ch.strip()]
    out: list[str] = []
    for ch in chars:
        if identifier == "upper":
            out.append(ch.upper())
        elif identifier == "lower":
            out.append(ch.lower())
        elif identifier == "numbers":
            if ch.isalpha():
                out.append(str(ord(ch.lower()) - 96))
            elif ch.isdigit():
                out.append(ch)
        else:
            out.append(ch)
    return out


def convert_letters(
    letters: Mapping[str, Any], identifier: str = "upper"
) -> dict[str, str]:
    """按 Format CLD 的 label identifier 转换字母标识（upper/lower/numbers）。"""
    resolved = str(identifier or "upper").strip().lower()
    return {
        str(name): "".join(_letters_chars(letters, str(name), resolved))
        for name in letters
    }


def draw_cld_labels(
    axes: Any,
    positions: Mapping[str, float],
    tops: Mapping[str, float],
    config: Mapping[str, Any],
) -> int:
    """按 Format CLD 选项在柱顶 / 图外画字母标注；返回画出的组数。"""
    letters = config.get("letters")
    if not isinstance(letters, Mapping) or not letters:
        return 0
    names = list(positions)
    identifier = str(config.get("identifier") or "upper").strip().lower()
    location = str(config.get("location") or "above").strip().lower()
    direction = str(config.get("direction") or "horizontal").strip().lower()
    if location == "outside":
        # 官方已核约束：字母放图外时 Label direction 只能 Stacked。
        direction = "stacked"
    auto_size = config.get("auto_size", True)
    if not isinstance(auto_size, bool):
        auto_size = bool(auto_size)
    if config.get("font_size") is not None:
        try:
            font_size = float(config["font_size"])
        except (TypeError, ValueError):
            font_size = 9.0
    elif auto_size:
        font_size = max(6.0, min(10.0, 10.0 - 0.5 * max(0, len(names) - 4)))
    else:
        font_size = 10.0
    color = str(config.get("color") or "#222222")
    top_values = [float(value) for value in tops.values() if value is not None]
    base_top = max(top_values) if top_values else 1.0
    offset = max(abs(base_top) * 0.02, 0.02)
    rotation = 0.0
    if direction == "vertical_up":
        rotation = 90.0
    elif direction == "vertical_down":
        rotation = -90.0
    drawn = 0
    for name in names:
        if name not in positions:
            continue
        chars = _letters_chars(letters, name, identifier)
        if not chars:
            continue
        if direction == "stacked":
            text = "\n".join(chars)
            rotation = 0.0
        else:
            text = "".join(chars)
        x = float(positions[name])
        if location == "outside":
            axes.text(
                x,
                -0.08,
                text,
                transform=axes.get_xaxis_transform(),
                ha="center",
                va="top",
                rotation=0.0,
                fontsize=font_size,
                color=color,
                zorder=7,
                clip_on=False,
            )
        else:
            y = float(tops.get(name, base_top)) + offset
            axes.text(
                x,
                y,
                text,
                ha="center",
                va="bottom",
                rotation=rotation,
                fontsize=font_size,
                color=color,
                zorder=7,
                clip_on=False,
            )
        drawn += 1
    return drawn


def build_annotations_for_figure(
    params: Mapping[str, Any] | None,
    data: Mapping[str, Any] | None,
    groups: Sequence[str],
    figure_name: str = "method",
) -> tuple[dict[str, Any] | None, list[str]]:
    """由 params / graph_specs.annotations 构造 renderer 用的结构化 annotations。

    没有任何 Format Pairwise / Format CLD 配置时返回 ``(None, [])``（调用方走旧路径）。
    缺数据（无 pairs / 无 letters）时返回降级 warning，不造数。
    """
    pairwise_cfg, cld_cfg, order = resolve_annotation_configs(params, figure_name)
    warnings: list[str] = []
    if pairwise_cfg is None and cld_cfg is None:
        return None, warnings
    result_data = data if isinstance(data, Mapping) else {}
    annotations: dict[str, Any] = {}
    if pairwise_cfg is not None:
        pairs = result_data.get("pairs")
        if not pairs:
            warnings.append("Format Pairwise：当前结果没有两两比较数据，图上不画括号")
        else:
            cfg = dict(pairwise_cfg)
            cfg["pairs"] = list(pairs)
            cfg["p_style"] = str((params or {}).get("p_style") or "gp")
            cfg["alpha"] = (params or {}).get("alpha", 0.05)
            annotations["pairwise"] = cfg
    if cld_cfg is not None:
        letters = result_data.get("letters")
        if not letters:
            warnings.append(
                "Format CLD：当前结果没有显著性字母（仅 all-pairs 假设检验路线生成 CLD），图上不画字母"
            )
        else:
            cfg = dict(cld_cfg)
            cfg["letters"] = dict(letters)
            if order:
                cfg["order"] = order
            annotations["cld"] = cfg
    if not annotations:
        return None, warnings
    return annotations, warnings


__all__ = [
    "is_structured_annotations",
    "prepare_pairwise",
    "draw_pairwise_brackets",
    "convert_letters",
    "draw_cld_labels",
    "build_annotations_for_figure",
]
