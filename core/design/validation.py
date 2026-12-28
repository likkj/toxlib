"""M2a 对象自身完整性校验（**不是**规范校验，D-36）。

只回答「对象自己是否自洽」：必填、孔位合法、孔不重复、组与 wells 双向一致、
``replicate_count`` 与成员数一致（即组内序号连续）、``exp_id`` 与文件名一致。

依据 ``docs/architecture/09_对象模型与板模型.md`` §8.2。**只返回错误列表，不抛异常**；
调用方（打开 / 保存 / 导出）决定如何处置（09 I-15：打开不阻断，写回与导出拒绝）。
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Any, Optional

from .assays import assay_errors, is_purpose, purposes
from .objects import (
    ALL_DIRECTIONS,
    CONTROL_TYPES,
    EXPOSURE_MODES,
    Experiment,
    PHASES,
    Plate,
    Project,
    Run,
    Study,
    VEHICLE_SOURCES,
    alias_errors,
    is_well,
    plate_assays,
    split_segments,
    well_sort_key,
)

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_GROUP_TYPES = {"样品", "NTC", "NRT", "SC", "空白"}
_DIRECTIONS = set(ALL_DIRECTIONS)
_ORDER_WITHIN_GROUPS = {"tech_first", "bio_first"}
_ROLES = {"control", "test"}
_SUBJECT_TYPES = {"animal", "cell", "other"}
_RUN_STATUSES = {"running", "complete", "failed"}
#: 慢性周期档位（b-812，用户 2026-12-08 拍板：一个 purpose + period 字段，不拆三个目的）。
_CHRONIC_PERIODS = ("subchronic_28d", "subchronic_90d", "chronic")


@dataclass(frozen=True)
class ValidationIssue:
    """一条完整性错误。``code`` 稳定、``message`` 供人读。"""

    code: str
    path: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "path": self.path, "message": self.message}


def _issue(code: str, path: str, message: str) -> ValidationIssue:
    return ValidationIssue(code=code, path=path, message=message)


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _validate_day_list(
    value: Any, path: str, issues: list[ValidationIssue]
) -> None:
    """观察时点列表：整数天（≥ 0），空 / 缺省合法。b-812。"""
    if value is None:
        return
    if not isinstance(value, list):
        issues.append(_issue("E_SCHEMA_INVALID", path, f"{path} 必须是数组"))
        return
    for index, day in enumerate(value):
        if not _is_int(day) or day < 0:
            issues.append(
                _issue(
                    "E_SCHEMA_INVALID",
                    f"{path}[{index}]",
                    "观察时点必须是非负整数天",
                )
            )


def _check_coord(value: Any, path: str, issues: list[ValidationIssue]) -> None:
    if not is_well(value):
        issues.append(
            _issue("E_WELL_COORD", path, f"非法孔位 {value!r}（应为 A1..H12）")
        )


# --------------------------------------------------------------------------- #
# Plate
# --------------------------------------------------------------------------- #

def validate_plate(
    plate: Optional[Plate],
    design_group_ids: Optional[set[str]] = None,
) -> list[ValidationIssue]:
    """校验单板对象。``design_group_ids`` 给出设计组集合时顺带检查 ``design_group_id``。"""
    if plate is None:
        return [_issue("E_REQUIRED", "plate", "缺少 plate 对象")]

    issues: list[ValidationIssue] = []
    if not getattr(plate, "id", None):
        issues.append(_issue("E_REQUIRED", "plate.id", "板 id 不能为空"))
    assay = getattr(plate, "assay", None)
    allowed_assays = plate_assays()
    if assay is not None and assay not in allowed_assays:
        issues.append(
            _issue(
                "E_SCHEMA_INVALID",
                "plate.assay",
                f"assay {assay!r} 不在 {list(allowed_assays)} 内",
            )
        )
    if getattr(plate, "format", None) != "96":
        issues.append(
            _issue("E_SCHEMA_INVALID", "plate.format", "format 必须是 \"96\"")
        )

    # b-401：板级逐位注释 —— 长度必须等于前缀位数；最后两位（生物学 / 技术重复）
    # 由系统固定，不写进 segment_notes。
    segment_count = getattr(plate, "segment_count", None)
    expected_segments = None
    if segment_count is not None:
        if not _is_int(segment_count) or segment_count < 1:
            issues.append(
                _issue("E_SCHEMA_INVALID", "plate.segment_count", "segment_count 必须是正整数")
            )
        else:
            expected_segments = int(segment_count)
    segment_notes = getattr(plate, "segment_notes", None)
    if segment_notes is not None:
        if not isinstance(segment_notes, list):
            issues.append(
                _issue("E_SCHEMA_INVALID", "plate.segment_notes", "segment_notes 必须是字符串数组")
            )
        else:
            if expected_segments is not None and len(segment_notes) != expected_segments:
                issues.append(
                    _issue(
                        "E_SEGMENT_COUNT",
                        "plate.segment_notes",
                        f"segment_notes 有 {len(segment_notes)} 格，但本板前缀是 "
                        f"{expected_segments} 位",
                    )
                )
            for ni, note in enumerate(segment_notes):
                if not isinstance(note, str):
                    issues.append(
                        _issue(
                            "E_SCHEMA_INVALID",
                            f"plate.segment_notes[{ni}]",
                            "每一位的注释必须是字符串",
                        )
                    )

    groups = list(getattr(plate, "groups", None) or [])
    wells = list(getattr(plate, "wells", None) or [])

    group_ids: set[str] = set()
    member_edges: set[tuple[Any, Any]] = set()
    owners: dict[Any, Any] = {}
    alias_segment_counts: list[int] = []

    for gi, group in enumerate(groups):
        path = f"plate.groups[{gi}]"
        group_id = getattr(group, "id", None)
        if not group_id:
            issues.append(_issue("E_REQUIRED", f"{path}.id", "组 id 不能为空"))
        elif group_id in group_ids:
            issues.append(
                _issue("E_GROUP_DUPLICATE_ID", f"{path}.id", f"组 id {group_id!r} 板内重复")
            )
        else:
            group_ids.add(group_id)

        if not getattr(group, "name", None):
            issues.append(_issue("E_REQUIRED", f"{path}.name", "组 name 不能为空"))

        group_type = getattr(group, "type", None)
        if group_type not in _GROUP_TYPES:
            issues.append(
                _issue(
                    "E_SCHEMA_INVALID",
                    f"{path}.type",
                    f"组 type {group_type!r} 不在 {sorted(_GROUP_TYPES)} 内",
                )
            )

        direction = getattr(group, "direction", None)
        if direction not in _DIRECTIONS:
            issues.append(
                _issue(
                    "E_SCHEMA_INVALID",
                    f"{path}.direction",
                    f"direction {direction!r} 必须是 {sorted(_DIRECTIONS)} 之一",
                )
            )

        alias = getattr(group, "alias", None)
        if alias is not None:
            for message in alias_errors(alias, expected_segments):
                issues.append(_issue("E_ALIAS_FORMAT", f"{path}.alias", message))
            if isinstance(alias, str) and alias.strip():
                alias_segment_counts.append(len(split_segments(alias)))

        order_within_group = getattr(group, "order_within_group", None)
        if order_within_group is not None and order_within_group not in _ORDER_WITHIN_GROUPS:
            issues.append(
                _issue(
                    "E_SCHEMA_INVALID",
                    f"{path}.order_within_group",
                    f"order_within_group {order_within_group!r} 必须是 tech_first / bio_first",
                )
            )

        bio_repeats = getattr(group, "bio_repeats", None)
        tech_repeats = getattr(group, "tech_repeats", None)
        for key, value in (("bio_repeats", bio_repeats), ("tech_repeats", tech_repeats)):
            if value is not None and (not _is_int(value) or value < 1):
                issues.append(
                    _issue("E_SCHEMA_INVALID", f"{path}.{key}", f"{key} 必须是正整数")
                )
        if (
            bio_repeats is not None
            and tech_repeats is not None
            and _is_int(bio_repeats)
            and _is_int(tech_repeats)
            and _is_int(getattr(group, "replicate_count", None))
            and getattr(group, "replicate_count") != bio_repeats * tech_repeats
        ):
            issues.append(
                _issue(
                    "E_REPLICATE_INDEX",
                    f"{path}.replicate_count",
                    f"replicate_count={getattr(group, 'replicate_count')} 与生物学重复 "
                    f"{bio_repeats} × 技术重复 {tech_repeats} 不一致",
                )
            )

        replicate_count = getattr(group, "replicate_count", None)
        if not _is_int(replicate_count) or replicate_count < 1:
            issues.append(
                _issue("E_SCHEMA_INVALID", f"{path}.replicate_count", "replicate_count 必须是正整数")
            )

        members = list(getattr(group, "members", None) or [])
        if not members:
            issues.append(_issue("E_REQUIRED", f"{path}.members", "组 members 不能为空"))

        seen_members: set[Any] = set()
        for mi, member in enumerate(members):
            member_path = f"{path}.members[{mi}]"
            _check_coord(member, member_path, issues)
            if member in seen_members:
                issues.append(
                    _issue("E_WELL_DUPLICATE", member_path, f"组内成员孔 {member!r} 重复")
                )
            else:
                seen_members.add(member)
            if member in owners and owners[member] != group_id:
                issues.append(
                    _issue(
                        "E_WELL_MULTI_GROUP",
                        member_path,
                        f"孔 {member!r} 同时属于组 {owners[member]!r} 与 {group_id!r}（一孔至多一组）",
                    )
                )
            elif group_id:
                owners[member] = group_id
            if group_id:
                member_edges.add((member, group_id))

        # 组内序号连续（D-25）：序号是 rank 投影，唯一可能不连续的情形是
        # replicate_count 与成员数不一致（多出来的序号会越过 replicate_count）。
        if _is_int(replicate_count) and replicate_count >= 1:
            if replicate_count != len(members):
                issues.append(
                    _issue(
                        "E_REPLICATE_INDEX",
                        f"{path}.replicate_count",
                        f"replicate_count={replicate_count} 与成员数 {len(members)} 不一致，"
                        "组内序号不连续",
                    )
                )
            elif len(seen_members) == len(members) and all(is_well(m) for m in members):
                ordered = sorted(members, key=lambda w: well_sort_key(w, direction or "column"))
                projected = list(range(1, len(ordered) + 1))
                expected = list(range(1, replicate_count + 1))
                if projected != expected:
                    issues.append(
                        _issue(
                            "E_REPLICATE_INDEX",
                            f"{path}.members",
                            "组内序号投影不连续（应为 1..replicate_count）",
                        )
                    )

        design_group_id = getattr(group, "design_group_id", None)
        if design_group_ids is not None and design_group_id is not None:
            if design_group_id not in design_group_ids:
                issues.append(
                    _issue(
                        "E_DESIGN_GROUP_UNKNOWN",
                        f"{path}.design_group_id",
                        f"design_group_id {design_group_id!r} 不存在于 design.groups",
                    )
                )

    # b-401（第二轮）：同板不得混用新式组与旧单层组（用户 2026-12-04 硬约束）。
    # 新式组 = 有 alias 前缀语义（alias 非空，或启用了两层编号）。只要板上出现一个
    # 新式组，旧单层组就必须补齐前缀，否则「同板所有孔位数一致」在混用时不成立。
    def _is_new_style(group: Any) -> bool:
        return bool(getattr(group, "alias", None)) or (
            getattr(group, "bio_repeats", None) is not None
            or getattr(group, "tech_repeats", None) is not None
        )

    new_style_groups = [group for group in groups if _is_new_style(group)]
    if new_style_groups:
        if expected_segments is not None:
            required_segments = expected_segments
        elif alias_segment_counts:
            required_segments = max(alias_segment_counts)
        else:
            required_segments = max(
                (len(split_segments(group.display_alias)) for group in new_style_groups),
                default=0,
            )
        for gi, group in enumerate(groups):
            if _is_new_style(group):
                continue
            name = getattr(group, "name", None) or getattr(group, "id", None) or "未命名组"
            issues.append(
                _issue(
                    "E_SEGMENT_COUNT",
                    f"plate.groups[{gi}].alias",
                    f"组 {name!r} 缺少组别前缀（旧单层组，0 位）；本板新式组统一为 "
                    f"{required_segments} 位。请给该组补组别前缀凑齐 {required_segments} 位"
                    "（在「组别前缀」里用 “-” 分隔逐位填写）",
                )
            )

    # b-401 位数一致性：同板所有组的前缀段数必须相同（用户 ④）。
    distinct_counts = sorted(set(alias_segment_counts))
    if len(distinct_counts) > 1:
        if len(distinct_counts) == 2:
            detail = f"本板有 {distinct_counts[0]} 位与 {distinct_counts[1]} 位两种写法，请统一"
        else:
            detail = (
                "本板有 "
                + "、".join(f"{count} 位" for count in distinct_counts)
                + " 几种写法，请统一"
            )
        issues.append(
            _issue(
                "E_SEGMENT_COUNT",
                "plate.groups",
                f"{detail}（同板各组前缀位数必须一致）",
            )
        )

    well_edges: set[tuple[Any, Any]] = set()
    seen_wells: set[Any] = set()
    for wi, well in enumerate(wells):
        path = f"plate.wells[{wi}]"
        coord = getattr(well, "well", None)
        _check_coord(coord, f"{path}.well", issues)
        if coord in seen_wells:
            issues.append(
                _issue("E_WELL_DUPLICATE", f"{path}.well", f"孔 {coord!r} 在 wells 中重复")
            )
        else:
            seen_wells.add(coord)

        group_id = getattr(well, "group_id", None)
        if not group_id:
            issues.append(_issue("E_REQUIRED", f"{path}.group_id", "孔 group_id 不能为空"))
        elif group_id not in group_ids:
            issues.append(
                _issue("E_GROUP_UNKNOWN", f"{path}.group_id", f"孔引用了不存在的组 {group_id!r}")
            )
        else:
            well_edges.add((coord, group_id))

    # groups[].members 与 wells[].group_id 是同一条边的两个视图（09 §4.2）
    for member, group_id in sorted(
        member_edges - well_edges, key=lambda pair: (str(pair[0]), str(pair[1]))
    ):
        issues.append(
            _issue(
                "E_GROUP_MEMBER_UNKNOWN",
                f"plate.groups[{group_id}].members",
                f"组 {group_id!r} 的成员孔 {member!r} 不在 wells 中",
            )
        )
    for coord, group_id in sorted(
        well_edges - member_edges, key=lambda pair: (str(pair[0]), str(pair[1]))
    ):
        issues.append(
            _issue(
                "E_GROUP_MEMBER_ORPHAN",
                f"plate.wells[{coord}]",
                f"孔 {coord!r} 标为组 {group_id!r}，但该组 members 未列出它",
            )
        )

    return issues


def duplicate_alias_conflicts(plate: Plate) -> list[tuple[str, list[str]]]:
    """板内组别名重名（b-893）：返回 ``[(别名, [组 id, ...]), ...]``。

    只比较「用户看到的组别名」——``alias`` 非空时用它，否则回落到 ``name``
    （旧单层组没有 alias）。组 id 唯一性不在这里管，仍由 ``validate_plate``
    的 ``E_GROUP_DUPLICATE_ID`` 负责；这里只负责显示名。
    """
    buckets: dict[str, list[str]] = {}
    for index, group in enumerate(getattr(plate, "groups", None) or []):
        alias = getattr(group, "alias", None)
        key = (alias if isinstance(alias, str) and alias.strip() else getattr(group, "name", "")) or ""
        key = str(key).strip()
        if not key:
            continue
        group_id = getattr(group, "id", None) or f"#{index}"
        buckets.setdefault(key, []).append(str(group_id))
    return [(alias, ids) for alias, ids in buckets.items() if len(ids) > 1]


def duplicate_alias_issues(plate: Plate) -> list[ValidationIssue]:
    """保存板时的组别名重名校验（b-893）。

    「复制套用」允许临时同名；真正保存板时由保存路径调用本函数，发现重名即阻断。
    与 ``validate_plate`` 分开：打开 / 导出等只读路径仍不因重名报错。
    """
    issues: list[ValidationIssue] = []
    for alias, group_ids in duplicate_alias_conflicts(plate):
        issues.append(
            _issue(
                "E_ALIAS_DUPLICATE",
                "plate.groups",
                f"组别名 {alias!r} 重复：{', '.join(group_ids)}（同板组别名不能重复）",
            )
        )
    return issues


def duplicate_alias_blocker(plate: Plate) -> Optional[dict[str, Any]]:
    """用板动作（导入 / 导出 / 保存）前的组别名重名检查（b-900）。

    返回 ``None`` 表示无冲突；否则返回可直接用于错误提示的载荷::

        {"aliases": [...], "groups": [...],
         "issues": [ValidationIssue, ...], "message": "..."}

    core 不抛宿主异常（GUI / CLI 各自转译）：调用方拿到载荷后自己造
    ``ApiError`` / ``CliError``，错误码统一用 ``E_ALIAS_DUPLICATE``。

    **只读显示路径（板编辑器 / 记录面板的 ``board_data``）不得调用本函数**——
    重名板仍须能打开并改名，否则用户被死锁。
    """
    conflicts = duplicate_alias_conflicts(plate)
    if not conflicts:
        return None
    issues = duplicate_alias_issues(plate)
    return {
        "aliases": [alias for alias, _ids in conflicts],
        "groups": sorted({group_id for _alias, ids in conflicts for group_id in ids}),
        "issues": issues,
        "message": "；".join(issue.message for issue in issues),
    }


def _alias_count_map(plate: Optional[Plate]) -> dict[str, list[str]]:
    """按「用户看到的组别名」聚合组 id（与 ``duplicate_alias_conflicts`` 同口径）。

    私有辅助，仅供增量判定使用；不改动既有三个公开函数的语义。
    """
    buckets: dict[str, list[str]] = {}
    for index, group in enumerate(getattr(plate, "groups", None) or []):
        alias = getattr(group, "alias", None)
        key = (alias if isinstance(alias, str) and alias.strip() else getattr(group, "name", "")) or ""
        key = str(key).strip()
        if not key:
            continue
        group_id = getattr(group, "id", None) or f"#{index}"
        buckets.setdefault(key, []).append(str(group_id))
    return buckets


def duplicate_alias_regressions(
    baseline: Optional[Plate], updated: Plate
) -> list[dict[str, Any]]:
    """保存板时的**增量**组别名重名判定（b-904）。

    只在本次操作**新增重名、或增加某别名的重名组数**时返回回归项；单纯减少
    （改名改走一组，3→2）或维持既有重名数（改成员 / 改类型）返回空列表——
    否则存量重名板上的用户改不了名，形成死锁（b-903 failed[0]）。

    ``baseline`` 是本次操作前磁盘上的板（无则传 ``None``，按空板处理）。
    返回 ``[{"alias", "before", "after", "groups"}, ...]``，``groups`` 是更新后
    该别名下的组 id。core 不抛宿主异常，调用方自行转译成 ``ApiError`` / ``CliError``。
    """
    base_counts = _alias_count_map(baseline)
    new_counts = _alias_count_map(updated)
    regressions: list[dict[str, Any]] = []
    for alias, group_ids in new_counts.items():
        after = len(group_ids)
        before = len(base_counts.get(alias, ()))
        # after > 1 才是重名；after 比 before 多才说明本次操作让重名变严重。
        if after > 1 and after > before:
            regressions.append(
                {
                    "alias": alias,
                    "before": before,
                    "after": after,
                    "groups": group_ids,
                }
            )
    return regressions


# --------------------------------------------------------------------------- #
# Experiment / Design
# --------------------------------------------------------------------------- #

#: 已由结构校验直接覆盖的必填设计字段：注册表声明遇到它们不再重复报错。
_STRUCTURAL_REQUIRED = {"groups", "n_per_group", "replicates"}

#: 组级设计字段：不在 ``Design`` 顶层，而在 ``design.groups[]`` 的 ``DesignGroup`` 上。
#: 注册表把这些键列入 ``required_design_fields`` 时按「每个组都有值」判定。
_GROUP_DESIGN_FIELDS = ("animals_per_group", "role", "dose", "dose_unit")


def _field_value_missing(value: Any) -> bool:
    """``None`` / 空串 / 空数组都算缺失（``0`` 与 ``False`` 是合法值）。"""
    if value is None:
        return True
    if isinstance(value, (list, tuple, str)) and len(value) == 0:
        return True
    return False


def _design_field_missing(design: Any, field: str) -> bool:
    """注册表声明的必填设计字段是否缺失（``None`` / 空串 / 空数组都算缺失）。

    组级字段（``_GROUP_DESIGN_FIELDS``）要求**每个组**都填了值才不算缺；空组列表
    不在这里报——``groups`` 本身已由结构校验报 ``E_REQUIRED``，避免同一份设计
    再叠 N 条组级重复错误。
    """
    if field in _GROUP_DESIGN_FIELDS:
        groups = list(getattr(design, "groups", None) or [])
        return any(_field_value_missing(getattr(group, field, None)) for group in groups)
    return _field_value_missing(getattr(design, field, None))


def _validate_reagent_refs(value: Any, path: str, issues: list[ValidationIssue]) -> None:
    """校验一层 ``reagent_refs``（b-762）：``id`` 必填，快照字段给出时核对类型。

    契约层不硬绑 ``reagent_type`` 与层级（A6），所以这里不看试剂类型。
    """
    if value is None:
        return
    if not isinstance(value, (list, tuple)):
        issues.append(_issue("E_SCHEMA_INVALID", path, "reagent_refs 必须是数组"))
        return
    for index, ref in enumerate(value):
        ref_path = f"{path}[{index}]"
        ref_id = getattr(ref, "id", None)
        if not isinstance(ref_id, str) or not ref_id.strip():
            issues.append(_issue("E_REQUIRED", f"{ref_path}.id", "试剂引用 id 不能为空"))
        for key in ("name", "target_unit", "batch", "parent_id"):
            item = getattr(ref, key, None)
            if item is not None and not isinstance(item, str):
                issues.append(
                    _issue("E_SCHEMA_INVALID", f"{ref_path}.{key}", f"{key} 必须是字符串")
                )
        target_conc = getattr(ref, "target_conc", None)
        if target_conc is not None and not _is_number(target_conc):
            issues.append(
                _issue("E_SCHEMA_INVALID", f"{ref_path}.target_conc", "target_conc 必须是数字")
            )
        solvent = getattr(ref, "solvent", None)
        if solvent is not None and not isinstance(solvent, (dict, str)):
            issues.append(
                _issue("E_SCHEMA_INVALID", f"{ref_path}.solvent", "solvent 必须是对象或字符串")
            )


def _validate_design(design: Any, purpose: Optional[str] = None) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    if design is None:
        return [_issue("E_REQUIRED", "design", "缺少 design 对象")]

    groups = list(getattr(design, "groups", None) or [])
    if not groups:
        issues.append(_issue("E_REQUIRED", "design.groups", "design.groups 不能为空"))

    seen_ids: set[Any] = set()
    for gi, group in enumerate(groups):
        path = f"design.groups[{gi}]"
        group_id = getattr(group, "id", None)
        if not group_id:
            issues.append(_issue("E_REQUIRED", f"{path}.id", "设计组 id 不能为空"))
        elif any(ch.isspace() for ch in str(group_id)):
            # b-825：分析按显示名的前导组编号归并新旧记录；id 含空白会让前导 token
            # 不是完整 id，可能误并到别的组，故禁止。
            issues.append(
                _issue(
                    "E_SCHEMA_INVALID",
                    f"{path}.id",
                    f"设计组 id {group_id!r} 不能含空格等空白字符",
                )
            )
        elif group_id in seen_ids:
            issues.append(
                _issue("E_DUPLICATE_GROUP_ID", f"{path}.id", f"设计组 id {group_id!r} 重复")
            )
        else:
            seen_ids.add(group_id)

        # b-825：组标签可留空（记录列退回只用组编号），不再报 E_REQUIRED；
        # 组编号仍必填（见上）。

        # b-627：组内动物数（可空；给值必须是正整数）。旧 ``n`` 已在 from_dict
        # 迁移到本字段；两者都不是「实验单元数」——单元数按处理数 × 生物学重复数算。
        animals_per_group = getattr(group, "animals_per_group", None)
        if animals_per_group is not None and (
            not _is_int(animals_per_group) or animals_per_group < 1
        ):
            issues.append(
                _issue(
                    "E_SCHEMA_INVALID",
                    f"{path}.animals_per_group",
                    "animals_per_group（组内动物数）必须是正整数",
                )
            )

        role = getattr(group, "role", None)
        if role not in _ROLES:
            issues.append(
                _issue("E_SCHEMA_INVALID", f"{path}.role", f"role {role!r} 必须是 control / test")
            )

        dose = getattr(group, "dose", None)
        if dose is not None and not _is_number(dose):
            issues.append(
                _issue("E_SCHEMA_INVALID", f"{path}.dose", "dose 必须是数字")
            )

        dose_unit = getattr(group, "dose_unit", None)
        if dose_unit is not None and not isinstance(dose_unit, str):
            issues.append(
                _issue("E_SCHEMA_INVALID", f"{path}.dose_unit", "dose_unit 必须是字符串")
            )

        control_type = getattr(group, "control_type", None)
        if control_type is not None and control_type not in CONTROL_TYPES:
            issues.append(
                _issue(
                    "E_SCHEMA_INVALID",
                    f"{path}.control_type",
                    f"control_type {control_type!r} 必须是 blank / solvent 或留空",
                )
            )

        uses_vehicle = getattr(group, "uses_vehicle", False)
        if not isinstance(uses_vehicle, bool):
            issues.append(
                _issue("E_SCHEMA_INVALID", f"{path}.uses_vehicle", "uses_vehicle 必须是布尔值")
            )

        vehicle_conc = getattr(group, "vehicle_concentration", None)
        if vehicle_conc is not None and not _is_number(vehicle_conc):
            issues.append(
                _issue(
                    "E_SCHEMA_INVALID",
                    f"{path}.vehicle_concentration",
                    "vehicle_concentration 必须是数字",
                )
            )

        vehicle_unit = getattr(group, "vehicle_unit", None)
        if vehicle_unit is not None and not isinstance(vehicle_unit, str):
            issues.append(
                _issue("E_SCHEMA_INVALID", f"{path}.vehicle_unit", "vehicle_unit 必须是字符串")
            )

        # b-762（A6）：组级试剂引用（工作液 / 试剂盒 / 缓冲液），是实验级的补充。
        _validate_reagent_refs(
            getattr(group, "reagent_refs", None), f"{path}.reagent_refs", issues
        )

    n_per_group = getattr(design, "n_per_group", None)
    if not _is_int(n_per_group) or n_per_group < 1:
        issues.append(
            _issue("E_SCHEMA_INVALID", "design.n_per_group", "n_per_group 必须是正整数")
        )

    replicates = getattr(design, "replicates", None)
    if replicates is None:
        issues.append(_issue("E_REQUIRED", "design.replicates", "缺少 replicates 对象"))
    else:
        for key in ("biological", "technical"):
            value = getattr(replicates, key, None)
            if not _is_int(value) or value < 1:
                issues.append(
                    _issue("E_SCHEMA_INVALID", f"design.replicates.{key}", f"{key} 必须是正整数")
                )

    for key in ("protocol", "observation"):
        value = getattr(design, key, None)
        if value is not None and not isinstance(value, list):
            issues.append(_issue("E_SCHEMA_INVALID", f"design.{key}", f"{key} 必须是数组"))

    phase = getattr(design, "phase", None)
    if phase is not None and phase not in PHASES:
        issues.append(
            _issue(
                "E_SCHEMA_INVALID",
                "design.phase",
                f"phase {phase!r} 必须是 range_finding / definitive 或留空",
            )
        )

    observation_hours = getattr(design, "observation_hours", None)
    if observation_hours is not None and (
        not _is_number(observation_hours) or observation_hours <= 0
    ):
        issues.append(
            _issue("E_SCHEMA_INVALID", "design.observation_hours", "observation_hours 必须是正数")
        )

    exposure_mode = getattr(design, "exposure_mode", None)
    if exposure_mode is not None and exposure_mode not in EXPOSURE_MODES:
        issues.append(
            _issue(
                "E_SCHEMA_INVALID",
                "design.exposure_mode",
                f"exposure_mode {exposure_mode!r} 必须是 "
                f"{' / '.join(EXPOSURE_MODES)} 或留空",
            )
        )

    renewal_frequency = getattr(design, "renewal_frequency", None)
    if renewal_frequency is not None and not isinstance(renewal_frequency, str):
        issues.append(
            _issue(
                "E_SCHEMA_INVALID",
                "design.renewal_frequency",
                "renewal_frequency 必须是字符串",
            )
        )

    animals_per_unit = getattr(design, "animals_per_unit", None)
    if animals_per_unit is not None and (
        not _is_int(animals_per_unit) or animals_per_unit < 1
    ):
        issues.append(
            _issue(
                "E_SCHEMA_INVALID",
                "design.animals_per_unit",
                "animals_per_unit（每皿只数）必须是正整数或留空",
            )
        )

    # ── 慢性设计字段（b-812）────────────────────────────────────────── #
    duration_days = getattr(design, "duration_days", None)
    if duration_days is not None and (
        not _is_number(duration_days) or duration_days <= 0
    ):
        issues.append(
            _issue("E_SCHEMA_INVALID", "design.duration_days", "duration_days 必须是正数")
        )

    period = getattr(design, "period", None)
    if period is not None and period not in _CHRONIC_PERIODS:
        issues.append(
            _issue(
                "E_SCHEMA_INVALID",
                "design.period",
                f"period {period!r} 必须是 {' / '.join(_CHRONIC_PERIODS)} 或留空",
            )
        )

    dosing_frequency = getattr(design, "dosing_frequency", None)
    if dosing_frequency is not None and not isinstance(dosing_frequency, str):
        issues.append(
            _issue(
                "E_SCHEMA_INVALID",
                "design.dosing_frequency",
                "dosing_frequency 必须是字符串",
            )
        )

    _validate_day_list(
        getattr(design, "observation_timepoints", None),
        "design.observation_timepoints",
        issues,
    )

    endpoints = getattr(design, "endpoints", None)
    if endpoints is not None and not isinstance(endpoints, list):
        issues.append(
            _issue("E_SCHEMA_INVALID", "design.endpoints", "endpoints 必须是数组")
        )
    elif endpoints:
        for index, endpoint in enumerate(endpoints):
            path = f"design.endpoints[{index}]"
            name = getattr(endpoint, "name", None)
            if not isinstance(name, str) or not name.strip():
                issues.append(
                    _issue(
                        "E_REQUIRED",
                        f"{path}.name",
                        "终点名称不能为空（它要与记录长表的 series 字字对齐）",
                    )
                )
            unit = getattr(endpoint, "unit", None)
            if unit is not None and not isinstance(unit, str):
                issues.append(
                    _issue("E_SCHEMA_INVALID", f"{path}.unit", "终点单位必须是字符串")
                )
            _validate_day_list(
                getattr(endpoint, "timepoints", None), f"{path}.timepoints", issues
            )

    enabled_rules = getattr(design, "acute_enabled_rules", None)
    if enabled_rules is not None:
        if not isinstance(enabled_rules, list):
            issues.append(
                _issue(
                    "E_SCHEMA_INVALID",
                    "design.acute_enabled_rules",
                    "acute_enabled_rules 必须是数组",
                )
            )
        else:
            for index, rule_id in enumerate(enabled_rules):
                if not isinstance(rule_id, str) or not rule_id.strip():
                    issues.append(
                        _issue(
                            "E_SCHEMA_INVALID",
                            f"design.acute_enabled_rules[{index}]",
                            "启用的判据编号必须是非空字符串",
                        )
                    )

    vehicle = getattr(design, "vehicle", None)
    if vehicle is not None:
        if not getattr(vehicle, "name", None):
            issues.append(_issue("E_REQUIRED", "design.vehicle.name", "助溶剂名称不能为空"))
        concentration = getattr(vehicle, "concentration", None)
        if concentration is not None and not _is_number(concentration):
            issues.append(
                _issue(
                    "E_SCHEMA_INVALID",
                    "design.vehicle.concentration",
                    "助溶剂浓度必须是数字",
                )
            )
        source = getattr(vehicle, "source", None)
        if source is not None and source not in VEHICLE_SOURCES:
            issues.append(
                _issue(
                    "E_SCHEMA_INVALID",
                    "design.vehicle.source",
                    f"source {source!r} 必须是 entity / manual 或留空",
                )
            )

    # b-762（A6）：实验级试剂引用（母液）；组级是补充，不在这里查覆盖关系。
    _validate_reagent_refs(getattr(design, "reagent_refs", None), "design.reagent_refs", issues)

    # b-762（B-2）：按实验目的的注册表声明校验必填。未注册的目的不多报
    # （旧行为不变）；已由结构校验覆盖的字段不重复报。
    if purpose:
        from .experiment_types import required_design_fields_for

        try:
            required_fields = required_design_fields_for(purpose)
        except LookupError:
            required_fields = ()
        for field in required_fields:
            if field in _STRUCTURAL_REQUIRED:
                continue
            if _design_field_missing(design, field):
                issues.append(
                    _issue(
                        "E_REQUIRED",
                        f"design.{field}",
                        f"{field} 是该实验目的声明的必填设计字段",
                    )
                )

    return issues


def design_warnings(design: Any) -> list[ValidationIssue]:
    """设计的**非阻断**提示（b-762）。与 ``_validate_design`` 分开：写回照常落盘。

    目前一条：同一个实验里各组 ``dose_unit`` 不一致。剂量判据（TG 202 的浓度个数 /
    等比 / 间距）按裸数值比较，混用 mg/L 与 ppm 会算错组数与间距。不阻断（旧项目
    可能已经混用；急性 TG 202 本身就允许逐组不同单位），也不自动换算（没有依据）。
    """
    if design is None:
        return []
    units = sorted(
        {
            unit.strip()
            for unit in (
                getattr(group, "dose_unit", None)
                for group in (getattr(design, "groups", None) or [])
            )
            if isinstance(unit, str) and unit.strip()
        }
    )
    if len(units) < 2:
        return []
    return [
        _issue(
            "W_DOSE_UNIT_MIXED",
            "design.groups.dose_unit",
            f"同实验内各组剂量单位不一致（{' / '.join(units)}）：剂量判据按裸数值比较，"
            "混用单位会算错组数与间距；请确认这确实是有意为之",
        )
    ]


def validate_experiment(
    experiment: Optional[Experiment],
    filename: Optional[str] = None,
    known_plate_ids: Optional[set[str]] = None,
) -> list[ValidationIssue]:
    """校验实验对象。``filename`` 给出时检查 ``exp_id`` 与文件名是否一致。

    ``known_plate_ids`` 给出时（项目级校验）检查 ``plate_ids`` 每项都指向存在的板。
    """
    if experiment is None:
        return [_issue("E_REQUIRED", "experiment", "缺少实验对象")]

    issues: list[ValidationIssue] = []
    exp_id = getattr(experiment, "exp_id", None)
    if not exp_id:
        issues.append(_issue("E_REQUIRED", "exp_id", "exp_id 不能为空"))
    elif filename:
        stem = os.path.splitext(os.path.basename(filename))[0]
        if stem != exp_id:
            issues.append(
                _issue(
                    "E_EXP_ID_MISMATCH",
                    "exp_id",
                    f"exp_id={exp_id!r} 与文件名 {stem!r} 不一致",
                )
            )

    purpose = getattr(experiment, "purpose", None)
    if not purpose:
        issues.append(_issue("E_REQUIRED", "purpose", "实验目的不能为空"))
    elif not is_purpose(purpose):
        issues.append(
            _issue(
                "E_TYPE_UNKNOWN",
                "purpose",
                f"实验目的 {purpose!r} 不在 {list(purposes())} 内",
            )
        )
    else:
        assays = getattr(experiment, "assays", None)
        if not isinstance(assays, list):
            issues.append(_issue("E_SCHEMA_INVALID", "assays", "assays 必须是数组"))
        else:
            for message in assay_errors(purpose, assays):
                issues.append(_issue("E_SCHEMA_INVALID", "assays", message))

    design = getattr(experiment, "design", None)
    issues.extend(_validate_design(design, purpose))

    seen_plate_ids: set[str] = set()
    for index, plate_id in enumerate(getattr(experiment, "plate_ids", None) or []):
        path = f"plate_ids[{index}]"
        if not plate_id:
            issues.append(_issue("E_REQUIRED", path, "板 id 不能为空"))
        elif plate_id in seen_plate_ids:
            issues.append(
                _issue("E_PLATE_DUPLICATE", path, f"plate id {plate_id!r} 在实验中重复")
            )
        else:
            seen_plate_ids.add(plate_id)
            if known_plate_ids is not None and plate_id not in known_plate_ids:
                issues.append(
                    _issue(
                        "E_PLATE_NOT_FOUND",
                        path,
                        f"plate id {plate_id!r} 不存在于 plates/",
                    )
                )

    legacy = getattr(experiment, "legacy_plate", None)
    if legacy is not None:
        design_ids = {
            getattr(g, "id", None)
            for g in (getattr(design, "groups", None) or [])
            if getattr(g, "id", None)
        }
        issues.extend(validate_plate(legacy, design_ids))

    return issues


# --------------------------------------------------------------------------- #
# Study / Run
# --------------------------------------------------------------------------- #

def validate_study(study: Optional[Study]) -> list[ValidationIssue]:
    """校验 ``study.toxproj`` 的索引与快照必填项。"""
    if study is None:
        return [_issue("E_REQUIRED", "study", "缺少 Study 对象")]

    issues: list[ValidationIssue] = []
    if not getattr(study, "study_id", None):
        issues.append(_issue("E_REQUIRED", "study_id", "study_id 不能为空"))

    compound = getattr(study, "compound", None)
    if not isinstance(compound, dict):
        issues.append(_issue("E_REQUIRED", "compound", "缺少 compound 对象"))
    else:
        if not compound.get("name"):
            issues.append(_issue("E_REQUIRED", "compound.name", "compound.name 不能为空"))
        if not _is_number(compound.get("purity_pct")):
            issues.append(
                _issue("E_REQUIRED", "compound.purity_pct", "compound.purity_pct 必须是数字")
            )

    subject = getattr(study, "subject", None)
    if not isinstance(subject, dict):
        issues.append(_issue("E_REQUIRED", "subject", "缺少 subject 对象"))
    elif subject.get("type") not in _SUBJECT_TYPES:
        issues.append(
            _issue(
                "E_SCHEMA_INVALID",
                "subject.type",
                f"subject.type {subject.get('type')!r} 不在 {sorted(_SUBJECT_TYPES)} 内",
            )
        )

    experiments = getattr(study, "experiments", None)
    if not isinstance(experiments, list):
        issues.append(_issue("E_REQUIRED", "experiments", "experiments 必须是数组"))
        experiments = []

    seen_exp_ids: set[Any] = set()
    for ei, item in enumerate(experiments):
        path = f"study.experiments[{ei}]"
        exp_id = getattr(item, "exp_id", None)
        exp_type = getattr(item, "type", None)
        file_name = getattr(item, "file", None)

        if not exp_id:
            issues.append(_issue("E_REQUIRED", f"{path}.exp_id", "索引项 exp_id 不能为空"))
        elif exp_id in seen_exp_ids:
            issues.append(
                _issue("E_DUPLICATE_EXP", f"{path}.exp_id", f"exp_id {exp_id!r} 在索引中重复")
            )
        else:
            seen_exp_ids.add(exp_id)

        if not exp_type:
            issues.append(_issue("E_REQUIRED", f"{path}.type", "索引项 type 不能为空"))
        if not file_name:
            issues.append(_issue("E_REQUIRED", f"{path}.file", "索引项 file 不能为空"))
        else:
            if not file_name.startswith("experiments/"):
                issues.append(
                    _issue(
                        "E_SCHEMA_INVALID",
                        f"{path}.file",
                        "file 必须位于 experiments/ 下（相对项目根）",
                    )
                )
            if exp_id:
                stem = os.path.splitext(os.path.basename(file_name))[0]
                if stem != exp_id:
                    issues.append(
                        _issue(
                            "E_EXP_ID_MISMATCH",
                            f"{path}.file",
                            f"索引 exp_id={exp_id!r} 与文件名 {stem!r} 不一致",
                        )
                    )

    assets = getattr(study, "assets", None)
    if assets is not None:
        for ai, asset in enumerate(assets):
            path = f"study.assets[{ai}]"
            if not getattr(asset, "path", None):
                issues.append(_issue("E_REQUIRED", f"{path}.path", "资产 path 不能为空"))
            sha256 = getattr(asset, "sha256", None)
            if not isinstance(sha256, str) or not _SHA256_RE.match(sha256):
                issues.append(
                    _issue("E_SCHEMA_INVALID", f"{path}.sha256", "sha256 必须是 64 位小写十六进制")
                )

    period = getattr(study, "period", None)
    if period is not None:
        for key in ("start", "end"):
            value = period.get(key) if isinstance(period, dict) else None
            if value is not None and not (isinstance(value, str) and _DATE_RE.match(value)):
                issues.append(
                    _issue("E_SCHEMA_INVALID", f"period.{key}", f"{key} 必须是 YYYY-MM-DD")
                )

    return issues


def validate_run(run: Optional[Run]) -> list[ValidationIssue]:
    """校验 ``run.manifest.json`` 的必填项与 sha256 形状。"""
    if run is None:
        return [_issue("E_REQUIRED", "run", "缺少 Run 对象")]

    issues: list[ValidationIssue] = []
    for key in ("run_id", "created_at", "exp_id", "study_id", "command", "tool_version", "status"):
        if not getattr(run, key, None):
            issues.append(_issue("E_REQUIRED", key, f"{key} 不能为空"))

    calc_version = getattr(run, "calc_version", None)
    if not isinstance(calc_version, dict):
        issues.append(_issue("E_REQUIRED", "calc_version", "calc_version 必须是对象"))

    for key in ("inputs", "outputs"):
        entries = getattr(run, key, None)
        if not isinstance(entries, list):
            issues.append(_issue("E_REQUIRED", key, f"{key} 必须是数组"))
            continue
        for index, entry in enumerate(entries):
            path = getattr(entry, "path", None)
            sha256 = getattr(entry, "sha256", None)
            if not path:
                issues.append(_issue("E_REQUIRED", f"{key}[{index}].path", "path 不能为空"))
            if not isinstance(sha256, str) or not _SHA256_RE.match(sha256):
                issues.append(
                    _issue(
                        "E_SCHEMA_INVALID",
                        f"{key}[{index}].sha256",
                        "sha256 必须是 64 位小写十六进制",
                    )
                )

    status = getattr(run, "status", None)
    if status not in _RUN_STATUSES:
        issues.append(
            _issue(
                "E_SCHEMA_INVALID",
                "status",
                f"status {status!r} 不在 {sorted(_RUN_STATUSES)} 内",
            )
        )
    if status == "failed" and getattr(run, "error", None) is None:
        issues.append(_issue("E_REQUIRED", "error", "status=failed 时必须给出 error"))

    return issues


def validate_project(project: Optional[Project]) -> list[ValidationIssue]:
    """项目完整性入口：目前等同 Study 校验。"""
    if project is None:
        return [_issue("E_REQUIRED", "project", "缺少 Project 对象")]
    return validate_study(project.study)


__all__ = [
    "ValidationIssue",
    "validate_plate",
    "validate_experiment",
    "design_warnings",
    "validate_study",
    "validate_run",
    "validate_project",
]
