"""离线参数网格搜索与样本内/样本外评估。

本模块只做研究型历史回测：

* 参数网格在训练段选择，样本外段只用于独立验证，不参与选参；
* 样本不足、无成交、指标不可计算或样本外缺失时保留原始结果并显式标记，
  不把负收益候选过滤掉，也不宣称存在“全局最优参数”；
* 所有结果可导出为 CSV/JSON，参数与指标均带指纹和区间，便于复算。

不连接行情库、不联网、不自动下单。
"""

from __future__ import annotations

import hashlib
import itertools
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import pandas as pd

from .adapter import (
    BacktestRequest,
    BacktestResult,
    panel_from_dataframe,
    run_backtest,
)
from .bt.strategies import run_strategy
from .stability import assess_walk_forward_stability

DEFAULT_MIN_TRAIN_DAYS = 20
DEFAULT_MIN_TRAIN_TRADES = 5
DEFAULT_OBJECTIVE = "sharpe"

SELECTION_RULES = {
    "sharpe": "训练段 Sharpe 优先；Sharpe 缺失时回退到累计收益，再比较收益与回撤。",
    "total_return": "训练段累计收益优先；收益相同时比较最大回撤。",
}


@dataclass
class ParameterSearchResult:
    """参数搜索的表格结果和机器可读摘要。"""

    results: pd.DataFrame
    summary: dict[str, Any]
    selected_train_equity: Optional[pd.DataFrame] = None
    selected_oos_equity: Optional[pd.DataFrame] = None
    selected_oos_trades: Optional[pd.DataFrame] = None
    selected_final_state: Optional[dict[str, Any]] = None

    def save(self, out_dir: str | Path) -> dict[str, str]:
        out_path = Path(out_dir)
        out_path.mkdir(parents=True, exist_ok=True)
        csv_path = out_path / "parameter_search_results.csv"
        json_path = out_path / "parameter_search_summary.json"
        self.results.to_csv(csv_path, index=False, encoding="utf-8-sig")
        json_path.write_text(
            json.dumps(self.summary, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
        return {"results_csv": str(csv_path), "summary_json": str(json_path)}


@dataclass
class WalkForwardResult:
    """滚动窗口（Walk-forward）寻优结果。"""

    folds: pd.DataFrame
    candidates: pd.DataFrame
    summary: dict[str, Any]
    equity_curve: Optional[pd.DataFrame] = None
    trades: Optional[pd.DataFrame] = None

    def save(self, out_dir: str | Path) -> dict[str, str]:
        out_path = Path(out_dir)
        out_path.mkdir(parents=True, exist_ok=True)
        folds_csv = out_path / "walk_forward_folds.csv"
        candidates_csv = out_path / "walk_forward_candidates.csv"
        summary_json = out_path / "walk_forward_summary.json"
        equity_csv = out_path / "walk_forward_equity_curve.csv"
        trades_csv = out_path / "walk_forward_trades.csv"
        self.folds.to_csv(folds_csv, index=False, encoding="utf-8-sig")
        self.candidates.to_csv(candidates_csv, index=False, encoding="utf-8-sig")
        if self.equity_curve is not None and not self.equity_curve.empty:
            self.equity_curve.to_csv(equity_csv, index=False, encoding="utf-8-sig")
        if self.trades is not None and not self.trades.empty:
            self.trades.to_csv(trades_csv, index=False, encoding="utf-8-sig")
        summary_json.write_text(
            json.dumps(self.summary, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
        return {
            "folds_csv": str(folds_csv),
            "candidates_csv": str(candidates_csv),
            "summary_json": str(summary_json),
            "equity_curve_csv": str(equity_csv),
            "trades_csv": str(trades_csv),
        }


def _compound_returns(returns: list[Any]) -> Optional[float]:
    """把各折独立区间收益率按几何复利拼接；任一值不可用则返回 None。"""
    factor = 1.0
    count = 0
    for value in returns:
        number = _clean_number(value)
        if number is None:
            return None
        factor *= 1.0 + number
        count += 1
    return round(factor - 1.0, 6) if count else None


def _average(values: list[Any]) -> Optional[float]:
    numbers = [_clean_number(value) for value in values]
    numbers = [value for value in numbers if value is not None]
    if not numbers:
        return None
    return round(sum(numbers) / len(numbers), 6)


def derive_walk_forward_windows(
    dates: list[str],
    *,
    train_window_days: int,
    oos_window_days: int,
    step_days: Optional[int] = None,
    train_start: Optional[str] = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """从有序交易日列表生成滚动训练/样本外窗口。

    默认步长等于样本外窗口，因此相邻折的样本外区间不重叠；若显式传入更小
    的步长，允许重叠但会在元数据中标记，不能把各折当作独立样本。
    """
    if train_window_days <= 0 or oos_window_days <= 0:
        raise ValueError("训练窗口和样本外窗口必须为正整数")
    step = oos_window_days if step_days is None else int(step_days)
    if step <= 0:
        raise ValueError("滚动步长必须为正整数")
    if not dates:
        raise ValueError("没有可用交易日，无法生成滚动窗口")

    start_index = 0
    if train_start:
        matches = [index for index, date in enumerate(dates) if date >= str(train_start)]
        if not matches:
            raise ValueError(f"训练起始日 {train_start} 之后没有行情")
        start_index = matches[0]

    windows: list[dict[str, Any]] = []
    index = start_index
    last_oos_end_index = -1
    while index + train_window_days + oos_window_days <= len(dates):
        train_end_index = index + train_window_days - 1
        oos_start_index = index + train_window_days
        oos_end_index = oos_start_index + oos_window_days - 1
        windows.append({
            "fold": len(windows) + 1,
            "train_start": dates[index],
            "train_end": dates[train_end_index],
            "oos_start": dates[oos_start_index],
            "oos_end": dates[oos_end_index],
            "train_days": train_window_days,
            "oos_days": oos_window_days,
        })
        last_oos_end_index = oos_end_index
        index += step

    tail_days = len(dates) - last_oos_end_index - 1 if windows else len(dates)
    metadata = {
        "total_days": len(dates),
        "start_index": start_index,
        "train_window_days": train_window_days,
        "oos_window_days": oos_window_days,
        "step_days": step,
        "overlapping_oos": bool(step < oos_window_days),
        "tail_days_not_covered_by_complete_folds": tail_days,
    }
    return windows, metadata


def parameter_grid(grid: Optional[dict[str, list[Any]]]) -> list[dict[str, Any]]:
    """把 ``{param: [values]}`` 展开为确定性的参数组合。"""
    if not grid:
        return [{}]
    if not isinstance(grid, dict):
        raise ValueError("grid 必须是 {参数名: [候选值]} 字典")
    keys = list(grid.keys())
    values: list[list[Any]] = []
    for key in keys:
        candidates = grid[key]
        if candidates is None:
            values.append([None])
        elif isinstance(candidates, (list, tuple)):
            values.append(list(candidates))
        else:
            values.append([candidates])
    return [dict(zip(keys, combo)) for combo in itertools.product(*values)]


def params_fingerprint(params: dict[str, Any]) -> str:
    encoded = json.dumps(params, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:16]


def _clean_number(value: Any) -> Any:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(number) or math.isinf(number):
        return None
    return round(number, 6)


def _metrics_row(prefix: str, metrics: Optional[dict[str, Any]]) -> dict[str, Any]:
    if not metrics:
        return {f"{prefix}_status": "metrics_unavailable"}
    row: dict[str, Any] = {f"{prefix}_status": "ok"}
    for key, value in metrics.items():
        if key == "label":
            continue
        row[f"{prefix}_{key}"] = _clean_number(value)
    return row


def _segment_coverage(
    df: pd.DataFrame, start: Optional[str], end: Optional[str]
) -> dict[str, Any]:
    if df is None or df.empty or "trade_date" not in df.columns:
        return {"rows": 0, "codes": 0, "days": 0}
    dates = df["trade_date"].astype(str)
    mask = pd.Series(True, index=df.index)
    if start:
        mask &= dates >= str(start)
    if end:
        mask &= dates <= str(end)
    part = df.loc[mask]
    return {
        "rows": int(len(part)),
        "codes": int(part["wind_code"].nunique()) if "wind_code" in part else 0,
        "days": int(part["trade_date"].nunique()) if "trade_date" in part else 0,
    }


def _events_for_panel(
    df: pd.DataFrame, strategy: str, params: dict[str, Any]
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """按股票生成事件并补上引擎需要的 ``code`` 列。

    策略函数本身面向单只股票；直接在长表上调用会让事件缺少代码维度。
    """
    frames: list[pd.DataFrame] = []
    strategy_risk: dict[str, Any] = {}
    for code, group in df.groupby("wind_code", sort=True):
        # 策略事件使用 DataFrame 索引作为信号日期；日 K 长表的默认整数索引
        # 会被误当成日期，因此每个股票分组先切换到 trade_date。
        dated_group = group.sort_values("trade_date").set_index("trade_date")
        events, risk = run_strategy(strategy, dated_group, params)
        strategy_risk = dict(risk or {})
        if events is None or events.empty:
            continue
        events = events.copy()
        events["code"] = str(code)
        frames.append(events)
    if not frames:
        return pd.DataFrame(
            columns=["code", "date", "side", "strength", "reason", "signal_price"]
        ), strategy_risk
    return pd.concat(frames, ignore_index=True), strategy_risk


def _run_one_segment(
    panel: Any,
    df: pd.DataFrame,
    strategy: str,
    params: dict[str, Any],
    start: Optional[str],
    end: Optional[str],
    *,
    costs: Optional[dict[str, float]] = None,
    liquidity: Optional[dict[str, Any]] = None,
    risk_override: Optional[dict[str, Any]] = None,
    events: Optional[pd.DataFrame] = None,
    strategy_risk: Optional[dict[str, Any]] = None,
    initial_state: Optional[dict[str, Any]] = None,
    initial_equity: Optional[float] = None,
) -> tuple[BacktestResult, int]:
    if events is None:
        events, strategy_risk = _events_for_panel(df, strategy, params)
    else:
        # 训练/样本外复用同一组策略事件；复制避免引擎在不同区间运行时改写输入。
        events = events.copy()
    risk = dict(strategy_risk or {})
    if risk_override:
        risk.update(risk_override)
    request = BacktestRequest(
        panel=panel,
        events=events,
        start=start,
        end=end,
        strategy_name=strategy,
        costs=costs or BacktestRequest().costs,
        liquidity=liquidity or BacktestRequest().liquidity,
        risk=risk,
        initial_cash=float(initial_equity) if initial_equity is not None else BacktestRequest().initial_cash,
        initial_state=initial_state,
        compute_metrics=True,
        scenario="parameter_search",
        job_id=f"param-search-{params_fingerprint(params)}",
    )
    result = run_backtest(request)
    return result, int(len(events))


def _selection_score(row: dict[str, Any], objective: str) -> tuple[float, float, float, str]:
    sharpe = row.get("train_sharpe_rf0")
    total_return = row.get("train_total_return")
    max_drawdown = row.get("train_max_drawdown")
    if objective == "total_return":
        primary = float(total_return) if total_return is not None else float("-inf")
    else:
        primary = float(sharpe) if sharpe is not None else (
            float(total_return) if total_return is not None else float("-inf")
        )
    return (
        primary,
        float(total_return) if total_return is not None else float("-inf"),
        float(max_drawdown) if max_drawdown is not None else float("-inf"),
        str(row.get("param_fingerprint") or ""),
    )


def run_parameter_search(
    df: pd.DataFrame,
    *,
    strategy: str,
    grid: Optional[dict[str, list[Any]]] = None,
    train_start: Optional[str] = None,
    train_end: Optional[str] = None,
    oos_start: Optional[str] = None,
    oos_end: Optional[str] = None,
    min_train_days: int = DEFAULT_MIN_TRAIN_DAYS,
    min_train_trades: int = DEFAULT_MIN_TRAIN_TRADES,
    objective: str = DEFAULT_OBJECTIVE,
    costs: Optional[dict[str, float]] = None,
    liquidity: Optional[dict[str, Any]] = None,
    risk_override: Optional[dict[str, Any]] = None,
    initial_state: Optional[dict[str, Any]] = None,
    initial_equity: Optional[float] = None,
    carry_train_state_to_oos: bool = True,
    oos_initial_state: Optional[dict[str, Any]] = None,
    oos_initial_equity: Optional[float] = None,
) -> ParameterSearchResult:
    """在训练段选参，并在独立样本外段评估同一组参数。

    行情面板保留完整历史用于指标预热；``start/end`` 只控制引擎实际成交区间，
    因此训练段首日不会因均线窗口不足而被错误截断。
    """
    if df is None or df.empty:
        raise ValueError("参数搜索需要非空日 K DataFrame")
    if objective not in SELECTION_RULES:
        raise ValueError(f"不支持的选优目标: {objective}；可选 {list(SELECTION_RULES)}")
    if not train_end or not oos_start:
        raise ValueError("必须显式提供 train_end 和 oos_start，避免默认切分造成口径歧义")
    if str(oos_start) <= str(train_end):
        raise ValueError("样本外开始日必须晚于训练结束日，避免训练/验证区间重叠")

    panel = panel_from_dataframe(df, liquidity_cfg=liquidity)
    if initial_state and initial_equity is None:
        initial_equity = initial_state.get("equity") or initial_state.get("cash")
    combinations = parameter_grid(grid)
    segment_outputs: dict[str, dict[str, Any]] = {}
    train_coverage = _segment_coverage(df, train_start, train_end)
    oos_coverage = _segment_coverage(df, oos_start, oos_end)
    warnings: list[str] = []

    if train_coverage["days"] < int(min_train_days):
        warnings.append(
            f"训练段交易日不足：{train_coverage['days']} < {min_train_days}；"
            "仍保留结果，但不会推荐参数。"
        )
    if oos_coverage["days"] < int(min_train_days):
        warnings.append(
            f"样本外交易日不足：{oos_coverage['days']} < {min_train_days}；"
            "样本外指标仅作参考，不能视为有效验证。"
        )

    rows: list[dict[str, Any]] = []
    for params in combinations:
        fingerprint = params_fingerprint(params)
        row: dict[str, Any] = {
            "strategy": strategy,
            "param_fingerprint": fingerprint,
            "params_json": json.dumps(params, ensure_ascii=False, sort_keys=True),
            "train_start": train_start,
            "train_end": train_end,
            "oos_start": oos_start,
            "oos_end": oos_end,
            "train_coverage": json.dumps(train_coverage, ensure_ascii=False),
            "oos_coverage": json.dumps(oos_coverage, ensure_ascii=False),
        }
        try:
            events, strategy_risk = _events_for_panel(df, strategy, params)
        except Exception as exc:  # noqa: BLE001 - 事件生成失败同时保留训练/样本外错误
            error = f"{type(exc).__name__}: {exc}"[:500]
            row["train_status"] = "error"
            row["train_error"] = error
            row["train_events"] = 0
            row["train_trades"] = 0
            row["oos_status"] = "error"
            row["oos_error"] = error
            row["oos_events"] = 0
            row["oos_trades"] = 0
        else:
            try:
                train_result, train_events = _run_one_segment(
                    panel, df, strategy, params, train_start, train_end,
                    costs=costs, liquidity=liquidity, risk_override=risk_override,
                    events=events, strategy_risk=strategy_risk,
                    initial_state=initial_state, initial_equity=initial_equity,
                )
                row["train_events"] = train_events
                segment_outputs[fingerprint] = {
                    "train_equity": train_result.equity.copy(),
                    "train_final_state": train_result.raw.get("final_state"),
                }
                row.update(_metrics_row("train", train_result.metrics))
                row["train_trade_records"] = int(len(train_result.trades))
                row["train_trades"] = int(
                    (train_result.metrics or {}).get(
                        "n_trades", len(train_result.trades)
                    )
                )
                row["train_rejects"] = int(len(train_result.rejects))
            except Exception as exc:  # noqa: BLE001 - 单参数失败不中断整组搜索
                row["train_status"] = "error"
                row["train_error"] = f"{type(exc).__name__}: {exc}"[:500]
                row["train_events"] = 0
                row["train_trades"] = 0

            train_state = (segment_outputs.get(fingerprint) or {}).get("train_final_state")
            if oos_initial_state is not None:
                oos_state = oos_initial_state
                oos_equity = oos_initial_equity
            elif carry_train_state_to_oos and train_state:
                oos_state = train_state
                oos_equity = train_state.get("equity")
            else:
                oos_state = initial_state
                oos_equity = initial_equity
            if oos_state and oos_equity is None:
                oos_equity = oos_state.get("equity") or oos_state.get("cash")
            try:
                oos_result, oos_events = _run_one_segment(
                    panel, df, strategy, params, oos_start, oos_end,
                    costs=costs, liquidity=liquidity, risk_override=risk_override,
                    events=events, strategy_risk=strategy_risk,
                    initial_state=oos_state, initial_equity=oos_equity,
                )
                row["oos_events"] = oos_events
                segment_outputs.setdefault(fingerprint, {}).update({
                    "oos_equity": oos_result.equity.copy(),
                    "oos_trades": oos_result.trades.copy(),
                    "oos_final_state": oos_result.raw.get("final_state"),
                })
                row.update(_metrics_row("oos", oos_result.metrics))
                row["oos_trade_records"] = int(len(oos_result.trades))
                row["oos_trades"] = int(
                    (oos_result.metrics or {}).get(
                        "n_trades", len(oos_result.trades)
                    )
                )
                row["oos_rejects"] = int(len(oos_result.rejects))
            except Exception as exc:  # noqa: BLE001 - 样本外失败保留错误
                row["oos_status"] = "error"
                row["oos_error"] = f"{type(exc).__name__}: {exc}"[:500]
                row["oos_events"] = 0
                row["oos_trades"] = 0

        train_days = row.get("train_n_days") or 0
        train_trades = row.get("train_trades") or 0
        row["train_eligible"] = bool(
            row.get("train_status") == "ok"
            and int(train_days) >= int(min_train_days)
            and int(train_trades) >= int(min_train_trades)
        )
        row["oos_eligible"] = bool(
            row.get("oos_status") == "ok"
            and int(row.get("oos_n_days") or 0) >= int(min_train_days)
        )
        if row.get("train_status") == "ok" and not row["train_eligible"]:
            row["ineligible_reason"] = "训练样本不足或无成交，不参与选参"
        rows.append(row)

    results = pd.DataFrame(rows)
    eligible = [row for row in rows if row.get("train_eligible")]
    selected: Optional[dict[str, Any]] = None
    selection_reason = ""

    if eligible:
        selected = max(
            eligible,
            key=lambda item: _selection_score(item, objective),
        )
        selection_reason = SELECTION_RULES[objective]
        if not selected.get("oos_eligible"):
            warnings.append("已选出训练段参数，但样本外区间不足或指标不可用，不能视为样本外验证通过。")
        if selected.get("train_total_return") is not None and selected["train_total_return"] < 0:
            warnings.append("选中参数训练段收益为负；这是真实负期望结果，不应通过事后调参包装为有效策略。")
    else:
        selection_reason = "没有参数满足最小训练天数/成交数，本次不推荐参数。"
        warnings.append(selection_reason)

    selected_output = (
        segment_outputs.get(selected["param_fingerprint"], {}) if selected else {}
    )
    selected_final_state = selected_output.get("oos_final_state")

    summary = {
        "strategy": strategy,
        "objective": objective,
        "selection_rule": selection_reason,
        "train_range": {"start": train_start, "end": train_end},
        "oos_range": {"start": oos_start, "end": oos_end},
        "train_coverage": train_coverage,
        "oos_coverage": oos_coverage,
        "candidate_count": len(rows),
        "eligible_count": len(eligible),
        "selected": None if selected is None else {
            "param_fingerprint": selected["param_fingerprint"],
            "params": json.loads(selected["params_json"]),
            "train_metrics": {
                key[len("train_"):]: value
                for key, value in selected.items()
                if key.startswith("train_")
                and key not in {
                    "train_status", "train_events", "train_trades",
                    "train_rejects", "train_eligible", "train_coverage",
                    "train_start", "train_end",
                }
            },
            "oos_metrics": {
                key[len("oos_"):]: value
                for key, value in selected.items()
                if key.startswith("oos_")
                and key not in {
                    "oos_status", "oos_events", "oos_trades",
                    "oos_rejects", "oos_eligible", "oos_coverage",
                    "oos_start", "oos_end",
                }
            },
            "final_state": selected_final_state,
        },
        "warnings": warnings,
        "disclaimer": (
            "仅为历史研究与参数稳健性检查，不构成收益承诺、买卖建议或自动下单指令；"
            "样本外结果不代表未来表现，参数选择存在过拟合风险。"
        ),
    }
    return ParameterSearchResult(
        results=results,
        summary=summary,
        selected_train_equity=selected_output.get("train_equity"),
        selected_oos_equity=selected_output.get("oos_equity"),
        selected_oos_trades=selected_output.get("oos_trades"),
        selected_final_state=selected_final_state,
    )


def run_walk_forward_search(
    df: pd.DataFrame,
    *,
    strategy: str,
    grid: Optional[dict[str, list[Any]]] = None,
    train_window_days: int = 252,
    oos_window_days: int = 63,
    step_days: Optional[int] = None,
    train_start: Optional[str] = None,
    oos_end: Optional[str] = None,
    min_train_days: int = DEFAULT_MIN_TRAIN_DAYS,
    min_train_trades: int = DEFAULT_MIN_TRAIN_TRADES,
    objective: str = DEFAULT_OBJECTIVE,
    costs: Optional[dict[str, float]] = None,
    liquidity: Optional[dict[str, Any]] = None,
    risk_override: Optional[dict[str, Any]] = None,
    continuous_portfolio: bool = False,
    initial_state: Optional[dict[str, Any]] = None,
    initial_equity: Optional[float] = None,
    stability_min_folds: int = 6,
    stability_min_positive_ratio: float = 0.5,
    stability_max_param_change_rate: float = 0.75,
    stability_decay_window_folds: int = 3,
    stability_return_decay_ratio: float = 0.5,
) -> WalkForwardResult:
    """滚动窗口 Walk-forward：每折只在训练窗选参，在紧随其后的样本外窗评估。

    默认各折样本外收益按独立初始资金几何拼接，仅用于观察参数稳定性；它不是
    跨折连续持仓、资金结转或真实组合净值。设置 ``continuous_portfolio=True``
    后，相邻折的样本外区间必须按步长不重叠，现金、持仓、挂单和费用会沿时间
    顺序结转，并输出统一权益曲线。训练窗只用于选参，不把历史训练期末状态
    回灌到下一段实时样本外组合。
    """
    if df is None or df.empty:
        raise ValueError("Walk-forward 搜索需要非空日 K DataFrame")
    if oos_end:
        df = df.loc[df["trade_date"].astype(str) <= str(oos_end)].copy()
    dates = sorted(df["trade_date"].astype(str).unique().tolist())
    windows, window_meta = derive_walk_forward_windows(
        dates,
        train_window_days=train_window_days,
        oos_window_days=oos_window_days,
        step_days=step_days,
        train_start=train_start,
    )
    if not windows:
        raise ValueError(
            f"可用交易日 {len(dates)} 天，不足以形成 "
            f"{train_window_days}+{oos_window_days} 天的完整滚动窗口"
        )
    if continuous_portfolio and window_meta["overlapping_oos"]:
        raise ValueError(
            "连续组合口径要求相邻 OOS 区间不重叠；请将 step_days 设置为不小于 "
            "oos_window_days，或使用默认几何复利近似模式。"
        )

    candidate_frames: list[pd.DataFrame] = []
    fold_rows: list[dict[str, Any]] = []
    selected_params: list[dict[str, Any]] = []
    equity_frames: list[pd.DataFrame] = []
    trade_frames: list[pd.DataFrame] = []
    warnings: list[str] = []
    no_selection_folds = 0
    carried_state = initial_state if continuous_portfolio else None
    carried_equity = initial_equity
    if continuous_portfolio and carried_equity is None and carried_state:
        carried_equity = carried_state.get("equity") or carried_state.get("cash")
    if continuous_portfolio and carried_equity is None:
        carried_equity = float(BacktestRequest().initial_cash)
    continuous_initial_equity = carried_equity
    state_carried_folds = 0
    hold_folds = 0

    for window in windows:
        fold = window["fold"]
        search = run_parameter_search(
            df,
            strategy=strategy,
            grid=grid,
            train_start=window["train_start"],
            train_end=window["train_end"],
            oos_start=window["oos_start"],
            oos_end=window["oos_end"],
            min_train_days=min_train_days,
            min_train_trades=min_train_trades,
            objective=objective,
            costs=costs,
            liquidity=liquidity,
            risk_override=risk_override,
            initial_state=None,
            initial_equity=None,
            carry_train_state_to_oos=not continuous_portfolio,
            oos_initial_state=carried_state if continuous_portfolio else None,
            oos_initial_equity=carried_equity if continuous_portfolio else None,
        )
        candidates = search.results.copy()
        candidates.insert(0, "fold", fold)
        candidate_frames.append(candidates)

        selected = search.summary.get("selected")
        fold_row: dict[str, Any] = {
            "fold": fold,
            "train_start": window["train_start"],
            "train_end": window["train_end"],
            "oos_start": window["oos_start"],
            "oos_end": window["oos_end"],
            "train_window_days": window["train_days"],
            "oos_window_days": window["oos_days"],
            "candidate_count": search.summary.get("candidate_count"),
            "eligible_count": search.summary.get("eligible_count"),
            "fold_warnings": json.dumps(
                search.summary.get("warnings", []), ensure_ascii=False
            ),
        }

        if not selected:
            no_selection_folds += 1
            fold_row.update({
                "selected": False,
                "fold_status": "no_eligible_parameters",
            })
            if continuous_portfolio:
                fold_start_equity = carried_equity
                hold_result, _ = _run_one_segment(
                    panel, df, strategy, {}, window["train_start"], window["oos_end"],
                    events=pd.DataFrame(columns=[
                        "code", "date", "side", "strength", "reason", "signal_price"
                    ]),
                    strategy_risk={},
                    initial_state=carried_state,
                    initial_equity=carried_equity,
                )
                hold_equity = hold_result.equity.copy()
                hold_equity["fold"] = fold
                hold_equity["segment"] = "continuous_hold"
                equity_frames.append(hold_equity)
                carried_state = hold_result.raw.get("final_state")
                carried_equity = carried_state.get("equity") if carried_state else carried_equity
                hold_folds += 1
                fold_row.update({
                    "continuous_portfolio": True,
                    "state_carried": bool(carried_state),
                    "fold_start_equity": fold_start_equity,
                    "fold_end_equity": carried_equity,
                    "continuous_hold": True,
                })
            fold_rows.append(fold_row)
            continue

        fingerprint = selected["param_fingerprint"]
        params = selected["params"]
        selected_params.append({
            "fold": fold,
            "param_fingerprint": fingerprint,
            "params": params,
        })
        selected_row = candidates.loc[
            candidates["param_fingerprint"] == fingerprint
        ].iloc[0].to_dict()
        fold_row.update(selected_row)
        fold_row["selected"] = True
        fold_row["fold_status"] = "selected"

        if selected_row.get("oos_status") != "ok" or not selected_row.get("oos_eligible"):
            warnings.append(
                f"第 {fold} 折已选参，但样本外指标不可用或样本量不足，不能视为有效 OOS 验证。"
            )
        if continuous_portfolio:
            fold_start_equity = carried_equity
            for segment_name, equity_df in (
                ("oos", search.selected_oos_equity),
            ):
                if equity_df is not None and not equity_df.empty:
                    segment_equity = equity_df.copy()
                    segment_equity["fold"] = fold
                    segment_equity["segment"] = segment_name
                    equity_frames.append(segment_equity)
            if search.selected_oos_trades is not None and not search.selected_oos_trades.empty:
                fold_trades = search.selected_oos_trades.copy()
                fold_trades["fold"] = fold
                trade_frames.append(fold_trades)
            carried_state = search.selected_final_state
            carried_equity = (
                carried_state.get("equity") if carried_state else None
            ) or selected_row.get("oos_final_equity") or carried_equity
            state_carried_folds += 1
            fold_row.update({
                "continuous_portfolio": True,
                "state_carried": bool(carried_state),
                "fold_start_equity": fold_start_equity,
                "fold_end_equity": carried_equity,
            })
        fold_rows.append(fold_row)

    folds_df = pd.DataFrame(fold_rows)
    candidate_records: list[dict[str, Any]] = []
    for candidates in candidate_frames:
        candidate_records.extend(candidates.to_dict("records"))
    candidates_df = pd.DataFrame(candidate_records)

    equity_curve: Optional[pd.DataFrame] = None
    trades_df = pd.concat(trade_frames, ignore_index=True) if trade_frames else pd.DataFrame()
    continuous_metrics: dict[str, Any] = {}
    if continuous_portfolio and equity_frames:
        equity_curve = pd.concat(equity_frames, ignore_index=True)
        equity_curve = equity_curve.sort_values("date", kind="stable").reset_index(drop=True)
        equity_curve["daily_return"] = equity_curve["equity"].pct_change().fillna(0.0)
        from .bt.metrics import equity_metrics
        continuous_fees = 0.0
        if not trades_df.empty:
            for fee_col in ("entry_fee", "exit_fee"):
                if fee_col in trades_df.columns:
                    continuous_fees += float(pd.to_numeric(trades_df[fee_col], errors="coerce").fillna(0).sum())
        continuous_metrics = equity_metrics(
            equity_curve,
            trades_df,
            float(continuous_initial_equity or BacktestRequest().initial_cash),
            label=f"{strategy}_walk_forward_continuous",
        )
        continuous_metrics["total_fees"] = round(continuous_fees, 2)
        continuous_metrics["total_trades"] = int(len(trades_df))

    selected_folds = [row for row in fold_rows if row.get("selected")]
    oos_returns = [
        row.get("oos_total_return")
        for row in selected_folds
        if row.get("oos_total_return") is not None
    ]
    positive_folds = sum(
        1 for value in oos_returns if _clean_number(value) is not None and value > 0
    )
    negative_folds = sum(
        1 for value in oos_returns if _clean_number(value) is not None and value < 0
    )

    parameter_frequency: dict[str, dict[str, Any]] = {}
    for item in selected_params:
        fingerprint = item["param_fingerprint"]
        bucket = parameter_frequency.setdefault(fingerprint, {
            "count": 0,
            "params": item["params"],
        })
        bucket["count"] += 1

    if not selected_params:
        stability = "no_selection"
    elif len(parameter_frequency) == 1:
        stability = "stable_single_parameter"
    else:
        stability = "changing_parameters"

    robustness_gate = assess_walk_forward_stability(
        fold_rows,
        min_folds=stability_min_folds,
        min_positive_fold_ratio=stability_min_positive_ratio,
        max_parameter_change_rate=stability_max_param_change_rate,
        decay_window_folds=stability_decay_window_folds,
        return_decay_ratio=stability_return_decay_ratio,
    )
    if robustness_gate["blockers"]:
        stability = "not_ready"
    elif robustness_gate["warnings"]:
        stability = "watch"
    elif robustness_gate["status"] == "candidate":
        stability = "robustness_gate_candidate"

    if no_selection_folds:
        warnings.append(f"{no_selection_folds} 个滚动折没有满足条件的训练段参数，已保留为空选参折。")
    if window_meta["overlapping_oos"]:
        warnings.append("滚动步长小于样本外窗口，相邻折 OOS 区间重叠，不能视为完全独立样本。")
    if window_meta["tail_days_not_covered_by_complete_folds"] > 0:
        warnings.append(
            f"末尾 {window_meta['tail_days_not_covered_by_complete_folds']} 个交易日"
            "不足以构成完整滚动折，未纳入本次 Walk-forward。"
        )
    compound_return = _compound_returns(oos_returns)
    if len(oos_returns) < len(selected_folds):
        warnings.append("部分折缺少可计算的 OOS 收益率，几何复利拼接结果未生成或仅基于可用折。")
    if compound_return is not None and compound_return < 0:
        warnings.append("滚动折 OOS 几何复利近似收益为负；这是真实负期望结果，不应通过事后调参包装。")
    warnings.extend(robustness_gate["blockers"])
    warnings.extend(robustness_gate["warnings"])

    summary = {
        "mode": "walk_forward",
        "strategy": strategy,
        "objective": objective,
        "windows": window_meta,
        "fold_count": len(windows),
        "selected_fold_count": len(selected_folds),
        "no_selection_fold_count": no_selection_folds,
        "parameter_stability": stability,
        "robustness_gate": robustness_gate,
        "selected_parameter_frequency": parameter_frequency,
        "selected_params_by_fold": selected_params,
        "aggregate": {
            "oos_return_values": oos_returns,
            "compounded_oos_return_approx": compound_return,
            "average_oos_return": _average(oos_returns),
            "positive_oos_folds": positive_folds,
            "negative_oos_folds": negative_folds,
            "average_oos_sharpe": _average([
                row.get("oos_sharpe_rf0") for row in selected_folds
            ]),
            "average_oos_max_drawdown": _average([
                row.get("oos_max_drawdown") for row in selected_folds
            ]),
            "average_train_return": _average([
                row.get("train_total_return") for row in selected_folds
            ]),
            "total_oos_events": sum(
                int(row.get("oos_events") or 0) for row in selected_folds
            ),
            "total_oos_trades": sum(
                int(row.get("oos_trades") or 0) for row in selected_folds
            ),
            "total_oos_rejects": sum(
                int(row.get("oos_rejects") or 0) for row in selected_folds
            ),
        },
        "continuous_portfolio": {
            "enabled": continuous_portfolio,
            "initial_equity": continuous_initial_equity,
            "final_equity": carried_equity if continuous_portfolio else None,
            "state_carried_folds": state_carried_folds if continuous_portfolio else 0,
            "hold_folds_without_selected_params": hold_folds if continuous_portfolio else 0,
            "equity_curve_days": len(equity_curve) if equity_curve is not None else 0,
            "metrics": continuous_metrics,
        } if continuous_portfolio else None,
        "warnings": warnings,
        "disclaimer": (
            "Walk-forward 仅用于历史参数稳健性研究，不构成收益承诺或自动交易指令；"
            + (
                "连续组合模式会跨训练/OOS/相邻折结转现金、持仓、挂单和费用，"
                "但仍未模拟真实成交滑点之外的市场冲击、容量约束或实盘撮合延迟。"
                if continuous_portfolio
                else "各折 OOS 收益按独立初始资金拼接，未模拟跨折持仓、资金结转、费用累积和真实容量约束，"
            )
            + "参数变化也不代表未来一定有效。"
        ),
    }
    return WalkForwardResult(
        folds=folds_df,
        candidates=candidates_df,
        summary=summary,
        equity_curve=equity_curve,
        trades=trades_df,
    )
