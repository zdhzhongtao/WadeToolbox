# ChanlunScanner 缠论扫描与本地模拟研究工具

基于本地行情库的技术分析候选扫描、夜间报告、规则模拟盘、策略版本、个股适配评分和离线 Web 后台。

> **边界**：所有信号、成交、净值、评分和报告均为本地技术研究结果，不构成投资建议、买卖指令或收益承诺；不接入券商、不自动下单。

当前状态（2027-01-01 11:12 核验）：日 K `11,229,602` 行 / `5,596` 只，最新交易日 `2026-12-30`；Wind 状态为 `ok=5593 / failed=25 / pending=0`，`wind-fill-wave-34` 已成功入库 5,822,452 条 K 线且导入错误为 0；`kline_agg(period='3')=0`、Scanner 分钟生产库尚未导入全市场 5m。当前迁移代码为 schema v5、17 张表（旧性能库仍为 v1/14 表，复跑前需备份迁移）；全量测试为 **484 passed in 46.88s**。已新增滚动稳健性门槛/参数衰减检查、浏览器 E2E 冒烟脚本、模拟盘并发迁移保护、权威主数据快照校验和行情库备份脚本；详见 [`STATUS.md`](STATUS.md)。

## 1. 快速开始

要求 Python 3.11+（开发验证使用 3.12），仅使用标准库。

```bash
cd cli/tools/ChanlunScanner

# 查看标的池
PYTHONPATH=src python3 -m chanlunascan.cli list-pool

# 数据质量摘要
PYTHONPATH=src python3 -m chanlunascan.cli data-quality \
  --db /path/to/market_archive.sqlite --summary

# 启动离线 Web 后台（默认 127.0.0.1:8765）
PYTHONPATH=src python3 -m chanlunascan.cli web --host 127.0.0.1 --port 8765
```

Windows 可使用 `chanlunascan.cmd`，Linux/macOS 可使用 `./chanlunascan.sh`；它们会处理本地路径和 `PYTHONPATH`。

测试必须把 `tests/` 加入路径，否则遗留测试中的 `import _path` 可能无法收集：

```bash
PYTHONPATH=src:tests python3 -m pytest -q
```

## 2. 当前能力

- **日 K 扫描**：本地 SQLite 行情读取、缠论结构与买卖点候选、评分排序、台账幂等、信号失效标记和 JSON/CSV/HTML/Markdown 报告。
- **夜间任务**：交易日闸门、质量检查、日 K 扫描、可用分钟聚合、台账写入、报告归档、runstate/锁/心跳和可选 webhook；无分钟数据时自动降级，不补造行情。
- **分钟聚合**：Wind `period=3` JSON 可通过 `import-minutes` 幂等写入 `kline_min`，再聚合为 15m/30m/60m；交易时段分桶，缺槽不补造。
- **模拟盘**：任务、股票池、参数版本、信号、订单、成交、资金、持仓、净值、事件和日志；逐日引擎支持 T+1、费用、滑点、涨跌停/流动性等待、止损、移动止盈、固定止盈、最大持有天数和断点恢复。
- **策略与适配**：内置 `strict-lab/ema/macd/donchian/rsi/pullback`，策略参数按指纹形成不可变版本；提供策略排行榜、规则版个股适配评分、离线参数网格/训练-样本外评估/滚动 Walk-forward（连续组合口径、稳健性门槛、参数衰减检查）和 Web/CLI/API 入口。
- **Web 后台**：K 线与信号、任务运行/续跑/停止、策略版本、适配评分、日志、记录分页、净值和报表查看；后台总览聚合 Job、数据质量和 Walk-forward 门禁；另附本机 Chromium E2E 冒烟脚本。
- **数据运维**：宇宙快照、周/月派生聚合、SQLite 在线备份脚本与 manifest、业务库 CSV/JSONL/SQL dump 导出和恢复测试；支持可选权威主数据 CSV/JSON 快照解释滞后代码。

当前模拟成交是可审计的规则近似，不是真实成交；全市场历史样例曾为负收益，不能据此宣称存在“最优策略”。

## 3. 数据与存储

- 只读行情库默认由 `data.sqlite_path` 或 `--db` 指定；本机当前路径为：

  ```text
  /home/user/.doubao/agent_mode/workspace/data/market/data-archive/db/market_archive.sqlite
  ```

- 行情主表为 `kline_agg`；Wind 前复权和新浪不复权数据通过 `adjustment_type` 区分，读取时按来源和 `fetched_at` 去重。
- 模拟盘库默认在仓库外：

  ```text
  ~/.local/share/wadetoolbox/paper-trading/paper.db
  ```

  可用 `--db` 或 `PAPER_TRADING_DB` 覆盖。业务库不得指向行情库。
- 大型数据库、CSV、HTML/Markdown 报告和夜间运行状态不入库；仓库只保留脚本、schema、迁移、配置、清单、源码和测试。

详细表结构、外部数据目录、报告位置和清理规则见 [`docs/DATA_AND_STORAGE.md`](docs/DATA_AND_STORAGE.md)。

## 4. 每日运行

外部调度平台可在工作日 17:30 触发 nightly；仓库本身不注册系统 cron。手动运行：

```bash
PYTHONPATH=src python3 -m chanlunascan.cli nightly \
  --config .scratch/nightly/full_config.json
```

nightly 只做本地计算和报告；仓库内 CLI 不联网、不直连 Wind。每日增量日 K 需由授权代理侧导出后，通过 `data_archive/scripts/ingest_wind_export.py` 幂等入库；5m JSON 则用 Scanner 的 `import-minutes` 写入分钟引擎表，详见 [`docs/DAILY_RUNBOOK.md`](docs/DAILY_RUNBOOK.md)。

nightly 入口默认启用交易日闸门：周末、`holidays.dates` 命中的休市日，或本地交易所日历文件中的休市日会记录为 `skipped` 并写入 `nightly_<日期>.skipped.json`，不会跑扫描、写信号台账或生成误导性的新信号日报；任务心跳和运行台账仍保留。手动补跑可显式绕过：

```bash
PYTHONPATH=src python3 -m chanlunascan.cli nightly \
  --config .scratch/nightly/full_config.json \
  --force
# 等价别名：--ignore-trading-calendar
```

节假日配置支持内联日期、交易所调休开市日 `workdays`，以及 JSON/CSV 离线日历缓存 `holidays.calendar_file`。注意：国务院行政调休的周末上班日不等于 A 股开市日；只有交易所公告明确开市时才写入 `workdays`。日历文件或日期配置无法解析时，默认 `holidays.on_error="fail_closed"`，定时任务按 `calendar_unavailable` 跳过；如确认要在日历故障时按周末规则和已解析日期继续，可设为 `warn_run`，但运行结果会保留警告。

完整盘后核验、Wind 导入、分钟聚合、备份、业务库导出和明天恢复顺序见 [`docs/DAILY_RUNBOOK.md`](docs/DAILY_RUNBOOK.md)。

## 5. 策略、模拟盘与后台

```bash
PAPER_CLI="PYTHONPATH=src python3 -m chanlunascan.paper_trading.cli"

$PAPER_CLI --db "$PAPER_DB" list
$PAPER_CLI --db "$PAPER_DB" strategies --include-disabled
$PAPER_CLI --db "$PAPER_DB" fit-score --market-db "$MARKET_DB" --strategy ema --limit-codes 50
$PAPER_CLI --db "$PAPER_DB" report --job <JOB_ID>

# 离线参数网格 + 训练/样本外评估（只读本地日 K，不联网、不写行情库）
PYTHONPATH=src python3 -m chanlunascan.strategy_lab \
  --market-db "$MARKET_DB" \
  --codes 600519.SH,000858.SZ \
  --strategy ema \
  --train-end 2026-09-30 \
  --oos-start 2026-10-01 \
  --grid '{"fast":[5,10,20],"slow":[20,40,60]}' \
  --out-dir .scratch/optimization/ema-example
```

参数搜索默认要求最小训练天数/成交数；样本不足、无成交或负收益候选会保留在 CSV 中并标记为不可选，选优只使用训练段，样本外指标仅用于独立验证。结果是历史研究，不代表未来收益或自动下单建议。

滚动 Walk-forward 可把单一固定切分替换为多个“训练窗选参、紧随样本外窗评估”的折：

```bash
PYTHONPATH=src python3 -m chanlunascan.strategy_lab \
  --market-db "$MARKET_DB" \
  --limit-codes 10 \
  --strategy ema \
  --walk-forward \
  --train-window-days 252 \
  --oos-window-days 63 \
  --out-dir .scratch/optimization/walkforward-ema-example
```

输出 `walk_forward_folds.csv`、`walk_forward_candidates.csv`、`walk_forward_summary.json`；连续模式还会输出 `walk_forward_equity_curve.csv` 和 `walk_forward_trades.csv`。默认 `--continuous-portfolio` 要求 OOS 区间不重叠（步长不小于 OOS 窗口），并沿时间顺序结转现金、持仓、未成交挂单、费用和净值；训练窗仍只用于选参，不把历史训练期末状态回灌到实时 OOS。加 `--no-continuous-portfolio` 可回到各折独立资金几何复利近似，该结果只用于观察参数稳定性，不是连续组合净值。

Web 后台提供任务创建、运行/续跑/暂停/停止、策略版本保存、个股评分、日志过滤、报表查看和“后台总览”；总览聚合最近 Job 耗时/错误/成交拒单、全局行情质量原因，以及本地产物目录中的最新 Walk-forward 摘要和稳健性门禁。HTTP 级测试覆盖 API；`scripts/e2e_paper_dashboard.py` 可在本机 Chromium 执行登录、建任务、刷新总览的浏览器冒烟。

## 6. 数据库导出与迁移

- 业务库 schema 定义：[`schema/migrations/paper_trading_schema.sql`](schema/migrations/paper_trading_schema.sql)；启动时幂等迁移到当前 v5。
- 业务库导出：

  ```bash
  PYTHONPATH=src python3 -m chanlunascan.paper_trading.cli \
    --db "$PAPER_DB" export-db \
    --out-dir <export-dir> \
    --formats csv,jsonl,sql
  ```

- 行情库在线备份：

  ```bash
  PYTHONPATH=src python3 -m chanlunascan.cli backup \
    --source "$MARKET_DB" \
    --target-dir <backup-dir> \
    --label daily
  ```

已在 2027-01-01 对约 2.33GiB 行情库执行在线备份、`quick_check` 和行数核对；备份位于仓库外 `data/market/data-archive/backups/`。旧全市场性能业务库仍需在迁移前单独备份并做恢复演练。

## 7. 已知阻塞

1. 全市场 5m 批量导出、生产分钟库写入、额度/限流观测和每日增量自动抓取尚未闭环；`import-minutes` 只解决本地 JSON 幂等导入与聚合，不代表全市场分钟数据已恢复。
2. 权威停牌、退市、ST、板块、上市日、复权因子、分红送转和公司事件仍需外部数据源；当前支持可选快照校验/匹配，未提供快照时不会自动定性。
3. 真实涨跌停封单、成交概率、冲击成本和历史规则变更未精确建模。
4. 主流策略的全市场流式增量性能、个股历史表现适配和寻优结果一键采用仍需复跑/建设；Walk-forward 已支持连续组合、稳定性阈值和衰减检查，但重叠 OOS 与训练窗状态回灌仍有明确口径限制。
5. 配置入库、真实告警 webhook、异地备份、容器/systemd 部署、SSE/WS 实时进度和完整策略编辑体验待完成；浏览器 E2E 目前是核心路径冒烟，不是全量交互回归。

## 8. 后续迭代

按“数据闭环 → 全市场性能与模拟收敛 → 策略优选 → 后台体验 → 运维部署 → 数据质量”的顺序推进；每项的依赖、验收标准和预计产出见 [`ROADMAP.md`](ROADMAP.md)。

## 9. 文档

- [当前状态](STATUS.md)
- [后续迭代规划](ROADMAP.md)
- [每日运行手册](docs/DAILY_RUNBOOK.md)
- [数据、存储与迁移](docs/DATA_AND_STORAGE.md)
- [缠论规则口径](docs/CHANLUN_RULES.md)
- [风险与限制](docs/RISK_AND_LIMITS.md)
- [历史详细开发记录](docs/archive/DEV_STATUS_20261231.md)
- [历史策略/模拟盘交付报告](docs/strategy-backtest/)
