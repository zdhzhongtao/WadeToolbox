"""AI knowledge base (KB) vault helpers: resolution, skeleton, atomic writes."""

from __future__ import annotations

import json
import os
import tomllib
from datetime import datetime
from pathlib import Path

from ..paths import AppPaths

DEFAULT_VAULT = Path(r"C:\1A.Work\Tools.Document\PersonalNote\_ai")

INDEX_DIR = "00-索引"
INBOX_DIR = "01-收件箱"
KB_DIR = "02-知识库"
WEEKLY_DIR = "02-知识库/_周报"
LOG_DIR = "05-日志"
LEDGER_REL = "00-索引/ledger.json"

SKELETON_DIRS = (INDEX_DIR, INBOX_DIR, KB_DIR, WEEKLY_DIR, LOG_DIR)


class KbError(Exception):
    """Raised when a KB vault / ledger / note operation fails."""


def resolve_vault(paths: AppPaths) -> Path:
    """Resolve the KB vault directory: env `AICLI_KB_VAULT` > config `[kb].vault` > default."""
    env = os.environ.get("AICLI_KB_VAULT", "").strip()
    if env:
        return Path(os.path.expandvars(env))
    try:
        cfg = paths.config_path
        if cfg.exists():
            data = tomllib.loads(cfg.read_text(encoding="utf-8"))
            kb = data.get("kb") or {}
            raw = str(kb.get("vault") or "").strip() if isinstance(kb, dict) else ""
            if raw:
                return Path(os.path.expandvars(os.path.expanduser(raw)))
    except Exception:
        pass
    return DEFAULT_VAULT


def inbox_dir(vault: Path) -> Path:
    return vault / INBOX_DIR


def weekly_dir(vault: Path) -> Path:
    return vault / WEEKLY_DIR


def log_dir(vault: Path) -> Path:
    return vault / LOG_DIR


def ledger_path(vault: Path) -> Path:
    return vault / LEDGER_REL


def atomic_write_text(dest: Path, text: str) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.parent / f".{dest.name}.{os.getpid()}.tmp"
    data = text.encode("utf-8")
    try:
        with tmp.open("wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, dest)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def ensure_skeleton(vault: Path) -> None:
    """Create the minimal phase-1 skeleton (`00-索引/01-收件箱/02-知识库/05-日志` + ledger.json)."""
    for rel in SKELETON_DIRS:
        (vault / rel).mkdir(parents=True, exist_ok=True)
    lp = ledger_path(vault)
    if not lp.exists():
        initial = {"version": 1, "updated_at": "", "entries": []}
        atomic_write_text(lp, json.dumps(initial, ensure_ascii=False, indent=2) + "\n")


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def today_str() -> str:
    return datetime.now().strftime("%Y-%m-%d")
