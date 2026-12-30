"""命令行入口：``scan`` / ``report`` / ``list-pool`` / ``ledger``。

引擎模块在函数内延迟导入，便于在引擎尚未落盘时，流水线与测试独立运行。
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
from pathlib import Path
from typing import Any, Callable, Optional

from chanlunascan.config import load_config
from chanlunascan.data.sample_provider import SampleProvider
from chanlunascan.data.wind_export import WindExportProvider
from chanlunascan.news.context import build_news_context
from chanlunascan.news.wind_export import NewsWindExportProvider
from chanlunascan.notify.push import push_report
from chanlunascan.report.html_report import render_html
from chanlunascan.report.report import build_report, render_markdown
from chanlunascan.screening.pool import merge_pool
from chanlunascan.screening.scoring import collect_candidates, rank_candidates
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


def _default_provider(config: dict[str, Any]):
    data_cfg = config.get("data", {}) or {}
    cache_dir = data_cfg.get("cache_dir") or str(
        Path(config["report"]["out_dir"]).expanduser().parent / "cache"
    )
    if data_cfg.get("provider") == "sample":
        return SampleProvider()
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
    """执行 取数 -> 分析 -> 评分 -> 台账记录/了结 -> 报告 -> 落盘 流水线。"""
    pool = merge_pool(config)
    period = str(config["period"])
    today = dt.date.today()
    begin_date = (today - dt.timedelta(days=int(config["history_days"]))).isoformat()
    end_date = today.isoformat()

    provider = provider or _default_provider(config)
    analyzer = analyzer or _default_engine_analyzer

    results: list[Any] = []
    errors: list[dict[str, Any]] = []
    for code in pool:
        records = provider.fetch_records(code, period, begin_date, end_date)
        if not records:
            errors.append({"code": code, "error": "缓存中无行情记录（数据缺口）"})
            continue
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
    candidates = collect_candidates(
        results,
        screening,
        news_factors=factor_map,
        news_weight=news_weight,
    )
    top = rank_candidates(candidates, screening["max_results"])
    watchlist = candidates[len(top) :]

    tracking_cfg = config.get("tracking", {}) or {}
    ledger_data: dict[str, Any] = {"open": [], "closed": [], "summary": None}
    if tracking_cfg.get("enabled", True) and tracking_enabled:
        ledger = SignalLedger(tracking_cfg["ledger_file"], enabled=True)
        ledger.record_candidates(candidates, period)
        ledger.close_records(candidates)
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
    }
    news_payload = {"factor_by_code": factor_map, "items": news_items}
    portfolio_cfg = config.get("portfolio", {}) or {}
    holding_codes = list(portfolio_cfg.get("holding_codes") or [])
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
