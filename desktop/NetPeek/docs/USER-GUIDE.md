# NetPeek 使用指南

面向 `.NET Framework` / `.NET 10` 程序集与 Dataverse Solution ZIP 的纯静态反编译、全文搜索、引用分析与差异比对工具（GUI + `cli\netpeek.exe`）。

> **安全边界**：绝不执行 `Assembly.Load` 或目标代码；压缩包内置 ZIP Slip/符号链接/炸弹防护；Dataverse `SecureConfiguration` / `Configuration` 仅保留 SHA-256 指纹并全程脱敏。

## 四大面板
| 面板 | 用途 |
| --- | --- |
| **程序集** | 浏览 DLL/EXE/`.netmodule` 树，查看 `C#`/`IL`/双栏，支持 `F12`/`Ctrl+Click` 跳定义、查引用、导出 `.sln/.csproj/.cs` |
| **搜索** | SQLite FTS5 搜索（全部/类型/成员/字符串/代码） |
| **差异** | 比对文件/目录/ZIP/Solution ZIP，点击修改项看双栏 C#/IL Diff；方案比对另列步骤配置差异 |
| **DV** | 免 `pac.exe` 直读 Solution ZIP 或解包目录，列出插件类型、静态 SDK 调用与注册步骤 |

## Dataverse 操作流
1. 点击 **Dataverse** 或拖入 `Solution.zip`。
2. 点击插件类型直接反编译，顶部横幅显示静态提取的实体、字段、`QueryExpression`/`FetchXML` 与 `IOrganizationService` 调用；点击注册步骤自动定位插件类并显示 `Message`/`Stage`/`Mode`/`Rank`/`FilteringAttributes`/`Images`/脱敏哈希。
3. **载入程序集树**：加载全部插件 DLL 并建 FTS5 索引（便于查引用或导出源码）。
4. **提取 DLL**：导出 `PluginAssemblies\*.dll`、`solution.xml`、`customizations.xml`。
5. **方案比对**：当前方案预填 `Source A`，选择另一版本 ZIP 作为 `Source B`，同时输出代码差异与步骤配置差异。

## 快捷键
| 快捷键 | 功能 |
| --- | --- |
| `Ctrl+O` | 打开 DLL / EXE / `.netmodule` |
| `Ctrl+T` | 聚焦程序集树过滤框 |
| `Ctrl+F` | 页内查找 |
| `Ctrl+Shift+F` | 全局 FTS5 搜索 |
| `Ctrl+Shift+D` | 新建比对 |
| `F12` / `Ctrl+Click` | C# 符号跳转定义 |
| `Alt+←` / `Alt+→` | 后退 / 前进 |
| `F1` | 打开帮助窗口 |

## CLI 命令（`cli\netpeek.exe`）
```powershell
netpeek compare Old.dll New.dll --report html --out diff.html --cache
netpeek compare Old.dll New.dll --report csv --out diff.csv --no-cache
netpeek decompile Plugin.dll --type Namespace.MyPlugin --lang cs
netpeek search Plugin.dll "qcm_status" --kind StringLiteral --limit 50
netpeek export Plugin.dll --out .\exported-src
netpeek dataverse inspect Solution.zip
netpeek dataverse compare Sol_v1.zip Sol_v2.zip
netpeek cache --stats | --clear
netpeek --version
```
退出码优先级：`2`（失败）> `3`（`Unknown`）> `1`（有差异）> `0`（无差异）。
