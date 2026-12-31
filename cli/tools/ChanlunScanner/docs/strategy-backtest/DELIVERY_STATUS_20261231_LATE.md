# 2026-12-31 深夜排序推进报告：策略接入、适配评分、日志与导出

> 本报告仅记录本地研究/模拟盘工程进展。所有信号、评分、回测和模拟成交均为技术研究结果，不构成投资建议、收益承诺或真实成交保证；系统不接券商、不自动交易。

## 1. 本轮结论

- 分支：`feature/chanlun-scanner`；本轮代码提交：`829bc96 feat(paper): connect research strategies and fit scores`，父提交 `dffe6e1`。
- 全量测试：`PYTHONPATH=src:tests python3 -m pytest -q` → **422 passed in 40.75s**；`git diff --check` 通过。
- 本地 CLI 冒烟：临时业务库自动迁移到 **schema v4**，seed 6 个内置策略；`export-db` 成功生成 CSV/JSONL/SQL dump/manifest。
- 本轮把“主流策略只存在于研究脚本”推进为“可通过 API/CLI 选择、参数版本化、事件进入模拟盘、可离线评分、可导出/查日志”的状态。
- 但**没有**完成全市场主流策略流式性能验证、前端策略管理页、真实行情数据恢复、精确成交真实性和真实备份恢复演练；这些项在下文按“部分完成/受阻”如实列出，不宣称全链路完成。

## 2. 已完成

### 2.1 策略目录、参数版本与不可变快照

- 内置策略：`strict_lab`、`ema`、`macd`、`donchian`、`rsi`、`pullback`。
- 别名归一：兼容 `ma_cross`、`ma-cross`、`strict`、`chanlun`、`ema_cross`、`sma`、`strat_ema` 等输入。
- 参数处理：默认参数合并、参数指纹、费用/流动性/风险配置快照。
- 版本语义：同策略同参数与风控/费用/流动性指纹复用版本；参数变化时新增 `ver_<strategy>:vN`，不再 `ON CONFLICT DO UPDATE params_json` 覆盖旧版本。
- 策略目录支持启用/禁用 API：`POST /api/paper/strategies/<id>/enabled`；新增版本：`POST /api/paper/strategies/<id>/versions`。

### 2.2 研究策略事件接入模拟盘

- 新增生产适配层 `paper_trading/strategies.py`：
  - 按股票分组调用研究侧策略注册表；
  - 把研究事件的 `date/index/side/strength/reason/signal_price` 适配为生产 `signal_events` 字段；
  - 提供 `RollingStrategySignals` 供逐日/小样本/合成任务按日滚动窗口重算。
- `PaperService.create_job()` 支持 `strategy`、`strategy_params`、`risk_config`。
- 非流式批量路径和逐日路径均会在无外部事件时按任务策略生成事件；默认均线口径仍为 `ma_cross_close_approx`，主流策略记录为 `<strategy>_research_close_approx`。
- 信号台账保留确认模式与执行说明：收盘研究信号、次日 T+1 近似撮合；不是权威确认、真实封单、真实冲击成本或公司行动后的精确成交。
- 旧 `strict-lab` 行为保持原均线口径，避免破坏既有全市场任务和测试。

### 2.3 个股-策略规则适配评分

- 新增 `paper_trading/fit.py` 与 `stock_strategy_fit` 表。
- 评分特征包括趋势强度、斜率、波动、流动性、价格位置、RSI、回踩/缩量等可从本地日 K 计算的字段。
- 输出 0–100 分、等级、置信度、原因和特征 JSON；支持按快照日、代码、策略查询。
- 入口：
  - `POST /api/paper/strategy-fit/score`
  - `GET /api/paper/strategy-fit`
  - CLI `fit-score`
- 边界：这是**离线规则评分**，不是机器学习模型、个股历史胜率预测、收益预测或成交保证；尚未做样本外校准，也尚未与真实模拟成交结果闭环。

### 2.4 日志、导出与数据库迁移

- schema 从 v3 升级到 **v4**：
  - 新增 `stock_strategy_fit`；
  - 新增 `app_logs`；
  - `strategy_versions` 增加 `fingerprint` 列与部分唯一索引；
  - 旧库启动时自动补列、补索引并幂等 seed 内置策略。
- 新增应用日志 API：`GET /api/paper/logs`；服务层关键动作可写入 `app_logs`。
- 新增业务库导出：`PaperService.export_database()` / CLI `export-db`，导出全部业务表 CSV、JSONL、SQLite SQL dump 和 `manifest.json`。
- 行情归档脚本 `data_archive/scripts/export_archive.py` 改为动态发现普通用户表，避免 `kline_min`、`schema_migrations` 等新增表被漏导出。

### 2.5 测试与证据

| 项 | 证据 |
|---|---|
| 全量测试 | `422 passed in 40.75s` |
| 新增测试 | `tests/test_paper_strategy_catalog.py`：别名/事件适配、版本不可变与指纹复用、EMA 逐日信号落库、评分与业务库导出 |
| 代码空白 | `git diff --check` 通过 |
| 提交 | `829bc96`，9 个文件、+1523/-35 |
| CLI 冒烟 | 临时库 seed 6 策略；schema version=4；`export-db` 生成 manifest 与 SQL dump |
| 既有全市场证据 | `.scratch/perf/fullmarket/reports/paper_compare_latest.md`；job `job_e02ea59e21254db8c7aa52ad0ffa3bd`，run `run_8f9087c24a0d5ebc8b6203493c82adc1` |

既有全市场均线流式任务结果（不是本轮主流策略结果）：期末权益 314,485.31、总收益 -68.5515%、最大回撤 -71.0881%、胜率 29.76%、成交 5,722、拒单 57,446、费用 71,484.21；总耗时 315.75s、峰值 RSS 268.66MB。

## 3. 部分完成

| 模块 | 当前状态 | 还差什么 |
|---|---|---|
| 策略后台 | API/CLI、版本、启用禁用、评分和日志查询已完成 | 单文件前端的策略参数编辑、启用/禁用开关、适配评分页、日志页尚未接入；不能宣称后台 UI 全完成 |
| 主流策略生产化 | 事件适配、参数化、版本化、逐日/批量入口已完成 | 全市场流式增量指标状态机和基准耗时/RSS 未验证；当前 `RollingStrategySignals` 是窗口重算实现，适合小样本/合成/API 路径，不能等同于原均线增量器的全市场性能 |
| 策略风控 | 风险参数进入版本快照；研究侧有移动止盈/超时等规则 | 逐日模拟引擎尚未完整执行 stop/take-profit/trailing/max-hold；需补统一风控退出测试与账本核对 |
| 个股适配 | 规则评分、持久化、API/CLI 可用 | 尚未用个股-策略真实成交、费用、回撤、容量和样本外表现校准；未支持同一任务按个股混合分配策略 |
| 导出迁移 | 单库 CSV/JSONL/SQL dump/manifest 已实现 | 371MB 真实业务库和 2.33GB 行情库的导出、压缩、恢复校验、备份保留策略尚未演练；跨环境迁移包未完整封装 |
| 日志可观测 | `app_logs` 表和查询 API 已建 | 标准 logging、nightly 异常、webhook 失败、web 后台异常尚未统一双写；当前仍有文件日志/任务事件/线程状态并存 |
| 周/月聚合 | 聚合 CLI 与独立派生库已实现并测试 | 尚未在真实全量日 K 上批量生成；Web 切周/月在派生库缺失时仍可能为空 |
| 数据增量 | 数据模型、质量报告、批次/错误表、幂等入库和夜间编排已有基础 | 每日 Wind 增量抓取、额度恢复自动续拉、失败重试与外部 fetch 命令闭环仍受 Wind 权限/额度和无头环境限制 |

## 4. 受阻或未完成（不伪造数据）

1. **Wind 5m 权限/额度未恢复**：`minute_kline` 与 `.scratch/nightly/minute.sqlite::kline_min` 此前均为 0 行；不发起大规模历史/分钟拉取，不做付费或超额度调用。
2. **基础数据缺口**：退市/停牌/ST/板块/上市日/行业、复权因子、分红送转与公司行动、历史成分股/幸存者偏差仍不完整；`stock_master` 多数扩展字段为空。
3. **成交真实性受限**：当前涨跌停、流动性、停牌、冲击成本、封单和公司行动为近似模型，不能视为真实逐笔成交回放。
4. **外部通知受限**：webhook/IM/附件渠道未配置；失败告警外发和日报附件推送未完成。
5. **调度与部署**：现有外部 cron 为平台侧任务；仓库内系统 cron/systemd/容器/开机自启/重启接管的线上部署文档未完成。修改任何定时任务前需先重读 `monitor-and-scheduler` Skill。
6. **前端 E2E**：本轮只做后端/CLI/测试与 CLI 冒烟，未做真实浏览器端到端验证。

## 5. 明天数据恢复后的建议执行顺序

> 以下命令在仓库根 `cli/tools/ChanlunScanner` 下执行；先做只读质量核验和小样本导入，再扩全量。若 Wind 导出方式或配置发生变化，以现有 `data_ingest_pipeline.py`、`wind_fetch_helper.py`、`ingest_wind_export.py` 和 `.scratch/nightly/full_config.json` 为准。

### 5.1 只读核验与小样本入库

```bash
cd /home/user/.doubao/agent_mode/workspace/WadeToolbox/cli/tools/ChanlunScanner
PYTHONPATH=src python3 -m chanlunascan.cli --config .scratch/nightly/full_config.json data-quality --summary
```

- 先确认最新交易日、滞后代码、Wind pending/failed、5m 状态和行情库完整性。
- Wind 额度恢复后，优先导入少量代码/短日期范围的 5m 导出，验证幂等 UPSERT、批次、错误日志和重复执行不产生重复数据。
- 导入后核对行数、时间范围、代码数、缺失槽位和价格单位，再扩大范围。

### 5.2 分钟与周月聚合

```bash
# 5m -> 15m/30m/60m；默认分钟库取自 nightly 配置
PYTHONPATH=src python3 -m chanlunascan.cli --config .scratch/nightly/full_config.json aggregate-minutes --since <YYYY-MM-DD>

# 日K -> 周K/月K 独立派生库，不写主库 period=11/12
PYTHONPATH=src python3 -m chanlunascan.cli --config .scratch/nightly/full_config.json aggregate-higher \
  --output-db .scratch/nightly/kline_agg_higher.sqlite
```

### 5.3 数据就绪后跑夜间扫描（避免重复 fetch）

```bash
PYTHONPATH=src python3 -m chanlunascan.cli --config .scratch/nightly/full_config.json nightly --no-fetch
```

- 若已配置可信的 `fetch_command` 且确认允许自动取数，再去掉 `--no-fetch`；当前仓库内 CLI 不直连 Wind，不能把未配置的 fetch 描述为已闭环。
- 检查日报、`job_events`、`app_logs`、质量报告和失败批次；失败任务应可幂等重跑。

### 5.4 主流策略小样本验证

```bash
PYTHONPATH=src python3 -m chanlunascan.paper_trading.cli --db <paper.db> strategies

PYTHONPATH=src python3 -m chanlunascan.paper_trading.cli --db <paper.db> fit-score \
  --codes 600000.SH,000001.SZ \
  --strategy ema \
  --start <YYYY-MM-DD> --end <YYYY-MM-DD>

PYTHONPATH=src python3 -m chanlunascan.paper_trading.cli --db <paper.db> export-db \
  --out-dir .scratch/exports/<timestamp>
```

- 先小宇宙/短窗口核对信号、成交、费用、现金、持仓、resume 幂等和策略版本，再考虑全市场。
- 全市场主流策略启用前，应先补增量指标状态或明确窗口重算的耗时/内存上限，并用真实命令留下基准证据。

## 6. 建议下一优先级

1. **P0 数据闭环**：Wind 5m 小样本→幂等入库→聚合验证→每日增量/重试/额度恢复续拉；补停复牌、退市、ST、板块、上市日、复权因子和公司行动。
2. **P1 策略验证**：主流策略同口径多版本对比、参数网格/样本外、个股适配评分与真实成交结果校准；补逐日风控退出。
3. **P2 前端与可观测**：策略管理、评分、日志、任务结果页面接入；SSE/轮询进度、浏览器 E2E、日志自动双写。
4. **P3 运维**：真实业务库/行情库备份恢复演练、压缩迁移包、失败告警外发、部署与调度看门狗文档。

## 7. 合规边界

- 不自动交易、不接真实券商通道、不承诺收益。
- 不把未恢复的 Wind 额度、5m 权限、退市/停牌/涨跌停/公司行动缺失包装成已解决。
- 只推送 `feature/chanlun-scanner`，不操作 `main/master`。

## 8. 夜间离线收尾更新（`69c9424`）

- 全量测试更新为 **435 passed in 42.21s**；内联 JS `node --check` 通过。
- 业务库升级到 **schema v5**：`positions.highest_price/bars_held`，旧库幂等迁移。
- 逐日引擎已实现止损、移动止盈、固定止盈、最大持有天数，以及跌停/低流动性阻断后的 pending 风控卖单与等待原因；新增 6 个风控回归用例。
- 前端已接入策略启停/版本保存/参数表单、适配评分、日志过滤与详情、手动任务操作；尚未做真实浏览器 E2E。
- 标准 logging 双写 `app_logs`；nightly 可选写运行/异常日志；partial/failed 告警仅在显式配置 `notify.alert_webhook_url` 后发送，当前未配置、未外发。
- 业务库 CSV/JSONL/SQL dump/manifest 恢复到新库的自动化测试通过；行情 backup 测试增强 quick_check 与 dump 恢复。今晚未实际备份 2.33GB 真实行情库或全量导出 371MB 业务库。
- 新增小样本 EMA 流式/批量最终信号一致性测试；真实全市场主流策略性能仍待数据恢复后复跑。
- 明天数据恢复命令、外部阻塞和建议顺序以 `docs/DEV_STATUS.md` §0.9 为准。
