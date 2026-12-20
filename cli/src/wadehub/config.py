"""Runtime paths, defaults, and safe filesystem path helpers for WadeCliHub."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

APP_NAME = "WadeCliHub"
DEFAULT_PORT = 8765
PORT_SEARCH_COUNT = 11  # 8765..8775

DEFAULT_SETTINGS: dict[str, Any] = {
    "theme": "system",
    "port": DEFAULT_PORT,
    "max_concurrent_tasks": 2,
    "sync_wait_ms": 2000,
    "heartbeat_grace_sec": 30,
    "startup_idle_sec": 60,
    "audit_retention_days": 90,
    "audit_max_entries": 10000,
}

MAX_QUEUE_SIZE = 20
BYE_GRACE_SEC = 1.5
BYE_EXIT_COUNTDOWN_SEC = 2.5
EXIT_COUNTDOWN_SEC = 5.0
WATCHDOG_INTERVAL_SEC = 1.0
MAX_OUTPUT_MEMORY_BYTES = 16 * 1024 * 1024
STDOUT_EXCERPT_MAX_BYTES = 2 * 1024
STDERR_MAX_BYTES = 4 * 1024
BOOT_NONCE_TTL_SEC = 60.0

_ENV_VAR_RE = re.compile(r"%([A-Za-z_][A-Za-z0-9_]*)%")
_ALLOWED_ENV_TOKENS = {"LOCALAPPDATA", "APPDATA", "USERPROFILE"}


@dataclass(frozen=True)
class HubPaths:
    """Resolved runtime directories and files for WadeCliHub."""

    app_data_dir: Path
    local_data_dir: Path
    overlay_path: Path
    logs_dir: Path
    operations_log_path: Path
    tasks_log_path: Path
    tmp_dir: Path
    lock_path: Path
    discovery_root: Path
    webui_dir: Path


def default_discovery_root() -> Path:
    """Return the default CLI discovery root (cli/tools)."""
    env_root = os.environ.get("WADEHUB_ROOT")
    if env_root:
        return Path(env_root).resolve()
    # src/wadehub/config.py -> src/wadehub -> src -> cli -> tools
    return Path(__file__).resolve().parents[2] / "tools"


def get_hub_paths(discovery_root: Path | None = None) -> HubPaths:
    """Resolve WadeCliHub configuration and local data paths."""
    home = Path.home()
    appdata_override = os.environ.get("WADEHUB_APPDATA_DIR")
    local_override = os.environ.get("WADEHUB_LOCALAPPDATA_DIR")

    if appdata_override:
        app_data_dir = Path(appdata_override).resolve()
    else:
        raw_appdata = os.environ.get("APPDATA")
        base_appdata = Path(raw_appdata) if raw_appdata else (home / "AppData" / "Roaming")
        app_data_dir = base_appdata / APP_NAME

    if local_override:
        local_data_dir = Path(local_override).resolve()
    else:
        raw_local = os.environ.get("LOCALAPPDATA")
        base_local = Path(raw_local) if raw_local else (home / "AppData" / "Local")
        local_data_dir = base_local / APP_NAME

    logs_dir = local_data_dir / "logs"
    resolved_root = Path(discovery_root).resolve() if discovery_root else default_discovery_root()
    webui_dir = Path(__file__).resolve().parent / "webui"

    return HubPaths(
        app_data_dir=app_data_dir,
        local_data_dir=local_data_dir,
        overlay_path=app_data_dir / "overlay.json",
        logs_dir=logs_dir,
        operations_log_path=logs_dir / "operations.jsonl",
        tasks_log_path=logs_dir / "tasks.jsonl",
        tmp_dir=local_data_dir / "tmp",
        lock_path=local_data_dir / "hub.lock",
        discovery_root=resolved_root,
        webui_dir=webui_dir,
    )


def expand_path_template(template: str) -> Path:
    """Expand allowlisted %APPDATA% / %LOCALAPPDATA% / %USERPROFILE% placeholders."""
    home = Path.home()
    mapping = {
        "LOCALAPPDATA": os.environ.get("LOCALAPPDATA") or str(home / "AppData" / "Local"),
        "APPDATA": os.environ.get("APPDATA") or str(home / "AppData" / "Roaming"),
        "USERPROFILE": os.environ.get("USERPROFILE") or str(home),
    }

    def _replace(match: re.Match[str]) -> str:
        key = match.group(1).upper()
        if key in _ALLOWED_ENV_TOKENS:
            return mapping[key]
        return match.group(0)

    expanded = _ENV_VAR_RE.sub(_replace, template)
    return Path(expanded)


def normalize_for_compare(path: Path) -> Path:
    """Resolve symlinks/.. and normalize case on Windows for containment checks."""
    resolved = path.resolve(strict=False)
    norm = os.path.normcase(str(resolved))
    return Path(norm)


def is_path_within(candidate: Path, allowed_roots: list[Path]) -> bool:
    """Return True if candidate resolves strictly within or equal to one of allowed_roots."""
    try:
        cand_norm = normalize_for_compare(candidate)
    except (OSError, ValueError):
        return False
    for root in allowed_roots:
        try:
            root_norm = normalize_for_compare(root)
            cand_norm.relative_to(root_norm)
            return True
        except (OSError, ValueError):
            continue
    return False


def is_system_root_dir(path: Path) -> bool:
    """Reject drive roots and critical OS directories for user-added allowlists."""
    try:
        resolved = path.resolve(strict=False)
    except (OSError, ValueError):
        return True
    if not resolved.is_absolute():
        return True
    if resolved == resolved.parent:
        return True
    norm = os.path.normcase(str(resolved)).rstrip("\\/")
    forbidden_exact: set[str] = set()
    for env_key in ("SYSTEMROOT", "WINDIR", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMDATA"):
        val = os.environ.get(env_key)
        if val:
            forbidden_exact.add(os.path.normcase(str(Path(val).resolve(strict=False))).rstrip("\\/"))
    if os.name != "nt":
        forbidden_exact.update({"/", "/bin", "/boot", "/dev", "/etc", "/lib", "/proc", "/root", "/sbin", "/sys", "/usr", "/var"})
    for base in forbidden_exact:
        if norm == base or norm.startswith(base + os.sep):
            # Allow user-specific AppData subdirectories; only OS roots are blocked.
            return True
    return False


def atomic_write_text(path: Path, text: str) -> None:
    """Atomically write UTF-8 text via sibling temporary file and os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with tmp_path.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def get_by_dot_path(data: Any, dot_path: str) -> Any:
    """Traverse dicts/lists using a dot-separated path; empty path returns data as-is."""
    if not dot_path:
        return data
    current = data
    for part in dot_path.split("."):
        if isinstance(current, dict):
            if part not in current:
                return None
            current = current[part]
        elif isinstance(current, list):
            try:
                idx = int(part)
                current = current[idx]
            except (ValueError, IndexError):
                return None
        else:
            return None
    return current


def has_dot_path(data: Any, dot_path: str) -> bool:
    """Return True if dot_path exists inside data."""
    if not dot_path:
        return True
    current = data
    for part in dot_path.split("."):
        if isinstance(current, dict):
            if part not in current:
                return False
            current = current[part]
        elif isinstance(current, list):
            try:
                idx = int(part)
                if idx < 0 or idx >= len(current):
                    return False
                current = current[idx]
            except ValueError:
                return False
        else:
            return False
    return True
