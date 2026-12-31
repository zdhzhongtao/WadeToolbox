# 模拟盘最小闭环（历史/仿真研究）

> **免责声明**：本模块仅用于**历史回放与仿真研究**，不连接任何券商交易接口、**不会自动下单、不构成任何投资建议、不承诺收益**。所有成交、持仓、净值与费用均为本地规则模拟结果，与真实市场存在滑点、流动性、涨跌停、复权、停牌、退市、费率与成交概率等差异。

第二阶段在第一阶段严格回测引擎（`src/chanlunascan/strategy_lab/`）之上，新增可持久化的模拟盘任务生命周期、订单/成交/持仓/现金/净值账本、幂等重跑与断点续跑、清理审计、CLI 与 HTTP API、单文件 dashboard 入口和多任务对比报表。

- 包：`src/chanlunascan/paper_trading/`
- 表结构：`schema/migrations/paper_trading_schema.sql`（幂等迁移，启动时自动执行）
- 适配层：`src/chanlunascan/strategy_lab/adapter.py`（`BacktestRequest/BacktestResult/run_backtest/PaperRecordBundle`）

## 1. 运行时数据库（绝不写行情库）

默认运行时库在仓库外：

```
~/.local/share/wadetoolbox/paper-trading/paper.db
```

覆盖优先级：

1. CLI `--db PATH`；
2. 环境变量 `PAPER_TRADING_DB`；
3. 上述默认路径。

仓库内联调试可用 `cli/tools/ChanlunScanner/.runtime/paper.db`（`.runtime/` 已在 `.gitignore` 忽略）。

安全保护：

- 连接以普通读写方式打开**运行时库**；当目标路径被识别为原始行情库（`market_archive.sqlite` 及其 wal/shm）时直接拒绝，避免误写 2.33GB 只读行情库。
- 真实行情只读访问统一使用 `file:<path>?mode=ro`（见流式读取器），本模块没有任何对行情库的写语句。
- 本轮**不创建生产数据库**；测试与冒烟全部使用临时 SQLite（`tempfile`）。

## 2. 任务与口径

创建任务时持久化：名称、策略版本快照（`strategies`/`strategy_versions`）、股票池（`job_universe`）、初始资金、最大持仓、目标权重、整数手、费用/滑点/涨跌停/流动性/T+1 等参数（`job_parameters`）。

默认费用与成交口径（来自严格引擎，可在适配层调整）：

- 佣金：买卖各 `0.00025`，单笔最低 5 元；
- 印花税：卖出 `0.0005`；
- 滑点：`0.0005`；
- 流动性：20 日平均成交额阈值 `2e7`（元，代理口径见下）；
- 换手上限 `30%`；
- 整数手 100 股；
- 涨跌停近似：主板 ±9.8%、创业板/科创板 ±19.8%、北交所 ±29.8%、ST ±4.9%（含容差）；
- T+1：信号在收盘产生，下一交易日开盘尝试成交；买入当日不可卖。

> 成交额代理口径：新浪源（`adjustment_type='2'`）无 `amount/turnover_rate/avg_price`，读取器与引擎在成交额缺失时用 `volume * close` 代理并标记 `proxy_volume_price`，**不等同真实成交额**；Wind 源（`adjustment_type='0'`）提供 `amount`。

## 3. CLI

在工程根目录 `cli/tools/ChanlunScanner/` 执行：

```bash
PYTHONPATH=src python -m chanlunascan.paper_trading <command> [options]
```

| 命令 | 作用 |
|---|---|
| `create` | 创建任务（名称、股票池、资金、仓位、费用等） |
| `list` | 列出未删除任务 |
| `show --job ID` | 任务详情：参数、订单、成交、持仓、净值、运行记录 |
| `run --job ID [--start --end --days --codes]` | 运行/重跑窗口（默认合成数据），幂等去重 |
| `pause` / `stop` / `resume` | 暂停 / 停止 / 续跑 |
| `cleanup-preview` | 清理预览（不执行删除） |
| `cleanup-soft` | 软删除（置 `deleted_at`，行保留） |
| `cleanup-hard` | 物理删除派生数据（需 `--confirm-delete` 精确等于任务名或 `DELETE`） |
| `report --job ID [--job ID ...]` | 生成多任务对比报表 CSV/Markdown/HTML |
| `stream ...` | 流式批处理冒烟/离线扫描（见 `STREAMING_SMOKE.md`） |

示例（合成数据，不连真实库/网络）：

```bash
export PAPER_TRADING_DB=/tmp/paper_demo.db
python -m chanlunascan.paper_trading create \
  --name demo --codes 600000,600001,600002 --cash 1000000 \
  --start 2024-01-02 --end 2024-12-31
python -m chanlunascan.paper_trading run --job <JOB_ID> --days 120
python -m chanlunascan.paper_trading show --job <JOB_ID>
python -m chanlunascan.paper_trading report --job <JOB_ID>
```

## 4. HTTP API

服务复用现有 Web 鉴权（会话 Cookie，未登录返回 401）。路由前缀 `/api/paper`：

- `GET  /api/paper/jobs`：任务列表；
- `GET  /api/paper/jobs/<id>`：任务详情（订单/成交/持仓/净值/运行）；
- `GET  /api/paper/jobs/<id>/report`：单任务报表指标与文件路径；
- `GET  /api/paper/audit?limit=50`：清理审计；
- `POST /api/paper/jobs`：创建任务；
- `POST /api/paper/jobs/<id>/run`：运行窗口（默认合成数据，`days` 可控）；
- `POST /api/paper/jobs/<id>/resume`：续跑；
- `POST /api/paper/jobs/<id>/pause|stop`：暂停/停止；
- `POST /api/paper/jobs/<id>/cleanup-preview`：清理预览；
- `POST /api/paper/jobs/<id>/soft-delete`：软删除；
- `POST /api/paper/jobs/<id>/hard-delete`：物理删除（body 需 `confirm_text` 精确匹配）；
- `POST /api/paper/report`：多任务对比（body `{"job_ids": [...]}`）。

响应统一为 `{"ok": true, "data": ...}` / `{"ok": false, "error": ...}`。测试见 `tests/test_paper_api.py`（真实 HTTPServer + 临时 SQLite + 合成数据）。

## 5. Web 前端

现有单文件 dashboard（`web/static/index.html`）新增「模拟盘」标签页：

- 顶部黄色免责声明；
- 创建任务表单（名称、股票池、初始资金、起止日期）；
- 任务列表、状态与关键指标；
- 任务详情：订单、成交、持仓、净值；
- 运行/暂停/停止/续跑/报表/清理确认操作；
- 清理需二次确认，物理删除要求精确输入任务名。

未引入任何需联网安装的新前端框架，全部使用现有原生 JS/CSS。

## 6. 报表

`report` 命令（或 API）在运行时库同级 `reports/` 目录（可用 `--report-dir` 覆盖）生成：

- `paper_summary_<ts>.csv`：多任务汇总（期末权益、总收益、年化、最大回撤、夏普、成交数、配对数、胜率、费用、拒单）；
- `paper_equity_<ts>.csv`：逐任务净值序列；
- `paper_compare_<ts>.md`；
- `paper_compare_<ts>.html`（含免责声明）；
- 同时维护 `paper_compare_latest.csv/.md/.html` 软链指向最新一次结果。

```bash
python -m chanlunascan.paper_trading report --job <ID1> --job <ID2>
```

## 7. 幂等、断点与清理语义

- **幂等键**：订单/成交/现金流水/信号事件/净值均使用确定性 UUID 与 `idempotency_key`，写入用 `INSERT OR IGNORE` / `ON CONFLICT DO UPDATE`；同一交易日、同一信号重复运行不会重复成交或重复记账。
- **现金账本**：`cash_ledger` 按初始资金 + 已有流水累计回填 `balance_after`；未平仓买入腿也补写订单/成交/现金流水，保证流水连续。
- **断点（当前为窗口级）**：`job_runs` 记录 `trade_date` 水位、`lock_token`、成功/失败计数与 `retry_of_run_id`；`resume` 读取水位并以整段窗口幂等重算去重。
- **失败隔离**：单代码/单日异常被捕获并记录到 `job_runs`/错误列表，不中断整批。
- **清理保护**：
  - 默认软删除：仅置 `paper_jobs.deleted_at`，订单/成交/持仓/净值/审计全部保留；
  - 物理删除：必须 `confirm_text` 精确等于任务名（或大写 `DELETE`），按外键顺序删除派生表；**保留 `job_runs`**（其 `job_id` 按 schema `ON DELETE SET NULL` 置空），并向 `cleanup_audit` 写入 `scope=job_hard_delete`、操作人、时间、删除计数；
  - 清理只作用于指定 paper job 的任务库记录，**禁止删除原始行情库、备份、源码或其他任务**；运行时连接层直接拒绝行情库路径。

## 8. 已知未完成项（不夸大）

1. **不是真逐日状态机/挂单恢复**：当前 `resume` 是“窗口水位 + 整段幂等重算”，`DailyEngine.advance_day` 仍为 `NotImplementedError` 占位；尚未实现从某一交易日收盘后的真实持仓/挂单/资金状态逐日推进与次日挂单恢复。要支持中途崩溃后精确续跑，需补齐逐日推进与挂单/成交状态恢复。
2. **T+1 可卖数量未独立跟踪**：`positions.available_shares` 当前保守写 0（未区分“当日买入冻结”与“历史可卖”），因此卖出可卖数量校验偏保守；需引入持仓批次/冻结字段。
3. **费用与现金为近似口径**：未平仓买入腿的费用在适配层补写；逐笔费用四舍五入后，现金流水末值与权益现金可能存在分级分位的小额差异（合成冒烟实测约 0.28 元量级），非重复记账。
4. **成交模型简化**：当前为次日开盘价、按固定滑点/涨跌停/流动性/整数手规则的近似成交；未建模部分成交、撤单、盘口深度、冲击成本、分红送转/配股等公司行动。
5. **行情接入**：CLI `run` 默认合成数据；`--real-sqlite` 入口已预留但完整“只读 SQLite → 严格引擎逐策略信号”的接线与复权/停牌/退市处理仍不完整。真实行情流式扫描见 `STREAMING_SMOKE.md`，那是轻量统计批处理，**不等同于全市场逐策略回测**。
6. **无实时行情推送/盘中估值/自动交易**：本模块仅历史/仿真，不提供实时下单能力。

## 9. 数据限制（不得伪造）

- 分钟线：`kline_agg` 中 `period=11/12`（分钟）行数为 0；本轮不生成任何虚构分钟数据。
- Wind 额度：2026-12-31 月度额度耗尽（状态见 `logs/wind_fetch_state.json`：771 pending / 25 failed）；历史已落库的 Wind 日K（`adjustment_type='0'`，5,178,915 行 / 4823 只）可离线使用。
- 新浪源（`adjustment_type='2'`，5,407,150 行 / 5584 只）不复权、无成交额/换手/均价，成交额为 `volume*close` 代理。
- 退市、停牌、公司行动、复权元数据不完整；跨源（Wind/新浪）同日双份数据必须按 `adjustment_type` 过滤，否则重复计数。
- 原始只读行情库：`/home/user/Doubao/chats/38457040031163906/work/data-archive/db/market_archive.sqlite`（约 2.33GB，sha256 见 `docs/strategy-backtest/DATA_AND_REPRODUCTION.md`）；禁止写入、删除或移动。
