# A 股日 K 策略回测与保守缠论事件研究框架

可复现的本地回测工程。**仅用于量化研究，不构成投资建议；不自动下单、不联网、不写源 SQLite、不执行 git push。**

## 1. 快速开始

```bash
cd /home/user/Doubao/chats/38457040031163906/work/backtest

# 小样本 smoke test（默认 150 只、2024-01-01 起，结果在 artifacts/results/smoke）
python run_all.py --smoke

# 全量（数据面板就绪后；结果在 artifacts/results）
python run_all.py --full
python run_all.py --full --no-grid          # 跳过缠论参数网格
python run_all.py --full --strategies ema,macd
```

入口 `run_all.py` 同时把 `bt/`、`run_all.py`、`requirements.txt`、`README.md`、`config.json`
同步到 `artifacts/strategy-backtest-20261231/scripts/`。

## 2. 数据

- 优先读数据代理面板：`artifacts/.../data/panel_wind_consistent.pkl`（及可选 `panel_sina_raw.pkl`）。
- 面板缺失时，以 **只读 URI** 访问源库
  `work/data-archive/db/market_archive.sqlite` 的 `kline_agg` / `stock_master`。
- Wind 前复权 `adjustment_type='0'`（amount/turnover/avg_price 基本齐全）为主口径；
  Sina 不复权 `'2'` 三字段为 NULL，仅在显式启用时以 `volume*close` 代理流动性并标记
  `proxy_volume_price`。同一代码不同复权口径分成独立序列，**禁止跨口径拼接**。
- smoke 仅取成交额/行数靠前的少量代码与近 2 年数据，**数字不得外推为全量结论**。

## 3. 统一回测口径

- 信号 T 日收盘生成，T+1 开盘成交；无行情/开盘涨停不可买、开盘跌停不可卖均记录原因。
  涨跌停为相对前收的**近似阈值**（主板≈9.8%、创业板/科创板≈19.8%、北交所≈29.8%、
  ST≈4.9%，容差 0.1pct），非精确涨跌停，未建模历史规则变更。
- 默认费用：买佣金 0.025%、卖佣金 0.025%+印花税 0.05%、双边滑点 0.05%、最小佣金 5 元
  （可设 0）。另跑低成本（0.01%/0.05%/0.02%）与零成本情景。
- 组合：初始 1000 万、最多 20 仓、单票目标 5% 权益、100 股整数手、不杠杆不做空；
  **事件驱动**（入场分配、出场清仓），持仓期间不按漂移强制再平衡。
- 流动性：近 20 日平均成交额≥2000 万、换手率异常（>30%，百分数口径）否决；Sina 缺失字段不按 0 处理，改用 `volume*close` 代理并标记 `proxy_volume_price`。
- 样本：训练/选参 2022-06-08~2024-12-31；样本外 2025-01-01~2026-12-30。
  参数只能训练段选择或使用固定常见值，样本外不调参。

## 4. 策略

| 名称 | 规则 | 风控 |
|---|---|---|
| `ema12_26` / `sma20_60` | 金叉入场、死叉出场 | 无硬止损/超时（明确承担趋势反转回撤） |
| `macd12_26_9` | DIF 上穿 DEA 且红柱入场；死叉或柱体转负出场 | 无硬止损 |
| `donchian20_10` | 突破前 20 日高点入场；破前 10 日低点/10% 移动止盈/60 日超时 | 移动止盈+超时 |
| `rsi14_revert` | RSI<30 后回升上穿 30 入场；RSI≥50 或 +10% 止盈/-7% 止损/20 日超时 | 固定止盈止损 |
| `pullback_ma60_20` | MA60 上行+回踩 MA20±2%+缩量(<70% 20 日均量)；破 MA60/均线下拐/-8% 止损/30 日超时 | 止损+超时 |

## 5. 缠论专项

- 复用 `work/scanner/cli/tools/ChanlunScanner/src/chanlunascan/chanlun/`
  （`engine.analyze` 等），未修改原引擎；加载路径见 `bt/chanlun.py`。
- `buy1/sell1` 的 `bar_index/dt` 是背驰笔端点，必须等**反向笔形成**；
  `buy2/sell2` 以回调/反弹笔终点分型确认为准。
- **确认日采用滚动前缀重算（因果口径，默认）**：对每个端点，仅用截至该日的数据跑
  合并/分型/笔结构（`causal_confirm=true`），二分查找“首次可确认日”，
  组合在确认次日开盘成交。原因：笔可能延伸/重绘，最终全量结构的几何确认日
  往往晚于实时首次确认日；几何日同时保留在 `geom_confirm_date` 作对照，
  端点日 `endpoint_date` 用于滞后统计。禁止在端点日按未来信息成交。
  已用 `tests/test_chanlun_confirm.py` 做“确认日当日已确认、前一交易日未确认”校验。
- 事件研究主口径：确认日收盘→未来 1/5/10/20/60 日收盘；附确认次日开盘→第 N 日收盘。
  对比同日期同市场合格标的等权远期收益。
- 参数网格：`stroke_min_merged_bars∈{3,4,5}` × `divergence_lookback∈{1,2,3}` ×
  `pivot_min_strokes∈{3,4}`；默认在固定随机分层子集（SH/SZ/BJ）上运行，
  覆盖范围写入 `chanlun_grid_meta.json`，**不冒充全市场网格**。
- 结论三选一：值得继续实验 / 需改进后再评估 / 不建议作为主策略；判定规则与全部证据
  见 `strategy_report.md/html`。

## 6. 产物

`artifacts/strategy-backtest-20261231/` 下：

- `results/`：`strategy_metrics.csv`、`daily_equity.csv`、`daily_returns.csv`、
  `trades.csv`、`annual_returns.csv`、`market_breakdown.csv`、`drawdowns.csv`、
  `order_rejects.csv`、`chanlun_events.csv`、`chanlun_event_stats.csv`、
  `chanlun_confirmation_lag.csv`、`chanlun_param_grid.csv` 等；smoke 结果在 `results/smoke/`。
- `charts/`：净值、回撤、年度收益、指标对比、缠论远期收益分布 PNG。
- `strategy_report.md` / `strategy_report.html`（HTML 内嵌图表，可离线打开）。
- `logs/`：运行日志；`scripts/`：同步后的可复现脚本。

## 7. 已知局限

无真实指数/退市/涨跌停/停牌/公司事件标志；涨跌停为近似；印花税历史税率未逐日建模；
样本仅约 4.5 年；Sina 流动性为代理；不构成投资建议。
