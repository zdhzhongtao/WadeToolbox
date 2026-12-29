# 第三方依赖与许可证清单 (THIRD-PARTY-NOTICES.md)

> Version: 1.0 (Task 0)
> 原则：所有第三方依赖必须使用**固定精确版本号**（禁止 `*` 浮动版本），且全部采用对桌面分发友好的开源许可证（MIT / Apache-2.0 / BSD）。

---

## 1. 核实后的固定版本依赖清单

| NuGet 包 | 固定版本 | 许可证 | 使用模块 | 用途与 .NET 10 兼容性验证 |
| --- | --- | --- | --- | --- |
| `ICSharpCode.Decompiler` | `9.1.0.7988` | MIT | `NetPeek.Analysis` | C# 与 IL 反编译引擎（`netstandard2.0` 目标，已在 .NET 10.0.16 Spike 中实测通过） |
| `System.Reflection.Metadata` | .NET 10 内置 | MIT | `NetPeek.Analysis` | PE/Metadata/IL 纯静态读取（BCL 原生零额外包） |
| `AvalonEdit` | `6.3.1.120` | MIT | `NetPeek.App` | WPF 高性能语法高亮与折叠代码编辑器（支持 .NET 10 WPF） |
| `CommunityToolkit.Mvvm` | `8.4.2` | MIT | `NetPeek.App` | MVVM 源生成器 (`ObservableObject` / `RelayCommand`) |
| `Microsoft.Data.Sqlite` | `9.0.23`（或 `10.0.x` 锁定） | MIT | `NetPeek.Storage` | SQLite 数据库 + WAL + FTS5（自带 `SQLitePCLRaw.bundle_e_sqlite3` 原生 FTS5 支持，已在 Spike 中实测通过） |
| `Microsoft.Extensions.DependencyInjection` | `10.0.x`（P0 锁定精确补丁号） | MIT | `NetPeek.App` / `NetPeek.Cli` | 依赖注入容器 |
| `Microsoft.Extensions.Logging` | `10.0.x`（P0 锁定精确补丁号） | MIT | 全局 | 结构化统一日志接口 |
| `DiffPlex` *(待 P1/P2 评估)* | `1.7.2` *(或自研 Myers Diff)* | Apache-2.0 | `NetPeek.Analysis` / `App` | 若用于文本 Side-by-Side Diff，需锁定版本并记录；亦可基于约 180 行零依赖 Myers 行/词 Diff 实现以减少外部依赖 |
| `xunit` | `2.9.3` | Apache-2.0 | `NetPeek.Tests` | 单元测试与集成回归测试框架 |
| `xunit.runner.visualstudio` | `3.1.5` | Apache-2.0 | `NetPeek.Tests` | `dotnet test` 测试适配器 |
| `Microsoft.NET.Test.Sdk` | `17.14.1` | MIT | `NetPeek.Tests` | 测试运行宿主 |
| `BenchmarkDotNet` | `0.15.8` | MIT | `NetPeek.Benchmarks` | P2+ 算法微基准测试（建立 benchmarks 项目时引入） |

> 注：P0 创建正式 `.csproj` 时将通过 `Directory.Packages.props`（Central Package Management）集中锁定精确版本号，杜绝多项目版本漂移。

---

## 2. 明确禁止引入的依赖与资源

根据项目红线，NetPeek 绝不包含或引用以下内容：
1. **Telerik JustDecompile / JustDecompileEngine** 任何源码、二进制、图标、商标或专有资源。
2. **CodemerxDecompile** 任何代码或衍生实现。
3. 任何商业闭源反编译引擎（如 Red Gate Reflector、dotPeek 内部程序集等）。
4. 任何重量级第三方 WPF 主题框架（如 MahApps.Metro、MaterialDesignInXaml），以保证原生性能与自主视觉控制。
