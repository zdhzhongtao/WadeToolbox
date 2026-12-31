# WadeCliHub

Python 3.13 标准库零依赖的本地回环 Web 控制台（`src/wadehub/`），自动发现 `cli/tools/*/web_manifest.json`（业务 CLI 零改动）。

## 结构
```text
cli/
├─ src/wadehub/    # 回环网关、调度、清单校验、审计、原生 ESM Web UI
├─ tests/          # 框架单测与端到端安全测试
├─ tools/          # AiCliConsole/ | DeskDrop/ | DupScan/ | VaultJanitor/ | WorkIndex/
├─ wadehub.cmd     # 启动入口
└─ pyproject.toml
```

- **监听**：仅 `127.0.0.1`（默认端口 `8765`，冲突顺延 `8766–8775`）。
- **数据**：`%APPDATA%\WadeCliHub\overlay.json`；`%LOCALAPPDATA%\WadeCliHub\{hub.lock, tmp\, logs\operations.jsonl, logs\tasks.jsonl}`。

## 常用命令
```powershell
cli\wadehub.cmd                                     # 前台启动并开浏览器（关闭标签约 4s 退出）
cli\wadehub.cmd --background                        # 后台无黑窗
cli\wadehub.cmd --port 8765 --root cli\tools --probe
cli\wadehub.cmd scaffold <Tool> [--apply]           # 自省 build_parser() 生成/合并 manifest
python -m unittest discover -s cli/tests -v
```

## 接入清单（`web_manifest.json`，`schema_version: 1`）
- 新命令默认 `mode: "unverified"`（禁执行），高危参数默认 `hidden: true`。
- 人工标注 `mode`（`read`/`write`/`danger`）、`previewable`/`preview_args`/`commit_args`/`escalations`、`artifacts`、`options_from`、`workflows`、`log_files`、`watch_paths`、`config_view`。
- 可选：`auto_run: true`（仅限带 `view` 的 `read`）；`view` + `view_path`（`webui/views/*.js` 沙箱 iframe，通过 `postMessage` 收发 `render`/`theme`/`run`/`resize`）。

## 安全不变量
- 子进程：`sys.executable -P -X utf8 -B -m <pkg>` + `shell=False` + `--` 隔离位置参数 + 环境变量白名单。
- 网关：校验 `Host`/`Origin`/`Sec-Fetch-Site`，无 CORS 允许头；一次性 `boot` nonce 换 `HttpOnly; SameSite=Strict` Cookie 与 `X-WadeHub-Token` CSRF。
- 探测绕过系统代理（`ProxyHandler({})`）；`/api/internal/boot` 仅限 `X-WadeHub-Local-Secret`。
- 产物仅按不透明 `artifact_id` 读取；HTML 预览强制 `CSP: sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:`；主页面零 `innerHTML`。
- `secrets set/delete/import` 默认 `expose: false`；`creds-health --command/--path` 与 `wi schedule install --wi-cmd` 默认 `hidden: true`；`wi open` 不暴露。
