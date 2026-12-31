# 流式批处理冒烟与受限全量证据

> 本文数字均来自 2026-12-31 实际命令输出（Python 3.12.11，pandas 2.2.3）。运行时库/结果全部落在 `/tmp`，未写入原始行情库，未提交任何 SQLite/CSV 产物。

## 1. 实现范围

`src/chanlunascan/paper_trading/streaming.py` 提供：

- 只读行情读取器 `SqliteKlineReader`：`file:<path>?mode=ro`，按 `(wind_code, trade_date)` 做 keyset 分页（`trade_date > last_date LIMIT n`），不使用大 OFFSET；
- 内存读取器 `InMemoryReader` 与合成数据，用于无库/无网测试；
- 有界 LRU 页面缓存（`OrderedDict`，条数可配 `cache_max_pages`）；
- 按股票分批、小页计算、批量追加写 `batch_results.csv` / `batch_results.jsonl`；
- checkpoint 原子落盘（tmp + `os.replace`），记录已完成代码、最后代码/日期与统计；
- 结果级幂等键 `sha1(job|code|start|end)[:20]`，即使 checkpoint 丢失，只要结果 CSV 存在也不会重复写；
- 单代码失败隔离（异常进 `errors`，不中断整批）；
- 可选 `ThreadPoolExecutor` 并发（`max_workers`，每线程独立只读连接）；
- `--force` 先把旧结果/checkpoint 改名归档再重算；
- 峰值 RSS 用 `resource.getrusage(RUSAGE_SELF).ru_maxrss` 采样（本环境无 `/usr/bin/time`）。

配置项：`--page-size`（日期分页）、`--workers`（并发）、`--cache`（缓存上限，见 `StreamConfig.cache_max_pages`）、`--start/--end`（日期窗口）、`--limit-codes`（`0` 表示不限）、`--period`（默认 `10` 日K）、`--adjustment`（默认 `0` Wind 前复权；`2` 为新浪不复权）。

**当前批处理是轻量统计扫描**（每代码聚合 bars/均值/极值/代理成交额），用于验证读取、分页、内存、checkpoint、幂等与失败隔离；**尚未把完整缠论信号/撮合/账本逐股流式化**，这是明确的后续缺口（见末尾）。

## 2. 合成数据：崩溃 → 续跑 → 删 checkpoint 幂等

命令（60 只 × 120 日合成面板）：

```bash
PYTHONPATH=src python -m chanlunascan.paper_trading stream \
  --synthetic --limit-codes 60 --days 120 \
  --out-dir /tmp/stream_crash --job-id j --force --crash-after 20
```

实际输出（第一次模拟进程在 20 个代码后崩溃，退出码 3）：

- `codes_total=60, codes_completed=20, codes_failed=0, bars=2400, rows_written=20`
- `batch_results.csv` 21 行（表头 + 20）；`checkpoint_j.json` 记录 20 个已完成代码。
- 崩溃路径在最终统计落盘前 `SystemExit`，因此该次 `peak_rss_kb/elapsed_sec` 为 `null`（非异常，见说明）。

续跑（不带 `--crash-after`）：

```bash
... stream --synthetic --limit-codes 60 --days 120 \
  --out-dir /tmp/stream_crash --job-id j
```

- `checkpoint_resumed=true`，本次 `codes_completed=40`、`rows_written=40`、`codes_failed=0`；
- `elapsed_sec=0.065`，`peak_rss_kb=81060`（约 79.2 MiB）；
- CSV 累计 61 行（表头 + 60 唯一结果）。

删除 checkpoint 但保留结果 CSV 后再次运行（验证结果级幂等）：

```bash
rm -f /tmp/stream_crash/checkpoint_j.json
... stream --synthetic --limit-codes 60 --days 120 \
  --out-dir /tmp/stream_crash --job-id j
```

- `checkpoint_resumed=false`（无 checkpoint），`codes_completed=60`、`rows_written=0`、`rows_skipped_idempotent=60`；
- CSV 仍为 61 行，无重复。

单元测试 `tests/test_streaming.py` 覆盖：全量唯一写入、崩溃续跑、无 checkpoint 的 CSV 幂等、单代码失败隔离、幂等键确定性。

## 3. 真实只读 SQLite（小样本 → 100 只 → 受限全量窗口）

原始库（只读，禁止写/删）：

```
/home/user/Doubao/chats/38457040031163906/work/data-archive/db/market_archive.sqlite
```

表 `kline_agg`（不是 `kline_daily`），日K `period='10'`；存在双源：

| adjustment_type | source | 行数 | 说明 |
|---|---|---:|---|
| 0 | wind_mcp | 5,178,915 | 前复权，含 amount 等字段 |
| 2 | sina_public | 5,407,150 | 不复权，amount/turnover/avg_price 为 NULL，成交额需 `volume*close` 代理 |

**必须按 `adjustment_type` 过滤**，否则同一交易日双源重复（未过滤时单代码 2024H1 出现 234 行 ≈ 2×117）。读取器默认 `adjustment_type='0'`，可用 `--adjustment 2` 切新浪，`--adjustment ""` 关闭过滤（不推荐）。

### 3.1 5 只（Wind，2024-01-02~2024-06-28）

- 5 代码 / 585 bars（每只 117 个交易日）/ 5 结果行 / 0 错误；
- `elapsed_sec=0.051`，`peak_rss_kb=76152`（约 74.4 MiB）。

### 3.2 100 只（同窗口）

- 100 代码 / 11,700 bars / 100 结果行 / 0 错误；
- `elapsed_sec=0.442`，`peak_rss_kb=76368`（约 74.6 MiB）；CSV 101 行（含表头）。

### 3.3 受限全量：全部 Wind 代码，2024H1 窗口

命令（`--limit-codes 0` 表示不限代码；日期窗口限定为 2024-01-02~2024-06-28）：

```bash
PYTHONPATH=src python -m chanlunascan.paper_trading stream \
  --sqlite <market_archive.sqlite> --period 10 --adjustment 0 \
  --limit-codes 0 --start 2024-01-02 --end 2024-06-28 \
  --out-dir /tmp/stream_full --job-id full2024h1 --force
```

实际结果：

- `codes_total=4823, codes_completed=4823, codes_failed=0`；
- `pages=4686`，`bars=546,967`，`rows_written=4823`；
- `elapsed_sec=28.962`，`peak_rss_kb=77740`（约 75.9 MiB）；
- `batch_results.csv` 4824 行（表头 + 4823）。

说明：该次为**单日期窗口、单源（Wind 前复权）的全代码轻量扫描**，内存随分页保持在约 76–78 MiB，未出现内存增长或 OOM；这证明“按代码/日期分页 + 小批聚合”的读取路径在该窗口下不一次性载入全市场 DataFrame。

新浪代理口径验证（`--adjustment 2`，1 只，2024-01）：22 bars，`sum_proxy_amount≈2.78e10` 元（`volume*close` 代理，非真实成交额）。

## 4. 结论与未复现项（如实说明）

- 本轮**没有复现 MemoryError / OOM**，因此**不能宣称“全量历史回测 OOM 已修复”**。已验证的是：限日期窗口（2024H1）、单源、轻量统计聚合的流式读取，峰值约 78 MiB。
- 未覆盖：全历史（2010 年至今）多源合并、完整缠论信号计算与逐笔撮合的流式化、并发 workers 的实测吞吐、磁盘 checkpoint 在超大代码量下的恢复耗时。这些需要在把策略计算/账本写入也改为分批流式后再做压测。
- 分钟线：`period=11/12` 当前为 0 行；Wind 月度额度已于 2026-12-31 耗尽（771 pending / 25 failed），本轮不伪造分钟数据。
- 停牌/退市/公司行动/复权元数据不完整：窗口内按现有行扫描，未对停牌日缺失、退市后无数据、分红送转做额外校正；严格回测口径见 `PAPER_TRADING.md` 第 8/9 节与 `DATA_AND_REPRODUCTION.md`。
- 复现：原始库只读路径、sha256、备份与数据量见 `docs/strategy-backtest/DATA_AND_REPRODUCTION.md`；所有冒烟输出目录为 `/tmp/stream*`，未提交。
