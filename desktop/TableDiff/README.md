# TableDiff（表格比对器）

WPF 表格差异比对（按主键/行号/整行），支持 `.xlsx/.xlsm/.csv/.tsv`，高亮变更并导出 UTF-8 BOM CSV 或双 sheet xlsx。数据存 `%APPDATA%\TableDiff\`。

- 结构：`TableDiff.csproj` + `TableDiff.Core/` + `TableDiff.Tests/`。
- 命令：`dotnet test desktop/TableDiff/TableDiff.Tests/TableDiff.Tests.csproj` ｜ `dotnet build desktop/TableDiff/TableDiff.csproj -c Release` ｜ `TableDiff.exe --maketestdata <dir>`。
