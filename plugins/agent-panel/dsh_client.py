"""DeepSeek Harness (dsh) 0.3.0-rc.4 协议客户端（agent-panel，1.6.0）。

运行形态固定为 npm 全局安装的 ``@deepseek-ai/dsh@0.3.0-rc.4``（Desktop / DSH NEXT 仅只读
共存，不作运行形态）：

    node lib/bin.js --profile web --patch <temp patch> --no-open --port 0

- 启动后从 stdout/stderr 捕获 token URL，并严格校验 ``http://127.0.0.1|::1:<port>/?token=...``
  （无 userinfo、path 为 /、token 合法）；GET 换 cookie（不走代理、不跟随重定向）；
- 最小 RFC6455 WS 连接 ``/api/remote.mux``：``open`` 订阅 ``$events`` → 等 ``ready{clientId}``；
  审批/问答以 ``waterfall`` 帧到达，``reply()`` 发 ``$events/result {clientId,eventId,outcome}``；
- HTTP RPC：``POST /api/<method>`` 信封 ``{type:'client-request', rpcId, method, payload:{args}}``，
  响应 ``{type:'server-response', rpcId, result:{ok, value|error}}``；只访问回环；
- 会话：``session/create {request:{cwd}}`` → 权限 ``commands/execute '/permission <native>'`` →
  WS ``session/follow`` 订阅事件/assistant-stream → 模型目录先 ``models/catalog``（0.3），
  404 回退 ``session/modelCatalog``（0.2）→ ``session/prompt`` / ``session/cancel``。
- 事件归一化到统一形状（text_delta/thinking_delta/tool_started/tool_input/tool_completed/
  approval_request/question_request/turn_completed/session_state/error）。
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import urllib.parse
import uuid
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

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
from dsh_ws import WSClient, WSClosedError, WSError, WSTimeoutError

DSH_VERSION_PIN = "0.3.0-rc.4"
DSH_PERMISSION_PRESETS = {
    "normal": "workspace-write",
    "yolo": "danger-full-access",
    "read-only": "read-only",
}
STARTUP_TIMEOUT_SECONDS = 30.0
GRACEFUL_EXIT_SECONDS = 3.0
MAX_RESPONSE_BYTES = 32 * 1024 * 1024
TOKEN_BUFFER_LIMIT = 16384
TOKEN_URL_RE = re.compile(r"https?://[^\s\"'<>]+\?token=[A-Za-z0-9_%.-]+(?=$|[\s\"'<>])")
TOKEN_RE = re.compile(r"^[A-Za-z0-9_%.-]+$")
METHOD_RE = re.compile(r"^[A-Za-z0-9_$-]+/[A-Za-z0-9_$-]+$")
PATCH_DISABLED_IDS = ("config-editor", "settings", "hmr", "session-title-llm")
#: 兼容插件行 id 与模块名（对齐 Claudian DeepSeekCompatibility.ts）。
COMPAT_PLUGIN_ID = "claudian-compatibility"
#: 生成的 chat preset（dsh-agent-preset 声明行 id / 会话记录的 preset identity）。
AGENT_PANEL_PRESET_ROW_ID = "preset-agent-panel"
AGENT_PANEL_PRESET_ID = "agent-panel"
COMPAT_MODULE_FILENAME = "claudian-compatibility.mjs"
CODE_MODE_FILENAME = "code-mode"
PROMPT_DIRNAME = "prompts"
PATCH_FILENAME = "agent-panel.patch.json"
_RESERVED_PRESET_ROW_IDS = frozenset(
    {
        COMPAT_PLUGIN_ID,
        "persona",
        "agent-instructions",
        "time-context",
        "tool-fs",
        "tool-fs-search",
        "skill-filesystem",
        "tool-skill",
        "tool-pwsh",
        "tool-bash",
        "tool-jobs",
        "tool-subagent-control",
        "tool-subagent",
        "tool-subagent-fork",
        "tool-ask-user",
        "compaction",
        "compaction-basic",
        "command-compact",
        "compaction-tool-result-pruner",
        "tool-web",
    }
)

#: 原生 Cordis 兼容插件（对齐 Claudian DeepSeekCompatibility.ts）：
#: - config.promptDirectory：按会话读 ``sha256(sessionId).txt`` 作为 persona 段（子代理回落父会话）；
#: - config.codeModeFile：每次 agent 创建 / 进入 running 时读取，切 tools.presentAs 或执行器/注册表插件；
#: - config.listAgents：为 true 时挂载 subagent-control 的 list_agents（版差异可选，失败不阻断 preset）。
COMPATIBILITY_SOURCE = r"""import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

export const name = 'claudian-compatibility';
export const inject = ['systemPrompt', 'tools', 'sessionProjections', 'agents', 'loader'];

export function apply(ctx, config) {
  if (typeof config?.promptDirectory !== 'string' || !config.promptDirectory) {
    throw new TypeError('claudian-compatibility requires a promptDirectory.');
  }
  // Claudian writes one prompt per claimed native session; a session without its own (a subagent) runs on its parent's.
  const own = id => {
    try {
      return readFileSync(join(config.promptDirectory, createHash('sha256').update(id).digest('hex') + '.txt'), 'utf8');
    } catch {
      return undefined;
    }
  };
  const turnPrompts = new Map();
  const prompt = context => {
    const session = context?.agent?.session;
    if (!session) return '';
    const turn = (typeof ctx.agents.turnBoundaryOf === 'function'
      ? ctx.agents.turnBoundaryOf(session)
      : ctx.sessionProjections.stateOf(session, 'turnBoundary'))?.lastTurn;
    const current = turnPrompts.get(session.id);
    if (current && turn !== undefined && current.turn === turn) return current.text;
    const parent = session.header?.parentSession;
    const text = own(session.id) ?? (parent === undefined ? undefined : turnPrompts.get(parent)?.text) ?? '';
    turnPrompts.set(session.id, { turn, text });
    return text;
  };
  for (const [name, order, text] of [
    ['deployment:persona-prefix', 'DEPLOYMENT_PERSONA_PREFIX', prompt],
    ['deployment:persona-suffix', 'DEPLOYMENT_PERSONA_SUFFIX', ''],
    ['harness:identity', 'HARNESS_IDENTITY', ''],
    ['harness:source', 'HARNESS_SOURCE', ''],
    ['app:web-surface', 'WEB_SURFACE', ''],
    ['ui:deliverable-file-references', 'DELIVERABLE_FILE_REFERENCES', ''],
  ]) {
    ctx.effect(() => ctx.systemPrompt.section({
      name,
      order: ctx.systemPrompt.getSectionOrder(order),
      text,
      interpolate: false,
      complete: false,
    }), 'claudian.compatibility.section()');
  }
  return Promise.all([
    config.listAgents === true && mountListAgents(ctx),
    presentTools(ctx, config),
  ]).then(() => undefined);
}

async function mountListAgents(ctx) {
  let listAgents;
  try {
    listAgents = await ctx.loader.import('@deepseek-ai/dsh-tool-subagent-control/list-agents');
  } catch (error) {
    // dsh releases differ on where list_agents lives; an absent optional export must not fail the chat preset.
    if (error?.code === 'ERR_PACKAGE_PATH_NOT_EXPORTED' || error?.code === 'ERR_MODULE_NOT_FOUND') return;
    throw error;
  }
  if (listAgents) ctx.plugin(listAgents);
}

// Each agent reaches tools directly ('native') or through run_code programs ('both'). dsh 0.2.2 exposes
// tools.presentAs(); older builds mount executor plugins, and newer builds expose scoped tool-registry roots.
async function presentTools(ctx, config) {
  const usePresentAs = typeof ctx.tools?.presentAs === 'function';
  let executors;
  if (!usePresentAs) {
    const load = async specifier => {
      try {
        return await ctx.loader.import(specifier);
      } catch (error) {
        if (error?.code === 'ERR_PACKAGE_PATH_NOT_EXPORTED' || error?.code === 'ERR_MODULE_NOT_FOUND') return undefined;
        throw error;
      }
    };
    const native = await load('@deepseek-ai/dsh-tool-executor-native');
    const ptc = await load('@deepseek-ai/dsh-tool-executor-ptc');
    if (native || ptc) {
      executors = { native, both: ptc, ptc };
    } else {
      const nativeRoot = await load('@deepseek-ai/dsh-tool-registry-native');
      const ptcRoot = await load('@deepseek-ai/dsh-tool-registry-ptc');
      if (nativeRoot || ptcRoot) executors = { native: nativeRoot, both: ptcRoot, ptc: ptcRoot };
    }
  }
  const declared = new WeakMap();
  const present = (agent, mode) => {
    const current = declared.get(agent);
    if (current?.mode === mode) return;
    if (typeof current?.dispose === 'function') current.dispose();
    let dispose;
    if (usePresentAs) {
      dispose = agent.ctx.tools.presentAs(mode);
    } else {
      const executor = executors?.[mode === 'native' ? 'native' : mode === 'ptc' ? 'ptc' : 'both'];
      if (executor) dispose = agent.ctx.plugin(executor).dispose;
    }
    declared.set(agent, { mode, dispose });
  };
  if (config.allow !== undefined) {
    ctx.on('agent/created', ({ agent }) => {
      present(agent, 'native');
      agent.ctx.tools.restrict({ allow: config.allow });
    });
    return;
  }
  const preference = () => {
    try {
      return readFileSync(config.codeModeFile, 'utf8') === 'both' ? 'both' : 'native';
    } catch {
      return 'native';
    }
  };
  ctx.on('agent/created', ({ agent }) => present(agent, preference()));
  ctx.on('agent/status', ({ agent, status }) => { if (status === 'running') present(agent, preference()); });
}
"""


def normalize_code_mode(value: Any) -> str:
    """接受布尔（Claudian 语义：true→both / false→native）或旧枚举字符串。"""
    if isinstance(value, bool):
        return "both" if value else "native"
    text = str(value or "").strip().lower()
    if text in ("both", "true", "1"):
        return "both"
    return "native"


def _current_platform() -> str:
    if sys.platform.startswith("win"):
        return "win32"
    if sys.platform == "darwin":
        return "darwin"
    return "linux"


def normalize_preset_plugin_rows(rows: Any) -> list[dict[str, Any]]:
    """归一化 dsh 额外 preset 插件行（对象行或旧字符串简写）。"""
    if rows is None:
        return []
    if isinstance(rows, (str, bytes, dict)):
        raise ClientError("E_USAGE", "dsh presetPlugins 必须是插件行列表")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in rows:
        if isinstance(item, str):
            text = item.strip()
            if not text:
                raise ClientError("E_USAGE", "dsh presetPlugins 行不能为空")
            row: dict[str, Any] = {"id": text, "name": text}
        elif isinstance(item, dict):
            row = dict(item)
        else:
            raise ClientError("E_USAGE", f"dsh presetPlugins 行必须是对象：{item!r}")
        row_id = row.get("id")
        row_name = row.get("name")
        if not isinstance(row_id, str) or not row_id.strip():
            raise ClientError("E_USAGE", "dsh presetPlugins 行需要非空 id")
        if not isinstance(row_name, str) or not row_name.strip():
            raise ClientError("E_USAGE", f"dsh presetPlugins 行 {row_id!r} 需要非空 name（插件模块名）")
        row_id = row_id.strip()
        if row_id in seen:
            raise ClientError("E_USAGE", f"dsh presetPlugins id 重复：{row_id}")
        seen.add(row_id)
        out.append(row)
    return out


def prompt_file_for(prompt_directory: str, session_id: str) -> str:
    """兼容插件按 ``sha256(sessionId).txt`` 读取的会话提示文件路径。"""
    digest = hashlib.sha256(str(session_id).encode("utf-8")).hexdigest()
    return os.path.join(str(prompt_directory), digest + ".txt")


def build_preset_plugins(
    *,
    prompt_directory: str,
    code_mode_file: str,
    compat_module_url: str,
    extra_rows: Optional[Sequence[Any]] = None,
    platform: Optional[str] = None,
) -> list[dict[str, Any]]:
    """构造 agent-panel chat preset 的完整插件行（对齐 Claudian buildDeepSeekPresetPlugins）。"""
    plat = platform or _current_platform()
    plugins: list[dict[str, Any]] = [
        {
            "id": COMPAT_PLUGIN_ID,
            "name": compat_module_url,
            "config": {
                "promptDirectory": str(prompt_directory),
                "codeModeFile": str(code_mode_file),
                "listAgents": True,
            },
        },
        {"id": "agent-instructions", "name": "@deepseek-ai/dsh-agent-instructions", "config": {"maxBytes": 65536}},
        {"id": "time-context", "name": "@deepseek-ai/dsh-time-context"},
        {"id": "tool-fs", "name": "@deepseek-ai/dsh-tool-fs", "config": {"applyPatch": True}},
        {
            "id": "tool-fs-search",
            "name": "@deepseek-ai/dsh-tool-fs-search",
            "config": {"sampleOverCapGlobResults": False},
        },
        {"id": "skill-filesystem", "name": "@deepseek-ai/dsh-skill-filesystem"},
        {"id": "tool-skill", "name": "@deepseek-ai/dsh-tool-skill"},
        (
            {"id": "tool-pwsh", "name": "@deepseek-ai/dsh-tool-pwsh"}
            if plat == "win32"
            else {"id": "tool-bash", "name": "@deepseek-ai/dsh-tool-bash"}
        ),
        {"id": "tool-jobs", "name": "@deepseek-ai/dsh-tool-jobs"},
        {"id": "tool-subagent-control", "name": "@deepseek-ai/dsh-tool-subagent-control"},
        {
            "id": "tool-subagent",
            "name": "@deepseek-ai/dsh-tool-subagent",
            "config": {
                "provider": "spawn",
                "toolName": "subagent",
                "backgroundMode": "continuable",
                "modelSelectionSettings": False,
            },
        },
        {
            "id": "tool-subagent-fork",
            "name": "@deepseek-ai/dsh-tool-subagent",
            "config": {
                "provider": "fork",
                "toolName": "subagent_fork",
                "backgroundMode": "continuable",
                "modelSelectionSettings": False,
            },
        },
        {"id": "tool-ask-user", "name": "@deepseek-ai/dsh-tool-ask-user"},
        {
            "id": "compaction",
            "name": "cordis:group",
            "group": True,
            "isolate": {"compaction": True, "toolResultPruner": True},
            "config": [
                {"id": "compaction-basic", "name": "@deepseek-ai/dsh-compaction-basic"},
                {"id": "command-compact", "name": "@deepseek-ai/dsh-command-compact"},
                {
                    "id": "compaction-tool-result-pruner",
                    "name": "@deepseek-ai/dsh-compaction-tool-result-pruner",
                    "config": {"thresholdChars": 8192, "headChars": 4096, "tailChars": 1024},
                },
            ],
        },
        {"id": "tool-web", "name": "@deepseek-ai/dsh-tool-web", "config": {"fetch": True, "searchTimeoutMs": 60000}},
    ]
    for row in normalize_preset_plugin_rows(extra_rows):
        if str(row["id"]) in _RESERVED_PRESET_ROW_IDS:
            raise ClientError("E_USAGE", f"dsh presetPlugins id 与内置 preset 行冲突：{row['id']}")
        plugins.append(row)
    return plugins


def build_patch_payload(
    *,
    prompt_directory: str,
    code_mode_file: str,
    compat_module_url: str,
    preset_plugins: Optional[Sequence[Any]] = None,
    platform: Optional[str] = None,
) -> list[dict[str, Any]]:
    """构造 dsh ``--patch`` JSON 列表：禁用 4 个内置行 + 以真实 ``insert`` 声明 chat preset。

    兼容插件是独立模块行（``name`` 为 file URL），其 config 键 promptDirectory / codeModeFile /
    listAgents 全部由生成的兼容模块读取；用户 presetPlugins 行追加在预设内建行之后。
    """
    payload: list[dict[str, Any]] = [{"id": item, "disabled": True} for item in PATCH_DISABLED_IDS]
    plugins = build_preset_plugins(
        prompt_directory=prompt_directory,
        code_mode_file=code_mode_file,
        compat_module_url=compat_module_url,
        extra_rows=preset_plugins,
        platform=platform,
    )
    payload.append(
        {
            "insert": [
                {
                    "id": AGENT_PANEL_PRESET_ROW_ID,
                    "name": "@deepseek-ai/dsh-agent-preset",
                    "config": {"id": AGENT_PANEL_PRESET_ID, "name": "Agent Panel", "plugins": plugins},
                }
            ]
        }
    )
    return payload


def prepare_launch_artifacts(
    directory: Optional[str],
    *,
    code_mode: Any = False,
    preset_plugins: Optional[Sequence[Any]] = None,
    platform: Optional[str] = None,
) -> dict[str, Any]:
    """写入一次 dsh 启动所需的文件：兼容模块、code-mode、提示目录与 ``--patch`` JSON。"""
    base = Path(directory) if directory else None
    if base is not None:
        base.mkdir(parents=True, exist_ok=True)
    root_path = Path(tempfile.mkdtemp(prefix="agent-panel-dsh-", dir=str(base) if base else None))
    compat_path = root_path / COMPAT_MODULE_FILENAME
    compat_path.write_text(COMPATIBILITY_SOURCE, encoding="utf-8")
    prompt_directory = root_path / PROMPT_DIRNAME
    prompt_directory.mkdir(parents=True, exist_ok=True)
    code_mode_path = root_path / CODE_MODE_FILENAME
    code_mode_path.write_text(normalize_code_mode(code_mode), encoding="utf-8")
    compat_module_url = compat_path.resolve().as_uri()
    payload = build_patch_payload(
        prompt_directory=str(prompt_directory),
        code_mode_file=str(code_mode_path),
        compat_module_url=compat_module_url,
        preset_plugins=preset_plugins,
        platform=platform,
    )
    patch_path = root_path / PATCH_FILENAME
    patch_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return {
        "root": str(root_path),
        "patch_path": str(patch_path),
        "prompt_directory": str(prompt_directory),
        "code_mode_file": str(code_mode_path),
        "compat_module_path": str(compat_path),
        "compat_module_url": compat_module_url,
        "preset_id": AGENT_PANEL_PRESET_ID,
    }


def _as_int(value: Any) -> Optional[int]:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def dsh_capabilities(commands: list[dict[str, Any]]) -> dict[str, bool]:
    """b-1269：context（session/projections）与 fork（session/fork）在 0.3.0-rc.4 协议存在；
    compact 仅当 commands/list 实际广告 compact 命令时才声明。
    """
    names = {str(item.get("name") or "") for item in commands if isinstance(item, dict)}
    return {"context": True, "compact": "compact" in names, "fork": True}


def _dsh_model_from_selection(selection: Any) -> str:
    if not isinstance(selection, dict):
        return ""
    for key in ("lastUsed", "next"):
        current = selection.get(key)
        if not isinstance(current, dict):
            continue
        provider = str(current.get("provider") or "").strip()
        model = str(current.get("model") or "").strip()
        if model:
            return f"{provider}/{model}" if provider else model
    return ""


def normalize_dsh_context(
    projections: Any,
    *,
    detail: str = "summary",
    session_id: str = "",
    fallback_model: str = "",
) -> dict[str, Any]:
    """把 session/projections 投影归一化为统一 context 结构。

    - usedTokens = contextPressure.projectedTokens ?? contextPressure.pressureTokens；
    - contextBreakdown 三项是启发式成分估计（不可相加当总量），仅标 approx 展示；
    - pressure/contextWindow 任一缺失 → available=False（不显示假 0%）。
    """
    detail_s = "full" if detail == "full" else "summary"
    raw = projections if isinstance(projections, dict) else {}
    values = raw.get("values") if isinstance(raw.get("values"), dict) else raw
    pressure = values.get("contextPressure") if isinstance(values.get("contextPressure"), dict) else {}
    breakdown = values.get("contextBreakdown") if isinstance(values.get("contextBreakdown"), dict) else {}
    token_usage = values.get("tokenUsage") if isinstance(values.get("tokenUsage"), dict) else {}
    selection = values.get("modelSelection") if isinstance(values.get("modelSelection"), dict) else {}
    used: Optional[int] = None
    used_source = ""
    projected = _as_int(pressure.get("projectedTokens"))
    if projected is not None:
        used, used_source = projected, "projectedTokens"
    else:
        pressured = _as_int(pressure.get("pressureTokens"))
        if pressured is not None:
            used, used_source = pressured, "pressureTokens"
    max_tokens = _as_int(pressure.get("contextWindow"))
    if max_tokens is not None and max_tokens <= 0:
        max_tokens = None
    available = used is not None and max_tokens is not None
    percentage: Optional[float] = None
    categories: list[dict[str, Any]] = []
    if available:
        percentage = min(100, round(float(used) / float(max_tokens) * 100.0))
        for key, name in (
            ("systemTokens", "System prompt"),
            ("toolsTokens", "System tools"),
            ("messageTokens", "Messages"),
        ):
            tokens = _as_int(breakdown.get(key)) or 0
            if tokens > 0:
                categories.append(
                    {
                        "name": name,
                        "tokens": tokens,
                        "percent": round(float(tokens) / float(max_tokens) * 100.0, 1),
                        "kind": "used",
                        "approx": True,
                    }
                )
        free = max(0, int(max_tokens) - int(used))
        categories.append(
            {
                "name": "Free space",
                "tokens": free,
                "percent": round(float(free) / float(max_tokens) * 100.0, 1),
                "kind": "free",
                "approx": True,
            }
        )
    notes = [
        "contextBreakdown 的 systemTokens/toolsTokens/messageTokens 是启发式成分估计，不可相加当总量",
        "dsh 无 Memory files / Custom agents 明细",
    ]
    if used_source:
        notes.append(f"usedTokens 取 contextPressure.{used_source}")
    if not available:
        notes.append("缺少 contextPressure 用量或 contextWindow 上限，上下文用量不可用")
    model = _dsh_model_from_selection(selection) or fallback_model
    result: dict[str, Any] = {
        "provider": "dsh",
        "sessionId": session_id or "",
        "detail": detail_s,
        "available": available,
        "source": "dsh_projections",
        "exact": False,
        "model": model,
        "usedTokens": used,
        "maxTokens": max_tokens,
        "percentage": percentage,
        "categories": categories,
        "memoryFiles": [],
        "agents": [],
        "notes": notes,
    }
    if token_usage:
        result["tokenUsage"] = token_usage
    if breakdown:
        result["contextBreakdown"] = breakdown
    if selection:
        result["modelSelection"] = selection
    as_of = raw.get("asOfSeq") if isinstance(raw, dict) else None
    if _as_int(as_of) is not None:
        result["asOfSeq"] = as_of
    return bound_context_payload(result)


class DshRpcError(ClientError):
    def __init__(self, code: str, message: str, *, status: Optional[int] = None, remote_code: str = "") -> None:
        super().__init__(code, message, details={"status": status, "remoteCode": remote_code})
        self.status = status
        self.remote_code = remote_code


def validate_launch_url(url: Any) -> dict[str, Any]:
    """严格校验 dsh token URL：http + 127.0.0.1/[::1] + port + path '/' + token。"""
    text = str(url or "").strip()
    if not text or any(ch in text for ch in ("\r", "\n", "\x00", " ", "\t")):
        raise ClientError("E_DSH_INVALID_URL", "dsh 启动 URL 非法")
    try:
        parts = urllib.parse.urlsplit(text)
        port = parts.port
    except ValueError:
        raise ClientError("E_DSH_INVALID_URL", "dsh 启动 URL 无法解析") from None
    if parts.scheme != "http":
        raise ClientError("E_DSH_INVALID_URL", "dsh 启动 URL 只允许 http")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise ClientError("E_DSH_INVALID_URL", "dsh 启动 URL 不能包含用户信息")
    hostname = (parts.hostname or "").lower()
    if hostname not in ("127.0.0.1", "::1"):
        raise ClientError("E_DSH_INVALID_URL", "dsh 启动 URL 必须是回环地址（127.0.0.1 或 [::1]）")
    if port is None or not (1 <= int(port) <= 65535):
        raise ClientError("E_DSH_INVALID_URL", "dsh 启动 URL 缺少合法端口")
    if parts.path not in ("", "/") or parts.fragment:
        raise ClientError("E_DSH_INVALID_URL", "dsh 启动 URL 路径必须为 / 且无锚点")
    query = urllib.parse.parse_qs(parts.query, keep_blank_values=True)
    tokens = query.get("token") or []
    token = tokens[0] if tokens else ""
    if not token or not TOKEN_RE.match(token):
        raise ClientError("E_DSH_INVALID_URL", "dsh 启动 URL 缺少合法 token")
    return {
        "url": text,
        "host": hostname,
        "port": int(port),
        "token": token,
        "path": "/",
    }


def exchange_cookie(launch: dict[str, Any], *, timeout: float = 10.0) -> str:
    """GET token URL 换 cookie（严格回环 http.client，不走系统代理/不跟随重定向）。"""
    host = launch["host"]
    port = int(launch["port"])
    token = launch["token"]
    conn: Optional[http.client.HTTPConnection] = None
    try:
        conn = http.client.HTTPConnection(host, port, timeout=max(0.1, float(timeout)))
        conn.request("GET", f"/?token={token}", headers={"Host": f"{host}:{port}" if ":" not in host else f"[{host}]:{port}"})
        resp = conn.getresponse()
        status = int(resp.status)
        resp.read(65536)
        raw_cookies: list[str] = []
        try:
            raw_cookies = list(resp.headers.get_all("Set-Cookie") or [])
        except Exception:  # noqa: BLE001
            single = resp.getheader("Set-Cookie")
            if single:
                raw_cookies = [single]
    except (OSError, http.client.HTTPException) as exc:
        raise ClientError("E_DSH_AUTH_FAILED", f"dsh token URL 交换 cookie 失败：{exc}") from None
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass
    if status < 200 or status >= 400:
        raise ClientError("E_DSH_AUTH_FAILED", f"dsh token URL 返回 HTTP {status}")
    pairs: list[str] = []
    for header in raw_cookies:
        first = str(header).split(";", 1)[0].strip()
        if "=" in first and first.split("=", 1)[0].strip():
            pairs.append(first)
    if not pairs:
        raise ClientError("E_DSH_AUTH_FAILED", "dsh token URL 未返回 Set-Cookie")
    return "; ".join(pairs)


def rpc_call(
    launch: dict[str, Any],
    cookie: str,
    method: str,
    args: Optional[dict[str, Any]] = None,
    *,
    timeout: float = 60.0,
) -> Any:
    """POST /api/<method> 的 client-request 信封；返回 result.value 或抛 DshRpcError。"""
    if not METHOD_RE.match(str(method or "")):
        raise ClientError("E_USAGE", f"非法 dsh RPC 方法：{method!r}")
    host = launch["host"]
    port = int(launch["port"])
    rpc_id = str(uuid.uuid4())
    body = json.dumps(
        {
            "type": "client-request",
            "rpcId": rpc_id,
            "method": method,
            "payload": {"args": args or {}},
        },
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    conn: Optional[http.client.HTTPConnection] = None
    try:
        conn = http.client.HTTPConnection(host, port, timeout=max(0.1, float(timeout)))
        conn.request(
            "POST",
            f"/api/{method}",
            body=body,
            headers={
                "Host": f"{host}:{port}" if ":" not in host else f"[{host}]:{port}",
                "Cookie": cookie,
                "Content-Type": "application/json",
                "Content-Length": str(len(body)),
            },
        )
        resp = conn.getresponse()
        status = int(resp.status)
        raw = resp.read(MAX_RESPONSE_BYTES + 1)
    except (OSError, http.client.HTTPException) as exc:
        raise DshRpcError("E_DSH_RPC_FAILED", f"dsh RPC {method} 连接失败：{exc}") from None
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass
    if status != 200:
        detail = "not found" if status == 404 else f"HTTP {status}"
        raise DshRpcError(
            f"E_DSH_HTTP_{status}" if status == 404 else "E_DSH_RPC_FAILED",
            f"dsh RPC {method} 失败（{detail}）",
            status=status,
        )
    if len(raw) > MAX_RESPONSE_BYTES:
        raise DshRpcError("E_DSH_RPC_FAILED", f"dsh RPC {method} 响应超过大小上限", status=status)
    try:
        frame = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise DshRpcError("E_DSH_RPC_FAILED", f"dsh RPC {method} 响应不是合法 JSON", status=status) from None
    if not isinstance(frame, dict) or frame.get("type") != "server-response":
        raise DshRpcError("E_DSH_RPC_FAILED", f"dsh RPC {method} 响应信封非法", status=status)
    if frame.get("rpcId") is not None and str(frame.get("rpcId")) != rpc_id:
        raise DshRpcError("E_DSH_RPC_FAILED", f"dsh RPC {method} rpcId 不匹配", status=status)
    result = frame.get("result")
    if not isinstance(result, dict) or not isinstance(result.get("ok"), bool):
        raise DshRpcError("E_DSH_RPC_FAILED", f"dsh RPC {method} result 形状非法", status=status)
    if not result.get("ok"):
        error = result.get("error") if isinstance(result.get("error"), dict) else {}
        remote_code = str(error.get("code") or "")
        message = str(error.get("message") or remote_code or "dsh RPC error")
        raise DshRpcError(
            remote_code or "E_DSH_RPC_FAILED",
            f"dsh RPC {method} 失败：{message}",
            status=status,
            remote_code=remote_code,
        )
    return result.get("value")


# --------------------------------------------------------------------------- #
# 模型目录归一化
# --------------------------------------------------------------------------- #
def encode_model_id(provider: str, model: str) -> str:
    return f"deepseek:{urllib.parse.quote(str(provider), safe='')}/{urllib.parse.quote(str(model), safe='')}"


def decode_model_id(value: str) -> Optional[dict[str, str]]:
    text = str(value or "")
    if not text.startswith("deepseek:"):
        return None
    parts = text[len("deepseek:"):].split("/")
    if len(parts) != 2:
        return None
    try:
        provider, model = (urllib.parse.unquote(part) for part in parts)
    except Exception:  # noqa: BLE001
        return None
    if not provider.strip() or not model.strip():
        return None
    return {"provider": provider.strip(), "model": model.strip()}


def _effort_entries(raw: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not isinstance(raw, list):
        return out
    for item in raw:
        if isinstance(item, str):
            text = item.strip()
            if text and not any(entry["id"] == text for entry in out):
                out.append({"id": text, "name": text})
        elif isinstance(item, dict):
            effort_id = str(item.get("id") or item.get("value") or "").strip()
            if not effort_id:
                continue
            if any(entry["id"] == effort_id for entry in out):
                continue
            out.append(
                {
                    "id": effort_id,
                    "name": str(item.get("name") or item.get("label") or effort_id),
                    **(
                        {"description": str(item["description"])}
                        if isinstance(item.get("description"), str) and item.get("description")
                        else {}
                    ),
                }
            )
    return out


def normalize_catalog(value: Any) -> list[dict[str, Any]]:
    """把 dsh models/catalog（或旧 session/modelCatalog）归一化为模型数组。"""
    models: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add_model(provider: str, model_id: str, label: str = "", efforts: Any = None, description: str = "") -> None:
        provider_s = str(provider or "").strip()
        model_s = str(model_id or "").strip()
        if not provider_s or not model_s:
            return
        encoded = encode_model_id(provider_s, model_s)
        if encoded in seen:
            return
        seen.add(encoded)
        effort_list = _effort_entries(efforts)
        models.append(
            {
                "id": encoded,
                "encodedId": encoded,
                "provider": provider_s,
                "model": model_s,
                "label": label or model_s,
                "description": description,
                "efforts": effort_list,
                "supportedEffortLevels": [entry["id"] for entry in effort_list],
            }
        )

    if not isinstance(value, dict):
        return models
    groups = value.get("groups")
    if isinstance(groups, list):
        for group in groups:
            if not isinstance(group, dict):
                continue
            group_provider = str(group.get("provider") or group.get("id") or "")
            group_label = str(group.get("label") or group.get("name") or "")
            group_models = group.get("models")
            if isinstance(group_models, list):
                for model in group_models:
                    if not isinstance(model, dict):
                        continue
                    provider = str(model.get("provider") or group_provider)
                    model_id = str(model.get("id") or model.get("model") or "")
                    label = str(model.get("label") or model.get("name") or model_id)
                    reasoning = model.get("reasoning") if isinstance(model.get("reasoning"), dict) else {}
                    efforts = reasoning.get("efforts") if isinstance(reasoning, dict) else None
                    if efforts is None:
                        efforts = model.get("efforts") or model.get("supportedEffortLevels")
                    add_model(
                        provider,
                        model_id,
                        label=label,
                        efforts=efforts,
                        description=str(model.get("description") or ""),
                    )
    if not models:
        raw_models = value.get("models")
        if isinstance(raw_models, list):
            for model in raw_models:
                if isinstance(model, dict):
                    add_model(
                        str(model.get("provider") or ""),
                        str(model.get("id") or model.get("model") or ""),
                        label=str(model.get("label") or model.get("name") or ""),
                        efforts=model.get("reasoning", {}).get("efforts") if isinstance(model.get("reasoning"), dict) else model.get("efforts"),
                        description=str(model.get("description") or ""),
                    )
    if not models:
        default = value.get("default")
        if isinstance(default, dict) and default.get("provider") and default.get("model"):
            add_model(str(default["provider"]), str(default["model"]), label=str(default["model"]))
    default = value.get("default") if isinstance(value.get("default"), dict) else None
    if default and default.get("provider") and default.get("model"):
        encoded_default = encode_model_id(str(default["provider"]), str(default["model"]))
        for model in models:
            if model["id"] == encoded_default:
                model["isDefault"] = True
    return models


def _question_answers_payload(request: dict[str, Any], raw_answers: Any) -> dict[str, Any]:
    """按 claudian 形状把答案整理为 {answers:[{id, selected:[...], custom?}]}。"""
    if isinstance(raw_answers, list):
        answers_list = [item for item in raw_answers if isinstance(item, dict)]
        return {"answers": answers_list}
    answers_map = raw_answers if isinstance(raw_answers, dict) else {}
    questions = request.get("questions") if isinstance(request.get("questions"), list) else []
    out: list[dict[str, Any]] = []
    for question in questions:
        if not isinstance(question, dict):
            continue
        qid = str(question.get("id") or "")
        text = str(question.get("question") or "")
        value = None
        if qid and qid in answers_map:
            value = answers_map.get(qid)
        elif text and text in answers_map:
            value = answers_map.get(text)
        values = value if isinstance(value, list) else ([value] if value else [])
        option_labels: list[str] = []
        options = question.get("options")
        if isinstance(options, list):
            for option in options:
                if isinstance(option, dict) and option.get("label") is not None:
                    option_labels.append(str(option.get("label")))
                elif isinstance(option, str):
                    option_labels.append(option)
        selected = [str(item) for item in values if str(item) in option_labels]
        custom = "\n".join([str(item) for item in values if str(item) not in option_labels])
        entry: dict[str, Any] = {"id": qid, "selected": selected}
        if custom:
            entry["custom"] = custom
        out.append(entry)
    return {"answers": out}


class DshClient:
    provider = "dsh"

    def __init__(
        self,
        *,
        node_path: str,
        dsh_bin_js: str,
        cwd: str,
        model: str = "",
        effort: str = "",
        permission_mode: str = "yolo",
        code_mode: Any = False,
        preset_plugins: Optional[list[str]] = None,
        system_prompt: str = "",
        fork_from_session_id: str = "",
        env_extra: Optional[dict[str, str]] = None,
        on_event: Optional[Callable[[dict[str, Any]], None]] = None,
        secrets: Any = (),
        spawn_fn: Optional[Callable[..., Any]] = None,
        argv_override: Optional[list[str]] = None,
        patch_dir: Optional[str] = None,
    ) -> None:
        self.node_path = str(node_path)
        self.dsh_bin_js = str(dsh_bin_js)
        self.cwd = str(cwd)
        self.model = str(model or "")
        self.effort = str(effort or "")
        self.permission_mode = str(permission_mode or "yolo")
        if self.permission_mode not in DSH_PERMISSION_PRESETS:
            raise ClientError("E_USAGE", f"不支持的 dsh permissionMode：{self.permission_mode!r}")
        self.code_mode = normalize_code_mode(code_mode)
        self.preset_plugins = normalize_preset_plugin_rows(preset_plugins)
        self.system_prompt = str(system_prompt or "")
        self.fork_from_session_id = str(fork_from_session_id or "")
        self.env_extra = dict(env_extra or {})
        self.sink = EventSink(on_event, secrets=secrets)
        self.secrets = tuple(secrets or ())
        self._spawn_fn = spawn_fn or proc_util.spawn_process
        self._argv_override = list(argv_override) if argv_override else None
        self._patch_dir = Path(patch_dir) if patch_dir else None

        self._proc: Any = None
        self._stdout_thread: Optional[threading.Thread] = None
        self._stderr_thread: Optional[threading.Thread] = None
        self._ws_thread: Optional[threading.Thread] = None
        self._ws: Optional[WSClient] = None
        self._lock = threading.RLock()
        self._write_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._token_event = threading.Event()
        self._ready_event = threading.Event()
        self._exited_event = threading.Event()
        self._token_url: Optional[dict[str, Any]] = None
        self._invalid_url: str = ""
        self._stderr_lines: list[str] = []
        self._stdout_tail: str = ""
        self._streams: dict[str, Callable[[dict[str, Any]], None]] = {}
        self._pending_waterfall: dict[str, dict[str, Any]] = {}
        self._current_turn_id = ""
        self._stopping = False
        self._closed = False
        self.status = "idle"

        self._artifacts: Optional[dict[str, Any]] = None
        self.patch_path: Optional[str] = None
        self.prompt_directory: Optional[str] = None
        self.code_mode_file: Optional[str] = None
        self.compat_module_path: Optional[str] = None
        self.preset_id = AGENT_PANEL_PRESET_ID
        self.launch: Optional[dict[str, Any]] = None
        self.cookie = ""
        self.client_id = ""
        self.native_session_id = ""
        self.models: list[dict[str, Any]] = []
        self.catalog_endpoint = ""
        self.commands: list[dict[str, Any]] = []
        self.capabilities: dict[str, bool] = dsh_capabilities([])
        self._compactions: dict[str, dict[str, Any]] = {}
        self._compact_requested = False

    # ------------------------------------------------------------------ #
    # 启动 / 握手
    # ------------------------------------------------------------------ #
    def _check_dsh_package_version(self) -> str:
        pkg_json = Path(self.dsh_bin_js).parent.parent / "package.json"
        if not pkg_json.is_file():
            return ""
        try:
            data = json.loads(pkg_json.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return ""
        version = str(data.get("version") or "") if isinstance(data, dict) else ""
        if version and version != DSH_VERSION_PIN:
            raise ClientError(
                "E_DSH_VERSION_UNSUPPORTED",
                f"dsh 版本 {version} 不是固定的 {DSH_VERSION_PIN}",
                details={"current": version, "required": DSH_VERSION_PIN},
            )
        return version

    def _prepare_artifacts(self) -> dict[str, Any]:
        if self._artifacts is None:
            artifacts = prepare_launch_artifacts(
                str(self._patch_dir) if self._patch_dir is not None else None,
                code_mode=self.code_mode,
                preset_plugins=self.preset_plugins,
            )
            self._artifacts = artifacts
            self.patch_path = artifacts["patch_path"]
            self.prompt_directory = artifacts["prompt_directory"]
            self.code_mode_file = artifacts["code_mode_file"]
            self.compat_module_path = artifacts["compat_module_path"]
        return self._artifacts

    def _write_session_prompt(self, session_id: str) -> None:
        """把全局 systemPrompt 落到兼容模块按会话读取的 prompt 文件；空白时移除旧文件。"""
        if not session_id:
            return
        artifacts = self._prepare_artifacts()
        path = prompt_file_for(artifacts["prompt_directory"], session_id)
        text = str(self.system_prompt or "")
        if not text.strip():
            try:
                os.unlink(path)
            except OSError:
                pass
            return
        temporary = path + ".tmp"
        with open(temporary, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        os.replace(temporary, path)

    def build_argv(self) -> list[str]:
        if self._argv_override is not None:
            return list(self._argv_override)
        artifacts = self._prepare_artifacts()
        return [
            self.node_path,
            self.dsh_bin_js,
            "--profile",
            "web",
            "--patch",
            artifacts["patch_path"],
            "--no-open",
            "--port",
            "0",
        ]

    def build_env(self) -> dict[str, str]:
        env = proc_util.merged_env(self.env_extra)
        bin_dir = _node_bin_dir(self.node_path)
        if bin_dir:
            env = proc_util.prepend_path(env, bin_dir)
        return env

    def start(self, timeout: float = STARTUP_TIMEOUT_SECONDS) -> dict[str, Any]:
        if self._argv_override is None:
            self._check_dsh_package_version()
        try:
            argv = self.build_argv()
            if self._argv_override is not None and self.patch_path is None:
                # 测试 override 下仍生成临时 patch 与兼容模块文件以贴近生产参数（不影响 override 命令）
                self._prepare_artifacts()
            proc = self._spawn_fn(argv, env=self.build_env(), cwd=self.cwd or None)
        except ClientError:
            raise
        except (OSError, ValueError) as exc:
            self._cleanup_patch()
            raise ClientError(
                "E_CLIENT_START_FAILED", self.sink.redact(f"无法启动 dsh：{exc}")
            ) from None
        self._proc = proc
        self.status = "starting"
        self._stdout_thread = threading.Thread(
            target=self._read_output, args=(proc.stdout, "stdout"), daemon=True, name="agent-panel-dsh-out"
        )
        self._stderr_thread = threading.Thread(
            target=self._read_output, args=(proc.stderr, "stderr"), daemon=True, name="agent-panel-dsh-err"
        )
        self._stdout_thread.start()
        self._stderr_thread.start()
        self.sink.emit({"type": "session_state", "state": "starting", "provider": "dsh"})
        try:
            if not self._token_event.wait(timeout):
                tail = self.sink.redact("\n".join(self._stderr_lines[-5:]), limit=300)
                raise ClientError(
                    "E_DSH_START_TIMEOUT",
                    f"等待 dsh token URL 超时（{int(timeout)}s）" + (f"：{tail}" if tail else ""),
                )
            if self._token_url is None and self._invalid_url:
                raise ClientError("E_DSH_INVALID_URL", "dsh 启动 URL 未通过回环/token 校验")
            if self._token_url is None:
                tail = self.sink.redact("\n".join(self._stderr_lines[-5:]), limit=300)
                raise ClientError(
                    "E_DSH_START_FAILED",
                    "dsh 启动失败" + (f"：{tail}" if tail else ""),
                )
            self.launch = self._token_url
            self.cookie = exchange_cookie(self.launch)
            self._connect_mux()
            if self.fork_from_session_id:
                self._fork_session(self.fork_from_session_id)
            else:
                self._create_session()
            self._apply_permission()
            self._open_follow_stream()
            self._load_commands()
            self._load_catalog()
            self._select_model()
        except Exception:
            self.stop()
            raise
        self._ready_event.set()
        self.status = "ready"
        self.sink.emit(
            {
                "type": "session_state",
                "state": "ready",
                "provider": "dsh",
                "sessionId": self.native_session_id or None,
                "model": self.model or (self.models[0]["id"] if self.models else ""),
                "models": self.models,
                "commands": list(self.commands),
                "capabilities": dict(self.capabilities),
                "permissionMode": self.permission_mode,
                "permissionPreset": DSH_PERMISSION_PRESETS[self.permission_mode],
                "codeMode": self.code_mode,
                "version": DSH_VERSION_PIN,
                "catalogEndpoint": self.catalog_endpoint,
            }
        )
        return {"models": self.models, "sessionId": self.native_session_id, "catalogEndpoint": self.catalog_endpoint}

    # ------------------------------------------------------------------ #
    # 输出读取 / token URL
    # ------------------------------------------------------------------ #
    def _read_output(self, stream: Any, label: str) -> None:
        buffer = ""
        try:
            while True:
                chunk = stream.read1(1024) if hasattr(stream, "read1") else os.read(stream.fileno(), 1024)
                if not chunk:
                    break
                text = chunk.decode("utf-8", "replace") if isinstance(chunk, (bytes, bytearray)) else str(chunk)
                if label == "stderr":
                    for line in text.splitlines():
                        if line.strip():
                            self._stderr_lines.append(line)
                    if len(self._stderr_lines) > 80:
                        del self._stderr_lines[: len(self._stderr_lines) - 80]
                if self._token_url is None and not self._token_event.is_set():
                    buffer = (buffer + text)[-TOKEN_BUFFER_LIMIT:]
                    if label == "stdout":
                        self._stdout_tail = (self._stdout_tail + text)[-4096:]
                    for match in TOKEN_URL_RE.finditer(buffer):
                        candidate = match.group(0)
                        try:
                            parsed = validate_launch_url(candidate)
                        except ClientError:
                            self._invalid_url = candidate
                            self._token_event.set()
                            break
                        self._token_url = parsed
                        self._token_event.set()
                        break
        except Exception:  # noqa: BLE001
            pass
        finally:
            try:
                stream.close()
            except Exception:  # noqa: BLE001
                pass
            if label == "stdout":
                self._exited_event.set()
                try:
                    rc = self._proc.wait(timeout=1.0) if self._proc is not None else None
                except Exception:  # noqa: BLE001
                    rc = None
                if not self._stopping and self._token_url is None and not self._token_event.is_set():
                    tail = self.sink.redact("\n".join(self._stderr_lines[-5:]), limit=300)
                    self._token_event.set()
                    if tail:
                        self._stderr_lines.append(f"exit {rc}")

    # ------------------------------------------------------------------ #
    # HTTP / WS 连接
    # ------------------------------------------------------------------ #
    def _connect_mux(self) -> None:
        launch = self.launch or {}
        try:
            ws = WSClient.connect(launch["host"], int(launch["port"]), "/api/remote.mux", cookie=self.cookie, timeout=10.0)
        except WSError as exc:
            raise ClientError("E_DSH_WS_FAILED", f"连接 dsh WebSocket 失败：{exc.message}") from None
        self._ws = ws
        stream_id = str(uuid.uuid4())
        self._streams[stream_id] = self._handle_events_frame
        self._ready_event.clear()
        try:
            ws.send_json(
                {
                    "type": "open",
                    "streamId": stream_id,
                    "endpoint": "$events",
                    "payload": {"args": {}},
                }
            )
        except WSError as exc:
            raise ClientError("E_DSH_WS_FAILED", f"订阅 dsh $events 失败：{exc.message}") from None
        self._ws_thread = threading.Thread(target=self._ws_loop, args=(ws,), daemon=True, name="agent-panel-dsh-ws")
        self._ws_thread.start()
        if not self._ready_event.wait(30.0):
            raise ClientError("E_DSH_WS_TIMEOUT", "等待 dsh $events ready 超时")
        if not self.client_id:
            raise ClientError("E_DSH_WS_FAILED", "dsh $events ready 缺少 clientId")

    def _ws_loop(self, ws: WSClient) -> None:
        try:
            while not self._stop_event.is_set():
                try:
                    frame = ws.recv_json(timeout=0.5)
                except WSTimeoutError:
                    continue
                except WSClosedError:
                    break
                except WSError as exc:
                    if not self._stopping:
                        self.sink.emit(error_event("E_DSH_WS_FAILED", exc.message, secrets=self.secrets))
                    break
                if not isinstance(frame, dict):
                    continue
                stream_id = str(frame.get("streamId") or "")
                handler = self._streams.get(stream_id)
                frame_type = str(frame.get("type") or "")
                if frame_type == "item":
                    if handler is not None:
                        handler(frame.get("value") if isinstance(frame.get("value"), dict) else {})
                elif frame_type in ("error", "end"):
                    self._streams.pop(stream_id, None)
                    if frame_type == "error":
                        error = frame.get("error") if isinstance(frame.get("error"), dict) else {}
                        message = str(error.get("message") or "dsh WS stream error")
                        self.sink.emit(error_event("E_DSH_WS_STREAM", message, secrets=self.secrets))
        finally:
            if not self._stopping and not self._closed:
                self.sink.emit(error_event("E_DSH_WS_CLOSED", "dsh WebSocket 连接已关闭", secrets=self.secrets))

    def _open_stream(self, endpoint: str, args: dict[str, Any], handler: Callable[[dict[str, Any]], None]) -> str:
        ws = self._ws
        if ws is None:
            raise ClientError("E_DSH_WS_FAILED", "dsh WebSocket 未连接")
        stream_id = str(uuid.uuid4())
        with self._lock:
            self._streams[stream_id] = handler
        try:
            ws.send_json({"type": "open", "streamId": stream_id, "endpoint": endpoint, "payload": {"args": args}})
        except WSError as exc:
            with self._lock:
                self._streams.pop(stream_id, None)
            raise ClientError("E_DSH_WS_FAILED", f"订阅 dsh {endpoint} 失败：{exc.message}") from None
        return stream_id

    def _rpc(self, method: str, args: Optional[dict[str, Any]] = None, *, timeout: float = 60.0) -> Any:
        if self.launch is None:
            raise ClientError("E_DSH_NOT_CONNECTED", "dsh 尚未完成启动握手")
        return rpc_call(self.launch, self.cookie, method, args or {}, timeout=timeout)

    def _create_session(self) -> None:
        created = self._rpc(
            "session/create",
            {"request": {"cwd": self.cwd, "agentPreset": AGENT_PANEL_PRESET_ID}},
        )
        if not isinstance(created, dict) or not isinstance(created.get("sessionId"), str) or not created["sessionId"]:
            raise ClientError("E_DSH_SESSION_FAILED", "dsh session/create 未返回 sessionId")
        self.native_session_id = created["sessionId"]
        self._write_session_prompt(self.native_session_id)

    def _fork_session(self, source_session_id: str) -> None:
        """session/fork：让当前 dsh 进程冷读旧会话前缀并建立新会话（P0 整会话分叉）。"""
        forked = self._rpc("session/fork", {"request": {"sessionId": source_session_id}})
        if not isinstance(forked, dict) or not isinstance(forked.get("sessionId"), str) or not forked["sessionId"]:
            raise ClientError("E_DSH_FORK_FAILED", "dsh session/fork 未返回新 sessionId")
        self.native_session_id = forked["sessionId"]
        self._write_session_prompt(self.native_session_id)

    def _load_commands(self) -> None:
        """commands/list → 命令目录与 compact 能力；失败时保持空目录（不伪造）。"""
        self.commands = []
        self.capabilities = dsh_capabilities([])
        try:
            value = self._rpc("commands/list", {"agentId": self.native_session_id})
        except ClientError:
            return
        self.commands = normalize_command_list(value)
        self.capabilities = dsh_capabilities(self.commands)

    def _apply_permission(self) -> None:
        preset = DSH_PERMISSION_PRESETS[self.permission_mode]
        response = self._rpc(
            "commands/execute",
            {
                "agentId": self.native_session_id,
                "line": f"/permission {preset}",
                "submittedAttachments": [],
            },
        )
        if not isinstance(response, dict) or not isinstance(response.get("result"), dict) or response["result"].get("kind") != "success":
            raise ClientError(
                "E_DSH_PERMISSION_FAILED",
                f"dsh 无法切换到权限预设 {preset}",
            )

    def _open_follow_stream(self) -> None:
        self._open_stream(
            "session/follow",
            {
                "request": {
                    "address": {"kind": "session", "sessionId": self.native_session_id},
                    "assistantStream": True,
                }
            },
            self._handle_follow_frame,
        )

    def _load_catalog(self) -> None:
        last_error: Optional[ClientError] = None
        for endpoint in ("models/catalog", "session/modelCatalog"):
            try:
                value = self._rpc(endpoint, {})
                self.models = normalize_catalog(value)
                self.catalog_endpoint = endpoint
                return
            except DshRpcError as exc:
                last_error = exc
                if exc.status == 404 or exc.code == "E_DSH_HTTP_404":
                    continue
                # 非 404 错误：记录并继续尝试另一个端点
                continue
            except ClientError as exc:
                last_error = exc
                continue
        self.catalog_endpoint = ""
        self.models = []
        if last_error is not None:
            self.sink.emit(
                error_event(
                    "E_DSH_CATALOG_FAILED",
                    f"dsh 模型目录不可用：{last_error.message}",
                    secrets=self.secrets,
                )
            )

    def _select_model(self) -> None:
        if not self.model:
            return
        decoded = decode_model_id(self.model)
        if decoded is None:
            raise ClientError(
                "E_USAGE",
                "dsh 模型 id 必须为 deepseek:<provider>/<model>",
                hint="例如 deepseek:deepseek-official/deepseek-flash",
            )
        request: dict[str, Any] = {
            "sessionId": self.native_session_id,
            "provider": decoded["provider"],
            "model": decoded["model"],
        }
        if self.effort:
            request["reasoningEffort"] = self.effort
        try:
            response = self._rpc("session/selectModel", {"request": request})
        except DshRpcError as exc:
            raise ClientError("E_DSH_MODEL_FAILED", exc.message, details=exc.details) from None
        selected = response.get("selected") if isinstance(response, dict) else None
        if (
            not isinstance(selected, dict)
            or selected.get("provider") != decoded["provider"]
            or selected.get("model") != decoded["model"]
            or (self.effort and selected.get("reasoningEffort") != self.effort)
        ):
            raise ClientError(
                "E_DSH_MODEL_FAILED",
                "dsh session/selectModel 结果与请求不匹配",
            )

    # ------------------------------------------------------------------ #
    # 事件帧归一化
    # ------------------------------------------------------------------ #
    def _handle_events_frame(self, value: dict[str, Any]) -> None:
        value_type = str(value.get("type") or "")
        if value_type == "ready":
            client_id = value.get("clientId")
            if isinstance(client_id, str) and client_id:
                self.client_id = client_id
                self._ready_event.set()
            return
        if value_type == "waterfall":
            event = str(value.get("event") or "")
            if event not in ("approval/request", "user-questions/request"):
                return
            event_id = str(value.get("eventId") or "")
            if not event_id:
                return
            request = value.get("request") if isinstance(value.get("request"), dict) else {}
            with self._lock:
                self._pending_waterfall[event_id] = {
                    "event": event,
                    "eventId": event_id,
                    "agentId": value.get("agentId"),
                    "request": request,
                }
            if event == "approval/request":
                tool_name = str(request.get("toolName") or request.get("name") or "dsh_tool")
                input_data = request.get("input") if isinstance(request.get("input"), dict) else (
                    request.get("args") if isinstance(request.get("args"), dict) else {}
                )
                reason = request.get("reason") or ""
                display = request.get("displayReason")
                if isinstance(display, dict):
                    reason = display.get("zh") or display.get("en") or reason
                self.sink.emit(
                    {
                        "type": "approval_request",
                        "provider": "dsh",
                        "interactionId": event_id,
                        "eventId": event_id,
                        "kind": "approval",
                        "toolName": tool_name,
                        "name": tool_name,
                        "input": input_data,
                        "description": str(reason or ""),
                        "decisionReason": str(reason or ""),
                        "decisionOptions": ["allowed-once", "rejected", "cancelled"],
                        "agentId": value.get("agentId"),
                    }
                )
            else:
                questions = request.get("questions") if isinstance(request.get("questions"), list) else []
                self.sink.emit(
                    {
                        "type": "question_request",
                        "provider": "dsh",
                        "interactionId": event_id,
                        "eventId": event_id,
                        "kind": "question",
                        "questions": questions,
                        "input": {"questions": questions},
                        "agentId": value.get("agentId"),
                    }
                )
            return
        if value_type == "cancel":
            event_id = str(value.get("eventId") or "")
            if event_id:
                with self._lock:
                    self._pending_waterfall.pop(event_id, None)
            return
        # emit / 其它帧容忍

    def _handle_follow_frame(self, value: dict[str, Any]) -> None:
        frame_type = str(value.get("type") or "")
        if frame_type == "snapshot":
            records = value.get("records")
            if isinstance(records, list):
                for record in records:
                    if isinstance(record, dict) and isinstance(record.get("event"), dict):
                        self._map_durable_event(record["event"])
            return
        if frame_type == "event":
            event = value.get("event")
            if isinstance(event, dict):
                self._map_durable_event(event)
            return
        if frame_type == "assistant-stream":
            inner = value.get("frame") if isinstance(value.get("frame"), dict) else value
            self._map_assistant_stream(inner)
            return
        # 未知帧类型容忍

    def _map_durable_event(self, event: dict[str, Any]) -> None:
        event_type = str(event.get("type") or "")
        data = event.get("data") if isinstance(event.get("data"), dict) else {}
        if event_type == "turn/start":
            turn_id = str(data.get("turnId") or data.get("id") or "")
            if turn_id:
                self._current_turn_id = turn_id
            self.status = "running"
            self.sink.emit(
                {
                    "type": "session_state",
                    "state": "running",
                    "provider": "dsh",
                    "sessionId": self.native_session_id or None,
                    "turnId": self._current_turn_id or None,
                }
            )
            return
        if event_type == "turn/end":
            turn_id = str(data.get("turnId") or self._current_turn_id or "")
            is_error = bool(data.get("error") or data.get("isError"))
            self._current_turn_id = ""
            self.status = "idle"
            turn_event: dict[str, Any] = {
                "type": "turn_completed",
                "provider": "dsh",
                "sessionId": self.native_session_id or None,
                "turnId": turn_id,
                "status": str(data.get("status") or ("failed" if is_error else "completed")),
                "isError": is_error,
            }
            duration = data.get("durationMs")
            if duration is None:
                duration = data.get("duration_ms")
            if isinstance(duration, (int, float)) and not isinstance(duration, bool):
                turn_event["durationMs"] = duration
            self.sink.emit(turn_event)
            self.sink.emit(
                {
                    "type": "session_state",
                    "state": "idle",
                    "provider": "dsh",
                    "sessionId": self.native_session_id or None,
                }
            )
            return
        if event_type == "compaction/summary":
            compaction_id = str(data.get("compactionId") or "")
            if compaction_id:
                self._compactions[compaction_id] = dict(data)
                if len(self._compactions) > 16:
                    for stale in list(self._compactions)[:-16]:
                        self._compactions.pop(stale, None)
            return
        if event_type == "compaction/end":
            compaction_id = str(data.get("compactionId") or "")
            summary = self._compactions.pop(compaction_id, {}) if compaction_id else {}
            requested = self._compact_requested
            self._compact_requested = False
            error = data.get("error")
            if error:
                if isinstance(error, dict):
                    message = str(error.get("message") or error.get("code") or "dsh 上下文压缩失败")
                else:
                    message = str(error)
                failed: dict[str, Any] = {
                    "type": "compact_failed",
                    "provider": "dsh",
                    "message": self.sink.redact(message, limit=400),
                }
                if compaction_id:
                    failed["compactionId"] = compaction_id
                self.sink.emit(failed)
                return
            trigger = "manual" if (summary.get("sourceCommandId") or requested) else "auto"
            boundary: dict[str, Any] = {"type": "compact_boundary", "provider": "dsh", "trigger": trigger}
            if compaction_id:
                boundary["compactionId"] = compaction_id
            shadowed_tokens = _as_int(summary.get("shadowedTokenCount"))
            if shadowed_tokens is not None:
                boundary["preTokens"] = shadowed_tokens
                boundary["shadowedTokenCount"] = shadowed_tokens
            shadowed_seqs = summary.get("shadowedSeqs")
            if isinstance(shadowed_seqs, list):
                boundary["shadowedSeqCount"] = len(shadowed_seqs)
            if isinstance(summary.get("model"), str) and summary.get("model"):
                boundary["model"] = summary["model"]
            if isinstance(summary.get("usage"), dict):
                boundary["usage"] = summary["usage"]
            self.sink.emit(boundary)
            return
        if event_type in ("compaction/start", "compaction/prune"):
            return
        if event_type == "tool/call":
            call_id = str(data.get("callId") or data.get("id") or "")
            name = str(data.get("name") or data.get("toolName") or "")
            arguments = data.get("arguments")
            if arguments is None:
                arguments = data.get("args")
            input_data = arguments if isinstance(arguments, dict) else {}
            self.sink.emit(
                {
                    "type": "tool_started",
                    "provider": "dsh",
                    "toolUseId": call_id,
                    "toolCallId": call_id,
                    "toolName": name,
                    "name": name,
                    "input": input_data,
                }
            )
            if input_data:
                self.sink.emit(
                    {
                        "type": "tool_input",
                        "provider": "dsh",
                        "toolUseId": call_id,
                        "toolCallId": call_id,
                        "text": json.dumps(input_data, ensure_ascii=False),
                    }
                )
            return
        if event_type == "tool/result":
            message = data.get("message") if isinstance(data.get("message"), dict) else {}
            call_id = str(
                data.get("callId")
                or data.get("toolCallId")
                or data.get("id")
                or message.get("toolCallId")
                or message.get("callId")
                or ""
            )
            content = message.get("content") if message else data.get("content")
            if content is None:
                content = data.get("result")
            is_error = bool(data.get("isError") or data.get("error") or message.get("isError"))
            self.sink.emit(
                {
                    "type": "tool_completed",
                    "provider": "dsh",
                    "toolUseId": call_id,
                    "toolCallId": call_id,
                    "content": text_of_content(content) if not isinstance(content, str) else content,
                    "isError": is_error,
                }
            )
            return
        if event_type == "assistant/message":
            message = data.get("message") if isinstance(data.get("message"), dict) else {}
            content = message.get("content")
            if isinstance(content, list):
                for block in content:
                    if not isinstance(block, dict):
                        continue
                    block_type = str(block.get("type") or "")
                    if block_type == "text" and isinstance(block.get("text"), str) and block["text"]:
                        self.sink.emit({"type": "text_delta", "text": block["text"]})
                    elif block_type in ("reasoning", "thinking") and isinstance(block.get("text"), str) and block["text"]:
                        self.sink.emit({"type": "thinking_delta", "text": block["text"]})
            return
        # request/context, assistant/attempt, user/message, job/*, sandbox/mode, approval/policy 等忽略

    def _map_assistant_stream(self, value: dict[str, Any]) -> None:
        frame_type = str(value.get("type") or "")
        if frame_type == "chunk":
            chunk = value.get("chunk") if isinstance(value.get("chunk"), dict) else {}
            self._map_chunk(chunk)
            return
        if frame_type in ("text-delta", "reasoning-delta"):
            self._map_chunk(value)
            return
        # start / end —— 容忍忽略（end 的 outcome 错误另见 durable error）

    def _map_chunk(self, chunk: dict[str, Any]) -> None:
        chunk_type = str(chunk.get("type") or "")
        text = chunk.get("text")
        if chunk_type == "text-delta" and isinstance(text, str) and text:
            self.sink.emit({"type": "text_delta", "text": text})
        elif chunk_type == "reasoning-delta" and isinstance(text, str) and text:
            self.sink.emit({"type": "thinking_delta", "text": text})
        elif chunk_type == "block-end":
            block = chunk.get("block") if isinstance(chunk.get("block"), dict) else {}
            block_type = str(block.get("type") or "")
            if block_type in ("tool_use", "tool_call", "tool-call"):
                call_id = str(block.get("id") or block.get("callId") or "")
                name = str(block.get("name") or block.get("toolName") or "")
                arguments = block.get("input") if isinstance(block.get("input"), dict) else (
                    block.get("arguments") if isinstance(block.get("arguments"), dict) else {}
                )
                self.sink.emit(
                    {
                        "type": "tool_started",
                        "provider": "dsh",
                        "toolUseId": call_id,
                        "toolCallId": call_id,
                        "toolName": name,
                        "name": name,
                        "input": arguments,
                    }
                )
            elif block_type in ("tool_result", "tool-result"):
                call_id = str(block.get("toolCallId") or block.get("toolUseId") or block.get("callId") or "")
                content = block.get("content")
                self.sink.emit(
                    {
                        "type": "tool_completed",
                        "provider": "dsh",
                        "toolUseId": call_id,
                        "toolCallId": call_id,
                        "content": text_of_content(content) if not isinstance(content, str) else content,
                        "isError": bool(block.get("isError") or block.get("error")),
                    }
                )
            elif block_type == "text" and isinstance(text, str) and text:
                self.sink.emit({"type": "text_delta", "text": text})
            elif block_type in ("reasoning", "thinking") and isinstance(text, str) and text:
                self.sink.emit({"type": "thinking_delta", "text": text})

    # ------------------------------------------------------------------ #
    # 交互 / 消息 / 中断
    # ------------------------------------------------------------------ #
    @staticmethod
    def _normalize_approval_value(payload: dict[str, Any]) -> str:
        canonical = normalize_payload_decision(payload, default="deny", provider="dsh")
        # dsh 协议无「本会话永久允许」选项：allow_always 仅作防御性归一化为单次允许，
        # 不会静默落成 rejected；前端对 dsh 不渲染该按钮。
        return {
            "allow": "allowed-once",
            "allow_always": "allowed-once",
            "deny": "rejected",
            "cancel": "cancelled",
        }[canonical]

    def reply(self, interaction_id: str, payload: Optional[dict[str, Any]] = None) -> bool:
        payload = payload if isinstance(payload, dict) else {}
        with self._lock:
            pending = self._pending_waterfall.pop(str(interaction_id), None)
        if pending is None:
            return False
        event = pending["event"]
        request = pending.get("request") if isinstance(pending.get("request"), dict) else {}
        if event == "approval/request":
            value: Any = self._normalize_approval_value(payload)
        else:
            value = _question_answers_payload(request, payload.get("answers"))
        try:
            self._rpc(
                "$events/result",
                {
                    "clientId": self.client_id,
                    "eventId": pending["eventId"],
                    "outcome": {"kind": "result", "value": value},
                },
            )
        except ClientError:
            return False
        return True

    def send_user_message(
        self, text: str, mode: str = "queue", attachments: Optional[list[dict[str, Any]]] = None
    ) -> dict[str, Any]:
        if not isinstance(text, str) or not text.strip():
            raise ClientError("E_USAGE", "消息内容不能为空")
        if mode not in ("queue", "steer"):
            raise ClientError("E_USAGE", f"不支持的消息模式：{mode!r}")
        if not self.native_session_id:
            raise ClientError("E_DSH_SESSION_FAILED", "dsh 会话尚未创建")
        request_id = str(uuid.uuid4())
        args = {
            "request": {
                "sessionId": self.native_session_id,
                "requestId": request_id,
                "mode": mode,
                "content": attachment_payloads.dsh_prompt_content(text, attachments),
            }
        }
        try:
            response = self._rpc("session/prompt", args)
        except DshRpcError as exc:
            raise ClientError(exc.code, exc.message, details=exc.details) from None
        if not isinstance(response, dict) or response.get("accepted") is not True:
            raise ClientError("E_DSH_PROMPT_FAILED", "dsh session/prompt 未确认 accepted")
        self.status = "running"
        self.sink.emit(
            {
                "type": "session_state",
                "state": "running",
                "provider": "dsh",
                "sessionId": self.native_session_id,
            }
        )
        return {"accepted": True, "requestId": request_id}

    def update_session(self, updates: dict[str, str]) -> dict[str, str]:
        """b-1318：把 model / effort / permissionMode 实时应用到当前 dsh 会话。

        - permissionMode → ``commands/execute`` 执行 ``/permission <preset>``（校验 success）；
        - model / effort → ``session/selectModel``（模型 id 必须为 deepseek:<provider>/<model>）；
          空 model（恢复 CLI 默认）不支持，显式抛 E_UNSUPPORTED（不假装成功）。
        """
        if not self.is_alive():
            raise ClientError("E_CLIENT_NOT_RUNNING", "dsh 未运行")
        if not self.native_session_id:
            raise ClientError("E_DSH_SESSION_FAILED", "dsh 会话尚未创建")
        old_mode = self.permission_mode
        applied: dict[str, str] = {}
        if "permissionMode" in updates:
            mode = str(updates.get("permissionMode") or "").strip()
            if mode not in DSH_PERMISSION_PRESETS:
                raise ClientError("E_USAGE", f"dsh 不支持 permissionMode={mode!r}")
            self.permission_mode = mode
            try:
                self._apply_permission()
            except ClientError:
                self.permission_mode = old_mode
                raise
            applied["permissionMode"] = mode
        if "model" in updates or "effort" in updates:
            if "model" in updates:
                model = str(updates.get("model") or "").strip()
                if not model:
                    if "permissionMode" in applied:
                        try:
                            self.permission_mode = old_mode
                            self._apply_permission()
                        except ClientError:
                            pass
                    raise ClientError(
                        "E_UNSUPPORTED", "dsh 运行中会话无法恢复 CLI 默认模型；请新建会话"
                    )
            else:
                model = self.model
            effort = str(updates.get("effort") or "").strip() if "effort" in updates else self.effort
            if not model:
                if effort:
                    raise ClientError(
                        "E_UNSUPPORTED", "dsh 未选择模型时无法应用 effort；请先选择模型"
                    )
                applied["effort"] = ""
            else:
                old_model, old_effort = self.model, self.effort
                self.model, self.effort = model, effort
                try:
                    self._select_model()
                except ClientError:
                    self.model, self.effort = old_model, old_effort
                    if "permissionMode" in applied:
                        try:
                            self.permission_mode = old_mode
                            self._apply_permission()
                        except ClientError:
                            pass
                    raise
                applied["model"] = model
                applied["effort"] = effort
        return applied

    def get_context_usage(self, detail: str = "summary") -> dict[str, Any]:
        """session/projections → 归一 context（pressure/breakdown/tokenUsage/modelSelection）。"""
        detail_s = str(detail or "summary").strip().lower() or "summary"
        if detail_s not in ("summary", "full"):
            raise ClientError("E_USAGE", "detail 只允许 summary / full")
        if not self.native_session_id:
            raise ClientError("E_DSH_SESSION_FAILED", "dsh 会话尚未创建")
        if not self.capabilities.get("context"):
            raise ClientError("E_UNSUPPORTED", "当前 dsh 版本不支持 session/projections 上下文投影")
        value = self._rpc("session/projections", {"request": {"sessionId": self.native_session_id}})
        return normalize_dsh_context(
            value,
            detail=detail_s,
            session_id=self.native_session_id,
            fallback_model=self.model or (self.models[0]["id"] if self.models else ""),
        )

    def compact(self) -> dict[str, Any]:
        """commands/execute line='/compact'；压缩结果由 compaction/* 事件归一。"""
        if not self.capabilities.get("compact"):
            raise ClientError(
                "E_UNSUPPORTED",
                "当前 dsh 命令目录未提供 compact，无法手动压缩上下文",
            )
        if not self.native_session_id:
            raise ClientError("E_DSH_SESSION_FAILED", "dsh 会话尚未创建")
        self._compact_requested = True
        try:
            response = self._rpc(
                "commands/execute",
                {
                    "agentId": self.native_session_id,
                    "line": "/compact",
                    "submittedAttachments": [],
                },
            )
        except ClientError:
            self._compact_requested = False
            raise
        result = response.get("result") if isinstance(response, dict) else None
        if not isinstance(result, dict) or result.get("kind") != "success":
            self._compact_requested = False
            text = ""
            if isinstance(result, dict):
                text = str(result.get("text") or "")
            raise ClientError("E_DSH_COMPACT_FAILED", text or "dsh /compact 执行失败")
        text = str(result.get("text") or "")
        out: dict[str, Any] = {"accepted": True, "text": text}
        if isinstance(response, dict) and response.get("commandId"):
            out["commandId"] = response["commandId"]
        return out

    def interrupt(self) -> bool:
        if not self.native_session_id:
            return False
        try:
            self._rpc("session/cancel", {"request": {"sessionId": self.native_session_id}})
            return True
        except ClientError:
            return False

    def stop(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._stopping = True
        self._stop_event.set()
        self.status = "stopped"
        ws = self._ws
        self._ws = None
        if ws is not None:
            try:
                ws.terminate()
            except Exception:  # noqa: BLE001
                pass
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
        for thread in (self._stdout_thread, self._stderr_thread, self._ws_thread):
            if thread is not None and thread.is_alive():
                thread.join(timeout=1.5)
        self._proc = None
        with self._lock:
            self._streams.clear()
            self._pending_waterfall.clear()
        self._cleanup_patch()
        self.sink.emit(
            {"type": "session_state", "state": "stopped", "provider": "dsh", "sessionId": self.native_session_id or None}
        )

    def _cleanup_patch(self) -> None:
        artifacts = self._artifacts
        self._artifacts = None
        self.patch_path = None
        self.prompt_directory = None
        self.code_mode_file = None
        self.compat_module_path = None
        root = artifacts["root"] if artifacts else None
        if root:
            shutil.rmtree(root, ignore_errors=True)

    def is_alive(self) -> bool:
        proc = self._proc
        return bool(proc is not None and proc.poll() is None and self._ws is not None and not self._ws.closed)


def _node_bin_dir(node_path: str) -> Optional[str]:
    if not node_path:
        return None
    try:
        return str(Path(node_path).parent)
    except Exception:  # noqa: BLE001
        return None


__all__ = [
    "DshClient",
    "DshRpcError",
    "DSH_VERSION_PIN",
    "DSH_PERMISSION_PRESETS",
    "validate_launch_url",
    "exchange_cookie",
    "rpc_call",
    "normalize_catalog",
    "encode_model_id",
    "decode_model_id",
    "dsh_capabilities",
    "normalize_dsh_context",
    "COMPAT_PLUGIN_ID",
    "AGENT_PANEL_PRESET_ID",
    "AGENT_PANEL_PRESET_ROW_ID",
    "normalize_preset_plugin_rows",
    "prompt_file_for",
    "build_preset_plugins",
    "build_patch_payload",
    "prepare_launch_artifacts",
]
