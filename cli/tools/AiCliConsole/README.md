# AI CLI 控制台（`aicli`）

纯 Python 3.13 标准库实现的统一命令行控制台，用于管理 **Claude Code**、**Codex** 与 **Kimi Code** 的模型预设、DPAPI 加密密钥、防误扣费护栏、端点探活、本地 token 用量账本与离线 HTML 报告。

- **零第三方 pip 依赖**（仅用 `tomllib`、`sqlite3`、`ctypes`、`urllib.request`、`difflib` 等标准库）。
- **与旧切换脚本双轨并存**：不修改、不删除 `switch_cc_model.ps1` / `switch_codex_model.ps1` / `switch_kimi_model.bat`。
- **密钥与隐私边界**：终端、diff 预览、日志、报告与测试夹具中永不输出明文 API Key（统一掩码仅保留末 4 位）；用量解析只提取时间、会话、项目 cwd、模型与 token 计数，绝不读取/存储提示词或回复正文。

## 快速开始

在 `C:\1A.Work\Tool.Code\WadeToolbox\cli\tools\AiCliConsole` 下直接运行 `.\aicli.cmd`（也可将该目录加入用户 `PATH`）：

```powershell
# 查看三个 CLI 当前状态（密钥仅显示末 4 位）
.\aicli.cmd status

# 列出并校验所有提供方与预设（含防误扣费与 1M 上下文护栏）
.\aicli.cmd providers --check

# 健康体检（配置可解析性、护栏、与旧脚本模型清单差异、备份与日志目录）
.\aicli.cmd doctor

# 增量解析本地日志并汇总 token 用量
.\aicli.cmd usage --by tool
.\aicli.cmd usage --by model --from 2026-12-01 --to 2026-12-31
.\aicli.cmd usage --by project
.\aicli.cmd usage --by day

# 生成自包含离线 HTML 报告（不联网、不含密钥与对话内容）
.\aicli.cmd report --no-open

# 导出用量明细 / 汇总 CSV（UTF-8 BOM，写入 reports 目录）
.\aicli.cmd export usage --json
.\aicli.cmd export usage --by model --from 2026-12-01 --to 2026-12-31

# 拉取各提供方 /models 与本地预设目录比对（下线/改名/新增）
.\aicli.cmd models-sync --json

# 凭据到期登记（仅元数据）与提醒
.\aicli.cmd creds-health list
.\aicli.cmd creds-health add --id carlsberg-ado --kind ado_pat --expires 2027-01-15 --label "嘉士伯 ADO PAT"
```

## 安全切换与回滚

预设是唯一写入对象，不支持零散改单个字段。

```powershell
# 1. 预览脱敏 unified diff（默认不写入）
.\aicli.cmd use claude ds-pro-1m --dry-run
.\aicli.cmd use codex volc-ds-v4-flash --dry-run
.\aicli.cmd use kimi volc-glm-5.3 --dry-run

# 2. 确认落盘（自动备份 -> 原子替换 -> 回读校验 -> 失败自动回滚）
.\aicli.cmd use claude ds-pro-1m --yes

# 若期间配置被旧脚本或手动编辑过，需先看差异再显式加 --force
.\aicli.cmd use claude ds-pro-1m --yes --force

# 3. 查看备份并回滚（回滚前会再次备份当前状态）
.\aicli.cmd restore claude --list
.\aicli.cmd restore claude --dry-run
.\aicli.cmd restore claude --yes
# 若当前配置相对上次写入已被外部修改，restore 同样要求先看差异再加 --force
.\aicli.cmd restore claude --yes --force
```

- **写入与回滚细节**：Claude 切换到无 effort 的预设会清理残留 `CLAUDE_CODE_EFFORT_LEVEL`，并保留原 `settings.json` 顶层键顺序与 `env` 位置；Codex/Kimi 的 `verify` 会核对 `base_url`、`api_key`、`thinking` 与其它无关表/提供方是否被误改；Kimi 遇到已有空 `api_key = ""` 且无可用密钥时直接拒绝写入。
- 回滚会自动保护“正在还原的那份备份”不被 20 份保留策略清掉；`rolled_back` 反映真实还原结果；state/history 写入失败不会吞掉，会在结果 `errors` 与消息中提示。
- `config.toml` 损坏（TOML 语法错误）时所有命令统一中文报错并以退出码 2 结束（`--json` 时输出 `{"ok": false, "error": ...}`）。

## DPAPI 密钥管理

密钥仅以 Windows DPAPI（当前用户范围，`CRYPTPROTECT_UI_FORBIDDEN`）加密存储于 `%APPDATA%\AiCliConsole\secrets.dat`。

```powershell
# 预览并导入现有 CLI 配置中的密钥到 DPAPI
.\aicli.cmd secrets import --dry-run
.\aicli.cmd secrets import --yes

# 交互式录入（输入不回显，不接受明文命令行参数）
.\aicli.cmd secrets set volc_ark
.\aicli.cmd secrets set deepseek_native --from-env DEEPSEEK_API_KEY   # 读取后自动 strip 首尾空白
.\aicli.cmd secrets delete volc_ark --yes

# 列出名称与掩码（末 4 位）
.\aicli.cmd secrets list
.\aicli.cmd secrets set volc_ark --from-env ARK_API_KEY --json
.\aicli.cmd secrets delete volc_ark --yes --json
```

> `secrets list/import/set/delete` 在 `--json` 模式下成功与失败（含 `SecretsError`）都输出 JSON 对象。

## 端点探活

`aicli test` 只发送 `GET /models` 检查连通性、鉴权与模型是否存在，绝不发送对话内容，也不打印响应体。

- Claude 探测同时携带 Anthropic 原生 `x-api-key` + `anthropic-version: 2023-06-01`（并保留 `Authorization: Bearer` 兼容 DeepSeek/火山 Anthropic 网关）；Codex/Kimi 使用 `Authorization: Bearer`。
- 响应读取限制 1,000,000 字节；`HTTPError` 句柄用完即关闭；默认跟随重定向时拒绝 HTTPS→HTTP 降级（避免凭据明文外泄）。
- `/models` 返回 404 时兜底对 `base_url` 发一次 `GET` 判可达（不发送对话、不算 token 费用），结论中注明“模型列表未核验”；兜底返回 401/403 仍判鉴权失败。
- 官方默认配置（`base_url` 为空，如 Claude `official`）视为“跳过探活”，`aicli test` 退出码为 0。

```powershell
.\aicli.cmd test
.\aicli.cmd test claude
```

## 价格表与估算口径

默认不预填猜测单价；未配置单价的模型只展示 token 并标注 `未配置价格`。

```powershell
.\aicli.cmd price list
.\aicli.cmd price set deepseek-flash --input 2.0 --output 3.0 --cache-read 0.5 --cache-write 0.0
.\aicli.cmd price remove deepseek-flash
.\aicli.cmd price set deepseek-flash --input 2.0 --output 3.0 --json
.\aicli.cmd price remove deepseek-flash --json
```

- 单价校验只接受 **>= 0 的有限数字**：`NaN` / `Inf` / 负数直接报错；手工编辑坏的 TOML 价格表（含 `nan`/`inf`/负数）加载时跳过该模型，不污染估算与报告 JSON（报告内嵌 JSON 强制 `allow_nan=False`，并转义 `<`、`<!--`、`\u2028/\u2029`）。
- 编辑价格表保留原 `config.toml` 的换行风格（CRLF/LF）与 BOM。
- `--from/--to` 必须为有效的 `YYYY-MM-DD` 且 `--from <= --to`，非法值报错退出码 2（不再静默返回 0 行）。

**Token 统计口径**：
- Claude Code：`input_tokens` 为非缓存输入，`cache_read_input_tokens` / `cache_creation_input_tokens` 分列，按 `(tool, session_id, message.id)` 去重；会话 `cwd` 跨行继承（后续 assistant 行缺 `cwd` 时沿用最近一次 `cwd`）。
- Codex：OpenAI 协议的 `input_tokens` 包含 `cached_input_tokens`，入库时已扣除 `cached_input_tokens`，避免与缓存读重复计数；先校验时间戳再更新 `last_total_sig`，`event_id` 仅由累计 `total_token_usage` 快照组成（不含时间戳），重复快照跨重扫也能去重。
- Kimi Code：读取 `wire.jsonl` 的 `usage.record`（`inputOther` / `output` / `inputCacheRead` / `inputCacheCreation`），仅从 `state.json` 读取 `id` 与 `cwd`；`event_id` 由内容（agent/time/scope/model/token 计数）组成而非字节偏移，日志重写/平移不丢去重。**`usageScope` 口径**：对 188 个真实会话日志核实，`turn` 与 `session` 记录都是单次 API 调用的用量（`session` 记录数值为单次调用量级，并非会话累计值），因此两类记录**都计入并求和**。
- 三个解析器对日志末行无换行符的处理：若末行已是完整 JSON 则立即接收并把偏移推进到 EOF（不重复读）；若为半截 JSON 则保留偏移待下次增量补齐。
- 修改 `[projects]` 前缀映射后，下次 `sync` 会重算缓存事件的 `project` 列（无需重建库）。
- 成本为本地估算值，不代表服务商真实账单（Coding Plan 包月额度、阶梯折扣或调价请以官方账单为准）。

## 用量 CSV 导出（F-11）

`aicli export usage` 把 SQLite 缓存导出为带 UTF-8 BOM 的 CSV，默认写入 `reports\usage-detail-<时间戳>.csv`（`--out` 可指定其它路径），写临时文件后原子替换。

- `--by detail`（默认）：逐事件明细，含工具、本地日期、UTC 时间、项目、模型、会话/事件 ID、cwd、四类 token、合计、按价格表估算的成本与 `cost_status`；`--from/--to/--tool` 过滤。
- `--by day|tool|model|project`：按维度汇总（事件数、四类 token、命中率、成本、未配价模型），复用 `usage` 的统计口径。
- 文本单元格以 `= + - @` 开头时自动加前导 `'` 防止 Excel 公式注入；数字列保持数值类型；未配价模型成本列留空并标注 `未配置价格`。
- `--no-sync` 跳过日志增量扫描；`--json` 输出 `{"ok": true, "path": ..., "rows": ..., "columns": [...]}`。

## 模型目录比对（F-12）

`aicli models-sync` 对有 `models_url` 的提供方发 `GET /models`（不发送对话、不打印响应体），把远程模型 ID 与本地预设目录（去掉 `[1m]` 后缀）比对：

```powershell
.\aicli.cmd models-sync                 # 全部提供方
.\aicli.cmd models-sync --provider deepseek --timeout 15 --json
```

- 输出「未在远程找到（疑似下线/改名）」+ 引用它们的 `工具/预设`，以及「远程新增可用模型」；用 `difflib` 给出疑似改名候选与相似度，只作提示、不自动改预设。
- 密钥从 DPAPI 密钥库或提供方 `env_key` 读取；无密钥/无 `models_url` 的提供方标为跳过且不影响退出码；鉴权失败、404、网络错误计入 `error_count`。
- 存在下线模型或检查失败时退出码 1；`--json` 输出结构化 `results` / `drift_count` / `error_count`。

## 凭据到期登记（F-13）

`aicli creds-health` 只登记**元数据**（名称、客户、到期日、续期指引、可选的证书路径/续期命令/git 校验地址），**不保存 PAT、ClientSecret 或 .pfx 密码**，数据落点为 `%APPDATA%\AiCliConsole\creds.json`。

```powershell
# 登记 / 更新 / 删除（Kind: ado_pat | dataverse_secret | pfx_cert）
.\aicli.cmd creds-health add --id carlsberg-ado --kind ado_pat --expires 2027-01-15 --label "嘉士伯 ADO PAT" --hint "在 ADO 用户设置中重新生成 PAT" --command "C:\1A.Work\Tool.Code\更新ADO-PAT.cmd" --git-check "https://dev.azure.com/example/project/_git/repo"
.\aicli.cmd creds-health update carlsberg-ado --expires 2027-04-15
.\aicli.cmd creds-health list --json

# 执行续期脚本并用 git ls-remote 校验访问（默认只预演，--yes 才执行）
.\aicli.cmd creds-health run carlsberg-ado
.\aicli.cmd creds-health run carlsberg-ado --yes --json
.\aicli.cmd creds-health remove carlsberg-ado --yes
```

- 到期前 7 天（`--window` 可改）在 `status` 与 `doctor` 输出告警；已过期在 `doctor` 记为 issue、`status` 退出码 1。`status --json` 仍保持工具状态数组结构，告警走 stderr。
- `run` 先执行登记的续期命令，再以 `GIT_TERMINAL_PROMPT=0` 运行 `git ls-remote --exit-code ... HEAD` 校验访问；命令输出会脱敏并截断，不回显密钥。
- **WPF 托盘提醒**：[desktop/AiCliConsoleTray](../../../desktop/AiCliConsoleTray/README.md) 会读取本命令的到期项，在托盘气泡与面板顶部提醒，并支持一键切模型。

## 运行时数据落点

| 路径 | 用途 |
| --- | --- |
| `%APPDATA%\AiCliConsole\config.toml` | 用户自定义提供方/预设覆盖、项目前缀映射、价格表 |
| `%APPDATA%\AiCliConsole\secrets.dat` | DPAPI 加密的密钥库（当前用户范围） |
| `%APPDATA%\AiCliConsole\creds.json` | 凭据到期登记元数据（不含密钥、到期前提醒） |
| `%LOCALAPPDATA%\AiCliConsole\usage.db` | SQLite 用量缓存与增量读取偏移状态 |
| `%LOCALAPPDATA%\AiCliConsole\reports\` | 自包含离线 HTML 报告 |
| `%LOCALAPPDATA%\AiCliConsole\backups\<tool>\` | 改前/回滚前备份（每工具保留最近 20 份） |
| `%LOCALAPPDATA%\AiCliConsole\state.json` | 上次写入的 mtime/size/SHA256 记录（用于外部修改检测） |
| `%LOCALAPPDATA%\AiCliConsole\history.jsonl` | 脱敏变更审计日志 |

## 防误扣费与上下文护栏

1. 火山方舟 Coding Plan 严格拦截 `/api/v3`（会绕过包月额度按量计费）；Claude Code 要求 `/api/coding`，Codex 与 Kimi Code 要求 `/api/coding/v3`。
2. Claude Code 1M 上下文预设联动校验 `[1m]` 后缀（主模型、OPUS、SONNET）与 `CLAUDE_CODE_AUTO_COMPACT_WINDOW`（DeepSeek 原生 `786432`，火山 `1000000`）；非 1M 预设自动清理残留窗口变量。
3. 非本地端点拒绝明文 `http://`。

## 已知边界

- Plan 02 的 F-11（`export usage`）、F-12（`models-sync`）、F-13（`creds-health`）、F-14（WPF 托盘快切面板）均已实现；F-14 作为独立桌面工具放在 `desktop/AiCliConsoleTray`，通过 `aicli --json` 与本 CLI 协作，不读取密钥。
- `models-sync` 的改名建议基于字符串相似度，仅供人工核对；不会自动修改预设目录。
- `creds-health` 只登记元数据，不会自动续期 PAT/Secret/证书；`run` 需要用户显式 `--yes` 才执行登记的命令。
- 手写 TOML 编辑器已覆盖多行字符串/数组、点号键、内联表、三引号、转义键、`[[array]]` 与行内注释，但仅支持常见 TOML 子集，写入前仍先产生脱敏 diff 供预览。

## 运行单元测试

```powershell
python -X utf8 -W error::ResourceWarning -m unittest discover -s tests -v
```

当前 93 项测试通过（含 CSV 导出、模型目录比对、凭据到期登记与续期校验、status --json 过期凭据契约与回归用例）。
