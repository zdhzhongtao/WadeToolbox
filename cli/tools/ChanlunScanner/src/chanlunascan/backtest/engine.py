"""本地模拟盘回测引擎。

口径与边界：

- 行情只读本地缓存记录，**不联网**；成交为本地模拟记账，不产生真实委托 / 成交 / 撤单。
- 每个交易日先按 ``fill_rule`` 结算上一信号日的待成交委托，再在当日已收盘（日期 <= 当日）
  的切片上生成候选；切片在调用引擎前完成，严禁引入 ``end_date`` 之后的数据。
- 扣费：佣金双边；印花税仅卖出；滑点使买入成交价上浮、卖出成交价下浮。
- 仓位约束：初始现金、单票仓位上限 ``max_position_per_stock``、最大持仓数 ``max_holdings``。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from chanlunascan.backtest.stats import compute_stats

Analyzer = Callable[[list[dict[str, Any]], dict[str, Any]], Any]


def _record_date(record: dict[str, Any]) -> str:
    return str(record.get("date") or record.get("dt") or "")


def slice_records(records: list[dict[str, Any]], end_date: Optional[str]) -> list[dict[str, Any]]:
    """仅保留 ``date <= end_date`` 的记录，按日期升序；不含 end_date 之后的数据。"""
    rows = [dict(record) for record in (records or []) if isinstance(record, dict)]
    if end_date:
        cutoff = end_date[:10]
        rows = [record for record in rows if _record_date(record) <= cutoff]
    rows.sort(key=_record_date)
    return rows


def _record_on(records: list[dict[str, Any]], day: str) -> Optional[dict[str, Any]]:
    for record in records:
        if _record_date(record) == day:
            return record
    return None


def _default_analyzer(records: list[dict[str, Any]], params: dict[str, Any]) -> Any:
    """延迟导入缠论引擎；bars 由 ``from_records`` 装载。"""
    from chanlunascan.chanlun.bars import from_records
    from chanlunascan.chanlun.engine import analyze

    bars = from_records(records)
    return analyze(bars, params)


@dataclass
class _Position:
    qty: float
    cost: float
    opened_dt: str


class Broker:
    """模拟记账经纪商：现金、持仓、佣金 / 印花税 / 滑点扣费与交易记录。"""

    def __init__(
        self,
        initial_cash: float,
        commission_rate: float = 0.0,
        stamp_tax_rate: float = 0.0,
        slippage_rate: float = 0.0,
    ):
        self.cash = float(initial_cash)
        self.commission_rate = float(commission_rate)
        self.stamp_tax_rate = float(stamp_tax_rate)
        self.slippage_rate = float(slippage_rate)
        self.holdings: dict[str, _Position] = {}
        self.trades: list[dict[str, Any]] = []

    def buy(self, code: str, dt: str, price: float, shares: float) -> Optional[dict[str, Any]]:
        shares = int(shares)
        fill_price = float(price) * (1 + self.slippage_rate)
        if shares <= 0 or fill_price <= 0:
            return None
        gross = fill_price * shares
        commission = gross * self.commission_rate
        total_cost = gross + commission
        if total_cost > self.cash + 1e-6:
            shares = int(self.cash / (fill_price * (1 + self.commission_rate)))
            if shares <= 0:
                return None
            gross = fill_price * shares
            commission = gross * self.commission_rate
            total_cost = gross + commission
        self.cash -= total_cost

        position = self.holdings.get(code)
        if position is not None:
            total_qty = position.qty + shares
            position.cost = (position.cost * position.qty + fill_price * shares) / total_qty
            position.qty = total_qty
        else:
            self.holdings[code] = _Position(qty=shares, cost=fill_price, opened_dt=dt)

        trade: dict[str, Any] = {
            "code": code,
            "dt": dt,
            "side": "buy",
            "qty": shares,
            "price": round(fill_price, 4),
            "commission": round(commission, 4),
            "stamp_tax": 0.0,
            "pct": None,
        }
        self.trades.append(trade)
        return trade

    def sell(
        self,
        code: str,
        dt: str,
        price: float,
        shares: Optional[float] = None,
    ) -> Optional[dict[str, Any]]:
        position = self.holdings.get(code)
        if position is None or position.qty <= 0:
            return None
        sell_qty = int(position.qty if shares is None else min(shares, position.qty))
        if sell_qty <= 0:
            return None
        fill_price = float(price) * (1 - self.slippage_rate)
        gross = fill_price * sell_qty
        commission = gross * self.commission_rate
        stamp_tax = gross * self.stamp_tax_rate
        proceeds = gross - commission - stamp_tax
        self.cash += proceeds

        avg_cost = position.cost
        buy_dt = position.opened_dt
        pct = (fill_price - avg_cost) / avg_cost if avg_cost > 0 else 0.0
        position.qty -= sell_qty
        if position.qty <= 1e-9:
            self.holdings.pop(code, None)

        trade = {
            "code": code,
            "dt": dt,
            "side": "sell",
            "qty": sell_qty,
            "buy_dt": buy_dt,
            "buy_price": round(avg_cost, 4),
            "price": round(fill_price, 4),
            "commission": round(commission, 4),
            "stamp_tax": round(stamp_tax, 4),
            "pct": round(pct, 6),
        }
        self.trades.append(trade)
        return trade

    def equity(self, close_prices: dict[str, float]) -> float:
        """现金 + 持仓按当日收盘价市值；缺收盘价时退回成本价计值。"""
        value = self.cash
        for code, position in self.holdings.items():
            price = close_prices.get(code)
            if price is not None and price > 0:
                value += position.qty * price
            else:
                value += position.qty * position.cost
        return value


@dataclass
class BacktestResult:
    """回测结果：交易记录、净值曲线、绩效统计、配置摘要与异常列表。"""

    trades: list[dict[str, Any]]
    equity_curve: list[dict[str, Any]]
    stats: dict[str, Any]
    config_summary: dict[str, Any]
    errors: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "trades": self.trades,
            "equity_curve": self.equity_curve,
            "stats": self.stats,
            "config": self.config_summary,
            "errors": self.errors,
        }


def _seed_positions(
    broker: Broker,
    starting_holding: list[dict[str, Any]],
    book: Optional[Any],
    first_day: str,
) -> None:
    for seed in starting_holding or []:
        code = seed.get("code")
        if code and code not in broker.holdings:
            broker.holdings[code] = _Position(
                qty=float(seed.get("qty", 0) or 0),
                cost=float(seed.get("cost", 0) or 0),
                opened_dt=str(seed.get("opened_dt") or first_day),
            )
    if book is not None:
        for record in book.list_records("holding"):
            if record.code not in broker.holdings:
                broker.holdings[record.code] = _Position(
                    qty=float(record.qty or 0),
                    cost=float(record.cost or 0),
                    opened_dt=record.opened_dt or first_day,
                )


def run_backtest(
    records_by_code: dict[str, list[dict[str, Any]]],
    strategy: Any,
    screening: dict[str, Any],
    backtest_cfg: dict[str, Any],
    book: Optional[Any] = None,
    engine_params: Optional[dict[str, Any]] = None,
    analyzer: Optional[Analyzer] = None,
) -> BacktestResult:
    """驱动逐交易日模拟回测，返回 :class:`BacktestResult`。

    :param records_by_code: 代码 -> 行情记录列表（切片在调用本函数前或内部完成）。
    :param strategy: 策略实例（``select`` / ``rank``）。
    :param screening: 评分过滤配置段。
    :param backtest_cfg: 回测参数（现金、费率、滑点、仓位上限、成交规则等）。
    :param book: 可选持仓簿，用于初始持仓种子；``None`` 时不注入。
    :param engine_params: 引擎参数透传字典。
    :param analyzer: 可注入分析器；默认延迟导入缠论引擎。
    """
    cfg = dict(backtest_cfg or {})
    initial_cash = float(cfg.get("initial_cash", 1_000_000.0))
    commission_rate = float(cfg.get("commission_rate", 0.0))
    stamp_tax_rate = float(cfg.get("stamp_tax_rate", 0.0))
    slippage_rate = float(cfg.get("slippage_rate", 0.0))
    max_position_per_stock = float(cfg.get("max_position_per_stock", 0.2))
    max_holdings = int(cfg.get("max_holdings", 10))
    fill_rule = str(cfg.get("fill_rule", "next_open"))
    begin_date = cfg.get("begin_date")
    end_date = cfg.get("end_date")

    analyzer = analyzer or _default_analyzer
    engine_params = engine_params or {}

    # 引擎调用前按 end_date 切片：剔除未来数据。
    sliced: dict[str, list[dict[str, Any]]] = {}
    all_days: set[str] = set()
    for code, records in (records_by_code or {}).items():
        rows = slice_records(records, end_date)
        sliced[code] = rows
        for record in rows:
            day = _record_date(record)
            if day:
                all_days.add(day)

    days = sorted(
        day for day in all_days if not begin_date or day >= str(begin_date)[:10]
    )

    broker = Broker(initial_cash, commission_rate, stamp_tax_rate, slippage_rate)
    _seed_positions(broker, cfg.get("starting_holding") or [], book, days[0] if days else "")

    errors: list[dict[str, Any]] = []
    equity_curve: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []

    for day in days:
        day_records = {code: _record_on(rows, day) for code, rows in sliced.items()}
        close_prices = {
            code: float(record["close"])
            for code, record in day_records.items()
            if record and record.get("close") is not None
        }

        # 1. 结算上一信号日挂出的待成交委托（次日开盘 / 次日收盘）。
        still_pending: list[dict[str, Any]] = []
        for order in pending:
            code = order["code"]
            record = day_records.get(code)
            if record is None:
                still_pending.append(order)
                continue
            price = float(record["open"]) if fill_rule == "next_open" else float(record["close"])
            if order["side"] == "buy":
                if len(broker.holdings) >= max_holdings:
                    continue
                budget = min(broker.cash, max_position_per_stock * initial_cash)
                shares = int(budget / (price * (1 + slippage_rate) * (1 + commission_rate)))
                broker.buy(code, day, price, shares)
            else:
                broker.sell(code, day, price)
        pending = still_pending

        # 2. 当日切片（date <= day）上运行分析器；候选经策略 select / rank。
        results: list[Any] = []
        for code, rows in sliced.items():
            day_rows = [record for record in rows if _record_date(record) <= day]
            if not day_rows:
                continue
            try:
                result = analyzer(day_rows, engine_params)
                if not getattr(result, "code", ""):
                    result.code = code
                results.append(result)
            except Exception as exc:  # 单只失败不中断回测
                errors.append({"code": code, "error": f"{type(exc).__name__}: {exc}"})

        candidates = strategy.select(results, screening)
        ranked = strategy.rank(candidates, int(screening.get("max_results", 20)))

        held = set(broker.holdings)
        buys: list[Any] = []
        sells: list[Any] = []
        for candidate in ranked:
            if candidate.direction == "buy" and candidate.verdict == "buy" and candidate.code not in held:
                buys.append(candidate)
            elif candidate.direction == "sell" and candidate.verdict == "sell" and candidate.code in held:
                sells.append(candidate)

        for candidate in sells:
            pending.append({"code": candidate.code, "side": "sell", "candidate": candidate, "signal_dt": day})
        for candidate in buys:
            pending.append({"code": candidate.code, "side": "buy", "candidate": candidate, "signal_dt": day})

        equity = broker.equity(close_prices)
        equity_curve.append(
            {
                "date": day,
                "equity": round(equity, 4),
                "cash": round(broker.cash, 4),
                "holdings": len(broker.holdings),
            }
        )

    sell_trades = [trade for trade in broker.trades if trade["side"] == "sell"]
    stats = compute_stats(sell_trades, [row["equity"] for row in equity_curve], initial_cash)
    config_summary = {
        "strategy": getattr(strategy, "name", "default"),
        "fill_rule": fill_rule,
        "initial_cash": initial_cash,
        "commission_rate": commission_rate,
        "stamp_tax_rate": stamp_tax_rate,
        "slippage_rate": slippage_rate,
        "max_position_per_stock": max_position_per_stock,
        "max_holdings": max_holdings,
        "begin_date": begin_date,
        "end_date": end_date,
        "benchmark_code": cfg.get("benchmark_code"),
    }
    return BacktestResult(
        trades=broker.trades,
        equity_curve=equity_curve,
        stats=stats,
        config_summary=config_summary,
        errors=errors,
    )
