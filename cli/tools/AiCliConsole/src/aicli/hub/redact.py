"""Hub-specific secret redaction and `${env:VAR}` placeholder enforcement.

Reuses `aicli.chat.redact` so plain UUIDs/GUIDs and `${env:VAR}` placeholders are preserved,
while secret-bearing MCP env/header values are masked in diffs/logs and rejected on Hub write.
"""

from __future__ import annotations

import re
from typing import Mapping

from ..chat.redact import mask_value, redact_chat_text
from .models import HubError

ENV_PLACEHOLDER_RE = re.compile(r"^\$\{env:[A-Za-z_][A-Za-z0-9_]*\}$")
_BEARER_PLACEHOLDER_RE = re.compile(r"^Bearer\s+\$\{env:[A-Za-z_][A-Za-z0-9_]*\}$", re.IGNORECASE)
_ANY_PLACEHOLDER_RE = re.compile(r"\$\{env:[A-Za-z_][A-Za-z0-9_]*\}")

_SENSITIVE_KEY_RE = re.compile(
    r"(?:^|_|-)(?:secret|token|key|password|passwd|pwd|pat|credential|auth|authorization|"
    r"connection_?string|conn_?str|bearer|private)(?:$|_|-)",
    re.IGNORECASE,
)

# Extra patterns beyond chat.redact for generic *_SECRET / *_TOKEN / *_KEY / *_PASSWORD / *_PAT / AUTHORIZATION
_EXTRA_KEY_PATTERN = (
    r"(?:[A-Za-z0-9_]*(?:_SECRET|_TOKEN|_KEY|_PASSWORD|_PASSWD|_PWD|_PAT|"
    r"CONNECTION_STRING|CONN_STR|AUTHORIZATION|AUTH_TOKEN|ACCESS_TOKEN|"
    r"CLIENT_SECRET|PRIVATE_KEY|API_KEY|BEARER_TOKEN)|Authorization|authorization)"
)

_JSON_KV_RE = re.compile(
    rf'("{_EXTRA_KEY_PATTERN}"\s*:\s*")((?:[^"\\]|\\.)*)(")',
    re.IGNORECASE,
)
_TOML_KV_RE = re.compile(
    rf'(?P<pre>(?:^|[\s{{,]|[-+]\s*)(?:"{_EXTRA_KEY_PATTERN}"|\'{_EXTRA_KEY_PATTERN}\'|{_EXTRA_KEY_PATTERN})\s*=\s*)'
    r'(?P<val>""".*?"""|\'\'\'.*?\'\'\'|"(?:[^"\\]|\\.)*"|\'[^\']*\')',
    re.IGNORECASE,
)
_ENV_KV_RE = re.compile(
    rf'(?P<pre>(?:^|[\s]|[-+]\s*){_EXTRA_KEY_PATTERN}\s*=\s*)(?P<val>[^\s"\'&,;<>#]+)',
    re.IGNORECASE,
)

_SECRET_VALUE_PATTERNS = (
    re.compile(r"^(?:sk|ark|ghp|gho|ghu|ghs|ghr|github_pat|AIza|xox[baprs])[-_][A-Za-z0-9_\-]{8,}", re.IGNORECASE),
    re.compile(r"^Bearer\s+(?!\$\{env:)[A-Za-z0-9_\-\.=+/]{8,}", re.IGNORECASE),
    re.compile(r"^[A-Za-z0-9]{16,}\.[A-Za-z0-9]{16,}$"),
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"),
)


def is_env_placeholder(value: str) -> bool:
    """Return True if value is a strict `${env:VAR}` placeholder."""
    return bool(ENV_PLACEHOLDER_RE.match(value.strip()))


def is_valid_header_placeholder(value: str) -> bool:
    """Allow `${env:VAR}` or `Bearer ${env:VAR}` in HTTP headers."""
    stripped = value.strip()
    return bool(ENV_PLACEHOLDER_RE.match(stripped) or _BEARER_PLACEHOLDER_RE.match(stripped))


def is_sensitive_key(key: str) -> bool:
    """Return True when an env/header key name commonly holds credentials."""
    norm = key.strip()
    if not norm:
        return False
    return bool(_SENSITIVE_KEY_RE.search(norm))


def looks_like_secret_value(value: str) -> bool:
    """Heuristic check for plaintext credential values (skips `${env:VAR}` placeholders)."""
    s = value.strip()
    if not s:
        return False
    if is_env_placeholder(s) or is_valid_header_placeholder(s):
        return False
    for pat in _SECRET_VALUE_PATTERNS:
        if pat.search(s):
            return True
    return False


def _sanitize_env_var_name(key: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_]", "_", key.strip()).upper()
    if not cleaned:
        return "MCP_SECRET"
    if cleaned[0].isdigit():
        cleaned = "ENV_" + cleaned
    return cleaned


def validate_mcp_env_map(
    mapping: Mapping[str, str],
    *,
    kind: str = "env",
    server_name: str = "",
) -> None:
    """Reject plaintext secrets in MCP `env` or `headers` mappings before persisting to Hub."""
    label = f"MCP '{server_name}' 的 {kind}" if server_name else f"MCP {kind}"
    for raw_k, raw_v in mapping.items():
        key = str(raw_k).strip()
        val = str(raw_v)
        if not key:
            raise HubError(f"{label} 包含空键名")
        if kind == "headers":
            if is_valid_header_placeholder(val):
                continue
            if is_sensitive_key(key) or looks_like_secret_value(val):
                env_name = _sanitize_env_var_name(key)
                raise HubError(
                    f"{label} 键 '{key}' 不允许写入明文凭据；请改用占位符 "
                    f"${{env:{env_name}}} 或 Bearer ${{env:{env_name}}}"
                )
        else:
            if is_env_placeholder(val):
                continue
            if is_sensitive_key(key) or looks_like_secret_value(val):
                env_name = _sanitize_env_var_name(key)
                raise HubError(
                    f"{label} 键 '{key}' 不允许写入明文密钥；请改用占位符 ${{env:{env_name}}}"
                )


def sanitize_imported_env(
    mapping: Mapping[str, object],
    *,
    kind: str = "env",
    server_name: str = "",
) -> tuple[dict[str, str], list[str]]:
    """Convert sensitive/secret-like values into `${env:VAR}` placeholders during `discover --import`."""
    cleaned: dict[str, str] = {}
    warnings: list[str] = []
    for raw_k, raw_v in mapping.items():
        key = str(raw_k).strip()
        if not key:
            continue
        val = "" if raw_v is None else str(raw_v)
        if kind == "headers":
            if is_valid_header_placeholder(val):
                cleaned[key] = val
            elif is_sensitive_key(key) or looks_like_secret_value(val):
                env_name = _sanitize_env_var_name(key)
                if val.lower().startswith("bearer "):
                    cleaned[key] = f"Bearer ${{env:{env_name}}}"
                else:
                    cleaned[key] = f"${{env:{env_name}}}"
                warnings.append(
                    f"已将 {server_name}.{kind}.{key} 替换为占位符 {cleaned[key]}（未落明文）"
                )
            else:
                cleaned[key] = val
        else:
            if is_env_placeholder(val):
                cleaned[key] = val
            elif is_sensitive_key(key) or looks_like_secret_value(val):
                env_name = _sanitize_env_var_name(key)
                cleaned[key] = f"${{env:{env_name}}}"
                warnings.append(
                    f"已将 {server_name}.{kind}.{key} 替换为占位符 {cleaned[key]}（未落明文）"
                )
            else:
                cleaned[key] = val
    return cleaned, warnings


def _mask_preserving_placeholder(val: str) -> str:
    if not val:
        return val
    if val.startswith(("http://", "https://")):
        return val
    if is_env_placeholder(val) or is_valid_header_placeholder(val):
        return val
    if val.startswith("****") and len(val) <= 8:
        return val
    if _ANY_PLACEHOLDER_RE.fullmatch(val.strip()):
        return val
    return mask_value(val)


def _replace_toml_kv(m: re.Match[str]) -> str:
    pre = m.group("pre")
    raw = m.group("val")
    if raw.startswith(('"""', "'''")):
        quote, inner = raw[:3], raw[3:-3]
    else:
        quote, inner = raw[:1], raw[1:-1]
    if inner.startswith(("http://", "https://")) or is_env_placeholder(inner) or is_valid_header_placeholder(inner):
        return pre + raw
    return f"{pre}{quote}{_mask_preserving_placeholder(inner)}{quote}"


def redact_hub_text(text: str) -> str:
    """Redact credentials in Hub diffs/logs/messages while keeping UUIDs and `${env:VAR}`."""
    if not text:
        return text
    out = redact_chat_text(text, enabled=True)
    out = _JSON_KV_RE.sub(
        lambda m: f"{m.group(1)}{_mask_preserving_placeholder(m.group(2))}{m.group(3)}",
        out,
    )
    out = _TOML_KV_RE.sub(_replace_toml_kv, out)
    out = _ENV_KV_RE.sub(
        lambda m: f"{m.group('pre')}{_mask_preserving_placeholder(m.group('val'))}",
        out,
    )
    return out


def redact_hub_diff(diff_text: str) -> str:
    """Redact secret-bearing lines in a unified diff without mangling headers or placeholders."""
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
        lines.append(prefix + redact_hub_text(body))
    return "".join(lines)
