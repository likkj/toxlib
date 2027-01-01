"""agent-panel 设置 / 状态存储（1.6.0，纯插件；b-1278 Claudian 设置对齐）。

所有状态只写 ``plugin_state_dir('agent-panel')``：

- ``settings.json``：非密钥设置（providers / ui / install / systemPrompt /
  sharedEnvironmentVariables / envSnippets），原子写；
- ``sessions.json`` / ``install-jobs.json`` / ``updates.json``：由
  ``sessions.py`` / ``jobs.py`` / ``updates.py`` 写。

凭据边界（b-1275 延续）：插件不自管 API key / 凭据，不写、不读、不删旧
``secrets.json``（旧文件保留原地；旧 ``settings.json`` 里残留的 ``authMode``
读取时忽略）。``providers.<p>.env`` 只收非敏感运行时变量，键名（大小写不敏感）含
``KEY / TOKEN / SECRET / PASSWORD / PASSWD / CREDENTIAL / AUTH / BASE_URL`` 一律拒绝；
共享环境变量与 env 片段同样拒绝敏感键。
不读写宿主 ``settings.json``，不读写 ``~/.claude/settings.json``、
``~/.dsh/.credentials.yaml``、``~/.codex/auth.json`` 等原生凭据/配置正文；不接 cc-switch。
"""

from __future__ import annotations

import json
import math
import re
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from adapters.ui import plugin_state

PLUGIN_ID = "agent-panel"
SETTINGS_FILE = "settings.json"
SCHEMA_VERSION = 1
#: 2 = b-1278 Claudian 语义（modelAliases / visibleModels 显式枚举 / bool codeMode 等）；
#: 3 = b-1309 三 provider 默认权限全部放开（旧默认一次性迁移）。
SETTINGS_REVISION = 3
#: b-1278 Claudian 迁移的「非旧版」下限（rev 2 及以后不再重复做 visibleModels 补种）。
_CLAUDIAN_REVISION = 2
#: b-1309 权限默认值迁移前的旧默认（仅用于一次性迁移判据）。
LEGACY_DEFAULT_PERMISSION = {
    "claude": "auto",
    "codex": "auto-review",
    "dsh": "normal",
}

PROVIDERS = ("claude", "codex", "dsh", "hermes")
NODE_SOURCE_IDS = ("nodejs", "npmmirror", "tuna", "ustc", "huaweicloud")
NPM_SOURCE_IDS = ("npmjs", "npmmirror", "tencent", "huaweicloud")
SOURCE_MODES = ("auto", "official", "mirror", "custom")
TARGETS = ("node", "npm", "dsh", "claude", "codex")
INSTALLATION_METHODS = ("native-windows",)  # WSL 暂不支持（b-1278 口径）

PERMISSION_MODES: dict[str, tuple[str, ...]] = {
    "claude": ("auto", "manual", "acceptEdits", "yolo"),
    "codex": ("auto-review", "normal", "yolo"),
    "dsh": ("normal", "yolo", "read-only"),
    # Hermes：ACP default / accept_edits / dont_ask 三模式 + yolo（仅子进程环境 HERMES_YOLO_MODE=1）
    "hermes": ("default", "accept_edits", "dont_ask", "yolo"),
}
#: 各 provider 合法 Effort 档位（与 web/shared.mjs EFFORT_OPTIONS 镜像；codex ultra 另受 enableUltraEffort 门控）。
EFFORT_OPTIONS: dict[str, tuple[str, ...]] = {
    "claude": ("low", "medium", "high", "xhigh", "max"),
    "codex": ("minimal", "low", "medium", "high", "xhigh"),
    "dsh": ("low", "medium", "high", "max"),
    # Hermes ACP 无推理强度切口：不暴露 effort 选项（隐藏 / 不发送）
    "hermes": (),
}


def allowed_efforts(provider: str, provider_cfg: Optional[dict[str, Any]] = None) -> tuple[str, ...]:
    """provider 合法 Effort 列表；Codex enableUltraEffort=true 时追加 ultra。"""
    values = list(EFFORT_OPTIONS.get(provider, ()))
    if provider == "codex" and isinstance(provider_cfg, dict) and provider_cfg.get("enableUltraEffort"):
        if "ultra" not in values:
            values.append("ultra")
    return tuple(values)
#: Codex safeMode 按 Claudian：workspace-write | read-only（旧 danger-full-access 迁移见下）。
CODEX_SAFE_MODES = ("workspace-write", "read-only")
#: dsh 旧枚举（仅用于旧 settings.json 迁移：both → true，其余 → false）。
DSH_CODE_MODES = ("native", "both")
CODEX_RESPONSE_STYLES = ("pragmatic", "friendly", "none")
CODEX_RESPONSE_VERBOSITIES = ("default", "low", "medium", "high")
CODEX_REASONING_SUMMARIES = ("auto", "concise", "detailed", "none")
ENV_SNIPPET_SCOPES = ("shared", "claude", "codex", "dsh", "hermes")

ENV_PREFIXES: dict[str, tuple[str, ...]] = {
    "claude": ("ANTHROPIC_", "CLAUDE_"),
    "codex": ("OPENAI_", "CODEX_"),
    "dsh": ("DSH_", "DEEPSEEK_"),
    "hermes": ("HERMES_",),
}

#: 环境变量键名（大小写不敏感）含以下任一子串即视为敏感键：拒绝写入/生效。
SENSITIVE_ENV_HINTS: tuple[str, ...] = (
    "KEY",
    "TOKEN",
    "SECRET",
    "PASSWORD",
    "PASSWD",
    "CREDENTIAL",
    "AUTH",
    "BASE_URL",
)


def _is_sensitive_env_key(key: Any) -> bool:
    upper = str(key).upper()
    if not upper:
        return False
    return any(hint in upper for hint in SENSITIVE_ENV_HINTS)


_ENV_KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/@:-]{0,127}$")
_PRESET_RE = re.compile(r"^[a-z0-9][a-z0-9._/@-]{0,127}$")
_SNIPPET_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_CRLF_RE = re.compile(r"[\x00\r\n]")
_ABSOLUTE_PATH_RE = re.compile(r"^(?:/|\\\\|[A-Za-z]:[\\/]|~[\\/])")
#: 内部基础包/内置 bundle 不得作为用户 presetPlugins 覆盖。
_RESERVED_PRESET_PLUGINS = frozenset(
    {"@deepseek-ai/dsh-base", "@deepseek-ai/dsh-web-app", "dsh-base", "dsh-web-app"}
)
SYSTEM_PROMPT_LIMIT = 16384
ENV_TEXT_LIMIT = 8192
SNIPPET_LIMIT = 64
# E4（b-1625）：后台保活软上限（settings.session.maxBackgroundSessions，默认 4，范围 0..8）
DEFAULT_MAX_BACKGROUND_SESSIONS = 4
MAX_BACKGROUND_SESSIONS_LIMIT = 8


class ConfigError(Exception):
    """设置/凭据校验或读写错误（稳定错误码，由 plugin.py 映射 E1 错误）。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        hint: str = "",
        details: Optional[dict[str, Any]] = None,
    ) -> None:
        super().__init__(message)
        self.code = str(code)
        self.message = str(message)
        self.hint = str(hint)
        self.details = dict(details or {})


# --------------------------------------------------------------------------- #
# 默认值
# --------------------------------------------------------------------------- #
def default_provider_settings(provider: str) -> dict[str, Any]:
    base: dict[str, Any] = {
        "enabled": True,
        "installationMethod": "native-windows",
        "cliPath": "",
        "models": [],
        "discoveredModels": [],
        "visibleModels": [],
        "modelAliases": {},
        "defaultModel": "",
        "effortByModel": {},
        "env": {},
    }
    if provider == "claude":
        base.update(
            {
                "permissionMode": "yolo",
                "promptSuggestions": False,
                "outputStyle": None,
                "discoveredOutputStyles": [],
                "loadUserSettings": True,
                "enableChrome": False,
            }
        )
    elif provider == "codex":
        base.update(
            {
                "permissionMode": "yolo",
                "safeMode": "workspace-write",
                "enableUltraEffort": False,
                "responseStyle": "pragmatic",
                "responseVerbosity": "default",
                "reasoningSummary": "detailed",
            }
        )
    elif provider == "dsh":
        base.update(
            {
                "permissionMode": "yolo",
                "codeMode": False,
                "presetPlugins": "",
                "preferredReasoningByModel": {},
            }
        )
    elif provider == "hermes":
        base.update(
            {
                # 默认与其它 provider 一致放开；yolo 经子进程环境 HERMES_YOLO_MODE=1 生效
                "permissionMode": "yolo",
            }
        )
    return base


def default_settings() -> dict[str, Any]:
    return {
        "schemaVersion": SCHEMA_VERSION,
        "settingsRevision": SETTINGS_REVISION,
        "providers": {provider: default_provider_settings(provider) for provider in PROVIDERS},
        "ui": {"defaultProvider": "claude", "tabOrder": list(PROVIDERS)},
        "install": {
            "sourceMode": "auto",
            "sourceOrder": {"node": [], "npm": []},
            "sourceId": {"node": "", "npm": ""},
            "proxyUrl": "",
            "allowAdmin": False,
        },
        "systemPrompt": "",
        "sharedEnvironmentVariables": "",
        "envSnippets": [],
        # E4（b-1625）：会话生命周期设置——后台保活软上限（默认 4，范围 0..8）
        "session": {"maxBackgroundSessions": DEFAULT_MAX_BACKGROUND_SESSIONS},
    }


# --------------------------------------------------------------------------- #
# 通用校验工具
# --------------------------------------------------------------------------- #
def _type_name(value: Any) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    if value is None:
        return "null"
    return type(value).__name__


def _need_dict(value: Any, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ConfigError(
            "E_SCHEMA_INVALID", f"{path} 必须是对象（收到 {_type_name(value)}）"
        )
    return value


def _check_keys(obj: dict[str, Any], allowed: set[str] | frozenset[str], path: str) -> None:
    unknown = sorted(str(key) for key in obj if key not in allowed)
    if unknown:
        raise ConfigError(
            "E_SCHEMA_INVALID",
            f"{path} 含未知字段：{', '.join(unknown)}",
            details={"path": path, "unknown": unknown},
        )


def _need_bool(value: Any, path: str) -> bool:
    if not isinstance(value, bool):
        raise ConfigError("E_SCHEMA_INVALID", f"{path} 必须是布尔值")
    return value


def _normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _need_text(value: Any, path: str, *, limit: int = 4096, allow_empty: bool = True) -> str:
    if not isinstance(value, str):
        raise ConfigError(
            "E_SCHEMA_INVALID", f"{path} 必须是字符串（收到 {_type_name(value)}）"
        )
    if _CRLF_RE.search(value):
        raise ConfigError("E_SCHEMA_INVALID", f"{path} 不能包含控制字符或换行")
    if len(value) > limit:
        raise ConfigError("E_SCHEMA_INVALID", f"{path} 超过长度上限（{limit} 字符）")
    if not allow_empty and not value.strip():
        raise ConfigError("E_SCHEMA_INVALID", f"{path} 不能为空")
    return value


def _need_multiline(value: Any, path: str, *, limit: int = ENV_TEXT_LIMIT) -> str:
    if not isinstance(value, str):
        raise ConfigError(
            "E_SCHEMA_INVALID", f"{path} 必须是字符串（收到 {_type_name(value)}）"
        )
    text = _normalize_newlines(value)
    if "\x00" in text:
        raise ConfigError("E_SCHEMA_INVALID", f"{path} 不能包含 NUL 控制字符")
    if len(text) > limit:
        raise ConfigError("E_SCHEMA_INVALID", f"{path} 超过长度上限（{limit} 字符）")
    return text


def _need_str_list(value: Any, path: str, *, limit: int = 200) -> list[str]:
    if not isinstance(value, list):
        raise ConfigError("E_SCHEMA_INVALID", f"{path} 必须是字符串数组")
    if len(value) > limit:
        raise ConfigError("E_SCHEMA_INVALID", f"{path} 条目数超过上限（{limit}）")
    out: list[str] = []
    for index, item in enumerate(value):
        out.append(_need_text(item, f"{path}[{index}]", limit=256))
    return out


def _need_str_map(
    value: Any, path: str, *, limit: int = 200, value_limit: int = 256
) -> dict[str, str]:
    obj = _need_dict(value, path)
    if len(obj) > limit:
        raise ConfigError("E_SCHEMA_INVALID", f"{path} 条目数超过上限（{limit}）")
    out: dict[str, str] = {}
    for key, item in obj.items():
        if not isinstance(key, str) or not key or len(key) > 256 or _CRLF_RE.search(key):
            raise ConfigError("E_SCHEMA_INVALID", f"{path} 的键必须是非空字符串（≤256 字符）")
        out[key] = _need_text(item, f"{path}.{key}", limit=value_limit)
    return out


def _validate_cli_path(value: Any, path: str) -> str:
    text = _need_text(value, path, limit=2048).strip()
    if not text:
        return ""
    if any(char in text for char in ('"', "'", "`", "<", ">", "|", "\x00")):
        raise ConfigError("E_SCHEMA_INVALID", f"{path} 含非法字符")
    if not _ABSOLUTE_PATH_RE.match(text):
        raise ConfigError(
            "E_SCHEMA_INVALID",
            f"{path} 必须是绝对路径（留空 = 自动检测）",
            hint="例：C:\\Users\\...\\claude.cmd 或 /usr/local/bin/claude",
        )
    return text


def _validate_output_style(value: Any, path: str) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ConfigError("E_SCHEMA_INVALID", f"{path} 必须是字符串或 null")
    text = _need_text(value, path, limit=128).strip()
    return text or None


def _validate_discovered_output_styles(value: Any, path: str) -> list[str]:
    items = _need_str_list(value, path, limit=50)
    out: list[str] = []
    for item in items:
        text = item.strip()
        if text and text not in out:
            out.append(text)
    return out


def _validate_visible_models(value: Any, path: str) -> list[str]:
    items = _need_str_list(value, path, limit=200)
    out: list[str] = []
    for item in items:
        text = item.strip()
        if text and text not in out:
            out.append(text)
    return out


def _validate_models(value: Any, path: str) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise ConfigError("E_SCHEMA_INVALID", f"{path} 必须是数组")
    if len(value) > 500:
        raise ConfigError("E_SCHEMA_INVALID", f"{path} 条目数超过上限（500）")
    allowed = {
        "id",
        "value",
        "name",
        "label",
        "source",
        "resolvedModel",
        "supportedEffortLevels",
        "efforts",
        "supportsEffort",
        "supportsAdaptiveThinking",
        "supportsAutoMode",
        "description",
        "hidden",
        "isAvailable",
        "available",
        "defaultReasoningEffort",
        "isDefault",
        "provider",
        "providerKey",
        "providerLabel",
        "model",
        "encodedId",
        "reasoning",
        "reasoningMetadataResolved",
    }
    out: list[dict[str, Any]] = []
    for index, item in enumerate(value):
        item_path = f"{path}[{index}]"
        obj = _need_dict(item, item_path)
        unknown = sorted(key for key in obj if key not in allowed)
        if unknown:
            raise ConfigError(
                "E_SCHEMA_INVALID",
                f"{item_path} 含未知字段：{', '.join(unknown)}",
            )
        model_id = obj.get("id")
        if model_id is None and isinstance(obj.get("value"), str):
            model_id = obj.get("value")
        if model_id is None and isinstance(obj.get("model"), str):
            model_id = obj.get("model")
        if not isinstance(model_id, str) or not model_id.strip() or len(model_id) > 256:
            raise ConfigError("E_SCHEMA_INVALID", f"{item_path}.id 必须是非空字符串")
        if _CRLF_RE.search(model_id):
            raise ConfigError("E_SCHEMA_INVALID", f"{item_path}.id 不能包含换行")
        cleaned: dict[str, Any] = {"id": model_id}
        for text_key in (
            "value",
            "name",
            "label",
            "source",
            "resolvedModel",
            "description",
            "defaultReasoningEffort",
            "provider",
            "providerKey",
            "providerLabel",
            "model",
            "encodedId",
        ):
            if text_key in obj:
                cleaned[text_key] = _need_text(obj[text_key], f"{item_path}.{text_key}", limit=512)
        for list_key in ("supportedEffortLevels", "efforts"):
            if list_key in obj:
                cleaned[list_key] = _need_str_list(obj[list_key], f"{item_path}.{list_key}", limit=32)
        for bool_key in (
            "supportsEffort",
            "supportsAdaptiveThinking",
            "supportsAutoMode",
            "hidden",
            "isDefault",
            "isAvailable",
            "available",
            "reasoningMetadataResolved",
        ):
            if bool_key in obj:
                cleaned[bool_key] = _need_bool(obj[bool_key], f"{item_path}.{bool_key}")
        if "reasoning" in obj:
            reasoning = obj["reasoning"]
            if not isinstance(reasoning, list):
                raise ConfigError("E_SCHEMA_INVALID", f"{item_path}.reasoning 必须是数组")
            rows: list[dict[str, Any]] = []
            for r_index, row in enumerate(reasoning[:64]):
                r_obj = _need_dict(row, f"{item_path}.reasoning[{r_index}]")
                r_clean = {
                    "id": _need_text(r_obj.get("id"), f"{item_path}.reasoning[{r_index}].id", limit=64),
                    "name": _need_text(r_obj.get("name", ""), f"{item_path}.reasoning[{r_index}].name", limit=128),
                }
                if "description" in r_obj:
                    r_clean["description"] = _need_text(
                        r_obj["description"], f"{item_path}.reasoning[{r_index}].description", limit=512
                    )
                rows.append(r_clean)
            cleaned["reasoning"] = rows
        out.append(cleaned)
    return out


#: Claudian chat preset 自带行 id（agent-panel 生成的 dsh preset 与之同名），用户额外行不得覆盖。
_PRESET_OWN_ROW_IDS = frozenset(
    {
        "claudian-compatibility",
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
        "tool-web",
        "compaction",
        "compaction-basic",
        "command-compact",
        "compaction-tool-result-pruner",
    }
)
_PRESET_ROW_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/@-]{0,127}$")
_PRESET_ROW_LIMIT = 64
_PRESET_VALUE_DEPTH = 16
_PRESET_YAML_KEY_LIMIT = 128
_PRESET_YAML_FLOW_DEPTH = 64
_PRESET_YAML_SAFE_INT_MAX = 9007199254740991
_PRESET_YAML_INT_RE = re.compile(r"^[-+]?[0-9]+$")
_PRESET_YAML_FLOAT_RE = re.compile(r"^[-+]?(?:[0-9]+\.[0-9]*|\.[0-9]+|[0-9]+)(?:[eE][-+]?[0-9]+)?$")
_PRESET_YAML_ESCAPES = {
    '"': '"',
    "\\": "\\",
    "/": "/",
    "n": "\n",
    "t": "\t",
    "r": "\r",
    "b": "\b",
    "f": "\f",
    "0": "\0",
}


def _preset_trim(value: str) -> str:
    return value.strip(" \t")


def _preset_quote(value: str) -> str:
    """与前端 ``presetQuote``（JSON.stringify）逐字节一致的字符串引用投影。

    - 控制字符用短转义（\\b \\t \\n \\f \\r）或 ``\\u00xx``（小写）；
    - 孤立代理项转义为 ``\\uXXXX``（小写），有效代理对合并为码点原样输出；
    - 其它非 ASCII 字符原样输出。
    """
    text = str(value)
    out: list[str] = ['"']
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        code = ord(char)
        if char == '"':
            out.append('\\"')
        elif char == "\\":
            out.append("\\\\")
        elif char == "\b":
            out.append("\\b")
        elif char == "\f":
            out.append("\\f")
        elif char == "\n":
            out.append("\\n")
        elif char == "\r":
            out.append("\\r")
        elif char == "\t":
            out.append("\\t")
        elif code < 0x20:
            out.append(f"\\u{code:04x}")
        elif 0xD800 <= code <= 0xDBFF and index + 1 < length and 0xDC00 <= ord(text[index + 1]) <= 0xDFFF:
            out.append(chr(0x10000 + ((code - 0xD800) << 10) + (ord(text[index + 1]) - 0xDC00)))
            index += 2
            continue
        elif 0xD800 <= code <= 0xDFFF:
            out.append(f"\\u{code:04x}")
        else:
            out.append(char)
        index += 1
    out.append('"')
    return "".join(out)


def _preset_strip_comment(line: str) -> str:
    out: list[str] = []
    quote: Optional[str] = None
    index = 0
    while index < len(line):
        char = line[index]
        if quote:
            out.append(char)
            if quote == '"' and char == "\\" and index + 1 < len(line):
                out.append(line[index + 1])
                index += 2
                continue
            if char == quote:
                quote = None
            index += 1
            continue
        if char in ('"', "'"):
            quote = char
            out.append(char)
            index += 1
            continue
        if char == "#" and (index == 0 or line[index - 1] in " \t"):
            break
        out.append(char)
        index += 1
    return "".join(out).rstrip(" \t")


def _preset_is_seq_item(text: str) -> bool:
    return text == "-" or text.startswith("- ")


def _preset_find_entry_colon(content: str) -> int:
    depth = 0
    quote: Optional[str] = None
    index = 0
    while index < len(content):
        char = content[index]
        if quote:
            if quote == '"' and char == "\\":
                index += 2
                continue
            if char == quote:
                quote = None
            index += 1
            continue
        if char in ('"', "'"):
            quote = char
        elif char in "{[":
            depth += 1
        elif char in "}]":
            depth -= 1
        elif char == ":" and depth == 0:
            if index + 1 == len(content) or content[index + 1] in " \t":
                return index
        index += 1
    return -1


def _preset_parse_u_escape(text: str, index: int, line_no: int) -> tuple[str, int]:
    digits = text[index + 2 : index + 6]
    if len(digits) != 4 or any(ch not in "0123456789abcdefABCDEF" for ch in digits):
        raise ValueError(f"第 {line_no} 行 \\u 转义非法")
    code = int(digits, 16)
    index += 6
    if 0xD800 <= code <= 0xDBFF and text[index : index + 2] == "\\u":
        low_digits = text[index + 2 : index + 6]
        if len(low_digits) == 4 and all(ch in "0123456789abcdefABCDEF" for ch in low_digits):
            low = int(low_digits, 16)
            if 0xDC00 <= low <= 0xDFFF:
                return chr(0x10000 + ((code - 0xD800) << 10) + (low - 0xDC00)), index + 6
    return chr(code), index


def _preset_parse_quoted(text: str, start: int, line_no: int) -> tuple[str, int]:
    quote = text[start]
    index = start + 1
    if quote == "'":
        out: list[str] = []
        while index < len(text):
            char = text[index]
            if char == "'":
                if index + 1 < len(text) and text[index + 1] == "'":
                    out.append("'")
                    index += 2
                    continue
                return "".join(out), index + 1
            out.append(char)
            index += 1
        raise ValueError(f"第 {line_no} 行引号未闭合")
    out = []
    while index < len(text):
        char = text[index]
        if char == '"':
            return "".join(out), index + 1
        if char == "\\":
            if index + 1 >= len(text):
                raise ValueError(f"第 {line_no} 行双引号转义不完整")
            esc = text[index + 1]
            if esc == "u":
                decoded, index = _preset_parse_u_escape(text, index, line_no)
                out.append(decoded)
                continue
            out.append(_PRESET_YAML_ESCAPES.get(esc, esc))
            index += 2
            continue
        out.append(char)
        index += 1
    raise ValueError(f"第 {line_no} 行引号未闭合")


def _preset_parse_plain_scalar(token: str, line_no: int) -> Any:
    value = _preset_trim(token)
    lowered = value.lower()
    if lowered in ("", "null", "~"):
        return None
    if lowered == "true":
        return True
    if lowered == "false":
        return False
    if _PRESET_YAML_INT_RE.fullmatch(value):
        try:
            number = int(value)
        except ValueError:
            raise ValueError(f"第 {line_no} 行数字非法：{value}") from None
        if abs(number) > _PRESET_YAML_SAFE_INT_MAX:
            raise ValueError(f"第 {line_no} 行数字超出安全整数范围：{value}")
        return 0 if number == 0 else number
    if _PRESET_YAML_FLOAT_RE.fullmatch(value):
        number = float(value)
        if not math.isfinite(number):
            raise ValueError(f"第 {line_no} 行数字不是有限值：{value}")
        return number
    return value


def _preset_parse_key(raw: str, line_no: int) -> str:
    token = _preset_trim(raw)
    if token == "":
        raise ValueError(f"第 {line_no} 行 key 必须是非空字符串")
    if token[0] in ('"', "'"):
        value, index = _preset_parse_quoted(token, 0, line_no)
        if _preset_trim(token[index:]) != "":
            raise ValueError(f"第 {line_no} 行引号后有多余内容：{_preset_trim(token[index:])}")
        if value == "":
            raise ValueError(f"第 {line_no} 行 key 必须是非空字符串")
        return value
    if token[0] in ("!", "&", "*", "|", ">"):
        raise ValueError(f"第 {line_no} 行不支持 key 写法：{token}")
    lowered = token.lower()
    if (
        lowered in ("null", "~", "true", "false")
        or _PRESET_YAML_INT_RE.fullmatch(token)
        or _PRESET_YAML_FLOAT_RE.fullmatch(token)
    ):
        raise ValueError(f"第 {line_no} 行 key 必须是非空字符串：{token}")
    return token


def _preset_starts_js_tag(text: str) -> bool:
    return text.startswith("!!js") and (len(text) == 4 or text[4] in " \t")


def _preset_parse_js_tag(rest: str, line_no: int) -> dict[str, str]:
    body = _preset_trim(rest)
    if body == "":
        raise ValueError(f"第 {line_no} 行 !!js 缺少表达式")
    if body.startswith("|") or body.startswith(">"):
        raise ValueError(f"第 {line_no} 行不支持多行标量")
    if body.startswith("&") or body.startswith("*") or body.startswith("!"):
        raise ValueError(f"第 {line_no} 行不支持锚点/标签")
    if body.startswith('"') or body.startswith("'"):
        expr, index = _preset_parse_quoted(body, 0, line_no)
        if _preset_trim(body[index:]) != "":
            raise ValueError(f"第 {line_no} 行引号标量后有多余内容：{_preset_trim(body[index:])}")
    elif body.startswith("[") or body.startswith("{"):
        raise ValueError(f"第 {line_no} 行 !!js 只支持字符串标量")
    else:
        expr = body
    if _preset_trim(expr) == "":
        raise ValueError(f"第 {line_no} 行 !!js 表达式不能为空")
    return {"__jsExpr": expr}


def _preset_flow_skip(text: str, index: int) -> int:
    while index < len(text) and text[index] in " \t\n":
        index += 1
    return index


def _preset_flow_js_tag(text: str, index: int, line_no: int) -> tuple[str, int]:
    index = _preset_flow_skip(text, index)
    if index >= len(text) or text[index] in ",]}":
        raise ValueError(f"第 {line_no} 行 !!js 缺少表达式")
    if text[index] in ('"', "'"):
        expr, index = _preset_parse_quoted(text, index, line_no)
    else:
        start = index
        while index < len(text) and text[index] not in ",]}":
            index += 1
        expr = _preset_trim(text[start:index])
        if expr.startswith("|") or expr.startswith(">"):
            raise ValueError(f"第 {line_no} 行不支持多行标量")
        if expr.startswith("&") or expr.startswith("*"):
            raise ValueError(f"第 {line_no} 行不支持锚点/别名")
        if expr.startswith("!"):
            raise ValueError(f"第 {line_no} 行不支持标签：{expr[:8]}")
        if expr.startswith("[") or expr.startswith("{"):
            raise ValueError(f"第 {line_no} 行 !!js 只支持字符串标量")
    if _preset_trim(expr) == "":
        raise ValueError(f"第 {line_no} 行 !!js 表达式不能为空")
    return expr, index


def _preset_flow_value(text: str, index: int, line_no: int, depth: int) -> tuple[Any, int]:
    if depth > _PRESET_YAML_FLOW_DEPTH:
        raise ValueError(f"嵌套层级超过上限（{_PRESET_YAML_FLOW_DEPTH}）")
    index = _preset_flow_skip(text, index)
    if index >= len(text):
        raise ValueError(f"第 {line_no} 行流集合缺值")
    char = text[index]
    if char == "[":
        return _preset_flow_seq(text, index + 1, line_no, depth + 1)
    if char == "{":
        return _preset_flow_map(text, index + 1, line_no, depth + 1)
    if char in ",]}":
        raise ValueError(f"第 {line_no} 行流集合缺值")
    if char in ('"', "'"):
        parsed, index = _preset_parse_quoted(text, index, line_no)
        return parsed, index
    if text.startswith("!!js", index):
        end = index + 4
        if end == len(text) or text[end] in " \t\n":
            expr, index = _preset_flow_js_tag(text, end, line_no)
            return {"__jsExpr": expr}, index
    start = index
    while index < len(text) and text[index] not in ",]}":
        index += 1
    token = _preset_trim(text[start:index])
    if token == "":
        raise ValueError(f"第 {line_no} 行流集合缺值")
    if token.startswith("|") or token.startswith(">"):
        raise ValueError(f"第 {line_no} 行不支持多行标量")
    if token.startswith("&") or token.startswith("*"):
        raise ValueError(f"第 {line_no} 行不支持锚点/别名")
    if token.startswith("!"):
        raise ValueError(f"第 {line_no} 行不支持标签：{token[:8]}")
    if token.startswith("[") or token.startswith("{"):
        raise ValueError(f"第 {line_no} 行流集合缺值")
    return _preset_parse_plain_scalar(token, line_no), index


def _preset_flow_seq(text: str, index: int, line_no: int, depth: int) -> tuple[list[Any], int]:
    items: list[Any] = []
    index = _preset_flow_skip(text, index)
    if index < len(text) and text[index] == "]":
        return items, index + 1
    while True:
        value, index = _preset_flow_value(text, index, line_no, depth)
        items.append(value)
        index = _preset_flow_skip(text, index)
        if index >= len(text):
            raise ValueError(f"第 {line_no} 行流集合未闭合")
        if text[index] == ",":
            index = _preset_flow_skip(text, index + 1)
            if index < len(text) and text[index] == "]":
                return items, index + 1
            continue
        if text[index] == "]":
            return items, index + 1
        raise ValueError(f"第 {line_no} 行流集合条目后有非法字符：{text[index]}")


def _preset_flow_key(text: str, index: int, line_no: int) -> tuple[str, int]:
    if index >= len(text):
        raise ValueError(f"第 {line_no} 行流映射缺 key")
    if text[index] in ('"', "'"):
        value, index = _preset_parse_quoted(text, index, line_no)
        if value == "":
            raise ValueError(f"第 {line_no} 行流映射缺 key")
        return value, index
    start = index
    while index < len(text) and text[index] not in ":,}]":
        index += 1
    token = _preset_trim(text[start:index])
    if token == "":
        raise ValueError(f"第 {line_no} 行流映射缺 key")
    return _preset_parse_key(token, line_no), index


def _preset_flow_map(text: str, index: int, line_no: int, depth: int) -> tuple[dict[str, Any], int]:
    result: dict[str, Any] = {}
    index = _preset_flow_skip(text, index)
    if index < len(text) and text[index] == "}":
        return result, index + 1
    while True:
        index = _preset_flow_skip(text, index)
        key, index = _preset_flow_key(text, index, line_no)
        index = _preset_flow_skip(text, index)
        if index >= len(text) or text[index] != ":":
            raise ValueError(f"第 {line_no} 行流映射条目不是 key: value 形式")
        index = _preset_flow_skip(text, index + 1)
        if index >= len(text) or text[index] in ",}":
            raise ValueError(f"第 {line_no} 行流映射缺值")
        value, index = _preset_flow_value(text, index, line_no, depth)
        result[key] = value
        index = _preset_flow_skip(text, index)
        if index >= len(text):
            raise ValueError(f"第 {line_no} 行流集合未闭合")
        if text[index] == ",":
            index = _preset_flow_skip(text, index + 1)
            if index < len(text) and text[index] == "}":
                return result, index + 1
            continue
        if text[index] == "}":
            return result, index + 1
        raise ValueError(f"第 {line_no} 行流映射条目后有非法字符：{text[index]}")


def _preset_flow_document(text: str, line_no: int, depth: int = 0) -> Any:
    value, index = _preset_flow_value(text, _preset_flow_skip(text, 0), line_no, depth)
    index = _preset_flow_skip(text, index)
    if index != len(text):
        raise ValueError(f"第 {line_no} 行流集合后有多余内容：{_preset_trim(text[index:])}")
    return value


def _preset_parse_value_token(raw: str, line_no: int, depth: int) -> Any:
    value = _preset_trim(raw)
    if value == "":
        return None
    if value.startswith("|") or value.startswith(">"):
        raise ValueError(f"第 {line_no} 行不支持多行标量")
    if value.startswith("!!js"):
        if _preset_starts_js_tag(value):
            return _preset_parse_js_tag(value[4:], line_no)
        raise ValueError(f"第 {line_no} 行不支持标签：{value[:8]}")
    if value.startswith("&") or value.startswith("*"):
        raise ValueError(f"第 {line_no} 行不支持锚点/别名")
    if value.startswith("!"):
        raise ValueError(f"第 {line_no} 行不支持标签：{value[:8]}")
    if value.startswith("[") or value.startswith("{"):
        return _preset_flow_document(value, line_no, depth)
    if value.startswith('"') or value.startswith("'"):
        parsed, index = _preset_parse_quoted(value, 0, line_no)
        if _preset_trim(value[index:]) != "":
            raise ValueError(f"第 {line_no} 行引号标量后有多余内容：{_preset_trim(value[index:])}")
        return parsed
    return _preset_parse_plain_scalar(value, line_no)


def _preset_prepare_lines(text: str) -> list[tuple[int, int, str]]:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    entries: list[tuple[int, int, str]] = []
    for index, raw in enumerate(normalized.split("\n"), start=1):
        stripped = _preset_strip_comment(raw)
        content = _preset_trim(stripped)
        if not content:
            continue
        leading = stripped[: len(stripped) - len(stripped.lstrip(" \t"))]
        if "\t" in leading:
            raise ValueError(f"第 {index} 行缩进不能使用制表符")
        entries.append((index, len(leading), content))
    if entries and entries[0][1] == 0 and entries[0][2] == "---":
        entries.pop(0)
    if entries and entries[-1][1] == 0 and entries[-1][2] == "...":
        entries.pop()
    for line_no, indent, content in entries:
        if indent == 0 and content in ("---", "..."):
            raise ValueError(f"第 {line_no} 行不支持多文档分隔符")
    return entries


def _preset_parse_yaml_document(text: str) -> Any:
    source = text[1:] if text.startswith("\ufeff") else text
    lines = _preset_prepare_lines(source)
    if not lines:
        return None
    first_line_no, first_indent, first_content = lines[0]
    if first_content.startswith("[") or first_content.startswith("{"):
        joined = " ".join(item[2] for item in lines)
        return _preset_flow_document(joined, first_line_no, 0)
    if (
        len(lines) == 1
        and not _preset_is_seq_item(first_content)
        and _preset_find_entry_colon(first_content) < 0
    ):
        return _preset_parse_value_token(first_content, first_line_no, 0)
    pos = 0

    def parse_block(indent: int, depth: int) -> Any:
        nonlocal pos
        if depth > _PRESET_YAML_FLOW_DEPTH:
            raise ValueError(f"嵌套层级超过上限（{_PRESET_YAML_FLOW_DEPTH}）")
        line = lines[pos]
        if _preset_is_seq_item(line[2]):
            return parse_sequence(indent, depth)
        return parse_mapping(indent, None, depth)

    def parse_sequence(indent: int, depth: int) -> list[Any]:
        nonlocal pos
        items: list[Any] = []
        while pos < len(lines):
            line_no, line_indent, content = lines[pos]
            if line_indent != indent or not _preset_is_seq_item(content):
                break
            pos += 1
            rest = _preset_trim(content[1:])
            if rest == "":
                if pos < len(lines) and lines[pos][1] > indent:
                    items.append(parse_block(lines[pos][1], depth + 1))
                else:
                    items.append(None)
                continue
            if _preset_starts_js_tag(rest):
                items.append(_preset_parse_value_token(rest, line_no, depth + 1))
                continue
            if _preset_find_entry_colon(rest) >= 0:
                items.append(parse_mapping(indent + 2, (line_no, rest), depth + 1))
            else:
                items.append(_preset_parse_value_token(rest, line_no, depth + 1))
        return items

    def parse_mapping(
        indent: int, pending: Optional[tuple[int, str]], depth: int
    ) -> dict[str, Any]:
        nonlocal pos
        result: dict[str, Any] = {}
        while True:
            if pending is not None:
                line_no, content = pending
                pending = None
            else:
                if pos >= len(lines):
                    break
                line_no, line_indent, content = lines[pos]
                if line_indent < indent:
                    break
                if line_indent > indent:
                    raise ValueError(f"第 {line_no} 行缩进或结构不合法")
                if _preset_is_seq_item(content):
                    raise ValueError(f"第 {line_no} 行不能混用序列与映射")
                pos += 1
            colon = _preset_find_entry_colon(content)
            if colon < 0:
                raise ValueError(f"第 {line_no} 行不是 key: value 形式：{content}")
            key_raw = _preset_trim(content[:colon])
            if not key_raw:
                raise ValueError(f"第 {line_no} 行缺 key")
            key = _preset_parse_key(key_raw, line_no)
            raw_value = _preset_trim(content[colon + 1 :])
            if raw_value == "":
                if pos < len(lines) and lines[pos][1] > indent:
                    value = parse_block(lines[pos][1], depth + 1)
                else:
                    value = None
            else:
                value = _preset_parse_value_token(raw_value, line_no, depth + 1)
            result[key] = value
        return result

    value = parse_block(first_indent, 0)
    if pos != len(lines):
        raise ValueError(f"第 {lines[pos][0]} 行缩进或结构不合法")
    return value


def _validate_preset_plugin_value(value: Any, path: str, depth: int = 0) -> Any:
    """只接受 YAML/JSON 纯数据类型（对齐 Claudian assertEntryValue：无二进制/时间戳/自定义标签）。"""
    if depth > _PRESET_VALUE_DEPTH:
        raise ValueError(f"{path} 嵌套层级超过上限（{_PRESET_VALUE_DEPTH}）")
    if value is None or isinstance(value, (str, bool)):
        return value
    if isinstance(value, int):
        if abs(value) > _PRESET_YAML_SAFE_INT_MAX:
            raise ValueError(f"{path} 数字超出安全整数范围：{value}")
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{path} 不允许 NaN / Infinity")
        if value == 0:
            return 0
        if value.is_integer() and abs(value) <= _PRESET_YAML_SAFE_INT_MAX:
            return int(value)
        return value
    if isinstance(value, list):
        return [_validate_preset_plugin_value(item, f"{path}[{i}]", depth + 1) for i, item in enumerate(value)]
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str) or not key:
                raise ValueError(f"{path} 的键必须是非空字符串")
            if len(key) > _PRESET_YAML_KEY_LIMIT or any(ord(ch) < 32 or ord(ch) == 127 for ch in key):
                raise ValueError(f"{path} 含非法键：{_preset_quote(key)}")
            out[key] = _validate_preset_plugin_value(item, f"{path}.{key}", depth + 1)
        return out
    raise ValueError(f"{path} 含不支持的 YAML 值类型")


def _preset_is_js_expr(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and set(value) == {"__jsExpr"}
        and isinstance(value["__jsExpr"], str)
    )


def parse_preset_plugins_yaml(value: Any) -> list[dict[str, Any]]:
    """严格解析 dsh presetPlugins（Claudian 语义：YAML 插件行列表，每行需 id 与 name）。

    与前端 ``web/shared.mjs`` 的 ``parsePresetPluginsYaml`` 为同一规范子集（逐条镜像）：
    - 空白 / ``#`` 注释 / 单个文档头 ``---`` 与尾 ``...`` / BOM 容忍；空文档、``null``/``~`` 归一化为 ``[]``；
    - 块列表对象行 ``- id: foo\\n  name: bar``（可带 ``config`` / ``disabled`` 等普通字段）、
      单行或跨行顶层 flow 数组 ``[...]`` / JSON 数组、旧版简写 ``- 插件id``
      （归一化为 ``{"id": 插件id, "name": 插件id}``）；
    - 映射键必须是非空字符串（null/布尔/数字样式的裸键需加引号）；字符串可用单/双引号转义；
    - ``!!js <表达式>`` 标量归一化为 ``{"__jsExpr": "<表达式>"}``（不执行，原样进入 dsh patch）；
    - 不支持制表符缩进、多行标量 ``|``/``>``、锚点/别名及其它 ``!`` 标签、多文档；
    - 数值仅接受安全整数（±2^53-1，与 JSON/JS 一致）和有限浮点；键长 ≤128 且无控制字符，
      嵌套深度 ≤16；最多 64 行、文本 ≤4096 字符。
    非列表、缺 id/name、重复 id、覆写内置行或内置包一律报错。
    """
    text = "" if value is None else str(value)
    if len(text) > 4096:
        raise ValueError("presetPlugins 文本超过 4096 字符上限")
    try:
        parsed = _preset_parse_yaml_document(text)
    except ValueError as exc:
        raise ValueError(f"YAML 解析失败：{exc}") from None
    if parsed is None:
        return []
    if not isinstance(parsed, list):
        raise ValueError("presetPlugins 必须是 YAML 插件行列表")
    if len(parsed) > _PRESET_ROW_LIMIT:
        raise ValueError(f"presetPlugins 最多 {_PRESET_ROW_LIMIT} 行")
    rows = [_validate_preset_plugin_value(item, f"第 {index} 个插件行") for index, item in enumerate(parsed, start=1)]
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, item in enumerate(rows, start=1):
        label = f"第 {index} 个插件行"
        if isinstance(item, str):
            plugin_id = _preset_trim(item)
            if not plugin_id:
                raise ValueError(f"{label} 插件 id 为空")
            if not _PRESET_RE.fullmatch(plugin_id):
                raise ValueError(f"{label} 不是合法的 preset 插件 id：{_preset_quote(plugin_id)}")
            if plugin_id in _RESERVED_PRESET_PLUGINS:
                raise ValueError(f"{label} 不允许使用内置包：{plugin_id}")
            if plugin_id in _PRESET_OWN_ROW_IDS:
                raise ValueError(f"{label} id 与内置 preset 插件行冲突：{plugin_id}")
            if plugin_id in seen:
                raise ValueError(f"{label} id 重复：{plugin_id}")
            seen.add(plugin_id)
            out.append({"id": plugin_id, "name": plugin_id})
            continue
        if not isinstance(item, dict):
            raise ValueError(f"{label} 必须是对象（含 id 与 name）")
        raw_id = item.get("id")
        raw_name = item.get("name")
        if not isinstance(raw_id, str) or not _preset_trim(raw_id):
            raise ValueError(f"{label} 需要非空字符串 id")
        if raw_id != _preset_trim(raw_id) or not _PRESET_ROW_ID_RE.fullmatch(raw_id):
            raise ValueError(f"{label} 的 id 非法：{_preset_quote(raw_id)}")
        if not isinstance(raw_name, str) or not _preset_trim(raw_name):
            raise ValueError(f"{label} 需要非空字符串 name（插件模块名）")
        if raw_name != _preset_trim(raw_name) or len(raw_name) > 512 or re.search(r"[\x00-\x1f\x7f]", raw_name):
            raise ValueError(f"{label} 的 name 非法：{_preset_quote(raw_name)}")
        if raw_id in _PRESET_OWN_ROW_IDS:
            raise ValueError(f"{label} id 与内置 preset 插件行冲突：{raw_id}")
        if raw_name in _RESERVED_PRESET_PLUGINS:
            raise ValueError(f"{label} 不允许使用内置包：{raw_name}")
        if raw_id in seen:
            raise ValueError(f"{label} id 重复：{raw_id}")
        if "disabled" in item and not isinstance(item["disabled"], bool):
            if not _preset_is_js_expr(item["disabled"]):
                raise ValueError(f"{label} 的 disabled 必须是布尔值或 !!js 表达式")
        seen.add(raw_id)
        out.append(item)
    return out


def _validate_preset_plugins_yaml(value: Any, path: str) -> str:
    text = _need_multiline(value, path, limit=4096)
    try:
        parse_preset_plugins_yaml(text)
    except ValueError as exc:
        raise ConfigError("E_SCHEMA_INVALID", f"{path} 非法：{exc}") from None
    return text


def _validate_env(value: Any, provider: str, path: str) -> dict[str, str]:
    env = _need_dict(value, path)
    if len(env) > 64:
        raise ConfigError("E_SCHEMA_INVALID", f"{path} 变量数超过上限（64）")
    prefixes = ENV_PREFIXES[provider]
    out: dict[str, str] = {}
    for key, item in env.items():
        if not isinstance(key, str) or not _ENV_KEY_RE.match(key):
            raise ConfigError(
                "E_SCHEMA_INVALID",
                f"{path} 环境变量名非法：{key!r}（只允许大写字母/数字/下划线）",
            )
        if not key.startswith(prefixes):
            raise ConfigError(
                "E_SCHEMA_INVALID",
                f"{path}.{key} 前缀不允许（{provider} 只收 {' / '.join(prefixes)}）",
            )
        if _is_sensitive_env_key(key):
            raise ConfigError(
                "E_SCHEMA_INVALID",
                f"{path}.{key} 是敏感环境变量名（不允许含 {' / '.join(SENSITIVE_ENV_HINTS)}），"
                "插件不再接收/保存凭据类变量",
                hint="API key / token / base URL 等凭据请在外部凭据工具或原生 CLI 配置",
            )
        out[key] = _need_text(item, f"{path}.{key}", limit=8192)
    return out


def _iter_env_text(text: Any, *, scope: Optional[str]) -> list[tuple[str, str]]:
    """解析 KEY=VALUE 多行文本：返回 [(key, value)]，非法行抛 ConfigError。"""
    normalized = _need_multiline(text, "envText", limit=ENV_TEXT_LIMIT)
    rows: list[tuple[str, str]] = []
    for index, raw_line in enumerate(normalized.split("\n"), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        eq = line.find("=")
        if eq <= 0:
            raise ConfigError("E_SCHEMA_INVALID", f"第 {index} 行格式应为 KEY=VALUE")
        key = line[:eq].strip()
        value = line[eq + 1 :]
        if not _ENV_KEY_RE.match(key):
            raise ConfigError(
                "E_SCHEMA_INVALID",
                f"第 {index} 行环境变量名非法：{key!r}（只允许大写字母/数字/下划线）",
            )
        if scope and scope in ENV_PREFIXES and not key.startswith(ENV_PREFIXES[scope]):
            raise ConfigError(
                "E_SCHEMA_INVALID",
                f"{key} 前缀不允许（{scope} 只收 {' / '.join(ENV_PREFIXES[scope])}）",
            )
        if _is_sensitive_env_key(key):
            raise ConfigError(
                "E_SCHEMA_INVALID",
                f"{key} 是敏感环境变量名（不允许含 {' / '.join(SENSITIVE_ENV_HINTS)}），"
                "插件不再接收/保存凭据类变量",
                hint="API key / token / base URL 等凭据请在外部凭据工具或原生 CLI 配置",
            )
        rows.append((key, value))
    return rows


def parse_env_vars_text(text: Any, *, scope: Optional[str] = None) -> dict[str, str]:
    """严格解析 KEY=VALUE 文本（供共享 env / env 片段 / 工具复用）。"""
    return {key: value for key, value in _iter_env_text(text, scope=scope)}


def _validate_env_text(value: Any, *, scope: Optional[str], path: str) -> str:
    try:
        _iter_env_text(value, scope=scope)
    except ConfigError as exc:
        raise ConfigError(exc.code, f"{path}：{exc.message}", hint=exc.hint) from None
    return _normalize_newlines(str(value))


def _validate_env_snippets(value: Any, path: str) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise ConfigError("E_SCHEMA_INVALID", f"{path} 必须是数组")
    if len(value) > SNIPPET_LIMIT:
        raise ConfigError("E_SCHEMA_INVALID", f"{path} 条目数超过上限（{SNIPPET_LIMIT}）")
    out: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for index, item in enumerate(value):
        item_path = f"{path}[{index}]"
        obj = _need_dict(item, item_path)
        _check_keys(obj, {"id", "name", "description", "envVars", "scope"}, item_path)
        snippet_id = obj.get("id")
        if snippet_id is None or (isinstance(snippet_id, str) and not snippet_id.strip()):
            snippet_id = "snippet-" + uuid.uuid4().hex[:12]
        elif not isinstance(snippet_id, str) or not _SNIPPET_ID_RE.match(snippet_id):
            raise ConfigError("E_SCHEMA_INVALID", f"{item_path}.id 非法（字母/数字/._-，≤64）")
        if snippet_id in seen_ids:
            raise ConfigError("E_SCHEMA_INVALID", f"{item_path}.id 重复：{snippet_id}")
        seen_ids.add(snippet_id)
        name = _need_text(obj.get("name"), f"{item_path}.name", limit=128, allow_empty=False).strip()
        description = _need_text(obj.get("description", ""), f"{item_path}.description", limit=512).strip()
        scope = obj.get("scope", "shared")
        if scope not in ENV_SNIPPET_SCOPES:
            raise ConfigError(
                "E_SCHEMA_INVALID",
                f"{item_path}.scope 只允许 {' / '.join(ENV_SNIPPET_SCOPES)}",
            )
        env_vars = _validate_env_text(
            obj.get("envVars", ""),
            scope=None if scope == "shared" else scope,
            path=f"{item_path}.envVars",
        )
        out.append(
            {
                "id": snippet_id,
                "name": name,
                "description": description,
                "envVars": env_vars,
                "scope": scope,
            }
        )
    return out


def _validate_provider_patch(provider: str, patch: Any) -> dict[str, Any]:
    path = f"settings.providers.{provider}"
    obj = _need_dict(patch, path)
    allowed = set(default_provider_settings(provider).keys())
    _check_keys(obj, allowed, path)
    out: dict[str, Any] = {}
    for key, value in obj.items():
        if key == "enabled":
            out[key] = _need_bool(value, f"{path}.enabled")
        elif key == "installationMethod":
            if value not in INSTALLATION_METHODS:
                raise ConfigError(
                    "E_SCHEMA_INVALID",
                    f"{path}.installationMethod 只支持 {' / '.join(INSTALLATION_METHODS)}（暂不支持 WSL）",
                    hint="当前仅支持 Native Windows，WSL 探测/启动/安装暂未实现",
                )
            out[key] = value
        elif key == "cliPath":
            out[key] = _validate_cli_path(value, f"{path}.cliPath")
        elif key in ("models", "discoveredModels"):
            out[key] = _validate_models(value, f"{path}.{key}")
        elif key == "visibleModels":
            out[key] = _validate_visible_models(value, f"{path}.visibleModels")
        elif key in ("modelAliases", "effortByModel", "preferredReasoningByModel"):
            cleaned_map = _need_str_map(value, f"{path}.{key}", limit=200, value_limit=128)
            if provider == "hermes" and key == "effortByModel" and cleaned_map:
                raise ConfigError(
                    "E_SCHEMA_INVALID",
                    f"{path}.effortByModel 不支持：Hermes ACP 无推理强度选项",
                )
            out[key] = cleaned_map
        elif key == "defaultModel":
            out[key] = _need_text(value, f"{path}.defaultModel", limit=256).strip()
        elif key == "permissionMode":
            if value not in PERMISSION_MODES[provider]:
                raise ConfigError(
                    "E_SCHEMA_INVALID",
                    f"{path}.permissionMode 非法：{value!r}",
                    hint=f"允许值：{', '.join(PERMISSION_MODES[provider])}",
                )
            out[key] = value
        elif key == "env":
            out[key] = _validate_env(value, provider, f"{path}.env")
        elif key in ("promptSuggestions", "loadUserSettings", "enableChrome", "enableUltraEffort"):
            out[key] = _need_bool(value, f"{path}.{key}")
        elif key == "outputStyle":
            out[key] = _validate_output_style(value, f"{path}.outputStyle")
        elif key == "discoveredOutputStyles":
            out[key] = _validate_discovered_output_styles(value, f"{path}.discoveredOutputStyles")
        elif key == "safeMode":
            if value not in CODEX_SAFE_MODES:
                raise ConfigError(
                    "E_SCHEMA_INVALID",
                    f"{path}.safeMode 只允许 {' / '.join(CODEX_SAFE_MODES)}（按 Claudian 枚举）",
                )
            out[key] = value
        elif key == "responseStyle":
            if value not in CODEX_RESPONSE_STYLES:
                raise ConfigError(
                    "E_SCHEMA_INVALID",
                    f"{path}.responseStyle 只允许 {' / '.join(CODEX_RESPONSE_STYLES)}",
                )
            out[key] = value
        elif key == "responseVerbosity":
            if value not in CODEX_RESPONSE_VERBOSITIES:
                raise ConfigError(
                    "E_SCHEMA_INVALID",
                    f"{path}.responseVerbosity 只允许 {' / '.join(CODEX_RESPONSE_VERBOSITIES)}",
                )
            out[key] = value
        elif key == "reasoningSummary":
            if value not in CODEX_REASONING_SUMMARIES:
                raise ConfigError(
                    "E_SCHEMA_INVALID",
                    f"{path}.reasoningSummary 只允许 {' / '.join(CODEX_REASONING_SUMMARIES)}",
                )
            out[key] = value
        elif key == "codeMode":
            out[key] = _need_bool(value, f"{path}.codeMode")
        elif key == "presetPlugins":
            out[key] = _validate_preset_plugins_yaml(value, f"{path}.presetPlugins")
    return out


def _validate_proxy_url(value: Any, path: str) -> str:
    text = _need_text(value, path, limit=2048)
    if not text:
        return ""
    if any(char in text for char in ('"', "'", "<", ">", "`", "\\")):
        raise ConfigError("E_SCHEMA_INVALID", f"{path} 含非法字符")
    from urllib.parse import urlsplit

    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError:
        raise ConfigError("E_SCHEMA_INVALID", f"{path} 不是合法 URL") from None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ConfigError("E_SCHEMA_INVALID", f"{path} 只支持 http:// 或 https:// 代理地址")
    if port is not None and not (1 <= port <= 65535):
        raise ConfigError("E_SCHEMA_INVALID", f"{path} 端口非法")
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        raise ConfigError("E_SCHEMA_INVALID", f"{path} 不能包含路径、查询串或锚点")
    return text


def _validate_install_patch(patch: Any) -> dict[str, Any]:
    path = "settings.install"
    obj = _need_dict(patch, path)
    _check_keys(
        obj,
        {"sourceMode", "sourceOrder", "sourceId", "proxyUrl", "allowAdmin"},
        path,
    )
    out: dict[str, Any] = {}
    for key, value in obj.items():
        if key == "sourceMode":
            if value not in SOURCE_MODES:
                raise ConfigError(
                    "E_SCHEMA_INVALID",
                    f"{path}.sourceMode 只允许 {' / '.join(SOURCE_MODES)}",
                )
            out[key] = value
        elif key == "sourceOrder":
            order = _need_dict(value, f"{path}.sourceOrder")
            _check_keys(order, {"node", "npm"}, f"{path}.sourceOrder")
            cleaned_order: dict[str, list[str]] = {}
            for target, valid_ids in (("node", NODE_SOURCE_IDS), ("npm", NPM_SOURCE_IDS)):
                if target in order:
                    items = _need_str_list(order[target], f"{path}.sourceOrder.{target}", limit=16)
                    seen: list[str] = []
                    for item in items:
                        if item not in valid_ids:
                            raise ConfigError(
                                "E_SCHEMA_INVALID",
                                f"{path}.sourceOrder.{target} 含未知来源：{item!r}",
                            )
                        if item not in seen:
                            seen.append(item)
                    cleaned_order[target] = seen
            out[key] = cleaned_order
        elif key == "sourceId":
            ids = _need_dict(value, f"{path}.sourceId")
            _check_keys(ids, {"node", "npm"}, f"{path}.sourceId")
            cleaned_ids: dict[str, str] = {}
            for target, valid_ids in (("node", NODE_SOURCE_IDS), ("npm", NPM_SOURCE_IDS)):
                if target in ids:
                    item = _need_text(ids[target], f"{path}.sourceId.{target}", limit=64)
                    if item and item not in valid_ids:
                        raise ConfigError(
                            "E_SCHEMA_INVALID",
                            f"{path}.sourceId.{target} 含未知来源：{item!r}",
                        )
                    cleaned_ids[target] = item
            out[key] = cleaned_ids
        elif key == "proxyUrl":
            out[key] = _validate_proxy_url(value, f"{path}.proxyUrl")
        elif key == "allowAdmin":
            out[key] = _need_bool(value, f"{path}.allowAdmin")
    return out


def _validate_ui_patch(patch: Any) -> dict[str, Any]:
    path = "settings.ui"
    obj = _need_dict(patch, path)
    _check_keys(obj, {"defaultProvider", "tabOrder"}, path)
    out: dict[str, Any] = {}
    if "defaultProvider" in obj:
        value = obj["defaultProvider"]
        if value not in PROVIDERS:
            raise ConfigError(
                "E_SCHEMA_INVALID",
                f"{path}.defaultProvider 只允许 {' / '.join(PROVIDERS)}",
            )
        out["defaultProvider"] = value
    if "tabOrder" in obj:
        items = _need_str_list(obj["tabOrder"], f"{path}.tabOrder", limit=len(PROVIDERS))
        if len(set(items)) != len(items) or any(item not in PROVIDERS for item in items):
            raise ConfigError("E_SCHEMA_INVALID", f"{path}.tabOrder 必须是去重的 provider 列表")
        out["tabOrder"] = items
    return out


def _validate_session_patch(value: Any) -> dict[str, Any]:
    """校验 settings.session 补丁（目前只有 maxBackgroundSessions）。"""
    obj = _need_dict(value, "settings.session")
    _check_keys(obj, {"maxBackgroundSessions"}, "settings.session")
    out: dict[str, Any] = {}
    if "maxBackgroundSessions" in obj:
        raw = obj["maxBackgroundSessions"]
        if isinstance(raw, bool) or not isinstance(raw, int):
            raise ConfigError(
                "E_SCHEMA_INVALID",
                f"settings.session.maxBackgroundSessions 必须是 0..{MAX_BACKGROUND_SESSIONS_LIMIT} 的整数（收到 {_type_name(raw)}）",
            )
        if raw < 0 or raw > MAX_BACKGROUND_SESSIONS_LIMIT:
            raise ConfigError(
                "E_SCHEMA_INVALID",
                f"settings.session.maxBackgroundSessions 超出范围（0..{MAX_BACKGROUND_SESSIONS_LIMIT}，收到 {raw}）",
            )
        out["maxBackgroundSessions"] = raw
    return out


def validate_settings_patch(patch: Any) -> dict[str, Any]:
    """严格校验部分 settings（未知字段拒绝）；返回可合并的规范化补丁。"""
    obj = _need_dict(patch, "settings")
    allowed = {
        "schemaVersion",
        "providers",
        "ui",
        "install",
        "session",
        "systemPrompt",
        "sharedEnvironmentVariables",
        "envSnippets",
    }
    _check_keys(obj, allowed, "settings")
    out: dict[str, Any] = {}
    if "schemaVersion" in obj:
        if obj["schemaVersion"] != SCHEMA_VERSION:
            raise ConfigError(
                "E_SCHEMA_INVALID", f"schemaVersion 只支持 {SCHEMA_VERSION}"
            )
        out["schemaVersion"] = SCHEMA_VERSION
    if "providers" in obj:
        providers = _need_dict(obj["providers"], "settings.providers")
        _check_keys(providers, set(PROVIDERS), "settings.providers")
        out["providers"] = {
            provider: _validate_provider_patch(provider, value)
            for provider, value in providers.items()
        }
    if "ui" in obj:
        out["ui"] = _validate_ui_patch(obj["ui"])
    if "install" in obj:
        out["install"] = _validate_install_patch(obj["install"])
    if "session" in obj:
        out["session"] = _validate_session_patch(obj["session"])
    if "systemPrompt" in obj:
        out["systemPrompt"] = _need_multiline(
            obj["systemPrompt"], "settings.systemPrompt", limit=SYSTEM_PROMPT_LIMIT
        )
    if "sharedEnvironmentVariables" in obj:
        out["sharedEnvironmentVariables"] = _validate_env_text(
            obj["sharedEnvironmentVariables"],
            scope=None,
            path="settings.sharedEnvironmentVariables",
        )
    if "envSnippets" in obj:
        out["envSnippets"] = _validate_env_snippets(obj["envSnippets"], "settings.envSnippets")
    return out


def _deep_merge(base: Any, patch: Any) -> Any:
    if isinstance(base, dict) and isinstance(patch, dict):
        merged = {key: value for key, value in base.items()}
        for key, value in patch.items():
            if key in merged and isinstance(merged[key], dict) and isinstance(value, dict):
                merged[key] = _deep_merge(merged[key], value)
            else:
                merged[key] = value
        return merged
    return patch


# --------------------------------------------------------------------------- #
# 旧 settings.json 迁移（宽松读取；不因旧/坏数据阻断启动）
# --------------------------------------------------------------------------- #
def _is_legacy_permission_default(provider: str, block: Any) -> bool:
    """b-1309：旧版（settingsRevision < 3）仍为旧默认权限的 provider 判据。

    claude: permissionMode == "auto"；dsh: permissionMode == "normal"；
    codex: permissionMode ∈ {缺省, "auto-review"} 且 safeMode ∈ {缺省, "workspace-write"}。
    用户显式选过的非默认模式/安全模式不迁移。
    """
    if not isinstance(block, dict):
        return False
    if provider == "claude":
        return block.get("permissionMode") == "auto"
    if provider == "codex":
        return (
            block.get("permissionMode") in (None, "auto-review")
            and block.get("safeMode") in (None, "workspace-write")
            and ("permissionMode" in block or "safeMode" in block)
        )
    if provider == "dsh":
        return block.get("permissionMode") == "normal"
    return False


def _migrate_legacy_permission_default(
    provider: str, cleaned: dict[str, Any], raw_block: Any
) -> None:
    if _is_legacy_permission_default(provider, raw_block):
        cleaned["permissionMode"] = "yolo"


def _needs_permission_migration(raw: Any) -> bool:
    if not isinstance(raw, dict):
        return False
    if raw.get("settingsRevision") == SETTINGS_REVISION:
        return False
    providers = raw.get("providers")
    if not isinstance(providers, dict):
        return False
    return any(
        _is_legacy_permission_default(provider, providers.get(provider))
        for provider in PROVIDERS
    )


def _migrate_provider_block(provider: str, block: Any, *, legacy: bool) -> Any:
    if not isinstance(block, dict):
        return block
    cleaned = dict(block)
    cleaned.pop("authMode", None)
    # 旧 aliases → Claudian 语义名 modelAliases
    if "aliases" in cleaned:
        legacy_aliases = cleaned.pop("aliases")
        if "modelAliases" not in cleaned and isinstance(legacy_aliases, dict):
            cleaned["modelAliases"] = legacy_aliases
    env = cleaned.get("env")
    if isinstance(env, dict):
        cleaned["env"] = {
            key: value
            for key, value in env.items()
            if not (isinstance(key, str) and _is_sensitive_env_key(key))
        }
    if isinstance(cleaned.get("cliPath"), str):
        cleaned["cliPath"] = cleaned["cliPath"].strip()
    if "installationMethod" in cleaned and cleaned.get("installationMethod") not in INSTALLATION_METHODS:
        cleaned.pop("installationMethod", None)
    if provider == "claude":
        for key in ("promptSuggestions", "loadUserSettings", "enableChrome"):
            if key in cleaned and not isinstance(cleaned[key], bool):
                cleaned.pop(key, None)
        if "outputStyle" in cleaned:
            value = cleaned["outputStyle"]
            if value is None:
                pass
            elif isinstance(value, str) and value.strip():
                cleaned["outputStyle"] = value.strip()
            else:
                cleaned.pop("outputStyle", None)
        if "discoveredOutputStyles" in cleaned and not isinstance(cleaned["discoveredOutputStyles"], list):
            cleaned.pop("discoveredOutputStyles", None)
    elif provider == "codex":
        if "safeMode" in cleaned:
            value = cleaned["safeMode"]
            if value == "danger-full-access":
                # 旧 agent-panel 枚举 → 按 Claudian 安全默认迁移为 workspace-write
                cleaned["safeMode"] = "workspace-write"
            elif value not in CODEX_SAFE_MODES:
                cleaned["safeMode"] = "read-only"
        if "responseStyle" in cleaned and cleaned["responseStyle"] not in CODEX_RESPONSE_STYLES:
            cleaned["responseStyle"] = "pragmatic"
        if "responseVerbosity" in cleaned and cleaned["responseVerbosity"] not in CODEX_RESPONSE_VERBOSITIES:
            cleaned["responseVerbosity"] = "default"
        if "reasoningSummary" in cleaned and cleaned["reasoningSummary"] not in CODEX_REASONING_SUMMARIES:
            cleaned["reasoningSummary"] = "detailed"
        if "enableUltraEffort" in cleaned and not isinstance(cleaned["enableUltraEffort"], bool):
            cleaned.pop("enableUltraEffort", None)
    elif provider == "dsh":
        if "codeMode" in cleaned:
            value = cleaned["codeMode"]
            if isinstance(value, bool):
                pass
            elif isinstance(value, str):
                cleaned["codeMode"] = value == "both"
            else:
                cleaned.pop("codeMode", None)
        if "presetPlugins" in cleaned:
            value = cleaned["presetPlugins"]
            if isinstance(value, list):
                rows: list[str] = []
                for item in value:
                    if not isinstance(item, str):
                        continue
                    text = item.strip()
                    if not text or not _PRESET_RE.match(text) or text in _RESERVED_PRESET_PLUGINS:
                        continue
                    if text not in rows:
                        rows.append(text)
                cleaned["presetPlugins"] = "\n".join(f"- {row}" for row in rows)
            elif isinstance(value, str):
                pass
            else:
                cleaned.pop("presetPlugins", None)
    return cleaned


def _seed_visible_models(provider: str, cleaned: dict[str, Any]) -> None:
    if cleaned.get("visibleModels"):
        return
    ids: list[str] = []
    for key in ("models", "discoveredModels"):
        for item in cleaned.get(key) or []:
            if isinstance(item, dict):
                model_id = item.get("id")
                if isinstance(model_id, str) and model_id and model_id not in ids:
                    ids.append(model_id)
    if ids:
        cleaned["visibleModels"] = ids


def _sanitize_loaded_settings(raw: Any) -> dict[str, Any]:
    """磁盘内容宽容读取：保留通过校验的字段，其余回退默认（不因旧/坏数据阻断启动）。"""
    settings = default_settings()
    if not isinstance(raw, dict):
        return settings
    try:
        if raw.get("schemaVersion") not in (None, SCHEMA_VERSION):
            return settings
        raw_revision = raw.get("settingsRevision")
        legacy = raw_revision not in (_CLAUDIAN_REVISION, SETTINGS_REVISION)
        permission_legacy = raw_revision != SETTINGS_REVISION
        providers = raw.get("providers")
        if isinstance(providers, dict):
            for provider in PROVIDERS:
                if provider not in providers:
                    continue
                try:
                    migrated = _migrate_provider_block(provider, providers[provider], legacy=legacy)
                    cleaned = _validate_provider_patch(provider, migrated)
                except ConfigError:
                    continue
                if permission_legacy:
                    _migrate_legacy_permission_default(provider, cleaned, providers[provider])
                if legacy:
                    _seed_visible_models(provider, cleaned)
                settings["providers"][provider].update(cleaned)
        if "ui" in raw:
            try:
                settings["ui"].update(_validate_ui_patch(raw["ui"]))
            except ConfigError:
                pass
        if "install" in raw:
            try:
                settings["install"].update(_validate_install_patch(raw["install"]))
            except ConfigError:
                pass
        if "session" in raw:
            try:
                settings["session"].update(_validate_session_patch(raw["session"]))
            except ConfigError:
                pass
        if "systemPrompt" in raw:
            try:
                settings["systemPrompt"] = _need_multiline(
                    raw["systemPrompt"], "settings.systemPrompt", limit=SYSTEM_PROMPT_LIMIT
                )
            except ConfigError:
                pass
        if "sharedEnvironmentVariables" in raw:
            try:
                settings["sharedEnvironmentVariables"] = _validate_env_text(
                    raw["sharedEnvironmentVariables"],
                    scope=None,
                    path="settings.sharedEnvironmentVariables",
                )
            except ConfigError:
                pass
        if "envSnippets" in raw:
            try:
                settings["envSnippets"] = _validate_env_snippets(
                    raw["envSnippets"], "settings.envSnippets"
                )
            except ConfigError:
                pass
    except Exception:  # noqa: BLE001 - 读取永不抛出
        return default_settings()
    return settings


# --------------------------------------------------------------------------- #
# 设置读写
# --------------------------------------------------------------------------- #
def settings_path() -> Path:
    return plugin_state.plugin_state_path(PLUGIN_ID, SETTINGS_FILE)


def _load_settings_sanitized() -> dict[str, Any]:
    raw = plugin_state.read_plugin_state_json(PLUGIN_ID, SETTINGS_FILE, None)
    return _sanitize_loaded_settings(raw)


def load_settings() -> dict[str, Any]:
    raw = plugin_state.read_plugin_state_json(PLUGIN_ID, SETTINGS_FILE, None)
    settings = _sanitize_loaded_settings(raw)
    if not _needs_permission_migration(raw):
        return settings
    # b-1309 一次性迁移：持久化 settingsRevision=3 与迁移后的权限模式，避免用户之后
    # 显式选择旧默认值时被再次改写；写回失败时仍返回内存中已迁移的结果。
    try:
        with plugin_state.plugin_state_lock(PLUGIN_ID):
            latest = plugin_state.read_plugin_state_json(PLUGIN_ID, SETTINGS_FILE, None)
            migrated = _sanitize_loaded_settings(latest)
            if _needs_permission_migration(latest):
                migrated["schemaVersion"] = SCHEMA_VERSION
                migrated["settingsRevision"] = SETTINGS_REVISION
                plugin_state.write_plugin_state_json(PLUGIN_ID, SETTINGS_FILE, migrated)
            settings = migrated
    except Exception:  # noqa: BLE001 - 迁移写回失败不阻断读取
        return settings
    return settings


def update_settings(patch: Any) -> dict[str, Any]:
    cleaned = validate_settings_patch(patch)
    with plugin_state.plugin_state_lock(PLUGIN_ID):
        current = _load_settings_sanitized()
        merged = _deep_merge(current, cleaned)
        merged["schemaVersion"] = SCHEMA_VERSION
        merged["settingsRevision"] = SETTINGS_REVISION
        plugin_state.write_plugin_state_json(PLUGIN_ID, SETTINGS_FILE, merged)
    return merged


def update_discovered_models(
    provider: str,
    models: Any,
    *,
    output_styles: Any = None,
) -> dict[str, Any]:
    """模型发现结果落盘（不覆盖用户其他设置；保留淘汰的已启用模型 id 供不可用标记）。"""
    if provider not in PROVIDERS:
        raise ConfigError("E_SCHEMA_INVALID", f"未知 provider：{provider!r}")
    cleaned_models = _validate_models(list(models or []), f"providers.{provider}.discoveredModels")
    patch: dict[str, Any] = {"discoveredModels": cleaned_models}
    if provider == "claude" and output_styles is not None:
        patch["discoveredOutputStyles"] = _validate_discovered_output_styles(
            list(output_styles or []), "providers.claude.discoveredOutputStyles"
        )
    with plugin_state.plugin_state_lock(PLUGIN_ID):
        current = _load_settings_sanitized()
        merged = _deep_merge(current, {"providers": {provider: patch}})
        merged["schemaVersion"] = SCHEMA_VERSION
        merged["settingsRevision"] = SETTINGS_REVISION
        plugin_state.write_plugin_state_json(PLUGIN_ID, SETTINGS_FILE, merged)
    return merged


# --------------------------------------------------------------------------- #
# 环境变量合并 / 公开快照 / 脱敏材料（不再读写 secrets.json）
# --------------------------------------------------------------------------- #
def _iter_env_lenient(text: Any, *, provider_scope: Optional[str] = None) -> list[tuple[str, str]]:
    """宽松解析 settings 里的 KEY=VALUE 文本（非法/敏感行跳过；供运行时合并）。"""
    rows: list[tuple[str, str]] = []
    raw = str(text or "")
    for raw_line in raw.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        eq = line.find("=")
        if eq <= 0:
            continue
        key = line[:eq].strip()
        value = line[eq + 1 :]
        if not _ENV_KEY_RE.match(key) or _is_sensitive_env_key(key):
            continue
        if provider_scope and not key.startswith(ENV_PREFIXES[provider_scope]):
            continue
        rows.append((key, value))
    return rows


def effective_provider_env(provider: str, settings: dict[str, Any]) -> dict[str, str]:
    """合并共享环境 / env 片段 / provider 非敏感环境变量；敏感键一律不生效（双保险过滤）。

    覆盖顺序：shared 环境 → 片段（shared 后 provider 专属）→ provider 自身 env。
    """
    if provider not in PROVIDERS:
        raise ConfigError("E_SCHEMA_INVALID", f"未知 provider：{provider!r}")
    env: dict[str, str] = {}
    for key, value in _iter_env_lenient(settings.get("sharedEnvironmentVariables")):
        env[key] = value
    snippets = settings.get("envSnippets") if isinstance(settings.get("envSnippets"), list) else []
    for snippet in snippets:
        if not isinstance(snippet, dict):
            continue
        scope = snippet.get("scope", "shared")
        if scope == "shared":
            for key, value in _iter_env_lenient(snippet.get("envVars")):
                env[key] = value
    for snippet in snippets:
        if not isinstance(snippet, dict):
            continue
        if snippet.get("scope") == provider:
            # 片段若标了 provider scope，仍只接收该 provider 前缀的非敏感键
            for key, value in _iter_env_lenient(snippet.get("envVars"), provider_scope=provider):
                env[key] = value
    provider_cfg = (settings.get("providers") or {}).get(provider) or {}
    for key, value in (provider_cfg.get("env") or {}).items():
        if (
            isinstance(key, str)
            and isinstance(value, str)
            and key.startswith(ENV_PREFIXES[provider])
            and not _is_sensitive_env_key(key)
        ):
            env[key] = value
    return env


def public_settings(settings: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """公开设置快照。"""
    current = load_settings() if settings is None else settings
    return json.loads(json.dumps(current, ensure_ascii=False))


def state_snapshot() -> dict[str, Any]:
    """公开状态快照（settings；无 secrets 字段）。"""
    return {"settings": public_settings(load_settings())}


def _collect_sensitive_from_text(text: Any, values: list[str]) -> None:
    raw = str(text or "")
    for raw_line in raw.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        eq = line.find("=")
        if eq <= 0:
            continue
        key = line[:eq].strip()
        value = line[eq + 1 :]
        if value and _is_sensitive_env_key(key):
            values.append(value)


def redaction_material(settings: Optional[dict[str, Any]] = None) -> tuple[str, ...]:
    """当前应脱敏的额外值：旧/原始 settings 里的敏感 env / 共享 env / 片段 + 代理 URL 明文/口令。

    不读取 secrets.json；旧文件保留原地、不删不读不写。
    """
    values: list[str] = []
    cfg = settings if settings is not None else load_settings()
    providers = cfg.get("providers") if isinstance(cfg.get("providers"), dict) else {}
    for block in providers.values():
        if not isinstance(block, dict):
            continue
        env = block.get("env") if isinstance(block.get("env"), dict) else {}
        for key, value in env.items():
            if not isinstance(key, str) or not isinstance(value, str) or not value:
                continue
            if _is_sensitive_env_key(key):
                values.append(value)
    _collect_sensitive_from_text(cfg.get("sharedEnvironmentVariables"), values)
    snippets = cfg.get("envSnippets") if isinstance(cfg.get("envSnippets"), list) else []
    for snippet in snippets:
        if isinstance(snippet, dict):
            _collect_sensitive_from_text(snippet.get("envVars"), values)
    proxy = str(((cfg.get("install") or {}).get("proxyUrl") or "")).strip()
    if proxy:
        values.append(proxy)
        try:
            from urllib.parse import urlsplit

            parts = urlsplit(proxy)
            if parts.password:
                values.append(parts.password)
        except Exception:  # noqa: BLE001
            pass
    return tuple(values)


__all__ = [
    "PLUGIN_ID",
    "SETTINGS_FILE",
    "SCHEMA_VERSION",
    "SETTINGS_REVISION",
    "PROVIDERS",
    "NODE_SOURCE_IDS",
    "NPM_SOURCE_IDS",
    "PERMISSION_MODES",
    "EFFORT_OPTIONS",
    "allowed_efforts",
    "CODEX_SAFE_MODES",
    "CODEX_RESPONSE_STYLES",
    "CODEX_RESPONSE_VERBOSITIES",
    "CODEX_REASONING_SUMMARIES",
    "DSH_CODE_MODES",
    "INSTALLATION_METHODS",
    "ENV_PREFIXES",
    "ENV_SNIPPET_SCOPES",
    "SENSITIVE_ENV_HINTS",
    "ConfigError",
    "default_settings",
    "default_provider_settings",
    "validate_settings_patch",
    "load_settings",
    "update_settings",
    "update_discovered_models",
    "public_settings",
    "effective_provider_env",
    "parse_preset_plugins_yaml",
    "parse_env_vars_text",
    "state_snapshot",
    "redaction_material",
    "settings_path",
]
