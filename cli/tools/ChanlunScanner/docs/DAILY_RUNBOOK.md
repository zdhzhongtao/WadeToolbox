# 每日运行手册

适用目录：`cli/tools/ChanlunScanner`。所有命令默认在该目录执行；行情库为只读，模拟盘库与行情库分离。

## 1. 环境与路径

```bash
cd /home/user/.doubao/agent_mode/workspace/WadeToolbox/cli/tools/ChanlunScanner

export MARKET_DB=/home/user/.doubao/agent_mode/workspace/data/market/data-archive/db/market_archive.sqlite
export DATA_DIR=/home/user/.doubao/agent_mode/workspace/data/market/data-archive
export WIND_EXPORT_DIR="$DATA_DIR/exports/wind"
export PAPER_DB=<实际模拟盘 SQLite 路径>
```

- 行情库当前约 2.33GiB；不要把它作为 `--paper-db` 或业务库写入。
- 夜间运行配置示例：`.scratch/nightly/full_config.json`；该文件是本机 ignored 运行产物，路径变化时以实际配置为准。
- 仓库内 CLI 不直连 Wind、不联网取数；Wind 导出由授权代理侧完成。

## 2. 盘后数据核验

```bash
PYTHONPATH=src python3 -m chanlunascan.cli data-quality \
  --db "$MARKET_DB" --summary
```

关注字段：

- `status`：`ok` / `partial` / `unavailable`。
- `latest`：最新日 K 交易日；若滞后，先确认是否为交易日、停牌、抓取失败或入库失败。
- `rows` / `codes`：日 K 行数和代码数。
- `lagging`：滞后代码数；当前不能仅凭该字段区分停牌、退市和抓取失败。
- `minute5m`：5m 行数；为 0 时分钟信号不可用，nightly 应降级为日 K 扫描。
- `wind_pending` / `wind_failed`：Wind 导出状态；额度恢复后再导入，不重复发起超额度请求。

需要完整 JSON、SHA256 或权威主数据匹配时：

```bash
PYTHONPATH=src python3 -m chanlunascan.cli data-quality \
  --db "$MARKET_DB" --hash \
  --master-events "$DATA_DIR/master-data/events.csv"
```

`--master-events` 支持 CSV/JSON/JSONL，必需字段为 `wind_code,effective_date,event_type`；事件类型包括 `suspension/resumption/delisting/listing/limit_rule/adjustment_factor/corporate_action`。没有快照或代码未匹配时仍标记 `unconfirmed`，不要把滞后代码直接定性为停牌或退市。

## 3. Wind 增量与 5m 导入

### 3.1 增量日 K

Wind 导出 JSON 放到 `$WIND_EXPORT_DIR` 后执行：

```bash
python3 "$DATA_DIR/scripts/ingest_wind_export.py" \
  --db "$MARKET_DB" \
  --dir "$WIND_EXPORT_DIR" \
  --batch-id "wind-daily-$(date +%Y%m%d-%H%M%S)"
```

导入后重新执行第 2 步质量核验，并检查 `ingest_batch`、`ingest_error` 和最新交易日。重复导入应保持幂等；若出现重复行，先停止后续写入并核对来源、复权口径和批次状态。

### 3.2 5m 数据与分钟聚合

Wind MCP 的 5m 请求使用 `period=3`。代理侧把响应保存为带 `meta.period=3` 的 JSON envelope，建议文件名使用 `<WIND_CODE>.period3.kline.json`（例如 `600519.SH.period3.kline.json`），避免与日 K 的 `<WIND_CODE>.kline.json` 互相覆盖。

Scanner 分钟引擎读取 `kline_min`，不要只把 `period=3` 数据导入归档表 `kline_agg`：

```bash
MINUTE_DB="$PWD/.scratch/nightly/minute.sqlite"
WIND_5M_DIR="$DATA_DIR/exports/wind-5m"

PYTHONPATH=src python3 -m chanlunascan.cli import-minutes \
  --dir "$WIND_5M_DIR" \
  --db "$MINUTE_DB" \
  --aggregate \
  --since <YYYY-MM-DD> \
  --targets 15m,30m,60m
```

命令会跳过 `meta.period != 3` 的日 K 文件，按 `(wind_code, freq, ts, source)` 幂等 upsert；单文件解析或写入失败会进入 `errors`，不中断其他文件。导入后也可单独补聚合：

```bash
PYTHONPATH=src python3 -m chanlunascan.cli aggregate-minutes \
  --db "$MINUTE_DB" \
  --since <YYYY-MM-DD> \
  --targets 15m,30m,60m
```

也可传 `--config .scratch/nightly/full_config.json`，让命令读取 `nightly.minute_db`。缺失 bar 不补造，午休时段不合并到同一根 K 线。

> 归档脚本 `data_archive/scripts/ingest_wind_export.py` 仍可把 `period=3` 原始响应写入归档库的 `kline_agg`，用于原始行情留档；它不会填充 Scanner 分钟扫描使用的 `kline_min`。两条写入路径的用途不同，验收时要分别核对。

## 4. 夜间扫描

外部调度平台工作日 17:30 触发；仓库本身不注册系统 cron。手动运行：

```bash
PYTHONPATH=src python3 -m chanlunascan.cli nightly \
  --config .scratch/nightly/full_config.json
```

只计算和写产物、不写台账、不推送 webhook：

```bash
PYTHONPATH=src python3 -m chanlunascan.cli nightly \
  --config .scratch/nightly/full_config.json \
  --dry-run
```

交易日闸门默认开启。周末、`holidays.dates` 或 `holidays.calendar_file` 中标记为休市的日期会在数据更新和扫描前结束，运行台账状态为 `skipped`，并在日期目录写入 `nightly_<YYYY-MM-DD>.skipped.json`；该文件只记录跳过原因、日历来源和计数，不是信号日报，也不会写信号台账或推送新信号；夜间运行台账仍会保留这次 skipped 记录。

日历配置示例：

```json
{
  "holidays": {
    "enabled": true,
    "dates": ["2027-01-01", "2027-01-02", "2027-01-03"],
    "workdays": [],
    "calendar_file": "config/ashare_calendar_2027.json",
    "on_error": "fail_closed",
    "weekend_closed": true
  },
  "nightly": {"skip_non_trading_days": true}
}
```

- `workdays` 只放交易所明确开市的调休补班日；国务院行政调休的周末上班日若交易所仍休市，不要填入。
- `calendar_file` 支持 JSON（`holidays/dates/closed_dates` 与 `workdays/trading_workdays/open_dates`）或 CSV（`date,type` / `date,is_trading_day`）。
- `on_error="fail_closed"`（默认）时，日历文件缺失、无法解析或日期格式错误会按 `calendar_unavailable` 跳过；`warn_run` 仅用于明确接受“周末规则 + 已解析内联日期”降级的场景，此时运行结果保留 `load_error` 和警告。
- 手动补跑休市日可加 `--force` 或等价的 `--ignore-trading-calendar`；该开关只绕过交易日闸门，不绕过运行锁、台账幂等或数据质量检查。

nightly 会执行质量检查、日 K 扫描、可用分钟聚合、台账幂等写入和报告归档。报告目录通常为：

```text
.scratch/nightly/reports/nightly/<YYYY-MM-DD>/
```

若任务异常退出，先看 `full_state.json`、`run_state.json`、`index.json`、`latest.json`、`runs/` 和日志；锁文件由 flock 管理，不要在确认无进程后随意删除运行状态。

## 5. 周/月派生数据

周/月聚合只写独立派生库或 JSON/CSV，不写主行情库的 `period=11/12`：

```bash
PYTHONPATH=src python3 -m chanlunascan.cli aggregate-higher \
  --period 12 \
  --db "$MARKET_DB" \
  --output-db "$DATA_DIR/runtime/kline_agg_higher.sqlite"
```

## 6. 模拟盘日常操作

业务库路径优先级：`--db` > `PAPER_TRADING_DB` > `~/.local/share/wadetoolbox/paper-trading/paper.db`。

> 注意：本机历史全市场性能库仍可能是旧 schema（2026-12-31 核验 `.scratch/perf/fullmarket/paper_fullmarket.sqlite` 为 v1/14 表）。当前 CLI 打开时会执行幂等迁移；迁移前先复制或导出该库，并在迁移后核对 `schema_migrations` 与表数。

```bash
PAPER_CLI="PYTHONPATH=src python3 -m chanlunascan.paper_trading.cli"

$PAPER_CLI --db "$PAPER_DB" list
$PAPER_CLI --db "$PAPER_DB" strategies --include-disabled
$PAPER_CLI --db "$PAPER_DB" fit-score \
  --market-db "$MARKET_DB" --strategy ema --limit-codes 50
$PAPER_CLI --db "$PAPER_DB" report --job <JOB_ID>
```

任务续跑、暂停、停止和重置：

```bash
$PAPER_CLI --db "$PAPER_DB" resume --job <JOB_ID>
$PAPER_CLI --db "$PAPER_DB" pause  --job <JOB_ID>
$PAPER_CLI --db "$PAPER_DB" stop   --job <JOB_ID>
```

- `reset` 会归档并清空任务账本，仅在确认需要重算时使用。
- `cleanup-soft` 默认只置删除标记；`cleanup-hard` 需要 `--job <JOB_ID> --confirm-delete <JOB_ID>` 精确确认，并写入审计。
- 物理清理前应先备份或导出业务库。

### 6.1 终态通知

模拟盘任务默认不发送 webhook。显式配置后，失败终态会投递到指定 URL；成功终态需设置 `--alert-on all`。通知失败、超时或重复投递不会改变任务状态，去重状态保存在业务库同级 `notify/notify_state.json`，投递结果也会写入 `job_events.run_notification`。

```bash
$PAPER_CLI --db "$PAPER_DB" \
  --alert-webhook-url "$PAPER_ALERT_WEBHOOK_URL" \
  --alert-on failure \
  run --job <JOB_ID>
```

也可使用环境变量 `PAPER_ALERT_WEBHOOK_URL`、`PAPER_ALERT_ON`、`PAPER_NOTIFY_STATE_DIR`。Web 后台可在配置文件的 `paper_trading.alert_webhook_url`（或复用 `notify.alert_webhook_url`）与 `paper_trading.alert_on` 中配置；未配置时 API/CLI 均返回 `skipped`，不会伪造发送成功。

## 7. 备份与导出

### 7.1 行情库在线备份

```bash
PYTHONPATH=src python3 scripts/backup_market_db.py \
  --db "$MARKET_DB" \
  --out-dir "$DATA_DIR/backups" \
  --label daily
```

脚本使用 SQLite backup API 获得一致快照，随后执行 `PRAGMA quick_check`、关键表行数核对并写 `manifest.json`。默认不清理旧备份；只有显式保留策略时才删除旧备份。真实 2.33GiB 库备份前确认磁盘空间和写入窗口。恢复演练必须先复制到独立路径，对副本做 quick_check、行数和应用层查询；确认无误前不要覆盖在用库。

### 7.2 业务库导出

```bash
PYTHONPATH=src python3 -m chanlunascan.paper_trading.cli \
  --db "$PAPER_DB" export-db \
  --out-dir "$DATA_DIR/exports/paper-$(date +%Y%m%d-%H%M%S)" \
  --formats csv,jsonl,sql
```

导出包含 manifest；恢复演练应使用全新 SQLite 库验证 schema 版本、行数和关键记录。

### 7.3 浏览器核心路径冒烟

```bash
RUN_BROWSER_E2E=1 PYTHONPATH=src python3 scripts/e2e_paper_dashboard.py \
  --screenshot .scratch/e2e/paper-dashboard.png
```

脚本使用临时模拟盘和合成行情，启动本机 Web 服务并由系统 Chromium 完成登录、创建任务、刷新后台总览。它是核心路径冒烟，不替代完整 E2E 回归；若 Playwright 自带浏览器缺失，可用 `--chromium /usr/local/bin/chromium` 或设置 `CHROMIUM_PATH`。

## 8. 明天建议顺序

1. `data-quality --summary`：确认最新交易日、滞后代码、Wind 状态、分钟行数和可选权威事件匹配。
2. 先补齐 2026-12-31 增量日 K 并核对批次/错误；若 5m 权限和批量导出可用，再导入分钟数据并聚合。
3. 再次质量核验，确认批次无错误、分钟聚合非空；失败代码保留原因，不把空分钟库说成已恢复。
4. 小样本验证策略、适配评分、风控等待和 resume；不要直接把小样本结果外推到全市场。
5. 旧性能业务库迁移前先备份/导出，迁移后核对 schema、表数、job/版本/成交记录，再决定全市场复跑。
6. 行情库备份已可由 `scripts/backup_market_db.py` 完成；独立恢复演练、业务库恢复、异地备份和真实告警需另设维护窗口。

任何删除数据库/报告、真实外发、付费拉数、修改外部 cron、推送 `main/master` 或接入交易的动作，都必须先确认。
