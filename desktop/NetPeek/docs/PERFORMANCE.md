# NetPeek 性能设计与基准方案 (PERFORMANCE.md)

> Version: 0.1.0 (已定稿，与代码对齐)
> 核心原则：**严禁前置全量反编译；按需解析、有界并行、流式 I/O、基于实测数据持续优化，绝不以牺牲准确性换取速度。**

---

## 1. 基准测试规范定义（明确口径）

遵循 `ClaudePlan.md` §13.4 与 `ClaudePlan2.md` 性能测试补充，正式确立 500 DLL 性能口径：

| 维度 | 明确定义 |
| --- | --- |
| **规模口径** | Source A = 500 个 DLL，Source B = 500 个 DLL（两边总计 **1,000 个 DLL**，总体积约 **1 GB**） |
| **构建配置** | `Release` 配置（`.NET 10`） |
| **包含范围** | 含文件配对、全模块 SHA-256、未命中哈希文件的 Metadata 读取、Normalized IL 标准化与指纹计算、SQLite 缓存读写、方法级差异汇总 |
| **分项计时** | 必须分开记录：① 文件发现与配对、② SHA-256 哈希、③ Metadata 与 IL 标准化、④ 差异计算、⑤ SQLite 读写、⑥ 报告生成（HTML/CSV）；ZIP 场景另行单独记录解压耗时 |
| **不包含项** | 批量比对阶段**不包含**全量 C# 反编译（C# 反编译严格按需在用户点击差异方法时触发） |
| **三种状态** | 强制分别实测：**冷缓存**、**热缓存**、**部分变化（如 10～25 个 DLL 变更 + 增删）** |

---

## 2. 本机基准硬件与 Task 0 实测基线

- **CPU**：AMD Ryzen 7 H 255 w/ Radeon 780M Graphics @ 3.79 GHz（测试进程可见 6 逻辑核心）
- **RAM**：20.00 GB 可用物理内存
- **存储**：本地 NVMe SSD（C:）
- **OS**：Microsoft Windows 10.0.26200 (x64)
- **Runtime**：.NET 10.0.16（Release）

| 指标场景 | 计划初始目标 | Task 0 实测结果（756MB / 1000 DLL） | 极限加压实测（3.33GB / 1000 DLL） |
| --- | --- | --- | --- |
| 500v500 首次冷缓存比对 | ≤ 180 s (3 min) | **21.65 s**（报告 4 ms） | **53.11 s**（报告 2 ms） |
| 500v500 最坏情况 100% 变更冷全量索引 | ≤ 180 s | **31.91 s**（821,572 方法） | **81.81 s**（4,008,622 方法，无缓存） |
| 500v500 热缓存比对 | ≤ 30 s | **3.22 s**（按需查 L3 优化后预计 < 0.5 s） | — |
| 500v500 部分变化（+10 修改） | — | **4.00 s**（比对 1.14 s） | — |
| 单个 ~20MB DLL 比对 | ≤ 15 s | **3.02 s**（`Microsoft.CodeAnalysis.CSharp.dll` 18.46 MB，44,495 方法） | — |
| 峰值内存（Working Set） | ≤ 4,096 MB (4 GB) | **752.3 MB** | **560.7 MB** |

> 注：以上数据均为 Task 0 原型实测值，后续 P2/P3 完整功能上线后将以正式版（含完整 Metadata 属性/资源/PInvoke 比对）重新执行 1GB 标准语料复测并更新本表。

---

## 3. 关键性能工程机制

### 3.1 分级并发与内存控制（v0.1.0 实现）
- **I/O + SHA-256 + Metadata + IL 池**：`AssemblyComparisonEngine` 使用 `Parallel.ForEachAsync` + `MaxDegreeOfParallelism = Math.Clamp(Environment.ProcessorCount, 2, 8)`（可在 CLI `--parallel` 配置）。
- **大程序集重型反编译池**：`IcsDecompilerService` 内置 `SemaphoreSlim(2, 2)`；单文件 > 15 MB 的反编译任务获取 2 个许可（强制串行），并配合 128 MB 字节计费内存 LRU 缓存控制驻留内存。

### 3.2 热路径算法优化（已通过 Spike 实测验证）
1. **Per-Module Token Memoization**：单模块内缓存 `EntityHandle(int) → CanonicalName(string)`，Spike 实测使单方法 IL 标准化 CPU 成本从 `109 µs` 降至 `64 µs`（直接提速 **1.7×**）。
2. **按需 L3 SQLite 查询**：仅对 SHA-256 不同的文件对按键批量查询 `AsmIlCache`，避免全库预加载。
3. **零拷贝流式哈希**：使用 `SHA256.HashData(FileStream)`（.NET 10 硬件加速 SHA-NI），无需将整个大文件载入托管数组即可完成初筛。
4. **`PEReader` 元数据按需读取**：批量扫描仅用 `PEStreamOptions.Default` 顺序读取 `Metadata` 与方法体，分析完单文件立即 `Dispose()` 释放句柄与缓冲，保持低 GC 驻留。

### 3.3 UI 线程 60fps 响应保障
- 全部文件扫描、哈希、元数据读取、IL 标准化、反编译与报告生成均运行在后台线程池，零同步等待（禁止 `.Result` / `.Wait()`）。
- 所有耗时任务绑定 `CancellationTokenSource`，切换选中类型或点击取消按钮时 < 50ms 响应。
- 树形（`TreeView`）与差异列表（`ListView`/`DataGrid`）全量开启 `VirtualizingStackPanel`（`Recycling` 模式）+ 惰性子节点加载 + 50ms 节流增量上屏。

---

## 4. P8 BenchmarkDotNet 持续回归（后续规划）
`benchmarks/NetPeek.Benchmarks`（`BenchmarkDotNet` 独立基准项目）延后至 P8 按需建立，届时固化以下微基准与端到端脚本：
- `IlNormalizerBenchmarks`：小/中/大方法 IL 标准化吞吐与字节分配（Allocation/op）。
- `MetadataReaderBenchmarks`：不同规模程序集元数据解析耗时。
- `EndToEndCompareScript`：PowerShell 一键 500v500 冷/热/部分变化回归脚本，自动输出 CPU/RAM/OS/Runtime 及分阶段耗时 Markdown 表格。
