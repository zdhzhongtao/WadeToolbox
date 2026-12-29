# NetPeek — AI 开发规则与文档索引

> 精简规则与文档入口。完整计划与设计见 `docs/`。

## 强制红线
1. **静态分析安全**：绝不通过 `Assembly.Load` 加载或反射实例化目标程序集，不执行目标静态构造函数。
2. **禁止跳步**：严格按 `Task 0 → P0 → P1 → P2 → P3 → P4 → P5 → P6 → P7` 推进；每阶段完成编译、单测、集成测试与用户确认后再进下一阶段；用户确认前禁 `git commit` / `git push`。
3. **禁止全量反编译比对**：P2/P3 必须按 `File Pairing → SHA-256 → Metadata → Type/Member Signature → Normalized IL → On-Demand Decompile` 逐层过滤。
4. **准确性优先**：无法确认语义相同的内容一律标记 `Unknown`，不得静默判定为 `Unchanged`；启发式判断标记 `Heuristic`。
5. **分层解耦**：核心业务逻辑不得写入 WPF View；ViewModel 不直接承担分析引擎逻辑；通用 .NET 分析不依赖 D365 F&O / Dataverse 适配器。
6. **视觉与性能标准**：WPF 界面遵循 `docs/UI-DESIGN.md`（JustDecompile 风格工作台、4px 网格、Graphite 表面色阶、无 AI 味渐变/发光/Emoji、虚拟化树与列表、全后台异步可取消）。
7. **P5 / P6 前置条件**：开始前必须向用户索取真实 F&O `PackagesLocalDirectory` / 元数据 XML 与 Dataverse 插件 DLL / Solution ZIP 样例。

## 文档索引
- 原始项目计划：`docs/PLAN.md`（原 `ClaudePlan.md`）与 `docs/PLAN-SUPPLEMENT.md`（原 `ClaudePlan2.md`）
- 验证原型结论：`docs/SPIKE-REPORT.md`
- 总体架构：`docs/ARCHITECTURE.md`
- UI 视觉与交互设计：`docs/UI-DESIGN.md`
- 领域与 SQLite 数据模型：`docs/DATA-MODEL.md`
- 差异与 IL 标准化算法：`docs/COMPARISON-ALGORITHM.md`
- 缓存与增量分析设计：`docs/CACHE-DESIGN.md`
- 性能预算与实测方案：`docs/PERFORMANCE.md`
- 安全与隔离设计：`docs/SECURITY.md`
- P0～P7 实施计划：`docs/IMPLEMENTATION-PLAN.md`
- 第三方依赖与许可证：`docs/THIRD-PARTY-NOTICES.md`
