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
- ``POST session/message``          发送用户消息（queue/steer；可带 attachments 附件 id 列表 ≤5，b-1379；b-1280 首条正常消息注入冻结上下文，事件保留原文）
- ``POST session/attachments``      上传一个 base64 附件（白名单 pdf/txt/md/csv/xlsx/png/jpg/jpeg，≤10MB，落插件状态目录，b-1379）
- ``GET  session/attachment?id=``   按附件 id 读取元数据与 base64 字节（b-1382）
- ``POST session/queue``            队列三操作 steer / withdraw / discard（b-1365）
- ``POST session/stop``             停止会话并清理进程树（同时清空 pending 队列；b-1365 响应追加 queuedMessages/queueIds）
- ``POST session/interrupt``        只中断当前轮（保留会话/历史；b-1303；b-1365 可选 restoreQueued 把排队消息退回调用窗口）
- ``POST session/update``           实时更新当前会话 model / effort / permissionMode（b-1318）
- ``POST session/meta``             更新会话 title / archived / isPinned（b-1358）
- ``POST session/delete``           删除非 live 会话记录与历史文件（b-1358）
- ``POST interaction/reply``        审批 / 问答 / 计划回复
- ``GET  history?sessionId=&limit=&before=``  磁盘会话历史分页（seq 正序、limit 1..200）
- ``GET  history-directory?sessionId=``  只读对话目录索引（已存 user_message 的 seq/title 摘要，seq 升序；b-1348）
- ``GET  session-search?q=&limit=&archived=&scope=``  只读跨会话关键词搜索（b-1358）
- ``GET  context?sessionId=&detail=summary|full``  归一上下文用量（b-1269）
- ``POST session/compact``          手动压缩上下文（仅空闲会话 / 声明 compact 能力）
- ``POST session/fork``             整会话分叉（P0 空闲会话；新会话 id + 复制历史）
- ``GET  events?sessionId=``        SSE 统一事件流（先发 snapshot，再流式事件）
- ``GET  updates[?refresh=1]``      检查更新（node/npm/dsh/claude/codex + CC Switch；缓存/持久化）
- ``POST open-external``            仅允许目标 id（当前 ccSwitch → 官网固定地址，系统浏览器打开）
- ``GET  models?provider=``         模型发现（Claude/Codex/dsh/Hermes 初始化目录，写 discoveredModels）

所有错误统一映射为 ``PluginRouteError``（宿主信封 ``{ok:false,error:{code,message,hint,
action,details}}``）。停用插件即不加载入口、不注册路由。

安装与依赖页操作同时注册为插件动作（b-1385，``register_plugin_action``；CLI ``toxlib agent``
经 ``_post_plugin_action`` 调用，与 HTTP 路由共用同一实现，不新增路由）：

- ``agent-panel.env.probe``        重新探测环境（fresh）
- ``agent-panel.env.updates``      检查更新（refresh）
- ``agent-panel.env.plan``         生成安装 / 升级计划（target / action / sourceId / version）
- ``agent-panel.env.start``        按 planId + confirmToken 同步执行任务（返回 job）
- ``agent-panel.env.cancel``       请求取消任务（jobId）
- ``agent-panel.env.job``          查看任务状态（jobId）
- ``agent-panel.env.set-enabled``  provider 显示开关（provider / enabled）
- ``agent-panel.env.upgrade-all``  全部升级：按依赖顺序生成计划（execute 时串行同步执行）
"""

from __future__ import annotations

import atexit
import json
import os
import queue
import sys
import time
import webbrowser
from pathlib import Path
from typing import Any, Optional

from adapters import agent_home as agent_home_contract
from adapters.ui import event_stream
from adapters.ui.plugin_actions import PluginActionError, register_plugin_action
from adapters.ui.plugin_http import PluginRouteError, register_plugin_route

import agent_config
import attachments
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
# b-1379：附件上传单文件 ≤10MB；base64（10MB ≈13.98MB）+ JSON 余量，请求体上限 16MB
MAX_ATTACHMENT_UPLOAD_BYTES = 16 * 1024 * 1024
MAX_REPLY_BYTES = 256 * 1024
MAX_COMPACT_BYTES = 8 * 1024
MAX_FORK_BYTES = 16 * 1024
MAX_SESSION_UPDATE_BYTES = 8 * 1024
MAX_SESSION_META_BYTES = 8 * 1024
MAX_SESSION_DELETE_BYTES = 8 * 1024
MAX_QUEUE_BYTES = 8 * 1024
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
    if isinstance(exc, (InstallError, SessionError, ConfigError, SourceError, DownloadError, ClientError, attachments.AttachmentError)):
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
    except (InstallError, SessionError, ConfigError, SourceError, DownloadError, ClientError, attachments.AttachmentError) as exc:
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
    for provider in agent_config.PROVIDERS:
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
# b-1389：「复制提示词」路径解析与文案（GET state.copyPrompt，不新增路由）
# --------------------------------------------------------------------------- #
def _copy_prompt_paths() -> dict[str, str]:
    """解析提示词里的 skill / CLI 路径；解析不出的给空串，不伪造。"""
    install_root = ""
    try:
        from adapters import updater as updater_mod

        resolved = updater_mod.resolve_install_dir()
        install_root = str(resolved) if resolved else ""
    except Exception:  # noqa: BLE001 - 路径解析失败按空串处理
        install_root = ""
    data_root = ""
    skill_source = ""
    try:
        from adapters.ui import settings as ui_settings

        effective = ui_settings.effective_data_paths()
        data_root = str(effective.get("data_root") or "")
        skill_source = str(effective.get("skill_source") or "")
    except Exception:  # noqa: BLE001
        try:
            from adapters import data_root as data_root_mod

            default_root = data_root_mod.default_data_root()
            data_root = str(default_root)
            skill_source = str(data_root_mod.skill_source_dir(default_root))
        except Exception:  # noqa: BLE001
            data_root = ""
            skill_source = ""
    skill_repo = ""
    repo_candidates: list[Path] = []
    if install_root:
        repo_candidates.append(Path(install_root) / "tools" / "mac" / "skill" / "toxlib")
    try:
        from adapters import resource_paths

        repo_candidates.append(resource_paths.bundle_root() / "tools" / "mac" / "skill" / "toxlib")
    except Exception:  # noqa: BLE001
        pass
    for candidate in repo_candidates:
        try:
            if (candidate / "SKILL.md").is_file():
                skill_repo = str(candidate)
                break
        except OSError:
            continue
    try:
        home = Path.home()
    except Exception:  # noqa: BLE001
        home = None
    is_windows = sys.platform.startswith("win")
    if home is None:
        cli_shim = ""
    elif is_windows:
        cli_shim = str(home / ".local" / "bin" / "toxlib.cmd")
    else:
        cli_shim = str(home / ".local" / "bin" / "toxlib")
    if not install_root:
        cli_exe = ""
    elif is_windows:
        cli_exe = str(Path(install_root) / ".venv" / "Scripts" / "toxlib.exe")
    else:
        cli_exe = str(Path(install_root) / ".venv" / "bin" / "toxlib")
    return {
        "skillSource": skill_source,
        "skillRepo": skill_repo,
        "installRoot": install_root,
        "dataRoot": data_root,
        "cliExe": cli_exe,
        "cliShim": cli_shim,
    }


def _copy_prompt_text(paths: dict[str, str]) -> str:
    platform_name = "Windows" if sys.platform.startswith("win") else (
        "macOS" if sys.platform == "darwin" else sys.platform
    )
    lines = [
        "请帮我配置并使用本机的 toxlib（toxlib 实验工作台）。",
        "",
        "目标：确认你已能读取 toxlib skill 并调用 toxlib CLI；如果还没有配置好，请先告诉我需要做哪些配置。",
        "",
        "位置与入口：",
    ]
    skill_source = paths.get("skillSource") or ""
    skill_repo = paths.get("skillRepo") or ""
    if skill_source:
        lines.append(f"- skill 共享源目录：{skill_source}")
        lines.append(f"  - 先阅读：{os.path.join(skill_source, 'SKILL.md')}")
    if skill_repo and skill_repo != skill_source:
        lines.append(f"- skill 随包目录：{skill_repo}")
        lines.append(f"  - 入口：{os.path.join(skill_repo, 'SKILL.md')}")
    if not skill_source and not skill_repo:
        lines.append("- skill 目录未能解析；请先确认 toxlib 安装位置或询问我。")
    cli_exe = paths.get("cliExe") or ""
    cli_shim = paths.get("cliShim") or ""
    if cli_exe:
        lines.append(f"- CLI 可执行文件：{cli_exe}")
        lines.append(f"  - 可运行 `\"{cli_exe}\" --help` 与 `\"{cli_exe}\" agent --help` 查看命令入口")
    if cli_shim:
        lines.append(f"- CLI shim：{cli_shim}")
        lines.append("  - 可运行 `toxlib --help` 与 `toxlib agent --help` 查看命令入口")
    if not cli_exe and not cli_shim:
        lines.append("- CLI 路径未能解析；可先运行 `toxlib --help` 与 `toxlib agent --help` 确认入口。")
    lines.extend(
        [
            "",
            "要求：",
            "1. 使用前先读 skill 目录下的 SKILL.md（及其中按需指向的 references/）。",
            "2. 涉及安装、升级、卸载、改动配置（设置页 / 环境变量 / 安装与依赖等任何变更）前，必须先向我确认，不要擅自执行。",
            "3. 凭据（API key / token 等）由我本机的外部凭据工具或原生 CLI 配置；toxlib 不自管凭据，请不要要求我把密钥写入 toxlib 配置。",
            "4. 操作项目数据只走 toxlib CLI，不要直接修改项目里的 JSON 文件；项目命令显式传 `--project <项目根>`。",
            f"5. 当前平台：{platform_name}。",
        ]
    )
    return "\n".join(lines)


def _copy_prompt() -> dict[str, Any]:
    paths = _copy_prompt_paths()
    return {"paths": paths, "text": _copy_prompt_text(paths)}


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
        "copyPrompt": _copy_prompt(),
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
        payload.get("attachments"),
    )


def _session_attachments(ctx: Any) -> dict[str, Any]:
    """POST session/attachments（b-1379）：base64 上传一个附件，校验并落插件状态目录。"""
    payload = _json_body(ctx, MAX_ATTACHMENT_UPLOAD_BYTES)
    return _call(attachments.upload_attachment, payload)


def _session_attachment(ctx: Any) -> dict[str, Any]:
    """GET session/attachment?id=（b-1382）：按 id 读取附件元数据与 base64 字节。"""
    attachment_id = ctx.query_first("id")
    if attachment_id is None or str(attachment_id) == "":
        raise PluginRouteError("E_USAGE", "缺少 id 查询参数")
    return _call(attachments.read_attachment, attachment_id)


def _session_stop(ctx: Any) -> dict[str, Any]:
    payload = _json_body(ctx, MAX_START_BYTES)
    return _call(sessions.stop_session, payload.get("sessionId"))


def _session_interrupt(ctx: Any) -> dict[str, Any]:
    payload = _json_body(ctx, MAX_START_BYTES)
    restore = payload.get("restoreQueued", False)
    if not isinstance(restore, bool):
        raise PluginRouteError("E_USAGE", "restoreQueued 必须是布尔值")
    return _call(sessions.interrupt_session, payload.get("sessionId"), restore_queued=restore)


def _session_queue(ctx: Any) -> dict[str, Any]:
    payload = _json_body(ctx, MAX_QUEUE_BYTES)
    allowed = {"sessionId", "queueId", "action"}
    unknown = sorted(key for key in payload if key not in allowed)
    if unknown:
        raise PluginRouteError(
            "E_USAGE", f"session/queue 含未知字段：{', '.join(unknown)}"
        )
    return _call(
        sessions.queue_action,
        payload.get("sessionId"),
        payload.get("queueId"),
        payload.get("action"),
    )


def _session_update(ctx: Any) -> dict[str, Any]:
    payload = _json_body(ctx, MAX_SESSION_UPDATE_BYTES)
    return _call(sessions.update_session, payload.get("sessionId"), payload)


def _session_meta(ctx: Any) -> dict[str, Any]:
    payload = _json_body(ctx, MAX_SESSION_META_BYTES)
    return _call(sessions.update_session_meta, payload.get("sessionId"), payload)


def _session_delete(ctx: Any) -> dict[str, Any]:
    payload = _json_body(ctx, MAX_SESSION_DELETE_BYTES)
    allowed = {"sessionId"}
    unknown = sorted(key for key in payload if key not in allowed)
    if unknown:
        raise PluginRouteError(
            "E_USAGE", f"session/delete 含未知字段：{', '.join(unknown)}"
        )
    return _call(sessions.delete_session, payload.get("sessionId"))


def _session_search(ctx: Any) -> dict[str, Any]:
    return _call(
        sessions.search_sessions,
        ctx.query_first("q"),
        limit=ctx.query_first("limit"),
        archived=ctx.query_first("archived"),
        scope=ctx.query_first("scope"),
    )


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


def _history_directory(ctx: Any) -> dict[str, Any]:
    session_id = str(ctx.query_first("sessionId") or "").strip()
    if not session_id:
        raise PluginRouteError("E_USAGE", "缺少 sessionId 查询参数")
    return _call(sessions.get_history_directory, session_id)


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
        # b-1656：subscribe 先于 snapshot，其间 emit 的事件会同时进快照 recentEvents 与订阅队列；
        # 记录快照最新 seq，队列里 seq<=快照最新 seq 的事件跳过，消除重复投递。
        snapshot_seq = 0
        recent_events = snapshot.get("recentEvents") if isinstance(snapshot, dict) else None
        if isinstance(recent_events, list):
            for item in recent_events:
                seq = item.get("seq") if isinstance(item, dict) else None
                if isinstance(seq, int) and not isinstance(seq, bool) and seq > snapshot_seq:
                    snapshot_seq = seq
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
            event = message.get("event") if isinstance(message.get("event"), dict) else {}
            stalled = event_type == "session_state" and str(event.get("state") or "") == "stopped"
            seq = event.get("seq")
            if (
                snapshot_seq
                and isinstance(seq, int)
                and not isinstance(seq, bool)
                and seq <= snapshot_seq
            ):
                if stalled:
                    break
                continue
            _sse_write(ctx, event_type, redact_obj(message, material))
            last_write = time.monotonic()
            if stalled:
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
            "open-external 只允许白名单目标（当前仅 ccSwitch / hermes）",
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
register_plugin_route("POST", "session/attachments", _session_attachments)
register_plugin_route("GET", "session/attachment", _session_attachment)
register_plugin_route("POST", "session/queue", _session_queue)
register_plugin_route("POST", "session/interrupt", _session_interrupt)
register_plugin_route("POST", "session/update", _session_update)
register_plugin_route("POST", "session/meta", _session_meta)
register_plugin_route("POST", "session/delete", _session_delete)
register_plugin_route("POST", "session/stop", _session_stop)
register_plugin_route("POST", "interaction/reply", _interaction_reply)
register_plugin_route("GET", "history", _history)
register_plugin_route("GET", "history-directory", _history_directory)
register_plugin_route("GET", "session-search", _session_search)
register_plugin_route("GET", "context", _context)
register_plugin_route("POST", "session/compact", _session_compact)
register_plugin_route("POST", "session/fork", _session_fork)
register_plugin_route("GET", "events", _events, stream=True)
register_plugin_route("GET", "updates", _updates)
register_plugin_route("POST", "open-external", _open_external)
register_plugin_route("GET", "models", _models)

# E4（b-1625 / b-1627）：只在真正的界面进程（``python -m adapters.ui``，含 Windows/macOS
# 启动器与重启子进程）加载插件后触发一次保活会话恢复；任意 ``toxlib`` CLI / 工具 / 测试
# 进程同样经 ``load_plugins()`` 导入本模块，import 期不得恢复、不得 build_client、不得改写
# 共享 sessions.json（b-1626 C1）。
def _is_ui_process() -> bool:
    """当前进程是否为界面入口（``-m adapters.ui`` 或直接运行 ``adapters/ui/__main__.py``）。"""
    main_mod = sys.modules.get("__main__")
    spec = getattr(main_mod, "__spec__", None)
    # ``python -m adapters.ui`` 下 ``__main__.__spec__.name`` 实测为 ``adapters.ui.__main__``。
    if str(getattr(spec, "name", "") or "") in ("adapters.ui", "adapters.ui.__main__"):
        return True
    main_file = str(getattr(main_mod, "__file__", "") or "").replace("\\", "/")
    return main_file.endswith("/adapters/ui/__main__.py")


def _maybe_start_boot_restore() -> bool:
    """界面进程加载插件后触发一次启动恢复（幂等）；非界面进程零副作用并返回 False。"""
    if not _is_ui_process():
        return False
    try:
        return bool(sessions.start_boot_restore_async())
    except Exception:  # noqa: BLE001 - 启动恢复异常不得影响插件加载
        return False


_maybe_start_boot_restore()


# --------------------------------------------------------------------------- #
# 插件动作（b-1385）：安装与依赖页操作 CLI 化
#
# 处理器直接调 env_probe / updates / installers / agent_config 现有纯函数，与 HTTP 路由
# 共用同一实现；不经 HTTP、不新增路由（provides 仍 29）。CLI 经
# adapters/cli/app.py 的 `agent` 组 → _post_plugin_action 调用。
# 注意：env.start / env.upgrade-all(--execute) 同步执行（background=False），
# 避免 CLI 进程退出杀后台线程；计划经 installers 落盘，agent plan → agent start 可跨进程。
# --------------------------------------------------------------------------- #
ACTION_ENV_PROBE = "agent-panel.env.probe"
ACTION_ENV_UPDATES = "agent-panel.env.updates"
ACTION_ENV_PLAN = "agent-panel.env.plan"
ACTION_ENV_START = "agent-panel.env.start"
ACTION_ENV_CANCEL = "agent-panel.env.cancel"
ACTION_ENV_JOB = "agent-panel.env.job"
ACTION_ENV_SET_ENABLED = "agent-panel.env.set-enabled"
ACTION_ENV_UPGRADE_ALL = "agent-panel.env.upgrade-all"

ENV_ACTION_IDS = (
    ACTION_ENV_PROBE,
    ACTION_ENV_UPDATES,
    ACTION_ENV_PLAN,
    ACTION_ENV_START,
    ACTION_ENV_CANCEL,
    ACTION_ENV_JOB,
    ACTION_ENV_SET_ENABLED,
    ACTION_ENV_UPGRADE_ALL,
)


def _action_call(fn, *args, **kwargs):
    """把 installers / updates / agent_config 的业务错误翻成 PluginActionError（稳定错误码）。"""
    try:
        return fn(*args, **kwargs)
    except PluginActionError:
        raise
    except PluginRouteError as exc:
        raise PluginActionError(
            exc.code, exc.message, hint=exc.hint, action=exc.action, details=exc.details or None
        ) from None
    except (
        InstallError,
        SessionError,
        ConfigError,
        SourceError,
        DownloadError,
        ClientError,
        attachments.AttachmentError,
    ) as exc:
        raise PluginActionError(
            getattr(exc, "code", "E_INTERNAL"),
            getattr(exc, "message", str(exc)),
            hint=getattr(exc, "hint", ""),
            details=getattr(exc, "details", None) or None,
        ) from None
    except Exception as exc:  # noqa: BLE001 - 不外泄堆栈/路径
        raise PluginActionError(
            "E_INTERNAL", sanitize_line(f"内部错误：{type(exc).__name__}", limit=120)
        ) from None


def _action_payload(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise PluginActionError("E_SCHEMA_INVALID", "插件动作 payload 必须是 JSON 对象")
    return payload


def _action_check_keys(payload: dict[str, Any], allowed: set[str], action: str) -> None:
    unknown = sorted(key for key in payload if key not in allowed)
    if unknown:
        raise PluginActionError(
            "E_USAGE", f"{action} 含未知字段：{', '.join(unknown)}"
        )


def _action_required(payload: dict[str, Any], key: str) -> str:
    value = payload.get(key)
    text = str(value).strip() if value is not None else ""
    if not text:
        raise PluginActionError("E_USAGE", f"缺少 {key}")
    return text


def _action_env_probe(payload: Any) -> dict[str, Any]:
    body = _action_payload(payload)
    _action_check_keys(body, {"fresh"}, ACTION_ENV_PROBE)
    settings = agent_config.load_settings()
    snapshot = _action_call(_probe_env, bool(body.get("fresh", True)), settings)
    return {
        "schemaVersion": 1,
        "pluginId": PLUGIN_ID,
        "pluginVersion": PLUGIN_VERSION,
        "platform": snapshot.get("platform"),
        "arch": snapshot.get("arch"),
        "env": snapshot,
        "settings": agent_config.public_settings(settings),
        "checkedAt": _now_ms(),
    }


def _action_env_updates(payload: Any) -> dict[str, Any]:
    body = _action_payload(payload)
    _action_check_keys(body, {"refresh"}, ACTION_ENV_UPDATES)
    settings = agent_config.load_settings()
    return _action_call(updates.get_updates, settings, refresh=bool(body.get("refresh", False)))


def _action_env_plan(payload: Any) -> dict[str, Any]:
    body = _action_payload(payload)
    _action_check_keys(body, {"target", "action", "sourceId", "version"}, ACTION_ENV_PLAN)
    target = _action_required(body, "target")
    action = str(body.get("action") or "install")
    settings = agent_config.load_settings()
    return _action_call(
        installers.build_plan,
        target,
        action,
        settings=settings,
        source_id=str(body.get("sourceId") or ""),
        version=body.get("version"),
    )


def _action_env_start(payload: Any) -> dict[str, Any]:
    body = _action_payload(payload)
    _action_check_keys(body, {"planId", "confirmToken"}, ACTION_ENV_START)
    plan_id = _action_required(body, "planId")
    token = body.get("confirmToken")
    job = _action_call(installers.start_plan, plan_id, token, background=False)
    return {"jobId": job.get("id"), "job": job}


def _action_env_cancel(payload: Any) -> dict[str, Any]:
    body = _action_payload(payload)
    _action_check_keys(body, {"jobId"}, ACTION_ENV_CANCEL)
    job_id = _action_required(body, "jobId")
    job = jobs.get_job(job_id)
    if job is None:
        raise PluginActionError("E_JOB_NOT_FOUND", f"未找到安装任务：{job_id}")
    cancelled = jobs.cancel_job(job_id)
    latest = jobs.get_job(job_id) or job
    return {"cancelled": bool(cancelled), "jobId": job_id, "job": latest}


def _action_env_job(payload: Any) -> dict[str, Any]:
    body = _action_payload(payload)
    _action_check_keys(body, {"jobId"}, ACTION_ENV_JOB)
    job_id = _action_required(body, "jobId")
    job = jobs.get_job(job_id)
    if job is None:
        raise PluginActionError("E_JOB_NOT_FOUND", f"未找到安装任务：{job_id}")
    return {"job": job}


def _action_env_set_enabled(payload: Any) -> dict[str, Any]:
    body = _action_payload(payload)
    _action_check_keys(body, {"provider", "enabled"}, ACTION_ENV_SET_ENABLED)
    provider = _action_required(body, "provider")
    if provider not in agent_config.PROVIDERS:
        raise PluginActionError(
            "E_USAGE", f"provider 必须是 {' / '.join(agent_config.PROVIDERS)} 之一"
        )
    if "enabled" not in body or not isinstance(body.get("enabled"), bool):
        raise PluginActionError("E_USAGE", "enabled 必须是布尔值")
    updated = _action_call(
        agent_config.update_settings,
        {"providers": {provider: {"enabled": bool(body["enabled"])}}},
    )
    return {"settings": agent_config.public_settings(updated)}


def _upgrade_all_targets(env_snapshot: dict[str, Any], updates_payload: dict[str, Any]) -> list[str]:
    """与前端 installRowGroups / UPGRADE_ORDER 同口径：按 node→npm→dsh→claude→codex 找需升级目标。"""
    node = env_snapshot.get("node") if isinstance(env_snapshot.get("node"), dict) else {}
    npm = env_snapshot.get("npm") if isinstance(env_snapshot.get("npm"), dict) else {}
    clis = {
        item.get("id"): item
        for item in env_snapshot.get("clis") or []
        if isinstance(item, dict)
    }
    targets = updates_payload.get("targets") if isinstance(updates_payload.get("targets"), dict) else {}
    out: list[str] = []
    for target in ("node", "npm", "dsh", "claude", "codex"):
        upd = targets.get(target) if isinstance(targets.get(target), dict) else {}
        if target == "node":
            if bool(node.get("found")) and (
                bool(upd.get("updateAvailable")) or not bool(node.get("satisfies_dsh"))
            ):
                out.append(target)
        elif target == "npm":
            if bool(npm.get("found")) and bool(upd.get("updateAvailable")):
                out.append(target)
        elif target == "dsh":
            cli = clis.get("dsh") if isinstance(clis.get("dsh"), dict) else {}
            pinned_ok = upd.get("pinnedOk")
            if pinned_ok is None:
                pinned_ok = cli.get("pinned_ok")
            if bool(cli.get("found")) and (
                bool(upd.get("updateAvailable")) or pinned_ok is False
            ):
                out.append(target)
        else:
            cli = clis.get(target) if isinstance(clis.get(target), dict) else {}
            if bool(cli.get("found")) and bool(upd.get("updateAvailable")):
                out.append(target)
    return out


def _action_env_upgrade_all(payload: Any) -> dict[str, Any]:
    body = _action_payload(payload)
    _action_check_keys(body, {"refresh", "execute", "targets"}, ACTION_ENV_UPGRADE_ALL)
    refresh = bool(body.get("refresh", True))
    execute = bool(body.get("execute", False))
    settings = agent_config.load_settings()
    env_snapshot = _action_call(_probe_env, True, settings)
    upd = _action_call(updates.get_updates, settings, refresh=refresh)
    selected = _upgrade_all_targets(env_snapshot, upd)
    wanted = body.get("targets")
    if isinstance(wanted, list) and wanted:
        wanted_set = {str(item) for item in wanted}
        selected = [target for target in selected if target in wanted_set]
    plans: list[dict[str, Any]] = []
    for target in selected:
        plan = _action_call(
            installers.build_plan, target, "update", env=env_snapshot, settings=settings
        )
        plans.append({"target": target, "plan": plan})
    executed: list[dict[str, Any]] = []
    if execute:
        for item in plans:
            plan = item["plan"]
            target = item["target"]
            if plan.get("blocked"):
                executed.append(
                    {
                        "target": target,
                        "status": "blocked",
                        "errorCode": plan.get("blockedCode"),
                        "errorMessage": plan.get("blockedMessage"),
                    }
                )
                continue
            try:
                job = installers.start_plan(
                    plan["planId"], plan["confirmToken"], background=False
                )
                executed.append(
                    {
                        "target": target,
                        "status": job.get("phase"),
                        "jobId": job.get("id"),
                        "errorCode": job.get("errorCode"),
                        "errorMessage": job.get("errorMessage"),
                    }
                )
            except InstallError as exc:
                executed.append(
                    {
                        "target": target,
                        "status": "failed",
                        "errorCode": exc.code,
                        "errorMessage": exc.message,
                    }
                )
    return {
        "refreshedAt": upd.get("checkedAt"),
        "targets": [item["target"] for item in plans],
        "plans": plans,
        "execute": execute,
        "executed": executed,
    }


_ENV_ACTION_HANDLERS = {
    ACTION_ENV_PROBE: _action_env_probe,
    ACTION_ENV_UPDATES: _action_env_updates,
    ACTION_ENV_PLAN: _action_env_plan,
    ACTION_ENV_START: _action_env_start,
    ACTION_ENV_CANCEL: _action_env_cancel,
    ACTION_ENV_JOB: _action_env_job,
    ACTION_ENV_SET_ENABLED: _action_env_set_enabled,
    ACTION_ENV_UPGRADE_ALL: _action_env_upgrade_all,
}
for _action_id, _handler in _ENV_ACTION_HANDLERS.items():
    register_plugin_action(_action_id, _handler)
