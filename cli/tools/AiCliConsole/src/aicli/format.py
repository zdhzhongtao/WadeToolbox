"""Secret masking, unified diff redaction, CJK-aware tables, and JSON output."""

from __future__ import annotations

import json
import re
import unicodedata
from typing import Iterable, Sequence

UNSET_TEXT = "未设置"

# Matches JSON or TOML assignments whose key looks secret-bearing.
_SENSITIVE_KEY_NAME = (
    r"(?:ANTHROPIC_AUTH_TOKEN|ANTHROPIC_API_KEY|OPENAI_API_KEY|ARK_API_KEY|"
    r"DEEPSEEK_API_KEY|ZHIPU_API_KEY|MIMO_API_KEY|experimental_bearer_token|"
    r"api_key|apiKey|auth_token|authToken|access_token|secret|password|"
    r"[A-Za-z0-9_]*(?:API_KEY|AUTH_TOKEN|SECRET|PASSWORD|BEARER_TOKEN))"
)

_JSON_SECRET_RE = re.compile(
    rf'("{_SENSITIVE_KEY_NAME}"\s*:\s*")((?:[^"\\]|\\.)*)(")',
    re.IGNORECASE,
)

# TOML keys may be bare, double-quoted, or single-quoted (including inside inline tables).
_TOML_KEY = rf'(?:"{_SENSITIVE_KEY_NAME}"|\'{_SENSITIVE_KEY_NAME}\'|{_SENSITIVE_KEY_NAME})'
_TOML_ASSIGN_RE = re.compile(
    rf'(?P<pre>(?:^|[\s{{,]|[-+]\s*){_TOML_KEY}\s*=\s*)'
    r'(?P<val>""".*?"""|\'\'\'.*?\'\'\'|"(?:[^"\\]|\\.)*"|\'[^\']*\')',
    re.IGNORECASE | re.DOTALL,
)
_ENV_ASSIGN_RE = re.compile(
    rf'(?P<pre>(?:^|\r?\n|\s|[-+]\s*){_SENSITIVE_KEY_NAME}\s*=\s*)(?P<val>[^\s"\'#]+)',
    re.IGNORECASE,
)
_BEARER_RE = re.compile(r"(Bearer\s+)([A-Za-z0-9_\-\.=+/]{8,})", re.IGNORECASE)
_SK_LIKE_RE = re.compile(r"\b((?:sk|ark|key)-[A-Za-z0-9_\-]{12,})\b", re.IGNORECASE)
# Volcengine Ark keys can be bare UUIDs; Zhipu keys look like "<id>.<secret>".
_UUID_KEY_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
_ZHIPU_KEY_RE = re.compile(r"\b[A-Za-z0-9]{16,}\.[A-Za-z0-9]{16,}\b")


def mask_secret(value: str | None) -> str:
    """Return a masked representation; only long enough values keep the last 4 chars."""
    if value is None or value == "":
        return UNSET_TEXT
    if value.startswith("****") and len(value) <= 8:
        # Idempotent: already produced by mask_secret (avoid double-masking to plain "****")
        return value
    if len(value) <= 8:
        return "****"
    return f"****{value[-4:]}"


def _mask_token_match(val: str) -> str:
    if not val:
        return ""
    if val.startswith(("http://", "https://")):
        return val
    return mask_secret(val)


def _mask_toml_match(m: re.Match[str]) -> str:
    pre = m.group("pre")
    raw = m.group("val")
    if raw.startswith(('"""', "'''")):
        quote, inner = raw[:3], raw[3:-3]
    else:
        quote, inner = raw[:1], raw[1:-1]
    if inner.startswith(("http://", "https://")):
        return pre + raw
    return f"{pre}{quote}{mask_secret(inner)}{quote}"


def redact_text(text: str, extra_secrets: Iterable[str] = ()) -> str:
    """Scrub secret-bearing values from arbitrary text (defense in depth)."""
    if not text:
        return text
    out = text
    for sec in sorted({s for s in extra_secrets if s}, key=len, reverse=True):
        if sec in out:
            out = out.replace(sec, mask_secret(sec))
    out = _BEARER_RE.sub(lambda m: m.group(1) + mask_secret(m.group(2)), out)
    out = _JSON_SECRET_RE.sub(lambda m: f"{m.group(1)}{_mask_token_match(m.group(2))}{m.group(3)}", out)
    out = _TOML_ASSIGN_RE.sub(_mask_toml_match, out)
    out = _ENV_ASSIGN_RE.sub(
        lambda m: m.group("pre") + _mask_token_match(m.group("val")),
        out,
    )
    out = _UUID_KEY_RE.sub(lambda m: mask_secret(m.group(0)), out)
    out = _ZHIPU_KEY_RE.sub(lambda m: mask_secret(m.group(0)), out)
    out = _SK_LIKE_RE.sub(lambda m: mask_secret(m.group(1)), out)
    return out


def mask_diff(diff_text: str, extra_secrets: Iterable[str] = ()) -> str:
    """Redact any secret values appearing in a unified diff."""
    if not diff_text:
        return diff_text
    lines: list[str] = []
    for line in diff_text.splitlines(keepends=True):
        if line.startswith(("---", "+++", "@@")):
            lines.append(line)
            continue
        if line[:1] in "+- ":
            prefix, body = line[0], line[1:]
        else:
            prefix, body = "", line
        lines.append(prefix + redact_text(body))
    return redact_text("".join(lines), extra_secrets=extra_secrets)


def display_width(text: str) -> int:
    """Compute terminal column width accounting for East Asian wide characters."""
    width = 0
    for ch in text:
        if unicodedata.combining(ch):
            continue
        eaw = unicodedata.east_asian_width(ch)
        width += 2 if eaw in ("W", "F") else 1
    return width


def pad_cell(text: str, target_width: int, align: str = "left") -> str:
    w = display_width(text)
    pad = max(0, target_width - w)
    if align == "right":
        return (" " * pad) + text
    if align == "center":
        left = pad // 2
        return (" " * left) + text + (" " * (pad - left))
    return text + (" " * pad)


def render_table(
    headers: Sequence[str],
    rows: Sequence[Sequence[object]],
    aligns: Sequence[str] | None = None,
) -> str:
    """Render an aligned plain-text table suitable for Windows terminals."""
    str_headers = [str(h) for h in headers]
    str_rows = [[str(c) for c in row] for row in rows]
    col_count = len(str_headers)
    if aligns is None:
        aligns = ["left"] * col_count
    widths = [display_width(h) for h in str_headers]
    for row in str_rows:
        for i, cell in enumerate(row):
            if i < col_count:
                widths[i] = max(widths[i], display_width(cell))

    lines: list[str] = []
    lines.append("  ".join(pad_cell(str_headers[i], widths[i], aligns[i]) for i in range(col_count)))
    lines.append("  ".join("-" * widths[i] for i in range(col_count)))
    for row in str_rows:
        padded = []
        for i in range(col_count):
            val = row[i] if i < len(row) else ""
            padded.append(pad_cell(val, widths[i], aligns[i]))
        lines.append("  ".join(padded))
    return "\n".join(lines)


def format_json(payload: object) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2)


def format_int(value: int) -> str:
    return f"{int(value):,}"
