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
from bt.metrics import equity_metrics, annual_returns

cfg = Config.load()
panel = load_panel(cfg, smoke=False)
for k in list(panel.series):
    panel.series[k] = add_liquidity(panel.series[k], cfg.liquidity)
lookup = master_lookup(panel)
bench = build_internal_benchmark(panel, cfg.liquidity)
bars, idx_of = build_market_index(panel)
print("codes", len(panel.codes()), "dates", len(panel.dates))

evs=[]
for c in panel.codes():
    df=panel.get(c)
    if df is None or len(df)<60: continue
    ev,_=run_strategy("ema",df,{"fast":12,"slow":26,"use_sma":False})
    if not ev.empty:
        ev["code"]=c; evs.append(ev)
events=pd.concat(evs,ignore_index=True)
print("events",len(events))
risk=dict(REGISTRY["ema"]["risk"])
for seg,(s,e) in {"train":("2022-06-08","2024-12-31"),"oos":("2025-01-01","2026-12-30")}.items():
    res=run_portfolio(panel,bars,idx_of,events,risk,cfg.costs["base"],
                      cfg.portfolio,cfg.liquidity,lookup,start=s,end=e,
                      strategy_name="ema",scenario="base")
    eq,tr=res["equity"],res["trades"]
    m=equity_metrics(eq,tr,1e7,f"ema/{seg}")
    print(f"\n== {seg} days={m['n_days']} final={m['final_equity']:.0f} "
          f"tot={m['total_return']:.3f} ann={m['annual_return']:.3f} "
          f"dd={m['max_drawdown']:.3f} n={m['n_trades']} win={m['win_rate']:.3f}")
    print(" cash min",eq.cash.min(),"eq min",eq.equity.min(),
          "maxexp",eq.gross_exposure.max(),"avgpos",eq.n_positions.mean())
    print(" trades mean ret",tr.return_pct.mean(),"median",tr.return_pct.median(),
          "sumnet",tr.net_pnl.sum())
    ann=annual_returns(eq)
    print(ann.to_string(index=False))
    # worst drawdown window
    dd=eq.equity/eq.equity.cummax()-1
    ti=dd.idxmin()
    print(" DD trough",eq.date.iloc[ti],"eq",round(float(eq.equity.iloc[ti]),0))
