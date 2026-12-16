"""数据根与子目录的统一路径契约（b-1084）。

双端（Windows / macOS）与全部入口（首装器、设置、更新器、R 引擎）共用这份
口径，避免各自硬编码：

* 默认数据根：``~/.toxlib``（``installer.json`` / ``state`` / ``cache`` /
  ``r_portable`` / ``skill-source`` 都在其下）。
* 目录布局：
    ``<root>/state``             本机状态（原 ``~/.toxlocal`` 根下文件）
    ``<root>/cache``             可重建缓存
    ``<root>/r_portable``        随数据根的 R 运行时（依赖目录，不随迁移复制）
    ``<root>/skill-source/toxlib`` skill 共享源
    ``<root>/installer.json``    安装器配置（沿用历史位置，未变）
* 旧数据根 ``~/.toxlocal`` 兼容：
  - 未迁移时（新状态目录不存在或为空）兼容回退读到旧目录，不删除也不覆盖；
  - ``paths.data_root`` 被安装器写成默认 ``~/.toxlib`` 时仍按此口径兼容回退；
  - ``paths.data_root`` 显式指向旧根 ``~/.toxlocal`` 时按旧布局解析（状态直接在旧根
    根目录，而不是 ``~/.toxlocal/state``）。
* 显式覆盖优先：环境变量 > settings 显式键（``state_home`` / ``cache_home``）>
  ``paths.data_root`` 派生 > 默认根（含旧根兼容回退）。显式 ``state_home`` 下
  ``r_portable`` 沿用 ``<state_home>/r_portable`` 历史布局，不被默认数据根压过。

本模块**纯标准库、不 import 项目其它代码**，首装期与测试都能直接加载。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Mapping, Optional

#: 默认数据根目录名（用户主目录下）。
DATA_ROOT_DIRNAME = ".toxlib"
#: 旧版数据根目录名（只做兼容读取，不迁移/不删除）。
LEGACY_DATA_ROOT_DIRNAME = ".toxlocal"
#: 可选环境变量覆盖数据根。
DATA_ROOT_ENV = "TOXLIB_DATA_ROOT"

#: 数据根下的子目录 / 文件布局。
SUB_STATE = "state"
SUB_CACHE = "cache"
SUB_R_PORTABLE = "r_portable"
SUB_SKILL_SOURCE = "skill-source"
SKILL_SOURCE_LEAF = "toxlib"
INSTALLER_CONFIG_NAME = "installer.json"


def _clean(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _home(home: Optional[Path] = None) -> Path:
    return Path(home).expanduser() if home is not None else Path.home()


def default_data_root(home: Optional[Path] = None) -> Path:
    """默认数据根：``~/.toxlib``。"""
    return _home(home) / DATA_ROOT_DIRNAME


def legacy_data_root(home: Optional[Path] = None) -> Path:
    """旧数据根：``~/.toxlocal``（兼容读取 / 迁移源）。"""
    return _home(home) / LEGACY_DATA_ROOT_DIRNAME


def state_dir(data_root: Path | str) -> Path:
    return Path(data_root).expanduser() / SUB_STATE


def cache_dir(data_root: Path | str) -> Path:
    return Path(data_root).expanduser() / SUB_CACHE


def r_portable_dir(data_root: Path | str) -> Path:
    return Path(data_root).expanduser() / SUB_R_PORTABLE


def skill_source_dir(data_root: Path | str) -> Path:
    return (
        Path(data_root).expanduser()
        / SUB_SKILL_SOURCE
        / SKILL_SOURCE_LEAF
    )


def installer_config_path(data_root: Path | str) -> Path:
    return Path(data_root).expanduser() / INSTALLER_CONFIG_NAME


def _same_path(a: Path | str, b: Path | str) -> bool:
    def key(path: Path | str) -> str:
        text = os.path.abspath(str(Path(path).expanduser()))
        return os.path.normcase(os.path.normpath(text))

    return key(a) == key(b)


def _has_content(path: Path) -> bool:
    """路径存在且非空（空目录视作尚无数据，允许旧根兼容回退）。"""
    try:
        if not path.exists():
            return False
        if path.is_dir():
            return next(path.iterdir(), None) is not None
        return True
    except OSError:
        return True


def resolve_data_paths(
    paths: Optional[Mapping[str, Any]] = None,
    *,
    home: Optional[Path] = None,
    env_data_root: Optional[str] = None,
    env_state_home: Optional[str] = None,
    legacy_fs: bool = True,
) -> dict[str, Path]:
    """按契约解析生效路径。

    ``paths`` 是 settings.json 的 ``paths`` 节（只读）；``env_*`` 是运行时环境变量
    覆盖（迁移对比时传 ``None``，避免把环境变量算成用户改设置）。

    返回键：``data_root`` / ``state_home`` / ``cache_home`` / ``r_portable`` /
    ``skill_source``。
    """
    source = paths if isinstance(paths, Mapping) else {}
    root_home = _home(home)
    default_root = default_data_root(root_home)
    legacy_root = legacy_data_root(root_home)

    explicit_root = _clean(env_data_root) or _clean(source.get("data_root"))
    explicit_root_path = (
        Path(explicit_root).expanduser() if explicit_root else None
    )
    # 安装器会无条件把所选数据根写入 paths.data_root（默认即 ~/.toxlib）；
    # 显式写成默认根不等于用户主动切换，旧 ~/.toxlocal 仍需兼容回退。
    is_default_root = explicit_root_path is None or _same_path(
        explicit_root_path, default_root
    )
    # Mac 既有 installer.json 的旧默认 data_dir=~/.toxlocal 被写回 data_root 时，
    # 它是「旧数据根本身」，不是新布局下的 ~/.toxlocal/state。
    is_legacy_root = explicit_root_path is not None and _same_path(
        explicit_root_path, legacy_root
    )
    if is_legacy_root:
        root = legacy_root
    elif explicit_root_path is not None:
        root = explicit_root_path
    else:
        root = default_root

    legacy_active = (
        legacy_fs
        and is_default_root
        and not is_legacy_root
        and legacy_root.exists()
    )

    def has_legacy_fallback(new_path: Path, legacy_path: Path) -> bool:
        return (
            legacy_active
            and not _same_path(new_path, legacy_path)
            and not _has_content(new_path)
            and legacy_path.exists()
        )

    # 显式 state_home（含 TOXLIB_UI_HOME 环境变量）优先于数据根派生。
    explicit_state = _clean(env_state_home) or _clean(source.get("state_home"))
    explicit_state_path = (
        Path(explicit_state).expanduser() if explicit_state else None
    )
    if explicit_state_path is not None:
        state = explicit_state_path
    elif is_legacy_root:
        state = legacy_root
    else:
        candidate = state_dir(root)
        state = (
            legacy_root
            if has_legacy_fallback(candidate, legacy_root)
            else candidate
        )

    # cache：显式 cache_home > 数据根派生 > 旧数据根缓存兼容 > 默认根缓存。
    explicit_cache = _clean(source.get("cache_home"))
    if explicit_cache:
        cache = Path(explicit_cache).expanduser()
    elif is_legacy_root:
        cache = cache_dir(root)
    else:
        candidate = cache_dir(root)
        legacy_cache = cache_dir(legacy_root)
        cache = (
            legacy_cache
            if has_legacy_fallback(candidate, legacy_cache)
            else candidate
        )

    # r_portable：显式 state_home 最高优先（沿用旧布局 state_home/r_portable），
    # 不被安装器写入的默认 data_root 压过；旧 ~/.toxlocal/r_portable 只做兼容。
    if explicit_state_path is not None:
        r_portable = explicit_state_path / SUB_R_PORTABLE
    elif is_legacy_root:
        r_portable = r_portable_dir(root)
    else:
        candidate = r_portable_dir(root)
        legacy_r = r_portable_dir(legacy_root)
        r_portable = (
            legacy_r if has_legacy_fallback(candidate, legacy_r) else candidate
        )

    skill_source = skill_source_dir(root)
    return {
        "data_root": root,
        "state_home": state,
        "cache_home": cache,
        "r_portable": r_portable,
        "skill_source": skill_source,
    }


def r_portable_candidates(
    paths: Optional[Mapping[str, Any]] = None,
    *,
    home: Optional[Path] = None,
    env_data_root: Optional[str] = None,
    env_state_home: Optional[str] = None,
) -> list[Path]:
    """R 运行时（r_portable）候选目录，按优先级去重。

    显式 state_home 布局（state_home/r_portable）优先；其后是新数据根、旧
    ~/.toxlocal 与 state_home 兜底。
    """
    resolved = resolve_data_paths(
        paths,
        home=home,
        env_data_root=env_data_root,
        env_state_home=env_state_home,
    )
    root_home = _home(home)
    ordered = [
        resolved["r_portable"],
        r_portable_dir(resolved["data_root"]),
        r_portable_dir(legacy_data_root(root_home)),
        resolved["state_home"] / SUB_R_PORTABLE,
    ]
    result: list[Path] = []
    seen: set[str] = set()
    for item in ordered:
        key = os.path.normcase(str(item))
        if key not in seen:
            seen.add(key)
            result.append(item)
    return result


__all__ = [
    "DATA_ROOT_DIRNAME",
    "LEGACY_DATA_ROOT_DIRNAME",
    "DATA_ROOT_ENV",
    "SUB_STATE",
    "SUB_CACHE",
    "SUB_R_PORTABLE",
    "SUB_SKILL_SOURCE",
    "SKILL_SOURCE_LEAF",
    "default_data_root",
    "legacy_data_root",
    "state_dir",
    "cache_dir",
    "r_portable_dir",
    "skill_source_dir",
    "installer_config_path",
    "resolve_data_paths",
    "r_portable_candidates",
]
