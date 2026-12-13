"""``core.calculators.plate.adapters``：板对象的单向导出投影 + 导出台账。

导入本包时把内置的 7 列 CSV 导出器注册进 ``registry``；新增格式在实现模块里
调用 ``register_exporter`` 即可，不需要改本文件的分发逻辑。
"""

from core.calculators.plate.adapters import seven_column as _seven_column
from core.calculators.plate.adapters.registry import (
    BoardExporter,
    ExportFormat,
    UnknownExporter,
    export_plate,
    get_exporter,
    register_exporter,
    registered_formats,
)
from core.calculators.plate.adapters.seven_column import (
    HEADER,
    project_rows,
    render_csv,
)

register_exporter(_seven_column.SevenColumnExporter())

__all__ = [
    "HEADER",
    "project_rows",
    "render_csv",
    "BoardExporter",
    "ExportFormat",
    "UnknownExporter",
    "register_exporter",
    "registered_formats",
    "get_exporter",
    "export_plate",
]
