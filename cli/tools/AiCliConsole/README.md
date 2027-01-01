# AI CLI 控制台（`aicli`）

Python 3.13 零依赖多 Agent 控制台，统一管理 **Claude Code / Codex CLI / Kimi Code / Gemini CLI / OpenCode / Copilot CLI / DeepSeek Harness**（扩展注册表：`src/aicli/specs/__init__.py` 的 `AGENT_SPECS` + `_ADAPTERS`）。

- **安全与隐私**：API Key 经 Windows DPAPI 加密存 `%APPDATA%\AiCliConsole\secrets.dat`（输出/diff/审计仅留末 4 位）；不改旧脚本 `switch_*_model.*`；`usage.db` 绝不含提示词或回复正文。
- **入口**：`cli\tools\AiCliConsole\aicli.cmd`（会话短入口 `cs.cmd`；MCP 入口 `aicli-mcp.cmd`）。
- **WebUI（WadeCliHub 侧栏 10 项）**：Agent 工作台 / 密钥库 / 模型管理 / 用量与报表 / 会话检索 / 知识库（归档 + 报表）/ 资产管家（Hub）/ 共享记忆（Memory）/ 上下文编译（Pack）/ 环境体检。

## 核心子命令（均支持 `--json`）
| 模块 | 常用命令 | 说明 |
| --- | --- | --- |
| 状态与切换 | `status` / `providers --check` / `doctor` / `test [tool]` / `overview [--days N]` | 查状态、校验护栏、探活（`GET /models` 不发对话） |
| 预设写入与回滚 | `use <tool> <preset> [--dry-run\|--yes] [--force]` / `sync-from <tool>` / `reset <tool>\|--all` / `restore <tool> --list\|--dry-run\|--yes` | 预览 diff → 备份 → 原子替换 → 回读校验 → 失败回滚 |
| 密钥库（N:N） | `keys discover\|import-legacy\|list\|add\|update\|delete\|account-add\|alias\|card-add\|card-duplicate\|distribute\|dedupe\|cleanup-stale\|use\|auto-switch`；`secrets list\|import\|set\|delete` | 主档 `key_accounts` + 供应商卡 `profiles`；`set-secret` 禁明文命令行参数 |
| 模型与价格 | `models add\|remove` / `models-sync [--apply] [--provider P] [--tool T]` / `price list\|set\|remove` | 同步远程 `/models`；单价仅限 `>=0` 有限数值 |
| 用量与报表 | `usage --by tool\|model\|project\|day [--from YYYY-MM-DD --to YYYY-MM-DD]` / `report --no-open` / `export usage --by detail\|day\|tool\|model\|project` | 离线 HTML 与防公式注入 UTF-8 BOM CSV |
| 凭据到期 | `creds-health list\|add\|update\|remove\|run <id> [--yes]` | 仅存到期元数据，联动 `desktop/AiCliConsoleTray` 提醒 |
| 会话检索 | `chat index [--full]` / `search` / `show <id>:n` / `open <n>` / `export <id>` / `sessions` / `stats` / `failures` | 独立 `chat.db`（FTS5）；独立脱敏器保留 UUID |
| 资产控制面 | `hub init\|discover\|status\|diff\|sync\|restore`；`hub mcp list\|add\|toggle\|remove\|preset`；`hub skills list\|check\|link`；`hub rules list\|render` | 仅改受托管区块 `<!-- aicli:hub:start/end -->`；Skills 优先 Junction，失败回退带标记镜像；敏感 env 仅许 `${env:VAR}` |
| 共享记忆与 MCP | `mem add\|search\|list\|show\|edit\|approve\|archive\|delete\|sync\|dedup\|import-legacy`；`mcp-serve [--default-cwd] [--read-only]` | 按 `[memory.scopes]` 防跨客户串料；`mcp-serve` 自动嗅探 NDJSON/`Content-Length`，stdout 仅输出协议帧 |
| 上下文编译 | `pack stats\|build <repo> --budget N [--task Q]` / `pack inject <repo> --targets ... [--dry-run\|--yes]` / `pack restore <repo> <target>` | 只读扫描、忽略敏感黑名单与 >1 MB 文件，硬限 token 预算，仅改 `<!-- aicli:context-pack:start/end -->` |
| 知识库归档（AI 收件箱） | `archive scan\|save [N\|--id\|--ids\|--rec\|--current --auto\|-t]\|list\|status\|report\|view` / `jot <标题> [-c\|-p] [-k kind]` | 会话三态（✓已存/★推荐存/未存）→ 带 frontmatter 的 md 落入 `_ai\01-收件箱\`；`ledger.json` 按 (来源, 会话ID) 去重；周报落 `_ai\02-知识库\_周报\YYYY-WW.md` |

## 关键数据路径
| 路径 | 用途 |
| --- | --- |
| `%APPDATA%\AiCliConsole\{config.toml, secrets.dat, keys.json, creds.json}` | 覆盖配置、DPAPI 密钥库、N:N 档案、凭据元数据 |
| `%APPDATA%\AiCliConsole\hub\{skills\, rules\, mcp.toml, manifest.toml, memories\}` | Hub 单一事实源与共享记忆 Markdown |
| `%LOCALAPPDATA%\AiCliConsole\{usage.db, chat.db, memory.db, state.json, hub_state.json, history.jsonl, chat_last.json}` | 三库物理隔离（纯元数据 / 会话 FTS5 / 记忆 FTS5）与状态审计 |
| `%LOCALAPPDATA%\AiCliConsole\{reports\, logs\, backups\<tool>\|hub\|pack\}` | 报告、日志与最近 20 份备份 |
| `C:\1A.Work\Tools.Document\PersonalNote\_ai\`（覆盖：`AICLI_KB_VAULT` 或 `config.toml` `[kb] vault`） | 知识库根：`00-索引\ledger.json` 台账、`01-收件箱\` 归档/速记、`02-知识库\_周报\` 周报、`05-日志\` |

## 护栏红线
- **防误扣费**：火山方舟 Coding Plan 拦截 `/api/v3`（Claude 用 `/api/coding`，Codex/Kimi 用 `/api/coding/v3`）；非本地拒明文 `http://`。
- **1M 上下文**：联动校验 `[1m]` 后缀与 `CLAUDE_CODE_AUTO_COMPACT_WINDOW`（DeepSeek `786432`，火山 `1000000`，蚂蚁数科 `native_1m` 无后缀 `1000000`）。
- **模块隔离**：`hub/`、`memory/`、`mcp_server/`、`pack/` 严禁导入 `secrets.py` / `keys.py` / `creds.py` / `usage.store`。
- **Token 口径**：Claude 扣重；Codex 入库已扣 `cached_input_tokens`；Kimi 合并计入 `turn` 与 `session`。

## 测试
```powershell
python -X utf8 -W error::ResourceWarning -m unittest discover -s cli/tools/AiCliConsole/tests -v
```
