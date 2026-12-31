"""模拟盘命令行：创建/查询/运行/暂停/停止/续跑/清理/报表/流式冒烟。

示例：
    python -m chanlunascan.paper_trading create --name demo --codes 600000,000001 \
        --cash 1000000 --start 2024-01-02 --end 2024-06-30
    python -m chanlunascan.paper_trading run --job <id>
    python -m chanlunascan.paper_trading report --job <id>
    python -m chanlunascan.paper_trading stream --synthetic --limit-codes 60
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path
from typing import Any, Optional

from . import db as db_mod
from .market import SqliteDayStream, load_daily_panel, market_meta
from .service import PaperService
from .synthetic import generate_synthetic_panel, normalize_code
from .streaming import (InMemoryReader, SqliteKlineReader, StreamConfig,
                        StreamRunner)


def _print(obj: Any) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2, default=str))


def _svc(args: argparse.Namespace) -> PaperService:
    return PaperService(
        args.db,
        report_dir=args.report_dir,
        alert_webhook_url=getattr(args, "alert_webhook_url", None),
        alert_on=getattr(args, "alert_on", "failure"),
        notify_state_dir=getattr(args, "notify_state_dir", None),
    )


def _split_codes(value: str) -> list[str]:
    return [normalize_code(c) for c in value.split(",") if c.strip()]


def _job_universe_codes(db_path: Any, job_id: str) -> Optional[list[str]]:
    """未显式传 ``--codes`` 时，默认使用建任务时持久化的股票池。"""
    try:
        con = sqlite3.connect(str(db_path))
        try:
            rows = con.execute(
                "SELECT wind_code FROM job_universe WHERE job_id=? "
                "ORDER BY wind_code",
                (job_id,),
            ).fetchall()
        finally:
            con.close()
    except sqlite3.Error:
        return None
    codes = [normalize_code(str(row[0])) for row in rows if row[0]]
    return codes or None


def _load_synthetic(args: argparse.Namespace):
    codes = _split_codes(args.codes) if getattr(args, "codes", None) else None
    df = generate_synthetic_panel(
        n_codes=3, n_days=args.days, start_date=args.start or "2024-01-02",
        codes=codes)
    # 由服务层按任务策略版本生成信号，避免 CLI 固定成均线交叉。
    return df, None


def _load_run_data(args: argparse.Namespace):
    """返回 (df, events, market_meta, stream_source)；真实库默认流式逐日引擎。"""
    sqlite_path = getattr(args, "real_sqlite", None)
    if sqlite_path:
        codes = _split_codes(args.codes) if getattr(args, "codes", None) else None
        if codes is None and getattr(args, "job", None):
            codes = _job_universe_codes(args.db, args.job)
        start = args.start
        end = args.end
        if getattr(args, "stream_daily", True):
            stream = SqliteDayStream(
                sqlite_path, codes=codes, start=start, end=end,
                batch_days=getattr(args, "batch_days", 20),
            ).prepare()
            meta = market_meta(sqlite_path, codes=codes, start=start, end=end)
            return None, None, meta, stream
        df = load_daily_panel(
            sqlite_path,
            codes=codes,
            start=start,
            end=end,
            limit_rows=getattr(args, "limit", 0) or None,
        )
        return df, None, market_meta(sqlite_path, codes=codes, start=start, end=end), None
    df, events = _load_synthetic(args)
    return df, events, None, None


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="paper-trading",
                                description="本地历史/仿真模拟盘（不自动下单、不承诺收益）")
    p.add_argument("--db", default=None, help="运行时 SQLite 路径（默认仓库外 ~/.local/share/...）")
    p.add_argument("--report-dir", default=None, help="报表输出目录")
    p.add_argument(
        "--alert-webhook-url",
        default=os.environ.get("PAPER_ALERT_WEBHOOK_URL"),
        help="可选：模拟盘终态 webhook；未配置则不发送（也可使用 PAPER_ALERT_WEBHOOK_URL）",
    )
    p.add_argument(
        "--alert-on",
        choices=["failure", "all", "none"],
        default=os.environ.get("PAPER_ALERT_ON", "failure"),
        help="failure=仅失败/接管等异常终态（默认）；all=成功也发送；none=关闭",
    )
    p.add_argument(
        "--notify-state-dir",
        default=os.environ.get("PAPER_NOTIFY_STATE_DIR"),
        help="可选：webhook 去重状态目录（默认业务库同级 notify/）",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("create", help="创建模拟盘任务")
    c.add_argument("--name", required=True)
    c.add_argument("--codes", required=True, help="逗号分隔股票池")
    c.add_argument("--cash", type=float, default=1_000_000)
    c.add_argument("--max-positions", type=int, default=20)
    c.add_argument("--target-weight", type=float, default=0.05)
    c.add_argument("--lot-size", type=int, default=100)
    c.add_argument("--start", default=None)
    c.add_argument("--end", default=None)
    c.add_argument("--strategy", default="strict-lab",
                   help="strict-lab/ema/macd/donchian/rsi/pullback；自定义名称需配合参数")
    c.add_argument("--strategy-params", default=None,
                   help="策略参数 JSON，例如 '{\"fast\":12,\"slow\":26}'")
    c.add_argument("--risk-params", default=None,
                   help="风险参数 JSON：stop_loss/take_profit/trailing_pct/max_hold_bars")
    c.add_argument("--description", default="")
    c.set_defaults(func=cmd_create)

    sub.add_parser("list", help="列出任务").set_defaults(func=cmd_list)

    g = sub.add_parser("show", help="任务详情（订单/成交/持仓/净值/运行）")
    g.add_argument("--job", required=True)
    g.set_defaults(func=cmd_show)

    r = sub.add_parser("run", help="运行/重跑窗口（默认合成数据；幂等去重）")
    r.add_argument("--job", required=True)
    r.add_argument("--start", default=None)
    r.add_argument("--end", default=None)
    r.add_argument("--days", type=int, default=120)
    r.add_argument("--codes", default=None, help="覆盖股票池（逗号分隔）")
    r.add_argument("--limit", type=int, default=0, help="真实行情最多读取行数（0=不限）")
    r.add_argument("--engine", choices=["strict", "daily"], default="daily",
                  help="daily=逐日状态机（T+1/冻结/挂单跨日/崩溃水位续跑，默认）；"
                       "strict=旧版批量窗口幂等重放，不恢复逐日挂单状态")
    r.add_argument("--real-sqlite", default=None,
                   help="可选：只读行情 SQLite（mode=ro）；提供后强制使用 daily 引擎")
    r.add_argument("--batch-days", type=int, default=20,
                   help="流式日行情每批读取的交易日数（默认 20）")
    r.add_argument("--no-stream-daily", dest="stream_daily", action="store_false",
                   help="使用旧的全量 DataFrame 加载路径（仅小样本/对比用）")
    r.set_defaults(stream_daily=True, func=cmd_run)

    for name, func, helptext in [
        ("pause", cmd_pause, "暂停任务"),
        ("stop", cmd_stop, "停止任务"),
        ("resume", cmd_resume, "续跑（daily 增量 checkpoint；strict 窗口幂等重算）"),
    ]:
        sp = sub.add_parser(name, help=helptext)
        sp.add_argument("--job", required=True)
        sp.add_argument("--days", type=int, default=120)
        sp.add_argument("--start", default=None)
        sp.add_argument("--end", default=None)
        sp.add_argument("--codes", default=None, help="覆盖股票池（逗号分隔）")
        sp.add_argument("--limit", type=int, default=0, help="真实行情最多读取行数")
        sp.add_argument("--engine", choices=["strict", "daily"], default="daily",
                        help="daily=逐日状态机（默认）；strict=旧版批量窗口重放")
        sp.add_argument("--real-sqlite", default=None,
                       help="可选：只读行情 SQLite；提供后强制使用 daily 引擎")
        sp.add_argument("--batch-days", type=int, default=20,
                       help="流式日行情每批读取的交易日数（默认 20）")
        sp.add_argument("--no-stream-daily", dest="stream_daily", action="store_false",
                       help="使用旧的全量 DataFrame 加载路径（仅小样本/对比用）")
        sp.set_defaults(stream_daily=True, func=func)

    reset = sub.add_parser("reset", help="归档并清空任务账本，允许全量重算")
    reset.add_argument("--job", required=True)
    reset.add_argument("--confirm", required=True,
                       help="必须精确等于任务名，或大写 RESET")
    reset.add_argument("--archive-dir", default=None,
                       help="归档 SQLite 备份目录（默认 reports/archives）")
    reset.set_defaults(func=cmd_reset)

    cp = sub.add_parser("cleanup-preview", help="清理预览（不执行删除）")
    cp.add_argument("--job", required=True)
    cp.set_defaults(func=cmd_cleanup_preview)

    cs = sub.add_parser("cleanup-soft", help="软删除（置 deleted_at，数据保留）")
    cs.add_argument("--job", required=True)
    cs.set_defaults(func=cmd_cleanup_soft)

    ch = sub.add_parser("cleanup-hard", help="物理删除（需 --confirm-delete 精确任务名）")
    ch.add_argument("--job", required=True)
    ch.add_argument("--confirm-delete", default=None,
                    help="必须精确等于任务名，或大写 DELETE")
    ch.set_defaults(func=cmd_cleanup_hard)

    rep = sub.add_parser("report", help="生成对比报表 CSV/MD/HTML")
    rep.add_argument("--job", action="append", default=None, help="可重复指定多个任务")
    rep.set_defaults(func=cmd_report)

    st = sub.add_parser("stream", help="流式批处理冒烟/离线运行")
    st.add_argument("--synthetic", action="store_true", help="使用合成行情（不连真实库）")
    st.add_argument("--sqlite", default=None, help="只读行情库路径（mode=ro）")
    st.add_argument("--period", default="10",
                    help="K线周期：10=日K（默认）；11/12=分钟（当前库为 0 行）")
    st.add_argument("--adjustment", default="0",
                    help="复权口径：0=Wind 前复权（默认），2=新浪不复权（amount 缺失走代理），空串=不过滤")
    st.add_argument("--limit-codes", type=int, default=60)
    st.add_argument("--start", default=None)
    st.add_argument("--end", default=None)
    st.add_argument("--days", type=int, default=120)
    st.add_argument("--workers", type=int, default=1)
    st.add_argument("--page-size", type=int, default=2000)
    st.add_argument("--out-dir", default=".runtime/streaming")
    st.add_argument("--job-id", default="stream-smoke")
    st.add_argument("--crash-after", type=int, default=None,
                    help="模拟崩溃：处理 N 个代码后落 checkpoint 退出")
    st.add_argument("--force", action="store_true", help="忽略 checkpoint/已有结果")
    st.set_defaults(func=cmd_stream)

    strategies = sub.add_parser("strategies", help="列出策略目录与最新不可变版本")
    strategies.add_argument("--include-disabled", action="store_true", default=True)
    strategies.set_defaults(func=cmd_strategies)

    fit = sub.add_parser("fit-score", help="离线计算个股-策略适配评分（不联网拉数）")
    fit.add_argument("--codes", default=None, help="逗号分隔代码；默认取行情库前 N 只")
    fit.add_argument("--date", default=None, help="评分快照日（默认最新可用日）")
    fit.add_argument("--limit-codes", type=int, default=100)
    fit.add_argument("--lookback", type=int, default=180)
    fit.add_argument("--strategy", default=None, help="只计算指定策略（ID 或 canonical 名）")
    fit.add_argument("--market-db", default=None, help="只读行情 SQLite 路径")
    fit.add_argument("--no-persist", action="store_true", help="只输出，不写业务库")
    fit.set_defaults(func=cmd_fit_score)

    export = sub.add_parser("export-db", help="导出业务库 CSV/JSONL/SQL dump")
    export.add_argument("--out-dir", default=None)
    export.add_argument("--formats", default="csv,jsonl,sql",
                        help="逗号分隔：csv,jsonl,sql")
    export.set_defaults(func=cmd_export_db)

    return p


def cmd_create(args):
    svc = _svc(args)
    try:
        strategy_params = json.loads(args.strategy_params) if args.strategy_params else None
        risk_params = json.loads(args.risk_params) if args.risk_params else None
        job = svc.create_job(
            args.name, universe=_split_codes(args.codes),
            description=args.description, initial_cash=args.cash,
            max_positions=args.max_positions, target_weight=args.target_weight,
            lot_size=args.lot_size, start_date=args.start, end_date=args.end,
            strategy_name=args.strategy, strategy_params=strategy_params,
            risk_config=risk_params)
        _print({"ok": True, "job": job})
    finally:
        svc.close()


def cmd_list(args):
    svc = _svc(args)
    try:
        _print(svc.list_jobs())
    finally:
        svc.close()


def cmd_show(args):
    svc = _svc(args)
    try:
        _print(svc.job_detail(args.job))
    finally:
        svc.close()


def _run_args(args, resume: bool):
    svc = _svc(args)
    try:
        df, events, market_info, stream_source = _load_run_data(args)
        engine_name = getattr(args, "engine", "daily")
        if market_info and engine_name == "strict":
            # 真实流式行情只支持逐日引擎；strict 批量路径不接受 stream_source。
            engine_name = "daily"
        kwargs = dict(
            df=df,
            events=events,
            start=args.start,
            end=args.end,
            engine_name=engine_name,
            market_meta=market_info,
            stream_source=stream_source,
        )
        if resume:
            result = svc.resume_job(args.job, **kwargs)
        else:
            result = svc.start_job(args.job, **kwargs)
        _print(result)
    finally:
        svc.close()


def cmd_run(args):
    return _run_args(args, resume=False)


def cmd_resume(args):
    return _run_args(args, resume=True)


def cmd_pause(args):
    svc = _svc(args)
    try:
        _print(svc.pause_job(args.job))
    finally:
        svc.close()


def cmd_stop(args):
    svc = _svc(args)
    try:
        _print(svc.stop_job(args.job))
    finally:
        svc.close()


def cmd_reset(args):
    svc = _svc(args)
    try:
        result = svc.reset_job_ledger(
            args.job, args.confirm, archive_dir=args.archive_dir)
        _print(result)
    finally:
        svc.close()


def cmd_cleanup_preview(args):
    svc = _svc(args)
    try:
        _print(svc.preview_cleanup(args.job))
    finally:
        svc.close()


def cmd_cleanup_soft(args):
    svc = _svc(args)
    try:
        _print(svc.soft_delete_job(args.job))
    finally:
        svc.close()


def cmd_cleanup_hard(args):
    if not args.confirm_delete:
        print("拒绝执行：物理删除必须提供 --confirm-delete（精确任务名或 DELETE）。",
              file=sys.stderr)
        return 2
    svc = _svc(args)
    try:
        _print(svc.hard_delete_job(args.job, args.confirm_delete))
    finally:
        svc.close()


def cmd_report(args):
    svc = _svc(args)
    try:
        _print(svc.build_report(args.job))
    finally:
        svc.close()


def cmd_stream(args):
    if not args.synthetic and not args.sqlite:
        print("必须指定 --synthetic 或 --sqlite（只读）。", file=sys.stderr)
        return 2
    if args.sqlite:
        if db_mod.is_market_archive_path(args.sqlite):
            print("提示：以只读 mode=ro 打开行情库，不会写入/删除。")
        adj = args.adjustment if args.adjustment != "" else None
        reader = SqliteKlineReader(args.sqlite, period=args.period,
                                   adjustment_type=adj)
    else:
        panel = generate_synthetic_panel(
            n_codes=max(args.limit_codes or 3, 3), n_days=args.days,
            start_date=args.start or "2024-01-02")
        reader = InMemoryReader(panel)
    cfg = StreamConfig(
        job_id=args.job_id, start=args.start, end=args.end,
        date_page_size=args.page_size, max_workers=args.workers,
        out_dir=args.out_dir, force=args.force)
    runner = StreamRunner(reader, cfg)
    try:
        stats = runner.run(limit_codes=args.limit_codes, crash_after=args.crash_after)
        _print(stats)
        return 0
    except SystemExit as e:
        print(str(e))
        _print(runner.stats)
        return 3
    finally:
        runner.close()


def cmd_strategies(args):
    svc = _svc(args)
    try:
        _print(svc.list_strategies(include_disabled=bool(args.include_disabled)))
    finally:
        svc.close()


def cmd_fit_score(args):
    svc = _svc(args)
    try:
        codes = _split_codes(args.codes) if args.codes else None
        result = svc.score_stock_fit(
            codes=codes,
            snapshot_date=args.date,
            limit_codes=args.limit_codes,
            lookback=args.lookback,
            market_db=args.market_db,
            persist=not args.no_persist,
            strategy_name=args.strategy,
        )
        # CLI 只打印 Top 推荐与汇总，避免全量 JSON 过大。
        _print({
            "snapshot_date": result["snapshot_date"],
            "codes": result["codes"],
            "rows": result["rows"],
            "recommendations": result["recommendations"][:20],
            "catalog": result["catalog"],
        })
    finally:
        svc.close()


def cmd_export_db(args):
    svc = _svc(args)
    try:
        formats = tuple(x.strip() for x in args.formats.split(",") if x.strip())
        manifest = svc.export_database(args.out_dir, formats=formats)
        _print(manifest)
    finally:
        svc.close()


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except (KeyError, ValueError, PermissionError, FileNotFoundError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
