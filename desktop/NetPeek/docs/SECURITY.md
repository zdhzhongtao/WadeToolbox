# NetPeek 安全与隔离设计 (SECURITY.md)

> Version: 0.1.0 (已定稿，与代码对齐)
> 核心原则：**只读静态分析、零代码执行、故障强隔离、隐私本地闭环。**

---

## 1. 程序集静态分析红线

NetPeek 处理的往往是来自生产/UAT 环境、第三方 ISV 或未知来源的 `.dll` / `.exe` / `.netmodule` / `.nupkg` / `.zip`，可能包含恶意构造的元数据或静态构造函数副作用。

### 1.1 强制禁止 API（CI 与静态扫描强制拦截）
在 `NetPeek.Core`、`NetPeek.Analysis`、`NetPeek.Storage`、`NetPeek.Cli`、`NetPeek.App` 中，**严禁**对目标文件调用以下任何 API：
- `Assembly.Load` / `Assembly.LoadFrom` / `Assembly.LoadFile` / `Assembly.UnsafeLoadFrom`
- `AssemblyLoadContext.LoadFromAssemblyPath` / `LoadFromStream`
- `Activator.CreateInstance` / `Type.GetType` 对目标类型的反射实例化
- `MethodBase.Invoke` / `RuntimeHelpers.RunClassConstructor`
- 任何托管或非托管 `LoadLibrary` / `NativeLibrary.Load` 对目标文件的加载

### 1.2 允许的静态读取通道
- **元数据读取**：仅使用 `System.Reflection.PortableExecutable.PEReader`（`PEStreamOptions.PrefetchMetadata` 或只读流）+ `System.Reflection.Metadata.MetadataReader`。
- **反编译读取**：仅使用 `ICSharpCode.Decompiler.Metadata.PEFile` + `CSharpDecompiler`（底层同样基于 `System.Reflection.Metadata`，纯静态读取）。
- **非托管与损坏 PE 预检**：
  1. 先校验 DOS Header (`MZ`)、PE Header (`PE\0\0`) 与 `PEReader.HasMetadata`。
  2. `HasMetadata == false` 时立即归类为 `NativeOrNonManaged`，给出明确提示，**绝不进入** .NET 元数据解析或反编译管线。
  3. 捕获 `BadImageFormatException`、`IOException`、`InvalidOperationException`、`OverflowException`，单文件隔离为 `AnalysisStatus.Failed` 或 `AnalysisConfidence.Unknown`。

---

## 2. 压缩包安全防护（ZIP / NUPKG / Dataverse Solution ZIP）

所有压缩包读取均通过统一的 `SafeArchiveExtractor`（位于 `NetPeek.Analysis.Archives`）执行，禁止直接调用 `ZipFile.ExtractToDirectory`。

### 2.1 防护矩阵

| 威胁类型 | 防护措施 |
| --- | --- |
| **ZIP Slip（路径穿越）** | 规范化每个 `ZipArchiveEntry.FullName`：禁止绝对路径、禁止盘符前缀、禁止 `..` 段；拼接目标根路径后校验 `Path.GetFullPath(dest).StartsWith(rootWithTrailingSep, StringComparison.OrdinalIgnoreCase)`。 |
| **符号链接 / 硬链接** | 检测 Unix ExternalAttributes (`S_IFLNK = 0xA000`) 与重解析点，直接拒绝并记录安全告警。 |
| **ZIP Bomb（高压缩比/膨胀炸弹）** | 流式按块复制（80KB buffer），**不信任** Zip Header 声明的 `Length`；实时累计实际解压字节数，超限立即中止流并删除临时文件。 |
| **嵌套压缩包炸弹** | 跟踪递归深度 `depth`，识别 `.zip` / `.nupkg` / `.snupkg` / `.msapp` 等内层压缩包，超深度立即停止递归并标记 `Unknown`（原因：`ArchiveNestingLimitExceeded`）。 |
| **文件数洪水攻击** | 跟踪累计条目数，超限中止并返回显式告警。 |
| **临时文件残留** | 每次解包使用 `%LOCALAPPDATA%\NetPeek\Temp\session_<guid>\` 隔离目录。CLI 与默认分析自动通过 `IAsyncDisposable` 即时删除；交互式 GUI 开启 `keepExtractedFiles` / `KeepExtractedArchives` 以支持会话期间点击插件与双栏 Diff 即时反编译，切换方案/比对时由 `CleanupUnusedRetainedTempDirs()` 自动清理，退出时由 `CleanupAllTemporaryWorkspaces()` 全量清理，启动时 `SafeArchiveExtractor.SweepOrphanedWorkspaces()` 清扫超过 24h 的孤立目录。 |

### 2.2 默认可配置阈值（`ArchiveSecurityOptions`）

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `MaxNestingDepth` | `4` | 覆盖常规 Solution ZIP → Package ZIP → NUPKG → 内部 DLL |
| `MaxSingleFileBytes` | `256 MB` | 单个被解压条目实际字节上限 |
| `MaxTotalExtractedBytes` | `4 GB` | 单次比对会话总解压字节上限 |
| `MaxEntryCount` | `20,000` | 单次会话最大条目总数 |
| `MaxCompressionRatio` | `100.0` | 仅对解压后 > 1MB 的文件强制检查（避免极小纯文本 JSON/XML 误报） |
| `PerArchiveTimeout` | `120 s` | 单个压缩包解压超时保护 |

### 2.3 流式读取优先策略
- 对于无需传递给外部路径接口的条目（如计算 SHA-256、读取 `PEReader` 元数据、解析 Dataverse `customizations.xml`），优先直接从 `ZipArchiveEntry.Open()` 经带字节上限的 `BoundedReadStream` 读入流/内存池，减少磁盘写入和临时文件暴露面。
- 仅对需要多模块同目录解析（`.netmodule`）或超大文件（> 32MB）按需落地到隔离临时目录，用毕即删。

---

## 3. 故障隔离与资源保护

### 3.1 单程序集故障隔离
批量任务中每个程序集均独立产出 `AssemblyAnalysisRecord`：
- `LoadStatus`: `Succeeded` / `NativeSkipped` / `CorruptedPE` / `MissingDependencyDegraded` / `TimedOut` / `Failed`
- `ErrorCode` & `DiagnosticMessage`
- `CanRetry`: `bool`
- 单个程序集抛异常绝不取消兄弟任务，统一汇总到“失败项”标签页与报告的 Failures 章节。

### 3.2 畸形元数据防御（Per-Assembly Guard）
- **方法体解码预算**：单方法最大 IL 字节数护栏（默认 16MB）、最大异常区域数（默认 10,000）、类型签名递归深度护栏（默认 `MaxSignatureDepth = 64`，防止自引用 TypeSpec 导致 `StackOverflowException`）。
- **单程序集超时**：通过关联 `CancellationTokenSource(perAssemblyTimeout)` 防止异常反编译进入死循环。
- **高风险隔离进程（演进预留）**：P0～P3 使用进程内带递归深度/内存预算保护的静态读取；若后续发现某些混淆/畸形样本触发第三方反编译引擎无法捕获的 `StackOverflowException` 或内存泄漏，可将 `IAssemblyWorker` 通过标准 IPC 切至受限子进程 `NetPeek.Worker.exe`（接口在 P0 已抽象为异步可取消契约）。

---

## 4. 隐私与客户数据保护

1. **Git 防泄漏**：仓库 `.gitignore` 默认忽略 `customer-samples/`、`*.db`、`*.nupkg`；测试夹具全部由 `NetPeek.TestAssets` 源码现编生成，绝不提交任何客户 DLL 或 Solution ZIP。
2. **零外联**：程序运行期无遥测、无云端反编译、无自动上传。
3. **日志脱敏**：默认日志仅记录文件路径（可配置哈希化）、程序集名、耗时、错误码与统计数；**严禁**将反编译源码、字符串常量内容、Dataverse Secure/Unsecure Configuration 明文写入日志文件。
4. **Dataverse 配置安全（P6 已落地）**：
   - `SecureConfiguration` 与 `Configuration`（Unsecure）仅存储 SHA-256 哈希指纹与布尔存在标志，不落盘、不输出明文；
   - UI 与 CLI 报告默认全程脱敏显示为 `[REDACTED - SHA256: <12位前缀>]`。
5. **本地缓存位置**：所有 SQLite 索引与缓存默认存放在 `%LOCALAPPDATA%\NetPeek\Cache\`，提供一键清理与按项目清理功能。
