# WorkEncourager（上班鼓励器）

WPF 半透明悬浮窗（实时算今日已赚 + 工时明细/统计 + 迷你挂件 + 鼠标穿透 `Ctrl+Alt+X` 退出 + 托盘驻留），月计薪 21.75 天，数据存 `%APPDATA%\WorkEncourager\`。

- 结构：`WorkEncourager.csproj` + `WorkEnc.Core/` + `WorkEnc.Tests/`。
- 命令：`dotnet test desktop/WorkEnc/WorkEnc.Tests/WorkEnc.Tests.csproj` ｜ `dotnet build desktop/WorkEnc/WorkEncourager.csproj -c Release`。
- 调试参数（隔离至 `%APPDATA%\WorkEncourager\debug\`）：`--size` / `--open-settings` / `--mini` / `--paused` / `--shot`。
