"""把规范化长表 rows 投影成「组 → 数值」（b-596）。

宿主先用 ``core.presentation.stats_input.build_stats_input`` 规范化记录行，再交给
分析后端。本模块只做**选择**：指定哪个 ``series``、哪些 ``group``，不解释指标语义。
"""

from __future__ import annotations

import re
from collections import OrderedDict
from typing import Any

from core.design.analysis import AnalysisRequestInvalid
from core.design.experiment_record import DATA_COLUMNS

#: 默认分组维度：只有 ``group``（b-596 以来的口径）。
DEFAULT_GROUP_BY = ("group",)
#: 复合分组标签的分隔符（``组别 · 时点``）。
GROUP_BY_SEPARATOR = " · "
#: 参与分组的可用列（长表真源，不另抄一份）。
GROUPABLE_COLUMNS = tuple(DATA_COLUMNS)


def _require(row: dict[str, Any], key: str, index: int) -> Any:
    if key not in row:
        raise AnalysisRequestInvalid(f"rows[{index}] 缺少列 {key!r}")
    return row[key]


def pick_series(request) -> str:
    """取要分析的指标：``params.series`` 优先；否则要求记录里只有一个指标。"""
    params = request.params or {}
    series = params.get("series")
    if isinstance(series, str) and series.strip():
        return series.strip()
    seen: list[str] = []
    for index, row in enumerate(request.rows):
        value = _require(row, "series", index)
        if value not in seen:
            seen.append(str(value))
    if len(seen) == 1:
        return seen[0]
    if not seen:
        raise AnalysisRequestInvalid("rows 为空，没有可分析的指标")
    raise AnalysisRequestInvalid(
        "rows 含多个指标，请在 params.series 指定一个：" + "、".join(seen)
    )


def group_by_columns(request, series: str) -> tuple[str, ...]:
    """这次分析按哪些长表列分组（b-812）。

    - ``params.group_by`` 显式给出（列名或列名数组）→ 按它分；
    - 缺省时：若选中指标的**行内 ``sample`` 有 ≥2 个不同值**，按
      ``("group", "sample")`` 分——多篇记录合并时宿主把记录时点注入 ``sample``
      （形如 ``D3``），只按 ``group`` 会把多个时点静默混成一个 n（7 倍重复）；
    - 否则退回 ``("group",)``，旧 payload 行为不变。
    """
    params = request.params or {}
    raw = params.get("group_by")
    if raw not in (None, "", [], ()):
        if isinstance(raw, str):
            columns = [
                item for item in re.split(r"[,，、;；\s]+", raw) if item
            ]
        elif isinstance(raw, (list, tuple)):
            columns = [str(item).strip() for item in raw if str(item).strip()]
        else:
            raise AnalysisRequestInvalid("params.group_by 必须是列名或列名数组")
        if not columns:
            raise AnalysisRequestInvalid("params.group_by 不能为空")
        unknown = [item for item in columns if item not in GROUPABLE_COLUMNS]
        if unknown:
            raise AnalysisRequestInvalid(
                f"params.group_by 含未知列：{', '.join(unknown)}；"
                f"可用：{', '.join(GROUPABLE_COLUMNS)}"
            )
        return tuple(columns)
    samples = {
        str(row.get("sample")).strip()
        for row in request.rows or []
        if str(row.get("series", "")) == series and str(row.get("sample") or "").strip()
    }
    if len(samples) >= 2:
        return ("group", "sample")
    return DEFAULT_GROUP_BY


def _group_label(row: dict[str, Any], index: int, columns: tuple[str, ...]) -> str:
    """按列组合出分组标签：``组别 · 时点``；缺值的列跳过。"""
    if columns == DEFAULT_GROUP_BY:
        return str(_require(row, "group", index))
    parts: list[str] = []
    for column in columns:
        raw = _require(row, column, index) if column == "group" else row.get(column)
        text = "" if raw is None else str(raw).strip()
        if text:
            parts.append(text)
    if not parts:
        raise AnalysisRequestInvalid(
            f"rows[{index}] 的分组列 {' / '.join(columns)} 全为空，无法分组"
        )
    return GROUP_BY_SEPARATOR.join(parts)


def select_groups(request) -> tuple[str, OrderedDict[str, list[float]], str | None]:
    """返回 ``(series, {group: [value...]}, unit)``。

    ``params.groups`` 若给出列表，则只保留这些组并按该顺序排列（用于用户指定对照 /
    展示顺序）；数值按行序累积。分组维度见 ``group_by_columns``（b-812：支持
    ``params.group_by`` 的 组别 × 时点 组合，旧 payload 仍按 ``group`` 单列）。
    """
    series = pick_series(request)
    params = request.params or {}
    columns = group_by_columns(request, series)
    wanted = params.get("groups")
    wanted_list = [str(item) for item in wanted] if isinstance(wanted, (list, tuple)) else None

    groups: "OrderedDict[str, list[float]]" = OrderedDict()
    if wanted_list:
        for name in wanted_list:
            groups.setdefault(name, [])
    unit: str | None = None
    for index, row in enumerate(request.rows):
        if str(_require(row, "series", index)) != series:
            continue
        group = _group_label(row, index, columns)
        if wanted_list and group not in groups:
            continue
        raw = _require(row, "value", index)
        try:
            value = float(raw)
        except (TypeError, ValueError):
            raise AnalysisRequestInvalid(
                f"rows[{index}].value 不是数字：{raw!r}"
            ) from None
        groups.setdefault(group, []).append(value)
        if unit is None:
            candidate = row.get("unit")
            if candidate:
                unit = str(candidate)

    if not groups:
        raise AnalysisRequestInvalid(f"指标 {series!r} 没有任何分组数据")
    empty = [name for name, values in groups.items() if not values]
    if empty:
        raise AnalysisRequestInvalid("这些组没有数据：" + "、".join(empty))
    return series, groups, unit


def select_dose_rows(
    request,
    *,
    what: str = "剂量效应",
    x_name: str = "浓度",
    y_name: str = "响应",
) -> tuple[str, list[dict[str, Any]], str | None]:
    """剂量效应输入：``group`` 当浓度、``value`` 当响应、``sample`` 当曲线名。

    返回 ``(series, [{sample, concentration, response}...], unit)``。没有 ``sample``
    的记录归到 ``curve1``（单曲线）。``what`` / ``x_name`` / ``y_name`` 只改错误
    文案：线性回归沿用同一口径，把「浓度 / 响应」说成「X / Y」。
    """
    series = pick_series(request)
    rows: list[dict[str, Any]] = []
    unit: str | None = None
    for index, row in enumerate(request.rows):
        if str(_require(row, "series", index)) != series:
            continue
        raw_conc = _require(row, "group", index)
        raw_resp = _require(row, "value", index)
        try:
            concentration = float(raw_conc)
            response = float(raw_resp)
        except (TypeError, ValueError):
            raise AnalysisRequestInvalid(
                f"{what}需要 group 可转成数值{x_name}、value 可转成数值{y_name}；"
                f"rows[{index}] 是 {raw_conc!r} / {raw_resp!r}"
            ) from None
        sample = str(row.get("sample") or "curve1")
        rows.append(
            {"sample": sample, "concentration": concentration, "response": response}
        )
        if unit is None and row.get("unit"):
            unit = str(row["unit"])
    if not rows:
        raise AnalysisRequestInvalid(f"指标 {series!r} 没有{what}数据")
    return series, rows, unit


def select_regression_rows(request) -> tuple[str, list[dict[str, Any]], str | None]:
    """线性回归输入：沿用剂量效应口径，X 必须可数值化。"""
    return select_dose_rows(
        request, what="线性回归", x_name="剂量/浓度 X", y_name="响应 Y"
    )


def _count(value, column: str, index: int) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise AnalysisRequestInvalid(
            f"rows[{index}] 的 {column} 不是数字：{value!r}"
        ) from None
    if number < 0 or number != int(number):
        raise AnalysisRequestInvalid(
            f"rows[{index}] 的 {column} 必须是非负整数计数，收到 {value!r}"
        )
    return number


def _replicate_key(row: dict[str, Any]) -> str:
    """长表的 replicate 归一成字符串键：缺失 / 空串按旧记录口径归为 ``'1'``。"""
    raw = row.get("replicate")
    if raw is None:
        return "1"
    text = str(raw).strip()
    return text or "1"


def triplets_from_long_rows(
    rows,
    *,
    ndead_series: str,
    ntested_series: str | None = None,
    ntested_constant: float | None = None,
    dose_column: str = "group",
    aggregate_by_dose: bool = True,
) -> list[dict[str, float]]:
    """把「两块宽表」方向的长表投影成 ``(dose, ntested, ndead)`` 三元组。

    **纯函数、映射规则全由参数给定**，不硬编码任何 series 名（series 名由 UI
    录入层决定，见 b-745 §二）：

    - ``ndead_series``：死亡数所在 series 名（必填）；
    - ``ntested_series``：受试数所在 series 名；或用 ``ntested_constant`` 给设计值；
    - ``dose_column``：剂量从哪一列取（默认 ``group``，也可 ``sample`` / ``series``）；
    - ``aggregate_by_dose``：默认 ``True``（092252）——逐重复长表按
      ``(dose, replicate)`` 成对校验（受试数 / 死亡数两侧 series 必须都出现，
      缺一侧直接报错、**不按 0 补**），再对同 dose 的各重复 value 累加；旧记录
      ``replicate`` 缺失或 ``'1'`` 归为 ``'1'``，单行旧记录结果不变。
      给 ``False`` 时退回 b-745 的严格口径（同 dose 同 series 出现第二次即报错）。

    返回按剂量升序的三元组列表。
    """
    if not isinstance(ndead_series, str) or not ndead_series.strip():
        raise AnalysisRequestInvalid("从长表取数需要 params.ndead_series（死亡数 series 名）")
    if ntested_series is None and ntested_constant is None:
        raise AnalysisRequestInvalid(
            "从长表取数需要 params.ntested_series 或 params.ntested_constant"
        )
    if ntested_series is not None and ntested_constant is not None:
        raise AnalysisRequestInvalid(
            "ntested_series 与 ntested_constant 只能给一个"
        )
    if not isinstance(dose_column, str) or not dose_column.strip():
        raise AnalysisRequestInvalid("params.dose_column 必须是非空列名")

    ndead_series = ndead_series.strip()
    ntested_name = ntested_series.strip() if isinstance(ntested_series, str) else None
    wanted = {ndead_series} | ({ntested_name} if ntested_name else set())

    dead_by_key: dict[tuple[float, str], float] = {}
    tested_by_key: dict[tuple[float, str], float] = {}
    for index, row in enumerate(rows):
        series = str(_require(row, "series", index))
        if series not in wanted:
            continue
        if dose_column not in row:
            raise AnalysisRequestInvalid(
                f"rows[{index}] 缺少剂量列 {dose_column!r}（params.dose_column）"
            )
        raw_dose = row[dose_column]
        try:
            dose = float(raw_dose)
        except (TypeError, ValueError):
            raise AnalysisRequestInvalid(
                f"rows[{index}] 的剂量 {dose_column} 不是数字：{raw_dose!r}"
            ) from None
        raw_value = _require(row, "value", index)
        if (
            aggregate_by_dose
            and (
                raw_value is None
                or (isinstance(raw_value, str) and not raw_value.strip())
            )
        ):
            # 092252 逐重复长表的「空白侧」写 null/空串：不计入计数，留给下面的
            # (dose, replicate) 成对校验报缺侧（不按 0 补）。
            continue
        count = _count(raw_value, "value", index)
        replicate = _replicate_key(row) if aggregate_by_dose else "1"
        key = (dose, replicate)
        if series == ndead_series:
            if not aggregate_by_dose and key in dead_by_key:
                raise AnalysisRequestInvalid(f"剂量 {raw_dose!r} 的死亡数出现多次")
            dead_by_key[key] = dead_by_key.get(key, 0.0) + count
        else:
            if not aggregate_by_dose and key in tested_by_key:
                raise AnalysisRequestInvalid(f"剂量 {raw_dose!r} 的受试数出现多次")
            tested_by_key[key] = tested_by_key.get(key, 0.0) + count

    if not dead_by_key:
        raise AnalysisRequestInvalid(
            f"长表里没有 series={ndead_series!r} 的死亡数记录"
        )
    if ntested_constant is None and set(tested_by_key) != set(dead_by_key):
        missing_tested = sorted(set(dead_by_key) - set(tested_by_key))
        missing_dead = sorted(set(tested_by_key) - set(dead_by_key))
        if missing_tested:
            dose, replicate = missing_tested[0]
            raise AnalysisRequestInvalid(
                f"剂量 {dose:g} 重复 {replicate} 缺受试数"
                "（受试数与死亡数必须成对出现，不按 0 补）"
            )
        dose, replicate = missing_dead[0]
        raise AnalysisRequestInvalid(
            f"剂量 {dose:g} 重复 {replicate} 缺死亡数"
            "（受试数与死亡数必须成对出现，不按 0 补）"
        )

    dead_by_dose: dict[float, float] = {}
    for (dose, _replicate), count in dead_by_key.items():
        dead_by_dose[dose] = dead_by_dose.get(dose, 0.0) + count
    tested_by_dose: dict[float, float] = {}
    for (dose, _replicate), count in tested_by_key.items():
        tested_by_dose[dose] = tested_by_dose.get(dose, 0.0) + count

    triplets: list[dict[str, float]] = []
    for dose in sorted(dead_by_dose):
        tested = (
            float(ntested_constant)
            if ntested_constant is not None
            else tested_by_dose[dose]
        )
        if tested <= 0:
            raise AnalysisRequestInvalid(f"剂量 {dose:g} 的受试数必须为正")
        dead = dead_by_dose[dose]
        if dead > tested:
            raise AnalysisRequestInvalid(
                f"剂量 {dose:g} 的死亡数 {dead:g} 大于受试数 {tested:g}"
            )
        triplets.append({"dose": dose, "ntested": tested, "ndead": dead})
    return triplets


__all__ = [
    "DEFAULT_GROUP_BY",
    "GROUPABLE_COLUMNS",
    "GROUP_BY_SEPARATOR",
    "group_by_columns",
    "pick_series",
    "select_groups",
    "select_dose_rows",
    "select_regression_rows",
    "triplets_from_long_rows",
]
