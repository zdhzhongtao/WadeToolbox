"""Registry of AI Agent CLI tool adapters."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..providers import PresetSpec, ProviderSpec
from ..secrets import SecretStore
from . import claude, codex, copilot, dsh, gemini, kimi, opencode
from .base import AgentSpec, ToolStatus, WritePlan

AGENT_SPECS: dict[str, AgentSpec] = {
    "claude": AgentSpec(
        id="claude",
        display_name="Claude Code",
        short_name="Claude",
        config_format="json",
        color="#d97706",
        config_rel_path="~/.claude/settings.json",
        supports_usage=True,
    ),
    "codex": AgentSpec(
        id="codex",
        display_name="Codex CLI",
        short_name="Codex",
        config_format="toml",
        color="#10b981",
        config_rel_path="~/.codex/config.toml",
        supports_usage=True,
    ),
    "kimi": AgentSpec(
        id="kimi",
        display_name="Kimi Code",
        short_name="Kimi",
        config_format="toml",
        color="#6366f1",
        config_rel_path="~/.kimi-code/config.toml",
        supports_usage=True,
    ),
    "gemini": AgentSpec(
        id="gemini",
        display_name="Gemini CLI",
        short_name="Gemini",
        config_format="dotenv",
        color="#2563eb",
        config_rel_path="~/.gemini/.env",
        supports_usage=False,
    ),
    "opencode": AgentSpec(
        id="opencode",
        display_name="OpenCode",
        short_name="OpenCode",
        config_format="json",
        color="#0ea5e9",
        config_rel_path="~/.config/opencode/opencode.json",
        supports_usage=False,
    ),
    "copilot": AgentSpec(
        id="copilot",
        display_name="Copilot CLI",
        short_name="Copilot",
        config_format="json",
        color="#8b5cf6",
        config_rel_path="~/.copilot/providers.json",
        supports_usage=False,
    ),
    "dsh": AgentSpec(
        id="dsh",
        display_name="DeepSeek Harness",
        short_name="DSH",
        config_format="yaml",
        color="#06b6d4",
        config_rel_path="~/.dsh/profiles/desktop/cordis.patch.yml",
        supports_usage=False,
    ),
}

_ADAPTERS: dict[str, Any] = {
    "claude": claude,
    "codex": codex,
    "kimi": kimi,
    "gemini": gemini,
    "opencode": opencode,
    "copilot": copilot,
    "dsh": dsh,
}

TOOLS: tuple[str, ...] = tuple(AGENT_SPECS.keys())
USAGE_TOOLS: tuple[str, ...] = tuple(k for k, v in AGENT_SPECS.items() if v.supports_usage)


def list_agent_specs() -> list[dict[str, Any]]:
    return [spec.to_dict() for spec in AGENT_SPECS.values()]


def _get_adapter(tool: str) -> Any:
    adapter = _ADAPTERS.get(tool)
    if adapter is None:
        raise ValueError(f"未知工具: {tool}")
    return adapter


def read_status(
    tool: str,
    config_path: Path,
    providers: dict[str, ProviderSpec],
    secret_store: SecretStore | None = None,
) -> ToolStatus:
    adapter = _get_adapter(tool)
    if tool == "codex":
        return adapter.read_status(config_path, providers, secret_store=secret_store)
    return adapter.read_status(config_path, providers)


def build_write_plan(
    tool: str,
    config_path: Path,
    preset: PresetSpec,
    provider: ProviderSpec | None,
    providers: dict[str, ProviderSpec],
    secret_store: SecretStore,
    *,
    secret_override: str | None = None,
) -> WritePlan:
    return _get_adapter(tool).build_write_plan(
        config_path,
        preset,
        provider,
        providers,
        secret_store,
        secret_override=secret_override,
    )


def extract_probe_target(
    tool: str,
    config_path: Path,
    providers: dict[str, ProviderSpec],
    secret_store: SecretStore,
) -> dict[str, Any]:
    return _get_adapter(tool).extract_probe_target(config_path, providers, secret_store)


def extract_importable_secrets(
    tool: str,
    config_path: Path,
    providers: dict[str, ProviderSpec],
) -> list[tuple[str, str]]:
    return _get_adapter(tool).extract_importable_secrets(config_path, providers)
