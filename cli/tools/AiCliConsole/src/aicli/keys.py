"""Multi-key profiles with aliases, one-click switching, and health-based auto-switch.

Key metadata (`keys.json`) lives in `%APPDATA%\\AiCliConsole\\keys.json`; every key
value is stored encrypted in the DPAPI `secrets.dat` store under its profile's
`secret_name` (default `key:<id>`). Plaintext keys are never printed or logged.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .format import mask_secret, redact_text
from .paths import LEGACY_SCRIPTS, AppPaths
from .probe import probe_target
from .providers import ProviderSpec, load_catalog, provider_base_url, strip_context_suffix
from .secrets import SecretStore, SecretsError, read_user_env_vars, resolve_secret, strip_secret_transport_prefix
from .specs import TOOLS, build_write_plan, extract_importable_secrets, extract_probe_target, read_status
from .writer import apply_write_plan

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_SECRET_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,79}$")
DEFAULT_PRIORITY = 100


class KeysError(ValueError):
    """Raised for invalid key profile metadata or unreadable registry files."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


@dataclass(frozen=True)
class KeyProfile:
    id: str
    alias: str
    tool: str
    provider: str
    preset: str
    priority: int = DEFAULT_PRIORITY
    enabled: bool = True
    notes: str = ""
    secret_name: str = ""
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "alias": self.alias,
            "tool": self.tool,
            "provider": self.provider,
            "preset": self.preset,
            "priority": self.priority,
            "enabled": self.enabled,
            "notes": self.notes,
            "secret_name": self.secret_name or default_secret_name(self.id),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


def default_secret_name(profile_id: str) -> str:
    return f"key:{profile_id}"


def _empty_registry() -> dict[str, Any]:
    return {"version": 1, "profiles": [], "auto_switch": {"enabled": True}}


def load_registry(path: Path) -> dict[str, Any]:
    """Read keys.json; missing file -> empty registry, corrupt file -> KeysError."""
    if not path.exists():
        return _empty_registry()
    try:
        raw = path.read_bytes()
        if not raw.strip():
            return _empty_registry()
        obj = json.loads(raw.decode("utf-8-sig"))
    except Exception as exc:
        raise KeysError(f"Key 档案表读取失败: {exc}") from exc
    if not isinstance(obj, dict) or not isinstance(obj.get("profiles"), list):
        raise KeysError("Key 档案表格式不正确（应为 {\"version\": 1, \"profiles\": [...]}）")
    profiles: list[dict[str, Any]] = []
    seen: set[str] = set()
    for entry in obj["profiles"]:
        if not isinstance(entry, dict):
            continue
        pid = str(entry.get("id") or "")
        if not pid or pid in seen or not _ID_RE.fullmatch(pid):
            continue
        seen.add(pid)
        tool = str(entry.get("tool") or "")
        if tool not in TOOLS:
            continue
        profiles.append(
            {
                "id": pid,
                "alias": str(entry.get("alias") or pid),
                "tool": tool,
                "provider": str(entry.get("provider") or ""),
                "preset": str(entry.get("preset") or ""),
                "priority": int(entry.get("priority", DEFAULT_PRIORITY))
                if isinstance(entry.get("priority"), int) and not isinstance(entry.get("priority"), bool)
                else DEFAULT_PRIORITY,
                "enabled": bool(entry.get("enabled", True)),
                "notes": str(entry.get("notes") or ""),
                "secret_name": str(entry.get("secret_name") or default_secret_name(pid)),
                "created_at": str(entry.get("created_at") or ""),
                "updated_at": str(entry.get("updated_at") or ""),
            }
        )
    auto_raw = obj.get("auto_switch") if isinstance(obj.get("auto_switch"), dict) else {}
    return {
        "version": 1,
        "profiles": profiles,
        "auto_switch": {"enabled": bool(auto_raw.get("enabled", True))},
    }


def save_registry(path: Path, registry: dict[str, Any]) -> None:
    payload = {
        "version": 1,
        "profiles": sorted(
            registry.get("profiles", []),
            key=lambda p: (str(p.get("tool") or ""), int(p.get("priority", DEFAULT_PRIORITY)), str(p.get("id") or "")),
        ),
        "auto_switch": dict(registry.get("auto_switch") or {"enabled": True}),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{os.getpid()}.tmp"
    try:
        with tmp.open("w", encoding="utf-8", newline="") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def validate_profile_fields(
    *,
    profile_id: str,
    alias: str,
    tool: str,
    provider_id: str,
    preset_name: str,
    providers: dict[str, ProviderSpec],
    presets: dict[str, dict[str, Any]],
    secret_name: str = "",
    priority: int = DEFAULT_PRIORITY,
) -> None:
    if not _ID_RE.fullmatch(profile_id or ""):
        raise KeysError("Key 档案 id 只能包含字母、数字、点、下划线和连字符（首字符须为字母或数字，最长 64 位）")
    if not alias or not alias.strip():
        raise KeysError("别名（alias）不能为空")
    if len(alias.strip()) > 60:
        raise KeysError("别名（alias）最长 60 个字符")
    if tool not in TOOLS:
        raise KeysError(f"不支持的 tool: {tool!r}（可用: {', '.join(TOOLS)}）")
    if provider_id not in providers:
        raise KeysError(f"未知提供方: {provider_id!r}（可用: {', '.join(sorted(providers))}）")
    tool_presets = presets.get(tool, {})
    if preset_name not in tool_presets:
        raise KeysError(f"{tool} 下不存在预设 {preset_name!r}（可用: {', '.join(sorted(tool_presets))}）")
    preset = tool_presets[preset_name]
    if preset.provider != provider_id:
        raise KeysError(f"预设 {tool}/{preset_name} 属于提供方 {preset.provider}，与 {provider_id} 不一致")
    if secret_name and not _SECRET_NAME_RE.fullmatch(secret_name):
        raise KeysError("secret_name 只能包含字母、数字、点、下划线、连字符和冒号")
    if isinstance(priority, bool) or not isinstance(priority, int):
        raise KeysError("priority 必须为整数")


def _profile_from_dict(raw: dict[str, Any]) -> KeyProfile:
    return KeyProfile(
        id=raw["id"],
        alias=raw["alias"],
        tool=raw["tool"],
        provider=raw.get("provider", ""),
        preset=raw.get("preset", ""),
        priority=int(raw.get("priority", DEFAULT_PRIORITY)),
        enabled=bool(raw.get("enabled", True)),
        notes=raw.get("notes", ""),
        secret_name=raw.get("secret_name") or default_secret_name(raw["id"]),
        created_at=raw.get("created_at", ""),
        updated_at=raw.get("updated_at", ""),
    )


def _sorted_profiles(reg: dict[str, Any], tool: str | None = None, *, include_disabled: bool = False) -> list[KeyProfile]:
    items = [_profile_from_dict(raw) for raw in reg.get("profiles", [])]
    if tool:
        items = [p for p in items if p.tool == tool]
    if not include_disabled:
        items = [p for p in items if p.enabled]
    items.sort(key=lambda p: (p.priority, p.created_at, p.id))
    return items


def _generate_profile_id(tool: str, provider_id: str, existing_ids: set[str]) -> str:
    base_id = re.sub(r"[^A-Za-z0-9._-]+", "-", f"{tool}-{provider_id}").strip("-") or f"{tool}-key"
    profile_id = base_id[:64]
    n = 2
    while profile_id in existing_ids:
        suffix = f"-{n}"
        profile_id = f"{base_id[:64 - len(suffix)]}{suffix}"
        n += 1
    return profile_id


def add_profile(
    paths: AppPaths,
    *,
    profile_id: str = "",
    alias: str,
    tool: str,
    provider_id: str,
    preset_name: str = "",
    priority: int | None = None,
    notes: str = "",
    secret_name: str = "",
    api_key: str | None = None,
) -> KeyProfile:
    providers, presets = load_catalog(paths.config_path)
    reg = load_registry(paths.keys_path)
    existing_ids = {p["id"] for p in reg["profiles"]}

    resolved_id = (profile_id or "").strip() or _generate_profile_id(tool, provider_id, existing_ids)
    resolved_preset = (preset_name or "").strip()
    if not resolved_preset:
        resolved_preset = _default_preset_for(tool, provider_id, presets)
        if not resolved_preset:
            raise KeysError(f"{tool} 下没有属于提供方 {provider_id!r} 的可用预设，请先添加模型或手动指定 --preset")

    if priority is None:
        tool_count = sum(1 for p in reg["profiles"] if p.get("tool") == tool)
        resolved_priority = 10 + tool_count * 10
    else:
        resolved_priority = priority

    validate_profile_fields(
        profile_id=resolved_id,
        alias=alias,
        tool=tool,
        provider_id=provider_id,
        preset_name=resolved_preset,
        providers=providers,
        presets=presets,
        secret_name=secret_name,
        priority=resolved_priority,
    )
    if resolved_id in existing_ids:
        raise KeysError(f"Key 档案已存在: {resolved_id}（修改别名请用 keys update {resolved_id} --alias ...）")

    cleaned_key: str | None = None
    if api_key is not None:
        cleaned_key = strip_secret_transport_prefix(api_key)
        if not cleaned_key:
            raise KeysError("密钥不能为空")

    now = _now_iso()
    profile = KeyProfile(
        id=resolved_id,
        alias=alias.strip(),
        tool=tool,
        provider=provider_id,
        preset=resolved_preset,
        priority=resolved_priority,
        enabled=True,
        notes=notes,
        secret_name=secret_name or default_secret_name(resolved_id),
        created_at=now,
        updated_at=now,
    )
    if cleaned_key:
        SecretStore(paths.secrets_path).set(profile.secret_name, cleaned_key)
    reg["profiles"].append(profile.to_dict())
    save_registry(paths.keys_path, reg)
    return profile


def update_profile(
    paths: AppPaths,
    profile_id: str,
    *,
    alias: str | None = None,
    preset: str | None = None,
    priority: int | None = None,
    enabled: bool | None = None,
    notes: str | None = None,
    api_key: str | None = None,
) -> KeyProfile:
    reg = load_registry(paths.keys_path)
    raw = next((p for p in reg["profiles"] if p["id"] == profile_id), None)
    if raw is None:
        raise KeysError(f"未找到 Key 档案: {profile_id}")
    changes: dict[str, Any] = {}
    if alias is not None:
        cleaned = alias.strip()
        if not cleaned:
            raise KeysError("别名（alias）不能为空")
        if len(cleaned) > 60:
            raise KeysError("别名（alias）最长 60 个字符")
        changes["alias"] = cleaned
    if preset is not None:
        cleaned_preset = preset.strip()
        providers, presets = load_catalog(paths.config_path)
        tool = str(raw.get("tool") or "")
        provider_id = str(raw.get("provider") or "")
        tool_presets = presets.get(tool, {})
        if cleaned_preset not in tool_presets:
            raise KeysError(f"{tool} 下不存在预设 {cleaned_preset!r}（可用: {', '.join(sorted(tool_presets))}）")
        if tool_presets[cleaned_preset].provider != provider_id:
            raise KeysError(
                f"预设 {tool}/{cleaned_preset} 属于提供方 {tool_presets[cleaned_preset].provider}，"
                f"与该 Key 档案提供方 {provider_id} 不一致"
            )
        changes["preset"] = cleaned_preset
    if priority is not None:
        if isinstance(priority, bool) or not isinstance(priority, int):
            raise KeysError("priority 必须为整数")
        changes["priority"] = priority
    if enabled is not None:
        changes["enabled"] = bool(enabled)
    if notes is not None:
        changes["notes"] = notes

    cleaned_key: str | None = None
    if api_key is not None:
        cleaned_key = strip_secret_transport_prefix(api_key)
        if not cleaned_key:
            raise KeysError("密钥不能为空")

    if not changes and not cleaned_key:
        raise KeysError("update 至少需要提供一个待修改字段（--alias/--preset/--priority/--notes/--enable/--disable/--api-key）")
    updated = replace(_profile_from_dict(raw), **changes, updated_at=_now_iso())
    if cleaned_key:
        SecretStore(paths.secrets_path).set(updated.secret_name, cleaned_key)
    if changes:
        new_raw = updated.to_dict()
        reg["profiles"] = [new_raw if p["id"] == profile_id else p for p in reg["profiles"]]
        save_registry(paths.keys_path, reg)
    return updated


def delete_profile(paths: AppPaths, profile_id: str, *, delete_secret: bool = True) -> bool:
    reg = load_registry(paths.keys_path)
    raw = next((p for p in reg["profiles"] if p["id"] == profile_id), None)
    if raw is None:
        return False
    reg["profiles"] = [p for p in reg["profiles"] if p["id"] != profile_id]
    save_registry(paths.keys_path, reg)
    if delete_secret:
        secret_name = raw.get("secret_name") or default_secret_name(profile_id)
        try:
            SecretStore(paths.secrets_path).delete(secret_name)
        except SecretsError:
            pass
    return True


def set_profile_secret(paths: AppPaths, profile_id: str, value: str) -> str:
    reg = load_registry(paths.keys_path)
    raw = next((p for p in reg["profiles"] if p["id"] == profile_id), None)
    if raw is None:
        raise KeysError(f"未找到 Key 档案: {profile_id}")
    cleaned = strip_secret_transport_prefix(value)
    if not cleaned:
        raise KeysError("密钥不能为空")
    secret_name = raw.get("secret_name") or default_secret_name(profile_id)
    SecretStore(paths.secrets_path).set(secret_name, cleaned)
    return secret_name


def _get_secret(store: SecretStore, secret_name: str) -> str | None:
    try:
        return store.get(secret_name) or None
    except SecretsError:
        return None


def resolve_provider_secret(
    paths: AppPaths,
    provider: ProviderSpec,
    *,
    tool: str | None = None,
    secret_store: SecretStore | None = None,
) -> tuple[str | None, str]:
    """Resolve an API key for `(provider, tool)` across Key profiles, DPAPI slot, and env vars.

    Priority:
    1. Currently active matched Key profile for `tool` (if its provider matches)
    2. Highest-priority enabled Key profile matching `(tool, provider.id)` (or any tool if `tool is None`)
    3. Provider DPAPI slot (`provider.secret_name`)
    4. Process/user env var (`provider.env_key`)
    """
    store = secret_store or SecretStore(paths.secrets_path)
    try:
        reg = load_registry(paths.keys_path)
    except KeysError:
        reg = _empty_registry()
    all_profiles = _sorted_profiles(reg, include_disabled=True)

    # 1) Active matched profile for the specific tool
    if tool and all_profiles:
        providers, presets = load_catalog(paths.config_path)
        try:
            cur = _current_state(paths, tool, providers, presets, store, all_profiles)
            active_id = cur.get("matched_profile_id")
            if active_id:
                active_prof = next((p for p in all_profiles if p.id == active_id), None)
                if active_prof and active_prof.provider == provider.id:
                    val = _get_secret(store, active_prof.secret_name)
                    if val:
                        return val, f"key:{active_prof.id}"
        except Exception:
            pass

    # 2) Highest-priority enabled Key profile
    scoped = _sorted_profiles(reg, tool=tool, include_disabled=False)
    for prof in scoped:
        if prof.provider == provider.id:
            val = _get_secret(store, prof.secret_name)
            if val:
                return val, f"key:{prof.id}"

    # 3) Provider DPAPI slot + process env
    val, src = resolve_secret(store, provider.secret_name, provider.env_key)
    if val:
        return val, src

    # 4) Windows HKCU user env fallback (important when spawned by WadeCliHub)
    if provider.env_key:
        env_val = read_user_env_vars().get(provider.env_key)
        if env_val:
            return env_val, f"env:{provider.env_key}"
    return None, "none"


def _provider_base_url(provider: ProviderSpec | None, tool: str) -> str | None:
    return provider_base_url(provider, tool)


def _probe_health(
    *,
    tool: str,
    provider: ProviderSpec,
    model: str,
    api_key: str,
    timeout: float = 8.0,
    opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    base_url = _provider_base_url(provider, tool)
    if not base_url:
        return {
            "healthy": False,
            "health": "unsupported",
            "http_status": None,
            "model_found": None,
            "latency_ms": 0,
            "conclusion": f"{provider.display_name} 不支持 {tool}",
        }
    res = probe_target(
        {
            "tool": tool,
            "provider": provider,
            "provider_label": provider.display_name,
            "base_url": base_url,
            "model": model,
            "api_key": api_key,
            "models_url": provider.models_url,
        },
        timeout=timeout,
        opener=opener,
    )
    # 健康 = 鉴权通过（Key 仍有效）。模型名是否出现在 /models 里仅作提示（model_found），
    # 因为各网关 /models 常用带日期的改名/别名（如 deepseek-flash vs deepseek-v4-flash），
    # 命名漂移由 models-sync 负责，不应让自动切换误判为 Key 失效。
    if res.ok or res.auth_ok is True:
        health = "healthy"
        healthy = True
    elif res.auth_ok is False:
        health = "auth_failed"
        healthy = False
    elif res.status_code in (402, 429):
        health = "quota_or_rate_limited"
        healthy = False
    else:
        health = "unreachable"
        healthy = False
    return {
        "healthy": healthy,
        "health": health,
        "http_status": res.status_code,
        "model_found": res.model_found,
        "model_not_listed": res.auth_ok is True and res.model_found is False,
        "latency_ms": res.latency_ms,
        "conclusion": redact_text(res.conclusion, extra_secrets=(api_key,)),
    }


def _current_state(
    paths: AppPaths,
    tool: str,
    providers: dict[str, ProviderSpec],
    presets: dict[str, dict[str, Any]],
    store: SecretStore,
    profiles: list[KeyProfile],
) -> dict[str, Any]:
    st = read_status(tool, paths.config_for(tool), providers, secret_store=store)
    raw_token = ""
    probe_target_info: dict[str, Any] | None = None
    try:
        probe_target_info = extract_probe_target(tool, paths.config_for(tool), providers, store)
        raw_token = str(probe_target_info.get("api_key") or "")
    except Exception:
        probe_target_info = None

    matched: KeyProfile | None = None
    cur_provider_id = ""
    cur_model = ""
    if probe_target_info and probe_target_info.get("provider") is not None:
        cur_provider_id = str(getattr(probe_target_info["provider"], "id", "") or "")
    if probe_target_info:
        cur_model = strip_context_suffix(str(probe_target_info.get("model") or ""))
    if raw_token:
        candidates = [p for p in profiles if p.tool == tool and _get_secret(store, p.secret_name) == raw_token]
        if candidates:
            # Prefer a profile whose provider also matches the current config
            matched = next((p for p in candidates if cur_provider_id and p.provider == cur_provider_id), candidates[0])
    if matched is None and not raw_token and cur_provider_id:
        # 配置仅引用环境变量（如 Codex 的 env_key）时拿不到明文 token：
        # 若该提供方+当前模型只对应唯一一个启用档案，则视为当前使用该档案。
        same_provider = [p for p in profiles if p.tool == tool and p.provider == cur_provider_id and p.enabled]
        if len(same_provider) == 1:
            matched = same_provider[0]
        elif cur_model:
            by_model = []
            for p in same_provider:
                ps = presets.get(tool, {}).get(p.preset)
                if ps is not None and strip_context_suffix(ps.model) == cur_model:
                    by_model.append(p)
            if len(by_model) == 1:
                matched = by_model[0]
    return {
        "tool": tool,
        "config_path": str(paths.config_for(tool)),
        "exists": st.exists,
        "parseable": st.parseable,
        "provider": st.provider,
        "base_url": st.base_url,
        "primary_model": st.primary_model,
        "secret_masked": st.secret_masked,
        "guardrail_errors": list(st.guardrail_errors),
        "matched_profile_id": matched.id if matched else None,
        "matched_profile_alias": matched.alias if matched else None,
        "_raw_token": raw_token,
        "_target": probe_target_info,
    }


def list_profiles(paths: AppPaths, *, tool: str | None = None) -> dict[str, Any]:
    """Return public key profile metadata (masked secrets only) plus current tool state."""
    providers, presets = load_catalog(paths.config_path)
    store = SecretStore(paths.secrets_path)
    reg = load_registry(paths.keys_path)
    profiles = _sorted_profiles(reg, tool=tool, include_disabled=True)
    all_profiles = _sorted_profiles(reg, include_disabled=True)
    current_full = {
        t: _current_state(paths, t, providers, presets, store, all_profiles)
        for t in TOOLS
    }
    items: list[dict[str, Any]] = []
    for p in profiles:
        secret = _get_secret(store, p.secret_name)
        provider = providers.get(p.provider)
        is_active = bool(current_full.get(p.tool, {}).get("matched_profile_id") == p.id)
        if not secret:
            status_label = "未配置密钥"
        elif is_active and not p.enabled:
            status_label = "当前使用(已停用)"
        elif is_active:
            status_label = "当前使用"
        elif p.enabled:
            status_label = "已启用"
        else:
            status_label = "已停用"
        items.append(
            {
                "id": p.id,
                "alias": p.alias,
                "tool": p.tool,
                "provider": p.provider,
                "provider_name": provider.display_name if provider else p.provider,
                "preset": p.preset,
                "priority": p.priority,
                "enabled": p.enabled,
                "notes": p.notes,
                "has_secret": bool(secret),
                "secret_masked": mask_secret(secret) if secret else "未设置",
                "is_active": is_active,
                "status_label": status_label,
                "summary": f"{p.tool} · {provider.display_name if provider else p.provider} · {p.preset}",
            }
        )
    current = {
        t: {k: v for k, v in st.items() if not k.startswith("_")}
        for t, st in current_full.items()
    }
    return {
        "path": str(paths.keys_path),
        "profiles": items,
        "current": current,
        "auto_switch": dict(reg.get("auto_switch") or {"enabled": True}),
    }


def _find_profile(reg: dict[str, Any], profile_id: str) -> KeyProfile | None:
    raw = next((p for p in reg["profiles"] if p["id"] == profile_id), None)
    return _profile_from_dict(raw) if raw else None


def use_profile(
    paths: AppPaths,
    profile_id: str,
    *,
    dry_run: bool = False,
    yes: bool = False,
    force: bool = False,
    auto_fallback: bool = False,
    timeout: float = 8.0,
    opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Apply a key profile (tool + preset + its own key); optional health-based fallback."""
    providers, presets = load_catalog(paths.config_path)
    store = SecretStore(paths.secrets_path)
    reg = load_registry(paths.keys_path)
    target = _find_profile(reg, profile_id)
    if target is None:
        return {"ok": False, "error": f"未找到 Key 档案: {profile_id}", "tool": "", "preset": ""}

    tool = target.tool
    preset = presets.get(tool, {}).get(target.preset)
    provider = providers.get(target.provider)
    if preset is None or provider is None:
        return {
            "ok": False,
            "error": f"Key 档案 {profile_id} 引用的提供方/预设已不存在: {target.provider}/{target.preset}",
            "tool": tool,
            "preset": target.preset,
            "profile_id": profile_id,
        }

    queue: list[tuple[KeyProfile, Any, ProviderSpec, str]] = []
    target_key = _get_secret(store, target.secret_name)
    if not target_key:
        return {
            "ok": False,
            "error": f"Key 档案 {profile_id} 尚未录入密钥：请执行 `aicli keys set-secret {profile_id}`",
            "tool": tool,
            "preset": target.preset,
            "profile_id": profile_id,
            "profile_alias": target.alias,
        }
    queue.append((target, preset, provider, target_key))

    skipped: list[dict[str, Any]] = []
    if auto_fallback:
        # Probe the target key first; if unhealthy, walk the same-tool profiles by priority.
        health = _probe_health(tool=tool, provider=provider, model=preset.model, api_key=target_key, timeout=timeout, opener=opener)
        if not health["healthy"]:
            skipped.append({"id": target.id, "alias": target.alias, "reason": health["health"], "conclusion": health["conclusion"]})
            queue.clear()
            for p in _sorted_profiles(reg, tool=tool):
                if p.id == target.id:
                    continue
                p_preset = presets.get(tool, {}).get(p.preset)
                p_provider = providers.get(p.provider)
                p_key = _get_secret(store, p.secret_name)
                if p_preset is None or p_provider is None or not p_key:
                    continue
                h = _probe_health(tool=tool, provider=p_provider, model=p_preset.model, api_key=p_key, timeout=timeout, opener=opener)
                if h["healthy"]:
                    queue.append((p, p_preset, p_provider, p_key))
                    break
                skipped.append({"id": p.id, "alias": p.alias, "reason": h["health"], "conclusion": h["conclusion"]})
            if not queue:
                return {
                    "ok": False,
                    "tool": tool,
                    "preset": target.preset,
                    "profile_id": profile_id,
                    "profile_alias": target.alias,
                    "skipped": skipped,
                    "message": "目标 Key 健康检查未通过，且没有其它可用 Key 档案可回退",
                    "errors": ["没有健康的 Key 档案"],
                }

    chosen, chosen_preset, chosen_provider, chosen_key = queue[0]
    try:
        plan = build_write_plan(
            tool,
            paths.config_for(tool),
            chosen_preset,
            chosen_provider,
            providers,
            store,
            secret_override=chosen_key,
        )
    except Exception as exc:
        safe = redact_text(str(exc), extra_secrets=store.all_values())
        return {
            "ok": False,
            "tool": tool,
            "preset": chosen_preset.name,
            "profile_id": chosen.id,
            "profile_alias": chosen.alias,
            "error": safe,
            "skipped": skipped,
        }

    result = apply_write_plan(
        paths,
        plan,
        yes=bool(yes),
        dry_run=bool(dry_run),
        force=bool(force),
        extra_verify_fn=None,
    )
    payload = result.to_dict()
    payload.update(
        {
            "profile_id": chosen.id,
            "profile_alias": chosen.alias,
            "preset": chosen_preset.name,
            "provider": chosen_provider.id,
            "key_masked": mask_secret(chosen_key),
            "skipped": skipped,
        }
    )
    if skipped:
        skipped_txt = "，".join(f"{s['alias']}({s['reason']})" for s in skipped)
        payload["message"] = f"{payload.get('message', '')}（已跳过异常 Key: {skipped_txt}）"
    return payload


def auto_switch(
    paths: AppPaths,
    *,
    tool: str | None = None,
    dry_run: bool = True,
    yes: bool = False,
    force: bool = False,
    timeout: float = 8.0,
    opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Probe registered key profiles and switch the active config to the first healthy one."""
    providers, presets = load_catalog(paths.config_path)
    store = SecretStore(paths.secrets_path)
    reg = load_registry(paths.keys_path)
    all_profiles = _sorted_profiles(reg, include_disabled=True)
    selected_tools = [tool] if tool else [t for t in TOOLS if any(p.tool == t and p.enabled for p in all_profiles)]
    apply = bool(yes and not dry_run)

    results: list[dict[str, Any]] = []
    any_error = False
    any_external_modified = False
    any_switched = False

    probe_cache: dict[tuple[str, str, str, str], dict[str, Any]] = {}

    def _cached_probe(tool_name: str, provider_spec: ProviderSpec, model_name: str, api_key_val: str) -> dict[str, Any]:
        cache_key = (tool_name, provider_spec.id, model_name, api_key_val)
        cached = probe_cache.get(cache_key)
        if cached is not None:
            return dict(cached)
        res = _probe_health(
            tool=tool_name,
            provider=provider_spec,
            model=model_name,
            api_key=api_key_val,
            timeout=timeout,
            opener=opener,
        )
        probe_cache[cache_key] = res
        return dict(res)

    for t in selected_tools:
        enabled_profiles = [p for p in _sorted_profiles(reg, tool=t) if p.enabled]
        if not enabled_profiles:
            results.append({"tool": t, "action": "no_profiles", "message": "尚未登记该工具的启用 Key 档案", "candidates": []})
            continue

        state = _current_state(paths, t, providers, presets, store, all_profiles)
        active_id = state["matched_profile_id"]
        current_health: dict[str, Any] | None = None
        probe_key = state["_raw_token"]
        probe_provider = state["_target"].get("provider") if state["_target"] else None
        probe_model = str((state["_target"] or {}).get("model") or "")
        if not probe_key and active_id:
            # 当前配置通过 env_key 引用环境变量（拿不到明文），改用该档案在 DPAPI 中保存的密钥评估健康度
            active_profile = _find_profile(reg, active_id)
            if active_profile is not None:
                probe_key = _get_secret(store, active_profile.secret_name) or ""
                probe_provider = providers.get(active_profile.provider) or probe_provider
                ps = presets.get(t, {}).get(active_profile.preset)
                if ps is not None:
                    probe_model = ps.model
        if state["_target"] and state["_target"].get("base_url") and probe_key and probe_provider is not None:
            current_health = _cached_probe(t, probe_provider, probe_model, probe_key)

        candidates: list[dict[str, Any]] = []
        healthy_candidates: list[tuple[KeyProfile, Any, ProviderSpec, str]] = []
        for p in enabled_profiles:
            p_preset = presets.get(t, {}).get(p.preset)
            p_provider = providers.get(p.provider)
            key = _get_secret(store, p.secret_name)
            entry: dict[str, Any] = {
                "id": p.id,
                "alias": p.alias,
                "priority": p.priority,
                "provider": p.provider,
                "preset": p.preset,
                "configured": bool(key),
                "key_masked": mask_secret(key) if key else "未设置",
                "healthy": False,
                "health": "no_key",
                "http_status": None,
                "conclusion": "尚未录入密钥",
            }
            if key and p_preset is not None and p_provider is not None:
                h = _cached_probe(t, p_provider, p_preset.model, key)
                entry.update(h)
                if h["healthy"]:
                    healthy_candidates.append((p, p_preset, p_provider, key))
            elif not key:
                pass
            else:
                entry["health"] = "invalid_profile"
                entry["conclusion"] = "提供方或预设已不存在"
            candidates.append(entry)

        current_summary = {
            "matched_profile_id": active_id,
            "matched_profile_alias": state["matched_profile_alias"],
            "secret_masked": state["secret_masked"],
            "provider": state["provider"],
            "primary_model": state["primary_model"],
            "exists": state["exists"],
            "parseable": state["parseable"],
            "healthy": current_health["healthy"] if current_health else None,
            "health": current_health["health"] if current_health else ("not_configured" if not state["_raw_token"] else "unprobed"),
            "conclusion": current_health["conclusion"] if current_health else "",
        }
        tool_result: dict[str, Any] = {
            "tool": t,
            "current": current_summary,
            "candidates": candidates,
            "action": "keep",
            "from_profile": active_id,
            "to_profile": None,
            "message": "",
        }

        if current_health is not None and current_health["healthy"]:
            tool_result["action"] = "keep"
            tool_result["message"] = "当前 Key 健康，无需切换"
            results.append(tool_result)
            continue

        if not healthy_candidates:
            tool_result["action"] = "no_healthy_candidate"
            tool_result["message"] = "当前 Key 不健康或未配置，且没有其它健康的 Key 档案可用"
            any_error = True
            results.append(tool_result)
            continue

        # Prefer a healthy candidate different from the currently matched profile
        chosen_tuple = next((c for c in healthy_candidates if c[0].id != active_id), healthy_candidates[0])
        chosen, chosen_preset, chosen_provider, chosen_key = chosen_tuple
        tool_result["to_profile"] = chosen.id
        tool_result["to_alias"] = chosen.alias

        try:
            plan = build_write_plan(
                t,
                paths.config_for(t),
                chosen_preset,
                chosen_provider,
                providers,
                store,
                secret_override=chosen_key,
            )
        except Exception as exc:
            safe = redact_text(str(exc), extra_secrets=store.all_values())
            tool_result["action"] = "error"
            tool_result["message"] = f"生成写入计划失败: {safe}"
            tool_result["errors"] = [safe]
            any_error = True
            results.append(tool_result)
            continue

        write = apply_write_plan(paths, plan, yes=apply, dry_run=not apply, force=force)
        write_dict = write.to_dict()
        tool_result["write"] = write_dict
        if not apply:
            tool_result["action"] = "planned"
            tool_result["message"] = f"预演：将从 {active_id or '当前配置'} 切换到 {chosen.alias}（{chosen.id}）"
            if write.external_modified:
                tool_result["external_modified"] = True
                any_external_modified = True
                tool_result["message"] += "；检测到配置被外部修改，确认覆盖需加 --force"
            results.append(tool_result)
            continue

        if write.ok and write.applied:
            tool_result["action"] = "switched"
            tool_result["message"] = f"已自动切换到 {chosen.alias}（{chosen.id}）"
            any_switched = True
        elif write.ok and not write.changed:
            tool_result["action"] = "keep"
            tool_result["message"] = write.message or "已是目标配置"
        else:
            tool_result["action"] = "error"
            tool_result["message"] = write.message or "切换失败"
            tool_result["errors"] = list(write.errors)
            if write.external_modified:
                tool_result["external_modified"] = True
                any_external_modified = True
            any_error = True
        results.append(tool_result)

    messages = [r["message"] for r in results if r.get("message")]
    if not selected_tools:
        messages = ["尚未登记任何 Key 档案（请先 aicli keys add / keys set-secret）"]
    overall_ok = not any_error
    combined_diffs = [
        f"# {r['tool']}\n{r['write']['diff'].rstrip()}"
        for r in results
        if isinstance(r.get("write"), dict) and r["write"].get("diff")
    ]
    return {
        "ok": overall_ok,
        "dry_run": not apply,
        "applied": apply and any_switched,
        "switched": any_switched,
        "external_modified": any_external_modified,
        "diff": "\n\n".join(combined_diffs),
        "results": results,
        "message": "；".join(messages) if messages else "无需切换",
        "errors": [e for r in results for e in (r.get("errors") or [])],
    }


def _read_text_safe(path: Path) -> str:
    if not path or not path.exists():
        return ""
    try:
        raw = path.read_bytes()
    except OSError:
        return ""
    for enc in ("utf-8-sig", "utf-8", "gbk"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _default_preset_for(
    tool: str,
    provider_id: str,
    presets: dict[str, dict[str, Any]],
    preferred: tuple[str, ...] = (),
) -> str:
    tool_presets = presets.get(tool, {})
    for name in preferred:
        ps = tool_presets.get(name)
        if ps is not None and ps.provider == provider_id and not getattr(ps, "clear_env", False):
            return name
    candidates = [
        ps for ps in tool_presets.values()
        if ps.provider == provider_id and not getattr(ps, "clear_env", False)
    ]
    if not candidates:
        return ""
    candidates.sort(key=lambda ps: ps.name)
    return candidates[0].name


def _parse_legacy_script_keys(tool: str, script_path: Path) -> list[tuple[str, str]]:
    """Extract (variable_name, key_value) pairs from the user's legacy switch scripts."""
    text = _read_text_safe(script_path)
    if not text:
        return []
    found: list[tuple[str, str]] = []
    if tool in ("claude", "codex"):
        for m in re.finditer(r"^\s*\$(?:script:)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*['\"]([^'\"]+)['\"]", text, re.MULTILINE):
            name, val = m.group(1), m.group(2).strip()
            if "KEY" in name.upper() or "APIKEY" in name.upper():
                found.append((name, val))
    if tool == "kimi":
        for m in re.finditer(r'^\s*set\s+"?([A-Za-z_][A-Za-z0-9_]*)=([^"\r\n]+)"?', text, re.MULTILINE | re.IGNORECASE):
            name, val = m.group(1), m.group(2).strip()
            if "KEY" in name.upper():
                found.append((name, val))
    return found


def _legacy_candidates(
    paths: AppPaths,
    providers: dict[str, ProviderSpec],
    presets: dict[str, dict[str, Any]],
    legacy_scripts: dict[str, Path] | None = None,
    *,
    include_env: bool = False,
) -> list[dict[str, str]]:
    scripts = LEGACY_SCRIPTS if legacy_scripts is None else legacy_scripts
    candidates: list[dict[str, str]] = []

    def add(tool: str, provider_id: str, preset: str, alias: str, value: str, source: str) -> None:
        if not value or provider_id not in providers or not preset:
            return
        candidates.append(
            {
                "tool": tool,
                "provider": provider_id,
                "preset": preset,
                "alias": alias,
                "value": value,
                "source": source,
            }
        )

    # 1) Legacy switch scripts (keys hard-coded by the old tooling)
    claude_specs = {
        "KEY_NATIVE_DS": ("deepseek", "ds-pro-1m", "DeepSeek 原生 (Claude)"),
        "KEY_ANT": ("antdigital", "ant-ds41f-1214", "蚂蚁数科 按量付费 (Claude)"),
        "KEY_ANT_TP": ("antdigital", "ant-ds41f-1214", "蚂蚁数科 Token Plan 预付费 (Claude)"),
    }
    for var, val in _parse_legacy_script_keys("claude", scripts.get("claude", Path())):
        spec = claude_specs.get(var.upper())
        if spec:
            add("claude", spec[0], _default_preset_for("claude", spec[0], presets, (spec[1],)) or spec[1], spec[2], val, f"旧脚本 {scripts.get('claude', Path()).name}")

    for var, val in _parse_legacy_script_keys("codex", scripts.get("codex", Path())):
        if var.upper() == "ARKAPIKEY":
            preset = _default_preset_for("codex", "volc", presets, ("volc-glm-5.3", "volc-ds-v4-flash"))
            add("codex", "volc", preset, "火山方舟 Coding Plan (Codex)", val, f"旧脚本 {scripts.get('codex', Path()).name}")

    kimi_specs = {
        "KEY_VOLC": ("volc", ("volc-glm-5.3", "volc-ds-v4-flash"), "火山方舟 Coding Plan (Kimi)"),
        "KEY_NATIVE_DS": ("deepseek", ("ds-v4-flash", "ds-v4-pro"), "DeepSeek 原生 (Kimi)"),
        "KEY_ZHIPU": ("zhipu", ("zhipu-glm-5.3",), "智谱 BigModel (Kimi)"),
        "KEY_MIMO": ("mimo", ("mimo-v2.6-flash",), "小米 MiMo (Kimi)"),
    }
    for var, val in _parse_legacy_script_keys("kimi", scripts.get("kimi", Path())):
        name = var.upper().lstrip("_")
        spec = kimi_specs.get(name)
        if spec:
            provider_id, preferred, alias = spec
            preset = _default_preset_for("kimi", provider_id, presets, preferred)
            add("kimi", provider_id, preset, alias, val, f"旧脚本 {scripts.get('kimi', Path()).name}")

    # 2) Keys currently present in the CLI configs (covers keys never written into legacy scripts)
    provider_by_secret_name = {p.secret_name: p.id for p in providers.values() if p.secret_name}
    for tool in TOOLS:
        try:
            pairs = extract_importable_secrets(tool, paths.config_for(tool), providers)
        except Exception:
            pairs = []
        for secret_name, value in pairs:
            provider_id = provider_by_secret_name.get(secret_name, "")
            if not provider_id:
                continue
            preset = _default_preset_for(tool, provider_id, presets)
            if not preset:
                continue
            alias = f"{providers[provider_id].display_name} (当前 {tool} 配置)"
            add(tool, provider_id, preset, alias, value, f"当前 {tool} 配置")

    # 3) Optional environment variable discovery (enabled for `keys discover`)
    if include_env:
        env_vars = read_user_env_vars()
        for pid, pspec in providers.items():
            if not pspec.env_key:
                continue
            val = (env_vars.get(pspec.env_key) or "").strip()
            if not val:
                continue
            for tool in TOOLS:
                if not provider_base_url(pspec, tool):
                    continue
                preset = _default_preset_for(tool, pid, presets)
                if not preset:
                    continue
                alias = f"{pspec.display_name} (env:{pspec.env_key})"
                add(tool, pid, preset, alias, val, f"环境变量 {pspec.env_key}")
    return candidates


def discover_keys(
    paths: AppPaths,
    *,
    dry_run: bool = False,
    yes: bool = False,
    legacy_scripts: dict[str, Path] | None = None,
    include_env: bool = True,
) -> dict[str, Any]:
    """Scan agent configs, legacy switch scripts, and env vars to discover & import key profiles."""
    providers, presets = load_catalog(paths.config_path)
    store = SecretStore(paths.secrets_path)
    reg = load_registry(paths.keys_path)
    existing = {p["id"]: p for p in reg["profiles"]}
    existing_values: dict[tuple[str, str], set[str]] = {}
    tool_counts: dict[str, int] = {t: 0 for t in TOOLS}
    for raw in reg["profiles"]:
        t = str(raw.get("tool") or "")
        if t in tool_counts:
            tool_counts[t] += 1
        val = _get_secret(store, raw.get("secret_name") or default_secret_name(raw["id"]))
        if val:
            existing_values.setdefault((raw["tool"], raw["provider"]), set()).add(val)

    candidates = _legacy_candidates(
        paths,
        providers,
        presets,
        legacy_scripts=legacy_scripts,
        include_env=include_env,
    )
    # Deduplicate identical (tool, provider, value) while preserving order
    deduped: list[dict[str, str]] = []
    seen_vals: set[tuple[str, str, str]] = set()
    for c in candidates:
        key = (c["tool"], c["provider"], c["value"])
        if key in seen_vals:
            continue
        seen_vals.add(key)
        deduped.append(c)

    items: list[dict[str, Any]] = []
    applied = bool(yes and not dry_run)
    imported = 0
    for c in deduped:
        tool, provider_id, value = c["tool"], c["provider"], c["value"]
        same_provider_vals = existing_values.get((tool, provider_id), set())
        if value in same_provider_vals:
            items.append({
                "id": "", "alias": c["alias"], "tool": tool, "provider": provider_id,
                "preset": c["preset"], "masked": mask_secret(value), "source": c["source"],
                "status": "已存在",
            })
            continue
        profile_id = _generate_profile_id(tool, provider_id, set(existing.keys()))
        alias = c["alias"]
        existing_aliases = {p["alias"] for p in existing.values()}
        alias_num = 2
        while alias in existing_aliases:
            alias = f"{c['alias']} #{alias_num}"
            alias_num += 1
        item = {
            "id": profile_id,
            "alias": alias,
            "tool": tool,
            "provider": provider_id,
            "preset": c["preset"],
            "masked": mask_secret(value),
            "source": c["source"],
            "status": "导入" if applied else "待导入",
        }
        items.append(item)
        existing[profile_id] = {"id": profile_id, "alias": alias}
        if applied:
            secret_name = default_secret_name(profile_id)
            store.set(secret_name, value)
            now = _now_iso()
            tool_counts[tool] = tool_counts.get(tool, 0) + 1
            priority = tool_counts[tool] * 10
            raw = KeyProfile(
                id=profile_id, alias=alias, tool=tool, provider=provider_id,
                preset=c["preset"], priority=priority, enabled=True,
                notes=f"来源: {c['source']}", secret_name=secret_name,
                created_at=now, updated_at=now,
            ).to_dict()
            reg["profiles"].append(raw)
            existing[profile_id] = raw
            existing_values.setdefault((tool, provider_id), set()).add(value)
            imported += 1

    if applied and imported:
        save_registry(paths.keys_path, reg)
    return {
        "ok": True,
        "applied": applied,
        "imported": imported,
        "items": items,
        "message": (
            f"已导入 {imported} 个 Key 档案（共发现 {len(items)} 条，已存在的已跳过）"
            if applied
            else f"预览：发现 {sum(1 for i in items if i['status'] == '待导入')} 个新 Key 档案；确认导入请加 --yes"
        ),
    }


def import_legacy_keys(
    paths: AppPaths,
    *,
    dry_run: bool = False,
    yes: bool = False,
    legacy_scripts: dict[str, Path] | None = None,
) -> dict[str, Any]:
    """Import keys found in legacy switch scripts and current CLI configs as named profiles."""
    return discover_keys(
        paths,
        dry_run=dry_run,
        yes=yes,
        legacy_scripts=legacy_scripts,
        include_env=False,
    )
