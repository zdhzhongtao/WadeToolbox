# NetPeek

> Windows 桌面端 .NET 反编译、全文搜索、Dataverse 插件分析与智能差异比对平台（.NET 10 + WPF + SQLite WAL/FTS5）

默认采用明亮清爽的 **Cool Graphite Light（白天）** 工程工作台主题（右上角可一键切换深色），内嵌自定义多分辨率等轴棱镜应用图标 `app.ico`。

## 已完成里程碑
- **P0 — 基础架构与静态加载**：纯静态 `System.Reflection.Metadata` 读取（严禁 `Assembly.Load`）、多模块 `.netmodule` 支持、6 级依赖解析、非托管/损坏 PE 隔离、虚拟化惰性程序集树。
- **P1 — C# / IL 按需反编译**：`ICSharpCode.Decompiler` 集成、多标签、前进/后退、面包屑、`C#` / `IL` / `C# | IL 双栏`、AvalonEdit 语法高亮与折叠、Ctrl+F 查找、128MB 字节计费 LRU 缓存。
- **P2 — 7 层程序集差异引擎与 SQLite WAL 缓存**：文件配对、全模块 SHA-256、16 项元数据 + 资源哈希比对、4 步确定性成员配对、完整 Normalized IL（Token 解析 + 指令索引分支 + EH 区域 + 三级编译器生成成员归并）、编译噪声隔离、双栏同步 Diff、损坏自恢复。
- **P3 — 文件夹/压缩包批量比对与 CLI**：ZIP / NUPKG / 嵌套压缩包、ZIP Slip / ZIP Bomb / 符号链接 / 嵌套深度防护、HTML & UTF-8 BOM CSV 报告、退出码优先级 `2 > 3 > 1 > 0`。
- **P4 — SQLite FTS5 全文搜索与静态引用分析**：增量索引（按 SHA-256 + IndexVersion）、类型/成员/字符串常量(`ldstr`)/反编译代码检索、入站/出站方法调用、字段读写、接口实现与方法重写分析（双击直达定位）。
- **P6 — Dataverse 插件与解决方案 ZIP 专项分析**：无需依赖 `pac.exe` 直接安全解析 Solution ZIP（亦兼容 `pac solution unpack` 解包目录），识别 `IPlugin` / `CodeActivity` / 基类 / 辅助类，静态提取实体/字段/OrgService/QueryExpression/FetchXML/ExecutionContext 调用，解析注册步骤与 Pre/Post Image（未知 `SdkMessageId` 显式标 `Unknown`），**Secure/Unsecure Configuration 仅比对 SHA-256 并全程脱敏**，代码变化与步骤配置变化分离比对。
- **P7 — 导出、资源预览、偏好与历史回放**：导出程序集/命名空间/类型为 `.sln` + `.csproj` + `.cs`（单类型异常隔离并输出 `EXPORT-FAILURES.txt`）、嵌入式资源图片/文本/Hex 预览与另存、用户偏好持久化（默认白天主题）、历史比对会话回放，以及完整 CLI 命令族。

## CLI 用法
```powershell
netpeek compare <sourceA> <sourceB> --report html|csv --out "./report.html" --cache --verbose
netpeek decompile <assemblyPath> [--type <FullName>] [--lang cs|il] [--out <file>]
netpeek search <assemblyOrDir> <query> [--kind all|type|member|stringliteral] [--limit N]
netpeek export <assemblyPath> --out <dir> [--namespace <ns>] [--type <FullName>] [--no-proj]
netpeek dataverse inspect <solutionZip|unpackedDir|pluginDll>
netpeek dataverse compare <solutionA> <solutionB>
netpeek cache --stats|--clear
```
