"""环境基准换算的独立项目级记录通道（b-425）。

形状照 ``runlog``（不改 ``runlog.py`` 本身）：先写 ``baselines/.staging-<record_id>/``，
再把整目录 ``os.rename`` 成 ``baselines/<record_id>/``，写完置只读；清单记每个产物的
sha256，读侧逐产物校验（不符只标记、不修复、不静默删）。

**不注册 RunArtifact、不动 run 契约与 ``publish_run``**：run 强制绑定 experiment，
项目级换算不应要求先有实验。AI 读回路径 = 直接读 ``baselines/<record_id>/`` 下的
``manifest.json`` + ``record.json``。
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from core.calculators.exposure import CALC_VERSION as EXPOSURE_CALC_VERSION

from adapters.json_safe import json_safe

from .atomic import sha256_bytes, utc_iso, utc_stamp, write_json_atomic
from .errors import StorageError
from .paths import resolve_inside

BASELINE_DIR = "baselines"
MANIFEST_NAME = "manifest.json"
RECORD_NAME = "record.json"
RECORD_KIND = "exposure_calculation"
RECORD_SCHEMA_VERSION = "1.0"
MAX_ID_ATTEMPTS = 8

#: 记录通道注册键（b-509）；与 ``core.design.record_channels`` 注册时一致。
RECORD_CHANNEL_KEY = "exposure_baselines"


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
    return resolve_inside(root, f"{BASELINE_DIR}/{record_id}")


def write_exposure_record(
    root: Path | str,
    payload: dict[str, Any],
    *,
    calc_version: str,
    record_id: Optional[str] = None,
) -> str:
    """把一条换算记录落成不可变目录；返回 ``record_id``。"""
    if not isinstance(payload, dict):
        raise StorageError("换算记录必须是 JSON 对象")
    root_path = Path(root)
    base_dir = root_path / BASELINE_DIR
    base_dir.mkdir(parents=True, exist_ok=True)

    forced = (record_id or "").strip() or None
    chosen = ""
    for _ in range(MAX_ID_ATTEMPTS):
        candidate = forced or f"{utc_stamp()}-{secrets.token_hex(6)}"
        if (base_dir / candidate).exists():
            if forced is not None:
                raise StorageError(f"记录已存在，不能覆盖：{candidate}")
            continue
        chosen = candidate
        break
    else:
        raise StorageError("record_id 连续冲突，放弃写入")

    record = dict(payload)
    record["schema_version"] = RECORD_SCHEMA_VERSION
    record["kind"] = RECORD_KIND
    record["record_id"] = chosen
    record["calc_version"] = calc_version
    record["created_at"] = utc_iso()

    body = json.dumps(json_safe(record), ensure_ascii=False, indent=2).encode("utf-8")
    manifest = {
        "schema_version": RECORD_SCHEMA_VERSION,
        "kind": RECORD_KIND,
        "record_id": chosen,
        "created_at": utc_iso(),
        "calc_version": calc_version,
        "artifacts": [
            {"path": RECORD_NAME, "sha256": sha256_bytes(body)},
        ],
    }

    staging = base_dir / f".staging-{chosen}"
    if staging.exists():
        shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    try:
        (staging / RECORD_NAME).write_bytes(body)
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


def read_exposure_record(root: Path | str, record_id: str) -> Optional[dict[str, Any]]:
    """读回一条记录：清单 + 产物 JSON；sha256 不符只放进 ``damaged``。"""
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
    return {"manifest": manifest, "payload": payload, "damaged": damaged}


def list_exposure_records(root: Path | str) -> list[dict[str, Any]]:
    """列出记录目录（按 id 排序）；坏清单跳过。"""
    base_dir = Path(root) / BASELINE_DIR
    if not base_dir.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for path in sorted(base_dir.iterdir()):
        if not path.is_dir() or path.name.startswith("."):
            continue
        manifest = _load_json(path / MANIFEST_NAME)
        if not isinstance(manifest, dict):
            continue
        items.append(
            {
                "record_id": manifest.get("record_id") or path.name,
                "created_at": manifest.get("created_at"),
                "calc_version": manifest.get("calc_version"),
            }
        )
    return items


class ExposureRecordChannel:
    """``baselines/`` 通道（b-509）：把上面三个模块函数包成记录通道实现。

    ``calc_version`` 由通道自己写（与 CLI / UI 原先传入的是同一个常量），
    消费方经 ``get_record_channel(root, key="exposure_baselines")`` 取用。
    """

    def __init__(self, root: Path | str):
        self.root = Path(root)

    def write(self, payload: dict[str, Any]) -> str:
        return write_exposure_record(
            self.root, payload, calc_version=EXPOSURE_CALC_VERSION
        )

    def read(self, record_id: str) -> Optional[dict[str, Any]]:
        return read_exposure_record(self.root, record_id)

    def list(self) -> list[dict[str, Any]]:
        return list_exposure_records(self.root)


__all__ = [
    "BASELINE_DIR",
    "RECORD_KIND",
    "RECORD_CHANNEL_KEY",
    "ExposureRecordChannel",
    "write_exposure_record",
    "read_exposure_record",
    "list_exposure_records",
]
