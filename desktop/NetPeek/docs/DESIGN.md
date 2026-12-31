# NetPeek 核心设计（DESIGN.md）

> 合并自原 `ARCHITECTURE`、`DATA-MODEL`、`COMPARISON-ALGORITHM`、`CACHE-DESIGN`、`SECURITY`、`PERFORMANCE`、`UI-DESIGN`、`SPIKE-REPORT`。

## 1. 模块分层与依赖解析
```text
NetPeek.Core      # 不可变模型、接口契约、Options（零 WPF/SQLite/Decompiler 依赖）
NetPeek.Analysis  # Metadata / IL / Decompiler / Diff / Archives / Search / Export / Resources / Adapters.Dataverse
NetPeek.Storage   # SqliteAnalysisCacheStore (WAL + FTS5) / UserPreferencesStore
NetPeek.Cli       # 零依赖 CliRunner，100% 复用 Analysis + Storage
NetPeek.App       # WPF + MVVM + AvalonEdit（Cool Graphite 双主题，默认浅色）
```
- **依赖红线**：`Analysis`/`Storage` 不引 WPF；通用分析层不直接引平台适配器（统一走 `IPlatformAdapter`）；View 不含分析逻辑。
- **6 级依赖解析（按 `(Name, Version, PublicKeyToken)` 隔离）**：① 同目录（含 `.netmodule`）→ ② 用户自定义路径 → ③ 当前工作区 → ④ `%USERPROFILE%\.nuget\packages` → ⑤ `C:\Program Files\dotnet\{packs,shared}` → ⑥ `.NET Framework` Reference Assemblies / GAC 路径只读探测。缺失依赖记入诊断日志，`ThrowOnAssemblyResolveErrors = false`。
- **多模块 `.netmodule`**：通过 `MetadataReader.AssemblyFiles` 显式挂载独立 `PEFile` 与反编译上下文；缺失子模块一律标 `Unknown`。

## 2. 静态安全与故障隔离
- **严禁执行目标代码**：禁止 `Assembly.Load*`、`AssemblyLoadContext.Load*`、`Activator.CreateInstance`、`MethodBase.Invoke`、`RunClassConstructor`、`NativeLibrary.Load`。仅用 `PEReader` / `MetadataReader` / `ICSharpCode.Decompiler.Metadata.PEFile`。
- **PE 预检与资源护栏**：校验 DOS/PE 头与 `HasMetadata`（非托管归类 `NativeSkipped`）；单方法 IL 上限 16 MB、EH 上限 10,000、签名递归上限 `MaxSignatureDepth = 64`。
- **`SafeArchiveExtractor`（禁直调 `ZipFile.ExtractToDirectory`）**：
  - 防 ZIP Slip（规范化 + 根路径前缀校验）、拒符号链接（`S_IFLNK` / 重解析点）、80 KB 流式解压不信 Zip Header `Length`。
  - 默认上限：`MaxNestingDepth = 4`、`MaxSingleFileBytes = 256 MB`、`MaxTotalExtractedBytes = 4 GB`、`MaxEntryCount = 20,000`、`MaxCompressionRatio = 100.0`（仅 >1 MB 生效）、`PerArchiveTimeout = 120 s`。
  - 临时目录：`%LOCALAPPDATA%\NetPeek\Temp\session_<guid>\`；CLI 默认即删；GUI 会话保留供按需 Diff，切换/退出清理，启动清扫 >24h 孤儿目录。
- **隐私与 Dataverse**：零外联、零客户 DLL 入库；`SecureConfiguration` / `Configuration` 仅保存 SHA-256 指纹与存在标志，全程脱敏显示。

## 3. 7 层差异引擎与 IL 标准化
1. **L1 文件配对**：精确相对路径 → 唯一 `(Name, PublicKeyToken)`（`Heuristic`）→ 同名多版本按 `(Name, PublicKeyToken, Version)` 隔离。
2. **L2 全模块 SHA-256**：主/子模块哈希全一致 → `Unchanged (Exact)`；任一 `.netmodule` 缺失 → `Unknown`。
3. **L3 Metadata 全量比对**：剔除 MVID/TimeDateStamp/PDB 诊断后，比对 Identity、References、Types、Inheritance、Generics、Method/Param/Field/Property/Event、CustomAttributes、P/Invoke、Resources（含内容 SHA-256）。
4. **L4 四步成员配对**：① 精确签名（`Exact`）→ ② 同名唯一剩余（`Heuristic`）→ ③ 唯一 `NormalizedILHash`（`Heuristic`）→ ④ 保底报 `Removed`/`Added`。
5. **L5 Normalized IL**：`INITLOCALS` + 解码 `LOCALS` + Token 语义解析（`Method`/`Field`/`Type`/`ldtoken`/`calli`/`ldstr`）+ IEEE-754 位模式浮点常量 + 长短操作码归并 + 分支目标转指令索引 `I{n}` + 异常处理区域标准化 + `PerModuleTokenCache` 缓存；再算 SHA-256。
6. **编译器生成成员三级归并**：L1（async/iterator/唯一调用图）折叠至源方法（`Normalized`）；L2（共享闭包等）独立保留比较（`Heuristic`）；L3（畸形/解析失败）标 `Unknown`。
7. **L6/L7 按需反编译**：仅在用户点击或请求时做 C#/IL 反编译 + `MyersTextDiffService` 双栏同步 Diff；Metadata/IL 全一致仅二进制不同标 `CompilationNoise`。

## 4. 存储、缓存与并发
- **SQLite 数据库**：`%LOCALAPPDATA%\NetPeek\Cache\netpeek-cache.db`（WAL、`synchronous=NORMAL`、`temp_store=MEMORY`、`busy_timeout=5000`、`foreign_keys=ON`），写操作经 `SemaphoreSlim(1,1)` 串行；启动 `quick_check(1)`，遇 `SQLITE_CORRUPT`/`SQLITE_NOTADB` 自动改名备份并重建。
- **核心表**：`SchemaMigrations`、`FileHashCache`（L1）、`AssemblyCache`（L2+L3 GZip，键含 `FileHash + EngineVersion + AnalysisVersion + OptionsHash`）、`ComparisonSessions` / `ComparisonResults`（L5）、`IndexedAssemblies` + `SymbolReferences` + `SearchIndex` FTS5（L6，`unicode61 tokenchars '._$<>'`）。
- **TOCTOU 双检**：分析前后比对 `FileSize` 与 `LastWriteTimeUtc`，变化则丢弃缓存写并重试一次。
- **配额与 LRU**：SQLite 缓存配额 `CacheMaxSizeMb` 默认 `512 MB`（`64–4096 MB`），按 `LastAccessedAtUtc` LRU 淘汰并按需 `PRAGMA incremental_vacuum`；反编译内存 LRU 上限 `128 MB`（按字节计费，附带 `SymbolReferenceSpan` 供 `F12`/`Ctrl+Click` 零二次反编译跳转）。
- **用户偏好**：`UserPreferencesStore` 原子写（含 `RecentOpenEntries` MRU 上限 15 条，按路径去重并区分 `File`/`Folder`/`SolutionZip`）。
- **有界并发**：批量比对 `Parallel.ForEachAsync`（`Clamp(ProcessorCount, 2, 8)`）；反编译 `SemaphoreSlim(2,2)`（>15 MB 自动串行）。

## 5. UI 设计规范（Cool Graphite）
- **布局**：4px 网格；36px `WindowChrome` 标题栏、默认 312px 左侧面板（`程序集`/`搜索`/`差异`/`DV`）、28px 树行高 / 32px 表格行高、2px 语义状态竖条 + Tabular 数字徽标；禁彩色渐变、发光、`DropShadowEffect` 文本效果与 Emoji 图标。
- **主题令牌**（严禁视图层硬编码色值，统一 `Tokens.Light.xaml` / `Tokens.Dark.xaml`）：

| Token | Light（默认） | Dark |
| --- | --- | --- |
| `Surface.Deep` / `Window` / `Editor` | `#F1F3F6` / `#F7F8FA` / `#FFFFFF` | `#0E1013` / `#131518` / `#15181C` |
| `Surface.Card` / `Raised` | `#FFFFFF` / `#EAECEF` | `#191D22` / `#22272E` |
| `Text.Primary` / `Secondary` / `Muted` | `#15191E` / `#4E5866` / `#6E7887` | `#E8EDF2` / `#9CA6B2` / `#76818F` |
| `Accent` | `#2563EB` | `#3B82F6` |
| `Added` / `Removed` / `Modified` | `#15803D` / `#C81E1E` / `#B45309` | `#3FB97C` / `#E05252` / `#D99B26` |
| `CompilationNoise` / `Unknown` | `#64748B` / `#7E22CE` | `#7D8896` / `#C084FC` |

- **UI 性能**：`TreeView`/`ListView`/`DataGrid` 全开 `VirtualizingStackPanel`（`Recycling` + `Pixel`）+ 惰性展开 + `Channel<T>` 50ms 批刷 + `CancellationToken` 取消。

## 6. 扩展与 CLI 契约
- **CLI 退出码优先级**：`2`（失败/异常）> `3`（含 `Unknown`）> `1`（有真实差异）> `0`（无实质差异）。
- **预留扩展**：`Adapters/D365FO`（P5）待提供真实 F&O 样例后经 `IPlatformAdapter` 独立接入。
