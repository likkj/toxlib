"""子进程工具（agent-panel，1.6.0）：无 shell 启动、可取消/超时、进程树清理。

- 所有 argv 校验：非空字符串、无 NUL/CR/LF（防 Windows .cmd 多行/参数注入）；
- Windows ``CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW``；POSIX ``start_new_session``；
- 取消 / 超时：先关 stdin，再 ``taskkill /PID <pid> /T /F``（Windows）或
  ``killpg SIGTERM → SIGKILL``（POSIX）；
- 输出按行读入线程，尾部保留脱敏后的最后若干行，日志行实时回调（回调方负责脱敏）。
"""

from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from collections import deque
from typing import Any, Callable, Optional

from redact import redact_text

_CRLF_RE = None  # 显式字符检查
_FORBIDDEN_ARG_CHARS = ("\x00", "\r", "\n")


class CommandError(Exception):
    """子进程启动/执行失败（可携带退出码）。"""

    def __init__(self, message: str, *, code: str = "E_INSTALL_FAILED", exit_code: Optional[int] = None) -> None:
        super().__init__(message)
        self.code = str(code)
        self.message = str(message)
        self.exit_code = exit_code


class CommandCancelled(CommandError):
    def __init__(self) -> None:
        super().__init__("命令已取消", code="E_CANCELLED")


class CommandTimeout(CommandError):
    def __init__(self, timeout: float) -> None:
        super().__init__(f"命令超时（{int(timeout)} 秒）", code="E_COMMAND_TIMEOUT")


def validate_argv(argv: Any) -> list[str]:
    if not isinstance(argv, (list, tuple)) or not argv:
        raise ValueError("命令 argv 必须是非空数组")
    out: list[str] = []
    for item in argv:
        if not isinstance(item, str) or not item:
            raise ValueError(f"命令参数必须是非空字符串：{item!r}")
        for char in _FORBIDDEN_ARG_CHARS:
            if char in item:
                raise ValueError("命令参数不能包含 NUL / 换行（防注入）")
        out.append(item)
    return out


def spawn_process(
    argv: list[str],
    *,
    env: Optional[dict[str, str]] = None,
    cwd: Optional[str] = None,
    stdin: Any = subprocess.PIPE,
    stdout: Any = subprocess.PIPE,
    stderr: Any = subprocess.PIPE,
) -> subprocess.Popen:
    args = validate_argv(argv)
    kwargs: dict[str, Any] = {
        "stdin": stdin,
        "stdout": stdout,
        "stderr": stderr,
        "shell": False,
    }
    if env is not None:
        kwargs["env"] = {str(k): str(v) for k, v in env.items()}
    if cwd:
        kwargs["cwd"] = str(cwd)
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(
            subprocess, "CREATE_NO_WINDOW", 0
        )
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen(args, **kwargs)


def kill_process_tree(proc: subprocess.Popen, *, grace: float = 2.0) -> None:
    """终止进程及其子树；幂等、不抛异常。"""
    try:
        if proc.stdin is not None and not proc.stdin.closed:
            try:
                proc.stdin.close()
            except OSError:
                pass
    except Exception:  # noqa: BLE001
        pass
    if proc.poll() is not None:
        return
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                shell=False,
            )
        except Exception:  # noqa: BLE001
            pass
        try:
            proc.kill()
        except Exception:  # noqa: BLE001
            pass
    else:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except Exception:  # noqa: BLE001
            try:
                proc.terminate()
            except Exception:  # noqa: BLE001
                pass
        deadline = time.monotonic() + max(0.0, grace)
        while time.monotonic() < deadline and proc.poll() is None:
            time.sleep(0.05)
        if proc.poll() is None:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except Exception:  # noqa: BLE001
                try:
                    proc.kill()
                except Exception:  # noqa: BLE001
                    pass
    try:
        proc.wait(timeout=3)
    except Exception:  # noqa: BLE001
        pass


def merged_env(extra: Optional[dict[str, str]] = None, *, base: Optional[dict[str, str]] = None) -> dict[str, str]:
    env = {str(k): str(v) for k, v in (os.environ if base is None else base).items()}
    for key, value in (extra or {}).items():
        if isinstance(key, str) and isinstance(value, str):
            env[key] = value
    return env


def prepend_path(env: dict[str, str], directory: str) -> dict[str, str]:
    """把 directory 前置进 PATH（大小写不敏感地在 Windows 上复用现有键）。"""
    out = dict(env)
    key = "PATH" if "PATH" in out or os.name == "nt" else "Path"
    existing = out.get(key) or out.get("Path") or out.get("PATH") or ""
    out[key] = str(directory) + (os.pathsep + existing if existing else "")
    if os.name == "nt":
        out["PATH"] = out[key]
    return out


def run_command(
    argv: list[str],
    *,
    env: Optional[dict[str, str]] = None,
    cwd: Optional[str] = None,
    timeout: float = 120.0,
    cancel_event: Optional[threading.Event] = None,
    on_line: Optional[Callable[[str, str], None]] = None,
    secrets: Any = (),
    max_tail_lines: int = 40,
) -> dict[str, Any]:
    """运行命令并等待结束；取消/超时杀进程树；返回脱敏后的退出码与尾部输出。"""
    args = validate_argv(argv)
    try:
        proc = spawn_process(
            args,
            env=env,
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except (OSError, ValueError) as exc:
        raise CommandError(f"无法启动命令：{exc}", code="E_INSTALL_FAILED") from None

    out_tail: "deque[str]" = deque(maxlen=max_tail_lines)
    err_tail: "deque[str]" = deque(maxlen=max_tail_lines)

    def _reader(stream: Any, label: str, tail: "deque[str]") -> None:
        try:
            for raw in iter(stream.readline, b""):
                text = raw.decode("utf-8", "replace").rstrip("\r\n")
                if not text:
                    continue
                tail.append(text)
                if on_line is not None:
                    try:
                        on_line(label, text)
                    except Exception:  # noqa: BLE001
                        pass
        except Exception:  # noqa: BLE001
            pass
        finally:
            try:
                stream.close()
            except Exception:  # noqa: BLE001
                pass

    threads = [
        threading.Thread(target=_reader, args=(proc.stdout, "stdout", out_tail), daemon=True),
        threading.Thread(target=_reader, args=(proc.stderr, "stderr", err_tail), daemon=True),
    ]
    for thread in threads:
        thread.start()

    started = time.monotonic()
    try:
        while proc.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                kill_process_tree(proc)
                raise CommandCancelled()
            if time.monotonic() - started > max(0.1, float(timeout)):
                kill_process_tree(proc)
                raise CommandTimeout(timeout)
            time.sleep(0.05)
        code = proc.returncode if proc.returncode is not None else 127
    finally:
        for thread in threads:
            thread.join(timeout=2.0)
        try:
            if proc.poll() is None:
                kill_process_tree(proc)
        except Exception:  # noqa: BLE001
            pass
    return {
        "exit_code": int(code),
        "stdout_tail": redact_text("\n".join(out_tail), secrets),
        "stderr_tail": redact_text("\n".join(err_tail), secrets),
    }


__all__ = [
    "CommandError",
    "CommandCancelled",
    "CommandTimeout",
    "validate_argv",
    "spawn_process",
    "kill_process_tree",
    "merged_env",
    "prepend_path",
    "run_command",
]
