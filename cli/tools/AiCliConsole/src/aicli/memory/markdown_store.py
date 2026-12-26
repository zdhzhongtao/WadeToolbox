"""Human-readable Markdown + YAML frontmatter store (`%APPDATA%\\AiCliConsole\\hub\\memories\\`)."""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any

from .models import (
    MemoryError,
    MemoryItem,
    compute_content_hash,
    normalize_kind,
    normalize_status,
    normalize_tags,
    now_iso,
    validate_memory_id,
)
from .scope import dirname_to_scope, normalize_scope, scope_to_dirname

_FRONTMATTER_RE = re.compile(r"^---\r?\n(.*?)\r?\n---(?:\r?\n|$)", re.DOTALL)


def _replace_with_retry(src: Path, dst: Path, *, attempts: int = 3, delay: float = 0.05) -> None:
    last_exc: OSError | None = None
    for i in range(attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError as exc:
            last_exc = exc
            if i + 1 < attempts:
                time.sleep(delay)
    assert last_exc is not None
    raise last_exc


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.mem.{os.getpid()}.tmp"
    data = text.encode("utf-8")
    try:
        with tmp.open("wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        _replace_with_retry(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _yaml_quote(val: str) -> str:
    # JSON string escaping is a valid double-quoted YAML scalar for all single-line strings.
    return json.dumps(val, ensure_ascii=False)


def _yaml_unquote(raw: str) -> str:
    s = raw.strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        try:
            parsed = json.loads(s)
            return str(parsed)
        except json.JSONDecodeError:
            return s[1:-1]
    if len(s) >= 2 and s[0] == "'" and s[-1] == "'":
        return s[1:-1].replace("''", "'")
    return s


def _parse_inline_list(raw: str) -> list[str]:
    inner = raw.strip()[1:-1].strip()
    if not inner:
        return []
    items: list[str] = []
    cur: list[str] = []
    in_quote: str | None = None
    escaped = False
    for ch in inner:
        if escaped:
            cur.append(ch)
            escaped = False
            continue
        if ch == "\\" and in_quote == '"':
            cur.append(ch)
            escaped = True
            continue
        if in_quote:
            cur.append(ch)
            if ch == in_quote:
                in_quote = None
            continue
        if ch in ('"', "'"):
            in_quote = ch
            cur.append(ch)
            continue
        if ch == ",":
            tok = "".join(cur).strip()
            if tok:
                items.append(_yaml_unquote(tok))
            cur = []
            continue
        cur.append(ch)
    tail = "".join(cur).strip()
    if tail:
        items.append(_yaml_unquote(tail))
    return items


def parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """Parse a lightweight YAML frontmatter subset and return `(fields, body)`."""
    clean = text.lstrip("\ufeff")
    m = _FRONTMATTER_RE.match(clean)
    if not m:
        return {}, clean.strip("\r\n")
    block = m.group(1)
    body = clean[m.end() :]
    if body.startswith("\r\n"):
        body = body[2:]
    elif body.startswith("\n"):
        body = body[1:]

    fields: dict[str, Any] = {}
    lines = block.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            i += 1
            continue
        if ":" not in line or line.startswith((" ", "\t")):
            i += 1
            continue
        key, val = line.split(":", 1)
        key = key.strip()
        val_s = val.strip()
        if val_s in (">", "|", ">-", "|-"):
            collected: list[str] = []
            j = i + 1
            while j < len(lines) and (lines[j].startswith((" ", "\t")) or not lines[j].strip()):
                if lines[j].strip():
                    collected.append(lines[j].strip())
                j += 1
            joiner = "\n" if val_s.startswith("|") else " "
            fields[key] = joiner.join(collected).strip()
            i = j
            continue
        if not val_s:
            # Check for YAML list items or nested block
            list_items: list[str] = []
            j = i + 1
            saw_list = False
            while j < len(lines):
                nxt = lines[j]
                nxt_s = nxt.strip()
                if not nxt_s:
                    j += 1
                    continue
                if nxt_s.startswith("- ") and nxt.startswith((" ", "\t")):
                    saw_list = True
                    list_items.append(_yaml_unquote(nxt_s[2:]))
                    j += 1
                    continue
                if nxt.startswith((" ", "\t")):
                    j += 1
                    continue
                break
            fields[key] = list_items if saw_list else ""
            i = j
            continue
        if val_s.startswith("[") and val_s.endswith("]"):
            fields[key] = _parse_inline_list(val_s)
            i += 1
            continue
        fields[key] = _yaml_unquote(val_s)
        i += 1
    return fields, body.rstrip("\r\n")


def render_memory_markdown(item: MemoryItem) -> str:
    """Serialize a `MemoryItem` to canonical YAML-frontmatter Markdown."""
    norm_id = validate_memory_id(item.id)
    norm_scope = normalize_scope(item.scope)
    norm_kind = normalize_kind(item.kind)
    norm_status = normalize_status(item.status)
    norm_tags = normalize_tags(item.tags)
    created = item.created or now_iso()
    updated = item.updated or created
    tags_yaml = "[" + ", ".join(_yaml_quote(t) for t in norm_tags) + "]"
    fm_lines = [
        "---",
        f"id: {_yaml_quote(norm_id)}",
        f"title: {_yaml_quote(item.title)}",
        f"scope: {_yaml_quote(norm_scope)}",
        f"kind: {_yaml_quote(norm_kind)}",
        f"tags: {tags_yaml}",
        f"status: {_yaml_quote(norm_status)}",
        f"source: {_yaml_quote(item.source or 'manual')}",
        f"created: {_yaml_quote(created)}",
        f"updated: {_yaml_quote(updated)}",
        "---",
        "",
    ]
    body = (item.content or "").replace("\r\n", "\n").rstrip("\n")
    return "\n".join(fm_lines) + (body + "\n" if body else "")


def memory_file_path(memory_md_dir: Path, scope: str, mem_id: str) -> Path:
    return memory_md_dir / scope_to_dirname(scope) / f"{validate_memory_id(mem_id)}.md"


def write_memory_file(memory_md_dir: Path, item: MemoryItem) -> Path:
    """Atomically persist `item` to `<memory_md_dir>/<scope_dir>/<id>.md`."""
    target = memory_file_path(memory_md_dir, item.scope, item.id)
    text = render_memory_markdown(item)
    _atomic_write_text(target, text)
    item.file_path = str(target)
    item.content_hash = compute_content_hash(text)
    return target


def move_or_write_memory_file(
    memory_md_dir: Path,
    item: MemoryItem,
    old_path: Path | None,
) -> Path:
    """Write `item` to its canonical location and remove `old_path` if scope/id changed."""
    new_path = write_memory_file(memory_md_dir, item)
    if old_path is not None and old_path.exists():
        try:
            if old_path.resolve() != new_path.resolve():
                old_path.unlink()
        except OSError:
            pass
    return new_path


def parse_memory_file(path: Path) -> MemoryItem:
    """Parse a single Markdown memory file into a validated `MemoryItem`."""
    raw = path.read_text(encoding="utf-8-sig")
    fm, body = parse_frontmatter(raw)
    if not fm:
        raise MemoryError(f"记忆文件缺少 YAML frontmatter: {path}")

    raw_id = str(fm.get("id") or path.stem).strip()
    mem_id = validate_memory_id(raw_id)
    title = str(fm.get("title") or mem_id).strip()
    raw_scope = str(fm.get("scope") or "").strip()
    if raw_scope:
        scope = normalize_scope(raw_scope)
    else:
        scope = dirname_to_scope(path.parent.name)
    kind = normalize_kind(str(fm.get("kind") or "fact"))
    status = normalize_status(str(fm.get("status") or "active"))
    raw_tags = fm.get("tags")
    if isinstance(raw_tags, list):
        tags = normalize_tags(raw_tags)
    elif isinstance(raw_tags, str):
        tags = normalize_tags(raw_tags)
    else:
        tags = []
    source = str(fm.get("source") or "manual").strip() or "manual"
    created = str(fm.get("created") or "").strip()
    updated = str(fm.get("updated") or created).strip()
    content_hash = compute_content_hash(raw.replace("\r\n", "\n"))
    return MemoryItem(
        id=mem_id,
        title=title,
        scope=scope,
        kind=kind,
        tags=tags,
        status=status,
        source=source,
        created=created,
        updated=updated,
        content=body,
        file_path=str(path),
        content_hash=content_hash,
    )


def scan_memory_files(
    memory_md_dir: Path,
) -> tuple[list[tuple[MemoryItem, int]], list[dict[str, str]]]:
    """Recursively scan Markdown memory files under `memory_md_dir`."""
    if not memory_md_dir.exists() or not memory_md_dir.is_dir():
        return [], []
    found: list[tuple[MemoryItem, int]] = []
    errors: list[dict[str, str]] = []
    for path in sorted(memory_md_dir.rglob("*.md")):
        if not path.is_file() or path.name.startswith("."):
            continue
        try:
            st = path.stat()
            item = parse_memory_file(path)
            found.append((item, int(st.st_mtime_ns)))
        except (OSError, UnicodeDecodeError, MemoryError) as exc:
            errors.append({"path": str(path), "error": str(exc)})
    return found, errors
