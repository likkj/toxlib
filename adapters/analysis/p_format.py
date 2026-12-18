"""P 值格式化（Python 版，与 ``adapters/ui/web/p_format.mjs`` 同口径）。

三种样式（默认 GP）：

- GP：小数点后 4 位、带前导零；P<0.0001 显示 ``< .0001``；
  星号 <0.0001=****、<0.001=***、<0.01=**、<0.05=*、其余 ns。
- APA：小数点后 3 位、无前导零；P<0.001 显示 ``< .001``；
  星号最高 ***（不出现 ****）。
- NEJM：小数点后 3 位、带前导零；P<0.001 显示 ``< .001``；
  星号最高 ***（不出现 ****）。

星号一律按传入的原始数值判定（不是按显示文本）。``digits`` 形参仅为兼容旧调用
保留，实际被忽略：小数位与阈值写法只由样式决定（b-1132 口径）。

本模块不依赖 matplotlib / DOM，纯函数，供后端图上标注与测试使用。
"""

from __future__ import annotations

from typing import Any, Mapping

P_STYLES = ("gp", "apa", "nejm")
DEFAULT_P_STYLE = "gp"
DEFAULT_P_DIGITS = 4

_DASH = "—"


def normalize_p_style(style: Any) -> str:
    value = str(style or "").strip().lower()
    return value if value in P_STYLES else DEFAULT_P_STYLE


def normalize_p_digits(digits: Any) -> int:
    if digits is None or digits == "":
        return DEFAULT_P_DIGITS
    try:
        number = float(digits)
    except (TypeError, ValueError):
        return DEFAULT_P_DIGITS
    if not (number == number) or number < 1 or number > 15:  # NaN 也算非法
        return DEFAULT_P_DIGITS
    return int(number)


def has_star_style(style: Any) -> bool:
    """该样式是否允许 **** 档（GP 允许；APA / NEJM 没有 ****）。"""
    return normalize_p_style(style) == "gp"


def _valid_p(value: Any) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    if number < 0 or number > 1:
        return None
    return number


def _fixed3(number: float) -> str:
    return f"{number:.3f}"


def format_p(value: Any, style: str = DEFAULT_P_STYLE, digits: Any = None) -> str:
    """按样式格式化 P 值；非法 / 缺失返回 ``—``。``digits`` 被忽略。"""
    number = _valid_p(value)
    if number is None:
        return _DASH
    resolved = normalize_p_style(style)
    if resolved == "apa":
        if number < 0.001:
            return "< .001"
        text = _fixed3(number)
        return text[1:] if text.startswith("0.") else text
    if resolved == "nejm":
        if number < 0.001:
            return "< .001"
        return _fixed3(number)
    if number < 0.0001:
        return "< .0001"
    return f"{number:.4f}"


def format_p_value(value: Any, style: str = DEFAULT_P_STYLE, digits: Any = None) -> str:
    return format_p(value, style, digits)


def p_stars(value: Any, style: str = DEFAULT_P_STYLE, digits: Any = None) -> str:
    """按原始数值判星号；非法 / 缺失返回空串。``digits`` 被忽略。"""
    number = _valid_p(value)
    if number is None:
        return ""
    resolved = normalize_p_style(style)
    can_four = has_star_style(resolved)
    if number < 0.0001 and can_four:
        return "****"
    if number < 0.001:
        return "***"
    if number < 0.01:
        return "**"
    if number < 0.05:
        return "*"
    return "ns"


def p_format_options(params: Mapping[str, Any] | None) -> dict[str, Any]:
    """从 manifest.params 之类对象取出格式选项（缺省 gp / 4）。"""
    source = params if isinstance(params, Mapping) else {}
    return {
        "p_style": normalize_p_style(source.get("p_style")),
        "p_digits": normalize_p_digits(source.get("p_digits")),
    }


__all__ = [
    "P_STYLES",
    "DEFAULT_P_STYLE",
    "DEFAULT_P_DIGITS",
    "normalize_p_style",
    "normalize_p_digits",
    "has_star_style",
    "format_p",
    "format_p_value",
    "p_stars",
    "p_format_options",
]
