# 表格比对器 TableDiff

比对两张 Excel / CSV 的差异（仅 A 有、仅 B 有、字段变更），黄色高亮差异并导出 CSV 清单或高亮 xlsx 报告。WPF 单文件 exe，不联网，数据存 `%APPDATA%\TableDiff\`。详细用法见 [docs/使用说明.md](docs/使用说明.md)。

## 核心能力

- **格式**：`.xlsx` / `.xlsm` / `.csv` / `.tsv`（不支持 `.xls`）；拖放导入，多 sheet 可选，CSV 自动识别 UTF-8 / GB18030 与分隔符
- **比对**：按主键（1～3 列复合键，重复键告警）/ 按行位置 / 按整行；支持列映射与忽略列
- **选项**：忽略大小写、忽略首尾空格、空与空串视为相同、忽略全空行、数值容差
- **输出**：汇总条 + 高亮明细（只看差异 / 全列搜索 / 后台取消）；导出 UTF-8 BOM CSV 或双 sheet 高亮 xlsx

## 开发与验收

```bash
dotnet build src/TableDiff/TableDiff.csproj -c Release
dotnet test  src/TableDiff/TableDiff.Tests/TableDiff.Tests.csproj
dotnet publish src/TableDiff/TableDiff.csproj -c Release -r win-x64 \
  --self-contained true -p:PublishSingleFile=true -p:IncludeNativeLibrariesForSelfExtract=true

# 生成验收样例（表A 200 行、表B 201 行；预期：变更 3 行 3 格 / 仅A 1 行 / 仅B 2 行）
TableDiff.exe --maketestdata C:\Temp\td
```

结构：`TableDiff.csproj`（WPF UI）、`TableDiff.Core/`（纯逻辑，不引用 WPF）、`TableDiff.Tests/`（xUnit）。
