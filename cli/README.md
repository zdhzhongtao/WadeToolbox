# WadeCliHub

WadeToolbox 的 CLI 统一框架：本地 Web 控制台（`src/wadehub/`）把 `tools/` 下每一个 Python CLI 工具挂进同一个离线浏览器界面，让人点按钮操作；各 CLI 业务代码零改动，原样保留给 Agent 调用。

```text
cli/                  WadeCliHub 框架目录
├─ src/wadehub/        框架代码（本地回环网关、调度、清单校验、审计、Web UI）
├─ tests/              框架单元测试与端到端安全测试
├─ tools/              各独立 Python CLI 工具（自带 src/、tests/、pyproject.toml、web_manifest.json）
│  ├─ AiCliConsole/
│  ├─ DeskDrop/
│  ├─ DupScan/
│  ├─ VaultJanitor/
│  └─ WorkIndex/
├─ wadehub.cmd         启动入口
└─ pyproject.toml
```

- **技术栈**：Python 3.13 标准库（零第三方依赖）+ 原生 HTML / CSS 变量 / ES Modules（零构建、零 CDN、纯离线）
- **监听边界**：仅监听 `127.0.0.1`（默认端口 `8765`，冲突自动顺延 `8766–8775`）
- **数据落点**：
  - 覆盖层与设置：`%APPDATA%\WadeCliHub\overlay.json`
  - 审计与任务事件：`%LOCALAPPDATA%\WadeCliHub\logs\operations.jsonl`、`tasks.jsonl`
  - 单实例锁与临时截断输出：`%LOCALAPPDATA%\WadeCliHub\hub.lock`、`tmp\`

## 快速使用

```powershell
# 启动控制台并自动打开浏览器（前台可见控制台，关闭全部标签约 4 秒自动优雅退出）
cli\wadehub.cmd

# 无黑窗后台启动
cli\wadehub.cmd --background

# 自定义端口 / 发现目录 / 不自动开浏览器 / 启动时执行 --help 探测
cli\wadehub.cmd --port 8765 --root cli\tools --probe

# 通过子进程自省 build_parser() 生成或增量合并 web_manifest.json 草稿
cli\wadehub.cmd scaffold MyNewTool
cli\wadehub.cmd scaffold AiCliConsole --apply
```

## 接入新 CLI 工具

在 `tools/<Tool>/` 根目录新增 `web_manifest.json`（`schema_version: 1`），无需改动任何业务代码，也无需编写前端页面：

1. 运行 `wadehub.cmd scaffold <Tool>` 生成草稿（高危覆盖参数默认 `hidden: true`，所有新命令默认 `mode: "unverified"` 禁止执行）。
2. 人工标注 `mode`（`read` / `write` / `danger`）、`previewable` / `preview_args` / `commit_args` / `escalations`、`artifacts`、`options_from`、`workflows`、`log_files`、`watch_paths` 与 `config_view`。
3. 刷新 WadeCliHub 即可自动发现并加载。

清单还支持以下可选能力：

- `auto_run: true`（仅限带 `view` 的 `read` 命令）：打开该命令页时自动执行一次并渲染自定义视图（如 `aicli` 的总览仪表盘）。
- `view` + `view_path`（`webui/views/*.js`）：沙箱 iframe 自定义视图；宿主通过 `postMessage` 发送 `{type:"render", theme, data, result}` / `{type:"theme", theme}`，视图可回发 `{type:"run", command, params}` 触发命令、`{type:"resize", height}` 自适应高度。
- 每次执行结果都带 `argv` 与脱敏后的 `command_line`（实际执行的完整命令行），同步/异步任务、审计记录（`operations.jsonl`）与页面结果面板、确认弹窗、顶栏「执行活动」面板均会展示；表单下方还提供随参数实时更新的「实际命令行预览」。

## 开发与测试

```powershell
# 运行 WadeCliHub 全部单元测试与端到端安全测试
python -m unittest discover -s cli/tests -v

# 验证组件规范预览页（启动后访问）
# http://127.0.0.1:8765/#/__dev/components
```

## 安全设计要点

- 子进程统一使用 `sys.executable -P -X utf8 -B -m <pkg>` + `shell=False` + 位置参数前自动插入 `--` + 严格环境变量白名单（不继承宿主模型 API Key）。
- 网关校验 `Host`、`Origin`、`Sec-Fetch-Site`，不发 CORS 允许头；一次性 `boot` nonce 换取 `HttpOnly; SameSite=Strict` 会话 Cookie 与内存 CSRF token (`X-WadeHub-Token`)。
- 单实例探测显式绕过系统代理（`ProxyHandler({})`），内部引导接口 `/api/internal/boot` 仅接受 `X-WadeHub-Local-Secret` 且拒绝一切浏览器请求。
- 产物仅通过随机不透明 `artifact_id` 读取；HTML 报告预览强制返回 `CSP: sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:`。
- 主页面零 `innerHTML`，自定义视图运行于服务端沙箱宿主 iframe 内，无法读取 Cookie 或 CSRF token。
- `secrets set/delete/import` 默认 `expose: false`；`creds-health --command/--path` 与 `wi schedule install --wi-cmd` 默认 `hidden: true`；`wi open` 不暴露。
