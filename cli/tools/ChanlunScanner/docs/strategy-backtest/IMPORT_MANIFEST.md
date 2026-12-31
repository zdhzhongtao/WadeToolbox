# 策略回测工程导入清单（source manifest）

- 生成时间（UTC）：2026-12-31T05:49:08.127159+00:00
- 分支：`feature/chanlun-scanner`；HEAD：`514eaa6f87d4301f0231d75e5391a803841a166d`
- 基线：`514eaa6f87d4301f0231d75e5391a803841a166d`
- 本清单由 `generate_manifest.py` 只读扫描源目录与 Git 工作区生成；机器可读版本见同目录 `source_manifest.json`。

## 1. 导入/新增文件（逐项）

| 目标路径 | 字节 | SHA256(目标,前12) | 状态 | 源路径 | 说明 |
|---|---:|---|---|---|---|
| `data_archive/scripts/validate_wind_fill.py` | 11448 | `a24d5467b765` | imported | `~/Doubao/.../work/data-archive/scripts/validate_wind_fill.py` |  |
| `data_archive/scripts/wind_fetch_helper.py` | 9813 | `abb0f1f66cb2` | imported | `~/Doubao/.../work/data-archive/scripts/wind_fetch_helper.py` |  |
| `docs/strategy-backtest/DATA_AND_REPRODUCTION.md` | 8228 | `58ec8f024f75` | authored | `—` | 数据获取、只读库/备份、数据量口径、Wind 额度、新浪代理口径与复现步骤。 |
| `docs/strategy-backtest/architecture/README.md` | 2064 | `d433a0ecb6d6` | imported | `~/Doubao/.../artifacts/strategy-backtest-20261231/architecture/README.md` |  |
| `docs/strategy-backtest/architecture/api_and_frontend_plan.md` | 16890 | `069261941b84` | imported | `~/Doubao/.../artifacts/strategy-backtest-20261231/architecture/api_and_frontend_plan.md` |  |
| `docs/strategy-backtest/architecture/architecture_diagram.mmd` | 2911 | `44df7fd273f2` | imported | `~/Doubao/.../artifacts/strategy-backtest-20261231/architecture/architecture_diagram.mmd` |  |
| `docs/strategy-backtest/architecture/current_capability_audit.md` | 22249 | `41774297b958` | imported | `~/Doubao/.../artifacts/strategy-backtest-20261231/architecture/current_capability_audit.md` |  |
| `docs/strategy-backtest/architecture/implementation_roadmap.md` | 12709 | `a264b29af3da` | imported | `~/Doubao/.../artifacts/strategy-backtest-20261231/architecture/implementation_roadmap.md` |  |
| `docs/strategy-backtest/architecture/target_architecture.md` | 18339 | `55ecf3a19a3a` | imported | `~/Doubao/.../artifacts/strategy-backtest-20261231/architecture/target_architecture.md` |  |
| `docs/strategy-backtest/generate_manifest.py` | 21550 | `bcf0ddda9023` | authored | `—` | 一次性导入清单/复现统计生成器（只读扫描，可重复运行）。 |
| `docs/strategy-backtest/large_reports_manifest.json` | 5534 | `4054afda9175` | authored | `—` | artifacts 大报表（>20MB）路径/大小/SHA256 清单（由只读扫描生成）。 |
| `schema/migrations/paper_trading_schema.sql` | 22192 | `ac691f3f2447` | imported | `~/Doubao/.../artifacts/strategy-backtest-20261231/architecture/paper_trading_schema.sql` |  |
| `schema/validate_paper_schema.py` | 9847 | `9befc66626e1` | imported | `~/Doubao/.../artifacts/strategy-backtest-20261231/architecture/scripts/validate_paper_schema.py` | 修正默认 schema 路径为 schema/migrations/paper_trading_schema.sql。 |
| `src/bt/__init__.py` | 792 | `233eebadd1ab` | authored | `—` | 兼容 shim：以 __path__ 指向 strategy_lab/bt，使旧 `bt.*` 导入可用。 |
| `src/chanlunascan/strategy_lab/README.md` | 5704 | `0e0e803d5277` | imported | `~/Doubao/.../work/backtest/README.md` |  |
| `src/chanlunascan/strategy_lab/__init__.py` | 1484 | `6a572a1e816b` | authored | `—` | 策略实验包公共出口（适配层 API）。 |
| `src/chanlunascan/strategy_lab/adapter.py` | 27523 | `a927ff3c3d9c` | authored | `—` | 统一回测/模拟盘复用适配层（BacktestRequest/Result、PaperRecordBundle、Checkpoint、DailyEngine 占位）。 |
| `src/chanlunascan/strategy_lab/bt/__init__.py` | 196 | `319debb2ba69` | imported | `~/Doubao/.../work/backtest/bt/__init__.py` |  |
| `src/chanlunascan/strategy_lab/bt/chanlun.py` | 21766 | `533ff9204b0d` | imported | `~/Doubao/.../work/backtest/bt/chanlun.py` | 导入时改造引擎路径解析（环境变量→目标相对路径→旧开发机路径→已安装包），并把 import 期立即 load_engine() 改为懒加载与明确报错。 |
| `src/chanlunascan/strategy_lab/bt/config.py` | 4561 | `0a8b3b7ccf5e` | imported | `~/Doubao/.../work/backtest/bt/config.py` |  |
| `src/chanlunascan/strategy_lab/bt/data.py` | 13225 | `8c62264463d3` | imported | `~/Doubao/.../work/backtest/bt/data.py` |  |
| `src/chanlunascan/strategy_lab/bt/engine.py` | 20850 | `f5f7cb3627db` | imported | `~/Doubao/.../work/backtest/bt/engine.py` |  |
| `src/chanlunascan/strategy_lab/bt/indicators.py` | 2117 | `627ba772dfec` | imported | `~/Doubao/.../work/backtest/bt/indicators.py` |  |
| `src/chanlunascan/strategy_lab/bt/metrics.py` | 6412 | `34b5efe9d722` | imported | `~/Doubao/.../work/backtest/bt/metrics.py` |  |
| `src/chanlunascan/strategy_lab/bt/report.py` | 12561 | `c3233e544d03` | imported | `~/Doubao/.../work/backtest/bt/report.py` |  |
| `src/chanlunascan/strategy_lab/bt/strategies/__init__.py` | 8719 | `78b3b4440cb9` | imported | `~/Doubao/.../work/backtest/bt/strategies/__init__.py` |  |
| `src/chanlunascan/strategy_lab/config.json` | 2999 | `2a49ea28b105` | imported | `~/Doubao/.../work/backtest/config.json` |  |
| `src/chanlunascan/strategy_lab/merge_report.py` | 19928 | `35e0ea74c1ce` | imported | `~/Doubao/.../work/backtest/merge_report.py` |  |
| `src/chanlunascan/strategy_lab/quality/build_quality_and_panel.py` | 74437 | `02af466832bf` | imported | `~/Doubao/.../artifacts/strategy-backtest-20261231/scripts/build_quality_and_panel.py` |  |
| `src/chanlunascan/strategy_lab/quality/panel_io.py` | 6231 | `d11a63522d71` | imported | `~/Doubao/.../artifacts/strategy-backtest-20261231/scripts/panel_io.py` |  |
| `src/chanlunascan/strategy_lab/requirements.txt` | 231 | `6fc20382ea54` | imported | `~/Doubao/.../work/backtest/requirements.txt` |  |
| `src/chanlunascan/strategy_lab/run_all.py` | 33309 | `f5b52b118a72` | imported | `~/Doubao/.../work/backtest/run_all.py` |  |
| `src/chanlunascan/strategy_lab/run_chanlun_lean.py` | 3747 | `e14a5086fc97` | imported | `~/Doubao/.../work/backtest/run_chanlun_lean.py` |  |
| `src/chanlunascan/strategy_lab/run_segments.sh` | 1172 | `a1ab4fb03f6e` | imported | `~/Doubao/.../work/backtest/run_segments.sh` |  |
| `src/chanlunascan/strategy_lab/run_segments2.sh` | 1031 | `11df3d63bfdd` | imported | `~/Doubao/.../work/backtest/run_segments2.sh` |  |
| `src/chanlunascan/strategy_lab/tests/diag_full.py` | 2269 | `a818c5d8c682` | imported | `~/Doubao/.../work/backtest/tests/diag_full.py` |  |
| `src/chanlunascan/strategy_lab/tests/diag_panel.py` | 2823 | `3b3bc71174e1` | imported | `~/Doubao/.../work/backtest/tests/diag_panel.py` |  |
| `src/chanlunascan/strategy_lab/tests/test_chanlun_confirm.py` | 3751 | `e439b78cec47` | imported | `~/Doubao/.../work/backtest/tests/test_chanlun_confirm.py` |  |
| `src/chanlunascan/strategy_lab/tests/test_engine_rules.py` | 5167 | `ac7d2c0f2fcf` | imported | `~/Doubao/.../work/backtest/tests/test_engine_rules.py` |  |
| `tests/strategy_lab/__init__.py` | 0 | `e3b0c44298fc` | authored | `—` | 测试包初始化。 |
| `tests/strategy_lab/test_strict_lab_adapter.py` | 15010 | `34db329ee822` | authored | `—` | 合成数据关键路径单测（不依赖行情库/网络）。 |

## 2. 已跟踪文件的修改

| 目标路径 | 字节 | SHA256(目标,前12) | 状态 | 源路径 | 说明 |
|---|---:|---|---|---|---|
| `.gitignore` | 1774 | `0690900f5e17` | modified-tracked | `（git 基线）` | 追加限定在 strategy_lab 的运行产物/大数据忽略规则，不影响已跟踪 CSV。 |
| `pyproject.toml` | 679 | `1cfc717e64ce` | modified-tracked | `（git 基线）` | 新增 [tool.pytest.ini_options].testpaths=["tests"]，避免收集 src 下依赖真实库的历史测试。 |

### 2.1 本清单生成器产物（每次运行重新生成，不记录自引用哈希）

- `docs/strategy-backtest/IMPORT_MANIFEST.md` — 由 generate_manifest.py 生成的清单文件（不记录自引用哈希）。
- `docs/strategy-backtest/source_manifest.json` — 由 generate_manifest.py 生成的清单文件（不记录自引用哈希）。

## 3. 排除项聚合（海量缓存/数据按目录与原因汇总）

| 源根 | 顶层目录 | 排除原因 | 文件数 | 合计字节 |
|---|---|---|---:|---:|
| data-archive | `db` | 排除-运行数据/产物目录(db/) | 3 | 2,333,888,512 |
| data-archive | `archive` | 排除-运行数据/产物目录(archive/) | 17 | 1,999,251,424 |
| data-archive | `exports` | 排除-运行数据/产物目录(exports/) | 10412 | 1,333,138,567 |
| data-archive | `cache` | 排除-运行数据/产物目录(cache/) | 6474 | 1,314,630,533 |
| data-archive | `logs` | 排除-运行数据/产物目录(logs/) | 106 | 3,758,041 |
| artifacts-scripts | `bt` | 排除-字节码缓存(__pycache__/.pyc) | 9 | 116,933 |
| backtest | `bt` | 排除-字节码缓存(__pycache__/.pyc) | 9 | 116,725 |
| artifacts-scripts | `__pycache__` | 排除-字节码缓存(__pycache__/.pyc) | 2 | 101,501 |
| artifacts-scripts | `bt` | 排除-旧副本/重复（以 work/backtest 规范源或已导入文件为准） | 9 | 88,381 |
| data-archive | `scratch` | 排除-其他(非源码/未纳入本轮导入) | 57 | 79,184 |
| backtest | `__pycache__` | 排除-字节码缓存(__pycache__/.pyc) | 2 | 66,842 |
| data-archive | `scripts` | 排除-字节码缓存(__pycache__/.pyc) | 7 | 61,728 |
| data-archive | `scripts` | 排除-目标已存在且内容一致（不重复导入） | 7 | 46,400 |
| artifacts-scripts | `(root)` | 排除-旧副本/重复（以 work/backtest 规范源或已导入文件为准） | 4 | 37,042 |
| backtest | `tests` | 排除-字节码缓存(__pycache__/.pyc) | 5 | 32,658 |
| artifacts-scripts | `tests` | 排除-字节码缓存(__pycache__/.pyc) | 3 | 14,821 |
| data-archive | `scratch` | 排除-日志 | 1 | 14,443 |
| artifacts-scripts | `tests` | 排除-旧副本/重复（以 work/backtest 规范源或已导入文件为准） | 4 | 14,010 |
| data-archive | `(root)` | 排除-文档版本不同（保留目标仓库现有 README，不覆盖） | 1 | 13,923 |
| backtest | `.pytest_cache` | 排除-pytest缓存 | 4 | 641 |

## 4. 排除的显著文件（>2MB 或数据库/序列化/图表/压缩包，逐项）

| 源根 | 相对路径 | 字节 | SHA256前缀 | 原因 |
|---|---|---:|---|---|
| data-archive | `db/market_archive.sqlite` | 2,333,855,744 | `（大文件未全量哈希）` | 排除-运行数据/产物目录(db/) |
| data-archive | `archive/20261230-172128/market_archive.sqlite` | 1,151,897,600 | `（大文件未全量哈希）` | 排除-运行数据/产物目录(archive/) |
| data-archive | `archive/20261230-172128/csv/kline_agg.csv` | 542,166,038 | `（大文件未全量哈希）` | 排除-运行数据/产物目录(archive/) |
| data-archive | `archive/market_archive_20261230-172128.tar.gz` | 304,568,377 | `ab3737c4f4c5104d` | 排除-运行数据/产物目录(archive/) |
| data-archive | `db/market_archive.sqlite-shm` | 32,768 | `fd4c9fda9cd3f9ae` | 排除-运行数据/产物目录(db/) |
| data-archive | `archive/20261230-172128/market_archive.sqlite-shm` | 32,768 | `fd4c9fda9cd3f9ae` | 排除-运行数据/产物目录(archive/) |
| data-archive | `db/market_archive.sqlite-wal` | 0 | `e3b0c44298fc1c14` | 排除-运行数据/产物目录(db/) |
| data-archive | `archive/20261230-172128/market_archive.sqlite-wal` | 0 | `e3b0c44298fc1c14` | 排除-运行数据/产物目录(archive/) |

## 5. 统计

- 导入/新增目标文件：**41**
- 清单生成器产物（不记哈希）：**2**
- 修改的已跟踪文件：**2**
- 排除聚合组：20；显著排除文件：8
- 状态分布：imported=33, authored=8, modified-tracked=2

数据获取、只读库备份、数据量口径与复现步骤见 [`DATA_AND_REPRODUCTION.md`](DATA_AND_REPRODUCTION.md)。