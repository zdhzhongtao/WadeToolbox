# WadeToolbox AI 规则

## 仓库结构与独立维护
- `desktop/<Tool>/`：.NET 10 + WPF 桌面工具（`App` / `Core` / `Tests`，禁跨工具 `ProjectReference`）。
- `cli/`：Python 3.13 零依赖 CLI 框架（`src/wadehub/` + `wadehub.cmd`）；独立工具位于 `cli/tools/<Tool>/`（自带 `pyproject.toml`、`*.cmd`、`src/`、`tests/`、`README.md`、`web_manifest.json`）。
- `web/`：Vite 7 + React 19 + TS 统一工作区（`web/apps/<app>/` + `web/shared/` + 统一 `web/package.json`；当前站点：`portal`、`toolbox`、`knowviz`）。
- **单工具工作流**：修改单个工具时直接进入对应目录（如 `desktop\DocForge\`、`cli\tools\AiCliConsole\`、`web\apps\toolbox\`），仅改本工具内文件；仅新增或改名工具时同步更新根 `README.md` / `WadeToolbox.slnx` / `build-to-desktop.ps1`。

## 红线与约定
- **提交红线**：用户确认无误前，禁 `git commit` / `git push`。
- **版本与 Tag**：禁创建或推送 Git Tag（`git tag`）；版本仅由 Git 提交记录与工具配置文件（`.csproj` `<Version>` / `pyproject.toml` / `package.json`）管理。
- **文档约定**：面向 AI、保持精简，不写版本历史、变更日志或硬编码测试数量。

## MdViewer 改动闭环（强制）
1. 测试：`dotnet test desktop/MdViewer/MdViewer.Tests/MdViewer.Tests.csproj` 与 `dotnet test desktop/MdViewer/MdViewer.UiTests/MdViewer.UiTests.csproj`，0 Warning / 0 Error 全通过。
2. 打包：`pwsh -File desktop/MdViewer/installer/build-setup.ps1`（产出至 `dist\` 并复制到桌面）。
3. 验收：给出桌面安装包路径与验收要点由用户覆盖安装实测；除非要求，禁绕过安装包替换 exe 或静默安装。
4. 提交：用户确认无误前禁 `git commit` / `git push`。
