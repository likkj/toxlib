"""存储层错误类型。``code`` 与 ``11`` §5 的退出码口径对齐（12 §2 / §4 / §8 / §10）。"""

from __future__ import annotations


class StorageError(Exception):
    """存储层错误基类；``code`` 稳定，消息以 ``<CODE>: `` 起头。"""

    code = "E_IO"

    def __init__(self, message: str = ""):
        self.message = message
        super().__init__(f"{self.code}: {message}" if message else self.code)


class PathEscape(StorageError):
    """相对路径逃出项目根 / 含盘符、``..``、反斜杠（12 §5）。"""

    code = "E_SCHEMA_INVALID"


class ProjectLocked(StorageError):
    """第二实例只读时执行写命令（12 §4 / U3）。"""

    code = "E_PROJECT_LOCKED"

    def __init__(self, holder: dict | None = None, message: str = ""):
        self.holder = holder or {}
        super().__init__(message or "project is locked by another instance")


class SchemaMajorMismatch(StorageError):
    """``schema_version`` 的 MAJOR 不匹配，拒绝打开（08 §1.1 / 12 §10）。"""

    code = "E_SCHEMA_MAJOR"


class RunImmutable(StorageError):
    """run 目录已存在，禁止覆盖（12 §8）。"""

    code = "E_RUN_IMMUTABLE"


class NotFound(StorageError):
    """目标文件 / 项目不存在。"""

    code = "E_NOT_FOUND"


class BoardIntegrityError(StorageError):
    """板对象自身不变量不成立（11 §5 / 09 §8.2）。"""

    code = "E_BOARD_INTEGRITY"


class DuplicateEntity(StorageError):
    """append-only 实体 / 记录已存在，禁止覆盖（b-425）。"""

    code = "E_DUPLICATE"


__all__ = [
    "StorageError",
    "PathEscape",
    "ProjectLocked",
    "SchemaMajorMismatch",
    "RunImmutable",
    "NotFound",
    "BoardIntegrityError",
    "DuplicateEntity",
]
