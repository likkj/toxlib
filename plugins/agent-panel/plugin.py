"""agent-panel 插件后端入口（1.6.0，纯插件零宿主改动）。

加载期注册 E1 路由（全部挂到 ``/api/plugins/agent-panel/...``；POST 继承宿主来源校验，
GET 继承 no-store；SSE 仅 GET；不占 enable/disable/uninstall 尾段）：

- ``GET  state``                    环境快照 + 公开设置 + 会话列表（``?fresh=1``；不含 secrets）
- ``POST settings``                 白名单校验部分设置（env 拒绝敏感键）并落盘 settings.json
- ``GET  sources?target=node|npm``  来源候选 + 可达性探测（5 个 Node 源 / 4 个 npm registry）
- ``POST install/plan``             plan（纯计算+只读预检，含 confirmToken）
- ``POST install/start``            planId + confirmToken 二次确认后启动任务
- ``POST install/cancel``           请求取消运行中任务
- ``GET  install/events?jobId=``    SSE 任务进度流（snapshot/progress/log/done/error）
- ``GET  install/job?jobId=``       任务状态轮询/重连
- ``POST session/start``            启动会话（cwd 可选：缺省/空串解析为软件安装根，显式须为含 study.toxproj 的项目根或等于默认安装根；b-1309/b-1322/b-1323）
- ``POST session/message``          发送用户消息（queue/steer；b-1280 首条正常消息注入冻结上下文，事件保留原文）
- ``POST session/stop``             停止会话并清理进程树（同时清空 pending 队列）
- ``POST session/interrupt``        只中断当前轮（保留会话/历史；b-1303）
- ``POST session/update``           实时更新当前会话 model / effort / permissionMode（b-1318）
- ``POST interaction/reply``        审批 / 问答 / 计划回复
- ``GET  history?sessionId=&limit=&before=``  磁盘会话历史分页（seq 正序、limit 1..200）
- ``GET  context?sessionId=&detail=summary|full``  归一上下文用量（b-1269）
- ``POST session/compact``          手动压缩上下文（仅空闲会话 / 声明 compact 能力）
- ``POST session/fork``             整会话分叉（P0 空闲会话；新会话 id + 复制历史）
- ``GET  events?sessionId=``        SSE 统一事件流（先发 snapshot，再流式事件）
- ``GET  updates[?refresh=1]``      检查更新（node/npm/dsh/claude/codex + CC Switch；缓存/持久化）
- ``POST open-external``            仅允许目标 id（当前 ccSwitch → 官网固定地址，系统浏览器打开）
- ``GET  models?provider=``         模型发现（Claude/Codex/dsh 初始化目录，写 discoveredModels）

所有错误统一映射为 ``PluginRouteError``（宿主信封 ``{ok:false,error:{code,message,hint,
action,details}}``）。停用插件即不加载入口、不注册路由。
"""

from __future__ import annotations

import atexit
import json
import os
import queue
import sys
import time
import webbrowser
from typing import Any, Optional

from adapters import agent_home as agent_home_contract
from adapters.ui import event_stream
from adapters.ui.plugin_http import PluginRouteError, register_plugin_route

import agent_config
import discovery
import env_probe
import installers
import jobs
import sessions
import sources
import updates
from agent_config import ConfigError
from client_base import ClientError
from downloads import DownloadError
from installers import InstallError
from redact import redact_obj, sanitize_line
from sessions import SessionError
from sources import SourceError

PLUGIN_ID = "agent-panel"
PLUGIN_VERSION = "1.0.0"

MAX_SETTINGS_BYTES = 64 * 1024
MAX_PLAN_BYTES = 8 * 1024
MAX_START_BYTES = 8 * 1024
MAX_SESSION_START_BYTES = 16 * 1024
MAX_MESSAGE_BYTES = 2 * 1024 * 1024
MAX_REPLY_BYTES = 256 * 1024
MAX_COMPACT_BYTES = 8 * 1024
MAX_FORK_BYTES = 16 * 1024
MAX_SESSION_UPDATE_BYTES = 8 * 1024
SSE_HEARTBEAT_SECONDS = 15.0

atexit.register(sessions.stop_all)


# --------------------------------------------------------------------------- #
# 公共 helper
# --------------------------------------------------------------------------- #
def _json_body(ctx: Any, limit: int) -> dict[str, Any]:
    body = getattr(ctx, "body", b"") or b""
    if len(body) > limit:
        raise PluginRouteError(
            "E_USAGE", f"请求体过大（{len(body)} 字节 > 上限 {limit} 字节）"
        )
    if not body:
        return {}
    return ctx.json()


def _map_exception(exc: BaseException) -> PluginRouteError:
    if isinstance(exc, PluginRouteError):
        return exc
    if isinstance(exc, (InstallError, SessionError, ConfigError, SourceError, DownloadError, ClientError)):
        return PluginRouteError(
            getattr(exc, "code", "E_INTERNAL"),
            getattr(exc, "message", str(exc)),
            hint=getattr(exc, "hint", ""),
            details=getattr(exc, "details", None) or None,
        )
    return PluginRouteError("E_INTERNAL", "内部错误")


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except PluginRouteError:
        raise
    except (InstallError, SessionError, ConfigError, SourceError, DownloadError, ClientError) as exc:
        raise _map_exception(exc) from None
    except Exception as exc:  # noqa: BLE001 - 内部错误不外泄堆栈/路径
        raise PluginRouteError(
            "E_INTERNAL", sanitize_line(f"内部错误：{type(exc).__name__}", limit=120)
        ) from None


def _now_ms() -> int:
    return int(time.time() * 1000)


# --------------------------------------------------------------------------- #
# 安装根 Agent 主目录 ensure（b-1310）
# --------------------------------------------------------------------------- #
AGENT_HOME_LAST: dict[str, Any] = {}


def _agent_home_skill_source() -> str:
    """共享源 skill 目录（与运行时数据根同口径；读不到时回默认根）。"""
    try:
        from adapters.ui import settings as ui_settings

        return str(ui_settings.effective_data_paths()["skill_source"])
    except Exception:  # noqa: BLE001
        from adapters import data_root as data_root_mod

        return str(data_root_mod.skill_source_dir(data_root_mod.default_data_root()))


def ensure_agent_home(
    install_root: Any = None,
    *,
    skill_source_dir: Any = None,
    data_root: Any = None,
) -> dict[str, Any]:
    """幂等维护安装根 ``CLAUDE.md`` / ``AGENTS.md`` / ``.claude/settings.json`` / skill 挂载。"""
    try:
        root = str(install_root) if install_root else sessions.resolve_agent_cwd()
    except Exception as exc:  # noqa: BLE001
        result: dict[str, Any] = {
            "ok": False,
            "skipped": "cwd-unresolved",
            "error": sanitize_line(f"{type(exc).__name__}: {exc}", limit=200),
            "conflicts": [],
            "errors": [],
        }
        AGENT_HOME_LAST.clear()
        AGENT_HOME_LAST.update(result)
        return result
    if skill_source_dir is not None:
        source: Any = skill_source_dir
    elif data_root is not None:
        from adapters import data_root as data_root_mod

        source = data_root_mod.skill_source_dir(data_root)
    else:
        source = _agent_home_skill_source()
    try:
        result = agent_home_contract.ensure_agent_home(root, skill_source_dir=source)
    except Exception as exc:  # noqa: BLE001 - ensure 失败不阻断会话启动
        result = {
            "ok": False,
            "installRoot": str(root),
            "error": sanitize_line(f"{type(exc).__name__}: {exc}", limit=200),
            "conflicts": [],
            "errors": [{"path": "", "reason": sanitize_line(str(exc), limit=200)}],
        }
    AGENT_HOME_LAST.clear()
    AGENT_HOME_LAST.update(result)
    return result


def _auto_ensure_agent_home() -> dict[str, Any]:
    """session/start 前的自动 ensure：开发态仓库根与安装根同一口径（b-1322 不再跳过 .git checkout）。"""
    try:
        root = sessions.resolve_agent_cwd()
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "skipped": "cwd-unresolved",
            "error": sanitize_line(f"{type(exc).__name__}: {exc}", limit=200),
        }
    return ensure_agent_home(root)


def _configured_cli_paths(settings: dict[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for provider in ("claude", "codex", "dsh"):
        block = (settings.get("providers") or {}).get(provider) or {}
        out[provider] = str(block.get("cliPath") or "")
    return out


def _probe_env(fresh: bool, settings: dict[str, Any]) -> dict[str, Any]:
    try:
        return env_probe.probe_environment(
            fresh=bool(fresh), configured_cli_paths=_configured_cli_paths(settings)
        )
    except Exception as exc:  # noqa: BLE001
        raise PluginRouteError(
            "E_ENV_PROBE_FAILED", sanitize_line(f"环境探测失败：{exc}", limit=200)
        ) from None


# --------------------------------------------------------------------------- #
# 设置 / 状态 / 凭据
# --------------------------------------------------------------------------- #
def _state(ctx: Any) -> dict[str, Any]:
    fresh = ctx.flag("fresh")
    settings = agent_config.load_settings()
    env_snapshot = _probe_env(fresh, settings)
    return {
        "schemaVersion": 1,
        "pluginId": PLUGIN_ID,
        "pluginVersion": PLUGIN_VERSION,
        "platform": env_snapshot.get("platform"),
        "arch": env_snapshot.get("arch"),
        "env": env_snapshot,
        "settings": agent_config.public_settings(settings),
        "sessions": sessions.list_sessions(),
        "agentHome": dict(AGENT_HOME_LAST) if AGENT_HOME_LAST else None,
        "checkedAt": _now_ms(),
    }


def _settings_update(ctx: Any) -> dict[str, Any]:
    payload = _json_body(ctx, MAX_SETTINGS_BYTES)
    updated = _call(agent_config.update_settings, payload)
    return {"settings": agent_config.public_settings(updated)}


# --------------------------------------------------------------------------- #
# 来源
# --------------------------------------------------------------------------- #
def _sources(ctx: Any) -> dict[str, Any]:
    target = str(ctx.query_first("target") or "").strip().lower()
    if target not in ("node", "npm"):
        raise PluginRouteError("E_USAGE", "target 必须是 node 或 npm")
    settings = agent_config.load_settings()
    install_cfg = settings.get("install") or {}
    opts = installers._source_opts(settings, target)
    proxy = opts.get("proxy") or None
    if ctx.flag("refresh"):
        sources.clear_probe_cache()
    if target == "node":
        platform = "win32" if sys.platform.startswith("win") else ("darwin" if sys.platform == "darwin" else sys.platform)
        arch = env_probe.normalize_arch(
            os.environ.get("PROCESSOR_ARCHITECTURE")
            or (os.uname().machine if hasattr(os, "uname") else "x64")
        )
        candidates = sources.node_candidates(
            platform=platform,
            arch=arch,
            version=sources.NODE_TARGET_VERSION,
            source_mode=opts["source_mode"],
            source_id=opts["source_id"],
            source_order=opts["source_order"],
        )
    else:
        candidates = sources.npm_candidates(
            sources.DSH_PACKAGE,
            sources.DSH_PACKAGE_SPEC.rsplit("@", 1)[1],
            source_mode=opts["source_mode"],
            source_id=opts["source_id"],
            source_order=opts["source_order"],
            probe_package=sources.DSH_PACKAGE,
        )
    probed = _call(sources.probe_candidates, candidates, proxy=proxy)
    return {
        "target": target,
        "candidates": probed,
        "checkedAt": _now_ms(),
        "proxyConfigured": bool(install_cfg.get("proxyUrl")),
        "sourceMode": install_cfg.get("sourceMode", "auto"),
        "sourceId": (install_cfg.get("sourceId") or {}).get(target, ""),
    }


# --------------------------------------------------------------------------- #
# 安装任务
# --------------------------------------------------------------------------- #
def _install_plan(ctx: Any) -> dict[str, Any]:
    payload = _json_body(ctx, MAX_PLAN_BYTES)
    target = payload.get("target")
    action = payload.get("action", "install")
    source_id = str(payload.get("sourceId") or "")
    version = payload.get("version")
    settings = agent_config.load_settings()
    plan = _call(
        installers.build_plan,
        target,
        action,
        settings=settings,
        source_id=source_id,
        version=version,
    )
    return plan


def _install_start(ctx: Any) -> dict[str, Any]:
    payload = _json_body(ctx, MAX_START_BYTES)
    plan_id = payload.get("planId")
    confirm_token = payload.get("confirmToken")
    job = _call(installers.start_plan, plan_id, confirm_token, background=True)
    return {"jobId": job.get("id"), "job": job}


def _install_cancel(ctx: Any) -> dict[str, Any]:
    payload = _json_body(ctx, MAX_START_BYTES)
    job_id = str(payload.get("jobId") or "").strip()
    if not job_id:
        raise PluginRouteError("E_USAGE", "缺少 jobId")
    job = jobs.get_job(job_id)
    if job is None:
        raise PluginRouteError("E_JOB_NOT_FOUND", f"未找到安装任务：{job_id}")
    cancelled = jobs.cancel_job(job_id)
    latest = jobs.get_job(job_id) or job
    return {"cancelled": bool(cancelled), "jobId": job_id, "job": latest}


def _install_job(ctx: Any) -> dict[str, Any]:
    job_id = str(ctx.query_first("jobId") or "").strip()
    if not job_id:
        raise PluginRouteError("E_USAGE", "缺少 jobId 查询参数")
    job = jobs.get_job(job_id)
    if job is None:
        raise PluginRouteError("E_JOB_NOT_FOUND", f"未找到安装任务：{job_id}")
    return {"job": job}


def _sse_write(ctx: Any, event: str, payload: Any) -> None:
    ctx.write(event_stream.format_sse(event, payload))


def _install_events(ctx: Any) -> None:
    job_id = str(ctx.query_first("jobId") or "").strip()
    if not job_id:
        raise PluginRouteError("E_USAGE", "缺少 jobId 查询参数")
    sub = jobs.subscribe(job_id)
    if sub is None:
        raise PluginRouteError("E_JOB_NOT_FOUND", f"未找到安装任务：{job_id}")
    try:
        ctx.write(b"retry: 1000\n\n")
        last_write = time.monotonic()
        while True:
            if ctx.is_closed():
                break
            try:
                message = sub.get(timeout=0.2)
            except queue.Empty:
                if time.monotonic() - last_write >= SSE_HEARTBEAT_SECONDS:
                    ctx.heartbeat()
                    last_write = time.monotonic()
                continue
            event = str(message.get("event") or "message")
            _sse_write(ctx, event, message)
            last_write = time.monotonic()
            if event in ("done", "error"):
                break
            if event == "snapshot":
                phase = ((message.get("data") or {}).get("phase") if isinstance(message.get("data"), dict) else "") or ""
                if phase in jobs.TERMINAL_PHASES:
                    break
    finally:
        jobs.unsubscribe(job_id, sub)


# --------------------------------------------------------------------------- #
# 会话
# --------------------------------------------------------------------------- #
def _session_start(ctx: Any) -> dict[str, Any]:
    payload = _json_body(ctx, MAX_SESSION_START_BYTES)
    try:
        _auto_ensure_agent_home()
    except Exception:  # noqa: BLE001 - 主目录 ensure 失败不阻断会话
        pass
    snapshot = _call(sessions.start_session, payload)
    session = snapshot.get("session") or {}
    return {
        "sessionId": session.get("id"),
        "session": session,
        "models": session.get("models") or [],
        "pendingInteractions": snapshot.get("pendingInteractions") or [],
        "recentEvents": snapshot.get("recentEvents") or [],
    }


def _session_message(ctx: Any) -> dict[str, Any]:
    payload = _json_body(ctx, MAX_MESSAGE_BYTES)
    return _call(
        sessions.send_message,
        payload.get("sessionId"),
        payload.get("text"),
        payload.get("mode", "queue"),
        payload.get("linkedContext"),
    )


def _session_stop(ctx: Any) -> dict[str, Any]:
    payload = _json_body(ctx, MAX_START_BYTES)
    return _call(sessions.stop_session, payload.get("sessionId"))


def _session_interrupt(ctx: Any) -> dict[str, Any]:
    payload = _json_body(ctx, MAX_START_BYTES)
    return _call(sessions.interrupt_session, payload.get("sessionId"))


def _session_update(ctx: Any) -> dict[str, Any]:
    payload = _json_body(ctx, MAX_SESSION_UPDATE_BYTES)
    return _call(sessions.update_session, payload.get("sessionId"), payload)


def _interaction_reply(ctx: Any) -> dict[str, Any]:
    payload = _json_body(ctx, MAX_REPLY_BYTES)
    reply_payload = {
        key: value
        for key, value in payload.items()
        if key not in ("sessionId", "interactionId")
    }
    return _call(
        sessions.reply_interaction,
        payload.get("sessionId"),
        payload.get("interactionId"),
        reply_payload,
    )


def _history(ctx: Any) -> dict[str, Any]:
    session_id = str(ctx.query_first("sessionId") or "").strip()
    if not session_id:
        raise PluginRouteError("E_USAGE", "缺少 sessionId 查询参数")
    return _call(
        sessions.get_history,
        session_id,
        limit=ctx.query_first("limit"),
        before=ctx.query_first("before"),
    )


def _context(ctx: Any) -> dict[str, Any]:
    session_id = str(ctx.query_first("sessionId") or "").strip()
    if not session_id:
        raise PluginRouteError("E_USAGE", "缺少 sessionId 查询参数")
    detail = ctx.query_first("detail")
    return _call(sessions.get_context_usage, session_id, detail)


def _session_compact(ctx: Any) -> dict[str, Any]:
    payload = _json_body(ctx, MAX_COMPACT_BYTES)
    return _call(sessions.compact_session, payload.get("sessionId"))


def _session_fork(ctx: Any) -> dict[str, Any]:
    payload = _json_body(ctx, MAX_FORK_BYTES)
    snapshot = _call(sessions.fork_session, payload.get("sessionId"))
    session = snapshot.get("session") or {}
    return {
        "sessionId": session.get("id"),
        "session": session,
        "models": session.get("models") or [],
        "pendingInteractions": snapshot.get("pendingInteractions") or [],
        "recentEvents": snapshot.get("recentEvents") or [],
        "forkedFrom": session.get("forkedFrom"),
    }


def _session_redaction_material() -> tuple[str, ...]:
    try:
        return tuple(agent_config.redaction_material())
    except Exception:  # noqa: BLE001
        return ()


def _events(ctx: Any) -> None:
    session_id = str(ctx.query_first("sessionId") or "").strip()
    if not session_id:
        raise PluginRouteError("E_USAGE", "缺少 sessionId 查询参数")
    try:
        runtime, sub = sessions.subscribe_events(session_id)
    except SessionError as exc:
        raise _map_exception(exc) from None
    material = _session_redaction_material()
    try:
        ctx.write(b"retry: 1000\n\n")
        snapshot = runtime.snapshot()
        snapshot_message = {
            "sessionId": session_id,
            "type": "snapshot",
            "ts": _now_ms(),
            "event": {"type": "snapshot", "sessionId": session_id, **snapshot},
        }
        _sse_write(ctx, "snapshot", redact_obj(snapshot_message, material))
        last_write = time.monotonic()
        while True:
            if ctx.is_closed():
                break
            try:
                message = sub.get(timeout=0.2)
            except queue.Empty:
                if time.monotonic() - last_write >= SSE_HEARTBEAT_SECONDS:
                    ctx.heartbeat()
                    last_write = time.monotonic()
                continue
            event_type = str(message.get("type") or "message")
            _sse_write(ctx, event_type, redact_obj(message, material))
            last_write = time.monotonic()
            event = message.get("event") if isinstance(message.get("event"), dict) else {}
            if event_type == "session_state" and str(event.get("state") or "") == "stopped":
                break
    finally:
        sessions.unsubscribe_events(runtime, sub)


# --------------------------------------------------------------------------- #
# 检查更新 / 外部打开 / 模型发现（b-1278）
# --------------------------------------------------------------------------- #
def _updates(ctx: Any) -> dict[str, Any]:
    settings = agent_config.load_settings()
    return _call(updates.get_updates, settings, refresh=bool(ctx.flag("refresh")))


def _open_external(ctx: Any) -> dict[str, Any]:
    payload = _json_body(ctx, MAX_PLAN_BYTES)
    allowed = {"target"}
    unknown = sorted(key for key in payload if key not in allowed)
    if unknown:
        raise PluginRouteError("E_USAGE", f"open-external 含未知字段：{', '.join(unknown)}")
    target = str(payload.get("target") or "").strip()
    try:
        url = updates.resolve_external_url(target)
    except ValueError:
        raise PluginRouteError(
            "E_USAGE",
            "open-external 只允许白名单目标（当前仅 ccSwitch）",
        ) from None
    try:
        opened = bool(webbrowser.open(url))
    except Exception as exc:  # noqa: BLE001
        raise PluginRouteError(
            "E_INTERNAL", sanitize_line(f"打开系统浏览器失败：{exc}", limit=200)
        ) from None
    return {"opened": opened, "target": target}


def _models(ctx: Any) -> dict[str, Any]:
    provider = str(ctx.query_first("provider") or "").strip()
    if provider not in agent_config.PROVIDERS:
        raise PluginRouteError(
            "E_USAGE", f"provider 必须是 {' / '.join(agent_config.PROVIDERS)} 之一"
        )
    return _call(discovery.discover_models, provider, refresh=bool(ctx.flag("refresh")))


# --------------------------------------------------------------------------- #
# 注册（加载期上下文内；路径相对、无 ..、POST 不占宿主保留尾段）
# --------------------------------------------------------------------------- #
register_plugin_route("GET", "state", _state)
register_plugin_route("POST", "settings", _settings_update)
register_plugin_route("GET", "sources", _sources)
register_plugin_route("POST", "install/plan", _install_plan)
register_plugin_route("POST", "install/start", _install_start)
register_plugin_route("POST", "install/cancel", _install_cancel)
register_plugin_route("GET", "install/job", _install_job)
register_plugin_route("GET", "install/events", _install_events, stream=True)
register_plugin_route("POST", "session/start", _session_start)
register_plugin_route("POST", "session/message", _session_message)
register_plugin_route("POST", "session/interrupt", _session_interrupt)
register_plugin_route("POST", "session/update", _session_update)
register_plugin_route("POST", "session/stop", _session_stop)
register_plugin_route("POST", "interaction/reply", _interaction_reply)
register_plugin_route("GET", "history", _history)
register_plugin_route("GET", "context", _context)
register_plugin_route("POST", "session/compact", _session_compact)
register_plugin_route("POST", "session/fork", _session_fork)
register_plugin_route("GET", "events", _events, stream=True)
register_plugin_route("GET", "updates", _updates)
register_plugin_route("POST", "open-external", _open_external)
register_plugin_route("GET", "models", _models)
