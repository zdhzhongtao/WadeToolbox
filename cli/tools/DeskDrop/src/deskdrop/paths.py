"""Paths, configuration loading/init, and sanitized session audit logging."""

from __future__ import annotations

import os
import re
import tempfile
import threading
import tomllib
from collections import deque
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

_APP_NAME = "DeskDrop"
_CRLF_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]+")

DEFAULT_CONFIG_TEMPLATE = """# DeskDrop 配置文件（UTF-8 TOML）
# 留空 recv_dir 表示使用默认目录：%USERPROFILE%\\Downloads\\DeskDrop\\<YYYY-MM-DD>\\

[general]
recv_dir = ""
pin_len = 4
idle_timeout_min = 30
default_port = 8790

[limits]
max_file_gb = 4.0
max_session_gb = 10.0
max_clipboard_bytes = 65536
"""


@dataclass(frozen=True)
class DeskDropPaths:
    appdata_dir: Path
    config_path: Path
    localappdata_dir: Path
    logs_dir: Path
    session_log_path: Path
    session_lock_path: Path
    default_recv_base: Path


@dataclass(frozen=True)
class DeskDropConfig:
    recv_dir: str = ""
    pin_len: int = 4
    idle_timeout_min: int = 30
    max_file_gb: float = 4.0
    max_session_gb: float = 10.0
    max_clipboard_bytes: int = 65536
    default_port: int = 8790


def get_paths() -> DeskDropPaths:
    """Resolve DeskDrop runtime directories with test/isolation env overrides."""
    appdata_override = os.environ.get("DESKDROP_APPDATA_DIR")
    local_override = os.environ.get("DESKDROP_LOCALAPPDATA_DIR")

    if appdata_override:
        appdata_dir = Path(appdata_override)
    else:
        base = os.environ.get("APPDATA")
        appdata_dir = Path(base) / _APP_NAME if base else Path.home() / ".config" / _APP_NAME

    if local_override:
        local_dir = Path(local_override)
    else:
        base = os.environ.get("LOCALAPPDATA")
        local_dir = Path(base) / _APP_NAME if base else Path.home() / ".local" / "share" / _APP_NAME

    user_home = Path(os.environ.get("USERPROFILE") or Path.home())
    default_recv_base = user_home / "Downloads" / _APP_NAME
    logs_dir = local_dir / "logs"

    return DeskDropPaths(
        appdata_dir=appdata_dir,
        config_path=appdata_dir / "config.toml",
        localappdata_dir=local_dir,
        logs_dir=logs_dir,
        session_log_path=logs_dir / "session.log",
        session_lock_path=local_dir / "session.lock",
        default_recv_base=default_recv_base,
    )


def load_config(paths: DeskDropPaths) -> DeskDropConfig:
    """Load config.toml if present, falling back cleanly to safe defaults."""
    if not paths.config_path.is_file():
        return DeskDropConfig()
    try:
        raw = tomllib.loads(paths.config_path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return DeskDropConfig()

    general = raw.get("general") if isinstance(raw.get("general"), dict) else {}
    limits = raw.get("limits") if isinstance(raw.get("limits"), dict) else {}

    recv_dir = str(general.get("recv_dir") or "").strip()
    pin_len_raw = general.get("pin_len", 4)
    pin_len = 6 if pin_len_raw == 6 else 4

    idle_raw = general.get("idle_timeout_min", 30)
    try:
        idle_timeout_min = max(0, int(idle_raw))
    except (TypeError, ValueError):
        idle_timeout_min = 30

    port_raw = general.get("default_port", 8790)
    try:
        default_port = int(port_raw)
        if not (1 <= default_port <= 65535):
            default_port = 8790
    except (TypeError, ValueError):
        default_port = 8790

    def _pos_float(val: object, default: float, minimum: float = 0.01) -> float:
        try:
            f = float(val)  # type: ignore[arg-type]
            return f if f >= minimum else default
        except (TypeError, ValueError):
            return default

    max_file_gb = _pos_float(limits.get("max_file_gb", 4.0), 4.0)
    max_session_gb = _pos_float(limits.get("max_session_gb", 10.0), 10.0)
    if max_session_gb < max_file_gb:
        max_session_gb = max_file_gb

    clip_raw = limits.get("max_clipboard_bytes", 65536)
    try:
        max_clipboard_bytes = max(1024, min(1024 * 1024, int(clip_raw)))
    except (TypeError, ValueError):
        max_clipboard_bytes = 65536

    return DeskDropConfig(
        recv_dir=recv_dir,
        pin_len=pin_len,
        idle_timeout_min=idle_timeout_min,
        max_file_gb=max_file_gb,
        max_session_gb=max_session_gb,
        max_clipboard_bytes=max_clipboard_bytes,
        default_port=default_port,
    )


def resolve_recv_dir(
    paths: DeskDropPaths,
    config: DeskDropConfig,
    cli_recv_dir: str | Path | None = None,
    today: date | None = None,
) -> Path:
    """Resolve effective upload destination directory."""
    if cli_recv_dir is not None and str(cli_recv_dir).strip():
        return Path(os.path.expandvars(str(cli_recv_dir).strip())).expanduser().resolve(strict=False)

    env_recv = os.environ.get("DESKDROP_RECV_DIR")
    if env_recv and env_recv.strip():
        return Path(os.path.expandvars(env_recv.strip())).expanduser().resolve(strict=False)

    day_str = (today or date.today()).isoformat()
    if config.recv_dir:
        base = Path(os.path.expandvars(config.recv_dir)).expanduser()
    else:
        base = paths.default_recv_base
    return (base / day_str).resolve(strict=False)


def atomic_write_text(path: Path, text: str) -> None:
    """Atomically write UTF-8 text via sibling temporary file and os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.tmp-", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def init_config(paths: DeskDropPaths, *, force: bool = False) -> tuple[Path, bool]:
    """Initialize DeskDrop config.toml and log directory; returns (config_path, created_or_overwritten)."""
    paths.appdata_dir.mkdir(parents=True, exist_ok=True)
    paths.logs_dir.mkdir(parents=True, exist_ok=True)
    if paths.config_path.exists() and not force:
        return paths.config_path, False
    atomic_write_text(paths.config_path, DEFAULT_CONFIG_TEMPLATE)
    return paths.config_path, True


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _clean_log_field(value: str | None) -> str:
    if not value:
        return "-"
    cleaned = _CRLF_CTRL_RE.sub(" ", str(value)).replace("|", "/").strip()
    return cleaned[:240] if cleaned else "-"


class AuditLog:
    """Thread-safe append-only session audit logger.

    Security contract: NEVER log clipboard body text, PINs, session cookies, or QR tokens.
    """

    def __init__(self, log_path: Path) -> None:
        self.log_path = log_path
        self._lock = threading.Lock()

    def record(
        self,
        event: str,
        *,
        ip: str = "-",
        filename: str = "-",
        size_bytes: int | None = None,
        detail: str = "",
    ) -> str:
        ts = now_iso()
        b_str = "-" if size_bytes is None else str(int(size_bytes))
        parts = [
            ts,
            _clean_log_field(event).upper(),
            f"ip={_clean_log_field(ip)}",
            f"file={_clean_log_field(filename)}",
            f"bytes={b_str}",
        ]
        if detail:
            parts.append(f"detail={_clean_log_field(detail)}")
        line = " | ".join(parts)
        with self._lock:
            try:
                self.log_path.parent.mkdir(parents=True, exist_ok=True)
                with self.log_path.open("a", encoding="utf-8", newline="\n") as fh:
                    fh.write(line + "\n")
            except OSError:
                pass
        return line


def read_recent_session_log(log_path: Path, max_lines: int = 100) -> list[str]:
    """Read up to max_lines trailing lines from session.log."""
    if max_lines <= 0 or not log_path.is_file():
        return []
    try:
        dq: deque[str] = deque(maxlen=max_lines)
        with log_path.open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                stripped = line.rstrip("\r\n")
                if stripped:
                    dq.append(stripped)
        return list(dq)
    except OSError:
        return []
