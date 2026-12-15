"""工具版本与宿主接口版本的**唯一来源**（b-532 / P6a）。

P6a 之前 ``"toxlib 0.1.0"`` 在 ``adapters/cli/app.py`` / ``adapters/run_publish.py`` /
``adapters/ui/server.py`` 各写一份字面量。插件 manifest 需要声明 ``host_api_version``
并与宿主比对 MAJOR，所以这里收敛成一份：三个出口 import 本模块，不再各写字面量。

版本口径：

- ``TOOL_VERSION_NUMBER``：SemVer，来自 ``pyproject.toml`` 的 ``version``；
- ``TOOL_VERSION``：对外展示串（``"toxlib " + 版本号``），沿用既有格式；
- ``HOST_API_VERSION``：插件可用的宿主接口版本。P6a 起与工具版本同号，
  插件 manifest 的 ``host_api_version`` 只要 MAJOR 相同即可加载。

改版本 = 只改这里（与 ``pyproject.toml`` 保持一致，两者不同步时以本文件的
``TOOL_VERSION_NUMBER`` 为准，因为插件校验读的是运行期代码）。
"""

from __future__ import annotations

TOOL_VERSION_NUMBER = "1.2.3"
TOOL_VERSION = f"toxlib {TOOL_VERSION_NUMBER}"

#: 插件 manifest 的 ``host_api_version`` 与它比 MAJOR。
HOST_API_VERSION = TOOL_VERSION_NUMBER

__all__ = ["TOOL_VERSION", "TOOL_VERSION_NUMBER", "HOST_API_VERSION"]
