# 实施路线图（历史 M0–M6 规划）

> **历史归档说明**：本文是早期里程碑规划。M0–M6 中的部分事项已完成，部分方案（如 FastAPI、独立 `work/` 目录、APScheduler）未按原设想落地；当前优先级、验收标准和实际状态以 [`../../../ROADMAP.md`](../../../ROADMAP.md) 与 [`../../../STATUS.md`](../../../STATUS.md) 为准。

- 版本：2026-12-31
- 原则：**先打通“数据可信 → 信号可持久化 → 模拟盘可结算 → 页面可看 → 对比/清理/定时”的最小闭环**；每一步都可独立验收、可回滚、不修改现有源库与源码。
- 工作量估算为相对量级（S/M/L），未做详细工时承诺；建议每个里程碑单独建分支与测试（本审计不执行 git 操作）。
- 新代码统一放在 `work/paper_trading/`（见 `target_architecture.md` §8），通过 `sys.path` 复用 `work/backtest`、`work/scanner`。

---

## M0. 基线冻结与业务库初始化（S，0.5–1 天）

**目标**：锁定只读基线、初始化模拟盘库、建立测试与目录规范。

- 产出：
  - `work/paper_trading/db/paper.db`（由 `paper_trading_schema.sql` 幂等初始化）；
  - `app/db.py`（连接、WAL、外键、迁移版本表）；
  - 复用校验脚本 `architecture/scripts/validate_paper_schema.py`（已通过）；
  - 只读源库连接封装（强制 `mode=ro`，启动自检）。
- 验收：
  1. 全新临时库执行 DDL 成功，14 表/20 索引/2 视图存在；
  2. 外键 RESTRICT/CASCADE、唯一约束、清理顺序测试通过；
  3. 代码中不存在对 `market_archive.sqlite` 的写连接（测试扫描连接串/审计）；
  4. 源库 SHA256/行数在开发前后一致（可由 `export_archive.py` 备份对照）。
- 预计改动/新增文件：`paper_trading/app/db.py`、`paper_trading/scripts/init_db.py`、`tests/test_schema.py`、`requirements.txt`（fastapi/uvicorn/pydantic 等）。
- 风险：SQLite 版本差异（需 ≥3.35 支持 `ALTER`/视图语法；本机 Python 自带版本以实际为准，校验脚本已验证当前环境）。

---

## M1. 数据增量、宇宙状态与过滤（M，3–5 天）

**目标**：解决“定时增量、断点、备份、下架/停牌过滤”的数据底座；不追求补齐 Wind 全部额度缺口。

- 内容：
  1. 调度骨架：`scheduler/jobs.py`（APScheduler 或 cron 调用 CLI），交易日盘后串行执行：增量拉取（新浪兜底）→ 入库校验 → 缓存导出 → 宇宙快照；
  2. 任务锁与运行表：`job_runs` 写入、`lock_token`、心跳、失败重试、断点 `last_trade_date`（复用 `wind_fetch_helper.py` 的 flock 思路）；
  3. `universe_status` 日快照（新表，可放源库的**下游独立库**或 `paper.db`）：`active_flag/trade_status/list_date/board/industry/缺口代理/快照日`；
  4. 可交易性服务 `MarketDataService.is_tradable()` 与缺口三态（停牌/退市待确认/缺数）；
  5. 备份编排：源库 + 业务库分别 backup、保留 N 份、写 manifest（复用 `export_archive.py`）；
  6. 周/月 K 聚合（可选）：由日 K 聚合写入 `period=11/12`，标记派生来源。
- 验收：
  - 手工触发一次增量，幂等重跑不产生重复行，`ingest_batch/job_runs` 有成功记录；
  - 模拟 Wind 失败（断网/额度）时任务 `failed/partial` 且不阻塞其他任务，错误可在运行页查看；
  - 建任务时默认排除 `active_flag=0`；无行情日被标为停牌/缺口而非伪造 K 线；
  - 备份产物可独立恢复；备份记录含 SHA256 与行数；
  - 宇宙快照可回答“某日某代码是否在当前清单/是否有 bar”，并明确“不能识别历史退市”的文案。
- 预计文件：`data-archive/scripts/run_daily_pipeline.py`（新增编排，不改原脚本逻辑）、`paper_trading/app/market/universe.py`、`market_data.py`、`scheduler/*.py`、`tests/test_universe_filter.py`、`tests/test_idempotent_ingest.py`。
- 风险：
  - Wind 额度中断（771 pending）持续：以新浪+缺口标记兜底，页面展示覆盖率；
  - 无退市/停牌事件：本里程碑只做代理口径，完整历史退市需后续补数（公司事件/停牌日历）；
  - 调度环境（cron/systemd）在本机未验证，需部署时确认；项目内调度库可先默认关闭自动触发，仅提供手动 CLI。

---

## M2. 策略注册、参数版本与信号持久化（M，3–5 天）

**目标**：策略可配置、参数不可变、缠论信号按确认口径落库。

- 内容：
  1. 策略注册适配层：把 `work/backtest/bt/strategies` 与缠论 `bt/chanlun.py` 包成统一 `StrategyAdapter`，输出参数 Schema；
  2. `strategies/strategy_versions` 写入与版本列表 API；参数/费用/风控/引擎版本快照；
  3. 信号生成器：按任务宇宙+区间跑策略，写 `signal_events`，完整保留 `endpoint/fractal_confirm/turn_confirm/confirm/executable/confirm_mode`；
  4. 信号幂等（唯一键）、重跑不覆盖；未确认信号不进入挂单；
  5. 信号查询 API（按代码/日期/类型/可执行过滤）。
- 验收：
  - 同一参数版本重复生成信号，行数不变；改参数产生新版本而非覆盖；
  - 缠论一类点在反向笔确认前 `executable=0`，与 `bt/chanlun.py` 研究口径一致（可对 smoke 数据做快照对比）；
  - API 返回字段包含端点日与确认日，前端可区分；
  - 策略参数 Schema 校验失败有明确错误。
- 预计文件：`paper_trading/app/signals/`、`strategies/registry.py`、`api/routes_strategies.py`、`tests/test_signal_confirmation.py`、`tests/test_version_immutability.py`。
- 风险：全市场缠论计算耗时（现有 `run_all.py` 全量为分钟级以上），首期可按单股/小宇宙+异步任务执行；参数网格不进模拟盘主链路。

---

## M3. 模拟盘引擎与账户表（L，5–8 天）

**目标**：可启停、按日推进、状态持久化的事件驱动模拟撮合；这是与回测最大的差异点。

- 内容：
  1. 日终结算器 `run_day(job_id, date)`：
     - 开盘撮合待成交挂单（停牌/涨跌停/流动性/资金/手数，复用 `bt/engine.py` 规则与拒单 reason）；
     - 成交写 `fills`、更新 `positions/cash_ledger`；
     - 收盘盯市写 `equity_snapshots`（唯一 `job_id,trade_date` 幂等）；
     - 信号确认后生成次日 `orders`（幂等键）；
     - 更新任务 `last_trade_date/status` 与 `job_runs`；
  2. 任务状态机与启停/暂停/停止；启动时从断点恢复，不重复结算；
  3. 费用模型（佣金/最低佣金/印花税/滑点）、T+1 可用数量（`available_shares`）、整数手；
  4. 指标计算（复用 `bt/metrics.py`），输出统一指标 JSON；
  5. 单股/多股宇宙；手动建仓/入金（可选，明确为模拟操作）。
- 验收（必须有自动化测试）：
  - 构造含涨停开盘、跌停无法卖出、停牌、资金不足、流动性不足的小样本，成交/拒单与 `bt/engine.py` 口径一致；
  - 同一交易日重复执行结果不变（权益/持仓/成交无重复）；
  - 暂停后不推进、恢复后从断点继续；停止后不再产生订单；
  - 任务运行中进程重启，可依据 `job_runs/last_trade_date` 恢复；
  - 权益恒等式：`equity = cash + 持仓市值`，每日可对账；现金流水与成交费用勾稽；
  - 无任何真实下单代码/网络交易调用（代码评审 + 依赖审计）。
- 预计文件：`paper_trading/app/engine/settle.py`、`matching.py`、`portfolio.py`、`metrics.py`、`api/routes_jobs.py`、`tests/test_settle_*.py`（多组）。
- 风险：
  - 增量行情缺失导致“当日无 bar”与停牌混淆：沿用等待/缺口标记，不伪造价格；
  - 分红/送转/退市处理缺失：首期不支持公司行动，持仓成本与数量可能在除权日失真，页面需提示；补公司事件后再支持；
  - 成交假设（开盘价+滑点、无部分成交）需在页面与文档明确，避免被理解为真实成交。

---

## M4. API 与前端闭环（L，5–8 天）

**目标**：网页可看 K 线买卖点、持仓/成交/权益、任务管理。

- 内容：
  1. FastAPI 路由落地（`api_and_frontend_plan.md` §2），本地 token 鉴权、离线静态托管；
  2. 前端：总览、任务列表/详情、K 线+信号+成交标注（§3 数据契约）、持仓/成交/权益表、策略版本页、宇宙过滤页；
  3. 轮询刷新与任务启停交互；移动端卡片化适配；
  4. 数据缺口/非实时/非投资建议等状态提示。
- 验收：
  - 离线启动后可打开页面（无外网 CDN 依赖）；
  - 单股任务 K 线能同时显示端点（灰）、确认信号（彩色）、成交箭头与拒单原因；
  - 成交/持仓/权益与 API、数据库一致；
  - 任务创建→启动→（模拟日终）→页面可见权益曲线的端到端演示（可用 smoke 数据或手工构造行情）；
  - 接口错误有统一结构，前端不白屏。
- 预计文件：`paper_trading/app/api/*.py`、`paper_trading/web/*`（或独立 Vite 工程）、`tests/test_api_*.py`。
- 风险：前端工作量最大且当前零基础；建议先做“表格+轻量 K 线库”的最小可用版，不追求完整交易终端。

---

## M5. 多模拟盘对比与一键清理（M，3–5 天）

**目标**：多任务同口径对比；清理可预览、可确认、可审计、不误删原始行情。

- 内容：
  1. 对比 API/页面：区间、费用、初始资金口径、净值/回撤/指标表、参数 diff、成交与信号汇总；
  2. 清理中心：预览 COUNT、备份校验、二次确认、单事务按序删除、`cleanup_audit`、软删除与恢复；
  3. 清理后任务可重建；策略版本保留；物理删除成交需最高确认+归档；
  4. 清理操作测试（含外键 RESTRICT 路径与源库只读断言）。
- 验收：
  - 两个不同参数版本任务的指标可同屏对比，参数差异可见，历史结果不被覆盖；
  - 清理预览行数与实际删除一致；审计可查操作人/时间/备份/计数；
  - 清理后 `kline_agg/stock_master` 行数与清理前完全一致（源库零写入）；
  - 有成交的订单不能被无备份物理删除（RESTRICT/应用层拦截）；
  - 软删除任务不出现在列表但可恢复。
- 预计文件：`api/routes_compare.py`、`compare/metrics.py`、`cleanup/service.py`、`web/compare*`、`web/cleanup*`、`tests/test_cleanup.py`。
- 风险：用户期望“一键清空所有数据”与财务留痕冲突；用分级范围（清运行数据/删任务/删版本）+ 明确文案解决。

---

## M6. 定时调度、运维加固与可选实时能力（M，3–5 天；实时为后续立项）

**目标**：无人值守日终、失败可重试、备份可恢复；实时行情/分钟线单独评估。

- 内容：
  1. 调度器（APScheduler 或系统 cron）+ 任务锁/心跳/超时接管/重试/告警；
  2. 日终流水线状态页、日志保留与轮转、磁盘/备份监控；
  3. 备份恢复演练（在临时目录恢复源库与 `paper.db`）；
  4. 可选：分钟线/实时行情源调研与授权评估、盘中估值（不承诺首期交付）；
  5. 可选：周/月 K 自动聚合、指数数据接入（当前无指数表）。
- 验收：
  - 连续若干交易日自动运行（或 cron 演练），失败有告警与断点续跑；
  - 并发触发同一任务被锁拒绝；
  - 备份恢复演练成功；
  - 实时能力若立项，须另行通过行情授权、频率、分钟数据量与风控评估，不在本路线图默认范围。
- 预计文件：`scheduler/*.py`、`ops/backup.py`、`ops/health.py`、部署文档（systemd/cron 示例，仅文档不执行）。
- 风险：本机/服务器长期开机与交易日历维护；调度时间应基于交易所日历（节假日），避免非交易日空跑报错。

---

## 依赖与顺序总览

```
M0 库与基线
  └─ M1 数据/宇宙/调度底座 ─┐
        └─ M2 信号版本化 ────┤
              └─ M3 模拟撮合引擎 ── M4 API/前端 ── M5 对比/清理 ── M6 运维加固
```

- 可并行：M1 与 M2 的策略注册部分；M4 前端可在 M3 稳定 API 契约后并行。
- 不建议跳过：M3 的幂等/对账测试、M5 的清理审计与源库只读断言——它们是数据安全底线。

## 建议的“第一块”

**先做 M0 + M1 的最小子集**：独立 `paper.db` 初始化、只读行情封装、任务锁/`job_runs`、宇宙状态与停牌缺口标记、手动日终入口（暂不接前端）。

理由：当前最大不确定性是“数据缺口/停牌/调度缺失”，先把可信数据边界和幂等运行底座打好，后续撮合、页面、对比都建立在可重跑、可审计的状态上；直接做页面或模拟成交会放大数据口径错误。M2/M3 可紧随其后，用 smoke 数据做端到端验证。
