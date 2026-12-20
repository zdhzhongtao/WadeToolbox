# WadeToolbox AI 规则

## 仓库目录与单工具独立维护约定
- 本仓库按技术栈分区，所有 Wade 个人工具统一纳入同一个 Git 仓库管理：
  - `src/<Tool>/`：.NET 10 + WPF 桌面工具（三段式 `App` / `Core` / `Tests`，禁跨工具 `ProjectReference`）
  - `cli/<Tool>/`：Python 3.13 零依赖命令行工具（自带 `pyproject.toml`、`*.cmd`、`src/`、`tests/`、`README.md`）
  - `web/`：Vite + TS 纯前端工具箱
- **单工具独立工作流**：后续优化某个工具时，可直接把对应工具目录（如 `src\DocForge\` 或 `cli\AiCliConsole\`）作为工作目录进入开发与单测，只改动该工具目录内的文件，禁止无故改动其他工具；只有新增工具或改名时才需要同步更新根目录 `README.md` / `WadeToolbox.slnx` / `build-to-desktop.ps1`。
- **提交红线**：用户确认无误前，禁 `git commit` / `git push`。

## MdViewer 改动闭环（强制）
1. 测试：`dotnet test src/MdViewer/MdViewer.Tests/MdViewer.Tests.csproj` 与 `dotnet test src/MdViewer/MdViewer.UiTests/MdViewer.UiTests.csproj`，0 Warning / 0 Error 全通过。
2. 打包：`pwsh -File src/MdViewer/installer/build-setup.ps1`（产出至 `dist\` 并复制到桌面）。
3. 验收：给出桌面安装包路径与验收要点由用户覆盖安装实测；除非要求，禁绕过安装包替换 exe 或静默安装。
4. 提交：用户确认无误前禁 `git commit` / `git push`。
