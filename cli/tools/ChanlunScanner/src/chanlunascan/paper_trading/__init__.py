"""本地历史/仿真模拟盘最小闭环（研究用途，不自动下单、不承诺收益）。

模块：

* ``db``        运行时 SQLite 路径解析、幂等迁移、行情库保护；
* ``service``   任务生命周期、幂等成交/记账、窗口 checkpoint、清理审计；
* ``reports``   多任务 CSV/Markdown/HTML 对比报表；
* ``synthetic`` 不依赖 2.33GB 行情库的合成数据与均线事件；
* ``streaming`` 只读流式读取、分页、checkpoint、失败隔离与幂等批量结果；
* ``cli``       命令行入口（``python -m chanlunascan.paper_trading``）。

已知缺口（详见 docs/strategy-backtest/PAPER_TRADING.md）：

* 真正的逐日状态机/挂单恢复尚未从严格引擎抽取，续跑为窗口级幂等重算；
* ``positions.available_shares`` 保守为 0（T+1 可卖数量未逐日跟踪）；
* 流式批次计算为轻量统计，完整缠论信号的流式化与全量性能证据待补。
"""

from .db import connect, default_db_path, resolve_db_path
from .service import PaperService
from .reports import build_reports, job_metrics

__all__ = [
    "PaperService", "connect", "default_db_path", "resolve_db_path",
    "build_reports", "job_metrics",
]
