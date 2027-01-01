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


def _blank(value) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _series_names_in_order(rows) -> list[str]:
    seen: list[str] = []
    for index, row in enumerate(rows):
        name = str(_require(row, "series", index)).strip()
        if name and name not in seen:
            seen.append(name)
    return seen


def _name_list(value, what: str) -> list[str] | None:
    """把 params 里的列名声明解析成去重保序列表；空值/空列表返回 None。"""
    if value is None or value == "" or value == [] or value == ():
        return None
    if isinstance(value, str):
        items = [item.strip() for item in re.split(r"[,，、;；\s]+", value) if item.strip()]
    elif isinstance(value, (list, tuple)):
        items = [str(item).strip() for item in value if str(item).strip()]
    else:
        raise AnalysisRequestInvalid(f"{what} 必须是列名或列名数组")
    if not items:
        return None
    deduped: list[str] = []
    for item in items:
        if item not in deduped:
            deduped.append(item)
    return deduped


def select_series_wide(
    request, *, variables=None
) -> tuple[list[str], "OrderedDict[str, list[float | None]]", str | None]:
    """多序列宽表选择器（b-1595）：选若干 ``series`` 作变量，按各自行序对齐成列。

    长表每一行是一个 (series, value)；选中的变量按**各自行序**（变量内部第 1 行对第 1 行、
    第 2 行对第 2 行……）对齐。缺失位置填 ``None``，由分析函数按 ``exclude_incomplete`` /
    成对口径处理。``params.variables``（或参数）是变量名列表（也接受逗号分隔字符串）；
    缺省取 rows 里出现的全部 series，顺序按首次出现。至少两个变量。
    """
    params = request.params or {}
    raw = variables if variables is not None else params.get("variables")
    seen = _series_names_in_order(request.rows or [])
    wanted = _name_list(raw, "params.variables")
    if wanted is None:
        wanted = seen
    missing = [name for name in wanted if name not in seen]
    if missing:
        raise AnalysisRequestInvalid(
            "params.variables 含 rows 里没有的变量：" + "、".join(missing)
            + ("；可用：" + "、".join(seen) if seen else "")
        )
    if len(wanted) < 2:
        raise AnalysisRequestInvalid("多序列宽表至少需要两个变量（series 至少两个不同值）")

    columns: "OrderedDict[str, list[float | None]]" = OrderedDict()
    unit: str | None = None
    for name in wanted:
        values: list[float | None] = []
        for index, row in enumerate(request.rows or []):
            if str(_require(row, "series", index)).strip() != name:
                continue
            raw_value = _require(row, "value", index)
            if _blank(raw_value):
                values.append(None)
                continue
            try:
                values.append(float(raw_value))
            except (TypeError, ValueError):
                raise AnalysisRequestInvalid(
                    f"rows[{index}].value 不是数字：{raw_value!r}"
                ) from None
            if unit is None and row.get("unit"):
                unit = str(row["unit"])
        if not values:
            raise AnalysisRequestInvalid(f"变量 {name!r} 没有任何数据")
        columns[name] = values
    return wanted, columns, unit


def _paired_entries(request, series_name: str) -> list[tuple[str, float]]:
    entries: list[tuple[str, float]] = []
    for index, row in enumerate(request.rows or []):
        if str(_require(row, "series", index)).strip() != series_name:
            continue
        raw_value = _require(row, "value", index)
        if _blank(raw_value):
            continue
        try:
            value = float(raw_value)
        except (TypeError, ValueError):
            raise AnalysisRequestInvalid(
                f"rows[{index}].value 不是数字：{raw_value!r}"
            ) from None
        raw_rep = row.get("replicate")
        rep = "" if raw_rep is None else str(raw_rep).strip()
        entries.append((rep, value))
    return entries


def select_paired_series(
    request, *, a_series: str | None = None, b_series: str | None = None
) -> tuple[str, str, list[tuple[float, float]], str | None]:
    """成对双序列选择器（b-1595，Bland-Altman 等）：返回 ``(a_name, b_name, pairs, unit)``。

    - ``params.method_a_series`` / ``params.method_b_series`` 指定两条序列；缺省取 rows 里
      前两个 series（按首次出现顺序）。
    - 对齐：两条序列的 ``replicate`` 都非空且各自不重复时按 replicate 配对；否则按各自
      行序（跳过空 value 后）一一配对。配对数不一致或缺一侧直接报错（不按 0 补）。
    """
    params = request.params or {}
    seen = _series_names_in_order(request.rows or [])
    name_a = a_series if not _blank(a_series) else params.get("method_a_series")
    name_b = b_series if not _blank(b_series) else params.get("method_b_series")
    name_a = str(name_a).strip() if not _blank(name_a) else ""
    name_b = str(name_b).strip() if not _blank(name_b) else ""
    if not name_a:
        if len(seen) < 2:
            raise AnalysisRequestInvalid("成对双序列至少需要两个 series（或指定 params.method_a_series）")
        name_a = seen[0]
    if not name_b:
        candidates = [name for name in seen if name != name_a]
        if not candidates:
            raise AnalysisRequestInvalid("成对双序列还需要第二条序列（params.method_b_series）")
        name_b = candidates[0]
    if name_a == name_b:
        raise AnalysisRequestInvalid("成对双序列的两条序列不能相同")
    for label, name in (("method_a_series", name_a), ("method_b_series", name_b)):
        if name not in seen:
            raise AnalysisRequestInvalid(
                f"params.{label} {name!r} 不在 rows 的 series 里；可用：" + "、".join(seen)
            )

    entries_a = _paired_entries(request, name_a)
    entries_b = _paired_entries(request, name_b)
    if not entries_a or not entries_b:
        raise AnalysisRequestInvalid("成对双序列的某一条没有有效数值")

    reps_a = [rep for rep, _ in entries_a]
    reps_b = [rep for rep, _ in entries_b]
    by_rep = (
        all(reps_a)
        and all(reps_b)
        and len(set(reps_a)) == len(reps_a)
        and len(set(reps_b)) == len(reps_b)
    )
    pairs: list[tuple[float, float]] = []
    if by_rep:
        map_a = dict(entries_a)
        map_b = dict(entries_b)
        keys_a = [rep for rep, _ in entries_a]
        keys_b = [rep for rep, _ in entries_b]
        missing_b = [rep for rep in keys_a if rep not in map_b]
        missing_a = [rep for rep in keys_b if rep not in map_a]
        if missing_b or missing_a:
            raise AnalysisRequestInvalid(
                "成对双序列的 replicate 不成对（缺："
                + "、".join((missing_b + missing_a)[:5]) + "）"
            )
        pairs = [(map_a[rep], map_b[rep]) for rep in keys_a]
    else:
        if len(entries_a) != len(entries_b):
            raise AnalysisRequestInvalid(
                f"成对双序列行数不一致：{name_a}={len(entries_a)}，{name_b}={len(entries_b)}"
            )
        pairs = [(va, vb) for (_, va), (_, vb) in zip(entries_a, entries_b)]
    if not pairs:
        raise AnalysisRequestInvalid("成对双序列没有可配对的数值")
    unit = None
    for row in request.rows or []:
        if row.get("unit"):
            unit = str(row["unit"])
            break
    return name_a, name_b, pairs, unit


def select_contingency_table(
    request, *, columns=None
) -> tuple[list[str], list[str], list[list[float]]]:
    """列联计数表选择器（b-1595）：``group`` 作行标签、``series`` 作列标签、``value`` 作计数。

    ``params.columns``（或参数）可选列标签子集/顺序；缺省取 rows 里**全部** series（按首次
    出现顺序）。必须为 ≥2 行 × ≥2 列的完整表；缺失单元格按 0 计（列联表允许零格），重复
    单元格报错。计数必须是非负整数。
    """
    params = request.params or {}
    raw = columns if columns is not None else params.get("columns")
    wanted = _name_list(raw, "params.columns")
    rows_matrix: "OrderedDict[str, dict[str, float]]" = OrderedDict()
    row_labels: list[str] = []
    col_labels: list[str] = []
    for index, row in enumerate(request.rows or []):
        row_label = str(_require(row, "group", index)).strip()
        col_label = str(_require(row, "series", index)).strip()
        if not row_label:
            raise AnalysisRequestInvalid(f"rows[{index}].group 为空，无法作列联表行标签")
        if not col_label:
            raise AnalysisRequestInvalid(f"rows[{index}].series 为空，无法作列联表列标签")
        raw_value = _require(row, "value", index)
        count = _count(raw_value, "value", index)
        if row_label not in rows_matrix:
            rows_matrix[row_label] = {}
            row_labels.append(row_label)
        if col_label not in col_labels:
            col_labels.append(col_label)
        if col_label in rows_matrix[row_label]:
            raise AnalysisRequestInvalid(
                f"列联表单元格（行 {row_label!r}，列 {col_label!r}）重复出现"
            )
        rows_matrix[row_label][col_label] = count
    if wanted is not None:
        missing = [name for name in wanted if name not in col_labels]
        if missing:
            raise AnalysisRequestInvalid(
                "params.columns 含 rows 里没有的列：" + "、".join(missing)
                + "；可用：" + "、".join(col_labels)
            )
        col_labels = wanted
    if len(row_labels) < 2 or len(col_labels) < 2:
        raise AnalysisRequestInvalid(
            f"列联表至少需要 2 行 × 2 列（当前 {len(row_labels)} 行 × {len(col_labels)} 列）"
        )
    grid = [[rows_matrix[row_label].get(col, 0.0) for col in col_labels] for row_label in row_labels]
    row_totals = [sum(grid[i]) for i in range(len(row_labels))]
    col_totals = [sum(grid[i][j] for i in range(len(row_labels))) for j in range(len(col_labels))]
    if any(total <= 0 for total in row_totals):
        raise AnalysisRequestInvalid("列联表存在行合计为 0 的行，无法检验")
    if any(total <= 0 for total in col_totals):
        raise AnalysisRequestInvalid("列联表存在列合计为 0 的列，无法检验")
    return row_labels, col_labels, grid


def select_time_event(request) -> list[dict[str, Any]]:
    """Time-Event 双序列选择器（b-1595，生存分析前置）。

    ``params.time_series``（默认 ``"Time"``）给时间、``params.event_series``（默认
    ``"Event"``）给事件指示；``group`` 是组别、``replicate``（或 ``sample``）是受试者标识。
    每个受试者两条序列必须成对出现；时间必须 > 0；事件值必须是 ``event_code``（默认 1）
    或 ``censor_code``（默认 0）。返回按首次出现顺序的
    ``[{group, subject, time, event(bool), event_value}]``。
    """
    params = request.params or {}
    time_name = str(params.get("time_series") or "Time").strip()
    event_name = str(params.get("event_series") or "Event").strip()
    if time_name == event_name:
        raise AnalysisRequestInvalid("time_series 与 event_series 不能相同")
    try:
        event_code = float(params.get("event_code", 1))
        censor_code = float(params.get("censor_code", 0))
    except (TypeError, ValueError):
        raise AnalysisRequestInvalid("event_code / censor_code 必须是数字") from None
    seen = _series_names_in_order(request.rows or [])
    for label, name in (("time_series", time_name), ("event_series", event_name)):
        if name not in seen:
            raise AnalysisRequestInvalid(
                f"params.{label} {name!r} 不在 rows 的 series 里；可用：" + "、".join(seen)
            )

    records: "OrderedDict[tuple[str, str], dict[str, Any]]" = OrderedDict()
    counters: dict[tuple[str, str], int] = {}
    for index, row in enumerate(request.rows or []):
        series = str(_require(row, "series", index)).strip()
        if series not in (time_name, event_name):
            continue
        group = str(_require(row, "group", index)).strip() or "未分组"
        raw_key = row.get("replicate")
        if _blank(raw_key):
            raw_key = row.get("sample")
        key_text = "" if _blank(raw_key) else str(raw_key).strip()
        if not key_text:
            counter_key = (group, series)
            counters[counter_key] = counters.get(counter_key, 0) + 1
            key_text = str(counters[counter_key])
        key = (group, key_text)
        entry = records.get(key)
        if entry is None:
            entry = {
                "group": group,
                "subject": key_text,
                "time": None,
                "event_value": None,
            }
            records[key] = entry
        raw_value = _require(row, "value", index)
        if _blank(raw_value):
            continue
        try:
            number = float(raw_value)
        except (TypeError, ValueError):
            raise AnalysisRequestInvalid(
                f"rows[{index}].value 不是数字：{raw_value!r}"
            ) from None
        if series == time_name:
            if entry["time"] is not None:
                raise AnalysisRequestInvalid(
                    f"受试者 {group}/{key_text} 的 {time_name} 出现多次"
                )
            if number <= 0:
                raise AnalysisRequestInvalid(
                    f"rows[{index}] 的 {time_name} 必须 > 0，收到 {raw_value!r}"
                )
            entry["time"] = number
        else:
            if entry["event_value"] is not None:
                raise AnalysisRequestInvalid(
                    f"受试者 {group}/{key_text} 的 {event_name} 出现多次"
                )
            if number == event_code:
                entry["event_value"] = 1.0
            elif number == censor_code:
                entry["event_value"] = 0.0
            else:
                raise AnalysisRequestInvalid(
                    f"rows[{index}] 的 {event_name}={raw_value!r} 既不是 event_code={event_code:g}"
                    f" 也不是 censor_code={censor_code:g}"
                )
    if not records:
        raise AnalysisRequestInvalid("没有找到 Time / Event 数据行")
    result: list[dict[str, Any]] = []
    for (group, subject), entry in records.items():
        if entry["time"] is None or entry["event_value"] is None:
            missing = time_name if entry["time"] is None else event_name
            raise AnalysisRequestInvalid(
                f"受试者 {group}/{subject} 缺 {missing}（Time 与 Event 必须成对出现）"
            )
        result.append(
            {
                "group": group,
                "subject": subject,
                "time": float(entry["time"]),
                "event": bool(entry["event_value"]),
                "event_value": float(entry["event_value"]),
            }
        )
    if not any(item["event"] for item in result):
        raise AnalysisRequestInvalid("所有受试者都是删失（没有事件）")
    return result


def select_factor_long(
    request, *, factors=None
) -> tuple[list[str], list[dict[str, Any]]]:
    """因子长表选择器（b-1595，三因素 ANOVA / 多元方法前置）。

    ``params.factors``（默认 ``["group", "series", "sample"]``）指定哪些长表列作因子；
    每行返回 ``{factors: {列: 水平}, value: 数值, replicate: 重复键}``。因子列必须非空。
    """
    params = request.params or {}
    raw = factors if factors is not None else params.get("factors")
    if raw is None or raw == "" or raw == [] or raw == ():
        factor_columns = ["group", "series", "sample"]
    else:
        parsed = _name_list(raw, "params.factors")
        factor_columns = parsed or ["group", "series", "sample"]
    unknown = [name for name in factor_columns if name not in GROUPABLE_COLUMNS]
    if unknown:
        raise AnalysisRequestInvalid(
            "params.factors 含未知列：" + "、".join(unknown)
            + "；可用：" + "、".join(GROUPABLE_COLUMNS)
        )
    records: list[dict[str, Any]] = []
    for index, row in enumerate(request.rows or []):
        levels: dict[str, str] = {}
        for column in factor_columns:
            raw_level = _require(row, column, index) if column == "group" else row.get(column)
            level = "" if raw_level is None else str(raw_level).strip()
            if not level:
                raise AnalysisRequestInvalid(
                    f"rows[{index}] 的因子列 {column!r} 为空（因子水平不能缺失）"
                )
            levels[column] = level
        raw_value = _require(row, "value", index)
        try:
            value = float(raw_value)
        except (TypeError, ValueError):
            raise AnalysisRequestInvalid(
                f"rows[{index}].value 不是数字：{raw_value!r}"
            ) from None
        replicate = str(row.get("replicate") or "1").strip() or "1"
        records.append({"factors": levels, "value": value, "replicate": replicate})
    if not records:
        raise AnalysisRequestInvalid("rows 为空，没有因子长表数据")
    return factor_columns, records


__all__ = [
    "DEFAULT_GROUP_BY",
    "GROUPABLE_COLUMNS",
    "GROUP_BY_SEPARATOR",
    "group_by_columns",
    "pick_series",
    "select_groups",
    "select_dose_rows",
    "select_regression_rows",
    "select_series_wide",
    "select_paired_series",
    "select_contingency_table",
    "select_time_event",
    "select_factor_long",
    "triplets_from_long_rows",
]
