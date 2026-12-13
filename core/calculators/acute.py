"""急性毒性设计校验器（b-431）：TG 202 §14–17 的 10 条参考判据。

定位：**只提示、不阻断**。所有 finding 的 ``severity`` 都是 ``warning`` 且
``overridable=True``；判据来源是 OECD TG 202（Daphnia），受试生物不同时由用户覆盖，
覆盖理由写进设计备注（``design.extras["acute_overrides"]``）。

- :func:`check_design`：设计期判据（§14–§17），输入 ``Design`` / dict。
- :func:`check_results`：结果回看判据（§17-04），设计期不调用。
- 缺失字段时只给「无法判定 + 缺什么」，**不当成违规**（``deferred=True``）。
- 生物依赖判据（14-02 / 14-03 / 16-01A 的「每浓度 5 只」）默认**不适用**
  （``applicable=False``），实验级 ``design.acute_enabled_rules`` 可显式启用。
  §16 拆成两条独立判据：``TG202-16-01A``（每浓度 5 只，默认不适用）与
  ``TG202-16-01B``（≤48 h / 不设重复，**始终适用、不可关闭**）。
- 14-01 按派生总只数 ``animals_per_unit × groups[].animals_per_group`` 判（旧数据回落
  ``n`` / ``n_per_group``），缺 ``animals_per_unit`` 只提示「无法判定」，不当成违规。
- ``range_finding`` 只跑 §16；``definitive``（含空值）只跑 §17。
- 等比要求「相邻比值恒定」：用 ``Decimal`` 做十进制精确比值比较，
  **不自造百分比容差**；§17-03 的 2.2 是原文建议上限，不是硬阈值。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable, Mapping, Optional

CALC_VERSION = "acute-1.0"

#: 判据来源（每条 finding 都带）。
SOURCES: dict[str, str] = {
    "TG202-14-01": "TG 202 §14（仅供参考）",
    "TG202-14-02": "TG 202 §14（仅供参考）",
    "TG202-14-03": "TG 202 §14（仅供参考）",
    "TG202-15-01": "TG 202 §15（仅供参考）",
    "TG202-15-02": "TG 202 §15（仅供参考）",
    "TG202-16-01A": "TG 202 §16（仅供参考）",
    "TG202-16-01B": "TG 202 §16（仅供参考）",
    "TG202-17-01": "TG 202 §17（仅供参考）",
    "TG202-17-02": "TG 202 §17（仅供参考）",
    "TG202-17-03": "TG 202 §17（仅供参考）",
    "TG202-17-04": "TG 202 §17（仅供参考）",
    "ACUTE-VEH-01": "项目规则（助溶剂跨组一致）",
    "ACUTE-VEH-02": "项目规则（助溶剂跨组一致）",
    "ACUTE-VEH-03": "项目规则（助溶剂跨组一致）",
}

ALL_RULE_IDS: tuple[str, ...] = tuple(SOURCES)

#: 明显随实验动物而变的判据：TG 202 §14 / §16 的这几条针对蚤状溞（Daphnia），
#: 默认**不适用**；单个实验可在设计里显式启用（``design.acute_enabled_rules``）。
#: §16 已拆成两条：16-01A（每浓度 5 只）默认不适用；16-01B（≤48 h / 不设重复）
#: 始终适用、不可关闭，故不出现在本集合里。
BIOLOGY_DEPENDENT_REASONS: dict[str, str] = {
    "TG202-14-02": "TG 202 §14 针对蚤状溞（Daphnia），不适用于本实验动物",
    "TG202-14-03": "TG 202 §14 针对蚤状溞（Daphnia），不适用于本实验动物",
    "TG202-16-01A": "TG 202 §16 针对蚤状溞（Daphnia），不适用于本实验动物；仅「每浓度 5 只」一项默认不适用",
}

#: 未显式配置时的默认不适用集合。
DEFAULT_NOT_APPLICABLE: tuple[str, ...] = tuple(BIOLOGY_DEPENDENT_REASONS)

#: 旧编号 → 新编号（b-435 拆分 §16）。旧号 ``TG202-16-01`` 在已落盘的
#: ``acute_enabled_rules`` / ``not_applicable_rules`` 里只可能表示「每浓度 5 只」，
#: 读入时映射到 16-01A；写回只写新编号。
LEGACY_RULE_ALIASES: dict[str, str] = {"TG202-16-01": "TG202-16-01A"}


def migrate_rule_ids(rules: Iterable[str]) -> list[str]:
    """把旧判据编号换成新编号并去重（保持首次出现顺序）。"""
    seen: set[str] = set()
    migrated: list[str] = []
    for item in rules:
        rule_id = LEGACY_RULE_ALIASES.get(str(item), str(item))
        if rule_id not in seen:
            seen.add(rule_id)
            migrated.append(rule_id)
    return migrated


@dataclass(frozen=True)
class Finding:
    """一条设计期提示。``deferred`` 表示无法判定，不是违规；``applicable=False`` 表示默认不适用。"""

    rule_id: str
    message: str
    user_value: Any = None
    reference_value: Any = None
    ratio_or_delta: Optional[str] = None
    deferred: bool = False
    severity: str = "warning"
    overridable: bool = True
    applicable: bool = True
    source: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "severity": self.severity,
            "source": self.source or SOURCES.get(self.rule_id, "TG 202（仅供参考）"),
            "message": self.message,
            "user_value": self.user_value,
            "reference_value": self.reference_value,
            "ratio_or_delta": self.ratio_or_delta,
            "overridable": self.overridable,
            "deferred": self.deferred,
            "applicable": self.applicable,
        }


# --------------------------------------------------------------------------- #
# 输入归一化（Design / dict 都接受）
# --------------------------------------------------------------------------- #
def _mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        result = to_dict()
        if isinstance(result, dict):
            return result
    return {}


def _groups(design: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [_mapping(item) for item in (design.get("groups") or [])]


def _extras(obj: Mapping[str, Any]) -> dict[str, Any]:
    extras = obj.get("extras")
    return dict(extras) if isinstance(extras, Mapping) else {}


def _enabled_rules(design: Mapping[str, Any]) -> list[str]:
    """实验级显式启用的判据（``design.acute_enabled_rules``）。"""
    value = design.get("acute_enabled_rules")
    if value is None:
        value = _extras(design).get("acute_enabled_rules")
    if not isinstance(value, (list, tuple)):
        return []
    return migrate_rule_ids(
        [item for item in value if isinstance(item, str) and item.strip()]
    )


def effective_not_applicable(
    design: Any, not_applicable: Optional[Iterable[str]] = None
) -> set[str]:
    """生效的「默认不适用」集合 = 全局默认 − 实验级启用（旧编号读入即迁移）。"""
    base = set(
        migrate_rule_ids(
            DEFAULT_NOT_APPLICABLE if not_applicable is None else not_applicable
        )
    )
    return base - set(_enabled_rules(_mapping(design)))


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _decimal(value: Any) -> Optional[Decimal]:
    """把设计里的数字按十进制字面值转 Decimal（2.5 → Decimal("2.5")）。"""
    number = _number(value)
    if number is None:
        return None
    try:
        return Decimal(str(number))
    except InvalidOperation:
        return None


def _fmt(value: Any) -> str:
    number = _number(value)
    if number is None:
        return "—"
    text = f"{number:.6g}"
    return text


def _ratio_text(user: Optional[float], reference: Optional[float]) -> Optional[str]:
    if user is None or reference is None or user == 0:
        return None
    if reference >= user:
        return f"{_fmt(reference)} / {_fmt(user)} = {reference / user:.2f} 倍"
    return f"{_fmt(user)} / {_fmt(reference)} = {user / reference:.2f} 倍"


def _delta_text(user: Optional[float], reference: Optional[float]) -> Optional[str]:
    if user is None or reference is None:
        return None
    return f"相差 {_fmt(abs(user - reference))}"


def _finding(
    rule_id: str,
    message: str,
    *,
    user_value: Any = None,
    reference_value: Any = None,
    ratio_or_delta: Optional[str] = None,
    deferred: bool = False,
) -> Finding:
    return Finding(
        rule_id=rule_id,
        message=message,
        user_value=user_value,
        reference_value=reference_value,
        ratio_or_delta=ratio_or_delta,
        deferred=deferred,
        source=SOURCES[rule_id],
    )


def _not_applicable_finding(rule_id: str, detail: Optional[str] = None) -> Finding:
    """默认不适用的标注：不判定、不显示「无法判定」，只说明原因与可启用入口。"""
    reason = BIOLOGY_DEPENDENT_REASONS.get(rule_id, "该判据默认不适用")
    suffix = f"（{detail}）" if detail else ""
    return Finding(
        rule_id=rule_id,
        message=f"不适用{suffix}：{reason}；可在实验设计里启用这条判据",
        reference_value="不适用（可启用）",
        applicable=False,
        source=SOURCES[rule_id],
    )


def _test_groups(groups: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return [group for group in groups if group.get("role") != "control"]


def _controls(groups: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return [group for group in groups if group.get("role") == "control"]


def _is_dilution_water_control(group: Mapping[str, Any]) -> bool:
    """稀释水对照：对照、不用助溶剂、剂量为空或 0。"""
    if group.get("role") != "control" or group.get("uses_vehicle"):
        return False
    dose = _number(group.get("dose"))
    return dose is None or dose == 0


def _effective_vehicle_concentration(
    group: Mapping[str, Any], design_vehicle: Mapping[str, Any]
) -> tuple[Optional[float], Optional[str]]:
    """组级覆盖优先，否则取顶层 ``design.vehicle``。"""
    concentration = _number(group.get("vehicle_concentration"))
    unit = group.get("vehicle_unit") or design_vehicle.get("unit")
    if concentration is None:
        concentration = _number(design_vehicle.get("concentration"))
    return concentration, unit


def _concentrations(groups: Iterable[dict[str, Any]]) -> list[Decimal]:
    values = []
    for group in groups:
        value = _decimal(group.get("dose"))
        if value is not None:
            values.append(value)
    return sorted(set(values))


def _justification(design: Mapping[str, Any]) -> str:
    extras = _extras(design)
    for key in ("justification", "concentration_justification", "reason"):
        value = design.get(key) or extras.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


# --------------------------------------------------------------------------- #
# 10 条判据
# --------------------------------------------------------------------------- #
def _rule_14_01(design: Mapping[str, Any], groups: list[dict[str, Any]]) -> Optional[Finding]:
    """每个试验浓度与对照的动物总数 ≥ 20（按派生总只数 = 每皿只数 × 每组重复数）。"""
    animals_per_unit = _number(design.get("animals_per_unit"))
    if animals_per_unit is None or animals_per_unit < 1:
        return _finding(
            "TG202-14-01",
            "无法判定：缺少每皿只数（animals_per_unit），无法算每组总只数",
            reference_value=20,
            deferred=True,
        )
    fallback = _number(design.get("n_per_group"))
    weakest: Optional[tuple[float, str, float]] = None
    missing = False
    for group in groups:
        # b-634：组内动物数（animals_per_group）与生物学重复数解耦后，每组总只数
        # 按该组自己的只数算；旧数据只有 ``n`` 时继续回落。
        n = _number(group.get("animals_per_group"))
        if n is None:
            n = _number(group.get("n"))
        if n is None:
            n = fallback
        if n is None:
            missing = True
            continue
        animals = animals_per_unit * n
        label = str(group.get("id") or group.get("label") or "组")
        if weakest is None or animals < weakest[0]:
            weakest = (animals, label, n)
    if weakest is None:
        return _finding(
            "TG202-14-01",
            "无法判定：缺少每组重复数（groups[].n / n_per_group），无法算总只数",
            reference_value=20,
            deferred=True,
        )
    animals, label, n = weakest
    if animals < 20:
        message = (
            f"每浓度动物总数最少的是 {label}：{_fmt(animals)} 只"
            f"（每皿 {_fmt(animals_per_unit)} × {_fmt(n)} 个重复；建议 ≥ 20）"
        )
        if missing:
            message += "；另有组缺少重复数，未计入"
        return _finding(
            "TG202-14-01",
            message,
            user_value=animals,
            reference_value=20,
            ratio_or_delta=_ratio_text(animals, 20),
        )
    return None


def _rule_14_02(
    design: Mapping[str, Any], groups: list[dict[str, Any]]
) -> Optional[Finding]:
    """每只动物 ≥ 2 mL 试验液。"""
    volume = _number(_extras(design).get("exposure_volume_ml"))
    if volume is None:
        return _finding(
            "TG202-14-02",
            "无法判定：缺少每容器试验液体积（design.extras.exposure_volume_ml）",
            reference_value=2,
            deferred=True,
        )
    weakest: Optional[tuple[float, str]] = None
    for group in groups:
        # b-634：每组动物数优先用解耦后的 animals_per_group。
        n = _number(group.get("animals_per_group"))
        if n is None:
            n = _number(group.get("n"))
        if not n:
            n = _number(design.get("n_per_group"))
        if not n:
            continue
        per_animal = volume / n
        label = str(group.get("id") or group.get("label") or "组")
        if weakest is None or per_animal < weakest[0]:
            weakest = (per_animal, label)
    if weakest is None:
        return _finding(
            "TG202-14-02",
            "无法判定：缺少每组动物数，无法算每只体积",
            reference_value=2,
            deferred=True,
        )
    per_animal, label = weakest
    if per_animal < 2:
        return _finding(
            "TG202-14-02",
            f"每只动物试验液最少的是 {label}：{_fmt(per_animal)} mL/只（建议 ≥ 2 mL/只）",
            user_value=per_animal,
            reference_value=2,
            ratio_or_delta=_ratio_text(per_animal, 2),
        )
    return None


def _vessel_ratio(
    group: Mapping[str, Any], design: Mapping[str, Any]
) -> Optional[Decimal]:
    """容器气/水体积比：组级 extras 优先，否则顶层 design.extras。"""
    sources = (_extras(group), _extras(design))
    for source in sources:
        air = _decimal(source.get("vessel_air_volume_ml"))
        water = _decimal(source.get("vessel_water_volume_ml"))
        if air is not None and water not in (None, Decimal(0)):
            return air / water
    return None


def _rule_14_03(
    design: Mapping[str, Any], groups: list[dict[str, Any]]
) -> Optional[Finding]:
    """试验组与对照组的容器气/水体积比一致。"""
    ratios: list[tuple[str, Decimal]] = []
    for group in groups:
        ratio = _vessel_ratio(group, design)
        if ratio is not None:
            ratios.append((str(group.get("id") or group.get("label") or "组"), ratio))
    if not ratios:
        return _finding(
            "TG202-14-03",
            "无法判定：缺少容器气/水体积（groups[].extras.vessel_air_volume_ml / "
            "vessel_water_volume_ml）",
            reference_value="一致",
            deferred=True,
        )
    first = ratios[0][1]
    mismatched = [(label, value) for label, value in ratios if value != first]
    if mismatched:
        label, value = mismatched[0]
        return _finding(
            "TG202-14-03",
            f"容器气/水体积比不一致：{ratios[0][0]} = {first}，{label} = {value}",
            user_value=f"{label}: {value}",
            reference_value=f"{ratios[0][0]}: {first}",
            ratio_or_delta=f"相差 {abs(value - first)}",
        )
    return None


def _rule_15_01(groups: list[dict[str, Any]]) -> Optional[Finding]:
    """必须有稀释水对照。"""
    if any(_is_dilution_water_control(group) for group in groups):
        return None
    return _finding(
        "TG202-15-01",
        "缺少稀释水对照（对照、不用助溶剂、剂量为空或 0）",
        user_value="无",
        reference_value="至少 1 个",
    )


def _rule_15_02(
    groups: list[dict[str, Any]], design_vehicle: Mapping[str, Any]
) -> Optional[Finding]:
    """用助溶剂时必须设同浓度的溶剂对照。"""
    vehicle_groups = [group for group in groups if group.get("uses_vehicle")]
    if not vehicle_groups:
        return None
    solvent_controls = [
        group
        for group in _controls(groups)
        if group.get("uses_vehicle") or group.get("control_type") == "solvent"
    ]
    if not solvent_controls:
        return _finding(
            "TG202-15-02",
            "实验组使用了助溶剂，但没有溶剂对照",
            user_value="无溶剂对照",
            reference_value="1 个同浓度溶剂对照",
        )
    control = solvent_controls[0]
    control_conc, control_unit = _effective_vehicle_concentration(control, design_vehicle)
    for group in _test_groups(vehicle_groups):
        concentration, unit = _effective_vehicle_concentration(group, design_vehicle)
        if (
            concentration is not None
            and control_conc is not None
            and concentration != control_conc
        ):
            return _finding(
                "TG202-15-02",
                f"实验组 {group.get('id')} 的助溶剂浓度与溶剂对照不一致",
                user_value=f"{_fmt(concentration)} {unit or ''}".strip(),
                reference_value=f"{_fmt(control_conc)} {control_unit or ''}".strip(),
                ratio_or_delta=_ratio_text(concentration, control_conc),
            )
    return None


def _rule_16_01a(
    groups: list[dict[str, Any]], *, five_applicable: bool = True
) -> list[Finding]:
    """预试验「每浓度 5 只」（默认不适用，实验级可启用）。"""
    if not five_applicable:
        return [_not_applicable_finding("TG202-16-01A", "每浓度 5 只")]
    if not groups:
        return [
            _finding(
                "TG202-16-01A",
                "无法判定：没有设计组（建议每浓度 5 只）",
                reference_value=5,
                deferred=True,
            )
        ]
    wrong_n = [
        (str(group.get("id") or "组"), _number(group.get("n")))
        for group in groups
        if _number(group.get("n")) != 5
    ]
    if not wrong_n:
        return []
    label, value = wrong_n[0]
    return [
        _finding(
            "TG202-16-01A",
            f"预试验参考：{label} 有 {_fmt(value)} 只（建议 5 只）",
            user_value=_fmt(value),
            reference_value="每浓度 5 只",
            ratio_or_delta=_ratio_text(value, 5),
        )
    ]


def _rule_16_01b(design: Mapping[str, Any], groups: list[dict[str, Any]]) -> list[Finding]:
    """预试验「≤48 h / 不设重复」：始终适用、不可关闭。"""
    if not groups:
        return [
            _finding(
                "TG202-16-01B",
                "无法判定：没有设计组（建议 ≤48 h、无重复）",
                reference_value="≤48 h、无重复",
                deferred=True,
            )
        ]
    findings: list[Finding] = []
    problems: list[str] = []
    replicates = _mapping(design.get("replicates") or {})
    biological = _number(replicates.get("biological"))
    if biological is not None and biological != 1:
        problems.append(f"生物学重复为 {_fmt(biological)}（建议不设重复）")
    hours = _number(design.get("observation_hours"))
    missing_hours = hours is None
    if hours is not None and hours > 48:
        problems.append(f"观察期 {_fmt(hours)} h（建议 ≤ 48 h）")
    if problems:
        findings.append(
            _finding(
                "TG202-16-01B",
                "范围预试验参考：" + "；".join(problems),
                user_value=problems[0],
                reference_value="≤48 h、不设重复",
            )
        )
    if missing_hours:
        findings.append(
            _finding(
                "TG202-16-01B",
                "无法判定观察期：缺少 observation_hours（建议 ≤ 48 h）",
                reference_value=48,
                deferred=True,
            )
        )
    return findings


def _rule_17_01(design: Mapping[str, Any], groups: list[dict[str, Any]]) -> Optional[Finding]:
    """正式试验浓度个数 ≥ 5；少于 5 时须填理由。"""
    concentrations = _concentrations(_test_groups(groups))
    if not concentrations:
        return _finding(
            "TG202-17-01",
            "无法判定：缺少试验组浓度（groups[].dose）",
            reference_value=5,
            deferred=True,
        )
    count = len(concentrations)
    if count < 5 and not _justification(design):
        return _finding(
            "TG202-17-01",
            f"只有 {count} 个试验浓度（建议 ≥ 5）；少于 5 个时请在理由里说明",
            user_value=count,
            reference_value=5,
            ratio_or_delta=f"相差 {5 - count} 个",
        )
    return None


def _rule_17_02(groups: list[dict[str, Any]]) -> Optional[Finding]:
    """浓度为等比级数：相邻比值恒定（十进制精确比较，不自造容差）。"""
    concentrations = _concentrations(_test_groups(groups))
    if len(concentrations) < 2:
        return _finding(
            "TG202-17-02",
            "无法判定：至少需要 2 个试验浓度",
            reference_value="相邻比值恒定",
            deferred=True,
        )
    ratios = [
        concentrations[index + 1] / concentrations[index]
        for index in range(len(concentrations) - 1)
        if concentrations[index] != 0
    ]
    first = ratios[0]
    if any(ratio != first for ratio in ratios):
        shown = "、".join(f"{ratio:.6g}" for ratio in ratios)
        return _finding(
            "TG202-17-02",
            f"相邻浓度比值不恒定（{shown}）；原文要求等比级数，未给容差",
            user_value=shown,
            reference_value=f"全部 = {first:.6g}",
        )
    return None


def _rule_17_03(groups: list[dict[str, Any]]) -> Optional[Finding]:
    """相邻浓度分离因子 ≤ 2.2（建议上限）。"""
    concentrations = _concentrations(_test_groups(groups))
    if len(concentrations) < 2:
        return _finding(
            "TG202-17-03",
            "无法判定：至少需要 2 个试验浓度",
            reference_value=2.2,
            deferred=True,
        )
    limit = Decimal("2.2")
    widest: Optional[tuple[Decimal, Decimal, Decimal]] = None
    for index in range(len(concentrations) - 1):
        low, high = concentrations[index], concentrations[index + 1]
        if low == 0:
            continue
        ratio = high / low
        if widest is None or ratio > widest[0]:
            widest = (ratio, low, high)
    if widest is None:
        return _finding(
            "TG202-17-03",
            "无法判定：最低浓度为 0，无法算分离因子",
            reference_value=2.2,
            deferred=True,
        )
    ratio, low, high = widest
    if ratio > limit:
        return _finding(
            "TG202-17-03",
            f"相邻浓度 {low:.6g} → {high:.6g} 的分离因子 {ratio:.6g} 超过建议上限 2.2",
            user_value=float(ratio),
            reference_value=2.2,
            ratio_or_delta=f"{ratio:.6g} / 2.2 = {float(ratio / limit):.2f} 倍",
        )
    return None


# --------------------------------------------------------------------------- #
# 助溶剂跨组一致（用户自己的实验要求）
# --------------------------------------------------------------------------- #
def _rule_vehicle_consistency(
    design: Mapping[str, Any], groups: list[dict[str, Any]], design_vehicle: Mapping[str, Any]
) -> list[Finding]:
    findings: list[Finding] = []
    using = [group for group in groups if group.get("uses_vehicle")]
    concentrations = []
    for group in using:
        concentration, _unit = _effective_vehicle_concentration(group, design_vehicle)
        if concentration is not None:
            concentrations.append((str(group.get("id") or "组"), concentration))
    distinct = sorted({round(value, 12) for _label, value in concentrations})
    if len(distinct) > 1:
        label, value = concentrations[0]
        findings.append(
            _finding(
                "ACUTE-VEH-01",
                "所有使用助溶剂的组（溶剂对照 + 实验组）浓度必须一致："
                + "、".join(f"{name}={_fmt(conc)}" for name, conc in concentrations),
                user_value=f"{label}: {_fmt(value)}",
                reference_value=f"{_fmt(distinct[0])}（统一值）",
                ratio_or_delta=_ratio_text(value, distinct[0]),
            )
        )

    for group in _controls(groups):
        if group.get("control_type") == "blank" and group.get("uses_vehicle"):
            findings.append(
                _finding(
                    "ACUTE-VEH-02",
                    f"空白对照 {group.get('id') or ''} 不应使用助溶剂",
                    user_value="uses_vehicle=true",
                    reference_value="uses_vehicle=false",
                )
            )

    top = _number(design_vehicle.get("concentration"))
    if top is not None:
        for group in using:
            override = _number(group.get("vehicle_concentration"))
            if override is not None and override != top:
                findings.append(
                    _finding(
                        "ACUTE-VEH-03",
                        f"组 {group.get('id') or ''} 的组级助溶剂浓度与顶层助溶剂不一致",
                        user_value=f"{_fmt(override)} {group.get('vehicle_unit') or ''}".strip(),
                        reference_value=f"{_fmt(top)} {design_vehicle.get('unit') or ''}".strip(),
                        ratio_or_delta=_ratio_text(override, top),
                    )
                )
                break
    return findings


# --------------------------------------------------------------------------- #
# 对外入口
# --------------------------------------------------------------------------- #
def check_design(
    design: Any, *, not_applicable: Optional[Iterable[str]] = None
) -> list[Finding]:
    """设计期判据：§14 / §15 + ``phase`` 分流的 §16 或 §17，再加助溶剂一致性。

    ``not_applicable`` 是全局「默认不适用」集合（缺省用 :data:`DEFAULT_NOT_APPLICABLE`）；
    实验级 ``design.acute_enabled_rules`` 会把这些规则重新启用。
    """
    doc = _mapping(design)
    groups = _groups(doc)
    design_vehicle = _mapping(doc.get("vehicle") or {})
    phase = doc.get("phase") or "definitive"
    disabled = effective_not_applicable(doc, not_applicable)

    candidates: list[Optional[Finding]] = [_rule_14_01(doc, groups)]
    candidates.append(
        _not_applicable_finding("TG202-14-02")
        if "TG202-14-02" in disabled
        else _rule_14_02(doc, groups)
    )
    candidates.append(
        _not_applicable_finding("TG202-14-03")
        if "TG202-14-03" in disabled
        else _rule_14_03(doc, groups)
    )
    candidates.extend(
        (
            _rule_15_01(groups),
            _rule_15_02(groups, design_vehicle),
        )
    )
    if phase == "range_finding":
        candidates.extend(
            _rule_16_01a(groups, five_applicable="TG202-16-01A" not in disabled)
        )
        candidates.extend(_rule_16_01b(doc, groups))
    else:
        candidates.extend(
            (
                _rule_17_01(doc, groups),
                _rule_17_02(groups),
                _rule_17_03(groups),
            )
        )
    findings = [item for item in candidates if item is not None]
    findings.extend(_rule_vehicle_consistency(doc, groups, design_vehicle))
    return findings


def check_experiment(experiment: Any) -> list[Finding]:
    """从 ``Experiment`` 取 ``design`` 再校验。"""
    return check_design(getattr(experiment, "design", None))


def check_results(effects: Iterable[Mapping[str, Any]]) -> list[Finding]:
    """结果回看判据（TG202-17-04）：最高浓度 100% 抑制、最低浓度无可见效应。

    ``effects`` 每项 ``{"dose": 数值, "effect": 0–100 的百分比}``。设计期**不调用**。
    """
    rows = []
    for item in effects:
        dose = _number(item.get("dose"))
        effect = _number(item.get("effect"))
        if dose is not None and effect is not None:
            rows.append((dose, effect))
    if len(rows) < 2:
        return [
            _finding(
                "TG202-17-04",
                "无法判定：至少需要最低与最高浓度两个效应值",
                reference_value="最高 100% 抑制 / 最低无可见效应",
                deferred=True,
            )
        ]
    rows.sort(key=lambda pair: pair[0])
    lowest_dose, lowest_effect = rows[0]
    highest_dose, highest_effect = rows[-1]
    problems = []
    if highest_effect < 100:
        problems.append(f"最高浓度 {_fmt(highest_dose)} 的抑制率 {_fmt(highest_effect)}%")
    if lowest_effect > 0:
        problems.append(f"最低浓度 {_fmt(lowest_dose)} 的抑制率 {_fmt(lowest_effect)}%")
    if problems:
        return [
            _finding(
                "TG202-17-04",
                "结果回看：" + "；".join(problems) + "（建议最高 100% 抑制、最低无可见效应）",
                user_value=f"{_fmt(highest_effect)}% / {_fmt(lowest_effect)}%",
                reference_value="100% / 0%",
            )
        ]
    return []


def summarize(findings: Iterable[Finding]) -> dict[str, Any]:
    """给 GUI / 产物用的汇总：总数 / 可核实 / 无法判定 / 不适用 / 按 rule_id 分组。"""
    items = list(findings)
    applicable = [item for item in items if item.applicable]
    not_applicable = [item for item in items if not item.applicable]
    deferred = [item for item in items if item.deferred]
    groups: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        groups.setdefault(item.rule_id, []).append(item.to_dict())
    return {
        "total": len(items),
        "active": len([item for item in applicable if not item.deferred]),
        "deferred": len(deferred),
        "not_applicable": len(not_applicable),
        "by_rule": groups,
        "calc_version": CALC_VERSION,
    }


def collect_overrides(design: Any) -> dict[str, Any]:
    """设计备注里的用户覆盖（rule_id → 理由）。"""
    doc = _mapping(design)
    value = doc.get("acute_overrides")
    if value is None:
        value = _extras(doc).get("acute_overrides")
    return dict(value) if isinstance(value, Mapping) else {}


def build_acute_design(
    experiment: Any,
    *,
    generated_at: Optional[str] = None,
    not_applicable: Optional[Iterable[str]] = None,
) -> dict[str, Any]:
    """``acute-design.json`` 的产物内容：设计快照 + findings + 覆盖 + 计算器版本。"""
    design = getattr(experiment, "design", None)
    findings = check_design(design, not_applicable=not_applicable)
    design_doc = _mapping(design)
    overrides = collect_overrides(design)
    finding_rows = []
    for item in findings:
        row = item.to_dict()
        row["overridden"] = item.rule_id in overrides
        row["override_reason"] = overrides.get(item.rule_id)
        finding_rows.append(row)
    enabled = _enabled_rules(design_doc)
    return {
        "kind": "acute-design",
        "exp_id": getattr(experiment, "exp_id", None),
        "purpose": getattr(experiment, "purpose", None)
        or getattr(experiment, "type", None),
        "generated_at": generated_at,
        "calc_version": CALC_VERSION,
        "design": design_doc,
        "findings": finding_rows,
        "summary": summarize(findings),
        "overrides": overrides,
        "enabled_rules": enabled,
        "not_applicable_rules": sorted(effective_not_applicable(design_doc, not_applicable)),
    }


__all__ = [
    "CALC_VERSION",
    "SOURCES",
    "ALL_RULE_IDS",
    "BIOLOGY_DEPENDENT_REASONS",
    "DEFAULT_NOT_APPLICABLE",
    "LEGACY_RULE_ALIASES",
    "migrate_rule_ids",
    "Finding",
    "check_design",
    "check_experiment",
    "check_results",
    "summarize",
    "collect_overrides",
    "build_acute_design",
    "effective_not_applicable",
]
