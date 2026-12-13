"""``schema_version`` 的 MAJOR 校验（08 §1.1 / 12 §10）。只读，不改文件。"""

from __future__ import annotations

from typing import Any

from .errors import SchemaMajorMismatch

#: 各 ``kind`` 读侧支持的 MAJOR（b-387：实验文件升 2.0，仍读旧 1.0）
SUPPORTED_MAJORS: dict[str, tuple[int, ...]] = {
    "study": (1,),
    "experiment": (1, 2),
    "run": (1,),
    "plate": (1,),
    "compound": (1,),
    "reagent": (1,),
    "environmental_baseline": (1,),
}
#: 无 ``kind`` 时的兜底
EXPECTED_MAJOR = 1


def parse_major(version: Any) -> int:
    """``"1.0"`` → 1；缺失 / 非法 → 0（视为需迁移，08 §1.1）。"""
    if not isinstance(version, str) or "." not in version:
        return 0
    try:
        return int(version.split(".", 1)[0])
    except ValueError:
        return 0


def supported_majors(data: dict[str, Any]) -> tuple[int, ...]:
    return SUPPORTED_MAJORS.get(str(data.get("kind") or ""), (EXPECTED_MAJOR,))


def check_major(data: dict[str, Any], where: str = "") -> None:
    """MAJOR 不受支持 → ``SchemaMajorMismatch``（消息含 ``E_SCHEMA_MAJOR``）。"""
    version = data.get("schema_version")
    major = parse_major(version)
    allowed = supported_majors(data)
    if major not in allowed:
        raise SchemaMajorMismatch(
            f"{where} schema_version={version!r} 需迁移（读侧支持 MAJOR {list(allowed)}）"
        )


__all__ = ["EXPECTED_MAJOR", "SUPPORTED_MAJORS", "parse_major", "supported_majors", "check_major"]
