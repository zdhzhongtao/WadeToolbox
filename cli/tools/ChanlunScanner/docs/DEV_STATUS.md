# 开发记录

> 一页对齐当前功能、架构边界、开源借鉴和计划。已完成细节看 Git；开发完成后更新状态，不另堆方案文档。

更新：2026-12-31（当日命令行复核；审计时 HEAD=`b0dba4b`，分支 `feature/chanlun-scanner` 与远端同步、工作树干净；全量测试 `418 passed in 45.48s`）

> 本文档是状态主文档。§0 是对照用户总体目标的逐项盘点（含真实库表/行数/任务记录）；§1 之后是模块级口径、设计与开源借鉴。**状态只按命令证据更新：代码写完、测试通过不等于生产数据已通或策略已盈利。**

## 0. 总体目标对齐盘点（2026-12-31 命令核验）

目标原文拆解为 9 项：①每日买卖点与重大信号；②模拟盘+最优策略测试（缠论为主、含主流策略）；③每日基础数据更新+历史数据；④性能优化到可全量跑完；⑤管理后台（看数据/改策略/K线指标/重跑/对比/汇总报告）；⑥找不到全局最优时按数据推荐个股适配策略；⑦最小 K 线（目标 5m）入库、夜间本地聚合其他周期以省 API/时间；⑧Job/配置/策略/基础数据/日志/执行结果全部入库且表数据可导出迁移；⑨更新主文档。

状态分级：**已完成 / 部分完成 / 未开始 / 受阻（外部依赖）**。整体主观完成度约 **60%**：数据底座、模拟盘账本骨架、全市场流式性能与后台主链路已成型；**每日增量自动取数、5m 分钟数据、主流策略接入生产模拟盘、个股适配推荐、日志/配置全入库与一键迁移包**是当前主要缺口。完成度为基于证据的分级判断，不是精确度量。

### 0.1 九项目标总表

| # | 目标 | 状态 | 命令/产物证据（2026-12-31） | 主要缺口 |
| --- | --- | --- | --- | --- |
| 1 | 每日买点/卖点、重大信号 | **部分完成** | 外部平台 cron `19385708672770`（`30 17 * * 1-5`）最近 2026-12-31 17:31:45 成功；夜间冒烟 exit=0、185.57s，`daily_buy=962/daily_sell=0/daily_watch=24/errors=0`；日报 `reports/nightly/2026-12-31/{nightly_*.json,csv,html,report.md}`；台账幂等、多级别优先级过滤与失效标记已实现（见 §2、README §2.3.1） | 5m/分钟信号为空；“重大信号”无独立分级与外发渠道（webhook 仅本地配置后启用，当前未配置、未真实推送；无 IM/附件上传）；信号均为技术候选，不构成买卖建议 |
| 2 | 模拟盘跑策略、测最优（缠论+主流） | **部分完成** | 业务库 15 张表（schema v3）；全市场流式任务 `job_e02ea59e` 完成 2022-06-08~2026-12-30：期末权益 314,485.31、总收益 **-68.55%**、最大回撤 -71.09%、胜率 29.76%、成交 5,722/拒单 57,446、费用 71,484.21（`.scratch/perf/fullmarket/reports/paper_compare_latest.md`）；逐日状态机含 T+1、卖出冻结、部分成交、最低佣金/印花税/滑点、涨跌停与停牌等待原因、signal 外键、崩溃 resume；`GET /api/paper/strategy-leaderboard` 按策略版本聚合 | 生产建任务实际固定单一策略 `strat_strict_lab` v1（`strategies` 表仅 1 行）；EMA/SMA/MACD/唐奇安/RSI/缩量回踩 5 个主流策略只在 `strategy_lab/bt/strategies` 研究注册表与 `run_all.py` 批处理中，**未接入逐日引擎/建任务 API/页面**；参数网格与样本外选优仅研究脚本；当前全市场样例为负收益，**没有可宣称的“最优策略”**；涨跌停/停牌/公司行动为近似模型 |
| 3 | 每日拉最新基础数据+历史 | **部分完成，增量自动取数受阻** | 只读行情库 `market_archive.sqlite` 2.33GiB：`kline_agg` **10,586,065 行/5,596 代码**，区间 2022-06-08~2026-12-30；`stock_master` 5,584 行；`ingest_batch` 27 个批次；质量报告 `data_quality.json`：`status=partial`，最新日 K=2026-12-30（滞后 1 个工作日），12 只滞后代码、1,306 只短历史代理；Wind 口径 5,178,915 行/4,823 只，新浪不复权 5,407,150 行/5,584 只；成交额/换手率/均价约 517 万行（约 49%，主要为 Wind 前复权口径，新浪口径为 NULL） | 仓库内 CLI **不联网、不直连 Wind**；`nightly.fetch_command` 默认空（无头环境不调用 MCP），每日增量靠代理侧 Wind MCP 导出+`ingest_wind_export.py`/`wind_fetch_helper.py` 入库；Wind 配额 `pending=771/failed=25`；`adjustment_meta=0`、`corporate_event=0`、`ingest_error=0`；`stock_master` 的 board/list_date/industry/is_st/trade_status 仅 3 行有值；退市/停牌/抓取失败不可区分，无复权因子与分红送转 |
| 4 | 性能优化、全量跑完 | **基本完成（有实测）** | 日行情按日期块流式读取、keyset 分页、checkpoint/watermark/resume、批量提交；50~500 只矩阵 0.27~5.33s（`.scratch/perf/panel_baseline_matrix_streamwip.md`）；4,823 只全市场流式约 **315.75s、峰值 RSS≈268.66MB**（`.scratch/perf/FINAL_STATUS_20261231.md`）；2026-12-31 夜间全流程冒烟 185.57s、RSS≈920.2MB；418 个测试通过 | 夜间全流程峰值 RSS 偏高（≈0.92GB），逐日回放与全市场扫描仍有优化空间；未引入 Numba/Polars/DuckDB（按 profiling 再决定）；全市场真实模拟盘仅跑过 1 个长区间样例，未做参数矩阵全量对比 |
| 5 | 管理后台：看数据/改策略/K线指标/重跑/对比/汇总报告 | **部分完成** | `web` 子命令单文件离线后台（`static/index.html` 约 2,593 行，无外部 CDN）：登录鉴权、K线+成交量+MACD+中枢+笔+一二类买卖点；旧扫描后台 5 套缠论参数 profile、白名单配置落盘、报表历史、JSON/CSV 导出；模拟盘 API（`paper_trading/api.py`）支持建任务、运行/续跑/重置/暂停/停止、通用记录表分页、净值/成交/资金/持仓、K线信号关联、对比报表、strategy-leaderboard、清理预览/软删/硬删审计；`job_events` 任务时间线已落库 | 策略逻辑/参数版本**不能在页面新建或在线编辑**（建任务时 `strategy_name` 仅展示，后端固定 strict-lab v1；参数版本不可变，新增版本目前只能走代码/脚本）；无 SSE/WS，进度靠轮询；无真实浏览器 E2E 冒烟（仅 HTTP 级测试 + 内联 JS `node --check`）；单管理员口令、无 HTTPS/多用户；跨“策略逻辑”对比（缠论 vs EMA…）需先完成目标②的接入 |
| 6 | 无全局最优时按数据推荐个股适配策略 | **未开始（仅有全局比较雏形）** | `strategy_leaderboard` 按不可变策略版本聚合（要求 ≥20 个交易日且有成交，按 Sharpe 排序）；研究脚本 `strategy_lab/merge_report.py::best_strategy_oos` 做样本外全局选优 | 没有“个股特征 × 策略历史表现”的匹配模型/规则，无 per-code 推荐 API/页面；样本不足、费用、回撤、容量与数据缺口未参与个股级降级；当前只有 1 个生产策略版本，无法横向推荐 |
| 7 | 最小 K 线（5m）入库，夜间本地聚合 15/30/60m、周/月 | **链路完成，数据受阻** | 分钟聚合 `aggregate-minutes`：5m→15/30/60m，按交易时段分桶、缺槽不补造、幂等写 `kline_min`（有测试）；周/月聚合 `aggregate-higher`：日K→周/月 JSON/CSV 与独立库 `kline_agg_higher`（不写主库 period=11/12，有测试）；nightly 自动接线聚合与质量统计；`minute_kline` 旧表 0 行、分钟库 `kline_min` 0 行，质量报告 `minute.status=unavailable` | Wind 5m（period=3）额度/导入未恢复；活跃主库 `kline_agg` 只有 `period='10'`，**周/月 line 未实际批量生成**（Web 切周/月在 SQLite 口径下会空，需先 `aggregate-higher --output-db` 或用旧 JSON 缓存）；分钟级多级别信号尚无真实数据验证 |
| 8 | Job/配置/策略/基础数据/日志/结果入库，且可导出迁移 | **大部分完成（日志与配置入库、全表导出待补）** | 行情库 10 张表（`kline_agg/stock_master/ingest_batch/ingest_error/archive_manifest/data_source_snapshot/adjustment_meta/corporate_event/snapshot_indicator/minute_kline`）；业务库 15 张表（见 §0.2）；`export_archive.py` 产出整库 SQLite+**每表 CSV**+SHA256 清单+tar.gz；`ops/backup.py` 在线备份+manifest+保留策略（显式 `--prune` 才清理）；模拟盘报表 CSV（summary/trades/cash_ledger/equity/positions）与 HTTP records 分页 JSON；schema 幂等迁移 v1→v3 | 模拟盘库**没有一键全表 CSV/JSON dump**（迁移目前靠整库文件/备份 + 5 类报表 CSV）；全局配置仍是 JSON 文件（`config/*.json`、Web 白名单落盘），无配置表；**应用运行日志仍是文件**（`.scratch/nightly-runs/`、测试日志等），`job_events` 只记录任务时间线，不等于全量日志表；2.33GB 真实库备份/恢复未演练；无容器/服务化部署文档 |
| 9 | 定时实际触发 + 结果推送 | **部分完成** | 平台定时任务 2 个均 Active：`19385708672770` 工作日 17:30 扫描（2026-12-31 17:31:45 成功，下次 2027-01-01 17:30）；`19416119074306` 一次性任务 2027-01-01 08:30 Wind 配额恢复探测；nightly 有 flock 互斥/心跳/僵尸接管/同日幂等/manifest；`notify/webhook.py` 有限重试+退避+指纹幂等；Web 进程内 scheduler 默认关闭 | 仓库不注册系统 cron/计划任务，触发依赖云电脑/平台在线；webhook 未配置、无附件与 IM 渠道，失败告警不外发；进程停机错过的交易日不补跑（内部 scheduler 口径） |

### 0.2 数据库与表结构（2026-12-31 实测）

**行情只读库**：`/home/user/.doubao/agent_mode/workspace/data/market/data-archive/db/market_archive.sqlite`（2,333,855,744 字节；与运行配置中的 `/home/user/Doubao/chats/38457040031163906/work/data-archive/db/market_archive.sqlite` 为同一 inode 的绑定挂载）。`PRAGMA quick_check=ok`。

| 表 | 行数 | 用途/备注 |
| --- |---: | --- |
| `kline_agg` | 10,586,065 | 日K主表（当前仅 `period='10'`）；同代码同日多来源（`wind_mcp` 前复权 `adjustment_type='0'` / `sina_public` 不复权 `'2'`），读取按来源/`fetched_at` 去重；amount/turnover_rate/avg_price 主要在 Wind 口径 |
| `stock_master` | 5,584 | 代码/名称/交易所；board/list_date/industry/is_st/trade_status 仅 3 行非空，元数据回填是已知缺口 |
| `ingest_batch` | 27 | 入库批次（wave-1~18 等），含 success/failed 计数 |
| `data_source_snapshot` | 2 | 数据源覆盖说明 |
| `archive_manifest` | 1 | 归档清单（SHA256/记录数） |
| `minute_kline` | 0 | 旧分钟表（空）；新分钟链路使用独立 `kline_min` |
| `corporate_event` / `adjustment_meta` / `snapshot_indicator` / `ingest_error` | 0 | 公司事件、复权因子、指标快照、入库错误明细均未积累 |

**模拟盘业务库**：路径由 `PAPER_TRADING_DB` 或配置 `paper_trading.db_path` 决定；仓库内全市场证据库为 `.scratch/perf/fullmarket/paper_fullmarket.sqlite`（约 371MB，14 表；当前代码 `schema/migrations/paper_trading_schema.sql` v3 另含 `job_events`，全新库共 **15 表**）：

| 表 | 证据行数（全市场任务库） | 用途 |
| --- |---: | --- |
| `paper_jobs` | 1 | 模拟任务主表（宇宙/区间/初始资金/状态/水位） |
| `job_universe` | 4,823 | 任务股票池 |
| `job_parameters` | 5 | 费用/流动性/风控/日期/行情源等参数 JSON |
| `job_runs` | 1 | 运行记录（耗时/RSS/吞吐/错误；性能字段由 annotate 补写） |
| `job_events` | （旧库未建，新库有） | 任务操作/阶段时间线 |
| `strategies` / `strategy_versions` | 1 / 1 | 策略元数据与**不可变参数版本**（当前仅 strict-lab v1） |
| `signal_events` | 574,131 | 缠论/策略信号（含方向、类别、确认与可执行说明、外键） |
| `orders` | 63,168（含等待/冻结字段） | 挂单/拒单/等待原因、`frozen_shares` |
| `fills` / `cash_ledger` | 5,722 / 5,722 | 成交与资金流水 |
| `positions` | 1,124 | 持仓（含可卖/冻结） |
| `equity_snapshots` | 1,110 | 每日权益水位（断点续跑依据） |
| `cleanup_audit` | 0 | 清理审计（软删/硬删/备份） |
| `schema_migrations` | 1（旧库） | 迁移版本；代码内已幂等演进到 v3（逐日状态机） |

**分钟库**：`.scratch/nightly/minute.sqlite` 仅 `kline_min` 表、**0 行**。周/月派生库 `kline_agg_higher` 由 `aggregate-higher --output-db` 显式生成，当前未在真实数据上批量落地。

### 0.3 每日运行链路（2026-12-31 实际形态）

```text
[代理侧 Wind MCP 导出/入库]  ← 仓库内不联网；fetch_command 默认空；配额恢复探测任务 2027-01-01 08:30
        │（ingest_wind_export.py / wind_fetch_helper.py / ingest_pipeline.py 幂等入库）
        ▼
只读行情库 market_archive.sqlite（日K；5m 空）
        │  平台 cron 工作日 17:30 触发 nightly（config/.scratch/nightly/full_config.json）
        ▼
freshness/coverage 质量报告（data-quality；partial：滞后/分钟空/Wind pending）
        ▼
日K全市场扫描 → 台账幂等写入 → 多级别联立（分钟空时仅日级，不造数）
        ▼
5m→15/30/60m 聚合（无数据则 skip）；周/月需另跑 aggregate-higher
        ▼
nightly_YYYY-MM-DD.{json,csv,html} + report.md/html + artifacts_manifest.json
        ▼
notification_manifest.json；webhook 仅在配置后重试推送（当前未配置）
```

注意：**“每天自动拉到最新日K”尚未在仓库内闭环**——17:30 的 cron 只负责扫描与报告，数据抓取依赖代理侧执行与 Wind 额度；质量报告能发现滞后但不能自动补抓。

### 0.4 策略与模拟盘现状

- **缠论主链路**：分型/包含合并/笔/线段/中枢/背驰/MACD/一二类买卖点；多级别优先级 日>60m>30m>15m>5m，反向趋势信号标记 `filtered`，失效条件为收盘越过信号 K 线极值；研究侧采用因果确认日（滚动前缀重算，避免未来函数），几何确认日另行保留（`strategy_lab/bt/chanlun.py`、`tests/test_chanlun_confirm.py`）。
- **主流策略（研究框架）**：`ema`（可切 SMA）、`macd`、`donchian`（移动止盈/超时）、`rsi`（超卖回升+固定止盈止损）、`pullback`（缩量回踩均线），指标含 EMA/SMA/RSI/MACD/唐奇安/ATR（`strategy_lab/bt/strategies/__init__.py`）。它们由 `strategy_lab/run_all.py` 批量驱动并产出 `strategy_metrics.csv` 等；**尚未注册进生产 `PaperService`/Web 建任务流程**。
- **成交口径（可审计近似，非真实成交）**：T 日信号、T+1 开盘近似成交；买佣金 0.025%、卖佣金 0.025%+印花税 0.05%、双边滑点 0.05%、最低佣金 5 元（可配置/置 0）；T+1 可卖、卖出冻结、部分成交释放；涨跌停近似阈值（主板 9.8%、创业/科创 19.8%、北交 29.8%、ST 4.9%，容差 0.1pct，未建模历史规则变更）；近 20 日成交额/换手率流动性代理；无行情/涨停买/跌停卖写等待原因与拒单统计。
- **性能与结果证据**：全市场流式 4,823 只、2022-06-08~2026-12-30 跑完（315.75s/RSS≈268.66MB），但权益 -68.55%、胜率 29.76%、拒单 57,446 远大于成交 5,722；该结果只说明**当前参数与近似成交口径下没有正期望证据**，不能外推为“缠论无效”或“最优策略已找到”。样本外/参数网格结论由研究脚本产出，其 artifacts 位于外部工作目录（`work/backtest/artifacts/...`），本 Git 仓库未携带，需要时应把结论与 CSV 固化进仓库或业务库。
- **个股适配推荐**：未实现。现有 `strategy_leaderboard` 是“任务/策略版本”维度的全局排名，不是“某只股票该用哪个策略”。

### 0.5 管理后台现状（`web` 子命令）

- 旧扫描后台：K线/成交量/MACD/中枢/笔/买卖点箭头与信号表；日/周/月切换（依赖对应 period 数据）；5 套缠论参数 profile 与自定义 profile、“采用为当前策略”落盘；白名单配置写回（指定 `--config` 时同步用户 JSON）；报表按日归档与历史列表；JSON/CSV 数据导出；持仓/关注簿维护；进程内交易日调度线程（默认关闭）。
- 模拟盘后台（`/api/paper/*`）：任务创建（宇宙模式、初始资金、仓位/持仓上限/手数、费用、流动性、日期区间、风控参数）、后台运行/续跑/重置/暂停/停止、`job_events` 时间线、通用记录表分页与过滤、净值曲线、K线+信号+成交关联、静态归档报表、多任务对比报表、策略排行榜、清理预览/软删/硬删（需精确任务名确认）与 `cleanup_audit`。
- 明确缺口：页面不能新增/编辑策略逻辑与策略版本（参数版本不可变，新策略接入需开发）；无 SSE/WebSocket（轮询）；前端未经真实浏览器端到端验证；无多用户/HTTPS；跨策略逻辑对比与个股推荐未做。

### 0.6 部署迁移、备份与导出

- **行情库迁移**：`data_archive/scripts/export_archive.py` 产出 `archive/<时间戳>/`：整库 SQLite、`csv/<表>.csv` 分表导出、`manifest.json`（记录数/SHA256）、可选 tar.gz；`ops/backup.py`（`backup` CLI）用 SQLite online backup 只读备份并写 sidecar manifest，`--keep` 仅在显式 `--prune` 时清理。
- **业务库迁移**：`schema/migrations/paper_trading_schema.sql` 可全新建库（schema_migrations 版本表），`paper_trading/db.py::migrate_schema` 幂等执行并补 v2/v3 ALTER；报表导出 5 类 CSV（summary/trades/cash_ledger/equity/positions）；HTTP `records` 支持按表分页 JSON 复制。**尚缺**：业务库一键全表 CSV/JSONL 导出与打包（当前整库文件复制即可迁移，表级复制需自行用 `.dump`/API）。
- **配置与日志**：配置为 JSON 文件（`config/default_config.json`、`config/full_market.json`、`config/nightly.example.json` 与 Web 落盘的用户配置），无配置入库表；运行日志为文件（`.scratch/nightly-runs/`、`.scratch/test-runs/`、各报告目录），任务级事件在 `job_events`。
- **未演练项**：2.33GB 真实行情库的备份/恢复与异地保留；无 systemd/容器/开机自启部署文档（外部平台 cron 依赖云电脑）。

### 0.7 建议下一步批次（按依赖顺序）

1. **P0 数据闭环（最高优先）**：Wind 额度恢复后导入 5m 并验证 `minute_scan.status=ok` 与 15/30/60m 聚合；把每日增量抓取编排进 nightly（`fetch_command` 或独立代理定时任务 + 幂等入库/失败隔离）；回填 `stock_master`（板块/上市日/ST/行业）与停复牌、退市、分红送转/复权因子；区分“停牌/退市/抓取失败”。
2. **P1 策略优选与推荐**：把 5 个主流策略注册进生产策略表与建任务/对比 API，支持同口径多策略+多参数对比；排名强制样本量/费用/回撤/容量/数据缺口降级；先做**规则版个股适配**（趋势/波动/流动性/数据长度→候选策略），再谈模型；把参数网格与样本外 CSV 结论固化入库。
3. **P2 成交真实性**：精确涨跌停/停牌/退市与公司行动、幸存者偏差、封单与冲击成本；先小宇宙真实库核对权益/账本，再扩全市场。
4. **P3 后台与可观测**：策略版本在线管理（新建版本而非覆盖）、SSE/进度推送、浏览器 E2E、`app_logs` 日志表、可选配置表、业务库全表 CSV/JSONL 导出与一键迁移包。
5. **P4 运维**：真实备份+恢复演练、失败告警外发（webhook/IM/附件）、部署文档与调度看门狗、重启后僵尸 run 自动接管的线上验证。

合规红线不变：不接券商、不自动下单、不承诺收益；所有信号与模拟结果均为技术研究候选。

---

## 1. 系统形态

```text
行情源/本地行情库
  → 数据更新、补录、质量校验
  → 日K/分钟K、指标与缠论结构
  → 策略信号
  → 模拟执行/撮合、资金/持仓/成交/净值账本
  → Job 调度与后台 Worker
  → Web 管理后台（动态查库、图表、任务操作）
  → CSV/HTML/MD 归档与通知
```

当前是**单机 PC 研究后台**：Python 3.11 + SQLite + 标准库 HTTP；行情库只读，模拟盘业务库独立。先不引入 Go/Bun/React/Redis/K8s，除非真实并发、部署或前端复杂度证明需要。

## 2. 功能地图

> 2026-12-31 逐项目标对齐、真实库表行数与证据路径见 **§0**；下表保留模块级能力口径，若两者冲突以 §0 与代码/数据库实测为准。

| 模块 | 已具备 | 主要缺口 / 下一步 |
| --- | --- | --- |
| 行情数据 | 本地日K库只读；全市场流式读取、keyset 分页、checkpoint、断点续跑 | 每日增量更新、历史补录、数据质量报告；Wind 5m 未接通前分钟线保持 `empty/unavailable` |
| 指标与缠论 | K线、成交量、笔、分型、中枢、买卖点、MACD；网页可按代码和日期查看 | 指标/结构持久化、多周期联立、分钟级结构；当前主要按需计算 |
| 策略与信号 | 缠论信号、策略版本与参数快照、任务级参数、策略排行榜初版 | 样本量/费用/回撤/容量综合排名、每日推荐理由、信号生成与执行解耦 |
| 模拟交易 | 次日开盘近似成交、佣金/最低佣金/印花税/滑点、资金流水、持仓、成交、信号、净值回撤、归档重算 | 涨跌停、停牌、流动性、ST/板块、退市、公司行动、幸存者偏差、真实成交概率；分钟级/实时成交未实现 |
| Job 与调度 | 手动运行、后台线程、状态轮询、`job_runs` 计数/耗时/RSS/吞吐、`job_events` 操作时间线 | 17:30 真实触发、重启恢复、僵尸 run 接管、心跳超时、失败重试、日志、队列化 |
| Web 后台 | 灵活建任务、股票池/费用/日期/仓位配置、任务列表、分页记录、净值曲线、缠论图表、深链、重置归档、排行榜 | 真实浏览器冒烟；小任务同步快速结果、结果缓存、SSE/WS 进度；后续再考虑多用户和 React 迁移 |
| 报表与通知 | 成交/资金/持仓/净值 CSV，HTML/MD 汇总，文件归档，JSON webhook 摘要 | 定时产物推送、附件上传、飞书/企业微信/邮件等渠道、推送失败重试 |
| 存储与运维 | SQLite 幂等迁移、业务库备份、重置前归档、Git 管理源码 | 备份恢复演练；多 worker/多用户时再评估 PostgreSQL、Redis、对象存储和容器部署 |

## 3. 秒级响应目标

“点按钮 1 秒出结果”只适用于**小样本、短窗口、命中缓存或预计算**；全市场长历史回放当前实测约 315 秒，不能伪装成 1 秒。

| 场景 | 目标（待基准验证） | 实现手段 |
| --- | --- | --- |
| 单股/短窗口/热缓存 | HTTP 接收和首屏查询毫秒级，结果尽量 P95 `<1s` | 限定日期、代码索引、图表 payload 缓存、同步快任务通道 |
| 500 只/近 1 年 | 点击后立即返回 job_id，后台异步跑；结果目标 `<10s` | 分片读取、批量计算、向量化、避免全量 concat/groupby |
| 全市场/全历史 | 不承诺 1 秒；后台运行、进度可见、可断点续跑 | 流式批次、checkpoint、写入批量提交、结果缓存、worker 并发上限 |
| 页面记录/图表查询 | 常规分页查询 P95 `<300ms` | 分页、覆盖索引、只读行情库、避免请求内全市场重算 |

关键设计：

1. **请求与执行分离**：按钮先创建 job 并返回 `job_id`；小任务可走同步快通道，大任务走后台 worker，前端轮询或 SSE。
2. **结果缓存**：按 `行情数据版本 + 股票池 + 日期窗口 + 策略/费用参数 hash` 缓存摘要、净值、图表和报表。
3. **增量计算**：每日数据更新后预计算日面板、指标和缠论结构；重复打开图表时读结果表，不每次扫全历史。
4. **信号与成交解耦**：信号生成先落 `signal_events`，执行器再按规则生成订单/成交；历史回测是次日开盘批量 replay，仿真盯盘是每日更新后生成次日待执行订单。
5. **不伪造实时执行**：当前没有分钟线和交易通道，不能声称“信号出现当秒成交”；未来分钟数据接通后再做盘中触发，真实下单仍需用户另行授权。

## 4. 开源借鉴

只吸收设计和可选依赖，不整体替换当前 Python/SQLite 内核；引入前核 license、维护状态和 A 股口径。

| 方向 | 参考项目 | 借鉴点 | 当前不直接采用的原因 |
| --- | --- | --- | --- |
| 回测/事件引擎 | [NautilusTrader](https://github.com/nautechsystems/nautilus_trader)、[Lean](https://github.com/QuantConnect/Lean)、[Zipline Reloaded](https://github.com/stefan-jansen/zipline-reloaded)、[backtesting.py](https://github.com/kernc/backtesting.py)、[Backtrader](https://github.com/mementum/backtrader) | 订单/成交/持仓/事件生命周期、bar 与 tick 区分、回测和实盘同构的思想；Backtrader 适合读事件模型，但不适合作为新依赖 | 框架内置资产、数据、经纪商和生命周期与 A 股 T+1、涨跌停、印花税、复权、停牌口径不完全一致；Backtrader 已长期不活跃，backtesting.py 为 AGPL |
| 向量化性能 | [VectorBT](https://github.com/polakowo/vectorbt)、[Numba](https://github.com/numba/numba)、[Polars](https://github.com/pola-rs/polars)、[DuckDB](https://github.com/duckdb/duckdb) | 参数批量扫描、NumPy/Numba 热路径加速、列存分析、SQL 直接查 Parquet/CSV；先用于指标和面板性能验证 | 全市场长历史的事件撮合仍需逐日状态机；VectorBT 许可证含 Commons Clause，Polars/DuckDB 会增加依赖和数据格式迁移成本，按 profiling 结果引入 |
| A股数据 | [AKShare](https://github.com/akfamily/akshare)、[Tushare](https://github.com/waditu/tushare)、[mootdx](https://github.com/mootdx/mootdx)、[stockdata-hub](https://github.com/weijia/stockdata-hub)、[a-share-data-sources](https://github.com/ychenfen/a-share-data-sources)、[a-stock-data](https://github.com/smallrank/a-stock-data) | 多源优先级/兜底、统一 OHLCV 契约、成交量单位与复权因子校验、限流/空响应视为失败、涨跌停/板块/交易日/退市数据口径 | 当前权威源是本地 Wind 前复权库；公开源只能作为补录/备用源，需独立对账、限速和缓存，不能静默覆盖主库 |
| 任务队列/调度 | [Celery](https://github.com/celery/celery)、[RQ](https://github.com/rq/rq)、[ARQ](https://github.com/python-arq/arq)、[APScheduler](https://github.com/agronholm/apscheduler)、[Procrastinate](https://github.com/procrastinate-org/procrastinate)、[Temporal](https://github.com/temporalio/temporal) | 任务状态、重试/退避、心跳、死任务接管、定时触发、延迟任务和工作流编排；当前可先做 SQLite/DB 队列，再视并发升级 | Redis/RabbitMQ/独立 worker/Temporal 对单机研究后台偏重；Temporal 适合跨服务长期工作流，现阶段不需要 |
| Web 图表 | [Lightweight Charts](https://github.com/tradingview/lightweight-charts)、[KLineChart](https://github.com/klinecharts/KLineChart)、[Apache ECharts](https://github.com/apache/echarts)、[HQChart](https://github.com/jones2000/HQChart) | 高性能 K 线、成交量/副图、指标、十字光标、成交标记、移动端和 A 股常用指标；未来 React 化时优先评估 KLineChart/Lightweight Charts | 当前原生 SVG 能满足离线内嵌和中枢/笔/买卖点自定义；迁移到前端框架前不提前重写 |
| 策略/因子研究 | [Microsoft Qlib](https://github.com/microsoft/qlib)、[vn.py](https://github.com/vnpy/vnpy)、[RQAlpha](https://github.com/ricequant/rqalpha) | 因子/模型研究、A 股本地化回测、行情/交易/模拟/可视化模块划分和策略插件化 | Qlib/vn.py 体系大且偏机器学习/实盘平台；当前目标是缠论规则、账本和可核验模拟，先保持小内核 |

落地顺序：

1. 先抄**数据质量与多源兜底**思想：统一字段、单位、复权、空响应、限流、失败原因和源优先级。
2. 再抄**任务可靠性**：DB 任务表、心跳、重试、超时、重启恢复、阶段耗时和日志。
3. 性能热点确认后，只引入一个计算加速项（Numba/Polars/DuckDB 三选一或按需组合）。
4. 前端复杂度上升后再迁移 KLineChart/Lightweight Charts，不把图表库当架构重建理由。

## 5. 今日可做（不依赖明日新行情）

1. 真实 HTTP 冒烟：建任务、同步/后台运行、轮询、详情、图表、记录分页、重置、深链。
2. 加单股/短窗口快速预览路径和结果缓存键，先把“小任务秒回”做出来。
3. 补分阶段耗时、CPU/RSS/磁盘/吞吐采样和 50/200/500 只、1 年/3 年/全历史基准脚本。
4. Job 状态持久化：服务重启后把 `running` 标记为中断/可恢复，避免页面假运行。
5. 信号事件与执行结果可追溯：页面从成交跳到信号、K线、中枢和买卖点。
6. 补“信号确认日 → 次日开盘成交”的口径说明和拒单原因统计，不把未建模涨跌停/停牌说成已精确成交。

## 6. 后续计划

1. 每日更新/补录/质量校验和 17:30 调度闭环。
2. 模拟成交真实性：涨跌停、停牌、流动性、费用、退市/幸存者偏差和公司行动。
3. 策略排行榜与推荐理由：样本不足、回撤、费用、容量和数据缺口必须参与降级。
4. 性能热点确认后再做指标物化、Parquet/DuckDB、向量化或 Go/Rust worker；不提前换语言。

## 7. 验证与边界

```bash
cd cli/tools/ChanlunScanner
PYTHONPATH=src:tests python3 -m pytest -q
```

- 最近验证：`315 passed`，内联 JS `node --check` 通过；提交区间 `54c468b..9c16b06`，已推送 `feature/chanlun-scanner`。
- 2026-12-31 数据层/可靠性批次：新增 `data/coverage.py`（新鲜度/覆盖度机器报告、`data-quality` CLI）、`nightly/runstate.py`（flock 锁/心跳/僵尸接管/失败摘要/产物清单）、`notify/manifest.py`+`notify/webhook.py`（本地通知 manifest、webhook 重试与幂等指纹）、`data/ingest_pipeline.py`（薄编排/批次/失败隔离）；nightly 接入质量报告与 manifest，scheduler 失败状态落盘。新增 57 个测试；排除并行进行中的 `test_paper_service.py`/`test_paper_api.py`（其失败属 paper_trading WIP，本批次未改该目录）后 `357 passed in 30.66s`，峰值 RSS≈104MB。真实只读库 `data-quality` 取证：overall=partial、日K 10,586,065 行/5596 只、12 只滞后代码（停牌/退市/抓取失败不可区分）、5m 为空（unavailable/minute_empty）、Wind pending=771/failed=25，耗时约 43s（未算 SHA256）。
- 2026-12-31 模拟盘逐日状态机批次：默认 `engine=daily`，从现金流水、持仓、挂单重建状态；按交易日提交水位，支持崩溃续跑/僵尸接管、T+1 可卖结算、卖出冻结与部分成交释放、最低佣金/印花税/滑点、涨跌停与停牌等待原因、信号外键和数据缺口展示；HTTP 支持同步崩溃钩子与 resume，前端展示冻结/等待/信号关联/缺口。新增 17 个状态机与 HTTP 测试。
- 2026-12-31 整合验证：`389 passed in 39.60s`（墙钟 41.47s，子进程峰值 RSS≈112.1MB），`git diff --check` 通过，内联 JS `node --check` 通过。外部 cron `19385708672770` 于 2026-12-31 17:31:45 成功执行；日报最新交易日为 2026-12-30，5m 仍为空，Wind 额度/分钟导入和精确公司事件仍是外部依赖。
- 2026-12-31 M1 宇宙快照/备份编排/周月聚合批次：新增 `data/universe_snapshot.py`（`universe-snapshot` CLI；主数据+日K代理分类、JSON/CSV、独立库 `universe_status` 幂等 upsert、K线孤儿/滞后质量计数）、`ops/backup.py`（`backup` CLI；SQLite online backup、SHA256/行数 manifest、`--keep` 仅在显式 `--prune` 下清理）、`data/higher_export.py`（`aggregate-higher` CLI；周/月聚合 JSON/CSV 与独立库 `kline_agg_higher` 幂等写回）；web 新增登录态只读 `GET /api/universe`。新增 29 个测试（宇宙 14、备份 7、聚合 8、API 3，含真实子进程 CLI）。真实只读库取证：5584 只主数据代码全部有最新报价（exit=3 partial，约 32s），K线侧 5596 代码中 12 只孤儿/滞后；单代码 2026H1 月聚合 6 行（同日多来源按 fetched_at 去重 116 行）。未实际备份 2.33GB 主库、未写主库、未联网。
- 2026-12-31 19:45 变更后全市场本地夜间冒烟：命令退出码 0，耗时 185.57s、峰值 RSS≈920.2MB；计数 `daily_buy=962/daily_sell=0/daily_watch=24/errors=0`，新鲜度仍为 `partial`（最新日 K=2026-12-30），分钟仍为 `empty`，webhook 未配置而 skipped，本地通知 manifest 已生成。该结果验证新运行台账/质量报告/产物清单接线，不代表 Wind 额度或分钟数据已恢复。
- 不自动下单、不接真实交易通道、不承诺收益。
- 分钟数据、真实券商成交、精确退市/停牌/公司行动与附件上传渠道不得标记为已完成；当前成交约束为可审计的近似模型。
- 只推送 `feature/chanlun-scanner`，不操作 `main/master`。
