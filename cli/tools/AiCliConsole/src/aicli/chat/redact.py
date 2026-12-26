"""Chat-specific secret redactor that preserves plain UUIDs/GUIDs.

CRITICAL: Do NOT call `aicli.format.redact_text` on conversation text because
`format.py` contains `_UUID_KEY_RE`, which masks every bare UUID (breaking
Dataverse GUIDs, CorrelationIds, and Session IDs discussed in chat logs).
"""

from __future__ import annotations

import re

_PEM_BLOCK_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
    re.DOTALL,
)

_SENSITIVE_KEY = (
    r"(?:ANTHROPIC_AUTH_TOKEN|ANTHROPIC_API_KEY|OPENAI_API_KEY|ARK_API_KEY|"
    r"DEEPSEEK_API_KEY|ZHIPU_API_KEY|MIMO_API_KEY|GEMINI_API_KEY|"
    r"api_key|apiKey|auth_token|authToken|access_token|accessToken|"
    r"access_key|accessKey|AccountKey|SharedAccessKey|SharedAccessSignature|SAS_TOKEN|"
    r"refresh_token|refreshToken|client_secret|clientSecret|"
    r"secret_key|secretKey|private_key|privateKey|"
    r"connection_string|connectionString|conn_str|connStr|"
    r"password|passwd|pwd|"
    r"[A-Za-z0-9_]*(?:API_KEY|AUTH_TOKEN|ACCESS_TOKEN|CLIENT_SECRET|SECRET_KEY|PASSWORD|BEARER_TOKEN))"
)

# JSON: "api_key": "value"
_JSON_SECRET_RE = re.compile(
    rf'("{_SENSITIVE_KEY}"\s*:\s*")((?:[^"\\]|\\.)*)(")',
    re.IGNORECASE,
)

# TOML/YAML/Python quoted assignment: api_key = "value" or api_key: 'value'
_QUOTED_ASSIGN_RE = re.compile(
    rf'(?P<pre>(?<![A-Za-z0-9_]){_SENSITIVE_KEY}\s*[:=]\s*)'
    r'(?P<val>""".*?"""|\'\'\'.*?\'\'\'|"(?:[^"\\]|\\.)*"|\'[^\']*\')',
    re.IGNORECASE | re.DOTALL,
)

# Unquoted env/query assignment: password=secret, api_key=abc123
_UNQUOTED_ASSIGN_RE = re.compile(
    rf'(?P<pre>(?<![A-Za-z0-9_]){_SENSITIVE_KEY}\s*=\s*)(?!\$\{{[A-Za-z_][A-Za-z0-9_:.]*\}})(?P<val>[^\s"\'&,;<>#，；：。！？()\[\]{{}}]+)',
    re.IGNORECASE,
)

# Authorization Bearer token
_BEARER_RE = re.compile(r"\b(Bearer\s+)([A-Za-z0-9_\-\.=+/]{8,})", re.IGNORECASE)

# URI with embedded credentials: scheme://user:password@host, redis://:password@host
_URI_CRED_RE = re.compile(
    r"\b([a-zA-Z][a-zA-Z0-9+.\-]*://[^/\s:@]*:)([^/\s@]+)(@[^/\s\"'<>]+)"
)

# Common provider token prefixes (NOT bare UUIDs!)
_TOKEN_PREFIX_RE = re.compile(
    r"\b("
    r"sk-[A-Za-z0-9_\-]{12,}"
    r"|ark-[A-Za-z0-9_\-]{12,}"
    r"|gh[pousr]_[A-Za-z0-9_]{16,}"
    r"|github_pat_[A-Za-z0-9_]{16,}"
    r"|AIza[0-9A-Za-z_\-]{20,}"
    r"|xox[baprs]-[0-9A-Za-z\-]{16,}"
    r")\b"
)

# Zhipu style "<id>.<secret>" where both sides are 16+ alphanumeric chars
_ZHIPU_KEY_RE = re.compile(r"\b([A-Za-z0-9]{16,}\.[A-Za-z0-9]{16,})\b")

_PLAIN_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


def mask_value(value: str) -> str:
    """Idempotently mask a secret value keeping at most the last 4 characters."""
    if not value:
        return ""
    if value.startswith("****") and len(value) <= 8:
        return value
    if len(value) <= 8:
        return "****"
    return f"****{value[-4:]}"


def _mask_token_if_needed(val: str) -> str:
    if not val:
        return val
    if val.startswith(("http://", "https://")):
        return val
    if val.startswith("****") and len(val) <= 8:
        return val
    # Skip placeholder syntax like ${VAR}, <token>, {secret}
    if (val.startswith("${") and val.endswith("}")) or (val.startswith("<") and val.endswith(">")):
        return val
    return mask_value(val)


def _replace_quoted_assign(m: re.Match[str]) -> str:
    pre = m.group("pre")
    raw = m.group("val")
    if raw.startswith(('"""', "'''")):
        quote, inner = raw[:3], raw[3:-3]
    else:
        quote, inner = raw[:1], raw[1:-1]
    if inner.startswith(("http://", "https://")):
        return pre + raw
    return f"{pre}{quote}{_mask_token_if_needed(inner)}{quote}"


def _replace_zhipu(m: re.Match[str]) -> str:
    token = m.group(1)
    # Require mixed digits and letters on at least one side to reduce false positives on dotted identifiers
    left, right = token.split(".", 1)
    if (any(c.isdigit() for c in left) or any(c.isdigit() for c in right)) and (
        any(c.isalpha() for c in left) or any(c.isalpha() for c in right)
    ):
        return mask_value(token)
    return token


def redact_chat_text(text: str, *, enabled: bool = True) -> str:
    """Redact common secret patterns from chat text while preserving ordinary UUID/GUID values."""
    if not enabled or not text:
        return text
    out = text
    if "-----BEGIN" in out:
        out = _PEM_BLOCK_RE.sub("[REDACTED PRIVATE KEY]", out)
    if "://" in out and "@" in out:
        out = _URI_CRED_RE.sub(
            lambda m: f"{m.group(1)}{_mask_token_if_needed(m.group(2))}{m.group(3)}",
            out,
        )
    if "bearer" in out.lower():
        out = _BEARER_RE.sub(lambda m: m.group(1) + mask_value(m.group(2)), out)
    if '"' in out and ":" in out:
        out = _JSON_SECRET_RE.sub(
            lambda m: f"{m.group(1)}{_mask_token_if_needed(m.group(2))}{m.group(3)}",
            out,
        )
    if ('"' in out or "'" in out) and ("=" in out or ":" in out):
        out = _QUOTED_ASSIGN_RE.sub(_replace_quoted_assign, out)
    if "=" in out:
        out = _UNQUOTED_ASSIGN_RE.sub(
            lambda m: m.group("pre") + _mask_token_if_needed(m.group("val")),
            out,
        )
    if "-" in out or "_" in out or "AIza" in out:
        out = _TOKEN_PREFIX_RE.sub(lambda m: mask_value(m.group(1)), out)
    if "." in out:
        out = _ZHIPU_KEY_RE.sub(_replace_zhipu, out)
    return out


def is_plain_uuid(value: str) -> bool:
    return bool(_PLAIN_UUID_RE.match(value.strip()))
