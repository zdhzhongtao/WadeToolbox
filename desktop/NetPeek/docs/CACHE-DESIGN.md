# NetPeek 缓存与增量分析设计 (CACHE-DESIGN.md)

> Version: 1.0 (Task 0)
> 目标：**支持数百个 DLL 毫秒级热缓存命中、文件变更精确失效、算法升级自动失效、异常损坏自恢复。**

---

## 1. 六层版本化缓存体系

缓存数据统一由 `NetPeek.Storage`（SQLite WAL 模式 + 内存 LRU 二级缓存）管理，各层相互解耦并具备独立版本标识：

| 缓存层 | 存储位置 | 失效键（Cache Key） | 用途 | 阶段引入 |
| --- | --- | --- | --- | --- |
| **L1 文件哈希缓存** | SQLite `FileHashCache` | `(FilePath, FileSize, LastWriteTimeUtc)` → `SHA256` | 跳过未修改文件的磁盘全量读取 | P2 |
| **L2 程序集元数据缓存** | SQLite `AssemblyMetaCache` | `(FileHash, MetadataSchemaVersion)` | 复用类型、成员、引用、特性、资源元数据 | P2 |
| **L3 标准化 IL 缓存** | SQLite `MethodIlCache` | `(FileHash, IlNormalizerVersion, AnalysisOptionsHash)` | 复用方法级 `NormalizedILHash` 与归并结果 | P2 |
| **L4 反编译源码缓存** | 内存 LRU + SQLite `DecompileCache` | `(FileHash, MemberTokenOrKey, DecompilerEngineVersion, DecompilerOptionsHash)` | 避免重复反编译同一大类型/方法 | P1（内存）→ P2（持久化） |
| **L5 差异结果缓存** | SQLite `ComparisonCache` | `(SourceSetHashA, SourceSetHashB, DiffEngineVersion, OptionsHash)` | 复用完整比对会话及程序集对差异 | P2 / P3 |
| **L6 搜索全文索引** | SQLite FTS5 `SearchIndex` | `(FileHash, IndexSchemaVersion)` | 支撑类型/成员/字符串/代码全文检索 | P4 |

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
- **批量事务写入器（`SqliteWriteQueue`）**：
  - 分析工作线程只产出不可变分析结果，通过有界 `Channel<CacheWriteBatch>` 投递给单个后台写入协程。
  - 写入协程每累积 50 条或超过 200ms 开启一次事务批量 `INSERT OR REPLACE`，彻底消除多线程 `SQLITE_BUSY` 竞争。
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

### 5.3 容量控制与主动清理
- 默认磁盘缓存配额上限 `2 GB`（可配置），按 `LastAccessedAt` 执行后台 LRU 淘汰（每次淘汰至配额的 80%）。
- GUI 设置页与 CLI (`netpeek cache --clear` / `--stats`) 均提供查看缓存占用与一键清理能力。
