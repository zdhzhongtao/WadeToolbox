# 架构说明（ARCHITECTURE）

> 本文保留早期 CLI/扫描器架构口径。模拟盘任务平台、Job 调度、性能治理、数据库演进、Go/Bun/Node 选型和分期路线见 [PLATFORM_ROADMAP.md](./PLATFORM_ROADMAP.md)。

## 1. 分层架构

```
┌──────────────────────────────────────────────────────────────┐
│  CLI 入口  src/chanlunascan/cli.py                            │
│  argparse 子命令: scan / report / list-pool / ledger           │
├──────────────────────────────────────────────────────────────┤
│  筛选层  screening/                                            │
│   ├── pool.py     配置代码 + 外部清单合并、去重保序             │
│   └── scoring.py 信号评分、开关/强度过滤、排序（纯函数，可测试）│
├──────────────────────────────────────────────────────────────┤
│  新闻上下文层  news/（默认关闭，独立于技术评分主口径）            │
│   ├── base.py      NewsProvider 抽象接口                      │
│   ├── context.py   标签因子映射、均值聚合；不做 NLP / LLM      │
│   └── wind_export.py 新闻导出缓存读取（不联网、不调 MCP）       │
├──────────────────────────────────────────────────────────────┤
│  引擎适配层（函数内延迟导入，引擎缺失不影响流水线启动）          │
│   from chanlunascan.chanlun.bars import from_records           │
│   from chanlunascan.chanlun.engine import analyze              │
├──────────────────────────────────────────────────────────────┤
│  数据层  data/                                                 │
│   ├── base.py            Provider 抽象基类                     │
│   ├── cache.py           CacheStore：JSON 缓存 + 增量合并去重   │
│   ├── sample_provider.py 确定性合成序列（演示 / 测试）          │
│   └── wind_export.py     Wind 导出缓存读取（不联网、不调 MCP） │
├──────────────────────────────────────────────────────────────┤
│  策略层  strategy/                                             │
│   ├── base.py    Strategy 协议：select 收集候选 / rank 截断榜单 │
│   └── default.py 默认策略包装 scoring 口径；注册表与未知名回退   │
├──────────────────────────────────────────────────────────────┤
│  持仓 / 关注簿层  portfolio/book.py                           │
│   holding / watchlist / closed 记录；JSON 原子写；损坏回退空簿 │
├──────────────────────────────────────────────────────────────┤
│  台账层  tracking/ledger.py                                    │
│   候选去重写入 open；buy 被 sell 了结、sell 被 buy 了结；汇总统计 │
│   仅复盘参考；不回写评分；不提供下单 / 平仓动作                 │
├──────────────────────────────────────────────────────────────┤
│  回测层  backtest/                                              │
│   ├── stats.py  胜率 / 盈亏因子 / 最大回撤 / 总收益纯函数统计   │
│   └── engine.py Broker 模拟记账 + run_backtest 离线回测编排    │
├──────────────────────────────────────────────────────────────┤
│  报告层  report/                                               │
│   ├── report.py      日报数据结构 + Markdown 渲染               │
│   └── html_report.py 单文件离线 HTML（内联 CSS，无 CDN/脚本）  │
├──────────────────────────────────────────────────────────────┤
│  通知层  notify/push.py                                        │
│   file：写 JSON / MD / HTML；webhook：占位实现，默认关闭         │
│   不提供任何委托、撤单、下单通道                                 │
└──────────────────────────────────────────────────────────────┘
```

引擎包 `src/chanlunascan/chanlun/` 由并行任务交付，本工具只通过公开契约引用，不创建或修改其内部文件。

## 2. 数据流（scan 命令）

```
config.load_config
   │
   ├─ pool.merge_pool ───────────────► 标的池 [code, ...]
   │
   ├─ Provider.fetch_records(code, period, begin, end)
   │        │  仅读本地缓存；空记录 → 记入异常区，不中断整池
   │        ▼
   ├─ analyzer(records, engine_params)   （可注入；默认延迟导入引擎）
   │        ▼
   │     ChanlunResult { code, signals, trend_state, strokes, pivots, fractals, ... }
   │        ▼
   ├─ news.build_news_context ──────► 按代码聚合标签因子（关闭时因子为 0）
   ├─ scoring.collect_candidates ──► 过滤（类别开关、min_strength）+ 技术评分 + 新闻因子加权 + 排序
   ├─ scoring.rank_candidates ───────► 主榜单 top；其余进入观察名单
   │        ▼
   ├─ ledger.record_candidates ─────► 新增候选去重写入 open（已存在不重复）
   ├─ ledger.close_records ──────────► buy 被 sell 了结、sell 被 buy 了结，写 outcome_pct
   │        ▼
   ├─ report.build_report ──────────► 买点分组 / 卖点分组 / 观察名单 / 台账 / 新闻背景 / 异常 / 免责声明
   ├─ report.render_markdown + html_report.render_html
   │        ▼
   └─ notify.push_report ──────────► report.json / report.md / report.html 落盘
```

台账写入发生在**评分排序之后、报告生成之前**；台账只记录候选历史与了结结果，不反向修改评分或排序。新闻因子为独立上下文：`news.enabled=false` 或 `news.weight=0.0` 时不影响技术评分。

`report` 命令复用同一流水线，数据源仍为本地缓存，不触发新的取数动作；`list-pool` 只做标的池合并与打印。

## 3. 模块清单与职责

| 模块 | 职责 | 关键约束 |
| --- | --- | --- |
| `config.py` | 默认配置、JSON 加载、深合并、必需键校验、路径占位符解析 | 仅标准库 `json`；无 yaml |
| `data/base.py` | Provider 抽象接口：`fetch_records(code, period, begin_date, end_date)` | 记录键：date/dt, open, high, low, close, volume, amount, turnover |
| `data/cache.py` | 缓存读写；按日期增量合并、去重、升序；损坏/缺失返回空列表 | schema：`{code, period, source, bars}` |
| `data/sample_provider.py` | LCG 确定性合成行情，同代码同周期结果可复现 | 不联网、不读外部行情文件 |
| `data/wind_export.py` | 读取代理导出的 Wind 缓存；日期窗口过滤 | docstring 记录与 MCP 参数映射；缓存不得保存密钥 |
| `screening/pool.py` | 代码列表与外部清单合并、去重保序 | 空清单文件不报错，由 CLI 给出提示 |
| `screening/scoring.py` | 类别权重 + 强度 + 趋势一致性 + 结构完整度评分；纯函数；新闻因子按权重叠加并裁剪 [0,1] | 未通过开关或强度下限返回 `None`；weight=0 时技术评分不变 |
| `tracking/ledger.py` | 候选台账 JSON 读写；去重写入、买卖了结、outcome_pct 与汇总；损坏文件回退空台账 | 仅复盘参考；不提供下单 / 平仓；历史统计不代表未来收益 |
| `strategy/base.py` | Strategy 协议：`select(results, screening, news_factors, news_weight)` 收集候选；`rank(candidates, max_results)` 截断榜单 | 策略只产出技术候选，不生成委托指令 |
| `strategy/default.py` | `DefaultStrategy` 包装 `collect_candidates` / `rank_candidates`；`REGISTRY` 注册表与 `get_strategy`；未知名回退 default 并记录说明 | 未知名不抛致命错误；新增策略在注册表登记即可切换 |
| `portfolio/book.py` | 持仓 / 关注簿 JSON 持久化：`PortfolioRecord` 数据类；`holding` / `watchlist` / `closed` 三态；原子写入；缺失 / 损坏回退空簿 | 清仓记录保留；`include_closed=False` 时 closed 不计入计算池；不接交易账户 |
| `backtest/stats.py` | 纯函数绩效统计：成交笔数、胜率、平均盈亏、盈亏因子、最大回撤、总收益、期末净值 | 空序列安全默认值（计数 0，比率 / 均值为 `None`） |
| `backtest/engine.py` | `slice_records` 截止日切片（无未来数据）；`Broker` 现金 / 持仓记账与佣金 / 印花税 / 滑点扣费；`run_backtest` 逐交易日编排与 `BacktestResult` | 离线模拟记账；不产生真实委托 / 成交 / 撤单；候选仅非持仓求买、持仓求卖 |
| `report/backtest_report.py` | 回测结果 Markdown 摘要：绩效表、净值曲线要点、已了结交易、异常与风险提示 | 文案禁止目标价 / 买卖建议 / 收益承诺 |
| `news/base.py` | NewsProvider 抽象接口：`fetch_news(code, begin_date, end_date)` | 标签由导出侧提供；接口不含模型调用 |
| `news/context.py` | 标签因子映射（+1 / 0 / -1）与多条均值聚合，裁剪 [-1,1] | 无新闻或禁用时因子为 0；不做 NLP / LLM 打分 |
| `news/wind_export.py` | 读取代理导出的新闻缓存 JSON | docstring 记录与 `mcp__wind_alice__get_financial_news` 映射；缓存不存密钥 |
| `report/report.py` | 日报结构、分组、Markdown；台账与新闻区块；免责声明常量 | 文案只用"候选"，禁止投资建议措辞 |
| `report/html_report.py` | 离线 HTML；标准库 `html.escape` 转义 | 无外部 CDN、字体、脚本 |
| `notify/push.py` | 文件落盘；webhook 占位（urllib，默认关闭） | 无交易下单相关动作 |
| `cli.py` | 参数解析、流水线编排、退出码；引擎延迟导入 | 单只失败记入异常区，不中断整池 |

## 4. 为何归入 WadeToolbox `cli/`（标准库 Python，而非 WPF / .NET 桌面）

- **职责定位**：`cli/` 目录承载轻量命令行工具，目标是可脚本化、可组合、可在 CI / 终端中直接调用；本工具输出报告文件，不需要图形界面。
- **零依赖与可移植**：仅标准库意味着无需还原第三方包环境，Windows / Linux / macOS 均可运行；与同目录其他纯标准库 CLI 工具保持一致的打包与测试方式。
- **可测试性**：评分、池合并、缓存合并、报告分组均为纯函数；流水线通过注入假 analyzer 与 SampleProvider 解耦引擎，`unittest` 即可覆盖。
- **与 .NET 桌面工具的边界**：WPF / .NET 桌面工具适合需要窗体交互、图表控件与本地 GUI 的场景；本工具不提供窗体、不绑定 Windows 桌面运行时，因此采用 CLI Python 方案。后续若需要图形看板，可另行基于报告 JSON 独立搭建。

## 5. Wind 适配边界

- CLI **不直连 MCP**、不发网络请求；所有行情来自代理侧预先导出的缓存 JSON。
- 映射对照（导出侧使用 `mcp__wind_alice__get_stock_kline`）：
  - `windcode` ↔ `code`
  - `begin_date` / `end_date` ↔ 记录日期窗口
  - `period`：10 日K / 11 周K / 12 月K
  - `aftype=0` 前复权；`issusp` 停牌处理由导出侧决定
- 缓存文件**禁止**写入账号、密码、token、cookie 等敏感信息。
- 若后续接入新数据源，只需实现 `data/base.py` 的 Provider 接口，流水线其余部分不变。

## 6. 扩展点

| 扩展方向 | 接入位置 | 说明 |
| --- | --- | --- |
| 新数据源 | `data/base.py` 新增 Provider 实现 | 按 `fetch_records` 约定返回记录字典列表 |
| 新新闻来源 | `news/base.py` 新增 Provider 实现 | 标签必须由外部导出给出；CLI 内不得新增文本模型打分 |
| 新信号规则 / 权重 | `screening/scoring.py` | 调整评分构成、类别开关或权重配置；引擎信号结构保持契约不变 |
| 台账留存与复盘扩展 | `tracking/ledger.py` | 可增加历史筛选、复盘导出；不得扩展为委托或仓位管理动作 |
| 新策略 | `strategy/` 新增实现并登记 `REGISTRY` | 实现 `select` / `rank`；只产出候选，不生成委托指令 |
| 持仓簿扩展 | `portfolio/book.py` | 可增加备注、分组等字段；不得扩展为自动调仓或下单动作 |
| 回测口径扩展 | `backtest/engine.py` / `stats.py` | 可新增成交规则、基准收益对比；统计保持纯函数可测试；不接入真实交易 |
| 新报告格式 | `report/` 新增渲染模块 | 输入为 `build_report` 产出的日报数据结构 |
| 新推送渠道 | `notify/push.py` | 仅信息通知；不得扩展为交易委托通道 |
| 多周期级别联立 | 引擎 + 配置段（后续扩展位，见 7.1 / 7.4） | 核心当前为单周期；跨周期信号对齐与共振裁决未在本期实现 |
| 新周期 / 参数 | `config.py` + `engine` 配置段 | 引擎参数透传，CLI 不解释算法内部口径 |

## 7. 分层筛选漏斗、关注簿 / 持仓簿与多周期联立（设计口径，部分为规划位）

> 本章描述目标流程与口径；标注"规划"的模块本期尚未在代码中实现，避免与现状混淆。

### 7.1 两级筛选漏斗（规划：二级细化未实现）

```
一级（粗筛，当前已实现）
  全池 · 单周期日K 扫描 → 信号评分 → 每股裁决 buy / sell / watch → 主榜单 + 重点关注观察名单
二级（细化，规划位）
  仅对一级命中的重点关注代码，拉取其他周期分别跑引擎 → 级别共振比对 → 给出联立倾向
```

- 一级当前为日 K 单周期；每股裁决取最新有效信号，结合趋势状态判断：信号与趋势一致给出对应倾向，背离则降级 `watch`（见 `screening/scoring.py::resolve_verdicts`）。
- 二级多周期联立需要：各周期独立出信号、信号按时间轴对齐、再按级别加权或判定共振；本期引擎只接收单一 `period`，未实现跨周期对齐与联立裁决。

### 7.2 计算池构成（持仓簿 / 关注簿已实现）

| 来源 | 状态 | 是否纳入计算池 | 说明 |
| --- | --- | --- | --- |
| 基础流动池（内置 50 只，可换沪深 300 / 自定义清单） | 已实现 | 是 | 配置 `pool.codes` + `pool.external_list_file` |
| 关注簿 watchlist（用户手动加入） | 已实现 | 是，持续纳入 | `portfolio/book.py` 的 `watchlist` 记录；手动加入的代码每个扫描周期都参与计算 |
| 持仓簿 portfolio · `holding`（持仓中） | 已实现 | 是 | `PortfolioBook` 记录数量、成本、建仓日；仅持仓代码进入卖点榜；旧配置 `portfolio.holding_codes` 字段作为兼容回退 |
| 持仓簿 portfolio · `closed`（已清仓） | 已实现 | 默认否 | 清仓记录保留在簿内供复盘；`portfolio.include_closed=False` 时不计入计算池，置 `true` 时才并入 |

计算池口径：`基础池 ∪ 关注簿 ∪ 持仓中(holding)代码`，并按配置排除已清仓(closed)代码。
`tracking/ledger.py` 是**信号复盘台账**（记录候选信号及其了结结果），与 `portfolio/book.py` 的持仓 / 关注簿相互独立；两者都只做本地记账，不提供下单、委托或自动调仓动作。

### 7.3 每晚任务与休市口径（`nightly` 已实现，外部定时实体由调度平台创建）

- 每交易日收盘后由外部 cron / 调度平台触发 `nightly`（建议 17:30，可改）。任务内部依次执行：可选取数命令（失败只记录、不阻断）→ SQLite 新鲜度校验 → 日 K 扫描（复用 `run_scan`，强制 file 通知，推送由 nightly 指纹去重）→ 5m 聚合与多级别扫描 → 台账幂等写入 → JSON/CSV/HTML 产物归档到 `report.out_dir/nightly/<date>/` → 仅对新信号发送 webhook。
- 运行锁（`nightly.run_state_file`）防止并发重入；同日期重复运行按信号指纹去重，台账与推送均幂等。
- **休市判断**：`data/calendar.py` 提供纯函数交易日判断；周末默认休市，命中 `holidays.dates` 的日期休市，`holidays.workdays` 记录调休补班日。周末 / 节假日的新鲜度判定以“最近交易日”为准，不误报 stale；是否实际出报由调度方控制（cron 周一至周五触发，节假日任务内部仍可跑但日 K 无新数据时不产生新信号）。
- 分钟数据闭环：5m 原始数据与 15/30/60m 聚合结果存 `kline_min`（`data/minute_store.py`，主键 `(wind_code,freq,ts,source)` 幂等 upsert）；无分钟库 / 无 5m 数据时 `minute_scan.status=unavailable|empty`，日 K 扫描与日报照常，不编造分钟行情。无头环境不直接调 Wind MCP，分钟数据经 Wind 导出 JSON 导入或 `nightly.fetch_command` 注入。
- 低频全量刷新与高频关注池口径仍由 `scan` 的 `pool` 配置控制；`nightly` 默认跑配置标的池（生产为全市场清单）。

### 7.4 多周期联立（已实现：`chanlun/multilevel.py`）

缠论级别联立的常规思路：**大级别定方向，小级别找买卖点**。

- 级别优先级：`10(日K) > 60m > 30m > 15m > 5m`；`analyze_level()` 对每个级别独立跑引擎并隔离异常（单级别坏数据不影响其他级别），分钟 bar 时间戳提升为完整 datetime 后供引擎使用。
- 冲突处理 `resolve_conflicts()`：①高周期趋势反向过滤——日/60m/30m 处于 `uptrend` 时的 `sell`、`downtrend` 时的 `buy` 置 `signal_status=filtered`（保留在完整 JSON/CSV，不进活跃台账）；`consolidation`/`unknown` 不过滤。②同代码同 `kind` 的跨级别信号聚类，最高优先级为 `primary`，其余写入 `confirmed_levels`。③失效判定：买点信号收盘价跌破该信号 bar 最低价、卖点涨破最高价时置 `invalidated`，附 `invalidated_reason`。
- 输出字段：`level`、`direction`、`trigger_time`（分钟为完整时间戳）、`price`、`signal_status`（`active`/`filtered`/`invalidated`）、`confirmed_levels`、`invalidated_reason`；经 `envelope_to_candidate()` 转为台账兼容对象。
- 分钟信号台账 ID 追加 `:<level>` 后缀（日/周/月保持旧格式），保证幂等且不与日线互相覆盖。
- 局限：当前“高周期趋势过滤”是规则化的方向门控，不是严格的多级别背驰共振；级别间时间对齐以信号 bar 时间戳为准，未做跨周期未来函数校验之外的额外对齐。

### 7.5 管理页面（已落地 Web 后台：鉴权、策略对比、报表归档、配置与导出）

已交付标准库 `http.server` 承载的 Web 后台（`src/chanlunascan/web/`），页面与 CLI 共用策略、持仓簿、回测与扫描内核：

- **鉴权**：`auth.py` 口令 PBKDF2 哈希 + 内存会话表；单管理员 Cookie 会话，30 分钟空闲超时；受保护接口未登录返回 401；`change_password` 校验旧密码后更新哈希。无多用户体系、无 HTTPS、无登录失败锁定。
- **K 线结构标注**：SVG 蜡烛图 + 量能副图，中枢矩形、笔折线、一 / 二类买卖点箭头与信号明细表。
- **策略对比与选优**：`strategy/profiles.py` 管理基线 + 5 套内置参数集；`backtest/compare.py` 逐 profile 跑离线回测，`score_strategy` 计算风险调整综合评分（收益 / 回撤为主，胜率与盈亏因子温和加成；成交笔数不足或缺收益返回 `None` 不参与排名），结果按评分排序、达标首项标注推荐；页面"采用为当前策略"把激活项落盘。`cli.run_scan` 解析激活 profile，将合并后的 screening / engine / backtest 覆盖进配置，报表写入 `strategy` 标识；调度线程、CLI 与手动触发共用该口径。区分引擎结构候选与策略入选榜单。
- **报表归档**：`report/archive.py` 按日期归档扫描产物，页面历史列表与明细查看。
- **配置页面**：`config_store.py` 白名单字段更新与落盘；标的池、筛选、引擎、回测、节假日、监听参数可在页面维护。
- **数据导出**：`export_data.py` 缓存记录 JSON / CSV 导出。
- **调度线程**：`scheduler.py` 进程内 daemon 线程，交易日到点触发扫描归档；非系统 cron。

默认绑定 `127.0.0.1`；远端访问需改 `web.host` 并置于可信内网 / 反向代理之后。服务不接交易通道、不下单。多周期级别联立已由 CLI 每晚任务落地（见 7.4），Web 页面的多级别视图、缩放平移仍为规划位；存储选型与代码 / 数据分离见第 11 节。

## 8. 调度方案

CLI 扫描命令本身不带定时实体；Web 服务在 `schedule.enabled` 为真时启动进程内后台线程（`web/scheduler.py`），
按交易日历与 `report_time` 触发一次本地扫描并归档；该线程不注册系统 cron / 计划任务，进程停机期间错过的交易日不补跑。

**每晚任务（推荐，外部调度平台触发 `nightly` CLI）**：调度表达式建议 `30 17 * * 1-5`（Asia/Shanghai，周一至周五；节假日由数据新鲜度与调度平台日历兜底），
实际执行命令与配置见 README「每晚定时扫描」。`nightly` 内置运行锁、指纹去重与失败隔离，重复触发不重复写台账 / 推送；
不接交易通道、不自动下单。分钟数据额度不足或无 5m 库时自动降级为日 K 模式并在产物中标注。
配置段 `schedule` 默认 `enabled=false`：

| 配置项 | 默认值 | 说明 |
| --- | --- | --- |
| `schedule.enabled` | `false` | 是否启用 Web 进程内调度线程；系统级 cron / 计划任务仍需用户确认后另行配置 |
| `schedule.trade_days` | `mon-fri` | 交易日口径（周一至周五；节假日休市由取数侧缓存反映） |
| `schedule.market_close_time` | `15:00` | A 股收盘时间；收盘结算后再取当日日 K |
| `schedule.data_ready_time` | `15:30` | 收盘数据结算完成、可取当日日 K 的时点 |
| `schedule.report_time` | `16:00` | 目标出报时间（文档方案：15:30 后取数，约 16:00 出日报；另有早间 08:30 出报的规划口径，需用户确认） |
| `holidays.dates` | `[]` | 节假日休市日期列表（`YYYY-MM-DD`）；由配置 / 日历导入，代码不内置未经公告核实的休市日 |
| `holidays.workdays` | `[]` | 调休补班工作日列表（周末但开市） |

- **休市不出报**：`data/calendar.py::is_trading_day` 判断当日是否交易日；非交易日（周末、节假日）不生成日报。
- **系统级兜底（未落地）**：进程内线程随服务退出而停止；如需服务停机后仍按时出报，确认需求后可在 Windows"任务计划程序"或 Linux / macOS crontab 中定时执行 `chanlunascan.cmd scan` / `chanlunascan.sh scan`。
- 调度触发前应由用户确认扫描频率、标的池、推送通道与报告留存策略；工具不自动推送，也不把报表发到外部渠道。

## 10. 策略抽象、持仓簿与模拟盘回测（已实现）

> 本节对应代码模块：`strategy/`、`portfolio/`、`backtest/`。策略、持仓簿与回测均为本地离线实现，
> 只产出技术候选与模拟记账，不连接交易账户，不产生真实委托、成交或撤单。

### 10.1 策略层 `strategy/`

- `base.py`：`Strategy` 协议——`name: str`；`select(results, screening, news_factors=None, news_weight=0.0) -> list[Candidate]`；`rank(candidates, max_results) -> list[Candidate]`。候选类型复用 `screening.scoring.Candidate`。
- `default.py`：`DefaultStrategy` 包装现有 `collect_candidates` 与 `rank_candidates`；模块级 `REGISTRY` 字典与 `get_strategy(name)`；策略名未注册时回退 `default` 并把说明追加到 `FALLBACK_NOTES`，不抛致命错误。
- `profiles.py`：参数集清单（内置基线 + 5 套差异化档）、激活项解析、基线深合并；`resolve_profile` 输出合并后的 screening / engine / backtest 段，供扫描与回测复用。
- 策略只负责候选收集与排序，不生成委托指令；新增策略在 `REGISTRY` 登记后由配置 `strategy.name` 切换；参数集差异由 `strategy.profiles` 表达，激活项由 `strategy.active` 指定。

### 10.2 持仓 / 关注簿 `portfolio/book.py`

- `PortfolioRecord` 数据类：`code`、`name`、`status`（`holding` / `watchlist` / `closed`）、`qty`、`cost`、`opened_dt`、`closed_dt`、`note`。
- `PortfolioBook(file_path)`：`load()` 在文件缺失或损坏时返回空簿；`save()` 写临时文件后 `os.replace` 原子覆盖；JSON 结构 `{"records": [...]}`。
- 写入：`add_holding(code, name, qty, cost, opened_dt)`、`add_watch(code, name)`、`close(code, closed_dt, exit_price=None)`；查询：`list_records(status)`、`holding_codes()`、`watch_codes()`、`closed_codes()`。
- 清仓记录保留在簿内；`include_closed=False` 时 `closed` 代码不计入计算池。

### 10.3 回测 `backtest/`

**数据流**

```
本地缓存行情记录（离线，不联网）
   │  slice_records：引擎调用前按 end_date 切片，date <= end_date，按日期升序
   ▼
逐交易日：先结算上一信号日待成交委托（fill_rule）
   │      当日切片（date <= 当日）跑分析器 → 策略 select / rank
   ▼
非持仓代码求买点候选；持仓代码求卖点候选；受现金 / 单票仓位 / 最大持仓数约束
   ▼
Broker 记账（现金、持仓、佣金、印花税、滑点）；每日记录净值曲线
   ▼
stats.compute_stats 汇总成交笔数、胜率、盈亏因子、最大回撤、总收益、期末净值
```

**默认参数与成交口径**（配置段 `backtest`）

| 项目 | 默认值 | 口径 |
| --- | --- | --- |
| `initial_cash` | `1000000.0` | 初始现金（元） |
| `commission_rate` | `0.0003` | 佣金费率，买卖双边收取 |
| `stamp_tax_rate` | `0.0005` | 印花税，仅卖出收取 |
| `slippage_rate` | `0.001` | 比例滑点：买入成交价上浮、卖出成交价下浮 |
| `max_position_per_stock` | `0.2` | 单票仓位占初始资金上限 |
| `max_holdings` | `10` | 最大同时持仓数量 |
| `fill_rule` | `next_open` | `next_open` 信号次日开盘成交；`next_close` 次日收盘成交 |
| `benchmark_code` | `null` | 对照基准代码（预留，本期不计算基准收益） |
| `starting_holding` | `[]` | 回测起始持仓种子（`code` / `qty` / `cost` / `opened_dt`） |

**引擎约束**

- 交易日取全部代码记录日期的并集，升序排列；当日只使用 `date <= 当日` 的记录，严禁引入未来数据。
- 买入候选来自非持仓代码；卖出候选来自持仓代码；委托在信号次日按 `fill_rule` 成交。
- `analyzer` 可注入调用；默认延迟导入缠论引擎，bars 经 `from_records` 装载。
- `BacktestResult` 含 `trades`、`equity_curve`、`stats`、`config` 摘要与 `errors` 列表。

### 10.4 回测边界

- 回测基于历史缓存与既定规则，属样本内历史验证，**不代表未来收益或胜率**。
- 模拟盘仅在本地记账，不连接真实证券账户，不产生真实委托、成交或撤单。
- 停牌、涨跌停、流动性不足等情形下的可成交性本期未建模；未建模前成交结果偏乐观。
- 佣金、印花税、滑点为默认假设，可在 `backtest` 配置调整；过户费、分红除权等未单独建模。

## 9. 退出码约定

| 退出码 | 含义 |
| --- | --- |
| `0` | 流水线完成（单只异常已记入报告异常区） |
| `2` | 使用 / 配置错误：配置文件缺失、配置校验失败、标的池为空 |
| `1` | 兜底致命运行错误 |

## 11. 存储与部署架构（现状 + 候选方案）

本节回答"数据是否入库、能否本机嵌入式、拉代码即可运行、是否需要 Web 后台、代码与数据如何分仓"。当前实现与候选方案分开陈述，避免把规划位误读为已交付。

### 11.1 现状（本期已实现）

- 运行期数据全部为本地文件，仅依赖 Python 标准库，无数据库服务进程：
  - 行情缓存：`data/cache.py::CacheStore`，每只标的一个 JSON，schema `{code, period, source, bars}`，按日期增量合并去重。
  - 持仓 / 关注簿：`portfolio/book.py::PortfolioBook`，单个 JSON，原子写（临时文件 + `os.replace`）。
  - 信号台账：`tracking/ledger.py`，本地 JSON 记录候选信号与事后了结。
  - 报表归档：`report/archive.py`，按日期子目录保存当日报告 JSON / Markdown / HTML；对比结果缓存 `compare.json`。
  - 用户配置：页面白名单字段更新后写回 `--config` 指定的用户 JSON；口令哈希存于配置 `web.auth`，不随页面下发。
- Web 后台为本地缓存 + 本地持仓簿 + 本地配置的前端入口，不引入数据库；页面产物与静态文件随源码进仓，运行期数据不进仓。
- 行情历史与运行期数据位于 `.scratch/` 或本机数据目录，已被 `.gitignore` 排除，不进入代码提交。
- 首次运行只需要 Python 运行环境；默认配置内置，数据目录在写入时按需创建。

### 11.2 嵌入式数据库候选：SQLite（推荐方向，未落地）

- 选型理由：标准库 `sqlite3` 自带、嵌入式单文件、无需安装或启动数据库服务、零第三方依赖，最契合"本机运行、拉代码即用、可整体备份迁移"的目标。
- 拟入库的表（候选 schema，本轮未建表）：
  - `bars`：行情 K 线（code、period、date、OHLC、volume、amount、turnover、avg_price、source），按 `(code, period, date)` 唯一。
  - `portfolio_records`：持仓 / 关注 / 已清仓记录与状态。
  - `ledger_records`：信号台账与了结结果。
  - `backtest_trades`、`backtest_equity`：回测成交流水与每日净值。
- 迁移路径：保留 JSON 作为导入 / 导出格式；先在存储层抽象读写接口，再把 CacheStore / PortfolioBook / Ledger 的底层从 JSON 切换到 SQLite，上层 CLI、策略、回测与报告接口不变。本轮未做该重构，以避免与当前 JSON 实现并行冲突。
- 备选：若后续需要多人协作或并发写入，再评估独立数据库；本机单机场景 SQLite 已足够。

### 11.3 代码仓与数据分离（推荐）

| 类别 | 是否进 git | 内容 |
| --- | --- | --- |
| 源码、schema、测试、默认配置、文档 | 是 | `src/`、`tests/`、`config/default_config.json`、`docs/` |
| 行情历史缓存、SQLite 数据文件、持仓簿、台账、回测产物 | 否 | 体积大、更新频繁，且持仓记录属个人信息；放本机数据目录并 gitignore |
| 跨机器迁移 | 备份机制 | 单个 `.db` 文件或 JSON 导出整体拷贝；如需多机同步，可另设私有数据仓，与代码仓分开 |

- 接口不再提供的历史数据：取数成功即落本地库 / 缓存，后续计算离线复用，不依赖每次实时联网（与第 2.1 节"缓存优先"口径一致）。

### 11.4 Web 管理后台（已落地：标准库极简版，单管理员鉴权）

- 分层：存储层（JSON；候选 SQLite 见 11.2）→ 策略、扫描、回测内核 → CLI 与 Web 两条入口；内核不依赖具体入口。
- 已覆盖：标的代码列表与周期切换、K 线图叠加中枢 / 笔 / 一 / 二类买卖点标注、信号明细、持仓 / 关注表单维护、回测绩效卡片、净值曲线与成交流水表；另加多策略 profile 离线对比、报表历史归档查看、参数配置页面、行情记录 JSON / CSV 导出、进程内定时扫描线程。
- 实现：`web/server.py`（标准库 `http.server` + JSON API）、`web/auth.py`（口令哈希与会话）、`web/config_store.py`（白名单配置更新与落盘）、`web/scheduler.py`（进程内调度线程）、`web/export_data.py`（导出）、`web/chart_data.py`（引擎结果 → 前端纯 dict）、`web/static/index.html`（单文件内联 CSS / 原生 JS / SVG，零外部依赖）。
- 边界：默认绑定 `127.0.0.1`；单管理员 Cookie 会话，无多用户体系、无 HTTPS、无登录失败锁定与会话超时、无页面改密入口；不接交易通道、不下单；节假日表单、多周期联立视图、图表缩放平移尚未在页面提供。
- 后续可选：若接受第三方依赖再引入轻量 Web 框架；当前极简版本满足单机单管理员查看。

### 11.5 待用户拍板的架构项

1. 存储是否采用 SQLite 嵌入式单文件；或维持 JSON 文件（当前为 JSON）。
2. 运行期数据文件是否允许进入代码仓（默认不建议：行情历史与持仓信息不入库）。
3. 远端访问形态：当前可改 `web.host` 监听网卡地址，但仅单管理员简易口令、无 HTTPS；是否接受内网直连，还是需要反向代理 + TLS、多用户认证，待确认。
4. 回测基准指数对照（`benchmark_code` 预留字段，本期未计算）。
5. 标的池扩展：当前连接器取不到成分清单；如需沪深 300 / 全 A，需用户提供代码清单文件。
6. 定时调度兜底：进程内线程随服务退出停止；是否需要系统级 cron / 任务计划程序补跑停机期间错过的交易日。
