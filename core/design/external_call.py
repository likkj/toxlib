"""外部进程调用契约（b-594 阶段 3）。

宿主调外部 CLI 的**统一约定**：谁调（插件 / 内置功能）、超时怎么算、取消怎么表达、
退出码与输出尾部怎么回传、产物缺失怎么与成功区分。

本模块**只放形状与纯校验**：请求 / 结果的数据类、状态闭集、错误码映射、参数与
产物路径的纯校验函数、取消令牌、工具注册表。**不做落盘、不反向依赖 adapters、
不含具体工具名**（原则 1 判据④；``09_对象模型与板模型`` §6）。真正起进程在
``adapters/external/runner.py``，CLI 与 GUI 共用那一份实现。

状态闭集（``STATUSES``）：

- ``ok``：退出码 0，且 ``expect`` 声明的产物齐全；
- ``exit_nonzero``：进程正常退出但退出码非 0；
- ``timeout``：超过 ``timeout`` 秒，宿主杀掉进程树；
- ``cancelled``：调用方请求取消（或 Ctrl+C），宿主尝试杀掉进程树；
- ``artifact_missing``：退出码 0，但 ``expect`` 里至少一个文件没产出；
- ``spawn_failed``：进程根本没起来（可执行文件不存在 / 权限拒绝等）。

``timeout`` / ``cancelled`` / ``artifact_missing`` 是**三种不同的失败**，调用方
必须分别处理，不得合并成「跑失败了」。

**外部调用结果默认不进 run**（见 ``12_存储与run`` §8.6）：run 是「软件跑了一次」
的不可变归档、产物 kind 必须在 ``core.design.run_outputs`` 注册；外部工具的输出
先落在一次性工作目录，只有调用方显式决定后才会被复制成 run 产物。
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any, Mapping, Protocol, Sequence

from . import registry_sources

# --------------------------------------------------------------------------- #
# 状态与错误码
# --------------------------------------------------------------------------- #
STATUS_OK = "ok"
STATUS_EXIT_NONZERO = "exit_nonzero"
STATUS_TIMEOUT = "timeout"
STATUS_CANCELLED = "cancelled"
STATUS_ARTIFACT_MISSING = "artifact_missing"
STATUS_SPAWN_FAILED = "spawn_failed"

#: 结果状态闭集（顺序即失败优先级：超时/取消先于退出码，退出码先于产物缺失）。
STATUSES = (
    STATUS_OK,
    STATUS_EXIT_NONZERO,
    STATUS_TIMEOUT,
    STATUS_CANCELLED,
    STATUS_ARTIFACT_MISSING,
    STATUS_SPAWN_FAILED,
)

#: 状态 → 稳定错误码；``ok`` 无错误码。CLI 翻成 ``CliError``、GUI 翻成 ``ApiError``。
ERROR_FOR_STATUS: Mapping[str, str] = {
    STATUS_EXIT_NONZERO: "E_EXTERNAL_EXIT",
    STATUS_TIMEOUT: "E_EXTERNAL_TIMEOUT",
    STATUS_CANCELLED: "E_EXTERNAL_CANCELLED",
    STATUS_ARTIFACT_MISSING: "E_EXTERNAL_ARTIFACT_MISSING",
    STATUS_SPAWN_FAILED: "E_EXTERNAL_SPAWN",
}

#: 工具注册表里取不到 key 时的错误码（与状态无关，属于调用参数错误）。
E_EXTERNAL_TOOL_UNKNOWN = "E_EXTERNAL_TOOL_UNKNOWN"

#: 默认输出尾部字节数（外部工具输出可能很大，只回传尾部）。
DEFAULT_OUTPUT_LIMIT = 4096


def error_code_for_status(status: str) -> str | None:
    """结果状态 → 稳定错误码；``ok`` 返回 ``None``。"""
    return ERROR_FOR_STATUS.get(str(status))


# --------------------------------------------------------------------------- #
# 纯校验
# --------------------------------------------------------------------------- #
class ExternalRequestInvalid(ValueError):
    """请求字段不合法（可在起进程之前就拒绝）。"""


def _check_relative(rel: Any, *, field_name: str) -> str:
    """产物相对路径：不得绝对、``..``、反斜杠、盘符（对齐 ``12_存储与run`` §5）。"""
    if not isinstance(rel, str) or not rel.strip():
        raise ExternalRequestInvalid(f"{field_name} 必须是非空字符串")
    pure = PurePosixPath(rel)
    if (
        pure.is_absolute()
        or ".." in pure.parts
        or "\\" in rel
        or ":" in rel
    ):
        raise ExternalRequestInvalid(
            f"{field_name} 必须是工作目录内的相对 POSIX 路径：{rel!r}"
        )
    return rel


def validate_request(request: "ExternalCallRequest") -> None:
    """在起进程之前拒绝明显非法的请求；不碰文件系统。"""
    if not request.argv:
        raise ExternalRequestInvalid("argv 不能为空")
    if not all(isinstance(item, str) for item in request.argv):
        raise ExternalRequestInvalid("argv 每一项都必须是字符串")
    if not request.argv[0].strip():
        raise ExternalRequestInvalid("argv[0]（可执行文件）不能为空")
    if not isinstance(request.workdir, str) or not request.workdir.strip():
        raise ExternalRequestInvalid("workdir 不能为空")
    if request.timeout is not None:
        if not isinstance(request.timeout, (int, float)) or request.timeout <= 0:
            raise ExternalRequestInvalid("timeout 必须是正数秒或 None")
    if not isinstance(request.output_limit, int) or request.output_limit < 0:
        raise ExternalRequestInvalid("output_limit 必须是 >= 0 的整数")
    seen: set[str] = set()
    for rel in request.expect:
        _check_relative(rel, field_name="expect[]")
        if rel in seen:
            raise ExternalRequestInvalid(f"expect[] 重复：{rel!r}")
        seen.add(rel)
    for key, value in request.env.items():
        if not isinstance(key, str) or not key:
            raise ExternalRequestInvalid("env 的键必须是非空字符串")
        if not isinstance(value, str):
            raise ExternalRequestInvalid(f"env[{key!r}] 的值必须是字符串")
    if request.stdin is not None and not isinstance(request.stdin, str):
        raise ExternalRequestInvalid("stdin 必须是字符串或 None")


# --------------------------------------------------------------------------- #
# 取消令牌
# --------------------------------------------------------------------------- #
class CancelToken:
    """线程安全的取消标志：调用方 ``cancel()``，执行方在轮询里读 ``cancelled``。

    只表达「想取消」；能不能真的杀掉进程树由执行层决定（见 runner 的能力边界）。
    """

    def __init__(self) -> None:
        self._event = threading.Event()

    def cancel(self) -> None:
        self._event.set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    # ``is_set`` 与 ``cancelled`` 同义，方便事件风格调用。
    def is_set(self) -> bool:
        return self._event.is_set()


# --------------------------------------------------------------------------- #
# 请求 / 结果
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class ExternalCallRequest:
    """一次外部调用。``workdir`` 是脚本的工作目录，产物相对它声明。"""

    argv: Sequence[str]
    workdir: str
    timeout: float | None = 60.0
    expect: Sequence[str] = ()
    stdin: str | None = None
    env: Mapping[str, str] = field(default_factory=dict)
    output_limit: int = DEFAULT_OUTPUT_LIMIT

    def __post_init__(self) -> None:
        # 固化成元组，避免调用方事后改列表绕过校验。
        object.__setattr__(self, "argv", tuple(self.argv))
        object.__setattr__(self, "expect", tuple(self.expect))
        object.__setattr__(self, "env", dict(self.env))


@dataclass(frozen=True)
class ExternalArtifact:
    """一个已产出的文件。``path`` 是绝对路径，``name`` 是请求里的相对名。"""

    name: str
    path: str
    size: int

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "path": self.path, "size": self.size}


@dataclass(frozen=True)
class ExternalCallResult:
    """一次外部调用的终态。**不要只看 ``exit_code`` 判成功**，看 ``status``。"""

    status: str
    workdir: str
    exit_code: int | None = None
    stdout: str = ""
    stderr: str = ""
    stdout_truncated: bool = False
    stderr_truncated: bool = False
    artifacts: Sequence[ExternalArtifact] = ()
    missing: Sequence[str] = ()
    duration_seconds: float = 0.0
    #: 宿主是否确认进程树已被终止；``timeout`` / ``cancelled`` 时有意义。
    terminated: bool = False
    message: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "artifacts", tuple(self.artifacts))
        object.__setattr__(self, "missing", tuple(self.missing))

    @property
    def ok(self) -> bool:
        return self.status == STATUS_OK

    @property
    def error_code(self) -> str | None:
        return error_code_for_status(self.status)

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "workdir": self.workdir,
            "exit_code": self.exit_code,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "stdout_truncated": self.stdout_truncated,
            "stderr_truncated": self.stderr_truncated,
            "artifacts": [item.to_dict() for item in self.artifacts],
            "missing": list(self.missing),
            "duration_seconds": round(float(self.duration_seconds), 3),
            "terminated": self.terminated,
            "message": self.message,
            "error_code": self.error_code,
        }


# --------------------------------------------------------------------------- #
# 工具注册表（插件声明「我提供外部脚本执行能力」的绑定处）
# --------------------------------------------------------------------------- #
class ExternalTool(Protocol):
    """插件 / 内置功能声明的外部工具。

    ``key`` 是 manifest ``provides[].key`` 的同一个值；``build_request`` 把调用方
    的 ``subject``（插件自定义形状）翻译成宿主可执行的请求。**具体可执行文件名由
    实现给，core 不认任何工具名**。
    """

    key: str
    version: str

    def build_request(self, subject: Any, workdir: str) -> ExternalCallRequest:
        ...


class UnknownExternalTool(LookupError):
    """按 key 取不到外部工具。"""

    def __init__(self, key: str, registered: list[str]) -> None:
        self.key = key
        self.registered = list(registered)
        super().__init__(
            f"未注册的外部工具 {key!r}；已注册：{', '.join(self.registered)}"
        )


_EXTERNAL_TOOLS: dict[str, ExternalTool] = {}


def register_external_tool(tool: ExternalTool, *, replace: bool = False) -> None:
    """显式注册；默认重复 key 立即报错。``replace=True`` 换掉旧实现。"""
    key = getattr(tool, "key", "")
    if not isinstance(key, str) or not key:
        raise ValueError("外部工具必须有非空 key")
    verdict = registry_sources.adjudicate(
        "external_tool", key, tool, replace=replace, existing=_EXTERNAL_TOOLS.get(key)
    )
    if verdict == registry_sources.DUPLICATE:
        raise ValueError(f"外部工具 {key!r} 已注册，不能重复注册")
    if verdict == registry_sources.APPLY:
        _EXTERNAL_TOOLS[key] = tool


def registered_external_tools() -> list[str]:
    return sorted(_EXTERNAL_TOOLS)


def get_external_tool(key: str) -> ExternalTool:
    try:
        return _EXTERNAL_TOOLS[str(key)]
    except KeyError:
        raise UnknownExternalTool(str(key), registered_external_tools()) from None


__all__ = [
    "STATUS_OK",
    "STATUS_EXIT_NONZERO",
    "STATUS_TIMEOUT",
    "STATUS_CANCELLED",
    "STATUS_ARTIFACT_MISSING",
    "STATUS_SPAWN_FAILED",
    "STATUSES",
    "ERROR_FOR_STATUS",
    "E_EXTERNAL_TOOL_UNKNOWN",
    "DEFAULT_OUTPUT_LIMIT",
    "error_code_for_status",
    "ExternalRequestInvalid",
    "validate_request",
    "CancelToken",
    "ExternalCallRequest",
    "ExternalArtifact",
    "ExternalCallResult",
    "ExternalTool",
    "UnknownExternalTool",
    "register_external_tool",
    "registered_external_tools",
    "get_external_tool",
]
