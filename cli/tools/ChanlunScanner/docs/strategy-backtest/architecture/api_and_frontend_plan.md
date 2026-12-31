# API 与前端方案（网页交易记录 / K 线指标 / 多模拟盘对比 / 清理）

- 版本：2026-12-31 草案
- 现状：**无任何 Web 服务与前端工程**（审计见 `current_capability_audit.md` §4.2）。本方案为新建。
- 形态：FastAPI（本地 `127.0.0.1`）+ 静态前端（首期单文件 HTML/JS 或 Vite 工程）；API 只读行情源库、读写 `paper.db`；不接券商、不自动下单。

---

## 1. 信息架构（页面）

| 页面 | 路由（建议） | 内容 | 数据来源 |
| --- | --- | --- | --- |
| 总览 Dashboard | `/` | 任务卡片（状态/净值/今日盈亏/持仓数）、最近运行、数据覆盖与缺口告警、Wind 额度状态 | `paper_jobs`、`equity_snapshots`、`job_runs`、`ingest_batch` |
| 任务列表 | `/jobs` | 多模拟盘列表：名称、策略版本、宇宙（单股/多股）、状态、累计收益/回撤/夏普、创建时间；新建/克隆/启动/暂停/停止 | `paper_jobs` + 最新权益 + 指标 |
| 任务详情 | `/jobs/{job_id}` | 标签页：① K 线与买卖点 ② 持仓 ③ 成交/委托 ④ 权益与指标 ⑤ 信号事件 ⑥ 参数与版本 ⑦ 运行日志 | 见 §3/§4 |
| K 线分析 | `/jobs/{job_id}/chart`（或详情内嵌） | 日/周 K 切换（周 K 需先有聚合数据）、均线/成交量/流动性标记、缠论端点与确认买卖点、成交标记、悬停明细 | 只读 `kline_agg` + `signal_events` + `fills` |
| 策略与参数 | `/strategies` | 策略注册表、参数 Schema 表单、版本历史（不可变）、费用/风控模板 | `strategies`、`strategy_versions` |
| 多盘对比 | `/compare` | 勾选 2-N 个任务/版本，统一区间与指标口径；净值曲线、回撤、指标表、成交/持仓对比、参数差异 | 多任务 `equity_snapshots/fills/positions` |
| 宇宙与过滤 | `/universe` | 当前清单、`active_flag/trade_status/list_date/board/industry` 覆盖、停牌/缺口代理列表、数据缺口说明；单股/多股任务建仓入口 | `stock_master` + `universe_status`（待补） |
| 数据与备份 | `/data` | 源库大小/区间、各源行数、最近批次/错误、备份归档列表、手动备份触发（仅运维） | `ingest_batch/ingest_error/archive_manifest`、备份目录 |
| 清理中心 | `/cleanup` | 选择清理范围、影响预览、二次确认、清理审计历史 | `cleanup_audit` + 各表 COUNT |
| 运行日志 | `/runs` | `job_runs` 列表、状态/心跳/断点/错误、重试入口 | `job_runs` |

全局组件：顶部“模拟盘/非投资建议/不自动下单”标识；任务状态徽标；数据日期与“盘后数据，非实时”提示；危险操作红色二次确认。

---

## 2. API 设计（REST，`/api/v1`）

### 2.1 任务与生命周期

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/jobs` | 列表（含最新权益与指标；支持 `status/q` 过滤、分页） |
| POST | `/jobs` | 创建任务（名称、`strategy_version_id` 或新建版本、宇宙 `codes[]`/池文件、初始资金/费用/风控）；服务端校验参数 Schema 与宇宙可交易性 |
| GET | `/jobs/{id}` | 任务详情（配置、版本、宇宙快照、状态、最新指标） |
| PATCH | `/jobs/{id}` | 改名/备注/参数覆盖（运行中改参只对后续生效，不回溯） |
| POST | `/jobs/{id}/start` | 启动（`draft/stopped/error → running`），触发增量结算或等待调度 |
| POST | `/jobs/{id}/pause` | `running → paused`（暂停日终推进，不撤已有挂单） |
| POST | `/jobs/{id}/stop` | `running/paused → stopped`（保留全部记录） |
| POST | `/jobs/{id}/clone` | 以相同参数/宇宙创建新任务（新版本快照），用于对比 |
| DELETE | `/jobs/{id}` | 软删除（`deleted_at`）；物理删除走清理中心 |
| POST | `/jobs/{id}/run-day` | 手动触发指定交易日结算（幂等；受锁保护），默认最近已入库交易日 |

### 2.2 行情/K 线/信号

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/market/bars` | 参数 `code,period=10,adj=0,start,end`；返回 OHLCV、成交额状态（真实/代理/缺失）、流动性标记、停牌缺口标记 |
| GET | `/market/universe` | 清单与状态过滤（`active_only`、`trade_status`、`exclude_suspended`、`q`）；分页 |
| GET | `/market/codes/{code}/status` | 单股状态：当前清单、最近 K 线日、缺口代理、ST 标记、事件（如有） |
| GET | `/jobs/{id}/signals` | 信号列表（按日期/类型/可执行过滤）；区分端点与确认日 |
| GET | `/jobs/{id}/chart` | **K 线聚合包**：bars + 信号标注 + 成交标注（结构见 §3），一次请求渲染 |

### 2.3 交易记录

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/jobs/{id}/orders` | 委托/拒单（状态、原因、计划/成交日、价格、费用） |
| GET | `/jobs/{id}/fills` | 成交明细（含费用、滑点、流动性状态） |
| GET | `/jobs/{id}/positions` | 当前持仓（数量、成本、市值、浮动盈亏、T+1 可用） |
| GET | `/jobs/{id}/cash` | 资金流水 |
| GET | `/jobs/{id}/equity` | 权益曲线、每日收益、回撤、基准（如有） |
| GET | `/jobs/{id}/metrics` | 统一指标（口径见 §5） |
| GET | `/jobs/{id}/runs` | 该任务运行记录/错误/断点 |

### 2.4 策略与版本

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/strategies` | 注册策略与参数 Schema |
| POST | `/strategies/{name}/versions` | 新建不可变版本（参数/费用/风控/引擎版本） |
| GET | `/strategies/{id}/versions` | 版本列表 |
| GET | `/strategy-versions/{vid}` | 版本详情（被哪些任务引用） |

### 2.5 对比 / 清理 / 运维

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/compare` | body：`job_ids[]`、`start/end`、`metric_set`；返回对齐日期的净值、回撤、指标表、参数差异、成交汇总 |
| GET | `/cleanup/preview` | 参数 `scope` 与可选 `job_id`；返回各表将删行数、备份建议、影响任务 |
| POST | `/cleanup/execute` | 执行清理：必须带 `confirm_text` 与 `backup_path`；服务端单事务 + 写 `cleanup_audit` |
| GET | `/cleanup/audits` | 清理审计历史 |
| POST | `/ops/ingest` | 手动触发增量拉取（异步任务，受全局锁）；仅运维 |
| POST | `/ops/backup` | 手动备份源库+业务库；返回归档路径与校验值 |
| GET | `/ops/health` | 源库可读性、最新数据日期、调度心跳、Wind 额度/失败数、磁盘空间 |

### 2.6 鉴权与部署

- 首期：仅绑定 `127.0.0.1`；启动时生成/读取本地 token（`~/.config/paper-trading/token` 或环境变量 `PAPER_API_TOKEN`），前端登录后存 localStorage；所有写接口校验 `Authorization: Bearer`。
- 不提供公网暴露；如需局域网访问，显式配置 host 与反代，并增加账号体系（后续阶段）。
- 离线：前端依赖（图表库、字体）本地化，构建产物由 FastAPI 静态托管；不依赖 CDN。
- 错误响应统一：`{error:{code,message,detail}}`；任务运行错误不导致 API 进程崩溃（后台任务隔离）。

---

## 3. K 线 + 买卖点数据结构（前端契约）

`GET /jobs/{id}/chart?code=&start=&end=` 返回：

```json
{
  "code": "600519.SH",
  "name": "贵州茅台",
  "period": "10",
  "adjustment_type": "0",
  "source": "wind_mcp",
  "currency": "CNY",
  "bars": [
    {"date": "2026-12-30", "open": 1500.0, "high": 1520.0, "low": 1495.0,
     "close": 1512.0, "volume": 12345600, "amount": 1860000000.0,
     "amount_status": "wind_amount", "turnover_rate": 0.31,
     "liquidity_ok": true, "suspended": false}
  ],
  "markers": [
    {
      "id": "e1",
      "kind": "buy1",                 // buy1/buy2/sell1/sell2
      "layer": "structure",           // structure=端点候选；confirmed=确认信号；executable=可执行
      "endpoint_date": "2026-12-29",
      "date": "2026-12-30",           // 标注锚点日（确认日）
      "price": 1498.0,
      "confirm_mode": "turn_reverse_stroke",
      "confirmed": true,
      "executable": true,
      "strength": 0.75,
      "note": "下跌背驰第一类买点（已确认）",
      "signal_event_id": "e1"
    },
    {
      "kind": "buy1",
      "layer": "structure",
      "endpoint_date": "2026-12-10",
      "date": "2026-12-10",
      "price": 1450.0,
      "confirmed": false,
      "executable": false,
      "confirm_mode": "unconfirmed",
      "note": "结构待确认：端点仅作观察，不生成订单"
    }
  ],
  "fills": [
    {"date": "2026-12-31", "side": "buy", "price": 1505.5, "shares": 100,
     "fee": 37.5, "order_id": "o1"}
  ],
  "orders": [
    {"date": "2026-12-31", "side": "buy", "status": "filled", "reject_reason": null}
  ],
  "overlays": [
    {"type": "ma", "params": {"n": 20}, "values": [{"date": "...", "value": 1501.2}]}
  ],
  "data_quality": {
    "missing_dates": [],
    "gap_proxy": false,
    "last_bar_date": "2026-12-30",
    "amount_proxy_codes": []
  }
}
```

标注规则（与 `bt/chanlun.py` 一致）：

1. **结构端点**：未确认信号用空心/灰色标记在 `endpoint_date`，tooltip 明确“待确认，不可成交”；
2. **确认信号**：`confirmed=true` 标在 `confirm_date`（分型确认或反向笔确认）；一类点必须反向笔确认；
3. **可执行信号**：`executable=true` 且次日未停牌/未涨跌停/流动性通过，才允许出现“拟挂单/已成交”标记；被拒单以红色小标记+原因展示；
4. 成交标记与信号标记视觉区分（成交用买卖箭头+价格，信号用三角/圆点），点击可联动右侧成交明细；
5. 停牌缺口：无 bar 日期在时间轴上留空或灰色背景，不得用前收伪造 K 线；`amount_status=proxy_volume_price` 时成交额轴加“代理值”角标。

---

## 4. 交易记录页面列设计

### 4.1 成交（fills）
日期、代码/名称、方向、成交价（含滑点）、数量、成交额、佣金、印花税、滑点成本、流动性口径、关联信号、持仓成本。

### 4.2 委托/拒单（orders）
计划日/提交日/成交日、方向、状态（待成交/已成交/已拒/已撤）、拒单原因（`limit_up_open/limit_down_open/no_quote_suspended/liquidity_filtered/max_positions/insufficient_cash/...`，沿用 `bt/engine.py` 的 reason 体系）、信号类型与确认日、幂等键（详情可见，用于排障）。

### 4.3 持仓（positions）
代码、数量、可用（T+1）、成本价、现价、市值、浮动盈亏/比例、已实现盈亏、首次买入日、最近更新日；停牌时现价沿用最近收盘并标“停牌估值”。

### 4.4 权益（equity_snapshots）
日期、现金、市值、总资产、当日收益、回撤、持仓数、仓位；支持与基准/其他任务叠加。

---

## 5. 多模拟盘对比指标（统一口径）

对比必须锁定：**同一时间区间、同一行情复权口径、同一费用情景、同一初始资金（或归一化净值）、各自 `strategy_version_id` 与宇宙快照**。

| 指标 | 定义（建议） | 来源 |
| --- | --- | --- |
| 累计收益率 | 期末权益/初始资金−1 | `equity_snapshots` |
| 年化收益 | 净值序列年化（交易日 252） | 复用 `bt/metrics.py` |
| 最大回撤 | `min(equity/cummax−1)` | 同上 |
| 夏普比率 | 日收益均值/标准差×√252，无风险利率可配（默认 0 或 2% 二选一并展示） | 同上 |
| 卡玛比率 | 年化收益/最大回撤 | 计算 |
| 胜率/盈亏比 | 按已平仓成交配对（FIFO 或按订单配对） | `fills`+`positions` |
| 交易次数/换手率 | 成交笔数、成交额/平均权益 | `fills` |
| 拒单率 | 拒单数/(成交+拒单)，分原因统计 | `orders` |
| 平均持仓天数 | 买入到卖出交易日数 | 成交配对 |
| 信号转化率 | 可执行信号→成交；确认滞后中位数 | `signal_events`+`orders` |
| 基准超额 | 相对内部等权基准或用户指定基准（当前无指数数据，允许为空并说明） | `equity_snapshots.benchmark_equity` |

对比视图：

- 顶部：任务多选、区间、费用情景、初始资金口径（原始/归一化）；
- 左：净值/回撤叠加图（K 线对比不叠加，保持单股 K 线页）；
- 中：指标表（每行一个任务/版本，参数差异列展开）；
- 下：成交/持仓/信号分布对比；
- 版本差异：直接展示 `strategy_versions.params_json` 与费用/风控 JSON 的 diff，避免“参数改了但不知道改了什么”。

> 回测对比（`run_all.py` 产物）与模拟盘对比是两个功能：前者研究历史，后者跟踪运行中任务；UI 可共用指标组件，但数据来源与时间语义不同，不能混用。

---

## 6. 一键清理交互与关联数据逻辑

### 6.1 预览（`GET /cleanup/preview`）

按选择范围返回：

- `job_derived`（单任务）：`orders/fills/positions/equity_snapshots/cash_ledger/signal_events/job_runs/job_parameters/job_universe` 各表 COUNT；
- `job_hard_delete`：同上 + 任务本体；
- `all_runs_data`：全部任务派生数据；
- `strategies`（高级）：策略/版本，受外键 RESTRICT 保护，有任务引用时禁止并列出阻塞任务。

同时展示：最近备份路径/时间、备份是否存在与校验值；无备份时禁止物理删除（或要求显式勾选“我已知晓无备份”）。

### 6.2 执行（`POST /cleanup/execute`）

1. 校验 `confirm_text`（如输入任务名或 `DELETE`）与二次确认标记；
2. 服务端先做备份（SQLite backup，复用 `export_archive.py` 模式）并记录 `backup_path`；
3. 单事务按外键顺序删除（顺序见 `paper_trading_schema.sql` 末尾）；
4. 写 `cleanup_audit`（操作人、时间、范围、各表删除行数、备份路径、确认文本）；
5. 可选 `VACUUM`；返回删除计数与审计 ID。

### 6.3 关联处理

- 任务软删除（列表隐藏）与物理清理分开：软删除可恢复（保留期内），物理删除不可恢复；
- `orders→fills` 为 RESTRICT：必须先删/归档成交；UI 文案明确“成交记录默认归档保留，物理删除需最高确认”；
- 策略版本被引用时禁止删除（RESTRICT），保证历史订单可追溯；
- 清理不触碰 `market_archive.sqlite`：模拟盘服务对源库只有只读连接，代码评审与测试中增加“无写源库”断言（例如检查连接 URI 含 `mode=ro`）。

---

## 7. 实时状态与下架/停牌过滤

### 7.1 当前能力边界（页面必须如实展示）

- 数据为**日 K 盘后**：所有“最新价”标注为“最近交易日收盘”，不提供盘中实时价；
- 状态来源：`stock_master.active_flag/trade_status`（当前仅 3 行有 trade_status）、K 线缺口代理、名称 ST/退；
- 无退市历史/公司事件：页面不得把“长期无 K 线”直接标为退市，统一标“停牌/退市/缺数待确认”，并提供数据覆盖说明。

### 7.2 过滤规则（建任务与日终结算共用）

1. 建宇宙时默认过滤 `active_flag=0`；可选包含并显著警示；
2. 信号日/成交日无 bar：按停牌处理（沿用 `bt/engine.py` 的 `no_quote_suspended`：挂单等待、不伪造成交、达到 `exit_max_wait_days` 后按规则处理）；
3. 开盘涨跌停：按 `bt/config.py` 近似阈值（主板/创业板/科创板/北交所/ST）拦截并记录原因；
4. 流动性不足/换手率异常：按配置过滤或标记（`liquidity_ok`、`liq_status`）；
5. 历史退市/停牌：待 `universe_status` 快照与公司事件补齐后，按信号日的历史状态判定；在补齐前，回测/模拟结果页显示“未做完整退市过滤，存在幸存者偏差”。

### 7.3 可选实时增强（不在首期验收）

- 盘中轮询/推送行情、分钟线落库（`minute_kline` 目前为空）、盘中估值与风控；
- 实时任务状态（运行中/数据更新中/失败）通过 SSE 或 WebSocket 推送；首期用轮询即可。

---

## 8. 前端技术建议

- 首期：**单文件 HTML + 原生 JS（或轻量框架）+ 本地 vendored K 线库**，由 FastAPI 托管，零构建也能跑；若后续页面复杂度上升，再迁 Vite + Vue/React（当前无任何前端工程，迁移成本可控）。
- 图表：K 线用 candlestick 库（ECharts/lightweight-charts），净值/回撤用同一库或 matplotlib 导出的离线 PNG（现有 `bt/report.py` 可继续作为静态报表）。
- 状态管理：任务列表轮询 + 手动刷新；轮询间隔可配（如 10s），避免高频打库。
- 无障碍与移动端：用户当前主要在手机端查看，表格提供卡片化响应式布局；图表支持触摸。
- 所有金额/百分比格式化统一（两位小数、千分位、百分比），颜色遵循红涨绿跌（A 股习惯）或提供切换。
