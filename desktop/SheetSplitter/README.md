# SheetSplitter（表格拆合器）

WPF 四模式表格拆合（按列值拆分 / 按行数拆分 / 多文件合并 / 多 sheet 合并），支持 `.xlsx/.xlsm/.csv/.tsv`，**源文件只读**，重名追加序号不覆盖。数据存 `%APPDATA%\SheetSplitter\`。

- 结构：`SheetSplitter.csproj` + `SheetSplitter.Core/` + `SheetSplitter.Tests/`。
- 命令：`dotnet test desktop/SheetSplitter/SheetSplitter.Tests/SheetSplitter.Tests.csproj` ｜ `dotnet build desktop/SheetSplitter/SheetSplitter.csproj -c Release` ｜ `SheetSplitter.exe --maketestdata <dir>`。
