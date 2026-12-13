"""插件后端适配（b-532 / P6a）：目录、清单、zip 导入、加载器。

契约与分类表在 ``core.plugins``；本包只做文件系统与 import。
"""

from .manager import (
    MAX_FILE_BYTES,
    MAX_FILES,
    MAX_TOTAL_BYTES,
    PluginError,
    PluginExists,
    PluginInstallError,
    PluginNotFound,
    PluginUninstallDenied,
    STATE_FILENAME,
    bundled_plugins_root,
    install_zip,
    is_enabled,
    load_plugins,
    loaded_plugin_ids,
    plugin_records,
    plugins_by_id,
    repo_root,
    set_enabled,
    uninstall_plugin,
    user_plugins_root,
)

__all__ = [
    "MAX_FILES",
    "MAX_TOTAL_BYTES",
    "MAX_FILE_BYTES",
    "STATE_FILENAME",
    "PluginError",
    "PluginInstallError",
    "PluginExists",
    "PluginNotFound",
    "PluginUninstallDenied",
    "repo_root",
    "user_plugins_root",
    "bundled_plugins_root",
    "plugin_records",
    "plugins_by_id",
    "set_enabled",
    "is_enabled",
    "uninstall_plugin",
    "install_zip",
    "load_plugins",
    "loaded_plugin_ids",
]
