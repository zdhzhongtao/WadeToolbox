# 表格拆合器 SheetSplitter

四模式表格拆合（选源表 → 设参数 → 选输出目录 → 预览计划 → 执行），WPF 单文件 exe，不联网，数据存 `%APPDATA%\SheetSplitter\`（`settings.json` 原子写 + `.bak`、`app.log` 512 KB 轮转）。

## 模式与安全规则

- **通用**：支持 `.xlsx/.xlsm/.csv/.tsv`（不支持 `.xls`）、拖放与多 sheet；提供预览源表（前 100 行）与预览计划（不写盘）。**源文件只读**，输出目录必填（同源目录警告），重名追加 `(1)(2)` 不覆盖，原子写 `.tmp`，单文件失败不中断并汇总失败清单。
- **按列值拆分**：输出每值一文件（`原名_列值.xlsx`）或单文件多 sheet（`原名_按列拆分.xlsx`）；空值归 `原名_空白.xlsx` 排末，非法字符替换 `_`，超 60 字截断。
- **多文件合并 / 多 sheet 合并**：支持选文件或含子目录；sheet 策略（首张/同名/全部）；按列名（默认，缺列留空告警、多余列右追加）或按位置对齐；可选追加来源列。
- **按行数拆分**：每份最多 N 行（默认 1000，每份带表头）输出 `原名_第1份.xlsx` 等；0 行或超 Excel 上限直接拦截。

## 构建、测试与自检

```bash
dotnet build src/SheetSplitter/SheetSplitter.csproj -c Release
dotnet test  src/SheetSplitter/SheetSplitter.Tests/SheetSplitter.Tests.csproj
dotnet publish src/SheetSplitter/SheetSplitter.csproj -c Release -r win-x64 --self-contained true -p:PublishSingleFile=true -p:IncludeNativeLibrariesForSelfExtract=true
SheetSplitter.exe --maketestdata C:\Temp\ss   # 500 行 12 部门样例，结果写 cli-result.txt
```

结构：`SheetSplitter.csproj`（WPF）+ `SheetSplitter.Core/`（纯逻辑）+ `SheetSplitter.Tests/`（xUnit）。
