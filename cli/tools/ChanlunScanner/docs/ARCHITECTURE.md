# 架构说明（ARCHITECTURE）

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
│  台账层  tracking/ledger.py                                    │
│   候选去重写入 open；buy 被 sell 了结、sell 被 buy 了结；汇总统计 │
│   仅复盘参考；不回写评分；不提供下单 / 平仓动作                 │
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

### 7.2 计算池构成（持仓簿 / 关注簿为规划位）

| 来源 | 状态 | 是否纳入计算池 | 说明 |
| --- | --- | --- | --- |
| 基础流动池（内置 50 只，可换沪深 300 / 自定义清单） | 已实现 | 是 | 配置 `pool.codes` + `pool.external_list_file` |
| 关注簿 watchlist（用户手动加入） | 规划位 | 是，持续纳入 | 手动加入的代码每个扫描周期都参与计算 |
| 持仓簿 portfolio · `holding`（持仓中） | 规划位 | 是 | 用户手动录入的建仓记录；持仓股每日给信号 |
| 持仓簿 portfolio · `closed`（已清仓） | 规划位 | 默认否 | 清仓代码退出取数与计算，仅保留台账历史供复盘；是否纳入复盘由配置开关控制 |

计算池目标口径：`基础池 ∪ 关注簿 ∪ 持仓中(holding)代码`，并按配置排除已清仓(closed)代码。
现有 `tracking/ledger.py` 是**信号复盘台账**（记录候选信号及其了结结果），不等同于用户真实持仓簿；持仓簿需另行记录建仓日期、价格、数量（可选）、状态与平仓记录，且不提供下单、委托或自动调仓动作。

### 7.3 定期全量刷新（规划位，定时实体未创建）

- 低频（如每周）：拉取全量行情写入缓存 → 重算全池 → 更新重点关注名单。
- 高频（每交易日）：仅计算关注簿 + 持仓中代码，降低取数与计算量。
- 调度频率、标的池、推送通道与留存策略需用户确认后配置；CLI 本身不注册 cron / 计划任务（见第 8 节）。

### 7.4 多周期联立的判断思路（理论口径，代码未实现）

缠论级别联立的常规思路：**大级别定方向，小级别找买卖点**。

- 大级别（如周 / 月线）趋势向上，小级别（日 / 30min / 15min）回调企稳出现买点 → 多头共振倾向。
- 大级别向上而小级别出现卖点，多属小级别回调或短期背离，应等待结构确认，而非直接判空；反向同理。
- 级别之间信号时间、价位需要对齐后再比较；当前代码未做周期间对齐，日报结论仅反映单一周期内的技术候选。

### 7.5 管理页面（规划位）

本期交付为 CLI + 离线 HTML 日报；持仓 / 关注的录入界面与持仓看板属于后续独立前端，基于日报 JSON 渲染。本期不含 Web 服务、窗体或在线托管。

## 8. 调度方案（仅文档说明，未创建任务）

本工具不带入任何定时任务实体；配置段 `schedule` 仅记录方案默认值，`enabled` 恒为 `false`，
CLI 读取它但不据此注册任何计划任务：

| 配置项 | 默认值 | 说明 |
| --- | --- | --- |
| `schedule.enabled` | `false` | 是否启用调度；CLI 自身不创建 cron / 计划任务，需用户确认后另行配置 |
| `schedule.trade_days` | `mon-fri` | 交易日口径（周一至周五；节假日休市由取数侧缓存反映） |
| `schedule.market_close_time` | `15:00` | A 股收盘时间；收盘结算后再取当日日 K |
| `schedule.data_ready_time` | `15:30` | 收盘数据结算完成、可取当日日 K 的时点 |
| `schedule.report_time` | `16:00` | 目标出报时间（文档方案：15:30 后取数，约 16:00 出日报） |

- **Windows**：确认需求后，可在"任务计划程序"中新建任务，定时执行 `chanlunascan.cmd scan`。
- **Linux / macOS**：确认需求后，可在 crontab 中添加条目，定时执行 `chanlunascan.sh scan`。
- 调度触发前应由用户确认扫描频率、标的池、推送通道与报告留存策略；工具本身不注册、不启用计划任务，也不自动推送。

## 9. 退出码约定

| 退出码 | 含义 |
| --- | --- |
| `0` | 流水线完成（单只异常已记入报告异常区） |
| `2` | 使用 / 配置错误：配置文件缺失、配置校验失败、标的池为空 |
| `1` | 兜底致命运行错误 |
