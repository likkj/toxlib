"""实验记录分析行展开的共享独立实现（b-1092 attempt-2）。

从 ``adapters/ui/server.py`` 迁出，作为 ``record.query.rows`` 内置 provider 与宿主
（其它读端点）共用的**单一真源**；不 import ``adapters.ui.server``，消除双向依赖。

口径（与迁移前逐项一致）：
- 读记录走 ``ExperimentRecordChannel``（``get_record_channel``），项目读取失败不阻断；
- 数据禁用（b-880 / b-883 / b-885）：语义坐标定位，定位不到不剔并告警；
- 派生行现算（b-836 / b-844），公式错误工作为 ``ServiceDataError(code='E_FORMULA')``；
- 设计组名归并（b-825）：经 ``design.read`` 服务读当前设计组显示名，读不到保留原串。

错误统一用 :class:`core.design.services.ServiceDataError`（``code`` 沿用 API 错误码
``E_USAGE`` / ``E_PROJECT_NOT_FOUND`` / ``E_NOT_FOUND`` / ``E_FORMULA``），由调用方决定
翻译成 ``ApiError`` 或 CLI 错误。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping, Optional

from core.design.ports import get_project_store
from core.design.preprocess import FormulaError, compute_derived_rows
from core.design.record_channels import get_record_channel
from core.design.services import DESIGN_READ, ServiceDataError, get_service

PROJECT_FILE = "study.toxproj"
_RECORD_CHANNEL_KEY = "experiment_records"


def _root(path: Any) -> Path:
    if path is None or str(path).strip() == "":
        raise ServiceDataError("E_USAGE", "缺少 path 参数（项目根）")
    root = Path(path).expanduser().resolve()
    if not (root / PROJECT_FILE).is_file():
        raise ServiceDataError(
            "E_PROJECT_NOT_FOUND", f"未在 {root} 找到 {PROJECT_FILE}"
        )
    return root


def merge_group_display_name(name: Any, display_by_id: dict[str, str]) -> str:
    """把记录里的旧显示名归并到当前设计组的显示名（b-825）。"""
    text = str(name or "")
    tokens = text.split()
    if not tokens:
        return text
    display = display_by_id.get(tokens[0])
    return display if display is not None else text


def record_display_name(record_id: str, payload: dict) -> str:
    """记录定位展示名（摘要优先、日期其次、最后 id）。"""
    summary = str((payload or {}).get("summary") or "").strip()
    date = str((payload or {}).get("date") or "").strip()
    name = summary or date
    if not name:
        return record_id
    if len(name) > 40:
        name = name[:40] + "…"
    if name == record_id:
        return name
    return f"{name} [{record_id}]"


def record_table_map(record: dict) -> dict[int, list[dict]]:
    """读回记录的 ``{表号: rows}``；单表旧记录也返回 ``{1: rows}``（b-844）。"""
    table_map: dict[int, list[dict]] = {}
    for item in record.get("tables") or []:
        try:
            index = int(item.get("index"))
        except (TypeError, ValueError):
            continue
        table_map[index] = item.get("rows") or []
    if not table_map:
        table_map[1] = record.get("rows") or []
    return table_map


def flatten_table_rows(table_map: dict[int, list[dict]]) -> list[dict]:
    return [row for index in sorted(table_map) for row in table_map[index]]


def exclusion_text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def record_exclusions(payload: Optional[dict]) -> list[dict]:
    """读记录级 ``exclusions``（b-880）；缺字段 / 非数组 → 空（老记录照常）。"""
    raw = (payload or {}).get("exclusions")
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, dict)]


def exclusion_identity(row: dict) -> tuple[str, str, str]:
    return (
        exclusion_text(row.get("group")),
        exclusion_text(row.get("series")),
        exclusion_text(row.get("replicate")),
    )


def filter_disabled_rows(
    table_map: dict[int, list[dict]], exclusions: list[dict]
) -> tuple[dict[int, list[dict]], list[tuple[int, str, str]], list[tuple[int, str, int]]]:
    """按记录级禁用标记剔除长表行（b-880 / b-883）；返回（过滤后的表, 命中禁用组, 定位不到的标记）。"""
    wanted: dict[int, dict[tuple[str, str, str], tuple[set[int], str]]] = {}
    for item in exclusions:
        try:
            table = int(item.get("table") or 1)
        except (TypeError, ValueError):
            continue
        group = exclusion_text(item.get("group"))
        if not group:
            continue
        try:
            ordinal = int(item.get("ordinal") or 1)
        except (TypeError, ValueError):
            ordinal = 1
        if ordinal < 1:
            ordinal = 1
        identity = (
            group,
            exclusion_text(item.get("series")),
            exclusion_text(item.get("replicate")),
        )
        ordinals, reason = wanted.setdefault(table, {}).get(identity, (set(), ""))
        ordinals.add(ordinal)
        wanted[table][identity] = (ordinals, reason or exclusion_text(item.get("reason")))
    if not wanted:
        return table_map, [], []
    counts: dict[int, dict[tuple[str, str, str], int]] = {}
    for table_index, rows in table_map.items():
        counter: dict[tuple[str, str, str], int] = {}
        for row in rows:
            identity = exclusion_identity(row)
            counter[identity] = counter.get(identity, 0) + 1
        counts[table_index] = counter
    filtered: dict[int, list[dict]] = {}
    matched: list[tuple[int, str, str]] = []
    unlocated: dict[tuple[int, str], int] = {}
    for table_index, rows in table_map.items():
        keys = wanted.get(table_index) or {}
        if not keys:
            filtered[table_index] = rows
            continue
        resolved: dict[tuple[str, str, str], str] = {}
        for identity, (ordinals, reason) in keys.items():
            unique = counts.get(table_index, {}).get(identity, 0) == 1
            if unique and ordinals == {1}:
                resolved[identity] = reason
                continue
            key = (table_index, identity[0])
            unlocated[key] = unlocated.get(key, 0) + len(ordinals)
        kept: list[dict] = []
        for row in rows:
            identity = exclusion_identity(row)
            if identity in resolved:
                matched.append((table_index, identity[0], resolved.pop(identity)))
                continue
            kept.append(row)
        filtered[table_index] = kept
    return filtered, matched, [
        (table_index, group, count) for (table_index, group), count in unlocated.items()
    ]


def derived_rows_for_record(
    record_id: str,
    payload: dict,
    table_map: dict[int, list[dict]],
    warnings: Optional[list[str]] = None,
) -> list[dict]:
    """按记录的变量 / 公式现算派生行（b-836 / b-844）；不落盘。"""
    variables = payload.get("variables") or []
    formulas = payload.get("formulas") or []
    if not formulas:
        return []
    try:
        derived, derived_warnings = compute_derived_rows(
            table_map, variables, formulas
        )
    except (FormulaError, ValueError, ArithmeticError) as exc:
        reason = str(exc)
        raise ServiceDataError(
            "E_FORMULA",
            f"公式算不出来：{reason}（记录 {record_id}）",
            details={
                "record_id": record_id,
                "record_name": record_display_name(record_id, payload),
                "reason": reason,
            },
        ) from None
    if warnings is not None:
        warnings.extend(f"记录 {record_id}：{item}" for item in derived_warnings)
    return derived


def experiment_group_displays(
    root: Path, project: Any, exp_id: Optional[str]
) -> dict[str, str]:
    """当前实验的 ``{组编号: 显示名}``；设计组显示名经 ``design.read`` 服务读取。"""
    if not exp_id or project is None:
        return {}
    try:
        service = get_service(DESIGN_READ)
        snapshot = service.get_design(root, str(exp_id))
        return service.group_displays(snapshot)
    except Exception:  # noqa: BLE001 - 实验 / 设计读不到时返回空表（保留原串）
        return {}


def analysis_rows_for_record(payload: dict, rows: list[dict]) -> list[dict]:
    """抗氧化酶活性记录进入分析的数据表默认只呈现酶活性结果行（b-1550 / b-1554）。

    b-1554：多导入记录把所有导入项的 derived 结果行（BCA/SOD/MDA/CAT/GPx 等）
    全部送进分析默认表，单位随行保留；原始 OD 行保留在记录长表里供追溯 / 导出
    （``record show`` / ``record export``）。旧单对象 / 无 derived 行回退按指标名
    或原样返回；其它 kind 原样返回。
    """
    if (payload or {}).get("kind") != "antioxidant_enzyme":
        return rows
    antioxidant = (payload or {}).get("antioxidant")
    if not isinstance(antioxidant, dict):
        return rows
    derived = [
        row for row in rows if "derived=1" in str(row.get("note") or "")
    ]
    if derived:
        return derived
    assays: set[str] = set()
    assay = str(antioxidant.get("assay") or "").strip().lower()
    if assay:
        assays.add(assay)
    imports = antioxidant.get("imports")
    if isinstance(imports, list):
        for item in imports:
            if isinstance(item, dict):
                name = str(item.get("assay") or "").strip().lower()
                if name:
                    assays.add(name)
    if not assays:
        return rows
    result_rows = [
        row
        for row in rows
        if str(row.get("series") or "").strip().lower() in assays
    ]
    return result_rows or rows


def record_rows_split(
    path: Any,
    record_ids: list[str],
    wanted_exp: Optional[str],
    warnings: Optional[list[str]] = None,
) -> tuple[list[dict], list[dict], set[str]]:
    """把选中的实验记录读成「实测行 / 派生行」两批，并返回实验 id 集合。

    与迁移前 ``server._analysis_record_rows_split_impl`` 逐项同口径：sample 注入 /
    数据禁用剔除 / 派生现算 / 组名归并；不生成合并长表。
    """
    read_root = _root(path)
    measured: list[dict] = []
    derived: list[dict] = []
    exps: set[str] = set()
    store = get_project_store(read_root)
    try:
        project = store.load()
    except Exception:  # noqa: BLE001 - 项目读不了也不是本函数的职责，保留原串继续
        project = None
    display_cache: dict[str, dict[str, str]] = {}
    channel = get_record_channel(read_root, key=_RECORD_CHANNEL_KEY)
    for record_id in record_ids:
        record = channel.read(record_id)
        if record is None:
            raise ServiceDataError("E_NOT_FOUND", f"实验记录不存在：{record_id}")
        payload = record.get("payload") or {}
        record_exp = payload.get("experiment")
        if record_exp:
            exps.add(str(record_exp))
        if wanted_exp and record_exp != wanted_exp:
            raise ServiceDataError(
                "E_USAGE",
                f"记录 {record_id} 属于 {record_exp!r}，不是 {wanted_exp!r}",
            )
        displays: dict[str, str] = {}
        if record_exp:
            exp_key = str(record_exp)
            if exp_key not in display_cache:
                display_cache[exp_key] = experiment_group_displays(
                    read_root, project, exp_key
                )
            displays = display_cache[exp_key]
        day = payload.get("timepoint")
        marker = f"D{day}" if day is not None else None
        table_map = record_table_map(record)
        exclusions = record_exclusions(payload)
        disabled_matches: list[tuple[int, str, str]] = []
        disabled_unlocated: list[tuple[int, str, int]] = []
        if exclusions:
            table_map, disabled_matches, disabled_unlocated = filter_disabled_rows(
                table_map, exclusions
            )
        raw_rows = analysis_rows_for_record(payload, flatten_table_rows(table_map))
        derived_rows: list[dict] = []
        if exclusions:
            try:
                derived_rows = derived_rows_for_record(
                    record_id, payload, table_map, warnings
                )
            except ServiceDataError as exc:
                if exc.code != "E_FORMULA":
                    raise
                # 禁用数据让某个派生公式算不出来（不是 bug）：跳过该记录的派生值，
                # 给可见提醒，分析本身照常跑（该组已按剩余重复算出结果）。
                if warnings is not None:
                    warnings.append(
                        f"记录 {record_id}：有数据被禁用，依赖它的派生公式算不出来，"
                        "已跳过该记录的派生值"
                    )
        else:
            derived_rows = derived_rows_for_record(
                record_id, payload, table_map, warnings
            )
        if warnings is not None and disabled_matches:
            for table_index, group, reason in dict.fromkeys(disabled_matches):
                display = (
                    merge_group_display_name(group, displays) if displays else group
                )
                suffix = f"（禁用理由：{reason}）" if reason else ""
                warnings.append(
                    f"记录 {record_id} 表 {table_index}：组 {display} 有数据被禁用"
                    f"{suffix}，该组数据不可比较 / 无效"
                )
        if warnings is not None and disabled_unlocated:
            for table_index, group, count in disabled_unlocated:
                display = (
                    merge_group_display_name(group, displays) if displays else group
                )
                warnings.append(
                    f"记录 {record_id} 表 {table_index}：组 {display} 有 {count} 处"
                    "禁用标记无法在记录中唯一定位（可能因重复组名），"
                    "已按未禁用处理"
                )
        for bucket, batch in ((measured, raw_rows), (derived, derived_rows)):
            for row in batch:
                if marker and not row.get("sample"):
                    row = {**row, "sample": marker}
                if displays and row.get("group"):
                    merged = merge_group_display_name(row.get("group"), displays)
                    if merged != row.get("group"):
                        row = {**row, "group": merged}
                bucket.append(row)
    return measured, derived, exps


__all__ = [
    "merge_group_display_name",
    "record_display_name",
    "record_table_map",
    "flatten_table_rows",
    "exclusion_text",
    "record_exclusions",
    "exclusion_identity",
    "filter_disabled_rows",
    "derived_rows_for_record",
    "experiment_group_displays",
    "analysis_rows_for_record",
    "record_rows_split",
]
