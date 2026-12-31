# DocForge（技术交付文档工厂与脱敏网关）

将 Markdown 方案/排障报告转为品牌化 `.docx` 与无脚本离线 HTML（可选 PDF），并在外发前执行 S-01~S-05 敏感扫描、一致性脱敏与跨客户防串名阻断。全程离线、源文件只读、支持深浅色。

## 结构
- `DocForge.csproj`：WPF `WinExe` 界面入口（内嵌 `default.dotx` 与离线 `mermaid.min.js`）。
- `DocForge.Cli/`：控制台入口 `DocForge.Cli.exe`（可靠返回退出码 `0/1/2`；脚本调用请用此入口）。
- `DocForge.Core/`：纯 `net10.0`（零 WPF）：`Scanning/`（S-01~S-05、Shannon 熵、正则 2s 超时、单文件 8 MB 上限）、`Sanitizer/`（会话一致假名、DPAPI 映射表）、`Markdown/`、`Docx/`（OpenXML）、`Html/`（无 `<script>` + 严格 CSP）、`Config/`、`Pipeline/`、`Packager/`（基线对比、SHA-256 发布包、OOXML 反向扫敏）。
- `DocForge.Tests/`：xunit 单测；`Templates/`：内置脱敏通用模板。

## 安全红线与数据路径
| 路径 | 用途 / 约束 |
| --- | --- |
| `%APPDATA%\WadeToolbox\DocForge\settings.json` | 主题与输出设置（原子写） |
| `%APPDATA%\WadeToolbox\DocForge\{templates\, rules-custom.json}` | 本地私有母版与 S-05 多客户规则（不入库） |
| `%APPDATA%\WadeToolbox\DocForge\app.log` | 审计日志（512 KB 轮转，禁记敏感原文） |
| `%LOCALAPPDATA%\WadeToolbox\DocForge\maps\` | DPAPI 加密脱敏映射表（7 天清理，**严禁写入输出目录**） |

## CLI 用法（`DocForge.Cli.exe`）
```powershell
DocForge.Cli.exe scan .\report.md --customer alpha --json          # 阻断级告警返回退出码 2
DocForge.Cli.exe sanitize .\delivery-dir -o .\sanitized-out --customer alpha
DocForge.Cli.exe build .\report.md -o .\dist-doc --template default --sanitize --html --pdf
DocForge.Cli.exe pack .\dist-doc --baseline .\old-dist --json      # 输出 zip 必须位于输入目录之外
DocForge.Cli.exe pdf .\report.md -o .\report.pdf                   # Word COM 优先，回退 Edge headless
```
常用参数：`-t/--template`、`-c/--customer`、`--deny`、`--rules`、`--escalate-pii`、`--sanitize`、`--allow-blocked --exempt-reason`、`--html`、`--no-cover`、`--no-toc`、`--no-mermaid`、`--no-encrypt-map`、`--json`。

## 构建与测试
```powershell
dotnet test desktop/DocForge/DocForge.Tests/DocForge.Tests.csproj -c Release
pwsh -File build-to-desktop.ps1 -Tool DocForge   # 同时产出 DocForge.exe 与 DocForge.Cli.exe
```
