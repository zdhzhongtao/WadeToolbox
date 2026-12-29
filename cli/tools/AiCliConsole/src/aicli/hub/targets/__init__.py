"""Registry of AgentConfigHub target adapters."""

from __future__ import annotations

from ..models import HubError
from .agents_dir import AgentsDirAdapter
from .base import HubTargetAdapter
from .claude import ClaudeAdapter
from .codex import CodexAdapter
from .copilot import CopilotAdapter
from .dsh import DshAdapter
from .gemini import GeminiAdapter
from .kimi import KimiAdapter
from .opencode import OpenCodeAdapter
from .visualstudio import VisualStudioAdapter
from .vscode import VSCodeAdapter
from .workbuddy import WorkBuddyAdapter

_TARGET_ADAPTERS: dict[str, HubTargetAdapter] = {
    "claude": ClaudeAdapter(),
    "codex": CodexAdapter(),
    "gemini": GeminiAdapter(),
    "copilot": CopilotAdapter(),
    "dsh": DshAdapter(),
    "vscode": VSCodeAdapter(),
    "visualstudio": VisualStudioAdapter(),
    "workbuddy": WorkBuddyAdapter(),
    "opencode": OpenCodeAdapter(),
    "agents": AgentsDirAdapter(),
    "kimi": KimiAdapter(),
}

HUB_TARGETS: tuple[str, ...] = tuple(_TARGET_ADAPTERS.keys())


def get_target_adapter(target: str) -> HubTargetAdapter:
    adapter = _TARGET_ADAPTERS.get(target)
    if adapter is None:
        raise HubError(f"未知 Hub 目标端: {target}（可选: {', '.join(HUB_TARGETS)}）")
    return adapter


def list_target_adapters(targets: list[str] | tuple[str, ...] | None = None) -> list[HubTargetAdapter]:
    if not targets:
        return [_TARGET_ADAPTERS[t] for t in HUB_TARGETS]
    return [get_target_adapter(t) for t in targets]
