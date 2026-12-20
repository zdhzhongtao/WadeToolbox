# AI CLI 快切面板（`AiCliConsoleTray`）

`cli/tools/AiCliConsole` 的轻量 WPF 托盘外壳：常驻系统托盘，左键或右键菜单打开面板，一键切换 Claude Code / Codex / Kimi Code 模型预设，并在凭据到期时弹出气泡提醒。

- **只做编排**：自身不解析任何 CLI 配置、不读取密钥、不写业务目录；所有动作通过隐藏控制台调用 `aicli.cmd` 的 `--json` 输出完成。
- **无明文泄露**：面板只显示 `aicli status --json` 的掩码密钥与模型名；日志 `%APPDATA%\WadeToolbox\AiCliConsoleTray\app.log` 只记状态与错误摘要。
- **深浅色**：面板右上角「深浅色」按钮切换，设置持久化在 `%APPDATA%\WadeToolbox\AiCliConsoleTray\settings.json`（原子写，不存凭据）。

## 运行

```powershell
# 先确保 Python CLI 可用
C:\1A.Work\Tool.Code\WadeToolbox\cli\tools\AiCliConsole\aicli.cmd status

# 直接启动托盘（Release 构建产物）
C:\1A.Work\Tool.Code\WadeToolbox\desktop\AiCliConsoleTray\bin\Release\net10.0-windows\AiCliConsoleTray.exe
```

`aicli.cmd` 定位顺序：设置里的 `AicliCommandPath` → 环境变量 `AICLI_CMD` → 仓库相对路径 `cli\tools\AiCliConsole\aicli.cmd` → `PATH`。找不到时面板会显示 `status: ...` 读取失败提示，托盘不会退出。

## 功能

| 功能 | 实现 |
| --- | --- |
| 托盘常驻 | 单实例窗口，关闭按钮隐藏到托盘；右键菜单「显示/隐藏面板 / 立即刷新 / 退出」；左键切换显示 |
| 快切模型 | 三个工具各一个预设下拉框 + 「切换」按钮，执行 `aicli use <tool> <preset> --yes --json`；预设名与工具名走白名单校验，杜绝命令注入 |
| 当前状态 | 启动时与每 30 分钟读取 `aicli status --json` / `providers --json`，显示当前模型与全部预设 |
| 到期气泡 | 读取 `aicli creds-health list --window <N> --json`，把 `expired`/`expiring` 项显示在面板顶部，并通过 `NotifyIcon.ShowBalloonTip` 提醒（默认提前 7 天） |
| 深浅色 | `Styles.Light.xaml` / `Styles.Dark.xaml` 两套资源字典，切换后写入设置 |

> 凭据登记到期日、续期指引与续期命令由 `aicli creds-health` 管理（仅存元数据）；托盘只负责提醒与展示，不执行续期命令。需要续期时请在命令行执行 `aicli creds-health run <id> --yes`。

## 测试

```powershell
dotnet test desktop/AiCliConsoleTray/AiCliConsoleTray.Tests/AiCliConsoleTray.Tests.csproj -c Release
```

当前 15 项测试通过（CLI JSON 解析、凭据告警排序、参数白名单、气泡文案截断、cmd 参数拼接、真实 .cmd 调用、设置原子写与 .bak 恢复等）。
