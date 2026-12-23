"""模型发现（agent-panel 1.6.0，b-1278，按 Claudian 语义）。

- ``GET models?provider=claude|codex|dsh|hermes[&refresh=1]``：启动一次该 provider 的真实 CLI
  初始化流程（Claude stream-json initialize / Codex app-server ``initialize + model/list`` /
  dsh ``models/catalog``），拿到模型目录（Claude 另取 ``available_output_styles``）后立即停止；
- 结果写入 ``settings.json`` 的 ``providers.<p>.discoveredModels``（Claude 另写
  ``discoveredOutputStyles``），供设置页模型启用列表 / 不可用标记 / 别名 / 排序使用；
- 内存缓存 300s，``refresh=1`` 强制重新发现；不修改 ``visibleModels``（是否启用仍由用户决定）；
- 发现失败按客户端稳定错误码返回，不伪造模型；测试全部 monkeypatch 或桩，不启动真实 CLI。
"""

from __future__ import annotations

import copy
import os
import threading
import time
from pathlib import Path
from typing import Any, Optional

from adapters.ui import plugin_state
import agent_config
import env_probe
from claude_client import ClaudeClient
from client_base import ClientError
from codex_client import CodexClient
from dsh_client import DshClient
from hermes_client import HermesClient
from sessions import SessionError

PLUGIN_ID = "agent-panel"
CACHE_TTL_SECONDS = 300.0
# 与 ClaudeClient.INIT_TIMEOUT_SECONDS（60s）对齐：wrapper/shim 多跳冷启动时留足握手时间
DISCOVERY_TIMEOUT_SECONDS = 60.0

_LOCK = threading.RLock()
_CACHE: dict[str, dict[str, Any]] = {}


def reset_discovery_cache_for_tests() -> None:
    with _LOCK:
        _CACHE.clear()


def _now_ms() -> int:
    return int(time.time() * 1000)


def _provider_settings(provider: str, settings: dict[str, Any]) -> dict[str, Any]:
    merged = agent_config.default_provider_settings(provider)
    block = (settings.get("providers") or {}).get(provider)
    if isinstance(block, dict):
        merged.update(block)
    return merged


def _work_dir() -> Path:
    root = Path(plugin_state.plugin_state_dir(PLUGIN_ID, create=True)) / "tmp" / "discover"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _auto_cli_candidate_hint(
    provider: str, snapshot: dict[str, Any], explicit_path: str = ""
) -> str:
    """给出与显式 cliPath 不同的自动检测候选提示（不擅自替换用户路径）。"""
    cli = env_probe.cli_by_id(snapshot, provider) or {}
    options = [
        item
        for item in (cli.get("candidates") or [])
        if isinstance(item, dict) and item.get("path")
    ]
    if explicit_path:
        explicit_norm = os.path.normcase(os.path.normpath(str(explicit_path)))
        options = [
            item
            for item in options
            if item.get("source") != "configured"
            and os.path.normcase(os.path.normpath(str(item.get("path") or ""))) != explicit_norm
        ]
    if not options:
        return ""
    best = options[0]
    version = f" v{best.get('version')}" if best.get("version") else ""
    source = str(best.get("source") or "auto")
    return (
        f"自动检测到 {source}{version}（{best.get('path')}）；"
        "可在设置页点击「清空并恢复自动检测」"
    )


def _resolve_cli(
    provider: str, cfg: dict[str, Any], snapshot: dict[str, Any]
) -> tuple[str, dict[str, Any]]:
    explicit = str(cfg.get("cliPath") or "").strip()
    if explicit:
        path = Path(explicit).expanduser()
        if not path.is_file():
            auto_hint = _auto_cli_candidate_hint(provider, snapshot, explicit)
            hint = "在设置中改正 cliPath 或留空使用自动探测"
            if auto_hint:
                hint = f"{hint}；{auto_hint}"
            raise SessionError(
                "E_CLI_NOT_FOUND",
                f"配置的 {provider} cliPath 不存在：{explicit}",
                hint=hint,
            )
        if provider == "dsh" and not str(explicit).lower().endswith((".js", ".mjs")):
            raise SessionError(
                "E_CLI_VERSION_UNSUPPORTED",
                "dsh 运行形态固定为 npm @deepseek-ai/dsh@0.3.0-rc.4 的 lib/bin.js 入口",
                hint="在 cliPath 指向 npm 包的 lib/bin.js（Desktop/DSH NEXT 不作为运行形态）",
            )
        return str(path), snapshot
    cli = env_probe.cli_by_id(snapshot, provider) or {}
    if cli.get("found") and cli.get("path"):
        if provider == "dsh" and not cli.get("pinned_ok"):
            raise SessionError(
                "E_CLI_VERSION_UNSUPPORTED",
                f"dsh 版本 {cli.get('version') or '未知'} 不是固定的 {env_probe.DSH_VERSION_PIN}",
                hint="在设置→安装中安装 @deepseek-ai/dsh@0.3.0-rc.4",
            )
        return str(cli["path"]), snapshot
    auto_hint = _auto_cli_candidate_hint(provider, snapshot)
    hint = "在设置页填写 cliPath，或到「安装与依赖」安装"
    if auto_hint:
        hint = f"{hint}；{auto_hint}"
    raise SessionError(
        "E_CLI_NOT_FOUND",
        f"未检测到 {provider} CLI，无法发现模型",
        hint=hint,
    )


def _normalize_effort_ids(raw: Any) -> list[str]:
    out: list[str] = []
    if not isinstance(raw, list):
        return out
    for item in raw:
        if isinstance(item, str):
            text = item.strip()
        elif isinstance(item, dict):
            text = str(
                item.get("id")
                or item.get("value")
                or item.get("reasoningEffort")
                or item.get("effort")
                or ""
            ).strip()
        else:
            text = ""
        if text and text not in out:
            out.append(text)
    return out


def _normalize_reasoning(raw: Any) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    if not isinstance(raw, list):
        return rows
    for item in raw:
        if isinstance(item, str):
            text = item.strip()
            if text:
                rows.append({"id": text, "name": text})
            continue
        if not isinstance(item, dict):
            continue
        effort_id = str(item.get("id") or item.get("value") or item.get("effort") or "").strip()
        if not effort_id:
            continue
        row = {
            "id": effort_id,
            "name": str(item.get("name") or item.get("label") or effort_id),
        }
        if isinstance(item.get("description"), str) and item.get("description"):
            row["description"] = item["description"]
        rows.append(row)
    return rows[:64]


def normalize_discovered_models(provider: str, raw_models: Any) -> list[dict[str, Any]]:
    """把三客户端返回的模型条目归一为 settings 可落盘形状（不伪造缺失字段）。"""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    if not isinstance(raw_models, list):
        return out
    for item in raw_models:
        if not isinstance(item, dict):
            continue
        model_id = str(
            item.get("id")
            or item.get("value")
            or item.get("encodedId")
            or item.get("model")
            or ""
        ).strip()
        if not model_id or model_id in seen:
            continue
        seen.add(model_id)
        efforts = _normalize_effort_ids(
            item.get("supportedEffortLevels")
            or item.get("efforts")
            or item.get("supportedReasoningEfforts")
        )
        row: dict[str, Any] = {
            "id": model_id,
            "value": str(item.get("value") or model_id),
            "label": str(
                item.get("label")
                or item.get("displayName")
                or item.get("name")
                or model_id
            ),
            "description": str(item.get("description") or ""),
            "supportedEffortLevels": efforts,
            "efforts": efforts,
        }
        for text_key in ("resolvedModel", "provider", "model", "encodedId", "providerKey", "providerLabel", "defaultReasoningEffort"):
            if isinstance(item.get(text_key), str) and item.get(text_key):
                row[text_key] = item[text_key]
        for bool_key in ("supportsEffort", "supportsAdaptiveThinking", "supportsAutoMode", "hidden", "isDefault"):
            if bool_key in item:
                row[bool_key] = bool(item.get(bool_key))
        if "available" in item or "isAvailable" in item:
            row["isAvailable"] = bool(item.get("isAvailable", item.get("available")))
        reasoning = _normalize_reasoning(item.get("reasoning"))
        if reasoning:
            row["reasoning"] = reasoning
        out.append(row)
    return out


def _discover_via_client(
    provider: str, cfg: dict[str, Any], settings: dict[str, Any]
) -> tuple[list[dict[str, Any]], list[str]]:
    snapshot = env_probe.probe_environment(
        fresh=True,
        configured_cli_paths={
            name: str(((settings.get("providers") or {}).get(name) or {}).get("cliPath") or "")
            for name in agent_config.PROVIDERS
        },
    )
    cli_path, snapshot = _resolve_cli(provider, cfg, snapshot)
    workdir = str(_work_dir())
    sink = lambda _event: None  # noqa: E731
    if provider == "claude":
        client: Any = ClaudeClient(
            cli_path=cli_path,
            cwd=workdir,
            load_user_settings=bool(cfg.get("loadUserSettings", True)),
            on_event=sink,
        )
    elif provider == "codex":
        node = snapshot.get("node") or {}
        client = CodexClient(
            cli_path=cli_path,
            cwd=workdir,
            node_path=str(node.get("path") or ""),
            safe_mode=str(cfg.get("safeMode") or "workspace-write"),
            enable_ultra_effort=bool(cfg.get("enableUltraEffort")),
            response_style=str(cfg.get("responseStyle") or "pragmatic"),
            response_verbosity=str(cfg.get("responseVerbosity") or "default"),
            reasoning_summary=str(cfg.get("reasoningSummary") or "detailed"),
            on_event=sink,
            platform=str(snapshot.get("platform") or ""),
        )
    elif provider == "hermes":
        client = HermesClient(
            cli_path=cli_path,
            cwd=workdir,
            permission_mode="default",
            on_event=sink,
            platform=str(snapshot.get("platform") or ""),
        )
    else:
        sat = env_probe.find_satisfying_node(snapshot, env_probe.DSH_NODE_ENGINE)
        if not sat:
            node = snapshot.get("node") or {}
            raise SessionError(
                "E_NODE_VERSION_UNSUPPORTED",
                f"Node 不满足 dsh 引擎要求（当前 {node.get('version') or '未安装'}，需要 {env_probe.DSH_NODE_ENGINE}）",
                hint="先更新 Node 到 24.22.3 并安装 dsh 0.3.0-rc.4",
            )
        client = DshClient(
            node_path=str(sat["path"]),
            dsh_bin_js=cli_path,
            cwd=workdir,
            code_mode=cfg.get("codeMode", False),
            preset_plugins=[],
            on_event=sink,
            patch_dir=str(Path(plugin_state.plugin_state_dir(PLUGIN_ID, create=True)) / "tmp"),
        )
    try:
        client.start(timeout=DISCOVERY_TIMEOUT_SECONDS)
        models = normalize_discovered_models(provider, getattr(client, "models", []))
        styles: list[str] = []
        if provider == "claude":
            styles = list(getattr(client, "available_output_styles", []) or [])
        return models, styles
    except ClientError as exc:
        hint = exc.hint
        explicit = str(cfg.get("cliPath") or "").strip()
        if explicit:
            auto_hint = _auto_cli_candidate_hint(provider, snapshot, explicit)
            if auto_hint:
                hint = f"{hint}；{auto_hint}" if hint else auto_hint
        raise SessionError(exc.code, exc.message, hint=hint, details=exc.details) from None
    finally:
        try:
            client.stop()
        except Exception:  # noqa: BLE001
            pass


def discover_models(
    provider: Any,
    *,
    refresh: bool = False,
    settings: Optional[dict[str, Any]] = None,
    now: Optional[float] = None,
) -> dict[str, Any]:
    """发现并持久化模型目录；返回 ``{provider, models, outputStyles?, discoveredAt, cached, discoverySource}``。"""
    provider_s = str(provider or "").strip()
    if provider_s not in agent_config.PROVIDERS:
        raise agent_config.ConfigError(
            "E_SCHEMA_INVALID",
            f"provider 必须是 {' / '.join(agent_config.PROVIDERS)} 之一（收到 {provider_s!r}）",
        )
    with _LOCK:
        cached = _CACHE.get(provider_s)
        now_ms = _now_ms() if now is None else int(now * 1000)
        if not refresh and cached is not None and 0 <= now_ms - int(cached.get("at") or 0) < int(CACHE_TTL_SECONDS * 1000):
            out = copy.deepcopy(cached["data"])
            out["cached"] = True
            return out
        current = settings if isinstance(settings, dict) else agent_config.load_settings()
        cfg = _provider_settings(provider_s, current)
        models, styles = _discover_via_client(provider_s, cfg, current)
        try:
            agent_config.update_discovered_models(
                provider_s,
                models,
                output_styles=styles if provider_s == "claude" else None,
            )
        except agent_config.ConfigError:
            pass
        result: dict[str, Any] = {
            "provider": provider_s,
            "models": models,
            "discoveredAt": now_ms,
            "cached": False,
            "discoverySource": {
                "claude": "claude initialize (stream-json control_response models / available_output_styles)",
                "codex": "codex app-server initialize + model/list",
                "dsh": "dsh models/catalog (fallback session/modelCatalog)",
                "hermes": "hermes ACP initialize + session/new models.availableModels",
            }[provider_s],
        }
        if provider_s == "claude":
            result["outputStyles"] = list(styles)
        _CACHE[provider_s] = {"at": now_ms, "data": copy.deepcopy(result)}
        return result


__all__ = [
    "CACHE_TTL_SECONDS",
    "DISCOVERY_TIMEOUT_SECONDS",
    "normalize_discovered_models",
    "discover_models",
    "reset_discovery_cache_for_tests",
]
