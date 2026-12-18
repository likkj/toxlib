"""Format Graph / Format Axes 的 matplotlib 落点辅助（b-1149 阶段三后端单 A）。

只在新参数显式给出时被调用；不传 ``format`` / ``axes`` 时渲染函数完全走旧代码
路径，输出逐字节不变（见 tests/analysis/test_figure_golden.py）。

未核的默认值/几何一律按经验近似处理并在 ``graph_meta_schema.mjs`` 标注。
"""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

from matplotlib.ticker import FuncFormatter, MultipleLocator

from .graph_meta import deep_merge


def normalize_format_spec(format_spec: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """把 format 参数归一成 ``{"global": {...}, "datasets": {...}}``；None 原样。"""
    if format_spec is None:
        return None
    if not isinstance(format_spec, Mapping):
        return {"global": {}, "datasets": {}}
    if "global" in format_spec or "datasets" in format_spec:
        return {
            "global": dict(format_spec.get("global") or {}),
            "datasets": {
                str(name): dict(item or {})
                for name, item in (format_spec.get("datasets") or {}).items()
            },
        }
    return {"global": dict(format_spec), "datasets": {}}


def dataset_format(
    normalized: Mapping[str, Any] | None, dataset: str | None
) -> dict[str, Any]:
    """某数据集的生效格式 = global + datasets[dataset] 深合并。"""
    if not normalized:
        return {}
    merged = dict(normalized.get("global") or {})
    if dataset is not None:
        datasets = normalized.get("datasets") or {}
        override = datasets.get(str(dataset))
        if isinstance(override, Mapping):
            merged = deep_merge(merged, override)
    return merged


def palette_from(fmt: Mapping[str, Any], default: Sequence[str]) -> list[str]:
    palette = fmt.get("palette") if isinstance(fmt, Mapping) else None
    if isinstance(palette, (list, tuple)) and palette and all(
        isinstance(item, str) and item for item in palette
    ):
        return list(palette)
    return list(default)


def section(fmt: Mapping[str, Any] | None, key: str) -> dict[str, Any]:
    value = (fmt or {}).get(key) if isinstance(fmt, Mapping) else None
    return dict(value) if isinstance(value, Mapping) else {}


def _value_formatter(cfg: Mapping[str, Any]):
    number_format = cfg.get("number_format")
    decimals = cfg.get("decimals")
    prefix = str(cfg.get("prefix") or "")
    suffix = str(cfg.get("suffix") or "")
    thousands = bool(cfg.get("thousands"))
    if not any(
        key in cfg
        for key in ("number_format", "decimals", "prefix", "suffix", "thousands")
    ):
        return None
    try:
        digits = int(decimals) if decimals is not None else None
    except (TypeError, ValueError):
        digits = None

    def _format(value, _pos=None):
        if value is None or not math.isfinite(float(value)):
            return ""
        number = float(value)
        if number_format == "scientific":
            text = f"{number:.{digits if digits is not None else 2}e}"
        elif number_format == "power_of_10":
            if number > 0:
                exponent = int(round(math.log10(number)))
                text = f"$10^{{{exponent}}}$"
            else:
                text = "0"
        elif number_format == "antilog":
            text = f"{number:g}"
        elif number_format == "decimal":
            if digits is not None:
                text = f"{number:,.{digits}f}" if thousands else f"{number:.{digits}f}"
            else:
                text = f"{number:,.6g}" if thousands else f"{number:.6g}"
        else:
            if digits is not None:
                text = f"{number:,.{digits}f}" if thousands else f"{number:.{digits}f}"
            else:
                text = f"{number:g}"
        return prefix + text + suffix

    return FuncFormatter(_format)


_TICK_LENGTHS = {"short": 2.5, "normal": 3.5, "long": 5.0}


def _apply_axis(
    ax: Any,
    axis: str,
    cfg: Mapping[str, Any],
    *,
    categorical: bool = False,
    x_labels: Sequence[str] | None = None,
) -> None:
    if not isinstance(cfg, Mapping) or not cfg:
        return
    is_x = axis == "x"
    setter_scale = ax.set_xscale if is_x else ax.set_yscale
    if cfg.get("scale") in ("linear", "log"):
        setter_scale(str(cfg["scale"]))

    auto_range = cfg.get("auto_range")
    if not categorical and auto_range is not True:
        low = cfg.get("min")
        high = cfg.get("max")
        if low is not None or high is not None:
            current = ax.get_xlim() if is_x else ax.get_ylim()
            new_low = float(low) if low is not None else current[0]
            new_high = float(high) if high is not None else current[1]
            if new_low != new_high:
                (ax.set_xlim if is_x else ax.set_ylim)(new_low, new_high)
    if not categorical and cfg.get("major_interval") is not None:
        try:
            locator = MultipleLocator(float(cfg["major_interval"]))
            (ax.xaxis if is_x else ax.yaxis).set_major_locator(locator)
        except (TypeError, ValueError):
            pass
    formatter = _value_formatter(cfg)
    if formatter is not None and not categorical:
        (ax.xaxis if is_x else ax.yaxis).set_major_formatter(formatter)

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
        ax.tick_params(axis=axis, which="both", **tick_kwargs)

    if is_x and categorical:
        if x_labels and cfg.get("number_format") == "row_numbers":
            ax.set_xticks(list(range(len(x_labels))))
            ax.set_xticklabels([str(index + 1) for index in range(len(x_labels))])
        if cfg.get("label_angle") is not None:
            try:
                ax.tick_params(axis="x", labelrotation=float(cfg["label_angle"]))
            except (TypeError, ValueError):
                pass

    if "grid" in cfg and isinstance(cfg.get("grid"), bool):
        if cfg["grid"]:
            ax.grid(axis=axis, color="#DDDDDD", linewidth=0.6, visible=True)
        else:
            ax.grid(axis=axis, visible=False)


def _title_text(current: str, spec: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    show = spec.get("show")
    if show is False:
        return "", {}
    text = spec.get("text")
    if text is not None:
        current = str(text)
    kwargs: dict[str, Any] = {}
    if spec.get("fontsize") is not None:
        try:
            kwargs["fontsize"] = float(spec["fontsize"])
        except (TypeError, ValueError):
            pass
    return current, kwargs


def _apply_title(ax: Any, axis: str, spec: Any) -> None:
    if not isinstance(spec, Mapping) or not spec:
        return
    if axis == "x":
        text, kwargs = _title_text(str(ax.get_xlabel() or ""), spec)
        if spec.get("show") is False:
            ax.set_xlabel("")
            return
        if text != (ax.get_xlabel() or ""):
            ax.set_xlabel(text, **kwargs)
        elif kwargs:
            ax.xaxis.label.set_fontsize(kwargs["fontsize"])
        rotation = spec.get("rotation")
        if rotation == "vertical_up":
            ax.xaxis.label.set_rotation(90)
        elif rotation == "vertical_down":
            ax.xaxis.label.set_rotation(-90)
        elif rotation == "horizontal":
            ax.xaxis.label.set_rotation(0)
    elif axis == "y_left":
        if spec.get("show") is False:
            ax.set_ylabel("")
            return
        text, kwargs = _title_text(str(ax.get_ylabel() or ""), spec)
        if text != (ax.get_ylabel() or ""):
            ax.set_ylabel(text, **kwargs)
        elif kwargs:
            ax.yaxis.label.set_fontsize(kwargs["fontsize"])
        rotation = spec.get("rotation")
        if rotation == "horizontal":
            ax.yaxis.label.set_rotation(0)
        elif rotation in ("vertical_up", "vertical_down"):
            ax.yaxis.label.set_rotation(90)
        location = spec.get("location")
        if location == "above_center":
            ax.yaxis.set_label_coords(0.5, 1.05)
        elif location == "above_right":
            ax.yaxis.set_label_coords(1.0, 1.05)
    elif axis == "y_right":
        if spec.get("show") is False:
            ax.set_ylabel("")
            return
        text, kwargs = _title_text(str(ax.get_ylabel() or ""), spec)
        if text != (ax.get_ylabel() or ""):
            ax.set_ylabel(text, **kwargs)
        elif kwargs:
            ax.yaxis.label.set_fontsize(kwargs["fontsize"])
        rotation = spec.get("rotation")
        if rotation == "horizontal":
            ax.yaxis.label.set_rotation(0)


def _apply_frame(ax: Any, frame: Mapping[str, Any]) -> None:
    if not isinstance(frame, Mapping) or not frame:
        return
    frame_style = frame.get("frame_style")
    if frame_style == "box":
        for name in ("top", "right"):
            ax.spines[name].set_visible(True)
    elif frame_style in ("none", "axis"):
        for name in ("top", "right"):
            ax.spines[name].set_visible(False)
    hide_axes = frame.get("hide_axes")
    if hide_axes in ("hide_x", "hide_both"):
        ax.spines["bottom"].set_visible(False)
        ax.xaxis.set_visible(False)
    if hide_axes in ("hide_y", "hide_both"):
        ax.spines["left"].set_visible(False)
        ax.yaxis.set_visible(False)
    if hide_axes == "hide_both":
        for name in ("top", "right"):
            ax.spines[name].set_visible(False)
    thickness = frame.get("axes_thickness")
    if thickness is not None:
        try:
            for spine in ax.spines.values():
                spine.set_linewidth(float(thickness))
        except (TypeError, ValueError):
            pass
    color = frame.get("axes_color")
    if color:
        for spine in ax.spines.values():
            spine.set_color(str(color))
    if frame.get("plot_area_color"):
        ax.set_facecolor(str(frame["plot_area_color"]))
    if frame.get("page_background"):
        ax.figure.patch.set_facecolor(str(frame["page_background"]))
    if frame.get("show_scale_bar") is True:
        try:
            x_low, x_high = ax.get_xlim()
            length = abs(float(x_high) - float(x_low)) * 0.18
            ax.plot(
                [0.06, 0.06 + 0.18],
                [0.06, 0.06],
                transform=ax.transAxes,
                color="#222222",
                linewidth=1.2,
                clip_on=False,
            )
            ax.plot(
                [0.06, 0.06],
                [0.045, 0.075],
                transform=ax.transAxes,
                color="#222222",
                linewidth=1.2,
                clip_on=False,
            )
            ax.plot(
                [0.24, 0.24],
                [0.045, 0.075],
                transform=ax.transAxes,
                color="#222222",
                linewidth=1.2,
                clip_on=False,
            )
            ax.text(
                0.15,
                0.085,
                f"{length:g}",
                transform=ax.transAxes,
                ha="center",
                va="bottom",
                fontsize=7,
            )
        except Exception:
            pass
    major_grid = frame.get("major_grid")
    if isinstance(major_grid, Mapping) and isinstance(major_grid.get("show"), bool):
        if major_grid["show"]:
            ax.grid(
                True,
                color=str(major_grid.get("color") or "#DDDDDD"),
                linewidth=float(major_grid.get("linewidth") or 0.6),
            )
        else:
            ax.grid(False)


def apply_axes(
    ax: Any,
    axes_spec: Mapping[str, Any] | None,
    *,
    categorical_x: bool = False,
    x_labels: Sequence[str] | None = None,
) -> None:
    """把 Format Axes 覆盖值应用到 matplotlib Axes；``None`` 时什么都不做。"""
    if axes_spec is None:
        return
    if not isinstance(axes_spec, Mapping):
        return
    x_cfg = axes_spec.get("x") if isinstance(axes_spec.get("x"), Mapping) else {}
    y_left = axes_spec.get("y_left") if isinstance(axes_spec.get("y_left"), Mapping) else {}
    y_right = axes_spec.get("y_right") if isinstance(axes_spec.get("y_right"), Mapping) else {}
    frame = axes_spec.get("frame") if isinstance(axes_spec.get("frame"), Mapping) else {}
    titles = axes_spec.get("titles") if isinstance(axes_spec.get("titles"), Mapping) else {}

    _apply_axis(ax, "x", x_cfg, categorical=categorical_x, x_labels=x_labels)
    _apply_axis(ax, "y_left", y_left, categorical=False)

    if y_right and y_right.get("enabled") is True:
        try:
            twin = ax.twinx()
            _apply_axis(twin, "y_right", y_right, categorical=False)
            right_title = y_right.get("title")
            if isinstance(right_title, Mapping):
                _apply_title(twin, "y_right", right_title)
            elif isinstance(titles.get("y_right"), Mapping):
                _apply_title(twin, "y_right", titles["y_right"])
        except Exception:
            pass

    _apply_frame(ax, frame)

    x_title = titles.get("x")
    if isinstance(x_title, Mapping):
        _apply_title(ax, "x", x_title)
    if isinstance(x_cfg.get("title"), Mapping):
        _apply_title(ax, "x", x_cfg["title"])
        if x_title:
            _apply_title(ax, "x", x_title)
    y_title = titles.get("y_left")
    if isinstance(y_title, Mapping):
        _apply_title(ax, "y_left", y_title)
    if isinstance(y_left.get("title"), Mapping):
        _apply_title(ax, "y_left", y_left["title"])
        if y_title:
            _apply_title(ax, "y_left", y_title)
    graph_title = titles.get("graph")
    if isinstance(graph_title, Mapping):
        if graph_title.get("show") is False:
            ax.set_title("")
        else:
            text = graph_title.get("text")
            current = ax.get_title() or ""
            if text is not None:
                current = str(text)
            if current:
                kwargs: dict[str, Any] = {}
                if graph_title.get("fontsize") is not None:
                    try:
                        kwargs["fontsize"] = float(graph_title["fontsize"])
                    except (TypeError, ValueError):
                        pass
                ax.set_title(current, **kwargs)


__all__ = [
    "normalize_format_spec",
    "dataset_format",
    "palette_from",
    "section",
    "apply_axes",
]
