"""``python -m adapters.cli`` 的入口。"""

from __future__ import annotations

import sys

# b-1220：启动自愈必须早于 from .app import main（防旧字节码遮蔽与旧 CLI shim）；
# 开发态 / 无 installer.json 时 no-op，失败不阻断。
try:
    from adapters import updater as _startup_updater

    _startup_updater.repair_install_on_startup()
except Exception:
    pass

from .app import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
