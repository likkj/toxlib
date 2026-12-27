"""剂量效应后端：R 的 drc（b-596）。

**必须走 b-594 建的外部调用通道**：``Rscript --vanilla analyze.R in.csv out.json
out.svg``，文件交换、超时、取消都由 ``adapters.external.runner.run_external`` 负责，
不另写 ``subprocess.run``。

Rscript 定位顺序（不把路径硬编进 core）：

1. 显式环境变量 ``TOXLIB_RSCRIPT``（测试用假 Rscript 也走这里）；
2. ``TOXLIB_R_HOME`` / ``R_HOME`` 下的 ``bin/x64/Rscript.exe`` → ``bin/Rscript.exe``；
3. **随包** ``Path(sys.executable).parent / "r_portable"``（onedir 下 exe 在根，
   ``_internal`` 是依赖目录，不能拿它当基准）；
4. **本机数据根** ``<data_root>/r_portable``（默认 ``~/.toxlib/r_portable``，b-1084；
   并兼容旧 ``~/.toxlocal/r_portable`` 与显式 ``<state_home>/r_portable`` 布局）；
5. 系统 R（Windows 扫描 ``%ProgramFiles%/R/R-*``；macOS 试 Homebrew / R.framework
   的绝对路径，因为 Finder 与非交互 ssh 的 PATH 里通常没有 ``/opt/homebrew/bin``）；
   最后 ``PATH`` 上的 ``Rscript``。

候选文件在 POSIX 下额外要求可执行位（``_is_executable``）：macOS 的
``r_portable/bin/Rscript`` 是 sh shim，权限丢失时 ``is_file`` 照样为真但跑不起来。

R 脚本只依赖 ``drc`` 等目标 R 包（见 ``R_TARGET_PACKAGES``，b-1140）；JSON 由
脚本内的最小序列化器手写，**不依赖 jsonlite**。
"""

from __future__ import annotations

import csv
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Sequence

from adapters.external import cleanup_workspace, make_workspace, run_external
from adapters.resource_paths import executable_dir
from core.design.analysis import (
    AnalysisRequest,
    AnalysisResult,
    AnalysisUnavailable,
    validate_request,
)
from core.design.external_call import (
    STATUS_OK,
    ExternalCallRequest,
    ExternalRequestInvalid,
    validate_request as validate_external,
)

from .errors import AnalysisFailed
from .rows import select_dose_rows
from .dialog_schema import dialog_param_keys

VERSION = "1.0.0"
ALLOWED_MODELS = ("LL.4", "LL.3", "W1.4", "BC.5")
DEFAULT_MODEL = "LL.4"
DEFAULT_TIMEOUT = 120.0

#: 目标 R 包（b-1140）：安装器 / updater / 探针共用的唯一清单。
#: drc = 剂量效应；lme4/pbkrtest/lmerTest/emmeans/estimability = 混合模型
#: （REML / KR / Satterthwaite / post hoc）。b-1464（C1）：estimability 纳入目标清单，
#: 与 Windows 安装器 R_TARGET_PACKAGES 同口径。只记录 CRAN 上实际装到的版本，不 pin 版本。
R_TARGET_PACKAGES = ("drc", "lme4", "pbkrtest", "lmerTest", "emmeans", "estimability")
#: 逐包探测的完整清单（b-1464 起与目标清单同口径）。
R_PROBE_PACKAGES = R_TARGET_PACKAGES


def _r_home_candidates() -> list[Path]:
    homes: list[Path] = []
    env = os.environ.get("TOXLIB_R_HOME") or os.environ.get("R_HOME")
    if env:
        homes.append(Path(env))
    homes.append(executable_dir() / "r_portable")
    # 本机数据根（默认 ``~/.toxlib/r_portable``，兼容旧 ``~/.toxlocal/r_portable``
    # 与显式 state_home 布局）。口径统一见 ``adapters.data_root``。
    # 懒 import，避免与 adapters.ui 形成导入环（与 plugins.manager 同一做法）。
    try:
        from adapters.ui import settings as _settings

        for candidate in _settings.r_portable_candidates():
            homes.append(candidate)
    except Exception:  # 设置读不出来不该让 R 定位整个失败，继续找系统 R
        pass
    if os.name == "nt":
        program_files = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "R"
        if program_files.is_dir():
            for candidate in sorted(program_files.glob("R-*"), reverse=True):
                if candidate.is_dir():
                    homes.append(candidate)
    seen: set[str] = set()
    unique: list[Path] = []
    for home in homes:
        key = str(home).lower()
        if key not in seen:
            seen.add(key)
            unique.append(home)
    return unique


#: macOS 上系统 / Homebrew R 的常见安装位置（b-655）。
#: Finder 启动与非交互 ssh 的 PATH 都不含 ``/opt/homebrew/bin``，``shutil.which``
#: 找不到 brew 的 R；这些绝对路径按优先级排在 ``which`` 之前。R.framework 的
#: 官方 pkg 装在最末一项。
MACOS_RSCRIPT_CANDIDATES = (
    Path("/opt/homebrew/bin/Rscript"),  # Apple Silicon Homebrew
    Path("/usr/local/bin/Rscript"),  # Intel Homebrew
    Path("/Library/Frameworks/R.framework/Resources/bin/Rscript"),  # 官方 pkg
)


def _is_executable(path: Path, *, windows: bool | None = None) -> bool:
    """候选 Rscript 是否可用：存在 + POSIX 下还要有执行位。

    macOS 上 ``<state_home>/r_portable/bin/Rscript`` 是 sh shim，可执行位丢了
    （复制 / 解压丢权限）时 ``is_file`` 仍为真，但实际跑不起来；这里直接排除。
    Windows 上 ``os.access(X_OK)`` 只等价于「存在」，所以只做 ``is_file``。
    """
    if windows is None:
        windows = os.name == "nt"
    if not path.is_file():
        return False
    if windows:
        return True
    return os.access(path, os.X_OK)


#: 各 r_portable 候选目录下要尝试的相对路径（b-1086 增加 Windows 私有库 shim，
#: 复用外部 R 时由 ``<data_root>/r_portable/bin/x64/Rscript.cmd`` 注入 R_LIBS）。
_RSCRIPT_RELS = (
    "bin/x64/Rscript.exe",
    "bin/Rscript.exe",
    "bin/Rscript",
    "bin/x64/Rscript.cmd",
    "bin/Rscript.cmd",
)


def _selected_rscript() -> Path | None:
    """设置页保存的 R 选择（``settings.dependencies.r``）；读不到/不可用则 None。"""
    try:
        from adapters.ui import settings as _settings

        raw = _settings.load_settings()["settings"].get("dependencies", {})
        value = raw.get("r") if isinstance(raw, dict) else None
        if not value:
            return None
        path = Path(str(value)).expanduser()
        return path if _is_executable(path) else None
    except Exception:
        return None


def r_library_dirs() -> list[Path]:
    """私有库目录候选（data_root/state_home/legacy 下的 ``r_portable/library``）。"""
    dirs: list[Path] = []
    try:
        from adapters.ui import settings as _settings

        for base in _settings.r_portable_candidates():
            lib = base / "library"
            if lib.is_dir():
                dirs.append(lib)
    except Exception:
        pass
    return dirs


def _r_env() -> dict[str, str]:
    """外部调用的 R 环境：把私有库放进 ``R_LIBS``（不污染系统 R）。"""
    libs = r_library_dirs()
    if not libs:
        return {}
    existing = os.environ.get("R_LIBS", "")
    parts = [str(item) for item in libs]
    if existing:
        parts.append(existing)
    return {"R_LIBS": os.pathsep.join(parts)}


def locate_rscript() -> Path | None:
    """按「显式 → 设置选择 → 随包/数据根 → 系统 R → macOS 常见路径 → PATH」定位 Rscript。

    找不到返回 ``None``。
    """
    explicit = os.environ.get("TOXLIB_RSCRIPT")
    if explicit:
        path = Path(explicit).expanduser()
        return path if _is_executable(path) else None
    selected = _selected_rscript()
    if selected is not None:
        return selected
    for home in _r_home_candidates():
        for rel in _RSCRIPT_RELS:
            candidate = home / rel
            if _is_executable(candidate):
                return candidate
    if sys.platform == "darwin":
        for candidate in MACOS_RSCRIPT_CANDIDATES:
            if _is_executable(candidate):
                return candidate
    found = (
        shutil.which("Rscript")
        or shutil.which("Rscript.exe")
        or shutil.which("Rscript.cmd")
    )
    return Path(found) if found else None


def r_available() -> bool:
    return locate_rscript() is not None


#: 依赖探针：只回答「这个 Rscript 能不能加载 drc」，不碰分析输入。
#: 结果写文件而不是靠退出码 —— ``requireNamespace`` 失败可能是 warning 而不是
#: error，只信写出来的 ``ok`` / ``missing``。
_DRC_PROBE = r'''
args <- commandArgs(trailingOnly = TRUE)
out <- args[[1]]
ok <- suppressWarnings(
  suppressPackageStartupMessages(requireNamespace("drc", quietly = TRUE))
)
writeLines(if (isTRUE(ok)) "ok" else "missing", con = file(out, encoding = "UTF-8"))
'''


def _probe_drc(workdir: Path, rscript: Path, timeout: float) -> tuple[bool, str]:
    """在 ``workdir`` 里跑一次 drc 探针；返回 ``(可用, 不可用时的原因)``。

    「Rscript 找得到、但 ``library(drc)`` 失败」属于**依赖缺失**而不是分析失败：
    调用方据此抛 ``AnalysisUnavailable``（b-657），CLI 归 ``E_ANALYSIS_UNAVAILABLE``。
    """
    (workdir / "probe_drc.R").write_text(_DRC_PROBE, encoding="utf-8")
    call = ExternalCallRequest(
        argv=[str(rscript), "--vanilla", "probe_drc.R", "drc_probe.txt"],
        workdir=str(workdir),
        timeout=max(1.0, min(float(timeout), 60.0)),
        expect=("drc_probe.txt",),
        env=_r_env(),
    )
    try:
        validate_external(call)
    except ExternalRequestInvalid as exc:
        return False, f"探针请求不合法：{exc}"
    result = run_external(call)
    if result.status != STATUS_OK:
        detail = (result.stderr or result.message or "").strip()
        return False, f"Rscript 探针没跑成（{result.status}）：{detail[-400:]}"
    try:
        verdict = (workdir / "drc_probe.txt").read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError) as exc:
        return False, f"探针产物读不了：{exc}"
    if verdict == "ok":
        return True, ""
    return False, "R 里加载不到 drc 包（library(drc) / requireNamespace 返回 missing）"


def drc_available(rscript: Path | None = None) -> bool:
    """本机该 Rscript 是否带 drc；测试用它决定「真 R 回归」跑还是 skip。"""
    rscript = rscript or locate_rscript()
    if rscript is None:
        return False
    workdir = make_workspace(prefix="tox-drc-probe-")
    try:
        ok, _reason = _probe_drc(workdir, rscript, 60.0)
        return ok
    finally:
        cleanup_workspace(workdir)


#: 多包探针（b-1140）：逐个 ``requireNamespace`` + ``packageVersion``，把
#: ``包名<TAB>版本`` 写文件（缺失写 ``missing``）。只看写出来的文件，不信退出码。
_PACKAGES_PROBE = r'''
args <- commandArgs(trailingOnly = TRUE)
out <- args[[1]]
pkgs <- args[-1]
lines <- character(0)
for (p in pkgs) {
  ok <- suppressWarnings(suppressPackageStartupMessages(
    requireNamespace(p, quietly = TRUE)
  ))
  ver <- if (ok) as.character(tryCatch(utils::packageVersion(p), error = function(e) "")) else ""
  if (!nzchar(ver)) ver <- "missing"
  lines <- c(lines, paste0(p, "\t", ver))
}
writeLines(lines, con = file(out, encoding = "UTF-8"))
'''


def _probe_packages(
    workdir: Path,
    rscript: Path,
    packages: Sequence[str] = R_PROBE_PACKAGES,
    timeout: float = 60.0,
) -> tuple[dict[str, str | None], str]:
    """在 ``workdir`` 里逐包探测；返回 ``({包: 版本或 None}, 失败原因)``。

    ``drc`` 的旧探针 ``_probe_drc`` 保持原样（返回 ``(ok, reason)``）；这里给
    repeated_r / 2c-stats-ui / 安装器诊断用，记录实际版本、不 pin。
    """
    names = [str(item) for item in packages if str(item)]
    versions: dict[str, str | None] = {name: None for name in names}
    (workdir / "probe_packages.R").write_text(_PACKAGES_PROBE, encoding="utf-8")
    call = ExternalCallRequest(
        argv=[str(rscript), "--vanilla", "probe_packages.R", "packages_probe.txt", *names],
        workdir=str(workdir),
        timeout=max(1.0, min(float(timeout), 60.0)),
        expect=("packages_probe.txt",),
        env=_r_env(),
    )
    try:
        validate_external(call)
    except ExternalRequestInvalid as exc:
        return versions, f"探针请求不合法：{exc}"
    result = run_external(call)
    if result.status != STATUS_OK:
        detail = (result.stderr or result.message or "").strip()
        return versions, f"Rscript 包探针没跑成（{result.status}）：{detail[-400:]}"
    try:
        text = (workdir / "packages_probe.txt").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return versions, f"探针产物读不了：{exc}"
    for line in text.splitlines():
        if "\t" not in line:
            continue
        name, _, value = line.partition("\t")
        name = name.strip()
        value = value.strip()
        if name in versions and value and value != "missing":
            versions[name] = value
    return versions, ""


def probe_packages(
    packages: Sequence[str] | None = None,
    *,
    rscript: Path | None = None,
    timeout: float = 60.0,
) -> dict:
    """逐个探测 R 包是否存在并返回实际版本；缺失/无 R/探针失败都不抛异常。

    返回::

        {
          "rscript": "..." | None,
          "packages": {"drc": "4.0.0", ..., "lmerTest": None},
          "missing": ["lmerTest", ...],
          "available": bool,   # 请求的包全部可用且探针跑成
          "error": "",         # 探针失败原因；包只是缺失时为空
        }
    """
    names = tuple(packages) if packages is not None else R_PROBE_PACKAGES
    outcome: dict = {
        "rscript": None,
        "packages": {name: None for name in names},
        "missing": list(names),
        "available": False,
        "error": "",
    }
    rscript = rscript or locate_rscript()
    if rscript is None:
        outcome["error"] = "未找到 Rscript"
        return outcome
    outcome["rscript"] = str(rscript)
    workdir = make_workspace(prefix="tox-r-packages-")
    try:
        versions, reason = _probe_packages(workdir, rscript, names, timeout)
    finally:
        cleanup_workspace(workdir)
    outcome["packages"] = versions
    outcome["missing"] = [name for name in names if not versions.get(name)]
    outcome["error"] = reason
    outcome["available"] = (not reason) and not outcome["missing"]
    return outcome


def packages_available(
    packages: Sequence[str] = R_TARGET_PACKAGES,
    *,
    rscript: Path | None = None,
    timeout: float = 60.0,
) -> bool:
    """``packages`` 是否全部可加载；测试用它决定真 R 回归跑还是 skip。"""
    return bool(probe_packages(packages, rscript=rscript, timeout=timeout)["available"])


#: ``drc`` 的 ``fct`` **必须写成调用形式** ``LL.4()``，不能写裸函数名 ``LL.4``：
#: drc 4.0-0 的 ``drc:::vec2mat`` 在 R 4.6.2 上 ``deparse(body(fct))`` 返回多行，
#: 再 ``collapse=""`` 粘连后 ``parse`` 报 ``unexpected 'if'``（b-600 实测，portable
#: 与系统 R 同样失败）。回归基准（b-600 的 5 浓度×3 重复样例，LL.4）：
#: ED10=1.845900 / ED50=10.094189 / ED90=55.199437。
_R_SCRIPT = r'''
args <- commandArgs(trailingOnly = TRUE)
if (length(args) < 3) stop("usage: analyze.R <in.csv> <out.json> <out.svg> [model] [reference]")
in_csv <- args[[1]]
out_json <- args[[2]]
out_svg <- args[[3]]
model <- if (length(args) >= 4 && nzchar(args[[4]])) args[[4]] else "LL.4"
reference <- if (length(args) >= 5) args[[5]] else ""

# b-1149：可选 Format Graph / Format Axes 覆盖（URL 编码的 key=value;... 串）。
# 不传时下面绘图分支与原脚本逐字一致。
parse_kv <- function(text) {
  out <- list()
  if (is.na(text) || !nzchar(text)) return(out)
  parts <- strsplit(text, ";", fixed = TRUE)[[1]]
  for (p in parts) {
    idx <- regexpr("=", p, fixed = TRUE)
    if (idx > 0) {
      key <- utils::URLdecode(substr(p, 1, idx - 1))
      val <- utils::URLdecode(substr(p, idx + 1, nchar(p)))
      out[[key]] <- val
    }
  }
  out
}
fmt_opts <- parse_kv(if (length(args) >= 6) args[[6]] else "")
axes_opts <- parse_kv(if (length(args) >= 7) args[[7]] else "")

suppressPackageStartupMessages(library(drc))

d <- read.csv(in_csv, stringsAsFactors = FALSE, fileEncoding = "UTF-8")
if (!all(c("sample", "concentration", "response") %in% names(d))) {
  stop("input csv must have columns: sample, concentration, response")
}
d$sample <- as.character(d$sample)
d$concentration <- suppressWarnings(as.numeric(d$concentration))
d$response <- suppressWarnings(as.numeric(d$response))
d <- d[is.finite(d$concentration) & is.finite(d$response), , drop = FALSE]
if (nrow(d) < 4) stop("not enough finite rows")

allowed <- c("LL.4", "LL.3", "W1.4", "BC.5")
if (!(model %in% allowed)) stop(paste("unsupported model:", model))
fct <- switch(model,
  "LL.4" = LL.4(),
  "LL.3" = LL.3(),
  "W1.4" = W1.4(),
  "BC.5" = BC.5())

curves <- unique(d$sample)
if (!nzchar(reference) || !(reference %in% curves)) reference <- curves[[1]]

json_escape <- function(s) {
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
    if (!is.null(names(x)) && all(nzchar(names(x)))) {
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

empty_df <- function(cols) {
  as.data.frame(setNames(replicate(length(cols), character(0), simplify = FALSE), cols))
}

param_rows <- list()
ed_rows <- list()
fits <- list()
ed50 <- list()
failed <- character(0)
warn_msgs <- character(0)

for (curve in curves) {
  sub <- d[d$sample == curve, , drop = FALSE]
  if (nrow(sub) < 4) {
    failed <- c(failed, curve)
    next
  }
  fit <- tryCatch(
    drm(response ~ concentration, data = sub, fct = fct),
    error = function(e) {
      warn_msgs <<- c(warn_msgs, paste("fit failed for", curve, ":", conditionMessage(e)))
      NULL
    }
  )
  if (is.null(fit)) {
    failed <- c(failed, curve)
    next
  }
  fits[[curve]] <- fit
  cf <- coef(fit)
  for (nm in names(cf)) {
    param_rows[[length(param_rows) + 1]] <- data.frame(
      curve = curve, parameter = nm, value = as.numeric(cf[[nm]]),
      stringsAsFactors = FALSE
    )
  }
  ed <- tryCatch(ED(fit, c(10, 50, 90), interval = "delta"), error = function(e) NULL)
  if (is.null(ed)) {
    # BC.5（hormesis）没有相对 ED 时退回绝对 ED，再不行如实记 warning。
    ed <- tryCatch(
      ED(fit, c(10, 50, 90), interval = "delta", type = "absolute"),
      error = function(e) NULL
    )
  }
  if (is.null(ed)) {
    warn_msgs <<- c(warn_msgs, paste("ED failed for", curve, ": no relative or absolute solution"))
  }
  if (!is.null(ed)) {
    for (i in seq_len(nrow(ed))) {
      ed_rows[[length(ed_rows) + 1]] <- data.frame(
        curve = curve,
        p = c(10, 50, 90)[[i]],
        estimate = as.numeric(ed[i, 1]),
        se = as.numeric(ed[i, 2]),
        lower = as.numeric(ed[i, 3]),
        upper = as.numeric(ed[i, 4]),
        stringsAsFactors = FALSE
      )
    }
    ed50[[curve]] <- as.numeric(ed[2, 1])
  }
}

parallel_rows <- list()
if (length(curves) > 1) {
  fit_all <- tryCatch(
    drm(response ~ concentration, curveid = sample, data = d, fct = fct),
    error = function(e) NULL
  )
  if (!is.null(fit_all)) {
    cp <- tryCatch(compParm(fit_all, "e", "-"), error = function(e) NULL)
    if (!is.null(cp)) {
      for (i in seq_len(nrow(cp))) {
        label <- if (!is.null(rownames(cp))) rownames(cp)[[i]] else as.character(i)
        parallel_rows[[length(parallel_rows) + 1]] <- data.frame(
          comparison = label,
          estimate = as.numeric(cp[i, 1]),
          se = as.numeric(cp[i, 2]),
          t_value = as.numeric(cp[i, 3]),
          p_value = as.numeric(cp[i, 4]),
          stringsAsFactors = FALSE
        )
      }
    }
  }
}

rp_rows <- list()
if (length(ed50) > 0 && !is.null(ed50[[reference]])) {
  ref_ed <- ed50[[reference]]
  for (curve in names(ed50)) {
    value <- ed50[[curve]]
    if (!is.finite(value) || value == 0) next
    rp_rows[[length(rp_rows) + 1]] <- data.frame(
      curve = curve,
      reference = reference,
      ratio = as.numeric(ref_ed / value),
      log_ratio = as.numeric(log(ref_ed / value)),
      stringsAsFactors = FALSE
    )
  }
}

out <- list(
  model = model,
  n = nrow(d),
  curves = curves,
  reference = reference,
  failed_curves = failed,
  warnings = warn_msgs,
  parameters = if (length(param_rows)) do.call(rbind, param_rows) else empty_df(c("curve", "parameter", "value")),
  ed = if (length(ed_rows)) do.call(rbind, ed_rows) else empty_df(c("curve", "p", "estimate", "se", "lower", "upper")),
  parallelism = if (length(parallel_rows)) do.call(rbind, parallel_rows) else empty_df(c("comparison", "estimate", "se", "t_value", "p_value")),
  relative_potency = if (length(rp_rows)) do.call(rbind, rp_rows) else empty_df(c("curve", "reference", "ratio", "log_ratio"))
)
writeLines(to_json(out), con = file(out_json, encoding = "UTF-8"))

tryCatch({
  svg(out_svg, width = 7, height = 5)
  pos <- d[d$concentration > 0, , drop = FALSE]
  if (nrow(pos) > 0) {
    xsc <- if (!is.null(axes_opts[["xscale"]])) axes_opts[["xscale"]] else "log"
    ysc <- if (!is.null(axes_opts[["yscale"]])) axes_opts[["yscale"]] else "linear"
    log_arg <- if (xsc == "log" && ysc == "log") "xy" else if (xsc == "log") "x" else if (ysc == "log") "y" else ""
    pch_val <- if (!is.null(fmt_opts[["pch"]])) suppressWarnings(as.integer(fmt_opts[["pch"]])) else 19
    if (is.na(pch_val)) pch_val <- 19
    grid_cols <- c("#4E79A7", "#E15759", "#59A14F", "#F28E2B", "#76B7B2", "#B07AA1")
    group_cols <- as.integer(factor(pos$sample))
    if (!is.null(fmt_opts[["palette"]])) {
      custom <- strsplit(fmt_opts[["palette"]], ",", fixed = TRUE)[[1]]
      if (length(custom) > 0 && all(nzchar(custom))) {
        grid_cols <- custom
        group_cols <- grid_cols[((as.integer(factor(pos$sample)) - 1) %% length(grid_cols)) + 1]
      }
    }
    if (!is.null(fmt_opts[["color"]])) group_cols <- rep(fmt_opts[["color"]], nrow(pos))
    lwd_val <- if (!is.null(fmt_opts[["line_width"]])) as.numeric(fmt_opts[["line_width"]]) else 2
    if (is.na(lwd_val)) lwd_val <- 2
    lty_val <- if (!is.null(fmt_opts[["line_style"]])) fmt_opts[["line_style"]] else NULL
    xlab_val <- if (!is.null(axes_opts[["xlabel"]])) axes_opts[["xlabel"]] else if (!is.null(fmt_opts[["xlabel"]])) fmt_opts[["xlabel"]] else "concentration"
    ylab_val <- if (!is.null(axes_opts[["ylabel"]])) axes_opts[["ylabel"]] else if (!is.null(fmt_opts[["ylabel"]])) fmt_opts[["ylabel"]] else "response"
    main_val <- if (!is.null(axes_opts[["title"]])) axes_opts[["title"]] else if (!is.null(fmt_opts[["title"]])) fmt_opts[["title"]] else model
    extra <- list(log = log_arg, pch = pch_val, col = group_cols,
                  xlab = xlab_val, ylab = ylab_val, main = main_val)
    if (!is.null(axes_opts[["xmin"]]) && !is.null(axes_opts[["xmax"]])) {
      extra$xlim <- c(as.numeric(axes_opts[["xmin"]]), as.numeric(axes_opts[["xmax"]]))
    }
    if (!is.null(axes_opts[["ymin"]]) && !is.null(axes_opts[["ymax"]])) {
      extra$ylim <- c(as.numeric(axes_opts[["ymin"]]), as.numeric(axes_opts[["ymax"]]))
    }
    hide_axes <- if (!is.null(axes_opts[["hide_axes"]])) axes_opts[["hide_axes"]] else "none"
    if (hide_axes != "none") extra$axes <- FALSE
    do.call(plot, c(list(pos$concentration, pos$response), extra))
    if (hide_axes == "hide_both") {
      # 不画坐标轴
    } else if (hide_axes == "hide_x") {
      axis(2)
    } else if (hide_axes == "hide_y") {
      axis(1)
    }
    for (i in seq_along(names(fits))) {
      curve <- names(fits)[[i]]
      fit <- fits[[curve]]
      limits <- range(pos$concentration[pos$sample == curve])
      if (!is.finite(limits[[1]]) || !is.finite(limits[[2]]) || limits[[1]] <= 0) next
      grid <- exp(seq(log(limits[[1]]), log(limits[[2]]), length.out = 80))
      pred <- tryCatch(predict(fit, newdata = data.frame(concentration = grid)), error = function(e) NULL)
      if (!is.null(pred)) {
        if (is.null(lty_val)) {
          lines(grid, pred, col = grid_cols[((i - 1) %% length(grid_cols)) + 1], lwd = lwd_val)
        } else {
          lines(grid, pred, col = grid_cols[((i - 1) %% length(grid_cols)) + 1], lwd = lwd_val, lty = lty_val)
        }
      }
    }
    legend_show <- if (!is.null(fmt_opts[["legend_show"]])) fmt_opts[["legend_show"]] else "true"
    if (legend_show != "false") {
      if (is.null(lty_val)) {
        legend("bottomright", legend = names(fits), col = grid_cols[seq_along(names(fits))], lwd = lwd_val, bty = "n")
      } else {
        legend("bottomright", legend = names(fits), col = grid_cols[seq_along(names(fits))], lwd = lwd_val, lty = lty_val, bty = "n")
      }
    }
  }
  dev.off()
}, error = function(e) {
  try(dev.off(), silent = TRUE)
  writeLines(paste0("<!-- figure failed: ", conditionMessage(e), " -->"),
             con = file(out_svg, encoding = "UTF-8"))
})
'''


def _encode_r_plot_options(options: dict[str, str]) -> str:
    """把 key→value 编码成 URL 编码的 ``k=v;...`` 串（R 侧 URLdecode 还原）。"""
    from urllib.parse import quote

    parts = []
    for key, value in options.items():
        if value is None or str(value) == "":
            continue
        parts.append(
            f"{quote(str(key), safe='')}={quote(str(value), safe='')}"
        )
    return ";".join(parts)


def _r_plot_option_args(params: dict) -> tuple[str, str]:
    """从 graph_specs / format_graph / format_axes 生成 (format 串, axes 串)。

    没有任何新格式/轴参数时返回 ``("", "")``，调用方不追加 argv（默认图不变）。
    """
    from .graph_meta import resolve_render_options

    fmt, axes_spec = resolve_render_options(params, "method")
    fmt_opts: dict[str, str] = {}
    if isinstance(fmt, dict):
        merged: dict = dict(fmt.get("global") or {})
        datasets = fmt.get("datasets") or {}
        if datasets:
            first = next(iter(datasets.values()))
            if isinstance(first, dict):
                merged.update(first)
        if merged.get("palette"):
            fmt_opts["palette"] = ",".join(str(item) for item in merged["palette"])
        if merged.get("title") is not None:
            fmt_opts["title"] = str(merged["title"])
        if merged.get("xlabel") is not None:
            fmt_opts["xlabel"] = str(merged["xlabel"])
        if merged.get("ylabel") is not None:
            fmt_opts["ylabel"] = str(merged["ylabel"])
        line = merged.get("line") if isinstance(merged.get("line"), dict) else {}
        if line.get("width") is not None:
            fmt_opts["line_width"] = str(line["width"])
        if line.get("style") is not None:
            mapping = {"solid": "solid", "dashed": "dashed", "dotted": "dotted", "dashdot": "dotdash"}
            fmt_opts["line_style"] = mapping.get(str(line["style"]), str(line["style"]))
        if line.get("color") is not None:
            fmt_opts["color"] = str(line["color"])
        legend = merged.get("legend") if isinstance(merged.get("legend"), dict) else {}
        if "show" in legend:
            fmt_opts["legend_show"] = "true" if legend["show"] else "false"
    axes_opts: dict[str, str] = {}
    if isinstance(axes_spec, dict):
        x_cfg = axes_spec.get("x") if isinstance(axes_spec.get("x"), dict) else {}
        y_cfg = axes_spec.get("y_left") if isinstance(axes_spec.get("y_left"), dict) else {}
        frame = axes_spec.get("frame") if isinstance(axes_spec.get("frame"), dict) else {}
        titles = axes_spec.get("titles") if isinstance(axes_spec.get("titles"), dict) else {}
        if x_cfg.get("scale") is not None:
            axes_opts["xscale"] = str(x_cfg["scale"])
        if y_cfg.get("scale") is not None:
            axes_opts["yscale"] = str(y_cfg["scale"])
        if x_cfg.get("min") is not None:
            axes_opts["xmin"] = str(x_cfg["min"])
        if x_cfg.get("max") is not None:
            axes_opts["xmax"] = str(x_cfg["max"])
        if y_cfg.get("min") is not None:
            axes_opts["ymin"] = str(y_cfg["min"])
        if y_cfg.get("max") is not None:
            axes_opts["ymax"] = str(y_cfg["max"])
        x_title = titles.get("x") if isinstance(titles.get("x"), dict) else x_cfg.get("title")
        y_title = titles.get("y_left") if isinstance(titles.get("y_left"), dict) else y_cfg.get("title")
        graph_title = titles.get("graph") if isinstance(titles.get("graph"), dict) else None
        if isinstance(x_title, dict) and x_title.get("text") is not None:
            axes_opts["xlabel"] = str(x_title["text"])
        if isinstance(y_title, dict) and y_title.get("text") is not None:
            axes_opts["ylabel"] = str(y_title["text"])
        if isinstance(graph_title, dict) and graph_title.get("text") is not None:
            axes_opts["title"] = str(graph_title["text"])
        if frame.get("hide_axes") not in (None, "", "none"):
            axes_opts["hide_axes"] = str(frame["hide_axes"])
    return _encode_r_plot_options(fmt_opts), _encode_r_plot_options(axes_opts)


class DoseResponseBackend:
    """R drc 剂量效应：LL.4 / LL.3 / W1.4 / BC.5；ED10/50/90、相对毒力、平行性。"""

    key = "dose_response"
    version = VERSION
    description = "剂量效应（R drc）"
    purpose = "dose"
    param_keys = dialog_param_keys("dose_response")
    # 照 _R_SCRIPT：drc::drm(fct=...) + ED(..., interval="delta")。
    formula = (
        "R drc::drm 拟合浓度-效应曲线：LL.4 四参数 log-logistic、"
        "LL.3 三参数 log-logistic、W1.4 Weibull、BC.5 双相（hormesis）；"
        "ED10/50/90 由 ED() 求（interval=delta 给 95% CI）。"
    )

    def analyze(self, request: AnalysisRequest) -> AnalysisResult:
        validate_request(request)
        params = dict(request.params or {})
        model = str(params.get("model") or DEFAULT_MODEL)
        if model not in ALLOWED_MODELS:
            raise AnalysisFailed(
                f"未知剂量效应模型 {model!r}；可选：{'、'.join(ALLOWED_MODELS)}"
            )
        reference = str(params.get("reference") or "")
        try:
            timeout = float(params.get("timeout") or DEFAULT_TIMEOUT)
        except (TypeError, ValueError):
            raise AnalysisFailed(f"timeout 不是数字：{params.get('timeout')!r}") from None

        series, rows, unit = select_dose_rows(request)
        rscript = locate_rscript()
        if rscript is None:
            raise AnalysisUnavailable(
                "未找到 Rscript：未配置 TOXLIB_RSCRIPT / TOXLIB_R_HOME，"
                "随包 r_portable/ 不存在，系统也没有 R。"
            )

        workdir = make_workspace(prefix="tox-analysis-")
        try:
            drc_ok, drc_reason = _probe_drc(workdir, rscript, timeout)
            if not drc_ok:
                # 「R 在、drc 不在」是依赖缺失（可修：装 drc / 指个带 drc 的 R），
                # 不是分析失败。降级语义见 b-657 / 《23_Mac安装与更新》R 段。
                raise AnalysisUnavailable(
                    f"找到 Rscript（{rscript}）但 drc 不可用：{drc_reason}。"
                    "按《23_Mac安装与更新》的 R 段装 drc，"
                    "或用 TOXLIB_RSCRIPT / TOXLIB_R_HOME 指向带 drc 的 R。"
                )
            _write_input(workdir, rows)
            (workdir / "analyze.R").write_text(_R_SCRIPT, encoding="utf-8")
            plot_fmt_arg, plot_axes_arg = _r_plot_option_args(params)
            argv = [
                str(rscript),
                "--vanilla",
                "analyze.R",
                "data.csv",
                "out.json",
                "dose_response.svg",
                model,
                reference,
            ]
            if plot_fmt_arg or plot_axes_arg:
                argv.extend([plot_fmt_arg, plot_axes_arg])
            try:
                call = ExternalCallRequest(
                    argv=argv,
                    workdir=str(workdir),
                    timeout=timeout,
                    expect=("out.json",),
                    env=_r_env(),
                )
                validate_external(call)
            except ExternalRequestInvalid as exc:
                raise AnalysisFailed(f"外部调用请求不合法：{exc}") from None

            result = run_external(call)
            if result.status != STATUS_OK:
                raise AnalysisFailed(result.message, result.to_dict())

            try:
                data = json.loads((workdir / "out.json").read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise AnalysisFailed(f"R 输出不是合法 JSON：{exc}") from None

            figure_path = workdir / "dose_response.svg"
            figure = None
            if figure_path.is_file():
                raw_svg = figure_path.read_text(encoding="utf-8", errors="replace")
                # base R 的 svg() 会带 XML 声明；前端 innerHTML 只吃 <svg> 根。
                start = raw_svg.find("<svg")
                figure = raw_svg[start:] if start >= 0 else raw_svg
            raw_warnings = data.pop("warnings", []) or []
            if isinstance(raw_warnings, str):
                warnings = [raw_warnings]
            else:
                warnings = [str(item) for item in raw_warnings]
            failed = data.get("failed_curves") or []
            if isinstance(failed, str):
                failed = [failed]
            if failed:
                warnings.append("这些曲线拟合失败：" + "、".join(str(k) for k in failed))
            if result.stderr.strip():
                warnings.append("R stderr：" + result.stderr.strip()[-500:])
            data["series"] = series
            data["unit"] = unit
            return AnalysisResult(
                method=self.key,
                version=self.version,
                data=data,
                figure=figure,
                warnings=warnings,
            )
        finally:
            cleanup_workspace(workdir)


def _write_input(workdir: Path, rows: Sequence[dict]) -> None:
    with (workdir / "data.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["sample", "concentration", "response"])
        for row in rows:
            writer.writerow(
                [
                    row["sample"],
                    repr(float(row["concentration"])),
                    repr(float(row["response"])),
                ]
            )


__all__ = [
    "VERSION",
    "ALLOWED_MODELS",
    "R_TARGET_PACKAGES",
    "R_PROBE_PACKAGES",
    "DoseResponseBackend",
    "drc_available",
    "locate_rscript",
    "packages_available",
    "probe_packages",
    "r_available",
    "r_library_dirs",
]
