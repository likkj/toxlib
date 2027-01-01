"""Claude Code stream-json 控制协议客户端（agent-panel，1.6.0）。

启动（b-1227/b-1230 实测 2.1.347/2.1.346 无需 --print；失败自动回退带 --print）：

    claude --output-format stream-json --verbose --input-format stream-json \
           --setting-sources user,project,local --permission-prompt-tool=stdio \
           --tools <内置工具> --permission-mode <mode> \
           [--enable-auto-mode] [--model <m>] [--effort <e>] [--resume=<id>]

- b-1455：``--permission-prompt-tool=stdio`` 固定追加——Claude CLI 2.1.354 在未声明权限提示
  通道时会把 AskUserQuestion / EnterPlanMode / ExitPlanMode 从工具池剔除，即使 ``--tools``
  列了它们也不会下发；声明 stdio 通道后 CLI 把 can_use_tool 走既有的 stdin/stdout 控制协议。
- b-1457：``build_env`` 默认注入 ``CLAUDE_CODE_ENABLE_TASKS=0``（``setdefault``）——Claude CLI
  2.1.354 clean env 下任务模式默认开启，TodoWrite 即使列在 ``--tools`` 也不在工具池（init
  tools 无 TodoWrite）；置 0 后 TodoWrite 才暴露（与 b-1455 的 stdio 通道配合，AskUserQuestion
  与 TodoWrite 均在列）。优先级：``env_extra`` 显式同名 > 继承的 ``os.environ`` 显式同名 >
  本默认值；不覆盖显式设置，也不动其它 ANTHROPIC_*/CLAUDE_* 既有变量。

- stdin/stdout 逐行 JSON 帧；控制帧：
  - 发 ``{"type":"control_request","request_id":"req_N","request":{"subtype":"initialize","hooks":null}}``；
  - 收 ``control_response`` 取 models / supportedEffortLevels / account.tokenSource；
  - 收 ``control_request`` subtype ``can_use_tool`` → 归一化 ``approval_request``（AskUserQuestion
    类工具 → ``question_request``）；``reply()`` 回 ``control_response`` allow/deny
    （allow_always 附 ``updatedPermissions``；deny 可带 interrupt）。
- 用户消息：``{"type":"user","message":{"role":"user","content":...},"parent_tool_use_id":null,
  "session_id": ...}``；中断：``control_request subtype=interrupt``。
- 输出归一化：assistant/user/stream_event/result → text_delta / thinking_delta /
  tool_started / tool_input / tool_completed / turn_completed / session_state / error。
  b-1401：argv 带 ``--include-partial-messages`` 与 ``--tools``（含 AskUserQuestion）；
  stream_event 增量标 ``ephemeral:true``（仅实时推送不落盘），块结束时补一条 ``final:true``
  汇总（前端按替换/流式收敛）；随后完整 assistant 同类块按已流式索引去重。
- steer（插话）前发 interrupt 可能让 CLI 吐出 ``result subtype=error_during_execution``；
  窗口内消费该中间结果并保持 running（不 emit turn_completed/idle），手动 ``interrupt()``
  单独标记并归一为 ``turn_completed{isError:false,status:'interrupted',interrupted:true}``。
- normal result 后在后台线程按需取 ``get_context_usage`` 并 emit ``context``（失败不阻断）。
- 进程清理：关 stdin → 等 3s → ``taskkill /T /F``（Windows）或 killpg（POSIX）。
"""

from __future__ import annotations

import json
import os
import threading
import time
from typing import Any, Callable, Optional

import ask_diag
import attachments as attachment_payloads
import proc_util
from client_base import (
    ClientError,
    EventSink,
    bound_context_payload,
    error_event,
    normalize_command_list,
    normalize_payload_decision,
    text_of_content,
)

PERMISSION_MAP = {
    "auto": "auto",
    "manual": "default",
    "acceptEdits": "acceptEdits",
    "yolo": "bypassPermissions",
}
VALID_EFFORTS = ("low", "medium", "high", "xhigh", "max")
MAX_LINE_BYTES = 4 * 1024 * 1024
INIT_TIMEOUT_SECONDS = 60.0
GRACEFUL_EXIT_SECONDS = 3.0
CONTROL_TIMEOUT_SECONDS = 15.0
COMPACT_TEXT_LIMIT = 4000
# b-1401：显式内置工具清单（对齐 dashboard DAILY_TOOLS + TodoWrite/NotebookEdit/EnterPlanMode）。
# --tools 是硬边界（MCP 工具不受它限制）；AskUserQuestion 必须在列才会注入问人 UI。
# b-1455：Claude CLI 2.1.354 还需 --permission-prompt-tool=stdio 才会把 AskUserQuestion /
# EnterPlanMode / ExitPlanMode 暴露给模型（未声明权限提示通道时这三项被 CLI 从工具池剔除）。
# b-1457：2.1.354 在 clean env 下任务模式默认开启，TodoWrite 也不在工具池；build_env 默认注入
# CLAUDE_CODE_ENABLE_TASKS=0 后 TodoWrite 才随 --tools 暴露（显式同名 env 优先，见 build_env）。
CLAUDE_TOOLS: tuple[str, ...] = (
    "Read",
    "Grep",
    "Glob",
    "Bash",
    "Agent",
    "Skill",
    "Write",
    "Edit",
    "WebFetch",
    "WebSearch",
    "ExitPlanMode",
    "AskUserQuestion",
    "TodoWrite",
    "NotebookEdit",
    "EnterPlanMode",
)
# steer/手动 interrupt 后的 CLI 中间 result 识别窗口（秒）
STEER_INTERRUPT_WINDOW_SECONDS = 10.0


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _first_number(*values: Any) -> Optional[float]:
    for value in values:
        if _is_number(value):
            return value
    return None


def _claude_capabilities(commands: list[dict[str, Any]]) -> dict[str, bool]:
    names = {str(item.get("name") or "") for item in commands if isinstance(item, dict)}
    return {"context": True, "compact": "compact" in names, "fork": True}


def normalize_claude_context(
    data: Any, *, detail: str = "summary", session_id: str = ""
) -> dict[str, Any]:
    """把 get_context_usage 控制响应归一化为统一 context 结构（不伪造缺失字段）。"""
    raw = data if isinstance(data, dict) else {}
    detail_s = "full" if detail == "full" else "summary"
    raw_categories = raw.get("categories") if isinstance(raw.get("categories"), list) else []
    raw_max = raw.get("rawMaxTokens")
    if not _is_number(raw_max):
        raw_max = raw.get("maxTokens")
    total = raw.get("totalTokens")
    if not _is_number(total):
        total = None
    denom = raw_max if (_is_number(raw_max) and raw_max > 0) else None
    categories: list[dict[str, Any]] = []
    for item in raw_categories:
        if not isinstance(item, dict):
            continue
        tokens = _first_number(item.get("tokens"))
        name = str(item.get("name") or "")
        if tokens is None or not name:
            continue
        kind = str(item.get("kind") or "used")
        if kind not in ("used", "free", "buffer", "deferred"):
            kind = "used"
        entry: dict[str, Any] = {"name": name, "tokens": tokens, "kind": kind}
        if denom is not None:
            entry["percent"] = round(float(tokens) / float(denom) * 100.0, 1)
        if isinstance(item.get("color"), str) and item.get("color"):
            entry["color"] = item["color"]
        if "isDeferred" in item:
            entry["isDeferred"] = bool(item.get("isDeferred"))
        if detail_s != "full":
            entry["approx"] = True
        categories.append(entry)

    def _list(key: str, fields: tuple[str, ...]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        raw_list = raw.get(key)
        if not isinstance(raw_list, list):
            return out
        for item in raw_list:
            if not isinstance(item, dict):
                continue
            record: dict[str, Any] = {}
            for field in fields:
                if field in item and item[field] is not None:
                    record[field] = item[field]
            if record:
                out.append(record)
        return out

    memory_files = _list("memoryFiles", ("path", "type", "tokens"))
    memory_files.sort(key=lambda row: float(row.get("tokens") or 0), reverse=True)
    agents = _list("agents", ("agentType", "source", "tokens"))
    agents.sort(key=lambda row: float(row.get("tokens") or 0), reverse=True)

    percentage = _first_number(raw.get("percentage"))
    if percentage is None and denom is not None and total is not None:
        percentage = round(float(total) / float(denom) * 100.0, 1)
    free_tokens = sum(
        float(cat["tokens"]) for cat in categories if cat.get("kind") == "free"
    )
    result: dict[str, Any] = {
        "provider": "claude",
        "sessionId": session_id or "",
        "detail": detail_s,
        "available": True,
        "source": "claude_context_usage",
        "exact": detail_s == "full",
        "model": str(raw.get("model") or ""),
        "usedTokens": total,
        "maxTokens": raw_max if _is_number(raw_max) else None,
        "percentage": percentage,
        "categories": categories,
        "memoryFiles": memory_files,
        "agents": agents,
        "mcpTools": _list("mcpTools", ("name", "serverName", "tokens", "isLoaded")),
        "systemTools": _list("systemTools", ("name", "tokens")),
        "systemPromptSections": _list("systemPromptSections", ("name", "tokens")),
        "notes": [],
    }
    if _is_number(raw.get("rawMaxTokens")):
        result["rawMaxTokens"] = raw.get("rawMaxTokens")
    if categories:
        result["freeTokens"] = (
            free_tokens
            if free_tokens > 0
            else max(0, float(denom) - float(total))
            if (denom is not None and total is not None)
            else None
        )
        if result.get("freeTokens") is None:
            result.pop("freeTokens", None)
    for optional in (
        "messageBreakdown",
        "apiUsage",
        "gridRows",
        "autoCompactThreshold",
        "isAutoCompactEnabled",
        "skills",
        "slashCommands",
        "overLimit",
    ):
        if optional in raw and raw.get(optional) is not None:
            key = optional
            if optional == "apiUsage":
                key = "usage"
            result[key] = raw[optional]
    if detail_s != "full":
        result["notes"].append(
            "summary 由上一轮响应 usage 与本地估计得出，分类为近似值；精确分类请用 detail=full"
        )
    return bound_context_payload(result)


def _compact_boundary_event(
    metadata: dict[str, Any], *, text: str = "", duration_ms: Optional[float] = None
) -> dict[str, Any]:
    meta = metadata if isinstance(metadata, dict) else {}
    trigger = str(meta.get("trigger") or "manual")
    if trigger not in ("manual", "auto"):
        trigger = "manual"
    event: dict[str, Any] = {"type": "compact_boundary", "provider": "claude", "trigger": trigger}
    pre = _first_number(meta.get("pre_tokens"), meta.get("preTokens"))
    if pre is not None:
        event["preTokens"] = pre
    post = _first_number(meta.get("post_tokens"), meta.get("postTokens"))
    if post is not None:
        event["postTokens"] = post
    duration = _first_number(meta.get("duration_ms"), meta.get("durationMs"), duration_ms)
    if duration is not None:
        event["durationMs"] = duration
    segment = meta.get("preserved_segment")
    if segment is None:
        segment = meta.get("preservedSegment")
    if isinstance(segment, dict):
        event["preservedSegment"] = segment
    messages = meta.get("preserved_messages")
    if messages is None:
        messages = meta.get("preservedMessages")
    if isinstance(messages, dict):
        event["preservedMessages"] = messages
    if text:
        clipped = text if len(text) <= COMPACT_TEXT_LIMIT else text[: COMPACT_TEXT_LIMIT - 1] + "…"
        event["text"] = clipped
    return event


def normalize_output_styles(value: Any) -> list[str]:
    """Claude initialize ``available_output_styles`` → 去重非空样式名列表（保序）。"""
    if not isinstance(value, list):
        return []
    out: list[str] = []
    for item in value:
        name = str(item or "").strip()
        if name and name not in out:
            out.append(name)
    return out


def build_argv(
    cli_path: str,
    *,
    cwd: str = "",
    model: str = "",
    effort: str = "",
    permission_mode: str = "yolo",
    resume_session_id: str = "",
    include_print: bool = False,
    fork_session: bool = False,
    load_user_settings: bool = True,
    system_prompt: str = "",
    output_style: Optional[str] = None,
    prompt_suggestions: bool = False,
    enable_chrome: bool = False,
) -> list[str]:
    """构造 Claude CLI argv（不含 cwd；cwd 由 Popen cwd 传入）。

    b-1278（对齐 Claudian）：``loadUserSettings`` 控制 ``--setting-sources``
    （true → user,project,local；false → project,local）；``outputStyle`` /
    ``promptSuggestions`` 经 ``--settings`` JSON 覆盖；``enableChrome`` 传 ``--chrome``；
    全局 ``systemPrompt`` 以 ``--append-system-prompt`` 追加（不替换内置系统提示）。
    """
    mode = PERMISSION_MAP.get(str(permission_mode or "yolo"), "yolo")
    setting_sources = "user,project,local" if load_user_settings else "project,local"
    argv = [
        str(cli_path),
        "--output-format",
        "stream-json",
        "--verbose",
        "--input-format",
        "stream-json",
        "--setting-sources",
        setting_sources,
        "--include-partial-messages",
        "--tools",
        ",".join(CLAUDE_TOOLS),
        # b-1455：2.1.354 声明权限提示通道后才暴露 AskUserQuestion/EnterPlanMode/ExitPlanMode
        "--permission-prompt-tool=stdio",
    ]
    if include_print:
        argv.append("--print")
    argv.extend(["--permission-mode", mode])
    if mode == "auto":
        argv.append("--enable-auto-mode")
    if model:
        argv.extend(["--model", str(model)])
    if effort and str(effort) in VALID_EFFORTS:
        argv.extend(["--effort", str(effort)])
    prompt_text = str(system_prompt or "").strip()
    if prompt_text:
        argv.extend(["--append-system-prompt", prompt_text])
    style = str(output_style or "").strip()
    if style or prompt_suggestions:
        settings_obj: dict[str, Any] = {}
        if style:
            settings_obj["outputStyle"] = style
        if prompt_suggestions:
            # 对齐 Claudian：settings 层显式开启 promptSuggestionEnabled（覆盖 settings.json 关闭）
            settings_obj["promptSuggestionEnabled"] = True
        argv.extend(["--settings", json.dumps(settings_obj, ensure_ascii=False, separators=(",", ":"))])
    if enable_chrome:
        argv.append("--chrome")
    if resume_session_id:
        argv.append(f"--resume={resume_session_id}")
    if fork_session:
        # --fork-session 必须与 --resume 同用：恢复旧 transcript 但分配新 session id
        argv.append("--fork-session")
    return argv


def build_env(env_extra: Optional[dict[str, str]] = None) -> dict[str, str]:
    """构造 Claude CLI 子进程环境（继承 os.environ + env_extra 覆盖）。

    b-1457：默认注入 ``CLAUDE_CODE_ENABLE_TASKS=0``——Claude CLI 2.1.354 clean env 下任务模式
    默认开启，TodoWrite 即使列在 ``--tools`` 也不在工具池；置 0 才暴露 TodoWrite。
    用 ``setdefault`` 不覆盖显式设置：优先级 ``env_extra`` 同名 > 继承 ``os.environ`` 同名 >
    本默认值 ``"0"``；其它 ANTHROPIC_*/CLAUDE_* 变量原样保留（仅清 ``CLAUDECODE``）。
    """
    env = proc_util.merged_env(env_extra)
    env.pop("CLAUDECODE", None)
    env["CLAUDE_CODE_ENTRYPOINT"] = "sdk-py"
    env.setdefault("CLAUDE_CODE_ENABLE_TASKS", "0")
    return env


class ClaudeClient:
    provider = "claude"

    def __init__(
        self,
        *,
        cli_path: str,
        cwd: str,
        model: str = "",
        effort: str = "",
        permission_mode: str = "yolo",
        env_extra: Optional[dict[str, str]] = None,
        resume_session_id: str = "",
        fork_session: bool = False,
        load_user_settings: bool = True,
        system_prompt: str = "",
        output_style: Optional[str] = None,
        prompt_suggestions: bool = False,
        enable_chrome: bool = False,
        on_event: Optional[Callable[[dict[str, Any]], None]] = None,
        secrets: Any = (),
        spawn_fn: Optional[Callable[..., Any]] = None,
        argv_override: Optional[list[str]] = None,
        diag_session_id: str = "",
    ) -> None:
        self.cli_path = str(cli_path)
        self.cwd = str(cwd)
        self.model = str(model or "")
        self.effort = str(effort or "")
        self.permission_mode = str(permission_mode or "yolo")
        self.env_extra = dict(env_extra or {})
        self.resume_session_id = str(resume_session_id or "")
        self.fork_session = bool(fork_session)
        self.load_user_settings = bool(load_user_settings)
        self.system_prompt = str(system_prompt or "")
        self.output_style = str(output_style).strip() if output_style else None
        self.prompt_suggestions = bool(prompt_suggestions)
        self.enable_chrome = bool(enable_chrome)
        self.sink = EventSink(on_event, secrets=secrets)
        self.secrets = tuple(secrets or ())
        # F09：AskUserQuestion 脱敏诊断日志用的面板会话 id（只用于日志归属）
        self.diag_session_id = str(diag_session_id or "")
        self._spawn_fn = spawn_fn or proc_util.spawn_process
        self._argv_override = list(argv_override) if argv_override else None

        self._proc: Any = None
        self._stdout_thread: Optional[threading.Thread] = None
        self._stderr_thread: Optional[threading.Thread] = None
        self._lock = threading.RLock()
        self._write_lock = threading.Lock()
        self._pending: dict[str, dict[str, Any]] = {}
        self._pending_control: dict[str, dict[str, Any]] = {}
        self._request_seq = 0
        self._interaction_seq = 0
        self._stderr_lines: list[str] = []
        self._init_event = threading.Event()
        self._init_response: Optional[dict[str, Any]] = None
        self._init_error: str = ""
        self._stopping = False
        self._closed = False
        self._exited_event = threading.Event()
        self.status = "idle"
        self.native_session_id = self.resume_session_id or ""
        self.models: list[dict[str, Any]] = []
        self.claude_code_version = ""
        self.token_source = ""
        self.account: dict[str, Any] = {}
        self._include_print = False
        self._init_request_id = ""
        self.cli_permission_mode = ""
        self.commands: list[dict[str, Any]] = []
        self.agents: list[Any] = []
        self.capabilities: dict[str, bool] = _claude_capabilities([])
        self.available_output_styles: list[str] = []
        self._compact_metadata: Optional[dict[str, Any]] = None
        self._compact_output = ""
        self._stream_blocks: dict[int, dict[str, Any]] = {}
        self._steer_interrupt_at = 0.0
        self._manual_interrupt_at = 0.0

    # ------------------------------------------------------------------ #
    # 生命周期
    # ------------------------------------------------------------------ #
    def start(self, timeout: float = INIT_TIMEOUT_SECONDS) -> dict[str, Any]:
        """启动并完成 initialize 握手；失败带 --print 重试一次。"""
        last_error: Optional[ClientError] = None
        for attempt_print in (False, True):
            self._cleanup_process()
            self._reset_handshake_state()
            try:
                self._start_once(include_print=attempt_print, timeout=timeout)
                return {"models": self.models, "version": self.claude_code_version}
            except ClientError as exc:
                last_error = exc
                stderr_text = "\n".join(self._stderr_lines)
                retryable = (
                    not attempt_print
                    and ("requires --print" in stderr_text or "requires --print" in exc.message)
                )
                self._cleanup_process()
                if not retryable:
                    raise
        raise last_error or ClientError("E_CLAUDE_INIT_FAILED", "Claude 初始化失败")

    def _reset_handshake_state(self) -> None:
        self._init_event.clear()
        self._init_response = None
        self._init_error = ""
        self._stderr_lines = []
        self._exited_event.clear()
        self._closed = False
        self._stopping = False
        self._stream_blocks = {}
        self._steer_interrupt_at = 0.0
        self._manual_interrupt_at = 0.0
        with self._lock:
            self._pending.clear()
            self._pending_control.clear()

    def _start_once(self, *, include_print: bool, timeout: float) -> None:
        self._include_print = include_print
        if self._argv_override is not None:
            argv = list(self._argv_override)
        else:
            argv = build_argv(
                self.cli_path,
                cwd=self.cwd,
                model=self.model,
                effort=self.effort,
                permission_mode=self.permission_mode,
                resume_session_id=self.resume_session_id,
                include_print=include_print,
                fork_session=self.fork_session,
                load_user_settings=self.load_user_settings,
                system_prompt=self.system_prompt,
                output_style=self.output_style,
                prompt_suggestions=self.prompt_suggestions,
                enable_chrome=self.enable_chrome,
            )
        try:
            proc = self._spawn_fn(
                argv,
                env=build_env(self.env_extra),
                cwd=self.cwd or None,
            )
        except (OSError, ValueError) as exc:
            raise ClientError(
                "E_CLIENT_START_FAILED", self.sink.redact(f"无法启动 Claude CLI：{exc}")
            ) from None
        self._proc = proc
        self.status = "starting"
        self._stdout_thread = threading.Thread(
            target=self._read_stdout, args=(proc,), daemon=True, name="agent-panel-claude-out"
        )
        self._stderr_thread = threading.Thread(
            target=self._read_stderr, args=(proc,), daemon=True, name="agent-panel-claude-err"
        )
        self._stdout_thread.start()
        self._stderr_thread.start()
        self.sink.emit({"type": "session_state", "state": "starting", "provider": "claude"})

        self._init_request_id = self._next_request_id()
        self._send(
            {
                "type": "control_request",
                "request_id": self._init_request_id,
                "request": {"subtype": "initialize", "hooks": None},
            }
        )
        if not self._init_event.wait(timeout):
            stderr_tail = self.sink.redact("\n".join(self._stderr_lines[-5:]), limit=300)
            raise ClientError(
                "E_CLAUDE_INIT_TIMEOUT",
                f"Claude initialize 超时（{int(timeout)}s）" + (f"：{stderr_tail}" if stderr_tail else ""),
            )
        if self._init_error:
            raise ClientError(
                "E_CLAUDE_INIT_FAILED", self.sink.redact(self._init_error, limit=400)
            )
        if not isinstance(self._init_response, dict):
            raise ClientError("E_CLAUDE_INIT_FAILED", "Claude initialize 响应缺失")
        self._apply_initialize_response(self._init_response)

    def _apply_initialize_response(self, response: dict[str, Any]) -> None:
        self.claude_code_version = str(response.get("claude_code_version") or "")
        account = response.get("account") if isinstance(response.get("account"), dict) else {}
        self.account = dict(account)
        self.token_source = str(account.get("tokenSource") or "")
        self.cli_permission_mode = str(response.get("current_permission_mode") or "")
        self.available_output_styles = normalize_output_styles(
            response.get("available_output_styles")
        )
        raw_models = response.get("models") if isinstance(response.get("models"), list) else []
        models: list[dict[str, Any]] = []
        for item in raw_models:
            if not isinstance(item, dict):
                continue
            model_id = str(item.get("value") or item.get("id") or "").strip()
            if not model_id:
                continue
            efforts = item.get("supportedEffortLevels")
            if not isinstance(efforts, list):
                efforts = []
            models.append(
                {
                    "id": model_id,
                    "value": model_id,
                    "label": str(item.get("displayName") or item.get("resolvedModel") or model_id),
                    "resolvedModel": str(item.get("resolvedModel") or ""),
                    "description": str(item.get("description") or ""),
                    "supportedEffortLevels": [str(e) for e in efforts],
                    "efforts": [str(e) for e in efforts],
                    "supportsEffort": bool(item.get("supportsEffort")),
                    "supportsAdaptiveThinking": bool(item.get("supportsAdaptiveThinking")),
                    "supportsAutoMode": bool(item.get("supportsAutoMode")),
                }
            )
        self.models = models
        # b-1269：initialize 响应带 commands / agents；commands 含 compact 才声明 compact 能力
        self.commands = normalize_command_list(response.get("commands"))
        raw_agents = response.get("agents")
        self.agents = list(raw_agents) if isinstance(raw_agents, list) else []
        self.capabilities = _claude_capabilities(self.commands)
        session_id = response.get("session_id") or response.get("sessionId")
        if isinstance(session_id, str) and session_id:
            self.native_session_id = session_id
        self.status = "ready"
        self.sink.emit(
            {
                "type": "session_state",
                "state": "ready",
                "provider": "claude",
                "sessionId": self.native_session_id or None,
                "model": self.model or (models[0]["id"] if models else ""),
                "models": models,
                "permissionMode": self.permission_mode,
                "currentPermissionMode": self.cli_permission_mode,
                "version": self.claude_code_version,
                "account": {"tokenSource": self.token_source, "apiProvider": account_provider(self.account)},
                "commands": list(self.commands),
                "capabilities": dict(self.capabilities),
                "outputStyles": list(self.available_output_styles),
                "efforts": sorted(
                    {effort for model in models for effort in model.get("supportedEffortLevels") or []}
                ),
            }
        )

    def _cleanup_process(self) -> None:
        proc = self._proc
        if proc is not None:
            proc_util.kill_process_tree(proc, grace=1.0)
        self._proc = None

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
            for waiter in list(self._pending_control.values()):
                try:
                    waiter["error"] = "stopped"
                    event = waiter.get("event")
                    if isinstance(event, threading.Event):
                        event.set()
                except Exception:  # noqa: BLE001
                    pass
            self._pending.clear()
            self._pending_control.clear()
        self.sink.emit({"type": "session_state", "state": "stopped", "provider": "claude", "sessionId": self.native_session_id or None})

    def is_alive(self) -> bool:
        proc = self._proc
        return bool(proc is not None and proc.poll() is None)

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
                        self.sink.emit(error_event("E_CLAUDE_PROTOCOL", "Claude 输出单行超过上限", secrets=self.secrets))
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
                                "E_CLAUDE_PROTOCOL",
                                f"Claude 输出不是合法 JSON：{self.sink.redact(text, limit=120)}",
                                secrets=self.secrets,
                            )
                        )
                        continue
                    if isinstance(frame, dict):
                        try:
                            self._handle_frame(frame)
                        except Exception as exc:  # noqa: BLE001
                            self.sink.emit(
                                error_event(
                                    "E_CLAUDE_PROTOCOL",
                                    f"处理 Claude 帧失败：{exc}",
                                    secrets=self.secrets,
                                )
                            )
            # 退出后清理残留
            rc = proc.wait()
            self._exited_event.set()
            if not self._stopping and not self._closed:
                stderr_tail = self.sink.redact("\n".join(self._stderr_lines[-5:]), limit=300)
                if not self._init_event.is_set():
                    self._init_error = (
                        f"Claude CLI 在 initialize 完成前退出（exit {rc}）"
                        + (f"：{stderr_tail}" if stderr_tail else "")
                    )
                    self._init_event.set()
                else:
                    self.status = "error"
                    self.sink.emit(
                        error_event(
                            "E_CLAUDE_EXITED",
                            f"Claude CLI 已退出（exit {rc}）" + (f"：{stderr_tail}" if stderr_tail else ""),
                            secrets=self.secrets,
                        )
                    )
                    self.sink.emit(
                        {"type": "session_state", "state": "error", "provider": "claude", "sessionId": self.native_session_id or None}
                    )
        except Exception as exc:  # noqa: BLE001
            if not self._stopping and not self._closed:
                self.sink.emit(error_event("E_CLAUDE_PROTOCOL", f"读取 Claude 输出失败：{exc}", secrets=self.secrets))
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
    # 发送
    # ------------------------------------------------------------------ #
    def _next_request_id(self) -> str:
        with self._lock:
            self._request_seq += 1
            return f"req_{self._request_seq}"

    def _send(self, frame: dict[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None:
            raise ClientError("E_CLIENT_NOT_RUNNING", "Claude CLI 未运行")
        payload = (json.dumps(frame, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        try:
            with self._write_lock:
                proc.stdin.write(payload)
                proc.stdin.flush()
        except (OSError, ValueError) as exc:
            raise ClientError("E_CLIENT_NOT_RUNNING", self.sink.redact(f"写入 Claude stdin 失败：{exc}")) from None

    def _send_control_request(self, subtype: str, **fields: Any) -> str:
        request_id = self._next_request_id()
        request: dict[str, Any] = {"subtype": subtype}
        request.update(fields)
        self._send({"type": "control_request", "request_id": request_id, "request": request})
        return request_id

    # ------------------------------------------------------------------ #
    # 帧处理
    # ------------------------------------------------------------------ #
    def _handle_frame(self, frame: dict[str, Any]) -> None:
        frame_type = str(frame.get("type") or "")
        if frame_type == "control_response":
            self._handle_control_response(frame)
        elif frame_type == "control_request":
            self._handle_incoming_control_request(frame)
        elif frame_type == "control_cancel_request":
            request_id = str(frame.get("request_id") or "")
            with self._lock:
                for interaction_id, entry in list(self._pending.items()):
                    if entry.get("request_id") == request_id:
                        self._pending.pop(interaction_id, None)
        elif frame_type == "stream_event":
            self._handle_stream_event(frame.get("event") if isinstance(frame.get("event"), dict) else {})
        elif frame_type == "assistant":
            self._handle_assistant(frame)
        elif frame_type == "user":
            self._handle_user(frame)
        elif frame_type == "result":
            self._handle_result(frame)
        elif frame_type == "system":
            subtype = str(frame.get("subtype") or "")
            session_id = frame.get("session_id")
            if isinstance(session_id, str) and session_id:
                self.native_session_id = session_id
            if subtype == "init" and not self._init_event.is_set():
                # 有些版本先发 system/init 再回 control_response；只记录 session
                pass
            elif subtype == "compact_boundary":
                metadata = frame.get("compact_metadata")
                metadata = metadata if isinstance(metadata, dict) else {}
                trigger = str(metadata.get("trigger") or "manual")
                if trigger == "auto":
                    # 自动压缩不挂在 /compact 的 result 上：立即归一化下发
                    self.sink.emit(_compact_boundary_event(metadata))
                else:
                    self._compact_metadata = dict(metadata)
            elif subtype == "local_command_output":
                content = frame.get("content")
                if isinstance(content, str) and content:
                    self._compact_output = content
        # 未知类型容忍

    def _handle_control_response(self, frame: dict[str, Any]) -> None:
        response = frame.get("response")
        if not isinstance(response, dict):
            return
        subtype = str(response.get("subtype") or "")
        request_id = str(response.get("request_id") or "")
        if subtype == "success":
            if request_id == self._init_request_id and not self._init_event.is_set():
                body = response.get("response")
                self._init_response = body if isinstance(body, dict) else {}
                self._init_event.set()
                return
            with self._lock:
                waiter = self._pending_control.pop(request_id, None)
                if waiter is not None:
                    waiter["result"] = response.get("response")
                    waiter["event"].set()
                    return
        else:
            error_text = str(response.get("error") or "control_response error")
            if request_id == self._init_request_id and not self._init_event.is_set():
                self._init_error = error_text
                self._init_event.set()
                return
            if self._init_response is None and not self._init_event.is_set():
                self._init_error = error_text
                self._init_event.set()
                return
            with self._lock:
                waiter = self._pending_control.pop(request_id, None)
                if waiter is not None:
                    waiter["error"] = error_text
                    waiter["event"].set()
                    return
            self.sink.emit(error_event("E_CLAUDE_CONTROL_ERROR", error_text, secrets=self.secrets))

    def _handle_incoming_control_request(self, frame: dict[str, Any]) -> None:
        request = frame.get("request") if isinstance(frame.get("request"), dict) else {}
        request_id = str(frame.get("request_id") or "")
        subtype = str(request.get("subtype") or "")
        if subtype == "can_use_tool":
            tool_name = str(request.get("tool_name") or "")
            raw_input = request.get("input")
            input_data = raw_input if isinstance(raw_input, dict) else {}
            suggestions = request.get("permission_suggestions")
            suggestions_list = list(suggestions) if isinstance(suggestions, list) else []
            tool_use_id = str(request.get("tool_use_id") or "")
            with self._lock:
                self._interaction_seq += 1
                interaction_id = f"claude-int-{self._interaction_seq}"
                self._pending[interaction_id] = {
                    "kind": "approval",
                    "request_id": request_id,
                    "tool_name": tool_name,
                    "input": dict(input_data),
                    "suggestions": suggestions_list,
                    "tool_use_id": tool_use_id,
                }
            lowered = tool_name.lower()
            questions = input_data.get("questions")
            turn_id = str(request.get("turn_id") or request.get("turnId") or "")
            diag_route = ask_diag._route_for(tool_name, input_data, questions)
            # F09：只记形状不记正文；失败静默，不影响 question/approval/plan 事件流
            ask_diag.record_can_use_tool(
                session_id=self.diag_session_id,
                native_session_id=str(self.native_session_id or ""),
                request_id=request_id,
                tool_use_id=tool_use_id,
                turn_id=turn_id,
                tool_name=tool_name,
                raw_input=raw_input,
                input_data=input_data,
                route=diag_route,
                interaction_id=interaction_id,
            )
            if lowered in ("askuserquestion", "ask_user_question") and isinstance(questions, list):
                with self._lock:
                    self._pending[interaction_id]["kind"] = "question"
                self.sink.emit(
                    {
                        "type": "question_request",
                        "interactionId": interaction_id,
                        "provider": "claude",
                        "toolName": tool_name,
                        "toolUseId": tool_use_id,
                        "questions": questions,
                        "input": input_data,
                    }
                )
            elif lowered == "exitplanmode":
                # ExitPlanMode：归一为 plan_request（计划待确认），回复仍走现有
                # control_response 路径（allow → behavior allow / deny+feedback → deny）
                with self._lock:
                    self._pending[interaction_id]["kind"] = "plan"
                raw_plan = input_data.get("plan")
                if not isinstance(raw_plan, str):
                    raw_plan = input_data.get("planText") if isinstance(input_data.get("planText"), str) else ""
                plan_file = input_data.get("planFilePath") or input_data.get("plan_file_path") or ""
                summary = request.get("summary") or request.get("decision_reason") or ""
                if not summary:
                    for line in raw_plan.splitlines():
                        if line.strip():
                            summary = line.strip()
                            break
                plan_event: dict[str, Any] = {
                    "type": "plan_request",
                    "interactionId": interaction_id,
                    "provider": "claude",
                    "toolName": tool_name,
                    "name": tool_name,
                    "plan": raw_plan,
                    "planFilePath": str(plan_file or ""),
                    "input": input_data,
                    "toolUseId": tool_use_id,
                    "decisionOptions": ["allow", "deny", "cancel"],
                    "summary": self.sink.redact(summary or "计划待确认", limit=200),
                }
                if turn_id:
                    plan_event["turnId"] = turn_id
                self.sink.emit(plan_event)
            else:
                summary_source = (
                    request.get("summary")
                    or request.get("decision_reason")
                    or input_data.get("description")
                    or input_data.get("command")
                    or input_data.get("path")
                    or tool_name
                )
                approval_event: dict[str, Any] = {
                    "type": "approval_request",
                    "interactionId": interaction_id,
                    "provider": "claude",
                    "toolName": tool_name,
                    "name": tool_name,
                    "input": input_data,
                    "suggestions": suggestions_list,
                    "toolUseId": tool_use_id,
                    "decisionOptions": ["allow", "allow_always", "deny", "cancel"],
                    "decisionReason": str(request.get("decision_reason") or ""),
                    "summary": self.sink.redact(summary_source, limit=200),
                }
                if turn_id:
                    approval_event["turnId"] = turn_id
                self.sink.emit(approval_event)
            return
        if subtype in ("hook_callback", "mcp_message"):
            # 不在支持范围：回空 success，避免 CLI 卡住
            self._send(
                {
                    "type": "control_response",
                    "response": {"subtype": "success", "request_id": request_id, "response": {}},
                }
            )
            return
        self._send(
            {
                "type": "control_response",
                "response": {
                    "subtype": "error",
                    "request_id": request_id,
                    "error": f"unsupported control request subtype: {subtype}",
                },
            }
        )

    def _has_stream_block(self, kind: str) -> bool:
        return any(
            isinstance(entry, dict) and entry.get("type") == kind
            for entry in self._stream_blocks.values()
        )

    def _match_stream_block(self, index: int, kind: str) -> tuple[bool, Optional[dict[str, Any]]]:
        """b-1656：按块类型匹配未被本帧消费的流式条目。

        返回 (covered, entry)：covered=True 表示该块已有同类型流式条目（或已被消费/已 finalize），
        完整 assistant 帧不得再走 _block_text 发 plain 重述；entry 非 None 时才需要 finalize。
        """
        preferred = self._stream_blocks.get(index)
        if (
            isinstance(preferred, dict)
            and preferred.get("type") == kind
            and preferred.get("consumed") is not True
        ):
            preferred["consumed"] = True
            return True, preferred
        for idx in sorted(self._stream_blocks):
            if idx == index:
                continue
            entry = self._stream_blocks.get(idx)
            if (
                isinstance(entry, dict)
                and entry.get("type") == kind
                and entry.get("consumed") is not True
            ):
                entry["consumed"] = True
                return True, entry
        if self._has_stream_block(kind):
            return True, None
        return False, None

    def _block_text(self, block: Any) -> None:
        if not isinstance(block, dict):
            return
        block_type = str(block.get("type") or "")
        if block_type == "text":
            text = block.get("text")
            if isinstance(text, str) and text:
                # b-1656：已有流式条目的块由 _finalize_stream_block 发唯一 final:true 汇总，
                # 兜底路径不再重发无 final 的 plain 完整重述（避免前端 ephemeral 增量后再 += 整段）。
                if self._has_stream_block("text"):
                    return
                self.sink.emit({"type": "text_delta", "text": text})
        elif block_type == "thinking":
            text = block.get("thinking")
            if isinstance(text, str) and text:
                if self._has_stream_block("thinking"):
                    return
                self.sink.emit({"type": "thinking_delta", "text": text})
        elif block_type == "tool_use":
            tool_id = str(block.get("id") or "")
            name = str(block.get("name") or "")
            block_input = block.get("input") if isinstance(block.get("input"), dict) else {}
            self.sink.emit(
                {
                    "type": "tool_started",
                    "toolUseId": tool_id,
                    "toolCallId": tool_id,
                    "toolName": name,
                    "name": name,
                    "input": block_input,
                }
            )
            if block_input:
                self.sink.emit(
                    {
                        "type": "tool_input",
                        "toolUseId": tool_id,
                        "toolCallId": tool_id,
                        "text": json.dumps(block_input, ensure_ascii=False),
                    }
                )
        elif block_type == "tool_result":
            content = block.get("content")
            self.sink.emit(
                {
                    "type": "tool_completed",
                    "toolUseId": str(block.get("tool_use_id") or ""),
                    "toolCallId": str(block.get("tool_use_id") or ""),
                    "content": text_of_content(content) if not isinstance(content, str) else content,
                    "isError": bool(block.get("is_error")),
                }
            )

    def _handle_assistant(self, frame: dict[str, Any]) -> None:
        message = frame.get("message") if isinstance(frame.get("message"), dict) else {}
        content = message.get("content")
        if isinstance(content, list):
            for index, block in enumerate(content):
                block_type = str(block.get("type") or "") if isinstance(block, dict) else ""
                if block_type in ("text", "thinking", "redacted_thinking"):
                    kind = "text" if block_type == "text" else "thinking"
                    covered, entry = self._match_stream_block(index, kind)
                    if covered:
                        if entry is not None and entry.get("finalized") is not True:
                            if kind == "text":
                                full_text = block.get("text")
                            elif block_type == "thinking":
                                full_text = block.get("thinking")
                            else:
                                full_text = None
                            if isinstance(full_text, str) and full_text:
                                entry["type"] = kind
                                entry["text"] = full_text
                            self._finalize_stream_block(entry)
                        continue
                self._block_text(block)
            # b-1656：不再在每个 assistant 帧后清空 _stream_blocks（per-block 帧下标恒为 0，
            # 会在文本流式期间清掉未完成的 text 条目导致丢 final/回落 plain 重述）；
            # 只在 message_start / result / 新用户消息时清理。
        session_id = frame.get("session_id")
        if isinstance(session_id, str) and session_id:
            self.native_session_id = session_id
        if self.status in ("ready", "idle"):
            self.status = "running"

    def _handle_user(self, frame: dict[str, Any]) -> None:
        message = frame.get("message") if isinstance(frame.get("message"), dict) else {}
        content = message.get("content")
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    self._block_text(block)
        session_id = frame.get("session_id")
        if isinstance(session_id, str) and session_id:
            self.native_session_id = session_id

    def _stream_entry(self, index: int) -> dict[str, Any]:
        entry = self._stream_blocks.get(index)
        if entry is None:
            entry = {
                "type": "",
                "text": "",
                "tool_id": "",
                "tool_name": "",
                "finalized": False,
            }
            self._stream_blocks[index] = entry
        return entry

    def _finalize_stream_block(self, entry: dict[str, Any]) -> None:
        """b-1401：stream_event 块结束补一条 final 汇总（非 ephemeral，可落盘/重连）。"""
        if not isinstance(entry, dict) or entry.get("finalized") is True:
            return
        entry["finalized"] = True
        block_type = str(entry.get("type") or "")
        text = str(entry.get("text") or "")
        if not text:
            return
        if block_type == "text":
            self.sink.emit({"type": "text_delta", "text": text, "final": True})
        elif block_type == "thinking":
            self.sink.emit({"type": "thinking_delta", "text": text, "final": True})

    def _handle_stream_event(self, event: dict[str, Any]) -> None:
        event_type = str(event.get("type") or "")
        if event_type == "message_start":
            self._stream_blocks = {}
            return
        raw_index = event.get("index")
        index = raw_index if isinstance(raw_index, int) and not isinstance(raw_index, bool) else 0
        if event_type == "content_block_start":
            block = event.get("content_block") if isinstance(event.get("content_block"), dict) else {}
            block_type = str(block.get("type") or "")
            entry = {
                "type": block_type,
                "text": "",
                "tool_id": "",
                "tool_name": "",
                "finalized": False,
            }
            if block_type == "text":
                entry["text"] = str(block.get("text") or "")
            elif block_type in ("thinking", "redacted_thinking"):
                entry["type"] = "thinking"
                entry["text"] = str(block.get("thinking") or "")
            elif block_type == "tool_use":
                tool_id = str(block.get("id") or "")
                name = str(block.get("name") or "")
                entry["tool_id"] = tool_id
                entry["tool_name"] = name
                self.sink.emit(
                    {
                        "type": "tool_started",
                        "toolUseId": tool_id,
                        "toolCallId": tool_id,
                        "toolName": name,
                        "name": name,
                        "input": block.get("input") if isinstance(block.get("input"), dict) else {},
                    }
                )
            self._stream_blocks[index] = entry
            return
        if event_type == "content_block_delta":
            delta = event.get("delta") if isinstance(event.get("delta"), dict) else {}
            delta_type = str(delta.get("type") or "")
            entry = self._stream_entry(index)
            if delta_type == "text_delta":
                text = delta.get("text")
                if isinstance(text, str) and text:
                    entry["type"] = "text"
                    entry["text"] = str(entry.get("text") or "") + text
                    self.sink.emit({"type": "text_delta", "text": text, "ephemeral": True})
            elif delta_type == "thinking_delta":
                text = delta.get("thinking")
                if isinstance(text, str) and text:
                    entry["type"] = "thinking"
                    entry["text"] = str(entry.get("text") or "") + text
                    self.sink.emit({"type": "thinking_delta", "text": text, "ephemeral": True})
            elif delta_type == "input_json_delta":
                partial = delta.get("partial_json")
                if isinstance(partial, str) and partial:
                    entry["type"] = "tool_use"
                    entry["input_json"] = str(entry.get("input_json") or "") + partial
                    tool_id = str(entry.get("tool_id") or event.get("tool_use_id") or "")
                    if tool_id:
                        self.sink.emit(
                            {
                                "type": "tool_input",
                                "toolUseId": tool_id,
                                "text": partial,
                                "partial": True,
                                "ephemeral": True,
                            }
                        )
            return
        if event_type == "content_block_stop":
            entry = self._stream_blocks.get(index)
            if entry is not None:
                self._finalize_stream_block(entry)
            return

    def _emit_manual_interrupt_result(self, frame: dict[str, Any], duration_ms: Optional[float]) -> None:
        """b-1401：手动 interrupt 所致 error_during_execution 归一为「已中断」而非出错。"""
        turn_event: dict[str, Any] = {
            "type": "turn_completed",
            "provider": "claude",
            "sessionId": self.native_session_id or None,
            "subtype": str(frame.get("subtype") or "interrupted"),
            "status": "interrupted",
            "isError": False,
            "interrupted": True,
            "result": "",
            "usage": frame.get("usage") if isinstance(frame.get("usage"), dict) else {},
            "stopReason": frame.get("stop_reason") or frame.get("stopReason") or "",
        }
        if duration_ms is not None:
            turn_event["durationMs"] = duration_ms
        model_usage = frame.get("modelUsage")
        if model_usage is None:
            model_usage = frame.get("model_usage")
        if isinstance(model_usage, dict):
            turn_event["modelUsage"] = model_usage
        total_cost = _first_number(frame.get("total_cost_usd"), frame.get("totalCostUsd"))
        if total_cost is not None:
            turn_event["totalCostUsd"] = total_cost
        self.sink.emit(turn_event)
        self.sink.emit(
            {
                "type": "session_state",
                "state": "idle",
                "provider": "claude",
                "sessionId": self.native_session_id or None,
            }
        )

    def _spawn_context_refresh(self) -> None:
        """result 后后台线程取 context（不在 stdout 读线程同步 request_control 防死锁）。"""
        if self._stopping or self._closed or not self.is_alive():
            return
        thread = threading.Thread(
            target=self._emit_context_after_turn,
            daemon=True,
            name="agent-panel-claude-context",
        )
        thread.start()

    def _emit_context_after_turn(self) -> None:
        try:
            context = self.get_context_usage("summary")
        except Exception:  # noqa: BLE001 - 上下文刷新失败不阻断回合
            return
        if self._stopping or self._closed or self._proc is None:
            return
        event = dict(context) if isinstance(context, dict) else {}
        event["type"] = "context"
        try:
            self.sink.emit(event)
        except Exception:  # noqa: BLE001
            pass

    def _handle_result(self, frame: dict[str, Any]) -> None:
        session_id = frame.get("session_id")
        if isinstance(session_id, str) and session_id:
            self.native_session_id = session_id
        self.status = "idle"
        self._stream_blocks = {}
        is_error = bool(frame.get("is_error"))
        subtype = str(frame.get("subtype") or "")
        local_command = str(frame.get("local_command") or frame.get("localCommand") or "")
        raw_result = frame.get("result")
        duration_ms = _first_number(frame.get("duration_ms"), frame.get("durationMs"))
        now = time.monotonic()
        compact_turn = local_command == "compact" or self._compact_metadata is not None
        # b-1269：/compact 回合在 result 处结算（compact_boundary / local_command_output 可能先到）
        if compact_turn:
            self._steer_interrupt_at = 0.0
            self._manual_interrupt_at = 0.0
            if is_error:
                message = (
                    raw_result
                    if isinstance(raw_result, str) and raw_result
                    else (self._compact_output or "上下文压缩失败")
                )
                self.sink.emit(
                    {
                        "type": "compact_failed",
                        "provider": "claude",
                        "message": self.sink.redact(message, limit=400),
                    }
                )
            else:
                metadata = self._compact_metadata or {}
                text = self._compact_output
                if not text and isinstance(raw_result, str):
                    text = raw_result
                self.sink.emit(
                    _compact_boundary_event(metadata, text=text, duration_ms=duration_ms)
                )
            self._compact_metadata = None
            self._compact_output = ""
        else:
            # 非 compact 回合的 local_command_output 不跨回合残留
            self._compact_output = ""
            # b-1401 D：steer 前置 interrupt 引起、随后由新 user frame 继续的中间 result，
            # 不结束回合（不 emit turn_completed / idle，保持 running），让队列不被提前排空。
            if (
                subtype == "error_during_execution"
                and is_error
                and self._steer_interrupt_at
                and (now - self._steer_interrupt_at) <= STEER_INTERRUPT_WINDOW_SECONDS
            ):
                self._steer_interrupt_at = 0.0
                self.status = "running"
                return
            manual_interrupted = (
                bool(self._manual_interrupt_at)
                and (now - self._manual_interrupt_at) <= STEER_INTERRUPT_WINDOW_SECONDS
                and (is_error or subtype in ("error_during_execution", "interrupted"))
            )
            # 正常 result / 新发送都清陈旧标记
            self._steer_interrupt_at = 0.0
            self._manual_interrupt_at = 0.0
            if manual_interrupted:
                self._emit_manual_interrupt_result(frame, duration_ms)
                self._spawn_context_refresh()
                return
        turn_event: dict[str, Any] = {
            "type": "turn_completed",
            "provider": "claude",
            "sessionId": self.native_session_id or None,
            "subtype": subtype,
            "isError": is_error,
            "result": raw_result if not is_error else self.sink.redact(raw_result or "", limit=400),
            "usage": frame.get("usage") if isinstance(frame.get("usage"), dict) else {},
            "stopReason": frame.get("stop_reason") or frame.get("stopReason") or "",
        }
        if local_command:
            turn_event["localCommand"] = local_command
        if duration_ms is not None:
            turn_event["durationMs"] = duration_ms
        model_usage = frame.get("modelUsage")
        if model_usage is None:
            model_usage = frame.get("model_usage")
        if isinstance(model_usage, dict):
            turn_event["modelUsage"] = model_usage
        total_cost = _first_number(frame.get("total_cost_usd"), frame.get("totalCostUsd"))
        if total_cost is not None:
            turn_event["totalCostUsd"] = total_cost
        self.sink.emit(turn_event)
        self.sink.emit(
            {
                "type": "session_state",
                "state": "idle",
                "provider": "claude",
                "sessionId": self.native_session_id or None,
            }
        )
        if not compact_turn:
            self._spawn_context_refresh()

    # ------------------------------------------------------------------ #
    # 交互 / 消息 / 中断
    # ------------------------------------------------------------------ #
    @staticmethod
    def _normalize_decision(payload: dict[str, Any]) -> str:
        return normalize_payload_decision(payload, default="allow", provider="claude")

    def reply(self, interaction_id: str, payload: Optional[dict[str, Any]] = None) -> bool:
        payload = payload if isinstance(payload, dict) else {}
        with self._lock:
            entry = self._pending.pop(str(interaction_id), None)
        if entry is None:
            return False
        decision = self._normalize_decision(payload)
        request_id = entry["request_id"]
        feedback = payload.get("feedback")
        message_text = payload.get("message")
        if (message_text is None or str(message_text) == "") and feedback is not None:
            message_text = feedback
        if entry.get("kind") == "question" and decision not in ("deny", "cancel"):
            answers = payload.get("answers") if isinstance(payload.get("answers"), dict) else {}
            updated = dict(entry.get("input") or {})
            updated["answers"] = answers
            response: dict[str, Any] = {"behavior": "allow", "updatedInput": updated}
        elif decision in ("allow", "allow_always"):
            updated = payload.get("updatedInput") if isinstance(payload.get("updatedInput"), dict) else entry.get("input") or {}
            response = {"behavior": "allow", "updatedInput": updated}
            if decision == "allow_always":
                suggestions = entry.get("suggestions") or []
                if suggestions:
                    response["updatedPermissions"] = suggestions
                else:
                    response["updatedPermissions"] = []
        elif decision == "cancel":
            response = {
                "behavior": "deny",
                "message": str(message_text or "用户取消"),
                "interrupt": True,
            }
        else:
            response = {"behavior": "deny", "message": str(message_text or "用户拒绝")}
            if payload.get("interrupt") is True:
                response["interrupt"] = True
        frame = {
            "type": "control_response",
            "response": {"subtype": "success", "request_id": request_id, "response": response},
        }
        try:
            self._send(frame)
        except ClientError:
            return False
        return True

    def send_user_message(
        self, text: str, mode: str = "queue", attachments: Optional[list[dict[str, Any]]] = None
    ) -> dict[str, Any]:
        if not isinstance(text, str) or not text.strip():
            raise ClientError("E_USAGE", "消息内容不能为空")
        content = attachment_payloads.claude_user_content(text, attachments)
        self._manual_interrupt_at = 0.0
        if mode == "steer":
            self._steer_interrupt_at = time.monotonic()
            try:
                self._send_control_request("interrupt")
            except ClientError:
                self._steer_interrupt_at = 0.0
        else:
            self._steer_interrupt_at = 0.0
        self._stream_blocks = {}
        frame = {
            "type": "user",
            "message": {"role": "user", "content": content},
            "parent_tool_use_id": None,
            "session_id": self.native_session_id or "default",
        }
        self._send(frame)
        self.status = "running"
        self.sink.emit({"type": "session_state", "state": "running", "provider": "claude", "sessionId": self.native_session_id or None})
        return {"accepted": True}

    def request_control(
        self, subtype: str, *, timeout: float = CONTROL_TIMEOUT_SECONDS, **fields: Any
    ) -> Any:
        """发送 control_request 并等待同 request_id 的 control_response（b-1269）。"""
        request_id = self._next_request_id()
        event = threading.Event()
        waiter: dict[str, Any] = {"event": event}
        with self._lock:
            self._pending_control[request_id] = waiter
        request: dict[str, Any] = {"subtype": subtype}
        request.update(fields)
        try:
            self._send(
                {
                    "type": "control_request",
                    "request_id": request_id,
                    "request": request,
                }
            )
        except ClientError:
            with self._lock:
                self._pending_control.pop(request_id, None)
            raise
        if not event.wait(timeout):
            with self._lock:
                self._pending_control.pop(request_id, None)
            raise ClientError(
                "E_CLAUDE_CONTROL_TIMEOUT",
                f"Claude {subtype} 控制请求超时（{int(timeout)}s）",
            )
        with self._lock:
            self._pending_control.pop(request_id, None)
        error_text = waiter.get("error")
        if error_text:
            message = str(error_text)
            lowered = message.lower()
            if "unsupported" in lowered or "unknown" in lowered or "not supported" in lowered:
                raise ClientError(
                    "E_UNSUPPORTED",
                    f"Claude 不支持 control_request {subtype}：{self.sink.redact(message, limit=200)}",
                    details={"subtype": subtype},
                )
            raise ClientError(
                "E_CLAUDE_CONTROL_ERROR",
                f"Claude {subtype} 控制请求失败：{self.sink.redact(message, limit=300)}",
                details={"subtype": subtype},
            )
        return waiter.get("result")

    def update_session(self, updates: dict[str, str]) -> dict[str, str]:
        """b-1318：把 model / effort / permissionMode 实时应用到当前运行会话。

        协议（Claude CLI stream-json control_request）：
          - ``set_model``：``{model: <id|"default">}``（空串回默认）；
          - ``set_permission_mode``：``{mode: <CLI 权限模式>}``；
          - ``apply_flag_settings``：``{settings: {effortLevel: <level|null>}}``。
        每个控制请求都等待 control_response；失败抛 ClientError（前端回滚，不伪造成功）。
        """
        if not self.is_alive():
            raise ClientError("E_CLIENT_NOT_RUNNING", "Claude CLI 未运行")
        old = {
            "model": self.model,
            "permissionMode": self.permission_mode,
            "effort": self.effort,
        }
        applied: dict[str, str] = {}
        try:
            if "model" in updates:
                model = str(updates.get("model") or "").strip()
                self.request_control("set_model", model=model or "default")
                self.model = model
                applied["model"] = model
            if "permissionMode" in updates:
                mode = str(updates.get("permissionMode") or "").strip()
                cli_mode = PERMISSION_MAP.get(mode)
                if not cli_mode:
                    raise ClientError("E_USAGE", f"Claude 不支持 permissionMode={mode!r}")
                self.request_control("set_permission_mode", mode=cli_mode)
                self.permission_mode = mode
                self.cli_permission_mode = cli_mode
                applied["permissionMode"] = mode
            if "effort" in updates:
                effort = str(updates.get("effort") or "").strip()
                if effort and effort not in VALID_EFFORTS:
                    raise ClientError("E_USAGE", f"Claude 不支持 effort={effort!r}")
                self.request_control(
                    "apply_flag_settings", settings={"effortLevel": effort or None}
                )
                self.effort = effort
                applied["effort"] = effort
        except ClientError:
            # 已生效字段 best-effort 回退，避免客户端与路由记录不一致
            if "effort" in applied:
                try:
                    self.request_control(
                        "apply_flag_settings",
                        settings={"effortLevel": old["effort"] or None},
                    )
                except ClientError:
                    pass
                self.effort = old["effort"]
            if "permissionMode" in applied:
                try:
                    self.request_control(
                        "set_permission_mode",
                        mode=PERMISSION_MAP.get(old["permissionMode"], "default"),
                    )
                except ClientError:
                    pass
                self.permission_mode = old["permissionMode"]
                self.cli_permission_mode = PERMISSION_MAP.get(old["permissionMode"], "default")
            if "model" in applied:
                try:
                    self.request_control("set_model", model=old["model"] or "default")
                except ClientError:
                    pass
                self.model = old["model"]
            raise
        return applied

    def get_context_usage(self, detail: str = "summary") -> dict[str, Any]:
        """control_request ``get_context_usage``；detail=summary|full。"""
        detail_s = str(detail or "summary").strip().lower() or "summary"
        if detail_s not in ("summary", "full"):
            raise ClientError("E_USAGE", "detail 只允许 summary / full")
        if not self.is_alive():
            raise ClientError("E_CLIENT_NOT_RUNNING", "Claude CLI 未运行")
        response = self.request_control("get_context_usage", detail=detail_s, timeout=CONTROL_TIMEOUT_SECONDS)
        return normalize_claude_context(
            response, detail=detail_s, session_id=self.native_session_id or ""
        )

    def compact(self) -> dict[str, Any]:
        """手动压缩上下文：发送用户文本 ``/compact``（事件由 system/result 帧归一）。"""
        if not self.capabilities.get("compact"):
            raise ClientError(
                "E_UNSUPPORTED",
                "当前 Claude CLI 未声明 compact 命令，无法手动压缩上下文",
            )
        self._compact_metadata = None
        self._compact_output = ""
        result = self.send_user_message("/compact", "queue")
        return {"accepted": True, **(result if isinstance(result, dict) else {})}

    def interrupt(self) -> bool:
        """发送 interrupt 控制请求（等待短暂确认；超时不算失败）。

        b-1401：单独记录手动中断时间窗，后续 error_during_execution result 归一为
        turn_completed{interrupted:true,status:'interrupted',isError:false}。
        """
        request_id = self._next_request_id()
        event = threading.Event()
        waiter = {"event": event}
        self._manual_interrupt_at = time.monotonic()
        with self._lock:
            self._pending_control[request_id] = waiter
        try:
            self._send(
                {
                    "type": "control_request",
                    "request_id": request_id,
                    "request": {"subtype": "interrupt"},
                }
            )
        except ClientError:
            self._manual_interrupt_at = 0.0
            with self._lock:
                self._pending_control.pop(request_id, None)
            return False
        event.wait(2.0)
        with self._lock:
            self._pending_control.pop(request_id, None)
        return True


def account_provider(account: dict[str, Any]) -> str:
    return str(account.get("apiProvider") or "")


__all__ = [
    "ClaudeClient",
    "build_argv",
    "normalize_output_styles",
    "build_env",
    "PERMISSION_MAP",
    "VALID_EFFORTS",
    "normalize_claude_context",
]
