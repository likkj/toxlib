"""插件系统（b-532 / P6a）：契约与校验在产品侧，纯标准库。

- :mod:`core.plugins.catalog`：17 套注册表 + ``declareSlotHost`` 的分类表（单一数据源）；
- :mod:`core.plugins.manifest`：``plugin.json`` 契约与校验器（自定义异常、字段路径）；
- ``core.version``：``TOOL_VERSION`` / ``HOST_API_VERSION`` 的唯一来源。

文件系统、zip 导入、清单与加载器在 ``adapters/plugins``（core 不碰 I/O 与 adapters）。
"""

from .catalog import (
    BASE_COMPONENT,
    EXTENSION_POINT,
    HOST_UI,
    KINDS,
    REGISTRIES,
    RegistryInfo,
    describe_catalog,
    is_extension_point,
    registries_of_kind,
    registry_kind,
)
from .manifest import (
    MANIFEST_FILENAME,
    MANIFEST_VERSION,
    PLUGIN_ID_RE,
    SEMVER_RE,
    ManifestError,
    PluginManifest,
    Provide,
    load_manifest,
    manifest_to_dict,
    validate_manifest,
)

__all__ = [
    "BASE_COMPONENT",
    "EXTENSION_POINT",
    "HOST_UI",
    "KINDS",
    "REGISTRIES",
    "RegistryInfo",
    "describe_catalog",
    "is_extension_point",
    "registries_of_kind",
    "registry_kind",
    "MANIFEST_FILENAME",
    "MANIFEST_VERSION",
    "PLUGIN_ID_RE",
    "SEMVER_RE",
    "ManifestError",
    "PluginManifest",
    "Provide",
    "load_manifest",
    "manifest_to_dict",
    "validate_manifest",
]
