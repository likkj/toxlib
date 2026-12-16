"""内置服务 provider 包（b-1092）。导入即注册默认实现（与 ``adapters.storage.dir_manifest``
的「导入即注册」同风格）。消费方经 :func:`core.design.services.get_service` 取用，
插件可在 ``plugin.py`` import 期用同 key 注册候选 / 覆盖。
"""

from .builtin import (
    BuiltinCompoundLibraryService,
    BuiltinDesignReadService,
    BuiltinRecordQueryService,
    BuiltinReagentLibraryService,
    ensure_builtin_services,
    register_builtin_services,
)

# 导入 adapters.services 即注册四个内置 provider（source='builtin'）。
register_builtin_services()

__all__ = [
    "BuiltinDesignReadService",
    "BuiltinReagentLibraryService",
    "BuiltinCompoundLibraryService",
    "BuiltinRecordQueryService",
    "register_builtin_services",
    "ensure_builtin_services",
]
