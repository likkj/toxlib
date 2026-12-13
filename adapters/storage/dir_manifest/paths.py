"""项目内相对路径校验（唯一入口，12 §5 / 08 §1.4）。"""

from __future__ import annotations

from pathlib import Path, PurePosixPath

from .errors import PathEscape


def resolve_inside(root: Path | str, rel: str) -> Path:
    """把相对路径解析到项目根内；逃逸 / 盘符 / ``..`` / 反斜杠一律抛 ``PathEscape``。"""
    if not isinstance(rel, str) or not rel:
        raise PathEscape(repr(rel))
    pure = PurePosixPath(rel)
    if pure.is_absolute() or ".." in pure.parts or "\\" in rel:
        raise PathEscape(rel)
    root_path = Path(root).resolve()
    full = (root_path / Path(*pure.parts)).resolve()
    if not full.is_relative_to(root_path):  # 防符号链接逃逸
        raise PathEscape(rel)
    return full


def to_posix_rel(root: Path | str, path: Path | str) -> str:
    """把项目内绝对路径转成清单用的相对路径（只用 ``/``）。"""
    root_path = Path(root).resolve()
    full = Path(path).resolve()
    if not full.is_relative_to(root_path):
        raise PathEscape(str(path))
    return full.relative_to(root_path).as_posix()


__all__ = ["resolve_inside", "to_posix_rel"]
