"""Phase 2 zero-dependency stdio MCP Server package (`aicli mcp-serve`).

STRICT ISOLATION: must never import `secrets`, `keys`, `creds`, `usage.store`, or `format.redact_text`.
"""

from __future__ import annotations

from .memory_tools import build_memory_tools, serve_memory_mcp
from .protocol import (
    DEFAULT_PROTOCOL_VERSION,
    SUPPORTED_PROTOCOL_VERSIONS,
    McpLogger,
    McpStdioServer,
)

__all__ = [
    "DEFAULT_PROTOCOL_VERSION",
    "SUPPORTED_PROTOCOL_VERSIONS",
    "McpLogger",
    "McpStdioServer",
    "build_memory_tools",
    "serve_memory_mcp",
]
