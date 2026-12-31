# EdgeIconFusion（Edge 图标融合）

将任意图标（SVG/ICO/PNG/JPG/BMP/GIF/WebP）与内嵌 Edge 徽标合成为 8 尺寸 `Edge Profile.ico`（16/20/24/32/40/48/64/256），一键替换或恢复本机 Edge Profile 图标。仅改目标 Profile 的 `Edge Profile.ico`（可选 `Edge Profile Picture.png`），不改 `Local State`。

## 结构
- `EdgeIconFusion.csproj`：WPF 界面（拖拽/浏览/`Ctrl+V`、前后对比、8 尺寸预览、深浅色主题）。
- `EdgeIconFusion.Core/`：纯逻辑（`IconImageLoader` SkiaSharp/Svg.Skia、`EdgeIconComposer`、`IcoWriter`、`EdgeProfileService` 共享读 `Local State` + 原子写备份、`CliRunner`、`IconFusionSettingsStore`）。
- `EdgeIconFusion.Tests/`：xunit 单测。

## 命令行（无界面）
```powershell
EdgeIconFusion.exe --input logo.svg --output "D:\Edge Profile.ico"
EdgeIconFusion.exe --input logo.png --profile "Profile 1" --apply
EdgeIconFusion.exe --list-profiles
```
可选参数：`--scale <25-75>`（默认 50）、`--no-plate`、`--no-trim`、`--overwrite-picture`、`--user-data-dir <dir>`。结果写入 `%APPDATA%\WadeToolbox\EdgeIconFusion\cli-result.txt`（退出码 `0/1`）。

> 替换后需完全重启 Edge 生效；任务栏固定项如仍旧图标，取消固定后重固定。支持被 `WorkspaceLauncher` 通过 `--profile <dir>` 联动调用。

## 数据路径
- `%APPDATA%\WadeToolbox\EdgeIconFusion\{settings.json, app.log}`（原子写 + `.bak`，日志 512 KB 轮转）
- `%APPDATA%\WadeToolbox\EdgeIconFusion\backups\<Profile>\`（首次 `Edge Profile.original.ico` + 最近 10 份时间戳备份）

## 构建与测试
```powershell
dotnet test desktop/EdgeIconFusion/EdgeIconFusion.Tests/EdgeIconFusion.Tests.csproj -c Release
pwsh -File build-to-desktop.ps1 -Tool EdgeIconFusion
```
