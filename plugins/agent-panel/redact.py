"""日志 / SSE / 错误脱敏（agent-panel，1.6.0）。

所有对外文本（任务日志、SSE 事件、错误 message、状态摘要）都必须经过这里：

- 已知秘密值（如旧/原始设置中的敏感 env 值、代理 URL 的 userinfo 口令）按字面替换为
  ``***``（最长优先，避免短值先替换后残留）；
- 正则兜底：URL userinfo、``?token=`` / ``&api_key=`` 等查询参数、Authorization /
  Cookie / Set-Cookie / X-Api-Key 头、Bearer/Basic 令牌、``sk-*`` 密钥、
  ``dsh-auth-*`` cookie、GitHub token 形态。

纯标准库、无副作用；绝不把输入写盘或回显到 stdout。
"""

from __future__ import annotations

import re
from typing import Any, Iterable, Optional

REDACTED = "***"

_URL_USERINFO_RE = re.compile(
    r"(?i)\b([a-z][a-z0-9+.-]*://)([^/\s:@]+)(?::([^/\s@]*))?@"
)
_TOKEN_PARAM_RE = re.compile(
    r"(?i)(\b(?:token|access_token|auth_token|id_token|api_key|apikey|key|"
    r"secret|password|passwd|auth|sig|signature)=)([^&\s\"'<>#]+)"
)
_HEADER_RE = re.compile(
    r"(?i)\b(proxy-authorization|authorization|set-cookie|cookie|"
    r"x-api-key|x-auth-token)(\s*[:=]\s*)([^\r\n\"']+)"
)
_AUTH_SCHEME_RE = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{3,}")
_SK_RE = re.compile(r"\bsk-[A-Za-z0-9_-]{4,}\b")
_DSH_AUTH_RE = re.compile(r"\bdsh-auth-[A-Za-z0-9._-]+\b")
_GH_TOKEN_RE = re.compile(r"\b(?:ghp|gho|ghu|ghs|github_pat)_[A-Za-z0-9_]{8,}\b")
_CONTROL_RE = re.compile(r"[\x00\r\n]")


def _iter_strings(value: Any, *, include_keys: bool = False) -> Iterable[str]:
    if value is None:
        return
    if isinstance(value, str):
        yield value
        return
    if isinstance(value, (bytes, bytearray)):
        yield bytes(value).decode("utf-8", "replace")
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if include_keys and isinstance(key, str):
                yield key
            yield from _iter_strings(item, include_keys=include_keys)
        return
    if isinstance(value, (list, tuple, set, frozenset)):
        for item in value:
            yield from _iter_strings(item, include_keys=include_keys)


def secret_values(secrets: Any, extra: Optional[Iterable[Any]] = None) -> tuple[str, ...]:
    """收集用于字面替换的敏感串（去重、按长度降序，过滤过短值避免误伤）。"""
    values: set[str] = set()
    for text in _iter_strings(secrets):
        cleaned = str(text or "").strip()
        if len(cleaned) >= 3:
            values.add(cleaned)
    for item in extra or ():
        for text in _iter_strings(item):
            cleaned = str(text or "").strip()
            if len(cleaned) >= 3:
                values.add(cleaned)
    return tuple(sorted(values, key=lambda item: (-len(item), item)))


def _redact_with_known(value: str, known: tuple[str, ...]) -> str:
    for secret in known:
        if secret in value:
            value = value.replace(secret, REDACTED)
    value = _URL_USERINFO_RE.sub(
        lambda m: f"{m.group(1)}***:***@" if m.group(3) is not None else f"{m.group(1)}***@",
        value,
    )
    value = _TOKEN_PARAM_RE.sub(lambda m: f"{m.group(1)}{REDACTED}", value)
    value = _HEADER_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}", value)
    value = _AUTH_SCHEME_RE.sub(lambda m: f"{m.group(1)} {REDACTED}", value)
    value = _SK_RE.sub(REDACTED, value)
    value = _DSH_AUTH_RE.sub("dsh-auth-" + REDACTED, value)
    value = _GH_TOKEN_RE.sub(REDACTED, value)
    return value


def redact_text(text: Any, secrets: Any = (), *, extra_values: Iterable[Any] = ()) -> str:
    """把 ``text`` 里的已知秘密与常见凭据形态替换成 ``***``。"""
    if text is None:
        return ""
    value = text if isinstance(text, str) else str(text)
    if not value:
        return value
    known = secret_values(secrets, extra_values)
    return _redact_with_known(value, known)


def _redact_obj_known(value: Any, known: tuple[str, ...]) -> Any:
    if isinstance(value, str):
        return _redact_with_known(value, known) if value else value
    if isinstance(value, dict):
        return {key: _redact_obj_known(item, known) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_redact_obj_known(item, known) for item in value]
    return value


def redact_obj(value: Any, secrets: Any = (), *, extra_values: Iterable[Any] = ()) -> Any:
    """递归脱敏 JSON-able 值（键保持不变）。"""
    known = secret_values(secrets, extra_values)
    return _redact_obj_known(value, known)


def sanitize_line(value: Any, *, limit: int = 2000, secrets: Any = ()) -> str:
    """单行脱敏 + 去控制字符 + 截断（日志/错误消息用）。"""
    text = redact_text(value, secrets)
    text = _CONTROL_RE.sub(" ", text).replace("\x1b", "")
    if limit > 0 and len(text) > limit:
        return text[: max(1, limit - 1)] + "…"
    return text


def safe_url_for_log(url: Any, *, secrets: Any = ()) -> str:
    """URL 只保留 scheme/host/port/path（隐去 userinfo、query、fragment）。"""
    text = redact_text(url, secrets)
    try:
        from urllib.parse import urlsplit

        parts = urlsplit(text)
    except Exception:  # noqa: BLE001
        return REDACTED
    if not parts.scheme or not parts.hostname:
        return REDACTED
    host = parts.hostname
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    netloc = f"{host}:{parts.port}" if parts.port else host
    return f"{parts.scheme}://{netloc}{parts.path}"


__all__ = [
    "REDACTED",
    "secret_values",
    "redact_text",
    "redact_obj",
    "sanitize_line",
    "safe_url_for_log",
]
