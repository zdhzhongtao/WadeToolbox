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

## 口径

- 日 K 优先使用 Wind 前复权序列；缺失日期再用新浪公开 OHLCV 补齐。
- 成交额、换手率、均价只使用 Wind 等授权数据源；缺失保留 `NULL`，不用成交量反推。
- 所有扫描结果均为技术分析候选，不构成投资建议，不接入自动下单。
