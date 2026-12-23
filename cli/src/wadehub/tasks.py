"""Unified in-memory task scheduler with queue limits, concurrency control, and cancelability."""

from __future__ import annotations

import secrets
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable

from .adapter import adapt_result, format_command_line
from .artifacts import ArtifactRegistry
from .audit import AuditLogger, now_iso
from .config import MAX_QUEUE_SIZE
from .dispatcher import build_child_env, build_command_argv, run_subprocess


class QueueFullError(RuntimeError):
    """Raised when pending task queue reaches MAX_QUEUE_SIZE."""


class TaskNotFoundError(KeyError):
    """Raised when task_id does not exist."""


class TaskNotCancelableError(RuntimeError):
    """Raised when attempting to cancel a non-cancelable running task."""


@dataclass
class TaskRecord:
    id: str
    tool: str
    command: str
    phase: str
    mode: str
    cancelable: bool
    status: str  # queued | running | done | failed | canceled | timeout
    created_at: str
    started_at: str | None = None
    finished_at: str | None = None
    created_mono: float = field(default_factory=time.monotonic)
    started_mono: float | None = None
    progress: dict[str, Any] | None = None
    result: dict[str, Any] | None = None
    done_event: threading.Event = field(default_factory=threading.Event)
    cancel_event: threading.Event = field(default_factory=threading.Event)

    # Internal execution payload (never exposed directly over API)
    _tool_record: dict[str, Any] = field(default_factory=dict, repr=False)
    _command_def: dict[str, Any] = field(default_factory=dict, repr=False)
    _normalized_params: dict[str, Any] = field(default_factory=dict, repr=False)
    _escalate: list[str] = field(default_factory=list, repr=False)
    _effective_artifact_dirs: list[str] = field(default_factory=list, repr=False)
    _settings: dict[str, Any] = field(default_factory=dict, repr=False)

    def to_public_dict(self, queue_position: int | None = None) -> dict[str, Any]:
        elapsed_ms = 0
        if self.started_mono is not None:
            if self.result is not None:
                elapsed_ms = int(self.result.get("duration_ms", 0))
            else:
                elapsed_ms = int((time.monotonic() - self.started_mono) * 1000)
        return {
            "task_id": self.id,
            "tool": self.tool,
            "command": self.command,
            "phase": self.phase,
            "mode": self.mode,
            "cancelable": self.cancelable,
            "status": self.status,
            "queue_position": queue_position,
            "elapsed_ms": elapsed_ms,
            "progress": self.progress,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "result": self.result,
        }


class TaskScheduler:
    """In-memory bounded task queue running isolated CLI subprocesses."""

    def __init__(
        self,
        *,
        artifact_registry: ArtifactRegistry,
        audit_logger: AuditLogger,
        on_event: Callable[[str, dict[str, Any]], None] | None = None,
        on_write_complete: Callable[[str], None] | None = None,
        get_max_concurrent: Callable[[], int] | None = None,
        max_queue_size: int = MAX_QUEUE_SIZE,
    ) -> None:
        self._artifact_registry = artifact_registry
        self._audit = audit_logger
        self._on_event = on_event
        self._on_write_complete = on_write_complete
        self._get_max_concurrent = get_max_concurrent or (lambda: 2)
        self._max_queue_size = max_queue_size

        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._tasks: dict[str, TaskRecord] = {}
        self._queue: deque[TaskRecord] = deque()
        self._running: dict[str, TaskRecord] = {}
        self._stopping = False

        self._worker_thread = threading.Thread(target=self._dispatch_loop, name="wadehub-scheduler", daemon=True)
        self._worker_thread.start()

    def _emit(self, event_name: str, payload: dict[str, Any]) -> None:
        if self._on_event:
            try:
                self._on_event(event_name, payload)
            except Exception:
                pass

    def active_count(self) -> int:
        with self._lock:
            return len(self._queue) + len(self._running)

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {"queued": len(self._queue), "running": len(self._running)}

    def submit(
        self,
        *,
        tool_record: dict[str, Any],
        command_def: dict[str, Any],
        normalized_params: dict[str, Any],
        phase: str,
        escalate: list[str],
        effective_artifact_dirs: list[str],
        settings: dict[str, Any],
    ) -> TaskRecord:
        manifest = tool_record["manifest"]
        task_id = f"t_{secrets.token_hex(8)}"
        record = TaskRecord(
            id=task_id,
            tool=manifest["id"],
            command=command_def["id"],
            phase=phase,
            mode=command_def["mode"],
            cancelable=bool(command_def.get("cancelable", command_def["mode"] == "read")),
            status="queued",
            created_at=now_iso(),
            _tool_record=tool_record,
            _command_def=command_def,
            _normalized_params=normalized_params,
            _escalate=list(escalate),
            _effective_artifact_dirs=list(effective_artifact_dirs),
            _settings=dict(settings),
        )
        with self._cond:
            if self._stopping:
                raise QueueFullError("服务正在停止，不再接受新任务")
            if len(self._queue) >= self._max_queue_size:
                raise QueueFullError(f"任务队列已满（上限 {self._max_queue_size}），请稍后重试")
            self._tasks[task_id] = record
            self._queue.append(record)
            # Cap retained finished tasks to avoid unbounded memory growth
            if len(self._tasks) > 300:
                finished_ids = [
                    tid for tid, t in self._tasks.items() if t.status not in {"queued", "running"}
                ]
                for tid in finished_ids[: len(self._tasks) - 200]:
                    self._tasks.pop(tid, None)
            pos = len(self._queue)
            self._cond.notify_all()

        self._audit.log_task_event(
            event="queued",
            task_id=task_id,
            tool=record.tool,
            command=record.command,
            phase=phase,
            status="queued",
            retention_days=int(settings.get("audit_retention_days", 90)),
            max_entries=int(settings.get("audit_max_entries", 10000)),
        )
        self._emit("task", record.to_public_dict(queue_position=pos))
        return record

    def wait_for(self, task_id: str, timeout_sec: float) -> dict[str, Any]:
        with self._lock:
            record = self._tasks.get(task_id)
            if record is None:
                raise TaskNotFoundError(task_id)
        completed = record.done_event.wait(timeout=max(0.0, timeout_sec))
        with self._lock:
            if completed and record.result is not None:
                return {"completed": True, "task": record.to_public_dict(None), "result": record.result}
            pos = None
            if record.status == "queued":
                try:
                    pos = list(self._queue).index(record) + 1
                except ValueError:
                    pos = None
            return {"completed": False, "task": record.to_public_dict(pos), "result": None}

    def get(self, task_id: str) -> dict[str, Any]:
        with self._lock:
            record = self._tasks.get(task_id)
            if record is None:
                raise TaskNotFoundError(task_id)
            pos = None
            if record.status == "queued":
                try:
                    pos = list(self._queue).index(record) + 1
                except ValueError:
                    pos = None
            return record.to_public_dict(pos)

    def list_recent(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            ordered = list(self._tasks.values())[-max(1, limit) :]
            ordered.reverse()
            q_list = list(self._queue)
            return [
                r.to_public_dict((q_list.index(r) + 1) if r in q_list else None)
                for r in ordered
            ]

    def cancel(self, task_id: str) -> dict[str, Any]:
        with self._cond:
            record = self._tasks.get(task_id)
            if record is None:
                raise TaskNotFoundError(task_id)
            if record.status == "queued":
                try:
                    self._queue.remove(record)
                except ValueError:
                    pass
                record.status = "canceled"
                record.finished_at = now_iso()
                record.result = {
                    "task_id": record.id,
                    "tool": record.tool,
                    "command": record.command,
                    "phase": record.phase,
                    "status": "canceled",
                    "status_badge": None,
                    "exit_code": None,
                    "duration_ms": 0,
                    "kind": "text",
                    "data": "任务已在排队阶段取消",
                    "argv": [],
                    "command_line": "",
                    "artifacts": [],
                    "available_escalations": [],
                    "stdout_excerpt": "任务已取消",
                    "stderr": "",
                    "truncated": False,
                    "raw_artifact_id": None,
                    "finished_at": record.finished_at,
                }
                record.done_event.set()
                snapshot = record.to_public_dict(None)
                self._cond.notify_all()
                self._audit.log_task_event(
                    event="canceled",
                    task_id=record.id,
                    tool=record.tool,
                    command=record.command,
                    phase=record.phase,
                    status="canceled",
                    detail="queued cancel",
                )
                self._emit("task", snapshot)
                return snapshot
            if record.status == "running":
                if not record.cancelable:
                    raise TaskNotCancelableError("当前运行中命令不允许强制取消（防半写风险）")
                record.cancel_event.set()
                return record.to_public_dict(None)
            return record.to_public_dict(None)

    def shutdown(self) -> None:
        with self._cond:
            self._stopping = True
            for rec in list(self._queue):
                rec.status = "interrupted"
                rec.finished_at = now_iso()
                rec.done_event.set()
            self._queue.clear()
            for rec in list(self._running.values()):
                rec.cancel_event.set()
            self._cond.notify_all()
        self._worker_thread.join(timeout=3)

    def _dispatch_loop(self) -> None:
        while True:
            with self._cond:
                while not self._stopping:
                    max_conc = max(1, int(self._get_max_concurrent()))
                    if self._queue and len(self._running) < max_conc:
                        break
                    self._cond.wait(timeout=0.5)
                if self._stopping:
                    return
                record = self._queue.popleft()
                record.status = "running"
                record.started_at = now_iso()
                record.started_mono = time.monotonic()
                self._running[record.id] = record
                snapshot = record.to_public_dict(None)
            self._audit.log_task_event(
                event="running",
                task_id=record.id,
                tool=record.tool,
                command=record.command,
                phase=record.phase,
                status="running",
            )
            self._emit("task", snapshot)
            runner = threading.Thread(
                target=self._run_task,
                args=(record,),
                name=f"wadehub-task-{record.id}",
                daemon=True,
            )
            runner.start()

    def _run_task(self, record: TaskRecord) -> None:
        manifest = record._tool_record["manifest"]
        cmd_def = record._command_def
        raw_artifact_id: str | None = None
        built_argv: list[str] | None = None

        def _on_progress(done: int, total: int, message: str) -> None:
            pct = int(done * 100 / total) if total > 0 else None
            record.progress = {"done": done, "total": total, "percent": pct, "message": message}
            self._emit("task", record.to_public_dict(None))

        def _spool(raw_bytes: bytes) -> None:
            nonlocal raw_artifact_id
            suffix = ".json" if cmd_def.get("output", "json") == "json" else ".txt"
            entry = self._artifact_registry.register_temp_bytes(raw_bytes, suffix=suffix, label="完整原始输出")
            raw_artifact_id = entry.id

        try:
            argv = build_command_argv(
                package=manifest["package"],
                command_def=cmd_def,
                normalized_params=record._normalized_params,
                phase=record.phase,
                escalate=record._escalate,
            )
            built_argv = argv
            env = build_child_env(record._tool_record["tool_dir"], manifest["src_dir"])
            outcome = run_subprocess(
                argv=argv,
                cwd=record._tool_record["tool_dir"],
                env=env,
                timeout_sec=int(cmd_def.get("timeout", 120)),
                progress_regex=cmd_def.get("progress_regex"),
                cancel_event=record.cancel_event,
                on_progress=_on_progress,
                spool_overflow_cb=_spool,
            )
            result = adapt_result(
                task_id=record.id,
                tool_id=record.tool,
                command_def=cmd_def,
                phase=record.phase,
                outcome=outcome,
                artifact_registry=self._artifact_registry,
                effective_artifact_dirs=record._effective_artifact_dirs,
                raw_artifact_id=raw_artifact_id,
            )
            if outcome.timed_out:
                task_status = "timeout"
            elif outcome.canceled:
                task_status = "canceled"
            elif result["status"] in {"ok", "warning"}:
                task_status = "done"
            else:
                task_status = "failed"
        except Exception as exc:
            task_status = "failed"
            result = {
                "task_id": record.id,
                "tool": record.tool,
                "command": record.command,
                "phase": record.phase,
                "status": "failed",
                "status_badge": None,
                "exit_code": None,
                "duration_ms": int((time.monotonic() - (record.started_mono or record.created_mono)) * 1000),
                "kind": "text",
                "data": str(exc),
                "argv": [],
                "command_line": "",
                "artifacts": [],
                "available_escalations": [],
                "stdout_excerpt": str(exc)[:500],
                "stderr": str(exc),
                "truncated": False,
                "raw_artifact_id": raw_artifact_id,
                "finished_at": now_iso(),
            }

        self._audit.log_operation(
            tool=record.tool,
            command=record.command,
            phase=record.phase,
            params=record._normalized_params,
            command_def=cmd_def,
            escalate=record._escalate,
            mode=record.mode,
            exit_code=result.get("exit_code"),
            status=result["status"],
            duration_ms=int(result.get("duration_ms", 0)),
            artifacts=result.get("artifacts") or [],
            task_id=record.id,
            stderr=result.get("stderr") or "",
            stdout_excerpt=result.get("stdout_excerpt") or "",
            retention_days=int(record._settings.get("audit_retention_days", 90)),
            max_entries=int(record._settings.get("audit_max_entries", 10000)),
            argv=built_argv,
        )
        self._audit.log_task_event(
            event="finished",
            task_id=record.id,
            tool=record.tool,
            command=record.command,
            phase=record.phase,
            status=task_status,
            detail=result["status"],
            retention_days=int(record._settings.get("audit_retention_days", 90)),
            max_entries=int(record._settings.get("audit_max_entries", 10000)),
        )

        if record.phase == "commit" and record.mode in {"write", "danger"} and self._on_write_complete:
            try:
                self._on_write_complete(record.tool)
            except Exception:
                pass

        with self._cond:
            record.status = task_status
            record.result = result
            record.finished_at = result["finished_at"]
            self._running.pop(record.id, None)
            record.done_event.set()
            snapshot = record.to_public_dict(None)
            self._cond.notify_all()
        self._emit("task", snapshot)
