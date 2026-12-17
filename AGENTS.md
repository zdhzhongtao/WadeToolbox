# WadeToolbox 开发与交付规范

## MdViewer 修改必遵闭环（禁只改代码不打安装包）

1. **测试**：运行 `dotnet test src/MdViewer/MdViewer.Tests/MdViewer.Tests.csproj` 与 `dotnet test src/MdViewer/MdViewer.UiTests/MdViewer.UiTests.csproj`，确认 0 Warning / 0 Error 且全通过。
2. **打包到桌面**：执行 `pwsh -File src/MdViewer/installer/build-setup.ps1`（自动 publish Release，Inno Setup 6 产出安装包到 `dist\` 并复制到 `%USERPROFILE%\Desktop\`，内置文件关联与升级自动关旧实例）。
3. **用户手动验收**：回复给出桌面安装包路径与验收要点，由用户双击覆盖安装实测；除非用户要求，禁止绕过安装包替换 exe 或静默安装。
4. **验收后再提交**：用户明确确认无误前禁止 `git commit` / `git push`。
