import sys, logging, warnings
warnings.filterwarnings("ignore")
logging.basicConfig(level=logging.ERROR)
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import numpy as np, pandas as pd
from bt.config import Config
from bt.data import load_panel, add_liquidity, build_internal_benchmark, master_lookup
from bt.engine import run_portfolio, build_market_index
from bt.strategies import REGISTRY, run_strategy
from bt.metrics import equity_metrics

cfg = Config.load()
panel = load_panel(cfg, smoke=False)
codes = panel.codes()[:400]
keep = {(c, panel.primary_adj) for c in codes}
panel.series = {k: v for k, v in panel.series.items() if k in keep}
panel.dates = sorted({d for df in panel.series.values() for d in df.index})
print("codes", len(codes), "dates", len(panel.dates), panel.dates[0], panel.dates[-1])
for k in list(panel.series):
    panel.series[k] = add_liquidity(panel.series[k], cfg.liquidity)
lookup = master_lookup(panel)
bench = build_internal_benchmark(panel, cfg.liquidity)
bars, idx_of = build_market_index(panel)

# price sanity
bad = []
for c in codes[:50]:
    d = panel.get(c)
    if d is None: continue
    r = d["close"].pct_change()
    if (r.abs() > 0.5).any():
        bad.append((c, int((r.abs()>0.5).sum()), float(r.max()), float(r.min())))
print("big moves(>50%):", bad[:10])

evs = []
for c in codes:
    df = panel.get(c)
    if df is None or len(df) < 60: continue
    ev, _ = run_strategy("ema", df, {"fast":12,"slow":26,"use_sma":False})
    if not ev.empty:
        ev["code"]=c; evs.append(ev)
events = pd.concat(evs, ignore_index=True)
print("events", len(events), events["side"].value_counts().to_dict())

risk = dict(REGISTRY["ema"]["risk"])
res = run_portfolio(panel, bars, idx_of, events, risk, cfg.costs["base"],
                    cfg.portfolio, cfg.liquidity, lookup,
                    start="2022-06-08", end="2024-12-31",
                    strategy_name="ema", scenario="base")
eq, tr = res["equity"], res["trades"]
print("equity rows", len(eq), "first", eq.iloc[0].to_dict(), "last", eq.iloc[-1].to_dict())
print("min cash", eq["cash"].min(), "min equity", eq["equity"].min(),
      "max exposure", eq["gross_exposure"].max(), "max npos", eq["n_positions"].max())
m = equity_metrics(eq, tr, 1e7, "diag")
for k in ["final_equity","total_return","annual_return","max_drawdown","n_trades","win_rate"]:
    print("metric", k, m.get(k))
if not tr.empty:
    print("trade ret describe:\n", tr["return_pct"].describe())
    print("sum net_pnl", tr["net_pnl"].sum())
    print("worst5:\n", tr.nsmallest(5,"return_pct")[["code","entry_date","exit_date","entry_price","exit_price","return_pct","exit_reason"]].to_string(index=False))
    print("exit reasons", tr["exit_reason"].value_counts().to_dict())
print("outcomes", res["outcomes"])
