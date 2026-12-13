"""箱线图渲染（插件自包含，b-882）。

写法与宿主 ``adapters/analysis/figure.py`` 一致：matplotlib Figure + Agg canvas
（不碰 pyplot 全局状态，可在线程里调用），``svg.fonttype='none'`` 保留可编辑文本，
savefig 到 StringIO 取 SVG 字符串。字体栈与配色在这里自带一份，不 import 宿主绘图模块。
"""

from __future__ import annotations

import io
import math
from typing import Mapping, Sequence

import matplotlib
import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure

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


def render_boxplot(
    data: Mapping[str, Sequence[float]] | Sequence[tuple[str, Sequence[float]]],
    labels: Sequence[str] | None = None,
    *,
    title: str | None = None,
    ylabel: str | None = None,
    overlay_points: bool = False,
    show_outliers: bool = True,
) -> str:
    """把 ``{组名: [观测值...]}`` 画成箱线图，返回 SVG 字符串。

    ``labels`` 是 x 轴显示名（可省略；长度与组数不一致时忽略、退回组名）。
    ``overlay_points`` 为真时在每组箱体上叠加原始观测点（固定抖动，结果可复现）。
    ``show_outliers`` 控制是否画须外的离群点。
    """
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
        colors = [_PALETTE[index % len(_PALETTE)] for index in range(len(pairs))]

        # 不传 vert / orientation：默认竖排，避开 matplotlib 3.11 对 vert 的弃用路径。
        boxes = axes.boxplot(
            values,
            positions=positions,
            widths=0.55,
            patch_artist=True,
            showfliers=show_outliers,
            boxprops={"edgecolor": "#3A3A3A", "linewidth": 0.9},
            medianprops={"color": "#222222", "linewidth": 1.2},
            whiskerprops={"color": "#555555", "linewidth": 0.9},
            capprops={"color": "#555555", "linewidth": 0.9},
            flierprops={
                "marker": "o",
                "markersize": 3,
                "markerfacecolor": "#888888",
                "markeredgecolor": "#888888",
                "alpha": 0.7,
            },
        )
        for patch, color in zip(boxes["boxes"], colors):
            patch.set_facecolor(color)
            patch.set_alpha(0.72)

        if overlay_points:
            rng = np.random.default_rng(0)  # 固定种子：同一组数据出同一张图
            for position, vals in zip(positions, values):
                jitter = rng.uniform(-0.14, 0.14, len(vals))
                axes.scatter(
                    np.asarray([position], dtype=float) + jitter,
                    np.asarray(vals, dtype=float),
                    s=11,
                    color="#333333",
                    alpha=0.55,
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
        axes.grid(axis="y", color="#DDDDDD", linewidth=0.6)
        axes.set_axisbelow(True)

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
) -> str:
    """把 ``{线名: {x 标签: [观测值...]}}`` 画成折线图，返回 SVG 字符串。

    ``x_values`` 决定 X 轴顺序；没有数据的 X 值跳过。``error`` 为 ``sd`` / ``sem`` /
    ``none``，误差线半长口径同 :func:`_line_stats`。``overlay_points`` 为真时在均值点
    周围叠加原始观测点（固定种子抖动，结果可复现）。
    """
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

        for index, (name, points) in enumerate(lines.items()):
            color = _PALETTE[index % len(_PALETTE)]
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
            if not xs:
                continue
            if error == "none":
                axes.plot(
                    xs, means, color=color, linewidth=1.5, marker="o",
                    markersize=4.5, label=name, zorder=3,
                )
            else:
                axes.errorbar(
                    xs, means, yerr=errs, color=color, linewidth=1.5,
                    marker="o", markersize=4.5, capsize=3, elinewidth=0.9,
                    label=name, zorder=3,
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
                        s=10, color=color, alpha=0.45, linewidths=0, zorder=2,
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
        axes.grid(axis="y", color="#DDDDDD", linewidth=0.6)
        axes.set_axisbelow(True)

        buffer = io.StringIO()
        figure.savefig(buffer, format="svg", bbox_inches="tight")
    text = buffer.getvalue()
    index = text.find("<svg")
    return text[index:] if index >= 0 else text
