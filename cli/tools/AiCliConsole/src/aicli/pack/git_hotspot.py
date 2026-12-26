"""Safe, read-only Git hotspot collector (`git log --since=90.days --name-only`)."""

from __future__ import annotations

import re
import subprocess
import time
from collections import Counter
from pathlib import Path

from .models import GitHotspotResult
from .scanner import is_ignored_dir, is_sensitive_filename

_DEFAULT_TIMEOUT = 10
_GIT_ESCAPE_RE = re.compile(r'\\([0-7]{3}|["\\abfnrtv])')
_SIMPLE_ESCAPES = {
    '"': b'"',
    "\\": b"\\",
    "a": b"\a",
    "b": b"\b",
    "f": b"\f",
    "n": b"\n",
    "r": b"\r",
    "t": b"\t",
    "v": b"\v",
}


def _unescape_git_path(raw_line: str) -> str:
    """Decode Git C-quoted octal UTF-8 paths (e.g. ``"docs/\\344\\275\\277.md"``)."""
    s = raw_line.strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        inner = s[1:-1]
        out = bytearray()
        pos = 0
        for m in _GIT_ESCAPE_RE.finditer(inner):
            out.extend(inner[pos : m.start()].encode("utf-8", errors="surrogateescape"))
            tok = m.group(1)
            if len(tok) == 3 and tok.isdigit():
                out.append(int(tok, 8) & 0xFF)
            else:
                out.extend(_SIMPLE_ESCAPES.get(tok, tok.encode("utf-8")))
            pos = m.end()
        out.extend(inner[pos:].encode("utf-8", errors="surrogateescape"))
        s = out.decode("utf-8", errors="replace")
    return s.replace("\\", "/")


def _is_sensitive_or_ignored(rel_posix: str) -> bool:
    parts = [p for p in rel_posix.split("/") if p]
    if not parts:
        return True
    if any(is_ignored_dir(p) for p in parts[:-1]):
        return True
    return is_sensitive_filename(parts[-1])


def collect_git_hotspots(repo_path: Path, *, timeout: int = _DEFAULT_TIMEOUT) -> GitHotspotResult:
    """Collect 90-day file change counts via read-only `git log`, degrading gracefully if unavailable."""
    t0 = time.perf_counter()
    cmd = [
        "git",
        "-C",
        str(repo_path),
        "log",
        "--since=90.days",
        "--name-only",
        "--pretty=format:",
    ]
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
            timeout=timeout,
            creationflags=creationflags,
            check=False,
        )
    except FileNotFoundError:
        return GitHotspotResult(
            available=False,
            reason="git_not_found",
            duration_ms=int((time.perf_counter() - t0) * 1000),
        )
    except subprocess.TimeoutExpired:
        return GitHotspotResult(
            available=False,
            reason="git_timeout",
            duration_ms=int((time.perf_counter() - t0) * 1000),
        )
    except OSError as exc:
        return GitHotspotResult(
            available=False,
            reason=f"git_os_error:{exc.__class__.__name__}",
            duration_ms=int((time.perf_counter() - t0) * 1000),
        )

    duration_ms = int((time.perf_counter() - t0) * 1000)
    if proc.returncode != 0:
        err = (proc.stderr or "").strip().lower()
        reason = "not_a_git_repo" if "not a git repository" in err else f"git_exit_{proc.returncode}"
        return GitHotspotResult(available=False, reason=reason, duration_ms=duration_ms)

    counts: Counter[str] = Counter()
    for raw_line in (proc.stdout or "").splitlines():
        rel = _unescape_git_path(raw_line)
        if not rel or _is_sensitive_or_ignored(rel):
            continue
        counts[rel] += 1

    return GitHotspotResult(
        available=True,
        reason="",
        counts=dict(counts),
        duration_ms=duration_ms,
    )
