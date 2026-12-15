"""项目包（zip 导出 / 导入）的纯数据模型（b-981）。

本模块**只做纯数据**：定义包清单（``package.json``）的形状、成员键、依赖闭包与
安全校验，不 import adapters、不碰 IO（原则 1 判据④）。真正的读项目 / 打包 /
解包由 ``adapters.storage.dir_manifest.package`` 负责，ID 重映射复用
:mod:`core.design.experiment_copy` 的计划层——不在这里另写一套。

包结构（清单 + 文件）::

    package.json                       # 本模块的 manifest
    experiments/<exp_id>.toxj         # 实验（含设计）
    plates/<plate_id>.json            # 板
    records/<record_id>/...           # 实验记录（record.json + data*.csv）
    analysis/<analysis_id>/...        # 分析产物
    assets/...                        # 记录照片 / 原始仪器文件（项目内相对路径）
    library/reagents|compounds/...    # 被实验 / 记录引用的试剂 / 化合物（b-1038）

成员键是 ``<type>:<id>``（``asset`` 用项目内相对路径当 id）。依赖只描述
「本成员依赖哪些其它成员」，导入时按它自动带闭包。

b-1038：被实验 / 记录引用的 ``library/reagents|compounds`` 文件不另建成员类型，
而是列进对应 ``experiment`` / ``record`` 成员的 ``files[]`` 随闭包进包；导入侧
从包内读回并复用 :mod:`core.design.experiment_copy` 的计划层做复用 / 新 ID 重映射。
"""

from __future__ import annotations

import re
from typing import Any, Iterable, Mapping, Optional

from core.design.experiment_copy import ANALYSIS_ID_RE, OBJECT_ID_RE

PACKAGE_FORMAT = "toxlib-project-package"
PACKAGE_VERSION = 1
MANIFEST_NAME = "package.json"

MEMBER_TYPES = ("experiment", "plate", "record", "analysis", "asset")

#: 包内文件名安全规则与插件 zip 同口径：禁绝对路径 / ``..`` / 反斜杠 / 盘符 /
#: ``.toxlocal`` / 回收站目录。
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")

#: Windows 设备保留名（不分大小写，取扩展名前的部分比较）：这些名字做目录名时
#: 会被系统当成设备，``records/CON`` 之类永远写不进去 / 落点异常。
_WINDOWS_RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL"} | {
    f"{prefix}{index}" for prefix in ("COM", "LPT") for index in range(1, 10)
}

#: 依赖闭包只沿这些方向扩展（selected → 它依赖的东西）。
CLOSURE_DEPTH_LIMIT = 1000


class PackageManifestError(ValueError):
    """清单不合法（结构 / 成员 / 路径 / 依赖引用）。"""


def member_key(member_type: str, member_id: str) -> str:
    """成员键：``<type>:<id>``。"""
    return f"{member_type}:{member_id}"


def parse_member_key(key: Any) -> tuple[str, str]:
    """拆 ``<type>:<id>``；``asset`` 的 id 本身可能含冒号以外字符，只按第一个冒号拆。"""
    text = str(key or "")
    member_type, sep, member_id = text.partition(":")
    if not sep or member_type not in MEMBER_TYPES or not member_id:
        raise PackageManifestError(f"非法成员键：{key!r}")
    return member_type, member_id


def safe_member_path(value: Any) -> str:
    """归一并校验包内相对路径；不合法抛 :class:`PackageManifestError`。

    规则与插件 zip 的 ``_normalize_entry`` 同口径（b-981 复用口径）：
    禁绝对路径 / 盘符 / 反斜杠 / ``..`` / ``.toxlocal`` / ``trash/``。
    """
    if not isinstance(value, str) or not value or "\x00" in value:
        raise PackageManifestError(f"非法包内路径：{value!r}")
    raw = value.replace("\\", "/")
    while raw.startswith("./"):
        raw = raw[2:]
    if raw.startswith("/") or _WINDOWS_DRIVE_RE.match(raw):
        raise PackageManifestError(f"包内路径不能是绝对路径：{value!r}")
    parts = [part for part in raw.split("/") if part not in ("", ".")]
    if not parts or any(part == ".." for part in parts):
        raise PackageManifestError(f"包内路径会越界：{value!r}")
    if ".toxlocal" in parts or parts[0] == "trash":
        raise PackageManifestError(f"包内不允许出现 .toxlocal / trash：{value!r}")
    if any(len(part) > 255 for part in parts) or len("/".join(parts)) > 1024:
        raise PackageManifestError(f"包内路径过长：{value[:80]!r}…")
    return "/".join(parts)


def safe_member_id(member_type: str, value: Any) -> str:
    """校验实验 / 板 / 记录 / 分析的成员 id（**不是路径**）。

    统一口径（b-988）：禁路径分隔符 / ``..`` / 绝对路径 / 盘符 / NUL / Windows
    保留名 / 首尾空白 / 尾随点；再按类型套实验板 id（``OBJECT_ID_RE``）或分析 id
    （``ANALYSIS_ID_RE``）的正则。``asset`` 的 id 是项目内相对路径，改用
    :func:`safe_member_path`，不在本函数适用范围。
    """
    if not isinstance(value, str) or not value:
        raise PackageManifestError(f"非法成员 id：{value!r}")
    text = value
    if text != text.strip():
        raise PackageManifestError(f"成员 id 不能有首尾空白：{value!r}")
    if "\x00" in text or "/" in text or "\\" in text:
        raise PackageManifestError(f"成员 id 不能含路径分隔符：{value!r}")
    if text in (".", "..") or _WINDOWS_DRIVE_RE.match(text):
        raise PackageManifestError(f"成员 id 不能是绝对路径 / 盘符 / 相对上级：{value!r}")
    if text.endswith(".") or text.endswith(" "):
        raise PackageManifestError(f"成员 id 不能以点或空格结尾：{value!r}")
    if text.split(".")[0].upper() in _WINDOWS_RESERVED_NAMES:
        raise PackageManifestError(f"成员 id 不能使用 Windows 保留名：{value!r}")
    pattern = ANALYSIS_ID_RE if member_type == "analysis" else OBJECT_ID_RE
    if not pattern.fullmatch(text):
        raise PackageManifestError(f"非法 {member_type} 成员 id：{value!r}")
    return text


def _member(raw: Any, index: int) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise PackageManifestError(f"members[{index}] 必须是对象")
    member_type = str(raw.get("type") or "")
    if member_type not in MEMBER_TYPES:
        raise PackageManifestError(
            f"members[{index}].type 非法：{member_type!r}（可用：{', '.join(MEMBER_TYPES)}）"
        )
    member_id = str(raw.get("id") or "")
    if not member_id:
        raise PackageManifestError(f"members[{index}].id 不能为空")
    if member_type == "asset":
        member_id = safe_member_path(member_id)
    else:
        member_id = safe_member_id(member_type, member_id)
    key = raw.get("key") or member_key(member_type, member_id)
    if str(key) != member_key(member_type, member_id):
        raise PackageManifestError(f"members[{index}].key 与 type/id 不一致：{key!r}")
    deps = raw.get("deps") or []
    if not isinstance(deps, (list, tuple)):
        raise PackageManifestError(f"members[{index}].deps 必须是数组")
    files_raw = raw.get("files") or []
    if not isinstance(files_raw, (list, tuple)):
        raise PackageManifestError(f"members[{index}].files 必须是数组")
    files = [safe_member_path(item) for item in files_raw]
    out: dict[str, Any] = {
        "key": str(key),
        "type": member_type,
        "id": member_id,
        "deps": [str(item) for item in deps],
        "files": files,
    }
    for field in ("title", "experiment", "kind"):
        if raw.get(field) is not None:
            value = str(raw.get(field))
            if field == "experiment" and member_type in ("record", "analysis"):
                value = safe_member_id("experiment", value)
            out[field] = value
    return out


def normalize_manifest(doc: Any) -> dict[str, Any]:
    """校验并归一 ``package.json``；返回 ``{format, version, members, ...}``。

    容忍缺省 ``format``（旧包），但 version 必须是受支持的整数。
    """
    if not isinstance(doc, Mapping):
        raise PackageManifestError("package.json 根必须是对象")
    fmt = str(doc.get("format") or PACKAGE_FORMAT)
    if fmt != PACKAGE_FORMAT:
        raise PackageManifestError(f"不是 toxlib 项目包：format={fmt!r}")
    try:
        version = int(doc.get("version") or PACKAGE_VERSION)
    except (TypeError, ValueError):
        raise PackageManifestError(f"version 非法：{doc.get('version')!r}") from None
    if version > PACKAGE_VERSION:
        raise PackageManifestError(
            f"包版本 {version} 高于本程序支持的 {PACKAGE_VERSION}，请升级 toxlib"
        )
    raw_members = doc.get("members")
    if not isinstance(raw_members, list) or not raw_members:
        raise PackageManifestError("包内没有成员（members 为空）")
    members: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, raw in enumerate(raw_members):
        member = _member(raw, index)
        if member["key"] in seen:
            raise PackageManifestError(f"成员键重复：{member['key']}")
        seen.add(member["key"])
        members.append(member)
    for member in members:
        for dep in member["deps"]:
            if dep not in seen:
                raise PackageManifestError(
                    f"成员 {member['key']} 依赖的 {dep} 不在包内"
                )
    project = doc.get("project")
    out: dict[str, Any] = {
        "format": fmt,
        "version": version,
        "created_at": doc.get("created_at"),
        "project": dict(project) if isinstance(project, Mapping) else {},
        "members": members,
    }
    return out


def members_by_key(manifest: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    return {str(item["key"]): item for item in manifest.get("members") or []}


def expand_closure(
    selected: Iterable[str], manifest: Mapping[str, Any]
) -> set[str]:
    """selected ∪ 它们（递归）依赖的成员；未知键忽略。

    这就是导入弹窗「被依赖项自动勾选且不可单独取消」的依据：用户勾中的成员
    决定闭包，闭包内成员是选中项的依赖，不能单独取消。
    """
    index = members_by_key(manifest)
    closure: set[str] = set()
    stack = [str(key) for key in selected if str(key) in index]
    depth = 0
    while stack:
        depth += 1
        if depth > CLOSURE_DEPTH_LIMIT:
            raise PackageManifestError("依赖闭包过深（可能存在循环引用）")
        key = stack.pop()
        if key in closure:
            continue
        closure.add(key)
        for dep in index[key].get("deps") or []:
            if dep in index and dep not in closure:
                stack.append(dep)
    return closure


def required_by(
    selected: Iterable[str], manifest: Mapping[str, Any]
) -> dict[str, list[str]]:
    """反向依赖表：某成员的取消会连带取消哪些已选成员（供 UI 提示）。"""
    index = members_by_key(manifest)
    chosen = set(selected)
    reverse: dict[str, list[str]] = {}
    for key in chosen:
        for dep in index.get(key, {}).get("deps") or []:
            reverse.setdefault(dep, []).append(key)
    return reverse


def summarize(manifest: Mapping[str, Any]) -> dict[str, Any]:
    """成员计数 + 各类型 id，供预览 / CLI 展示。"""
    counts = {member_type: 0 for member_type in MEMBER_TYPES}
    for member in manifest.get("members") or []:
        counts[str(member["type"])] = counts.get(str(member["type"]), 0) + 1
    return {
        "format": manifest.get("format"),
        "version": manifest.get("version"),
        "created_at": manifest.get("created_at"),
        "project": manifest.get("project") or {},
        "counts": {key: value for key, value in counts.items() if value},
        "members": [
            {
                "key": item["key"],
                "type": item["type"],
                "id": item["id"],
                "title": item.get("title"),
                "experiment": item.get("experiment"),
                "kind": item.get("kind"),
                "deps": list(item.get("deps") or []),
            }
            for item in manifest.get("members") or []
        ],
    }


__all__ = [
    "MANIFEST_NAME",
    "MEMBER_TYPES",
    "PACKAGE_FORMAT",
    "PACKAGE_VERSION",
    "PackageManifestError",
    "expand_closure",
    "member_key",
    "members_by_key",
    "normalize_manifest",
    "parse_member_key",
    "required_by",
    "safe_member_id",
    "safe_member_path",
    "summarize",
]
