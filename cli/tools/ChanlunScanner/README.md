# ChanlunScanner 缠论买卖点扫描工具

基于缠论引擎的技术分析候选信号扫描 CLI：读取本地缓存行情 → 引擎分析 → 评分排序 → 生成日报（Markdown / HTML / JSON）。

> **定位声明**：本工具输出的所有信号均为**技术分析候选**，不构成任何投资建议、买卖指令或收益承诺；工具**不提供、也不接入任何自动下单通道**。市场有风险，决策需谨慎。

> **总体目标对齐（2026-12-31 核验）**：九项目标完成度约 60%，逐项状态、真实库表行数、每日运行链路、策略/模拟盘/后台/迁移导出证据与下一步批次见 [`docs/DEV_STATUS.md`](docs/DEV_STATUS.md) §0；最近批次交付说明见 [`docs/strategy-backtest/DELIVERY_STATUS_20261231.md`](docs/strategy-backtest/DELIVERY_STATUS_20261231.md)。要点：日K 10,586,065 行（5,596 只，2022-06-08~2026-12-30）；模拟盘逐日状态机+15 张业务表；全市场流式约 316s；5m 分钟库为空（Wind 额度/导入未恢复），每日增量抓取在代理侧、仓库内不联网；生产模拟盘当前仅 strict-lab 一个策略版本，EMA/MACD 等主流策略在 `strategy_lab` 研究框架中，尚未接入 Web 建任务；个股适配推荐未实现。

## 1. 环境要求

- Python **3.11+**（开发与验证使用 3.12）
- 仅使用 Python **标准库**，无第三方依赖（不使用 pandas / numpy / yaml / requests）
- 测试框架：标准库 `unittest`；配置格式：JSON

## 2. 快速开始

### 2.1 直接运行（开发模式）

Linux / macOS：

```bash
./chanlunascan.sh list-pool
```

Windows（CMD）：

```bat
chanlunascan.cmd list-pool
```

### 2.2 安装为命令（可选）

```bash
python3 -m pip install .
chanlunascan list-pool
```

安装后入口脚本 `chanlunascan = chanlunascan.cli:main`。

### 2.3 常用命令

| 命令 | 作用 |
| --- | --- |
| `scan` | 读取标的池 → 读取缓存行情 → 引擎分析 → 评分排序 → 台账记录 / 了结 → 生成日报 |
| `report` | 基于最近缓存行情重新生成日报，不重新取数 |
| `list-pool` | 列出合并配置代码与外部清单后的标的池 |
| `ledger` | 查看跟踪台账：开放 / 已了结记录与汇总统计（历史统计不代表未来收益） |
| `portfolio` | 查看与维护持仓 / 关注簿：`list`（默认）、`add-hold`、`add-watch`、`close`（本地记账，不接交易通道） |
| `backtest` | 基于本地缓存行情运行离线模拟盘回测，输出回测 JSON 与 Markdown 摘要（不产生真实委托） |
| `nightly` | 每晚任务：数据更新检查 → 新鲜度/质量校验 → 日K扫描 → 5m 聚合 15/30/60m 与多级别联立 → 台账去重 → JSON/CSV/HTML 日报；重复运行不重复推送 |
| `aggregate-minutes` | 把本地 5m bar 聚合为 15m/30m/60m 并回写分钟库（`kline_min`） |
| `web` | 启动离线 Web 后台：登录鉴权、K 线结构标注、多策略模拟对比、报表历史、参数配置页面、原始数据导出；持仓关注维护与回测净值查看 |

全局参数（可放在子命令前后；`--code` 仅在 `scan` / `report` / `list-pool` 下可用）：

| 参数 | 说明 |
| --- | --- |
| `--config <path>` | 配置 JSON 路径；缺省使用内置默认配置 |
| `--period <10\|11\|12>` | 周期：10 日K / 11 周K / 12 月K，覆盖配置 |
| `--code <code>` | 追加扫描代码，可重复传入 |
| `--out-dir <dir>` | 报告输出目录，覆盖配置 `report.out_dir` |
| `--no-html` | 不生成 HTML 报告 |
| `--no-tracking` | 本次扫描跳过台账记录与了结（`scan` 可用） |

`ledger` 子命令参数：`--status open|closed|all`（默认 `all`）、`--ledger-code <code>`（按代码过滤）。

`portfolio` 子命令参数：`--code`、`--name`、`--qty`、`--cost`、`--date`、`--price`；`backtest` 子命令参数：`--begin`、`--end`、`--out-dir`。

示例：

```bash
./chanlunascan.sh scan --config config/default_config.json --period 10
./chanlunascan.sh report --out-dir ./reports --no-html
./chanlunascan.sh list-pool --code 600000.SH --code 000001.SZ
./chanlunascan.sh ledger --status open
./chanlunascan.sh portfolio add-hold --code 600519.SH --name 茅台 --qty 100 --cost 1680.0 --date 2025-01-06
./chanlunascan.sh backtest --begin 2025-01-06 --end 2025-12-31 --out-dir ./backtest-out
./chanlunascan.sh web --host 127.0.0.1 --port 8765
```

### 2.3.1 每晚定时扫描（`nightly`）

`nightly` 面向外部定时调度（cron / 调度平台），一次运行完成：数据更新命令（可选）→ 数据新鲜度校验 → 日 K 全市场扫描 → 分钟级别（默认 `5m/15m/30m/60m`，由 5m 本地聚合）多级别联立 → 台账幂等写入 → 按日期归档 `nightly_YYYY-MM-DD.{json,csv,html}`，配置了 webhook 时仅推送当日新指纹。**只做本地计算与通知，不连接交易通道、不自动下单，信号均为技术候选。**

```bash
# 手动跑一次（配置示例见 config/nightly.example.json）
PYTHONPATH=src python3 -m chanlunascan.cli nightly --config config/nightly.json
# 只计算、写产物，不写台账、不推送
PYTHONPATH=src python3 -m chanlunascan.cli nightly --config config/nightly.json --dry-run
# 5m 原始数据导入后，手动补聚合（通常 nightly 会自动聚合）
PYTHONPATH=src python3 -m chanlunascan.cli aggregate-minutes --db data_archive/db/minute.sqlite --since 2026-12-01
```

分钟数据口径与降级：

- A 股连续竞价时段为 09:30–11:30、13:00–15:00；聚合按“距所属时段开盘分钟数”分桶，**午休两端不会合并到同一根 K 线**，缺失 bar 不补造。
- 原始 5m 与聚合结果落 `kline_min` 表（主键 `(wind_code, freq, ts, source)`，重复导入幂等）；质量校验统计坏 OHLC、重复时间戳、非交易时段、按日缺失槽位。
- 无头环境本身不调用 Wind MCP；当分钟额度不足或 `kline_min` 无 5m 数据时，`nightly` 会在产物中明确标注“分钟数据不可用/未更新”，**日 K 扫描与日报照常**，不会编造分钟行情。配额恢复后由代理侧把 Wind `period=3` 的 5m 导出 JSON，经 `MinuteStore.ingest_wind_records` 导入即可。
- 多级别冲突规则：优先级 日K > 60m > 30m > 15m > 5m；高一级别上行趋势中的反向卖点、下行趋势中的反向买点标记为 `filtered`（保留在完整 JSON/CSV，不进活跃台账）；同代码同类别跨级别信号聚类，最高优先级为主信号，其余写入 `confirmed_levels`。失效条件为收盘价越过信号 K 线极值（买点看最低价、卖点看最高价），标记 `invalidated`。
- 台账分钟信号 ID 带级别后缀（如 `600000.SH+buy1+2026-12-30T10:00:00:5m`），日/周/月线保持历史 ID 不变；同一交易日重复运行不会重复写台账或重复推送。

调度：示例配置 `nightly.run_time` 默认 `17:30`（A 股交易日收盘且日 K 导出后），外部 cron 建议 `30 17 * * 1-5`（任务内部仍按数据新鲜度/交易日自行判断）。本仓库不注册系统 cron；调度平台触发时执行上述命令即可。

### 2.4 Web 后台（离线可视化 + 鉴权 + 策略对比）

`web` 子命令启动标准库 `http.server` 承载的页面，单文件内联 CSS / 原生 JS / SVG，**无外部 CDN、字体或图表库**，离线可用：

- **登录鉴权**：管理员账号由配置 `web.admin_user`（默认 `admin`）指定；首次启动若 `web.auth` 为空，系统生成随机初始密码并打印在控制台（仅本次显示）；会话以 Cookie 维持，受保护接口未登录返回 401。页面提供修改密码表单（校验旧密码）；会话有 30 分钟空闲超时，超时后需重新登录。仍无登录失败锁定、无多用户体系。
- **K 线结构标注**：蜡烛图 + 成交量副图；中枢半透明矩形；笔折线；一类 / 二类买点向上箭头、一类 / 二类卖点向下箭头；信号表列出类别、方向、日期、价格、强度与说明。周期可切换日 K（10）/ 周 K（11）/ 月 K（12）。
- **策略对比与选优**：内置基线 `default` 与 5 套差异化参数集（稳健型、均衡型、进取型、买点优先、低回撤），每套覆盖筛选阈值、类别开关、权重与回测仓位 / 持仓上限；`strategy.profiles` 也可追加自定义参数集。页面并列展示成交数、胜率、盈亏因子、最大回撤、总收益、期末净值与风险调整综合评分；评分达标者标注"推荐"，选中后查看净值曲线与成交流水。点击"采用为当前策略"即把该 profile 设为激活项并落盘；此后每日扫描（调度线程 / CLI / 手动触发）都按激活策略的参数产出报表，报表标注当前策略名称与说明。榜单候选由缠论引擎结构信号经策略筛选排序得到，页面区分"引擎结构候选"与"策略入选榜单"。
- **报表历史**：每次扫描产物按日期归档到 `report.out_dir/history/<日期>/`；页面列表展示买 / 卖 / 观察 / 异常计数，点击查看当日候选明细。
- **参数配置页面**：标的池、周期、回看天数、引擎参数、筛选阈值与开关、权重、回测参数、节假日日期、监听地址端口与管理员账号均可在页面修改；白名单内字段写回运行期配置，指定 `--config` 时同步落盘用户 JSON。
- **数据导出**：按代码与周期导出本地缓存记录为 JSON 或 CSV（列：date, dt, open, high, low, close, volume, amount, turnover, avg_price）。
- **持仓 / 关注维护**：页面表单新增持仓、加入关注、清仓；与 CLI `portfolio` 命令读写同一本地持仓簿 JSON。
- **后台调度**：`schedule.enabled` 为真时，服务进程内启动后台线程，在交易日 `schedule.report_time` 之后触发一次本地扫描并归档；线程不注册系统 cron / 计划任务，进程停机期间错过的交易日不补跑。

**访问边界**：默认绑定 `127.0.0.1`；如需远端访问，把 `web.host` 改为网卡地址并置于可信内网或反向代理之后。认证为单管理员简易口令校验，无多用户体系、无 HTTPS；不要在不可信网络暴露端口。服务不接交易通道、不下单；图表信号与中枢为技术候选结构，不构成投资建议。

页面从 `data.cache_dir` 读取本地缓存行情；缓存缺失的代码在列表中 `has_data` 为 false，图上返回空结构并标注"缓存中无行情记录"。离线演示可将 `data.provider` 设为 `sample` 使用合成序列。

## 3. 目录结构

```
ChanlunScanner/
├── pyproject.toml                 # 打包配置（setuptools，src 布局，零依赖）
├── chanlunascan.cmd               # Windows 开发入口（%~dp0 相对定位）
├── chanlunascan.sh               # bash 开发入口
├── web_manifest.json              # 工具清单（schema_version 1）
├── config/
│   └── default_config.json        # 默认配置（JSON，说明见 _note 键）
├── samples/
│   ├── demo_pool.txt              # 演示标的池清单
│   └── demo_bars.json             # 演示缓存行情（缓存 schema）
├── src/chanlunascan/
│   ├── __init__.py                # 版本元信息
│   ├── cli.py                     # argparse 入口与流水线编排
│   ├── config.py                  # 默认配置 / 加载 / 校验 / 占位符解析
│   ├── data/
│   │   ├── base.py                 # Provider 抽象基类
│   │   ├── cache.py                # 缓存 JSON 读写、增量合并去重
│   │   ├── sample_provider.py      # 确定性合成序列（演示 / 测试）
│   │   └── wind_export.py          # Wind 导出缓存读取 Provider
│   ├── screening/
│   │   ├── pool.py                 # 标的池合并去重
│   │   └── scoring.py              # 信号评分、过滤、排序（纯函数）
│   ├── strategy/
│   │   ├── base.py                # Strategy 协议：select 收集候选 / rank 截断榜单
│   │   ├── default.py             # 默认策略包装 scoring；注册表与未知名回退
│   │   └── profiles.py            # 策略参数集清单、激活项解析与基线深合并
│   ├── portfolio/
│   │   └── book.py                # 持仓 / 关注簿 JSON 持久化（本地记账，不接交易通道）
│   ├── backtest/
│   │   ├── stats.py               # 胜率 / 盈亏因子 / 最大回撤 / 总收益纯函数统计
│   │   ├── engine.py              # Broker 模拟记账 + run_backtest 离线回测编排
│   │   └── compare.py              # 多策略 profile 离线回测对比与精简绩效表
│   ├── tracking/
│   │   └── ledger.py               # 候选信号台账：去重记录、了结、汇总
│   ├── news/
│   │   ├── base.py                 # NewsProvider 抽象基类
│   │   ├── context.py              # 标签因子映射、均值聚合（不做 NLP/LLM）
│   │   └── wind_export.py          # 新闻导出缓存读取 Provider
│   ├── report/
│   │   ├── report.py               # 日报数据结构 + Markdown 渲染
│   │   ├── backtest_report.py      # 回测结果 Markdown 摘要
│   │   ├── html_report.py          # 单文件离线 HTML 报告
│   │   └── archive.py              # 报表按日期归档、历史列表计数与取回
│   ├── web/
│   │   ├── auth.py                 # 口令哈希、会话表与首次凭据生成
│   │   ├── config_store.py         # 白名单配置更新、对外快照与用户配置落盘
│   │   ├── chart_data.py           # 引擎结果 → 前端图表 dict（纯函数，不含数组下标）
│   │   ├── server.py               # 标准库 http.server 后端与 JSON API
│   │   ├── scheduler.py            # 进程内交易日定时扫描线程（非系统 cron）
│   │   ├── export_data.py          # 缓存记录 JSON / CSV 导出
│   │   └── static/index.html       # 单文件内联 CSS / JS / SVG 可视化页面
│   ├── notify/
│   │   └── push.py                 # 文件落盘；webhook 占位；无下单通道
│   └── chanlun/                    # 缠论引擎包（结构计算 + 信号识别）
├── tests/                          # unittest；流水线测试 + tests/chanlun 引擎测试
└── docs/
    ├── DEV_STATUS.md               # 当前开发口径、功能地图、开源借鉴与下一步（§0 总体目标对齐盘点）
    ├── CHANLUN_RULES.md            # 缠论规则口径、参数表与流派差异说明
    └── RISK_AND_LIMITS.md          # 风险与边界说明
```

> 2026-12 新增包（上图未展开）：`paper_trading/`（模拟盘服务、逐日状态机、流式读取、HTTP API、报表）、`nightly/`（flock 锁/心跳/僵尸接管/运行台账）、`ops/backup.py`（SQLite 在线备份+manifest）、`data/`（coverage 质量、minute_store/minutes 分钟聚合、universe_snapshot 宇宙快照、higher_export 周月聚合、ingest_pipeline 入库编排）、`notify/`（manifest/webhook）、`strategy_lab/`（严格事件驱动回测引擎、5 个主流策略研究注册表、缠论因果确认）；业务库 DDL 在 `schema/migrations/paper_trading_schema.sql`，行情库建库/入库/归档脚本在 `data_archive/scripts/`。

## 4. 数据源边界（重要）

### 4.1 CLI 不直连网络 / MCP

- 本 CLI **不调用** Wind MCP 工具，**不发起任何网络请求**，也不保存账号、密钥、token 等敏感信息。
- 行情数据由**代理侧**通过 Wind MCP 工具 `mcp__wind_alice__get_stock_kline` 导出为本地缓存 JSON，CLI 只读取该缓存。

### 4.2 新闻缓存边界

- 新闻背景同样由代理侧导出为本地缓存 JSON（`news.cache_dir`），对应 Wind MCP 工具 `mcp__wind_alice__get_financial_news`（入参为自然语言问句 + 时间范围）；CLI 不调用该 MCP、不联网抓取新闻。
- 缓存条目标签 `label`（positive / neutral / negative）必须由导出侧给出；CLI 只做映射与均值聚合，不生成情绪判断。

### 4.3 MCP 参数与缓存字段映射

| MCP 参数 | 含义 | 缓存 / CLI 对应 |
| --- | --- | --- |
| `windcode` | 证券代码 | `code`（如 `600000.SH`） |
| `begin_date` / `end_date` | 日期窗口 | 记录 `date` / `dt` 字段 |
| `period` | `10` 日K / `11` 周K / `12` 月K | `period` |
| `aftype=0` | 前复权 | 导出时价格已按前复权处理 |
| `issusp` | 是否剔除停牌 | 由导出侧决定，缓存反映导出结果 |

返回列到缓存记录字段的映射（实测返回值均为字符串，导出侧需转数值；`TIME` 取日期部分）：

| Wind 返回列 | 含义 | 缓存记录键 |
| --- | --- | --- |
| `TIME` | 交易时间（ISO 带时区） | `date` / `dt` |
| `OPEN` | 开盘价 | `open` |
| `MATCH` | 收盘价 | `close` |
| `HIGH` | 最高价 | `high` |
| `LOW` | 最低价 | `low` |
| `VOLUME` | 成交量（股） | `volume` |
| `TURNOVER` | 成交额（元） | `amount` |
| `CHANGEHANDRATE` | 换手率 | `turnover` |
| `AVPRICE` | 成交均价 | `avg_price`（可选，当前未使用） |

缓存文件 schema 见 `src/chanlunascan/data/cache.py`：

```json
{
  "code": "600000.SH",
  "period": "10",
  "source": "wind_export",
  "bars": [{ "date": "...", "open": 0, "high": 0, "low": 0, "close": 0, "volume": 0, "amount": 0, "turnover": 0 }]
}
```

## 5. 需要用户自行补充的内容

1. **标的池**：默认已内置 2026-12-29 验证的 50 只流动性标的（清单见 `config/pool.txt`，与 `pool.codes` 一致，测试会校验两者不漂移）；如需更换，可在配置 `pool.codes` 填写代码，或在 `pool.external_list_file` 指向清单文件（每行一个代码，可附名称，`#` 开头为注释）。
2. **每日行情导出/入库**：CLI 本身不联网、不直连 Wind MCP。当前主口径是代理侧按交易日调用 Wind MCP 导出后，经 `data_archive/scripts/ingest_wind_export.py`（或 `wind_fetch_helper.py` 断点续传暂存）写入只读 SQLite 行情库 `kline_agg`（配置 `data.sqlite_path`）；旧的缓存 JSON 目录（`data.cache_dir`）仍被兼容读取。离线演示可将 `data.provider` 设为 `sample` 使用合成序列。Wind 额度/分钟数据状态由 `data-quality` 与 `wind_fetch_state.json` 报告，失败不补造行情。
3. **规则参数**：`engine.*` 结构参数与 `screening.*` 评分阈值可在配置中调整；规则口径与流派差异见 `docs/CHANLUN_RULES.md`。

## 6. 配置说明

默认配置见 `config/default_config.json`。关键项：

- `pool.codes` / `pool.external_list_file`：标的池。
- `period`：周期标识；`history_days`：回看历史天数。
- `engine.*`：传递给引擎的结构参数。
- `screening.min_strength`：强度下限；`max_results`：主榜单上限；`enable_buy1/buy2/sell1/sell2`：类别开关；`weights`：类别权重。
- `report.out_dir`：报告目录；`include_html`：是否生成 HTML。
- `notify.mode`：`file`（默认本地落盘）或 `webhook`（仅占位，需配置 `webhook_url`，默认关闭）。
- `data.cache_dir`：缓存目录；`data.provider`：`wind_export`（默认）或 `sample`（合成演示）。
- `tracking.enabled`：是否写入 / 更新台账；`tracking.ledger_file`：台账 JSON 路径（目录自动创建，损坏文件回退空台账）。
- `strategy.name`：注册表策略实例名（默认 `default`）；`strategy.active`：当前选中的 profile id（每日扫描按该 profile 的覆盖参数执行）；`strategy.profiles`：策略参数集列表（每项含 `id`、`name`、`description` 与 `screening` / `engine` / `backtest` 覆盖段）；内置 5 套，可追加自定义。对比按风险调整综合评分排序，成交笔数不足或缺收益的策略不参与排名推荐。
- `news.enabled`：是否读取新闻背景（默认关闭）；`news.weight`：新闻因子权重（默认 `0.0`，不影响技术评分）；`news.cache_dir`：新闻缓存目录；`news.provider`：`wind_export`。新闻标签只能来自外部导出文件，CLI 内不做 NLP / LLM 打分。
- `schedule.enabled`：调度开关（默认 `false`）；为真时 Web 服务进程内启动后台线程，在交易日 `report_time` 后触发一次扫描归档；不注册系统 cron / 计划任务，停机期间错过的交易日不补跑。`schedule.trade_days`：交易日口径；`schedule.market_close_time` / `data_ready_time` / `report_time`：收盘、可取数、出报时点（HH:MM）。
- `web.host` / `web.port`：监听地址与端口（默认 `127.0.0.1` / `8765`）；`web.admin_user`：管理员账号（默认 `admin`）；`web.auth`：口令哈希与盐值（首次启动自动生成，不在页面回显）。

路径占位符：`%LOCALAPPDATA%`、`%APPDATA%`；非 Windows 分别映射到 `~/.local/share/ChanlunScanner` 与 `~/.config/ChanlunScanner`。

## 7. 调度现状

**平台定时任务已在跑（2026-12-31 核验，Active）**：

- `30 17 * * 1-5`（Asia/Shanghai）：工作日 17:30 触发 `nightly` 扫描，2026-12-31 17:31:45 实际执行成功；任务只做本地计算/报告，不自动交易。任务定义在外部调度平台（cron_job `19385708672770`），**本仓库仍不注册系统 cron/Windows 计划任务**；cron 条目示例：`30 17 * * 1-5` 调用 `chanlunascan.sh nightly --config config/nightly.json`。
- 一次性探测任务（`19416119074306`，2027-01-01 08:30）：Wind 配额恢复探测与续拉。

注意：17:30 任务只执行“读本地库→质量校验→扫描/聚合/报告”，**不负责联网拉取日K**；Wind 增量导出与入库由代理侧按 `data_archive/scripts/wind_fetch_helper.py`、`ingest_wind_export.py` 完成，`nightly.fetch_command` 默认空（无头环境不直连 Wind MCP）。数据滞后/配额不足时质量报告标 `partial` 并在产物中说明，不补造行情。

进程内调度线程（`schedule.enabled=true` 时随 `web` 启动）仍是可选的兜底方案，不注册系统级任务；进程停机期间错过的交易日不补跑。推送当前为本地文件 manifest（`notify/manifest.py`）；配置 webhook 后启用有限重试与指纹幂等（`notify/webhook.py`），IM/附件渠道尚未接入。当前开发进度与下一步见 `docs/DEV_STATUS.md`（§0 为总体目标对齐矩阵）；风险边界见 `docs/RISK_AND_LIMITS.md`。

## 8. 测试

在仓库根目录执行（2026-12-31 实测 `418 passed in 45.48s`）：

```bash
PYTHONPATH=src:tests python3 -m pytest -q
# 或旧 unittest 入口：
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

流水线测试通过注入假 analyzer、假 Provider 与假新闻 Provider 解耦引擎，不依赖引擎内部实现。
