"""插件系统（b-532 / P6a）：契约与校验在产品侧，纯标准库。

- :mod:`core.plugins.catalog`：27 套注册表 + ``declareSlotHost`` 的分类表（单一数据源）；
- :mod:`core.plugins.manifest`：``plugin.json`` 契约与校验器（自定义异常、字段路径）；
- ``core.version``：``TOOL_VERSION`` / ``HOST_API_VERSION`` 的唯一来源。

文件系统、zip 导入、清单与加载器在 ``adapters/plugins``（core 不碰 I/O 与 adapters）。
"""

from .catalog import (
    BASE_COMPONENT,
    CONFLICT_ADDITIVE,
    CONFLICT_EXCLUSIVE,
    CONFLICTS,
    EXTENSION_POINT,
    HOST_UI,
    KINDS,
    OWNER_ANY,
    OWNER_HOST,
    OWNER_PLUGIN,
    OWNERS,
    REGISTRIES,
    RegistryInfo,
    describe_catalog,
    is_extension_point,
    registries_of_kind,
    registry_kind,
)
from .manifest import (
    CONTRIBUTION_KEYS,
    ICON_SUFFIXES,
    MANIFEST_FILENAME,
    MANIFEST_VERSION,
    PLUGIN_ID_RE,
    SEMVER_RE,
    WHEN_TOKENS,
    Contributions,
    ManifestError,
    PluginManifest,
    Provide,
    load_manifest,
    manifest_to_dict,
    validate_manifest,
)

__all__ = [
    "BASE_COMPONENT",
    "CONFLICT_ADDITIVE",
    "CONFLICT_EXCLUSIVE",
    "CONFLICTS",
    "EXTENSION_POINT",
    "HOST_UI",
    "KINDS",
    "OWNER_ANY",
    "OWNER_HOST",
    "OWNER_PLUGIN",
    "OWNERS",
    "REGISTRIES",
    "RegistryInfo",
    "describe_catalog",
    "is_extension_point",
    "registries_of_kind",
    "registry_kind",
    "CONTRIBUTION_KEYS",
    "ICON_SUFFIXES",
    "MANIFEST_FILENAME",
    "MANIFEST_VERSION",
    "PLUGIN_ID_RE",
    "SEMVER_RE",
    "WHEN_TOKENS",
    "Contributions",
    "ManifestError",
    "PluginManifest",
    "Provide",
    "load_manifest",
    "manifest_to_dict",
    "validate_manifest",
]
