"""命令行入口：离线参数网格搜索。

示例：

```bash
PYTHONPATH=src python3 -m chanlunascan.strategy_lab \
  --market-db /path/to/market_archive.sqlite \
  --codes 600519.SH,000858.SZ \
  --strategy ema \
  --train-end 2026-08-31 \
  --oos-start 2026-09-01 \
  --grid '{"fast":[5,10],"slow":[20,40]}' \
  --out-dir .scratch/optimization/ema
```

该命令只读本地行情库，不联网、不写行情库、不产生委托。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional

import pandas as pd

from ..paper_trading.market import load_daily_panel
from .optimization import (
    DEFAULT_MIN_TRAIN_DAYS,
    DEFAULT_MIN_TRAIN_TRADES,
    DEFAULT_OBJECTIVE,
    run_parameter_search,
    run_walk_forward_search,
)

DEFAULT_GRIDS = {
    "ema": {"fast": [5, 10, 20], "slow": [20, 40, 60]},
    "macd": {"fast": [8, 12], "slow": [21, 26], "signal": [5, 9]},
    "donchian": {"entry_window": [10, 20, 40], "exit_window": [5, 10, 20]},
    "rsi": {"period": [6, 14, 21], "oversold": [20, 30, 35], "exit_rsi": [45, 50, 55]},
}


def _derive_split(
    dates: list[str], train_end: Optional[str], oos_start: Optional[str]
) -> tuple[str, str]:
    if not dates:
        raise ValueError("行情面板没有可用交易日")
    if train_end:
        before = [d for d in dates if d <= str(train_end)]
        if not before:
            raise ValueError(f"训练结束日 {train_end} 之前没有行情")
        resolved_train_end = before[-1]
    else:
        resolved_train_end = dates[max(0, int(len(dates) * 0.7) - 1)]

    if oos_start:
        after = [d for d in dates if d > resolved_train_end and d >= str(oos_start)]
        if not after:
            raise ValueError("样本外开始日之后没有行情")
        resolved_oos_start = after[0]
    else:
        after = [d for d in dates if d > resolved_train_end]
        if not after:
            raise ValueError("训练段后没有样本外数据，请显式指定 --oos-start")
        resolved_oos_start = after[0]
    return resolved_train_end, resolved_oos_start


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="离线策略参数网格搜索与样本外评估")
    parser.add_argument("--market-db", default=None, help="只读行情 SQLite 路径")
    parser.add_argument("--codes", default=None, help="逗号分隔代码；建议显式指定")
    parser.add_argument("--limit-codes", type=int, default=None, help="只取前 N 只代码")
    parser.add_argument("--allow-full-market", action="store_true",
                        help="允许未指定 codes/limit-codes 时扫描全市场（可能很慢）")
    parser.add_argument("--strategy", required=True,
                        help="已注册策略名；ema/macd/donchian/rsi 有默认网格")
    parser.add_argument("--grid", default=None,
                        help="JSON 网格，如 '{\"fast\":[5,10],\"slow\":[20,40]}'")
    parser.add_argument("--train-start", default=None)
    parser.add_argument("--train-end", default=None)
    parser.add_argument("--oos-start", default=None)
    parser.add_argument("--oos-end", default=None)
    parser.add_argument("--min-train-days", type=int, default=DEFAULT_MIN_TRAIN_DAYS)
    parser.add_argument("--min-train-trades", type=int, default=DEFAULT_MIN_TRAIN_TRADES)
    parser.add_argument("--objective", default=DEFAULT_OBJECTIVE,
                        choices=["sharpe", "total_return"])
    parser.add_argument("--walk-forward", action="store_true",
                        help="使用滚动训练/样本外窗口，而不是单一固定切分")
    parser.add_argument("--train-window-days", type=int, default=252,
                        help="Walk-forward 每折训练窗口交易日数")
    parser.add_argument("--oos-window-days", type=int, default=63,
                        help="Walk-forward 每折样本外窗口交易日数")
    parser.add_argument("--step-days", type=int, default=None,
                        help="滚动步长；默认等于样本外窗口，样本外区间不重叠")
    parser.add_argument("--stability-min-folds", type=int, default=6,
                        help="稳健性门槛要求的最少可评估 OOS 折数")
    parser.add_argument("--stability-min-positive-ratio", type=float, default=0.5,
                        help="稳健性门槛要求的最低正收益折占比")
    parser.add_argument("--stability-max-param-change-rate", type=float, default=0.75,
                        help="相邻折参数切换率超过该值时给出参数漂移警告")
    parser.add_argument("--stability-decay-window-folds", type=int, default=3,
                        help="近端/早期收益衰减比较窗口")
    parser.add_argument("--stability-return-decay-ratio", type=float, default=0.5,
                        help="近端平均收益相对早期低于该比例时标记衰减")
    parser.add_argument("--continuous-portfolio", action=argparse.BooleanOptionalAction,
                        default=True,
                        help="滚动 Walk-forward 跨折结转现金、持仓、挂单和净值；"
                             "加 --no-continuous-portfolio 恢复分折独立资金近似")
    parser.add_argument("--initial-equity", type=float, default=None,
                        help="连续组合初始权益；默认使用回测引擎初始资金")
    parser.add_argument("--out-dir", required=True, help="CSV/JSON 输出目录")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    if not args.codes and not args.limit_codes and not args.allow_full_market:
        raise SystemExit("为避免误扫全市场，请指定 --codes 或 --limit-codes；确需全市场请加 --allow-full-market")

    grid = json.loads(args.grid) if args.grid else DEFAULT_GRIDS.get(args.strategy)
    if not grid:
        raise SystemExit(f"策略 {args.strategy} 没有默认网格，请用 --grid 指定")

    codes = [x.strip() for x in args.codes.split(",") if x.strip()] if args.codes else None
    df = load_daily_panel(
        args.market_db,
        codes=codes,
        start=None,
        end=args.oos_end,
        limit_codes=args.limit_codes,
    )
    if df.empty:
        raise SystemExit("未读取到日 K 数据")

    if args.walk_forward:
        if args.train_end or args.oos_start:
            raise SystemExit(
                "--walk-forward 使用滚动窗口，不能同时指定固定的 --train-end/--oos-start"
            )
        result = run_walk_forward_search(
            df,
            strategy=args.strategy,
            grid=grid,
            train_window_days=args.train_window_days,
            oos_window_days=args.oos_window_days,
            step_days=args.step_days,
            train_start=args.train_start,
            oos_end=args.oos_end,
            min_train_days=args.min_train_days,
            min_train_trades=args.min_train_trades,
            objective=args.objective,
            continuous_portfolio=args.continuous_portfolio,
            initial_equity=args.initial_equity,
            stability_min_folds=args.stability_min_folds,
            stability_min_positive_ratio=args.stability_min_positive_ratio,
            stability_max_param_change_rate=args.stability_max_param_change_rate,
            stability_decay_window_folds=args.stability_decay_window_folds,
            stability_return_decay_ratio=args.stability_return_decay_ratio,
        )
    else:
        dates = sorted(df["trade_date"].astype(str).unique().tolist())
        train_end, oos_start = _derive_split(dates, args.train_end, args.oos_start)
        result = run_parameter_search(
            df,
            strategy=args.strategy,
            grid=grid,
            train_start=args.train_start,
            train_end=train_end,
            oos_start=oos_start,
            oos_end=args.oos_end,
            min_train_days=args.min_train_days,
            min_train_trades=args.min_train_trades,
            objective=args.objective,
        )
    paths = result.save(args.out_dir)
    print(json.dumps({
        "summary": result.summary,
        "paths": paths,
    }, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:  # noqa: BLE001 - CLI 顶层错误可读化
        print(f"parameter search failed: {exc}", file=sys.stderr)
        raise
