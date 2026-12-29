# NetPeek 程序集差异与 IL 标准化算法设计 (COMPARISON-ALGORITHM.md)

> Version: 1.0 (Task 0)
> 核心原则：**逐层过滤、严禁前置全量 C# 反编译、Token 完全去敏、不掩盖 Unknown。**

---

## 1. 七层逐层过滤比对管线

```mermaid
flowchart TD
    In["Source A / Source B (File / Folder / ZIP / NUPKG)"] --> L1["L1: File Pairing (相对路径 + Assembly Identity)"]
    L1 --> L2["L2: Multi-Module SHA-256 Hash Check"]
    L2 -- "全模块清单与哈希完全一致" --> Same["Unchanged (Confidence: Exact)"]
    L2 -- "任一 .netmodule 缺失" --> UnkMod["Unknown (MissingNetModule)"]
    L2 -- "哈希不同" --> L3["L3: Assembly & Module Metadata Diff"]
    L3 --> L4["L4: Type & Member Signature Pairing (4步规则)"]
    L4 --> L5["L5: Normalized IL & EH & Locals Comparison"]
    L5 -- "元数据/IL均一致，仅MVID/时间戳/PDB不同" --> Noise["CompilationNoise (Confidence: Normalized)"]
    L5 -- "存在真实方法/元数据/资源变化" --> L6["L6: Method-Level Difference Tree"]
    L6 -- "用户点击或按需请求时" --> L7["L7: On-Demand C# Decompile + Side-by-Side Myers Diff"]
```

---

## 2. L1 & L2：文件配对与多模块 SHA-256

### 2.1 配对优先级
1. **精确相对路径匹配**（忽略大小写，统一 `/` 分隔符）。
2. **同名不同路径 / 辅助 Assembly Identity 匹配**：对未配对项读取轻量 PE Assembly Identity `(Name, PublicKeyToken, Culture)`：
   - 若某侧仅有唯一同 `(Name, PublicKeyToken)` 候选，标注为“可能重命名/路径迁移”（`Confidence = Heuristic`）并进入比对；
   - 若存在多个同名不同版本或不同 `PublicKeyToken` 的程序集，按 `(Name, PublicKeyToken, Version)` 隔离配对，绝不混配；
   - 无法配对的分别输出 `Added` / `Removed`。

### 2.2 全模块 SHA-256 规则
- 读取主模块 `AssemblyFiles` 表中全部 `ContainsMetadata == true` 的 `.netmodule` 条目。
- 若所有模块均存在且每个模块文件的 SHA-256 逐一相等 → 直接判定 `Unchanged (Exact)`，跳过 L3～L7。
- 若任一子模块缺失 → 强制标记 `Unknown (MissingNetModule)`，绝不判定 `Unchanged`。
- 若主/子模块文件校验和存在差异 → 进入 L3。

---

## 3. L3：Metadata 全量比对

除剔除纯编译噪声字段（`MVID`、PE Header `TimeDateStamp`、Debug Directory / PDB 路径与 GUID）并单独留存诊断信息外，完整比较以下 16 项元数据：

1. **Assembly Identity**：`Name`、`Version`、`Culture`、`PublicKeyToken`、`AssemblyFlags`。
2. **Assembly References**：引用集合增删与目标版本/Token 变化。
3. **Type Definitions**：类型增删、`TypeKind`、`Visibility`、`RawTypeAttributes`（`Sealed` / `Abstract` / `Layout` / `Serializable` 等）。
4. **继承与接口**：`BaseType`、实现的 `Interfaces` 规范全名集合。
5. **Generic Parameters & Constraints**：泛型参数数量、协变/逆变标志、类型约束与特殊约束（`class`/`struct`/`new()`）。
6. **Method Signatures & Flags**：返回类型、参数类型/方向（`ref`/`out`/`in`）、`RawMethodAttributes`、`RawImplAttributes`。
7. **Parameter Defaults & Attributes**：参数默认值常量与参数级 Custom Attributes。
8. **Field Signatures, Flags & Constants**：字段类型、可见性、`initonly`/`literal` 标志、常量值与枚举底层值。
9. **Property & Event Signatures**：属性类型、索引器参数、getter/setter 绑定；事件委托类型与 add/remove/raise 绑定。
10. **Custom Attributes**：规范化解析固定参数与命名参数字节流（比较实际语义值而非 Token 编号）。
11. **P/Invoke (`ImplMap`)**：导入模块名、入口点名、字符集、调用约定、SetLastError 标志。
12. **Embedded / Linked Resources**（`ClaudePlan2.md` 强制要求）：
    - 比较 `Resource Name`、`Resource Type`、`Resource Length` 与 **`Resource Content SHA-256`**；
    - 缺失链接资源文件时标记 `Unknown`。

---

## 4. L4：四步成员配对规则

针对同类型下的成员（特别是重载方法），严格执行以下确定性配对，**禁止猜测**：

1. **Step 1（精确签名匹配）**：按 `DeclaringType + Name + GenericArity + NormalizedParameterTypes + NormalizedReturnType` 精确配对（`Confidence = Exact`）。
2. **Step 2（单同名签名修改识别）**：剩余未配对成员中，若同一名称在 A、B 两侧**各仅剩 1 个**，配对为“签名修改”（`ChangeCategory = Signature`，`Confidence = Heuristic` — UI 与报告显式标识启发式）。
3. **Step 3（多同名重载唯一指纹匹配）**：若同名重载存在多个候选，仅当 A 中某候选的 `NormalizedILHash` 在 B 候选集中**唯一匹配**（1-to-1 且无重复碰撞）时建立配对（`Confidence = Heuristic`）。
4. **Step 4（保底不猜测）**：仍无法唯一确定的成员，分别报告 `Removed` 与 `Added`。

---

## 5. L5：Normalized IL 标准化算法（核心）

### 5.1 设计原则
不同次编译或增加无关类型会导致所有 Metadata Token（`0x0600xxxx`、`0x0A00xxxx`、`0x7000xxxx` 等）整体偏移。因此 **严禁** 比较原始 IL 字节或原始 Token。

### 5.2 标准化步骤（单方法粒度）
输入：`(MetadataReader mr, MethodBodyBlock body, PerModuleTokenCache cache)`

1. **头部元数据规范化**：
   - `INITLOCALS=0|1`（`body.LocalVariablesInitialized`）。
   - `LOCALS=[type0,type1,...]`：通过 `SignatureDecoder` 解码 `body.LocalSignature` 全部局部变量类型（含 `pinned`、`modreq`/`modopt`、`byref`、`pointer`、泛型参数 `!n`/`!!n`）。
2. **ECMA-335 完整指令流解码与 Operand 解析**（覆盖 `ClaudePlan2.md` 全部要求）：
   - **`MethodDef` / `MemberRef` / `MethodSpec`**：解析为 `[Assembly]DeclaringType::Name<TypeArgs>(ParamTypes):ReturnType`（显式保留 `vararg` 哨兵参数及泛型方法实例化参数）。
   - **`FieldDef` / `MemberRef(Field)`**：解析为 `[Assembly]DeclaringType::FieldName:FieldType`。
   - **`TypeDef` / `TypeRef` / `TypeSpec`**：解析为规范全限定名，泛型参数明确区分类型级 `!{pos}`（Owner=Type）与方法级 `!!{pos}`（Owner=Method）。
   - **`ldtoken`**：按目标句柄类型（Type/Method/Field）完整解析为语义名称。
   - **`calli` (`StandaloneSignature`)**：解码独立方法调用约定与参数/返回签名。
   - **`ldstr` (`UserString`)**：读取实际 UTF-16 字符串内容（长度前缀转义防止注入歧义）。
   - **浮点数常量（`ldc.r4` / `ldc.r8`）**：按 IEEE-754 原始位模式编码为 `r4:0x{uint32:X8}` / `r8:0x{ulong:X16}`，精确区分 `+0.0` vs `-0.0`、不同 `NaN` 负载与精确尾数。
   - **数值与局部变量槽**：短格式指令与长格式操作码规范化（如 `br.s` → `br`、`ldarg.s` → `ldarg`、`ldloc.s` → `ldloc`），消除因跳转距离或槽位编码变化引入的噪声。
3. **分支目标指令索引化（严禁使用原始字节偏移）**：
   - 第一遍解码建立 `byteOffset → instructionIndex` 映射表。
   - 第二遍将所有 `br`/`brtrue`/`brfalse`/`beq`/`leave`/`switch` 目标偏移量全部替换为 `I{instructionIndex}`（若目标偏移未落在合法指令边界则标记 `Unknown`）。
4. **异常处理区域（Exception Regions）标准化**：
   - 对每个 `ExceptionRegion` 编码：`Kind (Catch/Filter/Finally/Fault)` + `TryStartIdx..TryEndIdx` + `HandlerStartIdx..HandlerEndIdx` + `CatchTypeFullName`（Catch）或 `FilterStartIdx`（Filter）。
5. **SHA-256 指纹**：对规范化文本流计算 UTF-8 SHA-256 作为 `NormalizedILHash`。
6. **性能优化（基于 Task 0 Spike 洞察）**：
   - 每个模块维护 `PerModuleTokenCache`（按 `EntityHandle` 整数值缓存已解析的签名字符串），消除重复 `SignatureDecoder` 解析，预期降低 5x～10x IL 标准化 CPU 耗时。

### 5.3 编译器生成成员三级归并策略

落实 `ClaudePlan2.md` 三级识别要求：

| 级别 | 识别条件 | 处理策略 | 置信度 |
| --- | --- | --- | --- |
| **Level 1（明确关联源方法）** | 方法携带 `AsyncStateMachineAttribute` / `IteratorStateMachineAttribute` / `AsyncIteratorStateMachineAttribute`，或本地函数/闭包通过唯一调用图清晰回溯至唯一源方法 | 将生成类型/方法体指纹按确定性顺序折叠进源方法的 `CombinedNormalizedILHash` 中统一比较；源方法若展示差异，同步展示关联状态机变化 | `Normalized` |
| **Level 2（识别为生成成员但无法唯一关联源方法）** | 携带 `CompilerGeneratedAttribute`（如共享 `<>c` 静态缓存闭包或匿名类型），无法唯一锁定单个源方法 | **不忽略**！剥离易漂移编号前缀外仍保留签名+规范化 IL 独立比较，并归类展示于所属类型下 | `Heuristic` |
| **Level 3（无法可靠识别或解析失败）** | 畸形 IL、非法跳转目标、损坏签名、无法解码的自定义元数据或混淆状态机 | 显式标记 `DifferenceType = Unknown`、`Confidence = Unknown`，并在 UI 与报告中列出具体诊断原因 | `Unknown` |

---

## 6. 编译噪声隔离与语义判定矩阵

| Binary Hash | Metadata Diff | Normalized IL Diff | Resource/Ref Diff | 最终分类 |
| --- | --- | --- | --- | --- |
| 相同（全模块） | 跳过 | 跳过 | 跳过 | `Unchanged (Exact)` |
| 不同 | 无（仅 MVID/Timestamp/PDB） | 无 | 无 | `CompilationNoise (Normalized)` |
| 不同 | 有（签名/特性/标志位等） | 无或有 | 无或有 | `Modified`（细分为 `Metadata` / `Signature` / `Attribute` / `IL` 等） |
| 不同 | 无 | 有 | 无 | `Modified (IL, Normalized)`（即使可能是不同编译器优化，因无法证明语义等价，严格保留差异） |
| 任意 | 任一环节解析异常/缺模块 | — | — | `Unknown (Unknown)` |

---

## 7. Spike 2 实测验证结果摘要

在 .NET 10.0.16 Release 环境下使用 Roslyn 实编 4 份含泛型、`async/await`、Lambda、`try/catch/filter/finally`、`ldtoken`、`double.NaN`、`switch`、自定义特性的 DLL 实测：
- **同源码非确定性编译两次（SHA-256 与 MVID 均不同）**：`Unchanged=10, Modified=0, Added=0, Removed=0, Unknown=0`（0 误报）。
- **前置插入无关类导致全文件 Metadata Token 漂移**：`Unchanged=10, Modified=0, Added=2 (新类方法), Removed=0`（0 误报）。
- **仅修改 `ComputeScore` 一行表达式**：`Unchanged=9, Modified=1, Added=0, Removed=0`，精确命中 `OrderProcessor<T>::ComputeScore`。
