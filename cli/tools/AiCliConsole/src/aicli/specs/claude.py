"""Claude Code adapter (`~/.claude/settings.json`)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..format import UNSET_TEXT, mask_secret
from ..providers import (
    PresetSpec,
    ProviderSpec,
    detect_provider_by_url,
    validate_claude_1m_consistency,
    validate_endpoint,
    validate_preset,
)
from ..secrets import SecretStore, resolve_secret
from .base import ToolStatus, WritePlan

TOOL_NAME = "claude"

MANAGED_ENV_KEYS = (
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_BASE_URL",
    "ANTHROPIC_MODEL",
    "ANTHROPIC_DEFAULT_OPUS_MODEL",
    "ANTHROPIC_DEFAULT_SONNET_MODEL",
    "ANTHROPIC_DEFAULT_HAIKU_MODEL",
    "CLAUDE_CODE_SUBAGENT_MODEL",
    "CLAUDE_CODE_EFFORT_LEVEL",
    "CLAUDE_CODE_AUTO_COMPACT_WINDOW",
)


def parse_config(data_bytes: bytes) -> dict[str, Any]:
    text = data_bytes.decode("utf-8-sig")
    obj = json.loads(text)
    if not isinstance(obj, dict):
        raise ValueError("settings.json 根节点必须为 JSON 对象")
    if "env" in obj and obj["env"] is not None and not isinstance(obj["env"], dict):
        raise ValueError("settings.json 的 env 字段必须为 JSON 对象")
    return obj


def read_status(config_path: Path, providers: dict[str, ProviderSpec]) -> ToolStatus:
    if not config_path.exists():
        return ToolStatus(
            tool=TOOL_NAME,
            config_path=str(config_path),
            exists=False,
            parseable=True,
            provider="官方默认（无配置文件）",
            primary_model="-",
            secondary_model="-",
            tier_info="-",
            secret_masked=UNSET_TEXT,
        )
    try:
        data = parse_config(config_path.read_bytes())
    except json.JSONDecodeError as exc:
        return ToolStatus(
            tool=TOOL_NAME,
            config_path=str(config_path),
            exists=True,
            parseable=False,
            error=f"JSON 解析失败（第 {exc.lineno} 行，第 {exc.colno} 列）: {exc.msg}",
        )
    except Exception as exc:
        return ToolStatus(
            tool=TOOL_NAME,
            config_path=str(config_path),
            exists=True,
            parseable=False,
            error=str(exc),
        )

    env = data.get("env") if isinstance(data.get("env"), dict) else {}
    base_url = str(env.get("ANTHROPIC_BASE_URL") or "")
    token = str(env.get("ANTHROPIC_AUTH_TOKEN") or "")
    model = str(env.get("ANTHROPIC_MODEL") or "")
    subagent = str(env.get("CLAUDE_CODE_SUBAGENT_MODEL") or env.get("ANTHROPIC_DEFAULT_HAIKU_MODEL") or "")
    effort = str(env.get("CLAUDE_CODE_EFFORT_LEVEL") or "")
    compact = str(env.get("CLAUDE_CODE_AUTO_COMPACT_WINDOW") or "")

    provider_spec = detect_provider_by_url(base_url, providers)
    if not base_url and not model:
        provider_label = "官方默认"
    elif provider_spec:
        provider_label = provider_spec.display_name
    else:
        provider_label = "自定义"

    tier_parts: list[str] = []
    if effort:
        tier_parts.append(f"effort={effort}")
    if compact:
        tier_parts.append(f"compact={compact}")
    if model.endswith("[1m]"):
        tier_parts.append("1M")

    guard_errors: list[str] = []
    if base_url:
        guard_errors.extend(validate_endpoint(base_url, tool=TOOL_NAME, provider=provider_spec))
    if model or compact:
        guard_errors.extend(
            validate_claude_1m_consistency(
                model or None,
                compact or None,
                provider=provider_spec,
                opus_model=str(env["ANTHROPIC_DEFAULT_OPUS_MODEL"]) if "ANTHROPIC_DEFAULT_OPUS_MODEL" in env else None,
                sonnet_model=str(env["ANTHROPIC_DEFAULT_SONNET_MODEL"]) if "ANTHROPIC_DEFAULT_SONNET_MODEL" in env else None,
            )
        )

    return ToolStatus(
        tool=TOOL_NAME,
        config_path=str(config_path),
        exists=True,
        parseable=True,
        provider=provider_label,
        base_url=base_url,
        primary_model=model or "-",
        secondary_model=subagent or "-",
        tier_info=" / ".join(tier_parts) if tier_parts else "-",
        secret_masked=mask_secret(token),
        secret_source="config" if token else "none",
        guardrail_errors=guard_errors,
    )


def extract_probe_target(config_path: Path, providers: dict[str, ProviderSpec], secret_store: SecretStore) -> dict[str, Any]:
    if not config_path.exists():
        return {"error": f"配置文件不存在: {config_path}"}
    data = parse_config(config_path.read_bytes())
    env = data.get("env") if isinstance(data.get("env"), dict) else {}
    base_url = str(env.get("ANTHROPIC_BASE_URL") or "").strip()
    token = str(env.get("ANTHROPIC_AUTH_TOKEN") or "").strip()
    model = str(env.get("ANTHROPIC_MODEL") or "").strip()
    provider_spec = detect_provider_by_url(base_url, providers)
    # Claude Code can only read `settings.json`'s env block (or process env), never our
    # DPAPI `secrets.dat`; do not fall back to the DPAPI store when probing.
    return {
        "tool": TOOL_NAME,
        "provider": provider_spec,
        "provider_label": provider_spec.display_name if provider_spec else ("自定义" if base_url else "官方默认"),
        "base_url": base_url,
        "model": model,
        "api_key": token,
    }


def extract_importable_secrets(config_path: Path, providers: dict[str, ProviderSpec]) -> list[tuple[str, str]]:
    if not config_path.exists():
        return []
    data = parse_config(config_path.read_bytes())
    env = data.get("env") if isinstance(data.get("env"), dict) else {}
    base_url = str(env.get("ANTHROPIC_BASE_URL") or "").strip()
    token = str(env.get("ANTHROPIC_AUTH_TOKEN") or "").strip()
    if not token:
        return []
    ps = detect_provider_by_url(base_url, providers)
    name = ps.secret_name if (ps and ps.secret_name) else "claude_auth_token"
    return [(name, token)]


def build_write_plan(
    config_path: Path,
    preset: PresetSpec,
    provider: ProviderSpec | None,
    providers: dict[str, ProviderSpec],
    secret_store: SecretStore,
    *,
    secret_override: str | None = None,
) -> WritePlan:
    guard_errors = validate_preset(preset, provider)
    if guard_errors:
        raise ValueError("；".join(guard_errors))
    assert provider is not None

    original_bytes: bytes | None = None
    has_bom = False
    nl = "\n"
    if config_path.exists():
        original_bytes = config_path.read_bytes()
        has_bom = original_bytes.startswith(b"\xef\xbb\xbf")
        if b"\r\n" in original_bytes:
            nl = "\r\n"
        current_obj = parse_config(original_bytes)
    else:
        current_obj = {}

    cur_env = dict(current_obj.get("env")) if isinstance(current_obj.get("env"), dict) else {}
    old_token = str(cur_env.get("ANTHROPIC_AUTH_TOKEN") or "")
    old_base = str(cur_env.get("ANTHROPIC_BASE_URL") or "")
    old_provider = detect_provider_by_url(old_base, providers)

    new_obj: dict[str, Any] = {k: v for k, v in current_obj.items() if k != "env"}
    preserved_top = {k: v for k, v in current_obj.items() if k != "env"}
    new_env = dict(cur_env)

    extra_secrets: list[str] = []
    if old_token:
        extra_secrets.append(old_token)

    if preset.clear_env:
        for k in MANAGED_ENV_KEYS:
            new_env.pop(k, None)
        secret_status = "cleared" if old_token else "unchanged"
        expected_env: dict[str, str | None] = {k: None for k in MANAGED_ENV_KEYS}
    else:
        assert provider.claude_base_url is not None
        if secret_override:
            resolved_key = secret_override
        else:
            resolved_key, _src = resolve_secret(secret_store, provider.secret_name, provider.env_key)
        if resolved_key:
            token_to_use = resolved_key
            extra_secrets.append(resolved_key)
        elif old_token and old_provider and old_provider.id == provider.id:
            token_to_use = old_token
        else:
            raise ValueError(
                f"缺少 {provider.display_name} 的密钥：请先执行 "
                f"`aicli secrets set {provider.secret_name or provider.id}` "
                f"或 `aicli secrets import --yes`"
            )

        if not old_token:
            secret_status = "set"
        elif token_to_use != old_token:
            secret_status = "changed"
        else:
            secret_status = "unchanged"

        new_env["ANTHROPIC_AUTH_TOKEN"] = token_to_use
        new_env["ANTHROPIC_BASE_URL"] = provider.claude_base_url
        new_env["ANTHROPIC_MODEL"] = preset.model
        new_env["ANTHROPIC_DEFAULT_OPUS_MODEL"] = preset.opus_model or preset.model
        new_env["ANTHROPIC_DEFAULT_SONNET_MODEL"] = preset.sonnet_model or preset.model
        new_env["ANTHROPIC_DEFAULT_HAIKU_MODEL"] = preset.haiku_model or preset.model
        new_env["CLAUDE_CODE_SUBAGENT_MODEL"] = preset.subagent_model or preset.haiku_model or preset.model
        if preset.effort_level:
            new_env["CLAUDE_CODE_EFFORT_LEVEL"] = preset.effort_level
        else:
            # Target preset has no effort level: clear any leftover effort from the old preset
            new_env.pop("CLAUDE_CODE_EFFORT_LEVEL", None)
        if preset.is_1m and preset.compact_window:
            new_env["CLAUDE_CODE_AUTO_COMPACT_WINDOW"] = str(preset.compact_window)
        else:
            new_env.pop("CLAUDE_CODE_AUTO_COMPACT_WINDOW", None)

        expected_env = {
            "ANTHROPIC_AUTH_TOKEN": token_to_use,
            "ANTHROPIC_BASE_URL": provider.claude_base_url,
            "ANTHROPIC_MODEL": preset.model,
            "ANTHROPIC_DEFAULT_OPUS_MODEL": preset.opus_model or preset.model,
            "ANTHROPIC_DEFAULT_SONNET_MODEL": preset.sonnet_model or preset.model,
            "ANTHROPIC_DEFAULT_HAIKU_MODEL": preset.haiku_model or preset.model,
            "CLAUDE_CODE_SUBAGENT_MODEL": preset.subagent_model or preset.haiku_model or preset.model,
            "CLAUDE_CODE_AUTO_COMPACT_WINDOW": str(preset.compact_window) if (preset.is_1m and preset.compact_window) else None,
            "CLAUDE_CODE_EFFORT_LEVEL": preset.effort_level or None,
        }

    # Preserve the original top-level key order AND the existing `env` position.
    ordered: dict[str, Any] = {}
    if "env" in current_obj:
        for k, v in current_obj.items():
            if k == "env":
                if new_env:
                    ordered["env"] = new_env
            else:
                ordered[k] = v
    else:
        if new_env:
            ordered["env"] = new_env
        for k, v in current_obj.items():
            ordered[k] = v
    new_obj = ordered

    serialized = json.dumps(new_obj, ensure_ascii=False, indent=2) + "\n"
    if nl == "\r\n":
        serialized = serialized.replace("\n", "\r\n")
    new_bytes = (b"\xef\xbb\xbf" if has_bom else b"") + serialized.encode("utf-8")

    def verify(readback_bytes: bytes) -> list[str]:
        errs: list[str] = []
        try:
            parsed = parse_config(readback_bytes)
        except Exception as exc:
            return [f"回读 JSON 解析失败: {exc}"]
        rb_env = parsed.get("env") if isinstance(parsed.get("env"), dict) else {}
        for k, exp in expected_env.items():
            actual = rb_env.get(k)
            if exp is None:
                if k in rb_env:
                    errs.append(f"回读校验失败: env.{k} 应已移除")
            elif actual != exp:
                if "TOKEN" in k or "KEY" in k:
                    errs.append(f"回读校验失败: env.{k} 与目标不一致")
                else:
                    errs.append(f"回读校验失败: env.{k} 期望 {exp}，实际 {actual}")
        for k, v in preserved_top.items():
            if parsed.get(k) != v:
                errs.append(f"回读校验失败: 顶层键 {k} 被意外修改")
        return errs

    old_summary = {
        "provider": old_provider.id if old_provider else "",
        "base_url": old_base,
        "model": str(cur_env.get("ANTHROPIC_MODEL") or ""),
        "subagent": str(cur_env.get("CLAUDE_CODE_SUBAGENT_MODEL") or ""),
        "compact_window": str(cur_env.get("CLAUDE_CODE_AUTO_COMPACT_WINDOW") or ""),
        "secret": secret_status,
    }
    new_summary = {
        "provider": provider.id,
        "base_url": provider.claude_base_url or "",
        "model": "" if preset.clear_env else preset.model,
        "subagent": "" if preset.clear_env else (preset.subagent_model or ""),
        "compact_window": "" if preset.clear_env else (str(preset.compact_window or "")),
        "secret": secret_status,
    }
    return WritePlan(
        tool=TOOL_NAME,
        preset_name=preset.name,
        config_path=config_path,
        original_bytes=original_bytes,
        new_bytes=new_bytes,
        old_summary=old_summary,
        new_summary=new_summary,
        secret_status=secret_status,
        extra_secrets=extra_secrets,
        verify_fn=verify,
    )
