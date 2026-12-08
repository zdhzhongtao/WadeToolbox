# WadeToolbox 仓库开发与交付规范

## MdViewer 标准开发与验收流程（必遵）

每次修改 `src/MdViewer` 代码后，**必须**严格按以下闭环交付，禁止只改代码不打安装包：

1. **构建与自动化测试**：
   - 运行 `dotnet test src/MdViewer/MdViewer.Tests/MdViewer.Tests.csproj`
   - 运行 `dotnet test src/MdViewer/MdViewer.UiTests/MdViewer.UiTests.csproj`
   - 确认 0 Warning / 0 Error 且全部测试通过。
2. **编译 Inno Setup 安装包并输出到桌面**：
   - 执行 `pwsh -File src/MdViewer/installer/build-setup.ps1`
   - 该脚本会自动完成：
     - `dotnet publish` 编译单文件 Release 版本；
     - 调用 Inno Setup 6 (`ISCC.exe`) 按 `src/MdViewer/installer/MdViewer.iss` 生成 `dist\MdViewer-Setup-<版本>.exe`；
     - **自动将安装包复制到用户桌面** `%USERPROFILE%\Desktop\MdViewer-Setup-<版本>.exe`。
   - 安装包内置 `.md / .markdown / .mdown / .epub` 文件关联与 Windows「默认应用」注册，升级时自动关闭旧实例。
3. **交由用户手动重装验收**：
   - 在回复中明确告知桌面安装包路径与本次改动验收要点，由用户双击桌面安装包完成覆盖安装并打开软件实测。
   - 除非用户明确要求，不要绕过安装包去手动替换 exe 或替用户静默安装。
4. **验收通过后再提交推送**：
   - 在用户明确确认验收无误前，**禁止**执行 `git commit` 或 `git push`。
   - 待用户验收确认后，再统一提交并推送。
