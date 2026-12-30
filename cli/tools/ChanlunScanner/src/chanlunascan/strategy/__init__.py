"""策略抽象层：候选筛选与排序的可替换接口与注册表。"""

from __future__ import annotations

from chanlunascan.strategy.base import Strategy
from chanlunascan.strategy.default import REGISTRY, get_strategy

__all__ = ["Strategy", "REGISTRY", "get_strategy"]
