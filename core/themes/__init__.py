"""风格包（theme）契约与校验（b-1493）。

与 ``core/plugins`` 平行、互不注册：manifest 契约 / 严格校验 / CSS 与 SVG 安全边界。
"""

from core.themes.manifest import (
    ENTRY_SUFFIXES,
    FORBIDDEN_CSS_PATTERNS,
    MANIFEST_FILENAME,
    MANIFEST_VERSION,
    PREVIEW_SUFFIXES,
    REQUIRED_CSS_VARS,
    THEME_ID_RE,
    THEME_PACKAGE_SUFFIXES,
    THEME_STATIC_TYPES,
    ThemeManifest,
    ThemeManifestError,
    load_manifest,
    manifest_to_dict,
    validate_manifest,
    validate_svg,
    validate_theme_css,
    validate_theme_package,
)

__all__ = [
    "ENTRY_SUFFIXES",
    "FORBIDDEN_CSS_PATTERNS",
    "MANIFEST_FILENAME",
    "MANIFEST_VERSION",
    "PREVIEW_SUFFIXES",
    "REQUIRED_CSS_VARS",
    "THEME_ID_RE",
    "THEME_PACKAGE_SUFFIXES",
    "THEME_STATIC_TYPES",
    "ThemeManifest",
    "ThemeManifestError",
    "load_manifest",
    "manifest_to_dict",
    "validate_manifest",
    "validate_svg",
    "validate_theme_css",
    "validate_theme_package",
]
