# WadeToolbox 缠论扫描器批次开发与验证报告

- 生成时间：2026-12-31 19:50（Asia/Shanghai）
- 分支：`feature/chanlun-scanner`
- 远端：`git@github.com:zdhzhongtao/WadeToolbox.git`
- 代码提交：
  - `c93d6783e784b656ec41fdf7ca964409de740974`：夜间可靠性、数据质量、通知 manifest、模拟盘逐日状态机、API/前端闭环
  - `29c1cfc7f8dc49a89432c0cfbb9f78a6bd6b6932`：宇宙快照、SQLite 备份编排、周/月聚合导出、宇宙查询 API
- 合规边界：仅做本地数据计算、模拟台账和报告；未接券商、未真实下单、未自动交易，不承诺收益、不构成投资建议。

## 1. 结论摘要

本轮按仓库内 `docs/strategy-backtest/`、`docs/DEV_STATUS.md`、路线图和现有脚本进行事实盘点后，分三批完成可离线验证的开发：

1. **数据与调度可靠性**：新鲜度/覆盖度报告、夜间任务锁/心跳/僵尸接管、失败摘要、产物与通知 manifest、webhook 重试幂等、薄入库编排、调度器错误持久化。
2. **模拟盘账本闭环**：默认接入逐日状态机，补齐 T+1、卖出冻结、部分成交、费用滑点、涨跌停/停牌等待、信号外键、崩溃续跑、HTTP 与前端缺口展示。
3. **数据运维补齐**：宇宙状态快照、独立 SQLite 备份与 manifest、周/月聚合导出、只读宇宙 API。

最终全量测试：

```text
PYTHONPATH=src:tests python -m pytest -q
418 passed in 44.98s
墙钟 47.24s；子进程峰值 RSS 约 110.4MB；exit=0
```

提交前 `git diff --check` 通过；前端唯一内联 `<script>` 经 `node --check` 通过。

变更后还执行了一次真实全市场日 K 夜间命令的本地冒烟（只读主库、只写 `.scratch`）：

```text
命令：PYTHONPATH=src python3 -m chanlunascan.cli nightly \
  --config .scratch/nightly/full_config.json
结果：exit=0，185.57s，峰值 RSS≈920.2MB
计数：daily_buy=962，daily_sell=0，daily_watch=24，errors=0
数据：最新交易日 2026-12-30；status=partial；5m 为空；webhook 未配置而 skipped
```

该冒烟验证新运行台账、质量报告、产物清单和通知 manifest 接线；`partial` 来自数据滞后、分钟空库和 Wind 状态，不是程序崩溃。

## 2. 三态交付清单

### 2.1 已完成并测试

| 模块 | 交付内容 | 验证证据 |
| --- | --- | --- |
| 数据新鲜度/质量 | `data/coverage.py`、`data-quality` CLI；日 K 新鲜度、滞后/短历史、分钟空库、Wind pending/failed、数据版本与质量警告 | 新增 14 个覆盖/CLI 用例；真实只读库约 43s 取证，退出码 3=partial |
| 夜间运行可靠性 | `nightly/runstate.py`；`flock` 互斥、心跳、崩溃遗留 `running` 接管、失败摘要、同日重跑幂等、产物 manifest | 新增运行台账/可靠性测试；变更后全市场冒烟 exit=0 |
| 通知与产物 | `notify/manifest.py`、`notify/webhook.py`；本地报告 manifest、webhook 有限重试/退避/指纹幂等；无附件渠道时显式 skipped | 新增 manifest/webhook 测试；冒烟生成 `notification_manifest.json` |
| 入库编排 | `data/ingest_pipeline.py`；文件锁、批次 JSON、步骤失败隔离、可选 abort | 新增 6 个测试；未联网、未对主库执行写入 |
| 分钟聚合边界 | 5m→15/30/60m 聚合、空输入/缺槽位/幂等写回和真实子进程 CLI 证据 | 新增 5 个测试；真实库仍无 5m，状态为 unavailable/empty |
| 模拟盘逐日状态机 | 默认 `engine=daily`；现金/持仓/可卖/冻结/挂单重建，按交易日事务提交，权益水位恢复，僵尸 run 接管 | 新增 16 个状态机测试；覆盖 T+1、冻结、部分成交、费用、涨跌停、停牌等待、守恒与幂等 |
| 成交约束与信号追溯 | 板块/ST 可审计近似涨跌停、最低佣金/印花税/滑点、整手/流动性代理、等待原因、`signal_event_id`、确认口径与执行说明 | 状态机与 HTTP 测试通过；未知 ST/公司行动/真实封单均显式标注近似 |
| HTTP/前端 | 同步 run/resume、崩溃钩子返回 500 且 checkpoint 保留、串行执行锁；前端展示数据缺口、运行错误、冻结/等待/信号关联 | 新增真实 `ThreadingHTTPServer` 测试；内联 JS `node --check` 通过 |
| 清理/重置/版本/对比 | 沿用并验证策略版本、任务参数、重置归档、清理预览/软删/硬删/审计/备份、多策略对比与报告 | 既有 `test_paper_service.py`、`test_paper_api.py`、compare/report 测试均在 418 全量内通过 |
| 宇宙快照 | `data/universe_snapshot.py`、`universe-snapshot` CLI、JSON/CSV/独立库 `universe_status`、K 线孤儿与滞后计数、只读 `/api/universe` | 新增 14 个测试（含 HTTP 401/成功路径）；真实库 5584 只主数据代码均有最新 bar，K 线侧 12 个孤儿/滞后代码 |
| 备份编排 | `ops/backup.py`、`backup` CLI；SQLite online backup、SHA256/字节数/行数 manifest、目录索引、显式 `--prune --keep` | 新增 7 个临时库测试；未实际备份 2.33GB 主库 |
| 周/月聚合导出 | `data/higher_export.py`、`aggregate-higher` CLI；周/月 JSON/CSV 与独立派生库幂等写入，不默认写主库 `period=11/12` | 新增 8 个测试；单代码 2026H1 月聚合 6 行验证通过 |
| 文档与提交 | 更新 `data_archive/README.md`、`docs/DEV_STATUS.md`；生成本报告；提交并推送 feature 分支 | 远端 HEAD 已核验为 `29c1cfc` |

### 2.2 部分完成或需人工/外部数据闭环

| 事项 | 当前状态 | 未完成原因 / 后续动作 |
| --- | --- | --- |
| Wind 增量抓取与 5m 分钟线 | 代码侧可识别额度/空库/失败状态，导入和聚合链路已备；**真实增量与分钟数据未恢复** | 2026-12-31 状态为 pending=771、failed=25；需账户额度恢复、导出 5m JSON 并导入。已有一次性任务 `19416119074306` 计划于 2027-01-01 08:30 探测恢复情况 |
| 停牌/退市/抓取失败区分 | 仅有代理标签和等待原因；不能判定历史退市或停牌区间 | 主库 `corporate_event=0`，`list_date/board/industry` 大量为空；需 Wind/交易所公司事件、停复牌日历、退市整理期数据 |
| 精确 ST/板块/涨跌停 | 板块规则与显式 ST 输入已实现；未知 ST 走可审计近似 | 当前 `stock_master.is_st/board` 覆盖不足；需基础信息主数据或每日 ST/板块快照 |
| 公司行动与幸存者偏差 | 显式提示缺口，不做错误除权/送转调整 | 需分红、送转、拆股、退市、复权因子与历史宇宙快照；补齐前回测/模拟结果存在口径限制 |
| 真实成交概率/封单/滑点 | 采用保守近似模型：开盘价+滑点、流动性代理、涨跌停与无行情等待 | 无真实行情逐笔/封单/成交额数据，不代表实际可成交；未接券商 |
| 全市场真实模拟盘运行 | 合成数据、HTTP 崩溃恢复和重置重算测试通过；本轮未对 5584 只真实行情执行完整逐日模拟 | 建议数据新鲜度与分钟/公司事件缺口确认后，先小宇宙真实库运行并核对权益/账本，再扩大全市场 |
| 备份恢复演练 | 备份代码与 manifest 已测试；未对 2.33GB 主库执行真实备份/恢复 | 需人工确认磁盘空间、备份窗口、异地保留和恢复流程后显式运行 `backup` |
| 附件上传与外部通知 | 本地 manifest、webhook 重试/幂等已实现；附件上传渠道和 IM 凭据未配置 | 当前无可用上传器；未真实发送外部消息。配置 webhook 后才会外发 |
| 定时任务修改 | 未修改现有外部 cron；已核对其仍为 Active | `19385708672770`：`30 17 * * 1-5`，2026-12-31 17:31:45 成功，下次 2027-01-01 17:30；任务只计算/报告，不自动交易 |

### 2.3 明确未做/不承诺

- 未接入券商交易通道、未真实下单、未自动撤单或调仓。
- 未把 Wind 额度恢复、5m 数据导入、退市/停牌/分红数据补齐、附件上传或真实备份恢复标记为完成。
- 未操作 `main/master`，未修改远端默认分支。
- 不承诺收益；所有信号均为技术候选，模拟成交不构成投资建议。

## 3. 关键产物路径

- 夜间日报目录：`.scratch/nightly/reports/nightly/2026-12-31/`
  - `nightly_2026-12-31.json`
  - `nightly_2026-12-31.html`
  - `nightly_2026-12-31.csv`
  - `report.json` / `report.md` / `report.html`
  - `notification_manifest.json`
- 变更后冒烟日志：`.scratch/nightly-runs/latest-log.txt`
- 最终全量测试日志：`.scratch/test-runs/latest-final-log.txt`
- 模拟盘运行时库/报表由用户配置的 `PAPER_TRADING_DB` 或 `.runtime` 路径承载；测试均使用临时库，未写主行情库。

## 4. 建议下一步顺序

1. **Wind 额度与分钟数据**：额度恢复后运行既有探测/导入流程，确认 `minute_scan.status=ok`，再验证 15/30/60m 聚合和多级别信号。
2. **基础信息与公司事件**：补齐 ST、板块、上市日、停复牌、退市、分红送转和复权因子；将 `universe-snapshot` 纳入盘后流程。
3. **备份与恢复**：确认磁盘和保留策略后执行一次真实源库+模拟盘库备份，并在临时目录做恢复校验。
4. **小宇宙模拟盘真实运行**：选择少量代码，在数据新鲜度可接受时验证逐日结算、T+1、费用、挂单等待和报表；通过后再扩大宇宙。
5. **通知渠道**：配置 webhook/附件上传器后，用测试密钥验证重试、幂等指纹和失败告警；当前不配置也不影响本地报告生成。
