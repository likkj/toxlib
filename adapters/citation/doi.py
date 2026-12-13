"""``adapters.citation``：DOI 存在性校验的网络实现（b-425）。

判据借鉴 paperflow 的 ``cite-dois``，但**自实现轻量版**，不整段照抄：

- 主源 ``GET https://doi.org/{doi}`` + ``Accept: application/vnd.citationstyles.csl+json``
  （200 且 JSON 有题名 → ``exists``）；
- 404 后再查 Crossref ``GET https://api.crossref.org/works/{doi}``；
- **只有两源都确定性 404 才记 ``not_found``**；任一源超时 / 429 / 5xx / 非 JSON
  一律记 ``error``（绝不记 not_found）；
- **不做 doiRA 注册机构分派**（中文 / 部分 DataCite DOI 可能落 ``error``，界面与
  ``not_found`` 分开展示）；
- 调用方读 ``verdict``，不读退出码；校验结果不阻断保存。

落盘字段只保留 ``doi``（归一后小写）/ ``verdict`` / ``checked_at`` / ``source`` /
``warnings``，**不保存原始响应体**。用 urllib 时显式 ``ProxyHandler({})``
（ISSUE-042：不显式传空字典不算真禁用环境代理）。
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from typing import Any, Optional
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener

from core.design.environment import (
    DEFAULT_DOI_CHECKER_KEY,
    DoiCheck,
    DoiChecker,
    get_doi_checker,
    is_valid_doi,
    normalize_doi,
    register_doi_checker,
)

DOI_RESOLVER = "https://doi.org/"
CROSSREF_API = "https://api.crossref.org/works/"
CSL_ACCEPT = "application/vnd.citationstyles.csl+json"
JSON_ACCEPT = "application/json"
DEFAULT_USER_AGENT = "toxlib/0.1"
DEFAULT_TIMEOUT = 8.0
DEFAULT_CACHE_TTL = 24 * 3600


def _now_iso() -> str:
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _title(payload: Any) -> Optional[str]:
    """从 CSL-JSON（``title``）或 Crossref（``message.title``）里取题名。"""
    if not isinstance(payload, dict):
        return None
    value = payload.get("title")
    if isinstance(value, str) and value.strip():
        return value.strip()
    if isinstance(value, list) and value and str(value[0]).strip():
        return str(value[0]).strip()
    message = payload.get("message")
    if isinstance(message, dict):
        return _title(message)
    return None


class _Probe:
    """一次 HTTP 探测的结果：``ok`` / ``missing``（确定性 404）/ ``error``。"""

    __slots__ = ("kind", "payload", "message")

    def __init__(self, kind: str, payload: Any = None, message: str = ""):
        self.kind = kind
        self.payload = payload
        self.message = message


def _probe(opener, url: str, accept: str, timeout: float) -> _Probe:
    request = Request(
        url,
        headers={"Accept": accept, "User-Agent": DEFAULT_USER_AGENT},
        method="GET",
    )
    try:
        response = opener.open(request, timeout=timeout)
        try:
            status = int(getattr(response, "status", 200) or 200)
            raw = response.read()
        finally:
            close = getattr(response, "close", None)
            if close is not None:
                close()
    except HTTPError as exc:
        if exc.code == 404:
            return _Probe("missing")
        return _Probe("error", message=f"HTTP {exc.code}")
    except (URLError, TimeoutError, OSError) as exc:
        return _Probe("error", message=f"网络错误：{exc}")
    if status == 404:
        return _Probe("missing")
    if status != 200:
        return _Probe("error", message=f"HTTP {status}")
    try:
        payload = json.loads(raw.decode("utf-8", "replace"))
    except (ValueError, UnicodeDecodeError):
        return _Probe("error", message="响应不是 JSON")
    return _Probe("ok", payload=payload)


class HttpDoiChecker:
    """doi.org + Crossref 双源校验器；``opener`` 可注入（测试用假 opener，不联网）。"""

    def __init__(
        self,
        opener: Optional[Any] = None,
        *,
        timeout: float = DEFAULT_TIMEOUT,
        cache_ttl: float = DEFAULT_CACHE_TTL,
    ):
        # 显式空字典：ISSUE-042 实测只有 ProxyHandler({}) 才真正禁用环境代理。
        if opener is None:
            from urllib.request import ProxyHandler

            opener = build_opener(ProxyHandler({}))
        self._opener = opener
        self.timeout = timeout
        self.cache_ttl = cache_ttl
        #: 归一 DOI → {"fetched_at": 时间戳, "check": 结论}；不保存原始响应体。
        self._cache: dict[str, dict[str, Any]] = {}

    def check(self, doi: str) -> DoiCheck:
        normalized = normalize_doi(doi)
        if not is_valid_doi(normalized):
            return DoiCheck(
                doi=normalized,
                verdict="error",
                checked_at=_now_iso(),
                source=None,
                warnings=[f"DOI 格式不合法：{doi!r}"],
            )
        cached = self._cache.get(normalized)
        if cached is not None and time.time() - cached["fetched_at"] < self.cache_ttl:
            return cached["check"]
        result = self._check_uncached(normalized)
        self._cache[normalized] = {"fetched_at": time.time(), "check": result}
        return result

    def _check_uncached(self, doi: str) -> DoiCheck:
        first = _probe(self._opener, DOI_RESOLVER + doi, CSL_ACCEPT, self.timeout)
        if first.kind == "ok":
            if _title(first.payload):
                return DoiCheck(
                    doi=doi, verdict="exists", checked_at=_now_iso(), source="doi.org"
                )
            return DoiCheck(
                doi=doi,
                verdict="error",
                checked_at=_now_iso(),
                source="doi.org",
                warnings=["doi.org 返回 200 但 JSON 没有题名"],
            )
        if first.kind == "error":
            return DoiCheck(
                doi=doi,
                verdict="error",
                checked_at=_now_iso(),
                source="doi.org",
                warnings=[first.message or "doi.org 无法确认"],
            )

        second = _probe(self._opener, CROSSREF_API + doi, JSON_ACCEPT, self.timeout)
        if second.kind == "ok":
            if _title(second.payload):
                return DoiCheck(
                    doi=doi, verdict="exists", checked_at=_now_iso(), source="crossref"
                )
            return DoiCheck(
                doi=doi,
                verdict="error",
                checked_at=_now_iso(),
                source="crossref",
                warnings=["Crossref 返回 200 但 JSON 没有题名"],
            )
        if second.kind == "missing":
            return DoiCheck(
                doi=doi, verdict="not_found", checked_at=_now_iso(), source="crossref"
            )
        return DoiCheck(
            doi=doi,
            verdict="error",
            checked_at=_now_iso(),
            source="crossref",
            warnings=[second.message or "Crossref 无法确认"],
        )


def check_doi(doi: str, checker: Optional[DoiChecker] = None) -> DoiCheck:
    """便捷入口：不传 checker 时用注册表里的默认实现。"""
    return (checker or get_doi_checker()).check(doi)


#: ``HttpDoiChecker`` 是 ``DoiChecker`` 的默认实现（b-503）：导入即注册，
#: 消费方经 ``core.design.environment.get_doi_checker`` 取用。
register_doi_checker(DEFAULT_DOI_CHECKER_KEY, HttpDoiChecker)


__all__ = [
    "DOI_RESOLVER",
    "CROSSREF_API",
    "DEFAULT_USER_AGENT",
    "HttpDoiChecker",
    "check_doi",
]
