"""分析依赖导入前的平台兼容修正（b-596）。

部分 Windows 机器上 ``platform.machine()`` 会卡在 WMI 查询（``platform.py`` 的
``_wmi_query``）；pandas 在导入期调用它，于是 ``import pandas`` / scikit-posthocs /
statsmodels 全部挂起。这里在导入重依赖之前**预填** uname 缓存：值仍是本机真实
平台（Windows / AMD64），只是跳过 WMI。非 Windows 或缓存已有值时不动。
"""

from __future__ import annotations

import platform
import sys


def seed_platform_cache() -> None:
    """在可能触发 WMI 的导入之前调用；幂等。"""
    if sys.platform != "win32":
        return
    if getattr(platform, "_uname_cache", None) is not None:
        return
    machine = "AMD64" if sys.maxsize > 2**32 else "x86"
    platform._uname_cache = platform.uname_result(  # type: ignore[attr-defined]
        "Windows", "", "", "", machine
    )


__all__ = ["seed_platform_cache"]
