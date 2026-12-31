# 开发记录

> 一页对齐当前功能、架构边界、开源借鉴和计划。已完成细节看 Git；开发完成后更新状态，不另堆方案文档。

更新：2026-12-31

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
