"""快捷键组合校验规则（b-1090：从 adapters/ui/server.py 收敛为单一真源）。

供服务端 ``_validate_keybindings`` 与 ``core/plugins/manifest.py`` 的
``contributions.commands[].default`` 校验共用：保留键集合、修改键顺序 / 重复、
单键 / 特殊键语法完全一致，避免 manifest 放行服务端保存时拒绝的键位。
"""

from __future__ import annotations

#: 录制时拒绝的系统保留键（用户拍板：不允许覆盖浏览器 / 系统快捷键）。
RESERVED_CHORDS = frozenset(
    {
        "Ctrl+C",
        "Ctrl+V",
        "Ctrl+X",
        "Ctrl+A",
        "Ctrl+Z",
        "Ctrl+Y",
        "Alt+F4",
    }
)

_MODIFIERS = ("Ctrl", "Alt", "Shift")
_CHORD_KEYS = frozenset(
    {
        "Escape",
        "Enter",
        "Space",
        "Tab",
        "Backspace",
        "Delete",
        "Insert",
        "Home",
        "End",
        "PageUp",
        "PageDown",
        "ArrowUp",
        "ArrowDown",
        "ArrowLeft",
        "ArrowRight",
        "F1",
        "F2",
        "F3",
        "F4",
        "F5",
        "F6",
        "F7",
        "F8",
        "F9",
        "F10",
        "F11",
        "F12",
    }
)


def valid_chord(chord: str) -> bool:
    """与服务端既有键位语法一致：1–4 段，修饰键仅 Ctrl/Alt/Shift 且不重复，
    末段是字母数字 / 允许符号或特殊键名。"""
    if not isinstance(chord, str) or not chord:
        return False
    parts = chord.split("+")
    if not parts or len(parts) > 4:
        return False
    key = parts[-1]
    modifiers = parts[:-1]
    if any(modifier not in _MODIFIERS for modifier in modifiers):
        return False
    if len(set(modifiers)) != len(modifiers):
        return False
    if key in _CHORD_KEYS:
        return True
    if len(key) == 1:
        return key.isascii() and (key.isalnum() or key in "`,-./\\[]=;'?")
    return False


__all__ = ["RESERVED_CHORDS", "valid_chord"]
