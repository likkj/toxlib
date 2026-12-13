"""默认宿主实现：按 ``sys.platform`` 选一个模块并注册为 ``HOST_KEY``。

导入本包即完成注册（服务层与测试都靠这一点）。不做自动扫描：平台只有三个。
"""

from __future__ import annotations

import sys

from core.design.host import HOST_KEY, register_host

if sys.platform == "darwin":
    from . import macos as _impl
elif sys.platform.startswith("win"):
    from . import windows as _impl
else:
    from . import linux as _impl

register_host(HOST_KEY, _impl.FileDialog(), _impl.Reveal(), _impl.Trash())

__all__ = []
