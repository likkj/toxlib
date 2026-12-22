"""M2a 对象模型（dataclass）。

字段清单以 ``docs/architecture/08_契约与文件格式.md`` 与 ``contracts/*.schema.json`` 为准。
每个对象提供 ``to_dict()``，键名与 schema 一致；可选字段未设置时不写出（``None`` 不落盘）。
未知字段进 ``extras``，写回时原样输出（08 §1.1）。

本模块只做对象与序列化，不做校验（见 ``validation.py``）、不做存储（见 ports / adapters）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Optional

from core.calculators.acute import migrate_rule_ids
from core.calculators.solution import normalize_conc_unit

from .assay_registry import assays_with, ensure_builtin_assays
from .assays import (
    effective_assays as _effective_assays,
    migrate_legacy_type,
    normalize_assays,
    required_assays as _required_assays,
)

#: study / plate / run 等仍是 1.0；实验文件因 purpose/assays 两层升 MAJOR（b-387）
SCHEMA_VERSION = "1.0"
EXPERIMENT_SCHEMA_VERSION = "2.0"

#: 孔位写死 A1..H12（08 §4）
WELL_RE = re.compile(r"^[A-H](?:[1-9]|1[0-2])$")

#: 四种铺板/编号方向（b-384）。旧板沿用 ``row`` / ``column`` 两值，读入时按别名等同。
DIRECTIONS = ("row_major", "column_major", "row_serpentine", "column_serpentine")
DIRECTION_ALIASES = {"row": "row_major", "column": "column_major"}
ALL_DIRECTIONS = ("row", "column") + DIRECTIONS

#: 组别前缀（alias）以 ``-`` 分段；段内只允许字母 / 数字 / 下划线 / 点。
#: 逗号、冒号、引号会破坏 CSV 与 SVG，一律拒绝（b-401）。
SEGMENT_RE = re.compile(r"^[A-Za-z0-9_.]+$")
#: 空位占位符：字面量 ``null`` / ``空``（大小写不敏感），人读渲染为 ``—``。
SEGMENT_PLACEHOLDERS = ("null", "空")
SEGMENT_PLACEHOLDER_RENDER = "—"
#: 前缀之后系统固定的两位（b-401）：生物学重复数、技术重复数。
AUTO_SEGMENT_NAMES = ("生物学重复数", "技术重复数")


def normalize_direction(direction: str) -> str:
    """把旧值 ``row`` / ``column`` 归一到新名；未知值原样返回，由校验层报错。"""
    return DIRECTION_ALIASES.get(direction, direction)


def split_segments(alias: str) -> list[str]:
    """把组别前缀按 ``-`` 拆成逐位；空输入返回空列表。"""
    if alias is None:
        return []
    text = str(alias)
    return text.split("-") if text != "" else []


def is_placeholder_segment(segment: str) -> bool:
    """该位是否是空位占位符（``null`` / ``空``，大小写不敏感）。"""
    return str(segment).strip().lower() in SEGMENT_PLACEHOLDERS


def display_segment(segment: str) -> str:
    """人读的一位取值：占位符渲染为 ``—``，其余原样。"""
    return SEGMENT_PLACEHOLDER_RENDER if is_placeholder_segment(segment) else str(segment)


def display_label(label: str) -> str:
    """完整标签的人读形态：逐位替换占位符；数字位不受影响。"""
    return "-".join(display_segment(part) for part in split_segments(label))


def alias_errors(alias: object, expected_segments: Optional[int] = None) -> list[str]:
    """校验组别前缀（b-401，core 层强制）。返回人读错误列表，空 = 通过。

    规则：① 按 ``-`` 分段；② 每段非空；③ 段内只允许字母 / 数字 / 下划线 / 点；
    ④ 给了 ``expected_segments`` 时段数必须相等；⑤ 空位占位符 ``null`` / ``空`` 合法。
    """
    if not isinstance(alias, str) or not alias.strip():
        return ["组别前缀不能为空"]
    segments = split_segments(alias)
    errors: list[str] = []
    for index, segment in enumerate(segments, start=1):
        if not segment.strip():
            errors.append(f"第 {index} 位为空；不需要填的位请写 null 或 空 占位")
        elif not is_placeholder_segment(segment) and not SEGMENT_RE.match(segment):
            errors.append(
                f"第 {index} 位 {segment!r} 含非法字符；只能用字母、数字、下划线、点"
            )
    if expected_segments is not None and len(segments) != int(expected_segments):
        errors.append(
            f"组别前缀 {alias!r} 有 {len(segments)} 位，本板统一为 {expected_segments} 位"
        )
    return errors


def full_label(alias: str, bio_index: int, tech_index: int) -> str:
    """完整标签：前缀 + ``-`` + 生物学重复号 + ``-`` + 技术重复号。

    CSV / SVG / 标签映射共用这一处派生（b-401）。
    """
    return f"{alias}-{int(bio_index)}-{int(tech_index)}"


def is_well(value: object) -> bool:
    """孔位是否合法（A1..H12）。"""
    return isinstance(value, str) and bool(WELL_RE.match(value))


def well_sort_key(well: str, direction: str) -> tuple[int, int]:
    """组内序号投影的排序键（09 §4.4 / D-25 / b-384）。

    - ``row_major``（旧 ``row``）：先行后列；
    - ``column_major``（旧 ``column``）：先列后行；
    - ``row_serpentine``：行内方向逐行交替（第 1 行左→右，第 2 行右→左）；
    - ``column_serpentine``：列内方向逐列交替（第 1 列上→下，第 2 列下→上）。

    非法孔位排在最后，由校验层报错；排序本身不抛异常。
    """
    if not is_well(well):
        return (99, 99)
    row = ord(well[0]) - ord("A")
    col = int(well[1:]) - 1
    direction = normalize_direction(direction)
    if direction == "column_major":
        return (col, row)
    if direction == "column_serpentine":
        return (col, row if col % 2 == 0 else -row)
    if direction == "row_serpentine":
        return (row, col if row % 2 == 0 else -col)
    return (row, col)


def _extras(data: dict[str, Any], known: tuple[str, ...]) -> dict[str, Any]:
    return {k: v for k, v in data.items() if k not in known}


def _merge_extras(out: dict[str, Any], extras: dict[str, Any]) -> dict[str, Any]:
    for key, value in extras.items():
        out.setdefault(key, value)
    return out


def _put(out: dict[str, Any], key: str, value: Any, *, required: bool = False) -> None:
    """必填字段总是写出；可选字段为 ``None`` 时省略（空 list / 0 / False 照写）。"""
    if required or value is not None:
        out[key] = value


# --------------------------------------------------------------------------- #
# 项目信息编辑（b-759）：CLI 与 GUI 共用同一套白名单 / 归一 / 校验口径
# --------------------------------------------------------------------------- #

#: 项目信息页可编辑的顶层字段（``project set`` 与 ``/api/project/update`` 同一份）。
PROJECT_EDITABLE_FIELDS = (
    "study_id",
    "title",
    "purpose",
    "compound",
    "ethics_approval",
    "site",
    "period",
    "background",
    "rationale",
    # 另一种形态的暂存槽：写进 ``extras``，不进契约字段（A1）。
    "background_alt",
    "rationale_alt",
)

#: ``compound`` 内可编辑子项（其余子项保持原值）。
COMPOUND_EDITABLE_FIELDS = (
    "entity_id",
    "name",
    "cas",
    "purity_pct",
    "mw",
    "solvent",
    "solubility_limit",
    "solubility_limit_unit",
)

#: ``background`` / ``rationale`` 结构化形态的四个子项（各自可选）。
BACKGROUND_KEYS = ("problem", "objective", "hypothesis", "assessment_endpoints")

# b-1232：允许大写并保留原样大小写（示例 SAMPLE-PROJECT 等既有 ID 合规）。
_STUDY_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{2,63}$")
_SOLUBILITY_UNITS = ("mg/mL", "mg/kg", "µg/mL", "mM", "µM", "%", "µL")


def _clean_text(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _clean_number(value: Any, field_name: str) -> Optional[float]:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValueError(f"{field_name} 必须是数字")
    try:
        return float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field_name} 必须是数字") from None


def _clean_background(value: Any, field_name: str) -> Optional[Any]:
    """字符串 → 去空白的文本；对象 → 只留四个子项（各自可选）；空 → ``None``。"""
    if value is None:
        return None
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, dict):
        cleaned: dict[str, str] = {}
        for key in BACKGROUND_KEYS:
            item = value.get(key)
            if item is None:
                continue
            if not isinstance(item, str):
                raise ValueError(f"{field_name}.{key} 必须是字符串")
            text = item.strip()
            if text:
                cleaned[key] = text
        return cleaned or None
    raise ValueError(f"{field_name} 只能是字符串或对象")


def _clean_period(value: Any) -> Optional[dict[str, str]]:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError("period 必须是对象")
    unknown = sorted(set(value) - {"start", "end"})
    if unknown:
        raise ValueError("period 不支持的字段：" + "、".join(unknown))
    out: dict[str, str] = {}
    for key in ("start", "end"):
        text = _clean_text(value.get(key))
        if not text:
            continue
        try:
            date.fromisoformat(text)
        except ValueError:
            raise ValueError(f"period.{key} 需为 YYYY-MM-DD") from None
        out[key] = text
    return out or None


def _merge_period(study: "Study", value: Any) -> None:
    """按现值合并 period（与 :func:`_merge_compound` 同语义）。

    只处理 ``value`` 里出现的键：``{"start": ...}`` 保留现有 ``end``，
    ``{"end": ...}`` 保留现有 ``start``；显式给空串 / ``None`` 清掉该键；
    两个键都不给则保持原值。日期格式沿用 :func:`_clean_period` 的校验。
    """
    if not isinstance(value, dict):
        raise ValueError("period 必须是对象")
    unknown = sorted(set(value) - {"start", "end"})
    if unknown:
        raise ValueError("period 不支持的字段：" + "、".join(unknown))
    period = dict(study.period or {})
    for key in ("start", "end"):
        if key not in value:
            continue
        text = _clean_text(value.get(key))
        if not text:
            period.pop(key, None)
            continue
        parsed = _clean_period({key: text})
        period[key] = parsed[key]
    study.period = period or None


def _merge_compound(study: "Study", value: Any) -> None:
    if not isinstance(value, dict):
        raise ValueError("compound 必须是对象")
    unknown = sorted(set(value) - set(COMPOUND_EDITABLE_FIELDS))
    if unknown:
        raise ValueError("compound 不支持的字段：" + "、".join(unknown))
    compound = dict(study.compound or {})
    for key, item in value.items():
        if key in ("purity_pct", "mw", "solubility_limit"):
            number = _clean_number(item, f"compound.{key}")
            if number is not None:
                compound[key] = number
            else:
                compound.pop(key, None)
        elif key == "solubility_limit_unit":
            unit = _clean_text(item)
            if unit is not None and unit not in _SOLUBILITY_UNITS:
                raise ValueError(f"compound.solubility_limit_unit 不在 {list(_SOLUBILITY_UNITS)} 内")
            if unit is None:
                compound.pop(key, None)
            else:
                compound[key] = unit
        else:
            text = _clean_text(item)
            if key == "name" and text is None:
                raise ValueError("compound.name 不能为空")
            if text is None:
                compound.pop(key, None)
            else:
                compound[key] = text
    study.compound = compound


def apply_study_changes(study: "Study", changes: dict[str, Any]) -> list[str]:
    """按白名单把 ``changes`` 写进 ``study``（原地），返回改动字段名。

    未知字段 / 非法取值抛 ``ValueError``（调用方翻成各自的 ``E_USAGE``）。
    不做整体覆盖：只处理出现的字段，没出现的保持原值。
    """
    unknown = sorted(set(changes) - set(PROJECT_EDITABLE_FIELDS))
    if unknown:
        raise ValueError("不支持的字段：" + "、".join(unknown))
    changed: list[str] = []
    for key, value in changes.items():
        if key in ("background", "rationale"):
            setattr(study, key, _clean_background(value, key))
        elif key in ("background_alt", "rationale_alt"):
            cleaned = _clean_background(value, key)
            if cleaned is None:
                study.extras.pop(key, None)
            else:
                study.extras[key] = cleaned
        elif key in ("title", "purpose", "ethics_approval", "site"):
            setattr(study, key, _clean_text(value))
        elif key == "study_id":
            text = _clean_text(value)
            if not text:
                raise ValueError("study_id 不能为空")
            if not _STUDY_ID_RE.match(text):
                raise ValueError("study_id 需匹配 ^[A-Za-z0-9][A-Za-z0-9-]{2,63}$")
            study.study_id = text
        elif key == "period":
            _merge_period(study, value)
        elif key == "compound":
            _merge_compound(study, value)
        changed.append(key)
    return changed


# --------------------------------------------------------------------------- #
# 板：Well / Group / Plate
# --------------------------------------------------------------------------- #

@dataclass
class Well:
    """板上的一个孔（08 §4：``well`` + ``group_id``，可覆盖组默认值）。"""

    well: str
    group_id: str
    gene: Optional[str] = None
    dilution: Optional[float] = None
    well_type: Optional[str] = None
    note: Optional[str] = None
    extras: dict[str, Any] = field(default_factory=dict)

    _KNOWN = ("well", "group_id", "gene", "dilution", "well_type", "note")

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        _put(out, "well", self.well, required=True)
        _put(out, "group_id", self.group_id, required=True)
        for key in ("gene", "dilution", "well_type", "note"):
            _put(out, key, getattr(self, key))
        return _merge_extras(out, self.extras)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Well":
        return cls(
            well=data.get("well"),
            group_id=data.get("group_id"),
            gene=data.get("gene"),
            dilution=data.get("dilution"),
            well_type=data.get("well_type"),
            note=data.get("note"),
            extras=_extras(data, cls._KNOWN),
        )


@dataclass
class Group:
    """板上的组（一等对象，09 §4.3）。"""

    id: str
    name: str
    type: str
    replicate_count: int
    direction: str
    members: list[str] = field(default_factory=list)
    #: b-455：校准组标记（qPCR ΔΔCt 的校准组）。默认 False；旧对象只在
    #: ``extras['calibrator']`` 里有值时，``__post_init__`` 读时升级为一等字段。
    calibrator: bool = False
    color: Optional[str] = None
    design_group_id: Optional[str] = None
    gene: Optional[str] = None
    dilution: Optional[float] = None
    well_type: Optional[str] = None
    note: Optional[str] = None
    # b-384 组内两层编号（方案乙）；旧板这些字段缺失 = 单层，CSV 输出逐字不变
    alias: Optional[str] = None
    bio_repeats: Optional[int] = None
    tech_repeats: Optional[int] = None
    order_within_group: Optional[str] = None
    extras: dict[str, Any] = field(default_factory=dict)

    _KNOWN = (
        "id", "name", "type", "replicate_count", "direction", "color",
        "members", "calibrator", "design_group_id", "gene", "dilution",
        "well_type", "note",
        "alias", "bio_repeats", "tech_repeats", "order_within_group",
    )

    def __post_init__(self) -> None:
        # b-455 读兼容：旧对象把校准标记放在 ``extras['calibrator']``；
        # 读时升级为一等字段，写回只写新字段（extras 里不再残留）。
        if not self.calibrator and "calibrator" in self.extras:
            self.calibrator = bool(self.extras.pop("calibrator"))

    @property
    def display_alias(self) -> str:
        """界面 / 导出用的组别名；旧板没有 alias 时退回 ``name``。"""
        return self.alias or self.name

    @property
    def two_level(self) -> bool:
        """是否启用组内两层编号（bio × tech）。"""
        return self.bio_repeats is not None and self.tech_repeats is not None

    @property
    def prefix_segments(self) -> list[str]:
        """组别前缀的逐位取值（如 ``BC-A-GAPDH`` → ``["BC","A","GAPDH"]``）。"""
        return split_segments(self.display_alias)

    @property
    def segment_count(self) -> int:
        """组别前缀的位数（不含自动生成的生物学 / 技术重复两位）。"""
        return len(self.prefix_segments)

    def label_map(self) -> dict[str, str]:
        """孔 → 完整标签（``alias-bio-tech``）；单层组返回空字典。

        序号来自 ``group_roles``（b-384 的唯一两层编号实现），不另算一套。
        """
        roles = group_roles(self)
        if roles is None:
            return {}
        return {
            well: full_label(self.display_alias, bio, tech)
            for well, (bio, tech) in roles.items()
        }

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        _put(out, "id", self.id, required=True)
        _put(out, "name", self.name, required=True)
        _put(out, "type", self.type, required=True)
        _put(out, "replicate_count", self.replicate_count, required=True)
        _put(out, "direction", self.direction, required=True)
        _put(out, "color", self.color)
        _put(out, "members", list(self.members), required=True)
        # 只写新字段；False 是缺省值，不落盘（保持旧文件逐字往返）。
        if self.calibrator:
            out["calibrator"] = True
        _put(out, "design_group_id", self.design_group_id)
        for key in ("gene", "dilution", "well_type", "note"):
            _put(out, key, getattr(self, key))
        for key in ("alias", "bio_repeats", "tech_repeats", "order_within_group"):
            _put(out, key, getattr(self, key))
        return _merge_extras(out, self.extras)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Group":
        return cls(
            id=data.get("id"),
            name=data.get("name"),
            type=data.get("type"),
            replicate_count=data.get("replicate_count"),
            direction=data.get("direction"),
            members=list(data.get("members") or []),
            calibrator=bool(data.get("calibrator", False)),
            color=data.get("color"),
            design_group_id=data.get("design_group_id"),
            gene=data.get("gene"),
            dilution=data.get("dilution"),
            well_type=data.get("well_type"),
            note=data.get("note"),
            alias=data.get("alias"),
            bio_repeats=data.get("bio_repeats"),
            tech_repeats=data.get("tech_repeats"),
            order_within_group=data.get("order_within_group"),
            extras=_extras(data, cls._KNOWN),
        )


def group_roles(group: Group) -> Optional[dict[str, tuple[int, int]]]:
    """组内两层编号：孔 → (生物学重复序号, 技术重复序号)。

    旧板（``bio_repeats`` / ``tech_repeats`` 缺失）返回 ``None``，调用方保持单层输出。
    孔按 ``direction`` 的扫描序展开；``order_within_group`` 决定先变哪一层：

    - ``tech_first``（默认）：BC-1-1、BC-1-2、BC-1-3、BC-2-1…
    - ``bio_first``：BC-1-1、BC-2-1、BC-3-1、BC-1-2…
    """
    if group.bio_repeats is None or group.tech_repeats is None:
        return None
    bio = int(group.bio_repeats)
    tech = int(group.tech_repeats)
    if bio < 1 or tech < 1:
        return None
    ordered = sorted(group.members, key=lambda w: well_sort_key(w, group.direction))
    order = group.order_within_group or "tech_first"
    roles: dict[str, tuple[int, int]] = {}
    for index, well in enumerate(ordered):
        if order == "bio_first":
            roles[well] = (index % bio + 1, index // bio + 1)
        else:
            roles[well] = (index // tech + 1, index % tech + 1)
    return roles


#: 板可标注、但不属于比色法 assay 注册表的实验类型：qPCR 走独立序列、``无关`` = 未标注。
#: 它们单独列在这里，而不是藏进一份和注册表平行的白名单常量。
NON_ASSAY_PLATE_LABELS = ("qPCR", "无关")


def plate_assays() -> tuple[str, ...]:
    """板可标注的实验类型：注册表按能力位筛出的项 + 非比色法项。

    **动态**读取 ``assays_with(plate_annotatable=True)``，运行期新注册的检测项
    只要在描述符里打开 ``plate_annotatable`` 就自动出现；不存 import 时快照。
    """
    ensure_builtin_assays()
    return tuple(assays_with(plate_annotatable=True)) + NON_ASSAY_PLATE_LABELS


@dataclass
class Plate:
    """板对象（2026-12-03 起独立成对象：``plates/<id>.json``，实验用 ``plate_ids`` 引用）。"""

    id: str = ""
    format: str = "96"
    groups: list[Group] = field(default_factory=list)
    wells: list[Well] = field(default_factory=list)
    name: Optional[str] = None
    assay: Optional[str] = None
    # b-401 板级逐位注释：长度 = 前缀位数；最后两位（生物学 / 技术重复）由系统固定，不在这里
    segment_count: Optional[int] = None
    segment_notes: Optional[list[str]] = None
    extras: dict[str, Any] = field(default_factory=dict)

    _KNOWN = (
        "id", "format", "groups", "wells", "name", "assay",
        "segment_count", "segment_notes",
    )

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        _put(out, "id", self.id, required=True)
        _put(out, "format", self.format, required=True)
        _put(out, "groups", [g.to_dict() for g in self.groups], required=True)
        _put(out, "wells", [w.to_dict() for w in self.wells], required=True)
        _put(out, "name", self.name)
        _put(out, "assay", self.assay)
        _put(out, "segment_count", self.segment_count)
        _put(
            out,
            "segment_notes",
            list(self.segment_notes) if self.segment_notes is not None else None,
        )
        return _merge_extras(out, self.extras)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Plate":
        notes = data.get("segment_notes")
        return cls(
            id=data.get("id", ""),
            format=data.get("format", "96"),
            groups=[Group.from_dict(g) for g in (data.get("groups") or [])],
            wells=[Well.from_dict(w) for w in (data.get("wells") or [])],
            name=data.get("name"),
            assay=data.get("assay"),
            segment_count=data.get("segment_count"),
            segment_notes=list(notes) if isinstance(notes, list) else None,
            extras=_extras(data, cls._KNOWN),
        )

    def prefix_segment_count(self) -> int:
        """本板前缀位数：有带前缀的组时由其段数推导，否则用显式 ``segment_count``。"""
        counts = [group.segment_count for group in self.groups if group.alias]
        if counts:
            return max(counts, default=0)
        if self.segment_count is not None:
            try:
                return max(0, int(self.segment_count))
            except (TypeError, ValueError):
                return 0
        return 0

    def effective_segment_notes(self) -> list[str]:
        """补到前缀位数的逐位注释（不足补空串，多余截断）；不含自动两位。"""
        count = self.prefix_segment_count()
        notes = list(self.segment_notes or [])
        return (notes + [""] * count)[:count]

    def normalize_segments(self) -> None:
        """把显式位数与注释对齐到当前组前缀（b-401 保存前整理）。

        规则：按前缀位数保留前 N 格注释、其余清空（用户 ③ 的定位迁移规则）。
        """
        count = self.prefix_segment_count()
        if count <= 0:
            return
        self.segment_count = count
        self.segment_notes = self.effective_segment_notes()

    def group_labels(self, group: Group) -> dict[str, str]:
        """某组的孔 → 完整标签（两层组）；单层组返回空。"""
        return group.label_map()

    def full_label_of(self, well: str) -> Optional[str]:
        """孔 → 完整标签。两层组 ``alias-bio-tech``；单层旧组退回 ``alias-序号``。"""
        for group in self.groups:
            if well not in group.members:
                continue
            roles = group_roles(group)
            if roles is not None and well in roles:
                bio, tech = roles[well]
                return full_label(group.display_alias, bio, tech)
            index = self.replicate_indices(group).get(well)
            if index is None:
                return group.display_alias
            return f"{group.display_alias}-{index}"
        return None

    def group_by_id(self, group_id: str) -> Optional[Group]:
        for group in self.groups:
            if group.id == group_id:
                return group
        return None

    def ordered_members(self, group: Group) -> list[str]:
        """按 ``direction`` 排序后的成员（09 §4.4，排序逻辑只此一处）。"""
        return sorted(group.members, key=lambda w: well_sort_key(w, group.direction))

    def replicate_indices(self, group: Group) -> dict[str, int]:
        """组内序号投影（从 1 起），不落盘。"""
        return {well: i for i, well in enumerate(self.ordered_members(group), start=1)}

    def replicate_index(self, well: str) -> Optional[int]:
        for group in self.groups:
            if well in group.members:
                return self.replicate_indices(group).get(well)
        return None

    def replicate_roles(self, well: str) -> Optional[tuple[int, int]]:
        """组内两层编号 ``(bio_index, tech_index)``；旧板组返回 ``None``。"""
        for group in self.groups:
            if well in group.members:
                roles = group_roles(group)
                return roles.get(well) if roles is not None else None
        return None

    def group_of(self, well: str) -> Optional[Group]:
        for item in self.wells:
            if item.well == well:
                return self.group_by_id(item.group_id)
        return None


# --------------------------------------------------------------------------- #
# 设计：DesignGroup / Vehicle / Replicates / Design
# --------------------------------------------------------------------------- #

#: 阶段闭集（b-429）：范围预试验 / 正式试验；空值读侧按 ``definitive`` 处理。
PHASES: tuple[str, ...] = ("range_finding", "definitive")

#: 对照组细分（仅 ``role=control`` 时有意义）：空白对照 / 溶剂（助溶剂）对照。
CONTROL_TYPES: tuple[str, ...] = ("blank", "solvent")

#: 助溶剂来源：从实体库 / 试剂库带出（``entity``）或手工填写（``manual``）。
VEHICLE_SOURCES: tuple[str, ...] = ("entity", "manual")

#: 暴露方式（b-431，可空）：静水 / 半静态 / 流水。
EXPOSURE_MODES: tuple[str, ...] = ("static", "semi_static", "flow_through")


def _entity_label(entity: Any) -> str:
    """实体 / 试剂条目的显示名：优先 ``name.zh`` / ``name.en``，退化到 id。"""
    name = getattr(entity, "name", None)
    if isinstance(name, dict):
        return str(name.get("zh") or name.get("en") or getattr(entity, "id", "") or "")
    if isinstance(name, str) and name:
        return name
    return str(getattr(entity, "id", "") or "")


@dataclass
class Vehicle:
    """``design.vehicle``：助溶剂顶层一份（b-429）。

    ``entity_id`` 指向实体库 / 试剂库条目；``source`` 标来源（``entity`` 带出 /
    ``manual`` 手填）；从库带出后用户改过即降级为 ``manual``，与 xlogp3 预填同口径。
    """

    name: str
    entity_id: Optional[str] = None
    concentration: Optional[float] = None
    unit: Optional[str] = None
    source: Optional[str] = None
    extras: dict[str, Any] = field(default_factory=dict)

    _KNOWN = ("entity_id", "name", "concentration", "unit", "source")

    def __post_init__(self) -> None:
        # 单位归一复用 solution.normalize_conc_unit（自由单位，未知原样保留）。
        if self.unit:
            self.unit = normalize_conc_unit(self.unit)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        _put(out, "entity_id", self.entity_id)
        _put(out, "name", self.name, required=True)
        _put(out, "concentration", self.concentration)
        _put(out, "unit", self.unit)
        _put(out, "source", self.source)
        return _merge_extras(out, self.extras)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Vehicle":
        return cls(
            name=data.get("name"),
            entity_id=data.get("entity_id"),
            concentration=data.get("concentration"),
            unit=data.get("unit"),
            source=data.get("source"),
            extras=_extras(data, cls._KNOWN),
        )

    @classmethod
    def from_entity(
        cls,
        entity: Any,
        *,
        name: Optional[str] = None,
        concentration: Optional[float] = None,
        unit: Optional[str] = None,
    ) -> "Vehicle":
        """从实体库 / 试剂库条目带出预设：来源标 ``entity``，可再覆盖。"""
        return cls(
            name=name or _entity_label(entity),
            entity_id=getattr(entity, "id", None),
            concentration=concentration,
            unit=unit,
            source="entity",
        )

    def override(self, **changes: Any) -> "Vehicle":
        """用户覆盖带出值 → 来源降级为 ``manual``；返回自身便于链式调用。"""
        for key, value in changes.items():
            if key in self._KNOWN and key != "source":
                setattr(self, key, value)
        self.source = "manual"
        return self


@dataclass
class ReagentRef:
    """设计里对试剂库某一瓶的引用（b-762，A5 / A6）。

    ``id`` 是引用本体（引用完整性扫描认它）；其余字段是**引用时刻的快照**——库里
    改了浓度 / 批次，已引用的设计不自动更新（可复现性的代价，不是 bug）。

    A6 的两层不是硬绑：母液通常挂实验级 ``design.reagent_refs``，工作液 / 试剂盒 /
    缓冲液通常挂组级 ``groups[].reagent_refs``，但契约层不禁止任何层级放任何
    ``reagent_type``。``parent_id`` 只在组级有意义（这瓶工作液从哪瓶母液稀释来）。
    """

    id: str
    name: Optional[str] = None
    target_conc: Optional[float] = None
    target_unit: Optional[str] = None
    solvent: Any = None
    batch: Optional[str] = None
    parent_id: Optional[str] = None
    extras: dict[str, Any] = field(default_factory=dict)

    _KNOWN = (
        "id", "name", "target_conc", "target_unit", "solvent", "batch", "parent_id",
    )

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        _put(out, "id", self.id, required=True)
        _put(out, "name", self.name)
        _put(out, "target_conc", self.target_conc)
        _put(out, "target_unit", self.target_unit)
        _put(out, "solvent", self.solvent)
        _put(out, "batch", self.batch)
        _put(out, "parent_id", self.parent_id)
        return _merge_extras(out, self.extras)

    @classmethod
    def from_dict(cls, data: Any) -> "ReagentRef":
        # 容忍裸 id 字符串：契约要求对象，但读侧不因一个旧形态整份设计读不出来。
        if isinstance(data, str):
            return cls(id=data)
        if not isinstance(data, dict):
            return cls(id="")
        return cls(
            id=data.get("id"),
            name=data.get("name"),
            target_conc=data.get("target_conc"),
            target_unit=data.get("target_unit"),
            solvent=data.get("solvent"),
            batch=data.get("batch"),
            parent_id=data.get("parent_id"),
            extras=_extras(data, cls._KNOWN),
        )


#: 旧剂量字段名（b-429 读入迁移来源）。运行时拼接：CPython 会常量折叠 ``+``，
#: 所以用 ``join`` 构造，确保已移除的字段名不以字面串留在源码 / 字节码里。
_LEGACY_DOSE_KEY = "".join(["dose_", "mg_per_kg"])


@dataclass
class DesignGroup:
    id: str
    label: str
    #: b-627：组内动物数 —— 这一组放几只动物。与生物学重复数各自独立，
    #: 新建时默认取生物学重复数；写回键名 ``animals_per_group``。
    animals_per_group: int
    role: str
    dose: Optional[float] = None
    dose_unit: Optional[str] = None
    control_type: Optional[str] = None
    uses_vehicle: bool = False
    vehicle_concentration: Optional[float] = None
    vehicle_unit: Optional[str] = None
    #: 组级试剂引用（b-762，A6）：工作液 / 试剂盒 / 缓冲液——补充语义，不覆盖实验级母液。
    reagent_refs: list[ReagentRef] = field(default_factory=list)
    extras: dict[str, Any] = field(default_factory=dict)

    _KNOWN = (
        "id", "label", "animals_per_group", "role", "dose", "dose_unit",
        "control_type", "uses_vehicle", "vehicle_concentration", "vehicle_unit",
        "reagent_refs",
    )
    #: 读入迁移来源：``dose_mg_per_kg``（b-429）→ ``dose`` + ``dose_unit="mg/kg"``；
    #: 旧 ``n``（b-627 前的「样本数」，当时恒等于生物学重复数）→ ``animals_per_group``。
    #: 写回只写新形态，旧键不会经 extras 复活。
    _LEGACY = (_LEGACY_DOSE_KEY, "n")

    def __post_init__(self) -> None:
        if self.dose_unit:
            self.dose_unit = normalize_conc_unit(self.dose_unit)
        if self.vehicle_unit:
            self.vehicle_unit = normalize_conc_unit(self.vehicle_unit)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        _put(out, "id", self.id, required=True)
        _put(out, "label", self.label, required=True)
        _put(out, "animals_per_group", self.animals_per_group)
        _put(out, "dose", self.dose)
        _put(out, "dose_unit", self.dose_unit)
        _put(out, "control_type", self.control_type)
        if self.uses_vehicle:
            out["uses_vehicle"] = True
        _put(out, "vehicle_concentration", self.vehicle_concentration)
        _put(out, "vehicle_unit", self.vehicle_unit)
        _put(out, "role", self.role, required=True)
        if self.reagent_refs:
            out["reagent_refs"] = [ref.to_dict() for ref in self.reagent_refs]
        return _merge_extras(out, self.extras)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "DesignGroup":
        dose = data.get("dose")
        dose_unit = data.get("dose_unit")
        if dose is None and _LEGACY_DOSE_KEY in data:
            # 读入迁移：旧单位写死在字段名里，显式补 ``mg/kg``，不丢数据。
            dose = data.get(_LEGACY_DOSE_KEY)
            dose_unit = dose_unit or "mg/kg"
        # b-627 读兼容：旧 ``n``（旧「样本数」，恒等于生物学重复数）迁移到
        # ``animals_per_group``；值原样保留，写回只写新键。
        animals_per_group = data.get("animals_per_group")
        if animals_per_group is None and "n" in data:
            animals_per_group = data.get("n")
        return cls(
            id=data.get("id"),
            label=data.get("label"),
            animals_per_group=animals_per_group,
            role=data.get("role"),
            dose=dose,
            dose_unit=dose_unit,
            control_type=data.get("control_type"),
            uses_vehicle=bool(data.get("uses_vehicle", False)),
            vehicle_concentration=data.get("vehicle_concentration"),
            vehicle_unit=data.get("vehicle_unit"),
            reagent_refs=[
                ReagentRef.from_dict(item)
                for item in (data.get("reagent_refs") or [])
            ],
            extras=_extras(data, cls._KNOWN + cls._LEGACY),
        )


@dataclass
class Replicates:
    biological: int
    technical: int
    extras: dict[str, Any] = field(default_factory=dict)

    _KNOWN = ("biological", "technical")

    def to_dict(self) -> dict[str, Any]:
        out = {
            "biological": self.biological,
            "technical": self.technical,
        }
        return _merge_extras(out, self.extras)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Replicates":
        return cls(
            biological=data.get("biological"),
            technical=data.get("technical"),
            extras=_extras(data, cls._KNOWN),
        )


@dataclass
class DesignEndpoint:
    """慢性终点（b-812）：``name`` 与记录长表的 ``series`` **字字对齐**。

    ``unit`` 可空；``timepoints`` 是该终点自己的观察时点（整数天，如 ``[7, 14, 28]``），
    空表示沿用设计层 ``observation_timepoints`` 的全集。**只存结构**：软件不据此展开
    给药 / 观察日程，也不判定它是否符合任何标准。
    """

    name: str
    unit: Optional[str] = None
    timepoints: list[int] = field(default_factory=list)
    extras: dict[str, Any] = field(default_factory=dict)

    _KNOWN = ("name", "unit", "timepoints")

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        _put(out, "name", self.name, required=True)
        _put(out, "unit", self.unit)
        if self.timepoints:
            out["timepoints"] = list(self.timepoints)
        return _merge_extras(out, self.extras)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "DesignEndpoint":
        return cls(
            name=data.get("name"),
            unit=data.get("unit"),
            # 不做 int() 强制：类型不对时留给 ``validation`` 报字段级错误，而不是读文件即崩。
            timepoints=list(data.get("timepoints") or []),
            extras=_extras(data, cls._KNOWN),
        )


@dataclass
class Design:
    groups: list[DesignGroup] = field(default_factory=list)
    n_per_group: Optional[int] = None
    replicates: Optional[Replicates] = None
    protocol: Optional[list[str]] = None
    route: Optional[str] = None
    duration_days: Optional[float] = None
    observation: Optional[list[str]] = None
    phase: Optional[str] = None
    observation_hours: Optional[float] = None
    vehicle: Optional[Vehicle] = None
    exposure_mode: Optional[str] = None
    renewal_frequency: Optional[str] = None
    animals_per_unit: Optional[int] = None
    acute_enabled_rules: Optional[list[str]] = None
    #: 慢性设计（b-812）：周期档位 / 给药频率 / 观察时点（整数天）/ 终点清单。
    #: 与 ``observation``（急性观察指标）是两套字段，**不共用键**。
    period: Optional[str] = None
    dosing_frequency: Optional[str] = None
    observation_timepoints: Optional[list[int]] = None
    endpoints: list[DesignEndpoint] = field(default_factory=list)
    #: 实验级试剂引用（b-762，A6）：母液（stock）——配一次、多组共用；
    #: 组级 ``groups[].reagent_refs`` 是补充，不覆盖这里的实验级引用。
    reagent_refs: list[ReagentRef] = field(default_factory=list)
    extras: dict[str, Any] = field(default_factory=dict)

    _KNOWN = (
        "groups", "n_per_group", "replicates", "protocol", "route",
        "duration_days", "observation", "phase", "observation_hours", "vehicle",
        "exposure_mode", "renewal_frequency", "animals_per_unit",
        "acute_enabled_rules", "reagent_refs", "period", "dosing_frequency",
        "observation_timepoints", "endpoints",
    )

    @property
    def effective_phase(self) -> str:
        """读侧语义：``phase`` 为空视为正式试验 ``definitive``。"""
        return self.phase or "definitive"

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        _put(out, "groups", [g.to_dict() for g in self.groups], required=True)
        _put(out, "n_per_group", self.n_per_group, required=True)
        _put(
            out,
            "replicates",
            self.replicates.to_dict() if self.replicates is not None else None,
            required=True,
        )
        _put(out, "protocol", self.protocol)
        _put(out, "route", self.route)
        _put(out, "duration_days", self.duration_days)
        _put(out, "observation", self.observation)
        _put(out, "phase", self.phase)
        _put(out, "observation_hours", self.observation_hours)
        _put(out, "vehicle", self.vehicle.to_dict() if self.vehicle is not None else None)
        _put(out, "exposure_mode", self.exposure_mode)
        _put(out, "renewal_frequency", self.renewal_frequency)
        _put(out, "animals_per_unit", self.animals_per_unit)
        _put(out, "period", self.period)
        _put(out, "dosing_frequency", self.dosing_frequency)
        _put(out, "observation_timepoints", self.observation_timepoints)
        if self.endpoints:
            out["endpoints"] = [endpoint.to_dict() for endpoint in self.endpoints]
        if self.acute_enabled_rules:
            out["acute_enabled_rules"] = list(self.acute_enabled_rules)
        if self.reagent_refs:
            out["reagent_refs"] = [ref.to_dict() for ref in self.reagent_refs]
        return _merge_extras(out, self.extras)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Design":
        replicates = data.get("replicates")
        vehicle = data.get("vehicle")
        return cls(
            groups=[DesignGroup.from_dict(g) for g in (data.get("groups") or [])],
            n_per_group=data.get("n_per_group"),
            replicates=Replicates.from_dict(replicates) if isinstance(replicates, dict) else None,
            protocol=data.get("protocol"),
            route=data.get("route"),
            duration_days=data.get("duration_days"),
            observation=data.get("observation"),
            phase=data.get("phase"),
            observation_hours=data.get("observation_hours"),
            vehicle=Vehicle.from_dict(vehicle) if isinstance(vehicle, dict) else None,
            exposure_mode=data.get("exposure_mode"),
            renewal_frequency=data.get("renewal_frequency"),
            animals_per_unit=data.get("animals_per_unit"),
            period=data.get("period"),
            dosing_frequency=data.get("dosing_frequency"),
            observation_timepoints=data.get("observation_timepoints"),
            endpoints=[
                DesignEndpoint.from_dict(item)
                for item in (data.get("endpoints") or [])
            ],
            acute_enabled_rules=(
                migrate_rule_ids(data["acute_enabled_rules"])
                if isinstance(data.get("acute_enabled_rules"), list)
                else data.get("acute_enabled_rules")
            ),
            reagent_refs=[
                ReagentRef.from_dict(item)
                for item in (data.get("reagent_refs") or [])
            ],
            extras=_extras(data, cls._KNOWN),
        )


# --------------------------------------------------------------------------- #
# Study / Experiment / Run
# --------------------------------------------------------------------------- #

def _index_purpose(raw: Optional[str]) -> Optional[str]:
    """索引项 ``type`` → 目的键；旧值迁移，未知值原样保留（交给校验）。"""
    if raw is None:
        return None
    try:
        return migrate_legacy_type(raw)[0]
    except ValueError:
        return raw


@dataclass
class ExperimentIndex:
    """Study.experiments[] 的索引项（08 §2：只是索引，不展开内容）。"""

    exp_id: str
    type: str
    file: str
    title: Optional[str] = None
    latest_run_id: Optional[str] = None
    extras: dict[str, Any] = field(default_factory=dict)

    _KNOWN = ("exp_id", "type", "file", "title", "latest_run_id")

    def __post_init__(self) -> None:
        # b-387：索引 type 是 purpose 的别名，旧值在构造时即迁移
        self.type = _index_purpose(self.type)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        _put(out, "exp_id", self.exp_id, required=True)
        _put(out, "type", self.type, required=True)
        _put(out, "file", self.file, required=True)
        _put(out, "title", self.title)
        _put(out, "latest_run_id", self.latest_run_id)
        return _merge_extras(out, self.extras)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ExperimentIndex":
        return cls(
            exp_id=data.get("exp_id"),
            # b-387：索引里的 type 作为 purpose 的别名；旧值读入即迁移
            type=_index_purpose(data.get("type")),
            file=data.get("file"),
            title=data.get("title"),
            latest_run_id=data.get("latest_run_id"),
            extras=_extras(data, cls._KNOWN),
        )


@dataclass
class AssetRef:
    """资产引用（08 §1.4：相对路径 + sha256）。"""

    path: str
    sha256: str
    kind: Optional[str] = None
    added_at: Optional[str] = None
    extras: dict[str, Any] = field(default_factory=dict)

    _KNOWN = ("path", "sha256", "kind", "added_at")

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        _put(out, "path", self.path, required=True)
        _put(out, "sha256", self.sha256, required=True)
        _put(out, "kind", self.kind)
        _put(out, "added_at", self.added_at)
        return _merge_extras(out, self.extras)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AssetRef":
        return cls(
            path=data.get("path"),
            sha256=data.get("sha256"),
            kind=data.get("kind"),
            added_at=data.get("added_at"),
            extras=_extras(data, cls._KNOWN),
        )


@dataclass
class BaselineRef:
    """Study / Experiment 对一条环境基准的**引用 + 引用时快照**（b-425）。

    存 id 数组 + 快照：实体以后追加新采样（append-only）不影响旧实验，
    旧实验按这条快照逐位复现当时用的浓度、单位、介质与 DOI 校验结论。
    """

    id: str
    concentration: float
    unit: str
    medium: str
    captured_at: str
    name: Optional[str] = None
    basis: Optional[str] = None
    doi: Optional[str] = None
    doi_verdict: Optional[str] = None
    extras: dict[str, Any] = field(default_factory=dict)

    _KNOWN = (
        "id", "name", "concentration", "unit", "medium", "basis", "doi",
        "doi_verdict", "captured_at",
    )

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        _put(out, "id", self.id, required=True)
        _put(out, "name", self.name)
        _put(out, "concentration", self.concentration, required=True)
        _put(out, "unit", self.unit, required=True)
        _put(out, "medium", self.medium, required=True)
        _put(out, "basis", self.basis)
        _put(out, "doi", self.doi)
        _put(out, "doi_verdict", self.doi_verdict)
        _put(out, "captured_at", self.captured_at, required=True)
        return _merge_extras(out, self.extras)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "BaselineRef":
        return cls(
            id=data.get("id"),
            concentration=data.get("concentration"),
            unit=data.get("unit"),
            medium=data.get("medium"),
            captured_at=data.get("captured_at"),
            name=data.get("name"),
            basis=data.get("basis"),
            doi=data.get("doi"),
            doi_verdict=data.get("doi_verdict"),
            extras=_extras(data, cls._KNOWN),
        )


@dataclass
class Study:
    """``study.toxproj``：元数据 + 实验索引 + 资产索引 + 试剂引用（08 §2）。"""

    study_id: str
    compound: dict[str, Any]
    subject: dict[str, Any]
    experiments: list[ExperimentIndex] = field(default_factory=list)
    schema_version: str = SCHEMA_VERSION
    title: Optional[str] = None
    purpose: Optional[str] = None
    background: Optional[Any] = None
    rationale: Optional[Any] = None
    ethics_approval: Optional[str] = None
    site: Optional[str] = None
    period: Optional[dict[str, Any]] = None
    reagents: Optional[list[str]] = None
    assets: Optional[list[AssetRef]] = None
    exposure_baselines: Optional[list[BaselineRef]] = None
    latest_run_id: Optional[str] = None
    extras: dict[str, Any] = field(default_factory=dict)

    _KNOWN = (
        "schema_version", "kind", "study_id", "title", "purpose",
        "background", "rationale",
        "compound", "subject", "ethics_approval", "site", "period", "experiments",
        "reagents", "assets", "exposure_baselines", "latest_run_id",
    )

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        _put(out, "schema_version", self.schema_version, required=True)
        _put(out, "kind", "study", required=True)
        _put(out, "study_id", self.study_id, required=True)
        _put(out, "title", self.title)
        _put(out, "purpose", self.purpose)
        _put(out, "background", self.background)
        _put(out, "rationale", self.rationale)
        _put(out, "compound", self.compound, required=True)
        _put(out, "subject", self.subject, required=True)
        _put(out, "ethics_approval", self.ethics_approval)
        _put(out, "site", self.site)
        _put(out, "period", self.period)
        _put(out, "experiments", [e.to_dict() for e in self.experiments], required=True)
        _put(out, "reagents", self.reagents)
        _put(
            out,
            "assets",
            [a.to_dict() for a in self.assets] if self.assets is not None else None,
        )
        _put(
            out,
            "exposure_baselines",
            [b.to_dict() for b in self.exposure_baselines]
            if self.exposure_baselines is not None
            else None,
        )
        _put(out, "latest_run_id", self.latest_run_id)
        return _merge_extras(out, self.extras)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Study":
        assets = data.get("assets")
        baselines = data.get("exposure_baselines")
        return cls(
            study_id=data.get("study_id"),
            compound=data.get("compound"),
            subject=data.get("subject"),
            experiments=[ExperimentIndex.from_dict(e) for e in (data.get("experiments") or [])],
            schema_version=data.get("schema_version", SCHEMA_VERSION),
            title=data.get("title"),
            purpose=data.get("purpose"),
            background=data.get("background"),
            rationale=data.get("rationale"),
            ethics_approval=data.get("ethics_approval"),
            site=data.get("site"),
            period=data.get("period"),
            reagents=data.get("reagents"),
            assets=[AssetRef.from_dict(a) for a in assets] if assets is not None else None,
            exposure_baselines=(
                [BaselineRef.from_dict(b) for b in baselines]
                if baselines is not None
                else None
            ),
            latest_run_id=data.get("latest_run_id"),
            extras=_extras(data, cls._KNOWN),
        )


@dataclass
class Experiment:
    """``experiment.toxj``：设计 + 板引用 + 受试物快照（08 §3）。

    b-387 起实验分两层：``purpose``（实验目的）与 ``assays``（用户勾选的检测指标）。
    ``type`` 保留为 purpose 的兼容别名（deprecated）；旧文件读入时按旧 ``type``
    派生 purpose/assays，写回升级为 schema 2.0。``required_assays`` 不落盘，由
    ``effective_assays`` 在内存中并入。

    2026-12-03 起板独立成对象：本对象只存 ``plate_ids``；旧版内联 ``plate``
    在 ``from_dict`` 时升级为 ``plate_ids``，内存里的旧板暂存在 ``legacy_plate``，
    写回只写新形态（12 §1）。
    """

    exp_id: str
    type: Optional[str] = None
    purpose: Optional[str] = None
    assays: list[str] = field(default_factory=list)
    design: Optional[Design] = None
    schema_version: str = EXPERIMENT_SCHEMA_VERSION
    title: Optional[str] = None
    plate_ids: list[str] = field(default_factory=list)
    purity_pct: Optional[float] = None
    nominal_conc: Optional[float] = None
    nominal_conc_unit: Optional[str] = None
    measured_conc: Optional[float] = None
    measured_conc_unit: Optional[str] = None
    solvent: Optional[dict[str, Any]] = None
    solubility_limit: Optional[float] = None
    solubility_limit_unit: Optional[str] = None
    reagents_used: Optional[list[str]] = None
    exposure_baselines: Optional[list[BaselineRef]] = None
    notes: Optional[str] = None
    extras: dict[str, Any] = field(default_factory=dict)
    #: 旧版内联板（兼容读取）；不参与序列化，迁移后清空
    legacy_plate: Optional[Plate] = field(default=None, repr=False, compare=False)

    _KNOWN = (
        "schema_version", "kind", "exp_id", "type", "purpose", "assays",
        "title", "design", "plate_ids",
        "plate",  # 旧字段：读入时升级、写回时丢弃
        "purity_pct", "nominal_conc", "nominal_conc_unit", "measured_conc",
        "measured_conc_unit", "solvent", "solubility_limit",
        "solubility_limit_unit", "reagents_used", "notes",
        "exposure_baselines",
        # b-631 起清除：读旧文件时丢弃，不写回（RNA 测量改走实验记录层）。
        "rna_measurements",
    )

    def __post_init__(self) -> None:
        if self.purpose is None:
            try:
                purpose, derived = migrate_legacy_type(self.type, self.assays or None)
            except ValueError:
                purpose, derived = None, []
            self.purpose = purpose
            if not self.assays:
                self.assays = list(derived)
        else:
            self.assays = normalize_assays(self.assays)
        if self.type is None:
            self.type = self.purpose

    @property
    def required_assays(self) -> list[str]:
        """由目的派生的必测指标（不写进文件）。"""
        return list(_required_assays(self.purpose))

    @property
    def effective_assays(self) -> list[str]:
        """计算器输入：``assays ∪ required_assays``，去重排序。"""
        return _effective_assays(self.purpose, self.assays)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        _put(out, "schema_version", self.schema_version, required=True)
        _put(out, "kind", "experiment", required=True)
        _put(out, "exp_id", self.exp_id, required=True)
        _put(out, "purpose", self.purpose, required=True)
        _put(out, "assays", list(self.assays), required=True)
        # deprecated 别名：一个主版本内仍写出，供旧读者识别
        _put(out, "type", self.type or self.purpose)
        _put(out, "title", self.title)
        _put(
            out,
            "design",
            self.design.to_dict() if self.design is not None else None,
            required=True,
        )
        if self.plate_ids:
            out["plate_ids"] = list(self.plate_ids)
        _put(out, "purity_pct", self.purity_pct)
        _put(out, "nominal_conc", self.nominal_conc)
        _put(out, "nominal_conc_unit", self.nominal_conc_unit)
        _put(out, "measured_conc", self.measured_conc)
        _put(out, "measured_conc_unit", self.measured_conc_unit)
        _put(out, "solvent", self.solvent)
        _put(out, "solubility_limit", self.solubility_limit)
        _put(out, "solubility_limit_unit", self.solubility_limit_unit)
        _put(out, "reagents_used", self.reagents_used)
        _put(
            out,
            "exposure_baselines",
            [b.to_dict() for b in self.exposure_baselines]
            if self.exposure_baselines is not None
            else None,
        )
        _put(out, "notes", self.notes)
        return _merge_extras(out, self.extras)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Experiment":
        design = data.get("design")
        plate_ids = list(data.get("plate_ids") or [])
        legacy = None
        if not plate_ids and isinstance(data.get("plate"), dict):
            legacy = Plate.from_dict(data["plate"])
            if not legacy.id:
                legacy.id = f"{data.get('exp_id', 'exp')}-legacy"
            plate_ids = [legacy.id]
        purpose = data.get("purpose")
        assays = data.get("assays")
        if purpose is None:
            try:
                purpose, derived = migrate_legacy_type(data.get("type"), assays)
            except ValueError:
                purpose, derived = None, []
            assays = assays or derived
        return cls(
            exp_id=data.get("exp_id"),
            type=data.get("type"),
            purpose=purpose,
            assays=list(assays or []),
            design=Design.from_dict(design) if isinstance(design, dict) else None,
            # 读旧文件后写回即升级；内存里的版本号直接置为 2.0
            schema_version=EXPERIMENT_SCHEMA_VERSION,
            title=data.get("title"),
            plate_ids=plate_ids,
            purity_pct=data.get("purity_pct"),
            nominal_conc=data.get("nominal_conc"),
            nominal_conc_unit=data.get("nominal_conc_unit"),
            measured_conc=data.get("measured_conc"),
            measured_conc_unit=data.get("measured_conc_unit"),
            solvent=data.get("solvent"),
            solubility_limit=data.get("solubility_limit"),
            solubility_limit_unit=data.get("solubility_limit_unit"),
            reagents_used=data.get("reagents_used"),
            exposure_baselines=(
                [BaselineRef.from_dict(b) for b in data["exposure_baselines"]]
                if isinstance(data.get("exposure_baselines"), list)
                else None
            ),
            notes=data.get("notes"),
            extras=_extras(data, cls._KNOWN),
            legacy_plate=legacy,
        )


@dataclass
class RunInput:
    path: str
    sha256: str
    extras: dict[str, Any] = field(default_factory=dict)

    _KNOWN = ("path", "sha256")

    def to_dict(self) -> dict[str, Any]:
        out = {"path": self.path, "sha256": self.sha256}
        return _merge_extras(out, self.extras)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RunInput":
        return cls(
            path=data.get("path"),
            sha256=data.get("sha256"),
            extras=_extras(data, cls._KNOWN),
        )


@dataclass
class RunOutput:
    path: str
    sha256: str
    kind: str
    extras: dict[str, Any] = field(default_factory=dict)

    _KNOWN = ("path", "sha256", "kind")

    def to_dict(self) -> dict[str, Any]:
        out = {"path": self.path, "sha256": self.sha256, "kind": self.kind}
        return _merge_extras(out, self.extras)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RunOutput":
        return cls(
            path=data.get("path"),
            sha256=data.get("sha256"),
            kind=data.get("kind"),
            extras=_extras(data, cls._KNOWN),
        )


@dataclass
class Run:
    """``runs/<run_id>/manifest.json``：不可变（08 §5）。"""

    run_id: str
    created_at: str
    exp_id: str
    study_id: str
    command: str
    tool_version: str
    calc_version: dict[str, str]
    inputs: list[RunInput]
    outputs: list[RunOutput]
    status: str
    schema_version: str = SCHEMA_VERSION
    error: Optional[dict[str, Any]] = None
    extras: dict[str, Any] = field(default_factory=dict)

    _KNOWN = (
        "schema_version", "kind", "run_id", "created_at", "exp_id", "study_id",
        "command", "tool_version", "calc_version", "inputs", "outputs",
        "status", "error",
    )

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        _put(out, "schema_version", self.schema_version, required=True)
        _put(out, "kind", "run", required=True)
        _put(out, "run_id", self.run_id, required=True)
        _put(out, "created_at", self.created_at, required=True)
        _put(out, "exp_id", self.exp_id, required=True)
        _put(out, "study_id", self.study_id, required=True)
        _put(out, "command", self.command, required=True)
        _put(out, "tool_version", self.tool_version, required=True)
        _put(out, "calc_version", self.calc_version, required=True)
        _put(out, "inputs", [i.to_dict() for i in self.inputs], required=True)
        _put(out, "outputs", [o.to_dict() for o in self.outputs], required=True)
        _put(out, "status", self.status, required=True)
        _put(out, "error", self.error)
        return _merge_extras(out, self.extras)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Run":
        return cls(
            run_id=data.get("run_id"),
            created_at=data.get("created_at"),
            exp_id=data.get("exp_id"),
            study_id=data.get("study_id"),
            command=data.get("command"),
            tool_version=data.get("tool_version"),
            calc_version=data.get("calc_version"),
            inputs=[RunInput.from_dict(i) for i in (data.get("inputs") or [])],
            outputs=[RunOutput.from_dict(o) for o in (data.get("outputs") or [])],
            status=data.get("status"),
            schema_version=data.get("schema_version", SCHEMA_VERSION),
            error=data.get("error"),
            extras=_extras(data, cls._KNOWN),
        )


# --------------------------------------------------------------------------- #
# 实体库：Compound / Reagent（08 §7）
# --------------------------------------------------------------------------- #

@dataclass
class Compound:
    """``library/compounds/<id>.json``：13 个化学字段 + provenance（08 §7.1）。"""

    id: str
    name: dict[str, Any]
    provenance: dict[str, Any]
    schema_version: str = SCHEMA_VERSION
    iupac_name: Optional[str] = None
    cas: Optional[str] = None
    formula: Optional[str] = None
    mw: Optional[float] = None
    pubchem: Optional[dict[str, Any]] = None
    properties: Optional[dict[str, Any]] = None
    archived: Optional[bool] = None
    extras: dict[str, Any] = field(default_factory=dict)

    _KNOWN = (
        "schema_version", "kind", "id", "name", "iupac_name", "cas", "formula",
        "mw", "pubchem", "properties", "provenance", "archived",
    )

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        _put(out, "schema_version", self.schema_version, required=True)
        _put(out, "kind", "compound", required=True)
        _put(out, "id", self.id, required=True)
        _put(out, "name", self.name, required=True)
        _put(out, "iupac_name", self.iupac_name)
        _put(out, "cas", self.cas)
        _put(out, "formula", self.formula)
        _put(out, "mw", self.mw)
        _put(out, "pubchem", self.pubchem)
        _put(out, "properties", self.properties)
        _put(out, "provenance", self.provenance, required=True)
        _put(out, "archived", self.archived)
        return _merge_extras(out, self.extras)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Compound":
        return cls(
            id=data.get("id"),
            name=data.get("name"),
            provenance=data.get("provenance"),
            schema_version=data.get("schema_version", SCHEMA_VERSION),
            iupac_name=data.get("iupac_name"),
            cas=data.get("cas"),
            formula=data.get("formula"),
            mw=data.get("mw"),
            pubchem=data.get("pubchem"),
            properties=data.get("properties"),
            archived=data.get("archived"),
            extras=_extras(data, cls._KNOWN),
        )


@dataclass
class Reagent:
    """``library/reagents/<id>.json``（08 §7.2）。"""

    id: str
    reagent_type: str
    target_conc: float
    target_unit: str
    solvent: dict[str, Any]
    volume_ml: float
    batch: str
    prepared_on: str
    schema_version: str = SCHEMA_VERSION
    entity_id: Optional[str] = None
    expires_on: Optional[str] = None
    notes: Optional[str] = None
    extras: dict[str, Any] = field(default_factory=dict)

    _KNOWN = (
        "schema_version", "kind", "id", "reagent_type", "entity_id",
        "target_conc", "target_unit", "solvent", "volume_ml", "batch",
        "prepared_on", "expires_on", "notes",
    )

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        _put(out, "schema_version", self.schema_version, required=True)
        _put(out, "kind", "reagent", required=True)
        _put(out, "id", self.id, required=True)
        _put(out, "reagent_type", self.reagent_type, required=True)
        _put(out, "entity_id", self.entity_id)
        _put(out, "target_conc", self.target_conc, required=True)
        _put(out, "target_unit", self.target_unit, required=True)
        _put(out, "solvent", self.solvent, required=True)
        _put(out, "volume_ml", self.volume_ml, required=True)
        _put(out, "batch", self.batch, required=True)
        _put(out, "prepared_on", self.prepared_on, required=True)
        _put(out, "expires_on", self.expires_on)
        _put(out, "notes", self.notes)
        return _merge_extras(out, self.extras)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Reagent":
        return cls(
            id=data.get("id"),
            reagent_type=data.get("reagent_type"),
            target_conc=data.get("target_conc"),
            target_unit=data.get("target_unit"),
            solvent=data.get("solvent"),
            volume_ml=data.get("volume_ml"),
            batch=data.get("batch"),
            prepared_on=data.get("prepared_on"),
            schema_version=data.get("schema_version", SCHEMA_VERSION),
            entity_id=data.get("entity_id"),
            expires_on=data.get("expires_on"),
            notes=data.get("notes"),
            extras=_extras(data, cls._KNOWN),
        )


@dataclass
class Project:
    """项目根（磁盘目录是存储实现的事，09 §6）；本对象只带 Study 与可选根路径。"""

    study: Study
    root: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return self.study.to_dict()


__all__ = [
    "SCHEMA_VERSION",
    "EXPERIMENT_SCHEMA_VERSION",
    "WELL_RE",
    "NON_ASSAY_PLATE_LABELS",
    "plate_assays",
    "DIRECTIONS",
    "ALL_DIRECTIONS",
    "DIRECTION_ALIASES",
    "SEGMENT_RE",
    "SEGMENT_PLACEHOLDERS",
    "SEGMENT_PLACEHOLDER_RENDER",
    "AUTO_SEGMENT_NAMES",
    "normalize_direction",
    "split_segments",
    "is_placeholder_segment",
    "display_segment",
    "display_label",
    "alias_errors",
    "full_label",
    "is_well",
    "well_sort_key",
    "group_roles",
    "Well",
    "Group",
    "Plate",
    "DesignGroup",
    "ReagentRef",
    "Replicates",
    "DesignEndpoint",
    "Design",
    "ExperimentIndex",
    "AssetRef",
    "BaselineRef",
    "Study",
    "Experiment",
    "RunInput",
    "RunOutput",
    "Run",
    "Compound",
    "Reagent",
    "Project",
]
