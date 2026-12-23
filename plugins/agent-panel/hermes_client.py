"""Hermes ACP（Agent Client Protocol）stdio 客户端（agent-panel，b-1386）。

- 启动：优先 ``hermes-acp`` / ``hermes-acp.exe``（同目录存在即用），否则 ``hermes acp``；
  解析顺序：显式 cliPath → ``HERMES_HOME/bin`` → PATH；Windows ``.cmd`` 经 ``ComSpec /d /s /c``；
- 逐行 JSON-RPC 2.0 over stdio（stdout 仅协议帧，stderr 作日志缓冲）；
- 握手：``initialize``（protocolVersion=1）→ ``session/new``（带 cwd）；
  恢复走 ``session/load``（响应前回放历史，回放期间抑制通知避免与面板历史重复），
  分叉走 ``session/fork``（需 initialize 声明 sessionCapabilities.fork）；
- 事件归一（``session/update``）：
  - ``agent_message_chunk`` → ``text_delta``；
  - ``agent_thought_chunk`` → ``thinking_delta``；
  - ``tool_call`` → ``tool_started``；``tool_call_update`` → 终态 ``tool_completed`` / 进行中 ``tool_input``；
  - ``usage_update`` → ``context``；
  - ``available_commands_update`` → 命令目录（影响 compact 能力）；
  - ``plan`` → 只读 ``plan_delta``；``current_mode_update`` → 更新权限模式；
- 服务端请求 ``session/request_permission`` → ``approval_request``（选项文案中文）；
  ``reply()`` 按 canonical decision 回 ``allow_once`` / ``allow_session`` / ``allow_always`` / ``deny``
  （取消 → ``outcome: cancelled``）；
- ``session/prompt`` 是长请求：``send_user_message`` 异步等待结果，结束时发
  ``turn_completed`` + ``session_state idle``；``interrupt()`` 发 ``session/cancel`` 通知；
- 权限模式：``default`` / ``accept_edits`` / ``dont_ask`` 经 ``session/set_mode``；
  ``yolo`` 只能经子进程环境 ``HERMES_YOLO_MODE=1``（Hermes 在 import 时冻结该变量，运行中不可切换）；
- 模型：``session/new`` 返回 ``models.availableModels/currentModelId``，切换走
  ``session/set_model``（仅空闲）；Hermes 无 effort 切口，``effort`` 仅接受空值；
- 压缩：``compact()`` 经 ``session/prompt`` 发送 ``/compress``（仅空闲），完成后发
  ``compact_boundary``；上下文用量来自 ``usage_update`` 缓存。
"""

from __future__ import annotations

import json
import os
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

import attachments as attachment_payloads
import proc_util
from client_base import (
    ClientError,
    EventSink,
    bound_context_payload,
    error_event,
    normalize_command_list,
    normalize_payload_decision,
)

MAX_LINE_BYTES = 8 * 1024 * 1024
INIT_TIMEOUT_SECONDS = 60.0
RPC_TIMEOUT_SECONDS = 30.0
COMPACT_TIMEOUT_SECONDS = 180.0
GRACEFUL_EXIT_SECONDS = 3.0
PROTOCOL_VERSION = 1
CLIENT_INFO = {"name": "toxlib-agent-panel", "version": "1.0.0"}
YOLO_ENV = "HERMES_YOLO_MODE"

#: agent-panel 暴露的权限模式：ACP 三模式 + yolo（仅子进程环境）。
HERMES_PERMISSION_MODES = ("default", "accept_edits", "dont_ask", "yolo")
ACP_PERMISSION_MODES = frozenset({"default", "accept_edits", "dont_ask"})

#: Hermes request_permission optionId → 中文按钮文案（未列出的回退原始 name）。
PERMISSION_OPTION_LABELS = {
    "allow_once": "允许一次",
    "allow_session": "本会话允许",
    "allow_always": "始终允许",
    "deny": "拒绝",
    "deny_always": "始终拒绝",
}
_DEFAULT_OPTION_IDS = ["allow_once", "allow_session", "allow_always", "deny"]


def _platform_of(platform: Optional[str]) -> str:
    if platform:
        return str(platform)
    return "win32" if os.name == "nt" else "darwin"


def _bin_names(platform: str) -> tuple[str, ...]:
    if platform == "win32":
        return ("hermes-acp.exe", "hermes-acp.cmd", "hermes.exe", "hermes.cmd")
    return ("hermes-acp", "hermes")


def _resolve_default_cli(env: dict[str, str], platform: str) -> str:
    """按 HERMES_HOME/bin → PATH 解析 Hermes CLI（返回存在的文件路径或空串）。"""
    names = _bin_names(platform)
    hermes_home = str(env.get("HERMES_HOME") or "").strip()
    roots: list[Path] = []
    if hermes_home:
        roots.append(Path(hermes_home).expanduser() / "bin")
    for root in roots:
        for name in names:
            candidate = root / name
            if candidate.is_file():
                return str(candidate)
    path_env = str(env.get("PATH") or "")
    if path_env:
        for name in names:
            found = shutil.which(name, path=path_env)
            if found:
                return found
    return ""


def _wrap_cmd(path: str, args: list[str], env: dict[str, str]) -> list[str]:
    if any(bad in path for bad in ('"', "%", "&", "|", "<", ">", "^", "\x00", "\r", "\n")):
        raise ValueError("cmd shim 路径含不安全字符，拒绝经 cmd.exe 启动")
    comspec = str(env.get("ComSpec") or "cmd.exe")
    quoted = f'"{path}"' + (" " + " ".join(args) if args else "")
    return [comspec, "/d", "/s", "/c", quoted]


def build_launch_argv(
    cli_path: str = "",
    *,
    platform: Optional[str] = None,
    env: Optional[dict[str, str]] = None,
) -> list[str]:
    """构造 Hermes ACP 启动 argv（``hermes-acp`` 优先；无则 ``hermes acp``；无 shell 注入）。"""
    plat = _platform_of(platform)
    env_map = dict(os.environ if env is None else env)
    raw = str(cli_path or "").strip()
    if not raw:
        raw = _resolve_default_cli(env_map, plat)
        if not raw:
            raise ValueError("未找到 Hermes CLI（hermes-acp / hermes）；请在设置中填写 cliPath 或安装 Hermes")
    path = Path(raw).expanduser()
    if path.is_dir():
        found = ""
        for name in _bin_names(plat):
            candidate = path / name
            if candidate.is_file():
                found = str(candidate)
                break
        if not found:
            raise ValueError(f"Hermes CLI 目录下未找到可执行文件：{raw}")
        path = Path(found)
    name = path.name.lower()
    target = path
    direct = name.startswith("hermes-acp")
    if not direct:
        # hermes(.exe/.cmd) 入口：同目录存在 hermes-acp 时优先直接跑 ACP 入口。
        siblings = ("hermes-acp.exe", "hermes-acp.cmd") if plat == "win32" else ("hermes-acp",)
        for sibling in siblings:
            candidate = path.parent / sibling
            if candidate.is_file():
                target = candidate
                direct = True
                break
    args = [] if direct else ["acp"]
    target_name = target.name.lower()
    if plat == "win32" and target_name.endswith((".cmd", ".bat")):
        return _wrap_cmd(str(target), args, env_map)
    return [str(target)] + args


def build_env(
    env_extra: Optional[dict[str, str]] = None,
    *,
    permission_mode: str = "yolo",
) -> dict[str, str]:
    """子进程环境：合并 inherit + extra；yolo 经 ``HERMES_YOLO_MODE=1``（其余模式清除继承值）。"""
    env = proc_util.merged_env(env_extra)
    if str(permission_mode or "") == "yolo":
        env[YOLO_ENV] = "1"
    else:
        env.pop(YOLO_ENV, None)
    return env


def hermes_capabilities(agent_capabilities: Any) -> dict[str, bool]:
    """按 initialize 返回的 agentCapabilities 如实声明 context/compact/fork。"""
    caps = agent_capabilities if isinstance(agent_capabilities, dict) else {}
    session_caps = caps.get("sessionCapabilities")
    if not isinstance(session_caps, dict):
        session_caps = caps.get("session_capabilities")
    session_caps = session_caps if isinstance(session_caps, dict) else {}
    fork_adv = session_caps.get("fork")
    return {
        "context": True,
        "compact": True,
        # ACP 用空对象声明能力（fork={} 为真值但 bool({})=False；仅显式 false/null 视为不支持）
        "fork": ("fork" in session_caps) and fork_adv is not False and fork_adv is not None,
    }


def _as_int(value: Any) -> Optional[int]:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def normalize_hermes_models(models_state: Any) -> list[dict[str, Any]]:
    """把 session 响应的 ``models``（SessionModelState）归一为面板模型条目。"""
    state = models_state if isinstance(models_state, dict) else {}
    available = state.get("availableModels")
    if not isinstance(available, list):
        available = state.get("available_models")
    current = str(
        state.get("currentModelId") or state.get("current_model_id") or ""
    ).strip()
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    if not isinstance(available, list):
        return out
    for item in available:
        if not isinstance(item, dict):
            continue
        model_id = str(
            item.get("modelId") or item.get("model_id") or item.get("id") or ""
        ).strip()
        if not model_id or model_id in seen:
            continue
        seen.add(model_id)
        label = str(item.get("name") or model_id)
        out.append(
            {
                "id": model_id,
                "model": model_id,
                "label": label,
                "displayName": label,
                "description": str(item.get("description") or ""),
                "isDefault": model_id == current,
                "supportedReasoningEfforts": [],
                "efforts": [],
            }
        )
    return out


def normalize_hermes_context(
    usage: Any,
    *,
    detail: str = "summary",
    session_id: str = "",
    model: str = "",
    turn_usage: Any = None,
) -> dict[str, Any]:
    """把 ``usage_update``（used/size）归一为统一 context 结构。"""
    detail_s = "full" if detail == "full" else "summary"
    source = usage if isinstance(usage, dict) else {}
    used = _as_int(source.get("used"))
    size = _as_int(source.get("size"))
    if size is not None and size <= 0:
        size = None
    if used is not None and used < 0:
        used = None
    available = used is not None and size is not None
    percentage: Optional[float] = None
    categories: list[dict[str, Any]] = []
    if used is not None:
        if size is not None:
            percentage = round(float(used) / float(size) * 100.0, 1)
            categories.append(
                {"name": "Used context", "tokens": used, "percent": percentage, "kind": "used", "approx": True}
            )
            free = max(0, size - used)
            categories.append(
                {
                    "name": "Free space",
                    "tokens": free,
                    "percent": round(float(free) / float(size) * 100.0, 1),
                    "kind": "free",
                    "approx": True,
                }
            )
        else:
            categories.append({"name": "Used context", "tokens": used, "kind": "used", "approx": True})
    notes = [
        "Hermes 通过 ACP usage_update 报告上下文占用估算（used / size），分类为近似值",
        "无按类上下文拆分 / Memory files / Custom agents 明细",
    ]
    if not source:
        notes.insert(0, "尚未收到 Hermes usage_update 通知，上下文用量不可用")
    elif not available:
        notes.insert(0, "缺少 Hermes usage_update 的 used 或 size，上下文用量不可用")
    result: dict[str, Any] = {
        "provider": "hermes",
        "sessionId": session_id or "",
        "detail": detail_s,
        "available": available,
        "source": "hermes_usage_update",
        "exact": False,
        "model": model or "",
        "usedTokens": used,
        "maxTokens": size,
        "percentage": percentage,
        "categories": categories,
        "memoryFiles": [],
        "agents": [],
        "notes": notes,
    }
    if source:
        result["usage"] = dict(source)
    if isinstance(turn_usage, dict) and turn_usage:
        result["turnUsage"] = dict(turn_usage)
    return bound_context_payload(result)


def normalize_command_list_hermes(raw: Any) -> list[dict[str, Any]]:
    """把 availableCommands（{name, description, input:{hint}}）归一为命令目录。"""
    items: list[dict[str, Any]] = []
    if not isinstance(raw, list):
        return items
    for item in raw:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        entry: dict[str, Any] = {
            "name": name,
            "description": str(item.get("description") or ""),
        }
        inp = item.get("input")
        if isinstance(inp, dict) and isinstance(inp.get("hint"), str) and inp["hint"]:
            entry["argumentHint"] = inp["hint"]
        items.append(entry)
    return normalize_command_list(items)


def _block_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        if isinstance(content.get("text"), str):
            return content["text"]
        if isinstance(content.get("content"), (dict, list, str)):
            return _block_text(content["content"])
        return ""
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            text = _block_text(block)
            if text:
                parts.append(text)
        return "\n".join(parts)
    return ""


def _tool_content_text(content: Any) -> str:
    """把 ACP ToolCall/ToolCallUpdate.content 列表转成纯文本。"""
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        return _tool_content_text([content])
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for block in content:
        if isinstance(block, str):
            if block:
                parts.append(block)
            continue
        if not isinstance(block, dict):
            continue
        btype = str(block.get("type") or "")
        if btype == "content" or "content" in block:
            text = _block_text(block.get("content"))
            if text:
                parts.append(text)
        elif btype == "diff":
            path = str(block.get("path") or "")
            new_text = block.get("newText")
            if isinstance(new_text, str) and new_text:
                parts.append(f"{path}\n{new_text}" if path else new_text)
            elif path:
                parts.append(path)
        elif btype == "terminal":
            tid = block.get("terminalId")
            if tid:
                parts.append(f"[terminal {tid}]")
    return "\n".join(parts)


def _json_or_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        return str(value)


def _option_label(option: dict[str, Any]) -> str:
    option_id = str(option.get("optionId") or option.get("option_id") or option.get("id") or "")
    native = str(option.get("name") or "")
    return PERMISSION_OPTION_LABELS.get(option_id, native or option_id)


class HermesClient:
    provider = "hermes"

    def __init__(
        self,
        *,
        cli_path: str = "",
        cwd: str,
        model: str = "",
        effort: str = "",
        permission_mode: str = "yolo",
        env_extra: Optional[dict[str, str]] = None,
        resume_session_id: str = "",
        fork_session_id: str = "",
        on_event: Optional[Callable[[dict[str, Any]], None]] = None,
        secrets: Any = (),
        platform: Optional[str] = None,
        spawn_fn: Optional[Callable[..., Any]] = None,
        argv_override: Optional[list[str]] = None,
    ) -> None:
        self.cli_path = str(cli_path or "")
        self.cwd = str(cwd or "")
        self.model = str(model or "")
        self.effort = str(effort or "")
        self.permission_mode = str(permission_mode or "yolo")
        if self.permission_mode not in HERMES_PERMISSION_MODES:
            # 构造期不抛（由 sessions 校验）；运行期按合法默认处理避免未知值泄漏
            self.permission_mode = "default"
        self.env_extra = dict(env_extra or {})
        self.resume_session_id = str(resume_session_id or "")
        self.fork_session_id = str(fork_session_id or "")
        self.sink = EventSink(on_event, secrets=secrets)
        self.secrets = tuple(secrets or ())
        self.platform = _platform_of(platform)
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
        self._replaying = False
        self.status = "idle"

        self.native_session_id = ""
        self.acp_session_id = ""
        self.agent_name = ""
        self.version = ""
        self.models: list[dict[str, Any]] = []
        self.commands: list[dict[str, Any]] = []
        self.capabilities: dict[str, bool] = {"context": True, "compact": True, "fork": False}
        self.last_usage: Optional[dict[str, Any]] = None
        self.last_turn_usage: Optional[dict[str, Any]] = None
        self._turn_active = False
        self._tool_names: dict[str, dict[str, str]] = {}

    # ------------------------------------------------------------------ #
    # 启动 / 握手
    # ------------------------------------------------------------------ #
    def start(self, timeout: float = INIT_TIMEOUT_SECONDS) -> dict[str, Any]:
        try:
            if self._argv_override is not None:
                argv = list(self._argv_override)
            else:
                argv = build_launch_argv(
                    self.cli_path, platform=self.platform, env=proc_util.merged_env(self.env_extra)
                )
            env = build_env(self.env_extra, permission_mode=self.permission_mode)
            proc = self._spawn_fn(argv, env=env, cwd=self.cwd or None)
        except (OSError, ValueError) as exc:
            raise ClientError(
                "E_CLIENT_START_FAILED", self.sink.redact(f"无法启动 Hermes ACP：{exc}")
            ) from None
        self._proc = proc
        self.status = "starting"
        self._stdout_thread = threading.Thread(
            target=self._read_stdout, args=(proc,), daemon=True, name="agent-panel-hermes-out"
        )
        self._stderr_thread = threading.Thread(
            target=self._read_stderr, args=(proc,), daemon=True, name="agent-panel-hermes-err"
        )
        self._stdout_thread.start()
        self._stderr_thread.start()
        self.sink.emit({"type": "session_state", "state": "starting", "provider": "hermes"})

        try:
            result = self._request(
                "initialize",
                {
                    "protocolVersion": PROTOCOL_VERSION,
                    "clientCapabilities": {},
                    "clientInfo": CLIENT_INFO,
                },
                timeout=timeout,
            )
        except ClientError as exc:
            self.stop()
            tail = self.sink.redact("\n".join(self._stderr_lines[-5:]), limit=300)
            raise ClientError(
                exc.code,
                exc.message + (f"（stderr: {tail}）" if tail else ""),
                details=exc.details,
                hint=exc.hint,
            ) from None
        init = result if isinstance(result, dict) else {}
        agent_info = init.get("agentInfo") if isinstance(init.get("agentInfo"), dict) else {}
        self.agent_name = str(agent_info.get("name") or "")
        self.version = str(agent_info.get("version") or "")
        self.capabilities = hermes_capabilities(init.get("agentCapabilities"))

        try:
            if self.fork_session_id:
                if not self.capabilities.get("fork"):
                    raise ClientError("E_UNSUPPORTED", "Hermes ACP 未声明 session/fork 能力，无法分叉会话")
                session = self._request(
                    "session/fork",
                    {"cwd": self.cwd, "sessionId": self.fork_session_id, "mcpServers": []},
                    timeout=timeout,
                )
                session = session if isinstance(session, dict) else {}
                if not str(session.get("sessionId") or "").strip():
                    raise ClientError("E_HERMES_FORK_FAILED", "Hermes session/fork 未返回新 sessionId")
            elif self.resume_session_id:
                session = self._load_session(self.resume_session_id, timeout=timeout)
                if not isinstance(session, dict) or not str(session.get("sessionId") or "").strip():
                    # 旧会话不存在 / 无法恢复：回退创建新会话
                    session = self._request(
                        "session/new",
                        {"cwd": self.cwd, "mcpServers": []},
                        timeout=timeout,
                    )
            else:
                session = self._request(
                    "session/new",
                    {"cwd": self.cwd, "mcpServers": []},
                    timeout=timeout,
                )
                session = session if isinstance(session, dict) else {}
            self._apply_session_response(session)
        except ClientError:
            self.stop()
            raise

        self.status = "ready"
        self.sink.emit(self._ready_event())
        return {"models": self.models, "version": self.version, "capabilities": dict(self.capabilities)}

    def _load_session(self, session_id: str, *, timeout: float) -> Any:
        """``session/load``：Hermes 会在响应前用 session/update 回放历史——回放期间抑制通知去重。"""
        self._replaying = True
        try:
            return self._request(
                "session/load",
                {"cwd": self.cwd, "sessionId": session_id, "mcpServers": []},
                timeout=timeout,
            )
        except ClientError:
            return None
        finally:
            self._replaying = False

    def _apply_session_response(self, session: dict[str, Any]) -> None:
        session_id = str(session.get("sessionId") or "").strip()
        self.native_session_id = session_id
        self.acp_session_id = session_id
        models_state = session.get("models")
        self.models = normalize_hermes_models(models_state)
        current_model = ""
        if isinstance(models_state, dict):
            current_model = str(
                models_state.get("currentModelId") or models_state.get("current_model_id") or ""
            ).strip()
        if not self.model and current_model:
            self.model = current_model
        elif not self.model and self.models:
            self.model = self.models[0]["id"]
        if self.model and session_id and current_model and self.model != current_model:
            try:
                self._request(
                    "session/set_model",
                    {"sessionId": session_id, "modelId": self.model},
                    timeout=RPC_TIMEOUT_SECONDS,
                )
            except ClientError:
                # 模型切换失败不阻断启动；保留服务端当前模型
                self.model = current_model
        modes = session.get("modes") if isinstance(session.get("modes"), dict) else None
        current_mode = ""
        if modes is not None:
            current_mode = str(modes.get("currentModeId") or modes.get("current_mode_id") or "").strip()
        if (
            session_id
            and self.permission_mode in ACP_PERMISSION_MODES
            and current_mode
            and current_mode != self.permission_mode
        ):
            try:
                self._request(
                    "session/set_mode",
                    {"sessionId": session_id, "modeId": self.permission_mode},
                    timeout=RPC_TIMEOUT_SECONDS,
                )
            except ClientError:
                pass

    def _ready_event(self) -> dict[str, Any]:
        return {
            "type": "session_state",
            "state": "ready",
            "provider": "hermes",
            "sessionId": self.native_session_id or None,
            "model": self.model,
            "models": list(self.models),
            "version": self.version,
            "permissionMode": self.permission_mode,
            "commands": list(self.commands),
            "capabilities": dict(self.capabilities),
        }

    # ------------------------------------------------------------------ #
    # 发送 / 请求
    # ------------------------------------------------------------------ #
    def _send(self, frame: dict[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None:
            raise ClientError("E_CLIENT_NOT_RUNNING", "Hermes ACP 未运行")
        payload = (json.dumps(frame, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        try:
            with self._write_lock:
                proc.stdin.write(payload)
                proc.stdin.flush()
        except (OSError, ValueError) as exc:
            raise ClientError("E_CLIENT_NOT_RUNNING", self.sink.redact(f"写入 Hermes stdin 失败：{exc}")) from None

    def _notify(self, method: str, params: Optional[dict[str, Any]] = None) -> None:
        frame: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            frame["params"] = params
        self._send(frame)

    def _next_rpc_id(self) -> int:
        with self._lock:
            self._rpc_seq += 1
            return self._rpc_seq

    def _request(
        self,
        method: str,
        params: Optional[dict[str, Any]] = None,
        *,
        timeout: float = RPC_TIMEOUT_SECONDS,
    ) -> Any:
        request_id = self._next_rpc_id()
        waiter: dict[str, Any] = {
            "event": threading.Event(),
            "result": None,
            "error": None,
            "callback": None,
        }
        with self._lock:
            self._pending_rpc[request_id] = waiter
        try:
            self._send(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "method": method,
                    "params": params if params is not None else {},
                }
            )
        except ClientError:
            with self._lock:
                self._pending_rpc.pop(request_id, None)
            raise
        if not waiter["event"].wait(timeout):
            with self._lock:
                self._pending_rpc.pop(request_id, None)
            raise ClientError("E_HERMES_RPC_TIMEOUT", f"Hermes {method} 请求超时（{int(timeout)}s）")
        if waiter["error"] is not None:
            self._raise_rpc_error(method, waiter["error"])
        return waiter["result"]

    def _raise_rpc_error(self, method: str, error: Any) -> None:
        err = error if isinstance(error, dict) else {}
        code = int(err.get("code") or 0) if isinstance(err.get("code"), (int, float)) else 0
        message = self.sink.redact(str(err.get("message") or "Hermes RPC error"), limit=300)
        if code == -32601:
            raise ClientError("E_UNSUPPORTED", f"Hermes 不支持方法 {method}：{message}", details={"method": method})
        raise ClientError(
            "E_HERMES_RPC_ERROR",
            f"Hermes {method} 失败：{message}",
            details={"method": method, "code": code},
        )

    def _request_async(
        self,
        method: str,
        params: Optional[dict[str, Any]],
        callback: Callable[[Any, Any], None],
    ) -> int:
        request_id = self._next_rpc_id()
        waiter: dict[str, Any] = {
            "event": None,
            "result": None,
            "error": None,
            "callback": callback,
        }
        with self._lock:
            self._pending_rpc[request_id] = waiter
        try:
            self._send(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "method": method,
                    "params": params if params is not None else {},
                }
            )
        except ClientError:
            with self._lock:
                self._pending_rpc.pop(request_id, None)
            raise
        return request_id

    def _send_response(self, request_id: Any, result: dict[str, Any]) -> None:
        self._send({"jsonrpc": "2.0", "id": request_id, "result": result})

    def _send_error(self, request_id: Any, code: int, message: str) -> None:
        self._send(
            {"jsonrpc": "2.0", "id": request_id, "error": {"code": int(code), "message": str(message)}}
        )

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
                        self.sink.emit(error_event("E_HERMES_PROTOCOL", "Hermes 单行输出超过上限", secrets=self.secrets))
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
                                "E_HERMES_PROTOCOL",
                                f"Hermes 输出不是合法 JSON：{self.sink.redact(text, limit=120)}",
                                secrets=self.secrets,
                            )
                        )
                        continue
                    if isinstance(frame, dict):
                        try:
                            self._handle_frame(frame)
                        except Exception as exc:  # noqa: BLE001
                            self.sink.emit(
                                error_event("E_HERMES_PROTOCOL", f"处理 Hermes 帧失败：{exc}", secrets=self.secrets)
                            )
            rc = proc.wait()
            if not self._stopping and not self._closed:
                tail = self.sink.redact("\n".join(self._stderr_lines[-5:]), limit=300)
                self.status = "error"
                self._fail_pending("Hermes ACP 已退出")
                self.sink.emit(
                    error_event(
                        "E_HERMES_EXITED",
                        f"Hermes ACP 已退出（exit {rc}）" + (f"：{tail}" if tail else ""),
                        secrets=self.secrets,
                    )
                )
                self.sink.emit(
                    {
                        "type": "session_state",
                        "state": "error",
                        "provider": "hermes",
                        "sessionId": self.native_session_id or None,
                    }
                )
        except Exception as exc:  # noqa: BLE001
            if not self._stopping and not self._closed:
                self.sink.emit(
                    error_event("E_HERMES_PROTOCOL", f"读取 Hermes 输出失败：{exc}", secrets=self.secrets)
                )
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

    def _fail_pending(self, reason: str) -> None:
        with self._lock:
            pending = list(self._pending_rpc.items())
            self._pending_rpc.clear()
        callbacks: list[tuple[Callable[[Any, Any], None], dict[str, Any]]] = []
        for _rid, waiter in pending:
            callback = waiter.get("callback")
            if callable(callback):
                callbacks.append((callback, {"code": -32000, "message": reason}))
            else:
                waiter["error"] = {"code": -32000, "message": reason}
                event = waiter.get("event")
                if event is not None:
                    event.set()
        for callback, error in callbacks:
            try:
                callback(None, error)
            except Exception:  # noqa: BLE001
                pass

    # ------------------------------------------------------------------ #
    # 帧分派
    # ------------------------------------------------------------------ #
    def _handle_frame(self, frame: dict[str, Any]) -> None:
        has_id = "id" in frame and frame.get("id") is not None
        method = frame.get("method")
        if has_id and isinstance(method, str):
            self._handle_server_request(
                frame["id"], method, frame.get("params") if isinstance(frame.get("params"), dict) else {}
            )
            return
        if has_id and ("result" in frame or "error" in frame):
            with self._lock:
                waiter = self._pending_rpc.pop(frame["id"], None)
            if waiter is None:
                return
            error = frame.get("error") if "error" in frame and frame.get("error") is not None else None
            result = frame.get("result")
            callback = waiter.get("callback")
            if callable(callback):
                try:
                    callback(result, error)
                except Exception as exc:  # noqa: BLE001
                    self.sink.emit(
                        error_event("E_HERMES_PROTOCOL", f"处理 Hermes 响应回调失败：{exc}", secrets=self.secrets)
                    )
                return
            if error is not None:
                waiter["error"] = error
            else:
                waiter["result"] = result
            event = waiter.get("event")
            if event is not None:
                event.set()
            return
        if isinstance(method, str):
            self._handle_notification(method, frame.get("params") if isinstance(frame.get("params"), dict) else {})

    # ------------------------------------------------------------------ #
    # 服务端请求 → 交互
    # ------------------------------------------------------------------ #
    def _new_interaction(self, entry: dict[str, Any]) -> str:
        with self._lock:
            self._interaction_seq += 1
            interaction_id = f"hermes-int-{self._interaction_seq}"
            entry["interactionId"] = interaction_id
            self._pending_interactions[interaction_id] = entry
            return interaction_id

    def _handle_server_request(self, request_id: Any, method: str, params: dict[str, Any]) -> None:
        if method == "session/request_permission":
            tool_call = params.get("toolCall") if isinstance(params.get("toolCall"), dict) else {}
            raw_options = params.get("options") if isinstance(params.get("options"), list) else []
            options: list[dict[str, Any]] = []
            option_ids: list[str] = []
            for item in raw_options:
                if not isinstance(item, dict):
                    continue
                oid = str(item.get("optionId") or item.get("option_id") or item.get("id") or "").strip()
                if not oid:
                    continue
                option_ids.append(oid)
                options.append(
                    {
                        "optionId": oid,
                        "id": oid,
                        "kind": str(item.get("kind") or ""),
                        "name": _option_label(item),
                        "label": _option_label(item),
                    }
                )
            entry = {
                "requestId": request_id,
                "method": method,
                "kind": "approval",
                "optionIds": list(option_ids),
            }
            interaction_id = self._new_interaction(entry)
            title = str(tool_call.get("title") or "")
            kind = str(tool_call.get("kind") or "")
            raw_input = tool_call.get("rawInput")
            if raw_input is None:
                raw_input = tool_call.get("raw_input")
            content_text = _tool_content_text(tool_call.get("content"))
            input_data: dict[str, Any] = {}
            if isinstance(raw_input, dict):
                input_data.update(raw_input)
            elif raw_input is not None:
                input_data["rawInput"] = raw_input
            if title:
                input_data.setdefault("title", title)
            if kind:
                input_data.setdefault("kind", kind)
            if content_text and "content" not in input_data:
                input_data["content"] = content_text
            description = content_text or title or "Hermes 请求审批"
            event: dict[str, Any] = {
                "type": "approval_request",
                "provider": "hermes",
                "interactionId": interaction_id,
                "kind": kind or "approval",
                "toolName": title or kind or "tool",
                "name": title or kind or "tool",
                "title": title,
                "input": input_data,
                "description": description,
                "decisionReason": description,
                "options": options,
                "decisionOptions": option_ids or list(_DEFAULT_OPTION_IDS),
                "toolCallId": str(tool_call.get("toolCallId") or tool_call.get("tool_call_id") or ""),
            }
            self.sink.emit(event)
            return
        self._send_error(request_id, -32601, f"Unsupported server request: {method}")

    @staticmethod
    def _pick_option(option_ids: list[str], canonical: str) -> str:
        ids = [str(item) for item in option_ids]
        if canonical == "allow":
            for candidate in ("allow_once",):
                if candidate in ids:
                    return candidate
            for candidate in ids:
                if candidate.startswith("allow"):
                    return candidate
            return ""
        if canonical == "allow_always":
            # agent-panel 的 allow_always 语义为「本会话」→ 优先 allow_session
            for candidate in ("allow_session", "allow_always"):
                if candidate in ids:
                    return candidate
            for candidate in ids:
                if candidate.startswith("allow"):
                    return candidate
            return ""
        if canonical == "deny":
            for candidate in ("deny", "deny_always"):
                if candidate in ids:
                    return candidate
            for candidate in ids:
                if candidate.startswith("deny"):
                    return candidate
            return ""
        return ""

    def reply(self, interaction_id: str, payload: Optional[dict[str, Any]] = None) -> bool:
        payload = payload if isinstance(payload, dict) else {}
        with self._lock:
            entry = self._pending_interactions.pop(str(interaction_id), None)
        if entry is None:
            return False
        request_id = entry.get("requestId")
        canonical = normalize_payload_decision(payload, default="deny", provider="hermes")
        if canonical == "cancel":
            result: dict[str, Any] = {"outcome": {"outcome": "cancelled"}}
        else:
            option_ids = entry.get("optionIds") if isinstance(entry.get("optionIds"), list) else []
            chosen = self._pick_option(option_ids, canonical)
            if chosen:
                result = {"outcome": {"outcome": "selected", "optionId": chosen}}
            else:
                result = {"outcome": {"outcome": "cancelled"}}
        try:
            self._send_response(request_id, result)
        except ClientError:
            return False
        return True

    # ------------------------------------------------------------------ #
    # 通知（session/update）
    # ------------------------------------------------------------------ #
    def _handle_notification(self, method: str, params: dict[str, Any]) -> None:
        if method == "session/update":
            if self._replaying:
                return
            self._handle_session_update(params)
        # 未知通知容忍（不抛错、不中断连接）

    def _handle_session_update(self, params: dict[str, Any]) -> None:
        update = params.get("update") if isinstance(params.get("update"), dict) else {}
        if not update:
            return
        sid = str(params.get("sessionId") or params.get("session_id") or "")
        if self.native_session_id and sid and sid != self.native_session_id:
            return
        kind = str(update.get("sessionUpdate") or update.get("session_update") or update.get("type") or "")
        if kind == "agent_message_chunk":
            text = _block_text(update.get("content"))
            if text:
                event: dict[str, Any] = {"type": "text_delta", "text": text}
                if update.get("messageId") or update.get("message_id"):
                    event["messageId"] = str(update.get("messageId") or update.get("message_id"))
                self.sink.emit(event)
            return
        if kind == "agent_thought_chunk":
            text = _block_text(update.get("content"))
            if text:
                event = {"type": "thinking_delta", "text": text, "channel": "thinking"}
                if update.get("messageId") or update.get("message_id"):
                    event["messageId"] = str(update.get("messageId") or update.get("message_id"))
                self.sink.emit(event)
            return
        if kind == "user_message_chunk":
            return
        if kind == "tool_call":
            self._handle_tool_call(update)
            return
        if kind == "tool_call_update":
            self._handle_tool_call_update(update)
            return
        if kind == "usage_update":
            self._handle_usage_update(update)
            return
        if kind == "available_commands_update":
            raw = update.get("availableCommands")
            if raw is None:
                raw = update.get("available_commands")
            self.commands = normalize_command_list_hermes(raw)
            names = {str(item.get("name") or "") for item in self.commands if isinstance(item, dict)}
            if names:
                self.capabilities["compact"] = "compress" in names
            if self.native_session_id and not self._turn_active and self.status == "ready":
                self.sink.emit(self._ready_event())
            return
        if kind == "current_mode_update":
            mode_id = str(update.get("currentModeId") or update.get("current_mode_id") or "").strip()
            if mode_id:
                self.permission_mode = mode_id
                self.sink.emit(
                    {
                        "type": "session_updated",
                        "provider": "hermes",
                        "permissionMode": mode_id,
                        "model": self.model,
                        "effort": "",
                    }
                )
            return
        if kind == "plan":
            self._handle_plan(update)
            return
        if kind == "session_info_update":
            title = update.get("title")
            if isinstance(title, str) and title.strip() and self.native_session_id:
                self.sink.emit(
                    {
                        "type": "session_updated",
                        "provider": "hermes",
                        "title": title.strip(),
                        "model": self.model,
                        "effort": "",
                        "permissionMode": self.permission_mode,
                    }
                )
            return
        # config_option_update 等未消费的通知容忍

    def _tool_name(self, update: dict[str, Any]) -> tuple[str, dict[str, str]]:
        tool_call_id = str(update.get("toolCallId") or update.get("tool_call_id") or "")
        known = self._tool_names.get(tool_call_id) if tool_call_id else None
        title = str(update.get("title") or (known or {}).get("title") or "")
        kind = str(update.get("kind") or (known or {}).get("kind") or "")
        name = str(title or kind or (known or {}).get("name") or "tool")
        if tool_call_id:
            self._tool_names[tool_call_id] = {"title": title, "kind": kind, "name": name}
            if len(self._tool_names) > 256:
                for stale in list(self._tool_names)[:64]:
                    self._tool_names.pop(stale, None)
        return name, {"toolCallId": tool_call_id, "title": title, "kind": kind}

    def _handle_tool_call(self, update: dict[str, Any]) -> None:
        name, meta = self._tool_name(update)
        raw_input = update.get("rawInput")
        if raw_input is None:
            raw_input = update.get("raw_input")
        content_text = _tool_content_text(update.get("content"))
        input_data: dict[str, Any] = {}
        if isinstance(raw_input, dict):
            input_data.update(raw_input)
        elif raw_input is not None:
            input_data["rawInput"] = raw_input
        if meta["title"]:
            input_data.setdefault("title", meta["title"])
        if meta["kind"]:
            input_data.setdefault("kind", meta["kind"])
        if content_text and "content" not in input_data:
            input_data["content"] = content_text
        self.sink.emit(
            {
                "type": "tool_started",
                "provider": "hermes",
                "toolUseId": meta["toolCallId"],
                "toolCallId": meta["toolCallId"],
                "toolName": name,
                "name": name,
                "title": meta["title"],
                "kind": meta["kind"],
                "input": input_data,
                "status": str(update.get("status") or "running"),
            }
        )

    def _handle_tool_call_update(self, update: dict[str, Any]) -> None:
        name, meta = self._tool_name(update)
        status = str(update.get("status") or "").lower()
        content_text = _tool_content_text(update.get("content"))
        raw_output = update.get("rawOutput")
        if raw_output is None:
            raw_output = update.get("raw_output")
        raw_input = update.get("rawInput")
        if raw_input is None:
            raw_input = update.get("raw_input")
        if status in ("completed", "failed"):
            content = content_text or _json_or_text(raw_output)
            self.sink.emit(
                {
                    "type": "tool_completed",
                    "provider": "hermes",
                    "toolUseId": meta["toolCallId"],
                    "toolCallId": meta["toolCallId"],
                    "toolName": name,
                    "name": name,
                    "content": content,
                    "isError": status == "failed",
                    "status": status,
                }
            )
            return
        text = content_text or _json_or_text(raw_output) or _json_or_text(raw_input)
        if not text and not meta["title"]:
            return
        self.sink.emit(
            {
                "type": "tool_input",
                "provider": "hermes",
                "toolUseId": meta["toolCallId"],
                "toolCallId": meta["toolCallId"],
                "toolName": name,
                "name": name,
                "text": text or meta["title"],
                "channel": "output",
                "partial": False,
            }
        )

    def _handle_usage_update(self, update: dict[str, Any]) -> None:
        usage: dict[str, Any] = {}
        used = _as_int(update.get("used"))
        size = _as_int(update.get("size"))
        if used is not None:
            usage["used"] = used
        if size is not None:
            usage["size"] = size
        if isinstance(update.get("cost"), dict):
            usage["cost"] = update["cost"]
        self.last_usage = usage
        snapshot = normalize_hermes_context(
            self.last_usage,
            detail="summary",
            session_id=self.native_session_id,
            model=self.model,
            turn_usage=self.last_turn_usage,
        )
        event: dict[str, Any] = {
            "type": "context",
            "provider": "hermes",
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
        if isinstance(snapshot.get("turnUsage"), dict):
            event["turnUsage"] = snapshot["turnUsage"]
        self.sink.emit(event)

    def _handle_plan(self, update: dict[str, Any]) -> None:
        entries = update.get("entries") if isinstance(update.get("entries"), list) else []
        lines: list[str] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            content = str(entry.get("content") or "").strip()
            if not content:
                continue
            status = str(entry.get("status") or "pending")
            mark = {"completed": "[x]", "in_progress": "[~]", "pending": "[ ]"}.get(status, "[ ]")
            lines.append(f"{mark} {content}")
        if not lines:
            return
        self.sink.emit(
            {
                "type": "plan_delta",
                "provider": "hermes",
                "text": "\n".join(lines),
                "itemId": "hermes-plan",
                "channel": "plan",
                "final": True,
            }
        )

    # ------------------------------------------------------------------ #
    # 用户消息 / 中断 / 更新 / 上下文 / 压缩
    # ------------------------------------------------------------------ #
    def send_user_message(
        self,
        text: str,
        mode: str = "queue",
        attachments: Optional[list[dict[str, Any]]] = None,
    ) -> dict[str, Any]:
        if not isinstance(text, str) or not text.strip():
            raise ClientError("E_USAGE", "消息内容不能为空")
        if not self.is_alive():
            raise ClientError("E_CLIENT_NOT_RUNNING", "Hermes ACP 未运行")
        if not self.native_session_id:
            raise ClientError("E_SESSION_NOT_READY", "Hermes 会话尚未建立")
        records = list(attachments or [])
        blocks = attachment_payloads.hermes_prompt_content(text, records)
        if mode == "steer" and self._turn_active and not records:
            blocks = [{"type": "text", "text": "/steer " + text}]
        with self._lock:
            primary = not self._turn_active
            if primary:
                self._turn_active = True
        if primary:
            self.status = "running"
            self.sink.emit(
                {
                    "type": "session_state",
                    "state": "running",
                    "provider": "hermes",
                    "sessionId": self.native_session_id or None,
                    "model": self.model,
                }
            )

        def _on_result(result: Any, error: Any) -> None:
            self._on_prompt_result(result, error, primary=primary)

        try:
            self._request_async(
                "session/prompt",
                {"sessionId": self.native_session_id, "prompt": blocks},
                _on_result,
            )
        except ClientError:
            if primary:
                with self._lock:
                    self._turn_active = False
                self.status = "ready"
            raise
        return {
            "accepted": True,
            "sessionId": self.native_session_id,
            "mode": mode,
            "queued": not primary,
        }

    def _on_prompt_result(self, result: Any, error: Any, *, primary: bool) -> None:
        if error is not None:
            err = error if isinstance(error, dict) else {}
            message = self.sink.redact(str(err.get("message") or "Hermes 处理消息失败"), limit=300)
            self.sink.emit(error_event("E_HERMES_PROMPT_FAILED", f"Hermes 处理消息失败：{message}", secrets=self.secrets))
            if primary:
                with self._lock:
                    self._turn_active = False
                self.status = "idle"
                self.sink.emit(
                    {
                        "type": "turn_completed",
                        "provider": "hermes",
                        "sessionId": self.native_session_id or None,
                        "status": "failed",
                        "stopReason": "error",
                        "isError": True,
                    }
                )
                self.sink.emit(
                    {
                        "type": "session_state",
                        "state": "idle",
                        "provider": "hermes",
                        "sessionId": self.native_session_id or None,
                        "model": self.model,
                    }
                )
            return
        body = result if isinstance(result, dict) else {}
        stop_reason = str(body.get("stopReason") or body.get("stop_reason") or "end_turn")
        usage = body.get("usage")
        if isinstance(usage, dict):
            self.last_turn_usage = dict(usage)
        if not primary:
            # 运行中发送的附加 prompt（Hermes 吸收/排队）不影响主轮结束
            return
        cancelled = stop_reason in ("cancelled", "canceled", "interrupted")
        if cancelled:
            status = "interrupted"
        elif stop_reason == "end_turn":
            status = "completed"
        else:
            status = stop_reason or "completed"
        is_error = cancelled or stop_reason not in ("end_turn",)
        with self._lock:
            self._turn_active = False
        self.status = "idle"
        turn_event: dict[str, Any] = {
            "type": "turn_completed",
            "provider": "hermes",
            "sessionId": self.native_session_id or None,
            "status": status,
            "stopReason": stop_reason,
            "isError": is_error,
        }
        self.sink.emit(turn_event)
        self.sink.emit(
            {
                "type": "session_state",
                "state": "idle",
                "provider": "hermes",
                "sessionId": self.native_session_id or None,
                "model": self.model,
            }
        )

    def interrupt(self) -> bool:
        if not self.native_session_id or not self.is_alive():
            return False
        try:
            self._notify("session/cancel", {"sessionId": self.native_session_id})
            return True
        except ClientError:
            return False

    def update_session(self, updates: dict[str, str]) -> dict[str, str]:
        """把 model / effort / permissionMode 应用到当前 Hermes 会话。"""
        if not self.is_alive():
            raise ClientError("E_CLIENT_NOT_RUNNING", "Hermes ACP 未运行")
        applied: dict[str, str] = {}
        new_model = self.model
        new_effort = self.effort
        new_mode = self.permission_mode
        if "effort" in updates:
            new_effort = str(updates.get("effort") or "").strip()
            if new_effort:
                raise ClientError(
                    "E_USAGE", "Hermes 不支持 effort（ACP 无推理强度切换）", details={"provider": "hermes"}
                )
        if "model" in updates:
            new_model = str(updates.get("model") or "").strip()
        if "permissionMode" in updates:
            new_mode = str(updates.get("permissionMode") or "").strip()
            if new_mode not in HERMES_PERMISSION_MODES:
                raise ClientError(
                    "E_USAGE",
                    f"Hermes 不支持 permissionMode={new_mode!r}",
                    hint=f"允许值：{', '.join(HERMES_PERMISSION_MODES)}",
                )
        # 先校验运行态限制，再发 RPC
        if "permissionMode" in updates and new_mode != self.permission_mode:
            if new_mode == "yolo" or self.permission_mode == "yolo":
                raise ClientError(
                    "E_UNSUPPORTED",
                    "Hermes 的 yolo 仅经子进程环境 HERMES_YOLO_MODE 生效，运行中会话不能切换到/离开 yolo；请新建会话",
                    details={"current": self.permission_mode, "requested": new_mode},
                )
        if "model" in updates and new_model and new_model != self.model:
            if self._turn_active:
                raise ClientError("E_SESSION_BUSY", "Hermes 仅空闲时允许切换模型；请等待当前轮结束或先中断")
            if not self.native_session_id:
                raise ClientError("E_SESSION_NOT_READY", "Hermes 会话尚未建立")
            self._request(
                "session/set_model",
                {"sessionId": self.native_session_id, "modelId": new_model},
                timeout=RPC_TIMEOUT_SECONDS,
            )
        if "model" in updates:
            self.model = new_model
            applied["model"] = new_model
        if "effort" in updates:
            self.effort = new_effort
            applied["effort"] = new_effort
        if "permissionMode" in updates:
            if new_mode != self.permission_mode:
                if not self.native_session_id:
                    raise ClientError("E_SESSION_NOT_READY", "Hermes 会话尚未建立")
                self._request(
                    "session/set_mode",
                    {"sessionId": self.native_session_id, "modeId": new_mode},
                    timeout=RPC_TIMEOUT_SECONDS,
                )
            self.permission_mode = new_mode
            applied["permissionMode"] = new_mode
        return applied

    def get_context_usage(self, detail: str = "summary") -> dict[str, Any]:
        detail_s = str(detail or "summary").strip().lower() or "summary"
        if detail_s not in ("summary", "full"):
            raise ClientError("E_USAGE", "detail 只允许 summary / full")
        if not self.capabilities.get("context"):
            raise ClientError("E_UNSUPPORTED", "Hermes 当前不支持上下文用量")
        return normalize_hermes_context(
            self.last_usage,
            detail=detail_s,
            session_id=self.native_session_id,
            model=self.model,
            turn_usage=self.last_turn_usage,
        )

    def compact(self) -> dict[str, Any]:
        if not self.capabilities.get("compact"):
            raise ClientError("E_UNSUPPORTED", "Hermes 当前不支持手动压缩上下文")
        if not self.is_alive():
            raise ClientError("E_CLIENT_NOT_RUNNING", "Hermes ACP 未运行")
        if not self.native_session_id:
            raise ClientError("E_SESSION_NOT_READY", "Hermes 会话尚未建立")
        with self._lock:
            busy = self._turn_active
        if busy:
            raise ClientError("E_SESSION_BUSY", "Hermes 会话正在运行，空闲后才能压缩上下文")
        try:
            result = self._request(
                "session/prompt",
                {
                    "sessionId": self.native_session_id,
                    "prompt": [{"type": "text", "text": "/compress"}],
                },
                timeout=COMPACT_TIMEOUT_SECONDS,
            )
        except ClientError as exc:
            raise ClientError(
                "E_HERMES_COMPACT_FAILED",
                f"Hermes /compress 失败：{exc.message}",
                details=exc.details,
            ) from None
        body = result if isinstance(result, dict) else {}
        stop_reason = str(body.get("stopReason") or body.get("stop_reason") or "end_turn")
        if stop_reason not in ("end_turn",):
            raise ClientError(
                "E_HERMES_COMPACT_FAILED",
                f"Hermes /compress 未正常完成（stopReason={stop_reason}）",
            )
        self.sink.emit(
            {
                "type": "compact_boundary",
                "provider": "hermes",
                "trigger": "manual",
                "sessionId": self.native_session_id or None,
            }
        )
        return {"accepted": True, "sessionId": self.native_session_id, "trigger": "manual"}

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
            self._turn_active = False
        self.sink.emit(
            {
                "type": "session_state",
                "state": "stopped",
                "provider": "hermes",
                "sessionId": self.native_session_id or None,
            }
        )

    def is_alive(self) -> bool:
        proc = self._proc
        return bool(proc is not None and proc.poll() is None)


__all__ = [
    "HermesClient",
    "HERMES_PERMISSION_MODES",
    "ACP_PERMISSION_MODES",
    "PERMISSION_OPTION_LABELS",
    "build_launch_argv",
    "build_env",
    "hermes_capabilities",
    "normalize_hermes_models",
    "normalize_hermes_context",
    "normalize_command_list_hermes",
]
