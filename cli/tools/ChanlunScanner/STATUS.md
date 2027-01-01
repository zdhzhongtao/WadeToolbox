# ChanlunScanner 当前状态

更新时间：2027-01-01 早间（交易日闸门与离线参数寻优收口）。本文只记录可由命令、数据库结构和测试支持的状态；历史批次细节见 [`docs/archive/DEV_STATUS_20261231.md`](docs/archive/DEV_STATUS_20261231.md)。

> 所有扫描、模拟成交、评分和报表均为本地技术研究结果，不构成投资建议，不接入券商或自动下单通道，也不承诺收益。

## 1. 本轮收口结论

### 2027-01-01 午间推进

- 测试：新增滚动稳健性/衰减、模拟盘并发迁移、权威主数据快照测试后，全量 **484 passed in 46.88s**。
- Wind 补拉：`wind-fill-wave-34` 于 11:11 成功，`success_count=5573`、入库 K 线 **5,822,452** 条；11:12 只读核验主库为 **11,229,602 行 / 5,596 只代码**，最新交易日仍为 `2026-12-30`，`ingest_error=0`；Wind 状态计数为 `ok=5593 / failed=25 / pending=0`。`kline_agg(period='3')=0`，Scanner `kline_min` 仍无全市场 5m 数据。
- Walk-forward 稳健性：新增 `strategy_lab/stability.py`，可配置最少 OOS 折数、最低正收益折占比、最大相邻参数切换率、近端/早期衰减窗口与收益比值；输出 `status=insufficient_samples/not_ready/watch/candidate`、blockers/warnings 和衰减指标。该门禁只用于研究，不自动采用、不代表未来收益；summary 同时写入 `robustness_gate`，后台总览增加门禁状态。
- 后台体验：模拟盘页总览显示稳健性门禁；新增 `scripts/e2e_paper_dashboard.py`，用系统 Chromium 完成登录、创建任务、刷新 A3 总览的真实浏览器冒烟，截图保存在 `.scratch/e2e/paper-dashboard-20270101.png`。E2E 仍不是全量浏览器回归。
- 并发修复：每个 API 请求原本独立迁移模拟盘库，页面并发请求可能遇到 `database is locked`；现在进程内迁移串行化并显式设置 `busy_timeout`，新增 8 线程首连迁移测试。
- 数据质量：新增 `data/master_data.py` 与 `data-quality --master-events`，可校验 CSV/JSON/JSONL 权威事件（停牌、退市、上市、涨跌停规则、复权因子、公司行动），并把滞后代码样本匹配到已确认事件；未提供快照或无匹配时保持 `unconfirmed`，不把零 OHLC 推断为停牌/退市。
- 运维：新增 `scripts/backup_market_db.py`，备份后执行 `quick_check`、行数核对和 manifest。wave34 后备份 `backups/20270101T031436Z-post-wave34-20270101-1112/market_archive.sqlite` 为 **2,481,049,600 字节**，`quick_check=ok`，日 K 11,229,602 行、5,596 只、最新日 2026-12-30、43 个批次、0 导入错误；早前 11:00 快照为 2,463,313,920 字节。
- 仍未完成：2026-12-31 增量日 K 的全市场生产入库、全市场 5m 拉取/分钟写入、旧 371MB 性能库迁移与全市场性能复跑、寻优结果一键采用、真实告警渠道/异地备份/容器部署、公司行动权威数据源回填。

### 早前结论

- 分支：`feature/chanlun-scanner`；2027-01-01 股票池修复 `d9ecc82`、模拟盘终态通知 `26cfd56`、交易日闸门 `0b12e77`、离线参数寻优 `cf2ffe0`、日 K 质量检查 `e87d21d`、滚动 Walk-forward `dea4d7f`、连续组合与后台总览 `2b4f84d` 已提交并推送。
- 测试：2027-01-01 凌晨股票池/run 状态/警告修复后为 **438 passed in 43.87s**；接入终态通知后为 **442 passed in 43.78s**；交易日闸门与参数寻优完成后全量复跑为 **463 passed in 50.55s**；日 K 数值质量代理检查加入后为 **466 passed in 49.54s**；滚动 Walk-forward 加入后为 **470 passed in 50.96s**；连续组合口径与后台总览接入后全量复跑为 **473 passed in 52.32s**；新增 Wind 5m JSON 幂等导入 CLI 与解析测试后为 **475 passed in 53.05s**。
- 2027-01-01 增量修复：CLI 未传 `--codes` 时会回读 `job_universe`，服务端对流式/非流式日 K 均按任务股票池过滤；成功 run 会清空误写的接管错误摘要；空事件合并不再刷重复 `FutureWarning`。隔离真实日 K 10 股半年窗口 5.088 秒完成，146 个净值日、19 笔成交，资金与权益勾稽差额为 0。
- 2027-01-01 通知闭环：模拟盘 daily/strict 终态可通过显式 webhook 投递，默认仅失败终态；支持 CLI 参数/环境变量/API 配置、指纹去重、重试状态和 `job_events.run_notification`。未配置时保持 skipped，通知异常不影响任务主流程；尚未用真实外部渠道联调。
- 2027-01-01 交易日闸门：nightly 默认识别周末、内联节假日、交易所调休开市日和 JSON/CSV 离线日历；非交易日写 `skipped` 运行结果与 `nightly_<日期>.skipped.json`，不抓数、不扫描、不写信号台账。日历故障默认 `fail_closed`，手动 `--force/--ignore-trading-calendar` 可显式补跑。
- 2027-01-01 参数寻优基础闭环：新增 `strategy_lab.optimization` 与 `python -m chanlunascan.strategy_lab`，支持参数网格、训练/样本外切分、指标/覆盖/成交/拒单明细、CSV/JSON 导出、样本不足与负收益保留、选优理由和参数指纹；修复指标计算缺少初始资金参数的问题，并按股票分组生成带 `code` 的策略事件。真实日 K 10 股、2022 年以来训练段与 2026-10-08～2026-12-30 样本外冒烟通过；该结果仅为小样本历史研究，不代表未来收益。
- 2027-01-01 日 K 数值质量代理检查：覆盖报告新增 OHLC 缺失/零价、高低价关系异常、负成交量/成交额和按来源/复权口径分组的自然键重复统计。真实行情库只读核验为 **7 行 OHLC 异常、0 个重复自然键组**；样本包含源端零价占位和 OHLC 缺失但有收盘价的记录，报告只标记和保留样本，不自动删除或修正。
- 2027-01-01 滚动 Walk-forward 基础闭环：`strategy_lab.optimization` 支持按交易日生成训练/样本外滚动折，每折独立选参并评估紧随的 OOS 区间，输出折明细、全部候选参数、参数变化频率、正负折数、平均/几何复利收益、Sharpe、回撤、成交/拒单和尾部未覆盖天数。CLI 新增 `--walk-forward/--train-window-days/--oos-window-days/--step-days`，产物为 `walk_forward_folds.csv`、`walk_forward_candidates.csv`、`walk_forward_summary.json`。真实 10 股、1,110 个交易日、252/63 窗口冒烟生成 13 折；选中参数在 4 组指纹间变化，旧几何复利近似为 **-3.5295%**、5 正/8 负折、平均 Sharpe **-0.706182**。该结果只说明当前 EMA 小样本滚动稳定性不足，不是收益承诺或参数有效性结论。
- 2027-01-01 连续组合口径补强：CLI 默认 `--continuous-portfolio`，仅允许相邻 OOS 不重叠的滚动步长；训练窗仍只用于选参，全局现金、持仓、未成交挂单、费用和净值沿时间顺序在相邻 OOS 折间结转，输出 `walk_forward_equity_curve.csv` 与 `walk_forward_trades.csv`，summary 同时保留旧几何复利字段作为近似参考。首次连续冒烟（1,000 万初始权益、13 折、819 个净值日）期末权益 **9,849,495.13**、累计收益 **-1.5050%**、最大回撤 **-10.0288%**、Sharpe **-0.02944**；汇总 **95 笔成交、47,631.94 元费用**，胜率 20.0%、盈亏比 3.6861、平均持有 31.55 个 bar、年化换手 2.7986。重叠 OOS 会明确拒绝，避免把重叠区间的权益重复串接。
- 2027-01-01 后台总览聚合：新增 `GET /api/paper/overview` 与模拟盘页“后台总览”折叠区，聚合最近 Job 的状态、耗时、峰值 RSS、吞吐、错误摘要、成交/拒单、任务级数据质量，以及只读行情库质量和本地产物目录中的最新 Walk-forward 摘要；行情质量缓存 60 秒，`refresh=1` 可强制刷新。Walk-forward 摘要默认扫描本地研究/优化目录，未登记为稳定生产产物时会明确返回 unavailable。
- 2027-01-01 Wind 5m 导入代码闭环：新增 `import-minutes` CLI 与 `MinuteStore` payload 解析，支持 Wind 数组行/字典行、`meta.period=3` 校验、按 `<code>.period3.kline.json` 恢复代码、重复导入幂等、单文件错误隔离和导入后可选 15/30/60m 聚合。真实 `600519.SH` 日 K 响应已在独立校验库验证 `ingest_wind_export.py` 重复导入不新增行；5m CLI 使用本地构造的 Wind 列格式完成导入与聚合冒烟。截至 10:42 主库仍无 `kline_min` 行，全市场 5m MCP 拉取、生产库写入和每日增量自动编排仍未完成，不能表述为分钟数据已恢复。实现已由 `7b7a830` 提交并推送到 `origin/feature/chanlun-scanner`。
- 数据质量实测：10:42 只读核验主库日 K 为 **11,080,823 行 / 5,596 只代码**，最新交易日 `2026-12-30`，`kline_agg(period='3')=0`、`kline_min` 表未建；Wind 状态文件为 `ok=5450 / pending=144 / failed=33`，代理侧补拉仍在推进。早前 `data-quality --summary` 另报告滞后 12 只、无效 OHLC 7 行、重复自然键 0、5m=0、Wind pending/failed 非零；不同时间点的状态计数不能混用。
- 业务库：当前代码 `SCHEMA_VERSION=5`，`schema/migrations/paper_trading_schema.sql` 含 **17 张表**；`migrate_schema()` 会幂等执行 DDL 并补跑 v2–v5 增量迁移。注意：本机历史性能库 `.scratch/perf/fullmarket/paper_fullmarket.sqlite` 本轮只读核验仍为 **v1、14 张表**，未触发迁移；复跑前应先备份并由当前 CLI 打开/迁移。
- 文档：主 README 已精简；当前操作见 [`docs/DAILY_RUNBOOK.md`](docs/DAILY_RUNBOOK.md)，数据/备份/迁移见 [`docs/DATA_AND_STORAGE.md`](docs/DATA_AND_STORAGE.md)，后续优先级见 [`ROADMAP.md`](ROADMAP.md)。

## 2. 能力状态

| 模块 | 当前状态 | 边界 |
| --- | --- | --- |
| 日 K 扫描与日报 | 已具备本地全市场流式扫描、台账幂等、多级别信号降级和 JSON/CSV/HTML/MD 报告 | 5m/15m/30m/60m 信号在分钟数据恢复前不可用；信号是候选，不是买卖建议 |
| 数据入库与质量报告 | 已具备 Wind JSON 导入、新浪备用源、质量摘要、批次记录、宇宙快照、周/月派生聚合、Scanner 5m JSON 幂等导入/聚合入口，以及日 K 缺失/零价/高低价关系异常、负值字段和自然键重复代理检查 | 仓库内 CLI 不联网、不直连 Wind；每日增量和全市场 5m 批量导出仍依赖代理侧/授权数据源；`ingest_wind_export.py` 的 period=3 落归档聚合表，Scanner 分钟引擎需用 `import-minutes` 写 `kline_min`；停牌、退市、抓取失败、ST 和公司行动尚不能完全区分，零 OHLC/缺 OHLC 也可能是停牌或源端占位行 |
| 模拟盘账本 | 已具备任务、股票池、参数版本、信号、订单、成交、资金、持仓、净值、事件、日志和清理审计；逐日引擎含 T+1、费用、滑点、涨跌停/流动性等待、止损/移动止盈/固定止盈/最大持有天数和断点恢复 | 成交为规则近似；未建模真实封单、成交概率、历史涨跌停规则变更、分红送转、退市与完整公司行动 |
| 策略与适配 | 内置 `strict-lab/ema/macd/donchian/rsi/pullback` 策略目录、不可变参数版本、策略排行榜、规则版个股适配评分、离线参数网格/训练-样本外评估/滚动 Walk-forward（默认连续 OOS 组合口径、稳健性门禁和参数衰减检查）及 API/CLI/页面入口 | 连续口径只在非重叠 OOS 折间结转；训练窗仍独立选参，尚未做个股混合分配、多市场状态分层、寻优结果一键采用或真实全市场主流策略性能复跑；个股评分仍不是历史胜率模型 |
| Web 后台 | 单文件离线后台支持 K 线/信号、任务运行与恢复、策略版本、适配评分、日志、记录分页、报表和 Job/质量/寻优聚合总览；提供 Chromium 核心路径 E2E 冒烟脚本 | 尚未做全量浏览器 E2E、SSE/WS、多用户和 HTTPS；进度仍以轮询为主；Walk-forward 本地产物尚未形成稳定入库/登记链路 |
| 运维与导出 | 支持 SQLite 在线备份/manifest、业务库全表 CSV/JSONL/SQL dump、恢复测试和 CLI 清理保护；新增可复用行情库备份脚本，2.33GiB 库已完成一次在线备份与 quick_check | 约 371MB 全市场性能业务库尚未做迁移/导出恢复演练；配置仍以 JSON 文件为主，未全部入库；异地备份、容器/systemd 和真实告警渠道未完成 |
| 定时与通知 | 外部调度平台可在工作日 17:30 触发 nightly；nightly 有交易日闸门、锁、心跳、runstate、失败摘要和可选 webhook；模拟盘任务终态也支持默认关闭的失败/成功 webhook、去重和投递事件 | 仓库不注册系统 cron；`fetch_command` 默认空，不能自动补拉 Wind；当前未配置真实告警 webhook，未做真实 IM/附件渠道联调 |

## 3. 已验证的主要证据路径

- 只读行情库：`/home/user/.doubao/agent_mode/workspace/data/market/data-archive/db/market_archive.sqlite`（约 2.33GiB）。
- 外部数据脚本与导出目录：`/home/user/.doubao/agent_mode/workspace/data/market/data-archive/scripts/`、`exports/wind/`。
- 本轮夜间运行配置：`.scratch/nightly/full_config.json`；运行产物：`.scratch/nightly/reports/nightly/2026-12-31/`。
- 2027-01-01 隔离日 K 冒烟：`.scratch/validation/daily-smoke-10codes-20270101c/`（10 股半年窗口，含 `run.json`、`show.json`、隔离 `paper.db`）；首轮误扫全市场的日志/数据库保留在 `.scratch/validation/daily-smoke-20270101/`，仅作性能基线。
- 2027-01-01 参数寻优小样本证据：`.scratch/optimization/ema-10codes-20270101/`（`parameter_search_results.csv`、`parameter_search_summary.json`；10 股、9 组 EMA 参数，训练段 1,050 个交易日，样本外 60 个交易日）。该目录在 ignored `.scratch`，不是 Git 交付物。
- 2027-01-01 滚动 Walk-forward 小样本证据：`.scratch/optimization/walkforward-ema-10codes-20270101/`（`walk_forward_folds.csv`、`walk_forward_candidates.csv`、`walk_forward_summary.json`；10 股、13 折、252/63 窗口）。该目录同样是 ignored 本地验证产物。
- 2027-01-01 连续组合口径小样本证据：`.scratch/optimization/walkforward-continuous-10codes-20270101b/`（`walk_forward_summary.json`、`walk_forward_equity_curve.csv`、`walk_forward_trades.csv`）；13 折、819 个净值日、95 笔成交、47,631.94 元费用。
- 2027 年交易所日历缓存：`config/ashare_calendar_2027.json`；夜间跳过产物示例为运行目录下 `nightly_<YYYY-MM-DD>.skipped.json`。
- 全市场性能/模拟证据：`.scratch/perf/fullmarket/`，其中包含 SQLite、CSV、HTML/MD 报告；该目录是本地 ignored 运行产物，不作为 Git 交付物。
- 研究报告归档：`/home/user/.doubao/agent_mode/workspace/data/strategy-reports/strategy-backtest-20261231/`。
- 清理清单：`/home/user/.doubao/agent_mode/workspace/data/runtime-archives/cleanup-20261231/`（被删缓存/日志的 SHA256 与元数据）；2027-01-01 首轮冒烟重复警告压缩归档：`/home/user/.doubao/agent_mode/workspace/data/runtime-archives/cleanup-20270101/daily-smoke-20270101-run.err.gz`。

## 4. 已知阻塞与风险

1. **Wind 额度、全市场 5m 与每日增量自动取数**：单股日 K/5m 只读冒烟已成功，Scanner 5m 导入器和幂等测试已完成；但生产库尚未导入全市场 5m，批量 MCP 调用量/限流/额度、每日增量编排、失败重试和批次告警仍未闭环。不得把本地导入器或单股冒烟表述为分钟数据已全量恢复。
2. **每日增量自动取数未闭环**：17:30 任务只负责读本地库、校验、扫描和报告；Wind 导出/入库仍需代理侧或授权数据源执行。
3. **市场主数据不完整**：退市、停牌、ST、板块、上市日、复权因子、分红送转和公司事件缺少权威字段；当前部分状态是代理推断。
4. **模拟成交不是真实成交**：涨跌停、停牌、流动性、滑点、封单、冲击成本和公司行动均为简化模型；历史全市场样例为负收益，不能据此宣称存在最优策略。
5. **真实大库运维演练仍不完整**：2.33GiB 行情库已完成在线备份、quick_check、行数核对和 manifest；但尚未把备份恢复到独立路径做完整应用层对账，约 371MB 性能业务库仍为 v1/14 表，迁移到 v5 后的结果也需单独验证；自动化测试使用临时库。
6. **前端与部署仍需收尾**：已有 Chromium 核心路径冒烟脚本和截图，但不是全量 E2E；实时进度推送、配置入库、容器/systemd 部署、异地备份和真实告警渠道仍待完成。
7. **提交与测试状态**：本轮代码与文档已由 `b5fea9f` 提交并推送到 `origin/feature/chanlun-scanner`；提交前全量 **484 passed in 46.88s**。若后续修改导致测试失败，应保留失败代码和原因，不得为了干净而 stash/删除未完成实现。
8. **参数寻优仍非完整稳健性体系**：已支持连续资金/持仓/挂单/费用结转、滚动稳定性阈值、参数切换率、近端/早期收益衰减和 `robustness_gate`；但训练窗仍只用于选参，重叠 OOS 不提供连续口径，且尚未做个股混合分配、寻优结果一键采用、参数版本与模拟盘任务的 Web 绑定验收或真实全市场性能复跑。小样本负收益与参数漂移不能外推为策略失效或有效结论。

## 5. 文档索引

- 快速开始与命令：[`README.md`](README.md)
- 每日运行和明天恢复步骤：[`docs/DAILY_RUNBOOK.md`](docs/DAILY_RUNBOOK.md)
- 数据库、导出、备份和迁移：[`docs/DATA_AND_STORAGE.md`](docs/DATA_AND_STORAGE.md)
- 后续迭代与验收标准：[`ROADMAP.md`](ROADMAP.md)
- 缠论口径：[`docs/CHANLUN_RULES.md`](docs/CHANLUN_RULES.md)
- 风险边界：[`docs/RISK_AND_LIMITS.md`](docs/RISK_AND_LIMITS.md)
- 历史详细状态：[`docs/archive/DEV_STATUS_20261231.md`](docs/archive/DEV_STATUS_20261231.md)
