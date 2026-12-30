"""本地模拟盘回测引擎与绩效统计（离线记账，不产生真实委托）。"""

from __future__ import annotations

from chanlunascan.backtest.engine import BacktestResult, Broker, run_backtest, slice_records
from chanlunascan.backtest.stats import compute_stats

__all__ = [
    "BacktestResult",
    "Broker",
    "run_backtest",
    "slice_records",
    "compute_stats",
]
