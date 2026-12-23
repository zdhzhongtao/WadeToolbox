"""OpenCode CLI adapter (`~/.config/opencode/opencode.json`)."""

from __future__ import annotations

import json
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

TOOL_NAME = "opencode"


def parse_config(data_bytes: bytes) -> dict[str, Any]:
    text = data_bytes.decode("utf-8-sig")
    if not text.strip():
        return {}
    obj = json.loads(text)
    if not isinstance(obj, dict):
        raise ValueError("opencode.json 根节点必须为 JSON 对象")
    return obj


def _split_model(raw_model: str) -> tuple[str, str]:
    if "/" in raw_model:
        pid, model = raw_model.split("/", 1)
        return pid.strip(), model.strip()
    return "", raw_model.strip()


def read_status(
    config_path: Path,
    providers: dict[str, ProviderSpec],
    secret_store: SecretStore | None = None,
) -> ToolStatus:
    del secret_store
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

    raw_model = str(data.get("model") or "").strip()
    provider_id, model_id = _split_model(raw_model)
    prov_tbl = data.get("provider") if isinstance(data.get("provider"), dict) else {}
    pentry = prov_tbl.get(provider_id) if isinstance(prov_tbl.get(provider_id), dict) else {}
    opts = pentry.get("options") if isinstance(pentry.get("options"), dict) else {}
    base_url = str(opts.get("baseURL") or opts.get("base_url") or "").strip()
    api_key = str(opts.get("apiKey") or opts.get("api_key") or "").strip()

    ps = detect_provider_by_url(base_url, providers) or providers.get(provider_id)
    provider_label = "官方默认" if not raw_model else (ps.display_name if ps else (provider_id or "未设置"))
    guard_errors = validate_endpoint(base_url, tool=TOOL_NAME, provider=ps) if base_url else []

    return ToolStatus(
        tool=TOOL_NAME,
        config_path=str(config_path),
        exists=True,
        parseable=True,
        provider=provider_label,
        base_url=base_url,
        primary_model=model_id or "-",
        secondary_model=provider_id or "-",
        tier_info="-",
        secret_masked=mask_secret(api_key),
        secret_source="config" if api_key else "none",
        guardrail_errors=guard_errors,
    )


def extract_probe_target(config_path: Path, providers: dict[str, ProviderSpec], secret_store: SecretStore) -> dict[str, Any]:
    del secret_store
    if not config_path.exists():
        return {"error": f"配置文件不存在: {config_path}"}
    data = parse_config(config_path.read_bytes())
    raw_model = str(data.get("model") or "").strip()
    provider_id, model_id = _split_model(raw_model)
    prov_tbl = data.get("provider") if isinstance(data.get("provider"), dict) else {}
    pentry = prov_tbl.get(provider_id) if isinstance(prov_tbl.get(provider_id), dict) else {}
    opts = pentry.get("options") if isinstance(pentry.get("options"), dict) else {}
    base_url = str(opts.get("baseURL") or opts.get("base_url") or "").strip()
    api_key = str(opts.get("apiKey") or opts.get("api_key") or "").strip()
    ps = detect_provider_by_url(base_url, providers) or providers.get(provider_id)
    return {
        "tool": TOOL_NAME,
        "provider": ps,
        "provider_label": ps.display_name if ps else (provider_id or "自定义"),
        "base_url": base_url,
        "model": model_id,
        "api_key": api_key,
        "models_url": ps.models_url if ps else None,
        "provider_configured": bool(provider_id and pentry),
    }


def extract_importable_secrets(config_path: Path, providers: dict[str, ProviderSpec]) -> list[tuple[str, str]]:
    if not config_path.exists():
        return []
    data = parse_config(config_path.read_bytes())
    prov_tbl = data.get("provider") if isinstance(data.get("provider"), dict) else {}
    found: list[tuple[str, str]] = []
    for pid, pentry in prov_tbl.items():
        if not isinstance(pentry, dict):
            continue
        opts = pentry.get("options") if isinstance(pentry.get("options"), dict) else {}
        token = str(opts.get("apiKey") or opts.get("api_key") or "").strip()
        if not token:
            continue
        base_url = str(opts.get("baseURL") or opts.get("base_url") or "")
        ps = detect_provider_by_url(base_url, providers) or providers.get(str(pid))
        name = ps.secret_name if (ps and ps.secret_name) else f"opencode_{pid}"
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

    prov_tbl = dict(current_obj.get("provider")) if isinstance(current_obj.get("provider"), dict) else {}
    extra_secrets: list[str] = []
    for pentry in prov_tbl.values():
        if isinstance(pentry, dict) and isinstance(pentry.get("options"), dict):
            k = str(pentry["options"].get("apiKey") or pentry["options"].get("api_key") or "").strip()
            if k:
                extra_secrets.append(k)

    old_raw_model = str(current_obj.get("model") or "").strip()
    old_pid, old_model = _split_model(old_raw_model)

    if preset.clear_env:
        new_obj = {k: v for k, v in current_obj.items() if k != "model"}
        serialized = json.dumps(new_obj, ensure_ascii=False, indent=2) + "\n"
        if nl == "\r\n":
            serialized = serialized.replace("\n", "\r\n")
        new_bytes = (b"\xef\xbb\xbf" if has_bom else b"") + serialized.encode("utf-8")
        preserved_all = {k: v for k, v in current_obj.items() if k != "model"}
        secret_status = "cleared" if old_raw_model else "unchanged"

        def verify_reset(readback_bytes: bytes) -> list[str]:
            errs: list[str] = []
            try:
                parsed = parse_config(readback_bytes)
            except Exception as exc:
                return [f"回读 JSON 解析失败: {exc}"]
            if "model" in parsed:
                errs.append("回读校验失败: model 应已移除")
            for k, v in preserved_all.items():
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
    assert provider.opencode_base_url is not None

    oc_pid = provider.opencode_provider_id or provider.id
    existing_entry = dict(prov_tbl.get(oc_pid)) if isinstance(prov_tbl.get(oc_pid), dict) else {}
    existing_opts = dict(existing_entry.get("options")) if isinstance(existing_entry.get("options"), dict) else {}
    existing_models = dict(existing_entry.get("models")) if isinstance(existing_entry.get("models"), dict) else {}

    old_key = str(existing_opts.get("apiKey") or existing_opts.get("api_key") or "").strip()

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

    new_opts = dict(existing_opts)
    new_opts["baseURL"] = provider.opencode_base_url
    new_opts["apiKey"] = key_to_write
    new_models = dict(existing_models)
    if preset.model not in new_models or not isinstance(new_models[preset.model], dict):
        new_models[preset.model] = {"name": preset.model}

    new_entry = dict(existing_entry)
    new_entry.setdefault("name", provider.display_name)
    new_entry["options"] = new_opts
    new_entry["models"] = new_models
    prov_tbl[oc_pid] = new_entry

    target_model_ref = f"{oc_pid}/{preset.model}"
    new_obj = dict(current_obj)
    new_obj.setdefault("$schema", "https://opencode.ai/config.json")
    new_obj["model"] = target_model_ref
    new_obj["provider"] = prov_tbl

    serialized = json.dumps(new_obj, ensure_ascii=False, indent=2) + "\n"
    if nl == "\r\n":
        serialized = serialized.replace("\n", "\r\n")
    new_bytes = (b"\xef\xbb\xbf" if has_bom else b"") + serialized.encode("utf-8")

    preserved_top = {
        k: v for k, v in current_obj.items()
        if k not in ("$schema", "model", "provider")
    }
    other_providers = {
        k: v for k, v in (current_obj.get("provider") or {}).items()
        if isinstance(current_obj.get("provider"), dict) and k != oc_pid
    }

    def verify(readback_bytes: bytes) -> list[str]:
        errs: list[str] = []
        try:
            parsed = parse_config(readback_bytes)
        except Exception as exc:
            return [f"回读 JSON 解析失败: {exc}"]
        if parsed.get("model") != target_model_ref:
            errs.append(f"回读校验失败: model 期望 {target_model_ref!r}，实际 {parsed.get('model')!r}")
        rb_provs = parsed.get("provider") if isinstance(parsed.get("provider"), dict) else {}
        rb_entry = rb_provs.get(oc_pid) if isinstance(rb_provs.get(oc_pid), dict) else {}
        rb_opts = rb_entry.get("options") if isinstance(rb_entry.get("options"), dict) else {}
        if rb_opts.get("baseURL") != provider.opencode_base_url:
            errs.append(f"回读校验失败: provider.{oc_pid}.options.baseURL 与目标不一致")
        if rb_opts.get("apiKey") != key_to_write:
            errs.append(f"回读校验失败: provider.{oc_pid}.options.apiKey 与目标不一致")
        rb_models = rb_entry.get("models") if isinstance(rb_entry.get("models"), dict) else {}
        if preset.model not in rb_models:
            errs.append(f"回读校验失败: provider.{oc_pid}.models 缺少 {preset.model}")
        for pid, exp in other_providers.items():
            if rb_provs.get(pid) != exp:
                errs.append(f"回读校验失败: 无关提供方 provider.{pid} 被意外修改")
        for k, v in preserved_top.items():
            if parsed.get(k) != v:
                errs.append(f"回读校验失败: 顶层键 {k} 被意外修改")
        return errs

    old_summary = {
        "provider": old_pid,
        "model": old_model,
        "secret": secret_status,
    }
    new_summary = {
        "provider": oc_pid,
        "model": preset.model,
        "base_url": provider.opencode_base_url,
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
