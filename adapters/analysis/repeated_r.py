"""重复测量混合效应模型（2c-R，b-1140）：R lme4 / lmerTest / pbkrtest / emmeans 桥。

**定位**：2c-stats-ui 的 repeated-measures 混合模型计算层；不注册分析后端（路由与 UI
在 2c-stats-ui）。输入经 CSV 文件交换，输出由 R 脚本内最小 JSON 序列化器手写，
**不依赖 jsonlite**；外部调用沿用 ``adapters.external.run_external`` 通道。

统计口径（b-1135 / b-1136 已核，仅作公式与行为参考，**不复制任何 R 包源码**）：

- ``lme4::lmer(value ~ condition + (1 | subject), data, REML = TRUE)``；
- 自由度法 ``df_method``：
  - ``satterthwaite``（默认）：``lmerTest::lmer(...)`` 拟合 + ``anova(fit,
    type = 3, ddf = "Satterthwaite")``（已挂载 lmerTest，走 S3 分派，lmerTest
    不导出 ``anova`` 本身）取 ``condition`` 项的 F / NumDF / DenDF / p；
  - ``kenward-roger``：``lme4::lmer(...)`` 拟合 + ``pbkrtest::KRmodcomp(fit, L)``，
    ``L`` 为 k−1 行 treatment 对比矩阵（各水平 vs 第一水平），取 ``$test`` 的
    ``Ftest`` 行 ``stat/ndf/ddf/F.scaling/p.value``；
- post hoc（可选）：``emmeans::emmeans(fit, ~ condition, lmer.df = ...)`` +
  ``emmeans::contrast(emm, "pairwise", adjust = post_hoc_adjust)``（等价于
  ``pairs(emm, ...)``；emmeans 不导出 ``pairs`` 本身；默认 ``tukey``；Ruby/Prism
  语义未核，b-1135 open_questions）；
- 受试者配对规则（用户拍板）：``sample`` / ``replicate`` 列优先（两列都有值时先
  ``sample`` 后 ``replicate``，须每条件受试者集合一致）；两列都不可用则回退行序，
  并要求各条件 n 相等；
- 记录**实际包版本**（lme4/pbkrtest/lmerTest/emmeans/estimability），不 pin 版本。

R 包参考项目与许可（b-1136，参考日期 2026-12-18；仅运行时依赖 / 公式参考，不复制源码）：

- lme4 — https://github.com/lme4/lme4 — GPL (>=2)（R/simulate.formula.R 例外 MIT）
- lmerTest — https://github.com/runehaubo/lmerTestR — GPL (>=2)
- pbkrtest — https://github.com/cran/pbkrtest — GPL (>=2)
- emmeans — https://github.com/rvlenth/emmeans — GPL-2 | GPL-3
"""

from __future__ import annotations

import csv
import json
import math
from collections import OrderedDict
from pathlib import Path
from typing import Any, Mapping, Sequence

from adapters.external import cleanup_workspace, make_workspace, run_external
from core.design.analysis import AnalysisRequestInvalid, AnalysisUnavailable
from core.design.external_call import (
    STATUS_OK,
    ExternalCallRequest,
    ExternalRequestInvalid,
    validate_request as validate_external,
)

from .errors import AnalysisFailed
from .r_engine import (
    DEFAULT_TIMEOUT,
    R_PROBE_PACKAGES,
    _probe_packages,
    _r_env,
    locate_rscript,
)

DEFAULT_DF_METHOD = "satterthwaite"
DF_METHODS = ("satterthwaite", "kenward-roger")
DEFAULT_POST_HOC_ADJUST = "tukey"

#: 默认受试者列优先级（rows 长表列，b-1140 用户拍板）。
DEFAULT_SUBJECT_COLUMNS = ("sample", "replicate")

__all__ = [
    "DEFAULT_DF_METHOD",
    "DEFAULT_POST_HOC_ADJUST",
    "DEFAULT_SUBJECT_COLUMNS",
    "DF_METHODS",
    "prepare_repeated_rows",
    "repeated_r_analysis",
    "repeated_rows_analysis",
]


def _clean_text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def prepare_repeated_rows(
    rows: Sequence[Mapping[str, Any]],
    *,
    series: str | None = None,
    condition_column: str = "group",
    subject_columns: Sequence[str] = DEFAULT_SUBJECT_COLUMNS,
    allow_unbalanced: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, Any], str | None]:
    """把长表 rows 转成 ``[{condition, subject, value}]`` + 配对元数据。

    配对规则（b-1140 用户拍板；b-1146 扩展混合模型缺失/不平衡容忍）：

    1. ``subject_columns``（默认 ``sample`` → ``replicate``）中第一个**所有选中行都
       有非空值**的列作为 subject id；默认（``allow_unbalanced=False``）要求每个条件内
       的受试者集合完全一致（配对），同条件内重复 subject 报错；
       ``allow_unbalanced=True``（混合模型路线）只要求同条件内 subject 不重复，允许
       受试者集合不一致 / 各条件 n 不等（缺失格），``pairing["balanced"]`` 如实反映；
    2. 否则回退行序：要求各条件行数相等（等 n），subject 取 ``"1".."n"``
       （即使 ``allow_unbalanced=True`` 也保持等 n 约束与中文错误）。

    返回 ``(observations, pairing, unit)``；``pairing`` 含 ``mode``（``column`` /
    ``row_order``）、``source``（列名或 None）、``n_subjects``、``n_conditions``、
    ``balanced``。校验失败抛 ``AnalysisRequestInvalid``。
    """
    if not rows:
        raise AnalysisRequestInvalid("rows 为空，没有可分析的重复测量数据")
    if series is None:
        seen: list[str] = []
        for row in rows:
            name = _clean_text(row.get("series"))
            if name and name not in seen:
                seen.append(name)
        if len(seen) == 1:
            series = seen[0]
        elif not seen:
            raise AnalysisRequestInvalid("rows 没有 series 列，无法确定指标")
        else:
            raise AnalysisRequestInvalid(
                "rows 含多个指标，请在 params.series 指定一个：" + "、".join(seen)
            )
    if condition_column not in {"group", "sample", "replicate", "series", "unit", "note"}:
        raise AnalysisRequestInvalid(f"未知条件列：{condition_column!r}")

    selected = [
        row for row in rows if _clean_text(row.get("series")) == series
    ]
    if not selected:
        raise AnalysisRequestInvalid(f"指标 {series!r} 没有任何数据行")

    source_column: str | None = None
    for column in subject_columns:
        values = [_clean_text(row.get(column)) for row in selected]
        if values and all(values):
            source_column = column
            break

    groups: "OrderedDict[str, list[tuple[str | None, float]]]" = OrderedDict()
    unit: str | None = None
    for index, row in enumerate(selected):
        condition = _clean_text(row.get(condition_column))
        if not condition:
            raise AnalysisRequestInvalid(
                f"第 {index + 1} 行的条件列 {condition_column!r} 为空"
            )
        if "value" not in row:
            raise AnalysisRequestInvalid(f"第 {index + 1} 行缺少 value")
        raw_value = row.get("value")
        try:
            value = float(raw_value)
        except (TypeError, ValueError):
            raise AnalysisRequestInvalid(
                f"第 {index + 1} 行的 value 不是数字：{raw_value!r}"
            ) from None
        if not math.isfinite(value):
            raise AnalysisRequestInvalid(f"第 {index + 1} 行的 value 不是有限数：{raw_value!r}")
        subject = _clean_text(row.get(source_column)) if source_column else None
        groups.setdefault(condition, []).append((subject, value))
        if unit is None:
            candidate = _clean_text(row.get("unit"))
            if candidate:
                unit = candidate

    if len(groups) < 2:
        raise AnalysisRequestInvalid("重复测量至少需要 2 个条件")

    observations: list[dict[str, Any]] = []
    if source_column is not None:
        reference: list[str] | None = None
        subject_sets: dict[str, set[str]] = {}
        condition_counts: dict[str, int] = {}
        for condition, entries in groups.items():
            subjects = [str(subject) for subject, _value in entries]
            if len(set(subjects)) != len(subjects):
                raise AnalysisRequestInvalid(
                    f"条件 {condition!r} 内受试者列 {source_column!r} 有重复值，无法配对重复测量"
                )
            if not allow_unbalanced:
                if reference is None:
                    reference = sorted(subjects)
                elif sorted(subjects) != reference:
                    raise AnalysisRequestInvalid(
                        f"受试者列 {source_column!r} 在各条件的受试者集合不一致"
                        f"（条件 {condition!r} 与其他条件不同），无法配对重复测量"
                    )
            subject_sets[condition] = set(subjects)
            condition_counts[condition] = len(subjects)
            for subject, value in entries:
                observations.append(
                    {"condition": condition, "subject": str(subject), "value": value}
                )
        n_subjects = len(set().union(*subject_sets.values()))
        if n_subjects < 2:
            raise AnalysisRequestInvalid("重复测量至少需要 2 个受试者")
        balanced = (
            len(set(condition_counts.values())) == 1
            and len({frozenset(items) for items in subject_sets.values()}) == 1
        )
        pairing = {
            "mode": "column",
            "source": source_column,
            "n_subjects": n_subjects,
            "n_conditions": len(groups),
            "balanced": balanced,
        }
    else:
        counts = {condition: len(entries) for condition, entries in groups.items()}
        if len(set(counts.values())) != 1:
            detail = "、".join(f"{name}={count}" for name, count in counts.items())
            raise AnalysisRequestInvalid(
                "未找到可用的 sample/replicate 受试者列，按行序配对要求各组样本数相等；"
                f"当前 n：{detail}"
            )
        n_subjects = next(iter(counts.values()))
        if n_subjects < 2:
            raise AnalysisRequestInvalid("每组至少需要 2 个受试者")
        for condition, entries in groups.items():
            for index, (_subject, value) in enumerate(entries, start=1):
                observations.append(
                    {"condition": condition, "subject": str(index), "value": value}
                )
        pairing = {
            "mode": "row_order",
            "source": None,
            "n_subjects": n_subjects,
            "n_conditions": len(groups),
            "balanced": True,
        }
    return observations, pairing, unit


def _validate_observations(
    observations: Sequence[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    if not observations:
        raise AnalysisRequestInvalid("observations 为空")
    conditions: list[str] = []
    subjects: list[str] = []
    seen: set[tuple[str, str]] = set()
    clean: list[dict[str, Any]] = []
    for index, row in enumerate(observations):
        if not isinstance(row, Mapping):
            raise AnalysisRequestInvalid(f"observations[{index}] 不是对象")
        for key in ("condition", "subject", "value"):
            if key not in row:
                raise AnalysisRequestInvalid(f"observations[{index}] 缺少 {key!r}")
        condition = _clean_text(row["condition"])
        subject = _clean_text(row["subject"])
        if not condition or not subject:
            raise AnalysisRequestInvalid(
                f"observations[{index}] 的 condition/subject 不能为空"
            )
        try:
            value = float(row["value"])
        except (TypeError, ValueError):
            raise AnalysisRequestInvalid(
                f"observations[{index}].value 不是数字：{row['value']!r}"
            ) from None
        if not math.isfinite(value):
            raise AnalysisRequestInvalid(f"observations[{index}].value 不是有限数")
        key = (condition, subject)
        if key in seen:
            raise AnalysisRequestInvalid(
                f"condition={condition!r} 内重复出现 subject={subject!r}"
            )
        seen.add(key)
        if condition not in conditions:
            conditions.append(condition)
        if subject not in subjects:
            subjects.append(subject)
        clean.append({"condition": condition, "subject": subject, "value": value})
    if len(conditions) < 2:
        raise AnalysisRequestInvalid("混合模型至少需要 2 个条件")
    if len(subjects) < 2:
        raise AnalysisRequestInvalid("混合模型至少需要 2 个受试者")
    return clean, conditions, subjects


def _required_packages(*, df_method: str, post_hoc: bool) -> tuple[str, ...]:
    required = ["lme4"]
    required.append("lmerTest" if df_method == "satterthwaite" else "pbkrtest")
    if post_hoc:
        required.append("emmeans")
    return tuple(required)


def _translate_warnings(codes: Sequence[Any]) -> list[str]:
    messages: list[str] = []
    for raw in codes:
        code = str(raw).strip()
        if not code:
            continue
        if code == "SINGULAR":
            messages.append("随机效应方差落在边界（singular fit），结果需谨慎解读")
        elif code == "NOT_CONVERGED":
            messages.append("混合模型未收敛，结果不可靠")
        elif code.startswith("LMER_WARNING:"):
            messages.append("lmer 警告：" + code.split(":", 1)[1].strip())
        else:
            messages.append("R 侧警告：" + code)
    return messages


def _write_input(workdir: Path, observations: Sequence[Mapping[str, Any]]) -> None:
    with (workdir / "data.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["condition", "subject", "value"])
        for row in observations:
            writer.writerow(
                [
                    row["condition"],
                    row["subject"],
                    repr(float(row["value"])),
                ]
            )


_REPEATED_R_SCRIPT = r'''
args <- commandArgs(trailingOnly = TRUE)
if (length(args) < 5) {
  stop("usage: repeated.R <in.csv> <out.json> <df_method> <post_hoc> <adjust> [alpha]")
}
in_csv <- args[[1]]
out_json <- args[[2]]
df_method <- args[[3]]
post_hoc <- identical(args[[4]], "1")
adjust <- args[[5]]
alpha <- if (length(args) >= 6) as.numeric(args[[6]]) else 0.05
if (!(df_method %in% c("satterthwaite", "kenward-roger"))) {
  stop(paste("unsupported df_method:", df_method))
}
needed <- c("lme4",
            if (df_method == "satterthwaite") "lmerTest" else "pbkrtest",
            if (post_hoc) c("emmeans", "estimability") else character(0))
for (p in needed) {
  if (!suppressWarnings(suppressPackageStartupMessages(requireNamespace(p, quietly = TRUE)))) {
    stop(paste("missing R package:", p))
  }
}
suppressPackageStartupMessages(library(lme4))
if (df_method == "satterthwaite") suppressPackageStartupMessages(library(lmerTest))
if (df_method == "kenward-roger") suppressPackageStartupMessages(library(pbkrtest))
if (post_hoc) suppressPackageStartupMessages(library(emmeans))

d <- read.csv(in_csv, stringsAsFactors = FALSE, fileEncoding = "UTF-8", check.names = FALSE)
need <- c("condition", "subject", "value")
if (!all(need %in% names(d))) stop("input csv must have columns: condition, subject, value")
d$condition <- as.character(d$condition)
d$subject <- as.character(d$subject)
d$value <- suppressWarnings(as.numeric(d$value))
d <- d[is.finite(d$value) & nzchar(d$condition) & nzchar(d$subject), , drop = FALSE]
if (nrow(d) < 4) stop("not enough valid rows")

conditions <- unique(d$condition)
subjects <- unique(d$subject)
if (length(conditions) < 2) stop("need at least 2 conditions")
if (length(subjects) < 2) stop("need at least 2 subjects")
if (any(duplicated(paste(d$condition, d$subject, sep = "\r")))) {
  stop("duplicate (condition, subject) pair in input")
}
d$condition <- factor(d$condition, levels = conditions)
d$subject <- factor(d$subject, levels = subjects)

json_escape <- function(s) {
  if (length(s) == 0 || is.na(s)) return("null")
  s <- gsub("\\\\", "\\\\\\\\", s)
  s <- gsub("\"", "\\\\\"", s)
  s <- gsub("\n", "\\\\n", s)
  s <- gsub("\r", "\\\\r", s)
  s <- gsub("\t", "\\\\t", s)
  paste0("\"", s, "\"")
}
json_num <- function(x) {
  if (length(x) == 0 || is.na(x) || !is.finite(x)) return("null")
  formatC(as.numeric(x), digits = 10, format = "g")
}
json_bool <- function(x) if (is.na(x)) "null" else if (x) "true" else "false"
to_json <- function(x) {
  if (is.null(x)) return("null")
  if (is.data.frame(x)) {
    if (nrow(x) == 0) return("[]")
    rows <- lapply(seq_len(nrow(x)), function(i) to_json(as.list(x[i, , drop = FALSE])))
    return(paste0("[", paste(rows, collapse = ","), "]"))
  }
  if (is.list(x)) {
    if (!is.null(names(x)) && length(x) > 0 && all(nzchar(names(x)))) {
      parts <- vapply(seq_along(x), function(i) {
        paste0(json_escape(names(x)[[i]]), ":", to_json(x[[i]]))
      }, "")
      return(paste0("{", paste(parts, collapse = ","), "}"))
    }
    return(paste0("[", paste(vapply(x, to_json, ""), collapse = ","), "]"))
  }
  if (is.character(x)) {
    if (length(x) != 1) return(paste0("[", paste(vapply(x, json_escape, ""), collapse = ","), "]"))
    return(json_escape(x))
  }
  if (is.logical(x)) {
    if (length(x) != 1) return(paste0("[", paste(vapply(x, json_bool, ""), collapse = ","), "]"))
    return(json_bool(x))
  }
  if (is.numeric(x)) {
    if (length(x) != 1) return(paste0("[", paste(vapply(x, json_num, ""), collapse = ","), "]"))
    return(json_num(x))
  }
  json_escape(as.character(x))
}

warn_msgs <- character(0)
capture_msg <- function(m) {
  msg <- conditionMessage(m)
  if (!(msg %in% warn_msgs)) warn_msgs <<- c(warn_msgs, msg)
}

fit <- tryCatch(
  withCallingHandlers(
    if (df_method == "satterthwaite") {
      lmerTest::lmer(value ~ condition + (1 | subject), data = d, REML = TRUE)
    } else {
      lme4::lmer(value ~ condition + (1 | subject), data = d, REML = TRUE)
    },
    warning = function(w) { capture_msg(w); invokeRestart("muffleWarning") },
    message = function(m) { capture_msg(m); invokeRestart("muffleMessage") }
  ),
  error = function(e) stop(paste("lmer failed:", conditionMessage(e)))
)

singular <- isTRUE(tryCatch(lme4::isSingular(fit), error = function(e) FALSE))
conv_msgs <- tryCatch({
  msgs <- fit@optinfo$conv$lme4$messages
  if (is.null(msgs)) character(0) else as.character(unlist(msgs))
}, error = function(e) character(0))

statistic <- NA_real_
num_df <- NA_real_
den_df <- NA_real_
p_value <- NA_real_
f_scaling <- NA_real_

if (df_method == "kenward-roger") {
  k <- length(conditions)
  L <- matrix(0, nrow = k - 1, ncol = k)
  for (i in seq_len(k - 1)) L[i, i + 1] <- 1
  kr <- tryCatch(
    pbkrtest::KRmodcomp(fit, L),
    error = function(e) stop(paste("KRmodcomp failed:", conditionMessage(e)))
  )
  tab <- as.data.frame(kr$test)
  if (nrow(tab) < 1) stop("KRmodcomp returned empty test table")
  row <- if ("Ftest" %in% rownames(tab)) tab["Ftest", , drop = FALSE] else tab[1, , drop = FALSE]
  pick <- function(nms) {
    for (nm in nms) if (nm %in% names(row)) return(as.numeric(row[[nm]][[1]]))
    NA_real_
  }
  statistic <- pick(c("stat"))
  num_df <- pick(c("ndf"))
  den_df <- pick(c("ddf"))
  p_value <- pick(c("p.value"))
  f_scaling <- pick(c("F.scaling"))
} else {
  an <- tryCatch(
    anova(fit, type = 3, ddf = "Satterthwaite"),
    error = function(e) stop(paste("anova failed:", conditionMessage(e)))
  )
  an_df <- as.data.frame(an)
  rn <- rownames(an_df)
  idx <- which(rn == "condition")
  if (!length(idx)) idx <- grep("^condition", rn)
  if (!length(idx)) stop("lmerTest anova output has no condition term")
  i <- idx[[1]]
  pick_col <- function(nms) {
    for (nm in nms) if (nm %in% names(an_df)) return(as.numeric(an_df[[nm]][[i]]))
    NA_real_
  }
  statistic <- pick_col(c("F value", "F.value"))
  num_df <- pick_col(c("NumDF", "Num DF"))
  den_df <- pick_col(c("DenDF", "Den DF"))
  p_value <- pick_col(c("Pr(>F)", "Pr..F."))
  f_scaling <- NA_real_
}

co <- tryCatch(as.data.frame(summary(fit)$coefficients), error = function(e) NULL)
fixed_effects <- list()
if (!is.null(co) && nrow(co) > 0) {
  cn <- names(co)
  col_of <- function(nms) {
    for (nm in nms) if (nm %in% cn) return(co[[nm]])
    rep(NA_real_, nrow(co))
  }
  est <- col_of(c("Estimate"))
  se <- col_of(c("Std. Error", "Std.Error"))
  df_col <- col_of(c("df"))
  t_col <- col_of(c("t value", "t.value"))
  p_col <- col_of(c("Pr(>|t|)", "p_value"))
  for (j in seq_len(nrow(co))) {
    fixed_effects[[length(fixed_effects) + 1]] <- list(
      term = rownames(co)[[j]],
      estimate = as.numeric(est[[j]]),
      std_error = as.numeric(se[[j]]),
      df = as.numeric(df_col[[j]]),
      t_value = as.numeric(t_col[[j]]),
      p_value = as.numeric(p_col[[j]])
    )
  }
}

vc <- tryCatch(as.data.frame(lme4::VarCorr(fit)), error = function(e) NULL)
resid_var <- NA_real_
sigma_val <- NA_real_
variance_components <- list()
if (!is.null(vc) && nrow(vc) > 0) {
  for (j in seq_len(nrow(vc))) {
    grp <- as.character(vc$grp[[j]])
    v <- as.numeric(vc$vcov[[j]])
    sdv <- as.numeric(vc$sdcor[[j]])
    if (identical(grp, "Residual")) {
      resid_var <- v
      sigma_val <- sdv
    } else {
      variance_components[[length(variance_components) + 1]] <- list(
        group = grp, variance = v, stddev = sdv
      )
    }
  }
}
if (!is.finite(resid_var)) {
  sv <- tryCatch(as.numeric(stats::sigma(fit)), error = function(e) NA_real_)
  sigma_val <- sv
  resid_var <- sv^2
}

summary_rows <- list()
for (cond in conditions) {
  vals <- d$value[d$condition == cond]
  n <- length(vals)
  m <- if (n > 0) mean(vals) else NA_real_
  s <- if (n > 1) stats::sd(vals) else NA_real_
  summary_rows[[length(summary_rows) + 1]] <- list(
    condition = cond, n = n, mean = m, sd = s
  )
}

post_hoc_rows <- NULL
post_hoc_adjust <- NULL
if (post_hoc) {
  emm_df <- if (df_method == "kenward-roger") "kenward-roger" else "satterthwaite"
  emm_out <- tryCatch({
    emm <- suppressMessages(emmeans::emmeans(fit, ~ condition, lmer.df = emm_df))
    as.data.frame(suppressMessages(emmeans::contrast(emm, "pairwise", adjust = adjust)))
  }, error = function(e) stop(paste("emmeans failed:", conditionMessage(e))))
  cmb <- utils::combn(length(conditions), 2)
  rows <- list()
  for (j in seq_len(nrow(emm_out))) {
    row <- emm_out[j, , drop = FALSE]
    val_of <- function(nms) {
      for (nm in nms) if (nm %in% names(row)) return(as.numeric(row[[nm]][[1]]))
      NA_real_
    }
    rows[[length(rows) + 1]] <- list(
      contrast = if ("contrast" %in% names(row)) as.character(row[["contrast"]][[1]]) else NA_character_,
      group1 = if (ncol(cmb) >= j) conditions[[cmb[1, j]]] else NA_character_,
      group2 = if (ncol(cmb) >= j) conditions[[cmb[2, j]]] else NA_character_,
      estimate = val_of(c("estimate")),
      std_error = val_of(c("SE", "std.error")),
      df = val_of(c("df")),
      t_value = val_of(c("t.ratio", "t value")),
      p_value = val_of(c("p.value"))
    )
  }
  post_hoc_rows <- rows
  post_hoc_adjust <- adjust
}

warn_codes <- character(0)
joined <- tolower(paste(c(warn_msgs, conv_msgs), collapse = " | "))
if (singular || grepl("singular", joined)) warn_codes <- c(warn_codes, "SINGULAR")
if (length(conv_msgs) > 0 || grepl("failed to converge|convergence", joined)) {
  warn_codes <- c(warn_codes, "NOT_CONVERGED")
}
for (msg in c(warn_msgs, conv_msgs)) {
  low <- tolower(msg)
  if (grepl("singular|converge|convergence", low)) next
  code <- paste0("LMER_WARNING:", gsub("[\r\n]+", " ", msg))
  if (!(code %in% warn_codes)) warn_codes <- c(warn_codes, code)
}

pkg_ver <- function(p) {
  if (suppressWarnings(suppressPackageStartupMessages(requireNamespace(p, quietly = TRUE)))) {
    as.character(tryCatch(utils::packageVersion(p), error = function(e) NA_character_))
  } else {
    NA_character_
  }
}
packages <- list(
  lme4 = pkg_ver("lme4"),
  pbkrtest = pkg_ver("pbkrtest"),
  lmerTest = pkg_ver("lmerTest"),
  emmeans = pkg_ver("emmeans"),
  estimability = pkg_ver("estimability")
)

out <- list(
  engine = "lme4",
  method = "mixed",
  n_obs = nrow(d),
  n_subjects = length(subjects),
  n_conditions = length(conditions),
  conditions = conditions,
  reml = TRUE,
  df_method = df_method,
  singular = singular,
  converged = !("NOT_CONVERGED" %in% warn_codes),
  fixed_effects = fixed_effects,
  variance_components = variance_components,
  residual_variance = resid_var,
  sigma = sigma_val,
  statistic = statistic,
  num_df = num_df,
  den_df = den_df,
  df_between = num_df,
  df_within = den_df,
  p_value = p_value,
  f_scaling = f_scaling,
  alpha = alpha,
  summary = summary_rows,
  post_hoc = post_hoc_rows,
  post_hoc_adjust = post_hoc_adjust,
  packages = packages,
  warnings = warn_codes
)
writeLines(to_json(out), con = file(out_json, encoding = "UTF-8"))
'''


def repeated_r_analysis(
    observations: Sequence[Mapping[str, Any]],
    *,
    df_method: str = DEFAULT_DF_METHOD,
    post_hoc: bool = False,
    post_hoc_adjust: str = DEFAULT_POST_HOC_ADJUST,
    alpha: float = 0.05,
    timeout: float = DEFAULT_TIMEOUT,
    rscript: Path | None = None,
    pairing: Mapping[str, Any] | None = None,
) -> dict:
    """对 ``[{condition, subject, value}]`` 跑 R 混合模型，返回 JSON 契约 dict。

    - 依赖缺失（无 R / 缺 lme4 / 缺 lmerTest 做 Satterthwaite / 缺 pbkrtest 做
      KR / 缺 emmeans 做 post hoc）→ ``AnalysisUnavailable``（不静默降级）；
    - R 跑挂 / 输出不可解析 → ``AnalysisFailed``；
    - ``pairing`` 由 ``prepare_repeated_rows`` 给出；直接传 observations 时记为
      ``mode="explicit"``。
    """
    clean, conditions, subjects = _validate_observations(observations)
    method = str(df_method or DEFAULT_DF_METHOD).strip().lower()
    if method not in DF_METHODS:
        raise AnalysisRequestInvalid(
            f"未知 df_method：{df_method!r}；可选：{'、'.join(DF_METHODS)}"
        )
    try:
        alpha_value = float(alpha)
    except (TypeError, ValueError):
        raise AnalysisRequestInvalid(f"alpha 不是数字：{alpha!r}") from None
    if not 0.0 < alpha_value < 1.0:
        raise AnalysisRequestInvalid("alpha 必须在 0 与 1 之间")
    adjust = str(post_hoc_adjust or DEFAULT_POST_HOC_ADJUST).strip()
    if not adjust:
        adjust = DEFAULT_POST_HOC_ADJUST
    try:
        timeout_value = max(1.0, float(timeout))
    except (TypeError, ValueError):
        raise AnalysisRequestInvalid(f"timeout 不是数字：{timeout!r}") from None

    rscript = rscript or locate_rscript()
    if rscript is None:
        raise AnalysisUnavailable(
            "未找到 Rscript：混合模型需要带 lme4/pbkrtest/lmerTest/emmeans 的 R；"
            "已配置 TOXLIB_RSCRIPT / TOXLIB_R_HOME，或随包/数据根 r_portable 与系统 R 均不可用。"
        )

    required = _required_packages(df_method=method, post_hoc=bool(post_hoc))
    workdir = make_workspace(prefix="tox-repeated-r-")
    try:
        versions, reason = _probe_packages(
            workdir, rscript, R_PROBE_PACKAGES, min(timeout_value, 60.0)
        )
        missing = [name for name in required if not versions.get(name)]
        if reason or missing:
            detail = []
            if missing:
                detail.append("缺少 R 包：" + "、".join(missing))
            if reason:
                detail.append(reason)
            raise AnalysisUnavailable(
                f"找到 Rscript（{rscript}）但混合模型依赖不可用：{'；'.join(detail)}。"
                "按《23_Mac安装与更新》/《29_Windows首装下载器》的 R 段装齐目标包，"
                "或重新运行安装器/更新器补装。"
            )

        _write_input(workdir, clean)
        (workdir / "repeated.R").write_text(_REPEATED_R_SCRIPT, encoding="utf-8")
        argv = [
            str(rscript),
            "--vanilla",
            "repeated.R",
            "data.csv",
            "out.json",
            method,
            "1" if post_hoc else "0",
            adjust,
            repr(float(alpha_value)),
        ]
        try:
            call = ExternalCallRequest(
                argv=argv,
                workdir=str(workdir),
                timeout=timeout_value,
                expect=("out.json",),
                env=_r_env(),
            )
            validate_external(call)
        except ExternalRequestInvalid as exc:
            raise AnalysisFailed(f"外部调用请求不合法：{exc}") from None

        result = run_external(call)
        if result.status != STATUS_OK:
            detail = (result.stderr or result.message or "").strip()
            raise AnalysisFailed(
                f"R 混合模型没跑成（{result.status}）：{detail[-500:]}",
                result.to_dict(),
            )

        try:
            data = json.loads((workdir / "out.json").read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise AnalysisFailed(f"R 输出不是合法 JSON：{exc}") from None
    finally:
        cleanup_workspace(workdir)

    raw_warnings = data.pop("warnings", []) or []
    if isinstance(raw_warnings, str):
        raw_warnings = [raw_warnings]
    r_warnings = _translate_warnings(raw_warnings)
    if result.stderr.strip():
        r_warnings.append("R stderr：" + result.stderr.strip()[-500:])
    data["warnings"] = r_warnings

    reported = data.get("packages") if isinstance(data.get("packages"), dict) else {}
    merged_packages: dict[str, str | None] = {}
    for name in R_PROBE_PACKAGES:
        value = reported.get(name)
        if not isinstance(value, str) or not value or value == "NA":
            value = versions.get(name)
        merged_packages[name] = value
    data["packages"] = merged_packages

    if pairing is not None:
        data["pairing"] = dict(pairing)
    else:
        counts = {condition: 0 for condition in conditions}
        for row in clean:
            counts[row["condition"]] += 1
        data["pairing"] = {
            "mode": "explicit",
            "source": None,
            "n_subjects": len(subjects),
            "n_conditions": len(conditions),
            "balanced": len(set(counts.values())) <= 1,
        }
    data["alpha"] = alpha_value
    return data


def repeated_rows_analysis(
    rows: Sequence[Mapping[str, Any]],
    *,
    series: str | None = None,
    condition_column: str = "group",
    subject_columns: Sequence[str] = DEFAULT_SUBJECT_COLUMNS,
    df_method: str = DEFAULT_DF_METHOD,
    post_hoc: bool = False,
    post_hoc_adjust: str = DEFAULT_POST_HOC_ADJUST,
    alpha: float = 0.05,
    timeout: float = DEFAULT_TIMEOUT,
    rscript: Path | None = None,
) -> dict:
    """``prepare_repeated_rows`` + ``repeated_r_analysis`` 的便捷入口（供 2c-stats-ui）。"""
    observations, pairing, unit = prepare_repeated_rows(
        rows,
        series=series,
        condition_column=condition_column,
        subject_columns=subject_columns,
    )
    data = repeated_r_analysis(
        observations,
        df_method=df_method,
        post_hoc=post_hoc,
        post_hoc_adjust=post_hoc_adjust,
        alpha=alpha,
        timeout=timeout,
        rscript=rscript,
        pairing=pairing,
    )
    if unit:
        data["unit"] = unit
    return data
