# A 股全市场数据归档

本目录保存全市场股票清单、本地 SQLite 归档库的建库/入库/导出脚本。数据库、原始响应和缓存体积较大，不提交 Git；在本机或目标机器上按下面流程重建。

## 目录

- `list/pool_full_market.txt`：5584 只全市场代码清单（沪市 2318、深市 2906、北交所 360）。
- `list/a_share_universe_full_20261230.csv`：带名称、交易所、板块等字段的清单。
- `scripts/init_db.py`：创建 SQLite 表并写入股票主数据。
- `scripts/ingest_sina.py`：公开日 K 备用源，支持限速、断点续传和错误记录。
- `scripts/ingest_wind_export.py`：Wind 导出 JSON 入库。
- `scripts/export_cache_for_scanner.py`：把 SQLite 合并导出为扫描器缓存 JSON。
- `scripts/export_archive.py`：备份数据库、导出 CSV、生成清单和校验值。
- `scripts/run_stats.py`：统计覆盖情况和数据缺口。
- `scripts/db_reader.py`：扫描/回测读取辅助。

## 推荐本地布局

```text
data_archive/
├── db/market_archive.sqlite
├── cache/                 # export_cache_for_scanner.py 生成
├── exports/wind/
├── exports/sina_raw/
├── logs/
└── archive/
```

## 扫描器接入

从仓库根目录运行：

```bash
./chanlunascan.sh scan \
  --config config/full_market.json \
  --no-html
```

`config/full_market.json` 中把 `data.cache_dir` 指向本机 `data_archive/cache`，把 `pool.external_list_file` 指向 `data_archive/list/pool_full_market.txt`。

缓存文件名同时兼容：

- 新命名：`000001_SZ_10.json`
- 旧命名：`000001.SZ_10.json`

## 数据质量报告与更新编排（离线）

扫描器提供只读的新鲜度/覆盖度报告，不写行情库、不联网、不补造 K 线或分钟 bar：

```bash
# 机器可读 JSON（status=ok/partial/unavailable；退出码 0/3/4）
PYTHONPATH=src python -m chanlunascan.cli data-quality \
  --db db/market_archive.sqlite \
  [--date 2026-12-31] [--wind-state logs/wind_fetch_state.json] [--hash]

# 人类可读单行摘要
PYTHONPATH=src python -m chanlunascan.cli data-quality --db db/market_archive.sqlite --summary
```

报告覆盖：交易日/最新日 K 日期与滞后代码（停牌/退市/抓取失败无法区分时显式标注
`suspension_or_delist_or_fetch_failed_unconfirmed`）、5m 分钟行数/缺槽位、
Wind 抓取状态（pending/failed/额度清单耗尽）、最近 `ingest_batch`/`ingest_error`。
分钟表为空时状态为 `unavailable/minute_empty`，不声称分钟信号可用。

跨脚本更新编排（可选薄封装，只加 flock 互斥与文件批次审计，不替代各脚本自身的
`ingest_batch` 记录，也不直接写主库）：

```python
from chanlunascan.data.ingest_pipeline import run_pipeline

batch = run_pipeline([
    {"name": "wind", "command": ["python", "scripts/ingest_wind_export.py", ...]},
    {"name": "sina", "command": ["python", "scripts/ingest_sina.py", ...]},
], state_dir="runtime/ingest")  # 失败隔离默认开启；abort_on_error=True 可遇错即停
```

批次文件落在 `runtime/ingest/ingest_batches/<batch_id>.json` 与 `index.json`；
锁为 `runtime/ingest/ingest.lock`（fcntl，进程退出自动释放）。

## 宇宙快照 / 在线备份 / 周月聚合导出（离线）

### 某日宇宙快照

基于只读 `stock_master` 与 `kline_agg`(period=10) 生成快照，输出 JSON/CSV；
默认只写文件/stdout，`--output-db` 仅写入**独立派生库** `universe_status`
（按 `snapshot_date+wind_code` 幂等 upsert），绝不写源行情库：

```bash
PYTHONPATH=src python -m chanlunascan.cli universe-snapshot \
  --db db/market_archive.sqlite --date 2026-12-31 \
  --format json --out universe_20261231.json
# 可选：--format csv --out universe.csv；--active-only；--source sina_public
# 可选独立派生库：--output-db runtime/universe.sqlite
```

`tradability_proxy` 口径：最新会话有 bar 为 `quoted_tradable_proxy`；bar 滞后为
`stale_quote_suspension_or_delisting_or_fetch_failed_unconfirmed`（停牌/退市/抓取
失败不可区分，**不得据此判定退市**）；无 bar 再按上市日区分
`listing_date_missing` / `not_yet_listed` / `no_bar_after_listing_unconfirmed`；
交易日数明显偏少另标 `is_short_history`。质量计数同时保留 K 线侧
`kline_distinct_codes`、`kline_codes_without_master`（有行情但主数据缺失的孤儿
代码）与 `lagging_kline_codes`。退出码：0=ok，3=partial，4=unavailable。

### SQLite 在线备份（显式人工执行）

使用 SQLite backup API 只读备份源库（不 VACUUM/迁移/删除、不回写
`archive_manifest`），每个备份附带 `<file>.manifest.json`（源/目标绝对路径、
字节数、SHA256、起止时间、表行数、失败状态），目录级 `manifest.json` 仅在
全部成功后更新：

```bash
PYTHONPATH=src python -m chanlunascan.cli backup \
  --source db/market_archive.sqlite --target-dir backups/ \
  [--paper-db path/to/paper.sqlite] [--label daily] \
  [--keep 7] [--prune]   # 仅显式 --prune 才清理旧备份；默认永不删除
```

> 本仓库任务批次不会自动执行该命令；2.33GB 主库备份需人工确认磁盘空间与窗口。

### 周/月聚合导出

复用 `aggregate_higher`（11=周K ISO 周键，12=月K），从只读日 K 聚合为
JSON/CSV；`--output-db` 写独立派生库 `kline_agg_higher`（按
`wind_code+period+trade_date` 幂等 upsert），**不写主库 period=11/12**。
同代码同日多来源/复权重复时保留 `fetched_at` 最新者（可用 `--source` /
`--adjustment-type` 限定口径）；空数据输出空行文件与零计数，非法 period 退出 2：

```bash
PYTHONPATH=src python -m chanlunascan.cli aggregate-higher \
  --period 12 --db db/market_archive.sqlite \
  [--code 000001.SZ] [--start 2026-01-01] [--end 2026-06-30] \
  [--source sina_public] [--adjustment-type 2] \
  --out monthly.json [--format csv] [--output-db runtime/higher.sqlite]
```

可选只读 HTTP：登录后 `GET /api/universe?date=YYYY-MM-DD&limit=500`
复用同一快照模块，鉴权与响应结构沿用既有 `/api/*`。

## 口径

- 日 K 优先使用 Wind 前复权序列；缺失日期再用新浪公开 OHLCV 补齐。
- 成交额、换手率、均价只使用 Wind 等授权数据源；缺失保留 `NULL`，不用成交量反推。
- 所有扫描结果均为技术分析候选，不构成投资建议，不接入自动下单。
