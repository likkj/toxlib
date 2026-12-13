"""qPCR 统一每孔表：两条入口（仪器 .xls / 规范化 CSV）共用的数据结构。

本模块只定义**仪器侧**字段。设计侧字段（组别 / 基因 / 稀释度 / 重复 / 类型）
由后续 join 阶段按孔位补上，不在这里出现。

- ``WellResult``：单孔结果；
- ``PlateResult``：一次导入的整板结果 + 解析警告 + 自检结论；
- ``classify_status``：四类状态（有效 / 零扩增 / Ct伪值 / 未检出）的唯一实现，
  两条入口都调用它，避免口径分叉。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, NamedTuple, Optional

# 仪器导出的扩增状态固定值。
AMP = "Amp"
NO_AMP = "No Amp"

# 四类状态（与设计 §3 ⑤ 及拍板一致）。
STATUS_VALID = "有效"
STATUS_ZERO = "零扩增"
STATUS_CT_PSEUDO = "Ct伪值"
STATUS_UNDETECTED = "未检出"
STATUSES = (STATUS_VALID, STATUS_ZERO, STATUS_CT_PSEUDO, STATUS_UNDETECTED)

# 仪器 QC 标志列。CSV 入口只带其中四个（无 MTP / CQCONF），缺的按 False 处理。
FLAG_NAMES = ("HIGHSD", "PRFDROP", "EXPFAIL", "NOAMP", "MTP", "CQCONF")


def empty_flags() -> Dict[str, bool]:
    return {name: False for name in FLAG_NAMES}


def _text(value: Any) -> str:
    """单元格 → 原串；数字保留完整精度，None / 空 → ""。"""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, float):
        return str(value)
    return str(value)


def to_float(value: Any) -> Optional[float]:
    """尽量转 float；空串 / ``Undetermined`` / 其它非数字 → None。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def to_bool_flag(value: Any) -> bool:
    """Y / TRUE / 1 → True；N / FALSE / 0 / 空 → False。"""
    if value is None:
        return False
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    return str(value).strip().upper() in {"Y", "YES", "TRUE", "1"}


def classify_status(
    ct: Optional[float], ct_raw: str, amp_status: Optional[str]
) -> str:
    """四类状态分类（S1 只分类，不跳孔、不聚合）。

    - ``零扩增``：原始 Ct 含 ``Undetermined``；
    - ``Ct伪值``：有数值 Ct 但扩增状态是 ``No Amp``（如 A12=36.77）；
    - ``有效``：有数值 Ct 且不是 No Amp；
    - ``未检出``：既无数值 Ct，也不是 Undetermined。
    """
    raw = (ct_raw or "").strip().lower()
    if "undetermined" in raw:
        return STATUS_ZERO
    if ct is not None and (amp_status or "").strip().lower() == NO_AMP.lower():
        return STATUS_CT_PSEUDO
    if ct is not None:
        return STATUS_VALID
    return STATUS_UNDETECTED


class MeltPeak(NamedTuple):
    """熔解曲线的一个峰：Tm 与溶解峰值高度（都可能为 None）。"""

    tm: Optional[float] = None
    height: Optional[float] = None


@dataclass
class WellResult:
    """统一每孔表的一行（仪器侧字段）。

    ``melt_peaks`` 保留该孔**全部**熔解峰（不丢峰）；``melt_peak_tm`` /
    ``melt_peak_height`` 是主峰，规则 = 溶解峰值高度最大的那个峰。
    """

    well: str
    ct: Optional[float] = None
    ct_raw: str = ""
    amp_status: Optional[str] = None
    tm1: Optional[float] = None
    tm2: Optional[float] = None
    tm3: Optional[float] = None
    tm4: Optional[float] = None
    melt_peaks: List[MeltPeak] = field(default_factory=list)
    melt_peak_tm: Optional[float] = None
    melt_peak_height: Optional[float] = None
    baseline_start: Optional[float] = None
    baseline_end: Optional[float] = None
    ct_threshold: Optional[float] = None
    flags: Dict[str, bool] = field(default_factory=empty_flags)
    status: str = STATUS_UNDETECTED
    source: str = ""

    def to_dict(self) -> Dict[str, Any]:
        data = dict(self.__dict__)
        data["flags"] = dict(self.flags)
        # MeltPeak 是 NamedTuple，默认会被序列化成数组；落盘统一成 {tm, height} 对象。
        data["melt_peaks"] = [
            {"tm": peak.tm, "height": peak.height} for peak in self.melt_peaks
        ]
        return data


@dataclass
class PlateResult:
    """一板导入结果：每孔表 + 警告 + 自检结论。"""

    wells: List[WellResult] = field(default_factory=list)
    source: str = ""
    warnings: List[str] = field(default_factory=list)
    selfcheck: Dict[str, Any] = field(default_factory=dict)

    def by_well(self) -> Dict[str, WellResult]:
        return {well.well: well for well in self.wells}
