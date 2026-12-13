"""外部进程调用的宿主实现（b-594 阶段 3）。

契约在 ``core.design.external_call``；本模块只负责**真正起进程**：超时、取消、
读输出尾部、检查产物。CLI（``adapters/cli/app.py``）与 GUI（``adapters/ui/server.py``）
共用这里的 ``run_external``，不得各写一套。

**能力边界（如实写明，实现也按此兑现）：**

- 超时：轮询等待，到点后杀**进程树**（Windows ``taskkill /F /T``，POSIX
  ``killpg(SIGKILL)``）。能可靠杀掉宿主直接/间接拉起的树。
- 取消：调用方置 ``CancelToken`` 或按 Ctrl+C，执行同样的树杀。与超时是**不同状态**。
- **不能可靠取消任意第三方进程**：① 若外部工具把子进程 detach 成独立进程 / 服务 /
  计划任务，或中间父进程已退出，``taskkill /T`` 按父子关系找不到它；② 若进程卡在
  内核 I/O 或受保护进程，``taskkill /F`` 也可能失败。这两种情况下
  ``ExternalCallResult.terminated`` 为 ``False``、``message`` 明确写「进程树可能残留」，
  不做「已取消」的假承诺。
- 取消是**强制终止**，不是优雅退出：外部工具可能留下半截产物，调用方不得把
  ``status=cancelled`` 的结果当成可用产物。
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import tempfile
import time
from pathlib import Path, PurePosixPath
from typing import IO, Optional

from core.design.external_call import (
    STATUS_ARTIFACT_MISSING,
    STATUS_CANCELLED,
    STATUS_EXIT_NONZERO,
    STATUS_OK,
    STATUS_SPAWN_FAILED,
    STATUS_TIMEOUT,
    CancelToken,
    ExternalArtifact,
    ExternalCallRequest,
    ExternalCallResult,
    validate_request,
)

#: 轮询间隔（秒）：太密空转，太疏取消/超时反应慢。
_POLL_SECONDS = 0.05

#: 杀进程树后等待退出的上限（秒）。
_KILL_TIMEOUT_SECONDS = 10.0

_IS_WINDOWS = os.name == "nt"


# --------------------------------------------------------------------------- #
# 工作目录
# --------------------------------------------------------------------------- #
def make_workspace(base: str | Path | None = None, *, prefix: str = "tox-external-") -> Path:
    """新建一次性工作目录并返回路径。

    落点：``base`` 显式给则用它；否则读环境变量 ``TOXLIB_EXTERNAL_HOME``；再否则
    系统临时目录。**不默认落项目内、也不硬编码任何数据根**（应用跨机运行）。
    使用方负责在合适时机调 :func:`cleanup_workspace`。
    """
    if base is not None:
        root = Path(base)
    else:
        root = Path(os.environ.get("TOXLIB_EXTERNAL_HOME") or tempfile.gettempdir())
    root.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=prefix, dir=str(root)))


def cleanup_workspace(path: str | Path) -> None:
    """删除工作目录（含其全部内容）；失败静默（临时目录清不掉不该让调用失败）。"""
    shutil.rmtree(path, ignore_errors=True)


# --------------------------------------------------------------------------- #
# 进程树终止
# --------------------------------------------------------------------------- #
def terminate_process_tree(proc: subprocess.Popen) -> bool:
    """杀掉 ``proc`` 及其子孙；返回**进程树是否确认终止**。

    只杀直接子进程不算成功：Windows 用 ``taskkill /T``、POSIX 用进程组。
    返回 ``False`` 时调用方必须把「可能残留」如实报出去。
    """
    if proc.poll() is not None:
        return True

    tree_ok = False
    if _IS_WINDOWS:
        try:
            completed = subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=_KILL_TIMEOUT_SECONDS,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            tree_ok = completed.returncode == 0
        except (OSError, subprocess.SubprocessError):
            tree_ok = False
    else:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            tree_ok = True
        except (ProcessLookupError, PermissionError, OSError):
            tree_ok = False

    # 兜底：树杀没成功时至少杀直接子进程，避免宿主等一个已无望的句柄。
    try:
        if proc.poll() is None:
            proc.kill()
    except OSError:
        pass
    try:
        proc.wait(timeout=_KILL_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        return False
    return tree_ok and proc.poll() is not None


# --------------------------------------------------------------------------- #
# 输出尾部
# --------------------------------------------------------------------------- #
def _read_tail(handle: IO[bytes], limit: int) -> tuple[str, bool, int]:
    """读文件**尾部** ``limit`` 字节。返回 (文本, 是否截断, 总字节数)。"""
    handle.flush()
    handle.seek(0, os.SEEK_END)
    size = handle.tell()
    if limit <= 0:
        return "", size > 0, size
    start = max(0, size - limit)
    handle.seek(start)
    data = handle.read()
    return data.decode("utf-8", "replace"), size > limit, size


# --------------------------------------------------------------------------- #
# 产物
# --------------------------------------------------------------------------- #
def _resolve_artifact(workdir: str | Path, rel: str) -> Optional[Path]:
    """把产物相对名解析到工作目录内；越界返回 ``None``（防符号链接逃逸）。"""
    root = Path(workdir).resolve()
    full = (root / Path(*PurePosixPath(rel).parts)).resolve()
    try:
        full.relative_to(root)
    except ValueError:
        return None
    return full


# --------------------------------------------------------------------------- #
# 主入口
# --------------------------------------------------------------------------- #
def run_external(
    request: ExternalCallRequest,
    *,
    cancel: CancelToken | None = None,
) -> ExternalCallResult:
    """在 ``request.workdir`` 里跑一条外部命令，返回终态。

    **不抛业务异常**：超时 / 取消 / 非 0 退出 / 产物缺失都是返回里的 ``status``。
    只可能抛 ``ExternalRequestInvalid``（请求本身不合法，起进程之前）。
    """
    validate_request(request)
    workdir = str(Path(request.workdir))
    started = time.monotonic()

    stdout_handle = tempfile.TemporaryFile(mode="w+b")
    stderr_handle = tempfile.TemporaryFile(mode="w+b")
    try:
        env = {**os.environ, **request.env} if request.env else None
        spawn_kwargs: dict[str, object] = {}
        if _IS_WINDOWS:
            spawn_kwargs["creationflags"] = getattr(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200
            )
        else:
            # 独立进程组，取消时用 killpg 收整棵树。
            spawn_kwargs["start_new_session"] = True

        try:
            proc = subprocess.Popen(
                list(request.argv),
                cwd=workdir,
                stdin=subprocess.PIPE if request.stdin is not None else subprocess.DEVNULL,
                stdout=stdout_handle,
                stderr=stderr_handle,
                env=env,
                **spawn_kwargs,
            )
        except OSError as exc:
            stdout, stdout_cut, _ = _read_tail(stdout_handle, request.output_limit)
            stderr, stderr_cut, _ = _read_tail(stderr_handle, request.output_limit)
            return ExternalCallResult(
                status=STATUS_SPAWN_FAILED,
                workdir=workdir,
                stdout=stdout,
                stderr=stderr,
                stdout_truncated=stdout_cut,
                stderr_truncated=stderr_cut,
                duration_seconds=time.monotonic() - started,
                message=f"进程没能启动：{exc}",
            )

        if request.stdin is not None and proc.stdin is not None:
            try:
                proc.stdin.write(request.stdin.encode("utf-8"))
                proc.stdin.close()
            except (BrokenPipeError, OSError, ValueError):
                pass

        timed_out = False
        cancel_requested = False
        tree_terminated = True
        deadline = (
            started + request.timeout if request.timeout is not None else None
        )

        while True:
            if proc.poll() is not None:
                break
            if cancel is not None and cancel.cancelled:
                cancel_requested = True
                tree_terminated = terminate_process_tree(proc)
                break
            if deadline is not None and time.monotonic() >= deadline:
                timed_out = True
                tree_terminated = terminate_process_tree(proc)
                break
            try:
                time.sleep(_POLL_SECONDS)
            except KeyboardInterrupt:
                # 宿主终端 Ctrl+C：当作取消，先把子进程树收掉再返回。
                cancel_requested = True
                tree_terminated = terminate_process_tree(proc)
                break

        # 树杀失败时进程可能还活着；这里不能无超时等待，否则超时/取消又变成了挂死。
        try:
            exit_code = proc.wait(timeout=_KILL_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            exit_code = proc.poll()
        duration = time.monotonic() - started

        stdout, stdout_cut, _ = _read_tail(stdout_handle, request.output_limit)
        stderr, stderr_cut, _ = _read_tail(stderr_handle, request.output_limit)

        artifacts: list[ExternalArtifact] = []
        missing: list[str] = []
        if exit_code == 0 and not timed_out and not cancel_requested:
            for rel in request.expect:
                resolved = _resolve_artifact(workdir, rel)
                if resolved is not None and resolved.is_file():
                    artifacts.append(
                        ExternalArtifact(
                            name=rel, path=str(resolved), size=resolved.stat().st_size
                        )
                    )
                else:
                    missing.append(rel)

        status, message = _status_and_message(
            exit_code=exit_code,
            timed_out=timed_out,
            cancel_requested=cancel_requested,
            tree_terminated=tree_terminated,
            missing=missing,
        )
        return ExternalCallResult(
            status=status,
            workdir=workdir,
            exit_code=exit_code,
            stdout=stdout,
            stderr=stderr,
            stdout_truncated=stdout_cut,
            stderr_truncated=stderr_cut,
            artifacts=artifacts,
            missing=missing,
            duration_seconds=duration,
            terminated=tree_terminated if (timed_out or cancel_requested) else True,
            message=message,
        )
    finally:
        stdout_handle.close()
        stderr_handle.close()


def _status_and_message(
    *,
    exit_code: int,
    timed_out: bool,
    cancel_requested: bool,
    tree_terminated: bool,
    missing: list[str],
) -> tuple[str, str]:
    if timed_out:
        note = "" if tree_terminated else "；进程树可能未完全终止（见 terminated=false）"
        return STATUS_TIMEOUT, f"外部调用超时，已请求终止进程树{note}"
    if cancel_requested:
        note = "" if tree_terminated else "；进程树可能残留（见 terminated=false）"
        return STATUS_CANCELLED, f"外部调用已取消{note}"
    if exit_code != 0:
        return STATUS_EXIT_NONZERO, f"外部调用退出码 {exit_code}"
    if missing:
        return STATUS_ARTIFACT_MISSING, (
            "外部调用退出码 0，但缺少产物：" + "、".join(missing)
        )
    return STATUS_OK, "外部调用完成"


__all__ = [
    "make_workspace",
    "cleanup_workspace",
    "terminate_process_tree",
    "run_external",
]
