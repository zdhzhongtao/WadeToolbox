"""Scope normalization, config.toml `[memory.scopes]` loading, and cross-client firewall."""

from __future__ import annotations

import fnmatch
import os
import re
import tomllib
from pathlib import Path
from typing import Any, Mapping

from .models import MemoryError

_SLUG_CLEAN_RE = re.compile(r"[^a-z0-9._-]+")
_DRIVE_ROOT_RE = re.compile(r"^[a-z]:$")
_SEP_FOLD_RE = re.compile(r"[^a-z0-9]+")


def _slugify(raw: str) -> str:
    s = raw.strip().lower().replace(" ", "-")
    s = _SLUG_CLEAN_RE.sub("-", s).strip(".-_")
    if not s:
        raise MemoryError(f"非法的 scope 名称: {raw!r}")
    return s


def normalize_scope(scope: str) -> str:
    """Validate and normalize a scope string (`global`, `repo:<name>`, `client:<name>`)."""
    raw = (scope or "").strip()
    if not raw:
        raise MemoryError("scope 不能为空（可选: global / repo:<name> / client:<name>）")
    low = raw.lower()
    if low == "global":
        return "global"
    if ":" not in low:
        raise MemoryError(
            f"非法的 scope: {scope!r}（必须是 global、repo:<name> 或 client:<name>）"
        )
    prefix, name = low.split(":", 1)
    if prefix not in ("repo", "client"):
        raise MemoryError(
            f"非法的 scope 前缀: {prefix!r}（必须是 global、repo:<name> 或 client:<name>）"
        )
    return f"{prefix}:{_slugify(name)}"


def scope_to_dirname(scope: str) -> str:
    """Convert normalized scope to a Windows-safe directory name."""
    norm = normalize_scope(scope)
    if norm == "global":
        return "global"
    prefix, name = norm.split(":", 1)
    return f"{prefix}__{name}"


def dirname_to_scope(dirname: str) -> str:
    """Convert a Windows-safe memory directory name back into a normalized scope."""
    raw = (dirname or "").strip()
    if raw.lower() == "global":
        return "global"
    if "__" in raw:
        prefix, name = raw.split("__", 1)
        if prefix.lower() in ("repo", "client") and name.strip():
            return normalize_scope(f"{prefix}:{name}")
    raise MemoryError(f"无法从目录名识别 scope: {dirname!r}")


def _norm_path_for_match(path: str | Path) -> str:
    s = str(path).strip().replace("\\", "/")
    while "//" in s:
        s = s.replace("//", "/")
    if len(s) > 3 and s.endswith("/"):
        s = s.rstrip("/")
    return s.lower()


def load_scope_rules(config_path: Path) -> dict[str, str]:
    """Load `[memory.scopes]` path-prefix/glob mappings from `config.toml`."""
    if not config_path.exists():
        return {}
    raw_text = config_path.read_text(encoding="utf-8-sig")
    if not raw_text.strip():
        return {}
    data = tomllib.loads(raw_text)
    mem_sec = data.get("memory")
    if not isinstance(mem_sec, dict):
        return {}
    scopes_sec = mem_sec.get("scopes")
    if not isinstance(scopes_sec, dict):
        return {}
    rules: dict[str, str] = {}
    for pattern, scope_val in scopes_sec.items():
        pat = str(pattern).strip()
        if not pat or not isinstance(scope_val, str):
            continue
        rules[pat] = normalize_scope(scope_val)
    return rules


def _pattern_matches_cwd(norm_cwd: str, pattern: str) -> tuple[bool, int]:
    """Return `(matched, specificity_score)` for a prefix or glob pattern."""
    norm_pat = _norm_path_for_match(pattern)
    if not norm_pat:
        return False, 0
    has_glob = any(ch in norm_pat for ch in ("*", "?", "["))
    if has_glob:
        base_pat = norm_pat.rstrip("/")
        if fnmatch.fnmatchcase(norm_cwd, base_pat) or fnmatch.fnmatchcase(norm_cwd, base_pat + "/*"):
            # Longer literal prefix gives higher specificity
            literal_len = len(re.sub(r"[*?\[\]]+", "", base_pat))
            return True, literal_len
        return False, 0
    clean_pat = norm_pat.rstrip("/")
    if _DRIVE_ROOT_RE.match(clean_pat):
        if norm_cwd == clean_pat or norm_cwd.startswith(clean_pat + "/"):
            return True, len(clean_pat)
        return False, 0
    if norm_cwd == clean_pat or norm_cwd.startswith(clean_pat + "/"):
        return True, len(clean_pat)
    return False, 0


def _detect_git_repo_scope(cwd: Path, *, max_depth: int = 8) -> str | None:
    try:
        cur = cwd.resolve(strict=False)
    except OSError:
        cur = cwd
    for _ in range(max_depth + 1):
        try:
            if (cur / ".git").exists():
                if cur.name:
                    return normalize_scope(f"repo:{cur.name}")
                return None
        except OSError:
            return None
        parent = cur.parent
        if parent == cur:
            break
        cur = parent
    return None


def resolve_cwd_scopes(
    cwd: str | Path | None,
    scope_rules: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Resolve `cwd` to the strict firewall allowlist: `global` + matched `client:*` + matched `repo:*`."""
    rules = scope_rules or {}
    if not cwd:
        return {
            "cwd": "",
            "client_scope": None,
            "repo_scope": None,
            "allowed_scopes": ["global"],
            "matched_rules": [],
        }
    raw_cwd = str(cwd).strip()
    norm_cwd = _norm_path_for_match(raw_cwd)

    best_client: tuple[int, str, str] | None = None
    best_repo: tuple[int, str, str] | None = None
    for pattern, scope_val in rules.items():
        norm_scope = normalize_scope(scope_val)
        matched, score = _pattern_matches_cwd(norm_cwd, pattern)
        if not matched:
            continue
        if norm_scope.startswith("client:"):
            if best_client is None or score > best_client[0]:
                best_client = (score, norm_scope, pattern)
        elif norm_scope.startswith("repo:"):
            if best_repo is None or score > best_repo[0]:
                best_repo = (score, norm_scope, pattern)

    client_scope = best_client[1] if best_client else None
    repo_scope = best_repo[1] if best_repo else _detect_git_repo_scope(Path(raw_cwd))

    allowed: list[str] = ["global"]
    if client_scope and client_scope not in allowed:
        allowed.append(client_scope)
    if repo_scope and repo_scope not in allowed:
        allowed.append(repo_scope)

    matched_rules: list[dict[str, str]] = []
    if best_client:
        matched_rules.append({"pattern": best_client[2], "scope": best_client[1]})
    if best_repo:
        matched_rules.append({"pattern": best_repo[2], "scope": best_repo[1]})

    return {
        "cwd": raw_cwd,
        "client_scope": client_scope,
        "repo_scope": repo_scope,
        "allowed_scopes": allowed,
        "matched_rules": matched_rules,
    }


def _fold_for_claude_match(text: str) -> str:
    cleaned = text.strip().lower().replace("*", "")
    return _SEP_FOLD_RE.sub("-", cleaned).strip("-")


def infer_scope_from_claude_dir(
    dir_name: str,
    scope_rules: Mapping[str, str] | None = None,
) -> str:
    """Infer scope from a Claude Code encoded project directory name.

    Example: `C--1A-Work-Carlsberg-Code-ChinaOnePlanGit` matches `C:\\1A.Work\\Carlsberg*` -> `client:carlsberg`.
    Home directories like `C--Users-zdhzh` fall back to `global`.
    """
    raw = (dir_name or "").strip()
    if not raw:
        return "global"
    folded_dir = _fold_for_claude_match(raw)
    rules = scope_rules or {}

    best: tuple[int, str] | None = None
    for pattern, scope_val in rules.items():
        norm_scope = normalize_scope(scope_val)
        folded_pat = _fold_for_claude_match(pattern)
        if not folded_pat:
            continue
        if folded_dir == folded_pat or folded_dir.startswith(folded_pat + "-") or (
            "*" in pattern and folded_dir.startswith(folded_pat)
        ):
            score = len(folded_pat)
            if best is None or score > best[0]:
                best = (score, norm_scope)
    if best is not None:
        return best[1]

    # Heuristic fallback for user home dirs
    if re.match(r"^[a-z]-users-[^-\s]+$", folded_dir):
        return "global"
    parts = [p for p in folded_dir.split("-") if p]
    if parts:
        # Use trailing repo/folder segment only if clearly not a bare drive root
        tail = parts[-1]
        if len(parts) >= 2 and tail not in ("code", "src", "work", "desktop"):
            return normalize_scope(f"repo:{tail}")
    return "global"


def effective_default_cwd(default_cwd: str | None = None) -> str:
    if default_cwd and str(default_cwd).strip():
        return str(default_cwd).strip()
    try:
        return os.getcwd()
    except OSError:
        return ""
