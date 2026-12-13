"""run 产物注册表（b-397 扩展位 ⑤）。

一次 run 的产物原先在 ``server.run_record`` 里硬编码
``outputs["reagent-plan.json"] = json.dumps(plan)`` 与 ``output_kind`` 分支。
这里把「产物种类 → 文件名 / MIME / 编码」收成单一注册处：

- ``RunArtifact``：产物描述（``kind`` / ``filename`` / ``media_type`` / ``encode``）；
- ``register_run_artifact`` / ``get_run_artifact`` / ``artifact_for_filename``。

新增一种 run 产物 = 写一个 ``RunArtifact`` + ``register_run_artifact(...)`` 一行；
发布方按 kind 取描述，不再写 if/elif。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable

from . import registry_sources
from core.json_safe import json_safe


@dataclass(frozen=True)
class RunArtifact:
    """一种 run 产物。``encoder`` 缺省按 UTF-8 JSON 序列化。"""

    kind: str
    filename: str
    media_type: str = "application/json; charset=utf-8"
    encoder: Callable[[Any], bytes] | None = field(default=None, compare=False)

    def encode(self, payload: Any) -> bytes:
        if self.encoder is not None:
            return self.encoder(payload)
        return json.dumps(json_safe(payload), ensure_ascii=False, indent=2).encode("utf-8")


class UnknownRunArtifact(LookupError):
    def __init__(self, kind: str, registered: list[str]) -> None:
        self.kind = kind
        self.registered = list(registered)
        super().__init__(
            f"未注册的 run 产物 {kind!r}；已注册：{', '.join(self.registered)}"
        )


_RUN_ARTIFACTS: dict[str, RunArtifact] = {}


def register_run_artifact(artifact: RunArtifact, *, replace: bool = False) -> None:
    """显式注册 run 产物；默认重复 kind 报错。

    ``replace=True``：同 kind 换掉旧描述，``get_run_artifact`` 立即返回新描述。
    """
    if not artifact.kind or not artifact.filename:
        raise ValueError("run 产物必须有 kind 与 filename")
    verdict = registry_sources.adjudicate(
        "run_artifact",
        artifact.kind,
        artifact,
        replace=replace,
        existing=_RUN_ARTIFACTS.get(artifact.kind),
    )
    if verdict == registry_sources.DUPLICATE:
        raise ValueError(f"run 产物 {artifact.kind!r} 已注册，不能重复注册")
    if verdict == registry_sources.APPLY:
        _RUN_ARTIFACTS[artifact.kind] = artifact


def registered_run_artifacts() -> list[str]:
    return sorted(_RUN_ARTIFACTS)


def get_run_artifact(kind: str) -> RunArtifact:
    try:
        return _RUN_ARTIFACTS[str(kind)]
    except KeyError:
        raise UnknownRunArtifact(str(kind), registered_run_artifacts()) from None


def artifact_for_filename(filename: str) -> RunArtifact | None:
    """按文件名反查产物描述（读 run 时用）。"""
    for artifact in _RUN_ARTIFACTS.values():
        if artifact.filename == filename:
            return artifact
    return None


register_run_artifact(
    RunArtifact(kind="reagent-plan", filename="reagent-plan.json")
)

register_run_artifact(
    RunArtifact(kind="acute-design", filename="acute-design.json")
)

#: qPCR 聚合结果**不再是 run 产物**（2026-12-06 · b-605）：结果型产物归实验记录层，
#: 由 ``core.calculators.qpcr.record_rows.result_to_rows`` 写成 ``kind="qpcr"`` 的记录。
#: 旧的 run 若仍带该文件，读侧按文件名兜底，不依赖本注册表。

__all__ = [
    "RunArtifact",
    "UnknownRunArtifact",
    "register_run_artifact",
    "registered_run_artifacts",
    "get_run_artifact",
    "artifact_for_filename",
]
