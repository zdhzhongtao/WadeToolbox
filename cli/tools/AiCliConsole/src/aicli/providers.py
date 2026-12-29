"""Provider catalog, preset definitions, user config overrides, and anti-misbilling guardrails."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse


class GuardrailError(ValueError):
    """Raised when a provider endpoint or preset violates safety guardrails."""


@dataclass(frozen=True)
class ProviderSpec:
    id: str
    display_name: str
    secret_name: str | None
    env_key: str | None
    claude_base_url: str | None = None
    codex_base_url: str | None = None
    codex_provider_id: str | None = None
    codex_wire_api: str = "responses"
    kimi_base_url: str | None = None
    kimi_provider_id: str | None = None
    kimi_type: str = "openai"
    gemini_base_url: str | None = None
    opencode_base_url: str | None = None
    opencode_provider_id: str | None = None
    copilot_base_url: str | None = None
    copilot_provider_id: str | None = None
    copilot_type: str = "openai"
    copilot_wire_api: str = "completions"
    dsh_base_url: str | None = None
    dsh_provider_id: str | None = None
    models_url: str | None = None
    compact_window_1m: str | None = None
    coding_plan_guard: bool = False
    native_1m: bool = False  # 提供方使用原生 1M 模型 ID（不带 [1m] 后缀）
    official: bool = False


@dataclass(frozen=True)
class PresetSpec:
    tool: str
    name: str
    provider: str
    model: str
    description: str = ""
    # Claude-specific
    opus_model: str | None = None
    sonnet_model: str | None = None
    haiku_model: str | None = None
    subagent_model: str | None = None
    effort_level: str | None = None
    compact_window: str | None = None
    is_1m: bool = False
    clear_env: bool = False
    # Codex-specific
    reasoning_effort: str | None = None
    supports_reasoning_summaries: bool | None = None
    # Kimi-specific
    alias: str | None = None
    max_context_size: int | None = None
    max_output_size: int | None = None
    thinking_enabled: bool | None = None
    thinking_effort: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


BUILTIN_PROVIDERS: dict[str, ProviderSpec] = {
    "volc": ProviderSpec(
        id="volc",
        display_name="火山方舟 Coding Plan",
        secret_name="volc_ark",
        env_key="ARK_API_KEY",
        claude_base_url="https://ark.cn-beijing.volces.com/api/coding",
        codex_base_url="https://ark.cn-beijing.volces.com/api/coding/v3",
        codex_provider_id="volcengine-coding-plan",
        codex_wire_api="responses",
        kimi_base_url="https://ark.cn-beijing.volces.com/api/coding/v3",
        kimi_provider_id="volc",
        kimi_type="openai",
        opencode_base_url="https://ark.cn-beijing.volces.com/api/coding/v3",
        opencode_provider_id="volc",
        copilot_base_url="https://ark.cn-beijing.volces.com/api/coding/v3",
        copilot_provider_id="volc",
        dsh_base_url="https://ark.cn-beijing.volces.com/api/coding/v3",
        dsh_provider_id="volc",
        models_url="https://ark.cn-beijing.volces.com/api/coding/v3/models",
        compact_window_1m="1000000",
        coding_plan_guard=True,
    ),
    "deepseek": ProviderSpec(
        id="deepseek",
        display_name="DeepSeek 原生",
        secret_name="deepseek_native",
        env_key="DEEPSEEK_API_KEY",
        claude_base_url="https://api.deepseek.com/anthropic",
        codex_base_url="https://api.deepseek.com/",
        codex_provider_id="deepseek",
        codex_wire_api="responses",
        kimi_base_url="https://api.deepseek.com/v1",
        kimi_provider_id="deepseek",
        kimi_type="openai",
        opencode_base_url="https://api.deepseek.com/v1",
        opencode_provider_id="deepseek",
        copilot_base_url="https://api.deepseek.com/v1",
        copilot_provider_id="deepseek",
        dsh_base_url="https://api.deepseek.com/v1",
        dsh_provider_id="deepseek",
        models_url="https://api.deepseek.com/models",
        compact_window_1m="786432",
    ),
    "antdigital": ProviderSpec(
        id="antdigital",
        display_name="蚂蚁数科 DTMaaS",
        secret_name="antdigital",
        env_key="ANTDIGITAL_API_KEY",
        claude_base_url="https://maas-api.antdigital.com",
        models_url="https://maas-api.antdigital.com/v1/models",
        compact_window_1m="1000000",
        native_1m=True,
    ),
    "zhipu": ProviderSpec(
        id="zhipu",
        display_name="智谱 BigModel",
        secret_name="zhipu",
        env_key="ZHIPU_API_KEY",
        kimi_base_url="https://open.bigmodel.cn/api/paas/v4",
        kimi_provider_id="zhipu",
        kimi_type="openai",
        opencode_base_url="https://open.bigmodel.cn/api/paas/v4",
        opencode_provider_id="zhipu",
        copilot_base_url="https://open.bigmodel.cn/api/paas/v4",
        copilot_provider_id="zhipu",
        dsh_base_url="https://open.bigmodel.cn/api/paas/v4",
        dsh_provider_id="zhipu",
        models_url="https://open.bigmodel.cn/api/paas/v4/models",
    ),
    "mimo": ProviderSpec(
        id="mimo",
        display_name="小米 MiMo",
        secret_name="mimo",
        env_key="MIMO_API_KEY",
        kimi_base_url="https://api.xiaomimimo.com/v1",
        kimi_provider_id="mimo",
        kimi_type="openai",
        opencode_base_url="https://api.xiaomimimo.com/v1",
        opencode_provider_id="mimo",
        copilot_base_url="https://api.xiaomimimo.com/v1",
        copilot_provider_id="mimo",
        dsh_base_url="https://api.xiaomimimo.com/v1",
        dsh_provider_id="mimo",
        models_url="https://api.xiaomimimo.com/v1/models",
    ),
    "google_gemini": ProviderSpec(
        id="google_gemini",
        display_name="Google Gemini 官方",
        secret_name="gemini_api_key",
        env_key="GEMINI_API_KEY",
        gemini_base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        opencode_base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        opencode_provider_id="google_gemini",
        copilot_base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        copilot_provider_id="google_gemini",
        dsh_base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        dsh_provider_id="google_gemini",
        models_url="https://generativelanguage.googleapis.com/v1beta/openai/models",
    ),
    "openai": ProviderSpec(
        id="openai",
        display_name="OpenAI 官方",
        secret_name="openai_api_key",
        env_key="OPENAI_API_KEY",
        codex_base_url="https://api.openai.com/v1",
        codex_provider_id="openai",
        codex_wire_api="responses",
        opencode_base_url="https://api.openai.com/v1",
        opencode_provider_id="openai",
        copilot_base_url="https://api.openai.com/v1",
        copilot_provider_id="openai",
        dsh_base_url="https://api.openai.com/v1",
        dsh_provider_id="openai",
        models_url="https://api.openai.com/v1/models",
    ),
    "anthropic": ProviderSpec(
        id="anthropic",
        display_name="Anthropic 官方",
        secret_name=None,
        env_key=None,
        official=True,
    ),
}


def _claude_preset(
    name: str,
    provider: str,
    model: str,
    subagent: str,
    description: str,
    *,
    is_1m: bool = False,
    compact_window: str | None = None,
    effort: str = "max",
) -> PresetSpec:
    return PresetSpec(
        tool="claude",
        name=name,
        provider=provider,
        model=model,
        opus_model=model,
        sonnet_model=model,
        haiku_model=subagent,
        subagent_model=subagent,
        effort_level=effort,
        compact_window=compact_window,
        is_1m=is_1m,
        description=description,
    )


BUILTIN_PRESETS: dict[str, dict[str, PresetSpec]] = {
    "claude": {
        "ds-pro-1m": _claude_preset(
            "ds-pro-1m", "deepseek", "deepseek-v4-pro[1m]", "deepseek-flash",
            "DeepSeek 原生 Pro(1M) 主 / Flash 子", is_1m=True, compact_window="786432",
        ),
        "ds-flash-1m": _claude_preset(
            "ds-flash-1m", "deepseek", "deepseek-flash[1m]", "deepseek-flash",
            "DeepSeek 原生 V4.1 Flash(1M) 全量（最省）", is_1m=True, compact_window="786432",
        ),
        "volc-ds-flash-1m": _claude_preset(
            "volc-ds-flash-1m", "volc", "deepseek-v4.1-flash[1m]", "deepseek-v4.1-flash",
            "火山 Coding Plan DeepSeek V4.1 Flash(1M)", is_1m=True, compact_window="1000000",
        ),
        "volc-ds-flash-eco-1m": _claude_preset(
            "volc-ds-flash-eco-1m", "volc", "deepseek-v4.1-flash-economy[1m]", "deepseek-v4.1-flash-economy",
            "火山 Coding Plan DeepSeek V4.1 Flash Economy(1M)", is_1m=True, compact_window="1000000",
        ),
        "volc-ds-pro-1m": _claude_preset(
            "volc-ds-pro-1m", "volc", "deepseek-v4-pro[1m]", "deepseek-v4.1-flash",
            "火山 Coding Plan DeepSeek V4 Pro(1M) / Flash 子", is_1m=True, compact_window="1000000",
        ),
        "volc-ds-v4-flash-1m": _claude_preset(
            "volc-ds-v4-flash-1m", "volc", "deepseek-v4-flash[1m]", "deepseek-v4-flash",
            "火山 Coding Plan DeepSeek V4 Flash(1M)", is_1m=True, compact_window="1000000",
        ),
        "volc-glm-5.3-1m": _claude_preset(
            "volc-glm-5.3-1m", "volc", "glm-5.3[1m]", "glm-5.3-flash",
            "火山 Coding Plan GLM 5.3(1M) / Flash 子", is_1m=True, compact_window="1000000",
        ),
        "volc-kimi-k3.1-pro-1m": _claude_preset(
            "volc-kimi-k3.1-pro-1m", "volc", "kimi-k3.1-pro[1m]", "kimi-k3",
            "火山 Coding Plan Kimi K3.1 Pro(1M) / K3 子", is_1m=True, compact_window="1000000",
        ),
        "volc-kimi-k3": _claude_preset(
            "volc-kimi-k3", "volc", "kimi-k3", "kimi-k3",
            "火山 Coding Plan Kimi K3", is_1m=False, compact_window=None,
        ),
        "volc-doubao-2.1-pro": _claude_preset(
            "volc-doubao-2.1-pro", "volc", "doubao-seed-2.1-pro", "doubao-seed-2.1-lite",
            "火山 Coding Plan Doubao Seed 2.1 Pro / Lite 子", is_1m=False, compact_window=None,
        ),
        "ant-ds41f-1214": _claude_preset(
            "ant-ds41f-1214", "antdigital", "deepseek-v4.1-flash-1214", "deepseek-v4.1-flash-1214",
            "蚂蚁数科 DTMaaS DeepSeek V4.1 Flash 1214（原生 1M）", is_1m=True, compact_window="1000000",
        ),
        "ant-ds41f-1017": _claude_preset(
            "ant-ds41f-1017", "antdigital", "deepseek-v4.1-flash-1017", "deepseek-v4.1-flash-1017",
            "蚂蚁数科 DTMaaS DeepSeek V4.1 Flash 1017（原生 1M）", is_1m=True, compact_window="1000000",
        ),
        "ant-ds-pro-0813": _claude_preset(
            "ant-ds-pro-0813", "antdigital", "deepseek-v4-pro-0813", "deepseek-v4-pro-0813",
            "蚂蚁数科 DTMaaS DeepSeek V4 Pro 0813（原生 1M）", is_1m=True, compact_window="1000000",
        ),
        "official": PresetSpec(
            tool="claude",
            name="official",
            provider="anthropic",
            model="official",
            description="恢复官方 Claude（清空自定义 env 映射，保留权限与主题）",
            clear_env=True,
        ),
    },
    "codex": {
        "volc-glm-5.3": PresetSpec(
            tool="codex", name="volc-glm-5.3", provider="volc", model="glm-5.3",
            reasoning_effort="high", supports_reasoning_summaries=True,
            description="火山 Coding Plan GLM 5.3",
        ),
        "volc-ds-v4-pro": PresetSpec(
            tool="codex", name="volc-ds-v4-pro", provider="volc", model="deepseek-v4-pro",
            reasoning_effort="high", supports_reasoning_summaries=True,
            description="火山 Coding Plan DeepSeek V4 Pro",
        ),
        "volc-ds-v4-flash": PresetSpec(
            tool="codex", name="volc-ds-v4-flash", provider="volc", model="deepseek-v4-flash",
            reasoning_effort="high", supports_reasoning_summaries=True,
            description="火山 Coding Plan DeepSeek V4 Flash",
        ),
        "volc-doubao-2.1-pro": PresetSpec(
            tool="codex", name="volc-doubao-2.1-pro", provider="volc", model="doubao-seed-2.1-pro",
            reasoning_effort="high", supports_reasoning_summaries=True,
            description="火山 Coding Plan Doubao Seed 2.1 Pro",
        ),
        "volc-doubao-2.1-turbo": PresetSpec(
            tool="codex", name="volc-doubao-2.1-turbo", provider="volc", model="doubao-seed-2.1-turbo",
            reasoning_effort="high", supports_reasoning_summaries=True,
            description="火山 Coding Plan Doubao Seed 2.1 Turbo",
        ),
        "volc-doubao-evolving": PresetSpec(
            tool="codex", name="volc-doubao-evolving", provider="volc", model="doubao-seed-evolving",
            reasoning_effort="high", supports_reasoning_summaries=True,
            description="火山 Coding Plan Doubao Seed Evolving",
        ),
        "volc-minimax-m3": PresetSpec(
            tool="codex", name="volc-minimax-m3", provider="volc", model="minimax-m3",
            reasoning_effort="high", supports_reasoning_summaries=True,
            description="火山 Coding Plan MiniMax M3",
        ),
        "volc-kimi-k2.7-code": PresetSpec(
            tool="codex", name="volc-kimi-k2.7-code", provider="volc", model="kimi-k2.7-code",
            reasoning_effort="high", supports_reasoning_summaries=None,
            description="火山 Coding Plan Kimi K2.7 Code（自动移除不支持的 reasoning_summaries）",
        ),
        "ds-v4-flash": PresetSpec(
            tool="codex", name="ds-v4-flash", provider="deepseek", model="deepseek-v4-flash",
            reasoning_effort="high", supports_reasoning_summaries=True,
            description="DeepSeek 原生 V4 Flash",
        ),
        "ds-v4-pro": PresetSpec(
            tool="codex", name="ds-v4-pro", provider="deepseek", model="deepseek-v4-pro",
            reasoning_effort="high", supports_reasoning_summaries=True,
            description="DeepSeek 原生 V4 Pro",
        ),
    },
    "kimi": {
        "mimo-v2.6-flash": PresetSpec(
            tool="kimi", name="mimo-v2.6-flash", provider="mimo", model="mimo-v2.6-flash",
            alias="mimo-v2.6-flash", max_context_size=1048576, max_output_size=131072,
            description="小米 MiMo V2.6 Flash",
        ),
        "ds-v4-pro": PresetSpec(
            tool="kimi", name="ds-v4-pro", provider="deepseek", model="deepseek-v4-pro",
            alias="deepseek-v4-pro-official", max_context_size=1048576, max_output_size=393216,
            description="DeepSeek 原生 V4 Pro",
        ),
        "ds-v4-flash": PresetSpec(
            tool="kimi", name="ds-v4-flash", provider="deepseek", model="deepseek-v4-flash",
            alias="deepseek-v4-flash-official", max_context_size=1048576, max_output_size=393216,
            description="DeepSeek 原生 V4 Flash",
        ),
        "zhipu-glm-5.3": PresetSpec(
            tool="kimi", name="zhipu-glm-5.3", provider="zhipu", model="glm-5.3",
            alias="glm-5.3-zhipu", max_context_size=1000000, max_output_size=131072,
            description="智谱官网 GLM 5.3",
        ),
        "zhipu-glm-5.3-flash": PresetSpec(
            tool="kimi", name="zhipu-glm-5.3-flash", provider="zhipu", model="glm-5.3-flash",
            alias="glm-5.3-flash-zhipu", max_context_size=1000000, max_output_size=131072,
            description="智谱官网 GLM 5.3 Flash",
        ),
        "volc-glm-5.3": PresetSpec(
            tool="kimi", name="volc-glm-5.3", provider="volc", model="glm-5.3",
            alias="glm-5.3", max_context_size=1000000, max_output_size=131072,
            description="火山 Coding Plan GLM 5.3",
        ),
        "volc-ds-v4-pro": PresetSpec(
            tool="kimi", name="volc-ds-v4-pro", provider="volc", model="deepseek-v4-pro",
            alias="deepseek-v4-pro", max_context_size=1000000, max_output_size=393216,
            description="火山 Coding Plan DeepSeek V4 Pro",
        ),
        "volc-ds-v4-flash": PresetSpec(
            tool="kimi", name="volc-ds-v4-flash", provider="volc", model="deepseek-v4-flash",
            alias="deepseek-v4-flash", max_context_size=1000000, max_output_size=393216,
            description="火山 Coding Plan DeepSeek V4 Flash",
        ),
        "volc-kimi-k2.7-code": PresetSpec(
            tool="kimi", name="volc-kimi-k2.7-code", provider="volc", model="kimi-k2.7-code",
            alias="kimi-k2.7-code", max_context_size=262144, max_output_size=32768,
            description="火山 Coding Plan Kimi K2.7 Code",
        ),
        "volc-doubao-2.1-turbo": PresetSpec(
            tool="kimi", name="volc-doubao-2.1-turbo", provider="volc", model="doubao-seed-2.1-turbo",
            alias="doubao-seed-2.1-turbo", max_context_size=256000, max_output_size=262144,
            description="火山 Coding Plan Doubao Seed 2.1 Turbo",
        ),
    },
    "gemini": {
        "gemini-2.5-pro": PresetSpec(
            tool="gemini", name="gemini-2.5-pro", provider="google_gemini", model="gemini-2.5-pro",
            description="Google Gemini 2.5 Pro",
        ),
        "gemini-2.5-flash": PresetSpec(
            tool="gemini", name="gemini-2.5-flash", provider="google_gemini", model="gemini-2.5-flash",
            description="Google Gemini 2.5 Flash",
        ),
        "gemini-2.0-flash": PresetSpec(
            tool="gemini", name="gemini-2.0-flash", provider="google_gemini", model="gemini-2.0-flash",
            description="Google Gemini 2.0 Flash",
        ),
    },
    "opencode": {
        "volc-glm-5.3": PresetSpec(
            tool="opencode", name="volc-glm-5.3", provider="volc", model="glm-5.3",
            description="火山 Coding Plan GLM 5.3",
        ),
        "volc-ds-v4-flash": PresetSpec(
            tool="opencode", name="volc-ds-v4-flash", provider="volc", model="deepseek-v4-flash",
            description="火山 Coding Plan DeepSeek V4 Flash",
        ),
        "ds-v4-pro": PresetSpec(
            tool="opencode", name="ds-v4-pro", provider="deepseek", model="deepseek-v4-pro",
            description="DeepSeek 原生 V4 Pro",
        ),
        "ds-v4-flash": PresetSpec(
            tool="opencode", name="ds-v4-flash", provider="deepseek", model="deepseek-v4-flash",
            description="DeepSeek 原生 V4 Flash",
        ),
        "zhipu-glm-5.3": PresetSpec(
            tool="opencode", name="zhipu-glm-5.3", provider="zhipu", model="glm-5.3",
            description="智谱官网 GLM 5.3",
        ),
        "openai-gpt-5": PresetSpec(
            tool="opencode", name="openai-gpt-5", provider="openai", model="gpt-5",
            description="OpenAI 官方 GPT-5",
        ),
    },
    "copilot": {
        "ds-v4-flash": PresetSpec(
            tool="copilot", name="ds-v4-flash", provider="deepseek", model="deepseek-v4-flash",
            description="DeepSeek 原生 V4 Flash",
        ),
        "ds-v4-pro": PresetSpec(
            tool="copilot", name="ds-v4-pro", provider="deepseek", model="deepseek-v4-pro",
            description="DeepSeek 原生 V4 Pro",
        ),
        "volc-ds-v4-flash": PresetSpec(
            tool="copilot", name="volc-ds-v4-flash", provider="volc", model="deepseek-v4-flash",
            description="火山 Coding Plan DeepSeek V4 Flash",
        ),
        "volc-glm-5.3": PresetSpec(
            tool="copilot", name="volc-glm-5.3", provider="volc", model="glm-5.3",
            description="火山 Coding Plan GLM 5.3",
        ),
        "zhipu-glm-5.3": PresetSpec(
            tool="copilot", name="zhipu-glm-5.3", provider="zhipu", model="glm-5.3",
            description="智谱官网 GLM 5.3",
        ),
        "openai-gpt-5": PresetSpec(
            tool="copilot", name="openai-gpt-5", provider="openai", model="gpt-5",
            description="OpenAI 官方 GPT-5",
        ),
    },
    "dsh": {
        "ds-v4-flash": PresetSpec(
            tool="dsh", name="ds-v4-flash", provider="deepseek", model="deepseek-v4-flash",
            reasoning_effort="high", description="DeepSeek 原生 V4 Flash",
        ),
        "ds-v4-pro": PresetSpec(
            tool="dsh", name="ds-v4-pro", provider="deepseek", model="deepseek-v4-pro",
            reasoning_effort="high", description="DeepSeek 原生 V4 Pro",
        ),
        "volc-ds-v4-flash": PresetSpec(
            tool="dsh", name="volc-ds-v4-flash", provider="volc", model="deepseek-v4-flash",
            reasoning_effort="high", description="火山 Coding Plan DeepSeek V4 Flash",
        ),
        "volc-glm-5.3": PresetSpec(
            tool="dsh", name="volc-glm-5.3", provider="volc", model="glm-5.3",
            reasoning_effort="high", description="火山 Coding Plan GLM 5.3",
        ),
        "zhipu-glm-5.3": PresetSpec(
            tool="dsh", name="zhipu-glm-5.3", provider="zhipu", model="glm-5.3",
            reasoning_effort="high", description="智谱官网 GLM 5.3",
        ),
        "openai-gpt-5": PresetSpec(
            tool="dsh", name="openai-gpt-5", provider="openai", model="gpt-5",
            reasoning_effort="high", description="OpenAI 官方 GPT-5",
        ),
    },
}


def load_user_config(config_path: Path) -> dict[str, Any]:
    if not config_path.exists():
        return {}
    text = config_path.read_text(encoding="utf-8-sig")
    if not text.strip():
        return {}
    return tomllib.loads(text)


def load_catalog(config_path: Path | None = None) -> tuple[dict[str, ProviderSpec], dict[str, dict[str, PresetSpec]]]:
    """Return merged built-in and user-defined providers and presets."""
    providers = dict(BUILTIN_PROVIDERS)
    presets: dict[str, dict[str, PresetSpec]] = {
        tool: dict(items) for tool, items in BUILTIN_PRESETS.items()
    }
    if not config_path or not config_path.exists():
        return providers, presets

    cfg = load_user_config(config_path)
    user_providers = cfg.get("providers")
    if isinstance(user_providers, dict):
        for pid, raw in user_providers.items():
            if not isinstance(raw, dict):
                continue
            base = providers.get(pid)
            providers[pid] = ProviderSpec(
                id=pid,
                display_name=str(raw.get("display_name", base.display_name if base else pid)),
                secret_name=raw.get("secret_name", base.secret_name if base else pid),
                env_key=raw.get("env_key", base.env_key if base else None),
                claude_base_url=raw.get("claude_base_url", base.claude_base_url if base else None),
                codex_base_url=raw.get("codex_base_url", base.codex_base_url if base else None),
                codex_provider_id=raw.get("codex_provider_id", base.codex_provider_id if base else pid),
                codex_wire_api=str(raw.get("codex_wire_api", base.codex_wire_api if base else "responses")),
                kimi_base_url=raw.get("kimi_base_url", base.kimi_base_url if base else None),
                kimi_provider_id=raw.get("kimi_provider_id", base.kimi_provider_id if base else pid),
                kimi_type=str(raw.get("kimi_type", base.kimi_type if base else "openai")),
                gemini_base_url=raw.get("gemini_base_url", base.gemini_base_url if base else None),
                opencode_base_url=raw.get("opencode_base_url", base.opencode_base_url if base else None),
                opencode_provider_id=raw.get("opencode_provider_id", base.opencode_provider_id if base else pid),
                copilot_base_url=raw.get("copilot_base_url", base.copilot_base_url if base else None),
                copilot_provider_id=raw.get("copilot_provider_id", base.copilot_provider_id if base else pid),
                copilot_type=str(raw.get("copilot_type", base.copilot_type if base else "openai")),
                copilot_wire_api=str(raw.get("copilot_wire_api", base.copilot_wire_api if base else "completions")),
                dsh_base_url=raw.get("dsh_base_url", base.dsh_base_url if base else None),
                dsh_provider_id=raw.get("dsh_provider_id", base.dsh_provider_id if base else pid),
                models_url=raw.get("models_url", base.models_url if base else None),
                compact_window_1m=str(raw["compact_window_1m"]) if "compact_window_1m" in raw else (base.compact_window_1m if base else None),
                coding_plan_guard=bool(raw.get("coding_plan_guard", base.coding_plan_guard if base else False)),
                native_1m=bool(raw.get("native_1m", base.native_1m if base else False)),
                official=bool(raw.get("official", base.official if base else False)),
            )

    user_presets = cfg.get("presets")
    if isinstance(user_presets, dict):
        for tool, tool_items in user_presets.items():
            if tool not in presets or not isinstance(tool_items, dict):
                continue
            for name, raw in tool_items.items():
                if not isinstance(raw, dict):
                    continue
                model = str(raw.get("model", ""))
                provider_id = str(raw.get("provider", ""))
                presets[tool][name] = PresetSpec(
                    tool=tool,
                    name=name,
                    provider=provider_id,
                    model=model,
                    description=str(raw.get("description", "")),
                    opus_model=raw.get("opus_model", model if tool == "claude" else None),
                    sonnet_model=raw.get("sonnet_model", model if tool == "claude" else None),
                    haiku_model=raw.get("haiku_model", model if tool == "claude" else None),
                    subagent_model=raw.get("subagent_model", model if tool == "claude" else None),
                    effort_level=raw.get("effort_level"),
                    compact_window=str(raw["compact_window"]) if "compact_window" in raw and raw["compact_window"] is not None else None,
                    is_1m=bool(raw.get("is_1m", model.endswith("[1m]"))),
                    clear_env=bool(raw.get("clear_env", False)),
                    reasoning_effort=raw.get("reasoning_effort"),
                    supports_reasoning_summaries=raw.get("supports_reasoning_summaries"),
                    alias=raw.get("alias", model if tool == "kimi" else None),
                    max_context_size=int(raw["max_context_size"]) if "max_context_size" in raw else None,
                    max_output_size=int(raw["max_output_size"]) if "max_output_size" in raw else None,
                    thinking_enabled=raw.get("thinking_enabled"),
                    thinking_effort=raw.get("thinking_effort"),
                )
    return providers, presets


def _is_volc_ark_host(host: str) -> bool:
    h = host.lower()
    return h.endswith(".volces.com") and h.startswith("ark.")


def _normalize_url_path(path: str) -> str:
    """Normalize URL path for guardrail checks (decode, lowercase, resolve dot segments)."""
    raw = unquote(path or "")
    segments: list[str] = []
    for part in raw.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if segments:
                segments.pop()
            continue
        segments.append(part.lower())
    return "/" + "/".join(segments) if segments else ""


def validate_endpoint(
    base_url: str | None,
    *,
    tool: str,
    provider: ProviderSpec | None = None,
    check_protocol: bool = True,
) -> list[str]:
    """Validate an endpoint URL against anti-misbilling and protocol safety rules.

    Returns a list of error strings (empty means safe).
    """
    if base_url is None or not str(base_url).strip():
        return ["端点地址不能为空"]
    errors: list[str] = []
    parsed = urlparse(str(base_url).strip())
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower().rstrip(".")
    path = _normalize_url_path(parsed.path or "")

    if scheme not in ("https", "http"):
        errors.append(f"不支持的协议: {base_url}")
        return errors
    if not host:
        errors.append(f"端点地址缺少主机名: {base_url}")
        return errors

    if scheme == "http" and host not in ("localhost", "127.0.0.1", "::1"):
        errors.append(f"安全拦截：非本地端点禁止使用明文 HTTP: {base_url}")

    is_coding_plan = _is_volc_ark_host(host) or bool(provider and provider.coding_plan_guard)
    if is_coding_plan:
        if path == "/api/v3" or path.startswith("/api/v3/"):
            errors.append(
                f"防误扣费拦截：火山方舟 Coding Plan 禁止配置为 {base_url}（/api/v3 会绕过包月额度按量计费），请改用 /api/coding 或 /api/coding/v3"
            )
        elif not (path == "/api/coding" or path.startswith("/api/coding/")):
            errors.append(
                f"防误扣费拦截：火山方舟 Coding Plan 端点必须位于 /api/coding 路径下，当前为: {base_url}"
            )
        elif check_protocol and tool == "claude" and (path == "/api/coding/v3" or path.startswith("/api/coding/v3/")):
            errors.append(
                f"协议护栏拦截：Claude Code（Anthropic 协议）的火山方舟 Coding Plan 端点应为 /api/coding，而非 {base_url}"
            )
        elif check_protocol and tool in ("codex", "kimi", "opencode", "copilot", "dsh") and not (
            path == "/api/coding/v3" or path.startswith("/api/coding/v3/")
        ):
            errors.append(
                f"协议护栏拦截：{tool} 应使用火山方舟 Coding Plan 的 /api/coding/v3 端点，而非 {base_url}"
            )

    return errors


def validate_models_url(models_url: str | None, *, provider: ProviderSpec | None = None) -> list[str]:
    """Validate a provider `/models` listing URL: scheme safety + anti-misbilling path.

    The protocol-specific base_url rule (Anthropic `/api/coding` vs `/api/coding/v3`) does not
    apply to the `/models` sub-path, so only scheme and misbilling guards are enforced.
    """
    return validate_endpoint(models_url, tool="models", provider=provider, check_protocol=False)


def validate_claude_1m_consistency(
    model: str | None,
    compact_window: str | None,
    *,
    is_1m: bool | None = None,
    provider: ProviderSpec | None = None,
    opus_model: str | None = None,
    sonnet_model: str | None = None,
) -> list[str]:
    """Validate `[1m]` suffix and `CLAUDE_CODE_AUTO_COMPACT_WINDOW` consistency."""
    errors: list[str] = []
    model_str = model or ""
    has_1m_suffix = model_str.endswith("[1m]")
    expect_1m = has_1m_suffix if is_1m is None else is_1m

    if provider is not None and provider.native_1m:
        # 原生 1M 网关（如蚂蚁数科）：模型 ID 直接写原生名，不带 [1m] 后缀，用压缩窗口启用 1M。
        if has_1m_suffix:
            errors.append(f"1M 上下文护栏：{provider.display_name} 使用原生 1M 模型 ID，不应添加 [1m] 后缀: {model_str}")
        native_expect_1m = bool(compact_window) if is_1m is None else bool(is_1m)
        if native_expect_1m:
            if not compact_window:
                errors.append("1M 上下文护栏：原生 1M 模型必须同步设置 CLAUDE_CODE_AUTO_COMPACT_WINDOW")
            else:
                try:
                    win_int = int(str(compact_window))
                except ValueError:
                    errors.append(f"1M 上下文护栏：CLAUDE_CODE_AUTO_COMPACT_WINDOW 不是有效整数: {compact_window}")
                else:
                    if win_int <= 0:
                        errors.append(f"1M 上下文护栏：CLAUDE_CODE_AUTO_COMPACT_WINDOW 必须为正整数，当前为: {compact_window}")
                    elif provider.compact_window_1m and str(win_int) != provider.compact_window_1m:
                        errors.append(
                            f"1M 上下文护栏：{provider.display_name} 推荐 CLAUDE_CODE_AUTO_COMPACT_WINDOW={provider.compact_window_1m}，当前为 {compact_window}"
                        )
        return errors

    if expect_1m and not has_1m_suffix:
        errors.append(f"1M 上下文护栏：预设声明为 1M 上下文，但主模型缺少 [1m] 后缀: {model_str}")
    if not expect_1m and has_1m_suffix:
        errors.append(f"1M 上下文护栏：模型包含 [1m] 后缀但预设未启用 1M: {model_str}")

    if expect_1m:
        for role_name, mval in (("OPUS", opus_model), ("SONNET", sonnet_model)):
            if mval is not None and not mval.endswith("[1m]"):
                errors.append(
                    f"1M 上下文护栏：{role_name} 模型 {mval} 缺少 [1m] 后缀（会退化为普通窗口）"
                )
        if not compact_window:
            errors.append("1M 上下文护栏：启用 [1m] 时必须同步设置 CLAUDE_CODE_AUTO_COMPACT_WINDOW")
        else:
            try:
                win_int = int(str(compact_window))
                if win_int <= 0:
                    errors.append(f"1M 上下文护栏：CLAUDE_CODE_AUTO_COMPACT_WINDOW 必须为正整数，当前为: {compact_window}")
            except ValueError:
                errors.append(f"1M 上下文护栏：CLAUDE_CODE_AUTO_COMPACT_WINDOW 不是有效整数: {compact_window}")
            else:
                if provider and provider.compact_window_1m and str(win_int) != provider.compact_window_1m:
                    errors.append(
                        f"1M 上下文护栏：{provider.display_name} 推荐 CLAUDE_CODE_AUTO_COMPACT_WINDOW={provider.compact_window_1m}，当前为 {compact_window}"
                    )
    else:
        # 非 1M 预设：主模型已在上面检查过残留 [1m]，这里补查 OPUS/SONNET 是否残留 [1m]
        for role_name, mval in (("OPUS", opus_model), ("SONNET", sonnet_model)):
            if mval is not None and mval.endswith("[1m]"):
                errors.append(
                    f"1M 上下文护栏：非 1M 预设的 {role_name} 模型 {mval} 不应残留 [1m] 后缀"
                )
        if compact_window:
            errors.append(
                f"1M 上下文护栏：普通上下文预设不应残留 CLAUDE_CODE_AUTO_COMPACT_WINDOW={compact_window}"
            )
    return errors


def validate_preset(preset: PresetSpec, provider: ProviderSpec | None) -> list[str]:
    if preset.clear_env:
        return []
    errors: list[str] = []
    if provider is None:
        return [f"未知提供方: {preset.provider}"]
    if preset.tool == "claude":
        if not provider.claude_base_url:
            errors.append(f"提供方 {provider.id} 未配置 claude_base_url")
        else:
            errors.extend(validate_endpoint(provider.claude_base_url, tool="claude", provider=provider))
        errors.extend(
            validate_claude_1m_consistency(
                preset.model,
                preset.compact_window,
                is_1m=preset.is_1m,
                provider=provider,
                opus_model=preset.opus_model,
                sonnet_model=preset.sonnet_model,
            )
        )
    elif preset.tool == "codex":
        if not provider.codex_base_url:
            errors.append(f"提供方 {provider.id} 未配置 codex_base_url")
        else:
            errors.extend(validate_endpoint(provider.codex_base_url, tool="codex", provider=provider))
    elif preset.tool == "kimi":
        if not provider.kimi_base_url:
            errors.append(f"提供方 {provider.id} 未配置 kimi_base_url")
        else:
            errors.extend(validate_endpoint(provider.kimi_base_url, tool="kimi", provider=provider))
        if preset.max_context_size is not None and preset.max_context_size <= 0:
            errors.append(f"max_context_size 必须为正整数: {preset.max_context_size}")
        if preset.max_output_size is not None and preset.max_output_size <= 0:
            errors.append(f"max_output_size 必须为正整数: {preset.max_output_size}")
    elif preset.tool == "gemini":
        if not provider.gemini_base_url:
            errors.append(f"提供方 {provider.id} 未配置 gemini_base_url")
        else:
            errors.extend(validate_endpoint(provider.gemini_base_url, tool="gemini", provider=provider))
    elif preset.tool == "opencode":
        if not provider.opencode_base_url:
            errors.append(f"提供方 {provider.id} 未配置 opencode_base_url")
        else:
            errors.extend(validate_endpoint(provider.opencode_base_url, tool="opencode", provider=provider))
    elif preset.tool == "copilot":
        if not provider.copilot_base_url:
            errors.append(f"提供方 {provider.id} 未配置 copilot_base_url")
        else:
            errors.extend(validate_endpoint(provider.copilot_base_url, tool="copilot", provider=provider))
    elif preset.tool == "dsh":
        if not provider.dsh_base_url:
            errors.append(f"提供方 {provider.id} 未配置 dsh_base_url")
        else:
            errors.extend(validate_endpoint(provider.dsh_base_url, tool="dsh", provider=provider))
    return errors


def provider_base_url(provider: ProviderSpec | None, tool: str) -> str | None:
    """Return the configured base URL for a given (provider, agent tool) pair."""
    if provider is None:
        return None
    if tool == "claude":
        return provider.claude_base_url
    if tool == "codex":
        return provider.codex_base_url
    if tool == "kimi":
        return provider.kimi_base_url
    if tool == "gemini":
        return provider.gemini_base_url
    if tool == "opencode":
        return provider.opencode_base_url
    if tool == "copilot":
        return provider.copilot_base_url
    if tool == "dsh":
        return provider.dsh_base_url
    return None


def detect_provider_by_url(base_url: str | None, providers: dict[str, ProviderSpec]) -> ProviderSpec | None:
    if not base_url:
        return None
    norm = base_url.strip().rstrip("/").lower()
    for p in providers.values():
        for cand in (
            p.claude_base_url,
            p.codex_base_url,
            p.kimi_base_url,
            p.gemini_base_url,
            p.opencode_base_url,
            p.copilot_base_url,
            p.dsh_base_url,
        ):
            if cand and cand.strip().rstrip("/").lower() == norm:
                return p
    parsed = urlparse(norm)
    host = (parsed.hostname or "").lower()
    if _is_volc_ark_host(host):
        return providers.get("volc")
    if host == "api.deepseek.com":
        return providers.get("deepseek")
    if host == "maas-api.antdigital.com":
        return providers.get("antdigital")
    if host == "open.bigmodel.cn":
        return providers.get("zhipu")
    if host == "api.xiaomimimo.com":
        return providers.get("mimo")
    if host == "generativelanguage.googleapis.com":
        return providers.get("google_gemini")
    if host == "api.openai.com":
        return providers.get("openai")
    return None


def derive_models_url(
    base_url: str | None, provider: ProviderSpec | None = None, *, validate_tool: str | None = None
) -> str | None:
    if provider and provider.models_url:
        if validate_tool:
            errs = validate_models_url(provider.models_url, provider=provider)
            if errs:
                return None
        return provider.models_url
    if not base_url:
        return None
    stripped = base_url.strip().rstrip("/")
    parsed = urlparse(stripped)
    host = (parsed.hostname or "").lower()
    if host == "api.deepseek.com":
        return "https://api.deepseek.com/models"
    if _is_volc_ark_host(host) and parsed.path.rstrip("/") == "/api/coding":
        return f"{parsed.scheme}://{parsed.netloc}/api/coding/v3/models"
    return f"{stripped}/models"


def strip_context_suffix(model: str | None) -> str:
    if not model:
        return ""
    if model.endswith("[1m]"):
        return model[:-4]
    return model
