# DocForge（技术交付文档工厂与脱敏网关）

将日常 Markdown 方案、架构说明与排障报告一键转为品牌化 Word (`.docx`) 与无脚本离线 HTML，并在外发前执行 S-01~S-05 敏感扫描、一致性脱敏与跨客户防串名阻断的独立 WPF + CLI 双入口工具。全程离线、源文件严格只读、零凭据入库、支持深浅色主题。

## 结构

- `DocForge.csproj`：`net10.0-windows` WPF 界面入口（`WinExe`，双击启动拖放界面），内嵌通用简约 `.dotx` 模板与离线 `mermaid.min.js`。
- `DocForge.Cli/`（`DocForge.Cli.csproj`）：独立的控制台入口 `DocForge.Cli.exe`（`Exe` 子系统，供脚本/终端调用，能正确返回退出码 `0/1/2` 并被 shell 等待）；链接复用 `Cli/CliRunner.cs`、`EmbeddedAssets.cs`、`WebView2MermaidRenderer.cs` 与 `DocForge.Core`，不产生跨工具引用。
- `DocForge.Core/`：纯 `net10.0` 逻辑层（零 WPF 依赖，零跨工具引用）：
  - `Scanning/`：S-01~S-05 规则库、`EntropyCheck`（Shannon 熵启发式）、`RuleEngine`（全部正则 2 秒超时保护，超时产出 `S-00-REGEX-TIMEOUT`；单文件扫描上限 8 MB，超限截断并产出 `S-00-FILE-TRUNCATED`，跳过文件计入 `SkippedFiles`）
  - `Sanitizer/`：`ConsistentMapper`（会话级一致性假名映射）、`MapStore`（DPAPI 加密落盘至 `%LOCALAPPDATA%`）、`TextSanitizer`（只复制源目录内文本与嵌入图片，嵌入图片越界产出 `S-04-IMAGE-OUTSIDE-SOURCE`；未复制文件在结果中给出 `UncopiedCount` / `UncopiedFiles` / `UncopiedReminder`）、`DiffBuilder`
  - `Markdown/`：`FrontMatterParser`、`MdAstBuilder`、`IMermaidRenderer`
  - `Docx/`：`DefaultTemplateBuilder`、`DotxTemplateLoader`、`StyleApplier`、`ImageMetadataReader`、`OoxmlComposer`
  - `Html/`：`HtmlExporter`（无 `<script>`、严格 CSP、Base64 内嵌图表）
  - `Config/`：原子写配置、本地模板扫描、多客户防串名规则、审计日志、深浅色主题、`DocForgeJsonContext`
  - `Pipeline/`：`DeliveryPipeline`（门禁拦截 + 一致脱敏 + 文档合成 + 审计）
  - `Packager/`：F-07 基线差异对比（`BaselineDiffer.CompareCore`）、F-08 发布包打包（`ReleaseZipper.Pack`：`files/`、`SHA256SUMS.txt`、`manifest.json`、`DEPLOY-CHECKLIST.md`，拒绝输出 zip 位于当前目录内）、F-09 OOXML 反向扫敏（`OoxmlReverseScanner` 只读解析 `.docx/.xlsx/.pptx` 的 zip 部件，命中位置 `部件!路径`，坏包记 `S-00-OOXML-UNREADABLE` 并计入跳过）
- `DocForge.Tests/`：xunit 单元测试（S-01~S-05 正反例、一致脱敏、跨客户阻断、目录隔离、DPAPI 往返、OpenXML 结构校验、无脚本 HTML）。
- `Templates/`：仓库内置 1 套通用简约脱敏模板（`default.dotx` + `template.json`），不含任何真实公司或客户 Logo。

## 安全红线与运行数据

| 路径 | 用途 | 约束 |
| --- | --- | --- |
| `%APPDATA%\WadeToolbox\DocForge\settings.json` | 主题、输出目录、模板与扫描选项 | `.tmp → .bak` 原子写 |
| `%APPDATA%\WadeToolbox\DocForge\templates\` | 真实公司/客户 `.dotx` 母版与 `template.json` | 仅本地保存，不入库 |
| `%APPDATA%\WadeToolbox\DocForge\rules-custom.json` | S-05 多客户档案、禁用词、白名单、自定义正则 | 仅本地维护，不入库 |
| `%LOCALAPPDATA%\WadeToolbox\DocForge\maps\` | 脱敏对照映射表（默认 DPAPI 加密，7 天自动清理） | **严禁写入交付输出目录** |
| `%APPDATA%\WadeToolbox\DocForge\app.log` | 操作与门禁豁免审计日志（512 KB 轮转） | **绝不记录敏感原文** |

## CLI 用法

```powershell
# 1. 敏感扫描（阻断级告警返回退出码 2）
DocForge.Cli.exe scan .\report.md --customer alpha --json

# 2. 一致性脱敏副本（源文件只读，输出至独立目录，映射表落 %LOCALAPPDATA%）
DocForge.Cli.exe sanitize .\delivery-dir -o .\sanitized-out --customer alpha

# 3. 经门禁导出品牌 .docx + 无脚本 HTML（--pdf 额外导出 PDF）
DocForge.Cli.exe build .\report.md -o .\dist-doc --template default --sanitize --html --pdf

# 4. 发布包：基线对比 + SHA-256 清单 + zip（默认输出到上级目录）
DocForge.Cli.exe pack .\dist-doc --baseline .\old-dist --json

# 5. 导出 PDF（Word COM 优先，失败回退 Edge headless 打印）
DocForge.Cli.exe pdf .\report.md -o .\report.pdf
```

> CLI 请使用 `DocForge.Cli.exe`：它拥有真正的 Console 子系统，`$LASTEXITCODE` / 管道等待可靠；`DocForge.exe` 是 WPF `WinExe` 界面入口（双击 GUI），不适合被脚本等待退出码。两个 exe 都由 `build-to-desktop.ps1 -Tool DocForge` 一并构建。

常用参数：`-t/--template <id|.dotx>`、`-c/--customer <id>`、`--deny <t1,t2>`、`--rules <file>`、`--escalate-pii`、`--sanitize`、`--allow-blocked --exempt-reason "<原因>"`、`--html`、`--no-cover`、`--no-toc`、`--no-mermaid`、`--no-encrypt-map`、`--json`。

> 说明：机器扫描是外发前的辅助防线，不能替代人工复核。若输入目录含图片或文档引用本地图片，工具会强制提示人工确认截图内无敏感信息。

## 构建与测试

```powershell
dotnet test desktop/DocForge/DocForge.Tests/DocForge.Tests.csproj -c Release
dotnet build WadeToolbox.slnx -c Release
pwsh -File build-to-desktop.ps1 -Tool DocForge   # 同时产出 DocForge.exe（GUI）与 DocForge.Cli.exe（CLI）
```

> Packager 的基线对比 / SHA-256 清单 / zip 打包 / `.docx/.xlsx/.pptx` 反向扫敏与 PDF 导出均已实现并可由 CLI 调用；`pack` 输出 zip 必须位于输入目录之外（默认上级目录 `Release-<token>-<时间戳>.zip`），PDF 在无 Word COM 的环境回退 Edge headless。当前 38 项单元测试通过。
