"""导出适配层（b-585）：具体格式名只出现在这里，``core/`` 不感知。"""

from .record_xlsx import (
    XLSX_MEDIA_TYPE,
    build_record_workbook,
    series_names,
    sheet_name,
    write_record_xlsx,
)

__all__ = [
    "XLSX_MEDIA_TYPE",
    "build_record_workbook",
    "series_names",
    "sheet_name",
    "write_record_xlsx",
]
