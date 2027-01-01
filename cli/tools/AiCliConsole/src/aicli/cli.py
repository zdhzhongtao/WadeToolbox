"""Command-line entry point for `aicli`."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import sys
import tomllib
import webbrowser
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Sequence

from . import __version__
from .chat import CHAT_TOOLS
from .chat.exporter import export_session_markdown
from .chat.opener import open_session
from .chat.search import (
    get_session_detail,
    get_stats as get_chat_stats,
    list_failures as list_chat_failures,
    list_sessions as list_chat_sessions,
    search_messages as search_chat_messages,
)
from .chat.sync import sync_chat_index
from .chat.view import build_chat_view
from .creds import (
    CredItem,
    CredsHealthError,
    KIND_LABELS,
    VALID_KINDS,
    WARN_WINDOW_DAYS,
    add_item,
    health_report,
    load_items,
    remove_item,
    run_renewal,
    update_item,
)
from .doctor import run_doctor
from .format import format_int, format_json, mask_secret, redact_text, render_table
from .hub import (
    BUILTIN_MCP_PRESETS,
    HUB_KINDS,
    HUB_TARGETS,
    HubError,
    add_mcp_server,
    build_hub_view,
    check_mcp_env_vars,
    check_skill,
    compute_diff,
    compute_status,
    init_hub,
    list_builtin_mcp_presets,
    list_hub_backups,
    list_hub_skills,
    list_rule_fragments,
    load_manifest,
    load_mcp_servers,
    register_builtin_mcp_preset,
    remove_mcp_server,
    render_rules,
    restore_hub_backup,
    run_discover,
    run_sync,
    toggle_mcp_server,
    update_skill_manifest,
)
from .hub.models import McpServerSpec, VALID_SKILL_MODES, VALID_TRANSPORTS
from .mcp_server import serve_memory_mcp
from .memory import (
    VALID_KINDS as MEM_VALID_KINDS,
    VALID_SOURCES as MEM_VALID_SOURCES,
    VALID_STATUSES as MEM_VALID_STATUSES,
    MemoryError,
    add_memory,
    approve_all_drafts,
    approve_memory,
    archive_memory,
    build_memory_view,
    delete_memory,
    find_duplicates as find_memory_duplicates,
    get_memory,
    import_legacy_memories,
    list_memory,
    merge_memories,
    search_memory,
    sync_memories,
    update_memory,
)
from .kb import (
    KbError,
    archive_list,
    archive_scan,
    archive_status,
    build_archive_view,
    build_report,
    jot_note,
    read_clipboard_text,
    resolve_vault,
    save_archive,
)
from .keys import (
    KeysError,
    add_key_account,
    add_profile,
    auto_switch,
    build_key_lineage,
    create_card,
    dedupe_keys,
    delete_profile,
    discover_keys,
    distribute_key_to_tools,
    duplicate_card,
    import_legacy_keys,
    list_profiles,
    resolve_provider_secret,
    set_key_account,
    set_profile_secret,
    update_profile,
    use_profile,
)
from .models_sync import (
    add_custom_model,
    remove_custom_model,
    run_models_sync,
    sync_and_add_models,
)
from .overview import build_overview
from .pack import (
    PACK_TARGETS,
    PackError,
    build_context_pack,
    build_pack_view,
    get_repo_stats,
    inject_context_pack,
    list_pack_backups,
    restore_pack_backup,
)
from .paths import get_paths
from .probe import probe_target
from .providers import load_catalog, validate_preset
from .report import generate_html_report
from .secrets import SecretsError, SecretStore, strip_secret_transport_prefix
from .specs import TOOLS, build_write_plan, extract_importable_secrets, extract_probe_target, read_status
from .sync_tools import cleanup_stale_sync_artifacts, reset_to_official, sync_from_agent
from .usage.export import export_usage_csv
from .usage.pricetable import load_price_table, remove_model_price, set_model_price
from .usage.store import UsageStore
from .writer import apply_write_plan, list_backups, restore_backup


def _ensure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _out(text: str, *, err: bool = False) -> None:
    stream = sys.stderr if err else sys.stdout
    stream.write(text + "\n")


def _validate_date_args(date_from: str | None, date_to: str | None) -> str | None:
    """Validate `--from/--to` as real YYYY-MM-DD dates; return an error message or None."""
    for label, val in (("--from", date_from), ("--to", date_to)):
        if val is None:
            continue
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", val):
            return f"{label} 日期格式非法: {val!r}（应为 YYYY-MM-DD）"
        try:
            date.fromisoformat(val)
        except ValueError:
            return f"{label} 日期非法: {val!r}（应为有效的 YYYY-MM-DD）"
    if date_from and date_to and date_from > date_to:
        return f"--from ({date_from}) 不能晚于 --to ({date_to})"
    return None


def _cmd_status(args: argparse.Namespace) -> int:
    paths = get_paths()
    providers, _presets = load_catalog(paths.config_path)
    secret_store = SecretStore(paths.secrets_path)
    selected = (args.tool,) if args.tool else TOOLS
    statuses = [read_status(t, paths.config_for(t), providers, secret_store=secret_store) for t in selected]
    has_err = any((s.exists and not s.parseable) or bool(s.guardrail_errors) for s in statuses)

    # F-13: 凭据到期提醒在 --json 与文本模式下都生效（JSON 数组仍只写 stdout，告警一律走 stderr）
    try:
        creds = health_report(paths.creds_path)
    except CredsHealthError as exc:
        creds = None
        _out(f"  [凭据登记] 读取失败: {exc}", err=True)
        has_err = True
    if creds:
        for alert in creds["alerts"]:
            _out(f"  {alert}", err=True)
        if creds["expired"] or creds.get("invalid"):
            has_err = True

    if args.json:
        _out(format_json([s.to_dict() for s in statuses]))
        return 1 if has_err else 0

    rows = []
    for s in statuses:
        parse_flag = "OK" if s.parseable else "解析失败"
        if not s.exists:
            parse_flag = "不存在"
        elif s.guardrail_errors:
            parse_flag = "护栏告警"
        rows.append([
            s.tool,
            parse_flag,
            s.provider or "-",
            s.primary_model or "-",
            s.secondary_model or "-",
            s.tier_info or "-",
            s.secret_masked,
        ])
    _out(render_table(["工具", "状态", "提供方", "主模型", "子代理/别名", "档位", "密钥(末4位)"], rows))
    for s in statuses:
        _out(f"  {s.tool}: {s.config_path}")
        if s.error:
            _out(f"    [错误] {s.error}", err=True)
        for g in s.guardrail_errors:
            _out(f"    [护栏] {g}", err=True)

    return 1 if has_err else 0


def _cmd_providers(args: argparse.Namespace) -> int:
    paths = get_paths()
    providers, presets = load_catalog(paths.config_path)
    tools = (args.tool,) if args.tool else TOOLS
    provider_filter = getattr(args, "provider", None)
    filtered_providers = (
        {pid: p for pid, p in providers.items() if pid == provider_filter}
        if provider_filter
        else providers
    )
    validation_errors: list[dict[str, str]] = []
    for t in tools:
        for pname, pspec in sorted(presets.get(t, {}).items()):
            if provider_filter and pspec.provider != provider_filter:
                continue
            errs = validate_preset(pspec, providers.get(pspec.provider))
            for e in errs:
                validation_errors.append({"tool": t, "preset": pname, "error": e})

    if args.json:
        payload = {
            "providers": [
                {
                    "id": p.id,
                    "display_name": p.display_name,
                    "secret_name": p.secret_name,
                    "env_key": p.env_key,
                    "claude_base_url": p.claude_base_url,
                    "codex_base_url": p.codex_base_url,
                    "kimi_base_url": p.kimi_base_url,
                    "compact_window_1m": p.compact_window_1m,
                    "coding_plan_guard": p.coding_plan_guard,
                }
                for p in filtered_providers.values()
            ],
            "presets": {
                t: [
                    {
                        "name": ps.name,
                        "provider": ps.provider,
                        "model": ps.model,
                        "subagent": ps.subagent_model or "",
                        "is_1m": ps.is_1m,
                        "compact_window": ps.compact_window or "",
                        "max_context_size": ps.max_context_size,
                        "max_output_size": ps.max_output_size,
                        "description": ps.description,
                    }
                    for ps in sorted(presets.get(t, {}).values(), key=lambda x: x.name)
                    if not provider_filter or ps.provider == provider_filter
                ]
                for t in tools
            },
            "validation_errors": validation_errors,
        }
        _out(format_json(payload))
        return 1 if validation_errors else 0

    _out("== 提供方目录 ==")
    prov_rows = [
        [
            p.id,
            p.display_name,
            p.secret_name or "-",
            p.claude_base_url or "-",
            p.codex_base_url or "-",
            p.kimi_base_url or "-",
        ]
        for p in filtered_providers.values()
    ]
    _out(render_table(["ID", "名称", "密钥名", "Claude URL", "Codex URL", "Kimi URL"], prov_rows))

    for t in tools:
        _out(f"\n== {t} 预设 ==")
        ps_rows = []
        for ps in sorted(presets.get(t, {}).values(), key=lambda x: x.name):
            if provider_filter and ps.provider != provider_filter:
                continue
            tier = (
                f"1M / win={ps.compact_window}" if ps.is_1m
                else (f"ctx={ps.max_context_size}/out={ps.max_output_size}" if ps.max_context_size else (ps.reasoning_effort or "-"))
            )
            ps_rows.append([ps.name, ps.provider, ps.model, tier, ps.description])
        _out(render_table(["预设", "提供方", "模型", "档位", "说明"], ps_rows))

    if validation_errors:
        _out("\n[护栏校验失败]", err=True)
        for ve in validation_errors:
            _out(f"  {ve['tool']}/{ve['preset']}: {ve['error']}", err=True)
        return 1
    if args.check:
        _out("\n全部预设通过提供方端点与 1M 上下文护栏校验。")
    return 0


def _cmd_sync_from(args: argparse.Namespace) -> int:
    paths = get_paths()
    raw_targets = getattr(args, "targets", None)
    targets = [t.strip() for t in raw_targets.split(",") if t.strip()] if raw_targets else None
    result = sync_from_agent(
        paths,
        args.source,
        targets=targets,
        include_unconfigured=bool(getattr(args, "include_unconfigured", False)),
        dry_run=bool(args.dry_run),
        yes=bool(args.yes),
        force=bool(args.force),
        keep_target_key=bool(getattr(args, "keep_target_key", False)),
    )
    if args.json:
        _out(format_json(result))
        return 0 if result.get("ok") else 1
    if result.get("results"):
        rows = [
            [r.get("tool", "-"), r.get("status", "-"), r.get("preset") or "-", r.get("model") or "-", r.get("message", "")]
            for r in result["results"]
        ]
        _out(render_table(["目标 Agent", "状态", "预设", "模型", "说明"], rows))
    if result.get("diff"):
        _out(result["diff"].rstrip("\n"))
    _out(result.get("message") or result.get("error") or "")
    for err in result.get("errors") or []:
        _out(f"[错误] {err}", err=True)
    return 0 if result.get("ok") else 1


def _cmd_reset(args: argparse.Namespace) -> int:
    paths = get_paths()
    result = reset_to_official(
        paths,
        tool=args.tool,
        reset_all=bool(getattr(args, "all", False)),
        dry_run=bool(args.dry_run),
        yes=bool(args.yes),
        force=bool(args.force),
    )
    if args.json:
        _out(format_json(result))
        return 0 if result.get("ok") else 1
    if result.get("results"):
        rows = [[r.get("tool", "-"), r.get("status", "-"), r.get("message", "")] for r in result["results"]]
        _out(render_table(["Agent", "状态", "说明"], rows))
    if result.get("diff"):
        _out(result["diff"].rstrip("\n"))
    _out(result.get("message") or result.get("error") or "")
    for err in result.get("errors") or []:
        _out(f"[错误] {err}", err=True)
    return 0 if result.get("ok") else 1


def _cmd_use(args: argparse.Namespace) -> int:
    paths = get_paths()
    providers, presets = load_catalog(paths.config_path)
    secret_store = SecretStore(paths.secrets_path)
    tool = args.tool
    preset_name = args.preset

    tool_presets = presets.get(tool, {})
    preset = tool_presets.get(preset_name)
    if preset is None:
        avail = ", ".join(sorted(tool_presets.keys()))
        msg = f"未知预设 {tool}/{preset_name}；可用预设: {avail}"
        if args.json:
            _out(format_json({"ok": False, "error": msg}))
        else:
            _out(f"[错误] {msg}", err=True)
        return 1

    provider = providers.get(preset.provider)
    secret_override: str | None = None
    if provider is not None and not preset.clear_env:
        # Honor Key profiles stored in keys.json when switching models directly via `use`.
        resolved_val, resolved_src = resolve_provider_secret(
            paths,
            provider,
            tool=tool,
            secret_store=secret_store,
        )
        if resolved_val and resolved_src.startswith("key:"):
            secret_override = resolved_val
    try:
        plan = build_write_plan(
            tool,
            paths.config_for(tool),
            preset,
            provider,
            providers,
            secret_store,
            secret_override=secret_override,
        )
    except Exception as exc:
        safe = redact_text(str(exc), secret_store.all_values())
        if args.json:
            _out(format_json({"ok": False, "tool": tool, "preset": preset_name, "error": safe}))
        else:
            _out(f"[错误] {safe}", err=True)
        return 1

    result = apply_write_plan(
        paths,
        plan,
        yes=bool(args.yes),
        dry_run=bool(args.dry_run),
        force=bool(args.force),
    )

    if args.json:
        _out(format_json(result.to_dict()))
        return 0 if result.ok else 1

    if result.diff:
        _out(result.diff.rstrip("\n"))
    _out(result.message)
    for err in result.errors:
        _out(f"[错误] {err}", err=True)
    return 0 if result.ok else 1


def _cmd_restore(args: argparse.Namespace) -> int:
    paths = get_paths()
    tool = args.tool
    secret_store = SecretStore(paths.secrets_path)
    if args.list:
        backups = list_backups(paths, tool)
        if args.json:
            _out(format_json([
                {"backup_id": b.backup_id, "file": str(b.file_path), "size": b.size, "sha256": b.sha256}
                for b in backups
            ]))
            return 0
        if not backups:
            _out(f"{tool} 暂无备份。")
            return 0
        rows = [[b.backup_id, b.file_path.name, format_int(b.size), b.sha256[:12]] for b in backups]
        _out(render_table(["备份编号", "文件名", "字节数", "SHA256(前12位)"], rows))
        return 0

    result = restore_backup(
        paths,
        tool,
        args.backup_id,
        yes=bool(args.yes),
        dry_run=bool(args.dry_run),
        force=bool(args.force),
        extra_secrets=secret_store.all_values(),
    )
    if args.json:
        _out(format_json(result.to_dict()))
        return 0 if result.ok else 1

    if result.diff:
        _out(result.diff.rstrip("\n"))
    _out(result.message)
    for err in result.errors:
        _out(f"[错误] {err}", err=True)
    return 0 if result.ok else 1


def _cmd_test(args: argparse.Namespace) -> int:
    paths = get_paths()
    providers, _presets = load_catalog(paths.config_path)
    secret_store = SecretStore(paths.secrets_path)
    selected = (args.tool,) if args.tool else TOOLS
    results = []
    for t in selected:
        try:
            target = extract_probe_target(t, paths.config_for(t), providers, secret_store)
            if not isinstance(target, dict):
                target = {"tool": t, "error": "无法解析探测目标"}
            target.setdefault("tool", t)
        except Exception as exc:
            target = {"tool": t, "error": redact_text(str(exc), secret_store.all_values())}
        results.append(probe_target(target, timeout=float(args.timeout)))

    all_ok = all(r.ok for r in results)
    if args.json:
        _out(format_json([r.to_dict() for r in results]))
        return 0 if all_ok else 1

    rows = []
    for r in results:
        rows.append([
            r.tool,
            r.provider or "-",
            str(r.status_code) if r.status_code is not None else "-",
            f"{r.latency_ms}ms",
            "通过" if r.auth_ok else ("失败" if r.auth_ok is False else "-"),
            "存在" if r.model_found else ("缺失" if r.model_found is False else "-"),
            r.conclusion,
        ])
    _out(render_table(["工具", "提供方", "HTTP", "耗时", "鉴权", "模型", "结论"], rows))
    return 0 if all_ok else 1


def _cmd_secrets(args: argparse.Namespace) -> int:
    paths = get_paths()
    store = SecretStore(paths.secrets_path)
    sub = args.secrets_cmd
    try:
        if sub == "list":
            items = store.list_masked()
            if args.json:
                _out(format_json({"path": str(paths.secrets_path), "secrets": items}))
                return 0
            if not items:
                _out(f"DPAPI 密钥库为空（{paths.secrets_path}）。")
                return 0
            rows = [[i["name"], i["masked"], i["updated_at"]] for i in items]
            _out(render_table(["名称", "密钥(末4位)", "更新时间"], rows))
            return 0

        if sub == "set":
            if args.from_env:
                val = os.environ.get(args.from_env, "").strip()
                if not val:
                    msg = f"环境变量 {args.from_env} 为空或未设置"
                    if args.json:
                        _out(format_json({"ok": False, "error": msg}))
                    else:
                        _out(f"[错误] {msg}", err=True)
                    return 1
            elif args.stdin:
                val = sys.stdin.read().strip()
            else:
                val = getpass.getpass(f"请输入密钥 [{args.name}]（输入不回显）: ").strip()
            if not val:
                msg = "密钥不能为空"
                if args.json:
                    _out(format_json({"ok": False, "error": msg}))
                else:
                    _out(f"[错误] {msg}", err=True)
                return 1
            store.set(args.name, val)
            if args.json:
                _out(format_json({
                    "ok": True,
                    "name": args.name,
                    "masked": mask_secret(val),
                    "path": str(paths.secrets_path),
                }))
            else:
                _out(f"已加密写入 DPAPI 密钥库: {args.name} = {mask_secret(val)}")
            return 0

        if sub == "delete":
            if not args.yes:
                if args.json:
                    _out(format_json({
                        "ok": False,
                        "deleted": False,
                        "name": args.name,
                        "message": "未确认删除，请加 --yes",
                    }))
                else:
                    _out(f"确认删除密钥 {args.name} 请加 --yes（未执行）。")
                return 0
            deleted = store.delete(args.name)
            if not deleted:
                msg = f"未找到密钥: {args.name}"
                if args.json:
                    _out(format_json({"ok": False, "deleted": False, "name": args.name, "error": msg}))
                else:
                    _out(f"[错误] {msg}", err=True)
                return 1
            if args.json:
                _out(format_json({"ok": True, "deleted": True, "name": args.name}))
            else:
                _out(f"已删除密钥: {args.name}")
            return 0

        if sub == "import":
            providers, _presets = load_catalog(paths.config_path)
            discovered: dict[str, dict[str, str]] = {}
            import_warnings: list[str] = []
            for tool in TOOLS:
                try:
                    pairs = extract_importable_secrets(tool, paths.config_for(tool), providers)
                except Exception as exc:
                    safe_msg = redact_text(str(exc), store.all_values())
                    if args.json:
                        import_warnings.append(f"读取 {tool} 配置时跳过: {safe_msg}")
                    else:
                        _out(f"[警告] 读取 {tool} 配置时跳过: {safe_msg}", err=True)
                    continue
                for name, val in pairs:
                    discovered.setdefault(name, {})[tool] = val
            items: list[dict[str, object]] = []
            conflicts: list[dict[str, object]] = []
            writable: list[tuple[str, str]] = []
            for name in sorted(discovered):
                by_tool = discovered[name]
                sources = sorted(by_tool)
                distinct_values = sorted(set(by_tool.values()))
                if len(distinct_values) > 1:
                    conflicts.append({
                        "name": name,
                        "reason": "source_conflict",
                        "message": f"多个工具配置中存在同名但不同值的密钥，已跳过；请用 `aicli secrets set {name}` 手动指定",
                        "sources": sources,
                        "candidates": [
                            {"tool": t, "masked": mask_secret(by_tool[t])} for t in sources
                        ],
                    })
                    items.append({
                        "name": name,
                        "masked": "****",
                        "sources": sources,
                        "status": "conflict",
                    })
                    continue
                new_val = distinct_values[0]
                existing_val = store.get(name)
                if existing_val is not None and existing_val != new_val:
                    conflicts.append({
                        "name": name,
                        "reason": "existing_differs",
                        "message": "DPAPI 密钥库中已存在同名但值不同的密钥，未覆盖；确认覆盖请追加 --overwrite",
                        "sources": sources,
                        "existing_masked": mask_secret(existing_val),
                        "new_masked": mask_secret(new_val),
                    })
                    if args.overwrite:
                        items.append({
                            "name": name,
                            "masked": mask_secret(new_val),
                            "sources": sources,
                            "status": "overwrite",
                        })
                        writable.append((name, new_val))
                    else:
                        items.append({
                            "name": name,
                            "masked": mask_secret(new_val),
                            "sources": sources,
                            "status": "conflict",
                        })
                    continue
                if existing_val == new_val:
                    items.append({
                        "name": name,
                        "masked": mask_secret(new_val),
                        "sources": sources,
                        "status": "unchanged",
                    })
                    continue
                items.append({
                    "name": name,
                    "masked": mask_secret(new_val),
                    "sources": sources,
                    "status": "new",
                })
                writable.append((name, new_val))
            if not discovered:
                if args.json:
                    _out(format_json({
                        "ok": True,
                        "imported": 0,
                        "items": [],
                        "conflicts": [],
                        "warnings": import_warnings,
                    }))
                else:
                    _out("未在现有 CLI 配置中发现可导入的密钥。")
                return 0
            applied = bool(args.yes and not args.dry_run)
            written: list[str] = []
            if applied:
                for name, val in writable:
                    store.set(name, val)
                    written.append(name)
            overwritten = sorted(
                set(written) & {str(c["name"]) for c in conflicts if c.get("reason") == "existing_differs"}
            )
            if args.json:
                _out(format_json({
                    "ok": True,
                    "applied": applied,
                    "imported": len(written) if applied else 0,
                    "overwritten": len(overwritten) if applied else 0,
                    "items": items,
                    "conflicts": conflicts,
                    "warnings": import_warnings,
                }))
                return 0
            status_labels = {
                "new": "新增",
                "unchanged": "已存在(相同)",
                "conflict": "冲突(跳过)",
                "overwrite": "覆盖写入" if applied else "确认覆盖",
            }
            rows = [
                [str(i["name"]), str(i["masked"]), ",".join(i["sources"]), status_labels.get(str(i["status"]), str(i["status"]))]
                for i in items
            ]
            _out(render_table(["密钥名", "掩码(末4位)", "来源工具", "状态"], rows))
            for c in conflicts:
                _out(f"[冲突] {c['name']}: {c['message']}", err=True)
                for cand in c.get("candidates", []):
                    _out(f"    - {cand['tool']}: {cand['masked']}", err=True)
                if "existing_masked" in c:
                    _out(f"    - 现有 DPAPI 密钥: {c['existing_masked']}；配置中发现: {c['new_masked']}", err=True)
            if applied:
                _out(f"已导入 {len(written)} 项密钥至 DPAPI 加密库: {paths.secrets_path}")
                skipped_conflicts = [c for c in conflicts if str(c["name"]) not in set(written)]
                if skipped_conflicts:
                    _out(
                        f"[冲突] {len(skipped_conflicts)} 项未写入（同名不同值需手动处理；已存在冲突可追加 --overwrite 覆盖）。",
                        err=True,
                    )
            else:
                _out("预览模式（未写入）；确认导入至 DPAPI 请加 --yes")
            return 0
    except SecretsError as exc:
        if getattr(args, "json", False):
            _out(format_json({"ok": False, "error": str(exc)}))
        else:
            _out(f"[错误] {exc}", err=True)
        return 1
    return 1


def _cmd_overview(args: argparse.Namespace) -> int:
    paths = get_paths()
    payload = build_overview(paths, days=int(args.days), sync=not args.no_sync)
    if args.json:
        _out(format_json(payload))
        return 0
    _out(f"AI CLI 总览（{payload['today']}，近 {payload['days']} 天）")
    for t in payload["tools"]:
        _out(f"  {t['tool']}: {t['provider']} · {t['primary_model']} · {t['secret_masked']}")
    keys = payload["keys"]["profiles"]
    _out(f"\nKey 档案: {len(keys)} 个")
    for k in keys:
        _out(f"  - {k['alias']} ({k['id']}) [{k['status_label']}] {k['summary']} {k['secret_masked']}")
    u = payload["usage"]
    today_row = u["today"]
    _out(
        f"\n今日 Token: {format_int(today_row['total_tokens'])}（事件 {format_int(today_row['events'])}，"
        f"输入 {format_int(today_row['input_tokens'])} / 缓存读 {format_int(today_row['cache_read_tokens'])} / "
        f"输出 {format_int(today_row['output_tokens'])}）"
    )
    rows = []
    for d in u["days"]:
        rows.append([
            d["date"], format_int(d["events"]), format_int(d["input_tokens"]),
            format_int(d["cache_read_tokens"]), format_int(d["output_tokens"]),
            format_int(d["total_tokens"]), d["cost_label"],
        ])
    _out("")
    _out(render_table(["日期", "事件", "输入(非缓存)", "缓存读", "输出", "总Token", "估算成本"], rows))
    return 0


def _remember_workbench_tab(paths: AppPaths, tool: str) -> None:
    """Persist last touched Agent tab so the sandboxed workbench view lands on the same Agent after reload."""
    if not tool:
        return
    try:
        from .writer import _load_state, _save_state
        st = _load_state(paths.state_path)
        st["workbench_tab"] = str(tool)
        _save_state(paths.state_path, st)
    except Exception:
        pass


def _cmd_keys(args: argparse.Namespace) -> int:
    paths = get_paths()
    sub = args.keys_cmd
    as_json = bool(getattr(args, "json", False))
    try:
        if sub == "list":
            report = list_profiles(paths, tool=getattr(args, "tool", None))
            if as_json:
                _out(format_json(report))
                return 0
            if not report["profiles"]:
                _out("尚未登记 Key 档案。可执行 `aicli keys import-legacy --yes` 从旧脚本/当前配置导入，或 `aicli keys add ...`。")
                return 0
            rows = [
                [
                    p["alias"],
                    p["id"],
                    p["tool"],
                    p["provider_name"],
                    p["preset"],
                    p["secret_masked"],
                    p["status_label"],
                    str(p["priority"]),
                ]
                for p in report["profiles"]
            ]
            _out(render_table(["别名", "ID", "工具", "提供方", "预设", "密钥(末4位)", "状态", "优先级"], rows))
            for t, cur in report["current"].items():
                alias = cur.get("matched_profile_alias") or "-"
                _out(f"  {t}: 当前 Key 档案={alias} | {cur.get('provider') or '-'} | {cur.get('primary_model') or '-'} | {cur.get('secret_masked')}")
            return 0

        if sub == "add":
            if getattr(args, "api_key", None):
                set_value = strip_secret_transport_prefix(args.api_key)
                if not set_value:
                    msg = "密钥不能为空"
                    _out(format_json({"ok": False, "error": msg}) if as_json else f"[错误] {msg}", err=not as_json)
                    return 1
            elif getattr(args, "from_env", None):
                val = os.environ.get(args.from_env, "").strip()
                if not val:
                    msg = f"环境变量 {args.from_env} 为空或未设置"
                    _out(format_json({"ok": False, "error": msg}) if as_json else f"[错误] {msg}", err=not as_json)
                    return 1
                set_value = val
            elif getattr(args, "stdin", False):
                set_value = strip_secret_transport_prefix(sys.stdin.read())
            else:
                set_value = ""
            profile = add_profile(
                paths,
                profile_id=getattr(args, "id", None) or "",
                alias=args.alias,
                tool=args.tool,
                provider_id=args.provider,
                preset_name=getattr(args, "preset", None) or "",
                priority=getattr(args, "priority", None),
                notes=args.notes or "",
                api_key=set_value if set_value else None,
            )
            payload = {
                "ok": True,
                "profile": {**profile.to_dict(), "secret_name": profile.secret_name},
                "has_secret": bool(set_value),
                "secret_masked": mask_secret(set_value) if set_value else "未设置",
            }
            if as_json:
                _out(format_json(payload))
            else:
                _out(f"已添加 Key 档案: {profile.alias} ({profile.id}) · {profile.tool}/{profile.provider}/{profile.preset}")
                if set_value:
                    _out(f"  密钥已加密存入 DPAPI: {mask_secret(set_value)}")
                else:
                    _out(f"  提示: 尚未录入密钥，请执行 `aicli keys set-secret {profile.id}`")
            return 0

        if sub == "set-secret":
            if getattr(args, "api_key", None):
                val = strip_secret_transport_prefix(args.api_key)
                if not val:
                    msg = "密钥不能为空"
                    if as_json:
                        _out(format_json({"ok": False, "error": msg}))
                    else:
                        _out(f"[错误] {msg}", err=True)
                    return 1
            elif getattr(args, "from_env", None):
                val = os.environ.get(args.from_env, "").strip()
                if not val:
                    msg = f"环境变量 {args.from_env} 为空或未设置"
                    if as_json:
                        _out(format_json({"ok": False, "error": msg}))
                    else:
                        _out(f"[错误] {msg}", err=True)
                    return 1
            elif getattr(args, "stdin", False):
                val = strip_secret_transport_prefix(sys.stdin.read())
            else:
                val = getpass.getpass(f"请输入 Key 档案 [{args.id}] 的密钥（输入不回显）: ").strip()
            set_profile_secret(paths, args.id, val)
            if as_json:
                _out(format_json({"ok": True, "id": args.id, "masked": mask_secret(val)}))
            else:
                _out(f"已加密写入 Key 档案 {args.id} 的密钥: {mask_secret(val)}")
            return 0

        if sub == "update":
            if args.enable and args.disable:
                raise KeysError("--enable 与 --disable 不能同时使用")
            enabled = True if args.enable else (False if args.disable else None)
            raw_api_key = getattr(args, "api_key", None)
            profile = update_profile(
                paths,
                args.id,
                alias=args.alias,
                preset=getattr(args, "preset", None),
                priority=args.priority,
                enabled=enabled,
                notes=args.notes,
                api_key=raw_api_key if raw_api_key is not None else None,
                custom_name=("" if getattr(args, "clear_custom_name", False) else getattr(args, "custom_name", None)),
                link_fingerprint=getattr(args, "link_fingerprint", None),
            )
            payload: dict[str, object] = {"ok": True, "profile": profile.to_dict()}
            if raw_api_key is not None:
                payload["secret_masked"] = mask_secret(strip_secret_transport_prefix(raw_api_key))
            _remember_workbench_tab(paths, profile.tool)
            if as_json:
                _out(format_json(payload))
            else:
                _out(f"已更新 Key 档案: {profile.alias} ({profile.id})")
            return 0

        if sub == "delete":
            if not args.yes:
                report = list_profiles(paths)
                found = next((p for p in report["profiles"] if p["id"] == args.id), None)
                if found is None:
                    msg = f"未找到 Key 档案: {args.id}"
                    if as_json:
                        _out(format_json({"ok": False, "deleted": False, "id": args.id, "error": msg}))
                    else:
                        _out(f"[错误] {msg}", err=True)
                    return 1
                msg = (
                    f"预演：将移除供应商卡「{found['alias']}」（{found['id']}，{found['summary']}，"
                    f"密钥 {found['secret_masked']}）；密钥库主档与共享密文槽均保留（不修改 CLI 当前配置）；确认请加 --yes"
                )
                if as_json:
                    _out(format_json({
                        "ok": True,
                        "deleted": False,
                        "id": args.id,
                        "profile": found,
                        "message": msg,
                    }))
                else:
                    _out(msg)
                return 0
            pre_rep = list_profiles(paths)
            pre_found = next((p for p in pre_rep["profiles"] if p["id"] == args.id), None)
            deleted = delete_profile(paths, args.id)
            if deleted and pre_found:
                _remember_workbench_tab(paths, str(pre_found.get("tool") or ""))
            if not deleted:
                msg = f"未找到 Key 档案: {args.id}"
                if as_json:
                    _out(format_json({"ok": False, "deleted": False, "id": args.id, "error": msg}))
                else:
                    _out(f"[错误] {msg}", err=True)
                return 1
            if as_json:
                _out(format_json({"ok": True, "deleted": True, "id": args.id}))
            else:
                _out(f"已移除供应商卡: {args.id}（密钥库主档与共享密文已保留）")
            return 0

        if sub == "use":
            result = use_profile(
                paths,
                args.profile_id,
                dry_run=bool(args.dry_run),
                yes=bool(args.yes),
                force=bool(args.force),
                auto_fallback=bool(getattr(args, "auto_fallback", False)),
                timeout=float(getattr(args, "timeout", 8.0)),
            )
            if as_json:
                _out(format_json(result))
                return 0 if result.get("ok") else 1
            if result.get("ok"):
                _remember_workbench_tab(paths, str(result.get("tool") or ""))
            if result.get("diff"):
                _out(result["diff"].rstrip("\n"))
            _out(result.get("message") or result.get("error") or "")
            for err in result.get("errors") or []:
                _out(f"[错误] {err}", err=True)
            return 0 if result.get("ok") else 1

        if sub == "auto-switch":
            result = auto_switch(
                paths,
                tool=getattr(args, "tool", None),
                dry_run=bool(args.dry_run),
                yes=bool(args.yes),
                force=bool(args.force),
                timeout=float(getattr(args, "timeout", 8.0)),
            )
            if as_json:
                _out(format_json(result))
                return 0 if result.get("ok") else 1
            for r in result.get("results") or []:
                _out(f"[{r.get('tool')}] {r.get('message') or r.get('action')}")
                for c in r.get("candidates") or []:
                    mark = "可用" if c.get("healthy") else f"不可用({c.get('health')})"
                    _out(f"    - {c.get('alias')} ({c.get('id')}) {c.get('key_masked')}: {mark}")
                if r.get("write", {}).get("diff"):
                    _out(r["write"]["diff"].rstrip("\n"))
            _out(result.get("message") or "")
            return 0 if result.get("ok") else 1

        if sub == "dedupe":
            result = dedupe_keys(paths, dry_run=bool(args.dry_run), yes=bool(args.yes))
            if as_json:
                _out(format_json(result))
                return 0 if result.get("ok") else 1
            rows = [
                [
                    g["key_fingerprint"], g["secret_masked"], ", ".join(g.get("tools") or []),
                    str(len(g.get("member_ids") or [])), str(g.get("canonical_secret_name") or ""),
                    str(g.get("label") or "-"),
                ]
                for g in result.get("groups") or []
            ]
            if rows:
                _out(render_table(["指纹", "密钥(末4位)", "Agent", "卡数", "统一后密文槽", "主档"], rows))
            if result.get("backup_dir"):
                _out(f"备份目录: {result['backup_dir']}")
            _out(result["message"])
            return 0

        if sub == "account-add":
            result = add_key_account(
                paths,
                label=getattr(args, "label", None) or "",
                provider=args.provider,
                api_key=args.api_key,
                notes=getattr(args, "notes", None) or "",
            )
            if as_json:
                _out(format_json(result))
            else:
                _out(result.get("message") or "")
            return 0 if result.get("ok") else 1

        if sub == "alias":
            nk = strip_secret_transport_prefix(args.api_key).strip() if getattr(args, "api_key", None) else None
            result = set_key_account(
                paths,
                key_fingerprint=args.fingerprint,
                label=args.label,
                notes=getattr(args, "notes", None),
                new_api_key=nk if nk else None,
            )
            if as_json:
                _out(format_json(result))
            else:
                _out(result.get("message") or "已更新密钥主档")
            return 0 if result.get("ok") else 1

        if sub == "card-add":
            ak = strip_secret_transport_prefix(args.api_key).strip() if getattr(args, "api_key", None) else None
            card = create_card(
                paths,
                tool=args.tool,
                provider_id=args.provider,
                preset_name=getattr(args, "preset", None) or "",
                label=getattr(args, "label", None) or "",
                custom_name=getattr(args, "custom_name", None) or "",
                key_fingerprint=getattr(args, "key_fingerprint", None) or "",
                api_key=ak if ak else None,
                notes=getattr(args, "notes", None) or "",
            )
            _remember_workbench_tab(paths, card.tool)
            payload = {"ok": True, "id": card.id, "profile": card.to_dict(), "message": f"已新建供应商卡「{card.alias}」（{card.id}）"}
            if as_json:
                _out(format_json(payload))
            else:
                _out(payload["message"])
            return 0

        if sub == "card-duplicate":
            ak = strip_secret_transport_prefix(args.api_key).strip() if getattr(args, "api_key", None) else None
            result = duplicate_card(
                paths,
                args.id,
                new_label=getattr(args, "new_label", None) or "",
                target_tool=getattr(args, "target_tool", None),
                key_fingerprint=getattr(args, "key_fingerprint", None) or "",
                preset_name=getattr(args, "preset", None) or "",
                api_key=ak if ak else None,
            )
            _remember_workbench_tab(paths, str((result.get("profile") or {}).get("tool") or ""))
            if as_json:
                _out(format_json(result))
            else:
                _out(result.get("message") or f"已复制供应商卡 {result.get('id')}")
            return 0 if result.get("ok") else 1

        if sub == "distribute":
            raw_tools: list[str] = []
            for chunk in args.tools or []:
                for piece in str(chunk).split(","):
                    if piece.strip():
                        raw_tools.append(piece.strip())
            pmap: dict[str, str] = {}
            for chunk in (getattr(args, "presets", None) or []):
                for piece in str(chunk).split(","):
                    piece = piece.strip()
                    if piece and "=" in piece:
                        tk, pv = piece.split("=", 1)
                        if tk.strip() and pv.strip():
                            pmap[tk.strip()] = pv.strip()
            result = distribute_key_to_tools(
                paths,
                key_fingerprint=args.fingerprint,
                tools=raw_tools,
                presets=pmap or None,
                dry_run=bool(getattr(args, "dry_run", False)),
                yes=bool(args.yes),
                force=bool(getattr(args, "force", False)),
            )
            if as_json:
                _out(format_json(result))
            else:
                if result.get("diff"):
                    _out(result["diff"].rstrip("\n"))
                _out(result.get("message") or "")
                for r in result.get("results") or []:
                    _out(f"  - {r['tool']}: {r.get('status')} {r.get('message') or ''}")
            return 0 if result.get("ok") else 1

        if sub == "cleanup-stale":
            result = cleanup_stale_sync_artifacts(
                paths,
                dry_run=bool(getattr(args, "dry_run", False)),
                yes=bool(args.yes),
                force=bool(getattr(args, "force", False)),
            )
            if as_json:
                _out(format_json(result))
            else:
                if result.get("diff"):
                    _out(result["diff"].rstrip("\n"))
                _out(result.get("message") or "")
            return 0 if result.get("ok") else 1

        if sub == "lineage":
            date_err = _validate_date_args(args.date_from, args.date_to)
            if date_err:
                _out(format_json({"ok": False, "error": date_err}) if as_json else f"[错误] {date_err}", err=not as_json)
                return 2
            result = build_key_lineage(
                paths,
                fingerprint=args.fingerprint,
                tool=getattr(args, "tool", None),
                date_from=args.date_from,
                date_to=args.date_to,
            )
            if as_json:
                _out(format_json(result))
                return 0
            _out(f"共 {result['count']} 个密钥身份")
            for item in result["items"]:
                _out(
                    f"\n[{item.get('label') or item['key_fingerprint']}] ({item['key_fingerprint']}) {item['secret_masked']} · "
                    f"{', '.join(item['provider_names']) or '-'} · 档案 {len(item['profile_ids'])} 个 · "
                    f"当前生效 {', '.join(item['active_tools']) or '-'} · 切换记录 {item['switch_count']} 次"
                )
                for ag in item["agents"]:
                    tag = {"strict": "严格归因", "inferred": "同Agent推断", "current": "当前生效"}.get(ag["attribution"], "关联声明")
                    models_txt = ", ".join(f"{m['model']}({m['events']})" for m in ag["models"][:6]) or "-"
                    _out(f"  - {ag['tool']} [{tag}] 事件 {ag['events']} / Token {ag['total_tokens']}: {models_txt}")
            return 0

        if sub in ("import-legacy", "discover"):
            fn = discover_keys if sub == "discover" else import_legacy_keys
            result = fn(
                paths,
                dry_run=bool(args.dry_run),
                yes=bool(args.yes),
            )
            if as_json:
                _out(format_json(result))
                return 0
            rows = [
                [i["id"] or "-", i["alias"], i["tool"], i["provider"], i["preset"], i["masked"], i["source"], i["status"]]
                for i in result["items"]
            ]
            if rows:
                _out(render_table(["ID", "别名", "工具", "提供方", "预设", "密钥(末4位)", "来源", "状态"], rows))
            _out(result["message"])
            return 0
    except KeysError as exc:
        if as_json:
            _out(format_json({"ok": False, "error": str(exc)}))
        else:
            _out(f"[错误] {exc}", err=True)
        return 1
    return 1


def _cmd_price(args: argparse.Namespace) -> int:
    paths = get_paths()
    sub = args.price_cmd
    if sub == "list":
        pt = load_price_table(paths.config_path)
        if args.json:
            _out(format_json({
                "updated_at": pt.updated_at,
                "prices": [p.to_dict() for p in sorted(pt.prices.values(), key=lambda x: x.model)],
            }))
            return 0
        if not pt.prices:
            _out("尚未配置任何模型单价（未配置单价的模型在用量统计中会标注“未配置价格”）。")
            return 0
        rows = [
            [p.model, f"{p.input_price:.4f}", f"{p.output_price:.4f}", f"{p.cache_read_price:.4f}", f"{p.cache_write_price:.4f}"]
            for p in sorted(pt.prices.values(), key=lambda x: x.model)
        ]
        _out(render_table(["模型", "输入(元/1M)", "输出(元/1M)", "缓存读(元/1M)", "缓存写(元/1M)"], rows, ["left", "right", "right", "right", "right"]))
        if pt.updated_at:
            _out(f"更新时间: {pt.updated_at}")
        return 0

    if sub == "set":
        try:
            mp = set_model_price(
                paths.config_path,
                args.model,
                input_price=args.input,
                output_price=args.output,
                cache_read_price=args.cache_read,
                cache_write_price=args.cache_write,
            )
        except Exception as exc:
            if args.json:
                _out(format_json({"ok": False, "error": str(exc)}))
            else:
                _out(f"[错误] {exc}", err=True)
            return 1
        if args.json:
            _out(format_json({"ok": True, "price": mp.to_dict()}))
        else:
            _out(
                f"已更新价格: {mp.model} (输入={mp.input_price}, 输出={mp.output_price}, "
                f"缓存读={mp.cache_read_price}, 缓存写={mp.cache_write_price} 元/1M tokens)"
            )
        return 0

    if sub == "remove":
        if not remove_model_price(paths.config_path, args.model):
            msg = f"价格表中不存在模型: {args.model}"
            if args.json:
                _out(format_json({"ok": False, "error": msg}))
            else:
                _out(f"[错误] {msg}", err=True)
            return 1
        if args.json:
            _out(format_json({"ok": True, "removed": args.model}))
        else:
            _out(f"已移除模型价格: {args.model}")
        return 0
    return 1


def _cmd_usage(args: argparse.Namespace) -> int:
    date_err = _validate_date_args(args.date_from, args.date_to)
    if date_err:
        if args.json:
            _out(format_json({"ok": False, "error": date_err}))
        else:
            _out(f"[错误] {date_err}", err=True)
        return 2
    paths = get_paths()
    price_table = load_price_table(paths.config_path)
    tools = (args.tool,) if args.tool else TOOLS

    with UsageStore(paths.usage_db_path) as store:
        sync_stats = None
        if not args.no_sync:
            sync_stats = store.sync(paths, tools=tools, rebuild=bool(args.rebuild))
        summary = store.query_summary(
            group_by=args.by,
            date_from=args.date_from,
            date_to=args.date_to,
            tool_filter=args.tool,
            price_table=price_table,
        )

    if args.json:
        payload = dict(summary)
        if sync_stats is not None:
            payload["sync"] = {
                "files_scanned": sync_stats.files_scanned,
                "files_skipped": sync_stats.files_skipped,
                "files_reset": sync_stats.files_reset,
                "files_removed": sync_stats.files_removed,
                "events_seen": sync_stats.events_seen,
                "errors": sync_stats.errors or [],
            }
        _out(format_json(payload))
        return 0

    dim_label = {"day": "日期", "tool": "工具", "model": "模型", "project": "项目"}[args.by]
    rows = []
    for r in summary["rows"]:
        rows.append([
            r["key"],
            format_int(r["events"]),
            format_int(r["input_tokens"]),
            format_int(r["cache_read_tokens"]),
            format_int(r["cache_write_tokens"]),
            format_int(r["output_tokens"]),
            format_int(r["total_tokens"]),
            f"{r['cache_hit_rate'] * 100:.1f}%",
            r["cost_label"],
        ])
    if rows:
        _out(
            render_table(
                [dim_label, "事件", "输入(非缓存)", "缓存读", "缓存写", "输出", "总Token", "命中率", "估算成本"],
                rows,
                ["left", "right", "right", "right", "right", "right", "right", "right", "right"],
            )
        )
    else:
        _out("当前筛选区间暂无用量记录。")

    t = summary["totals"]
    _out(
        f"\n合计: {format_int(t['events'])} 事件 | 输入 {format_int(t['input_tokens'])} | "
        f"缓存读 {format_int(t['cache_read_tokens'])} | 缓存写 {format_int(t['cache_write_tokens'])} | "
        f"输出 {format_int(t['output_tokens'])} | 总计 {format_int(t['total_tokens'])} | "
        f"命中率 {t['cache_hit_rate'] * 100:.1f}% | 估算成本: {t['cost_label']}"
    )
    if sync_stats is not None:
        _out(
            f"同步: 扫描 {sync_stats.files_scanned} 个文件 / 跳过未变 {sync_stats.files_skipped} 个 / "
            f"重扫截断 {sync_stats.files_reset} 个 | 未识别行数: {summary['unrecognized_lines']}"
        )
        for e in (sync_stats.errors or []):
            _out(f"  [警告] {e}", err=True)
    else:
        _out(f"未识别行数: {summary['unrecognized_lines']}")
    if t["unpriced_models"]:
        _out(f"未配置价格模型: {', '.join(t['unpriced_models'])}（请用 `aicli price set` 录入）")
    return 0


def _cmd_export(args: argparse.Namespace) -> int:
    date_err = _validate_date_args(args.date_from, args.date_to)
    if date_err:
        if args.json:
            _out(format_json({"ok": False, "error": date_err}))
        else:
            _out(f"[错误] {date_err}", err=True)
        return 2
    paths = get_paths()
    mode = "detail" if args.by == "detail" else "summary"
    try:
        with UsageStore(paths.usage_db_path) as store:
            if not args.no_sync:
                store.sync(paths, tools=(args.tool,) if args.tool else TOOLS)
            result = export_usage_csv(
                store,
                reports_dir=paths.reports_dir,
                out_path=Path(args.out) if args.out else None,
                mode=mode,
                group_by=args.by,
                date_from=args.date_from,
                date_to=args.date_to,
                tool_filter=args.tool,
                price_table=load_price_table(paths.config_path),
            )
    except (OSError, ValueError) as exc:
        if args.json:
            _out(format_json({"ok": False, "error": str(exc)}))
        else:
            _out(f"[错误] {exc}", err=True)
        return 1
    if args.json:
        _out(format_json(result.to_dict()))
        return 0
    _out(f"已导出 {result.rows} 行到 {result.path}")
    _out(f"列: {', '.join(result.columns)}")
    return 0


_MODEL_SYNC_LABELS = {
    "ok": "正常",
    "skipped_no_url": "跳过（无 models_url）",
    "skipped_no_key": "跳过（无密钥）",
    "auth_failed": "鉴权失败",
    "no_endpoint": "无 /models 接口",
    "error": "检查失败",
}


def _cmd_models_sync(args: argparse.Namespace) -> int:
    paths = get_paths()
    if getattr(args, "apply", False):
        report = sync_and_add_models(
            paths,
            tool=args.tool,
            provider_filter=args.provider,
            apply=True,
            dry_run=bool(getattr(args, "dry_run", False)),
            yes=bool(getattr(args, "yes", False)),
            timeout=args.timeout,
        )
        if args.json:
            _out(format_json(report))
            return 0 if report["ok"] else 1
        if report.get("added"):
            rows = [[a["tool"], a["provider"], a["preset"], a["model"], a["description"]] for a in report["added"]]
            _out(render_table(["工具", "提供方", "预设名", "模型 ID", "说明"], rows))
        if report.get("diff"):
            _out(report["diff"].rstrip("\n"))
        _out(report["message"])
        return 0 if report["ok"] else 1

    report = run_models_sync(
        paths.config_path,
        SecretStore(paths.secrets_path),
        tools=(args.tool,) if args.tool else TOOLS,
        provider_filter=args.provider,
        timeout=args.timeout,
        paths=paths,
    )
    if args.json:
        _out(format_json(report))
        return 0 if report["ok"] else 1

    if not report["results"]:
        _out(report.get("message") or "没有可比对的本地方预设。")
    for r in report["results"]:
        _out(f"\n== {r['display_name']} ({r['provider']}) ==")
        _out(f"状态: {_MODEL_SYNC_LABELS.get(r['status'], r['status'])} | {r['message']}")
        _out(f"本地预设模型 {len(r['local_models'])} 个 / 远程模型 {len(r['remote_models'])} 个")
        if r["missing"]:
            _out("未在远程找到（疑似下线/改名）:")
            renamed = {h["old"]: h for h in r["renamed"]}
            for model in r["missing"]:
                refs = ", ".join(r["references"].get(model, []))
                hint = renamed.get(model)
                suffix = f"；疑似改名 → {hint['candidate']}（相似度 {hint['similarity']}）" if hint else ""
                _out(f"  - {model}（引用: {refs}）{suffix}")
        if r["added"]:
            _out("远程新增可用模型: " + ", ".join(r["added"]))
    _out(f"\n汇总: {report['drift_count']} 个本地模型未在远程找到，{report['error_count']} 个提供方检查失败。")
    return 0 if report["ok"] else 1


def _cmd_models(args: argparse.Namespace) -> int:
    paths = get_paths()
    sub = args.models_cmd
    as_json = bool(getattr(args, "json", False))
    try:
        if sub == "add":
            res = add_custom_model(
                paths,
                tool=args.tool,
                provider_id=args.provider,
                model=args.model,
                name=getattr(args, "name", None) or "",
                description=getattr(args, "description", None) or "",
                is_1m=bool(getattr(args, "is_1m", False)),
            )
            if as_json:
                _out(format_json(res))
            else:
                _out(res["message"])
            return 0
        if sub == "remove":
            if not args.yes:
                msg = f"预演：将移除自定义模型预设 {args.tool}/{args.name}；确认请加 --yes"
                if as_json:
                    _out(format_json({"ok": True, "removed": False, "tool": args.tool, "preset": args.name, "message": msg}))
                else:
                    _out(msg)
                return 0
            res = remove_custom_model(paths, tool=args.tool, name=args.name)
            if as_json:
                _out(format_json(res))
            else:
                _out(res["message"])
            return 0
    except ValueError as exc:
        if as_json:
            _out(format_json({"ok": False, "error": str(exc)}))
        else:
            _out(f"[错误] {exc}", err=True)
        return 1
    return 1


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _cmd_creds_health(args: argparse.Namespace) -> int:
    paths = get_paths()
    sub = args.creds_cmd or "list"
    as_json = bool(getattr(args, "json", False))
    try:
        if sub == "list":
            report = health_report(paths.creds_path, window_days=getattr(args, "window", WARN_WINDOW_DAYS))
            if as_json:
                _out(format_json(report))
                return 0
            if not report["items"]:
                _out("尚未登记凭据；用 `aicli creds-health add --id ... --kind ... --expires YYYY-MM-DD` 登记。")
                return 0
            rows = [
                [
                    i["id"],
                    i["kind_label"],
                    i["label"],
                    i["customer"] or "-",
                    i["expires_on"],
                    i["status"],
                    i["message"],
                ]
                for i in report["items"]
            ]
            _out(render_table(["ID", "类型", "名称", "客户", "到期日", "状态", "剩余"], rows))
            for alert in report["alerts"]:
                _out(f"  {alert}")
            return 0

        if sub == "add":
            item = CredItem(
                id=args.id,
                kind=args.kind,
                label=args.label or args.id,
                customer=args.customer or "",
                expires_on=args.expires,
                renew_hint=args.hint or "",
                path=args.path or "",
                command=args.command or "",
                git_check_url=args.git_check or "",
                updated_at=_now_iso(),
            )
            add_item(paths.creds_path, item)
            if as_json:
                _out(format_json({"ok": True, "item": item.to_dict()}))
            else:
                _out(f"已登记凭据元数据: {item.id}（{KIND_LABELS[item.kind]}，到期 {item.expires_on}）")
            return 0

        if sub == "update":
            changes = {
                "expires_on": args.expires,
                "label": args.label,
                "customer": args.customer,
                "renew_hint": args.hint,
                "path": args.path,
                "command": args.command,
                "git_check_url": args.git_check,
            }
            changes = {k: v for k, v in changes.items() if v is not None}
            if not changes:
                raise CredsHealthError("update 至少需要提供一个待修改字段")
            item = update_item(paths.creds_path, args.id, **changes)
            if as_json:
                _out(format_json({"ok": True, "item": item.to_dict()}))
            else:
                _out(f"已更新凭据登记: {item.id}（到期 {item.expires_on}）")
            return 0

        if sub == "remove":
            if not args.yes:
                if as_json:
                    _out(format_json({"ok": False, "removed": False, "id": args.id, "message": "未确认删除，请加 --yes"}))
                else:
                    _out(f"确认删除凭据登记 {args.id} 请加 --yes（未执行）。")
                return 0
            removed = remove_item(paths.creds_path, args.id)
            if not removed:
                raise CredsHealthError(f"未找到凭据登记: {args.id}")
            if as_json:
                _out(format_json({"ok": True, "removed": True, "id": args.id}))
            else:
                _out(f"已删除凭据登记: {args.id}")
            return 0

        if sub == "run":
            raw = next((i for i in load_items(paths.creds_path) if i.id == args.id), None)
            if raw is None:
                raise CredsHealthError(f"未找到凭据登记: {args.id}")
            if not args.yes:
                if as_json:
                    _out(format_json({
                        "ok": False,
                        "executed": False,
                        "id": args.id,
                        "command": raw.command,
                        "git_check_url": raw.git_check_url,
                        "message": "未执行，请加 --yes 确认运行续期命令",
                    }))
                else:
                    _out(f"预演: 将执行 {raw.command or '（未配置续期命令）'}"
                         + (f"，随后校验 git 访问 {raw.git_check_url}" if raw.git_check_url else ""))
                    _out("确认执行请加 --yes。")
                return 0
            result = run_renewal(raw, command_timeout=float(args.timeout))
            if as_json:
                _out(format_json({"id": args.id, **result}))
            else:
                _out(result["message"])
                tail = result.get("output_tail") or ""
                if tail:
                    _out(tail[-1200:])
            return 0 if result["ok"] else 1
    except CredsHealthError as exc:
        if as_json:
            _out(format_json({"ok": False, "error": str(exc)}))
        else:
            _out(f"[错误] {exc}", err=True)
        return 1
    return 1


def _cmd_report(args: argparse.Namespace) -> int:
    date_err = _validate_date_args(args.date_from, args.date_to)
    if date_err:
        if args.json:
            _out(format_json({"ok": False, "error": date_err}))
        else:
            _out(f"[错误] {date_err}", err=True)
        return 2
    paths = get_paths()
    price_table = load_price_table(paths.config_path)
    out_path = Path(args.out) if args.out else None

    with UsageStore(paths.usage_db_path) as store:
        if not args.no_sync:
            store.sync(paths)
        report_file = generate_html_report(
            store,
            price_table,
            date_from=args.date_from,
            date_to=args.date_to,
            out_path=out_path,
            reports_dir=paths.reports_dir,
        )

    opened = False
    if not args.no_open:
        try:
            opened = bool(webbrowser.open(report_file.resolve().as_uri()))
        except Exception:
            opened = False

    if args.json:
        _out(format_json({"ok": True, "report_path": str(report_file), "opened": opened}))
        return 0
    _out(f"已生成离线 HTML 报告: {report_file}")
    if args.no_open:
        _out("已按 --no-open 跳过自动打开。")
    return 0


def _highlight_terminal(text: str, terms: Sequence[str], *, use_color: bool) -> str:
    if not use_color or not terms:
        return text
    uniq = sorted({t for t in terms if t}, key=len, reverse=True)
    if not uniq:
        return text
    pat = re.compile("(" + "|".join(re.escape(t) for t in uniq) + ")", re.IGNORECASE)
    return pat.sub(lambda m: f"\x1b[1;33m{m.group(0)}\x1b[0m", text)


def _format_bytes_human(num: int) -> str:
    val = float(max(0, int(num or 0)))
    if val < 1024:
        return f"{int(val)} B"
    if val < 1024 * 1024:
        return f"{val / 1024:.1f} KB"
    return f"{val / (1024 * 1024):.2f} MB"


def _cmd_chat(args: argparse.Namespace) -> int:
    paths = get_paths()
    sub = args.chat_cmd
    as_json = bool(getattr(args, "json", False))

    if sub == "index":
        res = sync_chat_index(
            paths,
            full=bool(args.full),
            tool=args.tool,
            include_thinking=bool(args.include_thinking),
            include_subagents=bool(args.include_subagents),
        )
        if as_json:
            _out(format_json(res))
            return 0 if res.get("ok") else 1
        _out(str(res.get("message") or ""))
        _out(f"索引库: {res.get('db_path')}")
        if res.get("malformed_lines"):
            _out(f"畸形跳过行数: {res['malformed_lines']}")
        return 0 if res.get("ok") else 1

    if sub == "search":
        date_err = _validate_date_args(args.date_from, args.date_to)
        if date_err:
            _out(format_json({"ok": False, "error": date_err}) if as_json else f"[错误] {date_err}", err=not as_json)
            return 2
        query_text = " ".join(args.query).strip()
        res = search_chat_messages(
            paths,
            query=query_text,
            tool=args.tool,
            project=args.project,
            role=args.role,
            date_from=args.date_from,
            date_to=args.date_to,
            path_substr=args.path_substr,
            sort=args.sort,
            limit=int(args.limit),
            write_last=True,
        )
        if as_json:
            _out(format_json(res))
            return 0
        if not res.get("indexed"):
            _out(str(res.get("message") or "尚未建立会话索引，请先执行 `aicli chat index`。"))
            return 0
        results = res.get("results") or []
        if not results:
            _out(f"未找到与「{query_text}」匹配的会话记录。")
            return 0
        use_color = (not args.no_color) and (not os.environ.get("NO_COLOR")) and sys.stdout.isatty()
        hl_terms = res.get("highlight_terms") or []
        role_map = {"user": "提问", "assistant": "回复", "thinking": "思考"}
        for item in results:
            snip = _highlight_terminal(item["snippet"], hl_terms, use_color=use_color)
            _out(
                f"[{item['index']}] {item['tool']} | {item['project']} | "
                f"{item['time'] or '-'} | {role_map.get(item['role'], item['role'])} | "
                f"Turn {item['turn_index']} | {item['session_id'][:12]}"
            )
            _out(f"    {snip}")
        _out(f"\n共命中 {len(results)} 条（可用 `aicli chat open <序号>` 恢复原会话，或 `aicli chat show <session-id>:<turn>` 查看完整问答）。")
        return 0

    if sub == "show":
        res = get_session_detail(paths, target=args.target, full=bool(args.full))
        if as_json:
            _out(format_json(res))
            return 0 if res.get("ok") else 1
        if not res.get("ok"):
            _out(f"[错误] {res.get('error')}", err=True)
            return 1
        sess = res["session"]
        _out(f"会话: {sess['session_id']} ({sess['tool']})")
        _out(f"项目: {sess['project']} | 工作目录: {sess['cwd'] or '-'} | 模型: {sess['model'] or '-'}")
        _out(f"时间: {sess['started_at'] or '-'} ~ {sess['updated_at'] or '-'} | 轮次数: {sess['turn_count']}")
        _out(f"文件: {sess['source_file']}")
        role_map = {"user": "用户", "assistant": "助手", "thinking": "思考"}
        for turn in res.get("turns") or []:
            _out(f"\n== Turn {turn['turn_index']} ==")
            for m in turn.get("messages") or []:
                ts_note = f" ({m['time']})" if m.get("time") else ""
                _out(f"[{role_map.get(m['role'], m['role'])}{ts_note}]")
                _out(str(m.get("text") or ""))
        if res.get("has_truncated"):
            _out("\n提示: 部分消息已截断，追加 --full 可查看完整文本。")
        return 0

    if sub == "open":
        detach = bool(as_json or not sys.stdin.isatty())
        res = open_session(paths, args.target, detach=detach)
        if as_json:
            _out(format_json(res))
            return 0 if res.get("ok") else 1
        if not res.get("ok"):
            _out(f"[错误] {res.get('error')}", err=True)
            return 1
        _out(str(res.get("message") or ""))
        return 0

    if sub == "sessions":
        res = list_chat_sessions(
            paths,
            tool=args.tool,
            project=args.project,
            limit=int(args.limit),
        )
        if as_json:
            _out(format_json(res))
            return 0
        if not res.get("indexed"):
            _out(str(res.get("message") or "尚未建立会话索引，请先执行 `aicli chat index`。"))
            return 0
        sessions = res.get("sessions") or []
        if not sessions:
            _out("暂无已索引的会话。")
            return 0
        rows = [
            [
                s["tool"],
                s["project"],
                s["session_id"][:12],
                str(s["turn_count"]),
                s["updated_at"] or "-",
                (s["summary"] or "-")[:48],
            ]
            for s in sessions
        ]
        _out(render_table(["工具", "项目", "会话ID", "轮次", "更新时间", "首句摘要"], rows))
        return 0

    if sub == "export":
        out_p = Path(args.out) if args.out else None
        res = export_session_markdown(paths, args.session, out_path=out_p)
        if as_json:
            _out(format_json(res))
            return 0 if res.get("ok") else 1
        if not res.get("ok"):
            _out(f"[错误] {res.get('error')}", err=True)
            return 1
        _out(str(res.get("message") or f"已导出: {res.get('path')}"))
        return 0

    if sub == "stats":
        res = get_chat_stats(paths)
        if as_json:
            _out(format_json(res))
            return 0
        _out(f"会话索引库: {res['db_path']} ({'已建立' if res['indexed'] else '尚未建立'})")
        if res["indexed"]:
            _out(
                f"规模: {format_int(res['session_count'])} 会话 / {format_int(res['message_count'])} 消息 / "
                f"{format_int(res['file_count'])} 文件 / {format_int(res['failure_count'])} 失败跳过 / "
                f"体积 {_format_bytes_human(res['db_size_bytes'])}"
            )
            by_tool = res.get("by_tool") or {}
            _out("按工具: " + " | ".join(f"{t}={by_tool.get(t, 0)}" for t in CHAT_TOOLS))
            if res.get("last_indexed_at"):
                _out(f"上次索引: {res['last_indexed_at']}（耗时 {res['last_duration_ms']} ms）")
        _out(f"隐私提示: {res['privacy_notice']}")
        return 0

    if sub == "failures":
        res = list_chat_failures(paths, limit=int(args.limit))
        if as_json:
            _out(format_json(res))
            return 0
        fails = res.get("failures") or []
        if not fails:
            _out("暂无解析失败或跳过记录。" if res.get("indexed") else "尚未建立会话索引（chat.db 不存在）。")
            return 0
        rows = [[f["reason"], _format_bytes_human(f["size"]), f["seen_at"], f["path"]] for f in fails]
        _out(render_table(["原因", "大小", "记录时间", "路径"], rows))
        return 0

    if sub == "view":
        date_err = _validate_date_args(args.date_from, args.date_to)
        if date_err:
            _out(format_json({"ok": False, "error": date_err}) if as_json else f"[错误] {date_err}", err=not as_json)
            return 2
        res = build_chat_view(
            paths,
            query=args.query or "",
            tool=args.tool,
            project=args.project,
            role=args.role,
            date_from=args.date_from,
            date_to=args.date_to,
            path_substr=args.path_substr,
            sort=args.sort,
            limit=int(args.limit),
            session=args.session,
            turn=args.turn,
            full=bool(args.full),
        )
        _out(format_json(res))
        return 0

    return 1


def _read_hook_payload() -> dict | None:
    """Read an optional JSON payload (e.g. Claude Code Stop hook) from non-tty stdin."""
    try:
        if sys.stdin is None or sys.stdin.isatty():
            return None
        raw = sys.stdin.read()
    except Exception:
        return None
    text = (raw or "").strip()
    if not text:
        return None
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _archive_state_badge(item: dict) -> str:
    state = str(item.get("state") or "")
    if state == "archived":
        return "✓已存"
    if state == "recommended":
        return "★推荐"
    return "已评估" if item.get("evaluated") else "未存"


def _cmd_archive(args: argparse.Namespace) -> int:
    paths = get_paths()
    sub = args.archive_cmd
    as_json = bool(getattr(args, "json", False))
    vault = resolve_vault(paths)

    if sub == "scan":
        res = archive_scan(
            paths,
            vault=vault,
            tool=args.tool,
            limit=int(args.limit),
            include_archived=bool(args.all),
        )
        if as_json:
            _out(format_json(res))
            return 0
        _out(str(res.get("message") or ""))
        _out(f"知识库: {res.get('vault')} | 台账: {res.get('ledger_path')}")
        candidates = res.get("candidates") or []
        if not candidates:
            return 0
        rows = [
            [
                str(c["index"]),
                _archive_state_badge(c),
                c["tool"],
                c["project"],
                str(c["turn_count"]),
                c["updated_at"] or "-",
                str(c["score"]),
                c["title"],
            ]
            for c in candidates
        ]
        _out(render_table(["序号", "状态", "工具", "项目", "轮次", "更新时间", "分", "标题"], rows))
        for c in candidates:
            if c.get("state") == "recommended" and c.get("reasons"):
                _out(f"  ★ [#{c['index']}] {c['title']} — {'；'.join(c['reasons'])}")
        _out("\n提示：`aicli archive save <序号>` 单条归档，`aicli archive save --rec` 一键存全部推荐。")
        return 0

    if sub == "save":
        payload = _read_hook_payload() if args.current else None
        ids = [x.strip() for x in (args.ids or "").split(",") if x.strip()]
        if args.session_id:
            ids.insert(0, str(args.session_id).strip())
        ids = ids or None
        targets = [args.target] if args.target else None
        res = save_archive(
            paths,
            vault=vault,
            targets=targets,
            ids=ids,
            rec=bool(args.rec),
            current=bool(args.current),
            auto=bool(args.auto),
            title=args.title,
            tool=args.tool,
            payload=payload,
        )
        if getattr(args, "quiet", False) and not as_json:
            return 0 if res.get("ok") else 1
        if as_json:
            _out(format_json(res))
            return 0 if res.get("ok") else 1
        _out(str(res.get("message") or ""))
        for item in res.get("saved") or []:
            _out(f"  ✓ {item.get('title')} -> {item.get('note_path')}")
        for item in res.get("skipped") or []:
            label = item.get("title") or item.get("session_id") or item.get("target") or "-"
            _out(f"  - {label}: {item.get('message') or item.get('reason')}")
        if not res.get("ok") and res.get("error"):
            _out(f"[错误] {res['error']}", err=True)
        return 0 if res.get("ok") else 1

    if sub == "list":
        res = archive_list(vault, limit=int(args.limit))
        if as_json:
            _out(format_json(res))
            return 0
        entries = res.get("entries") or []
        _out(str(res.get("message") or ""))
        _out(f"台账: {res.get('ledger_path')}")
        if entries:
            rows = [
                [e["archived_at"] or "-", e["source_label"], e["project"] or "-", e["title"], e["note_path"]]
                for e in entries
            ]
            _out(render_table(["归档时间", "来源", "项目", "标题", "落盘文件"], rows))
        return 0

    if sub == "status":
        res = archive_status(paths, vault=vault)
        if as_json:
            _out(format_json(res))
            return 0
        _out(str(res.get("message") or ""))
        _out(f"知识库: {res.get('vault')}")
        _out(f"台账: {res.get('ledger_path')}")
        if not res.get("indexed"):
            _out("提示：尚未建立会话索引，可执行 `aicli chat index` 后重新查看。")
        return 0

    if sub == "report":
        res = build_report(paths, vault, write=True)
        if as_json:
            _out(format_json(res))
            return 0
        blocks = res.get("blocks") or {}
        inbox = blocks.get("inbox") or {}
        captures = blocks.get("captures") or {}
        totals = res.get("totals") or {}
        _out(f"知识库周报 {res.get('week')}（{res.get('week_start')} ~ {res.get('week_end')}）")
        _out(f"收件箱：待整理 {inbox.get('untriaged', 0)} / 总计 {inbox.get('total', 0)} / 已打标 {inbox.get('tagged', 0)}")
        _out(f"本周捕获：{captures.get('this_week', 0)}（收件箱本周新增 {captures.get('inbox_this_week', 0)}）")
        by_source = totals.get("by_source") or []
        if by_source:
            _out("已存总量 " + str(totals.get("archived", 0)) + "：" + " | ".join(f"{s['label']} {s['count']}（{s['share']}%）" for s in by_source))
        else:
            _out("已存总量 0")
        _out(f"周报已写入: {res.get('report_path')}")
        return 0

    if sub == "view":
        res = build_archive_view(
            paths,
            vault=vault,
            status=args.status,
            limit=int(args.limit),
            tab=getattr(args, "tab", "sessions") or "sessions",
        )
        _out(format_json(res))
        return 0

    return 1


def _cmd_jot(args: argparse.Namespace) -> int:
    paths = get_paths()
    body = ""
    if args.clip:
        body = read_clipboard_text()
    elif args.paste:
        try:
            body = sys.stdin.read() if sys.stdin is not None and not sys.stdin.isatty() else ""
        except Exception:
            body = ""
    extra = " ".join(args.body or []).strip()
    if extra:
        body = f"{body.rstrip()}\n\n{extra}".strip() if body.strip() else extra
    res = jot_note(
        paths,
        vault=resolve_vault(paths),
        title=args.title or "",
        body=body,
        kind=args.kind,
    )
    if args.json:
        _out(format_json(res))
        return 0
    _out(str(res.get("message") or ""))
    _out(f"文件: {res.get('path')}")
    return 0


def _cmd_doctor(args: argparse.Namespace) -> int:
    paths = get_paths()
    report = run_doctor(paths)
    if args.json:
        _out(format_json(report))
        return 0 if report["ok"] else 1

    _out(f"AI CLI 控制台体检 (Python {report['python_version']}, {report['platform']})")
    _out(f"用户配置: {report['config_path']} ({'存在' if report['config_exists'] else '尚未创建，使用内置默认'})")
    sec = report["secrets"]
    _out(
        f"DPAPI 密钥库: 可用={sec['dpapi_available']} | 文件存在={sec['secrets_file_exists']} | "
        f"已存密钥数={sec['secrets_count']}"
    )
    if sec["secrets"]:
        for item in sec["secrets"]:
            _out(f"  - {item['name']}: {item['masked']} ({item['updated_at']})")

    _out("\n== 工具配置与旧脚本对比 ==")
    rows = []
    for tool in TOOLS:
        tr = report["tools"][tool]
        st = tr["status"]
        dr = tr["legacy_drift"]
        drift_str = (
            "一致" if dr["in_legacy_script"] is True
            else ("不一致" if dr["in_legacy_script"] is False else ("无旧脚本" if not dr["script_exists"] else "-"))
        )
        if not tr.get("sessions_supported", True):
            sessions_str = "不支持"
        elif not tr["sessions_exists"]:
            sessions_str = "尚无日志"
        elif tr["sessions_readable"]:
            sessions_str = f"{tr['sessions_file_count']} 文件"
        else:
            sessions_str = "不可读"
        rows.append([
            tool,
            "可解析" if (st["exists"] and st["parseable"]) else ("不存在" if not st["exists"] else "失败"),
            st["primary_model"],
            st["secret_masked"],
            drift_str,
            f"{tr['backup_count']} ({tr['latest_backup'] or '-'})",
            sessions_str,
        ])
    _out(render_table(["工具", "配置", "主模型", "密钥(末4位)", "与旧脚本", "备份数(最新)", "日志"], rows))

    u = report["usage"]
    _out(
        f"\n用量缓存: {u['db_path']} ({'存在' if u['db_exists'] else '未建立'}) | "
        f"已配价格模型={u['prices_configured']} | 未配价={len(u['unpriced_models'])}"
    )
    if u["unrecognized_by_tool"]:
        _out(f"未识别行数: {u['unrecognized_by_tool']}")

    creds = report.get("creds") or {}
    if creds.get("items"):
        _out(f"\n凭据到期登记: {creds['path']}（{len(creds['items'])} 项，提前 {creds.get('window_days', 7)} 天提醒）")
        for alert in creds.get("alerts", []):
            _out(f"  {alert}", err=alert.startswith("[过期]"))
    if report["warnings"]:
        _out("\n提示/警告:")
        for w in report["warnings"]:
            _out(f"  [!] {w}")
    if report["issues"]:
        _out("\n问题（需处理）:", err=True)
        for iss in report["issues"]:
            _out(f"  [X] {iss}", err=True)
        return 1
    _out("\n体检通过，未发现阻断性错误。")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aicli",
        description="AI CLI 控制台：统一管理 Claude Code、Codex 与 Kimi Code 的预设、DPAPI 密钥、护栏、探活与 token 用量。",
    )
    parser.add_argument("--version", action="version", version=f"aicli {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_status = sub.add_parser("status", help="查看三个工具当前配置状态（密钥仅显示末4位）")
    p_status.add_argument("tool", nargs="?", choices=TOOLS)
    p_status.add_argument("--json", action="store_true")
    p_status.set_defaults(func=_cmd_status)

    p_prov = sub.add_parser("providers", help="列出或校验提供方与预设目录")
    p_prov.add_argument("--check", action="store_true", help="运行端点与 1M 上下文护栏校验")
    p_prov.add_argument("--tool", choices=TOOLS)
    p_prov.add_argument("--provider", help="只列出指定提供方 ID 的信息与预设")
    p_prov.add_argument("--json", action="store_true")
    p_prov.set_defaults(func=_cmd_providers)

    p_use = sub.add_parser("use", help="切换指定工具到预设（默认只预览 diff，加 --yes 才落盘）")
    p_use.add_argument("tool", choices=TOOLS)
    p_use.add_argument("preset")
    p_use.add_argument("--dry-run", action="store_true", help="只打印脱敏差异，不写入")
    p_use.add_argument("--yes", action="store_true", help="确认落盘写入")
    p_use.add_argument("--force", action="store_true", help="在检测到外部修改时仍强制覆盖")
    p_use.add_argument("--json", action="store_true")
    p_use.set_defaults(func=_cmd_use)

    p_sf = sub.add_parser("sync-from", help="以某个 Agent 的当前模型/提供方/Key 为准，覆盖其他支持的 Agent")
    p_sf.add_argument("source", nargs="?", choices=TOOLS, default="claude", help="基准 Agent 工具（默认 claude）")
    p_sf.add_argument("--targets", help="仅同步到指定工具（逗号分隔，如 codex,kimi）")
    p_sf.add_argument("--include-unconfigured", action="store_true", help="同时初始化尚未存在配置文件的受支持工具")
    p_sf.add_argument("--dry-run", action="store_true", help="只预览脱敏差异，不写入")
    p_sf.add_argument("--yes", action="store_true", help="确认落盘覆盖")
    p_sf.add_argument("--force", action="store_true", help="在检测到外部修改时仍强制覆盖")
    p_sf.add_argument("--keep-target-key", action="store_true", help="只复制模型/提供方配置，保留各目标端当前密钥")
    p_sf.add_argument("--json", action="store_true")
    p_sf.set_defaults(func=_cmd_sync_from)

    p_rst = sub.add_parser("reset", help="一键重置某个或全部 Agent 回官方默认登录账号")
    p_rst.add_argument("tool", nargs="?", choices=TOOLS, help="要重置的 Agent 工具")
    p_rst.add_argument("--all", action="store_true", help="重置全部已配置的 Agent 工具")
    p_rst.add_argument("--dry-run", action="store_true", help="只预览脱敏差异，不写入")
    p_rst.add_argument("--yes", action="store_true", help="确认落盘重置")
    p_rst.add_argument("--force", action="store_true", help="在检测到外部修改时仍强制覆盖")
    p_rst.add_argument("--json", action="store_true")
    p_rst.set_defaults(func=_cmd_reset)

    p_res = sub.add_parser("restore", help="回滚配置到最新或指定备份（回滚前再次备份当前状态）")
    p_res.add_argument("tool", choices=TOOLS)
    p_res.add_argument("backup_id", nargs="?")
    p_res.add_argument("--list", action="store_true", help="列出可用备份")
    p_res.add_argument("--dry-run", action="store_true")
    p_res.add_argument("--yes", action="store_true")
    p_res.add_argument("--force", action="store_true")
    p_res.add_argument("--json", action="store_true")
    p_res.set_defaults(func=_cmd_restore)

    p_test = sub.add_parser("test", help="探测当前配置端点连通性、鉴权与模型是否存在（不发对话）")
    p_test.add_argument("tool", nargs="?", choices=TOOLS)
    p_test.add_argument("--timeout", type=float, default=10.0)
    p_test.add_argument("--json", action="store_true")
    p_test.set_defaults(func=_cmd_test)

    p_sec = sub.add_parser("secrets", help="管理 DPAPI 加密密钥库")
    sec_sub = p_sec.add_subparsers(dest="secrets_cmd", required=True)
    p_sec_list = sec_sub.add_parser("list", help="列出密钥名称与掩码（末4位）")
    p_sec_list.add_argument("--json", action="store_true")
    p_sec_set = sec_sub.add_parser("set", help="安全录入密钥到 DPAPI（不提供明文参数）")
    p_sec_set.add_argument("name")
    g_src = p_sec_set.add_mutually_exclusive_group()
    g_src.add_argument("--from-env", help="从指定环境变量读取密钥值")
    g_src.add_argument("--stdin", action="store_true", help="从标准输入读取密钥值")
    p_sec_set.add_argument("--json", action="store_true")
    p_sec_del = sec_sub.add_parser("delete", help="删除密钥")
    p_sec_del.add_argument("name")
    p_sec_del.add_argument("--yes", action="store_true")
    p_sec_del.add_argument("--json", action="store_true")
    p_sec_imp = sec_sub.add_parser("import", help="从现有 CLI 配置导入密钥到 DPAPI")
    p_sec_imp.add_argument("--dry-run", action="store_true")
    p_sec_imp.add_argument("--yes", action="store_true")
    p_sec_imp.add_argument("--overwrite", action="store_true", help="覆盖 DPAPI 中已存在但值不同的同名密钥")
    p_sec_imp.add_argument("--json", action="store_true")
    p_sec.set_defaults(func=_cmd_secrets)

    p_ov = sub.add_parser("overview", help="总览：三工具状态、Key 档案与近 N 天每日 Token 消耗")
    p_ov.add_argument("--days", type=int, default=14, help="统计最近天数（1-90，默认 14）")
    p_ov.add_argument("--no-sync", action="store_true", help="跳过日志增量扫描，仅查询缓存")
    p_ov.add_argument("--json", action="store_true")
    p_ov.set_defaults(func=_cmd_overview)

    p_keys = sub.add_parser("keys", help="多 Key 档案管理：别名、一键切换与健康自动切换")
    p_keys.add_argument("--json", action="store_true")
    keys_sub = p_keys.add_subparsers(dest="keys_cmd", required=True)

    p_k_list = keys_sub.add_parser("list", help="列出 Key 档案（密钥仅显示末4位）与当前使用状态")
    p_k_list.add_argument("--tool", choices=TOOLS)
    p_k_list.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_k_add = keys_sub.add_parser("add", help="登记一个带别名的 Key 档案（可同时录入密钥）")
    p_k_add.add_argument("--id", help="档案 ID（可选，留空自动生成）")
    p_k_add.add_argument("--alias", required=True, help="显示别名，如 蚂蚁预付费 / DeepSeek 原生")
    p_k_add.add_argument("--tool", required=True, choices=TOOLS)
    p_k_add.add_argument("--provider", required=True, help="提供方 ID，如 antdigital / deepseek / volc")
    p_k_add.add_argument("--preset", help="切换时使用的预设名（可选，留空自动选默认预设）")
    p_k_add.add_argument("--priority", type=int, default=None, help="优先级（数字越小越优先，自动切换按此排序）")
    p_k_add.add_argument("--notes", help="备注")
    g_add = p_k_add.add_mutually_exclusive_group()
    g_add.add_argument("--api-key", help="直接加密写入 DPAPI 的密钥值（供本机 WebUI 密码框使用，建议前缀 secret=）")
    g_add.add_argument("--from-env", help="从环境变量读取密钥值")
    g_add.add_argument("--stdin", action="store_true", help="从标准输入读取密钥值")
    p_k_add.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_k_sec = keys_sub.add_parser("set-secret", help="为 Key 档案安全录入/更新密钥")
    p_k_sec.add_argument("id")
    g_sec = p_k_sec.add_mutually_exclusive_group()
    g_sec.add_argument("--api-key", help="直接加密写入 DPAPI 的密钥值（供本机 WebUI 密码框使用，建议前缀 secret=）")
    g_sec.add_argument("--from-env", help="从环境变量读取密钥值")
    g_sec.add_argument("--stdin", action="store_true", help="从标准输入读取密钥值")
    p_k_sec.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_k_upd = keys_sub.add_parser("update", help="修改别名、预设、优先级、备注、密钥或启用状态")
    p_k_upd.add_argument("id")
    p_k_upd.add_argument("--alias")
    p_k_upd.add_argument("--preset")
    p_k_upd.add_argument("--priority", type=int)
    p_k_upd.add_argument("--notes")
    p_k_upd.add_argument("--custom-name", help="卡片级显示名覆盖")
    p_k_upd.add_argument("--clear-custom-name", action="store_true", help="清除卡片显示名覆盖，恢复跟随密钥主档别名")
    p_k_upd.add_argument("--link-fingerprint", help="改绑到密钥库中另一把 Key 的指纹")
    p_k_upd.add_argument("--api-key", help="更新加密存入 DPAPI 的密钥值（建议前缀 secret=）")
    p_k_upd.add_argument("--enable", action="store_true")
    p_k_upd.add_argument("--disable", action="store_true")
    p_k_upd.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_k_del = keys_sub.add_parser("delete", help="移除一张供应商卡（保留密钥库主档与共享密文槽）")
    p_k_del.add_argument("id")
    p_k_del.add_argument("--yes", action="store_true")
    p_k_del.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_k_use = keys_sub.add_parser("use", help="一键切换某个 Key 档案（先预演，加 --yes 落盘）")
    p_k_use.add_argument("profile_id")
    p_k_use.add_argument("--dry-run", action="store_true")
    p_k_use.add_argument("--yes", action="store_true")
    p_k_use.add_argument("--force", action="store_true")
    p_k_use.add_argument("--auto-fallback", action="store_true", help="目标 Key 不健康时自动回退到下一个健康档案")
    p_k_use.add_argument("--timeout", type=float, default=8.0)
    p_k_use.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_k_auto = keys_sub.add_parser("auto-switch", help="探测所有 Key 档案健康状态，当前不健康时自动切到下一个健康档案")
    p_k_auto.add_argument("--tool", choices=TOOLS)
    p_k_auto.add_argument("--dry-run", action="store_true")
    p_k_auto.add_argument("--yes", action="store_true")
    p_k_auto.add_argument("--force", action="store_true")
    p_k_auto.add_argument("--timeout", type=float, default=8.0)
    p_k_auto.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_k_imp = keys_sub.add_parser("import-legacy", help="从旧切换脚本与当前 CLI 配置导入 Key 为带别名的档案")
    p_k_imp.add_argument("--dry-run", action="store_true")
    p_k_imp.add_argument("--yes", action="store_true")
    p_k_imp.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_k_disc = keys_sub.add_parser("discover", help="自动扫描各 Agent 配置、环境变量与旧脚本，发现并导入 Key")
    p_k_disc.add_argument("--dry-run", action="store_true")
    p_k_disc.add_argument("--yes", action="store_true")
    p_k_disc.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_k_dedup = keys_sub.add_parser("dedupe", help="统一同一把物理密钥的 DPAPI 密文槽位：绝不删除任何供应商卡（自动备份）")
    p_k_dedup.add_argument("--dry-run", action="store_true")
    p_k_dedup.add_argument("--yes", action="store_true")
    p_k_dedup.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_k_lin = keys_sub.add_parser("lineage", help="只读查询 密钥 -> Agent -> 大模型 使用溯源（含严格归因与推断标识）")
    p_k_lin.add_argument("--fingerprint", help="按密钥指纹过滤（支持前 4 位以上前缀）")
    p_k_lin.add_argument("--tool", choices=TOOLS, help="按 Agent 工具过滤")
    p_k_lin.add_argument("--from", dest="date_from", help="起始日期 YYYY-MM-DD")
    p_k_lin.add_argument("--to", dest="date_to", help="结束日期 YYYY-MM-DD")
    p_k_lin.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_k_accadd = keys_sub.add_parser("account-add", help="向密钥库直接录入一把新 Key 主档（暂不建 Agent 卡片）")
    p_k_accadd.add_argument("--label", help="主档别名（结算账号名）")
    p_k_accadd.add_argument("--provider", required=True, help="提供方 ID")
    p_k_accadd.add_argument("--api-key", required=True, help="密钥值（建议前缀 secret=）")
    p_k_accadd.add_argument("--notes", help="备注")
    p_k_accadd.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_k_alias = keys_sub.add_parser("alias", help="修改密钥主档别名/备注，或换 Key 值（联动所有绑定卡）")
    p_k_alias.add_argument("--fingerprint", required=True, help="密钥指纹（支持前 4 位以上唯一前缀）")
    p_k_alias.add_argument("--label", help="主档别名（如 DeepSeek 结算A）")
    p_k_alias.add_argument("--notes", help="主档备注")
    p_k_alias.add_argument("--api-key", help="新的密钥值（更新后所有绑定该主档的供应商卡自动同步）")
    p_k_alias.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_k_cadd = keys_sub.add_parser("card-add", help="为指定 Agent 新建一张供应商卡（绑定密钥库已有 Key 或录入新 Key）")
    p_k_cadd.add_argument("--tool", required=True, choices=TOOLS)
    p_k_cadd.add_argument("--provider", required=True, help="提供方 ID，如 deepseek / volc")
    p_k_cadd.add_argument("--preset", help="预设名（可选，留空按提供方选默认预设）")
    p_k_cadd.add_argument("--key-fingerprint", help="绑定密钥库已有 Key 的指纹（与 --api-key 二选一）")
    p_k_cadd.add_argument("--api-key", help="录入新密钥值（生成新密钥主档；建议前缀 secret=）")
    p_k_cadd.add_argument("--label", help="新主档的别名，或在绑定已有 Key 时作为本卡显示名")
    p_k_cadd.add_argument("--custom-name", help="卡片级显示名覆盖（留空跟随主档名）")
    p_k_cadd.add_argument("--notes", help="卡片备注")
    p_k_cadd.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_k_cdup = keys_sub.add_parser("card-duplicate", help="复制一张供应商卡（CC Switch 式复制后改别名/Key）")
    p_k_cdup.add_argument("id", help="要复制的供应商卡 ID")
    p_k_cdup.add_argument("--new-label", help="新卡显示名（默认 '<原名> 副本'）")
    p_k_cdup.add_argument("--target-tool", choices=TOOLS, help="复制到指定 Agent（默认同 Agent）")
    p_k_cdup.add_argument("--preset", help="覆盖新卡预设名")
    p_k_cdup.add_argument("--key-fingerprint", help="让新卡改绑密钥库另一把 Key 指纹")
    p_k_cdup.add_argument("--api-key", help="为新卡单独录入新 Key 值")
    p_k_cdup.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_k_dist = keys_sub.add_parser("distribute", help="把密钥库中的一把 Key 分发/应用到多个 Agent（先预演确认）")
    p_k_dist.add_argument("--fingerprint", required=True, help="密钥主档指纹（支持前 4 位以上唯一前缀）")
    p_k_dist.add_argument("--tools", required=True, action="append", help="目标 Agent，可逗号分隔或多次传入，如 claude,codex")
    p_k_dist.add_argument("--presets", action="append", help="可选按目标指定预设，如 codex=ds-v4-flash,kimi=ds-v4-flash")
    p_k_dist.add_argument("--dry-run", action="store_true")
    p_k_dist.add_argument("--yes", action="store_true")
    p_k_dist.add_argument("--force", action="store_true")
    p_k_dist.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_k_clean = keys_sub.add_parser("cleanup-stale", help="清理上次同步残留的合成脏预设与 Kimi 多余模型段（先备份再清理）")
    p_k_clean.add_argument("--dry-run", action="store_true")
    p_k_clean.add_argument("--yes", action="store_true")
    p_k_clean.add_argument("--force", action="store_true")
    p_k_clean.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_keys.set_defaults(func=_cmd_keys)

    p_price = sub.add_parser("price", help="查看或维护模型单价表（元/百万 token）")
    price_sub = p_price.add_subparsers(dest="price_cmd", required=True)
    p_pr_list = price_sub.add_parser("list")
    p_pr_list.add_argument("--json", action="store_true")
    p_pr_set = price_sub.add_parser("set")
    p_pr_set.add_argument("model")
    p_pr_set.add_argument("--input", type=float, required=True)
    p_pr_set.add_argument("--output", type=float, required=True)
    p_pr_set.add_argument("--cache-read", type=float, default=0.0)
    p_pr_set.add_argument("--cache-write", type=float, default=0.0)
    p_pr_set.add_argument("--json", action="store_true")
    p_pr_rm = price_sub.add_parser("remove")
    p_pr_rm.add_argument("model")
    p_pr_rm.add_argument("--json", action="store_true")
    p_price.set_defaults(func=_cmd_price)

    p_usage = sub.add_parser("usage", help="增量解析本地日志并输出 token 用量与估算成本")
    p_usage.add_argument("--from", dest="date_from", help="起始本地日期 YYYY-MM-DD")
    p_usage.add_argument("--to", dest="date_to", help="结束本地日期 YYYY-MM-DD")
    p_usage.add_argument("--by", choices=("day", "tool", "model", "project"), default="tool")
    p_usage.add_argument("--tool", choices=TOOLS)
    p_usage.add_argument("--no-sync", action="store_true", help="跳过日志增量扫描，仅查询 SQLite 缓存")
    p_usage.add_argument("--rebuild", action="store_true", help="清空缓存后全量重扫")
    p_usage.add_argument("--json", action="store_true")
    p_usage.set_defaults(func=_cmd_usage)

    p_exp = sub.add_parser("export", help="导出用量数据为 CSV（UTF-8 BOM，便于 Excel / 再加工）")
    exp_sub = p_exp.add_subparsers(dest="export_cmd", required=True)
    p_exp_usage = exp_sub.add_parser("usage", help="导出逐事件明细或按维度汇总")
    p_exp_usage.add_argument("--by", choices=("detail", "day", "tool", "model", "project"), default="detail")
    p_exp_usage.add_argument("--from", dest="date_from", help="起始本地日期 YYYY-MM-DD")
    p_exp_usage.add_argument("--to", dest="date_to", help="结束本地日期 YYYY-MM-DD")
    p_exp_usage.add_argument("--tool", choices=TOOLS)
    p_exp_usage.add_argument("--out", help="输出 CSV 路径（默认写入 reports 目录）")
    p_exp_usage.add_argument("--no-sync", action="store_true", help="跳过日志增量扫描，仅导出已缓存数据")
    p_exp_usage.add_argument("--json", action="store_true")
    p_exp_usage.set_defaults(func=_cmd_export)

    p_ms = sub.add_parser("models-sync", help="拉取提供方 /models 与本地预设目录比对，并可选自动添加新模型")
    p_ms.add_argument("--tool", choices=TOOLS, help="只比对或添加指定工具的预设")
    p_ms.add_argument("--provider", help="只检查指定提供方 ID")
    p_ms.add_argument("--timeout", type=float, default=10.0)
    p_ms.add_argument("--apply", action="store_true", help="自动为新发现的对话模型生成预设")
    p_ms.add_argument("--dry-run", action="store_true", help="只预览新增预设 diff，不写入")
    p_ms.add_argument("--yes", action="store_true", help="确认将新增预设写入 config.toml")
    p_ms.add_argument("--json", action="store_true")
    p_ms.set_defaults(func=_cmd_models_sync)

    p_mod = sub.add_parser("models", help="手动添加或移除自定义模型预设")
    p_mod.add_argument("--json", action="store_true")
    mod_sub = p_mod.add_subparsers(dest="models_cmd", required=True)
    p_mod_add = mod_sub.add_parser("add", help="添加自定义模型预设到 config.toml")
    p_mod_add.add_argument("--tool", required=True, choices=TOOLS)
    p_mod_add.add_argument("--provider", required=True, help="提供方 ID")
    p_mod_add.add_argument("--model", required=True, help="模型 ID")
    p_mod_add.add_argument("--name", help="预设名（可选，留空自动生成）")
    p_mod_add.add_argument("--description", help="说明")
    p_mod_add.add_argument("--is-1m", action="store_true", help="Claude 1M 上下文预设")
    p_mod_add.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    p_mod_rm = mod_sub.add_parser("remove", help="移除用户自定义模型预设（不能移除内置预设）")
    p_mod_rm.add_argument("--tool", required=True, choices=TOOLS)
    p_mod_rm.add_argument("--name", required=True, help="预设名")
    p_mod_rm.add_argument("--yes", action="store_true")
    p_mod_rm.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    p_mod.set_defaults(func=_cmd_models)

    p_ch = sub.add_parser("creds-health", help="凭据到期登记与提醒（仅存元数据，不存明文）")
    p_ch.add_argument("--json", action="store_true")
    ch_sub = p_ch.add_subparsers(dest="creds_cmd")
    p_ch_list = ch_sub.add_parser("list", help="列出登记与到期提醒（默认）")
    p_ch_list.add_argument("--window", type=int, default=WARN_WINDOW_DAYS, help="提前告警天数（默认 7）")
    p_ch_list.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    p_ch_add = ch_sub.add_parser("add", help="登记凭据元数据（不存密钥本身）")
    p_ch_add.add_argument("--id", required=True, help="登记 ID（字母/数字/点/下划线/连字符）")
    p_ch_add.add_argument("--kind", required=True, choices=VALID_KINDS)
    p_ch_add.add_argument("--expires", required=True, help="到期日 YYYY-MM-DD")
    p_ch_add.add_argument("--label", help="显示名称（默认用 id）")
    p_ch_add.add_argument("--customer", help="客户/项目名")
    p_ch_add.add_argument("--hint", help="续期指引（不会保存密钥）")
    p_ch_add.add_argument("--path", help="证书或凭据文件路径（可选）")
    p_ch_add.add_argument("--command", help="续期命令脚本路径，如 更新ADO-PAT.cmd")
    p_ch_add.add_argument("--git-check", help="续期后校验 git 访问的仓库 URL")
    p_ch_add.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    p_ch_upd = ch_sub.add_parser("update", help="更新已登记凭据的到期日或元数据")
    p_ch_upd.add_argument("id")
    p_ch_upd.add_argument("--expires", help="新的到期日 YYYY-MM-DD")
    p_ch_upd.add_argument("--label")
    p_ch_upd.add_argument("--customer")
    p_ch_upd.add_argument("--hint")
    p_ch_upd.add_argument("--path")
    p_ch_upd.add_argument("--command")
    p_ch_upd.add_argument("--git-check")
    p_ch_upd.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    p_ch_rm = ch_sub.add_parser("remove", help="删除凭据登记（不删除任何凭据本身）")
    p_ch_rm.add_argument("id")
    p_ch_rm.add_argument("--yes", action="store_true")
    p_ch_rm.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    p_ch_run = ch_sub.add_parser("run", help="执行登记的续期命令，并可选校验 git 访问")
    p_ch_run.add_argument("id")
    p_ch_run.add_argument("--yes", action="store_true", help="确认实际执行（默认只预演）")
    p_ch_run.add_argument("--timeout", type=float, default=180.0, help="续期命令超时秒数")
    p_ch_run.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    p_ch.set_defaults(func=_cmd_creds_health)

    p_rep = sub.add_parser("report", help="生成自包含离线 HTML 用量报告")
    p_rep.add_argument("--from", dest="date_from")
    p_rep.add_argument("--to", dest="date_to")
    p_rep.add_argument("--out", help="指定输出 HTML 文件路径")
    p_rep.add_argument("--no-open", action="store_true", help="只生成文件，不自动打开浏览器")
    p_rep.add_argument("--no-sync", action="store_true")
    p_rep.add_argument("--json", action="store_true")
    p_rep.set_defaults(func=_cmd_report)

    p_doc = sub.add_parser("doctor", help="配置体检（可解析性、护栏、与旧脚本差异、备份与日志目录）")
    p_doc.add_argument("--json", action="store_true")
    p_doc.set_defaults(func=_cmd_doctor)

    p_chat = sub.add_parser("chat", help="AI 会话历史检索（独立 chat.db + FTS5，按需索引）")
    p_chat.add_argument("--json", action="store_true")
    chat_sub = p_chat.add_subparsers(dest="chat_cmd", required=True)

    p_ch_idx = chat_sub.add_parser("index", help="增量扫描并更新 chat.db（全量重建请加 --full）")
    p_ch_idx.add_argument("--full", action="store_true", help="清空并全量重建所选工具索引")
    p_ch_idx.add_argument("--tool", choices=CHAT_TOOLS, help="仅索引指定工具")
    p_ch_idx.add_argument("--include-thinking", action="store_true", help="收录思考块（默认跳过）")
    p_ch_idx.add_argument("--include-subagents", action="store_true", help="收录子代理会话（默认跳过）")
    p_ch_idx.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_ch_srch = chat_sub.add_parser("search", help="全文检索会话（多词 AND、引号短语、-排除词）")
    p_ch_srch.add_argument("query", nargs="+", help="检索词")
    p_ch_srch.add_argument("--tool", choices=CHAT_TOOLS)
    p_ch_srch.add_argument("--project")
    p_ch_srch.add_argument("--role", choices=("user", "assistant", "thinking"))
    p_ch_srch.add_argument("--from", dest="date_from", help="起始本地日期 YYYY-MM-DD")
    p_ch_srch.add_argument("--to", dest="date_to", help="结束本地日期 YYYY-MM-DD")
    p_ch_srch.add_argument("--path", dest="path_substr", help="cwd 或源文件路径子串")
    p_ch_srch.add_argument("--sort", choices=("relevance", "recent"), default="relevance")
    p_ch_srch.add_argument("--limit", type=int, default=20)
    p_ch_srch.add_argument("--no-color", action="store_true")
    p_ch_srch.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_ch_show = chat_sub.add_parser("show", help="查看会话概要或指定轮次完整问答（<session-id[:turn]>）")
    p_ch_show.add_argument("target", help="session-id 或 session-id:turn")
    p_ch_show.add_argument("--full", action="store_true", help="输出完整正文不截断")
    p_ch_show.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_ch_open = chat_sub.add_parser("open", help="恢复指定会话（支持 chat_last.json 序号或 session-id）")
    p_ch_open.add_argument("target", help="搜索结果序号或 session-id")
    p_ch_open.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_ch_sess = chat_sub.add_parser("sessions", help="按最近更新时间列出已索引会话")
    p_ch_sess.add_argument("--tool", choices=CHAT_TOOLS)
    p_ch_sess.add_argument("--project")
    p_ch_sess.add_argument("--limit", type=int, default=30)
    p_ch_sess.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_ch_exp = chat_sub.add_parser("export", help="导出单会话为 Markdown（默认写 reports 目录）")
    p_ch_exp.add_argument("session", help="session-id")
    p_ch_exp.add_argument("--format", choices=("md",), default="md")
    p_ch_exp.add_argument("-o", "--out", help="指定输出文件路径")
    p_ch_exp.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_ch_st = chat_sub.add_parser("stats", help="查看 chat.db 索引规模与隐私提示")
    p_ch_st.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_ch_fail = chat_sub.add_parser("failures", help="列出解析失败或跳过文件与原因")
    p_ch_fail.add_argument("--limit", type=int, default=50)
    p_ch_fail.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_ch_view = chat_sub.add_parser("view", help="供 WadeCliHub「会话检索」页面使用的只读聚合接口")
    p_ch_view.add_argument("--query", default="")
    p_ch_view.add_argument("--tool", choices=CHAT_TOOLS)
    p_ch_view.add_argument("--project")
    p_ch_view.add_argument("--role", choices=("user", "assistant", "thinking"))
    p_ch_view.add_argument("--from", dest="date_from")
    p_ch_view.add_argument("--to", dest="date_to")
    p_ch_view.add_argument("--path", dest="path_substr")
    p_ch_view.add_argument("--sort", choices=("relevance", "recent", "oldest", "agent", "project"), default="relevance")
    p_ch_view.add_argument("--limit", type=int, default=30)
    p_ch_view.add_argument("--session")
    p_ch_view.add_argument("--turn", type=int)
    p_ch_view.add_argument("--full", action="store_true")
    p_ch_view.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_chat.set_defaults(func=_cmd_chat)

    p_hub = sub.add_parser("hub", help="AgentConfigHub：统一管理 Skills / MCP / Rules 并安全编译到各 AI CLI")
    p_hub.add_argument("--json", action="store_true")
    hub_sub = p_hub.add_subparsers(dest="hub_cmd", required=True)

    p_h_init = hub_sub.add_parser("init", help="初始化 %%APPDATA%%\\AiCliConsole\\hub\\ 目录结构（幂等）")
    p_h_init.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_h_disc = hub_sub.add_parser("discover", help="只读扫描本机各 CLI 的 Skills / MCP / Rules；可选 --import 收纳进 Hub")
    p_h_disc.add_argument("--target", action="append", choices=HUB_TARGETS, help="仅扫描指定目标端（可重复）")
    p_h_disc.add_argument("--kind", choices=HUB_KINDS, help="仅扫描/导入指定类型")
    p_h_disc.add_argument("--import", dest="do_import", action="store_true", help="收纳发现的资产到 Hub 事实源（敏感值转占位符）")
    p_h_disc.add_argument("--dry-run", action="store_true", help="预览模式，不落盘")
    p_h_disc.add_argument("--yes", action="store_true", help="确认收纳写入 Hub")
    p_h_disc.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_h_stat = hub_sub.add_parser("status", help="输出各目标 CLI 的同步状态矩阵")
    p_h_stat.add_argument("--target", action="append", choices=HUB_TARGETS)
    p_h_stat.add_argument("--kind", choices=HUB_KINDS)
    p_h_stat.add_argument("--profile", help="Profile 名称（默认读取 manifest.toml）")
    p_h_stat.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_h_diff = hub_sub.add_parser("diff", help="输出脱敏 unified diff 预览")
    p_h_diff.add_argument("--target", action="append", choices=HUB_TARGETS)
    p_h_diff.add_argument("--kind", choices=HUB_KINDS)
    p_h_diff.add_argument("--profile")
    p_h_diff.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_h_sync = hub_sub.add_parser("sync", help="将 Hub 事实源编译并原子写入各目标 CLI（默认只预览，--yes 落盘）")
    p_h_sync.add_argument("--target", action="append", choices=HUB_TARGETS)
    p_h_sync.add_argument("--kind", choices=HUB_KINDS)
    p_h_sync.add_argument("--profile")
    p_h_sync.add_argument("--skill-mode", choices=VALID_SKILL_MODES, help="Skills 同步模式（junction 优先 / copy 镜像）")
    p_h_sync.add_argument("--dry-run", action="store_true")
    p_h_sync.add_argument("--yes", action="store_true")
    p_h_sync.add_argument("--force", action="store_true", help="目标存在外部修改或冲突时强制覆盖")
    p_h_sync.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_h_mcp = hub_sub.add_parser("mcp", help="管理 hub\\mcp.toml 中的 MCP Server 定义")
    p_h_mcp.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    h_mcp_sub = p_h_mcp.add_subparsers(dest="hub_mcp_cmd", required=True)
    p_hm_list = h_mcp_sub.add_parser("list", help="列出 Hub 中的 MCP 定义")
    p_hm_list.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    p_hm_add = h_mcp_sub.add_parser("add", help="新增或更新 MCP 定义（敏感值只允许 ${env:VAR} 占位符）")
    p_hm_add.add_argument("--name", required=True, help="MCP Server 名称")
    p_hm_add.add_argument("--transport", choices=VALID_TRANSPORTS, default="stdio")
    p_hm_add.add_argument("--command", dest="mcp_command", default="", help="stdio 命令")
    p_hm_add.add_argument("--arg", dest="mcp_args", action="append", default=[], help="stdio 参数（可重复）")
    p_hm_add.add_argument("--url", default="", help="http/sse URL")
    p_hm_add.add_argument("--env", dest="mcp_env", action="append", default=[], help="KEY=VALUE（敏感值只允许 ${env:VAR}）")
    p_hm_add.add_argument("--header", dest="mcp_headers", action="append", default=[], help="KEY=VALUE（敏感值只允许 ${env:VAR}）")
    p_hm_add.add_argument("--target", dest="mcp_targets", action="append", default=[], choices=HUB_TARGETS, help="限定目标端（留空表示全部支持的端）")
    p_hm_add.add_argument("--profile", dest="mcp_profiles", action="append", default=[], help="Profile 标签（默认 default）")
    p_hm_add.add_argument("--read-only", action="store_true")
    p_hm_add.add_argument("--disabled", action="store_true")
    p_hm_add.add_argument("--description", default="")
    p_hm_add.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    p_hm_tog = h_mcp_sub.add_parser("toggle", help="启用或停用指定 MCP")
    p_hm_tog.add_argument("name")
    g_hm_tog = p_hm_tog.add_mutually_exclusive_group()
    g_hm_tog.add_argument("--enable", action="store_true")
    g_hm_tog.add_argument("--disable", action="store_true")
    p_hm_tog.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    p_hm_rm = h_mcp_sub.add_parser("remove", help="从 Hub 移除 MCP 定义")
    p_hm_rm.add_argument("name")
    p_hm_rm.add_argument("--drop-managed", action="store_true", help="同时从托管名单移除（不在下次 sync 时删除目标端同名条目）")
    p_hm_rm.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    p_hm_pre = h_mcp_sub.add_parser("preset", help="一键预置内置 MCP 定义（默认 aicli-memory）")
    p_hm_pre.add_argument("name", nargs="?", default="aicli-memory", help="预置名（默认 aicli-memory）")
    p_hm_pre.add_argument("--list", action="store_true", help="列出可用内置预置")
    p_hm_pre.add_argument("--target", dest="mcp_targets", action="append", default=[], choices=HUB_TARGETS, help="限定目标端（留空表示全部支持端）")
    p_hm_pre.add_argument("--profile", dest="mcp_profiles", action="append", default=[], help="Profile 标签（默认 default）")
    p_hm_pre.add_argument("--default-cwd", dest="default_cwd", default="", help="传给 mcp-serve 的默认工作目录")
    p_hm_pre.add_argument("--read-only", action="store_true", help="以只读模式启动 aicli-memory（不注册写工具）")
    p_hm_pre.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_h_sk = hub_sub.add_parser("skills", help="管理并校验 Hub Skills 资产")
    p_h_sk.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    h_sk_sub = p_h_sk.add_subparsers(dest="hub_skills_cmd", required=True)
    p_hs_list = h_sk_sub.add_parser("list", help="列出 Hub Skills 清单")
    p_hs_list.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    p_hs_chk = h_sk_sub.add_parser("check", help="校验全部 Skill 的 SKILL.md frontmatter 规范")
    p_hs_chk.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    p_hs_link = h_sk_sub.add_parser("link", help="配置 Skill 分发目标并可选立即同步")
    p_hs_link.add_argument("name", help="Skill 名称")
    p_hs_link.add_argument("--target", dest="skill_targets", action="append", choices=HUB_TARGETS)
    g_hs_en = p_hs_link.add_mutually_exclusive_group()
    g_hs_en.add_argument("--enable", action="store_true")
    g_hs_en.add_argument("--disable", action="store_true")
    p_hs_link.add_argument("--apply", action="store_true", help="同步更新对应目标端")
    p_hs_link.add_argument("--skill-mode", choices=VALID_SKILL_MODES)
    p_hs_link.add_argument("--dry-run", action="store_true")
    p_hs_link.add_argument("--yes", action="store_true")
    p_hs_link.add_argument("--force", action="store_true")
    p_hs_link.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_h_ru = hub_sub.add_parser("rules", help="查看与预览 Hub 规则片段编译结果")
    p_h_ru.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    h_ru_sub = p_h_ru.add_subparsers(dest="hub_rules_cmd", required=True)
    p_hr_list = h_ru_sub.add_parser("list", help="列出 hub\\rules\\ 中的规则片段")
    p_hr_list.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    p_hr_ren = h_ru_sub.add_parser("render", help="预览指定目标 CLI 编译后的 Rules 受托管区块")
    p_hr_ren.add_argument("--target", choices=HUB_TARGETS)
    p_hr_ren.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_h_rst = hub_sub.add_parser("restore", help="从 Hub 备份精准回滚单个目标 CLI 的 MCP/Rules 文件")
    p_h_rst.add_argument("target", choices=HUB_TARGETS)
    p_h_rst.add_argument("backup_id", nargs="?")
    p_h_rst.add_argument("--kind", choices=("mcp", "rules"))
    p_h_rst.add_argument("--list", action="store_true", help="列出可用备份")
    p_h_rst.add_argument("--dry-run", action="store_true")
    p_h_rst.add_argument("--yes", action="store_true")
    p_h_rst.add_argument("--force", action="store_true")
    p_h_rst.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_h_view = hub_sub.add_parser("view", help="供 WadeCliHub「资产管家」页面使用的只读聚合接口")
    p_h_view.add_argument("--profile")
    p_h_view.add_argument("--target", choices=HUB_TARGETS)
    p_h_view.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_h_env = hub_sub.add_parser("env-check", help="检查启用 MCP 引用的 ${env:VAR} 占位符是否已设置（不读取/输出值）")
    p_h_env.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_hub.set_defaults(func=_cmd_hub)

    p_mem = sub.add_parser("mem", help="MemoryBridge：跨 Agent 共享记忆（Markdown 事实源 + FTS5 + 作用域防火墙）")
    p_mem.add_argument("--json", action="store_true")
    mem_sub = p_mem.add_subparsers(dest="mem_cmd", required=True)

    p_m_add = mem_sub.add_parser("add", help="新增一条共享记忆（默认拦截敏感信息）")
    p_m_add.add_argument("--title", required=True, help="记忆标题")
    p_m_add.add_argument("--content", required=True, help="记忆正文")
    p_m_add.add_argument("--scope", required=True, help="作用域：global / repo:<name> / client:<name>")
    p_m_add.add_argument("--kind", choices=MEM_VALID_KINDS, default="fact", help="类型")
    p_m_add.add_argument("--tags", default="", help="标签（逗号分隔）")
    p_m_add.add_argument("--status", choices=MEM_VALID_STATUSES, default="active", help="初始状态")
    p_m_add.add_argument("--source", default="manual", help="来源标识")
    p_m_add.add_argument("--id", dest="mem_id", default=None, help="可选自定义 ID")
    p_m_add.add_argument("--allow-redacted", action="store_true", help="命中敏感内容时以掩码形式写入")
    p_m_add.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_m_srch = mem_sub.add_parser("search", help="按 cwd 作用域防火墙检索共享记忆")
    p_m_srch.add_argument("query", nargs="+", help="检索关键词")
    p_m_srch.add_argument("--cwd", default=None, help="当前工作目录（用于推导允许的作用域）")
    p_m_srch.add_argument("--scope", default=None, help="显式覆盖作用域（global/repo:<name>/client:<name>）")
    p_m_srch.add_argument("--kind", choices=MEM_VALID_KINDS, default=None)
    p_m_srch.add_argument("--status", choices=(*MEM_VALID_STATUSES, "all"), default="active")
    p_m_srch.add_argument("--limit", type=int, default=10)
    p_m_srch.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_m_list = mem_sub.add_parser("list", help="按作用域/类型/状态浏览共享记忆")
    p_m_list.add_argument("--cwd", default=None)
    p_m_list.add_argument("--scope", default=None)
    p_m_list.add_argument("--kind", choices=MEM_VALID_KINDS, default=None)
    p_m_list.add_argument("--status", choices=(*MEM_VALID_STATUSES, "all"), default=None)
    p_m_list.add_argument("--limit", type=int, default=50)
    p_m_list.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_m_show = mem_sub.add_parser("show", help="查看单条记忆完整正文与元数据")
    p_m_show.add_argument("id")
    p_m_show.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_m_edit = mem_sub.add_parser("edit", help="修改记忆内容、作用域、标签或状态")
    p_m_edit.add_argument("id")
    p_m_edit.add_argument("--title", default=None)
    p_m_edit.add_argument("--content", default=None)
    p_m_edit.add_argument("--scope", default=None)
    p_m_edit.add_argument("--kind", choices=MEM_VALID_KINDS, default=None)
    p_m_edit.add_argument("--tags", default=None)
    p_m_edit.add_argument("--status", choices=MEM_VALID_STATUSES, default=None)
    p_m_edit.add_argument("--allow-redacted", action="store_true")
    p_m_edit.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_m_app = mem_sub.add_parser("approve", help="批准草稿记忆生效（status -> active；支持 --all-drafts 批量批准）")
    p_m_app.add_argument("id", nargs="?", default=None)
    p_m_app.add_argument("--all-drafts", action="store_true", help="批量批准全部草稿记忆生效")
    p_m_app.add_argument("--scope", default=None, help="配合 --all-drafts 限定作用域")
    p_m_app.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_m_merge = mem_sub.add_parser("merge", help="将两条同客户/兼容作用域记忆融合（保留 keep_id，drop_id 标记 superseded）")
    p_m_merge.add_argument("keep_id")
    p_m_merge.add_argument("drop_id")
    p_m_merge.add_argument("--title", default=None)
    p_m_merge.add_argument("--content", default=None)
    p_m_merge.add_argument("--tags", default=None)
    p_m_merge.add_argument("--allow-redacted", action="store_true")
    p_m_merge.add_argument("--dry-run", action="store_true")
    p_m_merge.add_argument("--yes", action="store_true")
    p_m_merge.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_m_arc = mem_sub.add_parser("archive", help="归档过时记忆（status -> archived）")
    p_m_arc.add_argument("id")
    p_m_arc.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_m_del = mem_sub.add_parser("delete", help="删除记忆 Markdown 事实源与索引记录")
    p_m_del.add_argument("id")
    p_m_del.add_argument("--yes", action="store_true")
    p_m_del.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_m_sync = mem_sub.add_parser("sync", help="从 hub\\memories\\ Markdown 事实源回刷 memory.db 索引")
    p_m_sync.add_argument("--full", action="store_true", help="清空并全量重建索引")
    p_m_sync.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_m_imp = mem_sub.add_parser("import-legacy", help="只读导入 Codex / WorkBuddy / Claude 历史记忆为 draft 草稿")
    p_m_imp.add_argument("--source", choices=MEM_VALID_SOURCES, default="all")
    p_m_imp.add_argument("--dry-run", action="store_true")
    p_m_imp.add_argument("--yes", action="store_true")
    p_m_imp.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_m_dedup = mem_sub.add_parser("dedup", help="基于词袋 Jaccard 相似度发现重复/冲突记忆")
    p_m_dedup.add_argument("--threshold", type=float, default=0.75)
    p_m_dedup.add_argument("--scope", default=None)
    p_m_dedup.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_m_view = mem_sub.add_parser("view", help="供 WadeCliHub「共享记忆」页面使用的只读聚合接口")
    p_m_view.add_argument("--query", default="")
    p_m_view.add_argument("--scope", default=None)
    p_m_view.add_argument("--kind", choices=MEM_VALID_KINDS, default=None)
    p_m_view.add_argument("--status", choices=(*MEM_VALID_STATUSES, "all"), default=None)
    p_m_view.add_argument("--cwd", default=None)
    p_m_view.add_argument("--id", dest="mem_id", default=None)
    p_m_view.add_argument("--sort", choices=("updated_desc", "updated_asc", "title", "scope"), default="updated_desc")
    p_m_view.add_argument("--limit", type=int, default=50)
    p_m_view.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_mem.set_defaults(func=_cmd_mem)

    p_mcp = sub.add_parser("mcp-serve", help="启动零依赖本地 MCP stdio Server（JSON-RPC 2.0，提供共享记忆工具）")
    p_mcp.add_argument("--default-cwd", default=None, help="默认工作目录（未传 cwd 时按此目录执行作用域防火墙）")
    p_mcp.add_argument("--read-only", action="store_true", help="只读模式（仅注册 search/get/list，不注册写工具）")
    p_mcp.set_defaults(func=_cmd_mcp_serve)

    p_pack = sub.add_parser("pack", help="ContextPack：按 Token 预算静态提取仓库架构骨架并安全注入 Rules 区块")
    p_pack.add_argument("--json", action="store_true")
    pack_sub = p_pack.add_subparsers(dest="pack_cmd", required=True)

    p_pk_build = pack_sub.add_parser("build", help="生成 REPO_MAP / 任务定向上下文包（默认输出至 reports/）")
    p_pk_build.add_argument("repo_path", help="目标仓库根目录")
    p_pk_build.add_argument("--budget", type=int, default=16000, help="Token 预算上限（默认 16000）")
    p_pk_build.add_argument("--task", default="", help="可选任务关键词（提升相关文件权重）")
    p_pk_build.add_argument("--out", default=None, help="可选输出文件路径")
    p_pk_build.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_pk_inj = pack_sub.add_parser("inject", help="安全注入受托管区块至 CLAUDE.md / AGENTS.md / GEMINI.md / .github/copilot-instructions.md")
    p_pk_inj.add_argument("repo_path", help="目标仓库根目录")
    p_pk_inj.add_argument("--targets", default="", help="逗号分隔目标（如 claude,codex,gemini,copilot；留空自动选已存在文件）")
    p_pk_inj.add_argument("--budget", type=int, default=8000, help="受托管区块 Token 预算上限（默认 8000）")
    p_pk_inj.add_argument("--task", default="", help="可选任务关键词")
    p_pk_inj.add_argument("--create", action="store_true", help="目标规则文件不存在时允许新建")
    p_pk_inj.add_argument("--dry-run", action="store_true")
    p_pk_inj.add_argument("--yes", action="store_true")
    p_pk_inj.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_pk_stats = pack_sub.add_parser("stats", help="展示仓库语言构成、文件数、Git 热点与压缩比估算")
    p_pk_stats.add_argument("repo_path", help="目标仓库根目录")
    p_pk_stats.add_argument("--budget", type=int, default=16000, help="压缩比参考预算（默认 16000）")
    p_pk_stats.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_pk_rst = pack_sub.add_parser("restore", help="从 backups\\pack\\ 备份精准回滚目标规则文件")
    p_pk_rst.add_argument("repo_path", help="目标仓库根目录")
    p_pk_rst.add_argument("target", choices=PACK_TARGETS, help="目标端（claude / codex / gemini / copilot）")
    p_pk_rst.add_argument("backup_id", nargs="?", default=None, help="备份编号（留空回滚最新）")
    p_pk_rst.add_argument("--list", action="store_true", help="列出可用备份")
    p_pk_rst.add_argument("--dry-run", action="store_true")
    p_pk_rst.add_argument("--yes", action="store_true")
    p_pk_rst.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_pk_view = pack_sub.add_parser("view", help="供 WadeCliHub「上下文编译」页面使用的只读聚合接口")
    p_pk_view.add_argument("--repo", default="", help="目标仓库根目录")
    p_pk_view.add_argument("--budget", type=int, default=16000, help="Token 预算")
    p_pk_view.add_argument("--task", default="", help="可选任务关键词")
    p_pk_view.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_pack.set_defaults(func=_cmd_pack)

    p_archive = sub.add_parser("archive", help="AI 知识库归档：识别推荐会话、一键存入收件箱并台账去重")
    p_archive.add_argument("--json", action="store_true")
    archive_sub = p_archive.add_subparsers(dest="archive_cmd", required=True)

    p_ar_scan = archive_sub.add_parser("scan", help="列出未归档候选会话与推荐标记（已存自动跳过）")
    p_ar_scan.add_argument("--tool", choices=CHAT_TOOLS, help="仅查看指定工具会话")
    p_ar_scan.add_argument("--limit", type=int, default=50)
    p_ar_scan.add_argument("--all", action="store_true", help="同时包含已归档会话")
    p_ar_scan.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_ar_save = archive_sub.add_parser("save", help="归档会话到收件箱：save <序号> / --id / --ids / --rec / --current")
    p_ar_save.add_argument("target", nargs="?", default=None, help="scan 输出的候选序号（或 session-id）")
    p_ar_save.add_argument("--id", dest="session_id", default=None, help="按 session-id 归档单条")
    p_ar_save.add_argument("--ids", default=None, help="批量归档：逗号分隔的 session-id 列表")
    p_ar_save.add_argument("--rec", action="store_true", help="一键归档全部推荐会话")
    p_ar_save.add_argument("--current", action="store_true", help="归档当前会话（Stop hook stdin 或按 cwd 定位最新 jsonl）")
    p_ar_save.add_argument("--auto", action="store_true", help="仅归档达到推荐阈值的会话；未达仅记台账已评估不落盘")
    p_ar_save.add_argument("-t", "--title", default=None, help="覆盖归档标题（文件名与 frontmatter）")
    p_ar_save.add_argument("--tool", choices=CHAT_TOOLS, default=None, help="--current 时指定工具（默认 claude）")
    p_ar_save.add_argument("--quiet", action="store_true", help="静默模式（不输出任何内容，供 Stop hook 使用）")
    p_ar_save.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_ar_list = archive_sub.add_parser("list", help="全量归档台账：存了哪些、何时、落盘在哪")
    p_ar_list.add_argument("--limit", type=int, default=100)
    p_ar_list.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_ar_status = archive_sub.add_parser("status", help="归档状态：已归档 n / 待评估 m / 收件箱未整理 k")
    p_ar_status.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_ar_report = archive_sub.add_parser("report", help="生成/刷新知识库周报 md（落 _ai/02-知识库/_周报/YYYY-WW.md）")
    p_ar_report.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_ar_view = archive_sub.add_parser("view", help="供 WadeCliHub「知识库」页面使用的只读聚合接口")
    p_ar_view.add_argument("--status", choices=("all", "recommended", "unsaved", "archived", "saved"), default="all")
    p_ar_view.add_argument("--limit", type=int, default=100)
    p_ar_view.add_argument("--tab", choices=("sessions", "report"), default="sessions")
    p_ar_view.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    p_archive.set_defaults(func=_cmd_archive)

    p_jot = sub.add_parser("jot", help="一键速记：标题 / 剪贴板 / 粘贴文本落成收件箱 md")
    p_jot.add_argument("title", nargs="?", default="", help="速记标题")
    p_jot.add_argument("body", nargs="*", help="可选正文片段（也可用 -c / -p）")
    p_jot.add_argument("-c", "--clip", action="store_true", help="使用剪贴板内容作为正文")
    p_jot.add_argument("-p", "--paste", action="store_true", help="从标准输入读取多行正文")
    p_jot.add_argument("-k", "--kind", default="inbox", help="frontmatter kind（默认 inbox，如 fix）")
    p_jot.add_argument("--json", action="store_true")
    p_jot.set_defaults(func=_cmd_jot)

    return parser


def _parse_kv_pairs(raw_list: Sequence[str], flag_name: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for entry in raw_list:
        if "=" not in entry:
            raise HubError(f"{flag_name} 参数格式必须为 KEY=VALUE，收到: {entry!r}")
        k, v = entry.split("=", 1)
        k = k.strip()
        if not k:
            raise HubError(f"{flag_name} 参数键名不能为空: {entry!r}")
        out[k] = v
    return out


def _cmd_hub(args: argparse.Namespace) -> int:
    paths = get_paths()
    sub = args.hub_cmd
    as_json = bool(getattr(args, "json", False))

    if sub == "init":
        res = init_hub(paths)
        if as_json:
            _out(format_json(res))
        else:
            _out(res["message"])
            _out(f"  事实源目录: {res['hub_dir']}")
        return 0

    if sub == "discover":
        res = run_discover(
            paths,
            targets=args.target,
            kind=args.kind,
            do_import=bool(args.do_import),
            dry_run=bool(args.dry_run),
            yes=bool(args.yes),
        )
        if as_json:
            _out(format_json(res))
            return 0
        rows = [
            [
                m["target"],
                f"{m['mcp_status']}({m['mcp_count']})" if m["mcp_status"] == "present" else m["mcp_status"],
                m["mcp_key"] or "-",
                f"{m['skills_status']}({m['skills_count']}, 忽略{m['skills_ignored']})" if m["skills_status"] == "present" else m["skills_status"],
                ("present(已托管)" if m["rules_has_hub_block"] else "present") if m["rules_status"] == "present" else m["rules_status"],
            ]
            for m in res["matrix"]
        ]
        _out(render_table(["目标", "MCP", "MCP 键路径", "Skills", "Rules"], rows))
        for m in res["matrix"]:
            parts = []
            if m["mcp_path"]:
                parts.append(f"mcp={m['mcp_path']}")
            if m["skills_path"]:
                parts.append(f"skills={m['skills_path']}")
            if m["rules_path"]:
                parts.append(f"rules={m['rules_path']}")
            if parts:
                _out(f"  {m['target']}: " + " | ".join(parts))
        for w in res.get("warnings") or []:
            _out(f"[提示] {w}", err=True)
        _out(res["message"])
        return 0

    if sub == "status":
        res = compute_status(paths, targets=args.target, kind=args.kind, profile=args.profile)
        if as_json:
            _out(format_json(res))
            return 0
        rows = [[t["target"], t["display_name"], t["mcp"], t["skills"], t["rules"]] for t in res["targets"]]
        _out(f"Hub 事实源: {paths.hub_dir}（profile={res['profile']}，skill_mode={res['skill_sync_mode']}）")
        _out(render_table(["目标", "名称", "MCP", "Skills", "Rules"], rows))
        return 0

    if sub == "diff":
        res = compute_diff(paths, targets=args.target, kind=args.kind, profile=args.profile)
        if as_json:
            _out(format_json(res))
            return 0 if res.get("ok") else 1
        if res.get("diff"):
            _out(res["diff"])
        _out(res["message"])
        return 0 if res.get("ok") else 1

    if sub == "sync":
        res = run_sync(
            paths,
            targets=args.target,
            kind=args.kind,
            profile=args.profile,
            skill_mode=args.skill_mode,
            dry_run=bool(args.dry_run),
            yes=bool(args.yes),
            force=bool(args.force),
        )
        if as_json:
            _out(format_json(res))
            return 0 if res.get("ok") else 1
        rows = [
            [r["target"], r["kind"], r["item"] or "-", r["status"], r["mode"] or "-", r["message"]]
            for r in res["results"]
        ]
        _out(render_table(["目标", "类型", "项目", "状态", "模式", "说明"], rows))
        if res.get("diff"):
            _out("\n" + res["diff"])
        _out("\n" + res["message"])
        for err in res.get("errors") or []:
            _out(f"[错误] {err}", err=True)
        return 0 if res.get("ok") else 1

    if sub == "mcp":
        msub = args.hub_mcp_cmd
        if msub == "list":
            servers = [s.to_dict() for s in load_mcp_servers(paths)]
            if as_json:
                _out(format_json({"ok": True, "servers": servers}))
                return 0
            if not servers:
                _out("Hub mcp.toml 暂无 MCP Server 定义。")
                return 0
            rows = [
                [
                    s["name"],
                    s["transport"],
                    "启用" if s["enabled"] else "停用",
                    ",".join(s["targets"]) or "全部支持端",
                    ",".join(s["profiles"]) or "default",
                    s["command"] or s["url"],
                ]
                for s in servers
            ]
            _out(render_table(["名称", "协议", "状态", "目标端", "Profile", "入口"], rows))
            return 0
        if msub == "add":
            env_map = _parse_kv_pairs(args.mcp_env, "--env")
            hdr_map = _parse_kv_pairs(args.mcp_headers, "--header")
            spec = McpServerSpec(
                name=args.name,
                transport=args.transport,
                command=args.mcp_command,
                args=list(args.mcp_args or []),
                url=args.url,
                env=env_map,
                headers=hdr_map,
                enabled=not bool(args.disabled),
                targets=list(args.mcp_targets or []),
                profiles=list(args.mcp_profiles or []) or ["default"],
                read_only=bool(args.read_only),
                description=args.description,
            )
            res = add_mcp_server(paths, spec)
            if as_json:
                _out(format_json(res))
            else:
                _out(res["message"])
            return 0
        if msub == "toggle":
            enabled_arg: bool | None = True if args.enable else (False if args.disable else None)
            res = toggle_mcp_server(paths, args.name, enabled=enabled_arg)
            if as_json:
                _out(format_json(res))
            else:
                _out(res["message"])
            return 0
        if msub == "remove":
            res = remove_mcp_server(paths, args.name, keep_managed=not bool(args.drop_managed))
            if as_json:
                _out(format_json(res))
            else:
                _out(res["message"])
            return 0
        if msub == "preset":
            if args.list:
                presets = list_builtin_mcp_presets()
                if as_json:
                    _out(format_json({"ok": True, "presets": presets}))
                    return 0
                rows = [[p["name"], p["transport"], p["command"], p["description"]] for p in presets]
                _out(render_table(["预置名", "协议", "入口", "说明"], rows))
                return 0
            res = register_builtin_mcp_preset(
                paths,
                args.name,
                targets=args.mcp_targets or None,
                profiles=args.mcp_profiles or None,
                read_only=bool(args.read_only),
                default_cwd=args.default_cwd or None,
            )
            if as_json:
                _out(format_json(res))
            else:
                _out(res["message"])
            return 0

    if sub == "skills":
        ssub = args.hub_skills_cmd
        if ssub == "list":
            manifest = load_manifest(paths)
            specs = [s.to_dict() for s in list_hub_skills(paths, manifest=manifest)]
            if as_json:
                _out(format_json({"ok": True, "skills": specs}))
                return 0
            if not specs:
                _out(f"Hub skills 目录暂无 Skill（{paths.hub_skills_dir}）。")
                return 0
            rows = [
                [
                    s["name"],
                    "启用" if s["enabled"] else "停用",
                    ",".join(s["targets"]) or "全部支持端",
                    str(s["file_count"]),
                    s["content_hash"][:10],
                    (s["description"] or "-")[:40],
                ]
                for s in specs
            ]
            _out(render_table(["Skill", "状态", "目标端", "文件数", "哈希(前10)", "说明"], rows))
            return 0
        if ssub == "check":
            manifest = load_manifest(paths)
            checks = []
            if paths.hub_skills_dir.exists():
                for child in sorted(paths.hub_skills_dir.iterdir()):
                    if child.is_dir() and not child.name.startswith("."):
                        checks.append(check_skill(child, manifest=manifest).to_dict())
            all_valid = all(c["valid"] for c in checks)
            if as_json:
                _out(format_json({"ok": all_valid, "skills": checks}))
                return 0 if all_valid else 1
            if not checks:
                _out(f"Hub skills 目录暂无待校验 Skill（{paths.hub_skills_dir}）。")
                return 0
            rows = [
                [c["name"], "OK" if c["valid"] else "告警", c["frontmatter_name"] or "-", "；".join(c["issues"]) or "-"]
                for c in checks
            ]
            _out(render_table(["Skill", "校验", "frontmatter name", "问题"], rows))
            return 0 if all_valid else 1
        if ssub == "link":
            en_arg: bool | None = True if args.enable else (False if args.disable else None)
            if args.dry_run:
                proposed = load_manifest(paths)
                managed = set(proposed["managed"]["skills"])
                managed.add(args.name)
                proposed["managed"]["skills"] = sorted(managed)
                cur_cfg = dict(proposed["skills"].get(args.name) or {"enabled": True, "targets": []})
                if en_arg is not None:
                    cur_cfg["enabled"] = bool(en_arg)
                if args.skill_targets is not None:
                    cur_cfg["targets"] = [t.strip() for t in args.skill_targets if t.strip()]
                proposed["skills"][args.name] = cur_cfg
                upd = {
                    "ok": True,
                    "name": args.name,
                    "config": cur_cfg,
                    "preview": True,
                    "message": f"预览更新 Skill '{args.name}' 清单配置（未写入 manifest.toml）",
                }
                if args.apply:
                    sync_targets = None if (args.skill_targets is not None or en_arg is False) else args.skill_targets
                    sres = run_sync(
                        paths,
                        targets=sync_targets,
                        kind="skills",
                        skill_mode=args.skill_mode,
                        dry_run=True,
                        yes=False,
                        force=bool(args.force),
                        skill_filter=args.name,
                        manifest_override=proposed,
                    )
                    payload = {"ok": sres["ok"], "skill": upd, "sync": sres, "diff": sres.get("diff", ""), "message": sres["message"]}
                    if as_json:
                        _out(format_json(payload))
                    else:
                        _out(upd["message"])
                        _out(sres["message"])
                    return 0 if sres["ok"] else 1
                if as_json:
                    _out(format_json(upd))
                else:
                    _out(upd["message"])
                return 0
            upd = update_skill_manifest(paths, args.name, enabled=en_arg, targets=args.skill_targets)
            if args.apply:
                sync_targets = None if (args.skill_targets is not None or en_arg is False) else args.skill_targets
                sres = run_sync(
                    paths,
                    targets=sync_targets,
                    kind="skills",
                    skill_mode=args.skill_mode,
                    dry_run=False,
                    yes=bool(args.yes),
                    force=bool(args.force),
                    skill_filter=args.name,
                )
                payload = {"ok": sres["ok"], "skill": upd, "sync": sres, "diff": sres.get("diff", ""), "message": sres["message"]}
                if as_json:
                    _out(format_json(payload))
                else:
                    _out(upd["message"])
                    _out(sres["message"])
                return 0 if sres["ok"] else 1
            if as_json:
                _out(format_json(upd))
            else:
                _out(upd["message"])
            return 0

    if sub == "rules":
        rsub = args.hub_rules_cmd
        if rsub == "list":
            frags = [f.to_dict() for f in list_rule_fragments(paths)]
            if as_json:
                _out(format_json({"ok": True, "fragments": frags}))
                return 0
            if not frags:
                _out(f"Hub rules 目录暂无片段（{paths.hub_rules_dir}）。")
                return 0
            rows = [[str(f["order_index"]), f["name"], str(f["line_count"]), str(f["size"]), f["path"]] for f in frags]
            _out(render_table(["顺序", "片段", "行数", "字节", "路径"], rows))
            return 0
        if rsub == "render":
            res = render_rules(paths, args.target)
            if as_json:
                _out(format_json({"ok": True, **res}))
                return 0
            _out(f"目标: {res['target']} | 有效内容: {'是' if res['has_content'] else '否（空片段）'}")
            for src in res["sources"]:
                if src["skipped_empty"]:
                    _out(f"  - {src['fragment']} (空/仅注释，已跳过)")
                else:
                    _out(f"  - {src['fragment']} (L{src['start_line']}-L{src['end_line']})")
            if res["wrapped_block"]:
                _out("\n" + res["wrapped_block"])
            return 0

    if sub == "restore":
        if args.list:
            backups = [b.to_dict() for b in list_hub_backups(paths, args.target, kind=args.kind)]
            if as_json:
                _out(format_json({"ok": True, "target": args.target, "backups": backups}))
                return 0
            if not backups:
                _out(f"{args.target} 暂无 Hub 备份。")
                return 0
            rows = [[b["backup_id"], b["kind"], format_int(b["size"]), b["sha256"][:12], b["created_at"]] for b in backups]
            _out(render_table(["备份编号", "类型", "字节数", "SHA256(前12位)", "时间"], rows))
            return 0
        res = restore_hub_backup(
            paths,
            args.target,
            args.backup_id,
            kind=args.kind,
            dry_run=bool(args.dry_run),
            yes=bool(args.yes),
            force=bool(args.force),
        )
        if as_json:
            _out(format_json(res))
            return 0 if res.get("ok") else 1
        if res.get("diff"):
            _out(res["diff"])
        _out(res.get("message") or "")
        for err in res.get("errors") or []:
            _out(f"[错误] {err}", err=True)
        return 0 if res.get("ok") else 1

    if sub == "view":
        res = build_hub_view(paths, profile=args.profile, target=args.target)
        _out(format_json(res))
        return 0

    if sub == "env-check":
        res = check_mcp_env_vars(paths)
        if as_json:
            _out(format_json(res))
            return 0 if res["ok"] else 1
        if not res["vars"]:
            _out(res["message"])
            return 0
        rows = [
            [v["name"], "已设置" if v["present"] else "缺失", ", ".join(v["servers"])]
            for v in res["vars"]
        ]
        _out(render_table(["环境变量", "状态", "关联 MCP"], rows))
        _out(res["message"])
        return 0 if res["ok"] else 1

    return 1


def _cmd_mem(args: argparse.Namespace) -> int:
    paths = get_paths()
    sub = args.mem_cmd
    as_json = bool(getattr(args, "json", False))

    if sub == "add":
        res = add_memory(
            paths,
            title=args.title,
            content=args.content,
            scope=args.scope,
            kind=args.kind,
            tags=args.tags,
            source=args.source,
            status=args.status,
            mem_id=args.mem_id,
            allow_redacted=bool(args.allow_redacted),
        )
        if as_json:
            _out(format_json(res))
        else:
            _out(res["message"])
        return 0

    if sub == "search":
        q = " ".join(args.query).strip()
        res = search_memory(
            paths,
            query=q,
            cwd=args.cwd,
            scope=args.scope,
            kind=args.kind,
            status=args.status,
            limit=int(args.limit),
        )
        if as_json:
            _out(format_json(res))
            return 0
        _out(f"允许作用域: {', '.join(res['allowed_scopes'])}")
        if not res["results"]:
            _out(f"未找到与「{q}」匹配的记忆。")
            return 0
        rows = [
            [r["id"], r["scope"], r["kind"], r["status"], r["title"][:36], r["snippet"][:60]]
            for r in res["results"]
        ]
        _out(render_table(["ID", "作用域", "类型", "状态", "标题", "摘要"], rows))
        return 0

    if sub == "list":
        res = list_memory(
            paths,
            cwd=args.cwd,
            scope=args.scope,
            kind=args.kind,
            status=args.status,
            limit=int(args.limit),
            enforce_cwd=False,
        )
        if as_json:
            _out(format_json(res))
            return 0
        if not res["items"]:
            _out("暂无匹配的记忆。")
            return 0
        rows = [
            [it["id"], it["scope"], it["kind"], it["status"], it["title"][:42], it["updated"]]
            for it in res["items"]
        ]
        _out(render_table(["ID", "作用域", "类型", "状态", "标题", "更新时间"], rows))
        return 0

    if sub == "show":
        res = get_memory(paths, args.id)
        if as_json:
            _out(format_json(res))
            return 0 if res.get("ok") else 1
        if not res.get("ok"):
            _out(f"[错误] {res.get('error')}", err=True)
            return 1
        it = res["item"]
        _out(f"ID:      {it['id']}")
        _out(f"标题:    {it['title']}")
        _out(f"作用域:  {it['scope']} | 类型: {it['kind']} | 状态: {it['status']}")
        _out(f"标签:    {', '.join(it['tags']) or '-'} | 来源: {it['source']}")
        _out(f"文件:    {it['file_path']}")
        _out(f"时间:    created={it['created']} | updated={it['updated']}")
        _out("\n" + (it.get("content") or ""))
        return 0

    if sub == "edit":
        res = update_memory(
            paths,
            args.id,
            title=args.title,
            content=args.content,
            scope=args.scope,
            kind=args.kind,
            tags=args.tags,
            status=args.status,
            allow_redacted=bool(args.allow_redacted),
        )
        if as_json:
            _out(format_json(res))
        else:
            _out(res["message"])
        return 0

    if sub == "approve":
        if args.all_drafts:
            res = approve_all_drafts(paths, scope=args.scope)
        else:
            if not args.id:
                raise MemoryError("请提供记忆 ID 或传入 --all-drafts")
            res = approve_memory(paths, args.id)
        if as_json:
            _out(format_json(res))
        else:
            _out(res["message"])
        return 0

    if sub == "merge":
        res = merge_memories(
            paths,
            args.keep_id,
            args.drop_id,
            title=args.title,
            content=args.content,
            tags=args.tags,
            allow_redacted=bool(args.allow_redacted),
            dry_run=bool(args.dry_run),
            yes=bool(args.yes),
        )
        if as_json:
            _out(format_json(res))
        else:
            if res.get("diff"):
                _out(res["diff"])
            _out(res["message"])
        return 0

    if sub == "archive":
        res = archive_memory(paths, args.id)
        if as_json:
            _out(format_json(res))
        else:
            _out(res["message"])
        return 0

    if sub == "delete":
        if not args.yes:
            payload = {"ok": False, "deleted": False, "id": args.id, "message": "未确认删除，请加 --yes"}
            if as_json:
                _out(format_json(payload))
            else:
                _out(payload["message"])
            return 0
        res = delete_memory(paths, args.id)
        if as_json:
            _out(format_json(res))
        else:
            _out(res["message"])
        return 0

    if sub == "sync":
        res = sync_memories(paths, full=bool(args.full))
        if as_json:
            _out(format_json(res))
            return 0 if res.get("ok") else 1
        _out(res["message"])
        for e in res.get("errors") or []:
            _out(f"[错误] {e['path']}: {e['error']}", err=True)
        return 0 if res.get("ok") else 1

    if sub == "import-legacy":
        res = import_legacy_memories(
            paths,
            source=args.source,
            dry_run=bool(args.dry_run),
            yes=bool(args.yes),
        )
        if as_json:
            _out(format_json(res))
            return 0
        _out(
            f"扫描结果: codex={res['found_by_source']['codex']} | "
            f"workbuddy={res['found_by_source']['workbuddy']} | "
            f"claude={res['found_by_source']['claude']}"
        )
        if res["by_scope"]:
            _out("按作用域分布: " + ", ".join(f"{k}={v}" for k, v in res["by_scope"].items()))
        for w in res.get("warnings") or []:
            _out(f"[提示] {w}", err=True)
        _out(res["message"])
        return 0

    if sub == "dedup":
        res = find_memory_duplicates(paths, threshold=float(args.threshold), scope=args.scope)
        if as_json:
            _out(format_json(res))
            return 0
        if not res["pairs"]:
            _out(res["message"])
            return 0
        rows = [
            [str(p["similarity"]), p["scope"], p["a"]["id"], p["b"]["id"], p["a"]["title"][:28], p["b"]["title"][:28]]
            for p in res["pairs"]
        ]
        _out(render_table(["相似度", "作用域", "条目 A", "条目 B", "标题 A", "标题 B"], rows))
        _out(res["message"])
        return 0

    if sub == "view":
        res = build_memory_view(
            paths,
            query=args.query,
            scope=args.scope,
            kind=args.kind,
            status=args.status,
            cwd=args.cwd,
            mem_id=args.mem_id,
            sort=getattr(args, "sort", "updated_desc"),
            limit=int(args.limit),
        )
        _out(format_json(res))
        return 0

    return 1


def _cmd_mcp_serve(args: argparse.Namespace) -> int:
    paths = get_paths()
    return serve_memory_mcp(
        paths,
        default_cwd=args.default_cwd,
        read_only=bool(args.read_only),
    )


def _cmd_pack(args: argparse.Namespace) -> int:
    paths = get_paths()
    sub = args.pack_cmd
    as_json = bool(getattr(args, "json", False))

    if sub == "stats":
        res = get_repo_stats(Path(args.repo_path), sample_budget=int(args.budget))
        if as_json:
            _out(format_json(res))
            return 0
        _out(res["message"])
        lang_rows = [
            [lang, format_int(cnt), format_int(res["language_bytes"].get(lang, 0))]
            for lang, cnt in list(res["language_counts"].items())[:12]
        ]
        if lang_rows:
            _out(render_table(["语言", "文件数", "字节数"], lang_rows))
        hs = res["git_hotspots"]
        if hs["available"] and hs["top_files"]:
            _out("\n近 90 天 Git 热点:")
            hs_rows = [[x["path"], str(x["changes"])] for x in hs["top_files"][:10]]
            _out(render_table(["文件", "变更次数"], hs_rows))
        elif not hs["available"]:
            _out(f"\nGit 热点: 已降级跳过（{hs['reason']}）")
        return 0

    if sub == "build":
        out_p = Path(args.out) if args.out else None
        res = build_context_pack(
            paths,
            Path(args.repo_path),
            budget=int(args.budget),
            task=args.task or "",
            out_path=out_p,
        )
        if as_json:
            _out(format_json(res))
            return 0
        _out(res["message"])
        _out(
            f"  文件: {res['included_files']}/{res['file_count']}（提取符号 {res['symbol_count']}）"
            f" | 原始 ~{format_int(res['raw_tokens'])} → 输出 ~{format_int(res['estimated_tokens'])} token"
            f" | Tier1={res['tier_tokens']['tier1']} Tier2={res['tier_tokens']['tier2']} Tier3={res['tier_tokens']['tier3']}"
        )
        return 0

    if sub == "inject":
        raw_targets = [t.strip() for t in (args.targets or "").split(",") if t.strip()]
        res = inject_context_pack(
            paths,
            Path(args.repo_path),
            targets=raw_targets or None,
            budget=int(args.budget),
            task=args.task or "",
            dry_run=bool(args.dry_run),
            yes=bool(args.yes),
            create=bool(args.create),
        )
        if as_json:
            _out(format_json(res))
            return 0 if res.get("ok") else 1
        rows = [
            [r["target"], r["status"], r["backup_id"] or "-", r["message"]]
            for r in res["results"]
        ]
        _out(render_table(["目标", "状态", "备份编号", "说明"], rows))
        if res.get("diff"):
            _out("\n" + res["diff"])
        _out("\n" + res["message"])
        for err in res.get("errors") or []:
            _out(f"[错误] {err}", err=True)
        return 0 if res.get("ok") else 1

    if sub == "restore":
        if args.list:
            backups = [b.to_dict() for b in list_pack_backups(paths, Path(args.repo_path), target=args.target)]
            if as_json:
                _out(format_json({"ok": True, "target": args.target, "backups": backups}))
                return 0
            if not backups:
                _out(f"{args.target} 暂无 ContextPack 备份。")
                return 0
            rows = [[b["backup_id"], format_int(b["size"]), b["sha256"][:12], b["created_at"]] for b in backups]
            _out(render_table(["备份编号", "字节数", "SHA256(前12位)", "时间"], rows))
            return 0
        res = restore_pack_backup(
            paths,
            Path(args.repo_path),
            args.target,
            args.backup_id,
            dry_run=bool(args.dry_run),
            yes=bool(args.yes),
        )
        if as_json:
            _out(format_json(res))
            return 0 if res.get("ok") else 1
        if res.get("diff"):
            _out(res["diff"])
        _out(res.get("message") or "")
        for err in res.get("errors") or []:
            _out(f"[错误] {err}", err=True)
        return 0 if res.get("ok") else 1

    if sub == "view":
        res = build_pack_view(
            paths,
            repo=args.repo or "",
            budget=int(args.budget),
            task=args.task or "",
        )
        _out(format_json(res))
        return 0

    return 1


def main(argv: Sequence[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    is_mcp_serve = len(raw_argv) > 0 and raw_argv[0] == "mcp-serve"
    if not is_mcp_serve:
        _ensure_utf8_stdio()
    else:
        reconf = getattr(sys.stderr, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except tomllib.TOMLDecodeError as exc:
        msg = f"配置文件解析失败（TOML 语法错误）: {exc}"
        if getattr(args, "json", False):
            _out(format_json({"ok": False, "error": msg}))
        else:
            _out(f"[错误] {msg}", err=True)
        return 2
    except CredsHealthError as exc:
        msg = str(exc)
        if getattr(args, "json", False):
            _out(format_json({"ok": False, "error": msg}))
        else:
            _out(f"[错误] {msg}", err=True)
        return 2
    except KeysError as exc:
        msg = str(exc)
        if getattr(args, "json", False):
            _out(format_json({"ok": False, "error": msg}))
        else:
            _out(f"[错误] {msg}", err=True)
        return 2
    except HubError as exc:
        msg = str(exc)
        if getattr(args, "json", False):
            _out(format_json({"ok": False, "error": msg}))
        else:
            _out(f"[错误] {msg}", err=True)
        return 2
    except MemoryError as exc:
        msg = str(exc)
        if getattr(args, "json", False):
            _out(format_json({"ok": False, "error": msg}))
        else:
            _out(f"[错误] {msg}", err=True)
        return 2
    except PackError as exc:
        msg = str(exc)
        if getattr(args, "json", False):
            _out(format_json({"ok": False, "error": msg}))
        else:
            _out(f"[错误] {msg}", err=True)
        return 2
    except KbError as exc:
        msg = str(exc)
        if getattr(args, "json", False):
            _out(format_json({"ok": False, "error": msg}))
        else:
            _out(f"[错误] {msg}", err=True)
        return 2
    except SecretsError as exc:
        msg = str(exc)
        if getattr(args, "json", False):
            _out(format_json({"ok": False, "error": msg}))
        else:
            _out(f"[错误] {msg}", err=True)
        return 1
    except (OSError, UnicodeError) as exc:
        msg = f"读取/写入配置文件或数据文件失败: {exc}"
        if getattr(args, "json", False):
            _out(format_json({"ok": False, "error": msg}))
        else:
            _out(f"[错误] {msg}", err=True)
        return 2
