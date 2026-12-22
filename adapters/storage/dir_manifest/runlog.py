"""run 的写与读（12 §7 / §8）。

``run_id = YYYY-MM-DDTHH-MM-SSZ-<exp_id>-<6hex>``（UTC，目录名安全）。
先写 ``runs/.staging-<run_id>/``，再整目录 rename 为 ``runs/<run_id>/``；写完即只读。
目标已存在 → ``RunImmutable``；``read_run`` 只读并校验产物 sha256。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from core.design.objects import Run, RunOutput
from core.design.ports import RunBundle

from .atomic import sha256_bytes, utc_iso, utc_stamp, write_atomic, write_json_atomic
from .errors import PathEscape, RunImmutable, StorageError
from .paths import resolve_inside
from .schema import check_major

# b-1232：允许大写并保留原样大小写（示例项目 SAMPLE-* 等既有 ID 合规）。
EXP_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{2,63}$")
RUN_ID_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2}Z-[A-Za-z0-9][A-Za-z0-9-]{2,63}-[0-9a-f]{6}$"
)
#: 磁盘清单文件名。08 §5 / 12 §8 / contracts 用 ``manifest.json``；
#: 任务书写作 ``run.manifest.json``，读侧两种都认。
MANIFEST_NAMES = ("manifest.json", "run.manifest.json")
MAX_ID_ATTEMPTS = 8


def generate_run_id(exp_id: str, when: datetime | None = None) -> tuple[str, str]:
    """返回 ``(run_id, created_at)``；``<6hex>`` 只是去重 / 可读，不是内容指纹。"""
    moment = when or datetime.now(timezone.utc)
    stamp = utc_stamp(moment)
    nonce = secrets.token_hex(8)
    digest = hashlib.sha256(f"{stamp}{exp_id}{nonce}".encode("utf-8")).hexdigest()[:6]
    return f"{stamp}-{exp_id}-{digest}", utc_iso(moment)


def validate_exp_id(exp_id: Any) -> str:
    if not isinstance(exp_id, str) or not EXP_ID_RE.match(exp_id):
        raise StorageError(f"非法 exp_id {exp_id!r}（^[A-Za-z0-9][A-Za-z0-9-]{{2,63}}$）")
    return exp_id


def validate_run_id(run_id: Any) -> str:
    if not isinstance(run_id, str) or not RUN_ID_RE.match(run_id):
        raise StorageError(f"非法 run_id {run_id!r}")
    return run_id


def _mark_readonly(directory: Path) -> None:
    """目录内文件置只读（POSIX 0o444 / Windows read-only 属性）。"""
    for path in directory.rglob("*"):
        if path.is_file():
            try:
                os.chmod(path, 0o444)
            except OSError:
                pass


def write_run(root: Path | str, bundle: RunBundle) -> str:
    """把 ``bundle`` 发布成不可变 run；返回 ``run_id``。"""
    root_path = Path(root)
    runs_dir = root_path / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)

    manifest = bundle.manifest
    if manifest is None:
        raise StorageError("write_run 缺少 manifest")
    exp_id = validate_exp_id(manifest.exp_id)
    forced_id = (manifest.run_id or "").strip() or None
    if forced_id:
        validate_run_id(forced_id)

    run_id = ""
    for _attempt in range(MAX_ID_ATTEMPTS):
        if forced_id is not None:
            candidate = forced_id
        else:
            candidate, created_at = generate_run_id(exp_id)
            manifest.created_at = manifest.created_at or created_at
        if (runs_dir / candidate).exists():
            if forced_id is not None:
                raise RunImmutable(candidate)
            continue  # 同秒冲突：换 nonce 重算（12 §7）
        run_id = candidate
        break
    else:
        raise StorageError("run_id 连续冲突，放弃发布")

    manifest.run_id = run_id
    manifest.created_at = manifest.created_at or utc_iso()

    staging = runs_dir / f".staging-{run_id}"
    if staging.exists():
        shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)

    try:
        if bundle.outputs:
            existing = {item.path: item for item in manifest.outputs}
            entries: list[RunOutput] = []
            for rel, blob in bundle.outputs.items():
                try:
                    target = resolve_inside(staging, rel)
                except PathEscape:
                    raise StorageError(f"产物路径逃出 run 目录：{rel!r}")
                if not isinstance(blob, (bytes, bytearray)):
                    raise StorageError(f"产物必须是 bytes：{rel!r}")
                raw = bytes(blob)
                target.parent.mkdir(parents=True, exist_ok=True)
                write_atomic(target, raw)
                kind = existing[rel].kind if rel in existing else "output"
                entries.append(RunOutput(path=rel, sha256=sha256_bytes(raw), kind=kind))
            manifest.outputs = entries
        write_json_atomic(staging / "manifest.json", manifest.to_dict())

        final = runs_dir / run_id
        if final.exists():
            raise RunImmutable(run_id)
        os.rename(staging, final)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise

    _mark_readonly(final)
    return run_id


def _manifest_file(run_dir: Path) -> Optional[Path]:
    for name in MANIFEST_NAMES:
        candidate = run_dir / name
        if candidate.is_file():
            return candidate
    return None


def read_run(root: Path | str, run_id: str) -> Optional[RunBundle]:
    """只读读回 run；目录或清单不存在 → ``None``。产物 sha 不符只标记、不修复。"""
    validate_run_id(run_id)
    run_dir = Path(root) / "runs" / run_id
    if not run_dir.is_dir():
        return None
    manifest_file = _manifest_file(run_dir)
    if manifest_file is None:
        return None
    with open(manifest_file, encoding="utf-8") as handle:
        data = json.load(handle)
    check_major(data, "run")
    manifest = Run.from_dict(data)

    outputs: dict[str, bytes] = {}
    damaged: list[str] = []
    for entry in manifest.outputs:
        try:
            full = resolve_inside(run_dir, entry.path)
        except PathEscape:
            damaged.append(entry.path)
            continue
        if not full.is_file():
            damaged.append(entry.path)
            continue
        blob = full.read_bytes()
        outputs[entry.path] = blob
        if sha256_bytes(blob) != entry.sha256:
            damaged.append(entry.path)
    if damaged:
        manifest.extras = dict(manifest.extras)
        manifest.extras["damaged_outputs"] = damaged
    return RunBundle(manifest=manifest, outputs=outputs)


__all__ = [
    "EXP_ID_RE",
    "RUN_ID_RE",
    "MANIFEST_NAMES",
    "generate_run_id",
    "validate_exp_id",
    "validate_run_id",
    "write_run",
    "read_run",
]
