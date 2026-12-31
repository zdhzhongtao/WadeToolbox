# 目标架构设计（单份行情库 + 增量/备份 + 多周期 + 模拟盘 + 策略/缠论 + Web + 对比/清理）

- 版本：2026-12-31 草案（基于 `current_capability_audit.md` 的实测结论）
- 约束：不修改现有源码与源数据库；新系统以**新增工程/新增库**方式落地；不自动下单、不承诺收益；初期可离线运行。
- 推荐形态：**本地单体应用（FastAPI + 静态前端）+ SQLite/WAL 双库（行情只读库 + 模拟盘业务库）+ 进程内调度（APScheduler）或系统 cron 兜底**；单用户/小团队场景下不引入 PostgreSQL/Redis/消息队列。迁移触发条件见 §6。

---

## 1. 设计原则

1. **原始行情不可变（L0）**：`market_archive.sqlite` 是唯一原始事实源，模拟盘/回测/前端只读；任何派生数据（复权对齐、标准化面板、信号、持仓、权益）写入独立库或文件，可重建、可清理。
2. **派生层可重算（L1/L2）**：标准化、复权、流动性标记、缠论信号都允许重跑；信号同时保留“结构端点”和“确认/可执行”两个时间语义。
3. **任务即状态机（L4/L5）**：单股/多股任务有持久化宇宙、参数版本、运行记录、锁、心跳、断点、重试；定时与手动触发走同一执行器。
4. **口径版本化（L3/L4）**：策略参数、费用假设、宇宙快照、行情区间、引擎版本绑定到 `strategy_versions` 与 `paper_jobs`，历史结果永不被改参覆盖。
5. **清理有边界（L7）**：一键清理只允许删除模拟盘派生数据（订单/成交/持仓/权益/信号/运行日志/任务），并先预览、二次确认、写 `cleanup_audit`；**物理上不提供删除 `kline_agg/stock_master` 的代码路径**。
6. **盘后真实、盘中不承诺**：第一阶段只做日 K 盘后增量与次日开盘模拟成交；实时行情/分钟线作为独立增量阶段，不混入当前验收。
7. **复用而非重写**：撮合规则、确认日算法、流动性代理、涨跌停近似、策略注册表直接从 `work/backtest` 与 `work/scanner` 抽取/导入，保留来源注释。

---

## 2. 分层架构

```mermaid
flowchart TB
  subgraph L0["L0 原始行情层（只读，不清理）"]
    DB1[("market_archive.sqlite<br/>kline_agg/stock_master/<br/>ingest_*/corporate_event(待补)")]
    RAW[("exports/ 原始响应<br/>sina_raw / wind json")]
  end

  subgraph L1["L1 标准化与宇宙状态层（可重建）"]
    NORM[标准化/复权对齐/缺失标记<br/>adjustment 口径分离]
    UNIV[universe_status 日快照<br/>active/trade_status/停牌/缺口代理]
    PANEL[面板缓存 parquet/pkl<br/>按 周期+复权+区间]
  end

  subgraph L2["L2 策略与信号层"]
    REG[策略注册表<br/>ema/macd/.../chanlun]
    CONF[参数 Schema 校验]
    SIG[signal_events<br/>端点日/确认日/可执行标记]
  end

  subgraph L3["L3 回测研究层（批量）"]
    BT[事件驱动回测引擎<br/>复用 bt.engine 撮合口径]
    MET[统一指标与对比口径]
  end

  subgraph L4["L4 模拟盘业务层（新库 paper.db）"]
    JOB[paper_jobs 任务状态机]
    ENG[逐日推进撮合器<br/>订单/成交/持仓/现金/权益]
    ACC[账户与资金流水]
  end

  subgraph L5["L5 调度与运维层"]
    SCH[APScheduler/cron<br/>增量拉取·入库·缓存·备份·日终结算]
    LOCK[任务锁/心跳/重试/断点 job_runs]
    BAK[备份与保留策略 export_archive]
    CLEAN[一键清理 + cleanup_audit]
  end

  subgraph L6["L6 API 与前端层"]
    API[FastAPI REST /api/v1<br/>本地 token、loopback]
    WEB[静态 SPA 或服务端模板<br/>K线+买卖点/记录/对比/任务]
  end

  DB1 --> NORM
  RAW --> NORM
  NORM --> UNIV --> PANEL
  PANEL --> REG --> SIG
  SIG --> BT
  SIG --> ENG
  PANEL --> ENG
  ENG --> ACC
  ENG --> JOB
  JOB --> API --> WEB
  SCH --> JOB
  SCH --> BAK
  CLEAN --> ENG
  CLEAN -. 禁止删除 .-> DB1
```

### L0 原始行情层

- 维持现有 `data-archive` 脚本与库结构；新增能力只做增量：
  - 调度入口（见 L5）；
  - 宇宙状态快照与公司事件/停牌日历（补数，见 §7 风险）；
  - 周/月 K 聚合或采集（需求 3）；分钟线按需（需求 3 的延伸，非首期）。
- 新工程通过只读 URI 访问：`sqlite://file:<abs>?mode=ro`（沿用 `bt/data.py:111` 模式）。
- 备份继续使用 SQLite backup API（`export_archive.py:58-63`），备份产物异地/异盘保留；**备份脚本回写 `archive_manifest` 到源库的行为建议改为写独立 manifest 库或文件，避免“备份动作写源库”**（改造项，不强制本期）。

### L1 标准化/复权/宇宙层

- 统一数据访问：把 `db_reader.py` 的 Wind 优先 + 新浪补 NULL 合并、`bt/data.py` 的复权分离与流动性代理收敛为一个 `MarketDataService`：
  - `get_bars(code, period, adj, start, end, include_suspended)`；
  - 明确返回 `amount` 真实/代理/缺失三态（沿用 `liq_status`：`wind_amount/proxy_volume_price/no_liquidity_data`）；
  - 复权口径：策略与模拟默认 `adjustment_type='0'`（Wind 前复权）；新浪 `'2'` 仅在复权对齐后补缺口，不与前复权直接拼收益率。
- 宇宙状态（解决下架/停牌，需求 9）：
  - `universe_status`：`(wind_code, snapshot_date, active_flag, trade_status, list_date, delist_date, suspension_flag, gap_proxy, source)` 每日/每批次快照；
  - 可交易性判定函数：`is_tradable(code, date)` = 当日有 bar 且非停牌且未退市（历史日期用快照，不用当前状态倒推）；
  - 缺口代理（末日 < 数据末日、当日无 bar）只作“疑似停牌/退市/缺数”，UI 必须三态区分，不能直接标“退市”。
- 面板缓存：按 `(period, adj, 区间, 宇宙版本)` 生成 parquet/pkl（现有 `panel_wind_consistent.pkl` 思路），避免每次全量扫 1,058 万行。

### L2 策略与信号层

- 策略注册：沿用 `bt/strategies/__init__.py` 的 `register(name, title, func, risk, description)`，增加参数 JSON Schema（类型/范围/默认值）供前端表单与校验。
- 缠论适配：直接复用 `bt/chanlun.py` 的 `analyze_code` 与三确认日逻辑（`endpoint_date/fractal_confirm_date/turn_confirm_date/confirm_date/confirmed/confirm_mode`），输出到 `signal_events`（DDL 见 `paper_trading_schema.sql`）。
- 信号语义（前端与撮合共同遵守）：
  - `endpoint`：背驰笔端点（结构信息，**不可直接成交**）；
  - `fractal_confirmed`：分型被右侧 K 线确认；
  - `turn_confirmed`：一类点反向笔确认（一类点的可执行前提）；
  - `executable`：在确认日收盘后生成、次日开盘可挂单；未确认信号仅在 K 线图上以空心/灰色“候选端点”展示。
- 信号去重：`(job_id, code, kind, endpoint_date, strategy_version_id)` 唯一；重复运行幂等。

### L3 回测研究层

- 保留 `bt/engine.py` 的 T+1 开盘、费用、滑点、涨跌停近似、流动性、整数手、拒单/等待口径；输出仍可为 CSV/JSON，但建议同步写 `backtest_runs/metrics`（可放在模拟盘库或独立分析库），用于多版本对比。
- 统一指标口径（需求 7）：年化、最大回撤、夏普（无风险利率参数化）、胜率/盈亏比、换手率、基准超额、拒单率、平均持仓天数；所有对比必须带 `strategy_version_id`、`universe_snapshot_id`、区间、费用情景、初始资金。

### L4 模拟盘业务层（核心新增）

- 独立 SQLite 库（建议 `work/paper_trading/paper.db`，与源库物理分离；WAL + `busy_timeout` + 外键开启）。DDL 见 `paper_trading_schema.sql`。
- 任务模型 `paper_jobs`：
  - 状态机：`draft → running ⇄ paused → stopped`；异常 `error`；结束 `completed`（可手动停止/归档）。
  - 绑定：`strategy_version_id`、宇宙快照（单股或多股）、参数覆盖、初始资金、费用/滑点/涨跌停/风控配置、基准；
  - 任务内逐日推进：`run_day(job_id, trade_date)` 幂等（以 `job_runs` 与 `equity_snapshots` 唯一约束保证同一日不重复结算）。
- 日终流程（盘后）：
  1. 拉取截至当日的增量行情与宇宙状态；
  2. 对持仓做收盘盯市，写 `equity_snapshots`；
  3. 处理待成交挂单（次日开盘规则在“下一交易日开盘”执行：检查停牌/涨跌停/流动性，成交写 `fills`、更新 `positions` 与现金流水）；
  4. 生成当日确认信号，写 `signal_events`，按策略规则生成次日挂单 `orders`；
  5. 记录 `job_runs`（计数、错误、断点 `last_trade_date`、心跳）。
- 成交与账户：`orders`（挂单/撤单/拒单/成交状态机、幂等键）、`fills`（成交价/费用/印花税/滑点/流动性标记）、`positions`（持仓数量/成本/已实现盈亏）、`cash_ledger`（出入金/买卖现金流，可选但强烈建议）、`equity_snapshots`（每日现金/市值/权益/回撤）。
- **模拟盘不接任何真实交易接口、不自动下单**；所有“成交”都是本地假设成交，页面与导出文件带免责声明。
- 与回测的关系：撮合规则同源，但模拟盘引擎是“有状态、可中断、按日增量”的执行器；回测仍是批量研究。禁止用“回测结果表”冒充模拟盘持仓/权益。

### L5 调度与运维层

- 第一阶段（单机）：APScheduler 内嵌于 API 进程（或系统 cron 调 CLI），交易日盘后执行：
  - 增量拉取（新浪/Wind 导出）→ 入库校验 → 缓存导出 → 宇宙状态更新；
  - 每个 `running` 模拟任务的日终结算；
  - 备份与清理（清理必须人工确认，不自动执行删除）。
- 并发安全：
  - 任务级锁（SQLite `INSERT ... ` 锁表或 `fcntl.flock` 同现有 `wind_fetch_helper.py`），锁令牌写入 `job_runs.lock_token`，心跳超时可接管；
  - 幂等：行情 upsert、信号唯一键、订单幂等键 `idempotency_key`、日结唯一 `(job_id, trade_date)`；
  - 失败重试：`job_runs.status=failed` + `retry_count` + 错误摘要；断点为 `last_trade_date`，重跑从断点继续；连续失败告警（文件/通知，沿用 `notify/push.py` 模式）。
- 备份：源库 + 模拟盘库分别备份（`export_archive.py` 模式），保留 N 份；备份成功后才允许清理。
- 一键清理（需求 8）：见 §5 与 DDL 的 `cleanup_audit`。

### L6 API 与前端层

- 后端：FastAPI（新增依赖；当前工程仅 pandas/numpy/matplotlib/scipy/requests），本地绑定 `127.0.0.1`，启动 token 鉴权（环境变量/本地配置文件），不暴露公网；只读源库、读写 `paper.db`。
- 前端：首期可用单文件 HTML + 原生 JS/轻量图表库（离线 vendored，不依赖 CDN）或 Vite+React 工程；K 线图建议 candlestick 库（如 ECharts/lightweight-charts）本地化打包。**当前无任何前端工程，属全新建设。**
- 页面与 API 细节见 `api_and_frontend_plan.md`。

---

## 3. 数据流（盘后日终）

1. 调度器在交易日 17:30（可配）触发增量拉取；Wind 额度不足时降级新浪并在 `ingest_batch/run_stats` 标记缺口，不阻塞已有数据的模拟结算。
2. 入库完成后刷新 `universe_status` 与缓存；`MarketDataService` 读取当日 bar。
3. 对每个 running 任务：
   - 先执行“上一交易日信号 → 今日开盘”的挂单撮合（停牌/跌停/流动性拒单）；
   - 收盘盯市、写权益快照；
   - 跑策略/缠论，仅把 `confirmed/executable` 信号转为次日订单；
   - 写 `job_runs` 与心跳。
4. API 读 `paper.db` + 只读源库提供页面；前端 K 线叠加端点/确认/买卖点/成交标记。
5. 备份与（人工确认的）清理在低峰执行；清理写审计，原始行情库不受影响。

---

## 4. 多周期 K 线与实时性边界

- 周/月 K：若源数据只有日 K，可在 L1 用日 K 聚合（`period=11/12`）并记录聚合口径（OHLC 聚合、成交量求和）；聚合结果可重建，不与原始日 K 混存主键语义。当前 `kline_agg` 主键已含 `period`，可直接写入聚合结果，但必须标 `source='derived_weekly'` 之类，避免与采集源混淆。
- 分钟/实时：`minute_kline` 当前 0 行，且无推送源。本期明确**不做盘中实时模拟成交**；如未来立项，需要：行情授权与频率评估、分钟/快照入库、盘中估值与风控、订单当日有效规则、延迟与滑点模型，以及“实时行情中断时的降级”。

---

## 5. 一键清理边界（需求 8）

- 可清理（`paper.db` 内派生数据）：
  - 按任务清理：`equity_snapshots/fills/orders/positions/signal_events/job_runs/job_universe/job_parameters`；
  - 全局清理：所有任务的运行数据（保留 `strategies/strategy_versions` 作为审计与复现依据，或提供“连策略版本一起删除”的更高确认级别）；
  - 软删除任务：`paper_jobs.deleted_at`，默认列表隐藏，可恢复（在保留期内）。
- 绝不清理：`market_archive.sqlite` 的任何表（`kline_agg/stock_master/...`）、`exports/` 原始响应、备份归档。代码层不持有源库写连接（模拟盘服务只以 `mode=ro` 打开源库）。
- 清理流程：预览各表影响行数与将删除的任务 → 二次确认（输入任务名/“DELETE”）→ 单事务删除（按外键顺序）→ 写 `cleanup_audit`（操作人、时间、范围、各表行数、备份位置）→ 可选 VACUUM 回收空间。
- 已成交/已对账的订单与成交默认**不允许物理删除**，只能“归档/软删除”；物理删除仅用于误建任务的清理，且必须先备份。

---

## 6. 何时从单体 + SQLite 迁移

**初期（推荐）**：单进程 FastAPI + SQLite WAL（`PRAGMA journal_mode=WAL; foreign_keys=ON; busy_timeout`），源库只读、业务库独立。理由：

- 数据量：源库 2.33GB 但只读；业务库（任务/订单/权益）预计远小于此，SQLite 足以支撑本地多任务与日终批处理；
- 写入模式：日终批量、低并发、任务级串行锁，SQLite 写锁不是瓶颈；
- 部署：零外部依赖、可离线、单文件备份，与现有 `data-archive` 运维方式一致。

**迁移触发条件（满足任意两条再评估）**：

1. 多用户/多进程同时写业务库，出现 `database is locked`、写入延迟或需要行级并发；
2. 任务数/标的数增长到日终结算超过可接受窗口（如 >1 万任务日或分钟级数据入库）；
3. 需要多实例高可用、在线备份、权限体系或团队协作；
4. 行情库需要实时写入/分区/列式分析（分钟线、全市场快照、因子计算）。

迁移目标（届时再做，不提前引入）：

- PostgreSQL：业务库（强类型、并发、JSONB 参数、分区）；行情库可保留 SQLite 或迁 TimescaleDB/列存；
- Redis：分布式锁、任务队列状态、缓存与限流；
- 任务队列（Celery/RQ/Arq）+ 独立 worker：日终结算、补数、备份异步化；
- 前端构建产物与 API 分容器部署；对象存储放备份。
- 迁移时保持 repository 模式（`MarketDataRepository`/`PaperRepository` 接口），避免业务代码绑死 SQLite 方言。

---

## 7. 主要风险与应对

| 风险 | 影响 | 应对 |
| --- | --- | --- |
| Wind 额度中断（771 pending） | 增量/回填不完整，成交额字段缺失 | 新浪兜底 + 三态标记；任务运行不依赖补数完成；UI 显示数据覆盖区间与缺口；额度恢复后按 README 步骤续跑 |
| 退市/停牌无历史事件 | 幸存者偏差、误判可成交 | 不把“无行情”直接等同退市；建 `universe_status` 快照与事件补数；回测/模拟按信号日可交易性过滤并标注 |
| 复权口径混用 | 信号与收益率跳空错误 | 强制 `adjustment_type` 分离，跨源补缺口需对齐；默认前复权；缺失不置 0 |
| 信号确认滞后 | 端点信号被当成可成交 | 前端区分端点/确认/可执行；模拟只在确认次日挂单（沿用 `bt/chanlun.py`） |
| 并发写/重复结算 | 重复订单、权益错误 | 任务锁 + 幂等键 + 日结唯一约束 + `job_runs` 心跳/重试；SQLite WAL + busy_timeout |
| 参数改后历史被覆盖 | 对比不可复现 | `strategy_versions` 不可变快照；订单/权益外键版本；结果写库而非仅同名 CSV |
| 一键清理误删 | 数据丢失 | 只删业务库、先备份、预览+二次确认+审计；成交记录默认归档不物理删；源库无写连接 |
| 模拟盘被误解为实盘 | 合规风险 | 全局“模拟成交、不接券商、不构成收益承诺”标识；不提供自动下单；所有动作可人工复核 |
| 前端离线/依赖 | 内网无法加载 CDN | 依赖本地化 vendored；静态构建产物可直接打开或由 FastAPI 托管 |

---

## 8. 与现有目录的关系（建议新增，不改动现有工程）

```
work/
  data-archive/            # 现状：原始行情与备份（只读消费；增量脚本可加调度入口）
  scanner/                 # 现状：缠论引擎/CLI（可被新服务 import，不修改）
  backtest/                # 现状：回测引擎/指标（可被新服务 import，不修改）
  paper_trading/           # 【新增】模拟盘服务
    db/paper.db             # 【新增】业务库（由 paper_trading_schema.sql 初始化）
    app/
      api/                  # FastAPI 路由
      engine/               # 逐日撮合/结算（复用 bt.engine 口径）
      signals/              # 缠论/策略信号持久化
      universe/             # 宇宙状态与可交易性
      scheduler/            # APScheduler/cron 入口、锁与重试
      cleanup/              # 一键清理与审计
    web/                    # 【新增】前端静态工程或单文件
    tests/
  scripts/                 # 初始化/校验/备份/清理 CLI
artifacts/strategy-backtest-20261231/architecture/  # 本套设计文档
```

> 落地时可先以 `work/paper_trading` 独立包开发，通过 `sys.path` 引入 `work/backtest` 与 `work/scanner`（与现有 `bt/chanlun.py:36-51` 的动态加载方式一致），避免复制引擎造成口径漂移。
