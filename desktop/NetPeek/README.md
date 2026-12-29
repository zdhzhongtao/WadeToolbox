# NetPeek

> Windows 桌面端 .NET 反编译、静态分析与智能差异比对平台（.NET 10 + WPF + SQLite WAL）

面向 .NET Framework 4.x / .NET Core / .NET 5～10 程序集、D365 Finance & Operations (F&O) 程序集与 Power Platform / Dataverse 插件解决方案，提供纯静态安全读取、逐层过滤差异定位、按需 C#/IL 反编译与专业工程工作台体验。

## 已完成里程碑（首个可用版本 P0 ～ P3）
- **P0 — 基础架构与静态加载**：纯静态 `System.Reflection.Metadata` 元数据读取（绝不 `Assembly.Load`）、多模块 `.netmodule` 支持、6 级依赖解析与诊断日志、非托管/损坏 PE 故障隔离、虚拟化惰性程序集树、Cool Graphite 深浅双主题工作台。
- **P1 — C# / IL 按需反编译**：`ICSharpCode.Decompiler` 集成、多标签页、前进/后退导航、面包屑、`C#` / `IL` / `C# | IL 双栏` 视图、AvalonEdit 深浅语法高亮与折叠、Ctrl+F 页内查找、128MB 字节计费内存 LRU 缓存。
- **P2 — 7 层程序集差异引擎与 SQLite WAL 缓存**：文件配对、全模块 SHA-256、16 项元数据 + 资源内容哈希比对、4 步确定性成员配对、完整 Normalized IL（Token 解析 + 指令索引分支 + EH 区域 + 三级编译器生成成员归并）、编译噪声隔离、置信度标定（`Exact`/`Normalized`/`Heuristic`/`Unknown`）、Side-by-Side 同步滚动 Diff 视图、SQLite WAL 版本化缓存与损坏自恢复。
- **P3 — 文件夹/压缩包批量比对与 CLI**：文件夹 / ZIP / NUPKG / 嵌套压缩包比对、ZIP Slip / ZIP Bomb / 符号链接 / 嵌套深度安全防护、HTML & UTF-8 BOM CSV 差异报告导出、与 GUI 共用内核的 `netpeek` 命令行工具（退出码优先级 `2 > 3 > 1 > 0`）。

## 构建与测试
```powershell
dotnet build NetPeek.slnx -c Release
dotnet test tests/NetPeek.Tests/NetPeek.Tests.csproj -c Release
```

## CLI 用法
```powershell
netpeek compare <sourceA> <sourceB> --report html --out "./report.html" --cache --verbose
netpeek compare <sourceA> <sourceB> --report csv --out "./report.csv" --cache
netpeek cache --stats
netpeek cache --clear
```

## 文档目录
完整架构、UI 视觉规范、数据模型、IL 标准化与差异算法、缓存、安全、性能与原型实测报告见 `docs/`。
