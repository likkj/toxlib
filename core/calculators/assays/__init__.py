"""比色法检测项目插件包：导入 5 个模块即触发 ``register_assay``。

聚合模块只负责**触发注册**，不持有任何 assay 数据；每个检测项自己的口径全在
``bca.py`` / ``mda.py`` / ``sod.py`` / ``gpx.py`` / ``cat.py`` 里（自包含）。
新增检测项 = 新增一个同形状模块 + 在这里加一行 import。

导入顺序即检测项的规范顺序。
"""

from __future__ import annotations

from . import bca  # noqa: F401  # 导入即注册；顺序即规范顺序
from . import mda  # noqa: F401
from . import sod  # noqa: F401
from . import gpx  # noqa: F401
from . import cat  # noqa: F401

# 定量计算（b-740）：纯函数，不注册、不依赖宿主；单独 import 以免影响描述符自包含。
# ``alignment`` 依赖 ``core.calculators.plate.model`` → ``core.design.objects``，
# 而 objects 又会在运行期 import 本包（``ensure_builtin_assays``），故**不在这里**
# 导入它——按需 ``from core.calculators.assays.alignment import align_plates``。
from . import antioxidant  # noqa: F401

__all__ = ["bca", "mda", "sod", "gpx", "cat", "antioxidant"]
