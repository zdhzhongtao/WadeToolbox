# NetPeek 缓存与增量分析设计 (CACHE-DESIGN.md)

> Version: 0.1.0 (已定稿，与代码对齐)
> 目标：**支持数百个 DLL 毫秒级热缓存命中、文件变更精确失效、算法升级自动失效、异常损坏自恢复。**

---

## 1. 六层版本化缓存体系

缓存数据统一由 `NetPeek.Storage`（SQLite WAL 模式 + 内存 LRU 二级缓存）管理，各层相互解耦并具备独立版本标识：

| 缓存层 | 存储位置 | 失效键（Cache Key） | 用途 | v0.1.0 状态 |
| --- | --- | --- | --- | --- |
| **L1 文件哈希缓存** | SQLite `FileHashCache` | `(FilePath, FileSize, LastModifiedTicks)` → `Sha256` | 跳过未修改文件的磁盘全量读取 | 已实现 |
| **L2 + L3 元数据与标准化 IL 缓存** | SQLite `AssemblyCache`（GZip `PayloadGzip`） | `(FileHash, EngineVersion, AnalysisVersion, OptionsHash)` | 复用完整 `AssemblyModel` 与全部方法 `NormalizedILHash` | 已实现 |
| **L4 反编译源码缓存** | 内存字节计费 LRU（`IcsDecompilerService`） | `(ModulePath, Token, Lang, OptionsHash)` | 避免重复反编译同一大类型/方法（上限 128 MB） | 已实现（持久化磁盘 L4 列为后续增强） |
| **L5 差异会话与明细** | SQLite `ComparisonSessions` / `ComparisonResults` | `SessionId` | 支持历史比对会话列表与结果回放 | 已实现 |
| **L6 搜索全文索引与引用图** | SQLite FTS5 `SearchIndex` + `SymbolReferences` + `IndexedAssemblies` | `(FileHash, IndexVersion)` | 支撑类型/成员/字符串/代码全文检索与引用分析 | 已实现 |

---

## 2. 缓存键与版本失效规范

根据计划要求，所有分析缓存的有效键严格遵守：

```
CacheKey = FileHash
         + EngineVersion        (如 ICSharpCode.Decompiler 程序集版本)
         + AnalysisVersion      (如 NetPeek ILNormalizer / DiffEngine 算法语义版本)
         + AnalysisOptionsHash  (序列化规范化后的选项 SHA-256 前 16 位)
```

### 2.1 多模块程序集（.netmodule）哈希规则
对于包含关联 `.netmodule` 的程序集，其**有效内容哈希（CompositeAssemblyHash）**定义如下：
1. 读取主模块 `AssemblyFile` 表，列出所有 `ContainsMetadata == true` 的子模块名（按 Ordinal 排序）。
2. 逐一检查同目录/搜索路径下的子模块文件：
   - 若任一子模块缺失：标记该程序集 `AnalysisStatus = Unknown`（原因：`MissingNetModule`），**禁止**判定为 `Unchanged`，且**不写入**有效“完整比对通过”缓存。
   - 若全部存在：分别计算主模块与各子模块的 SHA-256，按 `mainHash + "|" + sorted(moduleName + "=" + moduleHash)` 再次计算 SHA-256 作为 `CompositeAssemblyHash`。

---

## 3. 文件分析快照与写入期间完整性校验（TOCTOU 防护）

落实 `ClaudePlan2.md` 的文件分析快照要求，每次分析单文件均执行“前后双检”：

```
1. StartSnapshot = CaptureStat(filePath) -> (FileSize, LastWriteTimeUtc, AnalysisStartTime)
2. 以 FileShare.Read 打开文件流，流式计算 SHA-256 并加载元数据 / IL
3. EndSnapshot = CaptureStat(filePath) -> (FileSize, LastWriteTimeUtc, AnalysisEndTime)
4. 完整性判定：
   if (StartSnapshot.FileSize != EndSnapshot.FileSize ||
       StartSnapshot.LastWriteTimeUtc != EndSnapshot.LastWriteTimeUtc)
   {
       // 文件在分析期间被外部修改（如正在构建输出）
       DiscardCacheWrite();
       RetryOnce(); // 若重试仍变化，则标记 AnalysisStatus = Failed (FileModifiedDuringAnalysis)
   }
```

- 只有通过双检的 `AnalysisSnapshot` 才允许写入 SQLite 缓存。
- 若遇到 `IOException`（文件正被编译进程独占锁），执行短暂指数退避（100ms / 300ms）后仍失败则记录为失败项，不阻塞其他文件。

---

## 4. SQLite 工程配置与并发策略

- **单写多读 WAL 模式**：
  - `PRAGMA journal_mode = WAL;`
  - `PRAGMA synchronous = NORMAL;`
  - `PRAGMA temp_store = MEMORY;`
  - `PRAGMA mmap_size = 268435456;`（256MB 内存映射读加速）
  - `PRAGMA busy_timeout = 5000;`
- **串行化写门禁（`_writeLock`）**：
  - `SqliteAnalysisCacheStore` 通过 `SemaphoreSlim(1, 1)` 串行化全部 SQLite 写入事务（开启 `WAL`、`synchronous=NORMAL`、`temp_store=MEMORY`、`busy_timeout=5000`、`foreign_keys=ON`），消除多线程 `SQLITE_BUSY` 竞争。
- **内存 LRU 缓存边界**：
  - 反编译文本内存 LRU 默认上限 `128 MB`（按字符字节数精确计费，非按条目数粗算），防止连续浏览 20 个超大类型导致内存膨胀。

---

## 5. Schema 迁移、损坏恢复与清理策略

### 5.1 版本迁移
- 使用 `SchemaMigrations(Version INT PRIMARY KEY, AppliedAt TEXT, Description TEXT)` 表与 `PRAGMA user_version` 双重记录。
- 启动时顺序执行增量 SQL 迁移脚本；若检测到数据库版本高于当前程序版本，自动降级为新文件名并提示用户，不破坏原库。

### 5.2 损坏自恢复
- 打开缓存数据库前执行 `PRAGMA quick_check(1)`；任何读/写操作捕获 `SqliteException` 且错误码为 `SQLITE_CORRUPT (11)` 或 `SQLITE_NOTADB (26)` 时：
  1. 关闭连接池（`SqliteConnection.ClearAllPools()`）。
  2. 将损坏文件重命名为 `cache.db.corrupt.<timestamp>`（保留最近 1 份供诊断，删除更早备份）。
  3. 自动重建干净数据库并在状态栏温和提示“缓存已自动重建”，绝不崩溃。

### 5.3 主动清理与后续演进
- GUI 顶栏「清缓存」按钮与 CLI (`netpeek cache --clear` / `--stats`) 均提供查看缓存占用与一键清理能力。
- 磁盘配额自动 LRU 淘汰（例如 2 GB 上限）与持久化磁盘 L4 反编译缓存计划在后续版本按需补充。
