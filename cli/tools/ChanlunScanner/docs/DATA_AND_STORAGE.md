# 数据、存储与迁移

## 1. 行情只读库

- 路径：`/home/user/.doubao/agent_mode/workspace/data/market/data-archive/db/market_archive.sqlite`
- 体积：约 2.33GiB；2027-01-01 11:00 在线备份后 `PRAGMA quick_check=ok`。
- 当前主表：`kline_agg`，2027-01-01 11:12 实测 **11,229,602 行 / 5,596 只代码**，最新交易日为 `2026-12-30`；2026-12-31 增量仍需单独确认/导入。
- 主要来源：
  - Wind 前复权：`adjustment_type='0'`，含成交额、换手率、均价等字段。
  - 新浪公开日 K：`adjustment_type='2'`，不复权；部分成交额/换手率字段可能为 NULL。
- 其他表：`stock_master`、`ingest_batch`、`data_source_snapshot`、`archive_manifest`、`minute_kline`、`corporate_event`、`adjustment_meta`、`snapshot_indicator`、`ingest_error`。
- 2026-12-31 实测行情归档库中的 `minute_kline` 为 0 行；夜间分钟运行库 `.scratch/nightly/minute.sqlite` 中的 `kline_min` 也为 0 行。分钟聚合命令的 `--db` 应指向分钟运行库。周/月派生数据默认写独立库 `kline_agg_higher`，不写主库 `period=11/12`。

行情库只允许只读访问。扫描器、模拟盘和导出脚本不得对该库执行迁移、删除或写入。

## 2. 外部数据归档目录

```text
/home/user/.doubao/agent_mode/workspace/data/market/data-archive/
├── db/market_archive.sqlite
├── archive/                  # 历史整库归档
├── exports/wind/             # Wind 导出 JSON
├── scripts/                  # 入库、导出、校验脚本
├── cache/                    # 导出给扫描器的 JSON 缓存
├── logs/                     # Wind 抓取状态等
└── scratch/                  # 外部运行暂存
```

已存在历史整库归档：`archive/20261230-172128/market_archive.sqlite`（约 1.15GiB）。

2027-01-01 wave34 后备份位于 `backups/20270101T031436Z-post-wave34-20270101-1112/market_archive.sqlite`（2,481,049,600 字节，quick_check=ok，11,229,602 行 / 5,596 只 / 最新日 2026-12-30，43 个批次、0 个导入错误）；早前 11:00 快照为 `backups/manual-20270101-1100/market_archive.sqlite`（2,463,313,920 字节）。

仓库内 `data_archive/` 只跟踪清单、脚本和说明；数据库、缓存、导出、日志和大报告默认不入库。

## 3. 模拟盘业务库

- 代码默认路径：`~/.local/share/wadetoolbox/paper-trading/paper.db`；2026-12-31 收口时该默认文件在本机不存在，实际性能/模拟证据库位于 `.scratch/perf/...`，运行时应显式传 `--db` 或设置 `PAPER_TRADING_DB`。
- 覆盖顺序：`--db` > `PAPER_TRADING_DB` > 默认路径。
- 仓库内联调试可使用 `.runtime/paper.db`（已忽略）。
- 当前代码 schema：`src/chanlunascan/paper_trading/db.py` 中 `SCHEMA_VERSION=5`；`schema/migrations/paper_trading_schema.sql` 含 **17 张表**，`migrate_schema()` 会幂等建表并补跑 v2–v5 迁移。
- 本机历史性能库 `.scratch/perf/fullmarket/paper_fullmarket.sqlite` 在 2026-12-31 只读核验时仍为 **v1、14 张表**；本轮未以写模式打开，因此未迁移。复用前先备份/导出，再用当前 CLI 触发迁移并核对 `schema_migrations`、表数和关键数据。

| 分组 | 表 |
| --- | --- |
| 版本与策略 | `schema_migrations`、`strategies`、`strategy_versions` |
| 任务与宇宙 | `paper_jobs`、`job_universe`、`job_parameters`、`job_runs`、`job_events` |
| 信号与交易 | `signal_events`、`orders`、`fills`、`positions`、`cash_ledger`、`equity_snapshots` |
| 适配、日志与审计 | `stock_strategy_fit`、`app_logs`、`cleanup_audit` |

v5 关键变化：`positions.highest_price`、`positions.bars_held`，用于移动止盈和最大持有天数。旧库首次用新代码打开时幂等迁移；`strategy_versions.fingerprint` 用于同参数版本复用。

本地全市场性能证据库位于 `.scratch/perf/fullmarket/paper_fullmarket.sqlite`（约 371MB，历史 v1/14 表），另有费用修复前副本；它们是 ignored 运行产物，不是默认生产库，也不应被当作已完成真实大库备份或当前 v5 schema 证据。

## 4. 报告与研究产物

- 夜间扫描产物：`.scratch/nightly/reports/nightly/<YYYY-MM-DD>/`，包含 JSON、CSV、HTML、Markdown 和 manifest。
- 全市场模拟/性能产物：`.scratch/perf/fullmarket/reports/`，包含成交、资金、权益、持仓 CSV 和对比 HTML/MD。
- 研究报告大目录：`/home/user/.doubao/agent_mode/workspace/data/strategy-reports/strategy-backtest-20261231/`，包含原始结果 CSV、图表、数据质量表和架构文档。
- 仓库内历史批次：`docs/strategy-backtest/`；早期架构规划在 `docs/strategy-backtest/architecture/`，其 M0–M6 表述已被当前 `ROADMAP.md` 取代，仅保留追溯价值。

这些 CSV、HTML、Markdown、JSON 报告和 SQLite 数据库均属于证据/交付物，清理时不得按“临时文件”直接删除。

## 5. 备份、导出与恢复

### 5.1 行情库

```bash
PYTHONPATH=src python3 scripts/backup_market_db.py \
  --db "$MARKET_DB" \
  --out-dir "$DATA_DIR/backups" \
  --label daily
```

也可使用 Scanner 内置 `backup` 命令；两者都不应在未确认保留策略时删除旧备份。脚本写入 `manifest.json`（路径、字节数、时间、关键表行数和 quick_check）；若需要 SHA256，可另行对备份文件计算并追加 manifest。

整库归档脚本：

```bash
python3 /home/user/.doubao/agent_mode/workspace/data/market/data-archive/scripts/export_archive.py \
  --db "$MARKET_DB"
```

它会生成整库 SQLite、分表 CSV、manifest 和可选 tar.gz；大库执行前确认空间。

### 5.2 业务库

```bash
PYTHONPATH=src python3 -m chanlunascan.paper_trading.cli \
  --db "$PAPER_DB" export-db \
  --out-dir <export-dir> \
  --formats csv,jsonl,sql
```

导出内容包括各表 CSV、JSONL、SQL dump 和 manifest。自动化测试已验证可从 SQL dump 在全新 SQLite 中恢复，并核对 schema 版本、行数和关键记录；但真实约 371MB 性能库的全量导出恢复仍需手动演练。

### 5.3 恢复原则

1. 先在临时目录恢复，不覆盖现有库。
2. 校验 `PRAGMA quick_check`、schema 版本、表行数、SHA256/manifest。
3. 核对关键 job、strategy version、信号、成交和资金流水。
4. 确认应用连接字符串和只读行情库路径后再切回生产配置。
5. 恢复操作前保留原库和备份，不使用 `rm` 清理未知数据库。

## 6. 清理策略

2026-12-31 收口时已删除可重建的 `__pycache__/*.pyc`、`.pytest_cache`、`scratch/backtest_cache` JSON 缓存和部分临时测试日志；删除文件清单与 SHA256 保存在：

```text
/home/user/.doubao/agent_mode/workspace/data/runtime-archives/cleanup-20261231/
```

以下内容默认保留：

- 所有 SQLite 数据库、WAL/SHM 和备份；
- CSV、JSON/JSONL、HTML、Markdown 正式报告；
- schema、迁移、配置、源码、测试和清单；
- 夜间 runstate、ledger、lock 和报告目录；
- 无法确认是否可重建的 scratch 脚本、日志和归档。

若未来需要释放 `.scratch/perf` 空间，应先复制或确认保留关键 MD/CSV/JSON 报告与 manifest，再由人工明确删除对应性能数据库；不要在未确认前执行 `rm -rf .scratch`。
