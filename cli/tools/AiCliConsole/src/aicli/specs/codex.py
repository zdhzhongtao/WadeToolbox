"""Codex CLI adapter (`~/.codex/config.toml`)."""

from __future__ import annotations

import os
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

TOOL_NAME = "codex"
RESET_ROOT_KEYS = (
    "model",
    "model_provider",
    "preferred_auth_method",
    "forced_login_method",
    "model_reasoning_effort",
    "model_supports_reasoning_summaries",
)


def parse_config(data_bytes: bytes) -> dict[str, Any]:
    text = data_bytes.decode("utf-8-sig")
    return tomllib.loads(text)


def _find_provider_block(data: dict[str, Any], provider_id: str) -> dict[str, Any]:
    mp = data.get("model_providers")
    if isinstance(mp, dict) and isinstance(mp.get(provider_id), dict):
        return mp[provider_id]
    return {}


def read_status(
    config_path: Path,
    providers: dict[str, ProviderSpec],
    secret_store: SecretStore | None = None,
) -> ToolStatus:
    if not config_path.exists():
        return ToolStatus(
            tool=TOOL_NAME,
            config_path=str(config_path),
            exists=False,
            parseable=True,
            provider="未配置（默认 OpenAI）",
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

    model = str(data.get("model") or "")
    provider_id = str(data.get("model_provider") or "")
    effort = str(data.get("model_reasoning_effort") or "")
    summaries = data.get("model_supports_reasoning_summaries")
    block = _find_provider_block(data, provider_id)
    base_url = str(block.get("base_url") or "")
    wire_api = str(block.get("wire_api") or "")
    bearer = str(block.get("experimental_bearer_token") or "")
    env_key = str(block.get("env_key") or "")

    ps = detect_provider_by_url(base_url, providers)
    if bearer:
        sec_masked = mask_secret(bearer)
        sec_source = "config"
    elif env_key:
        # Codex CLI can only read `experimental_bearer_token` or the env var named by
        # `env_key`; it cannot read our DPAPI `secrets.dat`. Never report DPAPI as usable here.
        env_val = os.environ.get(env_key, "")
        if env_val:
            sec_masked = f"{mask_secret(env_val)} (env:{env_key})"
            sec_source = f"env:{env_key}"
        else:
            sec_masked = f"{UNSET_TEXT} (env:{env_key})"
            sec_source = "none"
    else:
        sec_masked = UNSET_TEXT
        sec_source = "none"

    tier_parts: list[str] = []
    if effort:
        tier_parts.append(f"effort={effort}")
    if isinstance(summaries, bool):
        tier_parts.append(f"summaries={'on' if summaries else 'off'}")

    guard_errors = validate_endpoint(base_url, tool=TOOL_NAME, provider=ps) if base_url else []

    if not provider_id and not model:
        provider_display = "官方默认（登录账号）"
    else:
        provider_display = provider_id or (ps.display_name if ps else "默认")

    return ToolStatus(
        tool=TOOL_NAME,
        config_path=str(config_path),
        exists=True,
        parseable=True,
        provider=provider_display,
        base_url=base_url,
        primary_model=model or "-",
        secondary_model=wire_api or "-",
        tier_info=" / ".join(tier_parts) if tier_parts else "-",
        secret_masked=sec_masked,
        secret_source=sec_source,
        guardrail_errors=guard_errors,
    )


def extract_probe_target(config_path: Path, providers: dict[str, ProviderSpec], secret_store: SecretStore) -> dict[str, Any]:
    if not config_path.exists():
        return {"error": f"配置文件不存在: {config_path}"}
    data = parse_config(config_path.read_bytes())
    model = str(data.get("model") or "").strip()
    provider_id = str(data.get("model_provider") or "").strip()
    block = _find_provider_block(data, provider_id)
    base_url = str(block.get("base_url") or "").strip()
    bearer = str(block.get("experimental_bearer_token") or "").strip()
    env_key = str(block.get("env_key") or "").strip()
    ps = detect_provider_by_url(base_url, providers)
    api_key = bearer
    if not api_key and env_key:
        # Probe with what Codex itself would use at runtime (config token or env var).
        api_key = os.environ.get(env_key, "").strip()
    return {
        "tool": TOOL_NAME,
        "provider": ps,
        "provider_label": provider_id or (ps.display_name if ps else "默认"),
        "base_url": base_url,
        "model": model,
        "api_key": api_key,
        "provider_configured": bool(provider_id and block),
    }


def extract_importable_secrets(config_path: Path, providers: dict[str, ProviderSpec]) -> list[tuple[str, str]]:
    if not config_path.exists():
        return []
    data = parse_config(config_path.read_bytes())
    mp = data.get("model_providers")
    if not isinstance(mp, dict):
        return []
    found: list[tuple[str, str]] = []
    for pid, block in mp.items():
        if not isinstance(block, dict):
            continue
        token = str(block.get("experimental_bearer_token") or "").strip()
        if not token:
            continue
        base_url = str(block.get("base_url") or "")
        ps = detect_provider_by_url(base_url, providers)
        name = ps.secret_name if (ps and ps.secret_name) else f"codex_{pid}"
        found.append((name, token))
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

    # Collect existing bearer tokens for redaction defense-in-depth
    extra_secrets: list[str] = []
    mp = current_data.get("model_providers")
    if isinstance(mp, dict):
        for blk in mp.values():
            if isinstance(blk, dict) and isinstance(blk.get("experimental_bearer_token"), str) and blk["experimental_bearer_token"]:
                extra_secrets.append(blk["experimental_bearer_token"])

    if preset.clear_env:
        to_remove = [k for k in RESET_ROOT_KEYS if k in current_data]
        had_override = bool(current_data.get("model_provider") or current_data.get("model") or to_remove)
        updated_text = set_toml_keys(original_text, (), {}, remove_keys=to_remove) if to_remove else original_text
        new_bytes = (b"\xef\xbb\xbf" if has_bom else b"") + updated_text.encode("utf-8")
        preserved_tables = {k: v for k, v in current_data.items() if k not in RESET_ROOT_KEYS}
        secret_status = "cleared" if current_data.get("model_provider") else ("unchanged" if not had_override else "cleared")

        def verify_reset(readback_bytes: bytes) -> list[str]:
            errs: list[str] = []
            try:
                parsed = parse_config(readback_bytes)
            except Exception as exc:
                return [f"回读 TOML 解析失败: {exc}"]
            for rk in RESET_ROOT_KEYS:
                if rk in parsed:
                    errs.append(f"回读校验失败: {rk} 应已移除")
            for k, v in preserved_tables.items():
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
                "provider": str(current_data.get("model_provider") or ""),
                "model": str(current_data.get("model") or ""),
                "secret": secret_status,
            },
            new_summary={
                "provider": "official",
                "model": "",
                "secret": secret_status,
            },
            secret_status=secret_status,
            extra_secrets=extra_secrets,
            verify_fn=verify_reset,
        )

    assert provider is not None
    assert provider.codex_base_url is not None

    target_provider_id = provider.codex_provider_id or provider.id
    # Reuse existing matching provider block if user already defines it (e.g. volcengine-coding-plan vs volcengine)
    existing_block = _find_provider_block(current_data, target_provider_id)
    existing_bearer = str(existing_block.get("experimental_bearer_token") or "")
    existing_env_key = str(existing_block.get("env_key") or "")
    if existing_block:
        existing_url = str(existing_block.get("base_url") or "")
        url_errors = validate_endpoint(existing_url, tool=TOOL_NAME, provider=provider)
        if url_errors:
            raise ValueError("；".join(url_errors))

    if secret_override:
        resolved_key = secret_override
    else:
        resolved_key, _src = resolve_secret(secret_store, provider.secret_name, provider.env_key)

    if resolved_key:
        extra_secrets.append(resolved_key)

    block_updates: dict[str, Any] = {}
    block_remove_keys: list[str] = []
    secret_status = "unchanged"
    if not existing_block:
        if not resolved_key:
            raise ValueError(
                f"缺少 {provider.display_name} 的密钥：请先执行 "
                f"`aicli secrets set {provider.secret_name or provider.id}` "
                f"或 `aicli secrets import --yes`"
            )
        block_updates = {
            "name": target_provider_id,
            "base_url": provider.codex_base_url,
            "wire_api": provider.codex_wire_api,
            "experimental_bearer_token": resolved_key,
        }
        secret_status = "set"
    elif existing_bearer:
        if resolved_key and resolved_key != existing_bearer:
            block_updates["experimental_bearer_token"] = resolved_key
            secret_status = "changed"
        if secret_override and existing_env_key:
            block_remove_keys.append("env_key")
    elif not secret_override and existing_env_key and os.environ.get(existing_env_key):
        # Existing env_key already resolves at runtime; keep the reference untouched
        # unless an explicit key profile override was requested (`keys use` / `auto-switch`).
        secret_status = "env_ref"
    elif resolved_key:
        # DPAPI key is only readable by this tool; write it where the Codex CLI can read it.
        block_updates["experimental_bearer_token"] = resolved_key
        if existing_env_key:
            block_remove_keys.append("env_key")
        secret_status = "set"
    else:
        raise ValueError(
            f"缺少 {provider.display_name} 的密钥（[model_providers.{target_provider_id}] 仅引用环境变量 "
            f"{existing_env_key or '-'} 且当前未设置）：请设置该环境变量，或执行 `aicli secrets set "
            f"{provider.secret_name or provider.id}`"
        )

    root_updates: dict[str, Any] = {
        "model": preset.model,
        "model_provider": target_provider_id,
    }
    remove_keys: list[str] = []
    if preset.reasoning_effort is not None:
        root_updates["model_reasoning_effort"] = preset.reasoning_effort
    if preset.supports_reasoning_summaries is None:
        if "model_supports_reasoning_summaries" in current_data:
            remove_keys.append("model_supports_reasoning_summaries")
    elif preset.supports_reasoning_summaries is True:
        # Only set if user explicitly uses it or if absent leave/set true
        root_updates["model_supports_reasoning_summaries"] = True
    elif preset.supports_reasoning_summaries is False:
        root_updates["model_supports_reasoning_summaries"] = False

    updated_text = set_toml_keys(original_text, (), root_updates, remove_keys=remove_keys)

    if block_updates:
        updated_text = set_toml_keys(
            updated_text,
            ("model_providers", target_provider_id),
            block_updates,
            remove_keys=block_remove_keys,
        )

    new_bytes = (b"\xef\xbb\xbf" if has_bom else b"") + updated_text.encode("utf-8")

    if not existing_block:
        expected_block = dict(block_updates)
    else:
        expected_block = dict(existing_block)
        expected_block.update(block_updates)
        for rk in block_remove_keys:
            expected_block.pop(rk, None)

    # Snapshot unrelated top-level tables to verify preservation
    preserved_tables = {
        k: v for k, v in current_data.items()
        if k not in ("model", "model_provider", "model_reasoning_effort", "model_supports_reasoning_summaries", "model_providers")
    }
    other_providers = {
        k: v for k, v in mp.items() if k != target_provider_id
    } if isinstance(mp, dict) else {}

    def verify(readback_bytes: bytes) -> list[str]:
        errs: list[str] = []
        try:
            parsed = parse_config(readback_bytes)
        except Exception as exc:
            return [f"回读 TOML 解析失败: {exc}"]
        for k, exp in root_updates.items():
            if parsed.get(k) != exp:
                errs.append(f"回读校验失败: {k} 期望 {exp!r}，实际 {parsed.get(k)!r}")
        for rk in remove_keys:
            if rk in parsed:
                errs.append(f"回读校验失败: {rk} 应已移除")
        rb_block = _find_provider_block(parsed, target_provider_id)
        if not rb_block:
            errs.append(f"回读校验失败: 缺少 [model_providers.{target_provider_id}]")
        else:
            for k, exp in expected_block.items():
                actual = rb_block.get(k)
                if actual != exp:
                    if "TOKEN" in k.upper() or "KEY" in k.upper():
                        errs.append(f"回读校验失败: [model_providers.{target_provider_id}].{k} 与目标不一致")
                    else:
                        errs.append(
                            f"回读校验失败: [model_providers.{target_provider_id}].{k} 期望 {exp!r}，实际 {actual!r}"
                        )
            for k in rb_block:
                if k not in expected_block and k not in block_remove_keys:
                    errs.append(f"回读校验失败: [model_providers.{target_provider_id}].{k} 为意外新增字段")
            for rk in block_remove_keys:
                if rk in rb_block:
                    errs.append(f"回读校验失败: [model_providers.{target_provider_id}].{rk} 应已移除")
        rb_mp = parsed.get("model_providers") if isinstance(parsed.get("model_providers"), dict) else {}
        for pid, exp in other_providers.items():
            if rb_mp.get(pid) != exp:
                errs.append(f"回读校验失败: 无关提供方 [model_providers.{pid}] 被意外修改")
        for k, v in preserved_tables.items():
            if parsed.get(k) != v:
                errs.append(f"回读校验失败: 无关表/键 {k} 被意外修改")
        return errs

    old_summary = {
        "provider": str(current_data.get("model_provider") or ""),
        "model": str(current_data.get("model") or ""),
        "effort": str(current_data.get("model_reasoning_effort") or ""),
        "secret": "unchanged",
    }
    new_summary = {
        "provider": target_provider_id,
        "model": preset.model,
        "effort": str(preset.reasoning_effort or current_data.get("model_reasoning_effort") or ""),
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
