"""夜间任务运行台账：文件锁、心跳、僵尸接管、失败摘要与产物清单。

设计要点：

- 全局 ``nightly.lock`` 用 ``fcntl.flock`` 互斥（进程退出自动释放），
  锁文件内保存 run_id/pid/心跳；``heartbeat`` 定期更新。
- 每次运行在 ``runs/<run_id>.json`` 落完整记录，``index.json`` 保留最近
  若干次摘要；状态机：``running -> success/partial/failed/interrupted/skipped``。
- 新进程拿到锁时，若上一次仍是 ``running``（崩溃/被杀），将其标记为
  ``interrupted`` 且 ``recoverable=true``，并在新运行记录中写 ``takeover_of``。
- 所有 JSON 原子写（tmp + ``os.replace``），损坏时回退空索引，不阻塞运行。
- 本模块只写报告目录下的运行状态文件，**不写行情主库、不操作 cron**。
"""

from __future__ import annotations

import datetime as dt
import fcntl
import hashlib
import json
import os
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Optional

STATUS_RUNNING = "running"
STATUS_SUCCESS = "success"
STATUS_PARTIAL = "partial"
STATUS_FAILED = "failed"
STATUS_INTERRUPTED = "interrupted"
STATUS_SKIPPED = "skipped"
TERMINAL_STATUSES = (
    STATUS_SUCCESS, STATUS_PARTIAL, STATUS_FAILED, STATUS_INTERRUPTED,
    STATUS_SKIPPED,
)

INDEX_NAME = "index.json"
LATEST_NAME = "latest.json"
LOCK_NAME = "nightly.lock"
RUNS_DIR = "runs"
MAX_INDEX_RUNS = 100
DEFAULT_STALE_SECONDS = 2 * 3600


class RunLocked(RuntimeError):
    """已有活跃运行持有锁。"""

    def __init__(self, holder: dict[str, Any]):
        self.holder = holder
        super().__init__(
            f"夜间任务正在运行：run_id={holder.get('run_id')} "
            f"pid={holder.get('pid')} 心跳={holder.get('heartbeat_at')}"
        )


def now_iso(clock: Optional[Callable[[], dt.datetime]] = None) -> str:
    return (clock or dt.datetime.now)().astimezone().isoformat(timespec="seconds")


def _as_aware(value: dt.datetime) -> dt.datetime:
    return value if value.tzinfo is not None else value.astimezone()


def _parse_iso(value: str) -> Optional[dt.datetime]:
    try:
        parsed = dt.datetime.fromisoformat(value)
    except (ValueError, TypeError):
        return None
    return _as_aware(parsed)


def atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )
    os.replace(tmp, path)


def load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError, UnicodeDecodeError):
        return default


def file_entry(path: str | Path, *, sha256: bool = True) -> dict[str, Any]:
    """构造产物清单项；文件不存在时仍记录路径与缺失状态。"""
    p = Path(path)
    entry: dict[str, Any] = {
        "path": str(p.resolve()) if p.exists() else str(p.expanduser().resolve()),
        "exists": p.exists(),
        "size_bytes": None,
        "sha256": None,
    }
    if p.exists() and p.is_file():
        stat = p.stat()
        entry["size_bytes"] = stat.st_size
        entry["mtime"] = dt.datetime.fromtimestamp(
            stat.st_mtime
        ).isoformat(timespec="seconds")
        if sha256:
            digest = hashlib.sha256()
            with p.open("rb") as handle:
                for block in iter(lambda: handle.read(1 << 20), b""):
                    digest.update(block)
            entry["sha256"] = digest.hexdigest()
    return entry


def write_artifacts_manifest(out_dir: Path, manifest: dict[str, Any]) -> Path:
    """把产物清单原子写到运行日期目录下 ``artifacts_manifest.json``。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "artifacts_manifest.json"
    atomic_write_json(path, manifest)
    return path


class NightlyRunStore:
    """夜间任务运行台账（一个 state_dir 对应一个报告根目录）。"""

    def __init__(
        self,
        state_dir: str | Path,
        *,
        stale_seconds: float = DEFAULT_STALE_SECONDS,
        clock: Optional[Callable[[], dt.datetime]] = None,
    ) -> None:
        self.dir = Path(state_dir).expanduser()
        self.runs_dir = self.dir / RUNS_DIR
        self.lock_path = self.dir / LOCK_NAME
        self.index_path = self.dir / INDEX_NAME
        self.latest_path = self.dir / LATEST_NAME
        self.stale_seconds = float(stale_seconds)
        self._clock = clock or dt.datetime.now
        self._lock_fd: Optional[int] = None
        self._lock_file: Optional[Path] = None
        self.current: Optional[dict[str, Any]] = None

    # ------------------------------------------------------------------ #
    # 索引与单运行记录
    # ------------------------------------------------------------------ #

    def _read_index(self) -> dict[str, Any]:
        data = load_json(self.index_path, {})
        if not isinstance(data, dict) or "runs" not in data:
            return {"runs": [], "updated_at": None}
        return data

    def _write_index(self, index: dict[str, Any]) -> None:
        index["updated_at"] = now_iso(self._clock)
        atomic_write_json(self.index_path, index)

    def run_path(self, run_id: str) -> Path:
        return self.runs_dir / f"{run_id}.json"

    def _save_run(self, record: dict[str, Any]) -> None:
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_json(self.run_path(record["run_id"]), record)

    def _index_summary(self, record: dict[str, Any]) -> dict[str, Any]:
        return {
            "run_id": record["run_id"],
            "run_date": record.get("run_date"),
            "status": record.get("status"),
            "trigger": record.get("trigger"),
            "started_at": record.get("started_at"),
            "finished_at": record.get("finished_at"),
            "heartbeat_at": record.get("heartbeat_at"),
            "elapsed_seconds": record.get("elapsed_seconds"),
            "counts": record.get("counts"),
            "error_summary": record.get("error_summary"),
            "skip_reason": record.get("skip_reason"),
            "data_quality": record.get("data_quality"),
            "rerun_of": record.get("rerun_of"),
            "takeover_of": record.get("takeover_of"),
            "idempotency_key": record.get("idempotency_key"),
            "artifacts_manifest": (
                record.get("files", {}).get("artifacts_manifest")
                if isinstance(record.get("files"), dict) else None
            ),
        }

    def _append_index(self, record: dict[str, Any]) -> None:
        index = self._read_index()
        runs = [r for r in index["runs"] if r.get("run_id") != record["run_id"]]
        runs.insert(0, self._index_summary(record))
        index["runs"] = runs[:MAX_INDEX_RUNS]
        self._write_index(index)

    def history(self, run_date: Optional[str] = None,
                limit: int = 20) -> list[dict[str, Any]]:
        runs = self._read_index()["runs"]
        if run_date:
            runs = [r for r in runs if r.get("run_date") == run_date]
        return runs[:limit]

    def latest(self) -> Optional[dict[str, Any]]:
        data = load_json(self.latest_path, None)
        return data if isinstance(data, dict) else None

    def prior_success(self, run_date: str) -> Optional[dict[str, Any]]:
        for item in self.history(run_date, limit=20):
            if item.get("status") == STATUS_SUCCESS:
                return item
        return None

    def prior_terminal(self, run_date: str) -> Optional[dict[str, Any]]:
        """最近一次已收尾运行（success/partial/failed/interrupted）。"""
        for item in self.history(run_date, limit=20):
            if item.get("status") in TERMINAL_STATUSES:
                return item
        return None

    def recoverable_runs(self) -> list[dict[str, Any]]:
        """仍为 running 且心跳超过阈值的历史运行（僵尸候选）。"""
        result = []
        now = self._clock()
        for item in self._read_index()["runs"]:
            if item.get("status") != STATUS_RUNNING:
                continue
            heartbeat = item.get("heartbeat_at")
            if not heartbeat:
                result.append(item)
                continue
            hb = _parse_iso(str(heartbeat))
            if hb is None or (_as_aware(now) - hb).total_seconds() > self.stale_seconds:
                result.append(item)
        return result

    # ------------------------------------------------------------------ #
    # 锁与生命周期
    # ------------------------------------------------------------------ #

    def _read_lock_holder(self) -> dict[str, Any]:
        return load_json(self.lock_path, {}) if self.lock_path.exists() else {}

    def _write_lock(self, record: dict[str, Any]) -> None:
        # 必须原地 truncate 写入：os.replace 会更换 inode，导致已持有的
        # flock 与新路径脱钩，互斥失效。
        self.dir.mkdir(parents=True, exist_ok=True)
        with self.lock_path.open("w", encoding="utf-8") as handle:
            json.dump(record, handle, ensure_ascii=False, default=str)
            handle.flush()
            os.fsync(handle.fileno())

    def _is_stale(self, holder: dict[str, Any]) -> bool:
        heartbeat = holder.get("heartbeat_at") or holder.get("started_at")
        if not heartbeat:
            return True
        hb = _parse_iso(str(heartbeat))
        if hb is None:
            return True
        return (_as_aware(self._clock()) - hb).total_seconds() > self.stale_seconds

    def acquire(
        self,
        run_date: str,
        *,
        trigger: str = "manual",
        config_digest: Optional[str] = None,
        force: bool = False,
    ) -> dict[str, Any]:
        """获取全局运行锁并创建 running 记录。

        若锁被活进程持有则抛 :class:`RunLocked`；若上一运行未正常收尾，
        将其标记为 ``interrupted/recoverable`` 并在新记录中写 ``takeover_of``。
        """
        self.dir.mkdir(parents=True, exist_ok=True)
        self._lock_file = self.lock_path.open("a+")
        try:
            fcntl.flock(self._lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (BlockingIOError, OSError):
            holder = self._read_lock_holder()
            self._lock_file.close()
            self._lock_file = None
            raise RunLocked(holder)

        previous = self._read_lock_holder()
        now = now_iso(self._clock)
        run_id = uuid.uuid4().hex[:12]
        record: dict[str, Any] = {
            "run_id": run_id,
            "run_date": run_date,
            "idempotency_key": f"nightly:{run_date}",
            "trigger": trigger,
            "status": STATUS_RUNNING,
            "pid": os.getpid(),
            "started_at": now,
            "heartbeat_at": now,
            "finished_at": None,
            "config_digest": config_digest,
            "rerun_of": None,
            "takeover_of": None,
            "counts": None,
            "error_summary": None,
            "files": {},
            "data_quality": None,
            "data_version": None,
            "freshness": None,
            "notify": None,
        }

        prior_terminal = self.prior_terminal(run_date)
        if prior_terminal:
            record["rerun_of"] = prior_terminal.get("run_id")

        if previous.get("run_id") and previous.get("status") == STATUS_RUNNING:
            stale = self._is_stale(previous)
            old_id = previous["run_id"]
            old_path = self.run_path(old_id)
            old_full = load_json(old_path, {})
            if isinstance(old_full, dict) and old_full.get("status") == STATUS_RUNNING:
                old_full["status"] = STATUS_INTERRUPTED
                old_full["finished_at"] = now
                old_full["recoverable"] = True
                old_full["interrupt_reason"] = (
                    "心跳超时，疑似进程崩溃/被 kill；新运行已接管"
                    if stale else "锁已释放但运行未正常收尾，标记可恢复"
                )
                old_full["taken_over_by"] = run_id
                self._save_run(old_full)
                self._append_index(old_full)
            record["takeover_of"] = old_id

        self._write_lock(record)
        self._save_run(record)
        self._append_index(record)
        self.current = record
        return record

    def heartbeat(self, stage: Optional[str] = None) -> None:
        if not self.current or self._lock_file is None:
            return
        now = now_iso(self._clock)
        self.current["heartbeat_at"] = now
        if stage:
            self.current["last_stage"] = stage
        self._write_lock(self.current)
        self._save_run(self.current)

    def finish(
        self,
        status: str,
        *,
        counts: Optional[dict[str, Any]] = None,
        files: Optional[dict[str, Any]] = None,
        error_summary: Optional[str] = None,
        data_quality: Optional[dict[str, Any]] = None,
        data_version: Optional[dict[str, Any]] = None,
        freshness: Optional[dict[str, Any]] = None,
        notify: Optional[dict[str, Any]] = None,
        elapsed_seconds: Optional[float] = None,
        extra: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        if self.current is None:
            raise RuntimeError("未 acquire 即 finish")
        if status not in TERMINAL_STATUSES:
            raise ValueError(f"非法终态: {status}")
        record = self.current
        record["status"] = status
        record["finished_at"] = now_iso(self._clock)
        record["heartbeat_at"] = record["finished_at"]
        if counts is not None:
            record["counts"] = counts
        if files is not None:
            record["files"] = files
        if error_summary is not None:
            record["error_summary"] = error_summary[:2000]
        if data_quality is not None:
            record["data_quality"] = {
                "status": data_quality.get("status"),
                "summary": data_quality.get("summary"),
                "reasons": data_quality.get("reasons", [])[:20],
            }
        if data_version is not None:
            record["data_version"] = data_version
        if freshness is not None:
            record["freshness"] = freshness
        if notify is not None:
            record["notify"] = notify
        if elapsed_seconds is not None:
            record["elapsed_seconds"] = elapsed_seconds
        if extra:
            record.update(extra)
        if status in (STATUS_SUCCESS, STATUS_PARTIAL, STATUS_SKIPPED):
            record["recoverable"] = False
        self._save_run(record)
        self._append_index(record)
        atomic_write_json(self.latest_path, self._index_summary(record))
        # 锁文件原地更新为终态，避免下一次获取时把已收尾运行误判为僵尸
        if self._lock_file is not None:
            try:
                self._write_lock(record)
            except OSError:
                pass
        self._release_lock()
        return record

    def fail(self, error_summary: str, **kwargs: Any) -> dict[str, Any]:
        return self.finish(STATUS_FAILED, error_summary=error_summary, **kwargs)

    def _release_lock(self) -> None:
        try:
            if self._lock_file is not None:
                fcntl.flock(self._lock_file.fileno(), fcntl.LOCK_UN)
                self._lock_file.close()
        except OSError:
            pass
        finally:
            self._lock_file = None
            self._lock_fd = None
            self.current = None

    def release(self) -> None:
        """显式释放（不改变状态；仅用于异常退出清理）。"""
        self._release_lock()
