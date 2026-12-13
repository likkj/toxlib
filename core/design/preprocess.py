"""实验记录的变量（记录级常量）与多表公式求值（b-836 / b-844 · F5）。

一条记录可以有 N 张表（N ≥ 1），每张表都有自己的主指标（``series``）；变量是
同一条记录内**跨组共享**的数值常量。公式把原始值按格算成派生值，**在分析时
重算、不落盘**（用户 2026-12-08 拍板）。

公式语法（本模块是唯一真源）
---------------------------
- **本表相对引用**：``值``、``表<本表号>.值`` 或**本表的主指标名**（例如
  ``剩余量``），都指「当前 (组, 重复) 格的原始值」。
- **跨表相对（一一对应）**：``表N.值``（N ≠ 本表号）指**另一张表里同 (组, 重复)
  的格子**——这正是用户说的「表之间的数据处理是每个单元格一一对应的」。
- **绝对引用**：``表N.<组编号>.<重复序号>``，例如 ``表2.Env-L.3``。组编号取
  记录里 ``group`` 的前导 token（``Env-L`` / ``Env-L 低剂量`` 都认 ``Env-L``）。
- **变量**：直接写变量名（中英文、数字、下划线，不以数字开头）。
- **运算**：``+ - * / **``、括号、一元正负；仅此而已。

公式属于某一张表（``formulas[].table``，缺省 ``1``）；派生格按该表主指标的
每个 (组, 重复) 格套用。表按 1..N 编号，表名（指标名）只作显示，不参与解析。

求值安全边界（不许简化）
------------------------
- 只用 stdlib ``ast`` 解析后**自己遍历**求值，**不用** ``eval`` / ``exec`` / ``compile``；
- 白名单节点见 ``_ALLOWED_NODE_TYPES``；白名单外一律 ``FormulaError``；
- 表达式长度 ≤ ``MAX_EXPRESSION_LENGTH``、AST 节点 ≤ ``MAX_AST_NODES``、
  深度 ≤ ``MAX_AST_DEPTH``；
- 除零、未知变量、空格子、非有限结果都报可读错误 / 明确跳过，不静默给 0 或 inf。
"""

from __future__ import annotations

import ast
import math
import re
from typing import Any, Iterable, Optional

from core.design.experiment_record import normalize_rows

#: 表达式长度上限（字符）。
MAX_EXPRESSION_LENGTH = 500
#: AST 节点上限（含 Expression 根）。
MAX_AST_NODES = 200
#: AST 深度上限（根算 1）。
MAX_AST_DEPTH = 40
#: 派生行在 ``note`` 列的机器可读标记（用户备注不会以它开头）。
DERIVED_NOTE = "derived"
#: 本批唯一的表序号；多表批次扩展这里即可。
PRIMARY_TABLE_NUMBER = 1
#: 引用占位符前缀。变量名里出现同名前缀时会在构造时换一个前缀（见
#: ``_choose_ref_prefix``），所以任何合法变量名都不会撞上引用占位符。
_REF_PREFIX_BASE = "__b836_ref_"
#: 变量占位符前缀（构造公式时把所有可替换的变量名换成它，用户名不再进入 ast）。
_VAR_PREFIX = "__b836_var_"
#: Python 字面量关键字不替换：``True`` / ``False`` / ``None`` 在公式里应被当成
#: 非法常量拒绝，而不是被同名变量「劫持」。其它关键字不替换时由 ast.parse 报语法错。
_LITERAL_KEYWORDS = frozenset({"True", "False", "None"})

#: 变量名：字母 / 下划线开头（中文按 Unicode 字母算），后续字母 / 数字 / 下划线。
VARIABLE_NAME_RE = re.compile(r"^[^\W\d]\w*$", re.UNICODE)
#: 变量名保留字：``值`` 是相对引用；``表N`` 是表限定。
_RESERVED_VARIABLE_RE = re.compile(r"^表\d+$")

_VALUE_RE = re.compile(r"(?<![\w])值(?![\w])")
_TABLE_REF_RE = re.compile(
    r"(?<![\w])表\s*(?P<table>\d+)\s*\.\s*"
    r"(?:值|(?P<group>[^\s.()+\*/^]+)\s*\.\s*(?P<rep>\d+))"
)
_IDENT_BOUNDARY = r"(?<![\w]){}(?![\w])"


class FormulaError(ValueError):
    """公式语法 / 求值错误；消息面向用户，可直接显示。"""


def _optional_text(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _optional_unit(value: Any) -> Optional[str]:
    """单位只作显示，不参与运算；空值归 ``None``。"""
    return _optional_text(value)


def _number(value: Any, what: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{what} 不能是布尔值")
    if value is None or (isinstance(value, str) and not value.strip()):
        raise ValueError(f"{what} 不能为空")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{what} 必须是数字：{value!r}") from None
    if not math.isfinite(number):
        raise ValueError(f"{what} 必须是有限数：{value!r}")
    return number


def normalize_variables(values: Any) -> list[dict[str, Any]]:
    """归一变量表：``[{name, value, unit}]``；同名报错，名字必须能当标识符。"""
    if values is None:
        return []
    if not isinstance(values, (list, tuple)):
        raise ValueError("variables 必须是数组")
    normalized: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, item in enumerate(values, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"variables[{index}] 必须是对象")
        unknown = sorted(set(item) - {"name", "value", "unit"})
        if unknown:
            raise ValueError(
                f"variables[{index}] 含未知字段：{', '.join(unknown)}；"
                "可用：name, value, unit"
            )
        name = _optional_text(item.get("name"))
        if name is None:
            raise ValueError(f"variables[{index}].name 不能为空")
        if not VARIABLE_NAME_RE.fullmatch(name):
            raise ValueError(
                f"variables[{index}].name 只能中英文 / 数字 / 下划线且不以数字开头：{name!r}"
            )
        if name == "值" or _RESERVED_VARIABLE_RE.fullmatch(name):
            raise ValueError(f"variables[{index}].name 是公式保留字：{name!r}")
        if name in seen:
            raise ValueError(f"变量名重复：{name!r}")
        seen.add(name)
        normalized.append(
            {
                "name": name,
                "value": _number(item.get("value"), f"variables[{index}].value"),
                "unit": _optional_unit(item.get("unit")),
            }
        )
    return normalized


def normalize_formulas(values: Any) -> list[dict[str, Any]]:
    """归一公式表：``[{name, expression, unit, table}]``。

    ``table``（b-844）是公式所属的表号（从 1 起，缺省 1）；派生名同一记录内唯一。
    """
    if values is None:
        return []
    if not isinstance(values, (list, tuple)):
        raise ValueError("formulas 必须是数组")
    normalized: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, item in enumerate(values, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"formulas[{index}] 必须是对象")
        unknown = sorted(set(item) - {"name", "expression", "unit", "table"})
        if unknown:
            raise ValueError(
                f"formulas[{index}] 含未知字段：{', '.join(unknown)}；"
                "可用：name, expression, unit, table"
            )
        name = _optional_text(item.get("name"))
        if name is None:
            raise ValueError(f"formulas[{index}].name 不能为空")
        expression = _optional_text(item.get("expression"))
        if expression is None:
            raise ValueError(f"formulas[{index}].expression 不能为空")
        table = item.get("table", PRIMARY_TABLE_NUMBER)
        if isinstance(table, bool):
            raise ValueError(f"formulas[{index}].table 必须是表号")
        try:
            table_no = int(table)
        except (TypeError, ValueError):
            raise ValueError(f"formulas[{index}].table 必须是表号：{table!r}") from None
        if table_no < 1:
            raise ValueError(f"formulas[{index}].table 从 1 开始：{table_no}")
        if name in seen:
            raise ValueError(f"派生名重复：{name!r}")
        seen.add(name)
        normalized.append(
            {
                "name": name,
                "expression": expression,
                "unit": _optional_unit(item.get("unit")),
                "table": table_no,
            }
        )
    return normalized


def primary_series(rows: Iterable[dict[str, Any]]) -> Optional[str]:
    """一张表的主指标：长表里**首次出现**的 series 名。"""
    for row in rows:
        name = _optional_text(row.get("series"))
        if name:
            return name
    return None


def normalize_table_map(tables: Any) -> dict[int, list[dict[str, Any]]]:
    """把 ``tables`` 归一成 ``{表号: rows}``（b-844）。

    接受三种形状，向后兼容 b-836 的「一张表」调用：

    - ``{1: rows, 2: rows}``：记录 / 服务端内部口径；
    - ``[[row, ...], [row, ...]]``：按顺序编号，表号从 1 起；
    - ``[row, ...]``（单表 rows）：等价于 ``{1: rows}``。

    ``[{name?, series?, rows: [...]}]``（UI / 存储载荷形状）也接受，按顺序编号。
    """
    if tables is None:
        return {}
    if isinstance(tables, dict):
        result: dict[int, list[dict[str, Any]]] = {}
        for key, rows in tables.items():
            try:
                index = int(key)
            except (TypeError, ValueError):
                raise ValueError(f"表号必须是整数：{key!r}") from None
            if index < 1:
                raise ValueError(f"表号必须从 1 开始：{index}")
            if index in result:
                raise ValueError(f"表号重复：{index}")
            result[index] = normalize_rows(rows)
        return result
    if isinstance(tables, (list, tuple)):
        items = list(tables)
        if not items:
            return {PRIMARY_TABLE_NUMBER: []}
        if all(isinstance(item, dict) and "rows" in item for item in items):
            return {
                index: normalize_rows(item.get("rows"))
                for index, item in enumerate(items, start=1)
            }
        if all(not isinstance(item, dict) for item in items):
            if all(isinstance(item, (list, tuple)) for item in items):
                return {
                    index: normalize_rows(rows)
                    for index, rows in enumerate(items, start=1)
                }
            raise ValueError("tables 必须是表行数组或表数组")
        # 单表 rows：元素是数据行（含 group / series / value）。
        return {PRIMARY_TABLE_NUMBER: normalize_rows(items)}
    raise ValueError("tables 形状不支持")


def is_derived_row(row: dict[str, Any]) -> bool:
    """派生行识别：``note`` 列是机器可读标记 ``derived``。"""
    return str(row.get("note") or "").strip() == DERIVED_NOTE


def _choose_ref_prefix(variable_names: set[str]) -> str:
    """选一个不与任何变量名前缀冲突的引用占位符前缀。

    变量名允许 ``__b836_ref_0__`` 这种形态，所以固定前缀不够；这里逐次加前导
    下划线，直到没有变量名以它开头。变量名有限，循环必然终止。换前缀后所有
    引用占位符都不可能是用户变量名，后续变量替换也不会误伤它们。
    """
    prefix = _REF_PREFIX_BASE
    while any(name.startswith(prefix) for name in variable_names):
        prefix = "_" + prefix
    return prefix


class _Prepared:
    """一条已替换引用占位符、通过白名单校验的公式。"""

    def __init__(
        self,
        expression: str,
        primary: Optional[str],
        variable_names: set[str],
        own_table: int = PRIMARY_TABLE_NUMBER,
    ) -> None:
        self.own_table = own_table
        self.variable_names = variable_names
        self.ref_prefix = _choose_ref_prefix(variable_names)
        # 变量也换成占位符：用户写的标识符（包括 __b836_ref_0__ 这类）不再直接
        # 进入 ast，彻底消除「变量名与内部引用占位符同名」的误解析。
        substitutable = sorted(
            (name for name in variable_names if name not in _LITERAL_KEYWORDS),
            key=len,
            reverse=True,
        )
        self.variable_placeholders: dict[str, str] = {}
        self.variable_display: dict[str, str] = {}
        for index, name in enumerate(substitutable):
            placeholder = f"{_VAR_PREFIX}{index}__"
            self.variable_placeholders[name] = placeholder
            self.variable_display[placeholder] = name
        self.variable_pattern = (
            re.compile(
                r"(?<![\w])("
                + "|".join(re.escape(name) for name in substitutable)
                + r")(?![\w])"
            )
            if substitutable
            else None
        )
        self.specs: list[tuple[str, int, str, int]] = []
        prepared = self._substitute(expression, primary)
        self.uses_own_relative = any(
            spec[0] == "relative" and spec[1] == own_table for spec in self.specs
        )
        # 表达式引用的全部表号（含本表）；写前校验据此拒绝悬空引用。
        self.referenced_tables = sorted({spec[1] for spec in self.specs})
        try:
            tree = ast.parse(prepared, mode="eval")
        except SyntaxError as exc:
            raise FormulaError(f"公式语法错误：{exc.msg}") from None
        _check_tree(tree)
        self.body = tree.body

    # -- 引用替换 ------------------------------------------------------ #
    def _placeholder(self, spec: tuple[str, int, str, int]) -> str:
        index = len(self.specs)
        self.specs.append(spec)
        return f"{self.ref_prefix}{index}__"

    def _substitute(self, expression: str, primary: Optional[str]) -> str:
        text = expression.strip()
        if not text:
            raise FormulaError("公式表达式不能为空")
        if len(text) > MAX_EXPRESSION_LENGTH:
            raise FormulaError(
                f"公式太长（{len(text)} 字符，上限 {MAX_EXPRESSION_LENGTH}）"
            )

        def table_repl(match: re.Match[str]) -> str:
            table = int(match.group("table"))
            group = match.group("group")
            if group is None:
                return self._placeholder(("relative", table, "", 0))
            return self._placeholder(("cell", table, group, int(match.group("rep"))))

        text = _TABLE_REF_RE.sub(table_repl, text)
        text = _VALUE_RE.sub(
            lambda _m: self._placeholder(("relative", self.own_table, "", 0)),
            text,
        )
        if primary and primary != "值":
            pattern = _IDENT_BOUNDARY.format(re.escape(primary))
            text = re.sub(
                pattern,
                lambda _m: self._placeholder(
                    ("relative", self.own_table, "", 0)
                ),
                text,
            )
        # 引用先换成 (动态前缀) 占位符，再一次性替换变量名；两者命名空间不相交。
        if self.variable_pattern is not None:
            text = self.variable_pattern.sub(
                lambda match: self.variable_placeholders[match.group(1)], text
            )
        return text

    # -- 求值 ---------------------------------------------------------- #
    def evaluate(
        self,
        cell: Optional[dict[str, Any]],
        tables: Any,
        variables: dict[str, float],
        fallbacks: Optional[list[tuple[int, str, str, int]]] = None,
    ) -> float:
        # 兼容 b-837 等直接调用私有 API 的脚本：``evaluate(current, cells, vars)``
        # （单表、cells 是 list）。新调用是 ``evaluate(cell_dict, {表号: rows}, vars)``。
        if isinstance(tables, (list, tuple)):
            current = cell
            cells = list(tables)
            cell = {"group": None, "replicate": None, "value": current}
            tables = {self.own_table: cells}
        substituted = {
            placeholder: float(variables[name])
            for name, placeholder in self.variable_placeholders.items()
            if name in variables
        }
        try:
            return _eval(
                self.body,
                self.specs,
                cell,
                self.own_table,
                tables,
                substituted,
                self.ref_prefix,
                self.variable_display,
                fallbacks,
            )
        except FormulaError:
            raise
        except ZeroDivisionError:
            raise FormulaError("除数为 0") from None
        except OverflowError:
            raise FormulaError("数值溢出（结果太大）") from None
        except RecursionError:
            raise FormulaError(f"公式嵌套过深（超过 {MAX_AST_DEPTH} 层）") from None
        except (TypeError, ValueError, ArithmeticError):
            raise FormulaError("数值无法计算（类型或算术错误）") from None


def _check_tree(tree: ast.AST) -> None:
    """白名单 + 节点数 / 深度上限。"""
    allowed = (
        ast.Expression,
        ast.BinOp,
        ast.UnaryOp,
        ast.Constant,
        ast.Name,
        ast.Load,
        ast.Add,
        ast.Sub,
        ast.Mult,
        ast.Div,
        ast.Pow,
        ast.UAdd,
        ast.USub,
    )
    count = 0
    stack: list[tuple[ast.AST, int]] = [(tree, 1)]
    while stack:
        node, depth = stack.pop()
        count += 1
        if count > MAX_AST_NODES:
            raise FormulaError(f"公式过于复杂（节点超过 {MAX_AST_NODES}）")
        if depth > MAX_AST_DEPTH:
            raise FormulaError(f"公式嵌套过深（超过 {MAX_AST_DEPTH} 层）")
        if not isinstance(node, allowed):
            raise FormulaError(f"公式含不允许的语法：{type(node).__name__}")
        for child in ast.iter_child_nodes(node):
            stack.append((child, depth + 1))


def _table_missing(table: int, tables: dict[int, list[dict[str, Any]]]) -> FormulaError:
    return FormulaError(f"第 {table} 张表不存在（本记录有 {len(tables)} 张表）")


def _cell_value(
    rows: list[dict[str, Any]], table: int, group: Any, rep: Any, label: str
) -> float:
    cell = _find_cell(rows, group, rep)
    if cell is None:
        raise FormulaError(f"第 {table} 张表找不到格子：{label}")
    value = cell.get("value")
    if value is None:
        raise FormulaError(f"第 {table} 张表 {label} 的格子为空")
    return float(value)


def _eval(
    node: ast.AST,
    specs: list[tuple[str, int, str, int]],
    cell: Optional[dict[str, Any]],
    own_table: int,
    tables: dict[int, list[dict[str, Any]]],
    variables: dict[str, float],
    ref_prefix: str,
    variable_display: dict[str, str],
    fallbacks: Optional[list[tuple[int, str, str, int]]] = None,
) -> float:
    if isinstance(node, ast.Constant):
        value = node.value
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise FormulaError("公式里只能出现数字")
        return float(value)
    if isinstance(node, ast.Name):
        name = node.id
        if name.startswith(ref_prefix) and name.endswith("__"):
            try:
                spec = specs[int(name[len(ref_prefix) : -2])]
            except (ValueError, IndexError):
                raise FormulaError(f"未知引用：{name}") from None
            kind, table, group, rep = spec
            rows = tables.get(table)
            if rows is None:
                raise _table_missing(table, tables)
            if kind == "relative":
                if table == own_table:
                    current = None if cell is None else cell.get("value")
                    if current is None:
                        raise FormulaError("当前格没有原始值")
                    return float(current)
                # 跨表相对（一一对应）：另一张表里同 (组, 重复) 的格子。
                if cell is None:
                    raise FormulaError("当前格没有定位信息，无法跨表对齐")
                cell_group = cell.get("group")
                cell_rep = cell.get("replicate")
                label = f"组 {cell_group or '—'} 重复 {cell_rep or '—'}"
                if _group_present(rows, cell_group):
                    return _cell_value(rows, table, cell_group, cell_rep, label)
                # 组名在目标表里对不上 → 按**列序号**回退（b-846 拍板）：
                # 源表当前组的列序号 → 目标表的同序号列。这是最后手段，
                # 必须记进 warnings，否则两张语义不同的表会静默算出无意义的数。
                source_groups = _series_groups(tables[own_table])
                target_groups = _series_groups(rows)
                column = _group_column(source_groups, cell_group)
                if column < 1:
                    raise FormulaError(
                        f"表 {own_table} 里定位不到组 {cell_group or '—'} 的列序号，无法按列对齐"
                    )
                if column > len(target_groups):
                    raise FormulaError(
                        f"表 {table} 按列序号对齐后找不到第 {column} 列"
                        f"（该表只有 {len(target_groups)} 列）：找不到格子"
                    )
                aligned_group = target_groups[column - 1]
                value = _cell_value(
                    rows,
                    table,
                    aligned_group,
                    cell_rep,
                    f"按列序号第 {column} 列（组 {aligned_group}）重复 {cell_rep or '—'}",
                )
                if fallbacks is not None:
                    fallbacks.append(
                        (table, str(cell_group or ""), aligned_group, column)
                    )
                return value
            label = f"组 {group} 重复 {rep}"
            return _cell_value(rows, table, group, rep, label)
        if name in variables:
            return float(variables[name])
        raise FormulaError(f"未知变量：{variable_display.get(name, name)}")
    if isinstance(node, ast.UnaryOp):
        operand = _eval(
            node.operand, specs, cell, own_table, tables, variables, ref_prefix,
            variable_display, fallbacks,
        )
        if isinstance(node.op, ast.USub):
            return -operand
        if isinstance(node.op, ast.UAdd):
            return +operand
        raise FormulaError("不支持的运算符")
    if isinstance(node, ast.BinOp):
        left = _eval(
            node.left, specs, cell, own_table, tables, variables, ref_prefix,
            variable_display, fallbacks,
        )
        right = _eval(
            node.right, specs, cell, own_table, tables, variables, ref_prefix,
            variable_display, fallbacks,
        )
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if isinstance(node.op, ast.Div):
            if right == 0:
                raise FormulaError("除数为 0")
            return left / right
        if isinstance(node.op, ast.Pow):
            try:
                result = left**right
            except ZeroDivisionError:
                raise FormulaError("0 的负数次幂没有意义（除数为 0）") from None
            except (OverflowError, ValueError, ArithmeticError):
                raise FormulaError("幂运算溢出或无法计算") from None
            if isinstance(result, complex):
                raise FormulaError("幂运算结果不是实数")
            return float(result)
        raise FormulaError("不支持的运算符")
    raise FormulaError(f"公式含不允许的语法：{type(node).__name__}")


def _group_key(value: Any) -> str:
    text = str(value or "").strip()
    return text.split()[0] if text else ""


def _series_groups(rows: list[dict[str, Any]]) -> list[str]:
    """一张表的列顺序：主指标行里**首次出现**的组名（1-based 列号 = 下标 + 1）。"""
    primary = primary_series(rows)
    groups: list[str] = []
    for row in rows:
        if primary is not None and str(row.get("series") or "").strip() != primary:
            continue
        group = str(row.get("group") or "").strip()
        if group and group not in groups:
            groups.append(group)
    return groups


def _group_column(groups: list[str], group: Any) -> int:
    """``group`` 在 ``groups`` 里的列序号（1-based）；找不到返回 0。

    先按完整组名，再按前导 token（``Env-L 低剂量`` 认 ``Env-L``）——与
    ``_find_cell`` 的组匹配口径一致。
    """
    wanted = str(group or "").strip()
    if not wanted:
        return 0
    for index, name in enumerate(groups):
        if name == wanted:
            return index + 1
    key = _group_key(wanted)
    for index, name in enumerate(groups):
        if _group_key(name) == key:
            return index + 1
    return 0


def _group_present(rows: list[dict[str, Any]], group: Any) -> bool:
    """目标表里**有没有这个组名**（不看重复号）——决定要不要按列序号回退。"""
    wanted = str(group or "").strip()
    if not wanted:
        return False
    for row in rows:
        name = str(row.get("group") or "")
        if name == wanted or _group_key(name) == _group_key(wanted):
            return True
    return False


def _find_cell(
    cells: list[dict[str, Any]], group: Any, replicate: Any
) -> Optional[dict[str, Any]]:
    wanted_group = str(group or "").strip()
    for cell in cells:
        row_group = str(cell.get("group") or "")
        if row_group != wanted_group and _group_key(row_group) != wanted_group:
            continue
        if _replicate_matches(cell.get("replicate"), replicate):
            return cell
    return None


def _replicate_key(value: Any) -> str:
    text = str(value or "").strip()
    try:
        return str(int(float(text)))
    except ValueError:
        return text


def _replicate_matches(value: Any, wanted: Any) -> bool:
    if not str(value or "").strip():
        return False
    return _replicate_key(value) == _replicate_key(wanted)


def _check_names(
    tables: dict[int, list[dict[str, Any]]],
    variables: list[dict[str, Any]],
    formulas: list[dict[str, Any]],
) -> dict[int, str]:
    primaries: dict[int, str] = {}
    raw_series: set[str] = set()
    for index in sorted(tables):
        rows = tables[index]
        primary = primary_series(rows)
        if primary:
            primaries[index] = primary
        for row in rows:
            name = str(row.get("series") or "").strip()
            if name:
                raw_series.add(name)
    if not primaries:
        raise ValueError("记录没有数据行，无法按公式计算派生值")
    variable_names = {item["name"] for item in variables}
    clash = sorted(variable_names & set(primaries.values()))
    if clash:
        raise ValueError(f"变量名与表指标名重复：{clash[0]!r}")
    for formula in formulas:
        table = int(formula.get("table") or PRIMARY_TABLE_NUMBER)
        if table not in tables:
            raise ValueError(
                f"公式「{formula['name']}」引用了不存在的第 {table} 张表"
            )
        if table not in primaries:
            raise ValueError(
                f"第 {table} 张表没有数据行，无法按公式计算派生值"
            )
        name = formula["name"]
        if name in raw_series:
            raise ValueError(f"派生名与已有指标名重复：{name!r}")
        if name in variable_names:
            raise ValueError(f"派生名与变量名重复：{name!r}")
    return primaries


def validate_preprocess(
    tables: Any,
    variables: Any = None,
    formulas: Any = None,
) -> None:
    """保存前校验：归一 + 名字冲突 + 每条公式能解析（不求值）。

    ``tables`` 可以是单表 rows（b-836 形状）或 ``{表号: rows}``（多表）。
    """
    table_map = normalize_table_map(tables)
    variables = normalize_variables(variables)
    formulas = normalize_formulas(formulas)
    if not formulas:
        return
    primaries = _check_names(table_map, variables, formulas)
    names = {item["name"] for item in variables}
    for formula in formulas:
        own_table = int(formula.get("table") or PRIMARY_TABLE_NUMBER)
        prepared = _Prepared(formula["expression"], primaries[own_table], names, own_table)
        # b-844：写前就拒绝悬空引用（例如只有 1 张表却写 ``表2.值``），
        # 不落一条指向不存在的表的公式。
        missing = [t for t in prepared.referenced_tables if t not in table_map]
        if missing:
            raise ValueError(
                f"公式「{formula['name']}」引用了不存在的第 {missing[0]} 张表"
                f"（本记录有 {len(table_map)} 张表）"
            )


def compute_derived_rows(
    tables: Any,
    variables: Any = None,
    formulas: Any = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """按公式逐格算出派生行；返回 ``(派生行, 警告)``，不写任何文件。

    ``tables`` 可以是单表 rows（b-836 形状）或 ``{表号: rows}``（多表）。
    每条公式只在自己所属表的主指标格上套用；跨表引用（``表N.值`` / ``表N.组.重复``）
    从 ``tables[N]`` 取数。

    空单元格语义：**公式用到本表当前格而当前格为空时跳过该派生格并记一条警告**；
    公式若只引用变量 / 绝对格 / 另一张表的同格，则照常计算。绝对引用或跨表引用
    指向的空格 / 不存在的格一律报错（不猜 0）。
    """
    table_map = normalize_table_map(tables)
    variables = normalize_variables(variables)
    formulas = normalize_formulas(formulas)
    if not formulas:
        return [], []
    primaries = _check_names(table_map, variables, formulas)
    variable_values = {item["name"]: item["value"] for item in variables}
    derived: list[dict[str, Any]] = []
    warnings: list[str] = []
    for formula in formulas:
        own_table = int(formula.get("table") or PRIMARY_TABLE_NUMBER)
        rows = table_map[own_table]
        primary = primaries[own_table]
        cells = [
            row
            for row in rows
            if str(row.get("series") or "").strip() == primary
        ]
        prepared = _Prepared(
            formula["expression"], primary, set(variable_values), own_table
        )
        formula_fallbacks: list[tuple[int, str, str, int]] = []
        for cell in cells:
            group = str(cell.get("group") or "")
            replicate = str(cell.get("replicate") or "")
            if prepared.uses_own_relative and cell.get("value") is None:
                warnings.append(
                    f"公式「{formula['name']}」：表 {own_table} 组 {group or '—'} "
                    f"重复 {replicate or '—'} 没有原始值，已跳过"
                )
                continue
            fallbacks: list[tuple[int, str, str, int]] = []
            try:
                value = prepared.evaluate(
                    cell, table_map, variable_values, fallbacks
                )
            except FormulaError as exc:
                raise FormulaError(
                    f"公式「{formula['name']}」在表 {own_table} 组 "
                    f"{group or '—'} 重复 {replicate or '—'}：{exc}"
                ) from None
            formula_fallbacks.extend(fallbacks)
            if not math.isfinite(value):
                raise FormulaError(
                    f"公式「{formula['name']}」在表 {own_table} 组 "
                    f"{group or '—'} 重复 {replicate or '—'}：结果不是有限数"
                )
            # b-877：公式没填单位就留空，不再回退到源格单位（派生值不落盘，仅显示层）。
            unit = formula.get("unit") or None
            derived.append(
                {
                    "group": cell.get("group"),
                    "series": formula["name"],
                    "value": float(value),
                    "unit": unit,
                    "replicate": cell.get("replicate"),
                    "sample": cell.get("sample"),
                    "note": DERIVED_NOTE,
                }
            )
        if formula_fallbacks:
            # 组名对不上、按列序号对齐：必须让用户看得见（防静默误并）。
            pairs: list[str] = []
            for target_table, source_group, aligned_group, column in formula_fallbacks:
                text = (
                    f"表{target_table} 第 {column} 列"
                    f"（{source_group or '—'} → {aligned_group}）"
                )
                if text not in pairs:
                    pairs.append(text)
            warnings.append(
                f"公式「{formula['name']}」：{len(formula_fallbacks)} 处组名对不上，"
                f"已按列序号对齐（{('；'.join(pairs))}）"
            )
    return derived, warnings


__all__ = [
    "MAX_EXPRESSION_LENGTH",
    "MAX_AST_NODES",
    "MAX_AST_DEPTH",
    "DERIVED_NOTE",
    "PRIMARY_TABLE_NUMBER",
    "VARIABLE_NAME_RE",
    "FormulaError",
    "normalize_variables",
    "normalize_formulas",
    "normalize_table_map",
    "primary_series",
    "is_derived_row",
    "validate_preprocess",
    "compute_derived_rows",
]
