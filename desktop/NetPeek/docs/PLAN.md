# NetPeek 项目计划归档索引 (PLAN.md)

> 原始完整计划文件：`C:\Users\zdhzh\Desktop\CopyJustDecompile\ClaudePlan.md`（Version 2.1）
> 原始补充规范文件：`C:\Users\zdhzh\Desktop\CopyJustDecompile\ClaudePlan2.md`（归档见 `docs/PLAN-SUPPLEMENT.md`）

## 核心定位与范围
- **产品定位**：Windows 桌面端 .NET 程序集反编译、静态分析与差异诊断平台（.NET 10 + WPF + MVVM）。
- **重点服务场景**：D365 Finance & Operations (F&O) 程序集、Power Platform / Dataverse 插件与解决方案、.NET Framework 4.x / .NET Core / .NET 5～10 程序集、跨环境/跨版本批量比对。
- **首个可用版本**：**P0 ～ P3**（完成后先交付用户试用，再按优先级推进 P4 ～ P7；P8 为可选功能，须用户明确确认）。

## 强制开发流程与红线
1. **Task 0 先行**：完成 `.netmodule`、IL 归一化、500 DLL 性能三项可丢弃原型验证并输出全部 8+ 份设计文档，**暂停等待用户确认后**方可进入 P0 正式编码。
2. **绝不执行目标程序集**：仅通过 `System.Reflection.Metadata` 与 `ICSharpCode.Decompiler` 静态读取，禁用 `Assembly.Load` 与反射实例化。
3. **禁止前置全量反编译比对**：必须按 `File Pairing → Multi-Module SHA-256 → Metadata → Type/Member Signature → Normalized IL → On-Demand Decompile` 逐层过滤。
4. **保留 Unknown 与 Confidence**：无法确认一致性的内容不得判定为 `Unchanged`；启发式结果必须显式标注 `Heuristic`。
5. **不复用商业代码与商标**：操作习惯参考 JustDecompile，绝不使用 JustDecompileEngine、CodemerxDecompile 或其专有图标/代码。
6. **P5 / P6 样例前置**：开始 F&O 与 Dataverse 专项开发前必须先向用户索取真实样例。

## 设计文档映射
- 架构与模块边界 → `docs/ARCHITECTURE.md`
- UI 视觉对齐规范 → `docs/UI-DESIGN.md`
- 领域模型与 SQLite 表结构 → `docs/DATA-MODEL.md`
- 差异与 IL 标准化算法 → `docs/COMPARISON-ALGORITHM.md`
- 缓存与增量分析 → `docs/CACHE-DESIGN.md`
- 性能预算与 500-DLL 实测 → `docs/PERFORMANCE.md`
- 安全与故障隔离 → `docs/SECURITY.md`
- P0～P7 实施计划与风险清单 → `docs/IMPLEMENTATION-PLAN.md`
- 第三方依赖与许可 → `docs/THIRD-PARTY-NOTICES.md`
- Task 0 验证原型报告 → `docs/SPIKE-REPORT.md`
