"""SPSS 外部引擎进程调度与 OXML 解析（纯标准库，b-1413）。

本模块只依赖 Python 标准库：不 import prism_auto / pandas / numpy / lxml。
宿主契约（AnalysisRequest / AnalysisResult / AnalysisFailed）由
``spss_engine_backend`` 负责映射；这里只做：

- ``detect_spss``：按 ``TOXLIB_SPSS_EXE`` → ``SPSS_EXE`` → 默认 27 / 26 路径
  定位 stats.exe，并区分 available / not_found / not_executable；
- ``build_probit_syntax``：照 prism_auto/spss.py 的 DATA LIST FREE + PROBIT
  语法（连续剂量必须 WITH；子命令续行缩进、主命令顶格）并包 OMS OXML；
- ``run_probit_job``：全局跨进程串行锁 + 超时只杀本 PID 进程树 + 产物校验
  （result.html 存在 + result.xml 非空 + 预期 Confidence Limits pivot）；
  工作目录非 ASCII / 含空格时先走 ASCII 临时目录，结束后把产物拷回；
- ``read_oxml`` 与各 ``parse_*``：用 ElementTree 解析 OXML（全精度 number）。
"""

from __future__ import annotations

import contextlib
import hashlib
import math
import os
import shutil
import subprocess
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

PLUGIN_ID = "spss-engine"
ENV_EXE = "TOXLIB_SPSS_EXE"
ENV_EXE_COMPAT = "SPSS_EXE"
DEFAULT_CANDIDATES = (
    r"C:\Program Files\IBM\SPSS\Statistics\27\stats.exe",
    r"C:\Program Files\IBM\SPSS\Statistics\26\stats.exe",
)
DEFAULT_TIMEOUT = 180.0
EXPECTED_PIVOT_SUBTYPE = "Confidence Limits"
ARTIFACT_NAMES = ("job.sps", "job.spj", "result.html", "result.xml")

#: 进程内串行锁（文件锁之外再挡一次，保证同进程多线程也串行）。
_THREAD_LOCK = threading.Lock()


class SpssError(RuntimeError):
    """SPSS 调用失败的基类，带可读消息与结构化 details。"""

    def __init__(self, message: str, details: Mapping[str, Any] | None = None) -> None:
        self.message = str(message)
        self.details = dict(details or {})
        super().__init__(self.message)


class SpssUnavailable(SpssError):
    """找不到 / 不可执行 SPSS（映射为宿主的 E_ANALYSIS_UNAVAILABLE）。"""


# --------------------------------------------------------------------------- #
# SPSS 可执行文件定位与可用性检测
# --------------------------------------------------------------------------- #
def _is_executable_file(path: Path) -> bool:
    if not path.is_file():
        return False
    if os.name == "nt":
        # Windows 只认可执行扩展名（假 stats.exe / .cmd 桩也走这条）。
        return path.suffix.lower() in (".exe", ".com", ".bat", ".cmd")
    return os.access(path, os.X_OK)


def _pick_candidate(env: Mapping[str, str]) -> tuple[str, str]:
    for key in (ENV_EXE, ENV_EXE_COMPAT):
        raw = str(env.get(key) or "").strip().strip('"')
        if raw:
            return raw, key
    for candidate in DEFAULT_CANDIDATES:
        if Path(candidate).exists():
            return candidate, "default"
    return DEFAULT_CANDIDATES[0], "default"


def detect_spss(env: Mapping[str, str] | None = None) -> dict[str, Any]:
    """检测本机 SPSS 可用性，返回可 JSON 序列化的状态（不启动进程）。"""
    env_map = os.environ if env is None else env
    chosen, source = _pick_candidate(env_map)
    path = Path(chosen)
    status = "available"
    if not path.exists():
        status = "not_found"
        message = (
            f"未找到 SPSS 可执行文件：{path}（来源：{source}；"
            f"可通过环境变量 {ENV_EXE} 或 {ENV_EXE_COMPAT} 指定 stats.exe 路径）"
        )
    elif not _is_executable_file(path):
        status = "not_executable"
        message = (
            f"SPSS 路径不可执行：{path}（来源：{source}；"
            "需要指向 stats.exe 可执行文件）"
        )
    else:
        message = f"已找到 SPSS：{path}（来源：{source}）"
    return {
        "available": status == "available",
        "status": status,
        "path": str(path),
        "source": source,
        "message": message,
        "env_vars": [ENV_EXE, ENV_EXE_COMPAT],
        "candidates": [
            {"path": str(item), "source": "default"} for item in DEFAULT_CANDIDATES
        ],
    }


def resolve_spss_exe(env: Mapping[str, str] | None = None) -> Path:
    info = detect_spss(env)
    if not info["available"]:
        raise SpssUnavailable(info["message"], details={"status": info["status"], "path": info["path"]})
    return Path(info["path"])


# --------------------------------------------------------------------------- #
# 参数归一 / 语法生成
# --------------------------------------------------------------------------- #
def normalize_log_base(value: Any) -> int | float | str:
    """与内置 probit 同口径：10 / 'e' / 大于 1 的数（拒绝 bool / 非法）。"""
    if value is None:
        return 10
    if isinstance(value, bool):
        raise ValueError(f"log_base 必须是大于 1 的数或 'e'，收到 {value!r}")
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("10", "log10", "base10"):
            return 10
        if text in ("e", "ln", "natural"):
            return "e"
        try:
            number = float(text)
        except ValueError:
            raise ValueError(f"log_base 必须是大于 1 的数或 'e'，收到 {value!r}") from None
    else:
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"log_base 必须是大于 1 的数或 'e'，收到 {value!r}") from None
    if not math.isfinite(number) or number <= 1:
        raise ValueError(f"log_base 必须是大于 1 的数或 'e'，收到 {value!r}")
    if number == 10:
        return 10
    if abs(number - math.e) < 1e-12:
        return "e"
    return int(number) if float(number).is_integer() else number


def log_base_number(base: int | float | str) -> float:
    """SPSS ``/LOG`` 只收 > 1 的数值底；``'e'`` 换算为 math.e。"""
    if base == "e":
        return math.e
    return float(base)


def _log_base_text(base: int | float | str) -> str:
    if base == "e":
        return repr(math.e)
    number = float(base)
    if number.is_integer():
        return str(int(number))
    return repr(number)


def _format_dose(value: float) -> str:
    text = format(float(value), ".10g")
    if "e" in text or "E" in text:
        text = format(float(value), ".10f").rstrip("0").rstrip(".")
    return text or "0"


def build_probit_syntax(
    rows: Sequence[Mapping[str, Any]],
    *,
    log_base: int | float | str,
    oxml_out: Path | str,
    dose: str = "dose",
    ndead: str = "ndead",
    ntested: str = "ntested",
) -> str:
    """生成 SPSS 语法（含 OMS OXML）。

    口径照 prism_auto/spss.py build_syntax：逐重复行内联（不按剂量汇总）；
    连续剂量必须 ``WITH``（用 ``BY`` 会停止）；``/PRINT`` 只写 ``FREQ CI RMP``
    （``/PRINT ALL`` 在 SPSS 27 非法）。主命令全部顶格，子命令按 SPSS 习惯缩进。
    """
    data_lines = [
        f"{_format_dose(float(row['dose']))} "
        f"{int(round(float(row['ndead'])))} {int(round(float(row['ntested'])))}"
        for row in rows
    ]
    oms_path = Path(oxml_out).as_posix()
    oms = f"OMS /SELECT ALL /DESTINATION FORMAT=OXML OUTFILE='{oms_path}'.\n"
    head = (
        f"DATA LIST FREE / {dose} (F8.2) {ndead} (F8.0) {ntested} (F8.0).\n"
        "BEGIN DATA.\n" + "\n".join(data_lines) + "\nEND DATA.\n"
    )
    body = (
        f"PROBIT {ndead} OF {ntested} WITH {dose}\n"
        "  /MODEL PROBIT\n"
        f"  /LOG {_log_base_text(log_base)}\n"
        "  /CRITERIA ITERATE(50) STEPLIMIT(1)\n"
        "  /PRINT FREQ CI RMP.\n"
    )
    return oms + head + body + "OMSEND.\n"


def _spj_xml(html_path: Path, sps_path: Path) -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<job xmlns="http://www.ibm.com/software/analytics/spss/xml/production"\n'
        '     syntaxFormat="batch" syntaxErrorHandling="stop">\n'
        f'  <output outputPath="{html_path.resolve()}" outputFormat="html"/>\n'
        f'  <syntax syntaxPath="{sps_path.resolve()}"/>\n'
        "</job>\n"
    )


# --------------------------------------------------------------------------- #
# 跨进程串行锁 / 子进程 / 工作目录
# --------------------------------------------------------------------------- #
@contextlib.contextmanager
def engine_lock(lock_path: Path, wait_timeout: float):
    """全局跨进程串行锁：SPSS 27 并发 production job 会互相阻塞。"""
    lock_path = Path(lock_path)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    timeout = max(1.0, float(wait_timeout))
    if not _THREAD_LOCK.acquire(timeout=timeout):
        raise SpssError(f"等待 SPSS 串行锁超时（{wait_timeout}s）", details={"lock": str(lock_path)})
    fd = None
    try:
        fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o666)
        try:
            os.write(fd, b"0")
        except OSError:
            pass
        deadline = time.monotonic() + timeout
        locked = False
        if os.name == "nt":
            import msvcrt

            while True:
                try:
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    locked = True
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        break
                    time.sleep(0.2)
            if not locked:
                raise SpssError(f"等待 SPSS 串行锁超时（{wait_timeout}s）", details={"lock": str(lock_path)})
            try:
                yield
            finally:
                try:
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
        else:
            import fcntl

            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    locked = True
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        break
                    time.sleep(0.2)
            if not locked:
                raise SpssError(f"等待 SPSS 串行锁超时（{wait_timeout}s）", details={"lock": str(lock_path)})
            try:
                yield
            finally:
                try:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                except OSError:
                    pass
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        _THREAD_LOCK.release()


def _kill_pid_tree(pid: int) -> bool:
    """只杀本次启动的进程树（不按进程名批量杀 stats）。"""
    if os.name == "nt":
        try:
            completed = subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return completed.returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False
    try:
        import signal

        os.killpg(os.getpgid(pid), signal.SIGKILL)
        return True
    except OSError:
        return False


def _run_process(argv: Sequence[str], cwd: Path, timeout: float) -> dict[str, Any]:
    started = time.monotonic()
    kwargs: dict[str, Any] = {}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
    else:
        kwargs["start_new_session"] = True
    try:
        proc = subprocess.Popen(
            list(argv),
            cwd=str(cwd),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            **kwargs,
        )
    except OSError as exc:
        return {
            "pid": None,
            "spawn_failed": f"{type(exc).__name__}: {exc}",
            "timed_out": False,
            "killed_tree": False,
            "exit_code": None,
            "duration_seconds": round(time.monotonic() - started, 2),
            "stdout": "",
            "stderr": "",
        }
    timed_out = False
    killed_tree = False
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        killed_tree = _kill_pid_tree(proc.pid)
        try:
            out, err = proc.communicate(timeout=15)
        except Exception:  # noqa: BLE001 - 兜底强杀
            try:
                proc.kill()
            except OSError:
                pass
            out, err = b"", b""
    return {
        "pid": proc.pid,
        "spawn_failed": "",
        "timed_out": timed_out,
        "killed_tree": killed_tree,
        "exit_code": proc.returncode,
        "duration_seconds": round(time.monotonic() - started, 2),
        "stdout": (out or b"").decode("utf-8", "replace")[-2000:],
        "stderr": (err or b"").decode("utf-8", "replace")[-2000:],
    }


def _is_ascii_safe(path: Path) -> bool:
    text = str(path)
    return text.isascii() and " " not in text


def _make_ascii_temp_dir() -> Path:
    """找一个纯 ASCII、无空格的临时根（SPSS OXML 在非 ASCII 路径下不生成）。"""
    candidates: list[str] = []
    for raw in (
        tempfile.gettempdir(),
        os.environ.get("TEMP"),
        os.environ.get("TMP"),
        "C:/Windows/Temp" if os.name == "nt" else "/tmp",
        "/var/tmp" if os.name != "nt" else "",
    ):
        if raw:
            candidates.append(str(raw))
    for raw in candidates:
        root = Path(raw)
        try:
            if not root.is_dir():
                continue
            resolved = root.resolve()
        except OSError:
            continue
        if _is_ascii_safe(resolved):
            return Path(tempfile.mkdtemp(prefix="spss-engine-", dir=str(resolved)))
    raise SpssError("找不到纯 ASCII 的临时目录来运行 SPSS（OXML 在非 ASCII 路径下不会生成）")


def _file_info(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"path": str(path), "exists": False, "bytes": 0, "sha256": None}
    raw = path.read_bytes()
    return {
        "path": str(path),
        "exists": True,
        "bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
    }


def _clear_previous_outputs(run_dir: Path) -> None:
    for name in ARTIFACT_NAMES:
        target = run_dir / name
        if target.is_file():
            try:
                target.unlink()
            except OSError:
                pass


# --------------------------------------------------------------------------- #
# 运行一次 SPSS production PROBIT job
# --------------------------------------------------------------------------- #
def run_probit_job(
    rows: Sequence[Mapping[str, Any]],
    *,
    log_base: int | float | str,
    exe: Path,
    target_dir: Path,
    lock_path: Path,
    timeout: float = DEFAULT_TIMEOUT,
) -> dict[str, Any]:
    """写 .sps/.spj → 全局串行跑 SPSS → 校验产物并返回。

    成功判据不靠退出码：``result.html`` 存在 + ``result.xml`` 非空且可解析 +
    含预期 ``Confidence Limits`` pivot。超时只杀本次 Popen 的进程树。
    """
    target_path = Path(target_dir).resolve()
    if _is_ascii_safe(target_path):
        run_dir = target_path
        temp_used = False
        run_dir.mkdir(parents=True, exist_ok=True)
    else:
        run_dir = _make_ascii_temp_dir()
        temp_used = True
        target_path.mkdir(parents=True, exist_ok=True)
        _clear_previous_outputs(target_path)

    result_syntax = ""
    result_pivots: list[OxmlPivot] = []
    run: dict[str, Any] = {}
    try:
        with engine_lock(lock_path, max(10.0, float(timeout))):
            _clear_previous_outputs(run_dir)
            oxml_path = run_dir / "result.xml"
            html_path = run_dir / "result.html"
            sps_path = run_dir / "job.sps"
            spj_path = run_dir / "job.spj"
            syntax = build_probit_syntax(rows, log_base=log_base, oxml_out=oxml_path)
            sps_path.write_text(syntax, encoding="gbk", errors="replace")
            spj_path.write_text(_spj_xml(html_path, sps_path), encoding="utf-8")

            run = _run_process(
                [str(exe), "-production", "silent", str(spj_path)],
                run_dir,
                float(timeout),
            )
            if run["spawn_failed"]:
                raise SpssError(
                    f"SPSS 启动失败：{run['spawn_failed']}",
                    details={"run": run, "workdir": str(target_path)},
                )
            if run["timed_out"]:
                raise SpssError(
                    f"SPSS 超时（{timeout}s），已杀本 PID 进程树",
                    details={
                        "run": run,
                        "workdir": str(target_path),
                        "killed_tree": run["killed_tree"],
                    },
                )
            if not html_path.is_file():
                raise SpssError(
                    f"SPSS 未产出 result.html（退出码 {run['exit_code']}；"
                    "production 模式退出码恒可能为 0，不能当成功判据）",
                    details={"run": run, "workdir": str(target_path), "html_exists": False},
                )
            if not oxml_path.is_file() or oxml_path.stat().st_size == 0:
                raise SpssError(
                    "SPSS 未生成有效 OXML：result.xml 缺失或为空"
                    "（production 退出码恒可能为 0，不能当成功判据）",
                    details={
                        "run": run,
                        "workdir": str(target_path),
                        "html_exists": True,
                        "html_bytes": html_path.stat().st_size,
                        "oxml_exists": oxml_path.is_file(),
                    },
                )
            try:
                pivots = read_oxml(oxml_path)
            except SpssError as exc:
                raise SpssError(
                    f"SPSS OXML 解析失败：{exc}",
                    details={"run": run, "workdir": str(target_path), "pivot_subtypes": []},
                ) from None
            subtypes = [pivot.subtype for pivot in pivots]
            if not any(pivot.subtype == EXPECTED_PIVOT_SUBTYPE for pivot in pivots):
                raise SpssError(
                    f"SPSS OXML 缺少预期 pivot {EXPECTED_PIVOT_SUBTYPE!r}"
                    f"（退出码 {run['exit_code']}；语法失败也常为 0）",
                    details={
                        "run": run,
                        "workdir": str(target_path),
                        "pivot_subtypes": subtypes,
                    },
                )
            result_syntax = syntax
            result_pivots = pivots
    finally:
        if temp_used:
            try:
                target_path.mkdir(parents=True, exist_ok=True)
                for name in ARTIFACT_NAMES:
                    source = run_dir / name
                    if source.is_file():
                        shutil.copy2(source, target_path / name)
            finally:
                shutil.rmtree(run_dir, ignore_errors=True)

    return {
        "work_dir": str(target_path),
        "run_dir": str(target_path) if not temp_used else "",
        "used_ascii_temp": temp_used,
        "syntax": result_syntax,
        "pivots": result_pivots,
        "process": {
            "pid": run.get("pid"),
            "exit_code": run.get("exit_code"),
            "timed_out": bool(run.get("timed_out")),
            "killed_tree": bool(run.get("killed_tree")),
            "duration_seconds": run.get("duration_seconds"),
            "stdout_tail": str(run.get("stdout") or "")[-400:],
            "stderr_tail": str(run.get("stderr") or "")[-400:],
        },
        "artifacts": {
            "job_sps": _file_info(target_path / "job.sps"),
            "job_spj": _file_info(target_path / "job.spj"),
            "result_html": _file_info(target_path / "result.html"),
            "result_xml": _file_info(target_path / "result.xml"),
        },
    }


# --------------------------------------------------------------------------- #
# OXML 解析（纯 ElementTree）
# --------------------------------------------------------------------------- #
@dataclass
class OxmlCell:
    layer: tuple[str, ...]
    row: tuple[str, ...]
    column: tuple[str, ...]
    number: float | None
    text: str | None


@dataclass
class OxmlPivot:
    subtype: str
    title: str
    cells: list[OxmlCell]


def _local_tag(element: ET.Element) -> str:
    return element.tag.split("}")[-1]


def _walk_oxml(
    element: ET.Element,
    *,
    axis: str | None = None,
    row: tuple[str, ...] = (),
    column: tuple[str, ...] = (),
    layer: tuple[str, ...] = (),
    out: list[OxmlCell],
) -> None:
    tag = _local_tag(element)
    if tag == "dimension":
        current_axis = element.get("axis") or axis
        for child in element:
            _walk_oxml(child, axis=current_axis, row=row, column=column, layer=layer, out=out)
        return
    if tag in ("category", "group"):
        raw_label = element.get("text") if element.get("text") is not None else element.get("number")
        push = (tag == "category") or (element.get("hide") != "true" and raw_label is not None)
        next_row, next_column, next_layer = row, column, layer
        if push and raw_label is not None:
            label = str(raw_label)
            if axis == "row":
                next_row = row + (label,)
            elif axis == "column":
                next_column = column + (label,)
            elif axis == "layer":
                next_layer = layer + (label,)
        for child in element:
            _walk_oxml(
                child,
                axis=axis,
                row=next_row,
                column=next_column,
                layer=next_layer,
                out=out,
            )
        return
    if tag == "cell":
        raw_number = element.get("number")
        try:
            number = float(raw_number) if raw_number is not None else None
        except (TypeError, ValueError):
            number = None
        out.append(
            OxmlCell(
                layer=tuple(layer),
                row=tuple(row),
                column=tuple(column),
                number=number,
                text=element.get("text"),
            )
        )
        return
    for child in element:
        _walk_oxml(child, axis=axis, row=row, column=column, layer=layer, out=out)


def read_oxml(path: Path) -> list[OxmlPivot]:
    """读 OXML → 全部 pivotTable（每个 pivot 保留行/列标签层级与 number）。"""
    path = Path(path)
    if not path.is_file():
        raise SpssError(f"OXML 不存在：{path}")
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError as exc:
        raise SpssError(f"OXML 不可解析（可能 SPSS 中途退出，文件只写了一半）：{exc}") from None
    pivots: list[OxmlPivot] = []
    for element in root.iter():
        if _local_tag(element) != "pivotTable":
            continue
        cells: list[OxmlCell] = []
        _walk_oxml(element, out=cells)
        pivots.append(
            OxmlPivot(
                subtype=str(element.get("subType") or ""),
                title=str(element.get("text") or ""),
                cells=cells,
            )
        )
    if not pivots:
        raise SpssError(f"OXML 里没有任何 pivotTable：{path}")
    return pivots


def _pivot_by_subtype(pivots: Sequence[OxmlPivot], subtype: str) -> OxmlPivot:
    for pivot in pivots:
        if pivot.subtype == subtype:
            return pivot
    existing = sorted({pivot.subtype for pivot in pivots})
    raise SpssError(f"OXML 里没有 {subtype!r} 表。现有：{existing}")


def _find_pivot(pivots: Sequence[OxmlPivot], subtype: str) -> OxmlPivot | None:
    for pivot in pivots:
        if pivot.subtype == subtype:
            return pivot
    return None


def _probability_from_row(row: Sequence[str]) -> float | None:
    """行标签里读概率档：`['PROBIT', '.500']` → 0.5（维度名本地化，不按名字取）。"""
    for part in reversed(row or ()):
        try:
            value = float(str(part).strip())
        except ValueError:
            continue
        if 0 < value < 1:
            return value
    return None


def parse_confidence_limits(
    pivots: Sequence[OxmlPivot], log_base: int | float | str
) -> list[dict[str, Any]]:
    """从 Confidence Limits pivot 读 35 档 LCx（全精度、权威读数路）。

    dose / log(dose) 两块按 ``log_base ** log估算 ≈ dose估算`` 判定，与
    prism_auto/spss.py 同口径；CI 缺失时保留点估计、CI 置 None。
    """
    pivot = _pivot_by_subtype(pivots, EXPECTED_PIVOT_SUBTYPE)
    base_value = log_base_number(log_base)

    by_prob: dict[float, dict[str, list[float | None]]] = {}
    for cell in pivot.cells:
        probability = _probability_from_row(cell.row)
        if probability is None or not cell.column:
            continue
        by_prob.setdefault(probability, {}).setdefault(cell.column[0], []).append(cell.number)
    if not by_prob:
        raise SpssError("OXML 的 Confidence Limits 表里读不到任何概率档")

    probe = min(by_prob, key=lambda p: abs(p - 0.5))
    blocks = by_prob[probe]
    if len(blocks) != 2:
        raise SpssError(
            f"Confidence Limits 期望 dose / log(dose) 两块，实际 {len(blocks)} 块："
            f"{sorted(blocks)}"
        )
    keys = list(blocks)
    a = blocks[keys[0]][0] if blocks[keys[0]] else None
    b = blocks[keys[1]][0] if blocks[keys[1]] else None
    if a is None or b is None:
        raise SpssError("Confidence Limits 的点估计缺失，判不出 dose / log(dose) 两块")
    tol = 1e-4 * max(abs(a), abs(b), 1.0)
    if abs((base_value ** b) - a) <= tol:
        dose_key = keys[0]
    elif abs((base_value ** a) - b) <= tol:
        dose_key = keys[1]
    else:
        raise SpssError(
            f"dose 与 log(dose) 两块对不上（log_base={log_base}）：{a} vs {b}；"
            "结构可能变了，不猜"
        )

    rows: list[dict[str, Any]] = []
    for probability in sorted(by_prob):
        values = by_prob[probability].get(dose_key)
        if values is None or len(values) != 3:
            raise SpssError(
                f"概率档 {probability} 的 dose 块不是 3 格（估算/下限/上限）：{values}"
            )
        estimate, low, high = values
        present = [value for value in values if value is not None]
        if len(present) == 3:
            low, estimate, high = sorted(present)  # 下限 ≤ 估算 ≤ 上限
        if estimate is None:
            raise SpssError(f"概率档 {probability} 的 dose 估算缺失")
        rows.append(
            {
                "probability": float(probability),
                "estimate": float(estimate),
                "ci_low": None if low is None else float(low),
                "ci_high": None if high is None else float(high),
            }
        )
    if not rows:
        raise SpssError("Confidence Limits 表解析为空")
    return rows


def parse_goodness_of_fit(pivots: Sequence[OxmlPivot]) -> dict[str, Any]:
    """ChiSquareTests pivot：按文档顺序取 卡方 / 自由度 / 显著性。"""
    pivot = _pivot_by_subtype(pivots, "ChiSquareTests")
    numbers = [cell.number for cell in pivot.cells if cell.number is not None]
    if len(numbers) < 3:
        raise SpssError(f"ChiSquareTests 表里读不到 3 个数值（卡方/自由度/显著性）：{numbers}")
    chi_square, df_raw, p_value = float(numbers[0]), float(numbers[1]), float(numbers[2])
    degrees = int(round(df_raw))
    if degrees <= 0:
        raise SpssError(f"ChiSquareTests 的自由度非法：{df_raw}")
    return {
        "test": "皮尔逊拟合优度检验",
        "chi_square": chi_square,
        "df": degrees,
        "p": p_value,
    }


_PARAM_FIELDS = ("estimate", "se", "z", "p", "ci_low", "ci_high")


def parse_coefficients(pivots: Sequence[OxmlPivot]) -> dict[str, dict[str, Any]]:
    """Parameter Estimates pivot：按行（dose / 截距）与文档顺序取 6 个数值。"""
    pivot = _find_pivot(pivots, "Parameter Estimates")
    if pivot is None:
        return {}
    by_row: dict[tuple[str, ...], list[float | None]] = {}
    for cell in pivot.cells:
        if not cell.row:
            continue
        by_row.setdefault(cell.row, []).append(cell.number)

    dose_values: list[float | None] | None = None
    intercept_values: list[float | None] | None = None
    for row_label, values in by_row.items():
        if any(str(part).strip().lower() == "dose" for part in row_label):
            dose_values = values
        elif len([value for value in values if value is not None]) >= 2 and intercept_values is None:
            intercept_values = values
    if dose_values is None:
        return {}

    def _pack(values: list[float | None]) -> dict[str, Any]:
        packed: dict[str, Any] = {}
        for index, name in enumerate(_PARAM_FIELDS):
            value = values[index] if index < len(values) else None
            packed[name] = None if value is None else float(value)
        return packed

    out: dict[str, dict[str, Any]] = {"dose": _pack(dose_values)}
    if intercept_values is not None:
        out["intercept"] = _pack(intercept_values)
    return out


def parse_convergence(pivots: Sequence[OxmlPivot]) -> dict[str, Any]:
    """Convergence Information pivot：迭代次数 + 是否找到最佳解。"""
    pivot = _find_pivot(pivots, "Convergence Information")
    if pivot is None:
        return {}
    numbers = [cell.number for cell in pivot.cells if cell.number is not None]
    texts = [
        str(cell.text).strip()
        for cell in pivot.cells
        if cell.number is None and cell.text is not None and str(cell.text).strip()
    ]
    return {
        "iterations": int(round(numbers[0])) if numbers else None,
        "converged": (texts[0].lower() in ("是", "yes", "true")) if texts else None,
    }


def parse_case_processing(pivots: Sequence[OxmlPivot]) -> dict[str, Any]:
    """Data Information pivot：有效 / 已拒绝 / 控制组个案数（按行标签路径归集）。"""
    pivot = _find_pivot(pivots, "Data Information")
    if pivot is None:
        return {}
    out: dict[str, Any] = {}
    for cell in pivot.cells:
        if not cell.row:
            continue
        value: Any = cell.number
        if value is None and cell.text is not None:
            text = cell.text.strip()
            try:
                value = float(text)
            except ValueError:
                value = text
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        if len(cell.row) == 1:
            out[str(cell.row[0])] = value
        else:
            parent = out.setdefault(str(cell.row[0]), {})
            if isinstance(parent, dict):
                parent[" / ".join(str(part) for part in cell.row[1:])] = value
    return out


def parse_spss_warnings(pivots: Sequence[OxmlPivot]) -> list[str]:
    """Warnings pivot 的原文列表（去重、跳过占位）。"""
    pivot = _find_pivot(pivots, "Warnings")
    if pivot is None:
        return []
    out: list[str] = []
    for cell in pivot.cells:
        text = str(cell.text or "").strip()
        if not text or text in out or text in ("<无>", "None", "无"):
            continue
        out.append(text)
    return out


__all__ = [
    "PLUGIN_ID",
    "ENV_EXE",
    "ENV_EXE_COMPAT",
    "DEFAULT_CANDIDATES",
    "DEFAULT_TIMEOUT",
    "EXPECTED_PIVOT_SUBTYPE",
    "SpssError",
    "SpssUnavailable",
    "detect_spss",
    "resolve_spss_exe",
    "normalize_log_base",
    "log_base_number",
    "build_probit_syntax",
    "engine_lock",
    "run_probit_job",
    "read_oxml",
    "parse_confidence_limits",
    "parse_goodness_of_fit",
    "parse_coefficients",
    "parse_convergence",
    "parse_case_processing",
    "parse_spss_warnings",
]
