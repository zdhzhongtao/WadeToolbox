# NetPeek Task 0 技术验证原型实测报告 (SPIKE-REPORT.md)

> 验证日期：2026-12-29
> 源码位置：`spikes/NetPeek.Spikes/`（可丢弃原型，不进入正式发行代码）
> 运行环境：AMD Ryzen 7 H 255 @ 3.79 GHz（6 逻辑核心可见）/ 20.00 GB 可用内存 / Windows 10.0.26200 X64 / .NET 10.0.16 / Release 配置

---

## 1. Spike 1：多模块程序集（`.netmodule`）读取与反编译验证

### 验证方法
使用本机 Roslyn `csc.dll` 现场编译真实多模块程序集：
1. `-target:module` 编译 `SubModule.netmodule`（3,072 B，定义 `Demo.MultiMod.ModuleCalculator`）。
2. `-target:library -addmodule:SubModule.netmodule` 编译主程序集 `MainHost.dll`（3,584 B，定义 `Demo.MultiMod.HostRunner` 并调用 `ModuleCalculator`）。
3. 分别使用 `System.Reflection.Metadata` (`PEReader`) 与 `ICSharpCode.Decompiler` (`9.1.0.7988`) 检查读取与反编译能力。

### 实测结果
- **`System.Reflection.Metadata`**：
  - `MainHost.dll`：`IsAssembly=True`，`AssemblyFiles` 完整检出 `SubModule.netmodule (ContainsMetadata=True, Hash=FFB9C95CF1DE2204...)`，`ExportedTypes` 完整检出 `Demo.MultiMod.ModuleCalculator (ImplKind=AssemblyFile)`。
  - `SubModule.netmodule`：`IsAssembly=False`，`TypeDefinitions` 完整检出 `Demo.MultiMod.ModuleCalculator (Methods=3)`。
- **`ICSharpCode.Decompiler 9.1.0.7988`（关键发现）**：
  - 直接调用 `new CSharpDecompiler(mainDllPath, settings).DecompileWholeModuleAsString()` **仅反编译 `MainHost.dll` 自身类型**（`HasHostRunner=True, HasModuleCalculatorInMain=False`），**不会自动合并反编译外部 `.netmodule` 类型**。
  - 使用 `new PEFile(netmodulePath)` 配合宿主 `UniversalAssemblyResolver(mainDllPath, throwOnError: false, ...)` 构造 `CSharpDecompiler(peFile, resolver, settings)` 独立反编译 `.netmodule` **完全成功**（`HasModuleCalculator=True`，长度 292 字符，C# 还原准确）。

### 架构决策
1. NetPeek 元数据层必须解析主模块的 `AssemblyFiles` 表，显式发现、哈希并挂载全部关联 `.netmodule`。
2. 多模块比对时必须计算全模块联合哈希；若任一声明的 `.netmodule` 缺失，强制标记 `Unknown (MissingNetModule)`，严禁判定为 `Unchanged`。
3. 反编译服务按模块维度管理 `PEFile` 实例，点击来自 `.netmodule` 的类型时路由至对应模块反编译上下文。

---

## 2. Spike 2：IL 归一化与编译噪声隔离验证

### 验证方法
使用 Roslyn `csc.dll`（`-optimize+ -deterministic-`）现场编译 4 份真实 C# 程序集，覆盖泛型类/泛型方法、`MethodSpec`、`TypeSpec`、`MemberRef`、`ldtoken (typeof(T))`、`async/await` 状态机、Lambda 闭包、`try/catch/when(filter)/finally`、`double.NaN`、`switch` 跳转、自定义特性与嵌入式资源：
- `SampleA1.dll` 与 `SampleA2.dll`：完全相同源码连续编译两次（产生不同 SHA-256 与不同 MVID）。
- `SampleShift.dll`：在目标类前插入 `TokenShifterDummy` 导致全文件所有 Metadata Token 整体后移。
- `SampleEdit.dll`：仅修改 `ComputeScore` 中一行表达式（`total += item;` → `total += item * 2;`）。

### 实测结果

| 对比用例 | 二进制 SHA-256 | MVID | Unchanged | Modified | Added | Removed | Unknown | 结论 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **Case 1：同源码编译两次 (A1 vs A2)** | 不同 | 不同 | **10** | **0** | **0** | **0** | **0** | 通过：代码变化数为 0，准确隔离编译噪声 |
| **Case 2：Token 整体移位 (A1 vs Shift)** | 不同 | 不同 | **10** | **0** | **2** *(新类方法)* | **0** | **0** | 通过：原有 10 个逻辑方法 0 误报 |
| **Case 3：单方法一行修改 (A1 vs Edit)** | 不同 | 不同 | **9** | **1** *(`ComputeScore`)* | **0** | **0** | **0** | 通过：精准定位到目标方法 |

---

## 3. Spike 3：500 vs 500 DLL 性能与内存摸底

在 Release 配置、6 并发线程下执行了两组大规模真实 .NET Runtime/SDK DLL 压测：

### 3.1 极限超大语料压测（优化前：无模块级 Token 缓存，总计 3.33 GB / 1000 DLL）
- 语料：SourceA = 500 DLL（1,668.0 MB），SourceB = 500 DLL（1,668.0 MB），总计 **3,336.0 MB**（为计划 1GB 目标的 3.3 倍），最大单文件 `FSharp.Compiler.Service.dll`（41.76 MB）。
- **最坏情况全量冷索引（500 巨型 DLL，4,008,622 个方法）**：
  - 耗时：**81.81 s**（峰值内存 **448.2 MB**，Unknown = **0**）。
  - 发现瓶颈：IL 解码中重复调用 `SignatureDecoder` 解析同一 `MemberRef`/`TypeRef`，每方法 CPU 均值约 109 µs。
- **冷缓存 500v500 目录比对（22 修改 / 5 新增 / 5 删除）**：总耗时 **53.11 s**，报告生成 **2 ms**，峰值内存 **560.7 MB**。

### 3.2 校准语料压测（加入模块级 `PerModuleTokenCache` + SQLite L1/L3 缓存）
- 语料：SourceA = 500 DLL（378.0 MB），SourceB = 500 DLL（378.0 MB），总计 **755.9 MB**（代表性企业目录分布，含 15 个 4~22MB 大程序集 + 485 个常规程序集）；单大文件样本 `Microsoft.CodeAnalysis.CSharp.dll`（18.46 MB，44,495 方法）。

| 压测场景 | 实测总耗时 | 比对阶段耗时 | 报告生成耗时 | 峰值工作集 | 计划目标 | 达标情况 |
| --- | --- | --- | --- | --- | --- | --- |
| **S1：最坏全量冷索引 500 DLL（821,572 方法）** | **31.91 s** | Meta+IL CPU 53.1s (64 µs/方法) | — | **571.7 MB** | < 180 s / < 4 GB | **远超目标**（TokenCache 提速 **1.7×**） |
| **S2：冷缓存 500v500 目录比对（22 改 / 5 增 / 5 删）** | **21.65 s** | 19.45 s（DB 存 2.17s） | **4 ms** | **720.0 MB** | ≤ 180 s / ≤ 4 GB | **远超目标（8.3× 余量）** |
| **S3：热缓存 500v500（100% L1+L3 命中）** | **3.22 s** | 0.25 s（全量预读 DB 2.96s） | **1 ms** | **752.3 MB** | ≤ 30 s / ≤ 4 GB | **远超目标（9.3× 余量）** |
| **S4：部分变化（+10 新改 DLL）** | **4.00 s** | 1.14 s（DB 存 0.18s） | **< 1 ms** | **752.3 MB** | — | **优秀** |
| **S5：单个 ~20MB DLL 双侧全量比对（18.46 MB）** | **3.02 s** | 44,495 方法/侧，Unknown=0 | — | < 760 MB | ≤ 15 s | **远超目标（5× 余量）** |

### 优化洞察（将在 P2 正式实现中落地）
- 在 S3（热缓存）中，原型一次性 `SELECT` 加载了全部 `AsmIlCache`（耗时 2.96s），而实际比对仅耗 **0.25s**。正式版改为**按需查询仅哈希发生变化的 `FileHash` 的 L3 记录**，预计可将热缓存总耗时从 **3.22 s 进一步压降至 < 0.5 s**。
