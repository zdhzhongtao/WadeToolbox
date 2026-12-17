# 上班鼓励器 WorkEncourager

Windows 桌面半透明悬浮窗，实时算今日已赚并记录工时报表。WPF 单文件 exe，数据全存 `%APPDATA%\WorkEncourager\`（`settings.json`、`history.json`、`quotes.csv`、`app.log`；60 秒落盘，原子写 + `.bak`）。

## 功能与规则

- **界面与窗口**：4 Tab（主页/明细/统计/设置，`Esc` 回主页）+ 迷你挂件（252×112，双击还原），均自由缩放并独立记位置尺寸（最小 320×240 / 200×86）。点 × 隐藏到托盘，真正退出走托盘右键。内容区鼠标穿透退出方式：`Ctrl+Alt+X` / 顶部标题栏 / 托盘右键 / 按住 `Alt` 临时交互。支持幽灵模式、边缘吸附、暂停冻结（跨午休/重启保持）。
- **算钱与节假日**：月计薪 **21.75 天**（`日薪 = 月薪 ÷ 21.75`，扣多段午休得时薪；休息日不并入月累计但记工时）。内置 2026 法定假日与调休，2027 起在设置页补录自定义假日（`yyyy-MM-dd`）。
- **工时与 CSV**：班次内跨重启累计；睡眠 >90s 仅记最后 90s；跨零点夜班归起始日；超下班计加班，默认 5 分钟无键鼠暂停累计（`settings.json` 调 `IdleThresholdSeconds`，`0` 关闭）。导出 UTF-8 BOM 按天明细与月度汇总（「在场工时」按实录、「当日已赚」按作息表推算）；支持 UTF-8 CSV/TXT 增量导入（最少 `日期,工时` 两列）。
- **语录与备份**：编辑 `quotes.csv`（`语气,情境,语录`，占位符 `{ITEM}/{TIME}/{EARNED}/{COUNT}/{CANBUY}`）5 秒内热加载；zip 备份恢复前自动留 `before-restore-<时间戳>`。

## 构建、测试与调试

```bash
dotnet test  src/WorkEnc/WorkEnc.Tests/WorkEnc.Tests.csproj
dotnet build src/WorkEnc/WorkEncourager.csproj -c Release
dotnet publish src/WorkEnc/WorkEncourager.csproj -c Release -r win-x64 --self-contained true -p:PublishSingleFile=true -p:IncludeNativeLibrariesForSelfExtract=true
```

- 调试参数（自动隔离至 `%APPDATA%\WorkEncourager\debug\`）：`--size 宽x高`、`--open-settings/--open-stats/--open-detail`、`--mini`、`--paused`、`--shot <路径>`、`--gap <毫秒>`。
- 结构：`WorkEncourager.csproj`（WPF 壳）+ `WorkEnc.Core/` + `WorkEnc.Tests/`；限制：仅 Windows、无开机自启、窗口级透明度。
