"""DeepSeek Harness (`dsh`) adapter (`cordis.patch.yml` + companion `.credentials.yaml`)."""

from __future__ import annotations

import copy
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
from ..yaml_edit import dump_yaml, extract_header_comments, parse_yaml
from .base import CompanionWrite, ToolStatus, WritePlan

TOOL_NAME = "dsh"
_ACCOUNT_PROVIDER = "deepseek-account"
_DEFAULT_MODEL_ID = "agent-default-model"
_DEFAULT_MODEL_NAME = "@deepseek-ai/dsh-agent-default-model"
_LLM_PI_AI_ID = "llm-pi-ai"
_LLM_PI_AI_NAME = "@deepseek-ai/dsh-llm-pi-ai"


def _credentials_path(config_path: Path) -> Path:
    if config_path.parent.parent.name.lower() == "profiles":
        return config_path.parent.parent.parent / ".credentials.yaml"
    return config_path.parent / ".credentials.yaml"


def parse_patch(data_bytes: bytes) -> list[dict[str, Any]]:
    text = data_bytes.decode("utf-8-sig")
    if not text.strip():
        return []
    obj = parse_yaml(text)
    if obj is None:
        return []
    if not isinstance(obj, list):
        raise ValueError("cordis.patch.yml 根节点必须为 YAML 数组")
    for idx, item in enumerate(obj):
        if not isinstance(item, dict):
            raise ValueError(f"cordis.patch.yml 第 {idx + 1} 项必须为 YAML 对象")
    return obj


def parse_credentials(data_bytes: bytes) -> dict[str, Any]:
    text = data_bytes.decode("utf-8-sig")
    if not text.strip():
        return {"version": 1}
    obj = parse_yaml(text)
    if obj is None:
        return {"version": 1}
    if not isinstance(obj, dict):
        raise ValueError(".credentials.yaml 根节点必须为 YAML 对象")
    return obj


def _load_credentials_safe(creds_path: Path) -> dict[str, Any]:
    if not creds_path.exists():
        return {"version": 1}
    try:
        return parse_credentials(creds_path.read_bytes())
    except Exception:
        return {"version": 1}


def _find_entry(entries: list[dict[str, Any]], entry_id: str) -> tuple[int | None, dict[str, Any]]:
    for idx, entry in enumerate(entries):
        if str(entry.get("id") or "").strip() == entry_id:
            return idx, entry
    return None, {}


def _get_refs(creds: dict[str, Any]) -> dict[str, str]:
    raw_refs = creds.get("refs")
    if not isinstance(raw_refs, dict):
        return {}
    return {str(k): str(v) for k, v in raw_refs.items() if v is not None}


def _get_account_token(creds: dict[str, Any]) -> str:
    records = creds.get("records")
    if not isinstance(records, dict):
        return ""
    rec = records.get("deepseek-account-platform/default")
    if not isinstance(rec, dict):
        return ""
    payload = rec.get("payload")
    if not isinstance(payload, dict):
        return ""
    return str(payload.get("token") or "").strip()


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
        entries = parse_patch(config_path.read_bytes())
    except Exception as exc:
        return ToolStatus(
            tool=TOOL_NAME,
            config_path=str(config_path),
            exists=True,
            parseable=False,
            error=f"YAML 解析失败: {exc}",
        )

    _dm_idx, dm_entry = _find_entry(entries, _DEFAULT_MODEL_ID)
    dm_cfg = dm_entry.get("config") if isinstance(dm_entry.get("config"), dict) else {}
    provider_id = str(dm_cfg.get("provider") or "").strip()
    model = str(dm_cfg.get("model") or "").strip()
    effort = str(dm_cfg.get("reasoningEffort") or "").strip()
    tier_info = f"effort={effort}" if effort else "-"

    creds = _load_credentials_safe(_credentials_path(config_path))

    if not provider_id or provider_id == _ACCOUNT_PROVIDER:
        acct_tok = _get_account_token(creds)
        return ToolStatus(
            tool=TOOL_NAME,
            config_path=str(config_path),
            exists=True,
            parseable=True,
            provider="DeepSeek 官方账号（登录）",
            base_url="",
            primary_model=model or "-",
            secondary_model=_ACCOUNT_PROVIDER,
            tier_info=tier_info,
            secret_masked=mask_secret(acct_tok) if acct_tok else UNSET_TEXT,
            secret_source="dsh-account" if acct_tok else "none",
        )

    _llm_idx, llm_entry = _find_entry(entries, _LLM_PI_AI_ID)
    llm_cfg = llm_entry.get("config") if isinstance(llm_entry.get("config"), dict) else {}
    llm_provs = llm_cfg.get("providers") if isinstance(llm_cfg.get("providers"), dict) else {}
    pentry = llm_provs.get(provider_id) if isinstance(llm_provs.get(provider_id), dict) else {}

    base_url = str(pentry.get("baseURL") or pentry.get("baseUrl") or "").strip()
    api_key_env = str(pentry.get("apiKeyEnv") or "").strip()
    display_name = str(pentry.get("displayName") or "").strip()

    refs = _get_refs(creds)
    ref_val = refs.get(api_key_env, "").strip() if api_key_env else ""
    env_val = os.environ.get(api_key_env, "").strip() if api_key_env else ""
    if ref_val:
        sec_masked = mask_secret(ref_val)
        sec_source = "config"
    elif env_val:
        sec_masked = f"{mask_secret(env_val)} (env:{api_key_env})"
        sec_source = f"env:{api_key_env}"
    else:
        sec_masked = f"{UNSET_TEXT} (env:{api_key_env})" if api_key_env else UNSET_TEXT
        sec_source = "none"

    ps = detect_provider_by_url(base_url, providers) or providers.get(provider_id)
    provider_label = ps.display_name if ps else (display_name or provider_id)
    guard_errors = validate_endpoint(base_url, tool=TOOL_NAME, provider=ps) if base_url else []

    return ToolStatus(
        tool=TOOL_NAME,
        config_path=str(config_path),
        exists=True,
        parseable=True,
        provider=provider_label,
        base_url=base_url,
        primary_model=model or "-",
        secondary_model=str(pentry.get("api") or provider_id),
        tier_info=tier_info,
        secret_masked=sec_masked,
        secret_source=sec_source,
        guardrail_errors=guard_errors,
    )


def extract_probe_target(config_path: Path, providers: dict[str, ProviderSpec], secret_store: SecretStore) -> dict[str, Any]:
    del secret_store
    if not config_path.exists():
        return {"error": f"配置文件不存在: {config_path}"}
    entries = parse_patch(config_path.read_bytes())
    _dm_idx, dm_entry = _find_entry(entries, _DEFAULT_MODEL_ID)
    dm_cfg = dm_entry.get("config") if isinstance(dm_entry.get("config"), dict) else {}
    provider_id = str(dm_cfg.get("provider") or "").strip()
    model = str(dm_cfg.get("model") or "").strip()

    if not provider_id or provider_id == _ACCOUNT_PROVIDER:
        return {
            "tool": TOOL_NAME,
            "provider": None,
            "provider_label": "DeepSeek 官方账号（登录）",
            "base_url": "",
            "model": model,
            "api_key": "",
            "provider_configured": False,
        }

    _llm_idx, llm_entry = _find_entry(entries, _LLM_PI_AI_ID)
    llm_cfg = llm_entry.get("config") if isinstance(llm_entry.get("config"), dict) else {}
    llm_provs = llm_cfg.get("providers") if isinstance(llm_cfg.get("providers"), dict) else {}
    pentry = llm_provs.get(provider_id) if isinstance(llm_provs.get(provider_id), dict) else {}
    base_url = str(pentry.get("baseURL") or pentry.get("baseUrl") or "").strip()
    api_key_env = str(pentry.get("apiKeyEnv") or "").strip()
    creds = _load_credentials_safe(_credentials_path(config_path))
    refs = _get_refs(creds)
    api_key = (refs.get(api_key_env) or os.environ.get(api_key_env or "", "")).strip() if api_key_env else ""
    ps = detect_provider_by_url(base_url, providers) or providers.get(provider_id)
    return {
        "tool": TOOL_NAME,
        "provider": ps,
        "provider_label": ps.display_name if ps else provider_id,
        "base_url": base_url,
        "model": model,
        "api_key": api_key,
        "models_url": ps.models_url if ps else None,
        "provider_configured": bool(pentry),
    }


def extract_importable_secrets(config_path: Path, providers: dict[str, ProviderSpec]) -> list[tuple[str, str]]:
    """Read ONLY `refs:` from `.credentials.yaml`; NEVER import internal `records:` OAuth/browser grants."""
    creds_path = _credentials_path(config_path)
    if not creds_path.exists():
        return []
    creds = parse_credentials(creds_path.read_bytes())
    refs = _get_refs(creds)
    if not refs:
        return []

    env_to_secret_name: dict[str, str] = {}
    for ps in providers.values():
        if ps.env_key and ps.secret_name:
            env_to_secret_name[ps.env_key] = ps.secret_name

    if config_path.exists():
        try:
            entries = parse_patch(config_path.read_bytes())
            _idx, llm_entry = _find_entry(entries, _LLM_PI_AI_ID)
            llm_cfg = llm_entry.get("config") if isinstance(llm_entry.get("config"), dict) else {}
            llm_provs = llm_cfg.get("providers") if isinstance(llm_cfg.get("providers"), dict) else {}
            for pid, pentry in llm_provs.items():
                if not isinstance(pentry, dict):
                    continue
                env_name = str(pentry.get("apiKeyEnv") or "").strip()
                if not env_name:
                    continue
                base_url = str(pentry.get("baseURL") or pentry.get("baseUrl") or "")
                ps = detect_provider_by_url(base_url, providers) or providers.get(str(pid))
                env_to_secret_name[env_name] = ps.secret_name if (ps and ps.secret_name) else f"dsh_{pid}"
        except Exception:
            pass

    found: list[tuple[str, str]] = []
    for env_name, val in refs.items():
        token = val.strip()
        if not token:
            continue
        name = env_to_secret_name.get(env_name, f"dsh_{env_name.lower()}")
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
    header_comments: list[str] = []
    if config_path.exists():
        original_bytes = config_path.read_bytes()
        has_bom = original_bytes.startswith(b"\xef\xbb\xbf")
        if b"\r\n" in original_bytes:
            nl = "\r\n"
        orig_text = original_bytes.decode("utf-8-sig")
        header_comments = extract_header_comments(orig_text)
        entries = copy.deepcopy(parse_patch(original_bytes))
    else:
        entries = []

    creds_path = _credentials_path(config_path)
    creds_orig_bytes: bytes | None = None
    creds_has_bom = False
    creds_nl = "\n"
    creds_headers: list[str] = []
    if creds_path.exists():
        creds_orig_bytes = creds_path.read_bytes()
        creds_has_bom = creds_orig_bytes.startswith(b"\xef\xbb\xbf")
        if b"\r\n" in creds_orig_bytes:
            creds_nl = "\r\n"
        creds_text = creds_orig_bytes.decode("utf-8-sig")
        creds_headers = extract_header_comments(creds_text)
        creds_obj = copy.deepcopy(parse_credentials(creds_orig_bytes))
    else:
        creds_obj = {"version": 1}

    old_refs = _get_refs(creds_obj)
    extra_secrets: list[str] = [v for v in old_refs.values() if v.strip()]
    old_acct_tok = _get_account_token(creds_obj)
    if old_acct_tok:
        extra_secrets.append(old_acct_tok)

    _dm_idx, dm_entry = _find_entry(entries, _DEFAULT_MODEL_ID)
    old_dm_cfg = dm_entry.get("config") if isinstance(dm_entry.get("config"), dict) else {}
    old_pid = str(old_dm_cfg.get("provider") or "").strip()
    old_model = str(old_dm_cfg.get("model") or "").strip()

    if preset.clear_env:
        new_dm_cfg = {
            "provider": _ACCOUNT_PROVIDER,
            "model": "deepseek-flash",
            "reasoningEffort": "high",
        }
        new_entries = copy.deepcopy(entries)
        if _dm_idx is not None:
            new_entries[_dm_idx] = {
                **new_entries[_dm_idx],
                "id": _DEFAULT_MODEL_ID,
                "name": str(new_entries[_dm_idx].get("name") or _DEFAULT_MODEL_NAME),
                "config": new_dm_cfg,
            }
        else:
            new_entries.insert(0, {
                "id": _DEFAULT_MODEL_ID,
                "name": _DEFAULT_MODEL_NAME,
                "config": new_dm_cfg,
            })

        other_entries_exp = [
            copy.deepcopy(e) for e in entries if str(e.get("id") or "").strip() != _DEFAULT_MODEL_ID
        ]
        rendered = dump_yaml(new_entries, header_comments=header_comments, nl=nl)
        new_bytes = (b"\xef\xbb\xbf" if has_bom else b"") + rendered.encode("utf-8")
        secret_status = "cleared" if (old_pid and old_pid != _ACCOUNT_PROVIDER) else "unchanged"

        def verify_reset(readback_bytes: bytes) -> list[str]:
            errs: list[str] = []
            try:
                parsed = parse_patch(readback_bytes)
            except Exception as exc:
                return [f"回读 YAML 解析失败: {exc}"]
            _, rb_dm = _find_entry(parsed, _DEFAULT_MODEL_ID)
            if (rb_dm.get("config") or {}) != new_dm_cfg:
                errs.append("回读校验失败: agent-default-model 未正确重置为 deepseek-account")
            rb_others = [e for e in parsed if str(e.get("id") or "").strip() != _DEFAULT_MODEL_ID]
            if rb_others != other_entries_exp:
                errs.append("回读校验失败: 其他 cordis.patch.yml 条目被意外修改")
            return errs

        return WritePlan(
            tool=TOOL_NAME,
            preset_name=preset.name,
            config_path=config_path,
            original_bytes=original_bytes,
            new_bytes=new_bytes,
            old_summary={"provider": old_pid, "model": old_model, "secret": secret_status},
            new_summary={"provider": _ACCOUNT_PROVIDER, "model": "deepseek-flash", "secret": secret_status},
            secret_status=secret_status,
            extra_secrets=extra_secrets,
            verify_fn=verify_reset,
        )

    assert provider is not None
    assert provider.dsh_base_url is not None

    dsh_pid = provider.dsh_provider_id or provider.id
    env_key_name = provider.env_key or f"{dsh_pid.upper()}_API_KEY"
    old_key = old_refs.get(env_key_name, "").strip()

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

    new_entries = copy.deepcopy(entries)
    new_dm_cfg = {
        "provider": dsh_pid,
        "model": preset.model,
        "reasoningEffort": preset.reasoning_effort or "high",
    }
    if _dm_idx is not None:
        new_entries[_dm_idx] = {
            **new_entries[_dm_idx],
            "id": _DEFAULT_MODEL_ID,
            "name": str(new_entries[_dm_idx].get("name") or _DEFAULT_MODEL_NAME),
            "config": new_dm_cfg,
        }
    else:
        new_entries.insert(0, {
            "id": _DEFAULT_MODEL_ID,
            "name": _DEFAULT_MODEL_NAME,
            "config": new_dm_cfg,
        })

    llm_idx, llm_entry = _find_entry(new_entries, _LLM_PI_AI_ID)
    llm_cfg = copy.deepcopy(llm_entry.get("config")) if isinstance(llm_entry.get("config"), dict) else {}
    llm_provs = copy.deepcopy(llm_cfg.get("providers")) if isinstance(llm_cfg.get("providers"), dict) else {}
    orig_other_provs = {k: copy.deepcopy(v) for k, v in llm_provs.items() if k != dsh_pid}

    cur_pentry = copy.deepcopy(llm_provs.get(dsh_pid)) if isinstance(llm_provs.get(dsh_pid), dict) else {}
    existing_models = cur_pentry.get("models") if isinstance(cur_pentry.get("models"), list) else []
    new_models = [copy.deepcopy(m) for m in existing_models if isinstance(m, dict)]
    if not any(str(m.get("id") or "").strip() == preset.model for m in new_models):
        new_models.append({"id": preset.model, "name": preset.model})

    cur_pentry.setdefault("displayName", provider.display_name)
    cur_pentry["api"] = "openai-completions"
    cur_pentry["baseURL"] = provider.dsh_base_url
    cur_pentry["apiKeyEnv"] = env_key_name
    cur_pentry["models"] = new_models
    llm_provs[dsh_pid] = cur_pentry
    llm_cfg["providers"] = llm_provs

    if llm_idx is not None:
        new_entries[llm_idx] = {
            **new_entries[llm_idx],
            "id": _LLM_PI_AI_ID,
            "name": str(new_entries[llm_idx].get("name") or _LLM_PI_AI_NAME),
            "config": llm_cfg,
        }
    else:
        new_entries.append({
            "id": _LLM_PI_AI_ID,
            "name": _LLM_PI_AI_NAME,
            "config": llm_cfg,
        })

    other_entries_exp = [
        copy.deepcopy(e)
        for e in entries
        if str(e.get("id") or "").strip() not in (_DEFAULT_MODEL_ID, _LLM_PI_AI_ID)
    ]

    rendered_patch = dump_yaml(new_entries, header_comments=header_comments, nl=nl)
    new_bytes = (b"\xef\xbb\xbf" if has_bom else b"") + rendered_patch.encode("utf-8")

    # Companion .credentials.yaml update (preserve version, records, and unrelated refs)
    new_creds = copy.deepcopy(creds_obj)
    new_creds.setdefault("version", 1)
    new_refs = copy.deepcopy(new_creds.get("refs")) if isinstance(new_creds.get("refs"), dict) else {}
    orig_other_refs = {str(k): copy.deepcopy(v) for k, v in new_refs.items() if str(k) != env_key_name}
    orig_records = copy.deepcopy(creds_obj.get("records")) if "records" in creds_obj else None
    new_refs[env_key_name] = key_to_write
    new_creds["refs"] = new_refs

    rendered_creds = dump_yaml(new_creds, header_comments=creds_headers, nl=creds_nl)
    creds_new_bytes = (b"\xef\xbb\xbf" if creds_has_bom else b"") + rendered_creds.encode("utf-8")

    def verify_patch(readback_bytes: bytes) -> list[str]:
        errs: list[str] = []
        try:
            parsed = parse_patch(readback_bytes)
        except Exception as exc:
            return [f"回读 cordis.patch.yml 解析失败: {exc}"]
        _, rb_dm = _find_entry(parsed, _DEFAULT_MODEL_ID)
        if (rb_dm.get("config") or {}) != new_dm_cfg:
            errs.append("回读校验失败: agent-default-model 与目标不一致")
        _, rb_llm = _find_entry(parsed, _LLM_PI_AI_ID)
        rb_provs = ((rb_llm.get("config") or {}).get("providers") or {}) if isinstance(rb_llm.get("config"), dict) else {}
        rb_target = rb_provs.get(dsh_pid) if isinstance(rb_provs.get(dsh_pid), dict) else {}
        if rb_target.get("baseURL") != provider.dsh_base_url:
            errs.append(f"回读校验失败: llm-pi-ai.providers.{dsh_pid}.baseURL 与目标不一致")
        if rb_target.get("apiKeyEnv") != env_key_name:
            errs.append(f"回读校验失败: llm-pi-ai.providers.{dsh_pid}.apiKeyEnv 与目标不一致")
        for pid, exp in orig_other_provs.items():
            if rb_provs.get(pid) != exp:
                errs.append(f"回读校验失败: 无关提供方 {pid} 被意外修改")
        rb_others = [
            e for e in parsed if str(e.get("id") or "").strip() not in (_DEFAULT_MODEL_ID, _LLM_PI_AI_ID)
        ]
        if rb_others != other_entries_exp:
            errs.append("回读校验失败: 其他 cordis.patch.yml 条目被意外修改")
        return errs

    def verify_creds(readback_bytes: bytes) -> list[str]:
        errs: list[str] = []
        try:
            parsed = parse_credentials(readback_bytes)
        except Exception as exc:
            return [f"回读 .credentials.yaml 解析失败: {exc}"]
        rb_refs = parsed.get("refs") if isinstance(parsed.get("refs"), dict) else {}
        if rb_refs.get(env_key_name) != key_to_write:
            errs.append(f"回读校验失败: .credentials.yaml refs.{env_key_name} 与目标不一致")
        for rk, rv in orig_other_refs.items():
            if rb_refs.get(rk) != rv:
                errs.append(f"回读校验失败: .credentials.yaml refs.{rk} 被意外修改")
        if orig_records is not None and parsed.get("records") != orig_records:
            errs.append("回读校验失败: .credentials.yaml records 被意外修改")
        return errs

    return WritePlan(
        tool=TOOL_NAME,
        preset_name=preset.name,
        config_path=config_path,
        original_bytes=original_bytes,
        new_bytes=new_bytes,
        old_summary={"provider": old_pid, "model": old_model, "secret": secret_status},
        new_summary={
            "provider": dsh_pid,
            "model": preset.model,
            "base_url": provider.dsh_base_url,
            "secret": secret_status,
        },
        secret_status=secret_status,
        extra_secrets=extra_secrets,
        verify_fn=verify_patch,
        companion_writes=[
            CompanionWrite(
                path=creds_path,
                original_bytes=creds_orig_bytes,
                new_bytes=creds_new_bytes,
                verify_fn=verify_creds,
            )
        ],
    )
