"""Registry of CLI tool adapters."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..providers import PresetSpec, ProviderSpec
from ..secrets import SecretStore
from . import claude, codex, kimi
from .base import ToolStatus, WritePlan

TOOLS = ("claude", "codex", "kimi")


def read_status(
    tool: str,
    config_path: Path,
    providers: dict[str, ProviderSpec],
    secret_store: SecretStore | None = None,
) -> ToolStatus:
    if tool == "claude":
        return claude.read_status(config_path, providers)
    if tool == "codex":
        return codex.read_status(config_path, providers, secret_store=secret_store)
    if tool == "kimi":
        return kimi.read_status(config_path, providers)
    raise ValueError(f"未知工具: {tool}")


def build_write_plan(
    tool: str,
    config_path: Path,
    preset: PresetSpec,
    provider: ProviderSpec | None,
    providers: dict[str, ProviderSpec],
    secret_store: SecretStore,
) -> WritePlan:
    if tool == "claude":
        return claude.build_write_plan(config_path, preset, provider, providers, secret_store)
    if tool == "codex":
        return codex.build_write_plan(config_path, preset, provider, providers, secret_store)
    if tool == "kimi":
        return kimi.build_write_plan(config_path, preset, provider, providers, secret_store)
    raise ValueError(f"未知工具: {tool}")


def extract_probe_target(
    tool: str,
    config_path: Path,
    providers: dict[str, ProviderSpec],
    secret_store: SecretStore,
) -> dict[str, Any]:
    if tool == "claude":
        return claude.extract_probe_target(config_path, providers, secret_store)
    if tool == "codex":
        return codex.extract_probe_target(config_path, providers, secret_store)
    if tool == "kimi":
        return kimi.extract_probe_target(config_path, providers, secret_store)
    raise ValueError(f"未知工具: {tool}")


def extract_importable_secrets(
    tool: str,
    config_path: Path,
    providers: dict[str, ProviderSpec],
) -> list[tuple[str, str]]:
    if tool == "claude":
        return claude.extract_importable_secrets(config_path, providers)
    if tool == "codex":
        return codex.extract_importable_secrets(config_path, providers)
    if tool == "kimi":
        return kimi.extract_importable_secrets(config_path, providers)
    raise ValueError(f"未知工具: {tool}")
