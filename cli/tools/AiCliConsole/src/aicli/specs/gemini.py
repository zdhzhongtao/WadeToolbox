"""Gemini CLI adapter (`~/.gemini/.env` with fallback read from sibling `settings.json`)."""

from __future__ import annotations

import json
import os
import re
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

TOOL_NAME = "gemini"
_OFFICIAL_PROVIDER_ID = "google_gemini"
_ENV_LINE_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$")


def _unquote_env(raw: str) -> str:
    val = raw.strip()
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
        return val[1:-1]
    return val


def _format_env_value(val: str) -> str:
    if val == "" or any(ch in val for ch in (" ", "\t", "#", '"', "'", "\r", "\n")):
        escaped = val.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return val


def parse_dotenv(data_bytes: bytes) -> dict[str, str]:
    text = data_bytes.decode("utf-8-sig")
    out: dict[str, str] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        m = _ENV_LINE_RE.match(line)
        if not m:
            continue
        out[m.group(1)] = _unquote_env(m.group(2))
    return out


def update_dotenv_text(
    original_text: str,
    updates: dict[str, str],
    *,
    remove_keys: tuple[str, ...] = (),
    newline: str = "\n",
) -> str:
    """Line-preserving dotenv update: keeps comments, blank lines, and unrelated entries intact."""
    lines = original_text.splitlines()
    remove_set = set(remove_keys)
    remaining = dict(updates)
    new_lines: list[str] = []

    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            new_lines.append(line)
            continue
        m = _ENV_LINE_RE.match(line)
        if not m:
            new_lines.append(line)
            continue
        key = m.group(1)
        if key in remove_set:
            continue
        if key in remaining:
            val = remaining.pop(key)
            new_lines.append(f"{key}={_format_env_value(val)}")
        else:
            new_lines.append(line)

    for key, val in remaining.items():
        new_lines.append(f"{key}={_format_env_value(val)}")

    if not new_lines:
        return ""
    return newline.join(new_lines) + newline


def _read_settings_model(env_path: Path) -> str:
    settings_path = env_path.parent / "settings.json"
    if not settings_path.exists():
        return ""
    try:
        data = json.loads(settings_path.read_bytes().decode("utf-8-sig"))
    except Exception:
        return ""
    if not isinstance(data, dict):
        return ""
    model_obj = data.get("model")
    if isinstance(model_obj, dict) and isinstance(model_obj.get("name"), str):
        return model_obj["name"].strip()
    if isinstance(model_obj, str):
        return model_obj.strip()
    return ""


def read_status(
    config_path: Path,
    providers: dict[str, ProviderSpec],
    secret_store: SecretStore | None = None,
) -> ToolStatus:
    del secret_store
    exists = config_path.exists()
    env_map: dict[str, str] = {}
    if exists:
        try:
            env_map = parse_dotenv(config_path.read_bytes())
        except Exception as exc:
            return ToolStatus(
                tool=TOOL_NAME,
                config_path=str(config_path),
                exists=True,
                parseable=False,
                error=f".env 解析失败: {exc}",
            )

    file_key = env_map.get("GEMINI_API_KEY", "").strip()
    env_key_val = os.environ.get("GEMINI_API_KEY", "").strip()
    base_url = env_map.get("GOOGLE_GEMINI_BASE_URL", "").strip()
    model = env_map.get("GEMINI_MODEL", "").strip() or _read_settings_model(config_path)

    if file_key:
        sec_masked = mask_secret(file_key)
        sec_source = "config"
    elif env_key_val:
        sec_masked = f"{mask_secret(env_key_val)} (env:GEMINI_API_KEY)"
        sec_source = "env:GEMINI_API_KEY"
    else:
        sec_masked = UNSET_TEXT
        sec_source = "none"

    if base_url:
        ps = detect_provider_by_url(base_url, providers)
        provider_label = ps.display_name if ps else "自定义"
        guard_errors = validate_endpoint(base_url, tool=TOOL_NAME, provider=ps)
    elif exists and not file_key and not model and not env_key_val:
        ps = providers.get(_OFFICIAL_PROVIDER_ID)
        provider_label = "官方默认（登录账号）"
        guard_errors = []
    else:
        ps = providers.get(_OFFICIAL_PROVIDER_ID)
        provider_label = ps.display_name if (exists or file_key or env_key_val or model) else "未配置"
        guard_errors = []

    return ToolStatus(
        tool=TOOL_NAME,
        config_path=str(config_path),
        exists=exists,
        parseable=True,
        provider=provider_label,
        base_url=base_url,
        primary_model=model or "-",
        secondary_model="-",
        tier_info="-",
        secret_masked=sec_masked,
        secret_source=sec_source,
        guardrail_errors=guard_errors,
    )


def extract_probe_target(config_path: Path, providers: dict[str, ProviderSpec], secret_store: SecretStore) -> dict[str, Any]:
    del secret_store
    env_map: dict[str, str] = {}
    if config_path.exists():
        env_map = parse_dotenv(config_path.read_bytes())
    api_key = env_map.get("GEMINI_API_KEY", "").strip() or os.environ.get("GEMINI_API_KEY", "").strip()
    base_url = env_map.get("GOOGLE_GEMINI_BASE_URL", "").strip()
    model = env_map.get("GEMINI_MODEL", "").strip() or _read_settings_model(config_path)
    ps = detect_provider_by_url(base_url, providers) if base_url else providers.get(_OFFICIAL_PROVIDER_ID)
    effective_base = base_url or (ps.gemini_base_url if ps and ps.gemini_base_url else "")
    return {
        "tool": TOOL_NAME,
        "provider": ps,
        "provider_label": ps.display_name if ps else "Google Gemini 官方",
        "base_url": effective_base,
        "model": model,
        "api_key": api_key,
        "models_url": ps.models_url if ps else None,
    }


def extract_importable_secrets(config_path: Path, providers: dict[str, ProviderSpec]) -> list[tuple[str, str]]:
    if not config_path.exists():
        return []
    env_map = parse_dotenv(config_path.read_bytes())
    token = env_map.get("GEMINI_API_KEY", "").strip()
    if not token:
        return []
    base_url = env_map.get("GOOGLE_GEMINI_BASE_URL", "").strip()
    ps = detect_provider_by_url(base_url, providers) if base_url else providers.get(_OFFICIAL_PROVIDER_ID)
    name = ps.secret_name if (ps and ps.secret_name) else "gemini_api_key"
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

    original_bytes: bytes | None = None
    has_bom = False
    nl = "\n"
    if config_path.exists():
        original_bytes = config_path.read_bytes()
        has_bom = original_bytes.startswith(b"\xef\xbb\xbf")
        if b"\r\n" in original_bytes:
            nl = "\r\n"
        original_text = original_bytes.decode("utf-8-sig")
        current_env = parse_dotenv(original_bytes)
    else:
        original_text = ""
        current_env = {}

    old_key = current_env.get("GEMINI_API_KEY", "").strip()
    old_base = current_env.get("GOOGLE_GEMINI_BASE_URL", "").strip()
    old_model = current_env.get("GEMINI_MODEL", "").strip()
    old_provider = detect_provider_by_url(old_base, providers) if old_base else providers.get(_OFFICIAL_PROVIDER_ID)

    extra_secrets: list[str] = []
    if old_key:
        extra_secrets.append(old_key)

    preserved_keys = {
        k: v for k, v in current_env.items()
        if k not in ("GEMINI_API_KEY", "GEMINI_MODEL", "GOOGLE_GEMINI_BASE_URL")
    }

    if preset.clear_env:
        reset_keys = ("GEMINI_API_KEY", "GEMINI_MODEL", "GOOGLE_GEMINI_BASE_URL")
        updated_text = update_dotenv_text(original_text, {}, remove_keys=reset_keys, newline=nl)
        new_bytes = (b"\xef\xbb\xbf" if has_bom else b"") + updated_text.encode("utf-8")
        secret_status = "cleared" if old_key else "unchanged"

        def verify_reset(readback_bytes: bytes) -> list[str]:
            errs: list[str] = []
            try:
                parsed = parse_dotenv(readback_bytes)
            except Exception as exc:
                return [f"回读 .env 解析失败: {exc}"]
            for rk in reset_keys:
                if rk in parsed:
                    errs.append(f"回读校验失败: {rk} 应已移除")
            for k, v in preserved_keys.items():
                if parsed.get(k) != v:
                    errs.append(f"回读校验失败: 无关环境变量 {k} 被意外修改")
            return errs

        return WritePlan(
            tool=TOOL_NAME,
            preset_name=preset.name,
            config_path=config_path,
            original_bytes=original_bytes,
            new_bytes=new_bytes,
            old_summary={
                "provider": old_provider.id if old_provider else "",
                "base_url": old_base,
                "model": old_model,
                "secret": secret_status,
            },
            new_summary={
                "provider": "official",
                "base_url": "",
                "model": "",
                "secret": secret_status,
            },
            secret_status=secret_status,
            extra_secrets=extra_secrets,
            verify_fn=verify_reset,
        )

    assert provider is not None

    if secret_override:
        resolved_key = secret_override
    else:
        resolved_key, _src = resolve_secret(secret_store, provider.secret_name, provider.env_key)
    if resolved_key:
        key_to_write = resolved_key
        extra_secrets.append(resolved_key)
    elif old_key and old_provider and old_provider.id == provider.id:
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

    updates: dict[str, str] = {
        "GEMINI_API_KEY": key_to_write,
        "GEMINI_MODEL": preset.model,
    }
    remove_keys: tuple[str, ...] = ()
    if provider.id == _OFFICIAL_PROVIDER_ID:
        # Official endpoint uses Gemini CLI's built-in Google endpoint when BASE_URL is absent.
        remove_keys = ("GOOGLE_GEMINI_BASE_URL",)
        expected_base: str | None = None
    else:
        assert provider.gemini_base_url is not None
        updates["GOOGLE_GEMINI_BASE_URL"] = provider.gemini_base_url
        expected_base = provider.gemini_base_url

    updated_text = update_dotenv_text(original_text, updates, remove_keys=remove_keys, newline=nl)
    new_bytes = (b"\xef\xbb\xbf" if has_bom else b"") + updated_text.encode("utf-8")

    def verify(readback_bytes: bytes) -> list[str]:
        errs: list[str] = []
        try:
            parsed = parse_dotenv(readback_bytes)
        except Exception as exc:
            return [f"回读 .env 解析失败: {exc}"]
        if parsed.get("GEMINI_API_KEY") != key_to_write:
            errs.append("回读校验失败: GEMINI_API_KEY 与目标不一致")
        if parsed.get("GEMINI_MODEL") != preset.model:
            errs.append(f"回读校验失败: GEMINI_MODEL 期望 {preset.model}，实际 {parsed.get('GEMINI_MODEL')}")
        if expected_base is None:
            if "GOOGLE_GEMINI_BASE_URL" in parsed:
                errs.append("回读校验失败: GOOGLE_GEMINI_BASE_URL 应已移除")
        elif parsed.get("GOOGLE_GEMINI_BASE_URL") != expected_base:
            errs.append(
                f"回读校验失败: GOOGLE_GEMINI_BASE_URL 期望 {expected_base}，实际 {parsed.get('GOOGLE_GEMINI_BASE_URL')}"
            )
        for k, v in preserved_keys.items():
            if parsed.get(k) != v:
                errs.append(f"回读校验失败: 无关环境变量 {k} 被意外修改")
        return errs

    old_summary = {
        "provider": old_provider.id if old_provider else "",
        "base_url": old_base,
        "model": old_model,
        "secret": secret_status,
    }
    new_summary = {
        "provider": provider.id,
        "base_url": expected_base or "",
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
