"""分析执行期的错误类型（b-596）。"""

from __future__ import annotations

from typing import Any


class AnalysisFailed(RuntimeError):
    """后端算失败（外部进程非 0 / 输出不可解析等），携带可回传的细节。"""

    def __init__(self, message: str, details: Any = None) -> None:
        self.details = details
        super().__init__(message)


__all__ = ["AnalysisFailed"]
