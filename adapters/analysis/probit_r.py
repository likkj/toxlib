"""急性 probit 的 R 交叉验证通道（b-747 阶段 2b）。

**定位**：与 ``probit.py``（Python 主实现，阶段 2a）互为校验，**不注册成分析后端**。
原话见 b-747 §二：注册进 ``analysis_methods()`` 会让前端 ``PURPOSE_GROUPS`` 少一项对齐
（``tests/ui/test_analysis_page.py``），而 R 不是每台机器都有，R2 要的是「互校」而不是
「给用户多一个方法」。所以入口是 CLI ``toxlib analysis crosscheck-probit``。

R 侧口径照 b-744 的实测结论，**不重新发明**：

- 拟合：``drc::drm(prop ~ dose, weights=ntested, fct=LN.2(), type="binomial")``，
  ``prop = ndead/ntested``。``cbind(ndead, ntested-ndead)`` 在 drc 4.0.0 报
  ``arguments must have same length``，**不可用**。曲线必须是 ``LN.2()``（log-normal =
  正态 CDF 作用在 log dose 上）——``LL.2`` / ``LL.4`` 是 log-logistic，不能校 probit。
- 参数换算：drc 的 ``LN.2`` 是 ``p = Φ(b·(ln(dose) − ln(e)))``，所以
  ``a0 = −b·ln(e)``、``b1 = b``（自然对数轴）。要换成 ``log10`` 轴则 ``b1 *= ln10``，
  协方差按 ``diag(1, ln10)`` 同步变换；``base^u`` 与 ``exp`` 只是单调变换，Fieller
  区间在剂量尺度上不变。Jacobian 从 ``(b, e)`` 到 ``(a0, b1)``：
  ``J = [[−ln(e), −b/e], [1, 0]]``，``Cov(a0,b1) = J·vcov·Jᵀ``。
- 置信区间：**R 侧自己实现 Fieller**（用户 2026-12-07 拍板「R 也补 Fieller」），
  与 ``probit._fieller_bounds`` 同一套二次方程：把
  ``(a0 + b1·u − z_p)² ≤ z²·(1,u)·Cov·(1,u)ᵀ`` 展开成 ``A·u² + B·u + C ≤ 0``，
  ``A = b1² − z²V11``、``B = 2a0b1 − 2z²V01``、``C = a0² − z²V00``；无实根 / ``A≤0``
  时该档 CI 置空。**优化器容差**：drc 默认 ``relTol=1e-7`` 在平坦似然上会停在次优点
  （b-747 §五实测：8% 那组 ED50=1450.828，比 SPSS 1477.879 低 1.83%）；收紧到
  ``relTol=1e-10`` 后是 1474.408（差 0.23%），其余 4 组 ≤0.04%。这里用收紧后的容差。
- 低死亡率：最高档死亡率 ≤10% 时点估计照给、CI 全部置空（与 Python / SPSS 一致）。

**不碰** ``r_engine.ALLOWED_MODELS`` 与 ``_R_SCRIPT``：那两个是连续型剂量效应用的
（``LL.4`` 等），probit 要 ``LN.2`` + ``binomial`` + 三列 ``dose/ntested/ndead``，
所以单写一个脚本模板。
"""

from __future__ import annotations

import csv
import math
from pathlib import Path

import numpy as np
from scipy.stats import norm

from adapters.external import cleanup_workspace, make_workspace, run_external
from core.design.analysis import AnalysisRequestInvalid, AnalysisUnavailable
from core.design.external_call import (
    STATUS_OK,
    ExternalCallRequest,
    ExternalRequestInvalid,
    validate_request as validate_external,
)

from .errors import AnalysisFailed
from .probit import (
    DEFAULT_LEVEL,
    LOW_MORTALITY_THRESHOLD,
    PROBABILITY_LEVELS,
    _validate_inputs,
    normalize_log_base,
    probit_analysis,
)
from .r_engine import DEFAULT_TIMEOUT, _probe_drc, _r_env, locate_rscript

CI_METHOD = "fieller"

#: 概率档由 R 侧自己生成，但必须与 ``probit.PROBABILITY_LEVELS`` 一致（35 档）。
#: 两处都写死是为了让 R 脚本无外部依赖地独立运行；不一致由互校测试兜住。

_PROBIT_R_SCRIPT = r'''
args <- commandArgs(trailingOnly = TRUE)
if (length(args) < 3) {
  stop("usage: probit.R <in.csv> <lcx.csv> <summary.csv> [log_base] [alpha] [level]")
}
in_csv <- args[[1]]
out_lcx <- args[[2]]
out_sum <- args[[3]]
log_base <- if (length(args) >= 4 && nzchar(args[[4]])) args[[4]] else "10"
alpha <- if (length(args) >= 5) as.numeric(args[[5]]) else 0.05
level <- if (length(args) >= 6) as.numeric(args[[6]]) else 0.5
if (!(log_base %in% c("10", "e"))) stop("log_base must be 10 or e")

suppressPackageStartupMessages(library(drc))

d <- read.csv(in_csv, stringsAsFactors = FALSE, fileEncoding = "UTF-8")
need <- c("dose", "ntested", "ndead")
if (!all(need %in% names(d))) stop("input csv must have columns: dose, ntested, ndead")
d$dose <- suppressWarnings(as.numeric(d$dose))
d$ntested <- suppressWarnings(as.numeric(d$ntested))
d$ndead <- suppressWarnings(as.numeric(d$ndead))
d <- d[is.finite(d$dose) & is.finite(d$ntested) & is.finite(d$ndead) &
       d$dose > 0 & d$ntested > 0 & d$ndead >= 0 & d$ndead <= d$ntested, , drop = FALSE]
if (nrow(d) < 3) stop("probit needs at least 3 valid dose levels")

d$prop <- d$ndead / d$ntested
fit <- tryCatch(
  drm(prop ~ dose, weights = ntested, data = d, fct = LN.2(), type = "binomial",
      control = drmc(relTol = 1e-10, maxIt = 5000)),
  error = function(e) stop(paste("drc::drm failed:", conditionMessage(e)))
)

cf <- coef(fit)
vv <- vcov(fit)
b <- unname(cf[[1]])
e <- unname(cf[[2]])
V <- matrix(c(vv[1, 1], vv[1, 2], vv[2, 1], vv[2, 2]), nrow = 2)
# drc LN.2: p = Phi(b * (log(dose) - log(e)))  =>  a0 = -b*log(e), b1 = b
a0 <- -b * log(e)
b1 <- b
J <- matrix(c(-log(e), -b / e, 1, 0), nrow = 2, byrow = TRUE)
Cov <- J %*% V %*% t(J)
baseval <- if (identical(log_base, "e")) exp(1) else 10
if (identical(log_base, "10")) {
  b1 <- b1 * log(10)
  Tt <- diag(c(1, log(10)))
  Cov <- Tt %*% Cov %*% t(Tt)
}

lv <- round(c(seq(0.01, 0.10, by = 0.01),
              seq(0.15, 0.90, by = 0.05),
              seq(0.91, 0.99, by = 0.01)), 2)
zc <- qnorm(1 - alpha / 2)
low_mortality <- max(d$ndead / d$ntested) <= 0.10 + 1e-12
rows <- list()
missing_ci <- 0L
for (p in lv) {
  zp <- qnorm(p)
  a0z <- a0 - zp
  A <- b1^2 - zc^2 * Cov[2, 2]
  B <- 2 * a0z * b1 - 2 * zc^2 * Cov[1, 2]
  C <- a0z^2 - zc^2 * Cov[1, 1]
  est <- baseval^((zp - a0) / b1)
  lo <- NA_real_
  hi <- NA_real_
  disc <- B^2 - 4 * A * C
  if (abs(A) > 1e-12 && disc >= 0 && A > 0) {
    root <- sqrt(disc)
    u1 <- (-B - root) / (2 * A)
    u2 <- (-B + root) / (2 * A)
    lo <- baseval^min(u1, u2)
    hi <- baseval^max(u1, u2)
  } else {
    missing_ci <- missing_ci + 1L
  }
  if (low_mortality) {
    lo <- NA_real_
    hi <- NA_real_
  }
  rows[[length(rows) + 1]] <- c(p, est, lo, hi)
}
tab <- as.data.frame(do.call(rbind, rows))
names(tab) <- c("probability", "estimate", "ci_low", "ci_high")
write.csv(tab, out_lcx, row.names = FALSE, fileEncoding = "UTF-8")

phat <- pmin(pmax(as.numeric(fitted(fit)), 1e-12), 1 - 1e-12)
pearson <- sum((d$ndead - d$ntested * phat)^2 / (d$ntested * phat * (1 - phat)))
dfv <- nrow(d) - 2
gof_p <- if (dfv > 0) pchisq(pearson, dfv, lower.tail = FALSE) else NA_real_
iterations <- if (!is.null(fit$fit$counts) && "function" %in% names(fit$fit$counts)) {
  as.integer(fit$fit$counts[["function"]])
} else {
  NA_integer_
}
converged <- isTRUE(fit$fit$convergence)

# 警告用 ASCII 码，由 Python 侧翻成与 probit.py 一致的中文（避免 R 源码中文字面量
# 在不同 locale 下变成乱码）。
warn <- character(0)
if (low_mortality) warn <- c(warn, "LOW_MORTALITY")
if (missing_ci > 0 && !low_mortality) {
  warn <- c(warn, paste0("FIELLER_UNBOUNDED:", missing_ci))
}
if (!converged) warn <- c(warn, "NOT_CONVERGED")
if (is.finite(gof_p) && gof_p < 0.15) {
  warn <- c(warn, paste0("LOW_GOF:", formatC(gof_p, digits = 3, format = "g")))
}

fmt <- function(x) if (!is.finite(x)) NA_character_ else formatC(x, digits = 15, format = "g")
keys <- c("log_base", "intercept", "slope", "cov_intercept", "cov_cross", "cov_slope",
          "chi_square", "gof_df", "gof_p", "iterations", "converged")
vals <- c(log_base, fmt(a0), fmt(b1), fmt(Cov[1, 1]), fmt(Cov[1, 2]), fmt(Cov[2, 2]),
          fmt(pearson), as.character(dfv), fmt(gof_p), as.character(iterations),
          if (converged) "true" else "false")
if (length(warn) > 0) {
  keys <- c(keys, rep("warning", length(warn)))
  vals <- c(vals, warn)
}
write.csv(data.frame(key = keys, value = vals, stringsAsFactors = FALSE),
          out_sum, row.names = FALSE, fileEncoding = "UTF-8")
'''


def _write_input(workdir: Path, doses, ntested, ndead) -> None:
    with (workdir / "data.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["dose", "ntested", "ndead"])
        for index in range(len(doses)):
            writer.writerow(
                [repr(float(doses[index])), repr(float(ntested[index])), repr(float(ndead[index]))]
            )


def _parse_float(text: str) -> float | None:
    text = (text or "").strip()
    if text in ("", "NA"):
        return None
    return float(text)


def _read_summary(path: Path) -> dict:
    values: dict[str, str] = {}
    warnings: list[str] = []
    with path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            key = (row.get("key") or "").strip()
            value = (row.get("value") or "").strip()
            if key == "warning":
                warnings.append(value)
            elif key:
                values[key] = value
    return {"values": values, "warnings": warnings}


def _read_lcx(path: Path) -> list[dict]:
    table: list[dict] = []
    with path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            table.append(
                {
                    "probability": float(row["probability"]),
                    "estimate": float(row["estimate"]),
                    "ci_low": _parse_float(row["ci_low"]),
                    "ci_high": _parse_float(row["ci_high"]),
                }
            )
    return table


def _translate_warnings(codes, gof_p) -> list[str]:
    """把 R 的 ASCII 码翻成与 ``probit.probit_analysis`` 一致的中文。"""
    messages: list[str] = []
    for code in codes:
        if code == "LOW_MORTALITY":
            messages.append("死亡率过低，置信区间不可靠")
        elif code.startswith("FIELLER_UNBOUNDED:"):
            count = code.split(":", 1)[1].strip()
            messages.append(f"{count} 个概率档的 Fieller 置信区间无有限解，已置空")
        elif code == "NOT_CONVERGED":
            messages.append("迭代未收敛，结果不可靠")
        elif code.startswith("LOW_GOF:"):
            value = code.split(":", 1)[1].strip()
            messages.append(
                f"拟合优度偏低（P={value}），剂量-反应关系可能不成立，结果仅供参考"
            )
        else:
            messages.append(f"R 侧警告：{code}")
    return messages


def _coefficients(intercept: float, slope: float, covariance: np.ndarray, zcrit: float) -> dict:
    coefficients: dict[str, dict] = {}
    for name, estimate, variance in (
        ("dose", slope, float(covariance[1, 1])),
        ("intercept", intercept, float(covariance[0, 0])),
    ):
        se = math.sqrt(variance) if variance > 0 else None
        z_value = estimate / se if se else None
        p_value = float(2 * norm.sf(abs(z_value))) if z_value is not None else None
        coefficients[name] = {
            "estimate": estimate,
            "se": se,
            "z": z_value,
            "p": p_value,
            "ci_low": estimate - zcrit * se if se else None,
            "ci_high": estimate + zcrit * se if se else None,
        }
    return coefficients


def probit_r_analysis(
    doses,
    ntested,
    ndead,
    *,
    log_base: int | str = 10,
    level: float = DEFAULT_LEVEL,
    alpha: float = 0.05,
    timeout: float = DEFAULT_TIMEOUT,
) -> dict:
    """用 R ``drc`` 复算 probit 与 35 档 Fieller 区间，返回与 Python 侧同形状的 dict。

    R / drc 不可用时抛 ``AnalysisUnavailable``；R 跑挂或产物不可解析时抛
    ``AnalysisFailed``。**不静默返回空结果。**
    """
    base = normalize_log_base(log_base)
    dose, tested, dead = _validate_inputs(doses, ntested, ndead)
    try:
        level = float(level)
    except (TypeError, ValueError):
        raise AnalysisRequestInvalid(f"level 必须是 0 到 1 之间的数，收到 {level!r}") from None
    if not 0 < level < 1:
        raise AnalysisRequestInvalid(f"level 必须是 0 到 1 之间的数，收到 {level!r}")

    rscript = locate_rscript()
    if rscript is None:
        raise AnalysisUnavailable(
            "未找到 Rscript：未配置 TOXLIB_RSCRIPT / TOXLIB_R_HOME，"
            "随包 r_portable/ 不存在，系统也没有 R。R 交叉校验需要带 drc 的 R。"
        )

    workdir = make_workspace(prefix="tox-probit-r-")
    try:
        drc_ok, drc_reason = _probe_drc(workdir, rscript, timeout)
        if not drc_ok:
            raise AnalysisUnavailable(
                f"找到 Rscript（{rscript}）但 drc 不可用：{drc_reason}。"
                "按《23_Mac安装与更新》的 R 段装 drc，"
                "或用 TOXLIB_RSCRIPT / TOXLIB_R_HOME 指向带 drc 的 R。"
            )
        _write_input(workdir, dose, tested, dead)
        (workdir / "probit.R").write_text(_PROBIT_R_SCRIPT, encoding="utf-8")
        argv = [
            str(rscript),
            "--vanilla",
            "probit.R",
            "data.csv",
            "lcx.csv",
            "summary.csv",
            str(base),
            repr(float(alpha)),
            repr(float(level)),
        ]
        try:
            call = ExternalCallRequest(
                argv=argv,
                workdir=str(workdir),
                timeout=timeout,
                expect=("lcx.csv", "summary.csv"),
                env=_r_env(),
            )
            validate_external(call)
        except ExternalRequestInvalid as exc:
            raise AnalysisFailed(f"外部调用请求不合法：{exc}") from None

        result = run_external(call)
        if result.status != STATUS_OK:
            detail = (result.stderr or result.message or "").strip()
            raise AnalysisFailed(
                f"R probit 没跑成（{result.status}）：{detail[-500:]}", result.to_dict()
            )

        try:
            table = _read_lcx(workdir / "lcx.csv")
            summary = _read_summary(workdir / "summary.csv")
        except (OSError, UnicodeDecodeError, KeyError, ValueError, csv.Error) as exc:
            raise AnalysisFailed(f"R 输出不可解析：{exc}") from None
    finally:
        cleanup_workspace(workdir)

    values = summary["values"]
    try:
        intercept = float(values["intercept"])
        slope = float(values["slope"])
        covariance = np.array(
            [
                [float(values["cov_intercept"]), float(values["cov_cross"])],
                [float(values["cov_cross"]), float(values["cov_slope"])],
            ],
            dtype=float,
        )
        chi_square = float(values["chi_square"])
        gof_df = int(float(values["gof_df"]))
        gof_p = float(values["gof_p"]) if values.get("gof_p", "NA") != "NA" else None
        iterations = int(float(values["iterations"])) if values.get("iterations", "NA") != "NA" else 0
        converged = values.get("converged", "false").strip().lower() == "true"
    except (KeyError, TypeError, ValueError) as exc:
        raise AnalysisFailed(f"R summary.csv 缺字段或格式不对：{exc}") from None

    if len(table) != len(PROBABILITY_LEVELS):
        raise AnalysisFailed(
            f"R 返回 {len(table)} 个概率档，期望 {len(PROBABILITY_LEVELS)} 个"
        )

    zcrit = float(norm.ppf(1 - alpha / 2))
    warnings = _translate_warnings(summary["warnings"], gof_p)
    lc50_row = min(table, key=lambda row: abs(row["probability"] - level))
    return {
        "probabilities": [float(value) for value in PROBABILITY_LEVELS],
        "lcx": table,
        "lc50": {
            "estimate": lc50_row["estimate"],
            "ci_low": lc50_row["ci_low"],
            "ci_high": lc50_row["ci_high"],
            "level": level,
            "probability": lc50_row["probability"],
        },
        "log_base": base,
        "ci_method": CI_METHOD,
        "doses_used": [
            {
                "dose": float(dose[index]),
                "ntested": float(tested[index]),
                "ndead": float(dead[index]),
                "p": float(dead[index] / tested[index]),
            }
            for index in range(dose.size)
        ],
        "coefficients": _coefficients(intercept, slope, covariance, zcrit),
        "goodness_of_fit": {
            "test": "皮尔逊拟合优度检验",
            "chi_square": chi_square,
            "df": gof_df,
            "p": gof_p,
        },
        "iterations": iterations,
        "converged": converged,
        "warnings": warnings,
    }


def _relative_difference(left, right) -> float | None:
    """``|left − right| / |right|``；任一为 ``None`` 或 ``right == 0`` 时返回 ``None``。"""
    if left is None or right is None or right == 0:
        return None
    return abs(float(left) - float(right)) / abs(float(right))


def crosscheck_probit(
    doses,
    ntested,
    ndead,
    *,
    log_base: int | str = 10,
    level: float = DEFAULT_LEVEL,
    alpha: float = 0.05,
    timeout: float = DEFAULT_TIMEOUT,
) -> dict:
    """同一份数据上跑 Python 主实现与 R ``drc``，逐档比点估计与 Fieller CI。

    返回 ``{"python": ..., "r": ..., "comparison": {...}}``；``comparison.levels``
    是 35 档逐档差值，``max_*_rel_diff`` 是最大相对差（无可比 CI 时为 ``None``）。
    """
    python = probit_analysis(
        doses, ntested, ndead, log_base=log_base, level=level, alpha=alpha
    )
    r_result = probit_r_analysis(
        doses, ntested, ndead, log_base=log_base, level=level, alpha=alpha, timeout=timeout
    )

    levels: list[dict] = []
    max_estimate = 0.0
    max_ci = 0.0
    ci_pairs = 0
    for left, right in zip(python["lcx"], r_result["lcx"]):
        if abs(left["probability"] - right["probability"]) > 1e-9:
            raise AnalysisFailed("R 与 Python 的概率档不一致")
        estimate_rel = _relative_difference(right["estimate"], left["estimate"])
        low_rel = _relative_difference(right["ci_low"], left["ci_low"])
        high_rel = _relative_difference(right["ci_high"], left["ci_high"])
        if estimate_rel is not None:
            max_estimate = max(max_estimate, estimate_rel)
        for value in (low_rel, high_rel):
            if value is not None:
                ci_pairs += 1
                max_ci = max(max_ci, value)
        levels.append(
            {
                "probability": left["probability"],
                "python": left,
                "r": right,
                "estimate_rel_diff": estimate_rel,
                "ci_low_rel_diff": low_rel,
                "ci_high_rel_diff": high_rel,
            }
        )

    return {
        "python": python,
        "r": r_result,
        "comparison": {
            "levels": levels,
            "max_estimate_rel_diff": max_estimate,
            "max_ci_rel_diff": max_ci if ci_pairs else None,
            "ci_pairs": ci_pairs,
            "lc50": {
                "probability": python["lc50"]["probability"],
                "level": level,
                "python": python["lc50"],
                "r": r_result["lc50"],
                "estimate_rel_diff": _relative_difference(
                    r_result["lc50"]["estimate"], python["lc50"]["estimate"]
                ),
                "ci_low_rel_diff": _relative_difference(
                    r_result["lc50"]["ci_low"], python["lc50"]["ci_low"]
                ),
                "ci_high_rel_diff": _relative_difference(
                    r_result["lc50"]["ci_high"], python["lc50"]["ci_high"]
                ),
            },
            "goodness_of_fit": {
                "python": python["goodness_of_fit"],
                "r": r_result["goodness_of_fit"],
            },
            "coefficients": {
                "python": python["coefficients"],
                "r": r_result["coefficients"],
            },
            "within_1pct_estimates": max_estimate < 0.01,
            "within_1pct_ci": (max_ci < 0.01) if ci_pairs else None,
        },
    }


def read_probit_csv(path: str | Path) -> tuple[list[float], list[float], list[float]]:
    """读 ``dose,ntested,ndead`` 三列 CSV（CLI 用）。缺列 / 空表抛 ``AnalysisRequestInvalid``。"""
    try:
        with Path(path).open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            columns = reader.fieldnames or []
            missing = [key for key in ("dose", "ntested", "ndead") if key not in columns]
            if missing:
                raise AnalysisRequestInvalid(
                    f"probit CSV 缺少列 {missing}；需要 dose,ntested,ndead"
                )
            doses: list[float] = []
            tested: list[float] = []
            dead: list[float] = []
            for index, row in enumerate(reader, start=2):
                try:
                    doses.append(float(row["dose"]))
                    tested.append(float(row["ntested"]))
                    dead.append(float(row["ndead"]))
                except (TypeError, ValueError):
                    raise AnalysisRequestInvalid(
                        f"probit CSV 第 {index} 行的 dose/ntested/ndead 不是数字"
                    ) from None
    except OSError as exc:
        raise AnalysisRequestInvalid(f"读不了 probit CSV：{exc}") from None
    if not doses:
        raise AnalysisRequestInvalid("probit CSV 没有数据行")
    return doses, tested, dead


__all__ = [
    "CI_METHOD",
    "crosscheck_probit",
    "probit_r_analysis",
    "read_probit_csv",
]
