"""安装任务存储与 SSE 事件分发（agent-panel，1.6.0）。

- 状态只落 ``plugin_state_dir('agent-panel')/install-jobs.json``（脚本 / SSE 只读它）；
- 单一运行中任务（由 installers 保证），取消事件按 jobId 保留；
- 每个任务有内存事件中心：``snapshot`` / ``progress`` / ``log`` / ``done`` / ``error``，
  SSE 路由订阅队列并在断开时退订；日志写入前已由调用方经 ``redact`` 脱敏。
"""

from __future__ import annotations

import copy
import json
import queue
import threading
import time
import uuid
from typing import Any, Optional

from adapters.ui import plugin_state

PLUGIN_ID = "agent-panel"
JOBS_FILE = "install-jobs.json"
LOG_LIMIT = 300
HISTORY_LIMIT = 20
SUB_QUEUE_SIZE = 128

TERMINAL_PHASES = frozenset({"done", "failed", "cancelled"})

_LOCK = threading.RLock()
_JOBS: dict[str, dict[str, Any]] = {}
_CANCEL_EVENTS: dict[str, threading.Event] = {}
_SUBSCRIBERS: dict[str, list["queue.Queue[dict[str, Any]]"]] = {}
_ACTIVE_ID: Optional[str] = None
_HISTORY: list[dict[str, Any]] = []
_LOADED_DISK = False


def _now_ms() -> int:
    return int(time.time() * 1000)


def _persist_locked() -> None:
    current = _JOBS.get(_ACTIVE_ID) if _ACTIVE_ID else None
    if current is None and _JOBS:
        # 最近创建/更新的任务作为 current（重连可查询）
        current = list(_JOBS.values())[-1]
    payload = {
        "schemaVersion": 1,
        "current": copy.deepcopy(current) if current is not None else None,
        "history": copy.deepcopy(_HISTORY[-HISTORY_LIMIT:]),
    }
    try:
        plugin_state.write_plugin_state_json(PLUGIN_ID, JOBS_FILE, payload)
    except OSError:
        # 状态落盘失败不能杀任务；内存仍可用
        pass


def _load_disk_once_locked() -> None:
    global _LOADED_DISK, _HISTORY
    if _LOADED_DISK:
        return
    _LOADED_DISK = True
    data = plugin_state.read_plugin_state_json(PLUGIN_ID, JOBS_FILE, None)
    if not isinstance(data, dict):
        return
    history = data.get("history")
    if isinstance(history, list):
        _HISTORY = [item for item in history if isinstance(item, dict)][-HISTORY_LIMIT:]
    current = data.get("current")
    if isinstance(current, dict) and isinstance(current.get("id"), str):
        if current["id"] not in _JOBS:
            job = copy.deepcopy(current)
            # 上一个进程里未完成的任务：标为失败/中断，避免看起来仍在跑
            if job.get("phase") not in TERMINAL_PHASES:
                job["phase"] = "failed"
                job["errorCode"] = job.get("errorCode") or "E_INTERRUPTED"
                job["errorMessage"] = job.get("errorMessage") or "插件进程重启，任务已中断"
                job["finishedAt"] = job.get("finishedAt") or _now_ms()
            _JOBS[job["id"]] = job


def _copy(value: Any) -> Any:
    return json.loads(json.dumps(value, ensure_ascii=False))


def reset_jobs_for_tests() -> None:
    """测试隔离用：清空内存态（不删磁盘文件）。"""
    global _ACTIVE_ID, _LOADED_DISK, _HISTORY
    with _LOCK:
        _JOBS.clear()
        _CANCEL_EVENTS.clear()
        _SUBSCRIBERS.clear()
        _ACTIVE_ID = None
        _HISTORY = []
        _LOADED_DISK = False


# --------------------------------------------------------------------------- #
# 创建 / 查询
# --------------------------------------------------------------------------- #
def create_job(plan: dict[str, Any]) -> dict[str, Any]:
    global _ACTIVE_ID
    job_id = "job-" + uuid.uuid4().hex[:12]
    steps = []
    for step in plan.get("steps") or []:
        steps.append(
            {
                "id": str(step.get("id") or ""),
                "title": str(step.get("title") or ""),
                "status": "pending",
            }
        )
    job = {
        "id": job_id,
        "planId": str(plan.get("planId") or ""),
        "target": str(plan.get("target") or ""),
        "action": str(plan.get("action") or ""),
        "phase": "queued",
        "stepIndex": -1,
        "steps": steps,
        "bytesDone": 0,
        "bytesTotal": 0,
        "logs": [],
        "exitCode": None,
        "errorCode": None,
        "errorMessage": None,
        "rollbackHint": None,
        "result": None,
        "startedAt": _now_ms(),
        "finishedAt": None,
        "resolvedVersion": plan.get("resolvedVersion"),
    }
    with _LOCK:
        _load_disk_once_locked()
        _JOBS[job_id] = job
        _ACTIVE_ID = job_id
        _CANCEL_EVENTS[job_id] = threading.Event()
        _persist_locked()
        snapshot = _copy(job)
    publish(job_id, "snapshot", snapshot)
    return snapshot


def get_job(job_id: str) -> Optional[dict[str, Any]]:
    with _LOCK:
        _load_disk_once_locked()
        job = _JOBS.get(str(job_id))
        return _copy(job) if job is not None else None


def get_active_job_id() -> Optional[str]:
    with _LOCK:
        return _ACTIVE_ID


def is_busy() -> bool:
    with _LOCK:
        if not _ACTIVE_ID:
            return False
        job = _JOBS.get(_ACTIVE_ID)
        return bool(job and job.get("phase") not in TERMINAL_PHASES)


def cancel_event_for(job_id: str) -> threading.Event:
    with _LOCK:
        event = _CANCEL_EVENTS.get(str(job_id))
        if event is None:
            event = threading.Event()
            _CANCEL_EVENTS[str(job_id)] = event
        return event


def cancel_job(job_id: str) -> bool:
    """请求取消运行中任务（幂等）；已结束返回 False。"""
    with _LOCK:
        job = _JOBS.get(str(job_id))
        if job is None:
            return False
        if job.get("phase") in TERMINAL_PHASES:
            return False
        event = _CANCEL_EVENTS.get(str(job_id))
        if event is not None:
            event.set()
        return True


def wait_job(job_id: str, timeout: float = 30.0, interval: float = 0.02) -> Optional[dict[str, Any]]:
    deadline = time.monotonic() + max(0.0, float(timeout))
    while True:
        job = get_job(job_id)
        if job is None:
            return None
        if job.get("phase") in TERMINAL_PHASES:
            return job
        if time.monotonic() >= deadline:
            return job
        time.sleep(interval)


# --------------------------------------------------------------------------- #
# 更新 / 事件
# --------------------------------------------------------------------------- #
def _summary(job: dict[str, Any]) -> dict[str, Any]:
    return {
        "jobId": job["id"],
        "phase": job.get("phase"),
        "stepIndex": job.get("stepIndex", -1),
        "steps": copy.deepcopy(job.get("steps") or []),
        "bytesDone": job.get("bytesDone", 0),
        "bytesTotal": job.get("bytesTotal", 0),
        "exitCode": job.get("exitCode"),
        "errorCode": job.get("errorCode"),
        "errorMessage": job.get("errorMessage"),
    }


def update_job(job_id: str, *, publish_progress: bool = True, **fields: Any) -> Optional[dict[str, Any]]:
    with _LOCK:
        job = _JOBS.get(str(job_id))
        if job is None:
            return None
        job.update(fields)
        _persist_locked()
        snapshot = _copy(job)
    if publish_progress:
        publish(job_id, "progress", _summary(snapshot))
    return snapshot


def set_step(job_id: str, index: int, status: str, title: Optional[str] = None) -> None:
    with _LOCK:
        job = _JOBS.get(str(job_id))
        if job is None:
            return
        steps = job.setdefault("steps", [])
        if 0 <= index < len(steps):
            steps[index]["status"] = status
            if title:
                steps[index]["title"] = title
        job["stepIndex"] = index
        _persist_locked()
        snapshot = _copy(job)
    publish(job_id, "progress", _summary(snapshot))


def append_log(
    job_id: str,
    text: Any,
    *,
    level: str = "info",
    secrets: Any = (),
) -> None:
    """追加一行日志（强制脱敏 + 去控制字符）并广播 log 事件。"""
    from redact import sanitize_line

    line = sanitize_line(text, limit=2000, secrets=secrets)
    if not line:
        return
    entry = {"ts": _now_ms(), "level": str(level or "info"), "text": line}
    with _LOCK:
        job = _JOBS.get(str(job_id))
        if job is None:
            return
        logs = job.setdefault("logs", [])
        logs.append(entry)
        if len(logs) > LOG_LIMIT:
            del logs[: len(logs) - LOG_LIMIT]
        _persist_locked()
    publish(job_id, "log", entry)


def finish_job(
    job_id: str,
    phase: str,
    *,
    exit_code: Optional[int] = None,
    error_code: Optional[str] = None,
    error_message: Optional[str] = None,
    rollback_hint: Optional[str] = None,
    result: Optional[dict[str, Any]] = None,
    secrets: Any = (),
) -> Optional[dict[str, Any]]:
    """落终态、写历史并广播 done/error。"""
    from redact import sanitize_line

    safe_message = sanitize_line(error_message, limit=500, secrets=secrets) if error_message else None
    safe_hint = sanitize_line(rollback_hint, limit=1000, secrets=secrets) if rollback_hint else None
    global _ACTIVE_ID
    with _LOCK:
        job = _JOBS.get(str(job_id))
        if job is None:
            return None
        job["phase"] = phase
        job["exitCode"] = exit_code
        job["errorCode"] = error_code
        job["errorMessage"] = safe_message
        job["rollbackHint"] = safe_hint
        job["result"] = result
        job["finishedAt"] = _now_ms()
        for step in job.get("steps") or []:
            if step.get("status") == "running":
                step["status"] = "done" if phase == "done" else ("failed" if phase == "failed" else "cancelled")
        _HISTORY.append(
            {
                "id": job["id"],
                "target": job.get("target"),
                "action": job.get("action"),
                "status": phase,
                "finishedAt": job["finishedAt"],
            }
        )
        if len(_HISTORY) > HISTORY_LIMIT:
            del _HISTORY[: len(_HISTORY) - HISTORY_LIMIT]
        if _ACTIVE_ID == job_id:
            _ACTIVE_ID = None
        _persist_locked()
        snapshot = _copy(job)
    publish(job_id, "error" if phase == "failed" else "done", snapshot)
    return snapshot


# --------------------------------------------------------------------------- #
# 订阅（SSE 用）
# --------------------------------------------------------------------------- #
def publish(job_id: str, event: str, data: Any) -> None:
    message = {"event": str(event), "jobId": str(job_id), "ts": _now_ms(), "data": data}
    with _LOCK:
        queues = list(_SUBSCRIBERS.get(str(job_id), []))
    for q in queues:
        try:
            if q.full():
                try:
                    q.get_nowait()
                except queue.Empty:
                    pass
            q.put_nowait(message)
        except Exception:  # noqa: BLE001
            pass


def subscribe(job_id: str, *, include_snapshot: bool = True) -> Optional["queue.Queue[dict[str, Any]]"]:
    job = get_job(job_id)
    if job is None:
        return None
    q: "queue.Queue[dict[str, Any]]" = queue.Queue(maxsize=SUB_QUEUE_SIZE)
    with _LOCK:
        _SUBSCRIBERS.setdefault(str(job_id), []).append(q)
    if include_snapshot:
        try:
            q.put_nowait(
                {"event": "snapshot", "jobId": str(job_id), "ts": _now_ms(), "data": job}
            )
        except queue.Full:
            pass
    return q


def unsubscribe(job_id: str, q: "queue.Queue[dict[str, Any]]") -> None:
    with _LOCK:
        queues = _SUBSCRIBERS.get(str(job_id))
        if queues and q in queues:
            queues.remove(q)
            if not queues:
                _SUBSCRIBERS.pop(str(job_id), None)


__all__ = [
    "PLUGIN_ID",
    "JOBS_FILE",
    "TERMINAL_PHASES",
    "create_job",
    "get_job",
    "get_active_job_id",
    "is_busy",
    "cancel_event_for",
    "cancel_job",
    "wait_job",
    "update_job",
    "set_step",
    "append_log",
    "finish_job",
    "publish",
    "subscribe",
    "unsubscribe",
    "reset_jobs_for_tests",
]
