"""notify-hub 插件后端（b-1261，1.1.0，纯插件零宿主改动）。

后端职责：
- 注册服务 ``notify.broker``（``core.design.services.register_service``，api_version ``1.0``）：
  其它插件（如 agent-panel）运行时用 ``get_service('notify.broker')`` 调用
  ``notify(request) / cancel(dedupe_key) / sources()``。``source`` 只由 broker 派生：
  ``caller == 'toxlib'`` → ``toxlib``，否则 ``toxlib.<caller>``；非法请求、来源开关关闭、
  投递失败一律以结果 / 历史记录返回，绝不向调用方抛异常或阻塞。
- 本地 ``history.json``（``plugin_state_dir('notify-hub')`` 下的原子写 + 插件状态锁）：
  只收 ``toxlib`` 命名空间来源；条数上限 200 / 大小上限 256KB；最近 5 条供前端展示。
- 3 条插件自有 E1 路由：
  ``GET state`` / ``POST config`` / ``GET history?limit=``（默认 5，钳 1..50）。
- 保留既有传输层（:class:`HubHttpTransport` / :class:`LocalCliTransport`）、最小 origin
  隐私边界、事件自动通知默认关闭与 6 topics 语义。

隐私与安全边界：
- 配置 / 状态 / 历史只写 ``plugin_state_dir('notify-hub')``；
- 不读写 notify-hub 自身的配置文件 / 凭据、不读宿主设置、不读任何 Apprise / Mac URL；
- ``origin`` 只填最小字段 ``{host, app: 'toxlib', app_label: 'toxlib'}``；
- 事件自动通知默认关、开启后 6 个 topic 也默认全不勾；事件固定 ``type=level=info``。
"""

from __future__ import annotations

import hashlib
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Optional

from adapters.ui import plugin_state
from adapters.ui.plugin_http import PluginRouteError, register_plugin_route
from core.design import events as design_events
from core.design.services import register_service

PLUGIN_ID = "notify-hub"
CONFIG_FILE = "config.json"
STATE_FILE = "state.json"
HISTORY_FILE = "history.json"
MAX_POST_BYTES = 65536
CONFIG_VERSION = 2
HISTORY_VERSION = 1

TYPES = ("task_done", "ask_user", "error", "info")
KINDS = ("ask", "task_done", "event", "notice")
LEVELS = ("info", "warn")
ROUTER_TYPE_BY_KIND = {
    "ask": "ask_user",
    "task_done": "task_done",
    "event": "info",
    "notice": "info",
}
ROUTER_LEVEL_BY_KIND = {
    "ask": "warn",
    "task_done": "info",
    "event": "info",
    "notice": "info",
}
TOPICS = (
    "analysis.completed",
    "design.changed",
    "reagents.changed",
    "compounds.changed",
    "records.changed",
    "project.opened",
)

_ID_RE = re.compile(r"^[A-Za-z0-9_.:@-]{1,200}$")
_CALLER_RE = re.compile(r"\A[a-z0-9][a-z0-9_-]{0,63}\Z")
DEFAULT_WINDOWS_HUB_URL = "http://127.0.0.1:8790"
DEFAULT_SOURCE = "toxlib.notify-hub"
CALLER_TOXLIB = "toxlib"
CLOSE_HINT = "（关闭：toxlib 设置 → 左侧栏「核心插件」→ 通知中心（notify-hub））"
ASK_DEFAULT_DELAY_SECONDS = 62
DELAY_RANGE = (0, 3600)
TITLE_LIMIT = 120
RECENT_BODY_LIMIT = 200
HISTORY_MAX_ENTRIES = 200
HISTORY_MAX_BYTES = 256 * 1024
DEDUPE_TTL = 3600.0

EVENT_QUEUE_SIZE = 16
BROKER_QUEUE_SIZE = 64
EVENT_RECENT_TTL = 3600.0
MAX_RECENT_KEYS = 50

_TRANSPORT_PREFS = ("auto", "http", "local_cli")
_CONFIG_KEYS = frozenset(
    {
        "hub_url",
        "transport_pref",
        "local_reuse",
        "read_mac_client_config",
        "router_semantics",
        "events",
        "sources",
    }
)
_EVENT_KEYS = frozenset({"enabled", "topics", "min_interval_sec", "daily_max"})
_SOURCE_KIND_KEYS = frozenset({"enabled", "delay_seconds"})
_REQUEST_KEYS = frozenset(
    {"caller", "kind", "title", "body", "dedupe_key", "delay_seconds", "exp_id"}
)
EXP_ID_LIMIT = 64
_DROP_ENV_KEYS = ("NOTIFY_HUB_URL", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY")
_MIN_INTERVAL_RANGE = (0, 3600)
_DAILY_MAX_RANGE = (0, 200)
_STATUSES = ("pending", "delivered", "failed", "cancelled")


def _valid_caller(caller: Any) -> bool:
    """caller 全匹配校验：拒绝尾部换行 / 控制字符 / 空白等 $ 绕过。"""
    return isinstance(caller, str) and _CALLER_RE.fullmatch(caller) is not None


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def _now() -> float:
    return time.time()


def clip(value: Any, limit: int) -> str:
    """截断到上限（不报错），清 NUL 与非 UTF-8 代理项。"""
    if value is None:
        text = ""
    elif isinstance(value, str):
        text = value
    else:
        text = str(value)
    text = text.replace("\x00", "")
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        text = text.encode("utf-8", "replace").decode("utf-8")
    if limit <= 0:
        return ""
    if len(text) > limit:
        return text[: limit - 1] + "…"
    return text


def _scalar(value: Any, limit: int = 80) -> str:
    """事件 payload 只接受标量；其它类型按空字符串处理，避免把结构带进标题 / 正文。"""
    if isinstance(value, bool) or value is None:
        return ""
    if isinstance(value, (str, int, float)):
        return clip(value, limit)
    return ""


def platform_name() -> str:
    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return "linux"


def _origin_host() -> str:
    name = platform_name()
    if name in ("windows", "macos"):
        return name
    return "windows" if os.name == "nt" else "macos"


def minimal_origin() -> dict[str, str]:
    return {"host": _origin_host(), "app": "toxlib", "app_label": "toxlib"}


def _home_dir() -> Path:
    return Path.home()


def _iso_utc(ts_epoch: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts_epoch))


# --------------------------------------------------------------------------- #
# 错误类型
# --------------------------------------------------------------------------- #
class NotifyTransportError(Exception):
    """传输层失败（带稳定错误码）。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status: Optional[int] = None,
        payload: Optional[dict] = None,
        hint: str = "",
        details: Optional[dict] = None,
    ) -> None:
        super().__init__(message)
        self.code = str(code)
        self.message = str(message)
        self.status = status
        self.payload = payload if isinstance(payload, dict) else None
        self.hint = str(hint)
        self.details = dict(details or {})


# --------------------------------------------------------------------------- #
# 配置 / 状态
# --------------------------------------------------------------------------- #
def default_sources() -> dict[str, Any]:
    return {
        "agent-panel": {
            "ask": {"enabled": True, "delay_seconds": ASK_DEFAULT_DELAY_SECONDS},
            "task_done": {"enabled": True, "delay_seconds": 0},
        }
    }


def default_config() -> dict[str, Any]:
    return {
        "version": CONFIG_VERSION,
        "hub_url": "",
        "transport_pref": "auto",
        "local_reuse": False,
        "read_mac_client_config": False,
        "router_semantics": False,
        "events": {
            "enabled": False,
            "topics": {topic: False for topic in TOPICS},
            "min_interval_sec": 10,
            "daily_max": 20,
        },
        "sources": default_sources(),
    }


def default_event_state() -> dict[str, Any]:
    return {
        "date": "",
        "count": 0,
        "last_at": 0.0,
        "recent_keys": {},
        "skipped_interval": 0,
        "skipped_cap": 0,
        "skipped_dedupe": 0,
        "dropped": 0,
        "last_event": {},
    }


def default_broker_state() -> dict[str, Any]:
    return {"known_sources": [], "last_delivery": {}}


def default_state() -> dict[str, Any]:
    return {
        "version": CONFIG_VERSION,
        "last_health": {},
        "event_state": default_event_state(),
        "broker_state": default_broker_state(),
    }


def _coerce_int(value: Any, low: int, high: int, default: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return default
    return max(low, min(high, value))


def _coerce_source_kind(kind: str, raw: Any) -> Optional[dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    entry: dict[str, Any] = {
        "enabled": True,
        "delay_seconds": ASK_DEFAULT_DELAY_SECONDS if kind == "ask" else 0,
    }
    if isinstance(raw.get("enabled"), bool):
        entry["enabled"] = raw["enabled"]
    if "delay_seconds" in raw:
        entry["delay_seconds"] = _coerce_int(
            raw.get("delay_seconds"), *DELAY_RANGE, entry["delay_seconds"]
        )
    return entry


def _coerce_sources(raw: Any, base: dict[str, Any]) -> dict[str, Any]:
    out = json.loads(json.dumps(base, ensure_ascii=False))
    if not isinstance(raw, dict):
        return out
    for caller, kinds_raw in raw.items():
        if not _valid_caller(caller):
            continue
        if not isinstance(kinds_raw, dict):
            continue
        caller_cfg = out.setdefault(caller, {})
        for kind, kind_raw in kinds_raw.items():
            if kind not in KINDS:
                continue
            coerced = _coerce_source_kind(kind, kind_raw)
            if coerced is None:
                continue
            merged = dict(caller_cfg.get(kind) or {})
            # 缺省字段沿用默认 / 已有值；显式给出的字段覆盖。
            if isinstance(kind_raw, dict):
                for key in _SOURCE_KIND_KEYS:
                    if key in kind_raw:
                        merged[key] = coerced[key]
            if not merged:
                merged = coerced
            caller_cfg[kind] = merged
    return out


def _coerce_config(raw: Any) -> dict[str, Any]:
    cfg = default_config()
    if not isinstance(raw, dict):
        return cfg
    if "hub_url" in raw:
        try:
            cfg["hub_url"] = normalize_hub_url(raw.get("hub_url"))
        except PluginRouteError:
            cfg["hub_url"] = ""
    if raw.get("transport_pref") in _TRANSPORT_PREFS:
        cfg["transport_pref"] = raw["transport_pref"]
    for key in ("local_reuse", "read_mac_client_config", "router_semantics"):
        if isinstance(raw.get(key), bool):
            cfg[key] = raw[key]
    ev_raw = raw.get("events")
    if isinstance(ev_raw, dict):
        if isinstance(ev_raw.get("enabled"), bool):
            cfg["events"]["enabled"] = ev_raw["enabled"]
        topics_raw = ev_raw.get("topics")
        if isinstance(topics_raw, dict):
            for topic in TOPICS:
                if isinstance(topics_raw.get(topic), bool):
                    cfg["events"]["topics"][topic] = topics_raw[topic]
        if "min_interval_sec" in ev_raw:
            cfg["events"]["min_interval_sec"] = _coerce_int(
                ev_raw.get("min_interval_sec"), *_MIN_INTERVAL_RANGE, 10
            )
        if "daily_max" in ev_raw:
            cfg["events"]["daily_max"] = _coerce_int(
                ev_raw.get("daily_max"), *_DAILY_MAX_RANGE, 20
            )
    cfg["sources"] = _coerce_sources(raw.get("sources"), default_sources())
    return cfg


def _coerce_state(raw: Any) -> dict[str, Any]:
    st = default_state()
    if not isinstance(raw, dict):
        return st
    if isinstance(raw.get("last_health"), dict):
        st["last_health"] = dict(raw["last_health"])
    ev_raw = raw.get("event_state")
    ev = default_event_state()
    if isinstance(ev_raw, dict):
        if isinstance(ev_raw.get("date"), str):
            ev["date"] = ev_raw["date"]
        for key in ("count", "skipped_interval", "skipped_cap", "skipped_dedupe", "dropped"):
            if isinstance(ev_raw.get(key), int) and not isinstance(ev_raw.get(key), bool):
                ev[key] = max(0, int(ev_raw[key]))
        if isinstance(ev_raw.get("last_at"), (int, float)) and not isinstance(
            ev_raw.get("last_at"), bool
        ):
            ev["last_at"] = float(ev_raw["last_at"])
        if isinstance(ev_raw.get("recent_keys"), dict):
            ev["recent_keys"] = {
                str(k): float(v)
                for k, v in ev_raw["recent_keys"].items()
                if isinstance(v, (int, float)) and not isinstance(v, bool)
            }
        if isinstance(ev_raw.get("last_event"), dict):
            ev["last_event"] = dict(ev_raw["last_event"])
    st["event_state"] = ev
    bs_raw = raw.get("broker_state")
    bs = default_broker_state()
    if isinstance(bs_raw, dict):
        known = bs_raw.get("known_sources")
        if isinstance(known, list):
            bs["known_sources"] = [
                item for item in known if _valid_caller(item)
            ]
        if isinstance(bs_raw.get("last_delivery"), dict):
            bs["last_delivery"] = dict(bs_raw["last_delivery"])
    st["broker_state"] = bs
    return st


def load_config() -> dict[str, Any]:
    raw = plugin_state.read_plugin_state_json(PLUGIN_ID, CONFIG_FILE, default=None)
    return _coerce_config(raw)


def save_config(cfg: dict[str, Any]) -> None:
    plugin_state.write_plugin_state_json(PLUGIN_ID, CONFIG_FILE, cfg)


def load_state() -> dict[str, Any]:
    raw = plugin_state.read_plugin_state_json(PLUGIN_ID, STATE_FILE, default=None)
    return _coerce_state(raw)


def save_state(state: dict[str, Any]) -> None:
    plugin_state.write_plugin_state_json(PLUGIN_ID, STATE_FILE, state)


def _broker_state(st: dict[str, Any]) -> dict[str, Any]:
    bs = st.get("broker_state")
    if not isinstance(bs, dict):
        bs = default_broker_state()
        st["broker_state"] = bs
    for key, value in default_broker_state().items():
        bs.setdefault(key, value)
    if not isinstance(bs.get("known_sources"), list):
        bs["known_sources"] = []
    if not isinstance(bs.get("last_delivery"), dict):
        bs["last_delivery"] = {}
    return bs


def _public_config(cfg: dict[str, Any]) -> dict[str, Any]:
    return json.loads(json.dumps(cfg, ensure_ascii=False))


# --------------------------------------------------------------------------- #
# hub_url / Mac 客户端配置（可选只读）
# --------------------------------------------------------------------------- #
def normalize_hub_url(raw: Any) -> str:
    """规范化 hub_url：只允许 http/https、必须有主机、拒绝 userinfo/空白/控制/非 ASCII。"""
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise PluginRouteError("E_SCHEMA_INVALID", "hub_url 必须是字符串")
    text = raw.strip()
    if not text:
        return ""
    if any(
        ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F or ord(ch) > 0x7F
        for ch in text
    ):
        raise PluginRouteError(
            "E_SCHEMA_INVALID", "hub_url 不能包含空白、控制字符或非 ASCII 字符"
        )
    if "@" in text:
        raise PluginRouteError("E_SCHEMA_INVALID", "hub_url 不能包含用户信息（@）")
    if "?" in text or "#" in text or "\\" in text:
        raise PluginRouteError("E_SCHEMA_INVALID", "hub_url 不能包含查询串、锚点或反斜杠")
    split = urllib.parse.urlsplit(text)
    if split.scheme not in ("http", "https"):
        raise PluginRouteError("E_SCHEMA_INVALID", "hub_url 只支持 http / https")
    if not split.netloc or not split.hostname:
        raise PluginRouteError("E_SCHEMA_INVALID", "hub_url 缺少主机名")
    if split.username or split.password:
        raise PluginRouteError("E_SCHEMA_INVALID", "hub_url 不能包含凭据")
    try:
        split.port  # 触发端口范围校验
    except ValueError:
        raise PluginRouteError("E_SCHEMA_INVALID", "hub_url 端口非法") from None
    path = split.path.rstrip("/")
    return f"{split.scheme}://{split.netloc}{path}"


def _read_mac_client_hub_url() -> str:
    """仅当用户在配置里显式开启时才读；只取 hub_url 字段，不读其它文件。"""
    path = _home_dir() / ".config" / "mac-services" / "notify-client.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return ""
    if not isinstance(raw, dict):
        return ""
    try:
        return normalize_hub_url(raw.get("hub_url"))
    except PluginRouteError:
        return ""


def resolve_hub_url(
    cfg: dict[str, Any],
    *,
    env: Optional[dict[str, str]] = None,
    platform: Optional[str] = None,
) -> str:
    env_map = os.environ if env is None else env
    plat = platform or platform_name()
    cfg_url = cfg.get("hub_url") or ""
    if cfg_url:
        try:
            return normalize_hub_url(cfg_url)
        except PluginRouteError:
            return ""
    env_url = str(env_map.get("NOTIFY_HUB_URL") or "").strip()
    if env_url:
        try:
            return normalize_hub_url(env_url)
        except PluginRouteError:
            pass
    if plat == "windows":
        return DEFAULT_WINDOWS_HUB_URL
    if plat == "macos" and cfg.get("read_mac_client_config") is True:
        return _read_mac_client_hub_url()
    return ""


def _apply_sources_patch(out: dict[str, Any], patch: Any) -> None:
    if not isinstance(patch, dict):
        raise PluginRouteError("E_SCHEMA_INVALID", "sources 必须是对象")
    for caller, kinds in patch.items():
        if not _valid_caller(caller):
            raise PluginRouteError(
                "E_SCHEMA_INVALID",
                "sources 的 caller 必须是 ^[a-z0-9][a-z0-9_-]{0,63}$",
            )
        if not isinstance(kinds, dict):
            raise PluginRouteError("E_SCHEMA_INVALID", f"sources.{caller} 必须是对象")
        caller_cfg = out["sources"].setdefault(caller, {})
        for kind, kind_cfg in kinds.items():
            if kind not in KINDS:
                raise PluginRouteError(
                    "E_SCHEMA_INVALID", f"sources.{caller} 含未知 kind：{kind!r}"
                )
            if not isinstance(kind_cfg, dict):
                raise PluginRouteError(
                    "E_SCHEMA_INVALID", f"sources.{caller}.{kind} 必须是对象"
                )
            unknown = sorted(set(kind_cfg) - _SOURCE_KIND_KEYS)
            if unknown:
                raise PluginRouteError(
                    "E_SCHEMA_INVALID",
                    f"sources.{caller}.{kind} 含未知字段：{', '.join(unknown)}",
                )
            merged = dict(caller_cfg.get(kind) or {})
            if "enabled" in kind_cfg:
                value = kind_cfg["enabled"]
                if not isinstance(value, bool):
                    raise PluginRouteError(
                        "E_SCHEMA_INVALID", f"sources.{caller}.{kind}.enabled 必须是布尔值"
                    )
                merged["enabled"] = value
            if "delay_seconds" in kind_cfg:
                value = kind_cfg["delay_seconds"]
                if isinstance(value, bool) or not isinstance(value, int):
                    raise PluginRouteError(
                        "E_SCHEMA_INVALID",
                        f"sources.{caller}.{kind}.delay_seconds 必须是整数",
                    )
                merged["delay_seconds"] = max(DELAY_RANGE[0], min(DELAY_RANGE[1], value))
            caller_cfg[kind] = merged


def apply_config_patch(cfg: dict[str, Any], patch: Any) -> dict[str, Any]:
    """严格合并 POST config 的白名单补丁；未知键 / 类型错 → E_SCHEMA_INVALID。"""
    if not isinstance(patch, dict):
        raise PluginRouteError("E_SCHEMA_INVALID", "配置必须是 JSON 对象")
    unknown = sorted(set(patch) - _CONFIG_KEYS)
    if unknown:
        raise PluginRouteError("E_SCHEMA_INVALID", f"未知配置字段：{', '.join(unknown)}")
    out = json.loads(json.dumps(cfg, ensure_ascii=False))

    def _bool(value: Any, field: str) -> bool:
        if not isinstance(value, bool):
            raise PluginRouteError("E_SCHEMA_INVALID", f"{field} 必须是布尔值")
        return value

    def _int_clamped(value: Any, field: str, low: int, high: int) -> int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise PluginRouteError("E_SCHEMA_INVALID", f"{field} 必须是整数")
        return max(low, min(high, value))

    if "hub_url" in patch:
        if not isinstance(patch["hub_url"], str):
            raise PluginRouteError("E_SCHEMA_INVALID", "hub_url 必须是字符串")
        out["hub_url"] = normalize_hub_url(patch["hub_url"])
    if "transport_pref" in patch:
        pref = patch["transport_pref"]
        if pref not in _TRANSPORT_PREFS:
            raise PluginRouteError(
                "E_SCHEMA_INVALID", "transport_pref 只能是 auto / http / local_cli"
            )
        out["transport_pref"] = pref
    for key in ("local_reuse", "read_mac_client_config", "router_semantics"):
        if key in patch:
            out[key] = _bool(patch[key], key)
    if "events" in patch:
        ev = patch["events"]
        if not isinstance(ev, dict):
            raise PluginRouteError("E_SCHEMA_INVALID", "events 必须是对象")
        unknown_ev = sorted(set(ev) - _EVENT_KEYS)
        if unknown_ev:
            raise PluginRouteError(
                "E_SCHEMA_INVALID", f"events 含未知字段：{', '.join(unknown_ev)}"
            )
        if "enabled" in ev:
            out["events"]["enabled"] = _bool(ev["enabled"], "events.enabled")
        if "topics" in ev:
            topics = ev["topics"]
            if not isinstance(topics, dict):
                raise PluginRouteError("E_SCHEMA_INVALID", "events.topics 必须是对象")
            unknown_topics = sorted(set(topics) - set(TOPICS))
            if unknown_topics:
                raise PluginRouteError(
                    "E_SCHEMA_INVALID",
                    f"events.topics 含未知主题：{', '.join(unknown_topics)}",
                )
            for topic, value in topics.items():
                out["events"]["topics"][topic] = _bool(value, f"events.topics.{topic}")
        if "min_interval_sec" in ev:
            out["events"]["min_interval_sec"] = _int_clamped(
                ev["min_interval_sec"], "events.min_interval_sec", *_MIN_INTERVAL_RANGE
            )
        if "daily_max" in ev:
            out["events"]["daily_max"] = _int_clamped(
                ev["daily_max"], "events.daily_max", *_DAILY_MAX_RANGE
            )
    if "sources" in patch:
        _apply_sources_patch(out, patch["sources"])
    return out


# --------------------------------------------------------------------------- #
# 本机 notify-hub 检测 / LocalCliTransport
# --------------------------------------------------------------------------- #
def _local_candidates(env: dict[str, str], plat: str) -> list[Path]:
    if plat == "windows":
        out: list[Path] = []
        raw = env.get("TOXLIB_NOTIFY_HUB_ROOT")
        if raw:
            out.append(Path(str(raw)))
        out.append(_home_dir() / "notify-hub")
        return out
    if plat == "macos":
        out = []
        raw = env.get("NOTIFY_HUB_CHECKOUT")
        if raw:
            out.append(Path(str(raw)))
        out.append(_home_dir() / "notify-hub")
        return out
    return []


def detect_local_notify_hub(
    env: Optional[dict[str, str]] = None,
    platform: Optional[str] = None,
) -> dict[str, Any]:
    """只读检测本机 checkout 是否存在（只看文件存在，不导入、不执行）。

    Windows：``notify_hub/cli.py`` + ``.venv/Scripts/python.exe`` 均在才算 ``usable``；
    macOS：仅报告 checkout 是否存在，``cli_ready`` / ``usable`` 恒 False（发送只走 HTTP）。
    """
    env_map = os.environ if env is None else env
    plat = platform or platform_name()
    result: dict[str, Any] = {
        "platform": plat,
        "present": False,
        "root": "",
        "cli_ready": False,
        "python": "",
        "usable": False,
    }
    for root in _local_candidates(env_map, plat):
        try:
            if not (root / "notify_hub" / "cli.py").is_file():
                continue
            result["present"] = True
            result["root"] = str(root)
            if plat == "windows":
                py = root / ".venv" / "Scripts" / "python.exe"
                if py.is_file():
                    result["cli_ready"] = True
                    result["python"] = str(py)
                    result["usable"] = True
            break
        except OSError:
            continue
    return result


def clean_env(root: str, env: Optional[dict[str, str]] = None) -> dict[str, str]:
    """本机 CLI 子进程环境：去掉 NOTIFY_HUB_URL 与代理变量，PYTHONPATH 前置根目录。"""
    src = dict(os.environ if env is None else env)
    drop = {key.lower() for key in _DROP_ENV_KEYS}
    cleaned = {key: value for key, value in src.items() if key.lower() not in drop}
    existing = cleaned.get("PYTHONPATH") or ""
    cleaned["PYTHONPATH"] = str(root) + (os.pathsep + existing if existing else "")
    return cleaned


def _subprocess_run(*args: Any, **kwargs: Any) -> Any:
    """默认 runner（测试可替换以注入 fake）。"""
    return subprocess.run(*args, **kwargs)


def _decode_output(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return str(value)


class LocalCliTransport:
    """Windows 本机 notify-hub CLI 直投（显式 opt-in；不导入 notify_hub 包）。"""

    kind = "local_cli"
    warning = ""

    def __init__(
        self,
        root: str,
        python_exe: str,
        *,
        runner: Optional[Any] = None,
    ) -> None:
        self.root = str(root)
        self.python_exe = str(python_exe)
        self.target = self.root
        self._runner = runner or _subprocess_run

    def health(self, timeout: Optional[float] = None) -> dict[str, Any]:
        return {
            "ok": None,
            "service": "notify-hub-cli",
            "target": self.root,
            "note": "本机 CLI 直投（不探测 HTTP）",
        }

    def send(self, msg: dict[str, Any], timeout: float = 12.0) -> dict[str, Any]:
        try:
            outgoing = validate_outgoing(msg)
        except PluginRouteError as exc:
            raise NotifyTransportError(exc.code, exc.message, hint=exc.hint) from None
        payload = json.dumps(outgoing, ensure_ascii=False).encode("utf-8")
        kwargs: dict[str, Any] = {
            "input": payload,
            "cwd": self.root,
            "capture_output": True,
            "timeout": timeout,
            "env": clean_env(self.root, None),
        }
        if os.name == "nt":
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            if flags:
                kwargs["creationflags"] = flags
        argv = [self.python_exe, "-m", "notify_hub", "send", "--stdin"]
        try:
            proc = self._runner(argv, **kwargs)
        except subprocess.TimeoutExpired:
            raise NotifyTransportError(
                "E_LOCAL_CLI_FAILED",
                "本机 notify-hub CLI 发送超时",
                details={"target": self.root},
            ) from None
        except OSError as exc:
            raise NotifyTransportError(
                "E_LOCAL_CLI_FAILED",
                f"无法启动本机 notify-hub CLI：{exc}",
                details={"target": self.root},
            ) from None
        returncode = getattr(proc, "returncode", 1)
        stdout = _decode_output(getattr(proc, "stdout", ""))
        stderr = _decode_output(getattr(proc, "stderr", ""))
        if returncode != 0:
            raise NotifyTransportError(
                "E_LOCAL_CLI_FAILED",
                f"本机 notify-hub CLI 发送失败（退出码 {returncode}）",
                details={
                    "target": self.root,
                    "stderr": clip(stderr.strip(), 160),
                },
            )
        line = ""
        for candidate in reversed(stdout.splitlines()):
            if candidate.strip():
                line = candidate.strip()
                break
        try:
            body = json.loads(line)
        except ValueError:
            body = None
        if not isinstance(body, dict) or body.get("ok") is not True:
            raise NotifyTransportError(
                "E_LOCAL_CLI_FAILED",
                "本机 notify-hub CLI 输出不是合法结果",
                details={"target": self.root},
            )
        return {
            "ok": True,
            "id": str(body.get("id") or ""),
            "deduped": bool(body.get("deduped")),
            "via": self.kind,
        }

    def history(self, **kwargs: Any) -> dict[str, Any]:
        raise NotifyTransportError("E_UNSUPPORTED", "local_cli 不支持历史查询")


# --------------------------------------------------------------------------- #
# HubHttpTransport
# --------------------------------------------------------------------------- #
def _default_opener() -> Any:
    """urllib opener，显式禁用系统代理（测试可包装以记录请求 URL）。"""
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


class HubHttpTransport:
    """notify-hub HTTP 传输（标准库 urllib；强制绕过系统代理）。"""

    kind = "http_hub"
    warning = ""

    def __init__(self, base_url: str, *, opener: Optional[Any] = None) -> None:
        self.base_url = normalize_hub_url(base_url)
        if not self.base_url:
            raise NotifyTransportError("E_HUB_UNREACHABLE", "未配置 hub_url")
        self.target = self.base_url
        self._opener = opener if opener is not None else _default_opener()

    def _request(
        self,
        method: str,
        path: str,
        *,
        payload: Optional[dict[str, Any]] = None,
        timeout: float = 5.0,
    ) -> tuple[int, dict[str, Any]]:
        url = self.base_url + path
        data = None
        headers: dict[str, str] = {}
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self._opener.open(req, timeout=timeout) as resp:
                raw = resp.read()
                status = int(getattr(resp, "status", 200) or 200)
        except urllib.error.HTTPError as exc:
            status = int(getattr(exc, "code", 0) or 0)
            raw_body = b""
            try:
                raw_body = exc.read() or b""
            except Exception:  # noqa: BLE001
                raw_body = b""
            parsed: Any = None
            try:
                parsed = json.loads(raw_body.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                parsed = None
            detail = ""
            if isinstance(parsed, dict):
                detail = clip(parsed.get("error") or "", 160)
            message = f"notify-hub 返回 HTTP {status}"
            if detail:
                message += f"：{detail}"
            raise NotifyTransportError(
                "E_HUB_HTTP",
                message,
                status=status,
                payload=parsed if isinstance(parsed, dict) else None,
                details={"target": self.base_url, "status": status},
            ) from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise NotifyTransportError(
                "E_HUB_UNREACHABLE",
                f"无法连接 notify-hub（{self.base_url}）：{reason}",
                details={"target": self.base_url},
            ) from None
        try:
            body = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise NotifyTransportError(
                "E_HUB_BAD_JSON",
                "notify-hub 响应不是合法 JSON",
                details={"target": self.base_url},
            ) from None
        if not isinstance(body, dict):
            raise NotifyTransportError(
                "E_HUB_BAD_JSON",
                "notify-hub 响应不是 JSON 对象",
                details={"target": self.base_url},
            )
        return status, body

    def health(self, timeout: float = 2.0) -> dict[str, Any]:
        """健康探测：不抛异常，返回 ``{ok, service, target, error, error_code}``。"""
        try:
            _status, body = self._request("GET", "/health", timeout=timeout)
        except NotifyTransportError as exc:
            return {
                "ok": False,
                "service": "",
                "target": self.base_url,
                "error": exc.message,
                "error_code": exc.code,
            }
        service = str(body.get("service") or "")
        if body.get("ok") is not True:
            return {
                "ok": False,
                "service": service,
                "target": self.base_url,
                "error": "notify-hub /health 返回 ok != true",
                "error_code": "E_HUB_HTTP",
            }
        if service != "notify-hub":
            return {
                "ok": False,
                "service": service,
                "target": self.base_url,
                "error": f"service mismatch: {service or '(empty)'}",
                "error_code": "E_HUB_SERVICE_MISMATCH",
            }
        return {
            "ok": True,
            "service": service,
            "target": self.base_url,
            "error": "",
            "error_code": "",
        }

    def _require_healthy(self, timeout: float) -> None:
        info = self.health(timeout=timeout)
        if info.get("ok"):
            return
        code = info.get("error_code") or "E_HUB_UNREACHABLE"
        hint = (
            "hub_url 指向的服务不是 notify-hub（已拒绝发送）"
            if code == "E_HUB_SERVICE_MISMATCH"
            else "确认 notify-hub 服务在运行且地址可达"
        )
        raise NotifyTransportError(
            code,
            info.get("error") or "notify-hub 健康检查失败",
            hint=hint,
            details={"target": self.base_url, "service": info.get("service") or ""},
        )

    def send(self, msg: dict[str, Any], timeout: float = 5.0) -> dict[str, Any]:
        try:
            outgoing = validate_outgoing(msg)
        except PluginRouteError as exc:
            raise NotifyTransportError(exc.code, exc.message, hint=exc.hint) from None
        self._require_healthy(min(2.0, timeout))
        status, body = self._request(
            "POST", "/api/send", payload=outgoing, timeout=timeout
        )
        if body.get("ok") is not True:
            raise NotifyTransportError(
                "E_HUB_HTTP",
                f"notify-hub 拒绝消息：{clip(body.get('error') or 'ok != true', 160)}",
                status=status,
                payload=body,
                details={"target": self.base_url, "status": status},
            )
        return {
            "ok": True,
            "id": str(body.get("id") or ""),
            "deduped": bool(body.get("deduped")),
            "via": self.kind,
        }

    def history(
        self,
        *,
        type: Optional[str] = None,
        source: Optional[str] = None,
        since: Optional[str] = None,
        limit: int = 50,
        timeout: float = 5.0,
    ) -> dict[str, Any]:
        self._require_healthy(min(2.0, timeout))
        try:
            parsed_limit = int(limit)
        except (TypeError, ValueError):
            parsed_limit = 50
        lim = max(1, min(50, parsed_limit))
        params: dict[str, str] = {}
        if type:
            params["type"] = str(type)
        if source:
            params["source"] = str(source)
        if since:
            params["since"] = str(since)
        params["limit"] = str(lim)
        query = urllib.parse.urlencode(params)
        _status, body = self._request(
            "GET", "/api/messages?" + query, timeout=timeout
        )
        messages = body.get("messages")
        if not isinstance(messages, list):
            raise NotifyTransportError(
                "E_HUB_BAD_JSON",
                "notify-hub 历史响应缺少 messages 列表",
                details={"target": self.base_url},
            )
        return {"ok": True, "count": len(messages), "messages": messages}


def _make_local_transport(
    cfg: dict[str, Any],
    *,
    env: Optional[dict[str, str]] = None,
    platform: Optional[str] = None,
) -> LocalCliTransport:
    plat = platform or platform_name()
    if plat != "windows" or cfg.get("local_reuse") is not True:
        raise NotifyTransportError(
            "E_LOCAL_CLI_FAILED",
            "本机 CLI 直投仅在 Windows 且显式开启 local_reuse 时可用",
        )
    info = detect_local_notify_hub(env=env, platform=plat)
    if not info.get("usable"):
        raise NotifyTransportError(
            "E_LOCAL_CLI_FAILED",
            "未找到可用的本机 notify-hub（需要 notify_hub/cli.py 与 .venv/Scripts/python.exe）",
            details={"root": info.get("root", "")},
        )
    return LocalCliTransport(info["root"], info["python"])


def resolve_send_transport(
    cfg: dict[str, Any],
    *,
    env: Optional[dict[str, str]] = None,
    platform: Optional[str] = None,
) -> Any:
    """按配置选择发送传输：http / local_cli / auto（先 HTTP 健康，失败按需本地 CLI）。"""
    pref = str(cfg.get("transport_pref") or "auto")
    plat = platform or platform_name()
    if pref == "local_cli":
        return _make_local_transport(cfg, env=env, platform=plat)
    url = resolve_hub_url(cfg, env=env, platform=plat)
    if pref == "http":
        if not url:
            raise NotifyTransportError(
                "E_HUB_UNREACHABLE",
                "未配置 hub_url（transport_pref=http）",
                hint="在通知设置中填写 hub_url",
                details={"target": ""},
            )
        return HubHttpTransport(url)

    health_error = ""
    health_code = "E_HUB_UNREACHABLE"
    if url:
        probe = HubHttpTransport(url)
        info = probe.health(timeout=2.0)
        if info.get("ok"):
            return probe
        health_error = info.get("error") or "notify-hub 不可达"
        health_code = info.get("error_code") or "E_HUB_UNREACHABLE"
    else:
        health_error = "未配置 hub_url"
    if plat == "windows" and cfg.get("local_reuse") is True:
        try:
            local = _make_local_transport(cfg, env=env, platform=plat)
        except NotifyTransportError:
            local = None
        if local is not None:
            local.warning = "hub 未运行，已由本机 notify-hub CLI 投递（写入本机通知队列）"
            return local
    if health_code == "E_HUB_SERVICE_MISMATCH":
        raise NotifyTransportError(
            "E_HUB_SERVICE_MISMATCH",
            health_error,
            hint="hub_url 指向的服务不是 notify-hub（已拒绝发送）",
            details={"target": url},
        )
    raise NotifyTransportError(
        "E_HUB_UNREACHABLE" if health_code == "E_HUB_UNREACHABLE" else health_code,
        health_error,
        hint="确认 notify-hub 服务在运行且地址可达",
        details={"target": url},
    )


# --------------------------------------------------------------------------- #
# 消息校验 / 脱敏
# --------------------------------------------------------------------------- #
def validate_outgoing(msg: Any) -> dict[str, Any]:
    """校验并规范化外发消息：类型、截断、dedupe_key 正则、最小 origin。"""
    if not isinstance(msg, dict):
        raise PluginRouteError("E_SCHEMA_INVALID", "消息必须是 JSON 对象")
    msg_type = msg.get("type") or "info"
    if msg_type not in TYPES:
        raise PluginRouteError("E_SCHEMA_INVALID", f"未知消息类型：{msg_type!r}")
    for field in ("title", "body", "source"):
        value = msg.get(field)
        if value is not None and not isinstance(value, str):
            raise PluginRouteError("E_SCHEMA_INVALID", f"{field} 必须是字符串")
    title = clip(msg.get("title") or "", TITLE_LIMIT)
    body = clip(msg.get("body") or "", 2000)
    source = clip(msg.get("source") or DEFAULT_SOURCE, 120)
    dedupe_key = msg.get("dedupe_key") or ""
    if dedupe_key != "":
        if not isinstance(dedupe_key, str) or not _ID_RE.match(dedupe_key):
            raise PluginRouteError(
                "E_SCHEMA_INVALID",
                "dedupe_key 只允许 1..200 位字母数字与 _.:@-",
            )
    origin_in = msg.get("origin")
    if origin_in is not None and not isinstance(origin_in, dict):
        raise PluginRouteError("E_SCHEMA_INVALID", "origin 必须是对象")
    out: dict[str, Any] = {
        "type": msg_type,
        "title": title,
        "body": body,
        "source": source,
        "origin": minimal_origin(),
    }
    if dedupe_key:
        out["dedupe_key"] = dedupe_key
    level = msg.get("level")
    if level is not None:
        if level not in LEVELS:
            raise PluginRouteError("E_SCHEMA_INVALID", "level 只接受 info / warn")
        out["level"] = level
    return out


def _with_close_hint(body: Any) -> str:
    """通知正文附简短关闭指引（保证指引不被截断）。"""
    text = body if isinstance(body, str) else ""
    hint = " " + CLOSE_HINT
    room = max(0, RECENT_BODY_LIMIT - len(hint))
    base = clip(text.strip(), room) if text.strip() else ""
    return (base + hint).strip()


# --------------------------------------------------------------------------- #
# 本地历史（history.json，只收 toxlib 命名空间来源）
# --------------------------------------------------------------------------- #
def _valid_source(source: Any) -> bool:
    """合法来源：'toxlib' 或 'toxlib.<caller>'（caller 全匹配 _CALLER_RE）。"""
    if not isinstance(source, str):
        return False
    if source == CALLER_TOXLIB:
        return True
    prefix = CALLER_TOXLIB + "."
    return source.startswith(prefix) and _valid_caller(source[len(prefix):])


def default_history() -> dict[str, Any]:
    return {"version": HISTORY_VERSION, "nextSeq": 1, "entries": []}


def _history_bytes(entries: list[dict[str, Any]]) -> int:
    return len(json.dumps({"entries": entries}, ensure_ascii=False).encode("utf-8"))


def _trim_history(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = sorted(entries, key=lambda e: int(e.get("seq") or 0))
    if len(out) > HISTORY_MAX_ENTRIES:
        out = out[-HISTORY_MAX_ENTRIES:]
    while out and _history_bytes(out) > HISTORY_MAX_BYTES:
        out.pop(0)
    return out


def _coerce_delivery(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    return {
        "ok": bool(raw.get("ok")),
        "id": clip(raw.get("id") or "", 80),
        "via": clip(raw.get("via") or "", 32),
        "deduped": bool(raw.get("deduped")),
        "error_code": clip(raw.get("error_code") or "", 64),
        "error": clip(raw.get("error") or "", 120),
    }


def _coerce_history_entry(raw: Any) -> Optional[dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    seq = raw.get("seq")
    if isinstance(seq, bool) or not isinstance(seq, int) or seq <= 0:
        return None
    source = raw.get("source")
    if not _valid_source(source):
        return None
    kind = raw.get("kind")
    if kind not in KINDS:
        kind = "notice"
    msg_type = raw.get("type")
    if msg_type not in TYPES:
        msg_type = "info"
    level = raw.get("level")
    if level not in LEVELS:
        level = "info"
    status = raw.get("status")
    if status not in _STATUSES:
        status = "pending"
    ts_raw = raw.get("ts")
    ts = int(ts_raw) if isinstance(ts_raw, (int, float)) and not isinstance(ts_raw, bool) else 0
    return {
        "id": clip(raw.get("id") or f"h{seq}", 32),
        "seq": seq,
        "ts": ts,
        "created_at": clip(raw.get("created_at") or "", 64),
        "kind": kind,
        "type": msg_type,
        "level": level,
        "title": clip(raw.get("title") or "", TITLE_LIMIT),
        "body": clip(raw.get("body") or "", RECENT_BODY_LIMIT),
        "source": clip(source, 120),
        "component": clip(raw.get("component") or "", 64),
        "dedupe_key": clip(raw.get("dedupe_key") or "", 200),
        "status": status,
        "exp_id": clip(raw.get("exp_id") or "", EXP_ID_LIMIT),
        "delivery": _coerce_delivery(raw.get("delivery")),
    }


def _coerce_history(raw: Any) -> dict[str, Any]:
    hist = default_history()
    if not isinstance(raw, dict):
        return hist
    next_seq = raw.get("nextSeq")
    if isinstance(next_seq, int) and not isinstance(next_seq, bool) and next_seq >= 1:
        hist["nextSeq"] = next_seq
    entries: list[dict[str, Any]] = []
    raw_entries = raw.get("entries")
    if isinstance(raw_entries, list):
        for rec in raw_entries:
            entry = _coerce_history_entry(rec)
            if entry is not None and _valid_source(entry["source"]):
                entries.append(entry)
    entries.sort(key=lambda e: e["seq"])
    max_seq = max([e["seq"] for e in entries] or [0])
    hist["nextSeq"] = max(hist["nextSeq"], max_seq + 1)
    hist["entries"] = _trim_history(entries)
    return hist


def load_history() -> dict[str, Any]:
    raw = plugin_state.read_plugin_state_json(PLUGIN_ID, HISTORY_FILE, default=None)
    return _coerce_history(raw)


def save_history(hist: dict[str, Any]) -> None:
    plugin_state.write_plugin_state_json(PLUGIN_ID, HISTORY_FILE, hist)


def _history_append_locked(
    hist: dict[str, Any],
    *,
    kind: str,
    msg_type: str,
    level: str,
    title: Any,
    body: Any,
    source: str,
    component: str,
    dedupe_key: str,
    exp_id: Any = "",
    now: Optional[float] = None,
) -> dict[str, Any]:
    if not _valid_source(source):
        raise ValueError(f"source 必须是 toxlib 或 toxlib.<caller>：{source!r}")
    at = _now() if now is None else float(now)
    seq = int(hist["nextSeq"])
    hist["nextSeq"] = seq + 1
    entry = {
        "id": f"h{seq}",
        "seq": seq,
        "ts": int(round(at * 1000)),
        "created_at": _iso_utc(at),
        "kind": kind,
        "type": msg_type,
        "level": level,
        "title": clip(title, TITLE_LIMIT),
        "body": clip(body, RECENT_BODY_LIMIT),
        "source": source,
        "component": clip(component, 64),
        "dedupe_key": clip(dedupe_key, 200),
        "status": "pending",
        "exp_id": clip(exp_id if exp_id is not None else "", EXP_ID_LIMIT),
        "delivery": {},
    }
    hist["entries"].append(entry)
    hist["entries"] = _trim_history(hist["entries"])
    return entry


def _history_set_status_locked(
    hist: dict[str, Any],
    entry_id: str,
    status: str,
    delivery: Optional[dict[str, Any]] = None,
) -> Optional[dict[str, Any]]:
    for entry in hist["entries"]:
        if entry.get("id") == entry_id:
            entry["status"] = status
            if delivery is not None:
                entry["delivery"] = _coerce_delivery(delivery)
            return entry
    return None


def public_history_entry(entry: dict[str, Any]) -> dict[str, Any]:
    """历史响应脱敏：只留展示 / 状态字段，不含 target / 原始 error 等内部细节。"""
    delivery = entry.get("delivery") if isinstance(entry.get("delivery"), dict) else {}
    return {
        "id": entry.get("id") or "",
        "seq": int(entry.get("seq") or 0),
        "ts": int(entry.get("ts") or 0),
        "created_at": entry.get("created_at") or "",
        "kind": entry.get("kind") or "notice",
        "type": entry.get("type") or "info",
        "level": entry.get("level") or "info",
        "title": clip(entry.get("title") or "", TITLE_LIMIT),
        "body": clip(entry.get("body") or "", RECENT_BODY_LIMIT),
        "source": clip(entry.get("source") or "", 120),
        "component": clip(entry.get("component") or "", 64),
        "dedupe_key": clip(entry.get("dedupe_key") or "", 200),
        "status": entry.get("status") or "pending",
        "exp_id": clip(entry.get("exp_id") or "", EXP_ID_LIMIT),
        "delivery": {
            "ok": bool(delivery.get("ok")),
            "via": clip(delivery.get("via") or "", 32),
            "deduped": bool(delivery.get("deduped")),
            "error_code": clip(delivery.get("error_code") or "", 64),
        },
    }


# --------------------------------------------------------------------------- #
# 投递（共享：broker 队列 / 事件队列）
# --------------------------------------------------------------------------- #
def _deliver(outgoing: dict[str, Any], *, cfg: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """执行一次真实投递；任何失败都折成 delivery 结果，不向调用方抛出。"""
    at = _now()
    via = ""
    target = ""
    try:
        active_cfg = load_config() if cfg is None else cfg
        transport = resolve_send_transport(active_cfg)
        via = str(getattr(transport, "kind", ""))
        target = str(getattr(transport, "target", ""))
        result = transport.send(outgoing)
        return {
            "ok": True,
            "at": at,
            "id": str((result or {}).get("id") or ""),
            "deduped": bool((result or {}).get("deduped")),
            "via": via or str((result or {}).get("via") or ""),
            "target": clip(target, 200),
            "error_code": "",
            "error": "",
        }
    except NotifyTransportError as exc:
        error_code = exc.code
        error_message = exc.message
    except PluginRouteError as exc:
        error_code = exc.code
        error_message = exc.message
    except Exception as exc:  # noqa: BLE001 - 传输 / 插件异常不得冒泡到调用方
        error_code = "E_INTERNAL"
        error_message = type(exc).__name__
    return {
        "ok": False,
        "at": at,
        "id": "",
        "deduped": False,
        "via": via,
        "target": clip(target, 200),
        "error_code": error_code,
        "error": clip(error_message, 120),
    }


def _derive_source(caller: str) -> str:
    if caller == CALLER_TOXLIB:
        return CALLER_TOXLIB
    return f"{CALLER_TOXLIB}.{caller}"


def _source_cfg(cfg: dict[str, Any], caller: str, kind: str) -> dict[str, Any]:
    sources = cfg.get("sources")
    if isinstance(sources, dict):
        caller_cfg = sources.get(caller)
        if isinstance(caller_cfg, dict):
            kind_cfg = caller_cfg.get(kind)
            if isinstance(kind_cfg, dict):
                return kind_cfg
    return {}


def _source_enabled(cfg: dict[str, Any], caller: str, kind: str) -> bool:
    kind_cfg = _source_cfg(cfg, caller, kind)
    if isinstance(kind_cfg.get("enabled"), bool):
        return kind_cfg["enabled"]
    # 未显式配置的第三方来源默认开启（仅本机 info 通知），可在设置中逐个关闭。
    return True


def _source_delay(cfg: dict[str, Any], caller: str, kind: str) -> float:
    kind_cfg = _source_cfg(cfg, caller, kind)
    value = kind_cfg.get("delay_seconds")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(max(DELAY_RANGE[0], min(DELAY_RANGE[1], value)))
    return float(ASK_DEFAULT_DELAY_SECONDS) if kind == "ask" else 0.0


def _kind_type_level(kind: str, router_semantics: bool) -> tuple[str, str]:
    if router_semantics and kind in ("ask", "task_done"):
        return ROUTER_TYPE_BY_KIND[kind], ROUTER_LEVEL_BY_KIND[kind]
    return "info", "info"


def _record_known_source(caller: str) -> None:
    try:
        with plugin_state.plugin_state_lock(PLUGIN_ID):
            st = load_state()
            bs = _broker_state(st)
            known = list(bs.get("known_sources") or [])
            if caller not in known:
                known.append(caller)
                bs["known_sources"] = known
                st["broker_state"] = bs
                save_state(st)
    except Exception:  # noqa: BLE001 - 簿记失败不影响通知
        pass


# broker 非阻塞队列 + 后台 daemon 线程
_BROKER_QUEUE: "queue.Queue[dict[str, Any]]" = queue.Queue(maxsize=BROKER_QUEUE_SIZE)
_BROKER_WORKER_LOCK = threading.Lock()
_BROKER_WORKER_THREAD: Optional[threading.Thread] = None
_PENDING_LOCK = threading.Lock()
_PENDING: dict[str, dict[str, Any]] = {}


def _ensure_broker_worker() -> None:
    global _BROKER_WORKER_THREAD
    with _BROKER_WORKER_LOCK:
        if _BROKER_WORKER_THREAD is not None and _BROKER_WORKER_THREAD.is_alive():
            return
        thread = threading.Thread(
            target=_broker_worker_loop,
            name="toxlib-notify-hub-broker",
            daemon=True,
        )
        thread.start()
        _BROKER_WORKER_THREAD = thread


def _broker_worker_loop() -> None:
    while True:
        item = _BROKER_QUEUE.get()
        try:
            _process_broker_item(item)
        except Exception:  # noqa: BLE001 - 后台线程不能因单条失败退出
            pass
        finally:
            _BROKER_QUEUE.task_done()


def _process_broker_item(item: dict[str, Any]) -> None:
    entry_id = str(item.get("entry_id") or "")
    message = item.get("message") or {}
    delivery = _deliver(message)
    status = "delivered" if delivery["ok"] else "failed"
    try:
        with plugin_state.plugin_state_lock(PLUGIN_ID):
            hist = load_history()
            updated = _history_set_status_locked(hist, entry_id, status, delivery)
            if updated is not None:
                save_history(hist)
            st = load_state()
            bs = _broker_state(st)
            bs["last_delivery"] = {
                "id": entry_id,
                "at": delivery["at"],
                "ok": delivery["ok"],
                "via": delivery["via"],
                "deduped": delivery["deduped"],
                "error_code": delivery["error_code"],
                "error": delivery["error"],
                "kind": str(item.get("kind") or ""),
                "source": str(item.get("source") or ""),
            }
            st["broker_state"] = bs
            save_state(st)
    except Exception:  # noqa: BLE001 - 状态 / 历史写失败不影响后台线程
        pass


def _enqueue_broker(item: dict[str, Any]) -> bool:
    _ensure_broker_worker()
    try:
        _BROKER_QUEUE.put_nowait(item)
        return True
    except queue.Full:
        return False


def _on_delay_elapsed(entry_id: str) -> None:
    with _PENDING_LOCK:
        info = _PENDING.pop(entry_id, None)
    if not info:
        return
    try:
        with plugin_state.plugin_state_lock(PLUGIN_ID):
            hist = load_history()
            entry = next(
                (e for e in hist["entries"] if e.get("id") == entry_id), None
            )
            if entry is None or entry.get("status") != "pending":
                return
            item = {
                "entry_id": entry_id,
                "message": info["outgoing"],
                "kind": info["kind"],
                "source": info["source"],
            }
            queued = _enqueue_broker(item)
            if not queued:
                _history_set_status_locked(
                    hist,
                    entry_id,
                    "failed",
                    {
                        "ok": False,
                        "error_code": "E_NOTIFY_QUEUE_FULL",
                        "error": "通知队列已满",
                    },
                )
                save_history(hist)
    except Exception:  # noqa: BLE001 - 定时器线程异常不得冒泡
        pass


def _broker_cancel(dedupe_key: Any) -> bool:
    if not isinstance(dedupe_key, str):
        return False
    key = dedupe_key.strip()
    if not key or not _ID_RE.match(key):
        return False
    cancelled = False
    try:
        with plugin_state.plugin_state_lock(PLUGIN_ID):
            with _PENDING_LOCK:
                ids = [
                    eid
                    for eid, info in _PENDING.items()
                    if info.get("dedupe_key") == key
                ]
                infos = {eid: _PENDING.pop(eid) for eid in ids}
            for info in infos.values():
                timer = info.get("timer")
                if timer is not None:
                    timer.cancel()
            if infos:
                hist = load_history()
                for entry in hist["entries"]:
                    if entry.get("id") in infos and entry.get("status") == "pending":
                        entry["status"] = "cancelled"
                        entry["delivery"] = _coerce_delivery(
                            {
                                "ok": False,
                                "error_code": "E_NOTIFY_CANCELLED",
                                "error": "已撤销",
                            }
                        )
                        cancelled = True
                if cancelled:
                    save_history(hist)
    except Exception:  # noqa: BLE001 - cancel 永不向调用方抛异常
        return False
    return cancelled


def _broker_sources() -> list[dict[str, Any]]:
    cfg = load_config()
    st = load_state()
    bs = _broker_state(st)
    seen: list[str] = ["agent-panel"]
    sources_cfg = cfg.get("sources") if isinstance(cfg.get("sources"), dict) else {}
    for caller in list(sources_cfg.keys()) + list(bs.get("known_sources") or []):
        if caller not in seen and _valid_caller(caller):
            seen.append(caller)
    out: list[dict[str, Any]] = []
    for caller in sorted(seen):
        kinds: dict[str, Any] = {}
        for kind in KINDS:
            kinds[kind] = {
                "enabled": _source_enabled(cfg, caller, kind),
                "delay_seconds": int(_source_delay(cfg, caller, kind))
                if float(_source_delay(cfg, caller, kind)).is_integer()
                else _source_delay(cfg, caller, kind),
            }
        out.append(
            {"caller": caller, "source": _derive_source(caller), "kinds": kinds}
        )
    return out


def _broker_error(code: str, message: str) -> dict[str, Any]:
    return {
        "ok": False,
        "queued": False,
        "deduped": False,
        "error_code": code,
        "error": message,
    }


def _broker_notify(request: Any) -> dict[str, Any]:
    if not isinstance(request, dict):
        return _broker_error("E_NOTIFY_SCHEMA", "request 必须是对象")
    unknown = sorted(set(request) - _REQUEST_KEYS)
    if unknown:
        return _broker_error(
            "E_NOTIFY_SCHEMA", f"request 含未知字段：{', '.join(str(k) for k in unknown)}"
        )
    caller = request.get("caller")
    if not _valid_caller(caller):
        return _broker_error(
            "E_NOTIFY_SOURCE_INVALID",
            "caller 必须是 ^[a-z0-9][a-z0-9_-]{0,63}$ 或 'toxlib'",
        )
    kind = request.get("kind")
    if not isinstance(kind, str) or kind not in KINDS:
        return _broker_error(
            "E_NOTIFY_KIND_INVALID", f"kind 只能是 {' / '.join(KINDS)}"
        )
    title = request.get("title", "")
    if title is None:
        title = ""
    if not isinstance(title, str):
        return _broker_error("E_NOTIFY_SCHEMA", "title 必须是字符串")
    body = request.get("body", "")
    if body is None:
        body = ""
    if not isinstance(body, str):
        return _broker_error("E_NOTIFY_SCHEMA", "body 必须是字符串")
    dedupe_raw = request.get("dedupe_key", "")
    if dedupe_raw is None:
        dedupe_raw = ""
    if not isinstance(dedupe_raw, str):
        return _broker_error("E_NOTIFY_SCHEMA", "dedupe_key 必须是字符串")
    dedupe_key = dedupe_raw.strip()
    if dedupe_key and not _ID_RE.match(dedupe_key):
        return _broker_error(
            "E_NOTIFY_SCHEMA", "dedupe_key 只允许 1..200 位字母数字与 _.:@-"
        )
    exp_raw = request.get("exp_id", "")
    if exp_raw is None:
        exp_raw = ""
    if not isinstance(exp_raw, str):
        return _broker_error("E_NOTIFY_SCHEMA", "exp_id 必须是字符串")
    exp_id = clip(exp_raw.strip(), EXP_ID_LIMIT)
    delay_raw = request.get("delay_seconds")
    if delay_raw is not None:
        if isinstance(delay_raw, bool) or not isinstance(delay_raw, (int, float)):
            return _broker_error("E_NOTIFY_SCHEMA", "delay_seconds 必须是数字")
        if delay_raw != delay_raw:  # NaN
            return _broker_error("E_NOTIFY_SCHEMA", "delay_seconds 非法")
    source = _derive_source(caller)
    _record_known_source(caller)
    cfg = load_config()
    if not _source_enabled(cfg, caller, kind):
        return {
            "ok": False,
            "queued": False,
            "deduped": False,
            "skipped": "disabled",
            "source": source,
            "kind": kind,
        }
    router_semantics = cfg.get("router_semantics") is True
    msg_type, level = _kind_type_level(kind, router_semantics)
    outgoing = validate_outgoing(
        {
            "type": msg_type,
            "level": level,
            "title": clip(title, TITLE_LIMIT),
            "body": _with_close_hint(body),
            "source": source,
            "dedupe_key": dedupe_key,
        }
    )
    if delay_raw is None:
        delay = _source_delay(cfg, caller, kind)
    else:
        delay = float(max(DELAY_RANGE[0], min(DELAY_RANGE[1], float(delay_raw))))
    now = _now()
    with plugin_state.plugin_state_lock(PLUGIN_ID):
        hist = load_history()
        existing = None
        if dedupe_key:
            for entry in reversed(hist["entries"]):
                if entry.get("dedupe_key") != dedupe_key:
                    continue
                if entry.get("status") == "pending":
                    existing = entry
                    break
                if entry.get("status") == "delivered" and (
                    now - (entry.get("ts", 0) / 1000.0)
                ) < DEDUPE_TTL:
                    existing = entry
                    break
        if existing is not None:
            return {
                "ok": True,
                "queued": False,
                "deduped": True,
                "id": existing["id"],
                "seq": existing["seq"],
                "source": existing["source"],
                "kind": existing["kind"],
                "type": existing["type"],
                "status": existing["status"],
            }
        entry = _history_append_locked(
            hist,
            kind=kind,
            msg_type=outgoing["type"],
            level=outgoing.get("level", "info"),
            title=outgoing["title"],
            body=outgoing["body"],
            source=source,
            component=caller,
            dedupe_key=dedupe_key,
            exp_id=exp_id,
            now=now,
        )
        save_history(hist)
    entry_id = entry["id"]
    if delay > 0:
        timer = threading.Timer(float(delay), _on_delay_elapsed, args=(entry_id,))
        timer.daemon = True
        with _PENDING_LOCK:
            _PENDING[entry_id] = {
                "timer": timer,
                "dedupe_key": dedupe_key,
                "outgoing": outgoing,
                "kind": kind,
                "source": source,
            }
        timer.start()
        return {
            "ok": True,
            "queued": True,
            "deduped": False,
            "id": entry_id,
            "seq": entry["seq"],
            "source": source,
            "kind": kind,
            "type": outgoing["type"],
            "status": "pending",
            "delay_seconds": int(delay) if float(delay).is_integer() else delay,
        }
    item = {
        "entry_id": entry_id,
        "message": outgoing,
        "kind": kind,
        "source": source,
    }
    if not _enqueue_broker(item):
        with plugin_state.plugin_state_lock(PLUGIN_ID):
            hist2 = load_history()
            _history_set_status_locked(
                hist2,
                entry_id,
                "failed",
                {
                    "ok": False,
                    "error_code": "E_NOTIFY_QUEUE_FULL",
                    "error": "通知队列已满",
                },
            )
            save_history(hist2)
        result = _broker_error("E_NOTIFY_QUEUE_FULL", "通知队列已满")
        result.update({"id": entry_id, "source": source, "kind": kind})
        return result
    return {
        "ok": True,
        "queued": True,
        "deduped": False,
        "id": entry_id,
        "seq": entry["seq"],
        "source": source,
        "kind": kind,
        "type": outgoing["type"],
        "status": "pending",
        "delay_seconds": 0,
    }


class NotifyBrokerService:
    """``notify.broker`` 服务（api_version ``1.0``）：插件间通知投递 / 撤销 / 来源查询。

    - ``notify(request)``：校验 caller / kind 等，来源只由 broker 派生为
      ``toxlib`` 或 ``toxlib.<caller>``；入非阻塞队列立即返回；非法请求 / 开关关闭 /
      投递失败都不向调用方抛异常。
    - ``cancel(dedupe_key)``：撤销仍在延迟中的通知；不存在 / 已入队 / 已发送返回 False。
    - ``sources()``：列出已知来源及其 kind 开关 / 延迟配置。
    """

    key = "notify.broker"
    api_version = "1.0"

    def notify(self, request: Any) -> dict[str, Any]:
        try:
            return _broker_notify(request)
        except Exception as exc:  # noqa: BLE001 - 服务接口永不向调用方抛异常
            return _broker_error("E_NOTIFY_INTERNAL", type(exc).__name__)

    def cancel(self, dedupe_key: Any) -> bool:
        try:
            return _broker_cancel(dedupe_key)
        except Exception:  # noqa: BLE001
            return False

    def sources(self) -> list[dict[str, Any]]:
        try:
            return _broker_sources()
        except Exception:  # noqa: BLE001
            return []


# --------------------------------------------------------------------------- #
# 事件自动通知（默认关；固定 info；非阻塞队列 + 后台线程）
# --------------------------------------------------------------------------- #
_EVENT_PAYLOAD_FIELDS: dict[str, tuple[str, ...]] = {
    "analysis.completed": ("experiment", "method", "analysis_id"),
    "design.changed": ("exp_id",),
    "reagents.changed": ("id", "action"),
    "compounds.changed": (),
    "records.changed": ("experiment", "record_id", "action"),
    "project.opened": (),
}

_EVENT_QUEUE: "queue.Queue[dict[str, Any]]" = queue.Queue(maxsize=EVENT_QUEUE_SIZE)
_WORKER_LOCK = threading.Lock()
_WORKER_THREAD: Optional[threading.Thread] = None


def _event_state(st: dict[str, Any]) -> dict[str, Any]:
    es = st.get("event_state")
    if not isinstance(es, dict):
        es = default_event_state()
        st["event_state"] = es
    for key, value in default_event_state().items():
        es.setdefault(key, value)
    if not isinstance(es.get("recent_keys"), dict):
        es["recent_keys"] = {}
    return es


def _event_dedupe_key(topic: str, payload: dict[str, Any], now: float) -> str:
    day = time.strftime("%Y%m%d", time.localtime(now))
    minute = time.strftime("%Y%m%d%H%M", time.localtime(now))
    parts = [topic]
    for name in _EVENT_PAYLOAD_FIELDS.get(topic, ()):
        parts.append(f"{name}={_scalar(payload.get(name))}")
    parts.append(f"m={minute}")
    canonical = "|".join(parts)
    digest = hashlib.sha1(canonical.encode("utf-8")).hexdigest()[:16]
    key = f"tl.{topic}.{day}.{digest}"
    if not _ID_RE.match(key):
        key = f"tl.ev.{day}.{digest}"
    return key


def _event_message(topic: str, payload: dict[str, Any], now: float) -> dict[str, Any]:
    body_payload = payload if isinstance(payload, dict) else {}

    def val(name: str) -> str:
        return _scalar(body_payload.get(name))

    if topic == "analysis.completed":
        title = "toxlib 分析完成"
        experiment = val("experiment")
        method = val("method")
        pieces = []
        if experiment:
            pieces.append(f"实验 {experiment}")
        if method:
            pieces.append(f"方法 {method}")
        body = " · ".join(pieces)
    elif topic == "design.changed":
        title = "toxlib 设计已更新"
        exp_id = val("exp_id")
        body = f"实验 {exp_id}" if exp_id else ""
    elif topic == "reagents.changed":
        title = "toxlib 试剂已变更"
        body = " ".join(x for x in (val("action"), val("id")) if x)
    elif topic == "compounds.changed":
        title = "toxlib 化合物已更新"
        body = ""
    elif topic == "records.changed":
        title = "toxlib 记录已更新"
        experiment = val("experiment")
        tail = " ".join(x for x in (val("action"), val("record_id")) if x)
        pieces = []
        if experiment:
            pieces.append(f"实验 {experiment}")
        if tail:
            pieces.append(tail)
        body = " · ".join(pieces)
    elif topic == "project.opened":
        title = "toxlib 已打开项目"
        body = ""
    else:
        title = "toxlib 事件通知"
        body = ""
    return validate_outgoing(
        {
            "type": "info",
            "level": "info",
            "title": title,
            "body": _with_close_hint(body),
            "source": DEFAULT_SOURCE,
            "dedupe_key": _event_dedupe_key(topic, body_payload, now),
        }
    )


def _ensure_worker() -> None:
    global _WORKER_THREAD
    with _WORKER_LOCK:
        if _WORKER_THREAD is not None and _WORKER_THREAD.is_alive():
            return
        thread = threading.Thread(
            target=_worker_loop,
            name="toxlib-notify-hub-events",
            daemon=True,
        )
        thread.start()
        _WORKER_THREAD = thread


def _worker_loop() -> None:
    while True:
        item = _EVENT_QUEUE.get()
        try:
            _process_event_item(item)
        except Exception:  # noqa: BLE001 - 后台线程不能因单条失败退出
            pass
        finally:
            _EVENT_QUEUE.task_done()


def _process_event_item(item: dict[str, Any]) -> None:
    topic = str(item.get("topic") or "")
    message = item.get("message") or {}
    entry_id = str(item.get("entry_id") or "")
    delivery = _deliver(message)
    entry = {
        "at": delivery["at"],
        "topic": topic,
        "ok": delivery["ok"],
        "id": delivery["id"],
        "deduped": delivery["deduped"],
        "via": delivery["via"],
        "target": delivery["target"],
        "error_code": delivery["error_code"],
        "error": clip(delivery["error"], 120),
    }
    try:
        with plugin_state.plugin_state_lock(PLUGIN_ID):
            st = load_state()
            es = _event_state(st)
            es["last_event"] = entry
            st["event_state"] = es
            save_state(st)
            if entry_id:
                hist = load_history()
                updated = _history_set_status_locked(
                    hist,
                    entry_id,
                    "delivered" if delivery["ok"] else "failed",
                    delivery,
                )
                if updated is not None:
                    save_history(hist)
    except Exception:  # noqa: BLE001
        pass


def _on_event(envelope: Any) -> None:
    """事件订阅者：只做 config/topic 检查、节流、dedupe_key 计算并入队（不阻塞）。"""
    if not isinstance(envelope, dict):
        return
    topic = str(envelope.get("topic") or "")
    if topic not in TOPICS:
        return
    try:
        cfg = load_config()
        ev = cfg.get("events") or {}
        if ev.get("enabled") is not True:
            return
        topics = ev.get("topics") or {}
        if topics.get(topic) is not True:
            return
        now = _now()
        payload = envelope.get("payload")
        if not isinstance(payload, dict):
            payload = {}
        message = _event_message(topic, payload, now)
        key = message["dedupe_key"]
        min_interval = int(ev.get("min_interval_sec") or 0)
        daily_max = int(ev.get("daily_max") or 0)
        _ensure_worker()
        with plugin_state.plugin_state_lock(PLUGIN_ID):
            st = load_state()
            es = _event_state(st)
            today = time.strftime("%Y-%m-%d", time.localtime(now))
            if es.get("date") != today:
                es["date"] = today
                es["count"] = 0
                es["last_at"] = 0.0
                es["recent_keys"] = {}
            recent = {
                str(k): float(v)
                for k, v in (es.get("recent_keys") or {}).items()
                if isinstance(v, (int, float)) and not isinstance(v, bool)
            }
            recent = {k: v for k, v in recent.items() if now - v < EVENT_RECENT_TTL}
            es["recent_keys"] = recent
            prev_count = int(es.get("count") or 0)
            prev_last = float(es.get("last_at") or 0.0)
            if key in recent:
                es["skipped_dedupe"] = int(es.get("skipped_dedupe") or 0) + 1
            elif min_interval > 0 and prev_last and (now - prev_last) < min_interval:
                es["skipped_interval"] = int(es.get("skipped_interval") or 0) + 1
            elif daily_max > 0 and prev_count >= daily_max:
                es["skipped_cap"] = int(es.get("skipped_cap") or 0) + 1
            else:
                recent[key] = now
                while len(recent) > MAX_RECENT_KEYS:
                    oldest = min(recent, key=lambda k: recent[k])
                    recent.pop(oldest, None)
                es["recent_keys"] = recent
                es["count"] = prev_count + 1
                es["last_at"] = now
                hist = load_history()
                exp_id = (payload.get("exp_id") or payload.get("experiment") or "")
                hist_entry = _history_append_locked(
                    hist,
                    kind="event",
                    msg_type=message["type"],
                    level=message.get("level", "info"),
                    title=message["title"],
                    body=message["body"],
                    source=message["source"],
                    component=PLUGIN_ID,
                    dedupe_key=key,
                    exp_id=exp_id,
                    now=now,
                )
                try:
                    _EVENT_QUEUE.put_nowait(
                        {
                            "topic": topic,
                            "message": message,
                            "at": now,
                            "entry_id": hist_entry["id"],
                        }
                    )
                    save_history(hist)
                except queue.Full:
                    es["dropped"] = int(es.get("dropped") or 0) + 1
                    es["count"] = prev_count
                    es["last_at"] = prev_last
                    recent.pop(key, None)
                    es["recent_keys"] = recent
                    _history_set_status_locked(
                        hist,
                        hist_entry["id"],
                        "failed",
                        {
                            "ok": False,
                            "error_code": "E_NOTIFY_QUEUE_FULL",
                            "error": "事件队列已满",
                        },
                    )
                    save_history(hist)
            st["event_state"] = es
            save_state(st)
    except Exception:  # noqa: BLE001 - 事件订阅者异常不能影响发布者
        return


# --------------------------------------------------------------------------- #
# 路由 handler
# --------------------------------------------------------------------------- #
def _read_json_body(ctx: Any) -> dict[str, Any]:
    body = getattr(ctx, "body", b"") or b""
    if len(body) > MAX_POST_BYTES:
        raise PluginRouteError(
            "E_SCHEMA_INVALID", f"请求体过大（上限 {MAX_POST_BYTES} 字节）"
        )
    return ctx.json()


def _probe_health(cfg: dict[str, Any], resolved: str) -> dict[str, Any]:
    at = _now()
    if not resolved:
        return {
            "at": at,
            "ok": False,
            "service": "",
            "target": "",
            "error": "未配置 hub_url",
            "error_code": "E_HUB_UNREACHABLE",
        }
    try:
        transport = HubHttpTransport(resolved)
    except NotifyTransportError as exc:
        return {
            "at": at,
            "ok": False,
            "service": "",
            "target": resolved,
            "error": exc.message,
            "error_code": exc.code,
        }
    health = transport.health(timeout=2.0)
    health["at"] = at
    return health


def _state(ctx: Any) -> dict[str, Any]:
    cfg = load_config()
    resolved = resolve_hub_url(cfg)
    st = load_state()
    probe = ctx.flag("probe")
    if probe:
        health = _probe_health(cfg, resolved)
        with plugin_state.plugin_state_lock(PLUGIN_ID):
            st = load_state()
            st["last_health"] = health
            save_state(st)
    else:
        health = st.get("last_health") or {}
    local = detect_local_notify_hub()
    bs = _broker_state(st)
    hist = load_history()
    return {
        "config": _public_config(cfg),
        "platform": platform_name(),
        "hub_url_resolved": resolved,
        "health": health,
        "local_reuse": {
            "enabled": bool(cfg.get("local_reuse")),
            "platform": local.get("platform", ""),
            "present": bool(local.get("present")),
            "root": local.get("root", ""),
            "cli_ready": bool(local.get("cli_ready")),
            "usable": bool(local.get("usable")),
        },
        "events": {
            "config": json.loads(json.dumps(cfg.get("events") or {}, ensure_ascii=False)),
            "state": st.get("event_state") or default_event_state(),
        },
        "broker": {
            "known_sources": list(bs.get("known_sources") or []),
            "sources": _broker_sources(),
            "last_delivery": bs.get("last_delivery") or {},
            "history_total": len(hist["entries"]),
        },
    }


def _config_update(ctx: Any) -> dict[str, Any]:
    payload = _read_json_body(ctx)
    with plugin_state.plugin_state_lock(PLUGIN_ID):
        cfg = load_config()
        updated = apply_config_patch(cfg, payload)
        save_config(updated)
    return _public_config(updated)


def _history_route(ctx: Any) -> dict[str, Any]:
    raw_limit = ctx.query_first("limit")
    if raw_limit is None or str(raw_limit).strip() == "":
        limit = 5
    else:
        try:
            limit = int(str(raw_limit).strip())
        except ValueError:
            raise PluginRouteError("E_SCHEMA_INVALID", "limit 必须是整数") from None
    limit = max(1, min(50, limit))
    hist = load_history()
    entries = hist["entries"]
    newest_first = list(reversed(entries))
    selected = newest_first[:limit]
    messages = [public_history_entry(entry) for entry in selected]
    return {
        "count": len(messages),
        "limit": limit,
        "total": len(entries),
        "messages": messages,
    }


def _history_clear(ctx: Any) -> dict[str, Any]:
    """POST history/clear：清空历史 entries，取消 _PENDING 延迟任务，保留 nextSeq。"""
    with plugin_state.plugin_state_lock(PLUGIN_ID):
        with _PENDING_LOCK:
            pending = list(_PENDING.values())
            _PENDING.clear()
        for info in pending:
            timer = info.get("timer")
            if timer is not None:
                timer.cancel()
        hist = load_history()
        cleared = len(hist["entries"])
        hist["entries"] = []
        if int(hist.get("nextSeq") or 1) < 1:
            hist["nextSeq"] = 1
        save_history(hist)
    return {"cleared": cleared}


# --------------------------------------------------------------------------- #
# 注册（加载期上下文内）：routes → 服务 → 事件订阅
# --------------------------------------------------------------------------- #
register_plugin_route("GET", "state", _state)
register_plugin_route("POST", "config", _config_update)
register_plugin_route("GET", "history", _history_route)
register_plugin_route("POST", "history/clear", _history_clear)

_BROKER_SERVICE = NotifyBrokerService()
register_service(_BROKER_SERVICE)

_EVENT_SUBSCRIPTIONS = [
    design_events.subscribe(topic, _on_event, source=PLUGIN_ID) for topic in TOPICS
]
