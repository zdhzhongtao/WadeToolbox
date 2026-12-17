# 上班鼓励器 WorkEncourager

常驻桌面的半透明悬浮窗，实时计算今日已赚并记录工时报表。完整手册见 [docs/使用说明.md](docs/使用说明.md)。

- **形态**：WPF 单文件 exe（无需安装），数据存 `%APPDATA%\WorkEncourager\`（`settings.json`、`history.json`、`quotes.csv`、`app.log`）
- **核心能力**：完整界面 + 迷你挂件双形态、系统托盘常驻、内容区鼠标穿透（`Ctrl+Alt+X` / 标题栏 / 托盘 / `Alt` 退出）、幽灵模式、暂停冻结、工时追踪与 CSV 导出/导入、语录热加载、zip 备份恢复

## 计算与在岗规则

- 折算基数：中国法定月计薪天数 **21.75**（`日薪 = 月薪 ÷ 21.75`，扣除午休后折算时薪与每秒；内置 2026 年法定节假日，2027 年起需在设置补录自定义假日）
- 在岗统计：程序运行且处于上班时段即累计，跨重启累计；睡眠/休眠超过 90 秒不追补；跨零点夜班归属班次起始日；下班后超过 5 分钟无键鼠输入停止累计加班（`settings.json` 可调 `IdleThresholdSeconds`，`0` 关闭）
- 口径差异：CSV「在场工时」为程序实际记录时长，「当日已赚」为按作息表推算金额

## 构建、测试与调试

```bash
dotnet test  src/WorkEnc/WorkEnc.Tests/WorkEnc.Tests.csproj
dotnet build src/WorkEnc/WorkEncourager.csproj -c Release

# 框架依赖单文件（需目标机装 .NET 10 Desktop Runtime）
dotnet publish src/WorkEnc/WorkEncourager.csproj -c Release -r win-x64 \
  --self-contained false -p:PublishSingleFile=true -p:IncludeNativeLibrariesForSelfExtract=true

# 自包含单文件
dotnet publish src/WorkEnc/WorkEncourager.csproj -c Release -r win-x64 \
  --self-contained true -p:PublishSingleFile=true -p:IncludeNativeLibrariesForSelfExtract=true
```

调试参数（带 `--` 自动切到 `%APPDATA%\WorkEncourager\debug\`，不碰真实数据）：
`--size 宽x高`、`--open-settings` / `--open-stats` / `--open-detail`、`--mini`、`--paused`、`--shot <路径>`、`--gap <毫秒>`。

## 项目结构与边界

- `WorkEncourager.csproj`：WPF 壳层（`MainWindow*.cs` partial、`TrayIcon.cs`、`UpdateChecker.cs`、`Log.cs`、`Win32.cs`）
- `WorkEnc.Core/`：纯逻辑类库；`WorkEnc.Tests/`：xUnit 测试
- 限制：仅 Windows；透明度为窗口级；窗口最小 320×240（迷你 200×86）；点 × 仅隐藏到托盘，真正退出走托盘右键；暂无开机自启；休息日主页「今日已赚」仍按满额显示但状态胶囊显示「休息日」且不并入月累计
