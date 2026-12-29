"""Cross-Agent model/provider mirror sync (`sync-from`) and official default login reset (`reset`).

All writes go through `build_write_plan` -> `apply_write_plan` (atomic backup, masked unified diff,
readback verification, automatic rollback on error, and external-modification `--force` guard).
"""

from __future__ import annotations

from typing import Any, Sequence

from .format import mask_secret, redact_text
from .keys import ensure_profile_for_synced_key, key_fingerprint, resolve_provider_secret
from .models_sync import add_custom_model, build_preset_entry, codex_model_catalog_warning
from .paths import AppPaths
from .providers import PresetSpec, ProviderSpec, load_catalog, provider_base_url, strip_context_suffix
from .secrets import SecretStore
from .specs import TOOLS, build_write_plan, extract_probe_target, read_status
from .writer import apply_write_plan


def _associate_after_sync(
    paths: AppPaths,
    *,
    tool: str,
    provider_id: str,
    preset_name: str,
    effective_key: str,
    keep_target_key: bool,
) -> dict[str, Any]:
    if not effective_key:
        return {"profile_id": "", "created": False}
    try:
        return ensure_profile_for_synced_key(
            paths,
            tool=tool,
            provider_id=provider_id,
            preset_name=preset_name,
            api_key=effective_key,
            notes_hint="由 sync-from 自动建立/关联" + ("（保留目标端密钥）" if keep_target_key else "（同步共享密钥）"),
        )
    except Exception:
        return {"profile_id": "", "created": False}


# Model names that refer to the same upstream model tier across Anthropic vs OpenAI protocol endpoints
_MODEL_EQUIV_GROUPS: tuple[tuple[str, ...], ...] = (
    ("deepseek-flash", "deepseek-v4-flash", "deepseek-v4.1-flash"),
)


def _equivalent_model_names(model: str) -> set[str]:
    norm = (model or "").strip().lower()
    out = {norm} if norm else set()
    for grp in _MODEL_EQUIV_GROUPS:
        if norm in grp:
            out.update(grp)
    return out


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
    from .providers import BUILTIN_PRESETS

    norm_target = base_model.lower()
    eq_names = _equivalent_model_names(norm_target)
    # Candidate pool includes cross-protocol equivalents so a stale synthesized preset with an
    # Anthropic-only model alias (e.g. "deepseek-flash" on Codex) cannot win merely by exact string match.
    candidates = [
        ps for ps in presets_for_tool.values()
        if not ps.clear_env
        and ps.provider == provider.id
        and strip_context_suffix(ps.model).lower() in eq_names
    ]
    if candidates:
        builtins = BUILTIN_PRESETS.get(tool, {})
        if tool == "claude":
            exact_1m_builtin = next(
                (ps for ps in candidates if ps.name in builtins and strip_context_suffix(ps.model).lower() == norm_target and bool(ps.is_1m) == bool(prefer_1m)),
                None,
            )
            if exact_1m_builtin is not None:
                return exact_1m_builtin, False
            exact_1m = next(
                (ps for ps in candidates if strip_context_suffix(ps.model).lower() == norm_target and bool(ps.is_1m) == bool(prefer_1m)),
                None,
            )
            if exact_1m is not None:
                return exact_1m, False
            ordered_eq = [x for x in ("deepseek-flash", "deepseek-v4-flash", "deepseek-v4.1-flash") if x in eq_names] or [norm_target]
        else:
            # OpenAI-protocol agents expect canonical v4-flash model id (e.g. deepseek-v4-flash), not Claude's deepseek-flash alias
            ordered_eq = [x for x in ("deepseek-v4-flash", "deepseek-v4.1-flash", "deepseek-flash") if x in eq_names] or [norm_target]

        def _rank(ps: PresetSpec) -> tuple:
            m = strip_context_suffix(ps.model).lower()
            rank_m = ordered_eq.index(m) if m in ordered_eq else 99
            is_builtin = 0 if ps.name in builtins else 1
            return (rank_m, is_builtin, ps.name)

        candidates.sort(key=_rank)
        return candidates[0], False

    is_1m = bool(prefer_1m and tool == "claude")
    preset_name, entry = build_preset_entry(
        tool, provider, base_model, is_1m=is_1m, existing_presets=presets_for_tool
    )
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
    keep_target_key: bool = False,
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
    source_fp = key_fingerprint(source_api_key) if source_api_key else ""
    source_key_masked = mask_secret(source_api_key) if source_api_key else "源端未提供明文密钥"
    supported_for_src = [t for t in TOOLS if provider_base_url(source_provider, t)]
    results: list[dict[str, Any]] = []
    combined_diffs: list[str] = []
    all_errors: list[str] = []
    all_warnings: list[str] = []
    any_error = False
    any_external_modified = False
    synced_count = 0

    for t in target_tools:
        if not provider_base_url(source_provider, t):
            alt_text = f"该提供方支持的目标端为: {', '.join(supported_for_src)}" if supported_for_src else "该提供方暂无任何可用目标端"
            results.append(
                {
                    "tool": t,
                    "status": "unsupported",
                    "preset": None,
                    "model": base_model,
                    "key_fingerprint": source_fp,
                    "supported_tools": list(supported_for_src),
                    "message": f"提供方 {source_provider.display_name} 暂不支持 {t}（{alt_text}；未做任何修改，可改选其他目标端）",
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

        target_cur_key = ""
        if keep_target_key and cfg_path.exists():
            try:
                t_probe = extract_probe_target(t, cfg_path, providers, store)
                target_cur_key = str(t_probe.get("api_key") or "").strip()
            except Exception:
                target_cur_key = ""
        if target_cur_key:
            secret_values.append(target_cur_key)
        effective_key = target_cur_key if keep_target_key else source_api_key
        effective_fp = key_fingerprint(effective_key) if effective_key else ""
        effective_key_masked = mask_secret(effective_key) if effective_key else "目标端原密钥"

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
                secret_override=effective_key or None,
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

        write = apply_write_plan(paths, plan, yes=apply, dry_run=not apply, force=force, history_action="sync-from")
        write_dict = write.to_dict()
        cat_warn = codex_model_catalog_warning(cfg_path, target_preset.model) if t == "codex" else ""
        if cat_warn:
            all_warnings.append(f"{t}: {cat_warn}")
        if write.diff:
            combined_diffs.append(f"# {t}\n{write.diff.rstrip()}")

        guard_notes: list[str] = []
        if source_is_1m and t != "claude":
            guard_notes.append("[1m] 后缀仅 Claude 有效，目标端已自动去除")
        if keep_target_key:
            guard_notes.append(f"保留目标端当前密钥 {effective_key_masked}")
        if cat_warn:
            guard_notes.append(f"目录告警: {cat_warn}")
        guard_suffix = ("；" + "；".join(guard_notes)) if guard_notes else ""

        if not apply:
            status = "planned" if write.changed else "unchanged"
            msg = (
                f"预演：将覆盖为 {source_provider.display_name} / {target_preset.model}（预设 {target_preset.name}{'，将自动新建' if synthesized else ''}）"
                if write.changed
                else f"已是相同配置（{source_provider.display_name} / {target_preset.model}）"
            )
            msg += guard_suffix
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
                    "key_fingerprint": effective_fp,
                    "key_masked": effective_key_masked,
                    "external_modified": write.external_modified,
                    "message": msg,
                    "write": write_dict,
                }
            )
            continue

        if write.ok and write.applied:
            final_preset_name = target_preset.name
            if synthesized:
                try:
                    added = add_custom_model(
                        paths,
                        tool=t,
                        provider_id=source_provider.id,
                        model=base_model,
                        name=target_preset.name,
                        description=target_preset.description,
                        is_1m=bool(target_preset.is_1m),
                    )
                    if isinstance(added, dict) and added.get("preset"):
                        final_preset_name = str(added["preset"])
                except Exception:
                    pass
            profile_info = _associate_after_sync(
                paths,
                tool=t,
                provider_id=source_provider.id,
                preset_name=final_preset_name,
                effective_key=effective_key,
                keep_target_key=keep_target_key,
            )
            synced_count += 1
            results.append(
                {
                    "tool": t,
                    "status": "synced",
                    "preset": final_preset_name,
                    "model": target_preset.model,
                    "synthesized": synthesized,
                    "key_fingerprint": effective_fp,
                    "key_masked": effective_key_masked,
                    "profile_id": profile_info.get("profile_id", ""),
                    "profile_created": profile_info.get("created", False),
                    "message": f"已同步为 {source_provider.display_name} / {target_preset.model}{guard_suffix}（已关联 Key 档案）",
                    "write": write_dict,
                }
            )
        elif write.ok and not write.changed:
            profile_info = _associate_after_sync(
                paths,
                tool=t,
                provider_id=source_provider.id,
                preset_name=target_preset.name,
                effective_key=effective_key,
                keep_target_key=keep_target_key,
            )
            results.append(
                {
                    "tool": t,
                    "status": "unchanged",
                    "preset": target_preset.name,
                    "model": target_preset.model,
                    "key_fingerprint": effective_fp,
                    "key_masked": effective_key_masked,
                    "profile_id": profile_info.get("profile_id", ""),
                    "profile_created": profile_info.get("created", False),
                    "message": f"已是相同配置（{source_provider.display_name} / {target_preset.model}）{guard_suffix}",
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
    policy_label = "保留各端原密钥" if keep_target_key else f"统一使用源密钥 ({source_key_masked})"
    if apply:
        summary_msg = f"已以 {source_tool}（{source_provider.display_name} / {base_model}，{policy_label}）为准，同步 {synced_count} 个工具并关联 Key 档案"
        if any_error:
            summary_msg += f"（{sum(1 for r in results if r['status'] == 'error')} 个失败）"
    else:
        summary_msg = f"预演：以 {source_tool}（{source_provider.display_name} / {base_model}，{policy_label}）为准，将同步 {planned_count} 个工具；确认请加 --yes"

    return {
        "ok": not any_error,
        "source": source_tool,
        "source_provider": source_provider.id,
        "source_provider_name": source_provider.display_name,
        "source_model": base_model,
        "source_key_fingerprint": source_fp,
        "source_key_masked": source_key_masked,
        "keep_target_key": bool(keep_target_key),
        "dry_run": not apply,
        "applied": apply and synced_count > 0,
        "synced_count": synced_count,
        "external_modified": any_external_modified,
        "diff": redact_text("\n\n".join(combined_diffs), secret_values),
        "results": results,
        "warnings": all_warnings,
        "message": redact_text(summary_msg + (f"（{len(all_warnings)} 条模型目录告警）" if all_warnings else ""), secret_values),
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


def cleanup_stale_sync_artifacts(
    paths: AppPaths,
    *,
    preset_name: str = "deepseek-deepseek-flash",
    stale_models: Sequence[str] = ("deepseek-flash",),
    dry_run: bool = False,
    yes: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    """Remove synthesized dirty presets from AiCliConsole config.toml, stale bogus model blocks from Kimi,
    and re-point any supplier cards still referencing the removed preset to a clean default preset.

    Uses full backup / atomic write / verify via apply_write_plan for Agent config files, and backs up
    AiCliConsole's own config.toml before editing.
    """
    import shutil
    import tomllib

    from .models_sync import _read_config_text, _atomic_write_text
    from .providers import BUILTIN_PRESETS
    from .toml_edit import remove_toml_table

    apply = bool(yes and not dry_run)
    actions: list[dict[str, Any]] = []
    write_results: list[Any] = []

    # 1) Remove custom preset from AiCliConsole config.toml (never touch built-in presets)
    providers, preset_catalog = load_catalog(paths.config_path)
    removed_preset_tools: set[str] = set()
    if paths.config_path.exists() and all(
        preset_name not in BUILTIN_PRESETS.get(t, {}) for t in TOOLS
    ):
        old_text, has_bom = _read_config_text(paths.config_path)
        new_text = old_text
        for t in TOOLS:
            ps = preset_catalog.get(t, {}).get(preset_name)
            if ps is not None and preset_name not in BUILTIN_PRESETS.get(t, {}):
                new_text = remove_toml_table(new_text, ("presets", t, preset_name))
                removed_preset_tools.add(t)
        if new_text != old_text:
            try:
                tomllib.loads(new_text)
            except Exception as exc:
                raise ValueError(f"移除自定义预设后 TOML 解析失败，已中止: {exc}") from exc
            actions.append({"kind": "custom_preset_removed", "preset": preset_name, "tools": sorted(removed_preset_tools)})
            if apply:
                bdir = paths.backups_dir / "keys"
                bdir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(paths.config_path, bdir / f"config-{__import__('datetime').datetime.now().strftime('%Y%m%d-%H%M%S')}.toml")
                _atomic_write_text(paths.config_path, new_text, has_bom=has_bom)

    # Reload catalog after removing custom presets so default preset picks are accurate
    providers, preset_catalog = load_catalog(paths.config_path)

    # 2) Re-point supplier cards that referenced the removed preset
    from .keys import _default_preset_for, load_registry, save_registry, _profile_from_dict
    from dataclasses import replace

    if removed_preset_tools:
        reg = load_registry(paths.keys_path)
        reg_changed = False
        for raw in reg["profiles"]:
            t = str(raw.get("tool") or "")
            if t in removed_preset_tools and raw.get("preset") == preset_name:
                filtered_catalog = {t2: {k: v for k, v in ps_map.items() if k != preset_name} for t2, ps_map in preset_catalog.items()}
                new_ps = _default_preset_for(t, str(raw.get("provider") or ""), filtered_catalog)
                if new_ps:
                    actions.append({"kind": "card_preset_fixed", "id": raw["id"], "from": preset_name, "to": new_ps})
                    upd = replace(_profile_from_dict(raw), preset=new_ps, updated_at=__import__("datetime").datetime.now().isoformat(timespec="seconds"))
                    reg["profiles"] = [upd.to_dict() if p["id"] == raw["id"] else p for p in reg["profiles"]]
                    reg_changed = True
        if reg_changed and apply:
            save_registry(paths.keys_path, reg)

    # 3) Remove stale bogus Kimi [models.<name>] blocks only when not default_model and model id matches stale
    cfg_path = paths.kimi_config
    if cfg_path.exists() and stale_models:
        raw_bytes = cfg_path.read_bytes()
        has_bom = raw_bytes.startswith(b"\xef\xbb\xbf")
        text = raw_bytes.decode("utf-8-sig")
        try:
            parsed = tomllib.loads(text)
        except Exception:
            parsed = {}
        default_model = str(parsed.get("default_model") or "")
        models_tbl = parsed.get("models") if isinstance(parsed.get("models"), dict) else {}
        new_text = text
        removed_blocks: list[str] = []
        skipped_blocks: list[str] = []
        for sm in stale_models:
            entry = models_tbl.get(sm)
            if not isinstance(entry, dict):
                continue
            if default_model == sm:
                skipped_blocks.append(sm)
                continue
            # Only remove if entry model literally matches the stale short alias (guard against user-defined real sections)
            if str(entry.get("model") or "") != sm:
                skipped_blocks.append(sm)
                continue
            new_text = remove_toml_table(new_text, ("models", sm))
            removed_blocks.append(sm)
        if removed_blocks and new_text != text:
            new_bytes = (b"\xef\xbb\xbf" if has_bom else b"") + new_text.encode("utf-8")

            def _verify(rb: bytes) -> list[str]:
                try:
                    rb_p = tomllib.loads(rb.decode("utf-8-sig"))
                except Exception as exc:
                    return [f"TOML 解析失败: {exc}"]
                rb_models = rb_p.get("models") if isinstance(rb_models := rb_p.get("models"), dict) else {}
                errs = []
                for sm in removed_blocks:
                    if sm in rb_models:
                        errs.append(f"models.{sm} 应已移除")
                for k, v in models_tbl.items():
                    if k not in removed_blocks and rb_models.get(k) != v:
                        errs.append(f"无关模型段 {k} 被意外修改")
                if rb_p.get("default_model") != default_model:
                    errs.append("default_model 被意外修改")
                return errs

            from .specs.base import WritePlan

            plan = WritePlan(
                tool="kimi",
                preset_name="sync-cleanup",
                config_path=cfg_path,
                original_bytes=raw_bytes,
                new_bytes=new_bytes,
                old_summary={"removed_models": removed_blocks, "default_model": default_model},
                new_summary={"default_model": default_model},
                secret_status="unchanged",
                verify_fn=_verify,
            )
            wr = apply_write_plan(paths, plan, yes=apply, dry_run=not apply, force=force, history_action="sync-cleanup")
            write_results.append(wr)
            actions.append({
                "kind": "kimi_models_removed" if apply else "kimi_models_preview",
                "models": removed_blocks,
                "ok": wr.ok,
                "applied": wr.applied,
                "message": wr.message,
            })
            if not wr.ok:
                return {
                    "ok": False,
                    "dry_run": not apply,
                    "applied": False,
                    "actions": actions,
                    "skipped": skipped_blocks,
                    "diff": wr.diff,
                    "external_modified": bool(getattr(wr, "external_modified", False)),
                    "message": f"清理 Kimi 多余模型段失败: {wr.message}",
                }
        elif skipped_blocks:
            for sm in skipped_blocks:
                actions.append({"kind": "skipped_model_block", "model": sm, "reason": "仍为 default_model 或为自定义非合成段，已保留"})

    diffs = [w.diff for w in write_results if getattr(w, "diff", "")]
    summary = f"已清理脏预设与多余模型段（{len(actions)} 项变更/处理）" if apply else f"预演：发现 {len(actions)} 项待清理项（未写入）"
    if not actions:
        summary = "无需清理：未发现脏预设或多余合成模型段"
    return {
        "ok": True,
        "dry_run": not apply,
        "applied": apply and bool(actions),
        "actions": actions,
        "diff": "\n".join(diffs),
        "external_modified": any(bool(getattr(w, "external_modified", False)) for w in write_results),
        "message": summary,
    }
