"""run 发布的中立层（b-501）。

「把一份运行发布成不可变 run」原先住在 ``adapters/cli/app.py``，导致
``adapters/ui`` 顶层 import CLI 包，违反 ``adapters/README.md`` 的「两个出口互不依赖」。
这里只依赖 ``core/`` 与 ``adapters/storage/``，CLI 与 GUI 各自把
``RunPublishError`` 翻成自己的错误码（CLI → ``CliError``，GUI → ``ApiError``）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from adapters.storage.dir_manifest.atomic import sha256_bytes
from adapters.storage.dir_manifest.paths import resolve_inside
from core.design.objects import Run, RunInput, RunOutput
from core.design.ports import RunBundle
from core.version import TOOL_VERSION

RUN_STATUSES = ("running", "complete", "failed")

#: 退出码口径与 CLI 的 ``EXIT_FOR`` 一致；GUI 只用 code / message / hint / details。
_EXIT_FOR = {"E_IO": 2}


class RunPublishError(Exception):
    """发布 run 失败的稳定错误；字段与两个出口的错误模型对齐。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        hint: str = "",
        details: Optional[dict[str, Any]] = None,
        exit_code: Optional[int] = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.details = details or {}
        self.exit_code = _EXIT_FOR.get(code, 1) if exit_code is None else exit_code


def publish_run(
    root: Path,
    store: Any,
    project: Any,
    experiment: Any,
    entry: Any,
    *,
    input_paths: Optional[list[str]] = None,
    outputs: Optional[dict[str, bytes]] = None,
    output_kind: str = "payload",
    output_kinds: Optional[dict[str, str]] = None,
    status: str = "complete",
    command: Optional[str] = None,
    calc_version: Optional[dict[str, str]] = None,
    error: Optional[dict[str, Any]] = None,
) -> tuple[str, list[RunInput], list[str]]:
    """把一份运行发布成不可变 run（CLI ``run record`` 与 GUI「运行」共用）。

    校验只看「输入文件必须存在」与 ``status`` 闭集；输出字节由调用方给。
    """
    if status not in RUN_STATUSES:
        raise RunPublishError(
            "E_SCHEMA_INVALID",
            f"status {status!r} 不在 {list(RUN_STATUSES)} 内",
        )
    # b-1598 F14：calc_version 必须是对象（键值均为字符串）；字符串等非对象形状报
    # E_SCHEMA_INVALID 并给示例，不让 dict() 抛裸 ValueError。
    if calc_version is not None:
        if not isinstance(calc_version, dict) or any(
            not isinstance(key, str) or not isinstance(value, str)
            for key, value in calc_version.items()
        ):
            raise RunPublishError(
                "E_SCHEMA_INVALID",
                f"calc_version 必须是对象（如 {{\"core\":\"1.8.2\"}}），收到 {type(calc_version).__name__}",
                hint='{"core":"1.8.2"}',
            )
    inputs: list[RunInput] = []
    for rel in input_paths or []:
        if not isinstance(rel, str) or not rel:
            raise RunPublishError("E_SCHEMA_INVALID", f"inputs 项非法：{rel!r}")
        full = resolve_inside(root, rel)
        if not full.is_file():
            raise RunPublishError(
                "E_IO", f"输入文件不存在：{rel}", exit_code=2
            )
        inputs.append(RunInput(path=rel, sha256=sha256_bytes(full.read_bytes())))
    blobs = {str(rel): bytes(blob) for rel, blob in (outputs or {}).items()}
    kinds = dict(output_kinds or {})
    output_entries = [
        RunOutput(path=rel, sha256="", kind=kinds.get(rel, output_kind)) for rel in blobs
    ]
    manifest = Run(
        run_id="",
        created_at="",
        exp_id=experiment.exp_id,
        study_id=project.study.study_id,
        command=command or f"toxlib run record --exp {experiment.exp_id}",
        tool_version=TOOL_VERSION,
        calc_version=dict(calc_version or {"core": "0.1.0"}),
        inputs=inputs,
        outputs=output_entries,
        status=status,
        error=error,
    )
    run_id = store.write_run(RunBundle(manifest=manifest, outputs=blobs))
    entry.latest_run_id = run_id
    project.study.latest_run_id = run_id
    store.save(project)
    return run_id, inputs, sorted(blobs)


__all__ = [
    "RUN_STATUSES",
    "RunPublishError",
    "TOOL_VERSION",
    "publish_run",
]
