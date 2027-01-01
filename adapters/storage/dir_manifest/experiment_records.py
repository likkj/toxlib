"""实验记录的独立记录通道（绑定 experiment，b-557 / b-583）。

形状照 ``exposure_baselines``：先写 ``records/.staging-<record_id>/``，再把整目录
``os.rename`` 成 ``records/<record_id>/``，写完置只读；清单记每个内容产物的 sha256，
读侧逐产物校验（不符只标记 ``damaged``、不修复、不静默删）；list 跳过坏清单与点开头目录。

落盘：``<项目根>/records/<record_id>/{record.json, manifest.json, data.csv}``。

- ``record.json`` = 过程信息 + 长表描述（列 / 行数 / 指标名），长表本体不内联；
- ``data.csv`` = 长表本体（UTF-8 无 BOM，列名见 ``core.design.experiment_record``）；
- ``manifest.json`` = 记录元信息 + 两个**内容产物**的 ``{path, sha256}``。

``manifest.json`` 是目录内第三份文件，但清单不能包含自己的 sha256（循环），故只进
两个内容产物到 ``artifacts[]``——与 ``exposure_baselines`` 形状一致
〔事实〕``exposure_baselines.py:102-105`` 的 artifacts 只列 ``record.json``。

与 run 的区别〔事实 · b-583 改口径〕：run 是「软件跑了一次」的不可变产物归档、
强制绑定 experiment、进 ``runs/``；实验记录是「我做了一次实验」的记录，同样**绑定一个
experiment**（``record.json`` 顶层 ``experiment`` 字段存 ``exp_id``），但**不进 runs/**
——与 run 是并列的两层。实验归属只由该字段表达，不编进 ``record_id`` 或目录名。

修订（b-562）：**只增不改**——``revise_experiment_record`` 写一个**新**目录，manifest
记 ``supersedes`` 指向旧 id；旧目录不动。列表默认只给当前版本（末端），历史按 id 仍可读。

修订只允许针对**当前版本**（b-572）：目标已被别的记录 ``supersedes`` 指向时拒绝，
抛 ``StaleRevision``（``E_STALE_REVISION``），不允许从历史版本分叉——因此末端恒唯一。
「当前版本」的解析只有一份实现（``_revision_children``）。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
from pathlib import Path
from typing import Any, Optional

from core.design.adapters.long_table import decode_long_table, encode_long_table
from core.design.experiment_record import (
    RECORD_REF_FIELD,
    RECORD_TEXT_FIELDS,
    REF_FIELDS,
    SCHEMA_VERSION,
    describe_rows,
    normalize_exclusions,
    normalize_meta,
    normalize_rows,
)
from core.design.rich_text import rich_text_plain
from core.design.preprocess import (
    compute_derived_rows,
    normalize_formulas,
    normalize_variables,
    validate_preprocess,
)

from adapters.json_safe import json_safe

from .atomic import sha256_bytes, utc_iso, utc_stamp, write_json_atomic
from .errors import StorageError
from .paths import resolve_inside

RECORD_DIR = "records"
MANIFEST_NAME = "manifest.json"
RECORD_NAME = "record.json"
#: 长表文件名。**具体格式名归 provider**（原则 1 判据④），core 只描述表本身；
#: 与 ``contracts/experiment.record.schema.json`` 的 ``data.file.const`` 一致。
#: 多表（b-844）时表 1 仍叫 ``data.csv``（向后兼容），表 N 叫 ``data.<N>.csv``。
DATA_NAME = "data.csv"
#: 多表文件名模式：``data.csv`` = 表 1，``data.2.csv`` = 表 2 ……
TABLE_FILE_RE = re.compile(r"^data(?:\.(\d+))?\.csv$")
#: 清单里的产物类型（固定值，区别于 record.json 里的实验 kind）。
RECORD_KIND = "experiment_record"
MAX_ID_ATTEMPTS = 8


def table_file_name(index: int) -> str:
    """表号 → 记录目录内的文件名（表 1 保持 ``data.csv`` 不变）。"""
    return DATA_NAME if int(index) == 1 else f"data.{int(index)}.csv"


def table_file_index(path: Any) -> Optional[int]:
    """文件名 → 表号；不是长表文件返回 ``None``。"""
    match = TABLE_FILE_RE.match(str(path or ""))
    if not match:
        return None
    return int(match.group(1)) if match.group(1) else 1


def _text(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _series_list(rows: list[dict[str, Any]]) -> list[str]:
    names: list[str] = []
    for row in rows:
        name = _text(row.get("series"))
        if name and name not in names:
            names.append(name)
    return names


def _normalize_tables_input(
    tables: Any, rows: Any = None
) -> list[dict[str, Any]]:
    """把多表载荷归一成 ``[{name, rows}]``（表 1 在前）。

    接受：``[{name?/series?, rows: [...]}]``（UI / 服务端）、``{表号: rows}``、
    ``[[rows], [rows]]``、单表 rows（b-836 旧形状）；``tables`` 为 ``None`` 时
    退回 ``rows``（单表）。至少给出一张表（可以为空表，保持旧 ``data.csv`` 行为）。
    """
    if tables is None:
        return [{"name": None, "rows": normalize_rows(rows)}]
    if isinstance(tables, dict):
        items = sorted((int(key), value) for key, value in tables.items())
        return [{"name": None, "rows": normalize_rows(value)} for _, value in items]
    if isinstance(tables, (list, tuple)):
        seq = list(tables)
        if not seq:
            return [{"name": None, "rows": []}]
        if all(isinstance(item, dict) and "rows" in item for item in seq):
            return [
                {
                    "name": _text(item.get("name") or item.get("series")),
                    "rows": normalize_rows(item.get("rows")),
                }
                for item in seq
            ]
        if all(isinstance(item, (list, tuple)) for item in seq):
            return [
                {"name": None, "rows": normalize_rows(item)} for item in seq
            ]
        return [{"name": None, "rows": normalize_rows(seq)}]
    raise ValueError("tables 形状不支持")

#: 记录通道注册键（b-557）；与 ``core.design.record_channels`` 注册时一致。
RECORD_CHANNEL_KEY_EXPERIMENTS = "experiment_records"


class StaleRevision(StorageError):
    """修订目标不是当前版本（已被别的记录 ``supersedes``），拒绝从历史版本分叉。"""

    code = "E_STALE_REVISION"

    def __init__(self, record_id: str, current_id: str):
        self.record_id = record_id
        self.current_id = current_id
        super().__init__(
            f"这条记录已被修订（当前版本是 {current_id}），请基于当前版本修订"
        )


def _mark_readonly(directory: Path) -> None:
    """目录内文件置只读（POSIX 0o444 / Windows read-only 属性）。"""
    for path in directory.rglob("*"):
        if path.is_file():
            try:
                os.chmod(path, 0o444)
            except OSError:
                pass


def _record_dir(root: Path | str, record_id: str) -> Path:
    if (
        not record_id
        or record_id.startswith(".")
        or "/" in record_id
        or "\\" in record_id
    ):
        raise StorageError(f"非法记录 id：{record_id!r}")
    return resolve_inside(root, f"{RECORD_DIR}/{record_id}")


def write_experiment_record(
    root: Path | str,
    meta: Optional[dict[str, Any]] = None,
    rows: Optional[list[dict[str, Any]]] = None,
    *,
    record_id: Optional[str] = None,
    supersedes: Optional[str] = None,
    variables: Any = None,
    formulas: Any = None,
    tables: Any = None,
    exclusions: Any = None,
    lc50: Any = None,
    antioxidant: Any = None,
) -> str:
    """把一条实验记录落成不可变目录；返回 ``record_id``。

    ``supersedes`` 非空时表示这是一次**修订**：新目录的 manifest 记下被修订的
    record_id，旧目录不动（只增不改）。被修订的 id 必须已存在，否则拒绝——不写
    悬空的修订链。

    ``variables`` / ``formulas``（b-836 F5）：记录级常量与派生公式，存进
    ``record.json`` 顶层；**不写进 data.csv**。空数组不落键，老记录形状不变。
    b-1715 F4：有公式时写入前调 ``compute_derived_rows`` 求值校验（语法错误
    ``FormulaError`` / 求值错误都拒绝，空单元格仅 warning 跳过），失败不建目录。

    ``tables``（b-844 F5 二期）：多张原始表。``[{name?/series?, rows: [...]}]``；
    表 1 落 ``data.csv``，表 N 落 ``data.<N>.csv``——**每张表仍是 7 列长表**，
    表号只体现在文件名与 ``record.json.tables`` 元数据里。只给一张表时不写
    ``tables`` 键，record.json 与批 6 逐字一致（旧记录形状不变）。
    """
    normalized_meta = normalize_meta(
        experiment=(meta or {}).get("experiment"),
        kind=(meta or {}).get("kind"),
        date=(meta or {}).get("date"),
        date_end=(meta or {}).get("date_end"),
        operator=(meta or {}).get("operator"),
        purpose=(meta or {}).get("purpose"),
        summary=(meta or {}).get("summary"),
        timepoint=(meta or {}).get("timepoint"),
        notes=(meta or {}).get("notes"),
        method=(meta or {}).get("method"),
        instrument=(meta or {}).get("instrument"),
        photos=(meta or {}).get("photos"),
        refs=(meta or {}).get("refs"),
        lc50=(meta or {}).get("lc50") if lc50 is None else lc50,
        # b-1550：抗氧化酶活性参数 / 结果摘要（可选；空值不落键）。
        antioxidant=(
            (meta or {}).get("antioxidant") if antioxidant is None else antioxidant
        ),
        # b-1535：标题与四部分自由文本（可选；空值不落键）。
        title=(meta or {}).get("title"),
        objective_text=(meta or {}).get("objective_text"),
        materials_text=(meta or {}).get("materials_text"),
        results_text=(meta or {}).get("results_text"),
        analysis_text=(meta or {}).get("analysis_text"),
    )
    table_specs = _normalize_tables_input(tables, rows)
    table_map = {
        index: spec["rows"] for index, spec in enumerate(table_specs, start=1)
    }
    normalized_variables = normalize_variables(variables)
    normalized_formulas = normalize_formulas(formulas)
    normalized_exclusions = normalize_exclusions(exclusions)
    validate_preprocess(table_map, normalized_variables, normalized_formulas)
    if normalized_formulas:
        # b-1715 F4：写入前按同一份求值语义校验（未知变量 / 除零 / 未知引用 →
        # FormulaError；本表空格只记 warning 跳过，不拒绝）。放在建目录之前，失败零落盘。
        compute_derived_rows(table_map, normalized_variables, normalized_formulas)
    data_bytes_by_index = {
        index: encode_long_table(spec["rows"])
        for index, spec in enumerate(table_specs, start=1)
    }
    normalized_rows = table_specs[0]["rows"]

    root_path = Path(root)
    base_dir = root_path / RECORD_DIR
    base_dir.mkdir(parents=True, exist_ok=True)

    if supersedes is not None:
        # 旧版本必须存在，且 id 形状合法（_record_dir 会挡路径穿越）。
        if not _record_dir(root_path, supersedes).is_dir():
            raise StorageError(f"被修订的记录不存在：{supersedes!r}")

    forced: Optional[str] = None
    if record_id is not None:
        candidate = record_id.strip()
        if (
            not candidate
            or candidate.startswith(".")
            or "/" in candidate
            or "\\" in candidate
        ):
            raise StorageError(f"非法记录 id：{record_id!r}")
        forced = candidate
    chosen = ""
    for _ in range(MAX_ID_ATTEMPTS):
        candidate_id = forced or f"{utc_stamp()}-{secrets.token_hex(6)}"
        if (base_dir / candidate_id).exists():
            if forced is not None:
                raise StorageError(f"记录已存在，不能覆盖：{candidate_id}")
            continue
        chosen = candidate_id
        break
    else:
        raise StorageError("record_id 连续冲突，放弃写入")

    created_at = utc_iso()
    # b-585：新字段可空；空值不写进 record.json（method / instrument 为 None、
    # photos 为空数组时省略）。其它过程信息字段保持既有形状（含 null）。
    stored_meta = dict(normalized_meta)
    for field in ("method", "instrument") + RECORD_TEXT_FIELDS:
        if not stored_meta.get(field):
            stored_meta.pop(field, None)
    if not stored_meta.get("photos"):
        stored_meta.pop("photos", None)
    # b-812：老记录 / 非慢性记录不带 timepoint，保持 record.json 形状不变。
    if stored_meta.get("timepoint") is None:
        stored_meta.pop("timepoint", None)
    # b-1535 attempt-3：date_end 可选；单日 / 旧记录不落键，record.json 形状不变。
    if stored_meta.get("date_end") is None:
        stored_meta.pop("date_end", None)
    # b-1109 attempt-2：lc50 录入参数可选——未给出时不落键（老记录 / 其他 kind 形状不变）。
    if stored_meta.get("lc50") is None:
        stored_meta.pop("lc50", None)
    # b-1550：antioxidant 可选——未给出时不落键（旧记录 / 其他 kind 形状不变）。
    if stored_meta.get("antioxidant") is None:
        stored_meta.pop("antioxidant", None)
    record: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "record_id": chosen,
        "created_at": created_at,
        "updated_at": created_at,
        **stored_meta,
    }
    # b-836：变量 / 公式是记录级预处理设置，存 record.json 顶层；空数组不落键，
    # 保证没有变量 / 公式的旧记录 record.json 形状与改动前逐字一致。
    if normalized_variables:
        record["variables"] = normalized_variables
    if normalized_formulas:
        record["formulas"] = normalized_formulas
    # b-880：数据禁用标记（记录级 exclusions）。data.csv 不动、原始值不删；
    # 空数组不落键，从未用过该功能的老记录 record.json 形状不变。
    if normalized_exclusions:
        record["exclusions"] = normalized_exclusions
    record["data"] = {"file": DATA_NAME, **describe_rows(normalized_rows)}
    # b-844：多表元数据（只有一张表时不写，保持批 6 的 record.json 形状）。
    if len(table_specs) > 1:
        tables_meta: list[dict[str, Any]] = []
        for index, spec in enumerate(table_specs, start=1):
            series = _series_list(spec["rows"])
            name = spec["name"] or (series[0] if series else "") or f"表{index}"
            tables_meta.append(
                {
                    "index": index,
                    "file": table_file_name(index),
                    "name": name,
                    **describe_rows(spec["rows"]),
                }
            )
        record["tables"] = tables_meta
    record_bytes = json.dumps(json_safe(record), ensure_ascii=False, indent=2).encode("utf-8")
    artifacts = [{"path": RECORD_NAME, "sha256": sha256_bytes(record_bytes)}]
    for index in sorted(data_bytes_by_index):
        artifacts.append(
            {
                "path": table_file_name(index),
                "sha256": sha256_bytes(data_bytes_by_index[index]),
            }
        )
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "kind": RECORD_KIND,
        "record_id": chosen,
        "experiment": normalized_meta["experiment"],
        "record_kind": normalized_meta["kind"],
        "date": normalized_meta["date"],
        # b-1535 attempt-3：区间结束日（只有日期区间记录才写进 manifest）。
        **({"date_end": normalized_meta["date_end"]} if normalized_meta.get("date_end") else {}),
        "operator": normalized_meta["operator"],
        "purpose": normalized_meta["purpose"],
        "summary": normalized_meta["summary"],
        # b-1535：标题进 manifest，list / 树节点据此展示（空值不落键）。
        **({"title": normalized_meta["title"]} if normalized_meta.get("title") else {}),
        # b-812：时点抄进 manifest，记录列表据此一眼看出「第几天」。
        "timepoint": normalized_meta["timepoint"],
        "created_at": created_at,
        "updated_at": created_at,
        "supersedes": supersedes,
        "row_count": sum(len(spec["rows"]) for spec in table_specs),
        "artifacts": artifacts,
    }

    staging = base_dir / f".staging-{chosen}"
    if staging.exists():
        shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    try:
        (staging / RECORD_NAME).write_bytes(record_bytes)
        for index, blob in data_bytes_by_index.items():
            (staging / table_file_name(index)).write_bytes(blob)
        write_json_atomic(staging / MANIFEST_NAME, manifest)
        final = base_dir / chosen
        if final.exists():
            raise StorageError(f"记录已存在，不能覆盖：{chosen}")
        os.rename(staging, final)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    _mark_readonly(final)
    return chosen


def _load_json(path: Path) -> Optional[Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _revision_children(root: Path | str) -> dict[str, list[str]]:
    """被修订 id → 修订它产生的版本 id 列表（按 id 排序）。

    「什么是当前版本」的**唯一**解析入口：一条记录没有后继 = 它是末端（当前版本）。
    坏清单与点开头目录跳过（与 ``list`` 同口径）。旧的分叉数据若一个父有多个后继，
    取排序最小的一条继续走，结果确定。
    """
    base_dir = Path(root) / RECORD_DIR
    children: dict[str, list[str]] = {}
    if not base_dir.is_dir():
        return children
    for path in sorted(base_dir.iterdir()):
        if not path.is_dir() or path.name.startswith("."):
            continue
        manifest = _load_json(path / MANIFEST_NAME)
        if not isinstance(manifest, dict):
            continue
        parent = manifest.get("supersedes")
        if not parent:
            continue
        child = str(manifest.get("record_id") or path.name)
        children.setdefault(str(parent), []).append(child)
    return children


def current_experiment_record_id(root: Path | str, record_id: str) -> Optional[str]:
    """沿 ``supersedes`` 链从 ``record_id`` 走到末端，返回当前版本的 id。

    记录不存在返回 ``None``；``record_id`` 本身就是末端时返回它自己。
    """
    if read_experiment_record(root, record_id) is None:
        return None
    children = _revision_children(root)
    seen = {record_id}
    current = record_id
    while current in children:
        nxt = children[current][0]
        if nxt in seen:  # 坏数据成环：停在原处，不无限循环
            break
        seen.add(nxt)
        current = nxt
    return current


def read_experiment_record(root: Path | str, record_id: str) -> Optional[dict[str, Any]]:
    """读回一条记录：清单 + 过程信息 + 每张表；sha256 不符只放进 ``damaged``。

    返回多了 ``tables``：``[{index, file, name, series, rows}]``，按表号排序。
    ``rows`` 是**所有表按表号顺序拼接**的原始行（旧单表记录即表 1 的行，逐字不变）：
    CLI ``record show`` / ``record export`` 与 GUI 下载都据此看到全部表。
    """
    try:
        directory = _record_dir(root, record_id)
    except StorageError:
        return None
    manifest_path = directory / MANIFEST_NAME
    if not manifest_path.is_file():
        return None
    manifest = _load_json(manifest_path)
    if not isinstance(manifest, dict):
        return None

    damaged: list[str] = []
    payload: Optional[dict[str, Any]] = None
    rows_by_index: dict[int, list[dict[str, Any]]] = {}
    for entry in manifest.get("artifacts") or []:
        if not isinstance(entry, dict) or not entry.get("path"):
            continue
        try:
            target = resolve_inside(directory, entry["path"])
        except StorageError:
            damaged.append(str(entry.get("path")))
            continue
        if not target.is_file():
            damaged.append(entry["path"])
            continue
        blob = target.read_bytes()
        if hashlib.sha256(blob).hexdigest() != entry.get("sha256"):
            damaged.append(entry["path"])
        if entry["path"] == RECORD_NAME:
            parsed = _load_json(target)
            if isinstance(parsed, dict):
                payload = parsed
            continue
        index = table_file_index(entry["path"])
        if index is None:
            continue
        try:
            rows_by_index[index] = normalize_rows(decode_long_table(blob))
        except (UnicodeDecodeError, ValueError):
            rows_by_index[index] = []
            if entry["path"] not in damaged:
                damaged.append(entry["path"])

    meta_tables = payload.get("tables") if isinstance(payload, dict) else None
    tables: list[dict[str, Any]] = []
    if isinstance(meta_tables, list) and meta_tables:
        for item in meta_tables:
            if not isinstance(item, dict):
                continue
            try:
                index = int(item.get("index"))
            except (TypeError, ValueError):
                continue
            file_name = str(item.get("file") or table_file_name(index))
            tables.append(
                {
                    "index": index,
                    "file": file_name,
                    "name": item.get("name") or "",
                    "series": item.get("series") or [],
                    "rows": rows_by_index.get(index, []),
                }
            )
    declared = {item["index"] for item in tables}
    for index in sorted(rows_by_index):
        if index in declared:
            continue
        rows = rows_by_index[index]
        tables.append(
            {
                "index": index,
                "file": table_file_name(index),
                "name": (_series_list(rows) or [""])[0],
                "series": _series_list(rows),
                "rows": rows,
            }
        )
    tables.sort(key=lambda item: item["index"])
    if not tables:
        tables = [
            {
                "index": 1,
                "file": DATA_NAME,
                "name": "",
                "series": [],
                "rows": [],
            }
        ]
    rows = [row for item in tables for row in item["rows"]]
    return {
        "manifest": manifest,
        "payload": payload,
        "rows": rows,
        "tables": tables,
        "damaged": damaged,
    }


def revise_experiment_record(
    root: Path | str,
    record_id: str,
    meta: Optional[dict[str, Any]] = None,
    rows: Optional[list[dict[str, Any]]] = None,
    *,
    variables: Any = None,
    formulas: Any = None,
    tables: Any = None,
    exclusions: Any = None,
    lc50: Any = None,
    antioxidant: Any = None,
) -> str:
    """以 ``record_id`` 为旧版本写一条新记录（只增不改），返回新 id。

    旧目录一个字节都不改（写入路径完全走 ``write_experiment_record`` 的新目录）；
    新记录的 manifest 记 ``supersedes = record_id``，读侧据此建修订链。
    只允许修订**当前版本**：目标已被别的记录 ``supersedes`` 指向时抛 ``StaleRevision``。
    """
    current = current_experiment_record_id(root, record_id)
    if current is None:
        raise StorageError(f"记录不存在，不能修订：{record_id!r}")
    if current != record_id:
        raise StaleRevision(record_id, current)
    new_id = write_experiment_record(
        root,
        meta,
        rows,
        supersedes=record_id,
        variables=variables,
        formulas=formulas,
        tables=tables,
        exclusions=exclusions,
        lc50=lc50,
        antioxidant=antioxidant,
    )
    # b-1535：修订换 id 时把旧版本的归类继承给新版本。
    from .record_groups import inherit_record_group

    inherit_record_group(root, record_id, new_id)
    return new_id


def _ref_count(payload: Optional[dict[str, Any]]) -> int:
    refs = (payload or {}).get("refs") or {}
    if not isinstance(refs, dict):
        return 0
    # b-769：记录间关联（refs.records）与其它引用同口径计入「关联数」。
    fields = REF_FIELDS + (RECORD_REF_FIELD,)
    return sum(len(refs.get(field) or []) for field in fields)


def list_experiment_records(
    root: Path | str, *, include_history: bool = False
) -> list[dict[str, Any]]:
    """列出记录目录（按 id 排序）；坏清单跳过。

    默认只返回**当前版本**——被别的记录 ``supersedes`` 指向的版本不出现；
    ``include_history=True`` 返回全部版本。历史版本按 id 用
    ``read_experiment_record`` 仍可读（不走列表也拿得到）。由于修订只能针对当前版本，
    末端恒唯一：默认列表对每条修订链恰好给一条。

    ``damaged`` 与 ``ref_count`` 在这里**一次遍历**算好：GUI 与 CLI 的列表出口
    直接复用，不再由某一侧逐条 ``read`` 二次扫描（b-562 任务 D）。
    """
    base_dir = Path(root) / RECORD_DIR
    if not base_dir.is_dir():
        return []
    children = _revision_children(root)
    items: list[dict[str, Any]] = []
    for path in sorted(base_dir.iterdir()):
        if not path.is_dir() or path.name.startswith("."):
            continue
        record = read_experiment_record(root, path.name)
        if record is None:
            continue
        manifest = record["manifest"]
        record_id = manifest.get("record_id") or path.name
        supersedes = manifest.get("supersedes")
        items.append(
            {
                "record_id": record_id,
                "experiment": manifest.get("experiment"),
                "kind": manifest.get("record_kind"),
                "date": manifest.get("date"),
                # b-1535 attempt-3：区间结束日（旧记录 / 单日记录为 None，键恒在保持 CLI/GUI 同构）。
                "date_end": manifest.get("date_end"),
                "operator": manifest.get("operator"),
                # 旧记录 / 只写了实验目的正文的记录：列表与搜索的 purpose 回落到正文纯文本。
                "purpose": manifest.get("purpose")
                or (rich_text_plain((record.get("payload") or {}).get("objective_text")) or None),
                "summary": manifest.get("summary"),
                "title": manifest.get("title"),
                "timepoint": manifest.get("timepoint"),
                "created_at": manifest.get("created_at"),
                "updated_at": manifest.get("updated_at"),
                "supersedes": supersedes,
                "row_count": manifest.get("row_count"),
                "ref_count": _ref_count(record.get("payload")),
                "damaged": record.get("damaged") or [],
            }
        )
    if not include_history:
        items = [item for item in items if item["record_id"] not in children]
    return items


class ExperimentRecordChannel:
    """``records/`` 通道（b-557）：把上面三个模块函数包成记录通道实现。

    ``write`` 的 ``payload`` 是 ``{"meta": {...}, "rows": [...]}``（通道自定义形状；
    协议本身只要求 ``write`` 返回 id，见 ``core.design.record_channels``）。
    消费方经 ``get_record_channel(root, key="experiment_records")`` 取用。
    """

    def __init__(self, root: Path | str):
        self.root = Path(root)

    def write(self, payload: dict[str, Any]) -> str:
        payload = payload or {}
        return write_experiment_record(
            self.root,
            payload.get("meta"),
            payload.get("rows"),
            variables=payload.get("variables"),
            formulas=payload.get("formulas"),
            tables=payload.get("tables"),
            exclusions=payload.get("exclusions"),
            lc50=payload.get("lc50"),
            antioxidant=payload.get("antioxidant"),
        )

    def read(self, record_id: str) -> Optional[dict[str, Any]]:
        return read_experiment_record(self.root, record_id)

    def revise(self, record_id: str, payload: dict[str, Any]) -> str:
        payload = payload or {}
        # b-836：修订未给 variables / formulas 时沿用旧版本（与过程信息 / 长表同口径），
        # 避免 CLI 改元信息时把预处理设置静默丢掉。
        prior_record = self.read(record_id) or {}
        prior = prior_record.get("payload") or {}
        variables = (
            payload["variables"]
            if "variables" in payload and payload.get("variables") is not None
            else prior.get("variables")
        )
        formulas = (
            payload["formulas"]
            if "formulas" in payload and payload.get("formulas") is not None
            else prior.get("formulas")
        )
        # b-880：修订未给 exclusions 时沿用旧版本（与变量 / 公式同口径），
        # 避免 CLI 改元信息时把「数据禁用」标记静默丢掉。
        exclusions = (
            payload["exclusions"]
            if "exclusions" in payload and payload.get("exclusions") is not None
            else prior.get("exclusions")
        )
        # b-1109 attempt-2：修订未给 lc50 时沿用旧版本（与变量 / 公式同口径）；
        # 新值可放 payload.lc50 或 payload.meta.lc50（服务端修订把 meta 带上）。
        meta_in = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
        given_lc50 = (
            payload["lc50"]
            if "lc50" in payload and payload.get("lc50") is not None
            else meta_in.get("lc50")
        )
        lc50 = given_lc50 if given_lc50 is not None else prior.get("lc50")
        # b-1550：修订未给 antioxidant 时沿用旧版本（与 lc50 同口径）。
        given_antioxidant = (
            payload["antioxidant"]
            if "antioxidant" in payload and payload.get("antioxidant") is not None
            else meta_in.get("antioxidant")
        )
        antioxidant = (
            given_antioxidant
            if given_antioxidant is not None
            else prior.get("antioxidant")
        )
        # b-844：多表修订。给了 tables 就用它（忽略 rows）；两边都没给时沿用旧版本
        # 的全部表，避免 CLI 改元信息把表 2 之后静默丢掉。
        tables = payload.get("tables") if payload.get("tables") is not None else None
        rows = payload.get("rows")
        prior_tables = prior_record.get("tables") or []
        if tables is None and rows is not None and len(prior_tables) > 1:
            # 多表记录只给一份 rows：rows 是各表行拼起来的，不能知道行属于哪张表。
            # 有公式时公式按**表号**求值，扁平化会改变所属表 → 明确拒绝；
            # 没有公式时按旧表行数切分即可忠实还原（行数不符也拒绝）。都不静默丢表。
            if prior.get("formulas"):
                raise StorageError(
                    f"该记录有 {len(prior_tables)} 张表且有公式；只给 rows 会丢掉"
                    f"第 2 张表起的行、公式失去所属表。请用 tables 一起提交"
                    "（或两边都不给以沿用旧版本）"
                )
            lengths = [len(item.get("rows") or []) for item in prior_tables]
            if len(rows) != sum(lengths):
                raise StorageError(
                    f"该记录有 {len(prior_tables)} 张表，只给 rows 无法定位"
                    "第 2 张表起的行；请用 tables 一起提交"
                )
            cursor = 0
            split: list[dict[str, Any]] = []
            for item, length in zip(prior_tables, lengths):
                split.append(
                    {"name": item.get("name"), "rows": rows[cursor : cursor + length]}
                )
                cursor += length
            tables, rows = split, None
        if tables is None and rows is None:
            if len(prior_tables) > 1:
                tables = [
                    {"name": item.get("name"), "rows": item.get("rows")}
                    for item in prior_tables
                ]
            else:
                rows = prior_record.get("rows") or []
        return revise_experiment_record(
            self.root,
            record_id,
            payload.get("meta"),
            rows,
            variables=variables,
            formulas=formulas,
            tables=tables,
            exclusions=exclusions,
            lc50=lc50,
            antioxidant=antioxidant,
        )

    def list(self, *, include_history: bool = False) -> list[dict[str, Any]]:
        return list_experiment_records(self.root, include_history=include_history)


__all__ = [
    "RECORD_DIR",
    "RECORD_KIND",
    "RECORD_CHANNEL_KEY_EXPERIMENTS",
    "DATA_NAME",
    "StaleRevision",
    "ExperimentRecordChannel",
    "write_experiment_record",
    "revise_experiment_record",
    "read_experiment_record",
    "list_experiment_records",
    "current_experiment_record_id",
]
