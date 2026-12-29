"""Multi-key profiles with aliases, one-click switching, and health-based auto-switch.

Key metadata (`keys.json`) lives in `%APPDATA%\\AiCliConsole\\keys.json`; every key
value is stored encrypted in the DPAPI `secrets.dat` store under its profile's
`secret_name` (default `key:<id>`). Plaintext keys are never printed or logged.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from dataclasses import dataclass, field, replace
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


def key_fingerprint(value: str | None) -> str:
    """Stable identity for a physical API key: sha256(cleaned_key)[:12] (never returns plaintext)."""
    if not value:
        return ""
    cleaned = strip_secret_transport_prefix(value).strip()
    if not cleaned:
        return ""
    return hashlib.sha256(cleaned.encode("utf-8")).hexdigest()[:12]


_compute_fp = key_fingerprint


def _clean_str_list(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw:
        s = str(item or "").strip()
        if s and s not in out:
            out.append(s)
    return out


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
    key_fingerprint: str = ""
    aliases: list[str] = field(default_factory=list)
    usage_tools: list[str] = field(default_factory=list)
    custom_name: str = ""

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
            "key_fingerprint": self.key_fingerprint or "",
            "aliases": list(self.aliases),
            "usage_tools": list(self.usage_tools),
            "custom_name": self.custom_name or "",
        }


def default_secret_name(profile_id: str) -> str:
    return f"key:{profile_id}"


def _empty_registry() -> dict[str, Any]:
    return {"version": 1, "profiles": [], "key_accounts": [], "auto_switch": {"enabled": True}}


def _clean_account_entry(entry: dict[str, Any]) -> dict[str, Any] | None:
    fp = str(entry.get("key_fingerprint") or "").strip()
    if not fp:
        return None
    sname = str(entry.get("secret_name") or "").strip()
    if sname and not _SECRET_NAME_RE.fullmatch(sname):
        sname = ""
    if not sname:
        sname = default_secret_name(f"acct-{fp[:12]}")
    raw_si = entry.get("sort_index", 0)
    sort_index = int(raw_si) if isinstance(raw_si, int) and not isinstance(raw_si, bool) else 0
    return {
        "key_fingerprint": fp,
        "label": str(entry.get("label") or "").strip()[:60] or f"Key {fp[:6]}",
        "provider": str(entry.get("provider") or ""),
        "secret_name": sname,
        "notes": str(entry.get("notes") or ""),
        "sort_index": sort_index,
        "created_at": str(entry.get("created_at") or ""),
        "updated_at": str(entry.get("updated_at") or ""),
    }


def _parse_key_accounts(raw: Any) -> list[dict[str, Any]]:
    accounts: list[dict[str, Any]] = []
    seen: set[str] = set()
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            cleaned = _clean_account_entry(item)
            if cleaned and cleaned["key_fingerprint"] not in seen:
                seen.add(cleaned["key_fingerprint"])
                accounts.append(cleaned)
    accounts.sort(key=lambda a: (a["sort_index"], a["label"], a["key_fingerprint"]))
    return accounts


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
                "key_fingerprint": str(entry.get("key_fingerprint") or ""),
                "aliases": _clean_str_list(entry.get("aliases")),
                "usage_tools": _clean_str_list(entry.get("usage_tools")),
                "custom_name": str(entry.get("custom_name") or ""),
            }
        )
    auto_raw = obj.get("auto_switch") if isinstance(obj.get("auto_switch"), dict) else {}
    return {
        "version": 1,
        "profiles": profiles,
        "key_accounts": _parse_key_accounts(obj.get("key_accounts")),
        "auto_switch": {"enabled": bool(auto_raw.get("enabled", True))},
    }


def save_registry(path: Path, registry: dict[str, Any]) -> None:
    payload = {
        "version": 1,
        "profiles": sorted(
            registry.get("profiles", []),
            key=lambda p: (str(p.get("tool") or ""), int(p.get("priority", DEFAULT_PRIORITY)), str(p.get("id") or "")),
        ),
        "key_accounts": _parse_key_accounts(registry.get("key_accounts")),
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
        key_fingerprint=raw.get("key_fingerprint", "") or "",
        aliases=_clean_str_list(raw.get("aliases")),
        usage_tools=_clean_str_list(raw.get("usage_tools")),
        custom_name=str(raw.get("custom_name") or ""),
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


def _clean_base_alias(alias: str, tool: str = "") -> str:
    s = (alias or "").strip()
    s = re.sub(r"\s*[（(]\s*当前[^）)]*配置\s*[）)]\s*$", "", s)
    s = re.sub(r"\s*\((?:claude|codex|kimi|gemini|opencode|copilot|dsh)\)\s*$", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\s+共享\s*Key$", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\s+#\d+$", "", s)
    return s.strip()


def _find_account(reg: dict[str, Any], fingerprint: str) -> dict[str, Any] | None:
    fp = (fingerprint or "").strip().lower()
    if not fp:
        return None
    accounts = reg.get("key_accounts") or []
    exact = [a for a in accounts if str(a.get("key_fingerprint") or "").lower() == fp]
    if exact:
        return exact[0]
    if len(fp) >= 4:
        pref = [a for a in accounts if str(a.get("key_fingerprint") or "").lower().startswith(fp)]
        if len(pref) == 1:
            return pref[0]
    return None


def ensure_key_accounts(
    paths: AppPaths,
    *,
    reg: dict[str, Any] | None = None,
    store: SecretStore | None = None,
    save: bool = True,
) -> dict[str, Any]:
    """Idempotently ensure a KeyAccount (physical key master) exists for every profile fingerprint.

    Never overwrites user-assigned account labels; never deletes profiles or slots.
    """
    if reg is None:
        reg = load_registry(paths.keys_path)
    if store is None:
        store = SecretStore(paths.secrets_path)
    providers, _presets = load_catalog(paths.config_path)
    profiles = reg.setdefault("profiles", [])
    accounts = reg.setdefault("key_accounts", [])
    acct_by_fp = {a["key_fingerprint"]: a for a in accounts}
    mutated = False

    groups: dict[str, list[dict[str, Any]]] = {}
    for p in profiles:
        sname = p.get("secret_name") or default_secret_name(p["id"])
        val = _get_secret(store, sname)
        fp = (key_fingerprint(val) if val else "") or str(p.get("key_fingerprint") or "")
        if not fp:
            continue
        if p.get("key_fingerprint") != fp:
            p["key_fingerprint"] = fp
            mutated = True
        p["secret_name"] = sname
        groups.setdefault(fp, []).append(p)

    # Suggested clean base labels for new groups (before collision suffix)
    base_label_by_fp: dict[str, str] = {}
    for fp, members in groups.items():
        cands: list[str] = []
        for m in members:
            b = _clean_base_alias(str(m.get("alias") or ""), str(m.get("tool") or ""))
            if b and "共享 Key" not in b and b not in cands:
                cands.append(b)
        if cands:
            cands.sort(key=lambda s: (len(s), s))
            base_label_by_fp[fp] = cands[0]
        else:
            pid = str(members[0].get("provider") or "")
            disp = providers[pid].display_name if pid in providers else (pid or f"Key {fp[:6]}")
            base_label_by_fp[fp] = disp

    base_counts: dict[str, int] = {}
    for fp, base in base_label_by_fp.items():
        if fp not in acct_by_fp:
            base_counts[base] = base_counts.get(base, 0) + 1
    existing_labels = {str(a.get("label") or "") for a in accounts}
    final_labels = set(existing_labels)
    now = _now_iso()

    for fp, members in groups.items():
        acc = acct_by_fp.get(fp)
        if acc is not None:
            # Ensure canonical slot has secret if a member holds a valid value
            cur_val = _get_secret(store, acc["secret_name"])
            if not cur_val:
                for m in members:
                    mval = _get_secret(store, m["secret_name"])
                    if mval:
                        store.set(acc["secret_name"], mval)
                        break
            if not acc.get("provider"):
                acc["provider"] = str(members[0].get("provider") or "")
                mutated = True
            continue
        # Create a new master entry using the first available member's slot
        chosen_secret = ""
        chosen_secret_name = ""
        for m in members:
            sname = m["secret_name"]
            val = _get_secret(store, sname)
            if val:
                chosen_secret = val
                chosen_secret_name = sname
                break
        if not chosen_secret_name:
            chosen_secret_name = members[0]["secret_name"]
            chosen_secret = ""
        last4 = chosen_secret[-4:] if chosen_secret else ""
        label = base_label_by_fp[fp]
        if (base_counts.get(label, 0) > 1 or label in existing_labels) and last4:
            label = f"{label} ····{last4}"
        base_for_dedup = label
        n = 2
        while label in final_labels:
            label = f"{base_for_dedup} #{n}"
            n += 1
        final_labels.add(label)
        new_acc = {
            "key_fingerprint": fp,
            "label": label[:60],
            "provider": str(members[0].get("provider") or ""),
            "secret_name": chosen_secret_name,
            "notes": "",
            "sort_index": len(accounts) * 10,
            "created_at": now,
            "updated_at": now,
        }
        accounts.append(new_acc)
        acct_by_fp[fp] = new_acc
        mutated = True

    accounts.sort(key=lambda a: (int(a.get("sort_index") or 0), str(a.get("label") or ""), str(a.get("key_fingerprint") or "")))
    if mutated and save:
        save_registry(paths.keys_path, reg)
    return reg


def _apply_slot_secret_change(reg: dict[str, Any], store: SecretStore, secret_name: str, cleaned_value: str) -> str:
    """Propagate a secret slot value change to all cards and KeyAccount(s) bound to that slot."""
    new_fp = key_fingerprint(cleaned_value)
    old_fps = {
        str(p.get("key_fingerprint") or "")
        for p in reg["profiles"]
        if p.get("secret_name") == secret_name
    }
    accounts = reg.setdefault("key_accounts", [])
    survivor = next((a for a in accounts if a.get("key_fingerprint") == new_fp), None)
    changed_acct = next((a for a in accounts if a.get("secret_name") == secret_name and a.get("key_fingerprint") != new_fp), None)

    if survivor is not None and changed_acct is not None and survivor is not changed_acct:
        # Merge into existing account of new_fp and re-point cards on this slot to survivor slot
        store.set(survivor["secret_name"], cleaned_value)
        for p in reg["profiles"]:
            if p.get("secret_name") == secret_name:
                p["secret_name"] = survivor["secret_name"]
                p["key_fingerprint"] = new_fp
        reg["key_accounts"] = [a for a in accounts if a.get("key_fingerprint") != changed_acct["key_fingerprint"]]
        still_used = any(p.get("secret_name") == secret_name for p in reg["profiles"]) or any(
            a.get("secret_name") == secret_name for a in reg["key_accounts"]
        )
        if not still_used:
            try:
                store.delete(secret_name)
            except SecretsError:
                pass
    else:
        store.set(secret_name, cleaned_value)
        if changed_acct is not None:
            changed_acct["key_fingerprint"] = new_fp
            changed_acct["updated_at"] = _now_iso()
        elif survivor is None:
            bound_cards = [p for p in reg["profiles"] if p.get("secret_name") == secret_name]
            base_l = ""
            for bc in bound_cards:
                cand = _clean_base_alias(str(bc.get("alias") or ""), str(bc.get("tool") or ""))
                if cand:
                    base_l = cand
                    break
            prov_id = str(bound_cards[0].get("provider") or "") if bound_cards else ""
            if not base_l:
                prov_spec = providers.get(prov_id) if "providers" in globals() else None
                base_l = prov_spec.display_name if prov_spec else (f"{prov_id} Key" if prov_id else f"Key {new_fp[:6]}")
            used_labels = {str(a.get("label") or "") for a in accounts}
            lbl = base_l
            if lbl in used_labels:
                lbl = f"{base_l} ····{cleaned_value[-4:]}"
            n_l = 2
            while lbl in used_labels:
                lbl = f"{base_l} ····{cleaned_value[-4:]} #{n_l}"
                n_l += 1
            accounts.append({
                "key_fingerprint": new_fp,
                "label": lbl[:60],
                "provider": prov_id,
                "secret_name": secret_name,
                "notes": "",
                "sort_index": len(accounts) * 10,
                "created_at": _now_iso(),
                "updated_at": _now_iso(),
            })
        for p in reg["profiles"]:
            if p.get("secret_name") == secret_name:
                p["key_fingerprint"] = new_fp
    # If new_fp account lacks secret for any reason, ensure canonical holds it
    acc_new = next((a for a in reg["key_accounts"] if a.get("key_fingerprint") == new_fp), None)
    if acc_new and not _get_secret(store, acc_new["secret_name"]):
        store.set(acc_new["secret_name"], cleaned_value)
    return new_fp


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
    custom_name: str = "",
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
    reg = ensure_key_accounts(paths, reg=reg, save=True)
    fp_val = key_fingerprint(cleaned_key) if cleaned_key else ""
    slot = secret_name or default_secret_name(resolved_id)
    custom = (custom_name or "").strip()
    if fp_val:
        acc = _find_account(reg, fp_val)
        if acc is not None:
            # Existing physical key: share canonical vault slot; explicit alias different from master becomes card custom_name
            slot = acc["secret_name"]

        else:
            label_text = _clean_base_alias(alias.strip(), tool) or alias.strip()
            used_labels = {str(a.get("label") or "") for a in reg["key_accounts"]}
            if label_text in used_labels:
                label_text = f"{label_text} ····{cleaned_key[-4:]}"
            base_l = label_text
            n_l = 2
            while label_text in used_labels:
                label_text = f"{base_l} #{n_l}"
                n_l += 1
            reg["key_accounts"].append({
                "key_fingerprint": fp_val,
                "label": label_text[:60],
                "provider": provider_id,
                "secret_name": slot,
                "notes": "",
                "sort_index": len(reg["key_accounts"]) * 10,
                "created_at": now,
                "updated_at": now,
            })
            acc = reg["key_accounts"][-1]

    profile = KeyProfile(
        id=resolved_id,
        alias=alias.strip(),
        tool=tool,
        provider=provider_id,
        preset=resolved_preset,
        priority=resolved_priority,
        enabled=True,
        notes=notes,
        secret_name=slot,
        created_at=now,
        updated_at=now,
        key_fingerprint=fp_val,
        custom_name=custom,
    )
    if cleaned_key:
        SecretStore(paths.secrets_path).set(slot, cleaned_key)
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
    custom_name: str | None = None,
    link_fingerprint: str | None = None,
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
        if custom_name is None:
            changes["custom_name"] = cleaned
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
    if custom_name is not None:
        changes["custom_name"] = custom_name.strip()

    cleaned_key: str | None = None
    if api_key is not None:
        cleaned_key = strip_secret_transport_prefix(api_key)
        if not cleaned_key:
            raise KeysError("密钥不能为空")

    if link_fingerprint is not None:
        ensure_key_accounts(paths, reg=reg, save=False)
        acc = _find_account(reg, link_fingerprint)
        if acc is None:
            raise KeysError(f"密钥库中未找到指纹为 {link_fingerprint!r} 的密钥主档")
        if not _get_secret(SecretStore(paths.secrets_path), acc["secret_name"]):
            raise KeysError(f"密钥主档「{acc['label']}」尚未存入可用密钥值")
        changes["key_fingerprint"] = acc["key_fingerprint"]
        changes["secret_name"] = acc["secret_name"]
        if custom_name is None and link_fingerprint != (raw.get("key_fingerprint") or ""):
            changes["custom_name"] = ""

    if not changes and cleaned_key is None:
        raise KeysError("update 至少需要提供一个待修改字段（--custom-name/--preset/--link-fingerprint/--priority/--notes/--enable/--disable/--api-key）")

    reg = ensure_key_accounts(paths, reg=reg, save=False)
    store = SecretStore(paths.secrets_path)
    if cleaned_key is not None:
        cur_slot = raw.get("secret_name") or default_secret_name(profile_id)
        # If another profile or an account shares this slot, give this card its own new slot first
        used_by_others = any(
            p.get("id") != profile_id and p.get("secret_name") == cur_slot
            for p in reg["profiles"]
        ) or any(
            a.get("secret_name") == cur_slot and a.get("key_fingerprint") != key_fingerprint(cleaned_key)
            for a in reg.get("key_accounts", [])
        )
        if used_by_others:
            new_fp_tmp = key_fingerprint(cleaned_key)
            changes["secret_name"] = f"key:{profile_id}-{new_fp_tmp[:8]}"[:80]
        else:
            # Same shared key slot -> update the whole KeyAccount & linked cards together
            raw_slot = cur_slot
            _apply_slot_secret_change(reg, store, raw_slot, cleaned_key)
            updated = replace(
                _profile_from_dict(next(p for p in reg["profiles"] if p["id"] == profile_id)),
                **{k: v for k, v in changes.items() if k != "key_fingerprint"},
                updated_at=_now_iso(),
            )
            reg["profiles"] = [updated.to_dict() if p["id"] == profile_id else p for p in reg["profiles"]]
            save_registry(paths.keys_path, reg)
            return updated
        changes["key_fingerprint"] = key_fingerprint(cleaned_key)

    updated = replace(_profile_from_dict(raw), **changes, updated_at=_now_iso())
    if cleaned_key is not None:
        store.set(updated.secret_name, cleaned_key)
        ensure_key_accounts(paths, reg=reg, save=False)
        # Link to new account slot if an account exists for this fingerprint
        acc_new = _find_account(reg, key_fingerprint(cleaned_key))
        if acc_new is not None and acc_new["key_fingerprint"] != raw.get("key_fingerprint"):
            updated = replace(updated, key_fingerprint=acc_new["key_fingerprint"], secret_name=acc_new["secret_name"])
            store.set(updated.secret_name, cleaned_key)
    reg["profiles"] = [updated.to_dict() if p["id"] == profile_id else p for p in reg["profiles"]]
    save_registry(paths.keys_path, reg)
    return updated


def delete_profile(paths: AppPaths, profile_id: str, *, delete_secret: bool = False) -> bool:
    """Remove a supplier card from its Agent. Shared vault slots are only deleted if unused and delete_secret=True."""
    reg = load_registry(paths.keys_path)
    raw = next((p for p in reg["profiles"] if p["id"] == profile_id), None)
    if raw is None:
        return False
    slot = raw.get("secret_name") or default_secret_name(profile_id)
    reg["profiles"] = [p for p in reg["profiles"] if p["id"] != profile_id]
    save_registry(paths.keys_path, reg)
    if delete_secret:
        still_used = any(p.get("secret_name") == slot for p in reg["profiles"]) or any(
            a.get("secret_name") == slot for a in (reg.get("key_accounts") or [])
        )
        if not still_used:
            try:
                SecretStore(paths.secrets_path).delete(slot)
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
    store = SecretStore(paths.secrets_path)
    ensure_key_accounts(paths, reg=reg, store=store, save=False)
    new_fp = _apply_slot_secret_change(reg, store, secret_name, cleaned)
    now = _now_iso()
    for pr in reg["profiles"]:
        if pr.get("secret_name") == secret_name:
            pr["updated_at"] = now
    raw["key_fingerprint"] = new_fp
    save_registry(paths.keys_path, reg)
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
        "matched_profile_alias": (matched.custom_name or matched.alias) if matched else None,
        "key_fingerprint": key_fingerprint(raw_token),
        "_raw_token": raw_token,
        "_target": probe_target_info,
    }


def _card_display_name(p: KeyProfile, acct_by_fp: dict[str, dict[str, Any]]) -> str:
    if p.custom_name and p.custom_name.strip():
        return p.custom_name.strip()
    acc = acct_by_fp.get(p.key_fingerprint)
    if acc and acc.get("label"):
        return str(acc["label"])
    return p.alias


def _serialize_key_accounts(
    reg: dict[str, Any],
    items_by_id: dict[str, dict[str, Any]],
    current_fp_by_tool: dict[str, str],
    providers: dict[str, ProviderSpec],
    slot_reader: Callable[[str], str | None],
) -> list[dict[str, Any]]:
    accts = list(reg.get("key_accounts") or [])
    known_fps = {a["key_fingerprint"] for a in accts}
    extra_fps = sorted({it.get("key_fingerprint") for it in items_by_id.values() if it.get("key_fingerprint")} - known_fps)
    for fp in extra_fps:
        related = [it for it in items_by_id.values() if it.get("key_fingerprint") == fp]
        first = related[0] if related else {}
        accts.append({
            "key_fingerprint": fp,
            "label": first.get("provider_name") or f"Key {fp[:6]}",
            "provider": first.get("provider") or "",
            "secret_name": "",
            "notes": "",
            "sort_index": 999999,
        })

    out: list[dict[str, Any]] = []
    for a in sorted(accts, key=lambda x: (int(x.get("sort_index") or 0), str(x.get("label") or ""), str(x.get("key_fingerprint") or ""))):
        fp = a["key_fingerprint"]
        cards = [it for it in items_by_id.values() if it.get("key_fingerprint") == fp]
        cards.sort(key=lambda it: (0 if it.get("is_active") else 1, int(it.get("priority") or 0), str(it.get("id") or "")))
        card_counts: dict[str, int] = {}
        for c in cards:
            card_counts[c["tool"]] = card_counts.get(c["tool"], 0) + 1
        agents_ordered = [t for t in TOOLS if card_counts.get(t)]
        active_tools = [t for t in TOOLS if current_fp_by_tool.get(t) == fp]
        slot = a.get("secret_name") or ""
        sval = (slot_reader(slot) if slot else None)
        if not sval:
            for c in cards:
                sv = slot_reader(c["secret_name"]) if c.get("secret_name") else None
                if sv:
                    sval = sv
                    break
        prov_id = a.get("provider") or (cards[0].get("provider") if cards else "")
        prov = providers.get(prov_id)
        out.append({
            "key_fingerprint": fp,
            "label": a["label"],
            "provider": prov_id,
            "provider_name": prov.display_name if prov else (prov_id or "-"),
            "secret_name": slot,
            "secret_masked": mask_secret(sval) if sval else "未设置",
            "has_secret": bool(sval),
            "notes": a.get("notes") or "",
            "sort_index": int(a.get("sort_index") or 0),
            "card_count": len(cards),
            "card_counts_by_tool": card_counts,
            "agents": agents_ordered,
            "active_tools": active_tools,
            "cards": [
                {
                    "id": c["id"],
                    "tool": c["tool"],
                    "alias": c["alias"],
                    "custom_name": c.get("custom_name") or "",
                    "preset": c["preset"],
                    "model": c.get("model") or "",
                    "provider": c["provider"],
                    "priority": c["priority"],
                    "enabled": c["enabled"],
                    "is_active": c["is_active"],
                    "status_label": c["status_label"],
                    "secret_masked": c["secret_masked"],
                    "notes": c.get("notes") or "",
                    "provider_name": c.get("provider_name") or "",
                }
                for c in cards
            ],
        })
    return out


def list_profiles(paths: AppPaths, *, tool: str | None = None) -> dict[str, Any]:
    """Return public key profile metadata (masked secrets only) plus master accounts and current tool state."""
    providers, presets = load_catalog(paths.config_path)
    store = SecretStore(paths.secrets_path)
    reg = load_registry(paths.keys_path)
    reg = ensure_key_accounts(paths, reg=reg, store=store, save=True)
    acct_by_fp = {a["key_fingerprint"]: a for a in (reg.get("key_accounts") or [])}
    profiles = _sorted_profiles(reg, tool=tool, include_disabled=True)
    all_profiles = _sorted_profiles(reg, include_disabled=True)
    current_full = {
        t: _current_state(paths, t, providers, presets, store, all_profiles)
        for t in TOOLS
    }
    slot_secret_cache: dict[str, str | None] = {}

    def slot_secret(slot: str) -> str | None:
        if slot not in slot_secret_cache:
            slot_secret_cache[slot] = _get_secret(store, slot)
        return slot_secret_cache[slot]

    secret_by_id: dict[str, str | None] = {p.id: slot_secret(p.secret_name) for p in all_profiles}
    fp_by_id: dict[str, str] = {
        p.id: (key_fingerprint(secret_by_id[p.id]) or p.key_fingerprint or "") for p in all_profiles
    }
    fp_to_ids: dict[str, list[str]] = {}
    for p in all_profiles:
        fp = fp_by_id[p.id]
        if fp:
            fp_to_ids.setdefault(fp, []).append(p.id)
    current_fp_by_tool: dict[str, str] = {}
    for t in TOOLS:
        st = current_full.get(t) or {}
        cur_fp = str(st.get("key_fingerprint") or "") or key_fingerprint(st.get("_raw_token"))
        current_fp_by_tool[t] = cur_fp

    items: list[dict[str, Any]] = []
    items_by_id: dict[str, dict[str, Any]] = {}
    for p in profiles:
        secret = secret_by_id.get(p.id)
        provider = providers.get(p.provider)
        ps = presets.get(p.tool, {}).get(p.preset)
        is_active = bool(current_full.get(p.tool, {}).get("matched_profile_id") == p.id)
        fp = fp_by_id.get(p.id, "")
        acct = acct_by_fp.get(fp)
        display_alias = _card_display_name(p, acct_by_fp)
        sibling_profiles = [sp for sp in all_profiles if fp and fp_by_id.get(sp.id) == fp]
        shared_tool_set = {sp.tool for sp in sibling_profiles}
        shared_agents = [t for t in TOOLS if t in shared_tool_set]
        active_tools = [t for t in TOOLS if fp and current_fp_by_tool.get(t) == fp]
        if not secret:
            status_label = "未配置密钥"
        elif is_active and not p.enabled:
            status_label = "当前使用(已停用)"
        elif is_active:
            status_label = "使用中"
        elif p.enabled:
            status_label = "已就绪"
        else:
            status_label = "已停用"
        usage_tools = [t for t in TOOLS if t in set(p.usage_tools or []) or t == p.tool]
        item = {
            "id": p.id,
            "alias": display_alias,
            "raw_alias": p.alias,
            "custom_name": p.custom_name or "",
            "account_label": acct["label"] if acct else "",
            "aliases": [display_alias] if display_alias == p.alias else [display_alias, p.alias],
            "tool": p.tool,
            "provider": p.provider,
            "provider_name": provider.display_name if provider else p.provider,
            "preset": p.preset,
            "model": ps.model if ps else "",
            "preset_description": ps.description if ps else "",
            "priority": p.priority,
            "enabled": p.enabled,
            "notes": p.notes,
            "has_secret": bool(secret),
            "secret_masked": mask_secret(secret) if secret else "未设置",
            "secret_name": p.secret_name,
            "key_fingerprint": fp,
            "usage_tools": usage_tools,
            "shared_agents": shared_agents,
            "active_tools": active_tools,
            "shared_count": len(sibling_profiles) if fp else (1 if secret else 0),
            "is_active": is_active,
            "status_label": status_label,
            "summary": f"{display_alias} · {provider.display_name if provider else p.provider} · {p.preset}",
        }
        items.append(item)
        items_by_id[p.id] = item

    # Update current matched alias to display name
    current = {
        t: {k: v for k, v in st.items() if not k.startswith("_")}
        for t, st in current_full.items()
    }
    for t, cur in current.items():
        mid = cur.get("matched_profile_id")
        if mid and mid in items_by_id:
            cur["matched_profile_alias"] = items_by_id[mid]["alias"]

    key_accounts_out = _serialize_key_accounts(reg, items_by_id, current_fp_by_tool, providers, slot_secret)
    unique_fps = {fp for fp in fp_by_id.values() if fp}
    multi_slot_groups = 0
    for fp in unique_fps:
        slots = {p.secret_name for p in all_profiles if fp_by_id.get(p.id) == fp}
        if len(slots) > 1:
            multi_slot_groups += 1
    return {
        "path": str(paths.keys_path),
        "profiles": items,
        "key_accounts": key_accounts_out,
        "current": current,
        "auto_switch": dict(reg.get("auto_switch") or {"enabled": True}),
        "unique_key_count": len(unique_fps),
        "multi_slot_group_count": multi_slot_groups,
        "duplicate_group_count": multi_slot_groups,
    }


def list_key_accounts(paths: AppPaths) -> dict[str, Any]:
    report = list_profiles(paths)
    return {
        "ok": True,
        "count": len(report["key_accounts"]),
        "accounts": report["key_accounts"],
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
        history_action="keys-use",
    )
    acct_map = {a["key_fingerprint"]: a for a in (reg.get("key_accounts") or [])}
    display_name = _card_display_name(chosen, acct_map)
    payload = result.to_dict()
    if tool == "codex" and payload.get("ok"):
        from .models_sync import codex_model_catalog_warning
        cw = codex_model_catalog_warning(paths.config_for("codex"), chosen_preset.model)
        if cw:
            payload.setdefault("warnings", []).append(cw)
    payload.update(
        {
            "profile_id": chosen.id,
            "profile_alias": display_name,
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

        write = apply_write_plan(paths, plan, yes=apply, dry_run=not apply, force=force, history_action="keys-auto-switch")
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
    from .providers import BUILTIN_PRESETS
    builtins = BUILTIN_PRESETS.get(tool, {})
    candidates.sort(key=lambda ps: (0 if ps.name in builtins else 1, ps.name))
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
    """Scan configs/scripts/env vars and import each unique physical key ONCE (global fingerprint dedupe)."""
    providers, presets = load_catalog(paths.config_path)
    store = SecretStore(paths.secrets_path)
    reg = load_registry(paths.keys_path)
    existing = {p["id"]: p for p in reg["profiles"]}
    existing_by_fp: dict[str, list[dict[str, Any]]] = {}
    tool_counts: dict[str, int] = {t: 0 for t in TOOLS}
    for raw in reg["profiles"]:
        t = str(raw.get("tool") or "")
        if t in tool_counts:
            tool_counts[t] += 1
        val = _get_secret(store, raw.get("secret_name") or default_secret_name(raw["id"]))
        fp = key_fingerprint(val) if val else str(raw.get("key_fingerprint") or "")
        if fp:
            existing_by_fp.setdefault(fp, []).append(raw)

    candidates = _legacy_candidates(
        paths,
        providers,
        presets,
        legacy_scripts=legacy_scripts,
        include_env=include_env,
    )
    # Group candidates by physical key value (cleaned of transport prefixes) across ALL tools.
    grouped_by_value: dict[str, dict[str, Any]] = {}
    for c in candidates:
        value = strip_secret_transport_prefix(c["value"]).strip()
        if not value:
            continue
        if value not in grouped_by_value:
            grouped_by_value[value] = {
                "primary": {**c, "value": value},
                "tools": [],
                "sources": [],
            }
        entry = grouped_by_value[value]
        if c["tool"] not in entry["tools"]:
            entry["tools"].append(c["tool"])
        if c["source"] not in entry["sources"]:
            entry["sources"].append(c["source"])
    deduped = list(grouped_by_value.values())
    for entry in deduped:
        tools_set = set(entry["tools"])
        entry["tools"] = [t for t in TOOLS if t in tools_set] or list(entry["tools"])

    items: list[dict[str, Any]] = []
    applied = bool(yes and not dry_run)
    imported = 0
    metadata_updated = False
    for entry in deduped:
        c = entry["primary"]
        tool, provider_id, value = c["tool"], c["provider"], c["value"]
        fp = key_fingerprint(value)
        tools_found = entry["tools"]
        sources_text = "；".join(entry["sources"]) or str(c["source"])
        matched_existing = existing_by_fp.get(fp, [])
        if matched_existing:
            existing_ids = [str(p["id"]) for p in matched_existing]
            if applied:
                for raw in matched_existing:
                    merged_ut = _clean_str_list(list(raw.get("usage_tools") or []) + tools_found + [str(raw.get("tool") or "")])
                    merged_ut = [t for t in TOOLS if t in merged_ut]
                    if merged_ut != list(raw.get("usage_tools") or []):
                        raw["usage_tools"] = merged_ut
                        metadata_updated = True
            items.append({
                "id": existing_ids[0], "alias": c["alias"], "tool": tool, "provider": provider_id,
                "preset": c["preset"], "masked": mask_secret(value), "source": sources_text,
                "status": "已存在（同一密钥）" if len(existing_ids) > 1 else "已存在",
                "key_fingerprint": fp,
                "tools_found": tools_found,
                "existing_ids": existing_ids,
            })
            continue
        profile_id = _generate_profile_id(tool, provider_id, set(existing.keys()))
        alias = c["alias"]
        existing_aliases = {str(p.get("alias") or "") for p in existing.values()}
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
            "source": sources_text,
            "status": "导入" if applied else "待导入",
            "key_fingerprint": fp,
            "tools_found": tools_found,
            "existing_ids": [],
        }
        items.append(item)
        if applied:
            secret_name = default_secret_name(profile_id)
            store.set(secret_name, value)
            now = _now_iso()
            tool_counts[tool] = tool_counts.get(tool, 0) + 1
            priority = tool_counts[tool] * 10
            raw = KeyProfile(
                id=profile_id, alias=alias, tool=tool, provider=provider_id,
                preset=c["preset"], priority=priority, enabled=True,
                notes=f"来源: {sources_text}" + (f"；发现于 Agent: {', '.join(tools_found)}" if len(tools_found) > 1 else ""),
                secret_name=secret_name,
                created_at=now, updated_at=now,
                key_fingerprint=fp, usage_tools=list(tools_found),
            ).to_dict()
            reg["profiles"].append(raw)
            existing[profile_id] = raw
            existing_by_fp.setdefault(fp, []).append(raw)
            imported += 1

    if applied and (imported or metadata_updated):
        save_registry(paths.keys_path, reg)
    return {
        "ok": True,
        "applied": applied,
        "imported": imported,
        "items": items,
        "unique_discovered": len(deduped),
        "message": (
            f"已导入 {imported} 个唯一密钥档案（共发现 {len(deduped)} 个唯一密钥，已存在的已跳过）"
            if applied
            else f"预览：发现 {sum(1 for i in items if i['status'] == '待导入')} 个新唯一密钥（跨 Agent 同密钥只导入一次）；确认导入请加 --yes"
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


def _backup_keys_files(paths: AppPaths) -> tuple[str, str]:
    """Copy keys.json and secrets.dat into a timestamped backup folder before destructive merge."""
    backup_root = paths.backups_dir / "keys"
    backup_root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    dest_dir = backup_root / stamp
    dest_dir.mkdir(parents=True, exist_ok=False)
    for src in (paths.keys_path, paths.secrets_path):
        if src and src.exists():
            shutil.copy2(src, dest_dir / src.name)
    return stamp, str(dest_dir)


def dedupe_keys(
    paths: AppPaths,
    *,
    dry_run: bool = False,
    yes: bool = False,
) -> dict[str, Any]:
    """Consolidate DPAPI secret slots only for cards sharing one physical key (N:N safe).

    - NEVER deletes supplier cards/profiles: cross-Agent cards and multiple cards per Agent are legitimate N:N relations;
    - All cards and the KeyAccount of one fingerprint share one canonical DPAPI `secret_name` slot;
    - Unreferenced orphan slots are removed only after all cards and master accounts re-point;
    - Dry-run by default; `--yes` backs up keys.json + secrets.dat first.
    """
    providers, _presets = load_catalog(paths.config_path)
    store = SecretStore(paths.secrets_path)
    reg = ensure_key_accounts(paths, save=True)
    reg = ensure_key_accounts(paths, reg=reg, store=store, save=False)
    profiles = reg.get("profiles", [])
    accounts = reg.get("key_accounts", [])
    profiles_before = len(profiles)

    old_secret_names = {
        str(p.get("secret_name") or default_secret_name(str(p["id"]))) for p in profiles
    } | {
        str(a.get("secret_name") or "") for a in accounts if a.get("secret_name")
    }
    old_secret_names.discard("")

    fp_groups: dict[str, list[dict[str, Any]]] = {}
    fp_val: dict[str, str] = {}
    for p in profiles:
        sname = str(p.get("secret_name") or default_secret_name(p["id"]))
        val = _get_secret(store, sname)
        fp = (key_fingerprint(val) if val else "") or str(p.get("key_fingerprint") or "")
        if not fp:
            continue
        fp_groups.setdefault(fp, []).append(p)
        if val:
            fp_val.setdefault(fp, val)

    unique_keys_before = len(fp_groups)
    applied = bool(yes and not dry_run)
    changed = False
    group_summaries: list[dict[str, Any]] = []

    for fp in sorted(fp_groups.keys(), key=lambda f: (-len(fp_groups[f]), f)):
        members = sorted(fp_groups[fp], key=lambda p: (int(p.get("priority", DEFAULT_PRIORITY)), str(p.get("id"))))
        acct = next((a for a in accounts if a.get("key_fingerprint") == fp), None)
        member_slots = [str(m.get("secret_name") or default_secret_name(m["id"])) for m in members]
        acct_slot = str(acct.get("secret_name") or "") if acct else ""
        canonical_secret = ""
        if acct_slot and _get_secret(store, acct_slot):
            canonical_secret = acct_slot
        else:
            for sname in member_slots:
                if _get_secret(store, sname):
                    canonical_secret = sname
                    break
        if not canonical_secret:
            canonical_secret = acct_slot or member_slots[0]

        val = fp_val.get(fp)
        if applied and val and not _get_secret(store, canonical_secret):
            store.set(canonical_secret, val)
            changed = True

        group_slots_distinct = set(member_slots) | ({acct_slot} if acct_slot else set())
        needs_slot_merge = len(group_slots_distinct) > 1
        all_tools: list[str] = []
        for m in members:
            t = str(m.get("tool") or "")
            if t not in all_tools:
                all_tools.append(t)

        if needs_slot_merge:
            group_summaries.append({
                "key_fingerprint": fp,
                "secret_masked": mask_secret(val) if val else "未设置",
                "label": acct["label"] if acct else "",
                "primary_id": members[0]["id"],
                "member_ids": [str(m["id"]) for m in members],
                "keep_ids": [str(m["id"]) for m in members],
                "dropped_ids": [],
                "member_slots": sorted(group_slots_distinct),
                "canonical_secret_name": canonical_secret,
                "aliases": [],
                "tools": all_tools,
            })

        if applied:
            for m in members:
                target_s = canonical_secret
                target_fp = fp
                if m.get("secret_name") != target_s or m.get("key_fingerprint") != target_fp:
                    m["secret_name"] = target_s
                    m["key_fingerprint"] = target_fp
                    changed = True
            if acct is not None and acct.get("secret_name") != canonical_secret:
                acct["secret_name"] = canonical_secret
                changed = True

    # Collect referenced slots after consolidation
    referenced_slots = {
        str(p.get("secret_name") or default_secret_name(str(p["id"]))) for p in profiles
    }
    referenced_slots.update(str(a.get("secret_name") or "") for a in accounts if a.get("secret_name"))
    truly_orphan = sorted(s for s in (old_secret_names - referenced_slots) if s)

    backup_id: str | None = None
    backup_dir: str | None = None
    freed = 0
    if applied and changed:
        backup_id, backup_dir = _backup_keys_files(paths)
        save_registry(paths.keys_path, reg)
        for sname in truly_orphan:
            try:
                store.delete(sname)
                freed += 1
            except SecretsError:
                pass

    summary_msg = (
        f"已统一密文槽位：{profiles_before} 张供应商卡全部保留，{unique_keys_before} 个唯一密钥各自只用一个 DPAPI 槽位，"
        f"清理 {freed} 个闲置槽位"
        if applied and changed
        else (
            f"预演：{unique_keys_before} 个唯一密钥中有 {len(group_summaries)} 组分散在多个密文槽位（涉及 {profiles_before} 张卡，均保留不删）；"
            f"确认统一槽位并自动备份请加 --yes"
            if group_summaries
            else f"无需整理：{profiles_before} 张供应商卡已各自共享对应唯一密钥的密文槽位（{unique_keys_before} 个唯一密钥）"
        )
    )

    return {
        "ok": True,
        "dry_run": not applied,
        "applied": applied and changed,
        "cards_preserved": True,
        "backup_id": backup_id,
        "backup_dir": backup_dir,
        "profiles_before": profiles_before,
        "profiles_after": profiles_before,
        "unique_keys_before": unique_keys_before,
        "unique_keys": unique_keys_before,
        "merged_groups": len(group_summaries),
        "freed_secret_slots": freed if applied else len(truly_orphan),
        "orphan_slots_cleaned": freed,
        "groups": group_summaries,
        "message": summary_msg,
    }


def set_key_account(
    paths: AppPaths,
    *,
    key_fingerprint: str,
    label: str | None = None,
    notes: str | None = None,
    new_api_key: str | None = None,
) -> dict[str, Any]:
    """Update a master KeyAccount's label/notes, or rotate the underlying key value for all bound cards."""
    store = SecretStore(paths.secrets_path)
    reg = load_registry(paths.keys_path)
    reg = ensure_key_accounts(paths, reg=reg, store=store, save=True)
    acc = _find_account(reg, key_fingerprint)
    if acc is None:
        raise KeysError(f"密钥库中未找到指纹为 {key_fingerprint!r} 的密钥主档")

    label_changed = False
    if label is not None:
        cleaned_label = label.strip()
        if not cleaned_label:
            raise KeysError("主别名（label）不能为空")
        if len(cleaned_label) > 60:
            raise KeysError("主别名（label）最长 60 个字符")
        dup_acct = next(
            (a for a in reg["key_accounts"] if a.get("key_fingerprint") != acc["key_fingerprint"] and str(a.get("label") or "").strip() == cleaned_label),
            None,
        )
        if dup_acct is not None:
            raise KeysError(f"主档别名「{cleaned_label}」已被另一把 Key（指纹 {dup_acct['key_fingerprint']}）占用，请换一个可区分的别名")
        acc["label"] = cleaned_label
        acc["updated_at"] = _now_iso()
        label_changed = True
    if notes is not None:
        acc["notes"] = notes
        acc["updated_at"] = _now_iso()
        label_changed = True

    new_fp = acc["key_fingerprint"]
    slot = acc["secret_name"]
    if new_api_key is not None:
        cleaned_key = strip_secret_transport_prefix(new_api_key).strip()
        if not cleaned_key:
            raise KeysError("新密钥值不能为空")
        new_fp = _apply_slot_secret_change(reg, store, slot, cleaned_key)
        # Ensure merged account slot consistency
        new_acc = _find_account(reg, new_fp)
        if new_acc:
            slot = new_acc["secret_name"]
            store.set(slot, cleaned_key)
        label_changed = True

    if label_changed:
        save_registry(paths.keys_path, reg)
    sval = _get_secret(store, slot)
    return {
        "ok": True,
        "key_fingerprint": new_fp,
        "label": (_find_account(reg, new_fp) or acc)["label"],
        "secret_name": slot,
        "secret_masked": mask_secret(sval) if sval else "未设置",
        "message": f"密钥主档已更新：{(_find_account(reg, new_fp) or acc)['label']}（{mask_secret(sval) if sval else '-'}）",
    }


def add_key_account(
    paths: AppPaths,
    *,
    label: str,
    provider: str,
    api_key: str,
    notes: str = "",
) -> dict[str, Any]:
    """Add a standalone physical KeyAccount to the vault (without creating any Agent card yet)."""
    providers, _ = load_catalog(paths.config_path)
    if provider not in providers:
        raise KeysError(f"未知提供方: {provider!r}（可用: {', '.join(sorted(providers))}）")
    cleaned_label = (label or "").strip()[:60] or providers[provider].display_name
    cleaned_key = strip_secret_transport_prefix(api_key or "").strip()
    if not cleaned_key:
        raise KeysError("新密钥值不能为空")

    store = SecretStore(paths.secrets_path)
    reg = load_registry(paths.keys_path)
    reg = ensure_key_accounts(paths, reg=reg, store=store, save=True)

    fp = _compute_fp(cleaned_key)
    existing = _find_account(reg, fp)
    if existing is not None:
        return {
            "ok": True,
            "created": False,
            "key_fingerprint": existing["key_fingerprint"],
            "label": existing["label"],
            "secret_masked": mask_secret(cleaned_key),
            "message": f"该物理密钥已在密钥库中（主档「{existing['label']}」，{mask_secret(cleaned_key)}），未重复建档",
        }

    used_labels = {str(a.get("label") or "") for a in reg["key_accounts"]}
    if cleaned_label in used_labels:
        raise KeysError(f"主档别名「{cleaned_label}」已存在，请换一个可区分的别名（如标注结算账号 A/B）")

    now = _now_iso()
    slot = default_secret_name(f"acct-{fp[:12]}")
    store.set(slot, cleaned_key)
    acct = {
        "key_fingerprint": fp,
        "label": cleaned_label,
        "provider": provider,
        "secret_name": slot,
        "notes": notes or "",
        "sort_index": len(reg["key_accounts"]) * 10,
        "created_at": now,
        "updated_at": now,
    }
    reg["key_accounts"].append(acct)
    save_registry(paths.keys_path, reg)
    return {
        "ok": True,
        "created": True,
        "key_fingerprint": fp,
        "label": cleaned_label,
        "secret_masked": mask_secret(cleaned_key),
        "message": f"已把新密钥「{cleaned_label}」（{mask_secret(cleaned_key)}）加入密钥库，可点「分发…」或到工作台建卡",
    }


def create_card(
    paths: AppPaths,
    *,
    tool: str,
    provider_id: str,
    preset_name: str = "",
    label: str = "",
    custom_name: str = "",
    key_fingerprint: str = "",
    api_key: str | None = None,
    profile_id: str = "",
    priority: int | None = None,
    notes: str = "",
) -> KeyProfile:
    """Create a supplier card under one Agent bound to a vault KeyAccount (N:N binding)."""
    providers, presets = load_catalog(paths.config_path)
    store = SecretStore(paths.secrets_path)
    reg = load_registry(paths.keys_path)
    reg = ensure_key_accounts(paths, reg=reg, store=store, save=True)

    if tool not in TOOLS:
        raise KeysError(f"不支持的 tool: {tool!r}")
    existing_ids = {str(p["id"]) for p in reg["profiles"]}
    now = _now_iso()

    cleaned_key = strip_secret_transport_prefix(api_key).strip() if api_key else ""
    if cleaned_key:
        fp = _compute_fp(cleaned_key)
        acc = _find_account(reg, fp)
        if acc is not None:
            slot = acc["secret_name"]
            store.set(slot, cleaned_key)
        else:
            prov_disp = providers[provider_id].display_name if provider_id in providers else (provider_id or "自定义")
            base_label = (label or "").strip() or prov_disp
            used_labels = {str(a.get("label") or "") for a in reg["key_accounts"]}
            label_final = base_label
            if label_final in used_labels:
                label_final = f"{base_label} ····{cleaned_key[-4:]}"
            slot = default_secret_name(f"acct-{fp[:12]}")
            store.set(slot, cleaned_key)
            reg["key_accounts"].append({
                "key_fingerprint": fp,
                "label": label_final[:60],
                "provider": provider_id,
                "secret_name": slot,
                "notes": "",
                "sort_index": len(reg["key_accounts"]) * 10,
                "created_at": now,
                "updated_at": now,
            })
            acc = reg["key_accounts"][-1]
    else:
        if not key_fingerprint:
            raise KeysError("创建供应商卡需要指定已有密钥主档指纹 key_fingerprint，或提供新 API Key")
        acc = _find_account(reg, key_fingerprint)
        if acc is None:
            raise KeysError(f"密钥库中未找到指纹 {key_fingerprint!r} 的主档")
        fp = acc["key_fingerprint"]
        slot = acc["secret_name"]
        if not _get_secret(store, slot):
            raise KeysError(f"密钥主档「{acc['label']}」尚未存入密钥值，请先补录密钥")

    if not provider_id:
        provider_id = str(acc.get("provider") or "")
    if provider_id not in providers:
        raise KeysError(f"未知提供方: {provider_id!r}（可用: {', '.join(sorted(providers))}）")
    acct_label = str(acc["label"])

    resolved_id = (profile_id or "").strip() or _generate_profile_id(tool, provider_id or "key", existing_ids)
    resolved_preset = (preset_name or "").strip() or _default_preset_for(tool, provider_id, presets)
    if not resolved_preset:
        raise KeysError(f"{tool} 下没有属于提供方 {provider_id!r} 的可用预设，请手动指定 preset")

    # custom_name param always wins; otherwise if label param given and differs from master label, use as card override
    explicit_custom = (custom_name or "").strip()
    if not explicit_custom and (label or "").strip() and (label or "").strip() != acct_label:
        explicit_custom = (label or "").strip()

    stored_alias = explicit_custom or acct_label or label.strip() or f"{provider_id} 卡片"
    if priority is None:
        tool_count = sum(1 for p in reg["profiles"] if p.get("tool") == tool)
        resolved_priority = 10 + tool_count * 10
    else:
        resolved_priority = priority

    validate_profile_fields(
        profile_id=resolved_id,
        alias=stored_alias[:60],
        tool=tool,
        provider_id=provider_id,
        preset_name=resolved_preset,
        providers=providers,
        presets=presets,
        secret_name=slot,
        priority=resolved_priority,
    )
    profile = KeyProfile(
        id=resolved_id,
        alias=stored_alias[:60],
        tool=tool,
        provider=provider_id,
        preset=resolved_preset,
        priority=resolved_priority,
        enabled=True,
        notes=notes or f"绑定密钥库主档「{acct_label}」",
        secret_name=slot,
        created_at=now,
        updated_at=now,
        key_fingerprint=fp,
        aliases=[],
        usage_tools=[tool],
        custom_name=explicit_custom,
    )
    reg["profiles"].append(profile.to_dict())
    save_registry(paths.keys_path, reg)
    return profile


def duplicate_card(
    paths: AppPaths,
    profile_id: str,
    *,
    new_label: str = "",
    target_tool: str | None = None,
    key_fingerprint: str = "",
    preset_name: str = "",
    api_key: str | None = None,
) -> dict[str, Any]:
    """Duplicate a supplier card (CC Switch 'copy then edit name/key' workflow)."""
    providers, presets = load_catalog(paths.config_path)
    reg = load_registry(paths.keys_path)
    raw = next((p for p in reg["profiles"] if p["id"] == profile_id), None)
    if raw is None:
        raise KeysError(f"未找到供应商卡: {profile_id}")
    orig = _profile_from_dict(raw)
    tool = (target_tool or "").strip() or orig.tool
    provider_id = orig.provider
    prov = providers.get(provider_id)
    prov_disp = prov.display_name if prov else provider_id

    acct_map = {a["key_fingerprint"]: a for a in (reg.get("key_accounts") or [])}
    base_disp = _card_display_name(orig, acct_map)
    card_label = (new_label or "").strip() or f"{base_disp} 副本"

    preset_to_use = (preset_name or "").strip() or orig.preset
    tool_presets = presets.get(tool, {})
    ps = tool_presets.get(preset_to_use)
    if ps is None or ps.provider != provider_id:
        if preset_name:
            raise KeysError(f"{tool} 下没有属于 {provider_id} 的预设 {preset_to_use!r}，请另选预设")
        preset_to_use = _default_preset_for(tool, provider_id, presets)
        if not preset_to_use:
            raise KeysError(f"{tool} 下没有提供方 {prov_disp} 的可用预设")

    # Priority right after original within target tool
    existing_priorities = {int(p.get("priority", DEFAULT_PRIORITY)) for p in reg["profiles"] if p.get("tool") == tool}
    next_priority = orig.priority + 1 if orig.priority + 1 not in existing_priorities else None

    # Key binding: explicit api_key / key_fingerprint overrides, else share original's physical key slot
    key_fp = (key_fingerprint or "").strip()
    if not key_fp and api_key is None:
        orig_store = SecretStore(paths.secrets_path)
        oval = _get_secret(orig_store, orig.secret_name)
        key_fp = (_compute_fp(oval) if oval else orig.key_fingerprint) or orig.key_fingerprint
        card = create_card(
            paths,
            tool=tool,
            provider_id=provider_id,
            preset_name=preset_to_use,
            custom_name=card_label,
            key_fingerprint=key_fp,
            priority=next_priority,
            notes=orig.notes,
        )
    else:
        card = create_card(
            paths,
            tool=tool,
            provider_id=provider_id,
            preset_name=preset_to_use,
            custom_name=card_label,
            key_fingerprint=key_fp,
            api_key=api_key,
            priority=next_priority,
            notes=orig.notes,
        )
    # Verify card shares the original slot when binding by key_fp without custom slot
    return {
        "ok": True,
        "profile": {**card.to_dict(), "display_alias": card_label},
        "id": card.id,
        "message": f"已复制供应商卡为「{card_label}」（{card.tool}/{card.provider}/{card.preset}）",
    }


def distribute_key_to_tools(
    paths: AppPaths,
    *,
    key_fingerprint: str,
    tools: Sequence[str],
    presets: dict[str, str] | None = None,
    dry_run: bool = False,
    yes: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    """Distribute one vault KeyAccount to multiple Agents (1 -> N): ensure a card per tool and apply config."""
    from .specs import build_write_plan
    from .writer import apply_write_plan

    target_tools: list[str] = []
    for t in tools or []:
        if t not in TOOLS:
            raise KeysError(f"未知目标 Agent: {t!r}（可用: {', '.join(TOOLS)}）")
        if t not in target_tools:
            target_tools.append(t)
    if not target_tools:
        raise KeysError("请至少选择一个要分发到的 Agent")

    store = SecretStore(paths.secrets_path)
    reg = load_registry(paths.keys_path)
    reg = ensure_key_accounts(paths, reg=reg, store=store, save=not (dry_run or not yes))
    acc = _find_account(reg, key_fingerprint)
    if acc is None:
        raise KeysError(f"密钥库中未找到指纹 {key_fingerprint!r} 的主档")

    # Locate physical secret value from canonical slot or member card slots
    slot = acc["secret_name"]
    secret_val = _get_secret(store, slot)
    if not secret_val:
        for p in reg["profiles"]:
            if p.get("key_fingerprint") == acc["key_fingerprint"]:
                sv = _get_secret(store, p.get("secret_name") or default_secret_name(p["id"]))
                if sv:
                    secret_val = sv
                    break
    if not secret_val:
        raise KeysError(f"密钥主档「{acc['label']}」尚未录入密钥值，无法分发")

    providers, preset_catalog = load_catalog(paths.config_path)
    preset_map = presets or {}
    apply = bool(yes and not dry_run)

    # Build plan in memory first so dry-run never mutates keys.json
    planned: list[dict[str, Any]] = []
    for t in target_tools:
        explicit_preset = str(preset_map.get(t) or "").strip()
        t_cards = []
        for raw in reg["profiles"]:
            if raw.get("tool") != t:
                continue
            pv = _get_secret(store, raw.get("secret_name") or default_secret_name(raw["id"]))
            rfp = _compute_fp(pv) if pv else raw.get("key_fingerprint")
            if rfp == acc["key_fingerprint"]:
                t_cards.append(raw)
        t_cards.sort(key=lambda r: (0 if (explicit_preset and r.get("preset") == explicit_preset) else 1, int(r.get("priority", DEFAULT_PRIORITY)), str(r.get("id"))))

        if t_cards:
            chosen = t_cards[0]
            cid = str(chosen["id"])
            preset_to_use = explicit_preset or str(chosen.get("preset") or "")
            prov_id = str(chosen.get("provider") or acc.get("provider") or "")
            created_flag = False
        else:
            cid = ""
            prov_id = str(acc.get("provider") or "")
            if explicit_preset:
                ps_check = preset_catalog.get(t, {}).get(explicit_preset)
                if ps_check is not None:
                    prov_id = ps_check.provider
            preset_to_use = explicit_preset or _default_preset_for(t, prov_id, preset_catalog)
            created_flag = True

        ps = preset_catalog.get(t, {}).get(preset_to_use)
        prov_spec = providers.get(prov_id)
        if not preset_to_use or ps is None or prov_spec is None or ps.provider != prov_id:
            planned.append({
                "tool": t, "ok": False, "status": "unsupported", "preset": preset_to_use,
                "profile_id": cid if t_cards else "", "created": False,
                "external_modified": False,
                "message": f"{t} 下无匹配预设 {preset_to_use!r}（提供方 {prov_id}），未做任何修改",
            })
            continue

        if created_flag:
            existing_ids = {str(p.get("id")) for p in reg["profiles"]}
            cid = _generate_profile_id(t, prov_id, existing_ids)
        planned.append({
            "tool": t, "ok": True, "status": "planned", "preset": preset_to_use,
            "profile_id": cid, "created": created_flag, "provider_id": prov_id,
            "message": "",
        })

    results: list[dict[str, Any]] = []
    combined_diffs: list[str] = []
    if apply:
        failed_ids: set[int] = set()
        for entry in planned:
            if not entry.get("ok"):
                results.append(entry)
                failed_ids.add(id(entry))
                continue
            t = entry["tool"]
            if entry["created"]:
                card = create_card(
                    paths, tool=t, provider_id=entry["provider_id"],
                    preset_name=entry["preset"], key_fingerprint=acc["key_fingerprint"],
                    profile_id=entry["profile_id"],
                )
                entry["profile_id"] = card.id
            elif entry["tool"] in preset_map and preset_map[entry["tool"]]:
                p_raw = next((p for p in load_registry(paths.keys_path)["profiles"] if p["id"] == entry["profile_id"]), None)
                if p_raw and p_raw.get("preset") != entry["preset"]:
                    try:
                        update_profile(paths, entry["profile_id"], preset=entry["preset"])
                    except KeysError as exc:
                        entry["ok"] = False
                        entry["status"] = "error"
                        entry["message"] = str(exc)
                        entry["external_modified"] = False
                        entry["errors"] = [str(exc)]
                        results.append(entry)
                        failed_ids.add(id(entry))
                        continue

        for entry in planned:
            if id(entry) in failed_ids:
                continue
            t = entry["tool"]
            wr = use_profile(paths, entry["profile_id"], dry_run=False, yes=True, force=force)
            st = "applied" if wr.get("applied") else ("unchanged" if wr.get("ok") and not wr.get("changed") else ("planned" if wr.get("ok") else "error"))
            if wr.get("diff"):
                combined_diffs.append(f"# {t}\n{str(wr['diff']).rstrip()}")
            results.append({
                **entry,
                "ok": bool(wr.get("ok")),
                "status": st if wr.get("ok") else "error",
                "message": wr.get("message") or ("切换完成" if wr.get("ok") else "切换失败"),
                "errors": wr.get("errors") or [],
                "external_modified": bool(wr.get("external_modified")),
            })
    else:
        # Read-only preview: build plans directly without persisting new cards
        for entry in planned:
            if not entry.get("ok"):
                results.append(entry)
                continue
            t = entry["tool"]
            ps = preset_catalog[t][entry["preset"]]
            prov_spec = providers[entry["provider_id"]]
            try:
                plan = build_write_plan(t, paths.config_for(t), ps, prov_spec, providers, store, secret_override=secret_val)
                wr = apply_write_plan(paths, plan, dry_run=True, yes=False)
                if wr.diff:
                    combined_diffs.append(f"# {t}\n{wr.diff.rstrip()}")
                results.append({
                    **entry, "ok": True, "status": "planned",
                    "diff": wr.diff, "external_modified": bool(wr.external_modified),
                    "message": ("将新建供应商卡并应用" if entry["created"] else f"复用卡 {entry['profile_id']} 切换"),
                })
            except Exception as exc:
                results.append({
                    **entry, "ok": False, "status": "error", "external_modified": False,
                    "message": redact_text(str(exc), [secret_val]),
                })

    any_err = any(not r.get("ok") for r in results)
    ext_mod = any(r.get("external_modified") for r in results)
    return {
        "ok": not any_err,
        "dry_run": not apply,
        "applied": apply and not any_err,
        "key_fingerprint": acc["key_fingerprint"],
        "key_label": acc["label"],
        "secret_masked": mask_secret(secret_val),
        "external_modified": ext_mod,
        "results": results,
        "diff": "\n\n".join(combined_diffs),
        "message": (
            f"已把密钥「{acc['label']}」（{mask_secret(secret_val)}）分发/应用到 {len(results) - sum(1 for r in results if not r.get('ok'))}/{len(results)} 个 Agent"
            if apply
            else f"预演：把密钥「{acc['label']}」（{mask_secret(secret_val)}）分发到 {', '.join(target_tools)}（确认后自动建卡/更新并备份写入）"
        ),
    }


def ensure_profile_for_synced_key(
    paths: AppPaths,
    *,
    tool: str,
    provider_id: str,
    preset_name: str,
    api_key: str,
    alias_hint: str = "",
    notes_hint: str = "",
) -> dict[str, Any]:
    """After cross-Agent sync, link the target Agent to this physical key in N:N form.

    - Ensures a KeyAccount exists for `key_fingerprint` (canonical DPAPI slot);
    - Reuses an existing card of the same `(tool, fp)` WITHOUT overwriting its preset, alias or custom_name;
    - Creates a card named after the master account (custom_name='') only when this Agent has no card for this key yet.
    """
    cleaned_key = strip_secret_transport_prefix(api_key or "").strip()
    fp = _compute_fp(cleaned_key)
    if not cleaned_key or not fp or tool not in TOOLS:
        return {"profile_id": "", "created": False, "key_fingerprint": fp, "secret_name": ""}

    providers, presets = load_catalog(paths.config_path)
    store = SecretStore(paths.secrets_path)
    reg = load_registry(paths.keys_path)
    reg = ensure_key_accounts(paths, reg=reg, store=store, save=True)
    acc = _find_account(reg, fp)
    now = _now_iso()

    if acc is None:
        base_label = (alias_hint or "").strip() or (providers[provider_id].display_name if provider_id in providers else "Key")
        base_label = _clean_base_alias(base_label, tool) or base_label
        slot = default_secret_name(f"acct-{fp[:12]}")
        store.set(slot, cleaned_key)
        acc = {
            "key_fingerprint": fp,
            "label": base_label[:60],
            "provider": provider_id,
            "secret_name": slot,
            "notes": "",
            "sort_index": len(reg["key_accounts"]) * 10,
            "created_at": now,
            "updated_at": now,
        }
        reg["key_accounts"].append(acc)
    else:
        slot = acc["secret_name"]
        if not _get_secret(store, slot):
            store.set(slot, cleaned_key)
        if not acc.get("provider") and provider_id:
            acc["provider"] = provider_id

    # Find existing card for (tool, fp)
    matching_cards: list[dict[str, Any]] = []
    for raw in reg["profiles"]:
        if raw.get("tool") != tool:
            continue
        sv = _get_secret(store, raw.get("secret_name") or default_secret_name(raw["id"]))
        rfp = _compute_fp(sv) if sv else str(raw.get("key_fingerprint") or "")
        if rfp == fp:
            matching_cards.append(raw)

    if matching_cards:
        matching_cards.sort(key=lambda r: (0 if r.get("enabled", True) else 1, int(r.get("priority", DEFAULT_PRIORITY)), str(r.get("id"))))
        target = matching_cards[0]
        changed = False
        # Re-point card to canonical vault slot (same physical key value) so slots stay unified, but keep preset/alias untouched
        if target.get("secret_name") != slot:
            target["secret_name"] = slot
            changed = True
        if target.get("key_fingerprint") != fp:
            target["key_fingerprint"] = fp
            changed = True
        if changed:
            target["updated_at"] = now
            save_registry(paths.keys_path, reg)
        return {"profile_id": target["id"], "created": False, "key_fingerprint": fp, "secret_name": slot}

    # No card for this key on this Agent yet -> create one bound to vault master
    resolved_preset = (preset_name or "").strip()
    ps = presets.get(tool, {}).get(resolved_preset)
    if ps is None or ps.provider != provider_id:
        resolved_preset = _default_preset_for(tool, provider_id, presets)
    if not resolved_preset:
        return {"profile_id": "", "created": False, "key_fingerprint": fp, "secret_name": slot}
    existing_ids = {str(p.get("id")) for p in reg["profiles"]}
    cid = _generate_profile_id(tool, provider_id, existing_ids)
    tool_count = sum(1 for p in reg["profiles"] if p.get("tool") == tool)
    profile = KeyProfile(
        id=cid,
        alias=acc["label"],
        tool=tool,
        provider=provider_id,
        preset=resolved_preset,
        priority=10 + tool_count * 10,
        enabled=True,
        notes=notes_hint or f"绑定密钥库主档「{acc['label']}」",
        secret_name=slot,
        created_at=now,
        updated_at=now,
        key_fingerprint=fp,
        aliases=[],
        usage_tools=[tool],
        custom_name="",
    )
    reg["profiles"].append(profile.to_dict())
    save_registry(paths.keys_path, reg)
    return {"profile_id": profile.id, "created": True, "key_fingerprint": fp, "secret_name": slot}


def build_key_lineage(
    paths: AppPaths,
    *,
    fingerprint: str | None = None,
    tool: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
) -> dict[str, Any]:
    """Read-only `key -> Agent -> model` lineage combining registry, history.jsonl and usage.db.

    - Strict agent usage comes from `usage_events.key_fingerprint` backfilled via switch intervals;
    - Where no strict rows exist yet, falls back to current active state / history models / same-Agent
      usage (explicitly tagged `attribution='inferred'`) so historical usage is still visible.
    """
    import sqlite3

    from .writer import iter_key_switch_history

    providers, _presets = load_catalog(paths.config_path)
    store = SecretStore(paths.secrets_path)
    reg = load_registry(paths.keys_path)
    reg = ensure_key_accounts(paths, reg=reg, store=store, save=False)
    acct_label_by_fp = {str(a.get("key_fingerprint") or ""): str(a.get("label") or "") for a in (reg.get("key_accounts") or [])}
    profiles = _sorted_profiles(reg, include_disabled=True)
    current_fp_by_tool: dict[str, str] = {}
    current_model_by_tool: dict[str, str] = {}
    for t in TOOLS:
        st = _current_state(paths, t, providers, _presets, store, profiles)
        current_fp_by_tool[t] = str(st.get("key_fingerprint") or "") or key_fingerprint(st.get("_raw_token"))
        current_model_by_tool[t] = strip_context_suffix(str(st.get("primary_model") or ""))

    history_events = iter_key_switch_history(paths)
    hist_by_fp: dict[str, list[dict[str, Any]]] = {}
    for ev in history_events:
        hist_by_fp.setdefault(ev["key_fingerprint"], []).append(ev)

    # Read usage.db read-only so `keys lineage` never mutates state
    strict_rows: list[sqlite3.Row] = []
    tool_model_rows: list[sqlite3.Row] = []
    known_db_fps: set[str] = set()
    usage_has_fp_col = False
    if paths.usage_db_path.exists():
        uri = paths.usage_db_path.resolve().as_uri() + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=15.0)
        conn.row_factory = sqlite3.Row
        try:
            ev_cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(usage_events)")}
            usage_has_fp_col = "key_fingerprint" in ev_cols
            clauses: list[str] = []
            params: list[Any] = []
            if date_from:
                clauses.append("local_date >= ?")
                params.append(date_from)
            if date_to:
                clauses.append("local_date <= ?")
                params.append(date_to)
            where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
            tok_expr = "(input_tokens + output_tokens + cache_read_tokens + cache_write_tokens)"
            tool_model_rows = conn.execute(
                f"""
                SELECT tool, model, COUNT(*) AS events, SUM({tok_expr}) AS total_tokens,
                       MIN(local_date) AS first_day, MAX(local_date) AS last_day
                FROM usage_events {where_sql}
                GROUP BY tool, model
                ORDER BY total_tokens DESC
                """,
                tuple(params),
            ).fetchall()
            if usage_has_fp_col:
                fp_clauses = list(clauses) + ["key_fingerprint != ''"]
                strict_rows = conn.execute(
                    f"""
                    SELECT key_fingerprint, tool, model, COUNT(*) AS events, SUM({tok_expr}) AS total_tokens,
                           MIN(local_date) AS first_day, MAX(local_date) AS last_day
                    FROM usage_events WHERE {' AND '.join(fp_clauses)}
                    GROUP BY key_fingerprint, tool, model
                    """,
                    tuple(params),
                ).fetchall()
                for r in strict_rows:
                    known_db_fps.add(str(r["key_fingerprint"]))
        except sqlite3.Error:
            pass
        finally:
            conn.close()

    strict_by_fp: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for r in strict_rows:
        fp = str(r["key_fingerprint"])
        t = str(r["tool"])
        strict_by_fp.setdefault(fp, {}).setdefault(t, []).append(
            {
                "model": str(r["model"]),
                "events": int(r["events"]),
                "total_tokens": int(r["total_tokens"] or 0),
                "first_day": r["first_day"],
                "last_day": r["last_day"],
                "attribution": "strict",
            }
        )

    tool_models: dict[str, list[dict[str, Any]]] = {}
    for r in tool_model_rows:
        t = str(r["tool"])
        tool_models.setdefault(t, []).append(
            {
                "model": str(r["model"]),
                "events": int(r["events"]),
                "total_tokens": int(r["total_tokens"] or 0),
                "first_day": r["first_day"],
                "last_day": r["last_day"],
            }
        )

    # Collect metadata per fingerprint from profiles
    meta_by_fp: dict[str, dict[str, Any]] = {}

    def _ensure_meta(fp: str) -> dict[str, Any]:
        if fp not in meta_by_fp:
            meta_by_fp[fp] = {
                "profile_ids": [],
                "profile_tools": [],
                "profile_models": {},
                "aliases": [],
                "providers": [],
                "provider_names": [],
                "secret_masked": "未设置",
                "has_secret": False,
            }
        return meta_by_fp[fp]

    for p in profiles:
        sval = _get_secret(store, p.secret_name)
        fp = (key_fingerprint(sval) if sval else "") or p.key_fingerprint
        if not fp:
            continue
        m = _ensure_meta(fp)
        m["profile_ids"].append(p.id)
        if p.tool not in m["profile_tools"]:
            m["profile_tools"].append(p.tool)
        for ut in p.usage_tools or []:
            if ut not in m["profile_tools"]:
                m["profile_tools"].append(ut)
        if p.alias not in m["aliases"]:
            m["aliases"].append(p.alias)
        for a in p.aliases or []:
            if a not in m["aliases"]:
                m["aliases"].append(a)
        if p.provider not in m["providers"]:
            m["providers"].append(p.provider)
        pname = providers[p.provider].display_name if p.provider in providers else p.provider
        if pname and pname not in m["provider_names"]:
            m["provider_names"].append(pname)
        ps = _presets.get(p.tool, {}).get(p.preset)
        if ps is not None and ps.model:
            m["profile_models"].setdefault(p.tool, []).append(strip_context_suffix(ps.model))
        if sval and not m["has_secret"]:
            m["secret_masked"] = mask_secret(sval)
            m["has_secret"] = True

    for ev in history_events:
        fp = ev["key_fingerprint"]
        m = _ensure_meta(fp)
        if ev["provider"] and ev["provider"] not in m["providers"]:
            m["providers"].append(ev["provider"])
            pname = providers[ev["provider"]].display_name if ev["provider"] in providers else ev["provider"]
            if pname and pname not in m["provider_names"]:
                m["provider_names"].append(pname)
        m.setdefault("history_models", {}).setdefault(ev["tool"], [])
        hm = strip_context_suffix(ev["model"])
        if hm and hm not in m["history_models"][ev["tool"]]:
            m["history_models"][ev["tool"]].append(hm)

    all_fps = sorted(set(meta_by_fp.keys()) | set(hist_by_fp.keys()) | known_db_fps)
    items: list[dict[str, Any]] = []
    fp_filter = (fingerprint or "").strip().lower()
    for fp in all_fps:
        if fp_filter and not (fp.lower() == fp_filter or (len(fp_filter) >= 4 and fp.lower().startswith(fp_filter))):
            continue
        m = meta_by_fp.get(fp) or {
            "profile_ids": [], "profile_tools": [], "profile_models": {},
            "aliases": [], "providers": [], "provider_names": [],
            "secret_masked": "未设置（未归档）", "has_secret": False,
        }
        strict_agents = strict_by_fp.get(fp, {})
        active_tools = [t for t in TOOLS if current_fp_by_tool.get(t) == fp]
        f_history = hist_by_fp.get(fp, [])
        history_tools = {e["tool"] for e in f_history}
        candidate_tools = set(m["profile_tools"]) | set(active_tools) | set(strict_agents.keys()) | history_tools
        if tool:
            candidate_tools &= {tool}

        agents: list[dict[str, Any]] = []
        strict_events_total = 0
        strict_tokens_total = 0
        for t in TOOLS:
            if t not in candidate_tools:
                continue
            s_models = strict_agents.get(t, [])
            if s_models:
                s_models_sorted = sorted(s_models, key=lambda x: (-x["total_tokens"], x["model"]))
                ev_cnt = sum(x["events"] for x in s_models_sorted)
                tok_cnt = sum(x["total_tokens"] for x in s_models_sorted)
                strict_events_total += ev_cnt
                strict_tokens_total += tok_cnt
                first_days = [x["first_day"] for x in s_models_sorted if x.get("first_day")]
                last_days = [x["last_day"] for x in s_models_sorted if x.get("last_day")]
                agents.append({
                    "tool": t,
                    "is_active": t in active_tools,
                    "attribution": "strict",
                    "events": ev_cnt,
                    "total_tokens": tok_cnt,
                    "first_day": min(first_days) if first_days else "",
                    "last_day": max(last_days) if last_days else "",
                    "models": s_models_sorted,
                    "note": "",
                })
                continue

            # Fallback: inferred from same-tool usage / current active / history / declared presets
            fallback_models: list[dict[str, Any]] = []
            if t in active_tools:
                cur_m = current_model_by_tool.get(t) or ""
                if cur_m:
                    cur_usage = next((x for x in tool_models.get(t, []) if x["model"].lower() == cur_m.lower()), None)
                    if cur_usage:
                        fallback_models.append({**cur_usage, "attribution": "inferred"})
                    else:
                        fallback_models.append({"model": cur_m, "events": 0, "total_tokens": 0, "first_day": "", "last_day": "", "attribution": "current"})
                # Include other models seen for this tool (may have been used by this key historically)
                for x in tool_models.get(t, [])[:6]:
                    if not any(f["model"].lower() == x["model"].lower() for f in fallback_models):
                        fallback_models.append({**x, "attribution": "inferred"})
            elif m["profile_models"].get(t) or m.get("history_models", {}).get(t):
                # For declared tools, show declared preset model + top same-tool usage models
                hm_list = m.get("history_models", {}).get(t, [])
                for hm in hm_list:
                    if not any(f["model"].lower() == hm.lower() for f in fallback_models):
                        fb = next((x for x in tool_models.get(t, []) if x["model"].lower() == hm.lower()), None)
                        fallback_models.append({**(fb or {"model": hm, "events": 0, "total_tokens": 0, "first_day": "", "last_day": ""}), "attribution": "inferred" if fb else "history"})
                for pm in m["profile_models"].get(t, []):
                    if not any(f["model"].lower() == pm.lower() for f in fallback_models):
                        fb = next((x for x in tool_models.get(t, []) if x["model"].lower() == pm.lower()), None)
                        fallback_models.append({**(fb or {"model": pm, "events": 0, "total_tokens": 0, "first_day": "", "last_day": ""}), "attribution": "inferred" if fb else "declared"})
            if not fallback_models and history_tools:
                for hm in m.get("history_models", {}).get(t, []):
                    fallback_models.append({"model": hm, "events": 0, "total_tokens": 0, "first_day": "", "last_day": "", "attribution": "history"})

            attrib_label = "inferred" if fallback_models else ("active" if t in active_tools else "declared")
            ev_sum = sum(x["events"] for x in fallback_models if x.get("attribution") == "inferred")
            tok_sum = sum(x["total_tokens"] for x in fallback_models if x.get("attribution") == "inferred")
            days1 = [x["first_day"] for x in fallback_models if x.get("first_day")]
            days2 = [x["last_day"] for x in fallback_models if x.get("last_day")]
            agents.append({
                "tool": t,
                "is_active": t in active_tools,
                "attribution": attrib_label,
                "events": ev_sum,
                "total_tokens": tok_sum,
                "first_day": min(days1) if days1 else "",
                "last_day": max(days2) if days2 else "",
                "models": fallback_models,
                "note": "同 Agent 用量/声明推断（尚未有严格密钥归因记录）" if attrib_label == "inferred" else "",
            })

        if tool and not agents:
            continue
        first_sort_tool = next((t for t in TOOLS if t in candidate_tools), "zzzz")
        items.append({
            "key_fingerprint": fp,
            "label": acct_label_by_fp.get(fp, ""),
            "secret_masked": m["secret_masked"],
            "has_secret": m["has_secret"],
            "profile_ids": m["profile_ids"],
            "aliases": m["aliases"] or m["profile_ids"],
            "providers": m["providers"],
            "provider_names": m["provider_names"],
            "tools": [t for t in TOOLS if t in m["profile_tools"]],
            "active_tools": active_tools,
            "shared_count": len(m["profile_ids"]),
            "switch_count": len(f_history),
            "last_switched_at": max((e["ts_utc"] for e in f_history), default=""),
            "strict_events": strict_events_total,
            "strict_total_tokens": strict_tokens_total,
            "sort_tool": first_sort_tool,
            "agents": agents,
        })
    items.sort(key=lambda it: (it["sort_tool"], it["key_fingerprint"]))
    for it in items:
        it.pop("sort_tool", None)
    return {
        "ok": True,
        "count": len(items),
        "usage_has_key_column": usage_has_fp_col,
        "items": items,
    }
