"""分组柱状图（后端生成 SVG 字符串，b-596）。

前端没有图表库，图统一由后端产出 **SVG 字符串**，前端 ``innerHTML`` 展示。
这里用 matplotlib 的 Figure + Agg canvas（不碰 pyplot 全局状态，可在线程里调用），
``svg.fonttype='none'`` 保留可编辑文本（组名 / 字母标注都是 ``<text>``）。
"""

from __future__ import annotations

import io
import math
from typing import Iterable, Mapping, Sequence

import matplotlib
import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure

#: 与板图同一套柔和配色，避免两处风格割裂。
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
#: 通用 Noto → DejaVu 兜底。macOS 上 matplotlib 能命中 ``PingFang SC`` 与
#: ``Hiragino Sans GB``（系统字体资产），命中后中文不再是方框；``Noto Sans CJK SC``
#: 在 macOS 通常是**不在**的（b-656 实测），所以它排在 macOS 字体之后。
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


def _stats(values: Iterable[float]) -> tuple[float, float, int]:
    """返回 (均值, 标准误, n)；n<2 时 SEM 记 0。"""
    nums = [float(v) for v in values]
    n = len(nums)
    if not n:
        return float("nan"), 0.0, 0
    mean = sum(nums) / n
    if n < 2:
        return mean, 0.0, n
    variance = sum((v - mean) ** 2 for v in nums) / (n - 1)
    return mean, math.sqrt(max(variance, 0.0) / n), n


def _as_pairs(data: Mapping[str, Sequence[float]] | Sequence[tuple[str, Sequence[float]]]):
    if isinstance(data, Mapping):
        return [(str(key), list(values)) for key, values in data.items()]
    return [(str(key), list(values)) for key, values in data]


def render_grouped_bar(
    data: Mapping[str, Sequence[float]] | Sequence[tuple[str, Sequence[float]]],
    labels: Sequence[str] | None = None,
    *,
    annotations: Mapping[str, str] | Sequence[str] | None = None,
    alpha: float = 0.05,
    title: str | None = None,
    ylabel: str | None = None,
) -> str:
    """把 ``{组名: [观测值...]}`` 画成分组柱状图（均值 ± SEM），返回 SVG 字符串。

    ``labels`` 是 x 轴显示名（可省略；长度与组数不一致时忽略、退回组名）。
    ``annotations`` 是柱顶标注（显著性字母），可传 ``{组名: 字母}`` 或按组顺序的列表。
    ``alpha`` 只写入标题（本函数不做检验，检验由分析后端完成）。
    """
    pairs = _as_pairs(data)
    if not pairs:
        raise ValueError("没有可画的组")
    names = [name for name, _ in pairs]
    display = list(labels) if labels is not None and len(labels) == len(pairs) else names

    annotation_list: list[str | None]
    if annotations is None:
        annotation_list = [None] * len(pairs)
    elif isinstance(annotations, Mapping):
        annotation_list = [annotations.get(name) for name in names]
    else:
        annotation_list = list(annotations)
        annotation_list += [None] * (len(pairs) - len(annotation_list))

    means: list[float] = []
    sems: list[float] = []
    for _name, values in pairs:
        mean, sem, _n = _stats(values)
        means.append(mean)
        sems.append(sem)

    width = max(3.4, 1.15 * len(pairs) + 1.8)
    with matplotlib.rc_context(_RC):
        figure = Figure(figsize=(width, 3.2), dpi=110)
        canvas = FigureCanvasAgg(figure)
        axes = figure.add_subplot(111)
        positions = list(range(len(pairs)))
        colors = [_PALETTE[index % len(_PALETTE)] for index in positions]
        bars = axes.bar(positions, means, yerr=sems, capsize=4, color=colors,
                        edgecolor="#3A3A3A", linewidth=0.6, error_kw={"elinewidth": 0.9})
        axes.set_xticks(positions)
        axes.set_xticklabels(display, rotation=0 if len(display) <= 4 else 30,
                             ha="right" if len(display) > 4 else "center")
        axes.set_ylabel(ylabel or "值")
        if title:
            axes.set_title(title, fontsize=10)
        top = max((m + s for m, s in zip(means, sems)), default=1.0)
        top = top if math.isfinite(top) and top > 0 else 1.0
        axes.set_ylim(0, top * 1.18)
        for bar, text in zip(bars, annotation_list):
            if not text:
                continue
            axes.text(
                bar.get_x() + bar.get_width() / 2,
                bar.get_height() + (top * 0.04),
                str(text),
                ha="center",
                va="bottom",
                fontsize=10,
            )
        axes.spines["top"].set_visible(False)
        axes.spines["right"].set_visible(False)
        axes.grid(axis="y", color="#DDDDDD", linewidth=0.6)
        axes.set_axisbelow(True)
        buffer = io.StringIO()
        figure.savefig(buffer, format="svg", bbox_inches="tight")
    text = buffer.getvalue()
    index = text.find("<svg")
    return text[index:] if index >= 0 else text


def render_dose_response(
    lcx: Sequence[Mapping],
    doses: Sequence[Mapping] | None = None,
    *,
    level: float = 0.5,
    title: str | None = None,
    xlabel: str = "剂量",
    ylabel: str = "响应率（%）",
    gof: Mapping | None = None,
    note: str | None = None,
    x_log: bool | None = None,
) -> str:
    """概率单位法的剂量-反应曲线，返回 SVG 字符串。

    移植自 ``prism_auto/plot.py:538`` 的 ``dose_response``（纯 matplotlib）：

    - 曲线直接按 ``(estimate, probability)`` 连线（不再拟合 sigmoid）；
    - 置信区间上下限画两条虚线（CI 缺失时不画，也不伪造）；
    - 观测点散点（``doses`` 给 ``{dose, p}``）；
    - LCx 处画横竖点线 + 文字标注；
    - 剂量跨度 > 20 倍且全正时切 log x 轴；y 固定 0–105；
    - ``gof`` 给 ``{chi_square, df, p}`` 时在左上角标 χ² / df / P（R14：两边一致）。

    ``note`` 用于在图上说明「为什么没有 CI」（例如低死亡率），不传则不写。
    """
    rows = [
        row
        for row in lcx
        if row.get("estimate") is not None and row.get("probability") is not None
    ]
    rows.sort(key=lambda row: float(row["estimate"]))
    if not rows:
        raise ValueError("没有可画的 LCx 行")
    x_values = [float(row["estimate"]) for row in rows]
    y_values = [float(row["probability"]) * 100.0 for row in rows]

    with matplotlib.rc_context(_RC):
        figure = Figure(figsize=(4.2, 3.4), dpi=110)
        FigureCanvasAgg(figure)
        axes = figure.add_subplot(111)

        color = _PALETTE[0]
        axes.plot(x_values, y_values, color=color, linewidth=1.5, zorder=3)

        low = [row.get("ci_low") for row in rows]
        high = [row.get("ci_high") for row in rows]
        if any(value is not None for value in low):
            axes.plot(
                [float(value) if value is not None else float("nan") for value in low],
                y_values,
                color=color,
                linewidth=0.9,
                linestyle="--",
                alpha=0.7,
                zorder=2,
            )
        if any(value is not None for value in high):
            axes.plot(
                [float(value) if value is not None else float("nan") for value in high],
                y_values,
                color=color,
                linewidth=0.9,
                linestyle="--",
                alpha=0.7,
                zorder=2,
            )

        observed_x: list[float] = []
        observed_y: list[float] = []
        for row in doses or ():
            dose = row.get("dose")
            proportion = row.get("p")
            if dose is not None and proportion is not None:
                observed_x.append(float(dose))
                observed_y.append(float(proportion) * 100.0)
        if observed_x:
            axes.scatter(
                observed_x, observed_y, s=18, color="black", zorder=5, label="观测",
                linewidths=0,
            )

        target = float(level) * 100.0
        index = min(range(len(y_values)), key=lambda i: abs(y_values[i] - target))
        axes.axhline(target, color="grey", linewidth=0.7, linestyle=":", zorder=1)
        axes.axvline(x_values[index], color="grey", linewidth=0.7, linestyle=":", zorder=1)
        axes.annotate(
            f"LC{float(level) * 100:g} = {x_values[index]:.4g}",
            xy=(x_values[index], target),
            xytext=(6, -14),
            textcoords="offset points",
            fontsize=8,
        )

        if x_log is None:
            x_log = all(value > 0 for value in x_values) and (
                max(x_values) / min(x_values) > 20
            )
        if x_log:
            axes.set_xscale("log")

        axes.set_xlabel(xlabel)
        axes.set_ylabel(ylabel)
        if title:
            axes.set_title(title, fontsize=10)
        axes.set_ylim(0, 105)

        if gof:
            parts = []
            chi_square = gof.get("chi_square")
            if chi_square is not None:
                parts.append(f"χ²={float(chi_square):.3f}")
            if gof.get("df") is not None:
                parts.append(f"df={int(gof['df'])}")
            if gof.get("p") is not None:
                parts.append(f"P={float(gof['p']):.3f}")
            if parts:
                axes.text(
                    0.02,
                    0.97,
                    ", ".join(parts),
                    transform=axes.transAxes,
                    ha="left",
                    va="top",
                    fontsize=8,
                )

        if note:
            axes.text(
                0.02,
                0.03,
                str(note),
                transform=axes.transAxes,
                ha="left",
                va="bottom",
                fontsize=7,
                color="#555555",
            )

        handles, _labels = axes.get_legend_handles_labels()
        if handles:
            axes.legend(loc="lower right", fontsize=8, frameon=False)

        axes.spines["top"].set_visible(False)
        axes.spines["right"].set_visible(False)
        axes.grid(color="#DDDDDD", linewidth=0.6)
        axes.set_axisbelow(True)
        buffer = io.StringIO()
        figure.savefig(buffer, format="svg", bbox_inches="tight")
    text = buffer.getvalue()
    index = text.find("<svg")
    return text[index:] if index >= 0 else text


def _svg_from(figure: Figure) -> str:
    buffer = io.StringIO()
    figure.savefig(buffer, format="svg", bbox_inches="tight")
    text = buffer.getvalue()
    index = text.find("<svg")
    return text[index:] if index >= 0 else text


def _empty_svg(message: str) -> str:
    """没有数据时的合法 SVG 占位（三张图通道要求每张都能落盘）。"""
    with matplotlib.rc_context(_RC):
        figure = Figure(figsize=(4.4, 2.4), dpi=110)
        FigureCanvasAgg(figure)
        axes = figure.add_subplot(111)
        axes.axis("off")
        axes.text(0.5, 0.5, str(message), ha="center", va="center", fontsize=10)
        return _svg_from(figure)


def _unique_rounded(values: Iterable[float], digits: int = 1) -> list[float]:
    result: list[float] = []
    for value in values:
        rounded = round(float(value), digits)
        if rounded not in result:
            result.append(rounded)
    return result


def render_relative_expression(
    groups: Sequence[Mapping],
    *,
    title: str | None = None,
    ylabel: str = "相对表达量（2^(−ΔΔCt)）",
    note: str | None = None,
) -> str:
    """相对表达量分组柱图（b-754）：x=组、组内按基因分柱、每孔均值 ± SEM。

    ``groups`` 是
    ``[{"group": 组名, "calibrator": bool, "genes": [{"gene", "n", "mean", "sem"}]}]``，
    来自 ``core.calculators.qpcr.aggregate.per_well_relative_expression``。柱高是
    **组内每孔 rel_expr 的均值**，误差棒是 SEM（n 孔），每根柱顶标 n。
    """
    usable = [item for item in groups if item.get("genes")]
    if not usable:
        return _empty_svg("没有可画的相对表达量（检查靶基因、内参孔与校准组）")

    gene_order: list[str] = []
    for item in usable:
        for gene in item["genes"]:
            if gene["gene"] not in gene_order:
                gene_order.append(gene["gene"])
    n_groups = len(usable)
    n_genes = max(len(gene_order), 1)
    width = max(4.4, 1.35 * n_groups * n_genes + 2.2)

    with matplotlib.rc_context(_RC):
        figure = Figure(figsize=(width, 3.8), dpi=110)
        canvas = FigureCanvasAgg(figure)
        axes = figure.add_subplot(111)
        positions = np.arange(n_groups, dtype=float)
        bar_width = 0.8 / n_genes
        tops: list[float] = []

        for gene_index, gene_name in enumerate(gene_order):
            heights: list[float] = []
            errors: list[float] = []
            ns: list[int] = []
            for item in usable:
                entry = next(
                    (gene for gene in item["genes"] if gene["gene"] == gene_name),
                    None,
                )
                heights.append(float(entry["mean"]) if entry else float("nan"))
                sem = entry.get("sem") if entry else None
                errors.append(float(sem) if sem is not None else 0.0)
                ns.append(int(entry.get("n") or 0) if entry else 0)
            offset = (gene_index - (n_genes - 1) / 2.0) * bar_width
            bars = axes.bar(
                positions + offset,
                heights,
                width=bar_width * 0.92,
                yerr=errors,
                capsize=3,
                color=_PALETTE[gene_index % len(_PALETTE)],
                edgecolor="#3A3A3A",
                linewidth=0.6,
                error_kw={"elinewidth": 0.9},
                label=gene_name,
            )
            for bar, value, sem, n in zip(bars, heights, errors, ns):
                if not math.isfinite(value) or n <= 0:
                    continue
                tops.append(value + sem)
                axes.text(
                    bar.get_x() + bar.get_width() / 2,
                    bar.get_height() + sem,
                    f"n={n}",
                    ha="center",
                    va="bottom",
                    fontsize=6.5,
                    color="#444444",
                )

        tick_labels = [
            f"{item['group']}（校准）" if item.get("calibrator") else str(item["group"])
            for item in usable
        ]
        axes.set_xticks(positions)
        axes.set_xticklabels(
            tick_labels,
            rotation=0 if len(tick_labels) <= 4 else 30,
            ha="right" if len(tick_labels) > 4 else "center",
        )
        axes.set_ylabel(ylabel)
        top = max(tops, default=1.0)
        top = top if math.isfinite(top) and top > 0 else 1.0
        axes.set_ylim(0, top * 1.22)
        if title:
            axes.set_title(title, fontsize=10)
        if n_genes > 1:
            axes.legend(title="基因", fontsize=7, title_fontsize=7, frameon=False,
                        loc="upper left")
        if note:
            axes.text(
                0.0,
                -0.30,
                str(note),
                transform=axes.transAxes,
                ha="left",
                va="top",
                fontsize=6.5,
                color="#555555",
            )
        axes.spines["top"].set_visible(False)
        axes.spines["right"].set_visible(False)
        axes.grid(axis="y", color="#DDDDDD", linewidth=0.6)
        axes.set_axisbelow(True)
        return _svg_from(figure)


def render_melt_curves(
    curves: Mapping[str, Sequence[tuple[float, float]]],
    *,
    labels: Mapping[str, str] | None = None,
    title: str | None = None,
    xlabel: str = "温度（°C）",
    ylabel: str = "−dF/dT",
    note: str | None = None,
) -> str:
    """熔解曲线（b-754）：``−dF/dT`` 对温度，自算中心差分 + 3 点平滑。

    ``curves`` 是 ``{孔位: [(温度, 荧光), ...]}``（来自
    ``reader.read_melt_curves``）。**不用仪器「导数」列**：这里对荧光按温度做
    ``np.gradient``（内点中心差分），取负后做 3 点移动平均；曲线峰值位置即 Tm。
    """
    computed: list[tuple[str, np.ndarray, np.ndarray]] = []
    for well, points in curves.items():
        if not points or len(points) < 3:
            continue
        values = sorted(
            (float(temperature), float(fluorescence))
            for temperature, fluorescence in points
        )
        temperatures = np.array([item[0] for item in values], dtype=float)
        fluorescence = np.array([item[1] for item in values], dtype=float)
        negative_derivative = -np.gradient(fluorescence, temperatures)
        smoothed = np.convolve(
            negative_derivative, np.ones(3) / 3.0, mode="same"
        )
        computed.append((str(well), temperatures, smoothed))
    if not computed:
        return _empty_svg("没有可画的熔解曲线（需要逐温度荧光）")

    global_max = max(float(np.max(values)) for _well, _t, values in computed)
    with matplotlib.rc_context(_RC):
        figure = Figure(figsize=(7.2, 4.2), dpi=110)
        FigureCanvasAgg(figure)
        axes = figure.add_subplot(111)
        # 同一个 Tm（0.1°C 取整）只标一次文字：28 条曲线的逐个标注会糊成一片。
        labelled: list[float] = []
        for index, (well, temperatures, values) in enumerate(computed):
            color = _PALETTE[index % len(_PALETTE)]
            label = (labels or {}).get(well) or well
            axes.plot(temperatures, values, color=color, linewidth=1.0, label=label)
            peak_indices = [
                i
                for i in range(1, len(values) - 1)
                if values[i] >= values[i - 1] and values[i] >= values[i + 1]
            ]
            # 只保留足够显著的峰（全局峰高的 15%），避免噪声毛刺。
            peaks = [
                i for i in peak_indices if values[i] >= global_max * 0.15
            ]
            # 每孔最多标两个峰（多峰孔要能看见第二个峰）。
            peaks.sort(key=lambda i: -float(values[i]))
            peaks = sorted(peaks[:2])
            for peak in peaks:
                tm = float(temperatures[peak])
                axes.scatter([tm], [values[peak]], s=14, color=color, zorder=5)
                rounded = round(tm, 1)
                if rounded not in labelled:
                    labelled.append(rounded)
                    axes.annotate(
                        f"Tm={tm:.1f}",
                        xy=(tm, values[peak]),
                        xytext=(2, 4),
                        textcoords="offset points",
                        fontsize=6.5,
                        color="#333333",
                    )
        axes.set_xlabel(xlabel)
        axes.set_ylabel(ylabel)
        if title:
            axes.set_title(title, fontsize=10)
        if note:
            axes.text(
                0.0, -0.22, str(note), transform=axes.transAxes,
                ha="left", va="top", fontsize=6.5, color="#555555",
            )
        axes.spines["top"].set_visible(False)
        axes.spines["right"].set_visible(False)
        axes.grid(color="#DDDDDD", linewidth=0.6)
        axes.set_axisbelow(True)
        axes.legend(
            loc="center left",
            bbox_to_anchor=(1.01, 0.5),
            fontsize=6,
            frameon=False,
            ncol=1 if len(computed) <= 14 else 2,
        )
        return _svg_from(figure)


def render_amplification_curves(
    series: Mapping[str, Sequence[tuple[int, float]]],
    *,
    thresholds: Mapping[str, float] | None = None,
    cts: Mapping[str, float] | None = None,
    labels: Mapping[str, str] | None = None,
    title: str | None = None,
    xlabel: str = "循环数",
    ylabel: str = "ΔRn",
    note: str | None = None,
) -> str:
    """扩增曲线（b-754）：一图多系列 + 阈值水平线 + 每孔 Ct 标记。

    ``series`` 是 ``{孔位: [(循环, ΔRn), ...]}``（来自
    ``reader.read_amplification``）；缺测点已由 reader 跳过，这里**不补 0、不插值**。
    ``thresholds`` / ``cts`` 按孔给（``ct_threshold`` / 该孔 Ct），缺失的孔不画线、
    不标点。
    """
    plotted = {
        str(well): list(points)
        for well, points in series.items()
        if points
    }
    if not plotted:
        return _empty_svg("没有可画的扩增曲线（需要逐循环 ΔRn）")

    threshold_values = sorted(
        {
            round(float(value), 6)
            for value in (thresholds or {}).values()
            if value is not None
        }
    )
    with matplotlib.rc_context(_RC):
        figure = Figure(figsize=(7.2, 4.2), dpi=110)
        FigureCanvasAgg(figure)
        axes = figure.add_subplot(111)
        for index, (well, points) in enumerate(plotted.items()):
            cycles = [float(item[0]) for item in points]
            delta_rn = [float(item[1]) for item in points]
            color = _PALETTE[index % len(_PALETTE)]
            axes.plot(
                cycles,
                delta_rn,
                color=color,
                linewidth=0.9,
                label=(labels or {}).get(well) or well,
            )
        for threshold in threshold_values:
            axes.axhline(
                threshold,
                color="#444444",
                linestyle="--",
                linewidth=0.8,
                label=f"阈值 {threshold:g}",
            )
        # Ct 标记：x=Ct、y=该孔阈值；阈值缺失的孔不标（不伪造 y）。
        marker_x: list[float] = []
        marker_y: list[float] = []
        for well, ct in (cts or {}).items():
            threshold = (thresholds or {}).get(well)
            if ct is None or threshold is None:
                continue
            marker_x.append(float(ct))
            marker_y.append(float(threshold))
        if marker_x:
            axes.scatter(
                marker_x,
                marker_y,
                s=16,
                color="#111111",
                marker="v",
                zorder=6,
                label="Ct",
            )
        axes.set_xlabel(xlabel)
        axes.set_ylabel(ylabel)
        if title:
            axes.set_title(title, fontsize=10)
        if note:
            axes.text(
                0.0, -0.22, str(note), transform=axes.transAxes,
                ha="left", va="top", fontsize=6.5, color="#555555",
            )
        axes.spines["top"].set_visible(False)
        axes.spines["right"].set_visible(False)
        axes.grid(color="#DDDDDD", linewidth=0.6)
        axes.set_axisbelow(True)
        axes.legend(
            loc="center left",
            bbox_to_anchor=(1.01, 0.5),
            fontsize=6,
            frameon=False,
            ncol=1 if len(plotted) <= 14 else 2,
        )
        return _svg_from(figure)


class DefaultFigureRenderer:
    """默认图形渲染后端：逐字节包装本模块的 5 个 ``render_*``（b-987）。

    只是把「分析后端直接调 render_*」改成「经 ``figure_renderer`` 注册表取当前
    生效实现」；所有参数原样转交，因此输出与 b-987 之前完全一致。插件（如 toxfig）
    用 ``key="default"`` + ``replace=True`` 声明顶替后，调用方无需修改。
    """

    key = "default"
    version = "1.0.0"

    def grouped_bar(self, data, labels=None, **options):
        return render_grouped_bar(data, labels, **options)

    def dose_response(self, lcx, doses=None, **options):
        return render_dose_response(lcx, doses, **options)

    def relative_expression(self, groups, **options):
        return render_relative_expression(groups, **options)

    def melt_curves(self, curves, **options):
        return render_melt_curves(curves, **options)

    def amplification_curves(self, series, **options):
        return render_amplification_curves(series, **options)


def ensure_default_figure_renderer() -> None:
    """注册内置默认渲染器；``replace=True`` 保证重复调用幂等。

    显式标成 ``builtin`` 来源：即便由插件加载路径间接触发，实现也是宿主的。
    """
    from core.design.figure_renderer import register_figure_renderer
    from core.design.registry_sources import registration_source

    with registration_source(source="builtin"):
        register_figure_renderer(DefaultFigureRenderer(), replace=True)


# 模块导入即注册：任何分析后端只要 import 了本模块，resolver 就能取到默认实现。
ensure_default_figure_renderer()


__all__ = [
    "render_grouped_bar",
    "render_dose_response",
    "render_relative_expression",
    "render_melt_curves",
    "render_amplification_curves",
    "DefaultFigureRenderer",
    "ensure_default_figure_renderer",
]
