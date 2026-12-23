"""spss_probit 分析后端（b-1413）。

把 SPSS 作为外部依赖接入 toxlib 的 LC50 probit：

- 输入是 ``kind=lc50`` 记录的逐重复长表（``group / series / value / replicate``），
  按 ``(dose, replicate)`` 校验受试数 / 死亡数两侧 series 成对，**每个 replicate
  一行**提交 SPSS（不按剂量汇总，与 toxfig 口径一致）；
- 调 SPSS production job（``stats.exe -production silent job.spj``），全局串行锁，
  超时只杀本 PID 进程树；成功判据不靠退出码，校验 result.html + result.xml 非空
  + OXML 含 ``Confidence Limits`` pivot；
- 结果字段沿用内置 ``probit`` 形状（``lcx`` / ``lc50`` / ``goodness_of_fit``），
  另加 ``engine='spss'``；图仍走 ``get_figure_renderer().dose_response``。
"""

from __future__ import annotations

import math
import re
import secrets
import time
from pathlib import Path
from typing import Any, Mapping, Sequence

from adapters.analysis.errors import AnalysisFailed
from core.design.analysis import (
    AnalysisRequest,
    AnalysisRequestInvalid,
    AnalysisResult,
    AnalysisUnavailable,
    validate_request,
)
from core.design.figure_renderer import get_figure_renderer

from spss_engine_proc import (
    DEFAULT_TIMEOUT,
    ENV_EXE,
    ENV_EXE_COMPAT,
    PLUGIN_ID,
    SpssError,
    SpssUnavailable,
    detect_spss,
    log_base_number,
    normalize_log_base,
    parse_case_processing,
    parse_coefficients,
    parse_confidence_limits,
    parse_convergence,
    parse_goodness_of_fit,
    parse_spss_warnings,
    run_probit_job,
)

VERSION = "1.0.0"
DEFAULT_LEVEL = 0.5
_PROBIT_TRIPLET_KEYS = ("dose", "ntested", "ndead")
_REPLICATE_NUM_RE = re.compile(r"^[0-9]+(?:\.[0-9]+)?$")


def normalize_level(value: Any) -> float:
    if value is None:
        return DEFAULT_LEVEL
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise AnalysisRequestInvalid(
            f"level 必须是 0 到 1 之间的数，收到 {value!r}"
        ) from None
    if not math.isfinite(number) or not (0 < number < 1):
        raise AnalysisRequestInvalid(f"level 必须是 0 到 1 之间的数，收到 {value!r}")
    return number


def _parse_timeout(value: Any) -> float:
    if value is None:
        return DEFAULT_TIMEOUT
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise AnalysisRequestInvalid(f"timeout 必须是数字，收到 {value!r}") from None
    if not math.isfinite(number) or number <= 0 or number > 600:
        raise AnalysisRequestInvalid(f"timeout 必须在 (0, 600] 秒内，收到 {value!r}")
    return number


def _flag(value: Any, default: bool = True) -> bool:
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip().lower() not in ("false", "0", "no", "off", "")
    return bool(value)


def _count(value: Any, what: str) -> float:
    if isinstance(value, bool) or value is None:
        raise AnalysisRequestInvalid(f"{what} 必须是非负整数计数，收到 {value!r}")
    try:
        number = float(str(value).strip()) if isinstance(value, str) else float(value)
    except (TypeError, ValueError):
        raise AnalysisRequestInvalid(
            f"{what} 必须是非负整数计数，收到 {value!r}"
        ) from None
    if not math.isfinite(number) or number < 0 or number != int(number):
        raise AnalysisRequestInvalid(
            f"{what} 必须是非负整数计数，收到 {value!r}"
        )
    return number


def _replicate_key(row: Mapping[str, Any]) -> str:
    raw = row.get("replicate")
    if raw is None:
        return "1"
    text = str(raw).strip()
    return text or "1"


def _replicate_sort_key(value: str) -> tuple[int, float, str]:
    if _REPLICATE_NUM_RE.match(value or ""):
        try:
            return (0, float(value), "")
        except ValueError:
            pass
    return (1, 0.0, str(value))


def _triplets_from_rows(
    rows: Sequence[Mapping[str, Any]], params: Mapping[str, Any]
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """取逐重复三元组（每个 replicate 一行），并做配对 / 档数校验。"""
    rows = list(rows)
    if rows and all(all(key in row for key in _PROBIT_TRIPLET_KEYS) for row in rows):
        triplets: list[dict[str, Any]] = []
        for index, row in enumerate(rows):
            try:
                dose = float(row["dose"])
            except (TypeError, ValueError):
                raise AnalysisRequestInvalid(
                    f"rows[{index}] 的 dose 必须是数字"
                ) from None
            ntested = _count(row["ntested"], f"rows[{index}] 的 ntested")
            ndead = _count(row["ndead"], f"rows[{index}] 的 ndead")
            if not math.isfinite(dose) or dose <= 0:
                raise AnalysisRequestInvalid(
                    f"rows[{index}] 的剂量必须为正（要对数转换）：{row['dose']!r}"
                )
            if ntested <= 0:
                raise AnalysisRequestInvalid(f"rows[{index}] 的 ntested 必须为正")
            if ndead > ntested:
                raise AnalysisRequestInvalid(
                    f"rows[{index}] 的死亡数 {ndead:g} 大于受试数 {ntested:g}"
                )
            replicate = str(row.get("replicate") or "").strip() or str(index + 1)
            triplets.append(
                {
                    "dose": dose,
                    "replicate": replicate,
                    "ntested": ntested,
                    "ndead": ndead,
                }
            )
        if len({item["dose"] for item in triplets}) < 3:
            raise AnalysisRequestInvalid("spss_probit 至少需要 3 个剂量档（df > 0）")
        if all(item["ndead"] == 0 for item in triplets) or all(
            item["ndead"] == item["ntested"] for item in triplets
        ):
            raise AnalysisRequestInvalid(
                "spss_probit 的死亡数不能全为 0 或全部等于受试数"
            )
        return triplets, {
            "dose_column": "dose",
            "ndead_series": "ndead",
            "ntested_series": "ntested",
        }

    ndead_series = params.get("ndead_series") or params.get("ndead_column")
    ntested_series = params.get("ntested_series") or params.get("ntested_column")
    ntested_constant = params.get("ntested_constant")
    if not isinstance(ndead_series, str) or not ndead_series.strip():
        raise AnalysisRequestInvalid(
            "spss_probit 需要 params.ndead_series（死亡数 series 名）"
        )
    if ntested_series is None and ntested_constant is None:
        raise AnalysisRequestInvalid(
            "spss_probit 需要 params.ntested_series 或 params.ntested_constant"
        )
    if ntested_series is not None and ntested_constant is not None:
        raise AnalysisRequestInvalid("ntested_series 与 ntested_constant 只能给一个")
    dose_column = str(params.get("dose_column") or "group")
    if not dose_column.strip():
        raise AnalysisRequestInvalid("params.dose_column 必须是非空列名")
    if ntested_series is not None and (
        not isinstance(ntested_series, str) or not ntested_series.strip()
    ):
        raise AnalysisRequestInvalid("params.ntested_series 必须是非空字符串")

    ndead_name = ndead_series.strip()
    ntested_name = ntested_series.strip() if isinstance(ntested_series, str) else None
    wanted = {ndead_name} | ({ntested_name} if ntested_name else set())

    dead_by_key: dict[tuple[float, str], float] = {}
    tested_by_key: dict[tuple[float, str], float] = {}
    for index, row in enumerate(rows):
        raw_series = row.get("series")
        if raw_series is None or not str(raw_series).strip():
            raise AnalysisRequestInvalid(f"rows[{index}] 缺少 series")
        series = str(raw_series).strip()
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
        if not math.isfinite(dose) or dose <= 0:
            raise AnalysisRequestInvalid(
                f"rows[{index}] 的剂量必须为正（要对数转换）：{raw_dose!r}"
            )
        raw_value = row.get("value")
        if raw_value is None or (
            isinstance(raw_value, str) and not raw_value.strip()
        ):
            # 空白侧不按 0 补：留给下面的 (dose, replicate) 成对校验报缺侧。
            continue
        count = _count(raw_value, f"rows[{index}] 的 value")
        key = (dose, _replicate_key(row))
        if series == ndead_name:
            dead_by_key[key] = dead_by_key.get(key, 0.0) + count
        else:
            tested_by_key[key] = tested_by_key.get(key, 0.0) + count

    if not dead_by_key:
        raise AnalysisRequestInvalid(
            f"长表里没有 series={ndead_series!r} 的死亡数记录"
        )
    if ntested_constant is not None:
        constant = _count(ntested_constant, "params.ntested_constant")
        if constant <= 0:
            raise AnalysisRequestInvalid("params.ntested_constant 必须为正")
        tested_by_key = {key: constant for key in dead_by_key}
    else:
        missing_tested = sorted(set(dead_by_key) - set(tested_by_key))
        missing_dead = sorted(set(tested_by_key) - set(dead_by_key))
        if missing_tested:
            dose, replicate = missing_tested[0]
            raise AnalysisRequestInvalid(
                f"剂量 {dose:g} 重复 {replicate} 缺受试数"
                "（受试数与死亡数必须成对出现，不按 0 补）"
            )
        if missing_dead:
            dose, replicate = missing_dead[0]
            raise AnalysisRequestInvalid(
                f"剂量 {dose:g} 重复 {replicate} 缺死亡数"
                "（受试数与死亡数必须成对出现，不按 0 补）"
            )

    triplets = []
    for dose, replicate in sorted(
        set(dead_by_key), key=lambda item: (item[0], _replicate_sort_key(item[1]))
    ):
        ntested = tested_by_key[(dose, replicate)]
        ndead = dead_by_key[(dose, replicate)]
        if ntested <= 0:
            raise AnalysisRequestInvalid(
                f"剂量 {dose:g} 重复 {replicate} 的受试数必须为正"
            )
        if ndead > ntested:
            raise AnalysisRequestInvalid(
                f"剂量 {dose:g} 重复 {replicate} 的死亡数 {ndead:g} "
                f"大于受试数 {ntested:g}"
            )
        triplets.append(
            {
                "dose": dose,
                "replicate": replicate,
                "ntested": ntested,
                "ndead": ndead,
            }
        )
    if len({item["dose"] for item in triplets}) < 3:
        raise AnalysisRequestInvalid("spss_probit 至少需要 3 个剂量档（df > 0）")
    if all(item["ndead"] == 0 for item in triplets) or all(
        item["ndead"] == item["ntested"] for item in triplets
    ):
        raise AnalysisRequestInvalid("spss_probit 的死亡数不能全为 0 或全部等于受试数")
    return triplets, {
        "dose_column": dose_column,
        "ndead_series": ndead_name,
        "ntested_series": ntested_name,
        "ntested_constant": None if ntested_constant is None else float(ntested_constant),
    }


def _is_benign_spss_warning(text: str) -> bool:
    lowered = text.lower()
    return (
        "没有任何分组变量" in text
        or "相对中位数" in text
        or "relative median potency" in lowered
        or "no grouping variables" in lowered
    )


class SpssProbitBackend:
    """SPSS PROBIT（LC50 / LCx）外部引擎后端。"""

    key = "spss_probit"
    version = VERSION
    description = "急性 probit / LCx（SPSS 外部引擎）"
    formula = (
        "SPSS PROBIT：PROBIT ndead OF ntested WITH dose /MODEL PROBIT /LOG <底> "
        "/CRITERIA ITERATE(50) STEPLIMIT(1) /PRINT FREQ CI RMP；"
        "输入是逐重复长表（每个 (dose, replicate) 一行，不按剂量汇总，与 toxfig 一致）；"
        "读 OXML Confidence Limits 的 35 档 LCx、ChiSquareTests 的 Pearson 拟合优度、"
        "Parameter Estimates；LC50 取最接近 level 的概率档。"
    )
    purpose = "dose"
    param_keys = (
        "ndead_series",
        "ntested_series",
        "ntested_constant",
        "dose_column",
        "log_base",
        "level",
        "alpha",
        "figure",
        "timeout",
    )

    def analyze(self, request: AnalysisRequest) -> AnalysisResult:
        validate_request(request)
        params = dict(request.params or {})
        params_received = dict(params)
        try:
            base = normalize_log_base(params.get("log_base", 10))
        except ValueError as exc:
            raise AnalysisRequestInvalid(str(exc)) from None
        level = normalize_level(params.get("level", DEFAULT_LEVEL))
        timeout = _parse_timeout(params.get("timeout"))
        triplets, input_meta = _triplets_from_rows(request.rows, params)

        detection = detect_spss()
        if not detection["available"]:
            raise AnalysisUnavailable(detection["message"])
        exe = Path(detection["path"])

        from adapters.ui.plugin_state import plugin_state_dir

        state_dir = plugin_state_dir(PLUGIN_ID)
        run_id = time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(4)
        target_dir = state_dir / "runs" / run_id
        lock_path = state_dir / "spss.lock"
        try:
            outcome = run_probit_job(
                triplets,
                log_base=base,
                exe=exe,
                target_dir=target_dir,
                lock_path=lock_path,
                timeout=timeout,
            )
        except SpssUnavailable as exc:
            raise AnalysisUnavailable(str(exc)) from None
        except SpssError as exc:
            raise AnalysisFailed(str(exc), details=exc.details) from None

        pivots = outcome["pivots"]
        subtypes = [pivot.subtype for pivot in pivots]
        try:
            table = parse_confidence_limits(pivots, base)
            gof = parse_goodness_of_fit(pivots)
        except SpssError as exc:
            raise AnalysisFailed(
                f"SPSS 结果解析失败：{exc}",
                details={
                    "pivot_subtypes": subtypes,
                    "workdir": outcome["work_dir"],
                    "process": outcome["process"],
                },
            ) from None
        coefficients = parse_coefficients(pivots)
        convergence = parse_convergence(pivots)
        case_processing = parse_case_processing(pivots)
        spss_warnings = parse_spss_warnings(pivots)

        doses_used = [
            {
                "dose": float(item["dose"]),
                "replicate": str(item["replicate"]),
                "ntested": float(item["ntested"]),
                "ndead": float(item["ndead"]),
                "p": float(item["ndead"] / item["ntested"]),
            }
            for item in triplets
        ]

        warnings: list[str] = []
        missing_ci = sum(
            1 for row in table if row["ci_low"] is None or row["ci_high"] is None
        )
        if missing_ci == len(table):
            warnings.append("死亡率过低，置信区间不可靠")
        elif missing_ci:
            warnings.append(f"{missing_ci} 个概率档的置信区间缺失（SPSS 输出 .）")
        if convergence.get("converged") is False:
            warnings.append("迭代未收敛，结果不可靠")
        gof_p = gof.get("p")
        if gof_p is not None and gof_p < 0.15:
            warnings.append(
                f"拟合优度偏低（P={gof_p:.3g}），剂量-反应关系可能不成立，结果仅供参考"
            )
        for text in spss_warnings:
            if _is_benign_spss_warning(text):
                continue
            warnings.append(f"SPSS 警告：{text}")

        lc50_row = min(
            table, key=lambda row: abs(float(row["probability"]) - level)
        )
        lc50 = {
            "estimate": lc50_row["estimate"],
            "ci_low": lc50_row["ci_low"],
            "ci_high": lc50_row["ci_high"],
            "level": level,
            "probability": lc50_row["probability"],
        }

        data: dict[str, Any] = {
            "engine": "spss",
            "integration_form": "A_stdlib_in_process",
            "plugin": {"id": PLUGIN_ID, "version": VERSION},
            "engine_exe": str(exe),
            "method": "PROBIT",
            "procedure": "PROBIT ndead OF ntested WITH dose",
            "log_base": base,
            "spss_log_base": log_base_number(base),
            "probabilities": [row["probability"] for row in table],
            "lcx": table,
            "lc50": lc50,
            "goodness_of_fit": gof,
            "coefficients": coefficients,
            "iterations": convergence.get("iterations"),
            "converged": convergence.get("converged"),
            "ci_method": "spss",
            "doses_used": doses_used,
            "warnings": list(warnings),
            "spss_warnings": spss_warnings,
            "case_processing": case_processing,
            "params_received": params_received,
            "normalized_params": {
                "log_base": base,
                "spss_log_base": log_base_number(base),
                "level": level,
                "timeout": timeout,
                **input_meta,
            },
            "syntax": outcome["syntax"],
            "pivot_subtypes": subtypes,
            "process": outcome["process"],
            "artifacts": outcome["artifacts"],
            "workdir": outcome["work_dir"],
            "probit": {
                "engine": "spss",
                "procedure": "PROBIT ndead OF ntested WITH dose",
                "model": "PROBIT",
                "dose_column": "dose",
                "log_base": base,
                "ci_method": "spss",
                "doses_used": doses_used,
                "coefficients": coefficients,
                "goodness_of_fit": gof,
                "iterations": convergence.get("iterations"),
                "converged": convergence.get("converged"),
                "case_processing": case_processing,
            },
        }

        figure = None
        if _flag(params.get("figure"), True):
            if any(row.get("ci_low") is None for row in table):
                note = (
                    "死亡率过低，置信区间不可靠"
                    if "死亡率过低，置信区间不可靠" in warnings
                    else "部分概率档的置信区间不可用"
                )
            else:
                note = None
            figure = get_figure_renderer().dose_response(
                table,
                doses_used,
                level=float(level),
                title=self.description,
                gof=gof,
                note=note,
            )

        return AnalysisResult(
            method=self.key,
            version=self.version,
            data=data,
            figure=figure,
            warnings=warnings,
        )


__all__ = [
    "VERSION",
    "DEFAULT_LEVEL",
    "SpssProbitBackend",
    "normalize_level",
]
