"""Kimi Code CLI adapter (`~/.kimi-code/config.toml`)."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

from ..format import UNSET_TEXT, mask_secret
from ..providers import (
    PresetSpec,
    ProviderSpec,
    detect_provider_by_url,
    validate_endpoint,
    validate_preset,
)
from ..secrets import SecretStore, resolve_secret
from ..toml_edit import set_toml_keys
from .base import ToolStatus, WritePlan

TOOL_NAME = "kimi"


def parse_config(data_bytes: bytes) -> dict[str, Any]:
    text = data_bytes.decode("utf-8-sig")
    return tomllib.loads(text)


def read_status(config_path: Path, providers: dict[str, ProviderSpec]) -> ToolStatus:
    if not config_path.exists():
        return ToolStatus(
            tool=TOOL_NAME,
            config_path=str(config_path),
            exists=False,
            parseable=True,
            provider="未配置",
            primary_model="-",
            secondary_model="-",
            tier_info="-",
            secret_masked=UNSET_TEXT,
        )
    try:
        data = parse_config(config_path.read_bytes())
    except tomllib.TOMLDecodeError as exc:
        return ToolStatus(
            tool=TOOL_NAME,
            config_path=str(config_path),
            exists=True,
            parseable=False,
            error=f"TOML 解析失败: {exc}",
        )
    except Exception as exc:
        return ToolStatus(
            tool=TOOL_NAME,
            config_path=str(config_path),
            exists=True,
            parseable=False,
            error=str(exc),
        )

    default_alias = str(data.get("default_model") or "")
    models_tbl = data.get("models") if isinstance(data.get("models"), dict) else {}
    providers_tbl = data.get("providers") if isinstance(data.get("providers"), dict) else {}
    model_entry = models_tbl.get(default_alias) if isinstance(models_tbl.get(default_alias), dict) else {}
    provider_id = str(model_entry.get("provider") or "")
    raw_model = str(model_entry.get("model") or default_alias)
    max_ctx = model_entry.get("max_context_size")
    max_out = model_entry.get("max_output_size")

    provider_entry = providers_tbl.get(provider_id) if isinstance(providers_tbl.get(provider_id), dict) else {}
    base_url = str(provider_entry.get("base_url") or "")
    api_key = str(provider_entry.get("api_key") or "")

    thinking = data.get("thinking") if isinstance(data.get("thinking"), dict) else {}
    tier_parts: list[str] = []
    if max_ctx is not None and max_out is not None:
        tier_parts.append(f"ctx={max_ctx}/out={max_out}")
    elif max_ctx is not None:
        tier_parts.append(f"ctx={max_ctx}")
    if "enabled" in thinking:
        tier_parts.append(f"think={'on' if thinking['enabled'] else 'off'}")
    if thinking.get("effort"):
        tier_parts.append(f"effort={thinking['effort']}")

    ps = detect_provider_by_url(base_url, providers)
    guard_errors = validate_endpoint(base_url, tool=TOOL_NAME, provider=ps) if base_url else []

    primary_display = default_alias or "-"
    secondary_display = raw_model if raw_model and raw_model != default_alias else "-"

    return ToolStatus(
        tool=TOOL_NAME,
        config_path=str(config_path),
        exists=True,
        parseable=True,
        provider="官方默认（登录账号）" if not default_alias else (provider_id or (ps.display_name if ps else "未设置")),
        base_url=base_url,
        primary_model=primary_display,
        secondary_model=secondary_display,
        tier_info=" / ".join(tier_parts) if tier_parts else "-",
        secret_masked=mask_secret(api_key),
        secret_source="config" if api_key else "none",
        guardrail_errors=guard_errors,
    )


def extract_probe_target(config_path: Path, providers: dict[str, ProviderSpec], secret_store: SecretStore) -> dict[str, Any]:
    if not config_path.exists():
        return {"error": f"配置文件不存在: {config_path}"}
    data = parse_config(config_path.read_bytes())
    default_alias = str(data.get("default_model") or "").strip()
    models_tbl = data.get("models") if isinstance(data.get("models"), dict) else {}
    providers_tbl = data.get("providers") if isinstance(data.get("providers"), dict) else {}
    model_entry = models_tbl.get(default_alias) if isinstance(models_tbl.get(default_alias), dict) else {}
    provider_id = str(model_entry.get("provider") or "").strip()
    raw_model = str(model_entry.get("model") or default_alias).strip()
    provider_entry = providers_tbl.get(provider_id) if isinstance(providers_tbl.get(provider_id), dict) else {}
    base_url = str(provider_entry.get("base_url") or "").strip()
    api_key = str(provider_entry.get("api_key") or "").strip()
    ps = detect_provider_by_url(base_url, providers)
    # Kimi Code can only read `config.toml`'s api_key, never our DPAPI `secrets.dat`;
    # do not fall back to the DPAPI store when probing.
    return {
        "tool": TOOL_NAME,
        "provider": ps,
        "provider_label": provider_id or (ps.display_name if ps else "未设置"),
        "base_url": base_url,
        "model": raw_model,
        "api_key": api_key,
        "provider_configured": bool(provider_id and provider_entry),
    }


def extract_importable_secrets(config_path: Path, providers: dict[str, ProviderSpec]) -> list[tuple[str, str]]:
    if not config_path.exists():
        return []
    data = parse_config(config_path.read_bytes())
    providers_tbl = data.get("providers") if isinstance(data.get("providers"), dict) else {}
    found: list[tuple[str, str]] = []
    for pid, entry in providers_tbl.items():
        if not isinstance(entry, dict):
            continue
        api_key = str(entry.get("api_key") or "").strip()
        if not api_key:
            continue
        base_url = str(entry.get("base_url") or "")
        ps = detect_provider_by_url(base_url, providers)
        name = ps.secret_name if (ps and ps.secret_name) else f"kimi_{pid}"
        found.append((name, api_key))
    return found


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

    original_bytes: bytes | None = None
    has_bom = False
    if config_path.exists():
        original_bytes = config_path.read_bytes()
        has_bom = original_bytes.startswith(b"\xef\xbb\xbf")
        original_text = original_bytes.decode("utf-8-sig")
        current_data = parse_config(original_bytes)
    else:
        original_text = ""
        current_data = {}

    providers_tbl = current_data.get("providers") if isinstance(current_data.get("providers"), dict) else {}
    models_tbl = current_data.get("models") if isinstance(current_data.get("models"), dict) else {}

    extra_secrets: list[str] = []
    for pentry in providers_tbl.values():
        if isinstance(pentry, dict) and isinstance(pentry.get("api_key"), str) and pentry["api_key"]:
            extra_secrets.append(pentry["api_key"])

    if preset.clear_env:
        old_default = str(current_data.get("default_model") or "")
        updated_text = (
            set_toml_keys(original_text, (), {}, remove_keys=["default_model"])
            if "default_model" in current_data
            else original_text
        )
        new_bytes = (b"\xef\xbb\xbf" if has_bom else b"") + updated_text.encode("utf-8")
        preserved_all = {k: v for k, v in current_data.items() if k != "default_model"}
        secret_status = "cleared" if old_default else "unchanged"

        def verify_reset(readback_bytes: bytes) -> list[str]:
            errs: list[str] = []
            try:
                parsed = parse_config(readback_bytes)
            except Exception as exc:
                return [f"回读 TOML 解析失败: {exc}"]
            if "default_model" in parsed:
                errs.append("回读校验失败: default_model 应已移除")
            for k, v in preserved_all.items():
                if parsed.get(k) != v:
                    errs.append(f"回读校验失败: 无关表/键 {k} 被意外修改")
            return errs

        return WritePlan(
            tool=TOOL_NAME,
            preset_name=preset.name,
            config_path=config_path,
            original_bytes=original_bytes,
            new_bytes=new_bytes,
            old_summary={
                "default_model": old_default,
                "provider": str((models_tbl.get(old_default) or {}).get("provider") or ""),
                "secret": secret_status,
            },
            new_summary={
                "default_model": "",
                "provider": "official",
                "model": "",
                "secret": secret_status,
            },
            secret_status=secret_status,
            extra_secrets=extra_secrets,
            verify_fn=verify_reset,
        )

    assert provider is not None
    assert provider.kimi_base_url is not None

    alias = preset.alias or preset.model
    kimi_pid = provider.kimi_provider_id or provider.id

    existing_provider = providers_tbl.get(kimi_pid) if isinstance(providers_tbl.get(kimi_pid), dict) else {}
    old_api_key = str(existing_provider.get("api_key") or "")

    if existing_provider:
        ex_url = str(existing_provider.get("base_url") or "")
        url_errs = validate_endpoint(ex_url, tool=TOOL_NAME, provider=provider)
        if url_errs:
            raise ValueError("；".join(url_errs))

    if secret_override:
        resolved_key = secret_override
    else:
        resolved_key, _src = resolve_secret(secret_store, provider.secret_name, provider.env_key)
    if resolved_key:
        extra_secrets.append(resolved_key)

    updated_text = set_toml_keys(original_text, (), {"default_model": alias})

    secret_status = "unchanged"
    if not existing_provider:
        key_to_write = resolved_key or ""
        if not key_to_write:
            raise ValueError(
                f"缺少 {provider.display_name} 的密钥且 config.toml 中无 [providers.{kimi_pid}]："
                f"请先执行 `aicli secrets set {provider.secret_name or kimi_pid}` 或 `aicli secrets import --yes`"
            )
        updated_text = set_toml_keys(
            updated_text,
            ("providers", kimi_pid),
            {
                "type": provider.kimi_type,
                "base_url": provider.kimi_base_url,
                "api_key": key_to_write,
            },
        )
        secret_status = "set"
    elif not old_api_key:
        if not resolved_key:
            raise ValueError(
                f"缺少 {provider.display_name} 的密钥：[providers.{kimi_pid}] 的 api_key 为空，"
                f"请先执行 `aicli secrets set {provider.secret_name or kimi_pid}` "
                f"或 `aicli secrets import --yes`"
            )
        updated_text = set_toml_keys(updated_text, ("providers", kimi_pid), {"api_key": resolved_key})
        secret_status = "set"
    elif old_api_key and resolved_key and resolved_key != old_api_key:
        updated_text = set_toml_keys(updated_text, ("providers", kimi_pid), {"api_key": resolved_key})
        secret_status = "changed"

    model_updates: dict[str, Any] = {
        "provider": kimi_pid,
        "model": preset.model,
    }
    if preset.max_context_size is not None:
        model_updates["max_context_size"] = preset.max_context_size
    if preset.max_output_size is not None:
        model_updates["max_output_size"] = preset.max_output_size
    updated_text = set_toml_keys(updated_text, ("models", alias), model_updates)

    thinking_updates: dict[str, Any] = {}
    if preset.thinking_enabled is not None:
        thinking_updates["enabled"] = preset.thinking_enabled
    if preset.thinking_effort is not None:
        thinking_updates["effort"] = preset.thinking_effort
    if thinking_updates:
        updated_text = set_toml_keys(updated_text, ("thinking",), thinking_updates)

    new_bytes = (b"\xef\xbb\xbf" if has_bom else b"") + updated_text.encode("utf-8")

    # Expected post-write values for precise read-back verification
    if not existing_provider:
        expected_provider: dict[str, Any] = {
            "type": provider.kimi_type,
            "base_url": provider.kimi_base_url,
            "api_key": resolved_key,
        }
    else:
        expected_provider = dict(existing_provider)
        if secret_status in ("set", "changed"):
            expected_provider["api_key"] = resolved_key
    existing_model_entry = models_tbl.get(alias) if isinstance(models_tbl.get(alias), dict) else {}
    expected_model_entry = dict(existing_model_entry)
    expected_model_entry.update(model_updates)
    expected_thinking: dict[str, Any] | None = None
    if isinstance(current_data.get("thinking"), dict) or thinking_updates:
        expected_thinking = dict(current_data.get("thinking") or {})
        expected_thinking.update(thinking_updates)

    # Preserve snapshots of unrelated models & providers & top-level tables
    other_models = {k: v for k, v in models_tbl.items() if k != alias}
    other_providers = {k: v for k, v in providers_tbl.items() if k != kimi_pid}
    preserved_top = {
        k: v for k, v in current_data.items()
        if k not in ("default_model", "models", "providers", "thinking")
    }

    def verify(readback_bytes: bytes) -> list[str]:
        errs: list[str] = []
        try:
            parsed = parse_config(readback_bytes)
        except Exception as exc:
            return [f"回读 TOML 解析失败: {exc}"]
        if parsed.get("default_model") != alias:
            errs.append(f"回读校验失败: default_model 期望 {alias!r}，实际 {parsed.get('default_model')!r}")
        rb_models = parsed.get("models") if isinstance(parsed.get("models"), dict) else {}
        rb_model_entry = rb_models.get(alias) if isinstance(rb_models.get(alias), dict) else {}
        for k, exp in expected_model_entry.items():
            if rb_model_entry.get(k) != exp:
                errs.append(f"回读校验失败: models.{alias}.{k} 期望 {exp!r}，实际 {rb_model_entry.get(k)!r}")
        for k in rb_model_entry:
            if k not in expected_model_entry:
                errs.append(f"回读校验失败: models.{alias}.{k} 为意外新增字段")
        rb_providers = parsed.get("providers") if isinstance(parsed.get("providers"), dict) else {}
        if kimi_pid not in rb_providers:
            errs.append(f"回读校验失败: 缺少 [providers.{kimi_pid}]")
        else:
            rb_prov = rb_providers.get(kimi_pid) if isinstance(rb_providers.get(kimi_pid), dict) else {}
            for k, exp in expected_provider.items():
                actual = rb_prov.get(k)
                if actual != exp:
                    if "KEY" in k.upper() or "TOKEN" in k.upper():
                        errs.append(f"回读校验失败: providers.{kimi_pid}.{k} 与目标不一致")
                    else:
                        errs.append(
                            f"回读校验失败: providers.{kimi_pid}.{k} 期望 {exp!r}，实际 {actual!r}"
                        )
            for k in rb_prov:
                if k not in expected_provider:
                    errs.append(f"回读校验失败: providers.{kimi_pid}.{k} 为意外新增字段")
        if expected_thinking is not None:
            rb_thinking = parsed.get("thinking") if isinstance(parsed.get("thinking"), dict) else {}
            for k, exp in expected_thinking.items():
                if rb_thinking.get(k) != exp:
                    errs.append(f"回读校验失败: thinking.{k} 期望 {exp!r}，实际 {rb_thinking.get(k)!r}")
            for k in rb_thinking:
                if k not in expected_thinking:
                    errs.append(f"回读校验失败: thinking.{k} 为意外新增字段")
        for k, v in preserved_top.items():
            if parsed.get(k) != v:
                errs.append(f"回读校验失败: 无关表/键 {k} 被意外修改")
        for k, v in other_models.items():
            if rb_models.get(k) != v:
                errs.append(f"回读校验失败: 无关模型 {k} 被意外修改")
        for k, v in other_providers.items():
            if rb_providers.get(k) != v:
                errs.append(f"回读校验失败: 无关提供方 {k} 被意外修改")
        return errs

    old_summary = {
        "default_model": str(current_data.get("default_model") or ""),
        "provider": str((models_tbl.get(str(current_data.get("default_model") or "")) or {}).get("provider") or ""),
        "secret": secret_status,
    }
    new_summary = {
        "default_model": alias,
        "provider": kimi_pid,
        "model": preset.model,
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
