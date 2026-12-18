"""箱线图渲染（插件自包含，b-882）。

写法与宿主 ``adapters/analysis/figure.py`` 一致：matplotlib Figure + Agg canvas
（不碰 pyplot 全局状态，可在线程里调用），``svg.fonttype='none'`` 保留可编辑文本，
savefig 到 StringIO 取 SVG 字符串。字体栈与配色在这里自带一份，不 import 宿主绘图模块。
"""

from __future__ import annotations

import io
import math
from typing import Any, Mapping, Sequence

import matplotlib
import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.ticker import FuncFormatter, MultipleLocator

#: 与宿主板图 / 柱状图同一套柔和配色。
_PALETTE = (
    "#4E79A7",
    "#E15759",
    "#59A14F",
    "#F28E2B",
    "#76B7B2",
    "#B07AA1",
    "#EDC948",
    "#9C755F",
)

#: 字体栈按平台依次回退：Windows（雅黑 / 黑体）→ macOS（苹方 / 冬青黑体）→
#: 通用 Noto → DejaVu 兜底。命中后中文不再是方框。
_RC = {
    "svg.fonttype": "none",
    "font.family": "sans-serif",
    "font.sans-serif": [
        "Microsoft YaHei",
        "SimHei",
        "PingFang SC",
        "Hiragino Sans GB",
        "Noto Sans CJK SC",
        "DejaVu Sans",
    ],
    "axes.unicode_minus": False,
}


def _as_pairs(
    data: Mapping[str, Sequence[float]] | Sequence[tuple[str, Sequence[float]]],
) -> list[tuple[str, list[float]]]:
    if isinstance(data, Mapping):
        return [(str(key), list(values)) for key, values in data.items()]
    return [(str(key), list(values)) for key, values in data]


# ── Format Graph / Format Axes 本地落点（b-1149，插件自包含） ───────────── #


def _normalize_format(format_spec: Any) -> dict[str, Any] | None:
    if format_spec is None:
        return None
    if not isinstance(format_spec, Mapping):
        return {"global": {}, "datasets": {}}
    if "global" in format_spec or "datasets" in format_spec:
        return {
            "global": dict(format_spec.get("global") or {}),
            "datasets": dict(format_spec.get("datasets") or {}),
        }
    return {"global": dict(format_spec), "datasets": {}}


def _dataset_format(
    normalized: Mapping[str, Any] | None, dataset: str | None = None
) -> dict[str, Any]:
    if not normalized:
        return {}
    merged = dict(normalized.get("global") or {})
    if dataset is not None:
        override = (normalized.get("datasets") or {}).get(str(dataset))
        if isinstance(override, Mapping):
            for key, value in override.items():
                if (
                    key in merged
                    and isinstance(merged[key], Mapping)
                    and isinstance(value, Mapping)
                ):
                    merged[key] = {**merged[key], **value}
                else:
                    merged[key] = value
    return merged


def _section(fmt: Mapping[str, Any] | None, key: str) -> dict[str, Any]:
    value = (fmt or {}).get(key) if isinstance(fmt, Mapping) else None
    return dict(value) if isinstance(value, Mapping) else {}


def _palette(fmt: Mapping[str, Any], default: Sequence[str]) -> list[str]:
    palette = fmt.get("palette") if isinstance(fmt, Mapping) else None
    if isinstance(palette, (list, tuple)) and palette and all(
        isinstance(item, str) and item for item in palette
    ):
        return list(palette)
    return list(default)


def _as_number(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _value_formatter(cfg: Mapping[str, Any]):
    if not any(
        key in cfg
        for key in ("number_format", "decimals", "prefix", "suffix", "thousands")
    ):
        return None
    number_format = cfg.get("number_format")
    decimals = cfg.get("decimals")
    prefix = str(cfg.get("prefix") or "")
    suffix = str(cfg.get("suffix") or "")
    thousands = bool(cfg.get("thousands"))
    digits = int(decimals) if isinstance(decimals, (int, float)) else None

    def _format(value, _pos=None):
        if value is None or not math.isfinite(float(value)):
            return ""
        number = float(value)
        if number_format == "scientific":
            text = f"{number:.{digits if digits is not None else 2}e}"
        elif number_format == "power_of_10":
            text = f"$10^{{{int(round(math.log10(number)))}}}$" if number > 0 else "0"
        elif number_format == "antilog":
            text = f"{number:g}"
        elif digits is not None:
            text = f"{number:,.{digits}f}" if thousands else f"{number:.{digits}f}"
        else:
            text = f"{number:,.6g}" if thousands else f"{number:.6g}"
        return prefix + text + suffix

    return FuncFormatter(_format)


_TICK_LENGTHS = {"short": 2.5, "normal": 3.5, "long": 5.0}


def _apply_axis(
    axes: Any,
    axis: str,
    cfg: Mapping[str, Any],
    *,
    categorical: bool = False,
) -> None:
    if not isinstance(cfg, Mapping) or not cfg:
        return
    is_x = axis == "x"
    if cfg.get("scale") in ("linear", "log"):
        (axes.set_xscale if is_x else axes.set_yscale)(str(cfg["scale"]))
    if not categorical and cfg.get("auto_range") is not True:
        low, high = cfg.get("min"), cfg.get("max")
        if low is not None or high is not None:
            current = axes.get_xlim() if is_x else axes.get_ylim()
            new_low = float(low) if low is not None else current[0]
            new_high = float(high) if high is not None else current[1]
            if new_low != new_high:
                (axes.set_xlim if is_x else axes.set_ylim)(new_low, new_high)
    if not categorical and cfg.get("major_interval") is not None:
        try:
            (axes.xaxis if is_x else axes.yaxis).set_major_locator(
                MultipleLocator(float(cfg["major_interval"]))
            )
        except (TypeError, ValueError):
            pass
    formatter = _value_formatter(cfg)
    if formatter is not None and not categorical:
        (axes.xaxis if is_x else axes.yaxis).set_major_formatter(formatter)
    tick_kwargs: dict[str, Any] = {}
    direction = cfg.get("tick_direction")
    if direction == "none":
        tick_kwargs["length"] = 0
    elif direction in ("out", "in", "inout"):
        tick_kwargs["direction"] = str(direction)
    if cfg.get("tick_length") in _TICK_LENGTHS:
        tick_kwargs["length"] = _TICK_LENGTHS[str(cfg["tick_length"])]
    if cfg.get("show_ticks") is False:
        tick_kwargs["bottom" if is_x else "left"] = False
        tick_kwargs["length"] = 0
    if tick_kwargs:
        axes.tick_params(axis=axis, which="both", **tick_kwargs)
    if is_x and categorical and cfg.get("label_angle") is not None:
        try:
            axes.tick_params(axis="x", labelrotation=float(cfg["label_angle"]))
        except (TypeError, ValueError):
            pass
    if isinstance(cfg.get("grid"), bool):
        if cfg["grid"]:
            axes.grid(axis=axis, color="#DDDDDD", linewidth=0.6, visible=True)
        else:
            axes.grid(axis=axis, visible=False)


def _apply_axes(
    axes: Any,
    axes_spec: Mapping[str, Any] | None,
    *,
    categorical_x: bool = False,
) -> None:
    if not isinstance(axes_spec, Mapping):
        return
    x_cfg = axes_spec.get("x") if isinstance(axes_spec.get("x"), Mapping) else {}
    y_left = axes_spec.get("y_left") if isinstance(axes_spec.get("y_left"), Mapping) else {}
    frame = axes_spec.get("frame") if isinstance(axes_spec.get("frame"), Mapping) else {}
    titles = axes_spec.get("titles") if isinstance(axes_spec.get("titles"), Mapping) else {}
    _apply_axis(axes, "x", x_cfg, categorical=categorical_x)
    _apply_axis(axes, "y_left", y_left, categorical=False)
    if frame:
        style = frame.get("frame_style")
        if style == "box":
            for name in ("top", "right"):
                axes.spines[name].set_visible(True)
        elif style in ("none", "axis"):
            for name in ("top", "right"):
                axes.spines[name].set_visible(False)
        hide = frame.get("hide_axes")
        if hide in ("hide_x", "hide_both"):
            axes.spines["bottom"].set_visible(False)
            axes.xaxis.set_visible(False)
        if hide in ("hide_y", "hide_both"):
            axes.spines["left"].set_visible(False)
            axes.yaxis.set_visible(False)
        if frame.get("axes_thickness") is not None:
            for spine in axes.spines.values():
                spine.set_linewidth(_as_number(frame["axes_thickness"], 1.0))
        if frame.get("axes_color"):
            for spine in axes.spines.values():
                spine.set_color(str(frame["axes_color"]))
        if frame.get("plot_area_color"):
            axes.set_facecolor(str(frame["plot_area_color"]))
        if frame.get("page_background"):
            axes.figure.patch.set_facecolor(str(frame["page_background"]))
        major_grid = frame.get("major_grid")
        if isinstance(major_grid, Mapping) and isinstance(major_grid.get("show"), bool):
            if major_grid["show"]:
                axes.grid(
                    True,
                    color=str(major_grid.get("color") or "#DDDDDD"),
                    linewidth=_as_number(major_grid.get("linewidth"), 0.6),
                )
            else:
                axes.grid(False)
    for axis_key, title_key in (("x", "x"), ("y_left", "y_left")):
        title = titles.get(title_key)
        axis_cfg = axes_spec.get(title_key)
        if not isinstance(title, Mapping) and isinstance(axis_cfg, Mapping):
            title = axis_cfg.get("title")
        if not isinstance(title, Mapping):
            continue
        if title.get("show") is False:
            if title_key == "x":
                axes.set_xlabel("")
            else:
                axes.set_ylabel("")
            continue
        kwargs = {}
        if title.get("fontsize") is not None:
            kwargs["fontsize"] = _as_number(title["fontsize"], 10.0)
        if title_key == "x":
            if title.get("text") is not None:
                axes.set_xlabel(str(title["text"]), **kwargs)
        else:
            if title.get("text") is not None:
                axes.set_ylabel(str(title["text"]), **kwargs)
    graph_title = titles.get("graph")
    if isinstance(graph_title, Mapping):
        if graph_title.get("show") is False:
            axes.set_title("")
        elif graph_title.get("text") is not None:
            kwargs = {}
            if graph_title.get("fontsize") is not None:
                kwargs["fontsize"] = _as_number(graph_title["fontsize"], 10.0)
            axes.set_title(str(graph_title["text"]), **kwargs)


_LINE_STYLES = {"solid": "-", "dashed": "--", "dotted": ":", "dashdot": "-."}


def _p_valid(value: Any) -> float | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number < 0 or number > 1:
        return None
    return number


def _format_p(value: Any, style: str = "gp") -> str:
    number = _p_valid(value)
    if number is None:
        return "—"
    resolved = str(style or "gp").strip().lower()
    if resolved == "apa":
        if number < 0.001:
            return "< .001"
        text = f"{number:.3f}"
        return text[1:] if text.startswith("0.") else text
    if resolved == "nejm":
        if number < 0.001:
            return "< .001"
        return f"{number:.3f}"
    if number < 0.0001:
        return "< .0001"
    return f"{number:.4f}"


def _p_stars(value: Any, style: str = "gp") -> str:
    number = _p_valid(value)
    if number is None:
        return ""
    can_four = str(style or "gp").strip().lower() == "gp"
    if number < 0.0001 and can_four:
        return "****"
    if number < 0.001:
        return "***"
    if number < 0.01:
        return "**"
    if number < 0.05:
        return "*"
    return "ns"


def _draw_structured_annotations(
    axes: Any,
    positions: Mapping[str, float],
    tops: Mapping[str, float],
    annotations: Any,
) -> None:
    """新结构化标注的最小实现（pairwise 3 样式 + CLD 柱顶字母；b-1149）。"""
    if not isinstance(annotations, Mapping):
        return
    names = list(positions)
    top_values = [float(value) for value in tops.values() if value is not None]
    base_top = max(top_values) if top_values else 1.0
    span = (max(top_values) - min(top_values)) if len(top_values) > 1 else 0.0
    if span <= 0:
        span = abs(base_top) or 1.0
    step = max(span * 0.10, abs(base_top) * 0.06, 1e-6)
    cld = annotations.get("cld")
    if isinstance(cld, Mapping):
        letters = cld.get("letters")
        if isinstance(letters, Mapping):
            identifier = str(cld.get("identifier") or "upper").lower()
            converted: dict[str, str] = {}
            for name, raw in letters.items():
                chars = []
                for ch in str(raw or ""):
                    if not ch.strip():
                        continue
                    if identifier == "lower":
                        chars.append(ch.lower())
                    elif identifier == "numbers":
                        chars.append(str(ord(ch.lower()) - 96) if ch.isalpha() else ch)
                    else:
                        chars.append(ch.upper())
                converted[str(name)] = "".join(chars)
            offset = max(abs(base_top) * 0.02, 0.02)
            direction = str(cld.get("direction") or "horizontal").lower()
            location = str(cld.get("location") or "above").lower()
            font_size = cld.get("font_size")
            font_size = (
                _as_number(font_size, 9.0)
                if font_size is not None
                else max(6.0, min(10.0, 10.0 - 0.5 * max(0, len(names) - 4)))
            )
            color = str(cld.get("color") or "#222222")
            for name in names:
                text = converted.get(name)
                if not text:
                    continue
                if location == "outside":
                    axes.text(
                        float(positions[name]),
                        -0.08,
                        "\n".join(text),
                        transform=axes.get_xaxis_transform(),
                        ha="center",
                        va="top",
                        fontsize=font_size,
                        color=color,
                        zorder=7,
                        clip_on=False,
                    )
                    continue
                if direction == "stacked":
                    axes.text(
                        float(positions[name]),
                        float(tops.get(name, base_top)) + offset,
                        "\n".join(text),
                        ha="center",
                        va="bottom",
                        fontsize=font_size,
                        color=color,
                        zorder=7,
                        clip_on=False,
                    )
                else:
                    rotation = 90.0 if direction == "vertical_up" else (-90.0 if direction == "vertical_down" else 0.0)
                    axes.text(
                        float(positions[name]),
                        float(tops.get(name, base_top)) + offset,
                        text,
                        ha="center",
                        va="bottom",
                        rotation=rotation,
                        fontsize=font_size,
                        color=color,
                        zorder=7,
                        clip_on=False,
                    )
    pairwise = annotations.get("pairwise")
    if not isinstance(pairwise, Mapping):
        return
    raw_pairs = pairwise.get("pairs") or []
    if not isinstance(raw_pairs, list):
        return
    style = str(pairwise.get("bracket_style") or "full_bracket").lower()
    thickness = _as_number(pairwise.get("thickness"), 1.0)
    color = str(pairwise.get("color") or "#222222")
    linestyle = _LINE_STYLES.get(str(pairwise.get("style") or "solid"), "-")
    display = str(pairwise.get("display") or "stars").lower()
    font_size = _as_number(
        pairwise.get("label_font_size" if display == "numeric" else "asterisk_size"),
        10.0,
    )
    offset_points = max(2.0, _as_number(pairwise.get("distance_cm"), 0.15) * 28.3465)
    p_style = str(pairwise.get("p_style") or "gp")
    index_of = {name: idx for idx, name in enumerate(names)}
    items = []
    for item in raw_pairs:
        if not isinstance(item, Mapping):
            continue
        first, second = str(item.get("group1")), str(item.get("group2"))
        if first not in positions or second not in positions:
            continue
        value = None
        for key in ("p_value", "q_value", "adjusted_p", "raw_p"):
            if item.get(key) is not None:
                try:
                    value = float(item[key])
                    break
                except (TypeError, ValueError):
                    continue
        if value is None:
            continue
        if pairwise.get("threshold_mode") == "le":
            try:
                if value > float(pairwise.get("threshold", 0.05)):
                    continue
            except (TypeError, ValueError):
                pass
        label = (
            str(pairwise.get("prefix") or "") + _format_p(value, p_style)
            if display == "numeric"
            else _p_stars(value, p_style)
        )
        items.append((first, second, label))
    items.sort(
        key=lambda row: (
            abs(index_of.get(row[0], 0) - index_of.get(row[1], 0)),
            index_of.get(row[0], 0),
        )
    )
    needed_top = base_top + step * (len(items) + 0.8)
    current_low, current_high = axes.get_ylim()
    if needed_top > current_high:
        axes.set_ylim(current_low, needed_top)
    cap = step * 0.20
    rotation = 0.0
    direction = str(pairwise.get("label_direction") or "auto").lower()
    if direction == "vertical_up":
        rotation = 90.0
    elif direction == "vertical_down":
        rotation = -90.0
    for level, (first, second, label) in enumerate(items):
        x1, x2 = float(positions[first]), float(positions[second])
        t1, t2 = float(tops.get(first, base_top)), float(tops.get(second, base_top))
        if x1 > x2:
            x1, x2, t1, t2 = x2, x1, t2, t1
        y = base_top + step * (level + 1)
        if style == "full_bracket":
            xs, ys = [x1, x1, x2, x2], [t1, y, y, t2]
        elif style == "capped_bracket":
            xs, ys = [x1, x1, x2, x2], [y - cap, y, y, y - cap]
        else:
            xs, ys = [x1, x2], [y, y]
        axes.plot(xs, ys, color=color, linewidth=thickness, linestyle=linestyle, clip_on=False, zorder=6)
        mid = (x1 + x2) / 2.0
        if style == "center_tick":
            axes.plot([mid, mid], [y - cap, y + cap], color=color, linewidth=thickness, linestyle=linestyle, clip_on=False, zorder=6)
        axes.annotate(
            label,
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


def render_boxplot(
    data: Mapping[str, Sequence[float]] | Sequence[tuple[str, Sequence[float]]],
    labels: Sequence[str] | None = None,
    *,
    title: str | None = None,
    ylabel: str | None = None,
    overlay_points: bool = False,
    show_outliers: bool = True,
    annotations: object = None,
    format: Mapping[str, object] | None = None,
    axes: Mapping[str, object] | None = None,
) -> str:
    """把 ``{组名: [观测值...]}`` 画成箱线图，返回 SVG 字符串。

    ``labels`` 是 x 轴显示名（可省略；长度与组数不一致时忽略、退回组名）。
    ``overlay_points`` 为真时在每组箱体上叠加原始观测点（固定抖动，结果可复现）。
    ``show_outliers`` 控制是否画须外的离群点。
    ``format`` / ``axes`` / ``annotations`` 为可选格式/轴/显著性覆盖（b-1149）；
    不传时输出与旧实现逐字节一致。
    """
    axes_override = axes
    fmt_norm = _normalize_format(format)
    base_fmt = _dataset_format(fmt_norm) if fmt_norm is not None else {}
    if fmt_norm is not None:
        if base_fmt.get("title") is not None:
            title = str(base_fmt["title"])
        if base_fmt.get("ylabel") is not None:
            ylabel = str(base_fmt["ylabel"])
        box_fmt = _section(base_fmt, "box")
        if "overlay" in box_fmt:
            overlay_points = bool(box_fmt["overlay"])
        if "show_outliers" in box_fmt:
            show_outliers = bool(box_fmt["show_outliers"])
    pairs = _as_pairs(data)
    if not pairs:
        raise ValueError("没有可画的组")
    names = [name for name, _ in pairs]
    display = list(labels) if labels is not None and len(labels) == len(pairs) else names
    values = [vals for _name, vals in pairs]
    if any(not vals for vals in values):
        raise ValueError("存在空组，无法画箱线图")

    width = max(3.4, 1.15 * len(pairs) + 1.8)
    with matplotlib.rc_context(_RC):
        figure = Figure(figsize=(width, 3.2), dpi=110)
        FigureCanvasAgg(figure)
        axes = figure.add_subplot(111)
        positions = list(range(1, len(pairs) + 1))
        if fmt_norm is None:
            colors = [_PALETTE[index % len(_PALETTE)] for index in range(len(pairs))]
            box_linewidth = 0.9
            box_alpha = 0.72
            outlier_size = 3
            overlay_color = "#333333"
            overlay_size = 11.0
            overlay_alpha = 0.55
            grid_color = "#DDDDDD"
            grid_width = 0.6
        else:
            base_palette = _palette(base_fmt, _PALETTE)
            colors = []
            for index, name in enumerate(names):
                ds = _dataset_format(fmt_norm, name)
                ds_palette = _palette(ds, base_palette)
                box_ds = _section(ds, "box")
                colors.append(str(box_ds.get("facecolor") or ds_palette[index % len(ds_palette)]))
            box_fmt = _section(base_fmt, "box")
            box_linewidth = _as_number(box_fmt.get("linewidth"), 0.9)
            box_alpha = _as_number(box_fmt.get("alpha"), 0.72)
            outlier_size = _as_number(box_fmt.get("outlier_size"), 3.0)
            symbol_fmt = _section(base_fmt, "symbol")
            overlay_color = str(symbol_fmt.get("color") or "#333333")
            overlay_size = _as_number(symbol_fmt.get("size"), 11.0) * 0.6
            overlay_alpha = _as_number(symbol_fmt.get("alpha"), 0.55)
            grid_cfg = _section(base_fmt, "grid")
            grid_color = str(grid_cfg.get("color") or "#DDDDDD")
            grid_width = _as_number(grid_cfg.get("linewidth"), 0.6)

        # 不传 vert / orientation：默认竖排，避开 matplotlib 3.11 对 vert 的弃用路径。
        boxes = axes.boxplot(
            values,
            positions=positions,
            widths=0.55,
            patch_artist=True,
            showfliers=show_outliers,
            boxprops={"edgecolor": "#3A3A3A", "linewidth": box_linewidth},
            medianprops={"color": "#222222", "linewidth": 1.2},
            whiskerprops={"color": "#555555", "linewidth": box_linewidth},
            capprops={"color": "#555555", "linewidth": box_linewidth},
            flierprops={
                "marker": "o",
                "markersize": outlier_size,
                "markerfacecolor": "#888888",
                "markeredgecolor": "#888888",
                "alpha": 0.7,
            },
        )
        for patch, color in zip(boxes["boxes"], colors):
            patch.set_facecolor(color)
            patch.set_alpha(box_alpha)

        if overlay_points:
            rng = np.random.default_rng(0)  # 固定种子：同一组数据出同一张图
            for position, vals in zip(positions, values):
                jitter = rng.uniform(-0.14, 0.14, len(vals))
                axes.scatter(
                    np.asarray([position], dtype=float) + jitter,
                    np.asarray(vals, dtype=float),
                    s=overlay_size,
                    color=overlay_color,
                    alpha=overlay_alpha,
                    linewidths=0,
                    zorder=3,
                )

        axes.set_xticks(positions)
        axes.set_xticklabels(
            display,
            rotation=0 if len(display) <= 4 else 30,
            ha="right" if len(display) > 4 else "center",
        )
        axes.set_ylabel(ylabel or "值")
        if title:
            axes.set_title(title, fontsize=10)

        finite = [
            float(value)
            for vals in values
            for value in vals
            if isinstance(value, (int, float)) and math.isfinite(float(value))
        ]
        if finite:
            low, high = min(finite), max(finite)
            pad = (high - low) * 0.08 or max(abs(high), 1.0) * 0.08
            axes.set_ylim(low - pad, high + pad)

        axes.spines["top"].set_visible(False)
        axes.spines["right"].set_visible(False)
        axes.grid(axis="y", color=grid_color, linewidth=grid_width)
        axes.set_axisbelow(True)
        if fmt_norm is not None:
            grid_cfg = _section(base_fmt, "grid")
            if grid_cfg.get("show_y") is False:
                axes.grid(axis="y", visible=False)
            if grid_cfg.get("show_x") is True:
                axes.grid(axis="x", color=grid_color, linewidth=grid_width)
            if _section(base_fmt, "legend").get("show") is False:
                legend = axes.get_legend()
                if legend is not None:
                    legend.remove()
        _draw_structured_annotations(
            axes,
            {name: positions[index] for index, name in enumerate(names)},
            {
                name: max(float(v) for v in values[index] if isinstance(v, (int, float)))
                if any(isinstance(v, (int, float)) for v in values[index])
                else 0.0
                for index, name in enumerate(names)
            },
            annotations,
        )
        if axes_override is not None:
            _apply_axes(axes, axes_override, categorical_x=True)
        buffer = io.StringIO()
        figure.savefig(buffer, format="svg", bbox_inches="tight")
    text = buffer.getvalue()
    index = text.find("<svg")
    return text[index:] if index >= 0 else text


def _line_stats(values: Sequence[float], error: str) -> tuple[float, float]:
    """``(mean, 误差半长)``；SD 用 ddof=1，SEM = SD/√n（分母 n），单样本记 0。"""
    array = np.asarray(list(values), dtype=float)
    n = int(array.size)
    mean = float(array.mean())
    sd = float(array.std(ddof=1)) if n > 1 else 0.0
    if error == "sem" and n > 0:
        return mean, float(sd / np.sqrt(n))
    if error == "sd":
        return mean, sd
    return mean, 0.0


def render_line_chart(
    lines: Mapping[str, Mapping[str, Sequence[float]]],
    x_values: Sequence[str],
    *,
    title: str | None = None,
    ylabel: str | None = None,
    error: str = "sd",
    overlay_points: bool = False,
    annotations: object = None,
    format: Mapping[str, object] | None = None,
    axes: Mapping[str, object] | None = None,
) -> str:
    """把 ``{线名: {x 标签: [观测值...]}}`` 画成折线图，返回 SVG 字符串。

    ``x_values`` 决定 X 轴顺序；没有数据的 X 值跳过。``error`` 为 ``sd`` / ``sem`` /
    ``none``，误差线半长口径同 :func:`_line_stats`。``overlay_points`` 为真时在均值点
    周围叠加原始观测点（固定种子抖动，结果可复现）。``format`` / ``axes`` /
    ``annotations`` 为可选覆盖（b-1149）；不传时输出与旧实现逐字节一致。
    """
    axes_override = axes
    fmt_norm = _normalize_format(format)
    base_fmt = _dataset_format(fmt_norm) if fmt_norm is not None else {}
    if fmt_norm is not None:
        if base_fmt.get("title") is not None:
            title = str(base_fmt["title"])
        if base_fmt.get("ylabel") is not None:
            ylabel = str(base_fmt["ylabel"])
        error_fmt = _section(base_fmt, "error_bar")
        error_type = str(error_fmt.get("type") or "").strip().lower()
        if error_type in ("sd", "sem", "none"):
            error = error_type
        symbol_fmt = _section(base_fmt, "symbol")
        if "overlay" in symbol_fmt:
            overlay_points = bool(symbol_fmt["overlay"])
    if not lines:
        raise ValueError("没有可画的线")
    xs_present = [x for x in x_values if any(x in points for points in lines.values())]
    if not xs_present:
        raise ValueError("没有可画的 X 值")
    positions = list(range(len(xs_present)))

    width = max(4.0, 0.9 * len(xs_present) + 2.4)
    with matplotlib.rc_context(_RC):
        figure = Figure(figsize=(width, 3.2), dpi=110)
        FigureCanvasAgg(figure)
        axes = figure.add_subplot(111)

        if fmt_norm is None:
            base_palette = list(_PALETTE)
            line_width = 1.5
            line_style = "-"
            marker_size = 4.5
            err_capsize = 3
            err_linewidth = 0.9
            overlay_size = 10.0
            overlay_alpha = 0.45
            grid_color = "#DDDDDD"
            grid_width = 0.6
        else:
            base_palette = _palette(base_fmt, _PALETTE)
            line_fmt = _section(base_fmt, "line")
            line_width = _as_number(line_fmt.get("width"), 1.5)
            line_style = _LINE_STYLES.get(str(line_fmt.get("style") or "solid"), "-")
            marker_size = _as_number(line_fmt.get("marker_size"), 4.5)
            err_fmt = _section(base_fmt, "error_bar")
            err_capsize = _as_number(err_fmt.get("capsize"), 3.0)
            err_linewidth = _as_number(err_fmt.get("linewidth"), 0.9)
            symbol_fmt = _section(base_fmt, "symbol")
            overlay_size = _as_number(symbol_fmt.get("size"), 10.0) * 0.6
            overlay_alpha = _as_number(symbol_fmt.get("alpha"), 0.45)
            grid_cfg = _section(base_fmt, "grid")
            grid_color = str(grid_cfg.get("color") or "#DDDDDD")
            grid_width = _as_number(grid_cfg.get("linewidth"), 0.6)

        top_by_x: dict[str, float] = {}
        for index, (name, points) in enumerate(lines.items()):
            ds = _dataset_format(fmt_norm, name) if fmt_norm is not None else {}
            ds_palette = _palette(ds, base_palette) if fmt_norm is not None else base_palette
            ds_line = _section(ds, "line") if fmt_norm is not None else {}
            color = str(ds_line.get("color") or ds_palette[index % len(ds_palette)])
            xs: list[int] = []
            means: list[float] = []
            errs: list[float] = []
            for position, x_value in zip(positions, xs_present):
                values = points.get(x_value)
                if not values:
                    continue
                mean, half = _line_stats(values, error)
                xs.append(position)
                means.append(mean)
                errs.append(half)
                top_by_x[x_value] = max(top_by_x.get(x_value, float("-inf")), mean + half)
            if not xs:
                continue
            if error == "none":
                axes.plot(
                    xs, means, color=color, linewidth=line_width,
                    linestyle=line_style, marker="o",
                    markersize=marker_size, label=name, zorder=3,
                )
            else:
                axes.errorbar(
                    xs, means, yerr=errs, color=color, linewidth=line_width,
                    linestyle=line_style, marker="o",
                    markersize=marker_size, capsize=err_capsize,
                    elinewidth=err_linewidth, label=name, zorder=3,
                )
            if overlay_points:
                rng = np.random.default_rng(index)  # 每条线固定种子，可复现
                for position, x_value in zip(positions, xs_present):
                    values = points.get(x_value)
                    if not values:
                        continue
                    jitter = rng.uniform(-0.08, 0.08, len(values))
                    axes.scatter(
                        np.asarray([position], dtype=float) + jitter,
                        np.asarray(list(values), dtype=float),
                        s=overlay_size, color=color, alpha=overlay_alpha,
                        linewidths=0, zorder=2,
                    )

        axes.set_xticks(positions)
        axes.set_xticklabels(
            xs_present,
            rotation=0 if len(xs_present) <= 6 else 30,
            ha="right" if len(xs_present) > 6 else "center",
        )
        axes.set_ylabel(ylabel or "值")
        if title:
            axes.set_title(title, fontsize=10)
        if len(lines) > 1:
            axes.legend(fontsize=8, frameon=False)

        finite = [
            float(value)
            for points in lines.values()
            for values in points.values()
            for value in values
            if isinstance(value, (int, float)) and math.isfinite(float(value))
        ]
        if finite:
            low, high = min(finite), max(finite)
            pad = (high - low) * 0.08 or max(abs(high), 1.0) * 0.08
            axes.set_ylim(low - pad, high + pad)

        axes.spines["top"].set_visible(False)
        axes.spines["right"].set_visible(False)
        axes.grid(axis="y", color=grid_color, linewidth=grid_width)
        axes.set_axisbelow(True)
        if fmt_norm is not None:
            if _section(base_fmt, "legend").get("show") is False:
                legend = axes.get_legend()
                if legend is not None:
                    legend.remove()
            grid_cfg = _section(base_fmt, "grid")
            if grid_cfg.get("show_y") is False:
                axes.grid(axis="y", visible=False)
            if grid_cfg.get("show_x") is True:
                axes.grid(axis="x", color=grid_color, linewidth=grid_width)
        _draw_structured_annotations(
            axes,
            {x_value: positions[index] for index, x_value in enumerate(xs_present)},
            {x_value: top_by_x.get(x_value, 0.0) for x_value in xs_present},
            annotations,
        )
        if axes_override is not None:
            _apply_axes(axes, axes_override, categorical_x=True)
        buffer = io.StringIO()
        figure.savefig(buffer, format="svg", bbox_inches="tight")
    text = buffer.getvalue()
    index = text.find("<svg")
    return text[index:] if index >= 0 else text
