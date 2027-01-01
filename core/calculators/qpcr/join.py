"""S2：仪器侧每孔表 × 板设计 → 带设计侧字段的每孔表。

join 键 = **孔位原串**（``A1``–``H12``），两侧原样比对：不另发明 ID，
也不做大小写 / 空格归一化（b-303 实测真实板 32/32 原串命中）。

设计侧两种来源，归一成同一种 :class:`DesignWell`：

- **板对象**（:class:`core.design.objects.Plate`）：组的 ``members`` / ``type`` /
  ``design_group_id`` / ``replicate_count`` / ``direction``，以及校准组标记
  ``calibrator``（b-455 起是 :class:`core.design.objects.Group` 的**一等字段**，
  默认 ``False``；旧对象只在 ``extras['calibrator']`` 里有值时由
  ``Group.__post_init__`` 读时升级，join 不再直接读 extras）；
- **7 列 CSV**（``孔位,组别,基因,稀释度,重复,类型,备注``）：表头逐字，不扩展列。
  CSV 没有校准组标记，``calibrator`` 置 ``None`` 并给一条 warning。孔位首尾空白会被
  strip（避免手写笔误导致整板失配），但被 strip 的孔位原串记进 ``qc['warnings']``，
  不静默修好。

覆盖差异三类，全部**只记 qc、不阻断**（用户 2026-12-05 拍板）：设计有结果无、
结果有设计无、设计里同孔重复。结果照常产出。

``qc`` 两个键的方向（b-455 写清；实现与测试同一口径，不反过来改实现）：

- ``missing_in_result`` = **设计里有孔、结果里没有**；
- ``missing_in_design`` = **结果里有孔、设计里没有**；
- ``duplicate_in_design`` = 设计里同一孔出现多次（按首次出现序、去重）。

设计侧另有「组 ``members`` 里有孔、但没进 ``plate.wells``」的情况：按 wells
展开时这些孔不会成为设计行，**不静默丢**——在 ``qc['warnings']`` 里带孔位与组 id
记一条，不阻断、不抛异常（两处记录手改不同步时，静默丢孔比一条警告危险）。

仪器侧样本名 / 基因名全是 ``Sample 1`` / ``Target 1`` / ``UNKNOWN`` **不是冲突**：
板映射是用户离线画板的产物，语义源就是映射，所以不把它记进 qc 差异、也不报缺名警告。

重复孔只标 ``join_status='duplicate'`` 且 ``included=False``，怎么用留给 S3。
"""

from __future__ import annotations

import csv
import os
from dataclasses import asdict, dataclass, field
from typing import Dict, List, Optional, Union

from .model import PlateResult, WellResult, to_float

#: join 状态闭集
JOIN_MATCHED = "matched"
JOIN_DUPLICATE = "duplicate"
JOIN_MISSING_IN_DESIGN = "missing_in_design"

#: 7 列 CSV 的表头（逐字，与 ``plate.adapters.seven_column.HEADER`` 一致）
CSV_HEADER = ("孔位", "组别", "基因", "稀释度", "重复", "类型", "备注")

#: CSV 来源拿不到校准组标记时的说明（只在板对象里有）。
CALIBRATOR_WARNING = "7 列 CSV 不含校准组标记，ΔΔCt 需从板对象取"


@dataclass
class DesignWell:
    """设计侧的一行（板对象 / 7 列 CSV 归一后）。"""

    well: str
    group_label: Optional[str] = None
    gene: Optional[str] = None
    dilution: Optional[float] = None
    repeat: Optional[str] = None
    well_type: Optional[str] = None
    note: Optional[str] = None
    design_group_id: Optional[str] = None
    #: 设计组身份（配对键）：``design_group_id``，缺省用去基因后缀的组名（b-1598 F10）。
    design_group_key: Optional[str] = None
    #: 设计组显示名（去基因后缀的组名，用于校准组告警 / qc）。
    design_group_name: Optional[str] = None
    #: 两层重复的生物学重复序号（单层组为 ``None``）。
    bio_index: Optional[int] = None
    replicate_count: Optional[int] = None
    direction: Optional[str] = None
    #: 校准组标记：板对象为 True/False；7 列 CSV 为 None（来源没有这个信息）
    calibrator: Optional[bool] = None
    source: str = ""


@dataclass
class JoinedWell:
    """join 后的一行：仪器侧 :class:`WellResult` + 设计侧 :class:`DesignWell`。

    ``included`` 是给 S3 的排除标记：只有 ``matched`` 参与后续聚合；
    ``duplicate``（设计里同孔多次）与 ``missing_in_design``（设计里没有）都不参与。
    """

    result: WellResult
    design: Optional[DesignWell] = None
    join_status: str = JOIN_MATCHED

    @property
    def well(self) -> str:
        return self.result.well

    @property
    def included(self) -> bool:
        return self.join_status == JOIN_MATCHED

    def to_dict(self) -> Dict[str, object]:
        data = self.result.to_dict()
        if self.design is not None:
            design = asdict(self.design)
            # 设计侧 ``source`` 与仪器侧 ``source``（xls/csv）重名，改名避免覆盖。
            design["design_source"] = design.pop("source")
            data.update(design)
        data["join_status"] = self.join_status
        data["included"] = self.included
        return data


@dataclass
class JoinResult:
    """整板 join 结果：每孔表 + 三类覆盖差异 qc + 警告。

    ``qc`` 键方向（b-455）：``missing_in_result`` = 设计有、结果无；
    ``missing_in_design`` = 结果有、设计无；``duplicate_in_design`` = 设计内同孔重复。
    ``warnings`` 放不阻断的来源 / 设计不一致说明（如 CSV 无校准组标记、
    ``group.members`` 有孔未进 ``plate.wells``）。
    """

    wells: List[JoinedWell] = field(default_factory=list)
    qc: Dict[str, List[str]] = field(
        default_factory=lambda: {
            "missing_in_result": [],
            "missing_in_design": [],
            "duplicate_in_design": [],
            "warnings": [],
        }
    )

    @property
    def warnings(self) -> List[str]:
        return self.qc["warnings"]

    def by_well(self) -> Dict[str, JoinedWell]:
        return {item.well: item for item in self.wells}


def _group_calibrator(group: object) -> bool:
    """组的校准标记：b-455 起读 ``Group.calibrator`` 一等字段（默认 ``False``）。

    旧对象把标记放在 ``extras['calibrator']`` 的读兼容由 ``Group.__post_init__``
    统一处理，join 不再直接读 extras。
    """
    return bool(getattr(group, "calibrator", False))


def _plate_design_well(plate: object, well: str, group: object, record: object) -> DesignWell:
    """板对象的一孔 → DesignWell（孔级记录优先，缺失取组默认）。"""
    gene = getattr(record, "gene", None) if record is not None else None
    dilution = getattr(record, "dilution", None) if record is not None else None
    well_type = getattr(record, "well_type", None) if record is not None else None
    note = getattr(record, "note", None) if record is not None else None
    if group is not None:
        gene = gene if gene is not None else getattr(group, "gene", None)
        dilution = dilution if dilution is not None else getattr(group, "dilution", None)
        well_type = (
            well_type
            if well_type is not None
            else getattr(group, "well_type", None) or getattr(group, "type", None)
        )
        note = note if note is not None else getattr(group, "note", None)

    # 组别 / 重复与 7 列导出器同口径（两层组 alias-bio + tech，单层组 name + 序号）。
    base_name = (
        getattr(group, "alias", None) or getattr(group, "name", None)
        if group is not None
        else None
    )
    roles = getattr(plate, "replicate_roles", lambda _w: None)(well) if group is not None else None
    bio_index: Optional[int] = None
    if roles is not None:
        bio_index, tech_index = roles
        group_label = f"{base_name}-{bio_index}"
        repeat = str(tech_index)
    else:
        group_label = base_name
        index = plate.replicate_index(well)
        repeat = str(index) if index is not None else None

    # b-1598 F10：展示标签（group_label）仍含基因后缀与 bio 序号；配对身份另算：
    # 优先 design_group_id，否则去掉 ``-<gene>`` 后缀的组名（如 SC-Vtg → SC）。
    group_gene = getattr(group, "gene", None) if group is not None else None
    design_group_id = getattr(group, "design_group_id", None) if group is not None else None
    design_group_name = base_name
    if design_group_name and group_gene:
        suffix = f"-{group_gene}"
        if design_group_name.lower().endswith(suffix.lower()):
            design_group_name = design_group_name[: -len(suffix)]
    design_group_key = design_group_id or design_group_name

    return DesignWell(
        well=well,
        group_label=group_label,
        gene=gene,
        dilution=dilution,
        repeat=repeat,
        well_type=well_type,
        note=note,
        design_group_id=design_group_id,
        design_group_key=design_group_key,
        design_group_name=design_group_name,
        bio_index=bio_index,
        replicate_count=getattr(group, "replicate_count", None) if group is not None else None,
        direction=getattr(group, "direction", None) if group is not None else None,
        calibrator=_group_calibrator(group) if group is not None else False,
        source="plate",
    )


def design_from_plate(
    plate: object,
    warnings: Optional[List[str]] = None,
) -> List[DesignWell]:
    """板对象 → 设计侧逐孔行。

    有 ``plate.wells`` 时按孔记录展开（孔级覆盖优先）；旧板没有孔记录时
    退回按各组 ``members`` 展开。重复孔照原样保留，由 :func:`join_plate` 标记。

    给了 ``warnings`` 列表时，把「组 ``members`` 里有孔、但没进 ``plate.wells``」
    逐个记进去（带孔位与组 id）——这些孔按 wells 展开不会成为设计行，不静默丢。
    """
    rows: List[DesignWell] = []
    if getattr(plate, "wells", None):
        covered = {record.well for record in plate.wells}
        if warnings is not None:
            for group in plate.groups:
                for well in group.members:
                    if well not in covered:
                        warnings.append(
                            f"组 {group.id} 的成员孔 {well} 不在 plate.wells 里；"
                            "按 plate.wells 展开时该孔未纳入"
                        )
        for record in plate.wells:
            group = plate.group_by_id(record.group_id)
            rows.append(_plate_design_well(plate, record.well, group, record))
    else:
        for group in plate.groups:
            for well in group.members:
                rows.append(_plate_design_well(plate, well, group, None))
    return rows


def design_from_csv(
    path: str,
    warnings: Optional[List[str]] = None,
) -> List[DesignWell]:
    """读 7 列板位 CSV → 设计侧逐孔行（``calibrator`` 恒为 None）。

    不扩展列：CSV 只有 7 列，校准组标记只在板对象里。

    给了 ``warnings`` 列表时，把「孔位原始串与 strip 后不同」的孔位记一条
    （带原串与个数）——strip 是为了避免笔误导致整板失配，但要留痕。
    """
    rows: List[DesignWell] = []
    trimmed: List[str] = []
    with open(os.fspath(path), "r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        fieldnames = reader.fieldnames or []
        if "孔位" not in fieldnames:
            raise ValueError("板位 CSV 缺少「孔位」列：" + "、".join(fieldnames))
        for record in reader:
            raw = record.get("孔位") or ""
            well = raw.strip()
            if not well:
                continue
            if raw != well:
                trimmed.append(raw)
            rows.append(
                DesignWell(
                    well=well,
                    group_label=(record.get("组别") or "").strip() or None,
                    gene=(record.get("基因") or "").strip() or None,
                    dilution=to_float(record.get("稀释度")),
                    repeat=(record.get("重复") or "").strip() or None,
                    well_type=(record.get("类型") or "").strip() or None,
                    note=(record.get("备注") or "").strip() or None,
                    calibrator=None,
                    source="csv",
                )
            )
    if warnings is not None and trimmed:
        shown = "、".join(repr(item) for item in trimmed)
        warnings.append(f"设计侧孔位 {shown} 含首尾空白，已忽略；共 {len(trimmed)} 个")
    return rows


def _load_design(
    design: Union[str, os.PathLike, object],
) -> tuple[List[DesignWell], str, List[str]]:
    """路径 → 7 列 CSV；其余按板对象处理。返回（设计行, 来源, 设计侧警告）。"""
    if isinstance(design, (str, os.PathLike)):
        warnings: List[str] = []
        return design_from_csv(os.fspath(design), warnings), "csv", warnings
    warnings = []
    return design_from_plate(design, warnings), "plate", warnings


def join_plate(
    result: PlateResult,
    design: Union[str, os.PathLike, object],
) -> JoinResult:
    """把仪器侧每孔表与板设计按孔位原串 join。

    ``design`` 可以是 7 列 CSV 路径，或 :class:`core.design.objects.Plate`。
    三类覆盖差异只记进 ``qc``，不抛异常——缺孔、多孔、重复孔都照常产出每孔表：

    - ``missing_in_result``：**设计里有、结果里没有**（按设计行序）；
    - ``missing_in_design``：**结果里有、设计里没有**（按结果行序）；
    - ``duplicate_in_design``：设计里同一孔出现多次（按首次出现序，去重）。

    设计侧 ``group.members`` 有孔未进 ``plate.wells`` 时，只往 ``qc['warnings']``
    记一条（带孔位与组 id），不阻断。

    注意仪器侧的 ``Sample 1`` / ``Target 1`` / ``UNKNOWN`` **不是冲突**：
    板映射是用户离线画板的产物，语义源就是映射，故不记进 qc。
    """
    design_rows, design_source, warnings = _load_design(design)

    counts: Dict[str, int] = {}
    first: Dict[str, DesignWell] = {}
    for row in design_rows:
        counts[row.well] = counts.get(row.well, 0) + 1
        first.setdefault(row.well, row)

    result_wells = {item.well for item in result.wells}

    duplicate_in_design = [well for well, count in counts.items() if count > 1]
    missing_in_result: List[str] = []
    seen: set[str] = set()
    for row in design_rows:
        if row.well not in result_wells and row.well not in seen:
            seen.add(row.well)
            missing_in_result.append(row.well)

    joined: List[JoinedWell] = []
    missing_in_design: List[str] = []
    for item in result.wells:
        design_row = first.get(item.well)
        if design_row is None:
            missing_in_design.append(item.well)
            status = JOIN_MISSING_IN_DESIGN
        elif counts[item.well] > 1:
            status = JOIN_DUPLICATE
        else:
            status = JOIN_MATCHED
        joined.append(JoinedWell(result=item, design=design_row, join_status=status))

    if design_source == "csv":
        warnings.append(CALIBRATOR_WARNING)

    return JoinResult(
        wells=joined,
        qc={
            "missing_in_result": missing_in_result,
            "missing_in_design": missing_in_design,
            "duplicate_in_design": duplicate_in_design,
            "warnings": warnings,
        },
    )
