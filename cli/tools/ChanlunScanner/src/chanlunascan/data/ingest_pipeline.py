"""数据更新薄编排：跨步骤互斥锁、批次记录、失败隔离。

定位：

- 现有 ``data_archive/scripts/ingest_*.py`` 各自写 ``ingest_batch`` 表，
  但缺少“整轮更新”的统一锁与跨步骤失败隔离。本模块只做**编排与文件审计**：
  flock 互斥、每步状态/耗时/错误摘要、批次 JSON 落盘。
- **不直接写行情主库、不执行迁移/vacuum、不联网拉数**；实际导入仍由
  既有脚本完成（它们自己的 ``ingest_batch`` 记录保持不变）。
- 步骤可以是命令数组（子进程）或可调用对象（测试/内嵌导入）。
- 批次文件：``<state_dir>/ingest_batches/<batch_id>.json``，
  索引：``<state_dir>/ingest_batches/index.json``（原子写）。
"""

from __future__ import annotations

import datetime as dt
import fcntl
import json
import os
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Optional

from ..nightly.runstate import atomic_write_json, load_json, now_iso

BATCH_DIR = "ingest_batches"
INDEX_NAME = "index.json"
LOCK_NAME = "ingest.lock"
MAX_INDEX_BATCHES = 100
MAX_OUTPUT_TAIL = 4000


class IngestLocked(RuntimeError):
    """已有一轮数据更新持有编排锁。"""

    def __init__(self, holder: dict[str, Any]):
        self.holder = holder
        super().__init__(
            f"数据更新编排已在运行：batch_id={holder.get('batch_id')} "
            f"pid={holder.get('pid')} started={holder.get('started_at')}"
        )


def _run_command(step: dict[str, Any], timeout: Optional[float]) -> dict[str, Any]:
    command = step.get("command")
    if not command:
        return {"status": "failed", "error": "步骤未配置 command 或 runnable"}
    if isinstance(command, str):
        import shlex

        command = shlex.split(command)
    started = time.perf_counter()
    try:
        proc = subprocess.run(
            list(command),
            cwd=step.get("cwd"),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return {
            "status": "ok" if proc.returncode == 0 else "failed",
            "returncode": proc.returncode,
            "elapsed_seconds": round(time.perf_counter() - started, 2),
            "stdout_tail": (proc.stdout or "")[-MAX_OUTPUT_TAIL:],
            "stderr_tail": (proc.stderr or "")[-MAX_OUTPUT_TAIL:],
            "error": None if proc.returncode == 0 else (
                f"exit code {proc.returncode}: "
                f"{(proc.stderr or '')[-500:]}"
            ),
        }
    except subprocess.TimeoutExpired:
        return {
            "status": "timeout",
            "elapsed_seconds": timeout,
            "error": f"步骤超时（>{timeout}s）被终止",
        }
    except FileNotFoundError as exc:
        return {"status": "failed", "error": f"命令不存在: {exc.filename}"}
    except Exception as exc:  # noqa: BLE001 - 收敛为步骤失败
        return {
            "status": "error",
            "elapsed_seconds": round(time.perf_counter() - started, 2),
            "error": f"{type(exc).__name__}: {exc}"[:500],
        }


def _run_callable(fn: Callable[[], Any], timeout: Optional[float]) -> dict[str, Any]:
    # 可调用步骤不做线程级超时（避免误杀用户导入）；超时仅对命令生效。
    started = time.perf_counter()
    try:
        result = fn()
        if isinstance(result, dict):
            status = result.get("status", "ok")
            return {
                "status": status,
                "elapsed_seconds": round(time.perf_counter() - started, 2),
                "result": result,
                "error": result.get("error"),
            }
        return {
            "status": "ok",
            "elapsed_seconds": round(time.perf_counter() - started, 2),
            "result": result,
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "status": "failed",
            "elapsed_seconds": round(time.perf_counter() - started, 2),
            "error": f"{type(exc).__name__}: {exc}"[:500],
        }


def run_pipeline(
    steps: list[dict[str, Any]],
    *,
    state_dir: str | Path,
    batch_id: Optional[str] = None,
    abort_on_error: bool = False,
    timeout: Optional[float] = None,
    clock: Optional[Callable[[], dt.datetime]] = None,
    runner: Optional[Callable[[dict[str, Any], Optional[float]], dict[str, Any]]] = None,
) -> dict[str, Any]:
    """顺序执行更新步骤并落批次文件。

    :param steps: ``[{"name": ..., "command": [...]}]`` 或
        ``{"name": ..., "runnable": callable}``。
    :param abort_on_error: 首个失败步骤后中止（剩余标记 skipped）；
        默认失败隔离，继续执行后续步骤，批次状态为 ``partial``。
    :param runner: 测试注入的步骤执行器（替代子进程）。
    """
    clock = clock or dt.datetime.now
    state_path = Path(state_dir).expanduser()
    batch_dir = state_path / BATCH_DIR
    batch_dir.mkdir(parents=True, exist_ok=True)
    lock_path = state_path / LOCK_NAME
    lock_path.parent.mkdir(parents=True, exist_ok=True)

    lock_file = lock_path.open("a+")
    try:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (BlockingIOError, OSError):
        holder = load_json(lock_path, {})
        lock_file.close()
        raise IngestLocked(holder if isinstance(holder, dict) else {})

    batch_id = batch_id or uuid.uuid4().hex[:12]
    started_at = now_iso(clock)
    lock_payload = {
        "batch_id": batch_id, "pid": os.getpid(), "started_at": started_at,
    }
    with lock_path.open("w", encoding="utf-8") as handle:
        json.dump(lock_payload, handle, ensure_ascii=False)

    batch: dict[str, Any] = {
        "batch_id": batch_id,
        "started_at": started_at,
        "finished_at": None,
        "status": "running",
        "abort_on_error": bool(abort_on_error),
        "steps": [],
    }
    batch_path = batch_dir / f"{batch_id}.json"

    def _save() -> None:
        atomic_write_json(batch_path, batch)

    _save()
    aborted = False
    for index, step in enumerate(steps):
        name = str(step.get("name") or f"step_{index}")
        if aborted:
            batch["steps"].append({
                "name": name, "index": index, "status": "skipped",
                "reason": "前序步骤失败且 abort_on_error=True",
            })
            continue
        step_started = now_iso(clock)
        if "runnable" in step and callable(step["runnable"]):
            outcome = _run_callable(step["runnable"], timeout)
        elif runner is not None:
            outcome = runner(step, timeout)
        else:
            outcome = _run_command(step, step.get("timeout") or timeout)
        record = {
            "name": name,
            "index": index,
            "started_at": step_started,
            "finished_at": now_iso(clock),
            **outcome,
        }
        # 不把可调用对象本身序列化进批次文件
        record.pop("runnable", None)
        batch["steps"].append(record)
        _save()
        if outcome.get("status") not in ("ok",):
            if abort_on_error:
                aborted = True

    statuses = [s["status"] for s in batch["steps"]]
    if not statuses or all(s == "skipped" for s in statuses):
        batch["status"] = "skipped"
    elif all(s == "ok" for s in statuses):
        batch["status"] = "success"
    elif any(s in ("failed", "timeout", "error") for s in statuses):
        batch["status"] = "partial" if any(s == "ok" for s in statuses) else "failed"
    else:
        batch["status"] = "partial"

    batch["finished_at"] = now_iso(clock)
    _save()

    index_path = batch_dir / INDEX_NAME
    index_data = load_json(index_path, {"batches": []})
    if not isinstance(index_data, dict):
        index_data = {"batches": []}
    summaries = [
        {
            "batch_id": b["batch_id"],
            "started_at": b["started_at"],
            "finished_at": b["finished_at"],
            "status": b["status"],
            "steps": [
                {"name": s["name"], "status": s["status"],
                 "error": s.get("error")}
                for s in b["steps"]
            ],
        }
        for b in index_data.get("batches", [])
        if isinstance(b, dict)
    ]
    summaries.insert(0, {
        "batch_id": batch["batch_id"],
        "started_at": batch["started_at"],
        "finished_at": batch["finished_at"],
        "status": batch["status"],
        "steps": [
            {"name": s["name"], "status": s["status"], "error": s.get("error")}
            for s in batch["steps"]
        ],
    })
    index_data["batches"] = summaries[:MAX_INDEX_BATCHES]
    atomic_write_json(index_path, index_data)

    try:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass
    lock_file.close()
    return batch
