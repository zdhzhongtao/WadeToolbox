# 表格拆合器 SheetSplitter

四个高频表格拆合模式：按列值拆分、多文件合并、多 sheet 合并、按行数拆分。WPF 单文件 exe，不联网，数据存 `%APPDATA%\SheetSplitter\`。详细用法见 [docs/使用说明.md](docs/使用说明.md)。

## 核心与安全设计

- **四种模式**：按列值拆分为多文件或多 sheet、多文件合并、单文件多 sheet 合并、按每份 N 行拆分
- **源文件只读**：绝不修改或移动源文件；输出目录必填（与源文件同目录时警告）；重名自动追加 `(1)(2)` 不覆盖
- **原子落盘**：先写 `.tmp` 再改名；单文件失败不中断其余文件并汇总失败清单

## 开发与验收

```bash
dotnet build src/SheetSplitter/SheetSplitter.csproj -c Release
dotnet test  src/SheetSplitter/SheetSplitter.Tests/SheetSplitter.Tests.csproj
dotnet publish src/SheetSplitter/SheetSplitter.csproj -c Release -r win-x64 \
  --self-contained true -p:PublishSingleFile=true -p:IncludeNativeLibrariesForSelfExtract=true

# 生成验收样例（500 行、12 部门含空值及斜杠名，预期按部门拆出 13 文件）
SheetSplitter.exe --maketestdata C:\Temp\ss
```

结构：`SheetSplitter.csproj`（WPF UI）、`SheetSplitter.Core/`（纯逻辑，不引用 WPF）、`SheetSplitter.Tests/`（xUnit）。
