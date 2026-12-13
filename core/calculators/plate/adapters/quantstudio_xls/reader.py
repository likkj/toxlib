"""QuantStudio Design & Analysis ``.xls`` 只读解析器（入口①）。

事实基线（b-445 / b-446）：

- OLE2/BIFF8，8 个 sheet；Ct 主表 = ``结果分析``，**表头在第 42 行**、36 列；
- 列名有码位陷阱：``Cт``（西里尔 т，U+0442）、``Ct 阈值``（中间有空格）、
  ``ΔRn``（希腊 Δ，U+0394）、``R²``（上标 ²，U+00B2）。**按码位映射，不按 ASCII 猜**；
- 仪器已完成 ``Rn = SYBR / ROX`` 与 ``ΔRn = Rn − 逐孔线性基线``：
  这里**不再除 ROX、不再扣基线**，Ct 直接取 ``Cт`` 列，不从 ΔRn 插值复算；
- 两条自检断言只警告不阻断：``Rn ≈ SYBR/ROX``（容差 1e-3）、
  ``ΔRn ≈ Rn − 线性基线``（容差 1e-5）。

``.xls`` 当不可信数据：xlrd 只做只读解析，不执行宏 / 公式 / 外链。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from core.calculators.qpcr.model import (
    FLAG_NAMES,
    MeltPeak,
    PlateResult,
    WellResult,
    classify_status,
    empty_flags,
    to_bool_flag,
    to_float,
)

RESULTS_SHEET = "结果分析"
MELT_SHEET = "熔解曲线结果"
MELT_RAW_SHEET = "熔解曲线原始数据"
AMP_SHEET = "扩增数据"
MULTI_SHEET = "多组分数据"

# 仪器模板固定表头行（1-based）；不假设第 1 行。
HEADER_ROW = 42

CYRILLIC_TE = "т"  # т：西里尔小写字母 TE，不是拉丁 t
GREEK_DELTA = "Δ"  # Δ
SUPERSCRIPT_TWO = "²"  # ²

RN_TOLERANCE = 1e-3
DRN_TOLERANCE = 1e-5


def _ct_name() -> str:
    return "C" + CYRILLIC_TE


def _threshold_name() -> str:
    return "Ct 阈值"


# 显式码位映射表：表头原串 → 规范名。``.strip()`` 后再查表，
# 因此 ``Cт ``（尾随空格）也命中；但 ``Ct``（拉丁 t）不会命中 ``Cт``。
COLUMN_ALIASES: Dict[str, str] = {
    # 结果分析
    "反应孔": "reaction_index",
    "反应孔位置": "well",
    "忽略": "ignored",
    "样本名": "sample",
    "Sample": "sample",
    "基因名称": "target",
    "任务": "task",
    "报告基团": "reporter",
    "淬灭基团": "quencher",
    _ct_name(): "ct_raw",
    _ct_name() + " 平均值": "ct_mean",
    _ct_name() + " SD": "ct_sd",
    "数量": "quantity",
    "数量平均值": "quantity_mean",
    "数量 SD": "quantity_sd",
    "y轴截距": "intercept",
    "R" + SUPERSCRIPT_TWO: "r_squared",
    "斜率": "slope",
    "扩增效率": "efficiency",
    "自动 Ct 阈值": "auto_ct_threshold",
    _threshold_name(): "ct_threshold",
    "自动基线": "auto_baseline",
    "基线起点": "baseline_start",
    "基线终点": "baseline_end",
    "扩增状态": "amp_status",
    "注释": "note",
    "Cq 设置": "cq_setting",
    # 扩增 / 多组分 / 熔解曲线
    "循环数": "cycle",
    "Rn": "rn",
    GREEK_DELTA + "Rn": "delta_rn",
    "ROX": "rox",
    "SYBR": "sybr",
    "Tm": "tm",
    "Tm1": "tm1",
    "Tm2": "tm2",
    "Tm3": "tm3",
    "Tm4": "tm4",
    "溶解峰值高度": "melt_peak_height",
    "读数": "read_index",
    "温度": "temperature",
    "荧光": "fluorescence",
    "导数": "derivative",
}
COLUMN_ALIASES.update({name: name for name in FLAG_NAMES})


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        return str(value)
    return str(value)


def _codepoints(text: str) -> str:
    return " ".join(f"U+{ord(ch):04X}" for ch in text if ord(ch) > 127)


def _sheet(book: Any, name: str) -> Any:
    try:
        return book.sheet_by_name(name)
    except Exception as exc:  # xlrd.biffh.XLRDError
        raise ValueError(
            f"缺少 sheet「{name}」；现有 sheet：{book.sheet_names()}"
        ) from exc


def _row_values(sheet: Any, row: int) -> List[str]:
    return [_text(sheet.cell_value(row, col)).strip() for col in range(sheet.ncols)]


def _locate_header(
    sheet: Any, required: Tuple[str, ...], warnings: List[str], label: str
) -> int:
    """按第 42 行定位表头；不在那里时全表扫描并警告。"""
    preferred = HEADER_ROW - 1

    def matches(row: int) -> bool:
        values = _row_values(sheet, row)
        return all(name in values for name in required)

    if preferred < sheet.nrows and matches(preferred):
        return preferred
    for row in range(min(sheet.nrows, 200)):
        if matches(row):
            warnings.append(
                f"{label} 表头不在第 {HEADER_ROW} 行，而在第 {row + 1} 行（已按实际位置解析）"
            )
            return row
    raise ValueError(
        f"{label} 未找到表头（需要列：{'、'.join(required)}）"
    )


def _column_index(
    sheet: Any, header_row: int, warnings: List[str], label: str
) -> Dict[str, int]:
    index: Dict[str, int] = {}
    unknown: List[str] = []
    for col in range(sheet.ncols):
        name = _text(sheet.cell_value(header_row, col)).strip()
        if not name:
            continue
        canonical = COLUMN_ALIASES.get(name)
        if canonical is None:
            unknown.append(name)
        elif canonical not in index:
            index[canonical] = col
    for name in unknown:
        points = _codepoints(name)
        suffix = f"（非 ASCII 码位：{points}）" if points else ""
        warnings.append(f"{label} 未知列名「{name}」{suffix}，已忽略")
    return index


def _cell(sheet: Any, row: int, index: Dict[str, int], name: str) -> Any:
    col = index.get(name)
    return None if col is None else sheet.cell_value(row, col)


def _read_melt_peaks(book: Any, warnings: List[str]) -> Dict[str, List[MeltPeak]]:
    """熔解曲线结果 → {well: [全部峰]}（保留每个峰的 Tm 与峰高）。

    主峰规则在 :func:`_main_peak`：取**溶解峰值高度最大**的峰；同孔多峰不丢。
    """
    try:
        sheet = _sheet(book, MELT_SHEET)
    except ValueError:
        warnings.append(f"缺少 sheet「{MELT_SHEET}」，熔解峰字段置 None")
        return {}
    header = _locate_header(sheet, ("反应孔位置", "Tm"), warnings, MELT_SHEET)
    index = _column_index(sheet, header, warnings, MELT_SHEET)
    peaks: Dict[str, List[MeltPeak]] = {}
    for row in range(header + 1, sheet.nrows):
        well = _text(_cell(sheet, row, index, "well")).strip()
        if not well:
            continue
        tm = to_float(_cell(sheet, row, index, "tm"))
        height = to_float(_cell(sheet, row, index, "melt_peak_height"))
        if tm is None and height is None:
            continue
        peaks.setdefault(well, []).append(MeltPeak(tm=tm, height=height))
    return peaks


def _main_peak(peaks: List[MeltPeak]) -> Optional[MeltPeak]:
    """主峰 = 溶解峰值高度最大的峰（峰高缺失时退回第一个峰）。"""
    if not peaks:
        return None
    valued = [peak for peak in peaks if peak.height is not None]
    if valued:
        return max(valued, key=lambda peak: peak.height)
    return peaks[0]


def _read_cycle_table(
    book: Any,
    sheet_name: str,
    columns: Tuple[str, ...],
    warnings: List[str],
) -> Dict[Tuple[str, float], Dict[str, Optional[float]]]:
    """读逐循环表 → {(well, cycle): {规范名: float|None}}。"""
    try:
        sheet = _sheet(book, sheet_name)
    except ValueError:
        warnings.append(f"缺少 sheet「{sheet_name}」，相关自检跳过")
        return {}
    header = _locate_header(sheet, ("反应孔位置", "循环数"), warnings, sheet_name)
    index = _column_index(sheet, header, warnings, sheet_name)
    table: Dict[Tuple[str, float], Dict[str, Optional[float]]] = {}
    for row in range(header + 1, sheet.nrows):
        well = _text(_cell(sheet, row, index, "well")).strip()
        cycle = to_float(_cell(sheet, row, index, "cycle"))
        if not well or cycle is None:
            continue
        table[(well, cycle)] = {
            name: to_float(_cell(sheet, row, index, name)) for name in columns
        }
    return table


def _read_baseline_windows(book: Any, warnings: List[str]) -> Dict[str, Tuple[Optional[float], Optional[float]]]:
    sheet = _sheet(book, RESULTS_SHEET)
    header = _locate_header(
        sheet, ("反应孔位置", "扩增状态"), warnings, RESULTS_SHEET
    )
    index = _column_index(sheet, header, warnings, RESULTS_SHEET)
    windows: Dict[str, Tuple[Optional[float], Optional[float]]] = {}
    for row in range(header + 1, sheet.nrows):
        well = _text(_cell(sheet, row, index, "well")).strip()
        if not well:
            continue
        windows[well] = (
            to_float(_cell(sheet, row, index, "baseline_start")),
            to_float(_cell(sheet, row, index, "baseline_end")),
        )
    return windows


def _linear_fit(points: List[Tuple[float, float]]) -> Optional[Tuple[float, float]]:
    n = len(points)
    if n < 2:
        return None
    sx = sum(x for x, _ in points)
    sy = sum(y for _, y in points)
    sxx = sum(x * x for x, _ in points)
    sxy = sum(x * y for x, y in points)
    denominator = n * sxx - sx * sx
    if denominator == 0:
        return None
    slope = (n * sxy - sx * sy) / denominator
    intercept = (sy - slope * sx) / n
    return slope, intercept


def _selfcheck(
    book: Any, wells: List[WellResult], warnings: List[str]
) -> Dict[str, Any]:
    result: Dict[str, Any] = {
        "rn_vs_sybr_over_rox_max_dev": float("inf"),
        "rn_vs_sybr_over_rox_points": 0,
        "drn_vs_linear_baseline_max_resid": float("inf"),
        "drn_vs_linear_baseline_points": 0,
        "rn_tolerance": RN_TOLERANCE,
        "drn_tolerance": DRN_TOLERANCE,
        "rn_ok": False,
        "drn_ok": False,
        "selfcheck_ok": False,
    }
    notes: List[str] = []

    amplification = _read_cycle_table(
        book, AMP_SHEET, ("rn", "delta_rn"), warnings
    )
    multi = _read_cycle_table(book, MULTI_SHEET, ("rox", "sybr"), warnings)

    # ① Rn ≈ SYBR / ROX（仪器已完成 ROX 被动参比归一化）
    max_dev = 0.0
    points = 0
    for key, ampl in amplification.items():
        rn = ampl.get("rn")
        if rn is None:
            continue
        components = multi.get(key)
        if not components:
            continue
        rox, sybr = components.get("rox"), components.get("sybr")
        if not rox or sybr is None:
            continue
        deviation = abs(rn - sybr / rox)
        max_dev = max(max_dev, deviation)
        points += 1
    result["rn_vs_sybr_over_rox_max_dev"] = max_dev if points else float("inf")
    result["rn_vs_sybr_over_rox_points"] = points
    result["rn_ok"] = bool(points and max_dev < RN_TOLERANCE)

    # ② ΔRn ≈ Rn − 逐孔线性基线（基线已由仪器扣除）
    windows = _read_baseline_windows(book, warnings)
    max_resid = 0.0
    residual_points = 0
    for item in wells:
        start, end = item.baseline_start, item.baseline_end
        if start is None or end is None:
            continue
        baseline = [
            (cycle, values["rn"])
            for (well, cycle), values in amplification.items()
            if well == item.well
            and start <= cycle <= end
            and values.get("rn") is not None
        ]
        fit = _linear_fit(baseline)
        if fit is None:
            continue
        slope, intercept = fit
        for (well, cycle), values in amplification.items():
            if well != item.well or not (start <= cycle <= end):
                continue
            rn, delta_rn = values.get("rn"), values.get("delta_rn")
            if rn is None or delta_rn is None:
                continue
            predicted = rn - (intercept + slope * cycle)
            max_resid = max(max_resid, abs(delta_rn - predicted))
            residual_points += 1
    result["drn_vs_linear_baseline_max_resid"] = (
        max_resid if residual_points else float("inf")
    )
    result["drn_vs_linear_baseline_points"] = residual_points
    result["drn_ok"] = bool(residual_points and max_resid < DRN_TOLERANCE)

    result["selfcheck_ok"] = result["rn_ok"] and result["drn_ok"]
    if not result["rn_ok"]:
        notes.append(
            f"Rn≈SYBR/ROX 未通过（{points} 点，最大偏差 {result['rn_vs_sybr_over_rox_max_dev']!r}，"
            f"容差 {RN_TOLERANCE}）"
        )
    if not result["drn_ok"]:
        notes.append(
            f"ΔRn≈Rn−线性基线 未通过（{residual_points} 点，最大残差 "
            f"{result['drn_vs_linear_baseline_max_resid']!r}，容差 {DRN_TOLERANCE}）"
        )
    if notes:
        result["notes"] = notes
        warnings.extend(notes)
    return result


def _open_workbook(path: str) -> Any:
    try:
        import xlrd
    except ImportError as exc:  # pragma: no cover - 环境缺依赖时给出可操作信息
        raise RuntimeError(
            "解析 QuantStudio .xls 需要 xlrd（已在 Python 3.12 环境安装 2.0.1；"
            "缺依赖时 pip install xlrd==2.0.1）"
        ) from exc
    try:
        return xlrd.open_workbook(str(path), on_demand=True)
    except Exception as exc:
        raise ValueError(f"无法按 OLE2/BIFF8 打开 .xls：{path}（{exc}）") from exc


def read_amplification(path: str) -> Dict[str, List[Tuple[int, float]]]:
    """读「扩增数据」逐循环的 ΔRn → ``{well: [(cycle, delta_rn), ...]}``。

    只读、不改其它字段：单点 ΔRn 缺失（空串 / 非数）**跳过，不补 0、不插值**；
    每孔的循环点按循环数升序。A 视图（扩增曲线）用它拿 x/y。
    """
    book = _open_workbook(path)
    try:
        warnings: List[str] = []
        table = _read_cycle_table(book, AMP_SHEET, ("delta_rn",), warnings)
        series: Dict[str, List[Tuple[int, float]]] = {}
        for (well, cycle), values in table.items():
            delta_rn = values.get("delta_rn")
            if delta_rn is None:
                continue
            series.setdefault(well, []).append((int(cycle), float(delta_rn)))
        for points in series.values():
            points.sort(key=lambda item: item[0])
        return series
    finally:
        book.release_resources()


def read_melt_curves(path: str) -> Dict[str, List[Tuple[float, float]]]:
    """读「熔解曲线原始数据」的逐温度荧光 → ``{well: [(温度, 荧光), ...]}``。

    只读、不改其它字段：温度或荧光缺失的点**跳过，不补 0、不插值**；每孔按温度
    升序。这是自算 ``−dF/dT`` 的唯一数据来源——**不用仪器「导数」列**（实测与
    荧光差分的量纲 / 符号都不一致）。
    """
    book = _open_workbook(path)
    try:
        warnings: List[str] = []
        sheet = _sheet(book, MELT_RAW_SHEET)
        header = _locate_header(
            sheet, ("反应孔位置", "温度", "荧光"), warnings, MELT_RAW_SHEET
        )
        index = _column_index(sheet, header, warnings, MELT_RAW_SHEET)
        curves: Dict[str, List[Tuple[float, float]]] = {}
        for row in range(header + 1, sheet.nrows):
            well = _text(_cell(sheet, row, index, "well")).strip()
            if not well:
                continue
            temperature = to_float(_cell(sheet, row, index, "temperature"))
            fluorescence = to_float(_cell(sheet, row, index, "fluorescence"))
            if temperature is None or fluorescence is None:
                continue
            curves.setdefault(well, []).append((temperature, fluorescence))
        for points in curves.values():
            points.sort(key=lambda item: item[0])
        return curves
    finally:
        book.release_resources()


def parse(path: str) -> PlateResult:
    """解析 QuantStudio ``.xls``，返回统一每孔表。"""
    book = _open_workbook(path)
    try:
        warnings: List[str] = []
        sheet = _sheet(book, RESULTS_SHEET)
        header = _locate_header(
            sheet, ("反应孔位置", "扩增状态"), warnings, RESULTS_SHEET
        )
        index = _column_index(sheet, header, warnings, RESULTS_SHEET)

        if "ct_raw" not in index:
            warnings.append(
                f"{RESULTS_SHEET} 未找到 U+0442 的 Cт 列；Ct 置 None（不按 ASCII 猜测）"
            )

        melt_peaks = _read_melt_peaks(book, warnings)

        wells: List[WellResult] = []
        for row in range(header + 1, sheet.nrows):
            well = _text(_cell(sheet, row, index, "well")).strip()
            if not well:
                continue
            ct_raw = _text(_cell(sheet, row, index, "ct_raw")).strip()
            ct = to_float(ct_raw)
            amp_status = _text(_cell(sheet, row, index, "amp_status")).strip() or None

            flags = empty_flags()
            for name in FLAG_NAMES:
                if name in index:
                    flags[name] = to_bool_flag(_cell(sheet, row, index, name))

            item = WellResult(
                well=well,
                ct=ct,
                ct_raw=ct_raw,
                amp_status=amp_status,
                tm1=to_float(_cell(sheet, row, index, "tm1")),
                tm2=to_float(_cell(sheet, row, index, "tm2")),
                tm3=to_float(_cell(sheet, row, index, "tm3")),
                tm4=to_float(_cell(sheet, row, index, "tm4")),
                melt_peak_tm=None,
                melt_peak_height=None,
                baseline_start=to_float(_cell(sheet, row, index, "baseline_start")),
                baseline_end=to_float(_cell(sheet, row, index, "baseline_end")),
                ct_threshold=to_float(_cell(sheet, row, index, "ct_threshold")),
                flags=flags,
                source="xls",
            )
            peaks = melt_peaks.get(well, [])
            item.melt_peaks = peaks
            peak = _main_peak(peaks)
            if peak is not None:
                item.melt_peak_tm, item.melt_peak_height = peak.tm, peak.height
            if len(peaks) > 1:
                warnings.append(
                    f"{MELT_SHEET} 中 {well} 有 {len(peaks)} 个熔解峰，"
                    f"主峰取溶解峰值高度最大的（Tm={item.melt_peak_tm}，"
                    f"峰高={item.melt_peak_height}）"
                )
            item.status = classify_status(ct, ct_raw, amp_status)
            wells.append(item)

        result = PlateResult(
            wells=wells,
            source="xls",
            warnings=warnings,
            selfcheck=_selfcheck(book, wells, warnings),
        )
        return result
    finally:
        book.release_resources()


def recompute_multicomponent(path: str) -> Dict[str, Any]:
    """校验路径（非默认）：从 ``多组分数据`` 重算 Rn 与 ΔRn。

    ``Rn = SYBR / ROX``；``ΔRn = Rn − 对 [基线起点, 基线终点] 的逐孔线性回归``。
    仅用于与仪器算好的列交叉验证，不参与出数。
    """
    book = _open_workbook(path)
    try:
        warnings: List[str] = []
        multi = _read_cycle_table(book, MULTI_SHEET, ("rox", "sybr"), warnings)
        windows = _read_baseline_windows(book, warnings)
        per_well: Dict[str, Dict[str, Any]] = {}
        for (well, cycle), values in multi.items():
            rox, sybr = values.get("rox"), values.get("sybr")
            if not rox or sybr is None:
                continue
            per_well.setdefault(
                well, {"cycles": [], "rn": [], "drn": [], "baseline": windows.get(well)}
            )["cycles"].append(cycle)
            per_well[well]["rn"].append(sybr / rox)

        for well, data in per_well.items():
            order = sorted(range(len(data["cycles"])), key=lambda i: data["cycles"][i])
            data["cycles"] = [data["cycles"][i] for i in order]
            data["rn"] = [data["rn"][i] for i in order]
            window = windows.get(well)
            start, end = window if window else (None, None)
            baseline = [
                (cycle, rn)
                for cycle, rn in zip(data["cycles"], data["rn"])
                if start is not None and end is not None and start <= cycle <= end
            ]
            fit = _linear_fit(baseline)
            if fit is None:
                data["drn"] = [None for _ in data["rn"]]
                continue
            slope, intercept = fit
            data["drn"] = [
                rn - (intercept + slope * cycle)
                for cycle, rn in zip(data["cycles"], data["rn"])
            ]
        return {"wells": per_well, "warnings": warnings}
    finally:
        book.release_resources()
