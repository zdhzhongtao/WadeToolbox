"""vault-janitor 命令行入口（四步权责分离：scan / report / fix / apply / restore / backups / intake）。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sqlite3
import sys
from typing import Any
import webbrowser
import zipfile

from . import __version__
from .config import default_config_path, default_config_template, load_config
from .fix import ALL_SUPPORTED_ACTIONS, build_fix_plan
from .intake import run_intake
from .report import find_latest_findings_json, write_reports, write_reports_from_json
from .safety import SafetyError, apply_plan, list_backups, restore_backup
from .scanner import scan_vault
from .utils import atomic_write_text


def _print_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def _print_scan_summary(meta: dict[str, Any], stats: dict[str, Any], rules: list[dict[str, Any]]) -> None:
    el = meta.get("elapsed", {})
    print(f"[VaultJanitor] 库路径：{meta.get('vault_path')}")
    print(
        f"[VaultJanitor] 资产：笔记 {stats['notes_count']} 篇 ｜ "
        f"附件 {stats['attachments_count']} 个 ｜ "
        f"剪藏 HTML {stats['html_count']} 个 ｜ "
        f"总大小 {stats['total_size_human']}"
    )
    print(
        f"[VaultJanitor] 耗时：{el.get('total_sec')}s "
        f"(遍历 {el.get('walk_sec')}s / 解析 {el.get('parse_notes_sec')}s / "
        f"HTML {el.get('parse_html_sec')}s / 哈希 {el.get('hash_candidates_sec')}s / "
        f"缓存 {el.get('save_cache_sec')}s / 链接 {el.get('resolve_links_sec')}s / "
        f"规则 {el.get('rules_sec')}s)"
    )
    print(
        f"[VaultJanitor] 缓存：笔记命中 {stats['note_cache_hits']}/{stats['notes_count']} ｜ "
        f"HTML 命中 {stats['html_cache_hits']}/{stats['html_count']} ｜ "
        f"候选哈希计算 {stats['hash_candidates_computed']} / 命中 {stats['hash_candidates_cache_hits']}"
    )
    print("[VaultJanitor] 检查结果：")
    for r in rules:
        print(f"  - {r['rule_id']} {r['title']}: {r['count']} 条")
    if stats.get("symlinks_skipped_count"):
        print(
            f"[VaultJanitor] 提示：跳过符号链接 {stats['symlinks_skipped_count']} 项"
            "（不跟随链接；明细见 JSON stats.symlinks_skipped）"
        )


def _add_common_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--config", help="配置文件路径（默认 %%APPDATA%%\\VaultJanitor\\config.toml）")
    p.add_argument("--vault", help="笔记库根目录（覆盖配置）")
    p.add_argument("--data-dir", help="工具数据目录（覆盖 %%LOCALAPPDATA%%\\VaultJanitor）")
    p.add_argument("--include-backup", action="store_true", help="取消排除 _backup 目录")
    p.add_argument("--exclude", action="append", default=[], help="额外排除的目录（可多次指定）")
    p.add_argument("--json", action="store_true", help="以 JSON 格式输出结果")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="vault-janitor",
        description="Obsidian 笔记库管家（纯标准库，默认只读扫描，四步权责分离）",
    )
    parser.add_argument("--version", action="version", version=f"vault-janitor {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    # init-config
    p_init = sub.add_parser("init-config", help="生成默认 config.toml 模板")
    p_init.add_argument("--config", help="目标配置文件路径")
    p_init.add_argument("--vault", help="写入默认配置的目标库路径")
    p_init.add_argument("--force", action="store_true", help="覆盖已存在的配置")
    p_init.add_argument("--json", action="store_true", help="以 JSON 格式输出结果")

    # scan（只读，仅更新 cache.db）
    p_scan = sub.add_parser("scan", help="只读扫描全库并更新 SQLite 缓存")
    _add_common_args(p_scan)
    p_scan.add_argument("--no-html-refs", action="store_true", help="跳过剪藏 HTML 资源引用解析")

    # report（生成单文件 HTML 与 JSON 报告）
    p_rep = sub.add_parser("report", help="生成单文件离线 HTML 报告与 findings.json（只读）")
    _add_common_args(p_rep)
    p_rep.add_argument("--from-json", help="基于已有 findings.json 重新渲染 HTML（不重扫库）")
    p_rep.add_argument("--out-dir", help="报告输出目录（默认 %%LOCALAPPDATA%%\\VaultJanitor\\reports\\<时间戳>）")
    p_rep.add_argument("--no-html-refs", action="store_true", help="跳过剪藏 HTML 资源引用解析")
    p_rep.add_argument("--open", action="store_true", help="生成后用默认浏览器打开报告")

    # fix（只生成计划文件，绝不写库）
    p_fix = sub.add_parser("fix", help="基于 findings.json 生成修复计划（只产计划不写库）")
    _add_common_args(p_fix)
    p_fix.add_argument("--findings", help="指定 findings.json 路径（默认使用最新报告）")
    p_fix.add_argument("--actions", help="逗号分隔的修复动作，如 F-01,F-02,F-04（默认 F-01,F-02,F-04）")
    p_fix.add_argument("--include-heading-only", action="store_true", help="F-01 中一并纳入仅含单个标题的残篇")
    p_fix.add_argument("--keep-dup", action="append", default=[], metavar="REL_PATH",
                       help="F-06：指定重复附件组中保留的相对路径（可重复传入；未指定的组仅输出待人工确认）")
    p_fix.add_argument("--out", help="修复计划 JSON 输出路径")

    # apply（唯一允许改库的命令，需明确指定计划文件）
    p_app = sub.add_parser("apply", help="按修复计划文件执行变更（核对状态->备份->原子写/隔离）")
    _add_common_args(p_app)
    p_app.add_argument("plan", help="fix 命令生成的计划 JSON 文件路径")
    p_app.add_argument("--dry-run", action="store_true", help="仅核对校验与统计，不实际写库")
    p_app.add_argument("--confirm-large", action="store_true", help="确认单次修改超过 200 个文件")
    p_app.add_argument("--confirm-moves", action="store_true", help="确认单次隔离/移动超过 50 个文件")

    # restore
    p_res = sub.add_parser("restore", help="按备份 ID 或目录路径校验并逐字节回滚")
    _add_common_args(p_res)
    p_res.add_argument("backup", help="backup_id、备份目录路径或隔离目录路径")
    p_res.add_argument("--force", action="store_true", help="忽略人工修改冲突强制覆盖回滚")

    # backups
    p_bk = sub.add_parser("backups", help="列出历史备份记录")
    _add_common_args(p_bk)

    # intake（P1：收件箱归档）
    p_in = sub.add_parser("intake", help="收件箱文档归档（默认只预览；加 --apply 才复制入库）")
    _add_common_args(p_in)
    p_in.add_argument("source", help="源文档路径或收件箱目录")
    p_in.add_argument("--project", help="显式指定归属项目分区（对应 config.toml [intake.project_dirs] 的键）")
    p_in.add_argument("--target-dir", help="显式指定库内目标相对目录（如 _work/02-FCP-PP）")
    p_in.add_argument("--source-tag", default="desktop", help="写入 frontmatter 的 source 字段值（默认 desktop）")
    p_in.add_argument("--apply", action="store_true", help="实际执行复制入库与附件随迁（默认只预览）")
    p_in.add_argument("--move-to-trash", action="store_true", help="入库完成后把库外原件移至 Windows 回收站")
    p_in.add_argument("--recursive", action="store_true", help="递归扫描收件箱子目录（跳过隐藏目录、.obsidian 与符号链接）")
    p_in.add_argument("--include-images", action="store_true", help="把未被笔记引用的图片（截图等）也作为独立笔记随迁入库")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "init-config":
            cfg_path = Path(args.config) if args.config else default_config_path()
            if cfg_path.exists() and not args.force:
                if args.json:
                    _print_json({"config_path": str(cfg_path), "created": False, "error": "exists"})
                else:
                    print(f"配置文件已存在：{cfg_path}（如需覆盖请加 --force）", file=sys.stderr)
                return 1
            tpl = default_config_template(args.vault) if args.vault else default_config_template()
            atomic_write_text(cfg_path, tpl)
            if args.json:
                _print_json({"config_path": str(cfg_path), "created": True})
            else:
                print(f"已生成默认配置：{cfg_path}")
            return 0

        cfg = load_config(
            args.config,
            vault_path=args.vault,
            data_dir=args.data_dir,
            include_backup=bool(getattr(args, "include_backup", False)),
            extra_exclude=list(getattr(args, "exclude", []) or []),
        )
        if getattr(args, "no_html_refs", False):
            cfg.parse_html_resources = False

        if args.command == "scan":
            data = scan_vault(cfg)
            payload = data.to_json_dict()
            if args.json:
                _print_json(payload)
            else:
                _print_scan_summary(payload["meta"], payload["stats"], payload["rules"])
            return 0

        if args.command == "report":
            out_dir = Path(args.out_dir) if args.out_dir else None
            if args.from_json:
                rep_dir, html_path, json_path = write_reports_from_json(
                    cfg, Path(args.from_json), out_dir=out_dir
                )
                payload_summary = {
                    "report_dir": str(rep_dir),
                    "html": str(html_path),
                    "json": str(json_path),
                }
            else:
                data = scan_vault(cfg)
                rep_dir, html_path, json_path = write_reports(cfg, data, out_dir=out_dir)
                payload_dict = data.to_json_dict()
                payload_summary = {
                    "report_dir": str(rep_dir),
                    "html": str(html_path),
                    "json": str(json_path),
                    "elapsed": payload_dict["meta"]["elapsed"],
                    "stats": payload_dict["stats"],
                    "rule_counts": {r["rule_id"]: r["count"] for r in payload_dict["rules"]},
                }
                if not args.json:
                    _print_scan_summary(payload_dict["meta"], payload_dict["stats"], payload_dict["rules"])
            if args.open:
                webbrowser.open(html_path.as_uri())
            if args.json:
                _print_json(payload_summary)
            else:
                print(f"[VaultJanitor] HTML 报告：{html_path}")
                print(f"[VaultJanitor] JSON 明细：{json_path}")
            return 0

        if args.command == "fix":
            findings_path = Path(args.findings) if args.findings else find_latest_findings_json(cfg)
            if not findings_path or not findings_path.is_file():
                print("未找到 findings.json，请先运行 vault-janitor report 或用 --findings 指定。", file=sys.stderr)
                return 2
            actions = (
                [x.strip().upper() for x in args.actions.split(",") if x.strip()]
                if args.actions
                else None
            )
            if actions:
                known_actions = set(ALL_SUPPORTED_ACTIONS) | {"F-06"}
                unknown = [a for a in actions if a not in known_actions]
                if unknown:
                    msg = (
                        f"未知的修复动作：{', '.join(unknown)}"
                        f"（支持：{', '.join(sorted(known_actions))}）"
                    )
                    if args.json:
                        _print_json({"error": msg})
                    else:
                        print(f"[VaultJanitor][ERROR] {msg}", file=sys.stderr)
                    return 2
            plan_path, plan = build_fix_plan(
                cfg,
                findings_path,
                actions=actions,
                include_heading_only=args.include_heading_only,
                out_path=Path(args.out) if args.out else None,
                keep_duplicate_attachments=args.keep_dup,
            )
            res = {"plan_path": str(plan_path), "plan_id": plan["plan_id"], "summary": plan["summary"]}
            if args.json:
                _print_json({**res, "requested_actions": plan["requested_actions"]})
            else:
                s = plan["summary"]
                print(f"[VaultJanitor] 已生成修复计划（未改动笔记库）：{plan_path}")
                print(
                    f"[VaultJanitor] 动作：{','.join(plan['requested_actions'])} ｜ "
                    f"计划项 {s['total_actions']}（涉及 {s['unique_files']} 个文件，"
                    f"隔离 {s['quarantine_count']}，改写 {s['rewrite_count']}）｜ "
                    f"转待人工 {s['manual_skipped_count']}"
                )
                print(f"[VaultJanitor] 预览校验：vault-janitor apply \"{plan_path}\" --dry-run")
            return 0

        if args.command == "apply":
            result = apply_plan(
                cfg,
                Path(args.plan),
                confirm_large=args.confirm_large,
                confirm_moves=args.confirm_moves,
                dry_run=args.dry_run,
            )
            if args.json:
                _print_json(result)
            else:
                print(
                    f"[VaultJanitor] 状态：{result['status']} ｜ "
                    f"已执行：{result['applied']} ｜ 跳过：{len(result.get('skipped', []))}"
                )
                if result.get("backup_zip"):
                    print(f"[VaultJanitor] 备份包：{result['backup_zip']}")
                if result.get("quarantine_dir"):
                    print(f"[VaultJanitor] 隔离区：{result['quarantine_dir']}")
                if result.get("restore_hint"):
                    print(f"[VaultJanitor] 回滚命令：{result['restore_hint']}")
            return 0

        if args.command == "restore":
            result = restore_backup(cfg, args.backup, force=args.force)
            if args.json:
                _print_json(result)
            else:
                print(
                    f"[VaultJanitor] 回滚完成：{result['backup_id']} ｜ 恢复文件数：{result['restored_count']}"
                )
            return 0

        if args.command == "backups":
            items = list_backups(cfg)
            if args.json:
                _print_json({"backups": items})
            else:
                if not items:
                    print("[VaultJanitor] 暂无备份记录。")
                for it in items:
                    print(
                        f"  - {it['backup_id']} | {it.get('created_at','')} | "
                        f"文件 {it.get('item_count', '?')} | plan={it.get('plan_id','')}"
                    )
            return 0

        if args.command == "intake":
            if args.move_to_trash and not args.apply:
                if args.json:
                    print("[VaultJanitor][WARN] --move-to-trash 仅在 --apply 时生效；本次仅预览，未移动任何文件。", file=sys.stderr)
                else:
                    print("[VaultJanitor] 提示：--move-to-trash 仅在 --apply 时生效；本次仅预览，未移动任何文件。", file=sys.stderr)
            result = run_intake(
                cfg,
                Path(args.source),
                project=args.project,
                target_dir_rel=args.target_dir,
                source_tag=args.source_tag,
                apply_changes=args.apply,
                move_to_trash=args.move_to_trash,
                recursive=args.recursive,
                include_images=args.include_images,
            )
            if args.json:
                _print_json(result)
            else:
                print(f"[VaultJanitor] intake 状态：{result['status']} ｜ 条目：{result.get('item_count', 0)}")
                for it in result.get("items", []):
                    if it.get("status") == "skipped":
                        print(f"  - [跳过] {it.get('src_abs')}: {it.get('reason')}")
                    else:
                        print(
                            f"  - {it.get('src_abs')} -> {it.get('dest_rel')} "
                            f"(project={it.get('project')}, 随迁附件={len(it.get('assets', []))})"
                        )
                if result.get("manifest_path"):
                    print(f"[VaultJanitor] 清单：{result['manifest_path']}")
                elif result.get("note"):
                    print(f"[VaultJanitor] {result['note']}")
            return 0

        parser.print_help()
        return 1
    except (SafetyError, OSError, ValueError, KeyError, zipfile.BadZipFile, sqlite3.Error) as exc:
        if isinstance(exc, KeyError):
            print(f"[VaultJanitor][ERROR] 文件缺少必需字段或字段格式错误：{exc}", file=sys.stderr)
        elif isinstance(exc, zipfile.BadZipFile):
            print(f"[VaultJanitor][ERROR] 压缩包/备份 zip 已损坏：{exc}", file=sys.stderr)
        elif isinstance(exc, sqlite3.Error):
            print(f"[VaultJanitor][ERROR] 缓存数据库访问失败（可能被其他进程占用或已损坏）：{exc}", file=sys.stderr)
        else:
            print(f"[VaultJanitor][ERROR] {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
