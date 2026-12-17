# WadeToolbox AI 规则

## MdViewer 改动闭环（强制）
1. 测试：`dotnet test src/MdViewer/MdViewer.Tests/MdViewer.Tests.csproj` 与 `dotnet test src/MdViewer/MdViewer.UiTests/MdViewer.UiTests.csproj`，0 Warning / 0 Error 全通过。
2. 打包：`pwsh -File src/MdViewer/installer/build-setup.ps1`（产出至 `dist\` 并复制到桌面）。
3. 验收：给出桌面安装包路径与验收要点由用户覆盖安装实测；除非要求，禁绕过安装包替换 exe 或静默安装。
4. 提交：用户确认无误前禁 `git commit` / `git push`。
