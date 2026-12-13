"""外部进程调用适配层（b-594）：契约在 ``core.design.external_call``。"""

from .runner import cleanup_workspace, make_workspace, run_external, terminate_process_tree

__all__ = [
    "make_workspace",
    "cleanup_workspace",
    "terminate_process_tree",
    "run_external",
]
