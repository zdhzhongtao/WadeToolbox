"""Consolidated overview for the AI CLI console workbench: agents, keys, catalog, backups, and usage."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

from .creds import CredsHealthError, health_report
from .keys import build_key_lineage, list_profiles
from .paths import AppPaths
from .providers import BUILTIN_PRESETS, load_catalog, provider_base_url, strip_context_suffix
from .secrets import SecretStore
from .specs import TOOLS, list_agent_specs, read_status
from .usage.pricetable import load_price_table
from .usage.store import UsageStore
from .writer import list_backups


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _empty_day(day: str, *, has_prices: bool = False) -> dict[str, Any]:
    return {
        "key": day,
        "date": day,
        "events": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "cache_read_tokens": 0,
        "cache_write_tokens": 0,
        "total_tokens": 0,
        "cache_hit_rate": 0.0,
        "cost": 0.0 if has_prices else None,
        "cost_label": "¥0.0000" if has_prices else "未配置价格",
        "unpriced_models": [],
    }


def _match_preset(
    tool: str,
    status_dict: dict[str, Any],
    cur_key_info: dict[str, Any],
    presets_for_tool: dict[str, Any],
    providers: dict[str, Any],
) -> str | None:
    model = str(status_dict.get("primary_model") or "").strip()
    if not model or model == "-":
        return None
    norm_model = strip_context_suffix(model).lower()
    raw_provider = str(status_dict.get("provider") or "").strip()
    # Try matching by provider id, display name, or exact alias/model
    exact_matches: list[str] = []
    model_only_matches: list[str] = []
    for pname, ps in presets_for_tool.items():
        if ps.clear_env:
            continue
        ps_norm = strip_context_suffix(ps.model).lower()
        ps_alias = strip_context_suffix(ps.alias or "").lower()
        if norm_model not in (ps_norm, ps_alias):
            continue
        model_only_matches.append(pname)
        p_spec = providers.get(ps.provider)
        provider_matches = {
            ps.provider.lower(),
            (p_spec.display_name.lower() if p_spec else ""),
            (p_spec.codex_provider_id.lower() if (p_spec and p_spec.codex_provider_id) else ""),
            (p_spec.kimi_provider_id.lower() if (p_spec and p_spec.kimi_provider_id) else ""),
            (p_spec.opencode_provider_id.lower() if (p_spec and p_spec.opencode_provider_id) else ""),
            (p_spec.copilot_provider_id.lower() if (p_spec and p_spec.copilot_provider_id) else ""),
            (p_spec.dsh_provider_id.lower() if (p_spec and p_spec.dsh_provider_id) else ""),
        }
        if raw_provider.lower() in provider_matches:
            exact_matches.append(pname)

    if len(exact_matches) == 1:
        return exact_matches[0]
    if exact_matches:
        matched_pid = cur_key_info.get("matched_profile_id")
        if matched_pid:
            for pname in exact_matches:
                if pname == cur_key_info.get("preset"):
                    return pname
        return exact_matches[0]
    if len(model_only_matches) == 1:
        return model_only_matches[0]
    return None


def build_overview(paths: AppPaths, *, days: int = 14, sync: bool = True) -> dict[str, Any]:
    days = max(1, min(int(days), 90))
    providers, presets = load_catalog(paths.config_path)
    secret_store = SecretStore(paths.secrets_path)
    keys_report = list_profiles(paths)
    keys_report["lineage"] = build_key_lineage(paths).get("items", [])
    current_keys = keys_report.get("current") or {}

    statuses: list[dict[str, Any]] = []
    for t in TOOLS:
        st_dict = read_status(t, paths.config_for(t), providers, secret_store=secret_store).to_dict()
        cur_info = current_keys.get(t) or {}
        st_dict["matched_preset"] = _match_preset(t, st_dict, cur_info, presets.get(t, {}), providers)
        st_dict["matched_profile_id"] = cur_info.get("matched_profile_id")
        st_dict["matched_profile_alias"] = cur_info.get("matched_profile_alias")
        statuses.append(st_dict)

    try:
        creds_info = health_report(paths.creds_path)
    except CredsHealthError as exc:
        creds_info = {
            "path": str(paths.creds_path),
            "exists": paths.creds_path.exists(),
            "items": [],
            "expired": [],
            "expiring": [],
            "invalid": [],
            "alerts": [f"[凭据登记] 读取失败: {exc}"],
            "ok": False,
            "error": str(exc),
        }

    catalog_providers = [
        {
            "id": p.id,
            "display_name": p.display_name,
            "env_key": p.env_key or "",
            "official": bool(p.official),
            "native_1m": bool(p.native_1m),
            "has_models_url": bool(p.models_url),
            "supported_tools": [t for t in TOOLS if provider_base_url(p, t) or (p.official and t == "claude")],
        }
        for p in providers.values()
    ]
    catalog_presets: dict[str, list[dict[str, Any]]] = {}
    for t in TOOLS:
        builtins = BUILTIN_PRESETS.get(t, {})
        items: list[dict[str, Any]] = []
        for ps in sorted(presets.get(t, {}).values(), key=lambda x: (x.provider, x.name)):
            p_spec = providers.get(ps.provider)
            items.append(
                {
                    "name": ps.name,
                    "provider": ps.provider,
                    "provider_name": p_spec.display_name if p_spec else ps.provider,
                    "model": ps.model,
                    "is_1m": bool(ps.is_1m),
                    "description": ps.description,
                    "is_builtin": ps.name in builtins,
                }
            )
        catalog_presets[t] = items

    backups_map: dict[str, list[dict[str, Any]]] = {}
    for t in TOOLS:
        backups_map[t] = [
            {"backup_id": b.backup_id, "size": b.size}
            for b in list_backups(paths, t)[:10]
        ]

    today = date.today()
    date_from = (today - timedelta(days=days - 1)).isoformat()
    date_to = today.isoformat()
    price_table = load_price_table(paths.config_path)
    has_prices = bool(price_table.prices)

    sync_info: dict[str, Any] | None = None
    with UsageStore(paths.usage_db_path) as store:
        if sync:
            stats = store.sync(paths)
            sync_info = {
                "files_scanned": stats.files_scanned,
                "files_skipped": stats.files_skipped,
                "files_reset": stats.files_reset,
                "files_removed": stats.files_removed,
                "events_seen": stats.events_seen,
                "attributed_events": getattr(stats, "attributed_events", 0),
                "errors": stats.errors or [],
            }
        day_summary = store.query_summary(
            group_by="day",
            date_from=date_from,
            date_to=date_to,
            price_table=price_table,
        )
        tool_summary = store.query_summary(
            group_by="tool",
            date_from=date_from,
            date_to=date_to,
            price_table=price_table,
        )
        model_summary = store.query_summary(
            group_by="model",
            date_from=date_from,
            date_to=date_to,
            price_table=price_table,
        )
        project_summary = store.query_summary(
            group_by="project",
            date_from=date_from,
            date_to=date_to,
            price_table=price_table,
        )

    by_day = {str(r["key"]): r for r in day_summary["rows"]}
    filled_days: list[dict[str, Any]] = []
    for offset in range(days - 1, -1, -1):
        day_str = (today - timedelta(days=offset)).isoformat()
        row = by_day.get(day_str)
        if row is None:
            filled_days.append(_empty_day(day_str, has_prices=has_prices))
        else:
            filled_days.append({**row, "date": day_str})
    today_row = next((d for d in filled_days if d["date"] == date_to), None) or _empty_day(date_to, has_prices=has_prices)

    workbench_tab = ""
    try:
        import json as _json
        if paths.state_path.exists():
            workbench_tab = str(_json.loads(paths.state_path.read_text(encoding="utf-8")).get("workbench_tab") or "")
    except Exception:
        workbench_tab = ""

    return {
        "ok": True,
        "workbench_tab": workbench_tab,
        "generated_at": _now_iso(),
        "today": date_to,
        "days": days,
        "date_from": date_from,
        "date_to": date_to,
        "agents": list_agent_specs(),
        "tools": statuses,
        "catalog": {
            "providers": catalog_providers,
            "presets": catalog_presets,
        },
        "backups": backups_map,
        "keys": keys_report,
        "creds": creds_info,
        "usage": {
            "days": filled_days,
            "today": today_row,
            "range_totals": day_summary["totals"],
            "by_tool": tool_summary["rows"],
            "by_model": model_summary["rows"],
            "by_project": project_summary["rows"],
            "unpriced_models": day_summary["totals"].get("unpriced_models", []),
            "unrecognized_lines": day_summary.get("unrecognized_lines", 0),
            "sync": sync_info,
        },
    }
