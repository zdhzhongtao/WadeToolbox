"""Zero-dependency YAML subset parser/dumper for DeepSeek Harness configs.

Supports the subset used by `cordis.patch.yml` and `.credentials.yaml`:
- Leading header comments preservation
- Block mappings and sequences (including inline-mapping sequence items `- id: ...`)
- Nested flow lists/dicts (`[]`, `{}`, `[a, b]`, `{k: v}`)
- Quoted strings (single/double), booleans, null, ints, floats, plain strings
- Raw tagged expressions such as `!!js process.env.FOO` via `YamlRaw`

Stdlib only; never imports `secrets`, `keys`, `creds`, or `usage`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

_INT_RE = re.compile(r"^-?(?:0|[1-9][0-9]*)$")
_FLOAT_RE = re.compile(r"^-?(?:0|[1-9][0-9]*)\.[0-9]+(?:[eE][+-]?[0-9]+)?$")
_RESERVED_WORDS = frozenset({
    "true", "false", "null", "yes", "no", "on", "off", "~",
    "True", "False", "Null", "Yes", "No", "On", "Off",
    "TRUE", "FALSE", "NULL", "YES", "NO", "ON", "OFF",
})
_UNSAFE_PLAIN_CHARS = frozenset(":#\n\r\t\"'{}[],&*!|>%@`?")


@dataclass(frozen=True)
class YamlRaw:
    """Represents a raw YAML tagged scalar (e.g. `!!js process.env.TOKEN`) that must not be quoted."""

    text: str

    def __str__(self) -> str:
        return self.text


def extract_header_comments(text: str) -> list[str]:
    """Return contiguous leading `# ...` comment lines from YAML text (BOM ignored)."""
    body = text[1:] if text.startswith("\ufeff") else text
    comments: list[str] = []
    for line in body.splitlines():
        if line.lstrip().startswith("#"):
            comments.append(line.rstrip())
        else:
            break
    return comments


def _strip_inline_comment(content: str) -> str:
    """Strip trailing inline `# ...` comment outside quotes (requires whitespace before `#`)."""
    in_single = False
    in_double = False
    i = 0
    n = len(content)
    while i < n:
        ch = content[i]
        if in_single:
            if ch == "'":
                if i + 1 < n and content[i + 1] == "'":
                    i += 2
                    continue
                in_single = False
        elif in_double:
            if ch == "\\":
                i += 2
                continue
            if ch == '"':
                in_double = False
        else:
            if ch == "'":
                in_single = True
            elif ch == '"':
                in_double = True
            elif ch == "#" and (i == 0 or content[i - 1] in (" ", "\t")):
                return content[:i].rstrip()
        i += 1
    return content.rstrip()


def _tokenize_lines(text: str) -> list[tuple[int, int, str]]:
    """Return list of `(line_no, indent, content)` for non-empty, non-comment lines."""
    body = text[1:] if text.startswith("\ufeff") else text
    tokens: list[tuple[int, int, str]] = []
    for idx, raw_line in enumerate(body.splitlines(), start=1):
        expanded = raw_line.rstrip("\r\n")
        if not expanded.strip():
            continue
        stripped_leading = expanded.lstrip(" ")
        if stripped_leading.startswith("\t"):
            raise ValueError(f"YAML 第 {idx} 行缩进不能使用制表符")
        indent = len(expanded) - len(stripped_leading)
        if stripped_leading.startswith("#"):
            continue
        content = _strip_inline_comment(stripped_leading)
        if not content:
            continue
        tokens.append((idx, indent, content))
    return tokens


def _find_mapping_colon(text: str) -> int:
    """Find the index of a mapping separator `:` (followed by space or end) outside quotes/brackets."""
    in_single = False
    in_double = False
    bracket_depth = 0
    brace_depth = 0
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if in_single:
            if ch == "'":
                if i + 1 < n and text[i + 1] == "'":
                    i += 2
                    continue
                in_single = False
        elif in_double:
            if ch == "\\":
                i += 2
                continue
            if ch == '"':
                in_double = False
        else:
            if ch == "'":
                in_single = True
            elif ch == '"':
                in_double = True
            elif ch == "[":
                bracket_depth += 1
            elif ch == "]":
                bracket_depth = max(0, bracket_depth - 1)
            elif ch == "{":
                brace_depth += 1
            elif ch == "}":
                brace_depth = max(0, brace_depth - 1)
            elif ch == ":" and bracket_depth == 0 and brace_depth == 0:
                if i + 1 == n or text[i + 1] in (" ", "\t"):
                    return i
        i += 1
    return -1


def _split_flow_items(inner: str) -> list[str]:
    items: list[str] = []
    cur: list[str] = []
    in_single = False
    in_double = False
    depth = 0
    i = 0
    n = len(inner)
    while i < n:
        ch = inner[i]
        if in_single:
            cur.append(ch)
            if ch == "'":
                if i + 1 < n and inner[i + 1] == "'":
                    cur.append("'")
                    i += 2
                    continue
                in_single = False
        elif in_double:
            cur.append(ch)
            if ch == "\\":
                if i + 1 < n:
                    cur.append(inner[i + 1])
                    i += 2
                    continue
            elif ch == '"':
                in_double = False
        else:
            if ch == "'":
                in_single = True
                cur.append(ch)
            elif ch == '"':
                in_double = True
                cur.append(ch)
            elif ch in "[{":
                depth += 1
                cur.append(ch)
            elif ch in "]}":
                depth = max(0, depth - 1)
                cur.append(ch)
            elif ch == "," and depth == 0:
                part = "".join(cur).strip()
                if part:
                    items.append(part)
                cur = []
                i += 1
                continue
            else:
                cur.append(ch)
        i += 1
    tail = "".join(cur).strip()
    if tail:
        items.append(tail)
    return items


def _unescape_double_quoted(raw: str) -> str:
    out: list[str] = []
    i = 0
    n = len(raw)
    escapes = {
        "n": "\n",
        "r": "\r",
        "t": "\t",
        "\\": "\\",
        '"': '"',
        "0": "\0",
        "/": "/",
    }
    while i < n:
        ch = raw[i]
        if ch == "\\" and i + 1 < n:
            nxt = raw[i + 1]
            if nxt in escapes:
                out.append(escapes[nxt])
                i += 2
                continue
            if nxt == "u" and i + 5 < n:
                hex_part = raw[i + 2 : i + 6]
                try:
                    out.append(chr(int(hex_part, 16)))
                    i += 6
                    continue
                except ValueError:
                    pass
        out.append(ch)
        i += 1
    return "".join(out)


def _parse_key(raw_key: str, line_no: int) -> str:
    key = raw_key.strip()
    if not key:
        raise ValueError(f"YAML 第 {line_no} 行键名不能为空")
    if len(key) >= 2 and key[0] == '"' and key[-1] == '"':
        return _unescape_double_quoted(key[1:-1])
    if len(key) >= 2 and key[0] == "'" and key[-1] == "'":
        return key[1:-1].replace("''", "'")
    return key


def _parse_scalar(raw: str, line_no: int) -> Any:
    s = raw.strip()
    if s == "":
        return None
    if s.startswith("!!js "):
        return YamlRaw(s)
    if s == "[]":
        return []
    if s == "{}":
        return {}
    if s.startswith("[") and s.endswith("]"):
        inner = s[1:-1].strip()
        if not inner:
            return []
        return [_parse_scalar(item, line_no) for item in _split_flow_items(inner)]
    if s.startswith("{") and s.endswith("}"):
        inner = s[1:-1].strip()
        if not inner:
            return {}
        out: dict[str, Any] = {}
        for part in _split_flow_items(inner):
            cidx = _find_mapping_colon(part)
            if cidx < 0:
                raise ValueError(f"YAML 第 {line_no} 行流式映射语法错误: {part}")
            k = _parse_key(part[:cidx], line_no)
            v = _parse_scalar(part[cidx + 1 :], line_no)
            out[k] = v
        return out
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        return _unescape_double_quoted(s[1:-1])
    if len(s) >= 2 and s[0] == "'" and s[-1] == "'":
        return s[1:-1].replace("''", "'")
    if s in ("null", "Null", "NULL", "~"):
        return None
    if s in ("true", "True", "TRUE"):
        return True
    if s in ("false", "False", "FALSE"):
        return False
    if _INT_RE.match(s):
        return int(s)
    if _FLOAT_RE.match(s):
        return float(s)
    return s


class _YamlParser:
    def __init__(self, tokens: list[tuple[int, int, str]]) -> None:
        self.tokens = tokens
        self.pos = 0

    def peek(self) -> tuple[int, int, str] | None:
        if self.pos < len(self.tokens):
            return self.tokens[self.pos]
        return None

    def parse(self) -> Any:
        tok = self.peek()
        if tok is None:
            return None
        _, indent, content = tok
        result = self._parse_block(indent, allow_unindented_seq=False)
        if self.pos < len(self.tokens):
            ln, ind, txt = self.tokens[self.pos]
            raise ValueError(f"YAML 第 {ln} 行存在无法解析的多余内容（缩进 {ind}）: {txt}")
        return result

    def _is_seq_line(self, content: str) -> bool:
        return content == "-" or content.startswith("- ")

    def _parse_block(self, min_indent: int, *, allow_unindented_seq: bool) -> Any:
        tok = self.peek()
        if tok is None:
            return None
        ln, indent, content = tok
        if indent < min_indent and not (allow_unindented_seq and indent == min_indent):
            return None
        if self._is_seq_line(content):
            return self._parse_sequence(indent)
        if _find_mapping_colon(content) >= 0:
            return self._parse_mapping(indent)
        self.pos += 1
        return _parse_scalar(content, ln)

    def _parse_sequence(self, seq_indent: int) -> list[Any]:
        items: list[Any] = []
        while self.pos < len(self.tokens):
            ln, indent, content = self.tokens[self.pos]
            if indent < seq_indent:
                break
            if indent > seq_indent:
                raise ValueError(f"YAML 第 {ln} 行序列缩进错误: {content}")
            if not self._is_seq_line(content):
                break
            self.pos += 1
            if content == "-":
                nxt = self.peek()
                if nxt is not None and nxt[1] > seq_indent:
                    items.append(self._parse_block(nxt[1], allow_unindented_seq=False))
                else:
                    items.append(None)
                continue

            rest = content[2:]
            rest_indent = seq_indent + 2 + (len(rest) - len(rest.lstrip(" ")))
            rest = rest.lstrip(" ")
            if not rest:
                nxt = self.peek()
                if nxt is not None and nxt[1] > seq_indent:
                    items.append(self._parse_block(nxt[1], allow_unindented_seq=False))
                else:
                    items.append(None)
                continue

            if self._is_seq_line(rest):
                # Nested sequence on same line is uncommon; synthesize virtual token
                self.tokens.insert(self.pos, (ln, rest_indent, rest))
                items.append(self._parse_sequence(rest_indent))
                continue

            cidx = _find_mapping_colon(rest)
            if cidx >= 0:
                key = _parse_key(rest[:cidx], ln)
                val_raw = rest[cidx + 1 :].strip()
                item_dict: dict[str, Any] = {}
                if val_raw != "":
                    item_dict[key] = _parse_scalar(val_raw, ln)
                else:
                    nxt = self.peek()
                    if nxt is not None and nxt[1] > seq_indent:
                        if nxt[1] == rest_indent and self._is_seq_line(nxt[2]):
                            item_dict[key] = self._parse_sequence(nxt[1])
                        elif nxt[1] >= rest_indent:
                            item_dict[key] = self._parse_block(nxt[1], allow_unindented_seq=False)
                        else:
                            item_dict[key] = None
                    else:
                        item_dict[key] = None

                # Parse remaining sibling keys belonging to this inline mapping item
                nxt = self.peek()
                if nxt is not None and nxt[1] == rest_indent and not self._is_seq_line(nxt[2]):
                    extra = self._parse_mapping(rest_indent)
                    item_dict.update(extra)
                elif nxt is not None and nxt[1] > seq_indent and nxt[1] < rest_indent and not self._is_seq_line(nxt[2]):
                    raise ValueError(f"YAML 第 {nxt[0]} 行映射缩进与序列项不对齐: {nxt[2]}")
                items.append(item_dict)
            else:
                items.append(_parse_scalar(rest, ln))
        return items

    def _parse_mapping(self, map_indent: int) -> dict[str, Any]:
        mapping: dict[str, Any] = {}
        while self.pos < len(self.tokens):
            ln, indent, content = self.tokens[self.pos]
            if indent < map_indent:
                break
            if indent > map_indent:
                raise ValueError(f"YAML 第 {ln} 行映射缩进错误: {content}")
            if self._is_seq_line(content):
                break
            cidx = _find_mapping_colon(content)
            if cidx < 0:
                raise ValueError(f"YAML 第 {ln} 行缺少键值分隔符 ':': {content}")
            key = _parse_key(content[:cidx], ln)
            val_raw = content[cidx + 1 :].strip()
            self.pos += 1
            if val_raw != "":
                mapping[key] = _parse_scalar(val_raw, ln)
            else:
                nxt = self.peek()
                if nxt is None or nxt[1] < map_indent:
                    mapping[key] = None
                elif nxt[1] == map_indent:
                    if self._is_seq_line(nxt[2]):
                        mapping[key] = self._parse_sequence(nxt[1])
                    else:
                        mapping[key] = None
                else:
                    mapping[key] = self._parse_block(nxt[1], allow_unindented_seq=False)
        return mapping


def parse_yaml(text: str) -> Any:
    """Parse a YAML subset document into Python objects (`dict` / `list` / scalars / `YamlRaw`)."""
    tokens = _tokenize_lines(text)
    if not tokens:
        return None
    return _YamlParser(tokens).parse()


def _needs_quoting(s: str) -> bool:
    if s == "":
        return True
    if s != s.strip():
        return True
    if s in _RESERVED_WORDS:
        return True
    if s.startswith("- "):
        return True
    if _INT_RE.match(s) or _FLOAT_RE.match(s):
        return True
    if any(ch in _UNSAFE_PLAIN_CHARS for ch in s):
        return True
    return False


def _format_key(key: str) -> str:
    ks = str(key)
    if _needs_quoting(ks) or " " in ks or "/" in ks:
        escaped = ks.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t")
        return f'"{escaped}"'
    return ks


def _format_scalar(val: Any) -> str:
    if isinstance(val, YamlRaw):
        return val.text
    if val is None:
        return "null"
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, (int, float)):
        return repr(val)
    if isinstance(val, list) and not val:
        return "[]"
    if isinstance(val, dict) and not val:
        return "{}"
    s = str(val)
    if not _needs_quoting(s):
        return s
    escaped = (
        s.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )
    return f'"{escaped}"'


def _emit_value(val: Any, indent: int, lines: list[str]) -> None:
    pad = " " * indent
    if isinstance(val, dict):
        if not val:
            lines.append(f"{pad}{{}}")
            return
        for k, v in val.items():
            fk = _format_key(k)
            if isinstance(v, dict) and v:
                lines.append(f"{pad}{fk}:")
                _emit_value(v, indent + 2, lines)
            elif isinstance(v, list) and v:
                lines.append(f"{pad}{fk}:")
                _emit_value(v, indent + 2, lines)
            else:
                lines.append(f"{pad}{fk}: {_format_scalar(v)}")
    elif isinstance(val, list):
        if not val:
            lines.append(f"{pad}[]")
            return
        for item in val:
            if isinstance(item, dict) and item:
                items_list = list(item.items())
                first_k, first_v = items_list[0]
                fk = _format_key(first_k)
                if isinstance(first_v, dict) and first_v:
                    lines.append(f"{pad}- {fk}:")
                    _emit_value(first_v, indent + 4, lines)
                elif isinstance(first_v, list) and first_v:
                    lines.append(f"{pad}- {fk}:")
                    _emit_value(first_v, indent + 4, lines)
                else:
                    lines.append(f"{pad}- {fk}: {_format_scalar(first_v)}")
                for rk, rv in items_list[1:]:
                    rfk = _format_key(rk)
                    if isinstance(rv, dict) and rv:
                        lines.append(f"{pad}  {rfk}:")
                        _emit_value(rv, indent + 4, lines)
                    elif isinstance(rv, list) and rv:
                        lines.append(f"{pad}  {rfk}:")
                        _emit_value(rv, indent + 4, lines)
                    else:
                        lines.append(f"{pad}  {rfk}: {_format_scalar(rv)}")
            elif isinstance(item, list) and item:
                lines.append(f"{pad}-")
                _emit_value(item, indent + 2, lines)
            else:
                lines.append(f"{pad}- {_format_scalar(item)}")
    else:
        lines.append(f"{pad}{_format_scalar(val)}")


def dump_yaml(
    obj: Any,
    *,
    header_comments: list[str] | None = None,
    nl: str = "\n",
) -> str:
    """Serialize Python objects to 2-space indented YAML, preserving optional header comments."""
    lines: list[str] = []
    if header_comments:
        lines.extend(header_comments)
    _emit_value(obj, 0, lines)
    return nl.join(lines) + nl
