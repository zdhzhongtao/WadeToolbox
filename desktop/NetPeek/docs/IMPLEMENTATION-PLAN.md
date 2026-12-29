# NetPeek 分阶段实施计划与风险清单 (IMPLEMENTATION-PLAN.md)

> Version: 1.0 (Task 0)
> 首个可用版本范围：**P0 ～ P3**（完成后先交付用户实测，再决定 P4～P7 优先级）。
> 强制纪律：每阶段必须完成 **编译 0 Warning / 0 Error → 单元测试 → 集成测试 → UI/性能验收 → 用户确认**，未经用户确认不进入下一阶段、不执行 `git commit`。

---

## 1. 阶段路线图总览

| 阶段 | 核心目标 | 交付物 | 验收门槛 |
| --- | --- | --- | --- |
| **Task 0** *(当前)* | 架构设计 + 3 项技术原型验证 | `spikes/` 验证结论 + 全部 `docs/*.md` | 用户审批架构、UI 与算法方案 |
| **P0** | 基础工程、元数据加载、依赖解析、WPF 骨架与程序集树 | `Core` + `Analysis.Metadata` + `App` 主框架 + 虚拟化树 + 双主题基础 | 加载 .NET Fx 4.x / .NET 8 / 10、损坏/非托管拦截、取消流畅 |
| **P1** | C#/IL 按需反编译、AvalonEdit 多标签阅读器、联动与缓存 | `Analysis.Decompiler` + 多标签/面包屑/前进后退/跳转定义/C#-IL 分栏 | 大类型不卡 UI、单成员异常隔离、内存 LRU 有效、视觉审查通过 |
| **P2** | 逐层差异引擎、Normalized IL、SQLite 基础缓存、双栏 Diff UI | `Analysis.IL` + `Analysis.Diff` + `Storage` (SQLite WAL) + Diff 视图 | 10 项差异回归 Golden Tests 全绿、二次编译 0 误报、缓存命中提速显著 |
| **P3** | 目录/ZIP/NUPKG 批量比对、ZIP 安全、CLI `compare`、HTML/CSV 报告 | `Analysis.Archives` + `NetPeek.Cli` + HTML/CSV 导出 | 500v500 性能达标、ZIP Slip/Bomb 拦截、CLI/GUI 结果与退出码 100% 一致 |
| **P4** | SQLite FTS5 全文搜索、字符串搜索、引用/调用关系分析 | `Storage.SearchIndex` + `Analysis.References` + 搜索/引用面板 | 增量索引、秒级检索定位、文件变更局部更新 |
| **P5** | D365 Finance & Operations 专项支持 | `Adapters.D365FO`（Package/Model 浏览、CoC/Handler 识别、X++ XML 并排） | **前置：需用户提供真实 F&O 样例**；不将 C# 伪装为 X++ |
| **P6** | Dataverse 插件与解决方案 ZIP 专项支持 | `Adapters.Dataverse`（IPlugin/CodeActivity、Step/Image 解析与脱敏比对） | **前置：需用户提供真实插件/Solution ZIP 样例** |
| **P7** | 代码导出 (.sln/.csproj)、嵌入式资源预览、历史 Session、CLI 补全 | 导出器 + 资源查看器 + `decompile/search/export` CLI | 导出失败单类型隔离、资源可预览另存、历史会话可回放 |

---

## 2. 首个可用版本（P0 ～ P3）详细任务拆分

### P0：基础架构与程序集加载
1. 建立 `NetPeek.slnx`、`Directory.Build.props`、`Directory.Packages.props` 及 5 个正式项目 + `Tests` / `TestAssets` 项目，同步挂入 `WadeToolbox.slnx`（按约定维护）。
2. 实现 `NetPeek.Core` 全部不可变领域模型与接口契约。
3. 实现 `NetPeek.Analysis.Metadata`：
   - 纯静态 `PEReader` 预检（识别托管 / 非托管 / 损坏 PE）
   - Assembly / Module / `.netmodule` 发现、Type / Method / Field / Property / Event / CustomAttribute / Resource / Reference 解析
   - 6 级优先级 `AssemblyDependencyResolver` 与解析诊断日志
4. 实现 `NetPeek.App` WPF 工程工作台基础（严格遵循 `docs/UI-DESIGN.md`）：
   - `WindowChrome` 极简顶栏 + 深浅双主题 `ResourceDictionary` + 全控件自定义模板（零默认 Aero）
   - 拖拽打开 DLL/EXE/文件夹、进度与取消指示器、虚拟化惰性展开程序集树、底部依赖日志/失败项面板
5. `NetPeek.Tests`：覆盖 .NET Fx 4.x / .NET 10 读取、多模块 `.netmodule` 读取、非托管 DLL 拦截、损坏字节流隔离、取消令牌测试；执行 XAML 静态审计与离屏渲染截图验收。

### P1：代码反编译与查看
1. 实现 `NetPeek.Analysis.Decompiler`：封装 `ICSharpCode.Decompiler`（C# 与 IL 输出）、按模块独立 `PEFile` 支持 `.netmodule`、反编译选项（Namespace / CompilerGenerated / Attributes / Async / Lambda / Properties-Events）、异步取消与单成员故障隔离。
2. 实现内存字节计费 LRU 反编译缓存（上限 128MB）。
3. 实现 `NetPeek.App` 多标签文档工作区：
   - AvalonEdit 定制深/浅语法高亮（C# & IL）、行号、代码折叠、当前行高亮、自动换行、字体缩放、页内查找高亮
   - 面包屑导航、前进/后退历史栈、符号点击/F12 跳转定义与成员
   - `C#` / `IL` / `C# | IL 双栏` 视图切换
4. 测试与视觉验收：普通 DLL、大型类型、`.netmodule` 类型反编译、取消中断、缓存命中测试与截图验收。

### P2：程序集差异引擎与 SQLite 基础缓存
1. 实现 `NetPeek.Storage`（SQLite WAL + `SchemaMigrations` v1 + 单写者批量事务队列 + 损坏自动重建 + 文件前后双检快照）。
2. 实现 `NetPeek.Analysis.IL`：
   - 完整 ECMA-335 IL 解码器（含 `MethodSpec` / `TypeSpec` / `MemberRef` / `ldtoken` / `calli` / `vararg` / 泛型参数 Owner & Position / IEEE-754 浮点精确编码）
   - 分支目标规范化为方法内指令索引 + 短长分支归并
   - 异常区域（Try/Handler/Filter/CatchType/Finally/Fault）+ LocalSignature + InitLocals 标准化
   - 三级编译器生成成员归并策略（显式状态机归并 / 独立命名规范化 / 无法识别标记 `Unknown`）
3. 实现 `NetPeek.Analysis.Diff`：
   - 文件配对、全模块 SHA-256、Metadata 全量比对（含标志位/泛型约束/常量/枚举/默认值/PInvoke/资源内容哈希）、4 步成员配对规则、编译噪声隔离、`AnalysisConfidence` 标定
   - Myers 行/词级文本差异算法（供按需 C# Side-by-Side Diff 使用）
4. 实现 `NetPeek.App` 差异工作区：差异树与分类过滤（Added / Removed / Modified / CompilationNoise / Unchanged / Unknown）、启发式/未知醒目徽标、双栏同步滚动 C# Diff 视图。
5. 建立 10+ 项 Golden 回归测试套件（完全覆盖计划 §7.10 全部 10 条验收项）。

### P3：文件夹、压缩包、批量比对与 CLI
1. 实现 `NetPeek.Analysis.Archives`：`SafeArchiveExtractor`（ZIP / NUPKG / Solution ZIP / 嵌套限制 / ZIP Slip / ZIP Bomb / 符号链接阻断 / 流式优先 / 临时目录自动清理）。
2. 扩展 `AssemblyComparisonEngine` 支持文件夹、ZIP、NUPKG 及混合源递归配对、并行调度、边算边显进度流。
3. 实现 `HtmlReportExporter` 与 `CsvReportExporter`（UTF-8 BOM / HTML 实体防 XSS、汇总指标、差异明细、置信度、失败清单、中文零乱码）。
4. 实现 `NetPeek.Cli`：`netpeek compare <sourceA> <sourceB> --report html|csv --out <path> --cache --verbose`，严格遵守退出码优先级 `2 > 3 > 1 > 0`，与 GUI 共用同一核心。
5. 端到端测试：500v500 性能实测、ZIP 安全攻击用例单测、CLI 与 GUI 一致性集成测试。

---

## 3. 需要用户提供的真实样例清单

- **P0～P3 阶段**：无需客户敏感文件；全部使用 `NetPeek.TestAssets` 自编样例与本机 .NET Runtime/SDK 程序集验证。（若您手头有非敏感的代表性复杂 .NET Fx 4.x 或含 `.netmodule` 的脱敏 DLL，也可随时提供以增强回归覆盖。）
- **P5（D365 F&O）启动前必须提供**：
  1. 实际 F&O `PackagesLocalDirectory` 目录结构样例（至少 1～2 个非敏感自定义/标准 Model 子目录）。
  2. 对应的 `Dynamics.AX.*.dll`（含 `.netmodule` 若存在）与本地 X++ 元数据 XML 样例（如 Class / Table / Form Extension XML）。
- **P6（Dataverse）启动前必须提供**：
  1. 真实插件程序集 DLL（含 `IPlugin` / `CodeActivity`）及可选 `.nupkg` Plugin Package。
  2. 真实导出的 Dataverse Solution ZIP（含 `customizations.xml`、`PluginAssemblies`、`SdkMessageProcessingSteps`、`SdkMessageProcessingStepImages` 等结构，可提前去除敏感业务值）。

---

## 4. 测试体系设计（Unit / Integration / Golden / Security / UI）

所有测试位于 `tests/NetPeek.Tests`（xUnit 2.9.3），测试样本由 `tests/NetPeek.TestAssets` 源码现编生成（零外部二进制提交）。

### 4.1 单元测试覆盖矩阵
- `MetadataReaderTests`：PE 预检、非托管 DLL 识别、损坏 PE 隔离、AssemblyRef/TypeDef/Method/Field/Property/Event/Attribute/Resource/PInvoke 读取、`.netmodule` 发现与缺失检测。
- `DependencyResolverTests`：6 级搜索顺序、同名不同版本隔离、`PublicKeyToken` 差异隔离、缺失降级日志。
- `IlNormalizerTests`：Token 漂移无关性、`MethodSpec`/`TypeSpec`/`MemberRef`/`ldtoken`/`calli`/`vararg`、泛型参数 `!n`/`!!n`、IEEE-754 浮点（`+0.0`/`-0.0`/`NaN`）、短长分支指令索引化、Try/Catch/Filter/Finally/Fault 异常区、InitLocals 与局部签名。
- `ArchiveSecurityTests`：ZIP Slip (`../../evil.dll`)、绝对路径条目、符号链接条目、高压缩比 ZIP Bomb、超嵌套深度（>4 层）、单文件超限、总解压字节超限、异常后临时目录零残留。
- `CacheStoreTests`：四元组版本键失效、文件前后双检快照（模拟分析期间文件被改写）、WAL 并发写队列、SQLite 损坏文件自恢复重建、LRU 磁盘淘汰。

### 4.2 差异引擎 Golden Regression Tests（P2 强制 10 项全绿）
1. `G01_IdenticalCopy_ExactUnchanged`：同一 DLL 复制比对 → `Unchanged (Exact)`。
2. `G02_SameSourceRebuild_ZeroCodeDiff`：同源码同 SDK 同配置编译两次（不同 MVID/时间戳）→ 代码变化数 = 0，归类 `CompilationNoise`。
3. `G03_SingleMethodBodyEdit_ExactPinpoint`：仅改 1 个方法体 → 精确命中该方法，其余方法 `Unchanged`。
4. `G04_AddedType_Detected`：新增类型 → `Added (Exact)`。
5. `G05_RemovedMethod_Detected`：删除方法 → `Removed (Exact)`。
6. `G06_ModifiedSignature_Detected`：修改方法参数/返回类型 → `Modified (Signature)`（单同名标注 `Heuristic`，多同名不猜测）。
7. `G07_ModifiedFieldAndConst_Detected`：修改字段类型/标志/常量值/枚举值 → `Modified (Metadata)`。
8. `G08_ModifiedCustomAttribute_Detected`：修改特性构造参数或命名参数 → `Modified (Attribute)`。
9. `G09_TokenOrderShift_ZeroFalsePositive`：前置插入无关类型导致全文件 Token 整体移位 → 原有方法 0 误报。
10. `G10_CorruptMethodBodyOrMissingNetModule_MarkedUnknown`：畸形 IL 或缺失 `.netmodule` → 强制标记 `Unknown`，CLI 退出码为 `3`。
11. `G11_ResourceContentChanged_SameLength`：同长度同名称嵌入式资源内容改 1 字节 → 命中 `Modified (Resource)`。
12. `G12_AsyncAndLambdaCompilerGen_Attributed`：异步状态机与闭包变更归并/独立识别，不遗漏变更。

### 4.3 集成与 UI 视觉门禁
- **跨框架集成**：覆盖 `.NET Framework 4.x`、`.NET 8`、`.NET 10` 目标程序集与多模块 `.netmodule`。
- **CLI / GUI 一致性**：对同一目录与 ZIP 样本分别跑 `IAssemblyComparisonEngine`（GUI 后端）与 `netpeek compare`，断言分类计数、明细与退出码 100% 一致；校验 HTML/CSV 中文字段 UTF-8 编码无乱码。
- **WPF UI 视觉与性能门禁**：P0/P1/P2 每阶段执行 XAML 静态审计（零硬编码色、零 Emoji、4px 网格、全控件状态完备）+ 离屏窗口渲染截图审查。

---

## 5. 技术风险与缓解矩阵

| 风险 | 严重度 | 实测/分析依据 | 缓解方案 |
| --- | --- | --- | --- |
| `.netmodule` 不能被 `CSharpDecompiler(mainDll)` 自动合并反编译 | 高 | **Spike 1 实测确认** | 显式扫描 `AssemblyFiles` 挂载全部模块，独立 `PEFile` 反编译；缺失任一模块标记 `Unknown` |
| 跨编译 Metadata Token 漂移导致大量误报 | 高 | **Spike 2 验证** | 全量 Token 解析为规范全限定名 + 指令索引分支标准化 |
| 匿名闭包/Lambda 编号受新增 Lambda 影响偏移 | 中高 | 编译器行为 | 实行三级归并策略：状态机按 Attribute 精确归并，无法归并者按规范签名独立比较并标注 `Heuristic`/`Unknown`，绝不静默丢弃 |
| 500 个 DLL 冷扫描内存暴涨或超时 | 高 | **Spike 3 实测验证** | 有界并发 + 逐层过滤（严禁全量 C# 反编译）+ 单写者 SQLite WAL 批处理 |
| 恶意/损坏元数据触发递归栈溢出或 OOM | 高 | 静态分析安全需求 | 签名递归深度上限 64、单方法 IL/EH 上限、单文件超时、未来可平滑切独立工作进程 |
| ZIP Bomb / ZIP Slip 攻击 | 高 | 压缩包处理安全需求 | `SafeArchiveExtractor` 强制路径归一化校验、无信任声明长度的流式实际字节计数与压缩比阻断 |
| 缺失依赖导致反编译大面积崩溃 | 中 | 常见生产环境缺少 GAC/私有依赖 | 6 级解析链 + `ThrowOnAssemblyResolveErrors=false` 降级，记录解析日志而不中断主流程 |
| 缓存陈旧或 SQLite 损坏 | 中 | 长期使用桌面端常见问题 | 四元组版本键 + 文件前后双检快照 + `quick_check` 损坏自动备份重建 |
| WPF 大树卡顿与 AI 味粗糙 UI | 中 | 桌面端核心体验 | 全量虚拟化 + 惰性加载 + 50ms 批刷 + `UI-DESIGN.md` 双主题令牌与视觉审计门禁 |
