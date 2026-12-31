"""策略实验场（strategy lab）：严格事件驱动回测引擎与复用适配层。

模块组成
--------
* ``bt/``：从独立工程 ``work/backtest`` 迁入的严格回测内核
  （T+1 开盘成交、佣金/印花税/滑点、涨跌停拒单、流动性/换手过滤、
  整数手、现金与持仓账本），保留原始口径与注释。
* ``adapter.py``：面向统一回测/模拟盘复用的薄适配层
  （:class:`BacktestRequest` / :class:`BacktestResult` / :func:`run_backtest`
  以及订单/成交/持仓/权益持久化记录映射与 checkpoint DTO）。
* ``scripts/``、``quality/``：入库的驱动脚本与数据质检脚本（源码导入，
  运行期产物不入库）。
* ``tests/``：随源码导入的原始测试（数据依赖型用例默认不被主测试命令收集）。

边界声明
--------
本包仅用于历史/仿真研究，不自动下单、不构成投资建议；不实现完整模拟盘
服务、流式逐日撮合或真实行情推送。已知缺口见 ``adapter.py`` 模块文档与
``docs/strategy-backtest/IMPORT_MANIFEST.md``。
"""

from __future__ import annotations

from .adapter import (
    BacktestRequest,
    BacktestResult,
    Checkpoint,
    DailyEngine,
    PaperRecordBundle,
    PortfolioStepper,
    run_backtest,
)

__all__ = [
    "BacktestRequest",
    "BacktestResult",
    "Checkpoint",
    "DailyEngine",
    "PaperRecordBundle",
    "PortfolioStepper",
    "run_backtest",
]

__version__ = "0.1.0"
