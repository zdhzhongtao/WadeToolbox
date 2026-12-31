# WadeToolbox 量化后台平台演进方案

> 状态：规划文档。本文区分“已验证事实”“已落地但未提交/未完整验证”和“后续规划”，不把规划项写成已完成能力。
> 最后更新：2026-12-31。
> 适用仓库：`WadeToolbox`，当前开发分支：`feature/chanlun-scanner`。

## 1. 结论先行

### 1.1 现在有没有性能问题？

有，但**当前主要瓶颈不是 Web 框架，也不是“没用 Go/Bun”**，而是全市场历史回放时的 Python 逐日计算、重复行情扫描、DataFrame groupby/concat 和 SQLite 分析查询。

已验证证据：

- 主行情库：`data/market/data-archive/db/market_archive.sqlite`，约 **2.33GB**，`kline_agg` 约 **1058.6 万行**，覆盖 **4823 个活跃代码**，日期范围 `2022-06-08` 至 `2026-12-30`；`PRAGMA quick_check=ok`。
- 全市场模拟盘真实跑通：4823 个代码、1110 个交易日，耗时 **315.75s**，进程峰值 RSS **268.66MB**；其中引擎阶段约 **275.278s**。
- 500 只全历史隔离引擎矩阵：
  - 流式：约 **44.982s / 99.82MB**；
  - 批量：约 **32.504s / 482.44MB**。
- 500 只近 1 年：
  - 流式：约 **19.122s / 101.48MB**；
  - 批量：约 **13.298s / 359.92MB**。
- 同一运行时 SQLite 被两个实例并发打开时出现过 `disk I/O error`，说明运行时库的并发连接、锁和写入隔离还需要治理。
- 现有证据没有锁等待直方图、CPU 利用率、磁盘 IO 延迟、网络吞吐和分阶段耗时的完整采集，因此不能声称“数据库锁等待为 0”。

判断：

1. **内存不是唯一问题**：流式读取已经把峰值 RSS 从数百 MB 压到约 100MB 量级，但 CPU/引擎耗时仍高。
2. **批量模式更快但更吃内存**：适合小样本、短窗口和离线批处理；全市场长窗口仍应优先流式、分片、checkpoint 和可恢复任务。
3. **Web 服务当前不是主瓶颈**：长任务已改为后台线程，`ThreadingHTTPServer` 避免单请求阻塞；但进程内任务状态、单进程执行锁、无任务队列、无 worker 水平扩展，仍不满足生产级多任务平台要求。
4. **Go 不是第一优先级的全面重写语言**：Go 适合高吞吐数据采集、任务调度、API 网关、流式聚合和独立 worker；但缠论引擎、策略迭代、 pandas/NumPy 生态和当前测试资产都在 Python，直接用 Go 重写核心算法会有较高迁移成本和口径漂移风险。
5. **Bun/Node 适合后台 Web/BFF 和前端工程化**：适合做登录鉴权、任务 API、WebSocket/SSE 进度、报表推送、React 管理后台和多服务编排；但不建议先用 JS/TS 重写缠论和财务撮合核心。

### 1.2 推荐目标架构

短期不做“大爆炸式全量重写”，采用**混合架构 +  strangler fig（绞杀者模式）**：

```text
PC 浏览器 / React 管理后台
        │ HTTPS / JSON / SSE or WebSocket
        ▼
Bun + Hono/Fastify BFF（可选；近期可继续 Python FastAPI/标准库）
        │ 鉴权、任务 CRUD、进度推送、报表代理、权限审计
        ▼
控制面：PostgreSQL 或 SQLite（单机）+ 任务队列/调度器
        │ job_definitions / job_runs / job_events / 策略版本 / 台账
        ▼
计算面：Python 量化服务
        ├── 行情更新/补录/质量校验
        ├── 流式日K/分钟K读取与指标计算
        ├── 缠论引擎、信号、模拟撮合、FIFO 配对
        ├── 净值/回撤/策略统计/排行榜
        └── 报表产物与通知
        ▼
数据面：
  ├── 只读行情库 SQLite/Parquet/DuckDB（原始行情、复权、分钟线）
  ├── 业务库 SQLite/PostgreSQL（任务、成交、资金、持仓、信号、指标）
  ├── 对象/文件存储（HTML/CSV/MD/日志/归档）
  └── 可选 Redis（队列、分布式锁、缓存、限流）
```

如果未来出现以下任一信号，再把高吞吐数据接入或任务 worker 抽成 **Go/Rust 独立服务**：

- profiler 显示行情解析、序列化、SQL 扫描、批量写入或网络 IO 占比超过约 50%，且 Python 向量化/Parquet/索引优化后仍不达标；
- 需要同时跑大量独立 job、多用户并发、横向扩展和多机调度；
- 部署形态要求单二进制、低内存、高并发网关或采集 agent；
- Python 与 Go 之间的契约稳定，且团队能长期维护两套技术栈。

Go 优先于 Rust 的场景是“快速交付高并发 IO/调度/网关服务”；Rust 更适合对延迟、内存安全和单二进制要求极高的核心热路径，但当前没有证据表明需要立刻承担该成本。

## 2. 产品目标与边界

### 2.1 用户目标

最终形态不是“每次生成一个静态 HTML/CSV 再人工打开”，而是：

1. 在 PC 后台配置股票池、时间窗口、策略参数、费用模型、资金和风控参数；
2. 点击按钮创建并启动 job，支持单股、多股、全市场、增量续跑、归档重算和停止/暂停；
3. job 在服务器后台执行，页面实时查看状态、进度、日志、性能、操作时间线和错误；
4. 任务完成后直接按 `job_id` 动态查询 SQLite/数据库中的：
   - 订单、拒单、成交、资金流水、持仓、净值、回撤、信号；
   - K 线、成交量、中枢、笔、分型、买卖点、MACD 和成交叠加；
   - 任务参数、股票池快照、运行记录、耗时、RSS、吞吐和阶段耗时；
5. 系统每天定时更新全量行情、补录缺失数据、计算 K 线/指标并入库；
6. 记录每个 job 的操作、性能、统计结果和产物路径；
7. 跨策略版本聚合胜率、收益、回撤、夏普、费用、成交频率和容量，形成策略排行榜与日报推荐；
8. 定时推送报表和异常通知。

静态 CSV/HTML/Markdown 只作为**归档、导出和离线分享产物**；后台页面的主数据源必须是数据库和 job 运行时记录。

### 2.2 明确不做

- 不自动下单、不连接真实证券交易通道、不承诺收益；
- 不把未接通的 Wind 5m/分钟线伪装成有数据；
- 不把未实现的涨跌停、停牌、退市、幸存者偏差、盘口冲击等成交假设标记为“已精确建模”；
- 不在未测试、未提交、未验证远端 URL 的情况下推送 `main/master`；当前只允许推送 `feature/chanlun-scanner`。

## 3. 现状盘点

### 3.1 已稳定提交的能力

最后已确认推送的稳定提交为 `54c468b`：

- `7bf7ecc`：流式日行情、keyset 分页、checkpoint/resume warmup、reset 归档重算；
- `3a7dcdc`：最低佣金资金约束；
- `54c468b`：成交/资金/持仓明细 CSV 导出。

全市场真实行情模拟盘曾跑通，运行时库和报表位于 `.scratch/perf/fullmarket/`。该目录被 git 忽略，不随源码提交；需要长期留存的证据应复制到仓库内受控目录、对象存储或单独证据包。

### 3.2 已写入但最近一轮尚未完成验证的网页闭环

当前工作区还有未提交修改，分支仍为 `feature/chanlun-scanner`：

- `paper_trading/service.py`：动态记录查询、图表数据、全市场股票池、任务事件、运行性能字段、策略排行榜聚合；
- `paper_trading/api.py`：后台线程执行、run-status、records/chart 路由、reset、RSS 采样；
- `web/server.py`：`ThreadingHTTPServer` 和 daemon 线程；
- `web/static/index.html`：灵活建任务表单、任务列表、分页筛选、净值曲线、缠论/MACD 图、参数与运行审计、策略排行榜；
- `web/chart_data.py`：MACD payload 导出；
- `schema/migrations/paper_trading_schema.sql` 与 `paper_trading/db.py`：v2 迁移，增加 `job_runs` 性能字段和 `job_events` 表；
- `tests/test_paper_api.py`：对应 API 测试扩展。

注意：最后一次完整 `pytest` 在 MACD 导出、事件时间线和排行榜改动前为 **315 passed**；改动后的完整测试曾被中断，因此在重新跑通前不能宣称这些新增能力已完成或可提交。

### 3.3 尚未形成闭环的能力

| 模块 | 当前状态 | 缺口 |
| --- | --- | --- |
| 每日行情更新/补录 | 未形成服务器级闭环 | `nightly.fetch_command=""`，依赖外部命令；17:30 cron 未取得真实触发成功证据 |
| 分钟线 | 空库/空聚合 | `.scratch/nightly/minute.sqlite` 无数据，Wind 5m 未接通；只能保持 `empty/unavailable` |
| 指标持久化 | 部分按需计算 | 缠论结构/MACD 目前主要在请求时计算并返回 payload，缺少独立指标结果表和增量更新 |
| Job 性能 | 部分落地 | 新增耗时/RSS/吞吐/metrics JSON；CPU、磁盘 IO、锁等待、阶段耗时和日志采集仍不完整 |
| Job 调度恢复 | 进程内状态 | 服务重启后内存 `_RUN_STATUS` 丢失；running 僵尸 run、心跳超时、失败重试、队列并发尚未完整实现 |
| 策略优选 | 第一版聚合正在验证 | 排行榜按策略版本汇总；推荐理由、样本不足保护、容量/费用/数据质量因子和每日推荐任务尚未完整 |
| 报表推送 | 本地文件/webhook 摘要 | 无附件上传、无邮件/企业微信/飞书等完整渠道凭据；现有 webhook 不上传文件 |
| 交易真实性 | 近似仿真 | 精确涨跌停、ST/板块规则、停牌、退市、公司行动、历史成分股、幸存者偏差、真实成交概率、盘口冲击未完整建模 |
| 股票池口径 | 待拍板 | 主库覆盖 4823 个活跃代码；池内另有约 773 个代码仅有新浪不复权代理口径，是否允许混合使用未定 |
| 主 React 应用 | 尚无缠论/模拟盘模块 | 当前页面是 Python 内嵌原生 JS；是否迁移到 `web/apps/toolbox` 需按前端复杂度决定 |

## 4. 性能治理方案

### 4.1 先建立可复现基线

所有性能结论必须绑定：

- git commit、分支、Python 版本、机器 CPU/内存/磁盘；
- 行情库路径、大小、行数、日期范围、数据源和复权口径；
- 样本代码数、窗口、冷热缓存、并发数、batch size；
- 总耗时、各阶段耗时、峰值 RSS、当前 RSS、CPU 时间、磁盘读/写、错误率、吞吐；
- SQL `EXPLAIN QUERY PLAN`、索引命中、扫描行数、临时 B-tree、锁等待（若数据库支持）。

建议统一采集为：

```json
{
  "job_id": "...",
  "run_id": "...",
  "git_commit": "...",
  "data_version": {"db_path": "...", "row_count": 10586065, "max_date": "2026-12-30"},
  "window": {"codes": 4823, "start": "2022-06-08", "end": "2026-12-30", "trading_days": 1110},
  "duration_seconds": 315.75,
  "peak_rss_mb": 268.66,
  "rows_per_second": null,
  "stage_timings": {
    "market_scan": null,
    "engine": 275.278,
    "settle": null,
    "persist": null
  },
  "counters": {"signals": 574131, "orders": 63168, "fills": 5722, "rejected": 57446}
}
```

当前 `job_runs.metrics_json` 可先承载这些字段；后续若需要按阶段查询和对比，再拆 `job_run_stage_metrics`。

### 4.2 数据读取与计算优化

优先级从低风险到高成本：

1. **保持流式 keyset/日期分片**
   - 按 `trade_date` 或 `(wind_code, trade_date)` 分片；
   - 每批固定行数/交易日，避免全量 concat 成超大 DataFrame；
   - checkpoint 记录最后处理日期/代码，支持中断恢复。

2. **消除逐日全量 groupby 的重复扫描**
   - 每个日期块读取后直接按代码构造引擎输入；
   - 避免在循环内对全量面板反复 `groupby`；
   - 对可向量化的指标（MACD、均线、收益率、成交量统计）使用列运算。

3. **索引与查询计划**
   - 核查 `idx_kline_date`、`(wind_code, period, adjustment_type, trade_date)` 等复合索引；
   - 对高频查询建立覆盖索引，但避免过度索引拖慢写入；
   - 用 `EXPLAIN QUERY PLAN` 确认是否仍有全表扫描、临时 B-tree 和排序开销。

4. **材料化日面板/指标层**
   - 新增 `daily_panel` 或按日期分区的 Parquet 数据集，保存标准化 OHLCV、成交额、换手率、复权因子、交易日标志；
   - 缠论结构、笔、中枢、分型、买卖点、MACD 可按 `(code, period, trade_date, engine_version)` 持久化；
   - 每日增量更新，避免每个网页请求重新计算全历史。

5. **分析型存储可选 DuckDB/Parquet**
   - SQLite 适合单机事务和小中规模查询；当分析查询、列存扫描和压缩成为瓶颈时，可引入 DuckDB 只读分析副本或 Parquet 分区；
   - 原始 SQLite 仍是权威写入源，DuckDB/Parquet 作为分析加速层，避免双写一致性复杂度过早膨胀。

6. **有界并行**
   - 按代码分片使用进程池/线程池，worker 数小于 CPU 核数并限制每 worker 内存；
   - 并行只用于无共享状态的代码级计算，SQLite 写入仍通过单写者/队列/事务串行化；
   - 不建议为了并行让多个 worker 直接写同一个 SQLite 运行时库。

7. **Python 生态升级触发条件**
   - 若 pandas 仍是主要耗时，可做 Polars/Arrow 向量化原型；
   - 若 Python 引擎本身难以向量化且并行收益不足，再评估 Go/Rust 重写热路径；
   - 重写必须以同输入、同输出、同信号和成交结果的黄金样本回归为前提。

### 4.3 性能验收门槛

建议每个优化 PR 都输出前后对比：

- 50/200/500 只和全市场；
- 1 年、3 年、全历史；
- 冷缓存/热缓存；
- 峰值 RSS、耗时、CPU 时间、磁盘读、吞吐、错误率；
- 信号数、成交数、拒单数、期末权益、最大回撤必须与基线一致，除非明确修改口径。

不能只报“感觉快了”。如果优化改变结果，必须在 PR 和文档中说明口径变化。

## 5. 标准 Job 与调度体系

### 5.1 区分三类“Job”

当前容易混淆：

1. **业务模拟盘 Job**：一个组合/策略回测任务，对应 `paper_jobs`；
2. **系统执行 Run**：一次实际运行，对应 `job_runs`；
3. **调度定义 Job Definition**：每天/每周自动执行的数据更新、指标计算、扫描、报表推送，对应未来的 `job_definitions`。

`paper_jobs.status` 表示组合生命周期（draft/running/paused/stopped/completed/error），不应同时承担调度队列状态。执行状态以 `job_runs.status` 和队列状态为准。

### 5.2 标准生命周期

```text
pending
  → queued
  → running（heartbeat + progress + checkpoint）
  → success / failed / partial / canceled / timeout
```

关键能力：

- 幂等键：`job_id + run_type + trade_date/窗口 + 输入数据版本`；
- 心跳：running run 定期更新 `heartbeat_at`；
- 超时：超过阈值标记 `timeout` 并释放锁；
- 重试：只对可重试错误（临时 IO、数据库锁、网络）指数退避；业务参数错误不自动重试；
- checkpoint：记录已结算日期、已处理代码、引擎状态和产物版本；
- 归档重算：先备份运行时库/归档账本，再清空派生数据，保留任务配置和审计；
- 取消/停止：协作式取消，不允许强杀后留下半写事务；
- 操作审计：创建、启动、暂停、停止、重置、删除、手动重跑、推送失败均写 `job_events`。

### 5.3 建议的调度链路

目标每日链路（具体时间可配置，不把建议时间说成已实现）：

```text
15:30 数据就绪检查
  → 16:00 增量拉取/补录/公司行动与日历更新
  → 16:30 数据质量校验、复权与缺失报告
  → 17:00 日K/分钟K聚合、指标与缠论结构入库
  → 17:30 全市场扫描/模拟盘/策略统计/报表生成
  → 推送成功或失败通知
```

若数据未就绪、Wind 配额不足或分钟线为空：

- 日 K 任务可继续，但必须在结果中标记数据缺口；
- 分钟任务状态为 `empty/unavailable/skipped`，不得伪造 5m 数据；
- 推送内容应区分“任务成功但数据不完整”和“任务失败”。

### 5.4 推荐存储与队列选型

| 阶段 | 方案 | 适用条件 |
| --- | --- | --- |
| 单机本地 | SQLite WAL + 进程内调度 + DB 任务表 | 单用户、单 worker、无高并发 |
| 多任务/多用户 | PostgreSQL + Redis + 独立 worker/调度器 | 服务长期运行、需要并发、权限、备份和水平扩展 |
| Python 队列 | RQ/Celery/Arq + Redis | 计算逻辑继续留在 Python，任务以长任务和 IO 等待为主 |
| Go 队列/worker | Asynq/river 等 + Redis/Postgres | 高吞吐采集、轻量 worker、需要单二进制部署 |
| 前端 BFF | Bun + Hono/Elysia 或 Node + Fastify | React 后台、WebSocket/SSE、多渠道通知和外部集成 |

近期建议先用 **DB 队列 + 独立 worker 进程**，避免一开始引入完整 Redis/Celery 运维复杂度；当任务并发、锁、延迟队列和多机部署成为真实需求时再引入 Redis。

## 6. 数据模型演进

### 6.1 现有模拟盘核心表

已在 `schema/migrations/paper_trading_schema.sql` 中建立：

- `strategies` / `strategy_versions`：策略元数据和不可变参数快照；
- `paper_jobs`：任务配置、资金、仓位、费用、状态和断点；
- `job_universe`：创建时股票池快照；
- `job_parameters`：任务级参数覆盖；
- `signal_events`：信号、确认日、端点日、强度和结构明细；
- `orders` / `fills`：订单、成交、拒单、费用和幂等键；
- `cash_ledger`：资金流水；
- `positions`：持仓；
- `equity_snapshots`：净值、回撤、仓位和基准字段；
- `job_runs`：运行状态、处理计数、错误、审计；
- `cleanup_audit`：清理/归档审计。

本轮正在增加：

- `job_runs.duration_seconds`、`peak_rss_mb`、`rows_per_second`、`metrics_json`、`stage_timings_json`；
- `job_events`：任务操作时间线。

### 6.2 建议新增的平台表

```sql
-- 调度定义：每天/每周自动执行什么
CREATE TABLE job_definitions (
    id              TEXT PRIMARY KEY,
    name            TEXT NOT NULL UNIQUE,
    job_type        TEXT NOT NULL,          -- ingest/backfill/aggregate/scan/paper/report/push
    schedule_cron   TEXT,
    timezone        TEXT NOT NULL DEFAULT 'Asia/Shanghai',
    enabled         INTEGER NOT NULL DEFAULT 1,
    queue_name      TEXT NOT NULL DEFAULT 'default',
    priority        INTEGER NOT NULL DEFAULT 100,
    timeout_seconds INTEGER,
    max_retries     INTEGER NOT NULL DEFAULT 0,
    retry_backoff_json TEXT,
    params_json     TEXT NOT NULL DEFAULT '{}',
    depends_on_json TEXT NOT NULL DEFAULT '[]',
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

-- 分阶段性能；job_runs 保留汇总，本表支持按阶段查询
CREATE TABLE job_run_stage_metrics (
    id              TEXT PRIMARY KEY,
    run_id          TEXT NOT NULL,
    stage           TEXT NOT NULL,
    started_at      TEXT,
    finished_at     TEXT,
    duration_seconds REAL,
    rows_read       INTEGER,
    rows_written    INTEGER,
    bytes_read      INTEGER,
    bytes_written   INTEGER,
    cpu_seconds     REAL,
    peak_rss_mb     REAL,
    details_json    TEXT,
    FOREIGN KEY (run_id) REFERENCES job_runs(id) ON DELETE CASCADE
);

-- 指标/缠论结构持久化，避免每次网页请求重算
CREATE TABLE indicator_results (
    id              TEXT PRIMARY KEY,
    wind_code       TEXT NOT NULL,
    period          TEXT NOT NULL,
    trade_date      TEXT NOT NULL,
    engine_version  TEXT NOT NULL,
    indicator_name  TEXT NOT NULL,
    value_json      TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    UNIQUE (wind_code, period, trade_date, engine_version, indicator_name)
);

-- 数据质量与缺口
CREATE TABLE data_quality_checks (
    id              TEXT PRIMARY KEY,
    dataset         TEXT NOT NULL,
    trade_date      TEXT,
    status          TEXT NOT NULL,          -- ok/warning/failed/skipped
    expected_codes  INTEGER,
    actual_codes    INTEGER,
    missing_codes   INTEGER,
    duplicate_rows  INTEGER,
    gap_json        TEXT,
    message         TEXT,
    checked_at      TEXT NOT NULL
);

-- 报表产物：文件只是归档，不是唯一数据源
CREATE TABLE report_artifacts (
    id              TEXT PRIMARY KEY,
    job_id          TEXT,
    run_id          TEXT,
    report_type     TEXT NOT NULL,           -- html/csv/md/json/pdf
    title           TEXT,
    storage_path    TEXT,
    file_size       INTEGER,
    checksum_sha256 TEXT,
    params_json     TEXT,
    created_at      TEXT NOT NULL
);
```

所有迁移必须幂等、可备份、可回滚；SQLite 旧库用 `PRAGMA table_info` 补列，PostgreSQL 迁移另行版本化。

### 6.3 数据分层

```text
原始层：原始行情、复权因子、公司行动、日历、股票池、分钟原始数据
标准层：统一代码/日期/单位/复权/缺失标记的日K与分钟K
指标层：MA/MACD/成交量指标、笔、中枢、分型、买卖点、背驰
应用层：信号、订单、成交、资金、持仓、净值、策略统计
产物层：HTML/CSV/Markdown/日志/归档
```

行情原始库必须只读打开；模拟盘业务库与行情库分离，禁止把 `market_archive.sqlite` 当业务库写入。

## 7. 后台页面与 API 规划

### 7.1 页面信息架构

建议逐步从单文件页面拆为：

1. **总览 Dashboard**：今日数据更新、定时任务状态、最近 job、失败/缺口、策略榜摘要；
2. **数据中心**：行情库大小/行数/日期覆盖、股票池、补录、分钟线状态、数据质量；
3. **任务中心**：任务列表、新建任务、股票池模式、费用/风控/时间窗口、调度配置；
4. **Job 详情**：
   - 概览：状态、进度、耗时、RSS、吞吐、收益/回撤/胜率；
   - 交易：订单、拒单、成交、资金流水、持仓、净值；
   - 图表：K 线、量能、中枢、笔、分型、买卖点、信号、MACD；
   - 策略：参数快照、股票池、版本、引擎版本；
   - 运行：job_runs、阶段耗时、日志、错误、心跳、重试；
   - 审计：job_events、重置/删除/归档记录；
5. **策略中心**：策略版本、参数对比、排行榜、样本量、容量、费用、回撤和推荐理由；
6. **报表中心**：动态查询结果 + 归档文件下载；
7. **系统设置**：数据源、调度、通知渠道、备份、安全和审计。

任务详情必须支持深链，例如：

```text
/?paper_job=<job_id>
```

页面刷新或分享链接后直接打开对应 job，不依赖临时 CSV 文件是否存在。

### 7.2 API 方向

当前已有：

- `GET /api/paper/jobs`
- `POST /api/paper/jobs`
- `GET /api/paper/jobs/<id>`
- `GET /api/paper/jobs/<id>/records`
- `GET /api/paper/jobs/<id>/chart`
- `GET /api/paper/jobs/<id>/run-status`
- `POST /api/paper/jobs/<id>/run|resume|reset|pause|stop`
- `GET /api/paper/strategy-leaderboard`

后续统一到版本化前缀，例如 `/api/v1/...`，并补齐：

- `GET /api/v1/jobs/<id>/events`
- `GET /api/v1/jobs/<id>/runs`
- `GET /api/v1/jobs/<id>/logs`（分页/尾部跟随）
- `GET /api/v1/jobs/<id>/metrics`
- `GET /api/v1/jobs/<id>/equity`
- `GET /api/v1/jobs/<id>/positions`
- `GET /api/v1/jobs/<id>/signals`
- `POST /api/v1/jobs/<id>/cancel`
- `GET /api/v1/job-definitions`
- `POST /api/v1/job-definitions`
- `GET /api/v1/data-quality`
- `GET /api/v1/reports`

实时进度优先用 SSE 或 WebSocket；当前 3 秒轮询可作为过渡方案。

### 7.3 前端技术选择

- 近期：保留原生 HTML/JS，先把任务详情、记录分页和图表闭环跑稳，避免在功能未定时过早重写。
- 中期：若页面继续膨胀，迁移到 **React + TypeScript + Vite + TanStack Query + ECharts/TradingView Lightweight Charts**；现有 `web/apps/toolbox` 可作为主应用承载。
- BFF 可选择 **Bun + Hono** 或 Node + Fastify：
  - 负责鉴权、会话、权限、请求校验、SSE/WebSocket、文件下载和外部通知；
  - 不承载复杂缠论计算和财务撮合；
  - Python 量化服务通过内部 API/队列/共享数据库协作。
- 图表优先使用成熟金融图表库，自行绘制中枢/笔/分型/MACD 作为增强层；当前 SVG 方案适合轻量内嵌和离线归档。

## 8. 策略统计与日报推荐

### 8.1 统计口径

策略排行榜不能只看总收益，至少同时展示：

- 样本任务数、完成数、合格样本数；
- 区间、交易日数、代码数、成交数、拒单数；
- 期末权益、总收益、年化、最大回撤、夏普、胜率、盈亏比；
- 费用、滑点、换手率、平均持仓天数、期末持仓；
- 最大单票仓位、资金利用率、容量限制；
- 数据缺口和成交假设限制。

样本不足、成交过少、数据不完整、回撤过大或费用后收益不稳健的策略，不应进入“推荐”。

### 8.2 推荐逻辑

日报推荐可采用可解释规则，而不是黑盒承诺：

```text
合格样本条件
  → 按风险调整收益排序（如夏普/收益回撤比）
  → 扣除费用与滑点
  → 检查样本数、成交数、回撤、换手率和容量
  → 输出 Top N、参数版本、适用市场状态、失效条件和风险提示
```

推荐结果必须标注：

- 历史回测/仿真，不代表未来；
- 不构成投资建议；
- 不自动下单；
- 若数据缺口或成交模型不完整，推荐等级降级为“研究观察”。

当前 `strategy_leaderboard()` 是该方向的第一版聚合，仅按策略版本汇总已完成且不少于 20 个交易日、有成交的任务；它还需要测试、参数快照展示和前端验证，不能视为最终推荐引擎。

## 9. 定时更新、补录与推送

### 9.1 数据更新与补录

需要把“外部命令是否成功”从配置字符串变成可观测 job：

- 记录命令、退出码、开始/结束时间、stdout/stderr、数据日期、行数和校验结果；
- 支持按日期范围补录；
- 补录前检查重复主键、复权口径、缺失代码和异常价格；
- 补录完成后触发指标重算和受影响区间的模拟盘重算；
- 归档重算必须先备份并保留审计。

### 9.2 推送

通知渠道分阶段：

1. 本地文件/目录归档；
2. JSON webhook；
3. 企业微信/飞书/邮件等实际渠道；
4. 附件上传（HTML/CSV/Markdown/日志）；
5. 推送失败重试、幂等去重和送达记录。

未配置渠道或凭据缺失时，任务应显示“仅本地归档/推送未配置”，不能声称已推送。

## 10. 安全、部署与运维

### 10.1 单机部署

- 默认绑定 `127.0.0.1`；
- 远端访问通过内网、VPN 或反向代理 + HTTPS；
- 单管理员口令使用强哈希，生产环境增加失败锁定、会话过期和审计；
- 密钥只放环境变量或本机受限配置，不写入聊天、日志、Git 或文档；
- SQLite/业务库定期备份，备份文件校验完整性并保留恢复演练记录；
- 行情库只读挂载，避免误写。

### 10.2 服务器部署

建议容器化：

```text
web：Bun/Node 或 Nginx + React 静态资源
api：Python FastAPI/内部 API
worker：Python 或 Go 任务消费者
scheduler：独立调度进程/队列调度器
postgres：任务、账本、策略、审计
redis：队列、锁、缓存（按需）
object-storage：报表、日志、备份
observability：日志、指标、链路追踪（按需）
```

一期不建议一上来就上完整 K8s；单机 Docker Compose + 定时备份 + 健康检查更符合当前规模。

### 10.3 可观测性

每个 job 至少记录：

- 状态、开始/结束、耗时、心跳、错误堆栈；
- 处理代码数、交易日数、行情行数、成交/拒单/信号数；
- RSS、CPU 时间、磁盘 IO、网络 IO（后续用 `psutil`/cgroup 采集）；
- 各阶段耗时；
- 日志文件路径和归档路径；
- 重试次数、等待时间、锁等待和队列延迟。

## 11. 分期路线图

### Phase 0：收尾当前网页闭环（建议立即完成）

- 重新运行完整 pytest、JS 语法检查和真实 HTTP 冒烟；
- 验证 MACD、`job_events`、性能字段、策略排行榜和重置归档；
- 修复失败项后提交到 `feature/chanlun-scanner`；
- 不推送 `main/master`；推送前核验 remote URL、分支和提交信息。

验收：

- 页面可按 `job_id` 打开详情；
- 交易、资金、信号、净值、持仓、图表可动态查询；
- 运行记录和操作时间线可见；
- 测试、提交、推送证据可核验。

### Phase 1：任务可观测与调度恢复

- 新增 `job_definitions`、调度器和 DB 队列；
- 服务重启后恢复/标记僵尸 run；
- 增加心跳、超时、重试、取消和日志尾读；
- 接入真实 17:30 触发结果和失败告警；
- 建立每日行情更新、补录、质量检查和产物归档。

验收：

- 定时任务实际触发并有 run 记录；
- 停机错过的任务可补跑；
- 失败可看到错误、重试和日志；
- 数据缺口在页面和报表中明确展示。

### Phase 2：指标持久化与性能优化

- 标准化日 K/分钟 K 数据层；
- 指标和缠论结构入库；
- 日面板/Parquet/DuckDB 分析加速；
- 分片、流式、checkpoint、批量写入和索引优化；
- 输出 50/200/500/全市场、多窗口前后对比。

验收：

- 同一 job 重复打开图表不重复全量计算；
- 全市场任务耗时、RSS、吞吐和阶段耗时可对比；
- 中断后可从 checkpoint 恢复；
- 指标结果与即时计算结果有一致性测试。

### Phase 3：模拟盘和策略优选闭环

- 完善手续费、印花税、滑点、涨跌停、停牌、流动性、退市和偏差模型；
- 支持策略参数版本、股票池快照、基准和多任务对比；
- 排行榜、推荐理由、样本保护和每日推荐报表；
- 动态网页为主，CSV/HTML/MD 仅作导出。

验收：

- 策略排名可复现、可追溯到参数版本和数据版本；
- 交易记录可从页面追溯到信号、K 线、中枢和成交；
- 报表推荐不出现收益承诺或自动下单。

### Phase 4：平台化与前端迁移（按需启动）

- 引入 Bun/Node BFF 与 React 主应用模块；
- 多用户、RBAC、HTTPS、审计和备份恢复；
- PostgreSQL/Redis/对象存储和 Docker Compose；
- 高吞吐采集/worker 可按 profiler 证据抽取为 Go 服务。

## 12. 待用户拍板的架构选择

1. **近期 Web 技术栈**：继续 Python 标准库/FastAPI，还是直接启动 Bun + React 新后台？
2. **数据库**：单机继续 SQLite，还是早期迁移 PostgreSQL 以支持多任务并发和多用户？
3. **调度与队列**：先用 DB 队列/系统 cron，还是直接上 Redis + Celery/Arq/Asynq？
4. **行情分析加速**：是否允许引入 DuckDB/Parquet/Polars 等第三方依赖？
5. **股票池口径**：约 773 个仅有新浪不复权代理数据的代码是否允许进入混合股票池，还是排除/单独标记？
6. **交易真实性范围**：优先补涨跌停/停牌/流动性，还是先补退市、幸存者偏差和历史成分股？
7. **推送渠道**：优先接入哪个渠道（飞书/企业微信/邮件/Webhook）以及是否允许上传报表附件？

## 13. 参考证据路径

- 主行情库：`/home/user/.doubao/agent_mode/workspace/data/market/data-archive/db/market_archive.sqlite`
- 全市场结果：`.scratch/perf/fullmarket/fullmarket_result.json`
- 全市场运行日志：`.scratch/perf/fullmarket/run.log`
- 全市场运行时库：`.scratch/perf/fullmarket/paper_fullmarket.sqlite`
- 性能矩阵：`.scratch/perf/panel_baseline_matrix_streamwip.json/.csv/.md`、`engine_matrix_iso_1y.json`、`engine_matrix_iso_500_full.json`
- Reset 验证：`.scratch/cli_reset_verify/`
- 分钟线空数据证据：`.scratch/nightly/minute.sqlite`、`.scratch/nightly/aggregate_minutes_empty_20261231T162634.json`
- 定时配置：`.scratch/nightly/full_config.json`
- 网页冒烟库：`.scratch/web_smoke/paper_web_smoke.sqlite`
- 缠论口径：`docs/CHANLUN_RULES.md`
- 旧架构说明：`docs/ARCHITECTURE.md`

> 注：`.scratch/` 当前被 git 忽略。若需要把性能证据、运行时库或报表纳入长期交付，应复制到仓库内受控目录、私有对象存储或独立证据包，并确认不含密钥和个人敏感信息。
