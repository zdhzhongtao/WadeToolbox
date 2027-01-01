"""命令行入口：``scan`` / ``report`` / ``list-pool`` / ``ledger`` / ``portfolio`` / ``backtest``。

引擎模块在函数内延迟导入，便于在引擎尚未落盘时，流水线与测试独立运行。
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path
from typing import Any, Callable, Optional

from chanlunascan.backtest.engine import run_backtest
from chanlunascan.config import load_config
from chanlunascan.data.sample_provider import SampleProvider
from chanlunascan.data.wind_export import WindExportProvider
from chanlunascan.news.context import build_news_context
from chanlunascan.news.wind_export import NewsWindExportProvider
from chanlunascan.notify.push import push_report
from chanlunascan.portfolio.book import PortfolioBook
from chanlunascan.report.backtest_report import render_backtest_markdown
from chanlunascan.report.html_report import render_html
from chanlunascan.report.report import build_report, render_markdown
from chanlunascan.screening.pool import merge_pool
from chanlunascan.screening.scoring import (
    collect_candidates,
    dedupe_candidates,
    filter_recent_candidates,
    latest_trading_dates,
    rank_candidates,
    resolve_verdicts,
)
from chanlunascan.strategy import get_strategy
from chanlunascan.strategy.profiles import get_active_profile_id, resolve_profile
from chanlunascan.tracking.ledger import SignalLedger


# --------------------------------------------------------------------------- #
# 流水线（可注入 provider / analyzer，供单元测试解耦引擎）
# --------------------------------------------------------------------------- #


def _default_engine_analyzer(records: list[dict[str, Any]], params: dict[str, Any]) -> Any:
    """延迟导入缠论引擎；引擎缺失时抛 ImportError，由上层记录为单只错误。"""
    from chanlunascan.chanlun.bars import from_records
    from chanlunascan.chanlun.engine import analyze

    bars = from_records(records)
    return analyze(bars, params)


def _linked_analyzer(
    config: dict[str, Any],
    analyzer: Optional[Callable[[list[dict[str, Any]], dict[str, Any]], Any]],
) -> Callable[[list[dict[str, Any]], dict[str, Any]], Any]:
    """按 screening 配置构造级别联立 analyzer；显式传入的 analyzer 优先，不覆盖。"""
    if analyzer is not None:
        return analyzer
    from chanlunascan.chanlun.multitimeframe import make_linked_analyzer

    screening = config.get("screening", {}) or {}
    enabled = bool(screening.get("multitimeframe_enabled", False))
    higher_period = str(screening.get("higher_period") or "11")
    return make_linked_analyzer(enabled, higher_period, base_analyzer=_default_engine_analyzer)


def _default_provider(config: dict[str, Any]):
    data_cfg = config.get("data", {}) or {}
    cache_dir = data_cfg.get("cache_dir") or str(
        Path(config["report"]["out_dir"]).expanduser().parent / "cache"
    )
    if data_cfg.get("provider") == "sample":
        return SampleProvider()
    if data_cfg.get("provider") == "sqlite":
        db_path = data_cfg.get("sqlite_path")
        if db_path and Path(db_path).expanduser().exists():
            from chanlunascan.data.sqlite_provider import SqliteKlineProvider

            return SqliteKlineProvider(db_path)
        # 数据库未配置/不存在时回退 JSON 缓存，避免整个扫描无数据。
    return WindExportProvider(cache_dir)


def _default_news_provider(config: dict[str, Any]) -> NewsWindExportProvider:
    news_cfg = config.get("news", {}) or {}
    cache_dir = news_cfg.get("cache_dir") or str(
        Path(config["report"]["out_dir"]).expanduser().parent / "news"
    )
    return NewsWindExportProvider(cache_dir)


def run_scan(
    config: dict[str, Any],
    provider: Optional[Any] = None,
    analyzer: Optional[Callable[[list[dict[str, Any]], dict[str, Any]], Any]] = None,
    report_mode: str = "scan",
    news_provider: Optional[Any] = None,
    tracking_enabled: bool = True,
) -> dict[str, Any]:
    """执行 取数 -> 分析 -> 评分 -> 台账记录/了结 -> 报告 -> 落盘 流水线。

    扫描前按激活 profile 解析基线覆盖，把 ``screening`` / ``engine`` / ``backtest``
    三段合并结果写回 config；报表对象标注当前策略标识。未知 profile id 回退 default。
    """
    active_id = get_active_profile_id(config)
    resolved = resolve_profile(config, active_id)
    config["screening"] = resolved["screening"]
    config["engine"] = resolved["engine"]
    config["backtest"] = resolved["backtest"]

    pool = merge_pool(config)
    period = str(config["period"])
    today = dt.date.today()
    begin_date = (today - dt.timedelta(days=int(config["history_days"]))).isoformat()
    end_date = today.isoformat()

    provider = provider or _default_provider(config)
    analyzer = _linked_analyzer(config, analyzer)

    results: list[Any] = []
    errors: list[dict[str, Any]] = []
    available_dates: set[str] = set()
    for code in pool:
        records = provider.fetch_records(code, period, begin_date, end_date)
        if not records:
            errors.append({"code": code, "error": "缓存中无行情记录（数据缺口）"})
            continue
        for bar in records:
            bar_date = str(bar.get("date") or bar.get("dt") or "")
            if bar_date:
                available_dates.add(bar_date)
        try:
            result = analyzer(records, config["engine"])
            if not getattr(result, "code", ""):
                result.code = code
            if not getattr(result, "period", ""):
                result.period = period
        except Exception as exc:  # 单只失败不中断整池
            errors.append({"code": code, "error": f"{type(exc).__name__}: {exc}"})
            continue
        results.append(result)

    news_cfg = config.get("news", {}) or {}
    news_enabled = bool(news_cfg.get("enabled", False))
    news_weight = float(news_cfg.get("weight", 0.0))
    factor_map: dict[str, float] = {}
    news_items: list[dict[str, Any]] = []
    if news_enabled:
        nprovider = news_provider or _default_news_provider(config)
        for code in pool:
            context = build_news_context(nprovider, code, begin_date, end_date, True)
            factor_map[code] = context["factor"]
            for item in context["items"]:
                enriched = dict(item)
                enriched.setdefault("code", code)
                news_items.append(enriched)

    screening = config["screening"]
    raw_candidates = collect_candidates(
        results,
        screening,
        news_factors=factor_map,
        news_weight=news_weight,
        dedupe=False,
    )
    # 台账保留全量去重信号，便于历史跟踪与了结；日报只展示最近 N 个交易日的新信号。
    all_candidates = dedupe_candidates(raw_candidates)
    resolve_verdicts(all_candidates)

    lookback_days = int(screening.get("recent_signal_trading_days", 3))
    recent_dates = latest_trading_dates(available_dates, lookback_days)
    signal_cutoff = recent_dates[0] if recent_dates else None
    candidates = filter_recent_candidates(raw_candidates, available_dates, lookback_days)
    candidates = dedupe_candidates(candidates)
    resolve_verdicts(candidates)

    top = rank_candidates(candidates, screening["max_results"])
    watchlist = candidates[len(top) :]

    tracking_cfg = config.get("tracking", {}) or {}
    ledger_data: dict[str, Any] = {"open": [], "closed": [], "summary": None}
    if tracking_cfg.get("enabled", True) and tracking_enabled:
        ledger = SignalLedger(tracking_cfg["ledger_file"], enabled=True)
        ledger.record_candidates(all_candidates, period)
        ledger.close_records(all_candidates)
        ledger_data = {
            "open": ledger.list_records("open"),
            "closed": ledger.list_records("closed"),
            "summary": ledger.summary(),
        }

    window = {
        "period": period,
        "begin_date": begin_date,
        "end_date": end_date,
        "history_days": config["history_days"],
        "available_data_end_date": max(available_dates) if available_dates else None,
        "recent_signal_trading_days": lookback_days,
        "signal_cutoff_date": signal_cutoff,
    }
    news_payload = {"factor_by_code": factor_map, "items": news_items}
    portfolio_cfg = config.get("portfolio", {}) or {}
    holding_codes = list(portfolio_cfg.get("holding_codes") or [])
    book_file = portfolio_cfg.get("file")
    if book_file:
        book = PortfolioBook(book_file)
        book_codes = book.holding_codes()
        if portfolio_cfg.get("include_closed", False):
            book_codes = book_codes + book.closed_codes()
        # 兼容旧配置：持仓簿为空时回退 legacy holding_codes 字段。
        holding_codes = book_codes or holding_codes
    report = build_report(
        top,
        watchlist,
        errors,
        window,
        ledger=ledger_data,
        news=news_payload,
        holding_codes=holding_codes,
    )
    report["report_mode"] = report_mode
    report["strategy"] = {
        "id": resolved["profile_id"],
        "name": resolved["name"],
        "description": resolved["description"],
    }

    markdown = render_markdown(report)
    html_text = render_html(report) if config["report"].get("include_html") else None
    written = push_report(report, markdown, html_text, config)

    return {
        "report": report,
        "markdown": markdown,
        "html": html_text,
        "written": written,
        "pool": pool,
    }


# --------------------------------------------------------------------------- #
# CLI 参数与命令
# --------------------------------------------------------------------------- #


def apply_overrides(config: dict[str, Any], args: argparse.Namespace) -> None:
    if args.period:
        config["period"] = args.period
    if args.out_dir:
        config["report"]["out_dir"] = args.out_dir
    if args.no_html:
        config["report"]["include_html"] = False
    if getattr(args, "no_tracking", False):
        config["tracking"]["enabled"] = False
    if getattr(args, "code", None):
        existing = list(config["pool"].get("codes") or [])
        merged = list(dict.fromkeys(existing + list(args.code)))
        config["pool"]["codes"] = merged


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="chanlunascan",
        description="缠论买卖点技术分析候选扫描工具（非投资建议，不提供下单通道）",
    )
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", help="配置 JSON 路径；缺省使用内置默认配置")
    common.add_argument("--period", help="周期：10 日K / 11 周K / 12 月K，覆盖配置")
    common.add_argument("--out-dir", help="报告输出目录，覆盖配置 report.out_dir")
    common.add_argument("--no-html", action="store_true", help="不生成 HTML 报告")
    common.add_argument("--no-tracking", action="store_true", help="跳过台账记录与了结")

    code_arg = dict(
        action="append",
        help="追加扫描代码；可重复传入，覆盖合并到标的池",
    )

    subparsers = parser.add_subparsers(dest="command", required=True)
    scan_parser = subparsers.add_parser(
        "scan", parents=[common], help="读取标的池 -> 取数 -> 分析 -> 评分 -> 台账 -> 生成报告"
    )
    scan_parser.add_argument("--code", **code_arg)
    subparsers.add_parser(
        "report", parents=[common], help="基于最近缓存重新生成报告"
    ).add_argument("--code", **code_arg)
    subparsers.add_parser(
        "list-pool", parents=[common], help="列出合并后的标的池代码"
    ).add_argument("--code", **code_arg)
    ledger_parser = subparsers.add_parser(
        "ledger", parents=[common], help="查看跟踪台账记录与汇总"
    )
    ledger_parser.add_argument(
        "--status",
        choices=("open", "closed", "all"),
        default="all",
        help="按状态过滤：open / closed / all",
    )
    ledger_parser.add_argument("--ledger-code", help="按代码过滤台账记录")

    portfolio_parser = subparsers.add_parser(
        "portfolio", parents=[common], help="查看与维护持仓 / 关注簿（本地记账，不接交易通道）"
    )
    portfolio_parser.add_argument(
        "action",
        choices=("list", "add-hold", "add-watch", "close"),
        nargs="?",
        default="list",
        help="簿操作；默认 list",
    )
    portfolio_parser.add_argument("--code", help="证券代码")
    portfolio_parser.add_argument("--name", help="名称")
    portfolio_parser.add_argument("--qty", type=float, help="持仓数量（add-hold）")
    portfolio_parser.add_argument("--cost", type=float, help="持仓成本价（add-hold）")
    portfolio_parser.add_argument("--date", help="日期（YYYY-MM-DD）；add-hold 为建仓日，close 为清仓日")
    portfolio_parser.add_argument("--price", type=float, help="清仓价（close，可选）")

    backtest_parser = subparsers.add_parser(
        "backtest", parents=[common], help="基于本地缓存行情运行离线模拟盘回测（不产生真实委托）"
    )
    backtest_parser.add_argument("--begin", help="回测起始日期 YYYY-MM-DD，覆盖配置 backtest.begin_date")
    backtest_parser.add_argument("--end", help="回测结束日期 YYYY-MM-DD，覆盖配置 backtest.end_date")

    web_parser = subparsers.add_parser(
        "web",
        parents=[common],
        help="启动本机离线 Web 管理后台（仅绑定 127.0.0.1，不接交易通道）",
    )
    web_parser.add_argument("--host", help="监听地址；缺省取配置 web.host")
    web_parser.add_argument("--port", type=int, help="监听端口；缺省取配置 web.port")

    nightly_parser = subparsers.add_parser(
        "nightly",
        parents=[common],
        help="每晚定时扫描：数据校验 -> 日K + 分钟级别聚合 -> 台账与日报（不自动交易）",
    )
    nightly_parser.add_argument("--date", help="覆盖运行日期 YYYY-MM-DD（默认今天）")
    nightly_parser.add_argument("--dry-run", action="store_true",
                                help="只计算与写产物，不写台账、不推送 webhook")
    nightly_parser.add_argument("--no-fetch", action="store_true",
                                help="跳过配置的数据更新命令")
    nightly_parser.add_argument("--fetch-command", help="临时覆盖数据更新命令")
    nightly_parser.add_argument(
        "--force",
        "--ignore-trading-calendar",
        dest="ignore_trading_calendar",
        action="store_true",
        help="忽略周末/节假日交易日闸门，仅用于显式手动补跑；定时任务默认启用跳过",
    )

    agg_parser = subparsers.add_parser(
        "aggregate-minutes",
        parents=[common],
        help="把本地 5m bar 聚合为 15m/30m/60m 并回写分钟库",
    )
    agg_parser.add_argument("--db", help="分钟 SQLite 路径（默认取 nightly.minute_db）")
    agg_parser.add_argument("--code", action="append", help="仅处理指定代码，可重复")
    agg_parser.add_argument("--since", help="仅聚合该日期之后的数据 YYYY-MM-DD")
    agg_parser.add_argument("--targets", help="逗号分隔目标级别，如 15m,30m,60m")

    import_minutes_parser = subparsers.add_parser(
        "import-minutes",
        parents=[common],
        help="把代理侧落盘的 Wind period=3 5m JSON 幂等导入 kline_min",
    )
    import_minutes_parser.add_argument(
        "--dir", required=True, help="Wind JSON 暂存目录（扫描 *.kline.json）"
    )
    import_minutes_parser.add_argument("--db", help="分钟 SQLite 路径（默认取 nightly.minute_db）")
    import_minutes_parser.add_argument("--code", action="append", help="仅导入指定代码，可重复")
    import_minutes_parser.add_argument("--wind-period", default="3", help="Wind K 线周期，5m 为 3")
    import_minutes_parser.add_argument("--source", default="wind_mcp", help="写入 source 字段")
    import_minutes_parser.add_argument(
        "--aggregate", action="store_true", help="导入后顺带聚合 15m/30m/60m"
    )
    import_minutes_parser.add_argument("--since", help="聚合起始日期 YYYY-MM-DD")
    import_minutes_parser.add_argument("--targets", help="聚合目标，如 15m,30m,60m")

    quality_parser = subparsers.add_parser(
        "data-quality",
        parents=[common],
        help="输出数据新鲜度/覆盖度机器可读报告（不补造数据；unavailable/partial 显式标注）",
    )
    quality_parser.add_argument("--db", help="行情 SQLite 路径（默认取 data.sqlite_path）")
    quality_parser.add_argument("--date", help="评估日期 YYYY-MM-DD（默认今天）")
    quality_parser.add_argument(
        "--wind-state", help="Wind 抓取状态 JSON 路径（默认自动发现 logs/wind_fetch_state.json）"
    )
    quality_parser.add_argument(
        "--master-events",
        help="可选权威主数据/公司行动 CSV/JSON/JSONL 快照，用于解释滞后代码",
    )
    quality_parser.add_argument(
        "--hash", action="store_true",
        help="计算整库 SHA256（大库有读盘成本，默认只记录大小/mtime）",
    )
    quality_parser.add_argument(
        "--summary", action="store_true",
        help="打印人类可读摘要而非完整 JSON",
    )

    universe_parser = subparsers.add_parser(
        "universe-snapshot",
        parents=[common],
        help="生成某日证券宇宙快照（只读 stock_master+日K；不补造行情）",
    )
    universe_parser.add_argument("--db", help="行情 SQLite 路径（默认取 data.sqlite_path）")
    universe_parser.add_argument("--date", help="快照日 YYYY-MM-DD（默认取库内最新交易日）")
    universe_parser.add_argument("--source", help="仅统计指定 kline_agg.source")
    universe_parser.add_argument("--active-only", action="store_true",
                                 help="仅保留 active_flag=1 的主数据")
    universe_parser.add_argument("--format", choices=("json", "csv"), default="json",
                                 help="输出格式（默认 json）")
    universe_parser.add_argument("--out", help="输出文件路径；缺省输出到 stdout")
    universe_parser.add_argument("--output-db",
                                 help="可选独立下游 SQLite，写入 universe_status（幂等 upsert）；"
                                      "不得与源库相同")

    backup_parser = subparsers.add_parser(
        "backup",
        parents=[common],
        help="对行情库/可选 paper 库做 SQLite 在线备份并生成 manifest（显式人工执行）",
    )
    backup_parser.add_argument("--source", help="源行情 SQLite 路径（默认取 data.sqlite_path）")
    backup_parser.add_argument("--paper-db", help="可选 paper 交易库路径，一并备份")
    backup_parser.add_argument("--target-dir", required=True, help="备份输出目录")
    backup_parser.add_argument("--label", help="文件名标签（如 daily）")
    backup_parser.add_argument("--keep", type=int, default=None,
                              help="保留同前缀备份数量（仅记录策略，不自动删除）")
    backup_parser.add_argument("--prune", action="store_true",
                              help="显式启用旧备份清理；必须与 --keep 一起使用")
    backup_parser.add_argument("--no-row-counts", action="store_true",
                              help="跳过各表 COUNT(*)（大库可减少读盘）")

    higher_parser = subparsers.add_parser(
        "aggregate-higher",
        parents=[common],
        help="从只读日K聚合周K(11)/月K(12)，输出 JSON/CSV 或独立派生库",
    )
    # --period 由 common 提供（10 日K / 11 周K / 12 月K）；本命令仅接受 11/12。
    higher_parser.add_argument("--db", help="行情 SQLite 路径（默认取 data.sqlite_path）")
    higher_parser.add_argument("--code", action="append", help="仅处理指定代码，可重复")
    higher_parser.add_argument("--start", help="起始日 YYYY-MM-DD")
    higher_parser.add_argument("--end", help="截止日 YYYY-MM-DD")
    higher_parser.add_argument("--source", help="限定 kline_agg.source")
    higher_parser.add_argument("--adjustment-type", help="限定复权类型 adjustment_type")
    higher_parser.add_argument("--format", choices=("json", "csv"), default="json")
    higher_parser.add_argument("--out", help="输出文件路径；缺省 JSON 输出到 stdout")
    higher_parser.add_argument("--output-db",
                              help="可选独立派生 SQLite，写入 kline_agg_higher（幂等 upsert）；"
                                   "不得与源库相同；不写主库 period=11/12")
    return parser


def _cmd_ledger(config: dict[str, Any], args: argparse.Namespace) -> int:
    tracking_cfg = config.get("tracking", {}) or {}
    ledger = SignalLedger(tracking_cfg["ledger_file"], enabled=bool(tracking_cfg.get("enabled", True)))
    records = ledger.list_records(status=args.status, code=args.ledger_code)
    for record in records:
        outcome = "-" if record["outcome_pct"] is None else f"{record['outcome_pct'] * 100:.2f}%"
        print(
            f"{record['code']} | {record['kind']} | {record['direction']} | {record['status']} | "
            f"信号日 {record['signal_dt'] or '-'} | outcome {outcome}"
        )
    summary = ledger.summary()
    avg_text = "-" if summary["avg_outcome_pct"] is None else f"{summary['avg_outcome_pct'] * 100:.2f}%"
    print(
        f"汇总：开放 {summary['open']}，已了结 {summary['closed']}，盈利 {summary['wins']}，"
        f"亏损 {summary['losses']}，平均 outcome {avg_text}（{summary['note']}）"
    )
    return 0


def _cmd_portfolio(config: dict[str, Any], args: argparse.Namespace) -> int:
    pcfg = config.get("portfolio", {}) or {}
    default_file = str(
        Path(config["report"]["out_dir"]).expanduser().parent / "portfolio" / "portfolio.json"
    )
    book = PortfolioBook(pcfg.get("file") or default_file)
    action = args.action

    if action == "add-hold":
        if not args.code or args.qty is None or args.cost is None:
            print("add-hold 需要 --code --qty --cost（--name / --date 可选）", file=sys.stderr)
            return 2
        book.add_holding(args.code, args.name or args.code, args.qty, args.cost, args.date or "")
        print(f"已登记持仓：{args.code} {args.name or ''}")
        return 0

    if action == "add-watch":
        if not args.code:
            print("add-watch 需要 --code（--name 可选）", file=sys.stderr)
            return 2
        book.add_watch(args.code, args.name or args.code)
        print(f"已加入观察名单：{args.code} {args.name or ''}")
        return 0

    if action == "close":
        if not args.code or not args.date:
            print("close 需要 --code --date（--price 可选）", file=sys.stderr)
            return 2
        if not book.close(args.code, args.date, args.price):
            print(f"未找到持仓记录：{args.code}", file=sys.stderr)
            return 2
        print(f"已标记清仓：{args.code}")
        return 0

    records = book.list_records()
    for record in records:
        qty = "-" if record.qty is None else record.qty
        cost = "-" if record.cost is None else record.cost
        print(
            f"{record.code} | {record.name} | {record.status} | qty {qty} | cost {cost} | "
            f"opened {record.opened_dt or '-'} | closed {record.closed_dt or '-'}"
        )
    print(
        f"持仓 {len(book.holding_codes())}　观察 {len(book.watch_codes())}　"
        f"已清仓 {len(book.closed_codes())}"
    )
    return 0


def _cmd_backtest(config: dict[str, Any], args: argparse.Namespace) -> int:
    period = str(config["period"])
    backtest_cfg: dict[str, Any] = dict(config.get("backtest", {}) or {})
    begin = args.begin or backtest_cfg.get("begin_date")
    end = args.end or backtest_cfg.get("end_date")
    backtest_cfg["begin_date"] = begin
    backtest_cfg["end_date"] = end

    out_dir = Path(args.out_dir or config["report"]["out_dir"]).expanduser()
    data_cfg = config.get("data", {}) or {}
    cache_dir = data_cfg.get("cache_dir") or str(
        Path(config["report"]["out_dir"]).expanduser().parent / "cache"
    )
    provider = WindExportProvider(cache_dir)

    pool = merge_pool(config)
    records_by_code: dict[str, list[dict[str, Any]]] = {}
    for code in pool:
        records = provider.fetch_records(code, period, begin, end)
        if records:
            records_by_code[code] = records

    strategy = get_strategy((config.get("strategy") or {}).get("name", "default"))
    book_file = (config.get("portfolio") or {}).get("file")
    book = PortfolioBook(book_file) if book_file else None

    result = run_backtest(
        records_by_code,
        strategy,
        config["screening"],
        backtest_cfg,
        book=book,
        engine_params=config["engine"],
    )

    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "backtest.json"
    md_path = out_dir / "backtest.md"
    json_path.write_text(
        json.dumps(result.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    md_path.write_text(render_backtest_markdown(result), encoding="utf-8")

    stats = result.stats
    print(
        f"回测完成：区间 {begin} ~ {end}，已了结 {stats['trade_count']} 笔，"
        f"期末净值 {stats['final_equity']:.2f}，最大回撤 {stats['max_drawdown'] * 100:.2f}%"
    )
    print(f"  输出：{json_path}")
    print(f"  输出：{md_path}")
    return 0


def _cmd_nightly(config: dict[str, Any], args: argparse.Namespace) -> int:
    """每晚定时任务：数据更新 -> 质量校验 -> 日K+分钟扫描 -> 台账/日报。"""
    from chanlunascan.nightly.job import run_nightly

    fetch_command = None
    if getattr(args, "no_fetch", False):
        fetch_command = ""
    elif getattr(args, "fetch_command", None):
        fetch_command = args.fetch_command

    summary = run_nightly(
        config,
        run_date=getattr(args, "date", None),
        dry_run=bool(getattr(args, "dry_run", False)),
        fetch_command=fetch_command,
        ignore_trading_calendar=bool(
            getattr(args, "ignore_trading_calendar", False)
        ),
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2, default=str))
    return 0 if summary.get("status") != "failed" else 1


def _cmd_aggregate_minutes(config: dict[str, Any], args: argparse.Namespace) -> int:
    """把库内 5m bar 本地聚合为 15/30/60m 并回写 kline_min。"""
    from chanlunascan.nightly.job import aggregate_minutes_cli

    db_path = args.db or (config.get("nightly", {}) or {}).get("minute_db") \
        or (config.get("data", {}) or {}).get("sqlite_path")
    if not db_path or not Path(db_path).expanduser().exists():
        print(f"分钟数据库不存在：{db_path}（可用 --db 指定）", file=sys.stderr)
        return 2
    targets = args.targets.split(",") if args.targets else None
    codes = args.code or None
    stats = aggregate_minutes_cli(db_path, codes=codes, since=args.since, targets=targets)
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    return 0


def _cmd_import_minutes(config: dict[str, Any], args: argparse.Namespace) -> int:
    """把代理侧落盘的 Wind 5m JSON 幂等导入 Scanner 分钟库。"""
    from chanlunascan.data.minute_store import (
        MinuteStore,
        code_from_wind_export_path,
        ingest_wind_export_file,
    )

    db_path = args.db or (config.get("nightly", {}) or {}).get("minute_db") \
        or (config.get("data", {}) or {}).get("sqlite_path")
    if not db_path:
        print("未配置分钟数据库路径（可用 --db 指定）", file=sys.stderr)
        return 2
    db_path = Path(db_path).expanduser()
    db_path.parent.mkdir(parents=True, exist_ok=True)

    stage_dir = Path(args.dir).expanduser()
    files = sorted(stage_dir.glob("*.kline.json"))
    if not files:
        print(f"暂存目录没有 *.kline.json：{stage_dir}", file=sys.stderr)
        return 2

    selected_codes = set(args.code or [])
    summary: dict[str, Any] = {
        "db": str(db_path),
        "dir": str(stage_dir),
        "period": str(args.wind_period),
        "files": len(files),
        "imported_files": 0,
        "skipped_period": 0,
        "skipped_code_filter": 0,
        "rows": 0,
        "written": 0,
        "codes": [],
        "errors": [],
    }
    store = MinuteStore(db_path)
    try:
        for file_path in files:
            try:
                payload = json.loads(file_path.read_text(encoding="utf-8"))
                meta = payload.get("meta") or {}
                period = str(meta.get("period") or args.period or "")
                if args.wind_period and period != str(args.wind_period):
                    summary["skipped_period"] += 1
                    continue
                code = code_from_wind_export_path(file_path)
                if selected_codes and code not in selected_codes:
                    summary["skipped_code_filter"] += 1
                    continue
                result = ingest_wind_export_file(
                    store,
                    file_path,
                    code=code,
                    expected_period=args.wind_period,
                    source=args.source,
                )
            except Exception as exc:  # 单文件失败不中断整批，错误可审计
                summary["errors"].append({
                    "file": file_path.name,
                    "error": str(exc)[:300],
                })
                continue
            summary["imported_files"] += 1
            summary["rows"] += int(result.get("rows") or 0)
            summary["written"] += int(result.get("written") or 0)
            if result["code"] not in summary["codes"]:
                summary["codes"].append(result["code"])
    finally:
        store.close()

    if args.aggregate and summary["imported_files"]:
        from chanlunascan.nightly.job import aggregate_minutes_cli

        targets = args.targets.split(",") if args.targets else None
        summary["aggregate"] = aggregate_minutes_cli(
            db_path,
            codes=args.code or None,
            since=args.since,
            targets=targets,
        )

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 1 if summary["errors"] else 0


def _cmd_data_quality(config: dict[str, Any], args: argparse.Namespace) -> int:
    """数据新鲜度/覆盖度报告；不联网、不写库、不补造 K 线或分钟 bar。"""
    from chanlunascan.data.coverage import (
        build_coverage_report,
        format_coverage_summary,
    )

    data_cfg = config.get("data", {}) or {}
    nightly_cfg = config.get("nightly", {}) or {}
    db_path = (
        getattr(args, "db", None)
        or data_cfg.get("sqlite_path")
        or nightly_cfg.get("minute_db")
    )
    wind_state = (
        getattr(args, "wind_state", None)
        or nightly_cfg.get("wind_fetch_state")
        or data_cfg.get("wind_fetch_state")
    )
    holidays = (config.get("holidays", {}) or {}).get("dates") or []
    workdays = (config.get("holidays", {}) or {}).get("workdays") or []

    report = build_coverage_report(
        db_path,
        today=getattr(args, "date", None),
        holidays=holidays,
        workdays=workdays,
        wind_state_path=wind_state,
        master_events_path=getattr(args, "master_events", None),
        include_hash=bool(getattr(args, "hash", False)),
    )
    if getattr(args, "summary", False):
        print(format_coverage_summary(report))
    else:
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))

    status = report.get("status")
    if status == "ok":
        return 0
    if status == "partial":
        return 3
    return 4  # unavailable 或未知：数据层不可用，供外部告警/调度判定


def _resolve_market_db(config: dict[str, Any], args: argparse.Namespace) -> str | None:
    data_cfg = config.get("data", {}) or {}
    nightly_cfg = config.get("nightly", {}) or {}
    return (
        getattr(args, "db", None)
        or data_cfg.get("sqlite_path")
        or nightly_cfg.get("minute_db")
    )


def _cmd_universe_snapshot(config: dict[str, Any], args: argparse.Namespace) -> int:
    """生成宇宙快照；默认只写文件/stdout，--output-db 写独立派生库。"""
    import csv

    from chanlunascan.data.universe_snapshot import (
        SNAPSHOT_FIELDS,
        build_universe_snapshot,
        write_snapshot_csv,
        write_snapshot_db,
        write_snapshot_json,
    )

    db_path = _resolve_market_db(config, args)
    report = build_universe_snapshot(
        db_path,
        snapshot_date=getattr(args, "date", None),
        source=getattr(args, "source", None),
        active_only=bool(getattr(args, "active_only", False)),
    )

    out_path = getattr(args, "out", None)
    if out_path:
        if args.format == "csv":
            written = write_snapshot_csv(report, Path(out_path))
        else:
            written = write_snapshot_json(report, Path(out_path))
        print(f"已写出快照：{written}（{len(report.get('rows', []))} 行）")
    elif args.format == "csv":
        writer = csv.DictWriter(sys.stdout, fieldnames=list(SNAPSHOT_FIELDS))
        writer.writeheader()
        for row in report.get("rows", []):
            writer.writerow({k: row.get(k) for k in SNAPSHOT_FIELDS})
    else:
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))

    output_db = getattr(args, "output_db", None)
    if output_db:
        counts = write_snapshot_db(report, Path(output_db), db_path)
        print(f"已写入派生库：{output_db} {counts}", file=sys.stderr)

    status = report.get("status")
    if status == "ok":
        return 0
    if status == "partial":
        return 3
    return 4


def _cmd_backup(config: dict[str, Any], args: argparse.Namespace) -> int:
    """SQLite 在线备份 + manifest；默认不清理旧备份。"""
    from chanlunascan.ops.backup import BackupError, backup_many

    source = getattr(args, "source", None) or (
        (config.get("data", {}) or {}).get("sqlite_path")
    )
    if not source:
        print("备份源未指定：使用 --source 或在配置中设置 data.sqlite_path",
              file=sys.stderr)
        return 2

    keep = getattr(args, "keep", None)
    prune = bool(getattr(args, "prune", False))
    if prune and keep is None:
        print("--prune 必须与 --keep N 一起使用（默认不删除任何旧备份）",
              file=sys.stderr)
        return 2

    sources: list[tuple[str, str | None]] = [(source, getattr(args, "label", None))]
    paper_db = getattr(args, "paper_db", None)
    if paper_db:
        sources.append((paper_db, "paper"))

    try:
        result = backup_many(
            sources,
            args.target_dir,
            keep=keep,
            prune=prune,
            include_row_counts=not bool(getattr(args, "no_row_counts", False)),
        )
    except BackupError as exc:
        print(f"备份失败：{exc}", file=sys.stderr)
        return 1

    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0


def _cmd_aggregate_higher(config: dict[str, Any], args: argparse.Namespace) -> int:
    """日K -> 周/月聚合；默认写文件/stdout，不写主库 period=11/12。"""
    import csv

    from chanlunascan.data.higher_export import CSV_FIELDS, export_higher

    if args.period not in ("11", "12"):
        print(
            f"aggregate-higher 仅支持 --period 11(周K)/12(月K)，收到 {args.period!r}",
            file=sys.stderr,
        )
        return 2

    db_path = _resolve_market_db(config, args)
    if not db_path or not Path(db_path).expanduser().exists():
        print(f"行情数据库不存在：{db_path}（可用 --db 指定）", file=sys.stderr)
        return 2

    codes = args.code or None
    try:
        report = export_higher(
            db_path,
            args.period,
            codes=codes,
            start=args.start,
            end=args.end,
            source=args.source,
            adjustment_type=args.adjustment_type,
            out_path=args.out,
            fmt=args.format,
            output_db=args.output_db,
        )
    except ValueError as exc:
        print(f"参数错误：{exc}", file=sys.stderr)
        return 2

    if not args.out:
        if args.format == "csv":
            writer = csv.DictWriter(sys.stdout, fieldnames=list(CSV_FIELDS))
            writer.writeheader()
            for row in report.get("rows", []):
                writer.writerow({k: row.get(k) for k in CSV_FIELDS})
        else:
            print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    else:
        print(
            f"聚合完成：period={args.period} "
            f"rows={report['counts']['aggregated_rows']} "
            f"written={report.get('written', {})}"
        )
    return 0


def _print_summary(output: dict[str, Any]) -> None:
    report = output["report"]
    buy_count = sum(len(report["buy_candidates"][k]) for k in ("buy1", "buy2"))
    sell_count = sum(len(report["sell_candidates"][k]) for k in ("sell1", "sell2"))
    watch_count = len(report["watchlist"])
    error_count = len(report["errors"])
    print(f"标的池：{len(output['pool'])} 只")
    print(f"买点候选：{buy_count}　卖点候选：{sell_count}　观察名单：{watch_count}　异常：{error_count}")
    for kind, path in output["written"].items():
        print(f"  输出[{kind}]：{path}")


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        config = load_config(args.config)
        apply_overrides(config, args)

        if args.command == "ledger":
            return _cmd_ledger(config, args)

        if args.command == "portfolio":
            return _cmd_portfolio(config, args)

        if args.command == "backtest":
            return _cmd_backtest(config, args)

        if args.command == "nightly":
            return _cmd_nightly(config, args)

        if args.command == "aggregate-minutes":
            return _cmd_aggregate_minutes(config, args)

        if args.command == "import-minutes":
            return _cmd_import_minutes(config, args)

        if args.command == "data-quality":
            return _cmd_data_quality(config, args)

        if args.command == "universe-snapshot":
            return _cmd_universe_snapshot(config, args)

        if args.command == "backup":
            return _cmd_backup(config, args)

        if args.command == "aggregate-higher":
            return _cmd_aggregate_higher(config, args)

        if args.command == "web":
            from chanlunascan.web.auth import ensure_auth
            from chanlunascan.web.server import run_server

            web_cfg = config.get("web", {}) or {}
            auth_info = ensure_auth(web_cfg)
            if auth_info.get("password"):
                print(
                    f"初始登录用户名：{auth_info['user']}　初始密码：{auth_info['password']}"
                )
                print("提示：首次登录后请尽快修改密码（本轮 CLI 未提供改密流程）。")
            host = args.host or web_cfg.get("host") or "127.0.0.1"
            port = args.port if args.port is not None else web_cfg.get("port") or 8765
            httpd = run_server(
                config,
                host=host,
                port=port,
                config_path=args.config,
                start_scheduler=True,
            )
            print(
                f"Web 管理后台已启动：http://{host}:{port}/ "
                "（仅本机访问，离线查看策略结构；不连接交易账户，不产生委托）"
            )
            httpd.serve_forever()
            return 0

        if args.command == "list-pool":
            pool = merge_pool(config)
            if not pool:
                print("标的池为空：请在配置 pool.codes 或外部清单文件中补充代码。", file=sys.stderr)
                return 2
            for code in pool:
                print(code)
            return 0

        pool = merge_pool(config)
        if not pool:
            print("标的池为空：请在配置 pool.codes 或外部清单文件中补充代码。", file=sys.stderr)
            return 2

        report_mode = "cache_regen" if args.command == "report" else "scan"
        # report 命令仅基于缓存重生成日报，不回写台账；台账记录与了结只在 scan 流程执行。
        tracking_enabled = args.command != "report"
        output = run_scan(config, report_mode=report_mode, tracking_enabled=tracking_enabled)
        _print_summary(output)
        return 0

    except FileNotFoundError as exc:
        print(f"文件错误：{exc}", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"配置错误：{exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # 兜底致命错误
        print(f"运行失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
