"""入口②：规范化 CSV 导入（如 ``01_逐孔结果.csv``）。

输出与 ``quantstudio_xls.parse`` 同形状的 :class:`~.model.PlateResult`，
后续 join / 聚合完全共用一套代码。至少需要 ``孔位`` 与 ``Ct`` 两列；
其余仪器侧列可选，缺了置 None 并给一次警告（不按行刷屏）。
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import List

from .model import (
    FLAG_NAMES,
    MeltPeak,
    PlateResult,
    WellResult,
    classify_status,
    empty_flags,
    to_bool_flag,
    to_float,
)

REQUIRED_COLUMNS = ("孔位", "Ct")

# 仪器侧可选列 → WellResult 字段。
_OPTIONAL_FIELDS = {
    "扩增状态": "amp_status",
    "熔解峰Tm": "melt_peak_tm",
    "熔解峰高": "melt_peak_height",
    "Tm1": "tm1",
    "Tm2": "tm2",
    "Tm3": "tm3",
    "Tm4": "tm4",
    "基线起": "baseline_start",
    "基线止": "baseline_end",
    "Ct阈值": "ct_threshold",
}

_NUMERIC_OPTIONAL = {
    "melt_peak_tm",
    "melt_peak_height",
    "tm1",
    "tm2",
    "tm3",
    "tm4",
    "baseline_start",
    "baseline_end",
    "ct_threshold",
}


def read_normalized_csv(path: str) -> PlateResult:
    """读规范化 CSV，返回统一每孔表（``source="csv"``）。"""
    result = PlateResult(source="csv")
    with open(Path(path), "r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        fieldnames = [name for name in (reader.fieldnames or []) if name]
        missing_required = [name for name in REQUIRED_COLUMNS if name not in fieldnames]
        if missing_required:
            raise ValueError(
                "规范化 CSV 缺少必需列：" + "、".join(missing_required)
            )

        present_optional = {
            name: field for name, field in _OPTIONAL_FIELDS.items() if name in fieldnames
        }
        for name in _OPTIONAL_FIELDS:
            if name not in fieldnames:
                result.warnings.append(f"CSV 缺少可选列「{name}」，已置 None")
        for name in FLAG_NAMES:
            if name not in fieldnames:
                # 状态分类 / 备注等设计侧列不属于仪器侧字段，不在这里要求。
                if name in ("MTP", "CQCONF"):
                    result.warnings.append(f"CSV 缺少可选列「{name}」，已置 False")

        status_mismatch: List[str] = []
        for row in reader:
            well = (row.get("孔位") or "").strip()
            if not well:
                continue
            ct_raw = (row.get("Ct") or "").strip()
            ct = to_float(ct_raw)
            amp_status = (row.get("扩增状态") or "").strip() or None

            flags = empty_flags()
            for name in FLAG_NAMES:
                if name in fieldnames:
                    flags[name] = to_bool_flag(row.get(name))

            item = WellResult(
                well=well,
                ct=ct,
                ct_raw=ct_raw,
                amp_status=amp_status,
                flags=flags,
                source="csv",
            )
            for column, attr in present_optional.items():
                raw = row.get(column)
                setattr(item, attr, to_float(raw) if attr in _NUMERIC_OPTIONAL else (raw or "").strip() or None)

            # CSV 只带主峰两列，按「该孔全部峰」的一致形状收成一个元素的列表。
            if item.melt_peak_tm is not None or item.melt_peak_height is not None:
                item.melt_peaks = [
                    MeltPeak(tm=item.melt_peak_tm, height=item.melt_peak_height)
                ]

            item.status = classify_status(ct, ct_raw, amp_status)

            csv_status = (row.get("状态分类") or "").strip()
            if csv_status and csv_status != item.status:
                status_mismatch.append(f"{well}={csv_status}（按 Ct/扩增状态={item.status}）")

            result.wells.append(item)

    if status_mismatch:
        shown = "，".join(status_mismatch[:5])
        suffix = " …" if len(status_mismatch) > 5 else ""
        result.warnings.append(
            "CSV 状态分类与按 Ct/扩增状态重算不一致（保留重算值）：" + shown + suffix
        )
    return result
