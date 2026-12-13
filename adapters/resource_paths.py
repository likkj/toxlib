"""冻结感知的资源定位（b-596）。

开发态与 PyInstaller 打包态的目录基准不同：

- 开发态：``bundle_root()`` = 仓库根（``adapters/resource_paths.py`` → parents[1]）；
- 冻结态：随包数据（``plugins/``、``core/rules/``、``adapters/ui/web/``、labels /
  commands）由 ``--add-data`` 放进 PyInstaller 的 ``_MEIPASS``（onedir 下就是
  ``_internal/``），``bundle_root()`` 指向 ``sys._MEIPASS``；
- **``r_portable/`` 不进依赖目录**，它和 ``toxlib.exe`` 同级，所以单独用
  ``executable_dir()``（``Path(sys.executable).parent``）。

原来各处的 ``Path(__file__).resolve().parents[N]`` 在冻结后指到 ``_internal``，
``plugins/`` 与 R 都找不到；统一改用本模块。
"""

from __future__ import annotations

import sys
from pathlib import Path


def is_frozen() -> bool:
    """是否运行在 PyInstaller（或兼容的冻结器）里。

    PyInstaller 在入口脚本执行前设置 ``sys.frozen = True`` 并给出 ``sys._MEIPASS``；
    开发态两者都不存在。
    """
    return bool(getattr(sys, "frozen", False))


def bundle_root() -> Path:
    """随包静态数据的根：冻结态 ``_MEIPASS``，开发态仓库根。"""
    if is_frozen():
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass)
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def executable_dir() -> Path:
    """可执行文件所在目录；``r_portable/`` 相对它定位，不相对 ``_MEIPASS``。"""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return bundle_root()


def resource_path(*parts: str) -> Path:
    """随包静态数据路径（``bundle_root() / parts...``）。"""
    return bundle_root().joinpath(*parts)


__all__ = ["is_frozen", "bundle_root", "executable_dir", "resource_path"]
