# AiCliConsoleTray（AI CLI 快切面板）

`cli/tools/AiCliConsole` 的轻量 WPF 托盘外壳：一键切换 Claude Code / Codex / Kimi Code 预设并弹出凭据到期气泡。**仅做编排**，不解析 CLI 配置、不读密钥、不写业务目录，所有动作通过隐藏控制台调用 `aicli.cmd --json`。

## `aicli.cmd` 查找顺序
1. 设置项 `AicliCommandPath` → 2. 环境变量 `AICLI_CMD` → 3. 仓库相对路径 `cli\tools\AiCliConsole\aicli.cmd` → 4. `PATH`。

## 核心功能
- **托盘常驻**：单实例，关闭隐藏到托盘，左键切显隐，右键菜单刷新/退出。
- **快切与状态**：预设下拉框调 `aicli use <tool> <preset> --yes --json`（白名单校验防注入）；每 30 分钟拉 `status`/`providers --json`（仅显掩码密钥）。
- **到期提醒**：读 `aicli creds-health list --window <N> --json` 弹气泡（默认提前 7 天，不自动执行续期命令）。
- **主题与数据**：支持深浅色；数据落 `%APPDATA%\WadeToolbox\AiCliConsoleTray\{settings.json, app.log}`（原子写，无凭据）。

## 构建与测试
```powershell
dotnet test desktop/AiCliConsoleTray/AiCliConsoleTray.Tests/AiCliConsoleTray.Tests.csproj -c Release
pwsh -File build-to-desktop.ps1 -Tool AiCliConsoleTray
```
