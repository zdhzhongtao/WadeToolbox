"""配置加载、校验与路径占位符解析。

配置使用 JSON（标准库 ``json``），不引入 yaml。内置默认配置见 :data:`DEFAULT_CONFIG`；
用户配置通过 :func:`load_config` 深合并覆盖。路径占位符：

- ``%LOCALAPPDATA%``：Windows 映射到环境变量 ``LOCALAPPDATA``；非 Windows 映射到
  ``~/.local/share/ChanlunScanner``。
- ``%APPDATA%``：Windows 映射到环境变量 ``APPDATA``；非 Windows 映射到
  ``~/.config/ChanlunScanner``。
"""

from __future__ import annotations

import copy
import json
import os
import re
from pathlib import Path
from typing import Any

_HHMM_RE = re.compile(r"^\d{2}:\d{2}$")

DEFAULT_CONFIG: dict[str, Any] = {
    "pool": {
        "codes": [
            "000001.SZ", "000063.SZ", "000333.SZ", "000338.SZ", "000425.SZ",
            "000538.SZ", "000568.SZ", "000651.SZ", "000725.SZ", "000776.SZ",
            "000792.SZ", "000858.SZ", "000977.SZ", "000988.SZ", "002001.SZ",
            "002008.SZ", "000100.SZ", "000157.SZ", "000408.SZ", "000630.SZ",
            "000657.SZ", "000807.SZ", "000893.SZ", "000933.SZ", "000938.SZ",
            "000975.SZ", "000559.SZ", "000525.SZ", "000831.SZ", "000999.SZ",
            "600036.SH", "600519.SH", "600030.SH", "600031.SH", "600276.SH",
            "600309.SH", "600150.SH", "600406.SH", "600487.SH", "600584.SH",
            "600183.SH", "600111.SH", "600028.SH", "600690.SH", "600660.SH",
            "600019.SH", "600188.SH", "600438.SH", "600547.SH", "600460.SH",
        ],
        "external_list_file": None,
    },
    "period": "10",
    "history_days": 320,
    "engine": {
        "stroke_min_merged_bars": 4,
        "pivot_min_strokes": 3,
        "divergence_lookback": 2,
        "segment_enabled": True,
    },
    "screening": {
        "min_strength": 0.35,
        "max_results": 20,
        "enable_buy1": True,
        "enable_buy2": True,
        "enable_sell1": True,
        "enable_sell2": True,
        "weights": {"buy1": 1.0, "sell1": 1.0, "buy2": 0.8, "sell2": 0.8},
        "recent_signal_trading_days": 3,
        "multitimeframe_enabled": False,
        "higher_period": "11",
    },
    "report": {"out_dir": "%LOCALAPPDATA%/ChanlunScanner/reports", "include_html": True},
    "notify": {"mode": "file", "webhook_url": None},
    "data": {"cache_dir": "%LOCALAPPDATA%/ChanlunScanner/cache", "provider": "wind_export"},
    "tracking": {"enabled": True, "ledger_file": "%LOCALAPPDATA%/ChanlunScanner/ledger/signals.json"},
    "strategy": {
        "name": "default",
        "active": "default",
        "profiles": [
            {
                "id": "conservative",
                "name": "稳健型",
                "description": "筛选门槛偏高、只做买点、低仓位少持仓",
                "screening": {
                    "min_strength": 0.50,
                    "enable_buy1": True,
                    "enable_buy2": True,
                    "enable_sell1": False,
                    "enable_sell2": False,
                    "weights": {"buy1": 1.2, "buy2": 1.0, "sell1": 0.6, "sell2": 0.5},
                    "max_results": 15,
                },
                "engine": {},
                "backtest": {"max_position_per_stock": 0.15, "max_holdings": 6},
            },
            {
                "id": "balanced",
                "name": "均衡型",
                "description": "四类信号全开、基线权重、标准仓位（与基线对照的均衡档）",
                "screening": {"min_strength": 0.40, "max_results": 20},
                "engine": {},
                "backtest": {"max_position_per_stock": 0.20, "max_holdings": 10},
            },
            {
                "id": "aggressive",
                "name": "进取型",
                "description": "低门槛、宽持仓、高仓位上限",
                "screening": {
                    "min_strength": 0.25,
                    "max_results": 30,
                    "weights": {"buy1": 1.0, "sell1": 0.8, "buy2": 1.0, "sell2": 0.8},
                },
                "engine": {},
                "backtest": {"max_position_per_stock": 0.25, "max_holdings": 15},
            },
            {
                "id": "buy_focus",
                "name": "买点优先",
                "description": "买点权重高、卖点权重低",
                "screening": {
                    "min_strength": 0.35,
                    "weights": {"buy1": 1.3, "buy2": 1.1, "sell1": 0.6, "sell2": 0.5},
                    "max_results": 20,
                },
                "engine": {},
                "backtest": {"max_position_per_stock": 0.20, "max_holdings": 10},
            },
            {
                "id": "low_drawdown",
                "name": "低回撤",
                "description": "高门槛、只买点、最小仓位与最少持仓",
                "screening": {
                    "min_strength": 0.45,
                    "enable_buy1": True,
                    "enable_buy2": True,
                    "enable_sell1": False,
                    "enable_sell2": False,
                    "max_results": 12,
                },
                "engine": {},
                "backtest": {"max_position_per_stock": 0.12, "max_holdings": 5},
            },
        ],
    },
    "portfolio": {
        "file": "%APPDATA%/ChanlunScanner/portfolio/portfolio.json",
        "holding_codes": [],
        "include_closed": False,
    },
    "backtest": {
        "begin_date": "2025-01-06",
        "end_date": "2025-12-31",
        "initial_cash": 1_000_000.0,
        "commission_rate": 0.0003,
        "stamp_tax_rate": 0.0005,
        "slippage_rate": 0.001,
        "max_position_per_stock": 0.2,
        "max_holdings": 10,
        "fill_rule": "next_open",
        "benchmark_code": "000300.SH",
        "starting_holding": [],
    },
    "holidays": {
        "enabled": True,
        "dates": [],
        "workdays": [],
        # 可选离线交易所日历缓存（JSON/CSV）；相对路径按本配置文件目录解析。
        "calendar_file": None,
        # fail_closed：日历文件/日期配置无法解析时，定时任务跳过并记录原因；
        # warn_run：仅记录警告并回退到周末规则与已解析的内联日期，继续执行。
        "on_error": "fail_closed",
        "weekend_closed": True,
    },
    "news": {
        "enabled": False,
        "weight": 0.0,
        "cache_dir": "%LOCALAPPDATA%/ChanlunScanner/news",
        "provider": "wind_export",
    },
    "schedule": {
        "enabled": False,
        "trade_days": "mon-fri",
        "market_close_time": "15:00",
        "data_ready_time": "15:30",
        "report_time": "16:00",
        "note": "进程内后台线程按交易日与 report_time 触发本地扫描落盘；不注册系统 cron / 计划任务，"
        "不自动推送，不接入下单通道。",
    },
    # 每晚定时任务（由外部 cron / 调度器调用 `chanlunascan nightly`）。
    # 只做本地数据计算、台账与通知；不自动交易。
    "nightly": {
        "enabled": True,
        "run_time": "17:30",
        # 非交易日（周末、配置节假日/交易所日历休市）不跑扫描、不生成日报。
        # 手动补跑可传 --force / --ignore-trading-calendar 显式绕过。
        "skip_non_trading_days": True,
        "levels": ["60m", "30m", "15m", "5m"],
        "minute_history_days": 15,
        "max_minute_codes": 0,
        "out_subdir": "nightly",
        "run_state_file": "%LOCALAPPDATA%/ChanlunScanner/nightly/run_state.json",
        "minute_db": "%LOCALAPPDATA%/ChanlunScanner/db/market_archive.sqlite",
        "minute_writable": False,
        "fetch_command": "",
        "fetch_timeout_seconds": 3600,
        "webhook_new_only": True,
        "webhook_max_attempts": 3,
        "webhook_backoff": [0.5, 1.0, 2.0],
        "stale_run_seconds": 7200,
        # Wind 抓取状态 JSON（含额度/失败/待处理计数）；缺省由质量报告按
        # 行情库上级 logs/ 目录自动发现，找不到时标记 wind_state_unknown。
        "wind_fetch_state": None,
        "note": "5m 原始数据需由 Wind 导出/导入后落库；配额不足或无分钟数据时"
        "分钟级别自动降级为“数据不可用”，日 K 扫描与日报照常。",
    },
    # Web 管理后台为可选配置块；不进入 REQUIRED_KEYS 强制校验。
    "web": {
        "host": "127.0.0.1",
        "port": 8765,
        "admin_user": "admin",
        "auth": None,
    },
}

REQUIRED_KEYS = (
    "pool",
    "period",
    "history_days",
    "engine",
    "screening",
    "report",
    "notify",
    "tracking",
    "news",
)

_SCREENING_REQUIRED = (
    "min_strength",
    "max_results",
    "enable_buy1",
    "enable_buy2",
    "enable_sell1",
    "enable_sell2",
)


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """递归合并：字典按键合并，其余（含列表）整体覆盖。"""
    out = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def _placeholder_dirs() -> tuple[str, str]:
    if os.name == "nt":
        local_appdata = os.environ.get("LOCALAPPDATA", "")
        appdata = os.environ.get("APPDATA", "")
    else:
        local_appdata = str(Path.home() / ".local" / "share" / "ChanlunScanner")
        appdata = str(Path.home() / ".config" / "ChanlunScanner")
    return local_appdata, appdata


def resolve_path(value: str) -> str:
    """解析单个字符串中的路径占位符。"""
    local_appdata, appdata = _placeholder_dirs()
    value = value.replace("%LOCALAPPDATA%", local_appdata)
    value = value.replace("%APPDATA%", appdata)
    return value


def resolve_paths(obj: Any) -> Any:
    """递归解析配置中的所有字符串路径占位符。"""
    if isinstance(obj, dict):
        return {key: resolve_paths(item) for key, item in obj.items()}
    if isinstance(obj, list):
        return [resolve_paths(item) for item in obj]
    if isinstance(obj, str):
        return resolve_path(obj)
    return obj


_CONFIG_RELATIVE_KEYS = (
    ("pool", "external_list_file"),
    ("data", "cache_dir"),
    ("data", "sqlite_path"),
    ("holidays", "calendar_file"),
    ("report", "out_dir"),
    ("tracking", "ledger_file"),
    ("portfolio", "state_file"),
    ("news", "cache_dir"),
    ("nightly", "run_state_file"),
    ("nightly", "minute_db"),
    ("nightly", "wind_fetch_state"),
)


def resolve_config_relative_paths(cfg: dict[str, Any], base_dir: Path) -> dict[str, Any]:
    """用户配置中的相对路径按配置文件所在目录解析，避免受 CLI 启动目录影响。"""
    for section, key in _CONFIG_RELATIVE_KEYS:
        block = cfg.get(section)
        if not isinstance(block, dict):
            continue
        value = block.get(key)
        if isinstance(value, str) and value and not Path(value).is_absolute():
            block[key] = str((base_dir / value).resolve())
    return cfg


def validate_config(cfg: dict[str, Any]) -> None:
    """校验必需键；缺失时抛出 :class:`ValueError`。"""
    missing = [key for key in REQUIRED_KEYS if key not in cfg]
    if missing:
        raise ValueError(f"配置缺少必需键: {', '.join(missing)}")

    if not isinstance(cfg["pool"], dict) or "codes" not in cfg["pool"]:
        raise ValueError("配置缺少必需键: pool.codes")

    screening = cfg["screening"]
    if not isinstance(screening, dict):
        raise ValueError("screening 必须为对象")
    missing_screen = [key for key in _SCREENING_REQUIRED if key not in screening]
    if missing_screen:
        raise ValueError(f"screening 缺少必需键: {', '.join(missing_screen)}")

    report = cfg["report"]
    if not isinstance(report, dict) or "out_dir" not in report:
        raise ValueError("配置缺少必需键: report.out_dir")

    notify = cfg["notify"]
    if not isinstance(notify, dict) or "mode" not in notify:
        raise ValueError("配置缺少必需键: notify.mode")

    tracking = cfg["tracking"]
    if not isinstance(tracking, dict) or "ledger_file" not in tracking:
        raise ValueError("配置缺少必需键: tracking.ledger_file")

    news = cfg["news"]
    if not isinstance(news, dict) or "weight" not in news:
        raise ValueError("配置缺少必需键: news.weight")

    schedule = cfg.get("schedule")
    if schedule is not None:
        if not isinstance(schedule, dict):
            raise ValueError("schedule 必须为对象")
        for time_key in ("market_close_time", "data_ready_time", "report_time"):
            value = schedule.get(time_key)
            if value is not None and not _HHMM_RE.match(str(value)):
                raise ValueError(f"schedule.{time_key} 必须为 HH:MM 格式")


def load_config(path: str | None = None) -> dict[str, Any]:
    """加载配置：默认配置 <- 用户 JSON 覆盖 <- 校验 <- 占位符解析。

    :param path: 用户配置 JSON 路径；为 ``None`` 时仅使用内置默认配置。
    :raises FileNotFoundError: 配置文件不存在。
    :raises ValueError: 配置校验失败。
    """
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    if path:
        config_path = Path(path).expanduser()
        if not config_path.exists():
            raise FileNotFoundError(f"配置文件不存在: {config_path}")
        with config_path.open("r", encoding="utf-8") as handle:
            user_cfg = json.load(handle)
        if not isinstance(user_cfg, dict):
            raise ValueError("配置文件顶层必须为 JSON 对象")
        cfg = _deep_merge(cfg, user_cfg)

    validate_config(cfg)
    cfg = resolve_paths(cfg)
    if path:
        cfg = resolve_config_relative_paths(cfg, Path(path).expanduser().parent.resolve())
    return cfg
