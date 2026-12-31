"""生产模拟盘可用的策略目录、事件适配与滚动窗口信号器。

研究侧 ``strategy_lab.bt.strategies`` 的事件契约是单股票 DataFrame、
索引为交易日、列为 ``date/side/strength/reason/signal_price``；生产行情是
多股票长表且日期列为 ``trade_date``。本模块负责两者之间的适配。

注意：``RollingStrategySignals`` 是正确性优先的窗口重算实现，适合小样本、
API 合成任务和非全市场流式冒烟；全市场长期流式任务在策略增量状态机完成前，
仍应使用 ``strict-lab`` 的增量均线信号器。不能把窗口重算的耗时宣称为
全市场性能已验证。
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict, deque
from typing import Any, Optional

import pandas as pd

from ..strategy_lab.bt.strategies import REGISTRY, run_strategy
from .synthetic import ma_cross_events

STRATEGY_CATALOG: dict[str, dict[str, Any]] = {
    "strict-lab": {
        "canonical_id": "strict_lab",
        "title": "缠论/均线研究近似（默认）",
        "description": "当前生产逐日引擎的默认收盘均线交叉近似；缠论结构确认仍以研究侧为准。",
        "strategy_type": "chanlun_ma_approx",
        "params_schema": {
            "type": "object",
            "properties": {
                "fast": {"type": "integer", "minimum": 2, "maximum": 120, "default": 5},
                "slow": {"type": "integer", "minimum": 3, "maximum": 250, "default": 10},
            },
            "required": ["fast", "slow"],
        },
        "default_params": {"fast": 5, "slow": 10},
        "risk_config": {
            "stop_loss": None,
            "take_profit": None,
            "trailing_pct": None,
            "max_hold_bars": None,
        },
        "lookback_days": 120,
        "streaming": "incremental_ma",
    },
    "ema": {
        "canonical_id": "ema",
        "title": REGISTRY["ema"]["title"],
        "description": REGISTRY["ema"]["description"],
        "strategy_type": "trend_ma",
        "params_schema": {
            "type": "object",
            "properties": {
                "fast": {"type": "integer", "minimum": 2, "maximum": 120, "default": 12},
                "slow": {"type": "integer", "minimum": 3, "maximum": 250, "default": 26},
                "use_sma": {"type": "boolean", "default": False},
            },
            "required": ["fast", "slow"],
        },
        "default_params": {"fast": 12, "slow": 26, "use_sma": False},
        "risk_config": REGISTRY["ema"]["risk"],
        "lookback_days": 160,
        "streaming": "rolling_window",
    },
    "macd": {
        "canonical_id": "macd",
        "title": REGISTRY["macd"]["title"],
        "description": REGISTRY["macd"]["description"],
        "strategy_type": "momentum",
        "params_schema": {
            "type": "object",
            "properties": {
                "fast": {"type": "integer", "minimum": 2, "maximum": 120, "default": 12},
                "slow": {"type": "integer", "minimum": 3, "maximum": 250, "default": 26},
                "signal": {"type": "integer", "minimum": 2, "maximum": 60, "default": 9},
            },
            "required": ["fast", "slow", "signal"],
        },
        "default_params": {"fast": 12, "slow": 26, "signal": 9},
        "risk_config": REGISTRY["macd"]["risk"],
        "lookback_days": 180,
        "streaming": "rolling_window",
    },
    "donchian": {
        "canonical_id": "donchian",
        "title": REGISTRY["donchian"]["title"],
        "description": REGISTRY["donchian"]["description"],
        "strategy_type": "breakout",
        "params_schema": {
            "type": "object",
            "properties": {
                "entry_window": {"type": "integer", "minimum": 5, "maximum": 120, "default": 20},
                "exit_window": {"type": "integer", "minimum": 2, "maximum": 120, "default": 10},
            },
            "required": ["entry_window", "exit_window"],
        },
        "default_params": {"entry_window": 20, "exit_window": 10},
        "risk_config": REGISTRY["donchian"]["risk"],
        "lookback_days": 160,
        "streaming": "rolling_window",
    },
    "rsi": {
        "canonical_id": "rsi",
        "title": REGISTRY["rsi"]["title"],
        "description": REGISTRY["rsi"]["description"],
        "strategy_type": "mean_reversion",
        "params_schema": {
            "type": "object",
            "properties": {
                "period": {"type": "integer", "minimum": 2, "maximum": 120, "default": 14},
                "oversold": {"type": "number", "minimum": 1, "maximum": 50, "default": 30},
                "recover": {"type": "number", "minimum": 1, "maximum": 80, "default": 30},
                "exit_rsi": {"type": "number", "minimum": 20, "maximum": 100, "default": 50},
            },
            "required": ["period", "oversold", "recover", "exit_rsi"],
        },
        "default_params": {"period": 14, "oversold": 30, "recover": 30, "exit_rsi": 50},
        "risk_config": REGISTRY["rsi"]["risk"],
        "lookback_days": 120,
        "streaming": "rolling_window",
    },
    "pullback": {
        "canonical_id": "pullback",
        "title": REGISTRY["pullback"]["title"],
        "description": REGISTRY["pullback"]["description"],
        "strategy_type": "trend_pullback",
        "params_schema": {
            "type": "object",
            "properties": {
                "ma_period": {"type": "integer", "minimum": 10, "maximum": 250, "default": 60},
                "pull_ma": {"type": "integer", "minimum": 5, "maximum": 120, "default": 20},
                "vol_window": {"type": "integer", "minimum": 5, "maximum": 120, "default": 20},
                "vol_ratio": {"type": "number", "minimum": 0.1, "maximum": 2.0, "default": 0.7},
                "touch_band": {"type": "number", "minimum": 0.001, "maximum": 0.1, "default": 0.02},
                "slope_window": {"type": "integer", "minimum": 2, "maximum": 60, "default": 5},
            },
            "required": ["ma_period", "pull_ma", "vol_window", "vol_ratio",
                         "touch_band", "slope_window"],
        },
        "default_params": {
            "ma_period": 60, "pull_ma": 20, "vol_window": 20, "vol_ratio": 0.7,
            "touch_band": 0.02, "slope_window": 5,
        },
        "risk_config": REGISTRY["pullback"]["risk"],
        "lookback_days": 260,
        "streaming": "rolling_window",
    },
}

# 兼容旧 API/CLI 名称。
ALIASES = {
    "ma_cross": "strict-lab",
    "ma-cross": "strict-lab",
    "strict": "strict-lab",
    "chanlun": "strict-lab",
    "ema_cross": "ema",
    "ema-cross": "ema",
    "sma": "ema",
}


def canonical_strategy_name(name: Optional[str]) -> str:
    """把用户传入的策略名归一到目录 key；未知值保留为自定义策略。"""
    raw = str(name or "strict-lab").strip()
    if raw.startswith("strat_"):
        raw = raw[len("strat_"):]
    key = raw.lower().replace("_", "-")
    key = ALIASES.get(key, key)
    return key


def catalog_entry(name: Optional[str]) -> dict[str, Any]:
    key = canonical_strategy_name(name)
    if key in STRATEGY_CATALOG:
        return STRATEGY_CATALOG[key]
    # 自定义策略：参数由调用方提供；未提供 schema 时返回空表单。
    return {
        "canonical_id": key.replace("-", "_"),
        "title": raw_title(name),
        "description": "用户自定义策略；仅在研究注册表/适配器支持时可生成信号。",
        "strategy_type": "custom",
        "params_schema": {"type": "object", "properties": {}, "additionalProperties": True},
        "default_params": {},
        "risk_config": {
            "stop_loss": None, "take_profit": None,
            "trailing_pct": None, "max_hold_bars": None,
        },
        "lookback_days": 120,
        "streaming": "unknown",
    }


def raw_title(name: Optional[str]) -> str:
    return str(name or "自定义策略")


def normalize_params(name: Optional[str], params: Optional[dict[str, Any]]) -> dict[str, Any]:
    """合并默认参数与用户参数；只接受 JSON 可序列化的基础类型。"""
    entry = catalog_entry(name)
    out = dict(entry.get("default_params") or {})
    if params:
        if not isinstance(params, dict):
            raise ValueError("strategy_params 必须是 JSON 对象")
        for key, value in params.items():
            if value is None:
                continue
            out[str(key)] = value
    return out


def params_fingerprint(params: dict[str, Any]) -> str:
    payload = json.dumps(params or {}, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def strategy_version_id(strategy_id: str, version: int) -> str:
    return f"ver_{strategy_id}:v{int(version)}"


def _event_frame(events: pd.DataFrame, code: str) -> pd.DataFrame:
    cols = ["code", "date", "side", "strength", "reason", "signal_price"]
    if events is None or events.empty:
        return pd.DataFrame(columns=cols)
    out = events.copy()
    if "date" not in out.columns and out.index.name in ("date", "trade_date"):
        out = out.reset_index()
    if "date" not in out.columns:
        raise ValueError("策略事件缺少 date 列")
    out["date"] = out["date"].astype(str)
    if "code" not in out.columns or out["code"].isna().all():
        out["code"] = code
    else:
        out["code"] = out["code"].astype(str)
    if "signal_price" not in out.columns:
        out["signal_price"] = None
    if "strength" not in out.columns:
        out["strength"] = 0.7
    if "reason" not in out.columns:
        out["reason"] = ""
    out["side"] = out["side"].astype(str).str.lower()
    return out[cols]


def generate_strategy_events(
    df: pd.DataFrame,
    strategy_name: str,
    params: Optional[dict[str, Any]] = None,
) -> pd.DataFrame:
    """从多股票日 K 长表一次性生成全部信号（研究侧策略适配）。

    ``strict-lab`` 保留生产均线近似；其余策略按股票分组调用研究注册表。
    输入需包含 ``wind_code/trade_date/open/high/low/close/volume``。
    """
    key = canonical_strategy_name(strategy_name)
    params = normalize_params(key, params)
    if df is None or df.empty:
        return pd.DataFrame(columns=[
            "code", "date", "side", "strength", "reason", "signal_price"])

    if key == "strict-lab":
        events = ma_cross_events(
            df, fast=int(params.get("fast", 5)), slow=int(params.get("slow", 10)))
        events = events.rename(columns={"wind_code": "code"})
        return _event_frame(events, "") if events is not None and not events.empty \
            else pd.DataFrame(columns=["code", "date", "side", "strength", "reason",
                                      "signal_price"])

    if key not in REGISTRY:
        raise ValueError(f"未接入生产信号的策略：{key}；可用：{sorted(REGISTRY)}")

    frames: list[pd.DataFrame] = []
    for code, group in df.groupby("wind_code", sort=True):
        g = group.sort_values("trade_date").copy()
        g["date"] = g["trade_date"].astype(str)
        g = g.set_index("date")
        events, _risk = run_strategy(key, g, params)
        frames.append(_event_frame(events, str(code)))
    if not frames:
        return pd.DataFrame(columns=[
            "code", "date", "side", "strength", "reason", "signal_price"])
    return pd.concat(frames, ignore_index=True)


class RollingStrategySignals:
    """按日流式输入的滚动窗口信号器。

    每个代码保留最近 ``lookback_days`` 个交易日，在当日收盘后对窗口重算策略，
    只返回日期等于当前交易日的事件。窗口不足时不产生信号，也不补造历史。
    """

    def __init__(self, strategy_name: str, params: Optional[dict[str, Any]] = None,
                 lookback_days: Optional[int] = None):
        self.strategy_name = canonical_strategy_name(strategy_name)
        self.params = normalize_params(self.strategy_name, params)
        entry = catalog_entry(self.strategy_name)
        self.lookback_days = int(
            lookback_days or entry.get("lookback_days") or 120)
        self._windows: dict[str, deque[dict[str, Any]]] = defaultdict(
            lambda: deque(maxlen=self.lookback_days))

    @property
    def slow(self) -> int:
        """兼容服务层 resume warmup 接口（语义为所需最大窗口）。"""
        return self.lookback_days

    def update(self, day_df: pd.DataFrame, date: str) -> pd.DataFrame:
        if day_df is None or day_df.empty:
            return pd.DataFrame(columns=[
                "code", "date", "side", "strength", "reason", "signal_price"])
        current_date = str(date)
        rows: list[pd.DataFrame] = []
        for row in day_df.itertuples(index=False):
            code = str(row.wind_code)
            self._windows[code].append({
                "trade_date": str(getattr(row, "trade_date", current_date)),
                "open": float(getattr(row, "open", 0.0) or 0.0),
                "high": float(getattr(row, "high", 0.0) or 0.0),
                "low": float(getattr(row, "low", 0.0) or 0.0),
                "close": float(getattr(row, "close", 0.0) or 0.0),
                "volume": float(getattr(row, "volume", 0.0) or 0.0),
                "amount": float(getattr(row, "amount", 0.0) or 0.0),
            })
        for code, window in self._windows.items():
            if len(window) < max(20, self.lookback_days // 3):
                continue
            panel = pd.DataFrame(list(window))
            panel["trade_date"] = panel["trade_date"].astype(str)
            panel = panel.sort_values("trade_date")
            if self.strategy_name == "strict-lab":
                events = ma_cross_events(
                    panel, fast=int(self.params.get("fast", 5)),
                    slow=int(self.params.get("slow", 10)))
                events = events.rename(columns={"wind_code": "code"})
            else:
                if self.strategy_name not in REGISTRY:
                    continue
                indexed = panel.set_index("trade_date")
                events, _risk = run_strategy(
                    self.strategy_name, indexed, self.params)
                events = _event_frame(events, code)
            if events is None or events.empty:
                continue
            today = events[events["date"] == current_date]
            if not today.empty:
                rows.append(today)
        if not rows:
            return pd.DataFrame(columns=[
                "code", "date", "side", "strength", "reason", "signal_price"])
        return pd.concat(rows, ignore_index=True)
