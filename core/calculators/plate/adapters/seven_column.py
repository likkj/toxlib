"""板 → 7 列 CSV 的单向投影（08 §6 / D-08 约束 1–2）。

纯函数、无 I/O：``project_rows`` 返回按表头顺序排列的 7 列字符串行，
``render_csv`` 返回 UTF-8 无 BOM 的 CSV 文本（行尾 LF）。

- 表头逐字：``孔位,组别,基因,稀释度,重复,类型,备注``；
- 行序 A→H、同行 1→12；空孔不出行；
- 单层组（旧板）：``组别 = group.name``，``重复 = BoardView.replicate_index``（D-25）；
- 两层组（b-384）：``组别 = alias-bio``（如 ``BC-1``），``重复 = tech``（整数）；
  旧板没有两层字段，输出逐字不变。
"""

from __future__ import annotations

from typing import Any, Optional

from ..ports import BoardView
from .registry import ExportFormat

HEADER = ("孔位", "组别", "基因", "稀释度", "重复", "类型", "备注")


def _fmt_number(value: Optional[float]) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def project_rows(board: BoardView) -> list[list[str]]:
    """板对象 → 7 列行（不含表头）。"""
    rows: list[list[str]] = []
    for row in range(board.rows()):
        for col in range(board.cols()):
            cell = board.well(row, col)
            if cell is None:
                continue
            group = board.group_of(cell.well)
            roles = (
                board.replicate_roles(cell.well)
                if hasattr(board, "replicate_roles")
                else None
            )
            if group is not None and roles is not None:
                bio_index, tech_index = roles
                group_label = f"{group.alias or group.name}-{bio_index}"
                repeat = str(tech_index)
            else:
                group_label = group.name if group is not None else ""
                repeat_index = board.replicate_index(cell.well)
                repeat = str(repeat_index) if repeat_index is not None else ""
            well_type = cell.well_type or (group.type if group is not None else None)
            gene = cell.gene or ""
            if not gene and group is not None:
                # b-401：某一位被注释为「基因 / 基因名」时，自动把该组这一位的取值填进基因列。
                index = (
                    board.gene_segment_index()
                    if hasattr(board, "gene_segment_index")
                    else None
                )
                if index is not None and hasattr(board, "prefix_segment"):
                    gene = board.prefix_segment(cell.well, index) or ""
            rows.append(
                [
                    cell.well,
                    group_label,
                    gene,
                    _fmt_number(cell.dilution),
                    repeat,
                    well_type or "",
                    cell.note or "",
                ]
            )
    return rows


def _escape(value: str) -> str:
    if any(char in value for char in ',"\r\n'):
        return '"' + value.replace('"', '""') + '"'
    return value


def render_csv(board: BoardView) -> str:
    """表头 + 数据行的 CSV 文本（行尾 LF，末尾换行）。"""
    lines = [",".join(HEADER)]
    lines.extend(",".join(_escape(value) for value in row) for row in project_rows(board))
    return "\n".join(lines) + "\n"


class SevenColumnExporter:
    """7 列 CSV 的注册式导出器（b-397 扩展位 ②）。

    ``subject`` 可以是 ``BoardView`` 或 ``Plate``；后者包成 ``PlateBoard``。
    延迟 import 避免 ``model`` 在注册表加载时被连带导入。
    """

    format = ExportFormat(
        name="seven_column",
        suffix=".csv",
        media_type="text/csv; charset=utf-8",
    )

    def render(self, subject: Any) -> bytes:
        if hasattr(subject, "rows") and hasattr(subject, "well"):
            board = subject
        else:
            from ..model import PlateBoard

            board = PlateBoard(subject)
        return render_csv(board).encode("utf-8")
