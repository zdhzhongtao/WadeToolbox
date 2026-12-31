"""逐日流式均线信号生成器。

与 ``synthetic.ma_cross_events`` 使用相同的 5/10 日均线金叉/死叉口径，但不要求
一次性持有全历史面板；每个交易日收盘后更新各代码的滚动窗口并产出当日事件。
"""

from __future__ import annotations

from collections import deque
from typing import Optional

import numpy as np
import pandas as pd

from .synthetic import normalize_code


class IncrementalMaCrossSignals:
    """按日输入行情，输出与批量 rolling 计算一致的信号事件。"""

    def __init__(self, *, fast: int = 5, slow: int = 10):
        if fast <= 0 or slow <= 0 or fast >= slow:
            raise ValueError("要求 0 < fast < slow")
        self.fast = int(fast)
        self.slow = int(slow)
        self._closes: dict[str, deque[float]] = {}
        self._prev_diff: dict[str, float] = {}

    def update(self, day_df: pd.DataFrame, trade_date: str) -> pd.DataFrame:
        events: list[dict] = []
        if day_df is None or day_df.empty:
            return pd.DataFrame(columns=[
                "code", "date", "side", "strength", "reason", "signal_price"])

        for row in day_df.itertuples(index=False):
            code = normalize_code(str(row.wind_code))
            close = float(row.close)
            window = self._closes.setdefault(
                code, deque(maxlen=self.slow))
            window.append(close)
            if len(window) < self.slow:
                continue

            # 与批量 ma_cross_events 使用同一 NumPy 窗口均值；避免 pandas
            # 全历史 rolling 增量累加在临界零值上的 ULP 差异。
            values = np.asarray(window, dtype="float64")
            ma_fast = float(np.mean(values[-self.fast:]))
            ma_slow = float(np.mean(values))
            diff = ma_fast - ma_slow
            prev_diff = self._prev_diff.get(code)
            if prev_diff is not None:
                if prev_diff <= 0 < diff:
                    events.append({
                        "code": code,
                        "date": str(trade_date),
                        "side": "entry",
                        "strength": 0.8,
                        "reason": (
                            f"ma{self.fast}_cross_ma{self.slow}_golden"
                        ),
                        "signal_price": close,
                    })
                elif prev_diff >= 0 > diff:
                    events.append({
                        "code": code,
                        "date": str(trade_date),
                        "side": "exit",
                        "strength": 0.8,
                        "reason": (
                            f"ma{self.fast}_cross_ma{self.slow}_dead"
                        ),
                        "signal_price": close,
                    })
            self._prev_diff[code] = diff

        return pd.DataFrame(events, columns=[
            "code", "date", "side", "strength", "reason", "signal_price"])
