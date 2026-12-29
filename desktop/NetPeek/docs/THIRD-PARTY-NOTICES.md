# 第三方依赖与许可证清单 (THIRD-PARTY-NOTICES.md)

> Version: 0.1.0 (已定稿，与代码对齐)
> 原则：所有第三方依赖必须使用**固定精确版本号**（禁止 `*` 浮动版本），且全部采用对桌面分发友好的开源许可证（MIT / Apache-2.0 / BSD）。

---

## 1. 核实后的固定版本依赖清单

| NuGet 包 | 固定版本 | 许可证 | 使用模块 | 用途与 .NET 10 兼容性验证 |
| --- | --- | --- | --- | --- |
| `ICSharpCode.Decompiler` | `9.1.0.7988` | MIT | `NetPeek.Analysis` | C# 与 IL 反编译引擎（`netstandard2.0` 目标，.NET 10 实测通过） |
| `System.Reflection.Metadata` | .NET 10 内置 | MIT | `NetPeek.Analysis` | PE/Metadata/IL 纯静态读取（BCL 原生零额外包） |
| `AvalonEdit` | `6.3.1.120` | MIT | `NetPeek.App` | WPF 高性能语法高亮与折叠代码编辑器 |
| `CommunityToolkit.Mvvm` | `8.4.2` | MIT | `NetPeek.App` | MVVM 源生成器 (`ObservableObject` / `RelayCommand`) |
| `Microsoft.Data.Sqlite` | `9.0.23` | MIT | `NetPeek.Storage` | SQLite 数据库 + WAL + FTS5（自带 `SQLitePCLRaw.bundle_e_sqlite3` 原生 FTS5 支持） |
| `Microsoft.Extensions.DependencyInjection` | `8.0.1` | MIT | `NetPeek.App` / `NetPeek.Cli` | 依赖注入容器 |
| `Microsoft.Extensions.Logging` / `.Abstractions` / `.Console` | `8.0.1` | MIT | 全局 | 结构化统一日志接口 |
| `xunit` | `2.9.3` | Apache-2.0 | `NetPeek.Tests` | 单元测试与集成回归测试框架 |
| `xunit.runner.visualstudio` | `3.1.5` | Apache-2.0 | `NetPeek.Tests` | `dotnet test` 测试适配器 |
| `Microsoft.NET.Test.Sdk` | `17.14.1` | MIT | `NetPeek.Tests` | 测试运行宿主 |

> 注：Side-by-Side 文本 Diff 由内置零依赖 `MyersTextDiffService` 实现（未引入 `DiffPlex`）；`BenchmarkDotNet` 独立基准项目延后至 P8 按需引入。全部包版本在 `Directory.Packages.props`（Central Package Management）中集中精确锁定。

---

## 2. 明确禁止引入的依赖与资源

根据项目红线，NetPeek 绝不包含或引用以下内容：
1. **Telerik JustDecompile / JustDecompileEngine** 任何源码、二进制、图标、商标或专有资源。
2. **CodemerxDecompile** 任何代码或衍生实现。
3. 任何商业闭源反编译引擎（如 Red Gate Reflector、dotPeek 内部程序集等）。
4. 任何重量级第三方 WPF 主题框架（如 MahApps.Metro、MaterialDesignInXaml），以保证原生性能与自主视觉控制。
