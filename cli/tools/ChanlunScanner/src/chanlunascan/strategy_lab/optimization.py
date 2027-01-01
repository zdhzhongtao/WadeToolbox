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
) -> tuple[BacktestResult, int]:
    events, strategy_risk = _events_for_panel(df, strategy, params)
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
    combinations = parameter_grid(grid)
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
            train_result, train_events = _run_one_segment(
                panel, df, strategy, params, train_start, train_end,
                costs=costs, liquidity=liquidity, risk_override=risk_override,
            )
            row["train_events"] = train_events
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

        try:
            oos_result, oos_events = _run_one_segment(
                panel, df, strategy, params, oos_start, oos_end,
                costs=costs, liquidity=liquidity, risk_override=risk_override,
            )
            row["oos_events"] = oos_events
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
        },
        "warnings": warnings,
        "disclaimer": (
            "仅为历史研究与参数稳健性检查，不构成收益承诺、买卖建议或自动下单指令；"
            "样本外结果不代表未来表现，参数选择存在过拟合风险。"
        ),
    }
    return ParameterSearchResult(results=results, summary=summary)
