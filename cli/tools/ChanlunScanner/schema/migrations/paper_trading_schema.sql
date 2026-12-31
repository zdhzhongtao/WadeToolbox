-- =============================================================================
-- 模拟盘业务库 DDL 草案（SQLite 3.35+）
-- 文件名: paper_trading_schema.sql
-- 用途:   为“可配置模拟盘 + 策略/缠论信号持久化 + 多任务对比 + 一键清理”
--         提供独立业务库结构。
-- 边界:   1) 本脚本只创建模拟盘库（建议 work/paper_trading/db/paper.db），
--            绝不触碰行情源库 market_archive.sqlite 的任何表。
--         2) 订单/成交/权益属于财务派生记录，默认只允许“归档/软删除”；
--            物理删除仅能由一键清理在“先备份 + 预览 + 二次确认 + 审计”后执行。
--         3) 策略版本不可变（immutable snapshot）：任务与信号引用版本，
--            改参数只能新增版本，不能覆盖旧版本。
-- 约定:   主键 TEXT UUID；时间戳 ISO8601 字符串（与现有 init_db.py 一致）；
--         布尔用 INTEGER 0/1；金额 REAL（应用层用 Decimal/分 做精度兜底）。
-- 执行:   sqlite3 paper.db < paper_trading_schema.sql
--         或由 work/paper_trading/app/db.py 启动时幂等执行（CREATE IF NOT EXISTS）。
-- =============================================================================

PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;
PRAGMA busy_timeout = 10000;

-- -----------------------------------------------------------------------------
-- 0. 迁移元信息
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS schema_migrations (
    version      INTEGER PRIMARY KEY,
    applied_at   TEXT NOT NULL,
    description  TEXT
);

-- -----------------------------------------------------------------------------
-- 1. 策略与不可变版本
--    strategies: 策略元数据（可软删除）；strategy_versions: 参数/费用/引擎版本快照
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS strategies (
    id            TEXT PRIMARY KEY,
    name          TEXT NOT NULL UNIQUE,          -- 注册名，如 chanlun / ema / macd
    title         TEXT,
    description   TEXT,
    strategy_type TEXT NOT NULL DEFAULT 'technical', -- technical/chanlun/custom
    param_schema  TEXT,                            -- JSON Schema（前端表单校验）
    default_params TEXT,                           -- 默认参数 JSON
    enabled       INTEGER NOT NULL DEFAULT 1,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    deleted_at    TEXT                             -- 软删除；历史版本保留
);

CREATE TABLE IF NOT EXISTS strategy_versions (
    id                TEXT PRIMARY KEY,
    strategy_id       TEXT NOT NULL,
    version           INTEGER NOT NULL,           -- 同一策略内自增
    params_json       TEXT NOT NULL,              -- 完整参数快照（含缠论引擎参数）
    cost_config_json  TEXT,                        -- 佣金/印花税/滑点/最低佣金
    risk_config_json  TEXT,                        -- 止损/止盈/移动止盈/超时
    engine_code_version TEXT,                      -- 引擎代码版本/git 描述（不依赖 git 也可填 hash）
    fingerprint         TEXT,                      -- 策略/费用/风险参数指纹；同指纹复用不可变版本
    data_universe_snapshot_json TEXT,              -- 宇宙口径快照（可选，见 job_universe）
    sample_start      TEXT,                        -- 研究/回测样本起点（可空）
    sample_end        TEXT,
    note              TEXT,
    created_at        TEXT NOT NULL,
    UNIQUE (strategy_id, version),
    FOREIGN KEY (strategy_id) REFERENCES strategies(id) ON DELETE RESTRICT
);
CREATE INDEX IF NOT EXISTS idx_strategy_versions_strategy ON strategy_versions(strategy_id, version);
CREATE UNIQUE INDEX IF NOT EXISTS uq_strategy_versions_fingerprint
    ON strategy_versions(strategy_id, fingerprint)
    WHERE fingerprint IS NOT NULL;

-- -----------------------------------------------------------------------------
-- 2. 模拟任务（单股/多股）与宇宙快照
--    paper_jobs: 一个任务 = 一个独立模拟组合；状态机见 CHECK。
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS paper_jobs (
    id                  TEXT PRIMARY KEY,
    name                TEXT NOT NULL,            -- 用户可见任务名（可重复改名）
    description         TEXT,
    strategy_version_id TEXT NOT NULL,
    universe_mode       TEXT NOT NULL DEFAULT 'multi', -- single / multi / pool_file
    benchmark_code      TEXT,                      -- 对比基准（可空；当前无指数数据时允许 NULL）
    initial_cash        REAL NOT NULL DEFAULT 1000000.0,
    currency            TEXT NOT NULL DEFAULT 'CNY',
    max_positions       INTEGER NOT NULL DEFAULT 20,
    target_weight       REAL NOT NULL DEFAULT 0.05,
    lot_size            INTEGER NOT NULL DEFAULT 100,
    entry_valid_days    INTEGER NOT NULL DEFAULT 5,
    exit_max_wait_days  INTEGER NOT NULL DEFAULT 15,
    status              TEXT NOT NULL DEFAULT 'draft',
        -- draft=未启动; running=运行中; paused=手动暂停; stopped=已停止(可归档);
        -- completed=按区间自然结束; error=异常（可重试）
    started_at         TEXT,
    stopped_at         TEXT,
    last_trade_date     TEXT,                      -- 断点：最近已结算交易日
    last_run_id        TEXT,
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL,
    deleted_at          TEXT,                       -- 软删除；列表默认过滤
    FOREIGN KEY (strategy_version_id) REFERENCES strategy_versions(id) ON DELETE RESTRICT,
    CHECK (status IN ('draft','running','paused','stopped','completed','error'))
);
CREATE INDEX IF NOT EXISTS idx_paper_jobs_status ON paper_jobs(status, deleted_at);
CREATE INDEX IF NOT EXISTS idx_paper_jobs_version ON paper_jobs(strategy_version_id);

-- 任务宇宙：创建时快照（单股=1 行，多股=N 行）。
-- 即使后续股票退市/改名/被移出清单，任务仍保留当时的代码与名称，保证历史可复现。
CREATE TABLE IF NOT EXISTS job_universe (
    id              TEXT PRIMARY KEY,
    job_id          TEXT NOT NULL,
    wind_code       TEXT NOT NULL,               -- 如 600519.SH
    name_snapshot   TEXT,
    exchange        TEXT,
    board           TEXT,
    added_at        TEXT NOT NULL,               -- 加入任务的时间
    effective_from  TEXT,                         -- 宇宙生效日（可用于区间过滤）
    effective_to    TEXT,
    source          TEXT DEFAULT 'manual',       -- manual/pool_file/active_flag
    membership_json TEXT,                         -- 加入时的 active_flag/trade_status 等快照
    UNIQUE (job_id, wind_code, effective_from),
    FOREIGN KEY (job_id) REFERENCES paper_jobs(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_job_universe_job ON job_universe(job_id);
CREATE INDEX IF NOT EXISTS idx_job_universe_code ON job_universe(wind_code);

-- 任务级参数覆盖（可选；不覆盖时使用 strategy_versions.params_json）。
-- 同一 key 可随时间生效（effective_from/effective_to），满足“运行中改参”的审计需求；
-- 注意：已经产生的订单/持仓仍引用其成交时的版本与参数，不随后续修改而变化。
CREATE TABLE IF NOT EXISTS job_parameters (
    id              TEXT PRIMARY KEY,
    job_id          TEXT NOT NULL,
    param_key       TEXT NOT NULL,
    param_value     TEXT NOT NULL,               -- JSON 标量
    effective_from  TEXT NOT NULL,
    effective_to    TEXT,
    created_at     TEXT NOT NULL,
    UNIQUE (job_id, param_key, effective_from),
    FOREIGN KEY (job_id) REFERENCES paper_jobs(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_job_parameters_job ON job_parameters(job_id, param_key);

-- -----------------------------------------------------------------------------
-- 3. 信号事件（缠论/通用策略）
--    关键：区分“结构端点”和“确认后可执行信号”，前端不得把端点当成交点。
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS signal_events (
    id                      TEXT PRIMARY KEY,
    job_id                  TEXT NOT NULL,
    strategy_version_id     TEXT NOT NULL,
    wind_code               TEXT NOT NULL,
    kind                    TEXT NOT NULL,        -- buy1/buy2/sell1/sell2/entry/exit...
    direction               TEXT NOT NULL,        -- buy/sell
    signal_date             TEXT NOT NULL,        -- 信号日（端点日/确认日由下面字段区分）
    endpoint_date           TEXT,                  -- 背驰/结构端点日
    fractal_confirm_date    TEXT,                  -- 分型确认日
    turn_confirm_date       TEXT,                  -- 反向笔确认日（一类点保守口径）
    confirm_date            TEXT,                  -- 综合确认日（可执行判定基准）
    confirmed               INTEGER NOT NULL DEFAULT 0,
    executable              INTEGER NOT NULL DEFAULT 0, -- 确认且在可交易窗口内、可挂次日单
    confirm_mode            TEXT,                  -- turn_reverse_stroke/endpoint_fractal/unconfirmed/ma_cross_close_approx
    exec_note               TEXT,                  -- 可执行口径说明（近似/待主数据/次日开盘约束等）
    endpoint_price          REAL,
    signal_price            REAL,                  -- 信号参考价（确认日收盘或端点价，按口径注明）
    strength                REAL,
    reason                  TEXT,
    payload_json            TEXT,                  -- 笔/中枢/背驰等结构明细
    first_seen_at           TEXT NOT NULL,
    UNIQUE (job_id, wind_code, kind, endpoint_date, strategy_version_id),
    FOREIGN KEY (job_id) REFERENCES paper_jobs(id) ON DELETE CASCADE,
    FOREIGN KEY (strategy_version_id) REFERENCES strategy_versions(id) ON DELETE RESTRICT,
    CHECK (direction IN ('buy','sell'))
);
CREATE INDEX IF NOT EXISTS idx_signal_job_date ON signal_events(job_id, signal_date);
CREATE INDEX IF NOT EXISTS idx_signal_code_date ON signal_events(wind_code, signal_date);
CREATE INDEX IF NOT EXISTS idx_signal_executable ON signal_events(job_id, executable, confirm_date);

-- -----------------------------------------------------------------------------
-- 4. 订单、成交、持仓、现金
--    orders/fills 为财务记录：默认 RESTRICT 防误删；一键清理须先删 fills 再删 orders，
--    且必须先备份并写 cleanup_audit。
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS orders (
    id                  TEXT PRIMARY KEY,
    job_id              TEXT NOT NULL,
    signal_event_id    TEXT,                       -- 来源信号（手动单可为 NULL）
    wind_code           TEXT NOT NULL,
    side                TEXT NOT NULL,            -- buy/sell
    order_type          TEXT NOT NULL DEFAULT 'market_open', -- 首期仅次日开盘模拟
    intended_date       TEXT NOT NULL,            -- 计划成交日（信号次日）
    submit_date         TEXT,
    fill_date           TEXT,
    status              TEXT NOT NULL DEFAULT 'pending',
        -- pending 待成交; filled 已成交; partial 部分成交(预留);
        -- canceled 撤销; rejected 拒单(涨跌停/停牌/流动性/资金/持仓不足)
    reject_reason       TEXT,
    requested_shares    INTEGER,
    filled_shares       INTEGER NOT NULL DEFAULT 0,
    limit_price         REAL,                      -- 挂单价（首期为次日开盘价+滑点模型）
    avg_fill_price      REAL,
    fees                REAL NOT NULL DEFAULT 0,   -- 佣金+印花税等合计
    idempotency_key     TEXT NOT NULL,            -- 幂等键：job+signal+side+intended_date
    frozen_shares       INTEGER NOT NULL DEFAULT 0, -- 挂单时冻结的可卖数量（卖出冻结）
    last_wait_date      TEXT,                      -- 最近一次因停牌/缺bar/未到期而等待的交易日
    wait_reason         TEXT,                       -- 等待原因（no_quote_suspended_or_missing_bar 等）
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL,
    UNIQUE (job_id, idempotency_key),
    FOREIGN KEY (job_id) REFERENCES paper_jobs(id) ON DELETE CASCADE,
    FOREIGN KEY (signal_event_id) REFERENCES signal_events(id) ON DELETE SET NULL,
    CHECK (side IN ('buy','sell')),
    CHECK (status IN ('pending','filled','partial','canceled','rejected'))
);
CREATE INDEX IF NOT EXISTS idx_orders_job_status ON orders(job_id, status, intended_date);
CREATE INDEX IF NOT EXISTS idx_orders_code_date ON orders(wind_code, fill_date);

CREATE TABLE IF NOT EXISTS fills (
    id              TEXT PRIMARY KEY,
    order_id        TEXT NOT NULL,
    job_id          TEXT NOT NULL,               -- 冗余便于按任务清理/查询
    wind_code       TEXT NOT NULL,
    fill_date       TEXT NOT NULL,
    fill_price      REAL NOT NULL,               -- 含滑点成交价
    shares          INTEGER NOT NULL,
    gross_amount    REAL NOT NULL,
    commission      REAL NOT NULL DEFAULT 0,
    stamp_tax       REAL NOT NULL DEFAULT 0,
    slippage_cost   REAL NOT NULL DEFAULT 0,
    net_amount      REAL NOT NULL,               -- 买入为现金流出，卖出为现金流入
    liquidity_status TEXT,                        -- wind_amount/proxy_volume_price/...
    created_at      TEXT NOT NULL,
    UNIQUE (order_id),                            -- 首期每日开盘一次性成交，一单对一成交
    FOREIGN KEY (order_id) REFERENCES orders(id) ON DELETE RESTRICT,
    FOREIGN KEY (job_id) REFERENCES paper_jobs(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_fills_job_date ON fills(job_id, fill_date);
CREATE INDEX IF NOT EXISTS idx_fills_code_date ON fills(wind_code, fill_date);

-- 持仓为任务×股票的当前状态（每日结算更新）。
CREATE TABLE IF NOT EXISTS positions (
    id                  TEXT PRIMARY KEY,
    job_id              TEXT NOT NULL,
    wind_code           TEXT NOT NULL,
    shares              INTEGER NOT NULL DEFAULT 0,
    available_shares    INTEGER NOT NULL DEFAULT 0, -- A股 T+1：当日买入次日才可卖（含卖出冻结后的可卖余量）
    frozen_shares       INTEGER NOT NULL DEFAULT 0, -- 未成交卖出挂单冻结数量
    avg_cost            REAL NOT NULL DEFAULT 0,   -- 含费用的每股成本
    cost_amount         REAL NOT NULL DEFAULT 0,
    last_price          REAL,
    market_value        REAL,
    unrealized_pnl      REAL,
    realized_pnl        REAL NOT NULL DEFAULT 0,
    first_entry_date    TEXT,
    highest_price       REAL,
    bars_held           INTEGER NOT NULL DEFAULT 0,
    last_update_date    TEXT,
    updated_at          TEXT NOT NULL,
    UNIQUE (job_id, wind_code),
    FOREIGN KEY (job_id) REFERENCES paper_jobs(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_positions_job ON positions(job_id);

-- 资金流水（可选但强烈建议）：入金/出金/买入/卖出/费用/分红等。
CREATE TABLE IF NOT EXISTS cash_ledger (
    id              TEXT PRIMARY KEY,
    job_id          TEXT NOT NULL,
    trade_date      TEXT NOT NULL,
    change_type     TEXT NOT NULL,               -- deposit/withdraw/buy/sell/fee/dividend/interest
    amount          REAL NOT NULL,               -- 正=流入，负=流出
    balance_after  REAL,
    ref_order_id    TEXT,
    note            TEXT,
    created_at      TEXT NOT NULL,
    FOREIGN KEY (job_id) REFERENCES paper_jobs(id) ON DELETE CASCADE,
    FOREIGN KEY (ref_order_id) REFERENCES orders(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_cash_job_date ON cash_ledger(job_id, trade_date);

-- -----------------------------------------------------------------------------
-- 5. 每日权益快照（模拟盘净值/回撤/对比口径来源）
--    唯一 (job_id, trade_date) 保证同一日重复结算幂等。
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS equity_snapshots (
    id                  TEXT PRIMARY KEY,
    job_id              TEXT NOT NULL,
    trade_date         TEXT NOT NULL,
    cash                REAL NOT NULL,
    market_value        REAL NOT NULL,
    equity              REAL NOT NULL,
    total_pnl           REAL,
    daily_return       REAL,
    drawdown           REAL,
    position_count     INTEGER NOT NULL DEFAULT 0,
    gross_exposure      REAL,
    benchmark_equity   REAL,                      -- 可选基准净值（当前无指数时 NULL）
    created_at          TEXT NOT NULL,
    UNIQUE (job_id, trade_date),
    FOREIGN KEY (job_id) REFERENCES paper_jobs(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_equity_job_date ON equity_snapshots(job_id, trade_date);

-- -----------------------------------------------------------------------------
-- 6. 任务运行记录（调度/锁/断点/重试/日志）
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS job_runs (
    id              TEXT PRIMARY KEY,
    job_id          TEXT,                         -- 系统级任务（如增量拉取）可为 NULL
    run_type        TEXT NOT NULL,               -- daily_settle/incremental_ingest/backup/cleanup/manual
    status          TEXT NOT NULL DEFAULT 'running', -- running/success/failed/partial/skipped
    lock_token      TEXT UNIQUE,                  -- 分布式/进程内锁令牌；超时可接管
    trigger         TEXT,                         -- scheduler/manual/retry
    started_at      TEXT NOT NULL,
    heartbeat_at    TEXT,
    finished_at     TEXT,
    trade_date      TEXT,                         -- 本次处理到的交易日（断点）
    processed_codes INTEGER DEFAULT 0,
    success_count   INTEGER DEFAULT 0,
    failed_count    INTEGER DEFAULT 0,
    duration_seconds REAL,                          -- 本次运行墙钟耗时
    peak_rss_mb     REAL,                           -- 进程/采样峰值 RSS（口径见 metrics_json）
    rows_per_second REAL,                           -- 行情行/秒（可获得时）
    metrics_json    TEXT,                           -- 成交/信号/权益/行情源/阶段耗时等灵活指标
    stage_timings_json TEXT,                        -- 分阶段耗时（取数/信号/撮合/落库等）
    error_summary   TEXT,
    log_path        TEXT,
    retry_of_run_id TEXT,
    created_at      TEXT NOT NULL,
    FOREIGN KEY (job_id) REFERENCES paper_jobs(id) ON DELETE SET NULL,
    CHECK (status IN ('running','success','failed','partial','skipped'))
);
CREATE INDEX IF NOT EXISTS idx_runs_job_started ON job_runs(job_id, started_at);
CREATE INDEX IF NOT EXISTS idx_runs_status_heartbeat ON job_runs(status, heartbeat_at);

-- -----------------------------------------------------------------------------
-- 7. 一键清理审计（append-only，不随任务删除；job 名做快照）
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cleanup_audit (
    id              TEXT PRIMARY KEY,
    operated_at     TEXT NOT NULL,
    operator        TEXT,                         -- 本地用户/令牌标识
    scope           TEXT NOT NULL,                -- all_runs_data / job_derived / job_hard_delete / strategies
    job_id          TEXT,                         -- 单任务清理时记录；全局为 NULL
    job_name_snapshot TEXT,
    backup_path     TEXT,                         -- 清理前备份文件/归档目录
    deleted_counts_json TEXT NOT NULL,           -- 各表删除行数
    retained_counts_json TEXT,                    -- 保留行数（如策略版本）
    confirm_text    TEXT,                         -- 用户输入的二次确认内容
    note            TEXT
);
CREATE INDEX IF NOT EXISTS idx_cleanup_time ON cleanup_audit(operated_at);
CREATE INDEX IF NOT EXISTS idx_cleanup_job ON cleanup_audit(job_id);

-- -----------------------------------------------------------------------------
-- 7b. 任务操作时间线：建任务、启动、完成、失败、暂停、停止、重置等。
--     与 job_runs 互补：job_runs 记录一次执行的性能/计数，job_events 记录人工/系统动作。
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS job_events (
    id              TEXT PRIMARY KEY,
    job_id          TEXT,
    run_id          TEXT,
    event_type      TEXT NOT NULL,
    status          TEXT,
    message         TEXT,
    metrics_json    TEXT,
    created_at      TEXT NOT NULL,
    FOREIGN KEY (job_id) REFERENCES paper_jobs(id) ON DELETE CASCADE,
    FOREIGN KEY (run_id) REFERENCES job_runs(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_job_events_job_time ON job_events(job_id, created_at);
CREATE INDEX IF NOT EXISTS idx_job_events_run ON job_events(run_id);

-- -----------------------------------------------------------------------------
-- 8. 便捷视图：任务最新权益与持仓（API 可直接使用）
-- -----------------------------------------------------------------------------
CREATE VIEW IF NOT EXISTS v_job_latest_equity AS
SELECT e.job_id,
       e.trade_date AS latest_trade_date,
       e.cash, e.market_value, e.equity, e.daily_return, e.drawdown,
       e.position_count
FROM equity_snapshots e
JOIN (
    SELECT job_id, MAX(trade_date) AS max_date
    FROM equity_snapshots GROUP BY job_id
) m ON m.job_id = e.job_id AND m.max_date = e.trade_date;

CREATE VIEW IF NOT EXISTS v_job_positions AS
SELECT p.*, j.name AS job_name, j.status AS job_status
FROM positions p
JOIN paper_jobs j ON j.id = p.job_id
WHERE p.shares > 0 AND j.deleted_at IS NULL;

-- -----------------------------------------------------------------------------
-- 9. 更新时间戳触发器（仅维护 updated_at，不做级联删除）
-- -----------------------------------------------------------------------------
CREATE TRIGGER IF NOT EXISTS trg_strategies_updated
    AFTER UPDATE ON strategies BEGIN
    UPDATE strategies SET updated_at = datetime('now') WHERE id = NEW.id;
END;
CREATE TRIGGER IF NOT EXISTS trg_paper_jobs_updated
    AFTER UPDATE ON paper_jobs BEGIN
    UPDATE paper_jobs SET updated_at = datetime('now') WHERE id = NEW.id;
END;
CREATE TRIGGER IF NOT EXISTS trg_orders_updated
    AFTER UPDATE ON orders BEGIN
    UPDATE orders SET updated_at = datetime('now') WHERE id = NEW.id;
END;

-- -----------------------------------------------------------------------------
-- 10. 个股-策略适配评分与通用应用日志（v4）
--     评分是离线规则研究结果；不代表收益预测、成交保证或自动交易建议。
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS stock_strategy_fit (
    id                      TEXT PRIMARY KEY,
    snapshot_date           TEXT NOT NULL,
    wind_code               TEXT NOT NULL,
    strategy_name           TEXT NOT NULL,
    strategy_version_id     TEXT,
    score                   REAL NOT NULL DEFAULT 0,
    tier                    TEXT NOT NULL DEFAULT 'insufficient_data',
    confidence              REAL NOT NULL DEFAULT 0,
    reasons_json            TEXT,
    features_json           TEXT,
    data_status             TEXT NOT NULL DEFAULT 'unknown',
    created_at              TEXT NOT NULL,
    UNIQUE (snapshot_date, wind_code, strategy_name),
    FOREIGN KEY (strategy_version_id) REFERENCES strategy_versions(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_stock_fit_date_code
    ON stock_strategy_fit(snapshot_date, wind_code);
CREATE INDEX IF NOT EXISTS idx_stock_fit_strategy_score
    ON stock_strategy_fit(strategy_name, score DESC);

CREATE TABLE IF NOT EXISTS app_logs (
    id              TEXT PRIMARY KEY,
    created_at      TEXT NOT NULL,
    level           TEXT NOT NULL DEFAULT 'INFO',
    component       TEXT NOT NULL DEFAULT 'paper',
    event_type      TEXT,
    job_id          TEXT,
    run_id          TEXT,
    message         TEXT NOT NULL,
    details_json    TEXT,
    FOREIGN KEY (job_id) REFERENCES paper_jobs(id) ON DELETE CASCADE,
    FOREIGN KEY (run_id) REFERENCES job_runs(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_app_logs_time ON app_logs(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_app_logs_job ON app_logs(job_id, created_at);
CREATE INDEX IF NOT EXISTS idx_app_logs_level ON app_logs(level, created_at);

-- =============================================================================
-- 清理执行顺序（应用层单事务实现，本文件仅为规范）：
-- 模式 A：清空某任务运行数据、保留任务配置与策略版本
--   1) 校验 backup_path 已生成且校验通过；
--   2) 计算各表将删行数并展示给用户，二次确认；
--   3) 按外键依赖顺序删除：
--      cash_ledger → fills → orders → positions → equity_snapshots
--      → signal_events → job_parameters → job_universe → job_runs(可选保留审计)
--   4) 重置 paper_jobs 状态为 draft、last_trade_date=NULL、last_run_id=NULL；
--   5) 写入 cleanup_audit（scope='job_derived'）；提交；可选 VACUUM。
--
-- 模式 B：硬删除任务及其全部派生数据（含宇宙/参数），保留策略与版本
--   1) 同备份与确认；
--   2) 直接 DELETE FROM paper_jobs WHERE id=?（子表 ON DELETE CASCADE 自动清理：
--      job_universe/job_parameters/signal_events/orders/fills/positions/
--      equity_snapshots/cash_ledger）；
--   3) job_runs 因 ON DELETE SET NULL 保留为系统审计；cleanup_audit 无外键，永久保留；
--   4) cleanup_audit.scope='job_hard_delete'。
--
-- 模式 C：全局清理所有模拟运行数据
--   仅删派生表，保留 strategies/strategy_versions；写一条 scope='all_runs_data'。
--
-- 禁止事项：
--   * 本库连接不得对 market_archive.sqlite 执行任何 DELETE/DROP/UPDATE；
--   * 不删除 strategies/strategy_versions（除非显式 scope='strategies' 且二次确认，
--     且被引用版本因 ON DELETE RESTRICT 无法删除，需先处理引用任务）；
--   * 已成交 fills 不做无备份物理删除；建议先导出 JSON/CSV 归档。
-- =============================================================================
