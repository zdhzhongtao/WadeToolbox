# 现有 A 股量化工程能力审计（只读）

- 审计时间：2026-12-31（Asia/Shanghai）
- 审计方式：静态阅读源码/脚本/配置 + 对源 SQLite 以 `mode=ro` 只读查询；**未修改任何源码、配置、源数据库，未联网，未执行 git commit/push，未启动任何常驻服务**。
- 审计范围：
  - `work/scanner/cli/tools/ChanlunScanner`（缠论扫描器，48 个 .py）
  - `work/data-archive`（行情入库/备份/统计，9 个脚本 + 2.33GB 库）
  - `work/backtest`（事件驱动回测包，12 个 .py + 已产出 smoke 结果）
  - 全局关键词搜索（paper_trade/simulate/portfolio/order/position/equity/strategy_config/scheduler/cron/celery/apscheduler/fastapi/flask/react/vue 等）
- 结论一句话：**行情归档、日 K 增量 upsert/断点、手工备份、缠论信号与历史回测引擎已具备；但“定时调度、多周期数据、可配置模拟盘、策略/任务持久化、Web API/前端、K 线交互图、多模拟盘对比、一键清理、退市/停牌历史状态”均无实现，需新建；现有回测引擎可作为模拟盘撮合内核的基础，但不能直接当作模拟盘。**

---

## 0. 工程实测快照（2026-12-31 09:35 只读查询）

源库：`/home/user/Doubao/chats/38457040031163906/work/data-archive/db/market_archive.sqlite`（2,333,855,744 字节）。

| 表 | 行数 | 说明 |
| --- | ---: | --- |
| `kline_agg` | 10,586,065（两源合计） | `period='10'` 唯一周期；`wind_mcp/adj=0` 5,178,915 行（4,823 只，2022-06-08~2026-12-30）；`sina_public/adj=2` 5,407,150 行（5,584 只，同区间）。**无 period=11/12，无分钟线** |
| `stock_master` | 5,584 | `active_flag` 全部=1；`trade_status` 仅 3 行非空（2 行“已收盘/当日交易结束”、1 行“正常交易中”）；`list_date` 5,581 行为空；`board` 5,581 行为空；`industry` 5,581 行为空；`is_st` 仅 3 行为“是”，其余 NULL；交易所 SH 2318 / SZ 2906 / BJ 360 |
| `minute_kline` | 0 | 建表但无数据 |
| `adjustment_meta` | 0 | 复权基准元数据为空（复权口径仅靠 `adjustment_type` 区分） |
| `corporate_event` | 0 | **无分红/退市/ST/停牌等任何公司事件** |
| `snapshot_indicator` | 0 | 建表但无数据 |
| `ingest_batch` | 27 | 批次记录；最近为 2026-12-31 凌晨 wind_mcp 成功批次 |
| `ingest_error` | 0 | 审计时为空（注意：Wind 额度中断的 771 pending / 25 failed 状态保存在 `logs/wind_fetch_state.json`，未落在该表，见 §4.2） |
| `archive_manifest` | 1 | 2026-12-30 手工备份清单 |
| `data_source_snapshot` | 2 | 数据源快照 |

索引仅有：`idx_kline_date(trade_date)`、`idx_kline_code_period(wind_code, period)`；**无 `(wind_code, trade_date)` 唯一索引之外的额外索引**（主键本身为 `(wind_code, trade_date, period, source)`，见 `scripts/init_db.py:51-69`）。

数据缺口代理：wind 前复权序列中，最晚交易日早于 2026-12-30 的代码有 **12 只**——但无法区分“停牌 / 退市 / 抓取失败”，因为无 `corporate_event`、无历史 `trade_status`。

扫描器缓存：`data-archive/cache/` 下 5,596 个 `*_10.json` 文件（仅日周期，由 `export_cache_for_scanner.py` 导出）。

---

## 1. 需求 → 能力矩阵

状态口径：**已支持**＝可直接使用；**部分支持**＝有基础但缺关键环节或口径；**缺失**＝未找到实现；**需改造**＝已有代码需结构性修改才能满足。

| # | 用户需求 | 结论 | 关键证据（绝对路径 / 函数·表·路由） | 主要差距 |
| - | --- | --- | --- | --- |
| 1 | 单份行情库 | **已支持（有口径注意）** | `data-archive/db/market_archive.sqlite`；建表 `data-archive/scripts/init_db.py:29-167`；只读消费 `backtest/bt/data.py:109-150`、`data-archive/scripts/db_reader.py:24-66` | Wind 前复权(adj=0) 与新浪不复权(adj=2) 同表共存，主键含 `source`；跨源混拼前必须复权对齐，`db_reader.py` 注释已声明该风险 |
| 2 | 定时增量拉取/备份 | **部分支持（无调度）** | 增量 upsert：`ingest_sina.py:70-75,126-128,152`、`ingest_wind_export.py:158-183`；断点状态+`fcntl.flock`：`wind_fetch_helper.py:40-53,86,141`；备份：`export_archive.py:47-129`（SQLite backup+CSV+SHA256+tar.gz） | **无任何 scheduler/cron/APScheduler/Celery/systemd timer 配置**（全局搜索无命中）；备份为手工触发；`export_archive.py:107-115` 会向源库 `archive_manifest` 写清单（备份脚本写源库是既有行为，新系统不应模仿为默认）；Wind 月度额度耗尽，771 pending 未恢复（`data-archive/README.md:115-156`，状态在 `logs/wind_fetch_state.json`） |
| 3 | 多周期 K 线 | **部分支持（仅日 K 有数据）** | 表结构支持 `period` 10/11/12：`init_db.py:50-67`；CLI 支持 `--period`：`scanner/.../cli.py:189`、`chanlunascan.sh`；缓存导出默认 `--period 10`：`export_cache_for_scanner.py:37,45-60` | 实测 `kline_agg` 只有 `period='10'`；`minute_kline=0`；周/月 K 无数据、无聚合任务、无复权元数据（`adjustment_meta=0`） |
| 4 | 可配置模拟盘 | **缺失（引擎内核可复用）** | 全库无 paper/order/fill/position/equity 表（10 张表见 §0）；无模拟盘 API/页面；无 `paper_trade/simulate` 实现（仅 README 文字“模拟盘”，`README.md:107-113`） | 需新建账户、任务、订单、成交、持仓、权益、信号事件、运行记录等持久化与状态机；`backtest/bt/engine.py` 是**批量历史回测**，不是可启停、逐日增量、持久化的模拟盘（见 §3.2） |
| 5 | 策略配置 + 缠论买卖点 | **部分支持** | 策略注册表：`backtest/bt/strategies/__init__.py`（ema/macd/donchian/rsi/pullback，`register()`）；JSON 参数与变体：`backtest/config.json`、`bt/config.py:118-124`；缠论引擎：`scanner/.../chanlun/engine.py`、`signals.py`；**确认口径适配**：`backtest/bt/chanlun.py:78-125,283-296`；扫描器台账（JSON）：`scanner/.../tracking/ledger.py` | 策略参数只存在静态 JSON/CSV 结果，**无策略表/版本快照/任务级参数**；缠论扫描器本体输出“待确认”候选（`signals.py:25-30,49-59`，未确认 `strength≤0.5`），台账不区分“结构端点”与“可执行确认信号”；无信号持久化到 SQLite（仅 JSON/CSV）；扫描器默认配置指向 Windows `%LOCALAPPDATA%`（`config/default_config.json`），本机运行需覆盖 `data.cache_dir` 为 `data-archive/cache` |
| 6 | 网页交易记录/K 线指标 | **缺失** | 无 FastAPI/Flask/Django/uvicorn（全局搜索无命中）、无 `package.json`/Vue/React 工程；`web_manifest.json` 是桌面插件清单而非 Web 服务；扫描器 HTML 为**纯静态表格、无 JS/Canvas**（`report/html_report.py`，无 echarts/canvas/K 线）；回测图表为 PNG 净值/回撤（`bt/report.py:28+`，无蜡烛图）；交易记录落 CSV：`results/smoke/trades.csv` 等 | 需新建 API 与前端（K 线+买卖点标注+持仓/成交/权益表）；现有 PNG/CSV 只能离线查看，不能交互、不能按任务查询 |
| 7 | 多模拟盘对比 | **缺失（仅有批量回测对比）** | 回测多策略×样本段×费用情景：`run_all.py:99-180`，产物 `strategy_metrics.csv/daily_equity.csv/metrics_compare.png`（`artifacts/strategy-backtest-20261231/results/smoke/`） | 对比的是**历史回测批次**，不是多个可运行模拟盘；无任务实体、无统一指标口径持久化、无参数版本快照，改参数重跑会覆盖旧 CSV（`save_csv` 同名覆盖，`bt/report.py:34-39`） |
| 8 | 一键清理 | **缺失** | 无任何 cleanup/删除任务/清理审计代码（全局无命中）；`export_archive.py` 是备份不是清理 | 需明确“只清模拟盘派生数据、绝不删原始行情”的删除顺序、确认交互、审计留痕与可选归档；现有源库无保留期/清理策略 |
| 9 | 下架/停牌过滤 | **部分支持（当前清单+缺口代理，不能识别历史退市）** | 当前清单标记 `stock_master.active_flag`（全部=1）、`trade_status`（仅 3 行）；名称 ST 推断 `bt/config.py:63-69`；流动性/停牌无行情处理：`bt/engine.py:169-178,224-232`（`no_quote_suspended` 等待不伪造成交）、`bt/data.py:221-261`；缺口代理：wind 末日早于 2026-12-30 共 12 只 | **无退市历史、无停牌区间、无公司事件**（`corporate_event=0`），`list_date/board/industry` 5581 空；无法回答“某只股票在历史某日是否已退市/停牌”，不能做完整幸存者偏差处理；需补 `universe_status` 日快照与公司事件/停牌日历 |
| 10 | 单股/多股任务 | **部分支持（无任务编排）** | 扫描器 `--code` 可重复追加、外部池文件合并：`cli.py:176-179,194-203`、`screening/pool.py`；回测支持 `--limit-codes`、全市场/子集：`run_all.py:51-59,108-124`、`bt/chanlun.py:299-375`；抓取侧有分片状态与文件锁：`wind_fetch_helper.py`、`logs/wind_slice_*.txt` | 无“任务”持久化（任务名/宇宙/参数/状态/启停/进度/日志）、无任务级锁与并发控制、无失败重试编排、无定时触发；`job_runs` 等需新建 |

---

## 2. 已具备能力详证

### 2.1 行情库与增量/备份（需求 1、2 的可用部分）

- 建表口径完整、带 `source/fetched_at` 追溯：`data-archive/scripts/init_db.py:29-167`（10 张表：stock_master、kline_agg、minute_kline、adjustment_meta、snapshot_indicator、corporate_event、ingest_batch、ingest_error、data_source_snapshot、archive_manifest）。
- 新浪兜底源：限速 0.25s、重试 2 次、按 `(code, source)` 最新交易日跳过、主键 upsert、错误入 `ingest_error`、原始响应留存 `exports/sina_raw/`：`ingest_sina.py:9-16,70-75,121-172`。
- Wind 导出 JSON 入库：列映射、前复权 `aftype=0`、幂等 upsert、批次/错误落库：`ingest_wind_export.py:31-46,124-183`。
- 抓取断点状态机：`logs/wind_fetch_state.json` + `wind_fetch_helper.py` 的 `flock` 互斥（`wind_fetch_helper.py:40-53`），支持 `pending/ok/failed` 与分片 `logs/wind_slice_*.txt`。
- 备份：SQLite 在线 backup + 全表 CSV + SHA256 + tar.gz + manifest：`export_archive.py:55-124`；已有产物 `archive/20261230-172128/`。
- 扫描器缓存导出（Wind 优先、新浪补缺口日）：`export_cache_for_scanner.py:37-88`，本机缓存 5,596 个 JSON。
- 只读消费约定：回测以 `file:...?mode=ro` 打开源库（`bt/data.py:111`），`db_reader.py` 提供 Wind 优先、新浪补 NULL 的按日合并读取（`db_reader.py:24-66`）。

### 2.2 缠论引擎与“确认滞后”研究口径（需求 5 的核心资产）

- 纯标准库引擎：包含合并/分型/笔/线段/中枢/背驰/买卖点，`scanner/.../chanlun/` 共 8 个模块；CLI 为 `scan/report/list-pool/ledger`（`cli.py:199-220`），入口脚本 `chanlunascan.sh/.cmd`，pyproject 注册 `chanlunascan` 命令（`pyproject.toml`），零第三方依赖。
- 扫描器自身明确区分待确认：一类点需反向笔确认，未确认 `strength≤0.5` 且 note 含“结构待确认”（`signals.py:25-30,49-59,77-84`）。
- 回测侧已实现更严格的三日期口径：`endpoint_date`（背驰笔端点）、`fractal_confirm_date`（右侧合并 K 线确认分型）、`turn_confirm_date`（一类点反向笔确认）；只有 `confirmed=True` 才进入可交易事件（`bt/chanlun.py:78-125,283-296`）。**前端必须沿用这套区分，不能把端点日画成可成交信号。**
- 扫描器台账 JSON 支持候选去重、买卖配对了结、汇总（`tracking/ledger.py:69-174`），但它是“复盘台账”，字段不含确认日/可执行标记，且默认路径为 Windows `%LOCALAPPDATA%`，本机尚无台账文件。

### 2.3 事件驱动回测内核（需求 4 可复用部分）

`backtest/bt/engine.py` 已实现（491 行）：

- T 日收盘信号 → T+1 开盘成交；开盘涨停买不进/跌停卖不出、无行情停牌等待、入场有效期/退出等待上限、拒单原因全部记录（`engine.py:166-418`）。
- 费用：买卖佣金（含最低 5 元）、卖出印花税、双边滑点（`engine.py:107-112,142-146`）。
- 组合约束：初始资金、最大持仓、目标权重、100 股整数手、不杠杆不做空（`engine.py:114-119,279-321`）。
- 风控：硬止损/止盈/移动止盈/超时，跳空跌停保守处理（`engine.py:323-382`）。
- 流动性：近 20 日成交额、`volume*close` 代理并标记 `proxy_volume_price`、换手率异常（`bt/data.py:221-261`）。
- 输出：每日权益/现金/市值/持仓数、成交、拒单、期末持仓（`engine.py:420-460`）。
- 指标与图表：`bt/metrics.py`（年化、回撤、超额等）、`bt/report.py`（CSV/PNG/HTML）；smoke 结果已落 `artifacts/strategy-backtest-20261231/results/smoke/`。
- 策略注册：EMA/SMA、MACD、唐奇安、RSI、回调均线 5 类（`bt/strategies/__init__.py`），参数与费用情景在 `backtest/config.json`。

**但它是批处理研究工具**：固定 `start/end` 日期区间、一次跑完、结果为内存 DataFrame/CSV；无账户状态持久化、无逐日增量推进、无任务启停/暂停、无实时估值、无多任务隔离、无对外 API。模拟盘应复用其撮合规则（T+1 开盘、费用、涨跌停、流动性、手数），但外层必须重写为“按交易日推进、状态落库、可中断恢复”的引擎（见 `target_architecture.md`）。

---

## 3. 关键判断（避免方向错误）

### 3.1 “实时更新”当前不成立：是盘后日 K 增量

- 数据源为新浪日 K 接口（`ingest_sina.py:33-36`，`scale=240`）与 Wind 日 K 导出；`minute_kline` 为空、无 WebSocket/推送/行情长连接（全局无命中）、无盘中调度。
- 现状只能做到“交易日收盘后增量补齐 + 次日开盘模拟成交”的盘后模拟盘。若要盘中实时估值/预警，需要：实时行情源（推送或轮询）、分钟线/快照落库（`minute_kline` 目前 0 行）、盘中风控与成交规则、明确的行情授权与频率限制。**本阶段不应承诺实时成交。**

### 3.2 模拟盘 ≠ 把回测结果换页面

回测回答“过去这段时间策略表现如何”，模拟盘回答“从某时起，按真实时间推进，账户当前持有什么、成交了什么、权益曲线如何”。差异：

| 维度 | 现有回测 `bt/engine.py` | 目标模拟盘 |
| --- | --- | --- |
| 时间推进 | 一次性遍历历史区间 | 按交易日/定时任务逐日推进，可暂停/恢复 |
| 状态 | 内存 `positions/cash`，进程结束即失 | 订单/成交/持仓/现金/权益持久化到 SQLite |
| 信号 | 历史事件 DataFrame | 每日盘后生成并持久化 `signal_events`，确认后才允许进入挂单 |
| 成交 | 次日开盘价 + 滑点的保守假设 | 同一撮合口径，但需支持任务启动日之后的增量行情、停牌/跌停延续处理 |
| 任务 | 命令行一次运行 | 多任务、多参数版本、启停/重试/日志/锁、失败不影响其他任务 |
| 对比 | 批量 CSV 横向比较 | 多模拟盘权益/持仓/成交实时对比，指标口径与参数快照固定 |
| 合规 | 不自动下单、无下单通道 | 保持“仅模拟、不接券商、不承诺收益”，页面显著标注 |

### 3.3 下架/停牌：只能做“当前清单 + 缺口代理”，不能声称完整识别历史退市

- `active_flag=1` 是**当前**清单标记，`init_db.py:199-208`  upsert 时甚至不会把缺失代码置 0（只更新 name/exchange/sina_code/updated_at），所以历史退市代码可能永远保持 `active_flag=1`。
- `trade_status` 仅 3 行非空；`list_date/board/industry` 5581 空；`corporate_event` 0 行；无退市整理期、暂停上市、恢复上市、除权除息事件。
- 可立即落地的代理口径：① 当前 `active_flag` + `trade_status` 过滤；② 当日无 K 线/无行情视为“停牌或无报价”（引擎已有 `no_quote_suspended` 分支）；③ 用“末日 K 线 < 数据末日”标记疑似长期停牌/退市/抓取失败（当前 12 只），但**三类原因不可区分**；④ 名称含“退”/ST 标记（`bt/config.py:63-69`）。
- 完整方案需新增 `universe_status`（按日/按抓取批次的状态快照）与公司事件/停牌日历（Wind 基础信息/公司事件授权字段），并在回测与模拟中按“信号日可交易性”过滤，避免幸存者偏差。

### 3.4 定时任务：必须新增，且要幂等/锁/状态/重试/断点

- 现有 `wind_fetch_helper.py` 的 flock 只保护“抓取状态 JSON”，不保护整个入库/计算任务；`ingest_*.py` 靠主键 upsert 保证幂等，但没有任务级运行表、没有并发防重、没有失败重试编排、没有定时触发。
- 建议新增 `job_runs`（见 `paper_trading_schema.sql`）：任务类型、标的宇宙、参数版本、运行日期、状态、心跳、开始/结束、计数、错误、断点日期、锁令牌；调度器初期可用系统 cron/systemd timer 或 APScheduler（单进程），但**无论哪种都走同一套幂等键与锁**，避免并发写 SQLite。

### 3.5 策略参数与信号必须版本化，避免历史结果被覆盖

- 现有 `config.json` 被直接读取，`run_all.py` 每次同名写 `results/<策略>/*.csv`（`bt/report.py:34-39`），改参数重跑后旧结果丢失；`trades.csv` 等无 `strategy_version`/参数快照列（`engine.py:463-491` 的 `_trade_row` 仅含 strategy/scenario）。
- 多模拟盘对比要求：`strategies` + `strategy_versions`（参数 JSON、引擎版本、费用假设、样本区间、宇宙快照、创建时间），订单/成交/权益/信号均外键到版本与任务；对比时固定同一参数版本与行情区间，页面展示版本号而非“当前参数”。

### 3.6 数据缺口与外部依赖风险

- Wind 月度套餐额度已于 2026-12-31 耗尽，771 只 pending、25 只 failed（`README.md:115-156`；`logs/wind_fetch_state.json`、`logs/wind_remaining_manifest_20261231.json`）。**审计时无运行中的补数进程**；恢复依赖额度/下月重置，代码侧不应假设补数完成。
- 新浪源无 amount/turnover/avg_price，且为不复权价格；回测已用 `volume*close` 代理并单独标记（`bt/data.py:8-13,236-251`），模拟盘必须沿用该标记，不得把代理成交额当真实成交额。
- 周/月 K、分钟线、指数（无指数表/指数数据）均未采集；“多周期 K 线”当前只有日 K。

---

## 4. 工程运行方式与“未找到”清单

### 4.1 已验证的本地入口（未执行写库/常驻命令）

- 扫描器：`cd work/scanner/cli/tools/ChanlunScanner && ./chanlunascan.sh scan --code 600519.SH`（默认读 `data.cache_dir`，本机需指向 `work/data-archive/cache`；默认配置为 Windows 路径）。子命令：`scan/report/list-pool/ledger`（`cli.py:199-220`）。
- 回测：`cd work/backtest && python3 run_all.py --smoke`（只读源库；`run_all.py:1-11` 声明不联网、不写源库、不下单）。依赖：pandas 2.2.3 / numpy 1.26.4 / matplotlib 3.11 / scipy（`backtest/requirements.txt`）。
- 入库/备份（**会写源库，本次未执行**）：`python3 scripts/init_db.py`、`ingest_sina.py`、`ingest_wind_export.py`、`export_archive.py`、`export_cache_for_scanner.py`。
- 源库只读检查命令（本次使用）：`sqlite3` 不可依赖时用 `python3 -c "sqlite3.connect('file:...?mode=ro', uri=True)"`。

### 4.2 明确“未找到 / 未验证”

- **未找到**：任何 HTTP/WebSocket 服务、前端工程（无 `package.json`/Vue/React/HTML 模板工程）、API 鉴权、端口配置、Dockerfile/compose、CI 配置（`work/` 下深度 5 内搜索）。
- **未找到**：模拟盘相关表/代码（paper_trade、paper_job、order、fill、position、equity、cash_ledger、strategy_config 均无实现；全仓搜索仅 README 文字命中）。
- **未找到**：调度配置（项目内无 cron/APScheduler/Celery/systemd timer）。**操作系统级 crontab/用户级 timer 未验证**（本次不读取/不修改系统调度）。
- **未找到**：周/月/分钟 K 数据、指数数据、复权元数据、公司事件/退市历史、公告/新闻持久化（`news/` 为导出文件读取且默认关闭）。
- **未验证**：扫描器在本机以 Linux 路径重跑的端到端结果（默认配置是 `%LOCALAPPDATA%`；本次按要求不启动会写报告的扫描）。
- **未验证**：Wind 额度恢复时间与 771 pending 的最终状态（README 记录为账户级月度额度，2026-12-31 复测仍耗尽）。
- 扫描器 `ledger.json` 默认路径下本机未见文件；实际台账位置需运行时配置确认。

---

## 5. 复用与改造清单（供架构设计引用）

| 现有资产 | 复用方式 | 改造点 |
| --- | --- | --- |
| `bt/engine.py` 撮合规则 | 抽取为纯函数式撮合内核（费用/滑点/涨跌停/流动性/手数/拒单） | 从“日期循环 + 内存状态”改为“单日步进 + 状态入参/出参”，支持增量与持久化 |
| `bt/chanlun.py` 确认口径 | 直接作为信号生成与确认日计算层 | 输出写入 `signal_events`；区分 endpoint/fractal/turn/executable |
| `bt/data.py` 只读装载/流动性/基准 | 模拟盘行情供应层 | 增加“按任务宇宙+增量日期”读取、停牌/缺口/退市状态过滤、行情版本快照 |
| `bt/strategies/` 注册表 | 策略插件化 | 注册元数据+参数 schema 入库为 `strategies/strategy_versions` |
| `data-archive` 入库/备份脚本 | 数据层与运维层 | 增加调度入口、任务锁、运行表、备份保留策略；增量拉取失败不影响模拟盘读取 |
| `scanner` CLI/报告 | 信号扫描与离线日报 | 可选：作为任务执行器被调度调用；HTML 表格升级为前端 K 线图（或由新 API 提供数据） |
| `market_archive.sqlite` | 唯一原始行情事实源（只读） | 新系统另建模拟盘库（如 `work/paper_trading/paper.db`），**绝不向源库写模拟数据、绝不清理原始行情** |
