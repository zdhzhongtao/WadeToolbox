# 数据获取、口径与复现说明

> 适用范围：本次导入的严格策略回测工程（`src/chanlunascan/strategy_lab/`）、
> 行情归档脚本（`data_archive/scripts/`）、paper trading schema
> （`schema/migrations/`）与架构文档（`docs/strategy-backtest/architecture/`）。
>
> 本仓库仅用于**历史回测与仿真研究**：不自动下单、不接入真实成交、不承诺收益。

## 1. 原始行情库（只读，禁止写入/删除）

| 项 | 值 |
|---|---|
| 原始路径（开发机） | `/home/user/Doubao/chats/38457040031163906/work/data-archive/db/market_archive.sqlite` |
| 大小 | `2,333,855,744` 字节（约 2.33 GiB） |
| SHA256 | `607da501665162bd9574c0c59b421578f711da75e2ba75da7dfd4b8760293385` |
| 侧车文件 | `market_archive.sqlite-shm`（32,768 B）、`market_archive.sqlite-wal`（0 B，已 checkpoint） |
| 打开方式 | 引擎 `bt/data.py` 以 `file:<path>?mode=ro` URI 只读打开；质量脚本 `build_quality_and_panel.py` 用普通连接 + `PRAGMA query_only=ON`（该环境 URI 方式不可用）。**不要对源库执行写操作或删除侧车文件。** |
| 备份 | 归档备份：`data-archive/archive/20261230-172128/`（SQLite online backup + 全表 CSV + SHA256 + tar.gz，由 `export_archive.py` 生成；该脚本会向源库 `archive_manifest` 写清单，属于既有行为，新流程不默认模仿）。Git 侧备份分支 `backup/pre-import-20261231` 指向导入前基线 `514eaa6f87d4301f0231d75e5391a803841a166d`。 |

> 说明：上述 SHA256 在 2026-12-31 只读计算；若源库之后发生 checkpoint/写入，
> 主文件哈希会变化，复算以实际只读查询为准。源库不进入 Git（见
> `source_manifest.json` 的 `excluded_notable` 与项目 `.gitignore`）。

## 2. 数据量与口径（来自 `architecture/current_capability_audit.md`，2026-12-31 只读查询）

- `kline_agg` 共 **10,586,065** 行，`period='10'` 为唯一周期；
  - Wind（`wind_mcp`，`adj=0` 前复权）：**5,178,915** 行、**4,823** 只，区间 2022-06-08 ~ 2026-12-30；
  - 新浪（`sina_public`，`adj=2` 不复权）：**5,407,150** 行、**5,584** 只，同区间。
- **无 `period=11/12`，`minute_kline` 为空**：当前只有日 K，没有分钟线/周月线/指数数据。
- 跨源混拼前必须复权对齐：Wind 前复权与新浪不复权同表共存，主键含 `source`
  （`(wind_code, trade_date, period, source)`）。

### 2.1 Wind 分钟额度限制（重要）

- Wind 月度套餐额度已于 **2026-12-31 耗尽**；**771 只 pending、25 只 failed**。
- 这些状态保存在 `data-archive/logs/wind_fetch_state.json`（及
  `wind_remaining_manifest_20261231.json`），**不在 `ingest_error` 表**
  （审计时该表为 0 行）。
- 恢复依赖账户级月度额度重置，代码侧不应假设补数已完成；`wind_fetch_helper.py`
  提供 `stage/mark-failed/reset-billing/summary/pending` 子命令与 `flock` 互斥，
  但只保护抓取状态 JSON，不保护整个入库任务。

### 2.2 新浪成交额代理口径

- 新浪源**没有 `amount`（成交额）、`turnover_rate`（换手率）、`avg_price`（均价）**，
  且为不复权价格。
- 严格引擎用 `volume * close` 作为成交额代理，并在面板中以
  `proxy_volume_price=True` / `liq_status='proxy_volume_price'` 显式标记；
  **不得把代理成交额当作真实成交额**。换手率异常（如 `>30%`）由
  `bt/data.py` 标记为 `turnover_abnormal` 并在成交前过滤。
- 新浪抓取限速 **0.25s/请求、失败重试 2 次**，按 `(code, source)` 最新交易日跳过，
  原始响应留存于 `exports/sina_raw/`（不入库）。

## 3. 复现步骤

### 3.1 仅跑合成数据单元测试（无需行情库、不联网）

```bash
cd cli/tools/ChanlunScanner
PYTHONPATH=src:tests python -m pytest -q --disable-warnings --maxfail=1
```

新增的 `tests/strategy_lab/test_strict_lab_adapter.py` 用构造数据覆盖：
T+1 开盘成交、佣金/印花税/滑点/最低佣金、涨停拒买/跌停拒卖、流动性与换手率过滤、
100 股整数手与不足 1 手拒单、现金/持仓账本守恒、paper schema 内存写入、
checkpoint 序列化、`bt.*` 兼容导入。

### 3.2 校验 paper trading schema（内存 SQLite，不建生产库）

```bash
python schema/validate_paper_schema.py
# 或显式：python schema/validate_paper_schema.py schema/migrations/paper_trading_schema.sql
```

预期输出：`tables=14, indexes=20, views=2`，RESTRICT/CASCADE 与唯一约束检查通过。

### 3.3 导入清单与大报表清单再生

```bash
python docs/strategy-backtest/generate_manifest.py
# 产物：source_manifest.json / IMPORT_MANIFEST.md
```

`large_reports_manifest.json` 记录 artifacts 运行产物中 **28 个 >20MB 文件**
（合计约 2.97 GiB，含面板 pickle、压缩 CSV、拒单/成交明细）的完整 SHA256。

### 3.4 完整严格回测（需要源库与面板，本轮未在 CI 复现）

`src/chanlunascan/strategy_lab/config.json` 内是开发机**绝对路径示例**，
默认指向第 1 节的只读库与 artifacts 面板目录；换机器时应复制为
`config.local.json`（已被 `.gitignore` 忽略）或用 `--config` 指定覆盖文件，
不要直接提交本机路径改动。

```bash
# 1) 只读构建面板与质量统计（不写源库；--db 可显式指定）
python src/chanlunascan/strategy_lab/quality/build_quality_and_panel.py \
  --db <只读 market_archive.sqlite> --out <本地产物目录>

# 2) 全量/冒烟回测（产物 results/charts/logs 不入库）
python src/chanlunascan/strategy_lab/run_all.py --config <config.local.json> --smoke
#    全量：去掉 --smoke，按需 --full/--no-grid/--strategies/--limit-codes

# 3) 缠论精简跑（跳过全市场基准拼接以降低内存）
python src/chanlunascan/strategy_lab/run_chanlun_lean.py

# 4) 合并多策略报表
python src/chanlunascan/strategy_lab/merge_report.py ...
```

引擎以只读方式打开源库；`results/`、`charts/`、`logs/`、`runs/`、`*.sqlite*`、
`*.pkl`、`*.parquet`、大 CSV 均被项目 `.gitignore` 限定在 strategy_lab 目录忽略。

## 4. 未导入的大产物与复现方式

以下内容**不进入 Git**，仅保留原始路径/大小/哈希（详见
`large_reports_manifest.json` 与 `source_manifest.json` 的 `excluded_*`）：

- `work/data-archive/`：约 **6.6 GiB**（`db/` 2.2G、`archive/` 1.9G、
  `exports/` 1.3G、`cache/` 1.3G、`logs/` 4.0M）。
- `artifacts/strategy-backtest-20261231/`：约 **3.5 GiB**
  （`runs/` 1.8G、`data/` 1.2G、`results/` 88M、`logs/` 5.8M 等）。
  最大单文件为 `data/panel_wind_consistent.pkl`（约 578 MiB）与多个
  上百 MiB 的 `order_rejects.csv` / `rejects_detail/*.csv`。
- 复现方式：按 3.4 从只读源库重新构建面板并运行 `run_all.py`；
  或从 `data-archive/archive/20261230-172128/` 备份恢复后再跑。
  原始报表的逐文件 SHA256 见 `large_reports_manifest.json`，
  校验时用 `sha256sum <file>` 比对。

## 5. 已知缺口（不要误称为已完成）

- **没有完整模拟盘服务**：`adapter.py` 仅提供统一请求/结果、订单/成交/持仓/权益
  记录映射与期末 checkpoint；没有 HTTP 服务、订单状态机、实时行情、撮合队列。
  `DailyEngine.advance_day` 显式抛 `NotImplementedError`，逐交易日推进/
  断点续跑（挂单与持仓的 checkpoint 恢复）尚未抽取完成。
- **流式/分批批处理未实现**：现有引擎是一次性批量循环；全市场面板（含 pickle）
  的真实内存峰值与 OOM 证据**本轮未复现**（无库/无 pkl 运行），仅有
  `bt/data.py` 丢弃诊断列、`run_chanlun_lean.py` 跳过基准拼接等缓解措施。
- **费用为近似重算**：适配层把往返成交映射为订单/成交/现金流水时，
  佣金/印花税/滑点取自引擎落库字段的近似拆分，与真实券商费用模型可能有差异。
- **数据本身的局限**：无历史退市/停牌/公司事件表，无法完整处理幸存者偏差；
  12 只末日早于 2026-12-30 的代码不能区分停牌/退市/抓取失败；无分钟线，
  不支持盘中实时成交。
