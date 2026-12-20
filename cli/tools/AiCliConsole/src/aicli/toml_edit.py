"""Surgical line-based TOML editor preserving comments, ordering, and unrelated tables.

Uses Python 3.13 stdlib `tomllib` to validate every edited document.
Supports:
- multi-line values (triple-quoted strings, multi-line arrays / inline tables)
- dotted keys and inline tables (no duplicate table append)
- line comments that do not track inside strings
- quoted keys with full basic-string unescaping (\\t \\n \\uXXXX ...)
"""

from __future__ import annotations

import json
import re
import tomllib
from typing import Any, Mapping, Sequence

_BARE_KEY_RE = re.compile(r"[A-Za-z0-9_-]+")
_ESCAPE_MAP = {"b": "\b", "t": "\t", "n": "\n", "f": "\f", "r": "\r", '"': '"', "\\": "\\"}


def _format_key_part(part: str) -> str:
    if re.fullmatch(r"[A-Za-z0-9_-]+", part):
        return part
    return json.dumps(part, ensure_ascii=False)


def format_table_header(table_path: Sequence[str]) -> str:
    return "[" + ".".join(_format_key_part(p) for p in table_path) + "]"


def format_toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(format_toml_value(v) for v in value) + "]"
    if isinstance(value, Mapping):
        items = [f"{_format_key_part(str(k))} = {format_toml_value(v)}" for k, v in value.items()]
        return "{ " + ", ".join(items) + " }" if items else "{}"
    raise TypeError(f"不支持的 TOML 值类型: {type(value).__name__}")


def _unescape_basic(raw: str) -> str:
    """Unescape the content of a TOML basic string key (without surrounding quotes)."""
    if "\\" not in raw:
        return raw
    out: list[str] = []
    i = 0
    n = len(raw)
    while i < n:
        ch = raw[i]
        if ch != "\\":
            out.append(ch)
            i += 1
            continue
        i += 1
        if i >= n:
            out.append("\\")
            break
        esc = raw[i]
        i += 1
        if esc in _ESCAPE_MAP:
            out.append(_ESCAPE_MAP[esc])
        elif esc == "u" and i + 4 <= n:
            try:
                out.append(chr(int(raw[i : i + 4], 16)))
                i += 4
            except ValueError:
                out.append("\\u")
        elif esc == "U" and i + 8 <= n:
            try:
                out.append(chr(int(raw[i : i + 8], 16)))
                i += 8
            except ValueError:
                out.append("\\U")
        else:
            out.append(esc)
    return "".join(out)


def _parse_key_parts(raw: str, *, start: int = 0, stop_at_equals: bool = False) -> tuple[tuple[str, ...], int] | None:
    """Parse a dotted key starting at `start`.

    Returns (parts, next_index). When `stop_at_equals` is True, parsing succeeds only if the
    key is followed by `=` (next_index points just after `=`).
    """
    parts: list[str] = []
    pos = start
    n = len(raw)
    while pos < n:
        while pos < n and raw[pos] in " \t":
            pos += 1
        if pos >= n:
            return None
        ch = raw[pos]
        if ch == '"':
            j = pos + 1
            escaped = False
            closed = False
            while j < n:
                c = raw[j]
                if escaped:
                    escaped = False
                    j += 1
                    continue
                if c == "\\":
                    escaped = True
                    j += 1
                    continue
                if c == '"':
                    closed = True
                    break
                j += 1
            if not closed:
                return None
            parts.append(_unescape_basic(raw[pos + 1 : j]))
            pos = j + 1
        elif ch == "'":
            j = raw.find("'", pos + 1)
            if j < 0:
                return None
            parts.append(raw[pos + 1 : j])
            pos = j + 1
        else:
            m = _BARE_KEY_RE.match(raw, pos)
            if not m:
                return None
            parts.append(m.group(0))
            pos = m.end()
        while pos < n and raw[pos] in " \t":
            pos += 1
        if pos < n and raw[pos] == ".":
            pos += 1
            continue
        if stop_at_equals:
            if pos < n and raw[pos] == "=":
                return tuple(parts), pos + 1
            return None
        if pos == n:
            return tuple(parts), pos
        return None
    return (tuple(parts), pos) if parts else None


def _parse_dotted_key(raw: str) -> tuple[str, ...] | None:
    parsed = _parse_key_parts(raw, stop_at_equals=False)
    if parsed is None:
        return None
    parts, end = parsed
    if raw[end:].strip():
        return None
    return parts


def _parse_header_line(line: str) -> tuple[str, ...] | None:
    s = line.strip()
    if not s.startswith("[") or s.startswith("[["):
        return None
    # Strip trailing comment outside quotes
    in_quote: str | None = None
    escaped = False
    end_idx = -1
    depth = 0
    for i, ch in enumerate(s):
        if escaped:
            escaped = False
            continue
        if in_quote == '"' and ch == "\\":
            escaped = True
            continue
        if in_quote:
            if ch == in_quote:
                in_quote = None
            continue
        if ch in ('"', "'"):
            in_quote = ch
        elif ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                end_idx = i
                break
    if end_idx == -1:
        return None
    trailing = s[end_idx + 1 :].strip()
    if trailing and not trailing.startswith("#"):
        return None
    inner = s[1:end_idx].strip()
    return _parse_dotted_key(inner)


def _is_array_of_tables_header(line: str) -> tuple[str, ...] | None:
    s = line.strip()
    if not s.startswith("[["):
        return None
    in_quote: str | None = None
    escaped = False
    end_idx = -1
    for i in range(2, len(s)):
        ch = s[i]
        if escaped:
            escaped = False
            continue
        if in_quote == '"' and ch == "\\":
            escaped = True
            continue
        if in_quote:
            if ch == in_quote:
                in_quote = None
            continue
        if ch in ('"', "'"):
            in_quote = ch
        elif ch == "]" and i + 1 < len(s) and s[i + 1] == "]":
            end_idx = i
            break
    if end_idx == -1:
        return None
    trailing = s[end_idx + 2 :].strip()
    if trailing and not trailing.startswith("#"):
        return None
    inner = s[2:end_idx].strip()
    return _parse_dotted_key(inner)


def _scan_value(line: str, start: int, ml_quote: str | None, depth: int) -> tuple[str | None, int, int]:
    """Scan a value fragment from `start`, tracking multi-line strings and bracket depth.

    Returns (new_ml_quote, new_depth, comment_index or -1).
    """
    i = start
    n = len(line)
    while i < n:
        if ml_quote is not None:
            if ml_quote == '"""':
                ch = line[i]
                if ch == "\\":
                    i += 2
                    continue
                if line[i : i + 3] == '"""':
                    ml_quote = None
                    i += 3
                    continue
                i += 1
                continue
            # literal multi-line '''
            if line[i : i + 3] == "'''":
                ml_quote = None
                i += 3
                continue
            i += 1
            continue

        ch = line[i]
        if ch == "#":
            return ml_quote, depth, i
        if line[i : i + 3] in ('"""', "'''"):
            ml_quote = line[i : i + 3]
            i += 3
            continue
        if ch == '"':
            # single-line basic string
            i += 1
            while i < n:
                c = line[i]
                if c == "\\":
                    i += 2
                    continue
                if c == '"':
                    i += 1
                    break
                i += 1
            continue
        if ch == "'":
            j = line.find("'", i + 1)
            if j < 0:
                i = n
                break
            i = j + 1
            continue
        if ch in "[{":
            depth += 1
        elif ch in "]}":
            depth = max(0, depth - 1)
        i += 1
    return ml_quote, depth, -1


class _LineInfo:
    __slots__ = (
        "kind",
        "table_path",
        "key_rel",
        "key_abs",
        "value_start",
        "start_line",
        "end_line",
        "comment",
    )

    def __init__(
        self,
        kind: str,
        table_path: tuple[str, ...] = (),
        key_rel: tuple[str, ...] = (),
        key_abs: tuple[str, ...] = (),
        value_start: int = 0,
        start_line: int = -1,
        end_line: int = -1,
        comment: str = "",
    ) -> None:
        self.kind = kind  # 'header_table' | 'header_array' | 'assign' | 'neutral' | 'cont'
        self.table_path = table_path
        self.key_rel = key_rel
        self.key_abs = key_abs
        self.value_start = value_start
        self.start_line = start_line
        self.end_line = end_line
        self.comment = comment


def _classify_lines(raw_lines: list[str]) -> list[_LineInfo]:
    """Classify each line of a TOML document, tracking continuations across lines."""
    infos: list[_LineInfo] = []
    current_table: tuple[str, ...] = ()
    ml_quote: str | None = None
    depth = 0
    i = 0
    total = len(raw_lines)
    while i < total:
        line = raw_lines[i]
        if ml_quote is not None or depth > 0:
            ml_quote, depth, _ = _scan_value(line, 0, ml_quote, depth)
            infos.append(_LineInfo("cont", current_table))
            i += 1
            continue

        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            infos.append(_LineInfo("neutral", current_table))
            i += 1
            continue

        arr_hdr = _is_array_of_tables_header(line) if stripped.startswith("[[") else None
        if arr_hdr is not None:
            infos.append(_LineInfo("header_array", arr_hdr, key_abs=arr_hdr))
            current_table = arr_hdr
            i += 1
            continue
        hdr = _parse_header_line(line) if stripped.startswith("[") else None
        if hdr is not None:
            infos.append(_LineInfo("header_table", hdr, key_abs=hdr))
            current_table = hdr
            i += 1
            continue

        parsed = _parse_key_parts(line, start=0, stop_at_equals=True)
        if parsed is not None:
            rel_parts, val_start = parsed
            comment_idx = -1
            end_line = i
            # First scan remainder of this line
            ml2, depth2, cidx = _scan_value(line, val_start, None, 0)
            comment_idx = cidx
            # Scan following continuation lines until strings/brackets close
            j = i + 1
            while (ml2 is not None or depth2 > 0) and j < total:
                ml2, depth2, _ = _scan_value(raw_lines[j], 0, ml2, depth2)
                j += 1
            end_line = j - 1
            comment = ""
            if comment_idx >= 0:
                k = comment_idx
                while k > 0 and line[k - 1] in " \t":
                    k -= 1
                comment = line[k:].rstrip()
            infos.append(
                _LineInfo(
                    "assign",
                    current_table,
                    key_rel=rel_parts,
                    key_abs=current_table + rel_parts,
                    value_start=val_start,
                    start_line=i,
                    end_line=end_line,
                    comment=comment,
                )
            )
            for _ in range(i + 1, j):
                infos.append(_LineInfo("cont", current_table))
            i = j
            continue

        infos.append(_LineInfo("neutral", current_table))
        i += 1
    return infos


def _detect_newline(text: str) -> str:
    if "\r\n" in text:
        return "\r\n"
    return "\n"


def _render_key(parts: Sequence[str]) -> str:
    return ".".join(_format_key_part(p) for p in parts)


def _find_section_end(
    infos: list[_LineInfo],
    start: int,
    default_end: int,
) -> int:
    """Return index of the first header line at/after `start` (or default_end)."""
    for idx in range(start, default_end):
        if infos[idx].kind in ("header_table", "header_array"):
            return idx
    return default_end


def _insertion_index(raw_lines: list[str], infos: list[_LineInfo], sec_end: int, *, has_next_header: bool) -> int:
    """Compute where to append missing keys inside a section.

    Never splits a multi-line value. When another table header follows, step back over the
    blank/comment block directly above it (those comments usually describe the next table).
    """
    idx = sec_end
    while idx > 0:
        info = infos[idx - 1]
        if info.kind == "cont":
            break
        if info.kind == "neutral":
            stripped = raw_lines[idx - 1].strip()
            if stripped == "" or (has_next_header and stripped.startswith("#")):
                idx -= 1
                continue
        break
    return idx


def _render_assignment_line(
    indent: str,
    key_parts: Sequence[str],
    value: Any,
    comment: str,
) -> str:
    rendered = f"{indent}{_render_key(key_parts)} = {format_toml_value(value)}"
    if comment:
        rendered += comment
    return rendered


def set_toml_keys(
    text: str,
    table_path: Sequence[str],
    updates: Mapping[str, Any],
    remove_keys: Sequence[str] = (),
) -> str:
    """Update/insert/remove keys in a single TOML table while preserving everything else.

    `table_path` is `()` for the root document table, or e.g. `("providers", "volc")`.
    Validates both input (if non-empty) and output via `tomllib.loads()`.
    """
    has_bom = text.startswith("\ufeff")
    body = text[1:] if has_bom else text
    if body.strip():
        tomllib.loads(body)

    nl = _detect_newline(body) if body else "\n"
    raw_lines = body.splitlines()
    target = tuple(table_path)
    remove_set = set(remove_keys)
    updates = dict(updates)
    infos = _classify_lines(raw_lines)

    # 1) Explicit [target] table header
    hdr_idx = -1
    for idx, info in enumerate(infos):
        if info.kind == "header_table" and info.table_path == target:
            hdr_idx = idx
            break

    if hdr_idx >= 0 or target == ():
        if target == ():
            sec_start = 0
            sec_end = _find_section_end(infos, 0, len(raw_lines))
        else:
            sec_start = hdr_idx + 1
            sec_end = _find_section_end(infos, sec_start, len(raw_lines))
        updated_keys: set[str] = set()
        out_section: list[str] = []
        # 目标表内已有形如 `a.b = 1` 的点分键时，直接更新 `a` 会生成非法 TOML（同时出现 a 与 a.b）
        dotted_roots = {
            info.key_rel[0]
            for info in infos[sec_start:sec_end]
            if info.kind == "assign" and len(info.key_rel) > 1
        }
        conflicting = sorted(k for k in (set(updates) | remove_set) if k in dotted_roots)
        if conflicting:
            raise ValueError(
                "配置节内存在点分键（" + ", ".join(k + ".…" for k in conflicting) + "），"
                "无法安全更新同名键；请先手工整理该节配置后重试。"
            )
        idx = sec_start
        while idx < sec_end:
            info = infos[idx]
            if info.kind == "assign" and len(info.key_rel) == 1:
                key = info.key_rel[0]
                end = min(info.end_line, sec_end - 1)
                if key in updates:
                    indent = raw_lines[idx][: len(raw_lines[idx]) - len(raw_lines[idx].lstrip())]
                    comment = info.comment if end == idx else ""
                    out_section.append(
                        _render_assignment_line(indent, (key,), updates[key], comment)
                    )
                    updated_keys.add(key)
                    idx = end + 1
                    continue
                if key in remove_set:
                    idx = end + 1
                    continue
            out_section.append(raw_lines[idx])
            idx += 1

        missing = [(k, v) for k, v in updates.items() if k not in updated_keys]
        if missing:
            out_infos = _classify_lines(out_section)
            local_insert = _insertion_index(
                out_section,
                out_infos,
                len(out_section),
                has_next_header=sec_end < len(raw_lines),
            )
            if target == () and local_insert == 0:
                # 根表插入新键时保留文件开头的注释块在最上方
                j = 0
                while j < len(out_section) and (out_section[j].strip().startswith("#") or out_section[j].strip() == ""):
                    j += 1
                local_insert = j
            to_insert = [f"{_format_key_part(k)} = {format_toml_value(v)}" for k, v in missing]
            out_section = out_section[:local_insert] + to_insert + out_section[local_insert:]

        out_lines = raw_lines[:sec_start] + out_section + raw_lines[sec_end:]
        return _finalize_toml(out_lines, nl, has_bom, body)

    # 2) Inline-table definition: target table is defined by `a.b = { ... }`
    inline_idx = -1
    for idx, info in enumerate(infos):
        if info.kind == "assign" and info.key_abs == target:
            raw_value = _slice_value(raw_lines, info)
            if raw_value.lstrip().startswith("{"):
                inline_idx = idx
                break
    if inline_idx >= 0:
        info = infos[inline_idx]
        raw_value = _slice_value(raw_lines, info)
        try:
            parsed = tomllib.loads("v = " + raw_value)["v"]
        except tomllib.TOMLDecodeError as exc:
            raise ValueError(f"无法解析现有内联表 {'.'.join(target)}: {exc}") from exc
        if not isinstance(parsed, dict):
            raise ValueError(f"目标 {'.'.join(target)} 不是有效的 TOML 表")
        merged: dict[str, Any] = dict(parsed)
        for key in remove_set:
            if key not in updates:
                merged.pop(key, None)
        for key, value in updates.items():
            merged[key] = value
        line = raw_lines[inline_idx]
        eq_pos = line.find("=", 0)
        indent = line[: len(line) - len(line.lstrip())]
        key_prefix = line[:eq_pos].rstrip() if eq_pos > 0 else _render_key(info.key_rel)
        rendered = f"{indent}{key_prefix.strip()} = {format_toml_value(merged)}"
        if info.end_line == inline_idx and info.comment:
            rendered += info.comment
        out_lines = (
            raw_lines[:inline_idx]
            + [rendered]
            + raw_lines[info.end_line + 1 :]
        )
        return _finalize_toml(out_lines, nl, has_bom, body)

    # 3) Dotted-key definitions: assignments whose absolute key starts with target + (something)
    dotted_assigns = [
        idx
        for idx, info in enumerate(infos)
        if info.kind == "assign"
        and len(info.key_abs) > len(target)
        and info.key_abs[: len(target)] == target
    ]
    if dotted_assigns:
        context_table = infos[dotted_assigns[0]].table_path
        # Only handle consistent single context; otherwise fall through to error-free append
        same_context = all(infos[i].table_path == context_table for i in dotted_assigns)
        if same_context:
            consumed: set[int] = set()
            updated_abs: set[tuple[str, ...]] = set()
            for idx in dotted_assigns:
                info = infos[idx]
                rel_from_target = info.key_abs[len(target) :]
                if len(rel_from_target) != 1:
                    continue
                key = rel_from_target[0]
                if key in updates:
                    indent = raw_lines[idx][: len(raw_lines[idx]) - len(raw_lines[idx].lstrip())]
                    relative_key = info.key_abs[len(context_table) :]
                    comment = info.comment if info.end_line == idx else ""
                    for k in range(idx + 1, info.end_line + 1):
                        consumed.add(k)
                    raw_lines[idx] = _render_assignment_line(indent, relative_key, updates[key], comment)
                    updated_abs.add(info.key_abs)
                elif key in remove_set:
                    for k in range(idx, info.end_line + 1):
                        consumed.add(k)
            out_lines = [ln for i, ln in enumerate(raw_lines) if i not in consumed]
            # Insert missing keys as dotted assignments at end of the context section
            ctx_infos = _classify_lines(out_lines)
            # find context section bounds
            ctx_hdr = -1
            for j, ci in enumerate(ctx_infos):
                if ci.kind == "header_table" and ci.table_path == context_table:
                    ctx_hdr = j
                    break
            ctx_start = ctx_hdr + 1 if ctx_hdr >= 0 else (0 if context_table == () else -1)
            if ctx_start >= 0:
                ctx_end = _find_section_end(ctx_infos, ctx_start, len(out_lines))
                missing = [(k, v) for k, v in updates.items() if target + (k,) not in updated_abs]
                # also drop missing keys that were removed? removal doesn't need insertion
                missing = [(k, v) for k, v in missing if k not in remove_set]
                if missing:
                    insert_at = _insertion_index(
                        out_lines, ctx_infos, ctx_end, has_next_header=ctx_end < len(out_lines)
                    )
                    inserted = [
                        _render_assignment_line("", target[len(context_table) :] + (k,), v, "")
                        for k, v in missing
                    ]
                    out_lines = out_lines[:insert_at] + inserted + out_lines[insert_at:]
                return _finalize_toml(out_lines, nl, has_bom, body)

    # 4) No existing definition: append a new [table] section (or root keys)
    if not updates and not remove_set:
        return text
    if target == () and not updates:
        return text
    out_lines = list(raw_lines)
    while out_lines and out_lines[-1].strip() == "":
        out_lines.pop()
    if target == ():
        if out_lines:
            # Insert root keys at top of root section (before any leading comments is avoided;
            # append at end of root section is handled above, so here root had no lines)
            pass
        for k, v in updates.items():
            out_lines.append(f"{_format_key_part(k)} = {format_toml_value(v)}")
    else:
        if out_lines:
            out_lines.append("")
        out_lines.append(format_table_header(target))
        for k, v in updates.items():
            out_lines.append(f"{_format_key_part(k)} = {format_toml_value(v)}")
    return _finalize_toml(out_lines, nl, has_bom, body)


def _slice_value(raw_lines: list[str], info: _LineInfo) -> str:
    """Return raw value text of an assignment spanning info's start..end lines."""
    start_line = info.start_line if info.start_line >= 0 else 0
    end_line = info.end_line if info.end_line >= start_line else start_line
    if start_line >= len(raw_lines):
        return ""
    end_line = min(end_line, len(raw_lines) - 1)
    first = raw_lines[start_line][info.value_start :]
    if end_line == start_line:
        return first
    return "\n".join([first, *raw_lines[start_line + 1 : end_line + 1]])


def _finalize_toml(out_lines: list[str], nl: str, has_bom: bool, body: str) -> str:
    result = nl.join(out_lines)
    if body.endswith(("\n", "\r\n")) or not body or not result.endswith(nl):
        if result:
            result += nl
    tomllib.loads(result)
    return ("\ufeff" if has_bom else "") + result


def remove_toml_table(text: str, table_path: Sequence[str]) -> str:
    """Remove a `[table]` section and its key-value lines while preserving all other content."""
    has_bom = text.startswith("\ufeff")
    body = text[1:] if has_bom else text
    if not body.strip():
        return text
    tomllib.loads(body)

    nl = _detect_newline(body)
    raw_lines = body.splitlines()
    target = tuple(table_path)
    if not target:
        raise ValueError("不能删除根表")

    infos = _classify_lines(raw_lines)
    start_idx = -1
    for idx, info in enumerate(infos):
        if info.kind == "header_table" and info.table_path == target:
            start_idx = idx
            break
    if start_idx == -1:
        return text
    end_idx = _find_section_end(infos, start_idx + 1, len(raw_lines))

    # Also drop a single blank line directly before the removed section if present
    cut_start = start_idx
    if cut_start > 0 and raw_lines[cut_start - 1].strip() == "":
        cut_start -= 1

    out_lines = raw_lines[:cut_start] + raw_lines[end_idx:]
    result = nl.join(out_lines)
    if result and body.endswith(("\n", "\r\n")):
        result += nl
    if result.strip():
        tomllib.loads(result)
    return ("\ufeff" if has_bom else "") + result
