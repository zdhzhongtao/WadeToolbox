# 本地代码库与数据归档收敛记录（2026-12-31）

## 1. 唯一代码库

收敛后的主代码库：

- 路径：`/home/user/.doubao/agent_mode/workspace/WadeToolbox`
- 分支：`feature/chanlun-scanner`
- 远端：`git@github.com:zdhzhongtao/WadeToolbox.git`
- 收敛时 HEAD：`b1bc6c21599b3f44c251b4a3b813978a573db1e2`
- 远端核验：`origin/feature/chanlun-scanner` 与本地一致

不再保留的 WadeToolbox 本地重复克隆/工作树：

- `/home/user/Doubao/chats/38457040031163906/repos/WadeToolbox`
- `/home/user/Doubao/chats/38457040031163906/work/WadeToolbox-feature`

删除前已确认 chat 主克隆工作区干净、本地相对 `origin/main` 领先提交数为 0。远端 `main` 在本轮核验时从 `e44d919` 前进到 `936bb99`（包含其他工具的外部提交）；这些提交未合入 `feature/chanlun-scanner`，也未由本轮推送到 `main`。

## 2. 已合并的源码与脚本

以下非 Git 目录中的可维护源码、脚本、文档、SQL schema、测试和小型配置已导入当前分支：

- `work/backtest`：严格回测引擎、策略、指标、报表、测试和运行脚本；
- `work/data-archive/scripts`：行情入库、校验、导出和统计脚本；
- `artifacts/strategy-backtest-20261231/scripts`：质量面板、报表和驱动脚本；
- `artifacts/strategy-backtest-20261231/architecture`：架构方案、API/前端方案、模拟盘 schema 和校验脚本。

导入提交：

- `ad1bbb91ed0281d2b9b0d1ae93b24220dc09cf9a`：`feat(quant): import strict strategy lab and archive tooling`
- `b1bc6c21599b3f44c251b4a3b813978a573db1e2`：`feat(paper): add minimal paper-trading loop and streaming batch runner`

详细逐项哈希、排除原因和大文件清单见：

- `docs/strategy-backtest/IMPORT_MANIFEST.md`
- `docs/strategy-backtest/source_manifest.json`
- `docs/strategy-backtest/large_reports_manifest.json`
- `docs/strategy-backtest/DATA_AND_REPRODUCTION.md`

## 3. 删除旧副本前的源码快照

旧扫描器副本和非 Git 研究目录在删除前另存为源码-only 归档：

- `/home/user/.doubao/agent_mode/workspace/data/source-snapshots/pre-consolidation-20261231.tar.gz`
- SHA256：`3e2bd35c36d06d493cc8eef87cc106ea12a810958233e168d66b74d63aed0d36`
- 内容：317 个源码/脚本/文档/小型配置文件；排除 SQLite、pkl、parquet、日志、图表、压缩包和运行缓存。

已删除的重复代码目录：

- `/home/user/Doubao/chats/38457040031163906/work/backtest`
- `/home/user/Doubao/chats/38457040031163906/work/scanner`
- `/home/user/.doubao/agent_mode/workspace/WadeToolbox`（旧的非 Git 解压快照）

旧扫描器 `.scratch/live_scan*` 下的 JSON 缓存和运行产物不属于可维护源码，未进入 Git；其源码快照已包含当时存在的 `.py/.md/.json` 小文件，大块行情缓存仍按数据产物处理。

## 4. 大数据与运行产物位置

行情库、报告和缓存不进入普通 Git，统一放在仓库外的数据目录：

- 行情归档：`/home/user/.doubao/agent_mode/workspace/data/market/data-archive`
  - 主库：`db/market_archive.sqlite`
  - 2026-12-30 备份：`archive/20261230-172128/market_archive.sqlite`
- 策略报告与中间产物：`/home/user/.doubao/agent_mode/workspace/data/strategy-reports/strategy-backtest-20261231`
- 旧冒烟/扫描运行缓存：
  - `/home/user/.doubao/agent_mode/workspace/data/runtime-archives/scanner_smoke`
  - `/home/user/.doubao/agent_mode/workspace/data/runtime-archives/scratch`

为兼容旧脚本和文档中的绝对路径，以下旧路径保留为符号链接：

- `/home/user/Doubao/chats/38457040031163906/work/data-archive`
  -> `/home/user/.doubao/agent_mode/workspace/data/market/data-archive`
- `/home/user/Doubao/chats/38457040031163906/artifacts/strategy-backtest-20261231`
  -> `/home/user/.doubao/agent_mode/workspace/data/strategy-reports/strategy-backtest-20261231`
- `/home/user/Doubao/chats/38457040031163906/work/scanner_smoke`
  -> `/home/user/.doubao/agent_mode/workspace/data/runtime-archives/scanner_smoke`
- `/home/user/Doubao/chats/38457040031163906/work/scratch`
  -> `/home/user/.doubao/agent_mode/workspace/data/runtime-archives/scratch`

## 5. 数据库边界

- `market_archive.sqlite` 是只读行情数据资产，不是源码 Git 管理对象；禁止模拟盘/回测写入。
- 模拟盘运行库默认放在用户数据目录或工程 `.runtime/` 下并被 `.gitignore` 忽略；它与行情库分离。
- 2026-12-30 的旧备份行数为 5,407,182；当前主库已增长到 10,586,065 行日 K。删除任何原始行情数据前，应先完成新的在线备份、行数核对和校验和验证。
- 原始行情库、备份、报告归档和运行缓存本次均未删除。

## 6. 验证

收敛后在 canonical 仓库独立复跑：

```bash
cd /home/user/.doubao/agent_mode/workspace/WadeToolbox/cli/tools/ChanlunScanner
PYTHONPATH=src:tests python -m pytest -q --disable-warnings --maxfail=1
```

结果：`305 passed in 29.08s`。

## 7. 仍未完成的能力（不得标记为已完成）

当前模拟盘闭环已支持任务持久化、合成数据运行、费用/拒单/持仓/现金/净值、幂等重跑、断点窗口续跑、清理审计、HTTP API 和基础前端入口；但仍有以下缺口：

1. 尚未实现完整的真实逐日撮合状态机和挂单跨日恢复；当前 resume 是窗口水位加整段幂等重算。
2. `positions.available_shares` 仍保守为 0，T+1 可卖数量未独立跟踪。
3. 真实 SQLite 行情到完整策略信号/撮合的端到端接线仍不完整；当前 CLI 冒烟主要使用确定性合成数据。
4. 流式批处理已验证只读轻量统计扫描和 checkpoint/幂等恢复，但不是全市场逐策略回测；未复现真实全量 OOM，不能宣称 OOM 已彻底修复。
5. 分钟线为 0 行、Wind 套餐额度曾耗尽；历史退市/停牌、公司行动、复权元数据仍不完整。

模拟盘仅用于历史/仿真研究，不自动下单，不构成投资建议或收益承诺。
