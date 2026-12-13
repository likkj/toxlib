"""统计输入表的具体格式投影（阶段 2a · b-579）。

**职责**：把实验记录的通用长表（``group, series, value, unit, replicate,
sample, note``）投影成各外部工具的表形状（表头 + 行）。输入只有一套，
不为每个目标工具另建输入；投影是**单向纯函数**，不反解析、不写文件、不做统计。

**边界**：

- 本包在 ``core/*/adapters/`` 下，是原则 1 允许写**具体格式名**的落点；
- ``core/presentation/stats_input.py`` 负责规范构造与描述，不出现格式名；
- 本包只依赖 core（``core.design.experiment_record``、``core.calculators.qpcr``），
  不 import 顶层 ``adapters/``、不 import 第三方库；
- 表头出处见各模块 docstring 的〔事实〕标注（b-554 调查的代码行）。

**toxfig 侧待新增**：qPCR A（``series,x,y``）与 B（``行,1..12``）在 toxfig
现有 TYPES 里没有对应 shape；本包先产出，不等于 toxfig 现在能吃。
"""

from .qpcr_tables import (
    A_HEADER,
    B_HEADER,
    C_HEADER,
    TOXFIG_PENDING_SHAPES,
    project_qpcr_a,
    project_qpcr_b,
    project_qpcr_c,
)
from .sci_figure_tables import (
    SCI_FIGURE_SHAPES,
    project_bar_with_points,
    project_scatter_groups,
)
from .toxfig_tables import (
    ANALYSIS_TABLE_LABELS,
    ANALYSIS_TABLE_SHAPES,
    SPSS_ANALYSIS_KINDS,
    TOXFIG_SHAPES,
    analysis_table_options,
    project_analysis_table,
    project_grouped_grid,
    project_rm_grid,
    project_series_long,
    project_spss_long,
    project_wide,
    project_xy,
    project_xy_r3,
)

__all__ = [
    "A_HEADER",
    "ANALYSIS_TABLE_LABELS",
    "ANALYSIS_TABLE_SHAPES",
    "B_HEADER",
    "C_HEADER",
    "SCI_FIGURE_SHAPES",
    "SPSS_ANALYSIS_KINDS",
    "TOXFIG_PENDING_SHAPES",
    "TOXFIG_SHAPES",
    "analysis_table_options",
    "project_analysis_table",
    "project_bar_with_points",
    "project_grouped_grid",
    "project_qpcr_a",
    "project_qpcr_b",
    "project_qpcr_c",
    "project_rm_grid",
    "project_scatter_groups",
    "project_series_long",
    "project_spss_long",
    "project_wide",
    "project_xy",
    "project_xy_r3",
]
