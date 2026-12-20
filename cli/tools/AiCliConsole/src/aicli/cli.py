"""Command-line entry point for `aicli`."""

from __future__ import annotations

import argparse
import getpass
import os
import re
import sys
import tomllib
import webbrowser
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Sequence

from . import __version__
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
from .models_sync import run_models_sync
from .paths import get_paths
from .probe import probe_target
from .providers import load_catalog, validate_preset
from .report import generate_html_report
from .secrets import SecretsError, SecretStore
from .specs import TOOLS, build_write_plan, extract_importable_secrets, extract_probe_target, read_status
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
        if creds["expired"]:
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
    validation_errors: list[dict[str, str]] = []
    for t in tools:
        for pname, pspec in sorted(presets.get(t, {}).items()):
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
                for p in providers.values()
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
        for p in providers.values()
    ]
    _out(render_table(["ID", "名称", "密钥名", "Claude URL", "Codex URL", "Kimi URL"], prov_rows))

    for t in tools:
        _out(f"\n== {t} 预设 ==")
        ps_rows = []
        for ps in sorted(presets.get(t, {}).values(), key=lambda x: x.name):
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
    try:
        plan = build_write_plan(
            tool,
            paths.config_for(tool),
            preset,
            provider,
            providers,
            secret_store,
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
    report = run_models_sync(
        paths.config_path,
        SecretStore(paths.secrets_path),
        tools=(args.tool,) if args.tool else TOOLS,
        provider_filter=args.provider,
        timeout=args.timeout,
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
        if not tr["sessions_exists"]:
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

    p_ms = sub.add_parser("models-sync", help="拉取提供方 /models 与本地预设目录比对（标出下线/改名/新增模型）")
    p_ms.add_argument("--tool", choices=TOOLS, help="只比对指定工具的预设")
    p_ms.add_argument("--provider", help="只检查指定提供方 ID")
    p_ms.add_argument("--timeout", type=float, default=10.0)
    p_ms.add_argument("--json", action="store_true")
    p_ms.set_defaults(func=_cmd_models_sync)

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

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    _ensure_utf8_stdio()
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
