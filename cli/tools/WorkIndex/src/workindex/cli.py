"""Command-line interface for WorkIndex (`wi`)."""

from __future__ import annotations

import argparse
from dataclasses import asdict
import sqlite3
import sys
import threading

from . import __version__
from .ask import ask_index
from .config import get_data_dir, load_config, write_default_config
from .format import (
    format_ask_response,
    format_failures,
    format_index_summary,
    format_ocr_cache_clear,
    format_ocr_cache_stats,
    format_ocr_export,
    format_ocr_show,
    format_ocr_status,
    format_search_results,
    format_stats,
    should_use_color,
    to_json,
)
from .index import get_failures, get_stats, run_index
from .ocr import (
    SnapViewError,
    clear_ocr_cache,
    export_ocr_markdown,
    get_ocr_cache_stats,
    get_ocr_status,
    show_ocr_image,
)
from .opener import OpenerError, open_search_result
from .schedule import (
    DEFAULT_TIMES,
    format_schedule_results,
    install_schedule,
    schedule_status,
    uninstall_schedule,
)
from .search import VALID_SORTS, SearchFilters, search_index


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(errors="replace")
            except Exception:
                pass


def _split_multi(values: list[str] | None) -> list[str]:
    if not values:
        return []
    out: list[str] = []
    for raw in values:
        for part in raw.split(","):
            cleaned = part.strip()
            if cleaned:
                out.append(cleaned)
    return out


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="wi",
        description="WorkIndex - 零依赖本地全文检索 CLI（SQLite FTS5）",
    )
    parser.add_argument("--version", action="version", version=f"wi {__version__}")

    sub = parser.add_subparsers(dest="command", required=True)

    # wi init
    p_init = sub.add_parser("init", help="生成默认配置文件与运行目录")
    p_init.add_argument("--root", help="指定默认索引根目录（默认 C:\\1A.Work）")
    p_init.add_argument("--force", action="store_true", help="覆盖已存在的 config.toml")

    # wi index
    p_index = sub.add_parser("index", help="执行增量索引（或 --full 全量重建）")
    p_index.add_argument("--full", action="store_true", help="清空并全量重建索引（保留未变图片 OCR 缓存）")
    p_index.add_argument("--root", help="临时覆盖配置的索引根目录")
    p_index.add_argument("--no-ocr", action="store_true", help="本次跳过图片 OCR（保留已有 OCR 索引）")
    p_index.add_argument("--retry-no-text", action="store_true", help="重试此前标记为无文字（no_text）的图片")
    p_index.add_argument("--ocr-all", action="store_true", help="忽略 ocr.include_prefixes，扫描根目录下全部位图")
    p_index.add_argument("--ocr-strict", action="store_true", help="SnapView 不可用或探测失败时直接报错退出")
    p_index.add_argument("--json", action="store_true", help="以 JSON 格式输出索引摘要")

    # wi search
    p_search = sub.add_parser("search", help="全文检索（默认空格多词 AND，双引号短语精确连续匹配）")
    p_search.add_argument("query", nargs="*", help="检索关键词或短语（省略时按过滤条件列出最近修改的文档）")
    p_search.add_argument(
        "--vault",
        "--notes",
        dest="vault",
        action="store_true",
        help="一键聚焦 Tools.Document\\PersonalNote 与各项目根目录 Note.*.txt",
    )
    p_search.add_argument(
        "--source",
        action="append",
        help="按 Markdown frontmatter 的 source 过滤（如 wiz、youdao、desktop，支持逗号分隔或重复指定）",
    )
    p_search.add_argument(
        "--project",
        action="append",
        help="按顶层项目目录过滤（如 Carlsberg、Tool.Code，支持逗号分隔或重复指定）",
    )
    p_search.add_argument(
        "--ext",
        action="append",
        help="按扩展名过滤（如 md、.sql，支持逗号分隔或重复指定）",
    )
    p_search.add_argument("--path", dest="path_substr", help="按相对路径子串过滤（大小写不敏感）")
    p_search.add_argument("--after", help="仅包含该日期及之后修改的文件（YYYY-MM-DD 或 ISO 时间）")
    p_search.add_argument("--before", help="仅包含该日期及之前修改的文件（YYYY-MM-DD 或 ISO 时间）")
    p_search.add_argument("--limit", type=int, default=20, help="最多返回条数（默认 20）")
    p_search.add_argument(
        "--sort",
        choices=VALID_SORTS,
        default="relevance",
        help="排序方式：relevance（默认 bm25）、recent（修改时间倒序）、path（路径升序）",
    )
    p_search.add_argument("--json", action="store_true", help="输出 JSON 格式")
    p_search.add_argument("--no-color", action="store_true", help="关闭终端高亮颜色")

    # wi ask
    p_ask = sub.add_parser(
        "ask",
        help="本地混合语义检索：从自然语言问题提取关键词，AND 优先、不足时 OR 放宽并按覆盖率重排",
    )
    p_ask.add_argument("question", nargs="+", help="自然语言问题（如：关账平台超时怎么排查）")
    p_ask.add_argument(
        "--vault",
        "--notes",
        dest="vault",
        action="store_true",
        help="一键聚焦 Tools.Document\\PersonalNote 与各项目根目录 Note.*.txt",
    )
    p_ask.add_argument("--source", action="append", help="按 Markdown source 过滤")
    p_ask.add_argument("--project", action="append", help="按项目目录过滤")
    p_ask.add_argument("--ext", action="append", help="按扩展名过滤")
    p_ask.add_argument("--path", dest="path_substr", help="按相对路径子串过滤")
    p_ask.add_argument("--after", help="仅包含该日期及之后修改的文件")
    p_ask.add_argument("--before", help="仅包含该日期及之前修改的文件")
    p_ask.add_argument("--limit", type=int, default=10, help="最多返回条数（默认 10）")
    p_ask.add_argument("--json", action="store_true", help="输出 JSON 格式")
    p_ask.add_argument("--no-color", action="store_true", help="关闭终端高亮颜色")

    # wi schedule
    p_sched = sub.add_parser("schedule", help="Windows 计划任务：每日定时自动执行 `wi index` 增量索引")
    sched_sub = p_sched.add_subparsers(dest="schedule_action", required=True)
    for action_name, action_help in (
        ("install", "注册每日增量索引计划任务（默认 12:00 与 19:00）"),
        ("uninstall", "卸载已注册的计划任务"),
        ("status", "查看计划任务注册状态"),
    ):
        p_action = sched_sub.add_parser(action_name, help=action_help)
        p_action.add_argument(
            "--times",
            default=None,
            help="每天执行时间，逗号分隔 HH:MM（默认 12:00,19:00；uninstall 不传时自动发现已注册任务）",
        )
        p_action.add_argument("--json", action="store_true", help="输出 JSON 格式")
        if action_name == "install":
            p_action.add_argument("--wi-cmd", help="指定 wi.cmd 路径（默认使用本工具自带 wi.cmd）")
            p_action.add_argument("--dry-run", action="store_true", help="仅打印将执行的 schtasks 命令，不实际注册")

    # wi open
    p_open = sub.add_parser("open", help="打开上次搜索结果中的第 N 条（文档用 MdViewer，图片自动用 SnapView）")
    p_open.add_argument("rank", type=int, help="结果序号（从 1 开始）")
    open_mode = p_open.add_mutually_exclusive_group()
    open_mode.add_argument(
        "--obsidian",
        action="store_true",
        help="对 PersonalNote 库内笔记使用 obsidian:// URI 直达打开",
    )
    open_mode.add_argument(
        "--reveal",
        "--dir",
        dest="reveal",
        action="store_true",
        help="在资源管理器中定位文件所在目录",
    )
    open_mode.add_argument(
        "--default",
        dest="use_default",
        action="store_true",
        help="改用系统默认程序打开",
    )

    # wi ocr
    p_ocr = sub.add_parser("ocr", help="图片 OCR 状态、查看识别全文、导出汇总 Markdown 与缓存管理")
    ocr_sub = p_ocr.add_subparsers(dest="ocr_action", required=True)

    p_ocr_status = ocr_sub.add_parser("status", help="探测 SnapView OCR CLI 能力与缓存统计")
    p_ocr_status.add_argument("--json", action="store_true", help="输出 JSON 格式")

    p_ocr_show = ocr_sub.add_parser("show", help="查看图片完整 OCR 识别文本与行框坐标")
    p_ocr_show.add_argument("target", help="上次搜索结果序号或图片路径")
    p_ocr_show.add_argument("--json", action="store_true", help="输出 JSON 格式")

    p_ocr_export = ocr_sub.add_parser("export", help="将已缓存的图片 OCR 文字导出为 Markdown 汇总文档（零重复 OCR）")
    p_ocr_export.add_argument("--vault", "--notes", dest="vault", action="store_true", help="仅导出 PersonalNote 内图片")
    p_ocr_export.add_argument("--project", action="append", help="按项目目录过滤")
    p_ocr_export.add_argument("--path", dest="path_substr", help="按相对路径子串过滤")
    p_ocr_export.add_argument("--out", "-o", dest="out_path", help="输出 Markdown 文件路径（传 - 直接打印到 stdout）")
    p_ocr_export.add_argument("--json", action="store_true", help="输出 JSON 格式")

    p_ocr_cache = ocr_sub.add_parser("cache", help="查看或清空 OCR 缓存（不影响文本索引与源图片）")
    cache_mode = p_ocr_cache.add_mutually_exclusive_group()
    cache_mode.add_argument("--stats", action="store_true", help="查看缓存统计（默认）")
    cache_mode.add_argument("--clear", action="store_true", help="清空 OCR 缓存与 OCR 图片索引项")
    p_ocr_cache.add_argument("--json", action="store_true", help="输出 JSON 格式")

    # wi stats
    p_stats = sub.add_parser("stats", help="查看索引规模、分布与上次运行信息")
    p_stats.add_argument("--top", type=int, default=20, help="按扩展名/项目展示前 N 项（默认 20）")
    p_stats.add_argument("--json", action="store_true", help="输出 JSON 格式")

    # wi failures
    p_fail = sub.add_parser("failures", help="列出读取失败、编码异常、二进制或超上限的文件")
    p_fail.add_argument("--limit", type=int, default=100, help="最多展示条数（默认 100）")
    p_fail.add_argument("--json", action="store_true", help="输出 JSON 格式")

    return parser


def _cmd_init(args: argparse.Namespace) -> int:
    cfg_path, created = write_default_config(root=args.root, force=args.force)
    data_dir = get_data_dir()
    if created:
        print(f"已生成配置文件: {cfg_path}")
    else:
        print(f"配置文件已存在（未覆盖，可用 --force 重写）: {cfg_path}")
    print(f"运行数据目录:   {data_dir}")
    print(f"日志目录:       {data_dir / 'logs'}")
    return 0


def _cmd_index(args: argparse.Namespace) -> int:
    cfg = load_config()
    if args.root:
        cfg.root = args.root
    if args.ocr_all:
        cfg.ocr_include_prefixes = []
    cancel_event = threading.Event()
    try:
        summary = run_index(
            cfg,
            full=args.full,
            no_ocr=bool(args.no_ocr),
            retry_no_text=bool(args.retry_no_text),
            ocr_strict=bool(args.ocr_strict),
            cancel_event=cancel_event,
        )
    except KeyboardInterrupt:
        cancel_event.set()
        print("已中断。", file=sys.stderr)
        return 130
    if args.json:
        print(to_json(asdict(summary)))
    else:
        print(format_index_summary(summary, use_color=should_use_color(False)))
    return 0


def _cmd_search(args: argparse.Namespace) -> int:
    cfg = load_config()
    raw_query = " ".join(args.query)
    filters = SearchFilters(
        vault=args.vault,
        sources=_split_multi(args.source),
        projects=_split_multi(args.project),
        exts=_split_multi(args.ext),
        path_substr=args.path_substr,
        after=args.after,
        before=args.before,
        limit=args.limit,
        sort=args.sort,
    )
    response = search_index(cfg, raw_query, filters)
    if args.json:
        print(to_json(response.to_dict()))
    else:
        use_color = should_use_color(args.no_color)
        print(format_search_results(response, use_color=use_color))
    return 0


def _cmd_ask(args: argparse.Namespace) -> int:
    cfg = load_config()
    filters = SearchFilters(
        vault=args.vault,
        sources=_split_multi(args.source),
        projects=_split_multi(args.project),
        exts=_split_multi(args.ext),
        path_substr=args.path_substr,
        after=args.after,
        before=args.before,
        limit=args.limit,
        sort="relevance",
    )
    response = ask_index(cfg, " ".join(args.question), filters)
    if args.json:
        print(to_json(response.to_dict()))
    else:
        print(format_ask_response(response, use_color=should_use_color(args.no_color)))
    return 0


def _cmd_schedule(args: argparse.Namespace) -> int:
    action = args.schedule_action
    if action == "install":
        results = install_schedule(times=args.times, wi_cmd=args.wi_cmd, dry_run=args.dry_run)
    elif action == "uninstall":
        results = uninstall_schedule(times=args.times)
    else:
        results = schedule_status(times=args.times)
    if args.json:
        print(to_json([r.to_dict() for r in results]))
    else:
        print(format_schedule_results(action, results))
    return 0


def _cmd_open(args: argparse.Namespace) -> int:
    cfg = load_config()
    outcome = open_search_result(
        cfg,
        args.rank,
        obsidian=args.obsidian,
        use_default=args.use_default,
        reveal=bool(args.reveal),
    )
    print(outcome.message)
    return 0


def _cmd_ocr(args: argparse.Namespace) -> int:
    cfg = load_config()
    action = args.ocr_action
    if action == "status":
        data = get_ocr_status(cfg)
        print(to_json(data) if args.json else format_ocr_status(data))
        return 0
    if action == "show":
        data = show_ocr_image(cfg, args.target)
        print(to_json(data) if args.json else format_ocr_show(data))
        return 0
    if action == "export":
        data = export_ocr_markdown(
            cfg,
            vault=bool(args.vault),
            projects=_split_multi(args.project),
            path_substr=args.path_substr,
            out_path=args.out_path,
        )
        print(to_json(data) if args.json else format_ocr_export(data))
        return 0
    if action == "cache":
        if args.clear:
            data = clear_ocr_cache()
            print(to_json(data) if args.json else format_ocr_cache_clear(data))
        else:
            data = get_ocr_cache_stats()
            print(to_json(data) if args.json else format_ocr_cache_stats(data))
        return 0
    raise ValueError(f"未知的 ocr 子命令：{action}")


def _cmd_stats(args: argparse.Namespace) -> int:
    stats = get_stats(top_n=max(1, args.top))
    if args.json:
        print(to_json(stats))
    else:
        print(format_stats(stats))
    return 0


def _cmd_failures(args: argparse.Namespace) -> int:
    rows = get_failures(limit=max(1, args.limit))
    if args.json:
        print(to_json([asdict(r) for r in rows]))
    else:
        print(format_failures(rows))
    return 0


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "init":
            return _cmd_init(args)
        if args.command == "index":
            return _cmd_index(args)
        if args.command == "search":
            return _cmd_search(args)
        if args.command == "ask":
            return _cmd_ask(args)
        if args.command == "schedule":
            return _cmd_schedule(args)
        if args.command == "open":
            return _cmd_open(args)
        if args.command == "ocr":
            return _cmd_ocr(args)
        if args.command == "stats":
            return _cmd_stats(args)
        if args.command == "failures":
            return _cmd_failures(args)
        parser.error(f"Unknown command: {args.command}")
        return 2
    except SnapViewError as exc:
        print(f"错误 [{exc.error_code}]: {exc.message}", file=sys.stderr)
        return 2
    except (FileNotFoundError, NotADirectoryError, ValueError, OpenerError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    except sqlite3.Error as exc:
        print(
            f"错误: 索引库访问失败（可能已损坏或版本不兼容）：{exc}。"
            "请运行 `wi index --full` 重建索引（或删除 index.db 后重建）。",
            file=sys.stderr,
        )
        return 1
    except OSError as exc:
        print(f"错误: 文件或系统访问失败：{exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("已中断。", file=sys.stderr)
        return 130
