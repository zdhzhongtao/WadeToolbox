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

## 口径

- 日 K 优先使用 Wind 前复权序列；缺失日期再用新浪公开 OHLCV 补齐。
- 成交额、换手率、均价只使用 Wind 等授权数据源；缺失保留 `NULL`，不用成交量反推。
- 所有扫描结果均为技术分析候选，不构成投资建议，不接入自动下单。
