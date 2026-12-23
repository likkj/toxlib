"""Codex app-server NDJSON 客户端（agent-panel，1.6.0）。

- 启动：``codex app-server --listen stdio://``（Windows 支持 `.cmd` shim 回溯 Node 入口或
  原生 vendor 二进制；不经 shell 拼接任何用户内容）；
- 逐行 NDJSON（带/不带 ``jsonrpc:2.0`` 都接受；本项目发送省略 jsonrpc）；请求
  ``{id, method, params}``、通知 ``{method, params?}``、响应 ``{id, result|error}``；
- 握手：``initialize``（clientInfo + capabilities.experimentalApi）→ 解析 ``userAgent``
  版本（门控：>=0.124 允许 ``acceptForSession`` 严格授权；>=0.136 持久化 idle review grants）
  → 通知 ``initialized`` → ``model/list``（动态 efforts，含 ultra/persistent）；
- 用户消息：懒创建 ``thread/start``（cwd / model / approvalPolicy / approvalsReviewer / sandbox），再
  ``turn/start`` 或 ``turn/steer``（turn/start 带 model / effort / summary / personality /
  approvalPolicy / approvalsReviewer）；中断 ``turn/interrupt``；
- 权限模式：``auto-review`` → ``approvalsReviewer="auto_review"`` + ``approvalPolicy="on-request"``；
  ``normal`` → ``approvalsReviewer="user"`` + ``approvalPolicy="on-request"``；``yolo`` → ``"never"`` +
  ``danger-full-access``；``safeMode`` 默认 ``workspace-write``；
- ``reasoningSummary`` 只发在 ``turn/start.summary``（``thread/start`` 无该字段）；
  ``responseVerbosity`` 无 turn/start 字段，按 claudian 用启动参数 ``-c model_verbosity="…"``；
- 6 类服务端请求（commandExecution / fileChange / permissions / tool/requestUserInput /
  mcpServer/elicitation / item/tool/call）→ ``approval_request`` / ``question_request``，
  ``reply()`` 回对应 ``{decision|answers|action|contentItems...}``；未知通知容忍。
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from typing import Any, Callable, Optional

import attachments as attachment_payloads
import proc_util
from client_base import ClientError, EventSink, bound_context_payload, error_event, normalize_payload_decision

MAX_LINE_BYTES = 8 * 1024 * 1024
INIT_TIMEOUT_SECONDS = 30.0
RPC_TIMEOUT_SECONDS = 30.0
GRACEFUL_EXIT_SECONDS = 3.0
#: b-1269：thread/fork、thread/compact/start、thread/tokenUsage/updated 在 0.179 协议确认存在；
#: 低于此版本不声明 context/compact/fork 能力（不假装支持）。
CODEX_P2_MIN_VERSION = (0, 179, 0)

APP_SERVER_ARGS = ["app-server", "--listen", "stdio://"]
CLIENT_INFO = {"name": "toxlib-agent-panel", "version": "1.0.0"}

_VERSION_RE = re.compile(r"/(\d+)\.(\d+)\.(\d+)")
_REASONING_SUMMARIES = frozenset({"auto", "concise", "detailed", "none"})
_PERSONALITIES = frozenset({"none", "friendly", "pragmatic"})
_VERBOSITIES = frozenset({"low", "medium", "high"})


def build_verbosity_args(response_verbosity: Any) -> list[str]:
    """responseVerbosity 没有 turn/start 字段：按 claudian 用 app-server 启动参数传给 Codex。"""
    value = str(response_verbosity or "").strip().lower()
    if value in _VERBOSITIES:
        return ["-c", f'model_verbosity="{value}"']
    return []


def parse_user_agent_version(user_agent: Any) -> tuple[int, int, int]:
    text = str(user_agent or "")
    match = _VERSION_RE.search(text) or re.search(r"(\d+)\.(\d+)\.(\d+)", text)
    if not match:
        return (0, 0, 0)
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def version_gates(version: tuple[int, int, int]) -> dict[str, bool]:
    return {
        "strict_review_grants": version >= (0, 124, 0),
        "idle_review_grants_persist": version >= (0, 136, 0),
    }


def codex_capabilities(version: tuple[int, int, int]) -> dict[str, bool]:
    """b-1269 能力声明：版本自报 >= 0.179 才声明 context/compact/fork。"""
    supported = tuple(version or (0, 0, 0)) >= CODEX_P2_MIN_VERSION
    return {"context": supported, "compact": supported, "fork": supported}


def _as_int(value: Any) -> Optional[int]:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def codex_used_tokens(token_usage: Any) -> Optional[int]:
    """usedTokens 口径（未在真实登录 CLI 实测，回答中标注 exact=False/notes）：
    取 ``last.totalTokens``；缺失时回退 last 各分项之和。
    """
    if not isinstance(token_usage, dict):
        return None
    last = token_usage.get("last") if isinstance(token_usage.get("last"), dict) else {}
    total = _as_int(last.get("totalTokens"))
    if total is not None:
        return total
    parts = [
        _as_int(last.get(key))
        for key in ("inputTokens", "cachedInputTokens", "cacheWriteInputTokens", "outputTokens")
    ]
    if any(part is not None for part in parts):
        return sum(part for part in parts if part is not None)
    return None


def normalize_codex_context(
    token_usage: Any,
    *,
    detail: str = "summary",
    session_id: str = "",
    model: str = "",
) -> dict[str, Any]:
    """把 thread/tokenUsage/updated 的 tokenUsage 归一化为统一 context 结构。

    Codex 无按类上下文拆分 / Memory files / Custom agents 明细：只给汇总 + 窗口上限，
    并在 notes 中如实说明 usedTokens 口径未实测。
    """
    detail_s = "full" if detail == "full" else "summary"
    token = token_usage if isinstance(token_usage, dict) else {}
    last = token.get("last") if isinstance(token.get("last"), dict) else {}
    total = token.get("total") if isinstance(token.get("total"), dict) else {}
    used = codex_used_tokens(token) if token else None
    max_tokens = _as_int(token.get("modelContextWindow")) if token else None
    if max_tokens is not None and max_tokens <= 0:
        max_tokens = None
    available = used is not None and max_tokens is not None
    percentage: Optional[float] = None
    categories: list[dict[str, Any]] = []
    if used is not None:
        if max_tokens is not None:
            percentage = round(float(used) / float(max_tokens) * 100.0, 1)
            categories.append(
                {
                    "name": "Used context",
                    "tokens": used,
                    "percent": percentage,
                    "kind": "used",
                    "approx": True,
                }
            )
            free = max(0, max_tokens - used)
            categories.append(
                {
                    "name": "Free space",
                    "tokens": free,
                    "percent": round(float(free) / float(max_tokens) * 100.0, 1),
                    "kind": "free",
                    "approx": True,
                }
            )
        else:
            categories.append(
                {"name": "Used context", "tokens": used, "kind": "used", "approx": True}
            )
    notes = [
        "Codex 仅提供汇总 token 用量（last/total/modelContextWindow），无按类上下文拆分 / Memory files / Custom agents 明细",
        "usedTokens 取 last.totalTokens（口径未在真实登录 CLI 实测），分类为近似值",
    ]
    if not token:
        notes.insert(0, "尚未收到 Codex thread/tokenUsage/updated 用量通知，上下文用量不可用")
    elif not available:
        notes.insert(0, "缺少 last token 用量或 modelContextWindow，上下文用量不可用")
    result: dict[str, Any] = {
        "provider": "codex",
        "sessionId": session_id or "",
        "detail": detail_s,
        "available": available,
        "source": "codex_token_usage",
        "exact": False,
        "model": model or "",
        "usedTokens": used,
        "maxTokens": max_tokens,
        "percentage": percentage,
        "categories": categories,
        "memoryFiles": [],
        "agents": [],
        "notes": notes,
    }
    if token:
        result["usage"] = {"last": dict(last), "total": dict(total)}
    return bound_context_payload(result)


def _find_wrapped_js(cli_path: str) -> Optional[str]:
    """从 Windows ``<prefix>/codex.cmd`` 回溯 ``node_modules/@openai/codex/bin/codex.js``。"""
    try:
        base = os.path.dirname(cli_path)
    except Exception:  # noqa: BLE001
        return None
    candidates = [
        os.path.join(base, "node_modules", "@openai", "codex", "bin", "codex.js"),
        os.path.join(base, "lib", "node_modules", "@openai", "codex", "bin", "codex.js"),
    ]
    for candidate in candidates:
        if os.path.isfile(candidate):
            return candidate
    return None


def build_launch_argv(
    cli_path: str,
    *,
    node_path: str = "",
    platform: Optional[str] = None,
) -> list[str]:
    """按入口形态构造 ``app-server --listen stdio://`` 启动 argv（无 shell 注入）。"""
    platform = platform or ("win32" if os.name == "nt" else "darwin")
    path = str(cli_path or "")
    lowered = path.lower()
    if lowered.endswith(".js"):
        return [str(node_path or "node"), path] + APP_SERVER_ARGS
    if platform == "win32" and (lowered.endswith(".cmd") or lowered.endswith(".bat")):
        js = _find_wrapped_js(path)
        if js and node_path:
            return [str(node_path), js] + APP_SERVER_ARGS
        if any(bad in path for bad in ('"', "%", "&", "|", "<", ">", "^", "\x00", "\r", "\n")):
            raise ValueError("cmd shim 路径含不安全字符，拒绝经 cmd.exe 启动")
        comspec = os.environ.get("ComSpec") or "cmd.exe"
        quoted = f'"{path}" app-server --listen stdio://'
        return [comspec, "/d", "/s", "/c", quoted]
    return [path] + APP_SERVER_ARGS


def build_env(env_extra: Optional[dict[str, str]] = None) -> dict[str, str]:
    return proc_util.merged_env(env_extra)


class CodexClient:
    provider = "codex"

    def __init__(
        self,
        *,
        cli_path: str,
        cwd: str,
        node_path: str = "",
        model: str = "",
        effort: str = "",
        permission_mode: str = "yolo",
        safe_mode: str = "workspace-write",
        enable_ultra_effort: bool = False,
        response_style: str = "",
        response_verbosity: str = "",
        reasoning_summary: str = "",
        system_prompt: str = "",
        env_extra: Optional[dict[str, str]] = None,
        fork_thread_id: str = "",
        on_event: Optional[Callable[[dict[str, Any]], None]] = None,
        secrets: Any = (),
        platform: Optional[str] = None,
        spawn_fn: Optional[Callable[..., Any]] = None,
        argv_override: Optional[list[str]] = None,
    ) -> None:
        self.cli_path = str(cli_path)
        self.cwd = str(cwd)
        self.node_path = str(node_path or "")
        self.model = str(model or "")
        self.effort = str(effort or "")
        self.permission_mode = str(permission_mode or "yolo")
        self.safe_mode = str(safe_mode or "workspace-write")
        self.enable_ultra_effort = bool(enable_ultra_effort)
        self.response_style = str(response_style or "")
        self.response_verbosity = str(response_verbosity or "")
        self.reasoning_summary = str(reasoning_summary or "")
        self.system_prompt = str(system_prompt or "")
        self.env_extra = dict(env_extra or {})
        self.fork_thread_id = str(fork_thread_id or "")
        self.sink = EventSink(on_event, secrets=secrets)
        self.secrets = tuple(secrets or ())
        self.platform = platform or ("win32" if os.name == "nt" else "darwin")
        self._spawn_fn = spawn_fn or proc_util.spawn_process
        self._argv_override = list(argv_override) if argv_override else None

        self._proc: Any = None
        self._stdout_thread: Optional[threading.Thread] = None
        self._stderr_thread: Optional[threading.Thread] = None
        self._lock = threading.RLock()
        self._write_lock = threading.Lock()
        self._rpc_seq = 0
        self._pending_rpc: dict[int, dict[str, Any]] = {}
        self._interaction_seq = 0
        self._pending_interactions: dict[str, dict[str, Any]] = {}
        self._stderr_lines: list[str] = []
        self._stopping = False
        self._closed = False
        self.status = "idle"

        self.thread_id = ""
        self.current_turn_id = ""
        self.native_session_id = ""
        self.user_agent = ""
        self.codex_version = (0, 0, 0)
        self.gates = version_gates((0, 0, 0))
        self.capabilities: dict[str, bool] = codex_capabilities((0, 0, 0))
        self.commands: list[dict[str, Any]] = []
        self.models: list[dict[str, Any]] = []
        self.last_token_usage: Optional[dict[str, Any]] = None
        self._compact_notified_turns: set[str] = set()

    # ------------------------------------------------------------------ #
    # 启动 / 握手
    # ------------------------------------------------------------------ #
    def start(self, timeout: float = INIT_TIMEOUT_SECONDS) -> dict[str, Any]:
        try:
            if self._argv_override is not None:
                argv = list(self._argv_override)
            else:
                argv = build_launch_argv(self.cli_path, node_path=self.node_path, platform=self.platform)
            argv = argv + build_verbosity_args(self.response_verbosity)
            proc = self._spawn_fn(argv, env=build_env(self.env_extra), cwd=self.cwd or None)
        except (OSError, ValueError) as exc:
            raise ClientError(
                "E_CLIENT_START_FAILED", self.sink.redact(f"无法启动 Codex app-server：{exc}")
            ) from None
        self._proc = proc
        self.status = "starting"
        self._stdout_thread = threading.Thread(
            target=self._read_stdout, args=(proc,), daemon=True, name="agent-panel-codex-out"
        )
        self._stderr_thread = threading.Thread(
            target=self._read_stderr, args=(proc,), daemon=True, name="agent-panel-codex-err"
        )
        self._stdout_thread.start()
        self._stderr_thread.start()
        self.sink.emit({"type": "session_state", "state": "starting", "provider": "codex"})

        try:
            result = self._request(
                "initialize",
                {"clientInfo": CLIENT_INFO, "capabilities": {"experimentalApi": True}},
                timeout=timeout,
            )
        except ClientError as exc:
            self.stop()
            tail = self.sink.redact("\n".join(self._stderr_lines[-5:]), limit=300)
            raise ClientError(
                exc.code,
                exc.message + (f"（stderr: {tail}）" if tail else ""),
                details=exc.details,
            ) from None
        result = result if isinstance(result, dict) else {}
        self.user_agent = str(result.get("userAgent") or "")
        self.codex_version = parse_user_agent_version(self.user_agent)
        self.gates = version_gates(self.codex_version)
        self.capabilities = codex_capabilities(self.codex_version)
        self._notify("initialized")
        try:
            models_result = self._request("model/list", {}, timeout=RPC_TIMEOUT_SECONDS)
        except ClientError as exc:
            # 模型目录失败不阻断握手，报告空列表 + warning
            models_result = {"data": []}
            self.sink.emit(error_event("E_CODEX_MODELS_FAILED", exc.message, secrets=self.secrets))
        self.models = normalize_model_list(models_result)
        if self.fork_thread_id:
            if not self.capabilities.get("fork"):
                self.stop()
                raise ClientError(
                    "E_UNSUPPORTED",
                    f"Codex {'.'.join(str(p) for p in self.codex_version)} 不支持 thread/fork（需 ≥0.179）",
                )
            try:
                self._fork_thread(self.fork_thread_id)
            except ClientError:
                self.stop()
                raise
        self.status = "ready"
        self.sink.emit(
            {
                "type": "session_state",
                "state": "ready",
                "provider": "codex",
                "sessionId": self.native_session_id or None,
                "threadId": self.thread_id or None,
                "model": self.model or (self.models[0]["id"] if self.models else ""),
                "models": self.models,
                "version": ".".join(str(part) for part in self.codex_version),
                "userAgent": self.user_agent,
                "permissionMode": self.permission_mode,
                "safeMode": self.safe_mode,
                "gates": dict(self.gates),
                "commands": list(self.commands),
                "capabilities": dict(self.capabilities),
            }
        )
        return {"models": self.models, "version": self.codex_version, "gates": self.gates}

    # ------------------------------------------------------------------ #
    # 发送
    # ------------------------------------------------------------------ #
    def _send(self, frame: dict[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None:
            raise ClientError("E_CLIENT_NOT_RUNNING", "Codex app-server 未运行")
        payload = (json.dumps(frame, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        try:
            with self._write_lock:
                proc.stdin.write(payload)
                proc.stdin.flush()
        except (OSError, ValueError) as exc:
            raise ClientError("E_CLIENT_NOT_RUNNING", self.sink.redact(f"写入 Codex stdin 失败：{exc}")) from None

    def _notify(self, method: str, params: Optional[dict[str, Any]] = None) -> None:
        frame: dict[str, Any] = {"method": method}
        if params is not None:
            frame["params"] = params
        self._send(frame)

    def _next_rpc_id(self) -> int:
        with self._lock:
            self._rpc_seq += 1
            return self._rpc_seq

    def _request(self, method: str, params: Optional[dict[str, Any]] = None, *, timeout: float = RPC_TIMEOUT_SECONDS) -> Any:
        request_id = self._next_rpc_id()
        waiter: dict[str, Any] = {"event": threading.Event(), "result": None, "error": None}
        with self._lock:
            self._pending_rpc[request_id] = waiter
        try:
            self._send({"id": request_id, "method": method, "params": params if params is not None else {}})
        except ClientError:
            with self._lock:
                self._pending_rpc.pop(request_id, None)
            raise
        if not waiter["event"].wait(timeout):
            with self._lock:
                self._pending_rpc.pop(request_id, None)
            raise ClientError("E_CODEX_RPC_TIMEOUT", f"Codex {method} 请求超时（{int(timeout)}s）")
        if waiter["error"] is not None:
            error = waiter["error"] if isinstance(waiter["error"], dict) else {}
            code = int(error.get("code") or 0)
            message = self.sink.redact(str(error.get("message") or "Codex RPC error"), limit=300)
            if code == -32601:
                raise ClientError("E_UNSUPPORTED", f"Codex 不支持方法 {method}：{message}", details={"method": method})
            raise ClientError(
                "E_CODEX_RPC_ERROR",
                f"Codex {method} 失败：{message}",
                details={"method": method, "code": code},
            )
        return waiter["result"]

    def _send_response(self, request_id: Any, result: dict[str, Any]) -> None:
        self._send({"id": request_id, "result": result})

    def _send_error(self, request_id: Any, code: int, message: str) -> None:
        self._send({"id": request_id, "error": {"code": int(code), "message": str(message)}})

    # ------------------------------------------------------------------ #
    # 读线程
    # ------------------------------------------------------------------ #
    def _read_stdout(self, proc: Any) -> None:
        stream = proc.stdout
        buffer = b""
        try:
            while True:
                chunk = stream.read1(4096) if hasattr(stream, "read1") else os.read(stream.fileno(), 4096)
                if not chunk:
                    break
                buffer += chunk
                while b"\n" in buffer:
                    line, _, buffer = buffer.partition(b"\n")
                    if len(line) > MAX_LINE_BYTES:
                        self.sink.emit(error_event("E_CODEX_PROTOCOL", "Codex 单行输出超过上限", secrets=self.secrets))
                        buffer = b""
                        continue
                    text = line.decode("utf-8", "replace").strip()
                    if not text:
                        continue
                    try:
                        frame = json.loads(text)
                    except ValueError:
                        self.sink.emit(
                            error_event(
                                "E_CODEX_PROTOCOL",
                                f"Codex 输出不是合法 JSON：{self.sink.redact(text, limit=120)}",
                                secrets=self.secrets,
                            )
                        )
                        continue
                    if isinstance(frame, dict):
                        try:
                            self._handle_frame(frame)
                        except Exception as exc:  # noqa: BLE001
                            self.sink.emit(
                                error_event("E_CODEX_PROTOCOL", f"处理 Codex 帧失败：{exc}", secrets=self.secrets)
                            )
            rc = proc.wait()
            if not self._stopping and not self._closed:
                tail = self.sink.redact("\n".join(self._stderr_lines[-5:]), limit=300)
                self.status = "error"
                self.sink.emit(
                    error_event(
                        "E_CODEX_EXITED",
                        f"Codex app-server 已退出（exit {rc}）" + (f"：{tail}" if tail else ""),
                        secrets=self.secrets,
                    )
                )
                self.sink.emit(
                    {"type": "session_state", "state": "error", "provider": "codex", "sessionId": self.native_session_id or None}
                )
        except Exception as exc:  # noqa: BLE001
            if not self._stopping and not self._closed:
                self.sink.emit(error_event("E_CODEX_PROTOCOL", f"读取 Codex 输出失败：{exc}", secrets=self.secrets))
        finally:
            try:
                stream.close()
            except Exception:  # noqa: BLE001
                pass

    def _read_stderr(self, proc: Any) -> None:
        stream = proc.stderr
        try:
            for raw in iter(stream.readline, b""):
                line = raw.decode("utf-8", "replace").rstrip("\r\n")
                if not line:
                    continue
                self._stderr_lines.append(line)
                if len(self._stderr_lines) > 80:
                    del self._stderr_lines[: len(self._stderr_lines) - 80]
        except Exception:  # noqa: BLE001
            pass
        finally:
            try:
                stream.close()
            except Exception:  # noqa: BLE001
                pass

    # ------------------------------------------------------------------ #
    # 帧分派
    # ------------------------------------------------------------------ #
    def _handle_frame(self, frame: dict[str, Any]) -> None:
        has_id = "id" in frame and frame.get("id") is not None
        method = frame.get("method")
        if has_id and isinstance(method, str):
            self._handle_server_request(frame["id"], method, frame.get("params") if isinstance(frame.get("params"), dict) else {})
            return
        if has_id and ("result" in frame or "error" in frame):
            with self._lock:
                waiter = self._pending_rpc.pop(frame["id"], None)
            if waiter is not None:
                if "error" in frame and frame.get("error") is not None:
                    waiter["error"] = frame.get("error")
                else:
                    waiter["result"] = frame.get("result")
                waiter["event"].set()
            return
        if isinstance(method, str):
            self._handle_notification(method, frame.get("params") if isinstance(frame.get("params"), dict) else {})

    # ------------------------------------------------------------------ #
    # 服务端请求 → 交互
    # ------------------------------------------------------------------ #
    def _decision_options(self) -> list[str]:
        options = ["accept", "decline", "cancel"]
        if self.gates.get("strict_review_grants"):
            options.insert(1, "acceptForSession")
        return options

    def _new_interaction(self, entry: dict[str, Any]) -> str:
        with self._lock:
            self._interaction_seq += 1
            interaction_id = f"codex-int-{self._interaction_seq}"
            entry["interactionId"] = interaction_id
            self._pending_interactions[interaction_id] = entry
            return interaction_id

    def _handle_server_request(self, request_id: Any, method: str, params: dict[str, Any]) -> None:
        if method == "item/commandExecution/requestApproval":
            entry = {
                "requestId": request_id,
                "method": method,
                "kind": "approval",
                "permissions": None,
            }
            interaction_id = self._new_interaction(entry)
            self.sink.emit(
                {
                    "type": "approval_request",
                    "provider": "codex",
                    "interactionId": interaction_id,
                    "kind": "command_execution",
                    "toolName": "command_execution",
                    "name": "command_execution",
                    "input": {
                        "command": params.get("command"),
                        "cwd": params.get("cwd"),
                        "reason": params.get("reason"),
                        "commandActions": params.get("commandActions"),
                        "additionalPermissions": params.get("additionalPermissions"),
                        "proposedExecpolicyAmendment": params.get("proposedExecpolicyAmendment"),
                        "proposedNetworkPolicyAmendments": params.get("proposedNetworkPolicyAmendments"),
                    },
                    "description": str(params.get("reason") or params.get("command") or ""),
                    "decisionReason": str(params.get("reason") or ""),
                    "decisionOptions": self._decision_options(),
                    "itemId": params.get("itemId"),
                    "threadId": params.get("threadId"),
                    "turnId": params.get("turnId"),
                }
            )
        elif method == "item/fileChange/requestApproval":
            entry = {"requestId": request_id, "method": method, "kind": "approval", "permissions": None}
            interaction_id = self._new_interaction(entry)
            self.sink.emit(
                {
                    "type": "approval_request",
                    "provider": "codex",
                    "interactionId": interaction_id,
                    "kind": "file_change",
                    "toolName": "file_change",
                    "name": "file_change",
                    "input": {"reason": params.get("reason"), "grantRoot": params.get("grantRoot")},
                    "description": str(params.get("reason") or "文件修改审批"),
                    "decisionOptions": self._decision_options(),
                    "itemId": params.get("itemId"),
                    "threadId": params.get("threadId"),
                    "turnId": params.get("turnId"),
                }
            )
        elif method == "item/permissions/requestApproval":
            permissions = params.get("permissions") if isinstance(params.get("permissions"), dict) else {}
            entry = {
                "requestId": request_id,
                "method": method,
                "kind": "approval",
                "permissions": dict(permissions),
            }
            interaction_id = self._new_interaction(entry)
            self.sink.emit(
                {
                    "type": "approval_request",
                    "provider": "codex",
                    "interactionId": interaction_id,
                    "kind": "permissions",
                    "toolName": "permissions",
                    "name": "permissions",
                    "input": dict(permissions),
                    "description": str(params.get("reason") or "权限审批"),
                    "decisionOptions": self._decision_options(),
                    "itemId": params.get("itemId"),
                    "threadId": params.get("threadId"),
                    "turnId": params.get("turnId"),
                }
            )
        elif method == "item/tool/requestUserInput":
            questions = params.get("questions") if isinstance(params.get("questions"), list) else []
            entry = {"requestId": request_id, "method": method, "kind": "question"}
            interaction_id = self._new_interaction(entry)
            self.sink.emit(
                {
                    "type": "question_request",
                    "provider": "codex",
                    "interactionId": interaction_id,
                    "kind": "question",
                    "toolName": "request_user_input",
                    "questions": questions,
                    "input": {"questions": questions},
                    "itemId": params.get("itemId"),
                    "threadId": params.get("threadId"),
                    "turnId": params.get("turnId"),
                }
            )
        elif method == "mcpServer/elicitation/request":
            entry = {"requestId": request_id, "method": method, "kind": "question"}
            interaction_id = self._new_interaction(entry)
            questions = [
                {
                    "id": "mcp-elicitation-confirmation",
                    "question": str(params.get("message") or "MCP 服务器请求确认"),
                    "options": [],
                }
            ]
            self.sink.emit(
                {
                    "type": "question_request",
                    "provider": "codex",
                    "interactionId": interaction_id,
                    "kind": "mcp_elicitation",
                    "toolName": "mcp_elicitation",
                    "questions": questions,
                    "input": params,
                    "message": params.get("message"),
                    "itemId": params.get("itemId"),
                    "threadId": params.get("threadId"),
                    "turnId": params.get("turnId"),
                }
            )
        elif method == "item/tool/call":
            entry = {"requestId": request_id, "method": method, "kind": "tool_call"}
            interaction_id = self._new_interaction(entry)
            self.sink.emit(
                {
                    "type": "approval_request",
                    "provider": "codex",
                    "interactionId": interaction_id,
                    "kind": "tool_call",
                    "toolName": str(params.get("tool") or "dynamic_tool"),
                    "name": str(params.get("tool") or "dynamic_tool"),
                    "input": params.get("arguments") if isinstance(params.get("arguments"), dict) else {},
                    "description": str(params.get("namespace") or "dynamic_tool"),
                    "decisionOptions": self._decision_options(),
                    "itemId": params.get("itemId"),
                    "threadId": params.get("threadId"),
                    "turnId": params.get("turnId"),
                }
            )
        else:
            self._send_error(request_id, -32601, f"Unsupported server request: {method}")

    @staticmethod
    def _normalize_decision(payload: dict[str, Any], gates: dict[str, bool]) -> str:
        canonical = normalize_payload_decision(payload, default="deny", provider="codex")
        native = {
            "allow": "accept",
            "allow_always": "acceptForSession",
            "deny": "decline",
            "cancel": "cancel",
        }[canonical]
        if native == "acceptForSession" and not gates.get("strict_review_grants"):
            return "accept"
        return native

    def reply(self, interaction_id: str, payload: Optional[dict[str, Any]] = None) -> bool:
        payload = payload if isinstance(payload, dict) else {}
        with self._lock:
            entry = self._pending_interactions.pop(str(interaction_id), None)
        if entry is None:
            return False
        request_id = entry["requestId"]
        method = entry["method"]
        decision = self._normalize_decision(payload, self.gates)
        accepted = decision in ("accept", "acceptForSession")
        if method in ("item/commandExecution/requestApproval", "item/fileChange/requestApproval"):
            result = {"decision": decision}
        elif method == "item/permissions/requestApproval":
            # b-1262 C6：是否授予权限只由 canonical decision 决定；deny/cancel 时即使
            # payload 带 permissions 也回传空权限，避免事件记 deny 实际却授予权限。
            if accepted:
                requested = payload.get("permissions")
                permissions = requested if isinstance(requested, dict) else (entry.get("permissions") or {})
                result = {"permissions": permissions, "scope": str(payload.get("scope") or "turn")}
            else:
                result = {"permissions": {}, "scope": "turn"}
        elif method == "item/tool/requestUserInput":
            raw_answers = payload.get("answers") if isinstance(payload.get("answers"), dict) else {}
            answers: dict[str, dict[str, list[str]]] = {}
            for key, value in raw_answers.items():
                if isinstance(value, dict) and isinstance(value.get("answers"), list):
                    items = [str(item) for item in value["answers"] if str(item).strip()]
                elif isinstance(value, list):
                    items = [str(item) for item in value if str(item).strip()]
                elif value is None:
                    items = []
                else:
                    items = [str(value)] if str(value).strip() else []
                answers[str(key)] = {"answers": items}
            result = {"answers": answers}
        elif method == "mcpServer/elicitation/request":
            # b-1258 C1：action 只由共享 canonical 决策决定（不在 payload.action/result
            # 上另开与事件不一致的旁路），保证 question_resolved 能反推实际发送动作。
            action = {
                "accept": "accept",
                "acceptForSession": "accept",
                "decline": "decline",
                "cancel": "cancel",
            }[decision]
            result = {"action": action, "content": payload.get("content")}
        elif method == "item/tool/call":
            # b-1262 C6：success 只由 decision 推导，不接受 payload.success 覆盖
            result = {
                "contentItems": payload.get("contentItems") if isinstance(payload.get("contentItems"), list) else [],
                "success": accepted,
            }
        else:
            result = payload.get("result") if isinstance(payload.get("result"), dict) else {}
        try:
            self._send_response(request_id, result)
        except ClientError:
            return False
        return True

    # ------------------------------------------------------------------ #
    # 通知
    # ------------------------------------------------------------------ #
    def _tool_item_payload(self, item: dict[str, Any], params: dict[str, Any]) -> Optional[dict[str, Any]]:
        item_type = str(item.get("type") or "")
        if not item_type or item_type in (
            "agentMessage",
            "reasoning",
            "userMessage",
            "plan",
            "contextCompaction",
        ):
            return None
        tool_id = str(item.get("id") or params.get("itemId") or "")
        tool_name = item_type
        if item_type == "commandExecution":
            tool_name = "command_execution"
        elif item_type == "fileChange":
            tool_name = "file_change"
        elif item_type == "mcpToolCall":
            tool_name = str(item.get("tool") or "mcp_tool")
        input_data: dict[str, Any] = {}
        for key in ("command", "cwd", "changes", "arguments", "query", "tool", "server", "namespace"):
            if key in item:
                input_data[key] = item[key]
        return {
            "toolUseId": tool_id,
            "toolCallId": tool_id,
            "toolName": tool_name,
            "name": tool_name,
            "itemType": item_type,
            "input": input_data,
            "item": item,
        }

    def _handle_notification(self, method: str, params: dict[str, Any]) -> None:
        if method == "item/agentMessage/delta":
            delta = params.get("delta") if isinstance(params.get("delta"), str) else params.get("text")
            if isinstance(delta, str) and delta:
                self.sink.emit({"type": "text_delta", "text": delta, "itemId": params.get("itemId")})
            return
        if method in ("item/reasoning/summaryTextDelta", "item/reasoning/textDelta"):
            delta = params.get("delta") if isinstance(params.get("delta"), str) else params.get("text")
            if isinstance(delta, str) and delta:
                self.sink.emit({"type": "thinking_delta", "text": delta, "channel": "reasoning"})
            return
        if method == "item/plan/delta":
            # Codex 计划是只读展示（协议无计划审批请求）：归一为 plan_delta，
            # 不再借用 thinking_delta(channel=plan)（b-1253）
            delta = params.get("delta") if isinstance(params.get("delta"), str) else params.get("text")
            if isinstance(delta, str) and delta:
                self.sink.emit(
                    {
                        "type": "plan_delta",
                        "provider": "codex",
                        "text": delta,
                        "itemId": str(params.get("itemId") or ""),
                        "turnId": self.current_turn_id or str(params.get("turnId") or ""),
                        "channel": "plan",
                    }
                )
            return
        if method in ("item/commandExecution/outputDelta", "item/fileChange/outputDelta", "item/fileChange/patchUpdated"):
            delta = params.get("delta") if isinstance(params.get("delta"), str) else params.get("text")
            if isinstance(delta, str) and delta:
                channel = "output" if "outputDelta" in method else "patch"
                self.sink.emit(
                    {
                        "type": "tool_input",
                        "toolUseId": str(params.get("itemId") or ""),
                        "toolCallId": str(params.get("itemId") or ""),
                        "text": delta,
                        "channel": channel,
                        "partial": True,
                    }
                )
            return
        if method == "item/started":
            item = params.get("item") if isinstance(params.get("item"), dict) else {}
            payload = self._tool_item_payload(item, params)
            if payload is not None:
                self.sink.emit({"type": "tool_started", **payload})
            return
        if method == "item/completed":
            item = params.get("item") if isinstance(params.get("item"), dict) else {}
            if str(item.get("type") or "") == "plan":
                # 完整 plan item（只读展示；若同时收到 delta 由前端按 itemId 去重）
                text = item.get("text")
                if isinstance(text, str) and text:
                    self.sink.emit(
                        {
                            "type": "plan_delta",
                            "provider": "codex",
                            "text": text,
                            "itemId": str(item.get("id") or params.get("itemId") or ""),
                            "turnId": self.current_turn_id or str(params.get("turnId") or ""),
                            "channel": "plan",
                            "final": True,
                        }
                    )
                return
            if str(item.get("type") or "") == "contextCompaction":
                # 新协议以 item 形式表示压缩完成（thread/compacted 已弃用但仍可能到达）
                turn_id = str(
                    item.get("turnId")
                    or params.get("turnId")
                    or self.current_turn_id
                    or ""
                )
                self._emit_compact_boundary(turn_id=turn_id, compaction_id=str(item.get("id") or ""))
                return
            payload = self._tool_item_payload(item, params)
            if payload is not None:
                content = (
                    item.get("aggregatedOutput")
                    or item.get("output")
                    or item.get("result")
                    or item.get("status")
                    or ""
                )
                self.sink.emit(
                    {
                        "type": "tool_completed",
                        "toolUseId": payload["toolUseId"],
                        "toolCallId": payload["toolCallId"],
                        "toolName": payload["toolName"],
                        "name": payload["toolName"],
                        "content": content if isinstance(content, str) else json.dumps(content, ensure_ascii=False),
                        "isError": bool(item.get("isError") or item.get("status") in ("failed", "error")),
                        "status": str(item.get("status") or ""),
                    }
                )
            return
        if method == "turn/started":
            turn = params.get("turn") if isinstance(params.get("turn"), dict) else {}
            turn_id = str(turn.get("id") or params.get("turnId") or "")
            if turn_id:
                self.current_turn_id = turn_id
            self.status = "running"
            self.sink.emit(
                {
                    "type": "session_state",
                    "state": "running",
                    "provider": "codex",
                    "sessionId": self.native_session_id or None,
                    "threadId": self.thread_id or None,
                    "turnId": turn_id or None,
                }
            )
            return
        if method == "turn/completed":
            turn = params.get("turn") if isinstance(params.get("turn"), dict) else {}
            turn_id = str(turn.get("id") or params.get("turnId") or self.current_turn_id or "")
            status = str(turn.get("status") or params.get("status") or "completed")
            self.current_turn_id = ""
            self.status = "idle"
            turn_event: dict[str, Any] = {
                "type": "turn_completed",
                "provider": "codex",
                "sessionId": self.native_session_id or None,
                "turnId": turn_id,
                "status": status,
                "isError": status.lower() in ("failed", "error", "interrupted"),
            }
            duration = turn.get("durationMs")
            if duration is None:
                duration = params.get("durationMs")
            if isinstance(duration, (int, float)) and not isinstance(duration, bool):
                turn_event["durationMs"] = duration
            self.sink.emit(turn_event)
            self.sink.emit(
                {
                    "type": "session_state",
                    "state": "idle",
                    "provider": "codex",
                    "sessionId": self.native_session_id or None,
                    "threadId": self.thread_id or None,
                }
            )
            return
        if method == "thread/tokenUsage/updated":
            token_usage = params.get("tokenUsage")
            if isinstance(token_usage, dict):
                self.last_token_usage = dict(token_usage)
                snapshot = normalize_codex_context(
                    self.last_token_usage,
                    detail="summary",
                    session_id=self.native_session_id or "",
                    model=self.model or (self.models[0]["id"] if self.models else ""),
                )
                event: dict[str, Any] = {
                    "type": "context",
                    "provider": "codex",
                    "sessionId": self.native_session_id or None,
                    "available": snapshot.get("available"),
                    "source": snapshot.get("source"),
                    "exact": snapshot.get("exact"),
                    "model": snapshot.get("model") or "",
                    "usedTokens": snapshot.get("usedTokens"),
                    "maxTokens": snapshot.get("maxTokens"),
                    "percentage": snapshot.get("percentage"),
                    "categories": snapshot.get("categories") or [],
                    "notes": snapshot.get("notes") or [],
                }
                if isinstance(snapshot.get("usage"), dict):
                    event["usage"] = snapshot["usage"]
                turn_id = str(params.get("turnId") or "")
                if turn_id:
                    event["turnId"] = turn_id
                self.sink.emit(event)
            return
        if method == "thread/compacted":
            self._emit_compact_boundary(
                turn_id=str(params.get("turnId") or ""),
                thread_id=str(params.get("threadId") or self.thread_id or ""),
            )
            return
        if method == "error":
            error = params.get("error") if isinstance(params.get("error"), dict) else {}
            message = str(error.get("message") or params.get("message") or "Codex error")
            self.sink.emit(error_event("E_CODEX_ERROR", message, secrets=self.secrets))
            return
        if method in (
            "turn/started",
            "item/autoApprovalReview/started",
            "item/autoApprovalReview/completed",
            "remoteControl/status/changed",
            "thread/started",
            "thread/status/changed",
            "thread/closed",
            "serverRequest/resolved",
        ):
            return
        # 未知通知容忍（不抛错、不中断连接）

    # ------------------------------------------------------------------ #
    # 用户消息 / 中断 / 停止
    # ------------------------------------------------------------------ #
    def _policy(self) -> tuple[str, str, str]:
        """返回 ``(approvalPolicy, approvalsReviewer, sandbox)``；对齐 Codex 协议/claudian。"""
        mode = self.permission_mode
        if mode == "yolo":
            return ("never", "user", "danger-full-access")
        sandbox = self.safe_mode or "workspace-write"
        reviewer = "auto_review" if mode == "auto-review" else "user"
        return ("on-request", reviewer, sandbox)

    def _emit_compact_boundary(self, *, turn_id: str = "", thread_id: str = "", compaction_id: str = "") -> None:
        """thread/compacted 与 item/completed(contextCompaction) 可能对同一次压缩都到达：
        按 turnId 去重后归一为 compact_boundary（不伪造 token 数）。
        """
        dedupe_key = turn_id or self.current_turn_id or ""
        if dedupe_key:
            if dedupe_key in self._compact_notified_turns:
                return
            if len(self._compact_notified_turns) >= 64:
                self._compact_notified_turns.clear()
            self._compact_notified_turns.add(dedupe_key)
        event: dict[str, Any] = {"type": "compact_boundary", "provider": "codex", "trigger": "manual"}
        if turn_id or self.current_turn_id:
            event["turnId"] = turn_id or self.current_turn_id
        if thread_id or self.thread_id:
            event["threadId"] = thread_id or self.thread_id
        if compaction_id:
            event["compactionId"] = compaction_id
        self.sink.emit(event)

    def _fork_thread(self, source_thread_id: str) -> str:
        """thread/fork：从旧 thread 分叉出全新 thread（P0 整会话分叉）。"""
        result = self._request(
            "thread/fork", {"threadId": source_thread_id}, timeout=RPC_TIMEOUT_SECONDS
        )
        result = result if isinstance(result, dict) else {}
        thread = result.get("thread") if isinstance(result.get("thread"), dict) else {}
        thread_id = str(thread.get("id") or result.get("threadId") or result.get("id") or "")
        if not thread_id:
            raise ClientError("E_CODEX_FORK_FAILED", "Codex thread/fork 未返回新 thread id")
        self.thread_id = thread_id
        self.native_session_id = thread_id
        if not self.model and isinstance(result.get("model"), str) and result.get("model"):
            self.model = result["model"]
        return thread_id

    def _ensure_thread(self) -> str:
        if self.thread_id:
            return self.thread_id
        approval_policy, approvals_reviewer, sandbox = self._policy()
        params: dict[str, Any] = {
            "cwd": self.cwd,
            "approvalPolicy": approval_policy,
            "approvalsReviewer": approvals_reviewer,
            "sandbox": sandbox,
        }
        if self.model:
            params["model"] = self.model
        prompt_text = self.system_prompt.strip()
        if prompt_text:
            # 对齐 Claudian：全局 systemPrompt 作为 Codex thread 的基础指令
            params["baseInstructions"] = prompt_text
        result = self._request("thread/start", params, timeout=RPC_TIMEOUT_SECONDS)
        result = result if isinstance(result, dict) else {}
        thread = result.get("thread") if isinstance(result.get("thread"), dict) else {}
        thread_id = str(thread.get("id") or result.get("threadId") or result.get("id") or "")
        if not thread_id:
            raise ClientError("E_CODEX_THREAD_FAILED", "Codex thread/start 未返回 thread id")
        self.thread_id = thread_id
        self.native_session_id = thread_id
        self.sink.emit(
            {
                "type": "session_state",
                "state": "ready",
                "provider": "codex",
                "sessionId": thread_id,
                "threadId": thread_id,
                "model": self.model or (self.models[0]["id"] if self.models else ""),
                "models": self.models,
                "commands": list(self.commands),
                "capabilities": dict(self.capabilities),
            }
        )
        return thread_id

    def update_session(self, updates: dict[str, str]) -> dict[str, str]:
        """b-1318：把 model / effort / permissionMode 应用到当前 Codex 会话。

        协议限制（app-server）：
          - model / effort 在下一轮 ``turn/start`` 参数中下发（当前轮不打断）——真实生效；
          - permissionMode 的 approvalPolicy / approvalsReviewer 也在下一轮 ``turn/start`` 生效，
            但 sandbox 只在 ``thread/start`` 绑定：已有 thread 上跨 sandbox 的切换（yolo ↔ 其它）
            不支持，显式抛 E_UNSUPPORTED（不静默假装成功）；同 sandbox 内 auto-review ↔ normal
            可直接切换。thread 尚未建立时可按新模式创建。
        """
        if not self.is_alive():
            raise ClientError("E_CLIENT_NOT_RUNNING", "Codex app-server 未运行")
        applied: dict[str, str] = {}
        new_model = self.model
        new_effort = self.effort
        new_mode = self.permission_mode
        if "model" in updates:
            new_model = str(updates.get("model") or "").strip()
        if "effort" in updates:
            new_effort = str(updates.get("effort") or "").strip()
            if new_effort == "ultra" and not self.enable_ultra_effort:
                raise ClientError(
                    "E_USAGE", "Codex 未启用 ultra 推理强度（enableUltraEffort=false）"
                )
        if "permissionMode" in updates:
            new_mode = str(updates.get("permissionMode") or "").strip()
            old_mode = self.permission_mode
            self.permission_mode = new_mode
            _new_approval, _new_reviewer, new_sandbox = self._policy()
            self.permission_mode = old_mode
            _old_approval, _old_reviewer, old_sandbox = self._policy()
            if self.thread_id and new_sandbox != old_sandbox:
                raise ClientError(
                    "E_UNSUPPORTED",
                    "Codex 运行中会话切换权限模式会改变 sandbox（需重建 thread）；请新建会话或选择同 sandbox 模式",
                    details={
                        "current": old_mode,
                        "requested": new_mode,
                        "currentSandbox": old_sandbox,
                        "requestedSandbox": new_sandbox,
                    },
                )
        # 全部字段校验通过后才一次性落本地状态（下一轮 turn/start 生效）
        if "model" in updates:
            self.model = new_model
            applied["model"] = new_model
        if "effort" in updates:
            self.effort = new_effort
            applied["effort"] = new_effort
        if "permissionMode" in updates:
            self.permission_mode = new_mode
            applied["permissionMode"] = new_mode
        return applied

    def get_context_usage(self, detail: str = "summary") -> dict[str, Any]:
        """Codex 无按类上下文 RPC：返回 thread/tokenUsage/updated 缓存的汇总口径。"""
        detail_s = str(detail or "summary").strip().lower() or "summary"
        if detail_s not in ("summary", "full"):
            raise ClientError("E_USAGE", "detail 只允许 summary / full")
        if not self.capabilities.get("context"):
            raise ClientError(
                "E_UNSUPPORTED",
                f"Codex {'.'.join(str(p) for p in self.codex_version)} 不支持上下文用量（需 ≥0.179）",
            )
        return normalize_codex_context(
            self.last_token_usage,
            detail=detail_s,
            session_id=self.native_session_id or "",
            model=self.model or (self.models[0]["id"] if self.models else ""),
        )

    def compact(self) -> dict[str, Any]:
        """thread/compact/start：成功由 thread/compacted / contextCompaction item 归一事件。"""
        if not self.capabilities.get("compact"):
            raise ClientError(
                "E_UNSUPPORTED",
                f"Codex {'.'.join(str(p) for p in self.codex_version)} 不支持手动压缩上下文（需 ≥0.179）",
            )
        if not self.thread_id:
            raise ClientError("E_SESSION_NOT_READY", "Codex 会话尚未建立 thread，无法压缩上下文")
        self._request("thread/compact/start", {"threadId": self.thread_id}, timeout=RPC_TIMEOUT_SECONDS)
        return {"accepted": True, "threadId": self.thread_id}

    def send_user_message(
        self, text: str, mode: str = "queue", attachments: Optional[list[dict[str, Any]]] = None
    ) -> dict[str, Any]:
        if not isinstance(text, str) or not text.strip():
            raise ClientError("E_USAGE", "消息内容不能为空")
        thread_id = self._ensure_thread()
        input_items = attachment_payloads.codex_input_items(text, attachments)
        if mode == "steer" and self.current_turn_id:
            result = self._request(
                "turn/steer",
                {"threadId": thread_id, "input": input_items},
                timeout=RPC_TIMEOUT_SECONDS,
            )
            result = result if isinstance(result, dict) else {}
            turn_id = str(result.get("turnId") or result.get("id") or self.current_turn_id)
            self.current_turn_id = turn_id or self.current_turn_id
        else:
            approval_policy, approvals_reviewer, _sandbox = self._policy()
            params: dict[str, Any] = {
                "threadId": thread_id,
                "input": input_items,
                "approvalPolicy": approval_policy,
                "approvalsReviewer": approvals_reviewer,
            }
            if self.model:
                params["model"] = self.model
            if self.effort and (self.effort != "ultra" or self.enable_ultra_effort):
                params["effort"] = self.effort
            summary = self.reasoning_summary.strip().lower()
            if summary in _REASONING_SUMMARIES:
                params["summary"] = summary
            personality = self.response_style.strip().lower()
            if personality in _PERSONALITIES:
                params["personality"] = personality
            result = self._request("turn/start", params, timeout=RPC_TIMEOUT_SECONDS)
            result = result if isinstance(result, dict) else {}
            turn = result.get("turn") if isinstance(result.get("turn"), dict) else {}
            turn_id = str(turn.get("id") or result.get("turnId") or result.get("id") or "")
            if turn_id:
                self.current_turn_id = turn_id
        self.status = "running"
        self.sink.emit(
            {
                "type": "session_state",
                "state": "running",
                "provider": "codex",
                "sessionId": self.native_session_id or None,
                "threadId": thread_id,
                "turnId": self.current_turn_id or None,
            }
        )
        return {"accepted": True, "threadId": thread_id, "turnId": self.current_turn_id or None}

    def interrupt(self) -> bool:
        if not self.thread_id:
            return False
        try:
            self._request(
                "turn/interrupt",
                {"threadId": self.thread_id, "turnId": self.current_turn_id or ""},
                timeout=10.0,
            )
            return True
        except ClientError:
            return False

    def stop(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._stopping = True
        self.status = "stopped"
        proc = self._proc
        if proc is not None:
            try:
                if proc.stdin is not None and not proc.stdin.closed:
                    proc.stdin.close()
            except OSError:
                pass
            deadline = time.monotonic() + GRACEFUL_EXIT_SECONDS
            while proc.poll() is None and time.monotonic() < deadline:
                time.sleep(0.05)
            if proc.poll() is None:
                proc_util.kill_process_tree(proc, grace=1.0)
        for thread in (self._stdout_thread, self._stderr_thread):
            if thread is not None and thread.is_alive():
                thread.join(timeout=1.0)
        self._proc = None
        with self._lock:
            self._pending_rpc.clear()
            self._pending_interactions.clear()
        self.sink.emit(
            {"type": "session_state", "state": "stopped", "provider": "codex", "sessionId": self.native_session_id or None}
        )

    def is_alive(self) -> bool:
        proc = self._proc
        return bool(proc is not None and proc.poll() is None)


def _effort_strings(raw: Any) -> list[str]:
    out: list[str] = []
    if not isinstance(raw, list):
        return out
    for item in raw:
        value: Any = item
        if isinstance(item, dict):
            value = (
                item.get("reasoningEffort")
                or item.get("effort")
                or item.get("id")
                or item.get("value")
                or ""
            )
        text = str(value or "").strip()
        if text and text not in out:
            out.append(text)
    return out


def normalize_model_list(result: Any) -> list[dict[str, Any]]:
    data = result.get("data") if isinstance(result, dict) else []
    out: list[dict[str, Any]] = []
    if not isinstance(data, list):
        return out
    for item in data:
        if not isinstance(item, dict):
            continue
        model_id = str(item.get("id") or item.get("model") or "").strip()
        if not model_id:
            continue
        efforts = _effort_strings(item.get("supportedReasoningEfforts"))
        if not efforts:
            efforts = _effort_strings(item.get("efforts"))
        out.append(
            {
                "id": model_id,
                "model": str(item.get("model") or model_id),
                "label": str(item.get("displayName") or model_id),
                "displayName": str(item.get("displayName") or model_id),
                "description": str(item.get("description") or ""),
                "hidden": bool(item.get("hidden")),
                "supportedReasoningEfforts": efforts,
                "efforts": efforts,
                "defaultReasoningEffort": str(item.get("defaultReasoningEffort") or ""),
                "isDefault": bool(item.get("isDefault")),
                "inputModalities": item.get("inputModalities") if isinstance(item.get("inputModalities"), list) else [],
            }
        )
    return out


__all__ = [
    "CodexClient",
    "build_launch_argv",
    "build_env",
    "parse_user_agent_version",
    "version_gates",
    "codex_capabilities",
    "codex_used_tokens",
    "normalize_codex_context",
    "CODEX_P2_MIN_VERSION",
    "normalize_model_list",
    "build_verbosity_args",
    "APP_SERVER_ARGS",
]
