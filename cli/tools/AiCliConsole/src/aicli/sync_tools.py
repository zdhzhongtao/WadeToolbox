"""Cross-Agent model/provider mirror sync (`sync-from`) and official default login reset (`reset`).

All writes go through `build_write_plan` -> `apply_write_plan` (atomic backup, masked unified diff,
readback verification, automatic rollback on error, and external-modification `--force` guard).
"""

from __future__ import annotations

from typing import Any, Sequence

from .format import redact_text
from .keys import resolve_provider_secret
from .models_sync import add_custom_model, build_preset_entry
from .paths import AppPaths
from .providers import PresetSpec, ProviderSpec, load_catalog, provider_base_url, strip_context_suffix
from .secrets import SecretStore
from .specs import TOOLS, build_write_plan, extract_probe_target, read_status
from .writer import apply_write_plan


def _find_matching_preset(
    tool: str,
    provider: ProviderSpec,
    base_model: str,
    *,
    prefer_1m: bool,
    presets_for_tool: dict[str, PresetSpec],
) -> tuple[PresetSpec, bool]:
    """Return `(preset_spec, synthesized)` matching `(tool, provider, base_model)`.

    Reuses an existing preset when present; otherwise synthesizes a guardrail-validated preset.
    """
    norm_target = base_model.lower()
    matches = [
        ps for ps in presets_for_tool.values()
        if not ps.clear_env
        and ps.provider == provider.id
        and strip_context_suffix(ps.model).lower() == norm_target
    ]
    if matches:
        if tool == "claude":
            exact_1m = next((ps for ps in matches if bool(ps.is_1m) == bool(prefer_1m)), None)
            if exact_1m is not None:
                return exact_1m, False
        matches.sort(key=lambda ps: ps.name)
        return matches[0], False

    is_1m = bool(prefer_1m and tool == "claude")
    preset_name, entry = build_preset_entry(tool, provider, base_model, is_1m=is_1m)
    spec = PresetSpec(
        tool=tool,
        name=preset_name,
        provider=provider.id,
        model=str(entry["model"]),
        description=str(entry.get("description") or ""),
        opus_model=entry.get("opus_model"),
        sonnet_model=entry.get("sonnet_model"),
        haiku_model=entry.get("haiku_model"),
        subagent_model=entry.get("subagent_model"),
        effort_level=entry.get("effort_level"),
        compact_window=entry.get("compact_window"),
        is_1m=bool(entry.get("is_1m", False)),
        reasoning_effort=entry.get("reasoning_effort"),
        alias=entry.get("alias"),
        max_context_size=entry.get("max_context_size"),
        max_output_size=entry.get("max_output_size"),
    )
    return spec, True


def sync_from_agent(
    paths: AppPaths,
    source_tool: str = "claude",
    *,
    targets: Sequence[str] | None = None,
    include_unconfigured: bool = False,
    dry_run: bool = False,
    yes: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    """Mirror `source_tool`'s current provider, model, and API key to all other supported Agents."""
    if source_tool not in TOOLS:
        return {"ok": False, "error": f"未知基准工具: {source_tool}（可用: {', '.join(TOOLS)}）", "results": []}

    explicit_targets = bool(targets)
    if targets is not None:
        bad = [t for t in targets if t not in TOOLS]
        if bad:
            return {"ok": False, "error": f"未知目标工具: {', '.join(bad)}（可用: {', '.join(TOOLS)}）", "results": []}
        target_tools = [t for t in dict.fromkeys(targets) if t != source_tool]
    else:
        target_tools = [t for t in TOOLS if t != source_tool]

    providers, presets = load_catalog(paths.config_path)
    store = SecretStore(paths.secrets_path)
    secret_values = list(store.all_values())

    src_status = read_status(source_tool, paths.config_for(source_tool), providers, secret_store=store)
    if not src_status.exists:
        return {
            "ok": False,
            "source": source_tool,
            "error": f"基准工具 {source_tool} 尚未配置（找不到配置文件: {src_status.config_path}）",
            "results": [],
        }
    if not src_status.parseable:
        return {
            "ok": False,
            "source": source_tool,
            "error": f"基准工具 {source_tool} 配置解析失败: {src_status.error}",
            "results": [],
        }

    try:
        probe_info = extract_probe_target(source_tool, paths.config_for(source_tool), providers, store)
    except Exception as exc:
        return {
            "ok": False,
            "source": source_tool,
            "error": redact_text(f"读取基准工具 {source_tool} 失败: {exc}", secret_values),
            "results": [],
        }

    source_provider: ProviderSpec | None = probe_info.get("provider")
    raw_model = str(probe_info.get("model") or "").strip()
    source_api_key = str(probe_info.get("api_key") or "").strip()
    if source_api_key:
        secret_values.append(source_api_key)

    if source_provider is None and not raw_model:
        return {
            "ok": False,
            "source": source_tool,
            "error": f"基准工具 {source_tool} 当前为官方默认登录状态（未配置自定义提供方/模型）；如需重置其他工具请使用「重置回默认登录账号」",
            "results": [],
        }
    if source_provider is None:
        return {
            "ok": False,
            "source": source_tool,
            "error": f"基准工具 {source_tool} 使用的端点不属于已知提供方，无法自动映射协议地址到其他 Agent",
            "results": [],
        }
    if not raw_model:
        return {
            "ok": False,
            "source": source_tool,
            "error": f"基准工具 {source_tool} 未配置当前模型",
            "results": [],
        }

    base_model = strip_context_suffix(raw_model)
    source_is_1m = raw_model.endswith("[1m]") or bool(source_provider.native_1m)
    if not source_api_key:
        fallback_key, _src = resolve_provider_secret(paths, source_provider, tool=source_tool, secret_store=store)
        source_api_key = fallback_key or ""
        if source_api_key:
            secret_values.append(source_api_key)

    apply = bool(yes and not dry_run)
    results: list[dict[str, Any]] = []
    combined_diffs: list[str] = []
    all_errors: list[str] = []
    any_error = False
    any_external_modified = False
    synced_count = 0

    for t in target_tools:
        if not provider_base_url(source_provider, t):
            results.append(
                {
                    "tool": t,
                    "status": "unsupported",
                    "preset": None,
                    "model": base_model,
                    "message": f"提供方 {source_provider.display_name} 暂不支持 {t}",
                }
            )
            continue

        cfg_path = paths.config_for(t)
        if not explicit_targets and not include_unconfigured and not cfg_path.exists():
            results.append(
                {
                    "tool": t,
                    "status": "skipped_unconfigured",
                    "preset": None,
                    "model": base_model,
                    "message": "未检测到配置文件（如需初始化请勾选「含未配置工具」）",
                }
            )
            continue

        try:
            target_preset, synthesized = _find_matching_preset(
                t,
                source_provider,
                base_model,
                prefer_1m=source_is_1m,
                presets_for_tool=presets.get(t, {}),
            )
            plan = build_write_plan(
                t,
                cfg_path,
                target_preset,
                source_provider,
                providers,
                store,
                secret_override=source_api_key or None,
            )
        except Exception as exc:
            safe_err = redact_text(str(exc), secret_values)
            results.append(
                {
                    "tool": t,
                    "status": "error",
                    "preset": None,
                    "model": base_model,
                    "message": safe_err,
                    "errors": [safe_err],
                }
            )
            all_errors.append(f"{t}: {safe_err}")
            any_error = True
            continue

        write = apply_write_plan(paths, plan, yes=apply, dry_run=not apply, force=force)
        write_dict = write.to_dict()
        if write.diff:
            combined_diffs.append(f"# {t}\n{write.diff.rstrip()}")

        if not apply:
            status = "planned" if write.changed else "unchanged"
            msg = (
                f"预演：将覆盖为 {source_provider.display_name} / {target_preset.model}（预设 {target_preset.name}{'，将自动新建' if synthesized else ''}）"
                if write.changed
                else f"已是相同配置（{source_provider.display_name} / {target_preset.model}）"
            )
            if write.external_modified:
                any_external_modified = True
                msg += "；检测到外部修改，强制覆盖需加 --force"
            results.append(
                {
                    "tool": t,
                    "status": status,
                    "preset": target_preset.name,
                    "model": target_preset.model,
                    "synthesized": synthesized,
                    "external_modified": write.external_modified,
                    "message": msg,
                    "write": write_dict,
                }
            )
            continue

        if write.ok and write.applied:
            if synthesized:
                try:
                    add_custom_model(
                        paths,
                        tool=t,
                        provider_id=source_provider.id,
                        model=base_model,
                        name=target_preset.name,
                        description=target_preset.description,
                        is_1m=bool(target_preset.is_1m),
                    )
                except Exception:
                    pass
            synced_count += 1
            results.append(
                {
                    "tool": t,
                    "status": "synced",
                    "preset": target_preset.name,
                    "model": target_preset.model,
                    "synthesized": synthesized,
                    "message": f"已同步为 {source_provider.display_name} / {target_preset.model}",
                    "write": write_dict,
                }
            )
        elif write.ok and not write.changed:
            results.append(
                {
                    "tool": t,
                    "status": "unchanged",
                    "preset": target_preset.name,
                    "model": target_preset.model,
                    "message": f"已是相同配置（{source_provider.display_name} / {target_preset.model}）",
                    "write": write_dict,
                }
            )
        else:
            safe_errs = [redact_text(e, secret_values) for e in write.errors]
            safe_msg = redact_text(write.message or "同步写入失败", secret_values)
            if write.external_modified:
                any_external_modified = True
            all_errors.extend(f"{t}: {e}" for e in safe_errs)
            any_error = True
            results.append(
                {
                    "tool": t,
                    "status": "error",
                    "preset": target_preset.name,
                    "model": target_preset.model,
                    "external_modified": write.external_modified,
                    "message": safe_msg,
                    "errors": safe_errs,
                    "write": write_dict,
                }
            )

    planned_count = sum(1 for r in results if r["status"] == "planned")
    if apply:
        summary_msg = f"已以 {source_tool}（{source_provider.display_name} / {base_model}）为准，同步 {synced_count} 个工具"
        if any_error:
            summary_msg += f"（{sum(1 for r in results if r['status'] == 'error')} 个失败）"
    else:
        summary_msg = f"预演：以 {source_tool}（{source_provider.display_name} / {base_model}）为准，将同步 {planned_count} 个工具；确认请加 --yes"

    return {
        "ok": not any_error,
        "source": source_tool,
        "source_provider": source_provider.id,
        "source_provider_name": source_provider.display_name,
        "source_model": base_model,
        "dry_run": not apply,
        "applied": apply and synced_count > 0,
        "synced_count": synced_count,
        "external_modified": any_external_modified,
        "diff": redact_text("\n\n".join(combined_diffs), secret_values),
        "results": results,
        "message": redact_text(summary_msg, secret_values),
        "errors": all_errors,
    }


def reset_to_official(
    paths: AppPaths,
    *,
    tool: str | None = None,
    reset_all: bool = False,
    dry_run: bool = False,
    yes: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    """Reset one or all configured Agents back to their official default login account."""
    if bool(tool) == bool(reset_all):
        return {"ok": False, "error": "请指定单个工具名，或使用 --all 重置全部已配置工具（二选一）", "results": []}
    if tool is not None and tool not in TOOLS:
        return {"ok": False, "error": f"未知工具: {tool}（可用: {', '.join(TOOLS)}）", "results": []}

    selected_tools = [tool] if tool else list(TOOLS)
    providers, _presets = load_catalog(paths.config_path)
    store = SecretStore(paths.secrets_path)
    secret_values = list(store.all_values())
    apply = bool(yes and not dry_run)

    results: list[dict[str, Any]] = []
    combined_diffs: list[str] = []
    all_errors: list[str] = []
    any_error = False
    any_external_modified = False
    reset_count = 0

    for t in selected_tools:
        cfg_path = paths.config_for(t)
        if not cfg_path.exists():
            results.append(
                {
                    "tool": t,
                    "status": "not_configured",
                    "message": "未检测到配置文件，无需重置",
                }
            )
            continue

        official_provider_id = "anthropic" if t == "claude" else "official"
        official_preset = PresetSpec(
            tool=t,
            name="official",
            provider=official_provider_id,
            model="official",
            description="恢复官方默认登录账号",
            clear_env=True,
        )
        prov_obj = providers.get("anthropic") if t == "claude" else None
        try:
            plan = build_write_plan(t, cfg_path, official_preset, prov_obj, providers, store)
        except Exception as exc:
            safe_err = redact_text(str(exc), secret_values)
            results.append(
                {
                    "tool": t,
                    "status": "error",
                    "message": safe_err,
                    "errors": [safe_err],
                }
            )
            all_errors.append(f"{t}: {safe_err}")
            any_error = True
            continue

        write = apply_write_plan(paths, plan, yes=apply, dry_run=not apply, force=force)
        write_dict = write.to_dict()
        if write.diff:
            combined_diffs.append(f"# {t}\n{write.diff.rstrip()}")

        if not apply:
            status = "planned" if write.changed else "unchanged"
            msg = "预演：将清理自定义模型/提供方覆写，恢复官方默认登录账号" if write.changed else "当前已是官方默认登录状态"
            if write.external_modified:
                any_external_modified = True
                msg += "；检测到外部修改，强制覆盖需加 --force"
            results.append(
                {
                    "tool": t,
                    "status": status,
                    "external_modified": write.external_modified,
                    "message": msg,
                    "write": write_dict,
                }
            )
            continue

        if write.ok and write.applied:
            reset_count += 1
            results.append(
                {
                    "tool": t,
                    "status": "reset",
                    "message": "已重置回官方默认登录账号（已自动备份）",
                    "write": write_dict,
                }
            )
        elif write.ok and not write.changed:
            results.append(
                {
                    "tool": t,
                    "status": "unchanged",
                    "message": "当前已是官方默认登录状态",
                    "write": write_dict,
                }
            )
        else:
            safe_errs = [redact_text(e, secret_values) for e in write.errors]
            safe_msg = redact_text(write.message or "重置失败", secret_values)
            if write.external_modified:
                any_external_modified = True
            all_errors.extend(f"{t}: {e}" for e in safe_errs)
            any_error = True
            results.append(
                {
                    "tool": t,
                    "status": "error",
                    "external_modified": write.external_modified,
                    "message": safe_msg,
                    "errors": safe_errs,
                    "write": write_dict,
                }
            )

    planned_count = sum(1 for r in results if r["status"] == "planned")
    if apply:
        summary_msg = f"已重置 {reset_count} 个工具回官方默认登录账号"
        if any_error:
            summary_msg += f"（{sum(1 for r in results if r['status'] == 'error')} 个失败）"
    else:
        summary_msg = f"预演：将重置 {planned_count} 个工具回官方默认登录账号；确认请加 --yes"

    return {
        "ok": not any_error,
        "dry_run": not apply,
        "applied": apply and reset_count > 0,
        "reset_count": reset_count,
        "external_modified": any_external_modified,
        "diff": redact_text("\n\n".join(combined_diffs), secret_values),
        "results": results,
        "message": redact_text(summary_msg, secret_values),
        "errors": all_errors,
    }
