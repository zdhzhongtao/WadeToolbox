# 开发记录

> 一页对齐当前功能、架构边界、开源借鉴和计划。已完成细节看 Git；开发完成后更新状态，不另堆方案文档。

更新：2026-12-31 夜间离线收尾（基线 `4cd6cc6`；策略/评分/导出批次 `829bc96`；风控退出/前端闭环/恢复与可观测批次 `69c9424`；最终全量测试 `435 passed in 42.21s`）。**冲突时以 §0.9 的最新三态清单为准。**

> 本文档是状态主文档。§0 是对照用户总体目标的逐项盘点（含真实库表/行数/任务记录）；§1 之后是模块级口径、设计与开源借鉴。**状态只按命令证据更新：代码写完、测试通过不等于生产数据已通或策略已盈利。**

## 0. 总体目标对齐盘点（2026-12-31 命令核验）

目标原文拆解为 9 项：①每日买卖点与重大信号；②模拟盘+最优策略测试（缠论为主、含主流策略）；③每日基础数据更新+历史数据；④性能优化到可全量跑完；⑤管理后台（看数据/改策略/K线指标/重跑/对比/汇总报告）；⑥找不到全局最优时按数据推荐个股适配策略；⑦最小 K 线（目标 5m）入库、夜间本地聚合其他周期以省 API/时间；⑧Job/配置/策略/基础数据/日志/执行结果全部入库且表数据可导出迁移；⑨更新主文档。

状态分级：**已完成 / 部分完成 / 未开始 / 受阻（外部依赖）**。整体主观完成度约 **72%**：数据底座、模拟盘账本骨架与风控退出、全市场流式性能、后台策略/评分/日志核心闭环、主流策略参数化接入、规则版个股适配评分、业务库导出恢复测试和夜间可观测已成型；**每日增量自动取数、5m 分钟数据、真实全市场增量/性能复跑、个股历史表现适配模型、配置入库、真实 2.33GB 行情库备份恢复和浏览器 E2E** 仍是主要缺口。完成度为基于证据的分级判断，不是精确度量。

### 0.1 九项目标总表

| # | 目标 | 状态 | 命令/产物证据（2026-12-31） | 主要缺口 |
| --- | --- | --- | --- | --- |
| 1 | 每日买点/卖点、重大信号 | **部分完成** | 外部平台 cron `19385708672770`（`30 17 * * 1-5`）最近 2026-12-31 17:31:45 成功；夜间冒烟 exit=0、185.57s，`daily_buy=962/daily_sell=0/daily_watch=24/errors=0`；日报 `reports/nightly/2026-12-31/{nightly_*.json,csv,html,report.md}`；台账幂等、多级别优先级过滤与失效标记已实现（见 §2、README §2.3.1） | 5m/分钟信号为空；“重大信号”无独立分级与外发渠道（webhook 仅本地配置后启用，当前未配置、未真实推送；无 IM/附件上传）；信号均为技术候选，不构成买卖建议 |
| 2 | 模拟盘跑策略、测最优（缠论+主流） | **部分完成** | 业务库已升级到 schema v4（17 张表，新增 `stock_strategy_fit`、`app_logs`，`strategy_versions.fingerprint`）；全市场流式任务 `job_e02ea59e` 完成 2022-06-08~2026-12-30：期末权益 314,485.31、总收益 **-68.55%**、最大回撤 -71.09%、胜率 29.76%、成交 5,722/拒单 57,446、费用 71,484.21（`.scratch/perf/fullmarket/reports/paper_compare_latest.md`）；逐日状态机含 T+1、卖出冻结、部分成交、最低佣金/印花税/滑点、涨跌停与停牌等待原因、signal 外键、崩溃 resume；`GET /api/paper/strategy-leaderboard` 按策略版本聚合。`829bc96` 后建任务 API/CLI 可传 `strategy` 与 `strategy_params`，EMA/MACD/唐奇安/RSI/缩量回踩经事件适配进入逐日/批量路径，策略版本按参数指纹不可变复用或递增；信号 `confirm_mode` 按策略来源区分 | 主流策略的**全市场流式增量指标状态机仍待真实全市场复跑**：当前新增小样本 EMA 流式/批量最终信号一致性测试，不能宣称全市场性能已验证；策略参数不可变版本编辑 UI 已接入（参数网格与样本外选优固化仍缺）；逐日引擎已落地止损、移动止盈、固定止盈、最大持有天数及跌停/低流动性阻断等待（`69c9424`，6 个风控回归用例），但跳空/封单/真实成交概率仍为保守近似；当前全市场样例为负收益，**没有可宣称的“最优策略”**；涨跌停/停牌/公司行动为近似模型 |
| 3 | 每日拉最新基础数据+历史 | **部分完成，增量自动取数受阻** | 只读行情库 `market_archive.sqlite` 2.33GiB：`kline_agg` **10,586,065 行/5,596 代码**，区间 2022-06-08~2026-12-30；`stock_master` 5,584 行；`ingest_batch` 27 个批次；质量报告 `data_quality.json`：`status=partial`，最新日 K=2026-12-30（滞后 1 个工作日），12 只滞后代码、1,306 只短历史代理；Wind 口径 5,178,915 行/4,823 只，新浪不复权 5,407,150 行/5,584 只；成交额/换手率/均价约 517 万行（约 49%，主要为 Wind 前复权口径，新浪口径为 NULL） | 仓库内 CLI **不联网、不直连 Wind**；`nightly.fetch_command` 默认空（无头环境不调用 MCP），每日增量靠代理侧 Wind MCP 导出+`ingest_wind_export.py`/`wind_fetch_helper.py` 入库；Wind 配额 `pending=771/failed=25`；`adjustment_meta=0`、`corporate_event=0`、`ingest_error=0`；`stock_master` 的 board/list_date/industry/is_st/trade_status 仅 3 行有值；退市/停牌/抓取失败不可区分，无复权因子与分红送转 |
| 4 | 性能优化、全量跑完 | **基本完成（有实测）** | 日行情按日期块流式读取、keyset 分页、checkpoint/watermark/resume、批量提交；50~500 只矩阵 0.27~5.33s（`.scratch/perf/panel_baseline_matrix_streamwip.md`）；4,823 只全市场流式约 **315.75s、峰值 RSS≈268.66MB**（`.scratch/perf/FINAL_STATUS_20261231.md`）；2026-12-31 夜间全流程冒烟 185.57s、RSS≈920.2MB；418 个测试通过 | 夜间全流程峰值 RSS 偏高（≈0.92GB），逐日回放与全市场扫描仍有优化空间；未引入 Numba/Polars/DuckDB（按 profiling 再决定）；全市场真实模拟盘仅跑过 1 个长区间样例，未做参数矩阵全量对比 |
| 5 | 管理后台：看数据/改策略/K线指标/重跑/对比/汇总报告 | **部分完成（核心闭环已接）** | `69c9424` 后单文件后台已接入策略列表/启用停用/载入当前版本/保存不可变新版本、适配评分表单与结果表、日志级别/job/组件/事件过滤与详情；建任务表单支持研究策略、策略参数 JSON、风控参数 JSON；手动运行/续跑/重置/暂停/停止、记录分页、净值/成交/资金/持仓、K线信号关联、对比报表、strategy-leaderboard 仍可用；`job_events` 与 `app_logs` 已落库 | 未做真实浏览器点击 E2E（仅 HTTP 级测试 + 内联 JS `node --check`）；无 SSE/WS，进度靠轮询；单管理员口令、无 HTTPS/多用户；跨“策略逻辑”对比的前端展示、复杂表单校验和移动端体验仍需补 |
| 6 | 无全局最优时按数据推荐个股适配策略 | **部分完成（规则版+前端已接，历史表现适配未做）** | `paper_trading/fit.py` 按趋势强度/斜率/波动/流动性/位置/RSI/回踩缩量等特征输出 EMA/MACD/唐奇安/RSI/缩量回踩的 0..100 分、等级、原因和特征；`POST /api/paper/strategy-fit/score`、`GET /api/paper/strategy-fit`、CLI `fit-score [--strategy]` 可离线计算并持久化；`69c9424` 前端已提供代码列表、策略过滤、评分触发表和结果表；`strategy_leaderboard` 仍提供策略版本全局排名 | 评分不是个股历史回测胜率/最优策略模型，未把该股票-策略的费用、回撤、容量、样本外表现和数据缺口反馈进分数；尚未支持按个股自动分配不同策略版本并在同一任务内混合执行 |
| 7 | 最小 K 线（5m）入库，夜间本地聚合 15/30/60m、周/月 | **链路完成，数据受阻** | 分钟聚合 `aggregate-minutes`：5m→15/30/60m，按交易时段分桶、缺槽不补造、幂等写 `kline_min`（有测试）；周/月聚合 `aggregate-higher`：日K→周/月 JSON/CSV 与独立库 `kline_agg_higher`（不写主库 period=11/12，有测试）；nightly 自动接线聚合与质量统计；`minute_kline` 旧表 0 行、分钟库 `kline_min` 0 行，质量报告 `minute.status=unavailable` | Wind 5m（period=3）额度/导入未恢复；活跃主库 `kline_agg` 只有 `period='10'`，**周/月 line 未实际批量生成**（Web 切周/月在 SQLite 口径下会空，需先 `aggregate-higher --output-db` 或用旧 JSON 缓存）；分钟级多级别信号尚无真实数据验证 |
| 8 | Job/配置/策略/基础数据/日志/结果入库，且可导出迁移 | **大部分完成（配置表与真实大库演练待补）** | 行情库 `export_archive.py` 产出整库 SQLite+每表 CSV+SHA256 清单+tar.gz；`ops/backup.py` 在线备份+manifest+保留策略（显式 `--prune` 才清理），测试覆盖 quick_check、dump 恢复、行数/SHA256、CLI 与误删保护；业务库已升级到 **schema v5**（`positions.highest_price/bars_held`），`PaperService.export_database()`/CLI `export-db` 导出 CSV/JSONL/SQL dump/manifest，自动化测试从 SQL dump 恢复全新库并核对版本、行数和关键记录；标准 `chanlunascan` logger 经 `PaperAppLogHandler` 双写 `app_logs`，nightly 可选写 `component=nightly` 运行/异常日志；`GET /api/paper/logs` 支持 level/job/component/event_type 过滤 | 全局配置仍是 JSON 文件，无配置表；**今晚未实际备份/恢复 2.33GB 真实行情库或 371MB 业务库**（仅临时库自动化演练）；无异地保留、容器/服务化部署文档；webhook 未配置时告警仅 skipped，不伪造外发 |
| 9 | 定时实际触发 + 结果推送 | **部分完成** | 平台定时任务 2 个均 Active：`19385708672770` 工作日 17:30 扫描（2026-12-31 17:31:45 成功，下次 2027-01-01 17:30）；`19416119074306` 一次性任务 2027-01-01 08:30 Wind 配额恢复探测；nightly 有 flock 互斥/心跳/僵尸接管/同日幂等/manifest；`notify/webhook.py` 有限重试+退避+指纹幂等；`69c9424` 新增 partial/failed 可选告警与夜间结果/异常写 `app_logs`，测试覆盖未配置 skipped、显式 URL 投递 payload/指纹；Web 进程内 scheduler 默认关闭 | 当前真实配置未设置 `notify.alert_webhook_url`，因此**没有真实外发成功证据**；无附件与 IM 渠道；仓库不注册系统 cron，触发依赖云电脑/平台在线；进程停机错过的交易日不自动补跑 |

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

**模拟盘业务库**：路径由 `PAPER_TRADING_DB` 或配置 `paper_trading.db_path` 决定；仓库内全市场证据库为 `.scratch/perf/fullmarket/paper_fullmarket.sqlite`（约 371MB，旧库 14 表；当前代码 `schema/migrations/paper_trading_schema.sql` **schema v5** 另含 `job_events`、`stock_strategy_fit`、`app_logs`，全新库共 **17 表**，`positions` 增加 `highest_price/bars_held`）。旧全市场库首次用新代码打开时会幂等迁移到 v5；以下行数仍是迁移前历史证据：

| 表 | 证据行数（全市场任务库） | 用途 |
| --- |---: | --- |
| `paper_jobs` | 1 | 模拟任务主表（宇宙/区间/初始资金/状态/水位） |
| `job_universe` | 4,823 | 任务股票池 |
| `job_parameters` | 5 | 费用/流动性/风控/日期/行情源等参数 JSON |
| `job_runs` | 1 | 运行记录（耗时/RSS/吞吐/错误；性能字段由 annotate 补写） |
| `job_events` | （旧库未建，新库有） | 任务操作/阶段时间线 |
| `strategies` / `strategy_versions` | 1 / 1（历史全市场库） | 策略元数据与**不可变参数版本**；新代码启动时幂等播种 6 个内置策略（strict-lab/ema/macd/donchian/rsi/pullback），版本按参数/费用/风控指纹复用或递增 |
| `signal_events` | 574,131 | 缠论/策略信号（含方向、类别、确认与可执行说明、外键） |
| `orders` | 63,168（含等待/冻结字段） | 挂单/拒单/等待原因、`frozen_shares` |
| `fills` / `cash_ledger` | 5,722 / 5,722 | 成交与资金流水 |
| `positions` | 1,124 | 持仓（含可卖/冻结） |
| `equity_snapshots` | 1,110 | 每日权益水位（断点续跑依据） |
| `cleanup_audit` | 0 | 清理审计（软删/硬删/备份） |
| `schema_migrations` | 1（旧库） | 迁移版本；代码内已幂等演进到 v5（v4：个股适配评分、应用日志、策略版本指纹；v5：风控水位/持有 bar） |
| `stock_strategy_fit` | 新表 | 个股-策略规则评分、等级、原因、特征与快照日；唯一键 `(snapshot_date,wind_code,strategy_name)` |
| `app_logs` | 新表 | 通用应用日志（level/component/job/run/message/details）；当前主要由服务层关键事件写入 |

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
- **主流策略（研究+生产接入）**：`ema`（可切 SMA）、`macd`、`donchian`（移动止盈/超时）、`rsi`（超卖回升+固定止盈止损）、`pullback`（缩量回踩均线），指标含 EMA/SMA/RSI/MACD/唐奇安/ATR（`strategy_lab/bt/strategies/__init__.py`）。`829bc96` 起，生产建任务 API/CLI 可选择这些策略并传参数；非流式批量路径按股票分组调用研究注册表，流式路径使用滚动窗口重算器。策略版本以参数指纹去重，信号台账记录来源 `*_research_close_approx`。`69c9424` 起逐日引擎执行止损/移动止盈/固定止盈/最大持有天数，前端可管理策略版本与评分；**全市场流式增量状态机仍需数据恢复后复跑**，且不能把近似成交视为真实成交。
- **成交口径（可审计近似，非真实成交）**：T 日信号、T+1 开盘近似成交；买佣金 0.025%、卖佣金 0.025%+印花税 0.05%、双边滑点 0.05%、最低佣金 5 元（可配置/置 0）；T+1 可卖、卖出冻结、部分成交释放；涨跌停近似阈值（主板 9.8%、创业/科创 19.8%、北交 29.8%、ST 4.9%，容差 0.1pct，未建模历史规则变更）；近 20 日成交额/换手率流动性代理；无行情/涨停买/跌停卖写等待原因与拒单统计。
- **性能与结果证据**：全市场流式 4,823 只、2022-06-08~2026-12-30 跑完（315.75s/RSS≈268.66MB），但权益 -68.55%、胜率 29.76%、拒单 57,446 远大于成交 5,722；该结果只说明**当前参数与近似成交口径下没有正期望证据**，不能外推为“缠论无效”或“最优策略已找到”。样本外/参数网格结论由研究脚本产出，其 artifacts 位于外部工作目录（`work/backtest/artifacts/...`），本 Git 仓库未携带，需要时应把结论与 CSV 固化进仓库或业务库。
- **个股适配推荐**：规则版已实现（`paper_trading/fit.py`、`stock_strategy_fit`、`fit-score`/HTTP API）。它基于本地日 K 特征输出可解释评分和 Top 推荐，但不是历史胜率模型，也不构成收益承诺；现有 `strategy_leaderboard` 仍是“任务/策略版本”维度的全局排名。

### 0.5 管理后台现状（`web` 子命令）

- 旧扫描后台：K线/成交量/MACD/中枢/笔/买卖点箭头与信号表；日/周/月切换（依赖对应 period 数据）；5 套缠论参数 profile 与自定义 profile、“采用为当前策略”落盘；白名单配置写回（指定 `--config` 时同步用户 JSON）；报表按日归档与历史列表；JSON/CSV 数据导出；持仓/关注簿维护；进程内交易日调度线程（默认关闭）。
- 模拟盘后台（`/api/paper/*`）：任务创建（宇宙模式、初始资金、仓位/持仓上限/手数、费用、流动性、日期区间、策略/策略参数/风控参数）、后台运行/续跑/重置/暂停/停止、`job_events` 时间线、通用记录表分页与过滤、净值曲线、K线+信号+成交关联、静态归档报表、多任务对比报表、策略排行榜、策略目录/启用禁用/新版本、个股适配评分、应用日志、清理预览/软删/硬删（需精确任务名确认）与 `cleanup_audit`。
- `69c9424` 已接入策略列表/启停/不可变版本保存/载入表单、适配评分与日志查看；建任务表单可提交策略参数和风控参数。明确缺口：前端未经真实浏览器端到端验证（当前为 HTTP 级测试 + 内联 JS 语法检查）；无 SSE/WebSocket（轮询）；无多用户/HTTPS；跨策略逻辑对比、参数网格和复杂表单校验仍需补。

### 0.6 部署迁移、备份与导出

- **行情库迁移**：`data_archive/scripts/export_archive.py` 产出 `archive/<时间戳>/`：整库 SQLite、`csv/<表>.csv` 分表导出、`manifest.json`（记录数/SHA256）、可选 tar.gz；`ops/backup.py`（`backup` CLI）用 SQLite online backup 只读备份并写 sidecar manifest，`--keep` 仅在显式 `--prune` 时清理。
- **业务库迁移**：`schema/migrations/paper_trading_schema.sql` 可全新建库（schema_migrations 版本表），`paper_trading/db.py::migrate_schema` 幂等执行并补 v2→v5 ALTER/索引/内置策略播种；`paper export-db` 或 `PaperService.export_database()` 可导出全部表 CSV、JSONL、SQL dump 与 manifest；自动化测试已从 SQL dump 恢复全新 SQLite，校验最高 schema 版本、manifest 行数和关键 job/strategy version 记录；报表另导出 5 类 CSV（summary/trades/cash_ledger/equity/positions）；HTTP `records` 支持按表分页 JSON 复制。整库 SQLite 文件仍是最直接的跨环境迁移/恢复方式。
- **配置与日志**：配置仍为 JSON 文件（`config/default_config.json`、`config/full_market.json`、`config/nightly.example.json` 与 Web 落盘的用户配置），无配置入库表；标准 `chanlunascan` logger 经 `PaperAppLogHandler` 双写到 `app_logs`，nightly 可选把运行结果/异常写入业务库（未配置 `paper_trading.db_path` 时跳过且不创建文件）；任务级事件在 `job_events`，日志可按 level/job/component/event_type 查询。
- **备份演练边界**：`ops/backup.py` 与临时库自动化测试覆盖 online backup、SHA256、行数 manifest、quick_check、SQL dump 恢复、CLI 和显式 prune 保护；**今晚未实际备份/恢复 2.33GB 真实行情库，也未全量导出 371MB 业务库**。无异地保留、systemd/容器/开机自启部署文档（外部平台 cron 依赖云电脑）。

### 0.7 建议下一步批次（按依赖顺序）

1. **P0 数据闭环（最高优先）**：Wind 额度恢复后导入 5m 并验证 `minute_scan.status=ok` 与 15/30/60m 聚合；把每日增量抓取编排进 nightly（`fetch_command` 或独立代理定时任务 + 幂等入库/失败隔离）；回填 `stock_master`（板块/上市日/ST/行业）与停复牌、退市、分红送转/复权因子；区分“停牌/退市/抓取失败”。
2. **P1 策略优选与推荐（部分完成）**：5 个主流策略已注册进生产策略目录、建任务 API/CLI、信号适配与版本指纹；规则版个股适配已落库并提供 API/CLI。下一步是同口径多策略+多参数批量对比、样本量/费用/回撤/容量/数据缺口降级、个股历史表现评分与参数网格/样本外 CSV 固化。
3. **P2 成交真实性**：精确涨跌停/停牌/退市与公司行动、幸存者偏差、封单与冲击成本；风控退出当前是规则近似，需先小宇宙真实库核对权益/账本，再扩全市场。
4. **P3 后台与可观测（核心闭环已完成）**：不可变策略版本、启用/禁用 API 与页面、适配评分页面、日志查询、业务库 CSV/JSONL/SQL dump 恢复测试、标准日志双写和夜间落库已完成；下一步是浏览器 E2E、SSE/进度推送、可选配置表和一键迁移包校验。
5. **P4 运维**：数据恢复后执行真实 2.33GB 行情库备份+恢复校验、371MB 业务库导出演练；配置真实 `notify.alert_webhook_url` 后验证外发；补部署文档与调度看门狗、重启后僵尸 run 自动接管的线上验证。

合规红线不变：不接券商、不自动下单、不承诺收益；所有信号与模拟结果均为技术研究候选。

### 0.8 2026-12-31 深夜增量：策略接入、适配评分、日志与导出

- 提交：`829bc96 feat(paper): connect research strategies and fit scores`（基线 `dffe6e1`）；全量测试 **422 passed in 40.75s**，CLI 冒烟验证策略 seed、`export-db`、schema v4 与 SQL dump/manifest。
- 策略目录：`strict_lab/ema/macd/donchian/rsi/pullback` 内置 seed；支持 `ma_cross/ma-cross/strict/chanlun/ema_cross/sma` 等别名归一、参数默认值/合并、参数指纹。同策略同参数与费用/流动性/风险配置复用版本，变化时递增 `ver_<id>:vN`，不再覆盖旧版本。
- 信号接入：研究侧 DataFrame 事件统一适配为生产长表；`PaperService` 的逐日/批量路径均支持所选策略。默认均线口径仍是 `ma_cross_close_approx`，主流策略为 `<strategy>_research_close_approx`；结果是收盘研究信号、次日 T+1 近似成交，不是真实行情回放成交。
- 适配评分：离线读取本地日 K，输出趋势强度/斜率/波动/流动性/位置/RSI/回踩缩量等规则特征和 0–100 分；持久化到 `stock_strategy_fit`，可按日期/代码/策略查询。该评分是规则研究排序，不是机器学习预测、收益承诺或成交保证。
- 后台/运维：新增 `GET /api/paper/strategies`、`POST /api/paper/strategies/{id}/enabled`、`POST /api/paper/strategies/{id}/versions`、`GET/POST /api/paper/strategy-fit`、`GET /api/paper/logs`；CLI 增加 `strategies`、`fit-score`、`export-db` 和建任务策略参数。
- 数据库/导出：schema v4 增加 `stock_strategy_fit`、`app_logs`、`strategy_versions.fingerprint` 与部分唯一索引；旧库自动补列/索引并 seed 策略。`export_database()` 支持全部业务表 CSV、JSONL、SQL dump、manifest；行情归档脚本改为动态发现普通表，避免新增分钟/迁移表漏导出。
- 明确未完成：策略管理/评分/日志的 Web UI；主流策略全市场流式增量性能；主流策略风控退出在逐日引擎的完整执行；策略启用状态对所有建任务路径的强制校验；真实 371MB/2.33GB 库导出与恢复演练；配置入库；日志自动双写。

### 0.9 2026-12-31 夜间离线收尾三态清单

> 本轮未发起大规模历史/5m 拉取，未调用超额度 Wind 接口，未改定时任务，未推 `main/master`。代码提交：`69c9424 feat(paper): close risk exits, operations and strategy UI`；最终全量测试 **435 passed in 42.21s**，内联 JS `node --check` 通过。

#### 已完成（有代码/自动化测试证据）

1. **模拟盘风控退出闭环（规则近似）**
   - `positions` 升级到 **schema v5**：新增 `highest_price REAL`、`bars_held INTEGER NOT NULL DEFAULT 0`；旧 v4 库启动时幂等补列并写迁移记录。
   - 逐日引擎按“止损 → 移动止盈 → 固定止盈 → 最大持有天数”的顺序判定；开盘越过阈值时以开盘价近似成交，否则按阈值价成交；成交仍计佣金、印花税、滑点和资金流水。
   - 跌停或低流动性阻断时生成 pending 风控卖单、冻结可卖数量并写 `wait_reason`，后续交易日继续等待；新增跳空止损、移动止盈、固定止盈、最大持有天数、跌停阻断、流动性阻断回归测试。
   - 口径限制：无权威分时/封单/成交概率、历史涨跌停规则变更、停牌恢复、退市与公司行动，因此不是真实成交保证。
2. **策略管理与适配评分前端核心闭环**
   - 单文件后台新增策略列表、启用/停用、载入当前不可变版本、保存新版本；建任务表单支持研究策略、策略参数 JSON、风控参数 JSON。
   - 新增适配评分代码列表/策略过滤/评分触发与结果表；日志区支持级别、job、component、event_type 过滤和详情展示。
   - 后端补齐停用策略禁止新建任务（历史版本和已存在任务不受影响）、评分按策略过滤、日志 component/event_type 过滤、CLI `fit-score --strategy`。
   - 验证边界：仅完成 HTTP/服务层测试和 JS 语法检查，**未做真实浏览器点击/E2E 验收**。
3. **导出、恢复与备份流程**
   - 业务库 `export-db` 导出全表 CSV、JSONL、SQL dump 和 `manifest.json`；自动化测试从 SQL dump 恢复全新 SQLite，校验 `schema_migrations` 最高版本为 5、manifest 行数、关键 job 与 strategy version 数据一致。
   - `ops/backup.py` 测试增强为验证 backup 文件可打开、`PRAGMA quick_check=ok`、行数/SHA256/manifest，并可通过 `iterdump()` 恢复；CLI 成功路径、显式 prune 保护和缺源失败均有测试。
   - 今晚**未实际备份 2.33GB 行情库或全量导出 371MB 业务库**；不能把临时库演练表述为真实大库演练。
4. **日志双写、夜间落库与可选告警**
   - 标准 Python `chanlunascan` logger 通过 `PaperAppLogHandler` 双写到业务库 `app_logs`；handler 使用随机 UUID，避免同秒同位置日志主键冲突。
   - 夜间任务可配置 `paper_trading.db_path`，把运行结果/异常写入 `component=nightly`；未配置时静默跳过且不创建业务库文件。
   - partial/failed 可通过显式 `notify.alert_webhook_url` 投递告警，复用指纹去重、重试和状态持久化；未配置时返回 `alert_webhook_url_not_configured`，dry-run 时 skipped。**当前真实配置无该 URL，未发生外发成功。**
5. **离线增量/聚合状态机补充验证**
   - 新增小样本 EMA 流式滚动窗口与批量 `generate_strategy_events()` 最终信号键一致性测试，并覆盖预热窗口不足时不产生信号。
   - 周/月聚合、来源/代码过滤、空库/缺表、非法周期、JSON/CSV/派生库幂等和 CLI 已有测试。
   - 真实全市场主流策略增量指标、性能峰值和耗时仍待数据恢复后复跑；当前不能用小样本结果替代全量性能证据。

#### 部分完成（可用但有明确边界）

- **数据层**：日 K/基础信息/复权/成交额/换手率/均价/停牌涨跌停等可得字段已有读取与质量报告；5m 原始数据、权威 ST/板块/退市/停牌/公司行动/复权因子仍缺。增量更新、失败重试、额度恢复自动续拉的**执行入口和状态机已具备部分基础**，但今晚未联网、未调用 Wind，不能声称自动续拉已在真实额度恢复后验证。
- **性能与全市场模拟**：strict-lab 流式全市场历史任务曾实测 315.75s、峰值 RSS 268.66MB；风控退出、主流策略流式窗口和夜间全流程的新性能基线尚未重跑。
- **策略优选**：规则版个股适配评分和前端结果页已通；历史回测胜率、费用/回撤/容量/样本外反馈、按个股混合分配版本尚未完成。
- **后台**：核心 API+页面可用；SSE/WS、真实浏览器 E2E、复杂表单校验、跨策略逻辑对比视图、多用户/HTTPS 仍待补。
- **定时与通知**：现有平台 cron 与夜间 runstate/重试/锁/报告已运行；失败告警仅在显式配置后启用，暂无真实 webhook/IM/附件渠道。

#### 受阻或今晚明确未做

- Wind 账户额度、5m（period=3）权限与增量日 K 拉取：今晚不发起大规模请求；外部 cron 的一次性配额探测计划在 2027-01-01 08:30，若修改定时任务必须先重读 monitor-and-scheduler Skill。
- 权威 ST/板块/上市日/行业、停牌/退市区分、涨跌停历史规则、封单量/成交概率、分红送转/复权因子、幸存者偏差：仍需外部主数据或授权数据源。
- 真实 2.33GB 行情库 backup/restore、371MB 业务库全量导出恢复、异地保留：需明天确认磁盘空间和维护窗口后执行。
- 配置入库表、容器/systemd 部署、真实邮件/IM/附件外发：未完成；没有可用配置时不伪造发送成功。
- 不自动交易、不接券商通道、不承诺收益；所有模拟结果均为研究近似。

#### 明天数据恢复后的建议命令顺序

> 以下在扫描器根目录执行；行情库默认使用当前已知只读路径，若绑定挂载变化，以 `data-quality` 实际读取的 `data.sqlite_path` 为准。今晚不建议自动执行大文件备份/导出。

```bash
cd /home/user/.doubao/agent_mode/workspace/WadeToolbox/cli/tools/ChanlunScanner
MARKET_DB=/home/user/.doubao/agent_mode/workspace/data/market/data-archive/db/market_archive.sqlite
DATA_DIR=/home/user/.doubao/agent_mode/workspace/data/market/data-archive

# 1) 只读核验当前新鲜度/缺口；退出码 0=ok、3=partial、4=unavailable
PYTHONPATH=src python3 -m chanlunascan.cli data-quality \
  --db "$MARKET_DB" --summary

# 2) Wind 额度/5m 权限恢复后，由授权 MCP/代理侧导出增量日K与5m JSON；
#    仓库内脚本不直连 Wind。结果落到 exports/wind/*.kline.json 后幂等入库：
python3 "$DATA_DIR/scripts/ingest_wind_export.py" \
  --db "$MARKET_DB" \
  --dir "$DATA_DIR/exports/wind" \
  --batch-id "wind-daily-$(date +%Y%m%d-%H%M%S)"

# 3) 入库后再次质量核验，确认最新交易日、5m 行数、ingest_batch/ingest_error
PYTHONPATH=src python3 -m chanlunascan.cli data-quality \
  --db "$MARKET_DB" --hash

# 4) 如需要周/月派生库（不写主库 period=11/12）
PYTHONPATH=src python3 -m chanlunascan.cli aggregate-higher \
  --period 12 --db "$MARKET_DB" \
  --output-db "$DATA_DIR/runtime/kline_agg_higher.sqlite"

# 5) 磁盘空间与维护窗口确认后，再做真实行情库在线备份（默认不清理旧备份）
PYTHONPATH=src python3 -m chanlunascan.cli backup \
  --source "$MARKET_DB" \
  --target-dir "$DATA_DIR/backups" \
  --label daily

# 6) 业务库导出/恢复演练（替换为实际 paper 库路径；先小样本或副本验证）
PYTHONPATH=src python3 -m chanlunascan.paper_trading.cli \
  --db <paper_trading.sqlite> export-db \
  --out-dir <exports/paper-$(date +%Y%m%d-%H%M%S)>

# 7) 小样本验证风控/策略/日志闭环，再决定是否 resume 或新建全市场任务：
PYTHONPATH=src python3 -m chanlunascan.paper_trading.cli \
  --db <paper_trading.sqlite> strategies --include-disabled
PYTHONPATH=src python3 -m chanlunascan.paper_trading.cli \
  --db <paper_trading.sqlite> fit-score \
  --market-db "$MARKET_DB" --strategy ema --limit-codes 50
```

数据恢复后的建议执行顺序：①质量核验与增量入库 → ②5m/分钟聚合和新鲜度确认 → ③小样本风控/策略/适配评分/手动重跑 → ④业务库导出恢复与行情库备份 → ⑤全市场 resume/新建任务并记录耗时/RSS/拒单/风控等待 → ⑥更新本状态文档与外部阻塞。若需新增/修改 cron 或定时任务，先按 monitor-and-scheduler Skill 操作；任何删除用户数据、真实外发、新增付费调用、推 `main/master` 或真实交易动作都必须先确认。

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
- 2026-12-31 深夜策略/适配/导出批次：commit `829bc96`；全量 `PYTHONPATH=src:tests python3 -m pytest -q` 为 **422 passed in 40.75s**，`git diff --check` 通过；临时库 CLI 冒烟验证 6 个内置策略 seed、schema v4、`export-db` CSV/JSONL/SQL dump/manifest。该批次未做全市场主流策略性能/成交真实性验证，也未完成前端策略管理页。
- 2026-12-31 夜间离线收尾：commit `69c9424`；全量 `PYTHONPATH=src:tests python3 -m pytest -q` 为 **435 passed in 42.21s**，内联 JS `node --check` 通过；新增风控退出、导出恢复/日志双写/夜间告警、增量信号一致性测试，并增强 SQLite backup quick_check/dump 恢复测试。未联网拉数、未调用超额度 Wind、未真实外发 webhook、未备份 2.33GB 大库。
- 不自动下单、不接真实交易通道、不承诺收益。
- 分钟数据、真实券商成交、精确退市/停牌/公司行动与附件上传渠道不得标记为已完成；当前成交约束为可审计的近似模型。
- 只推送 `feature/chanlun-scanner`，不操作 `main/master`。
