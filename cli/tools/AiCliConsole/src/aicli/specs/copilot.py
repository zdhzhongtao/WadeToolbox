"""GitHub Copilot CLI BYOK adapter (`~/.copilot/providers.json`)."""

from __future__ import annotations

import copy
import json
import os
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
from .base import ToolStatus, WritePlan

TOOL_NAME = "copilot"


def parse_config(data_bytes: bytes) -> dict[str, Any]:
    text = data_bytes.decode("utf-8-sig")
    if not text.strip():
        return {}
    obj = json.loads(text)
    if not isinstance(obj, dict):
        raise ValueError("providers.json 根节点必须为 JSON 对象")
    return obj


def _active_entries(data: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], str]:
    raw_providers = data.get("providers")
    prov_list = [p for p in raw_providers if isinstance(p, dict)] if isinstance(raw_providers, list) else []
    raw_models = data.get("models")
    model_list = [m for m in raw_models if isinstance(m, dict)] if isinstance(raw_models, list) else []

    active_model = model_list[0] if model_list else {}
    prov_name = str(active_model.get("provider") or "").strip()
    active_provider: dict[str, Any] = {}
    if prov_name:
        for p in prov_list:
            if str(p.get("name") or "").strip() == prov_name:
                active_provider = p
                break
    elif prov_list:
        active_provider = prov_list[0]
        prov_name = str(active_provider.get("name") or "").strip()
    return active_provider, active_model, prov_name


def _env_fallback() -> tuple[str, str, str, str]:
    base_url = os.environ.get("COPILOT_PROVIDER_BASE_URL", "").strip()
    api_key = os.environ.get("COPILOT_PROVIDER_API_KEY", "").strip()
    model = os.environ.get("COPILOT_MODEL", "").strip()
    ptype = os.environ.get("COPILOT_PROVIDER_TYPE", "").strip()
    return base_url, api_key, model, ptype


def read_status(
    config_path: Path,
    providers: dict[str, ProviderSpec],
    secret_store: SecretStore | None = None,
) -> ToolStatus:
    del secret_store
    if not config_path.exists():
        env_base, env_key, env_model, env_type = _env_fallback()
        if env_base or env_key or env_model:
            ps = detect_provider_by_url(env_base, providers) if env_base else None
            guard_errors = validate_endpoint(env_base, tool=TOOL_NAME, provider=ps) if env_base else []
            return ToolStatus(
                tool=TOOL_NAME,
                config_path=str(config_path),
                exists=False,
                parseable=True,
                provider=ps.display_name if ps else (env_type or "环境变量 BYOK"),
                base_url=env_base,
                primary_model=env_model or "-",
                secondary_model=env_type or "-",
                tier_info="-",
                secret_masked=f"{mask_secret(env_key)} (env:COPILOT_PROVIDER_API_KEY)" if env_key else UNSET_TEXT,
                secret_source="env:COPILOT_PROVIDER_API_KEY" if env_key else "none",
                guardrail_errors=guard_errors,
            )
        return ToolStatus(
            tool=TOOL_NAME,
            config_path=str(config_path),
            exists=False,
            parseable=True,
            provider="未配置（默认 GitHub 账号）",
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

    prov_list = data.get("providers") if isinstance(data.get("providers"), list) else []
    model_list = data.get("models") if isinstance(data.get("models"), list) else []
    if not prov_list and not model_list:
        return ToolStatus(
            tool=TOOL_NAME,
            config_path=str(config_path),
            exists=True,
            parseable=True,
            provider="官方默认（GitHub 账号）",
            primary_model="-",
            secondary_model="-",
            tier_info="-",
            secret_masked=UNSET_TEXT,
        )

    active_provider, active_model, prov_name = _active_entries(data)
    base_url = str(active_provider.get("baseUrl") or active_provider.get("base_url") or "").strip()
    api_key = str(active_provider.get("apiKey") or active_provider.get("api_key") or "").strip()
    wire_api = str(active_provider.get("wireApi") or active_provider.get("type") or "").strip()
    model_id = str(active_model.get("modelId") or active_model.get("id") or "").strip()

    ps = detect_provider_by_url(base_url, providers) or providers.get(prov_name)
    provider_label = ps.display_name if ps else (prov_name or "自定义")
    guard_errors = validate_endpoint(base_url, tool=TOOL_NAME, provider=ps) if base_url else []

    return ToolStatus(
        tool=TOOL_NAME,
        config_path=str(config_path),
        exists=True,
        parseable=True,
        provider=provider_label,
        base_url=base_url,
        primary_model=model_id or "-",
        secondary_model=wire_api or "-",
        tier_info="-",
        secret_masked=mask_secret(api_key),
        secret_source="config" if api_key else "none",
        guardrail_errors=guard_errors,
    )


def extract_probe_target(config_path: Path, providers: dict[str, ProviderSpec], secret_store: SecretStore) -> dict[str, Any]:
    del secret_store
    if not config_path.exists():
        env_base, env_key, env_model, env_type = _env_fallback()
        if env_base or env_key or env_model:
            ps = detect_provider_by_url(env_base, providers) if env_base else None
            return {
                "tool": TOOL_NAME,
                "provider": ps,
                "provider_label": ps.display_name if ps else (env_type or "环境变量 BYOK"),
                "base_url": env_base,
                "model": env_model,
                "api_key": env_key,
                "models_url": ps.models_url if ps else None,
                "provider_configured": bool(env_base),
            }
        return {"error": f"配置文件不存在: {config_path}"}

    data = parse_config(config_path.read_bytes())
    active_provider, active_model, prov_name = _active_entries(data)
    base_url = str(active_provider.get("baseUrl") or active_provider.get("base_url") or "").strip()
    api_key = str(active_provider.get("apiKey") or active_provider.get("api_key") or "").strip()
    model_id = str(active_model.get("modelId") or active_model.get("id") or "").strip()
    ps = detect_provider_by_url(base_url, providers) or providers.get(prov_name)
    return {
        "tool": TOOL_NAME,
        "provider": ps,
        "provider_label": ps.display_name if ps else (prov_name or "自定义"),
        "base_url": base_url,
        "model": model_id,
        "api_key": api_key,
        "models_url": ps.models_url if ps else None,
        "provider_configured": bool(active_provider),
    }


def extract_importable_secrets(config_path: Path, providers: dict[str, ProviderSpec]) -> list[tuple[str, str]]:
    if not config_path.exists():
        return []
    data = parse_config(config_path.read_bytes())
    prov_list = data.get("providers") if isinstance(data.get("providers"), list) else []
    found: list[tuple[str, str]] = []
    for entry in prov_list:
        if not isinstance(entry, dict):
            continue
        token = str(entry.get("apiKey") or entry.get("api_key") or "").strip()
        if not token:
            continue
        pid = str(entry.get("name") or "").strip()
        base_url = str(entry.get("baseUrl") or entry.get("base_url") or "")
        ps = detect_provider_by_url(base_url, providers) or providers.get(pid)
        name = ps.secret_name if (ps and ps.secret_name) else f"copilot_{pid or 'custom'}"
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
    nl = "\n"
    if config_path.exists():
        original_bytes = config_path.read_bytes()
        has_bom = original_bytes.startswith(b"\xef\xbb\xbf")
        if b"\r\n" in original_bytes:
            nl = "\r\n"
        current_obj = parse_config(original_bytes)
    else:
        current_obj = {}

    raw_provs = current_obj.get("providers")
    prov_list: list[dict[str, Any]] = [
        copy.deepcopy(p) for p in raw_provs if isinstance(p, dict)
    ] if isinstance(raw_provs, list) else []
    raw_models = current_obj.get("models")
    model_list: list[dict[str, Any]] = [
        copy.deepcopy(m) for m in raw_models if isinstance(m, dict)
    ] if isinstance(raw_models, list) else []

    extra_secrets: list[str] = []
    for pentry in prov_list:
        k = str(pentry.get("apiKey") or pentry.get("api_key") or "").strip()
        if k:
            extra_secrets.append(k)

    active_prov, active_model, old_pid = _active_entries(current_obj)
    old_model = str(active_model.get("modelId") or active_model.get("id") or "").strip()
    preserved_top = {k: copy.deepcopy(v) for k, v in current_obj.items() if k not in ("providers", "models")}

    if preset.clear_env:
        new_obj = copy.deepcopy(preserved_top)
        new_obj["providers"] = []
        new_obj["models"] = []
        serialized = json.dumps(new_obj, ensure_ascii=False, indent=2) + "\n"
        if nl == "\r\n":
            serialized = serialized.replace("\n", "\r\n")
        new_bytes = (b"\xef\xbb\xbf" if has_bom else b"") + serialized.encode("utf-8")
        secret_status = "cleared" if (prov_list or model_list) else "unchanged"

        def verify_reset(readback_bytes: bytes) -> list[str]:
            errs: list[str] = []
            try:
                parsed = parse_config(readback_bytes)
            except Exception as exc:
                return [f"回读 JSON 解析失败: {exc}"]
            if parsed.get("providers") != []:
                errs.append("回读校验失败: providers 应已清空")
            if parsed.get("models") != []:
                errs.append("回读校验失败: models 应已清空")
            for k, v in preserved_top.items():
                if parsed.get(k) != v:
                    errs.append(f"回读校验失败: 顶层键 {k} 被意外修改")
            return errs

        return WritePlan(
            tool=TOOL_NAME,
            preset_name=preset.name,
            config_path=config_path,
            original_bytes=original_bytes,
            new_bytes=new_bytes,
            old_summary={
                "provider": old_pid,
                "model": old_model,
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
    assert provider.copilot_base_url is not None

    cp_pid = provider.copilot_provider_id or provider.id
    existing_idx: int | None = None
    existing_entry: dict[str, Any] = {}
    for idx, pentry in enumerate(prov_list):
        if str(pentry.get("name") or "").strip() == cp_pid:
            existing_idx = idx
            existing_entry = pentry
            break

    old_key = str(existing_entry.get("apiKey") or existing_entry.get("api_key") or "").strip()

    if secret_override:
        resolved_key = secret_override
    else:
        resolved_key, _src = resolve_secret(secret_store, provider.secret_name, provider.env_key)

    if resolved_key:
        key_to_write = resolved_key
        extra_secrets.append(resolved_key)
    elif old_key:
        key_to_write = old_key
    else:
        raise ValueError(
            f"缺少 {provider.display_name} 的密钥：请先在 Key 管理中添加，或执行 "
            f"`aicli secrets set {provider.secret_name or provider.id}`"
        )

    if not old_key:
        secret_status = "set"
    elif key_to_write != old_key:
        secret_status = "changed"
    else:
        secret_status = "unchanged"

    new_prov_entry = dict(existing_entry)
    new_prov_entry["name"] = cp_pid
    new_prov_entry["type"] = provider.copilot_type or "openai"
    new_prov_entry["wireApi"] = provider.copilot_wire_api or "completions"
    new_prov_entry["baseUrl"] = provider.copilot_base_url
    new_prov_entry["apiKey"] = key_to_write
    new_prov_entry.pop("base_url", None)
    new_prov_entry.pop("api_key", None)

    other_providers = [copy.deepcopy(p) for p in prov_list if str(p.get("name") or "").strip() != cp_pid]
    if existing_idx is not None:
        prov_list[existing_idx] = new_prov_entry
    else:
        prov_list.append(new_prov_entry)

    # Preserve existing metadata on matching model entry when possible; place active model at index 0
    matched_model_meta: dict[str, Any] = {}
    remaining_models: list[dict[str, Any]] = []
    for mentry in model_list:
        m_prov = str(mentry.get("provider") or "").strip()
        m_mid = str(mentry.get("modelId") or "").strip()
        m_id = str(mentry.get("id") or "").strip()
        if m_prov == cp_pid and (m_mid == preset.model or m_id == preset.model):
            if not matched_model_meta:
                matched_model_meta = mentry
            continue
        remaining_models.append(mentry)

    active_model_entry = dict(matched_model_meta)
    active_model_entry["id"] = preset.model
    active_model_entry["provider"] = cp_pid
    active_model_entry["modelId"] = preset.model
    active_model_entry["wireModel"] = preset.model
    new_models = [active_model_entry, *remaining_models]

    new_obj = copy.deepcopy(current_obj)
    new_obj["providers"] = prov_list
    new_obj["models"] = new_models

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
        rb_models = parsed.get("models") if isinstance(parsed.get("models"), list) else []
        if not rb_models or not isinstance(rb_models[0], dict):
            errs.append("回读校验失败: models[0] 缺失")
        else:
            top = rb_models[0]
            if top.get("provider") != cp_pid or top.get("modelId") != preset.model or top.get("id") != preset.model:
                errs.append(f"回读校验失败: models[0] 期望 {cp_pid}/{preset.model}")
        rb_provs = parsed.get("providers") if isinstance(parsed.get("providers"), list) else []
        rb_target = next((p for p in rb_provs if isinstance(p, dict) and p.get("name") == cp_pid), None)
        if rb_target is None:
            errs.append(f"回读校验失败: providers 缺少 {cp_pid}")
        else:
            if rb_target.get("baseUrl") != provider.copilot_base_url:
                errs.append(f"回读校验失败: providers[{cp_pid}].baseUrl 与目标不一致")
            if rb_target.get("apiKey") != key_to_write:
                errs.append(f"回读校验失败: providers[{cp_pid}].apiKey 与目标不一致")
        for exp in other_providers:
            exp_name = str(exp.get("name") or "")
            got = next((p for p in rb_provs if isinstance(p, dict) and str(p.get("name") or "") == exp_name), None)
            if got != exp:
                errs.append(f"回读校验失败: 无关提供方 {exp_name} 被意外修改")
        for k, v in preserved_top.items():
            if parsed.get(k) != v:
                errs.append(f"回读校验失败: 顶层键 {k} 被意外修改")
        return errs

    return WritePlan(
        tool=TOOL_NAME,
        preset_name=preset.name,
        config_path=config_path,
        original_bytes=original_bytes,
        new_bytes=new_bytes,
        old_summary={
            "provider": old_pid,
            "model": old_model,
            "secret": secret_status,
        },
        new_summary={
            "provider": cp_pid,
            "model": preset.model,
            "base_url": provider.copilot_base_url,
            "secret": secret_status,
        },
        secret_status=secret_status,
        extra_secrets=extra_secrets,
        verify_fn=verify,
    )
