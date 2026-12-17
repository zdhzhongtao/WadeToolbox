# 表格比对器 TableDiff

比对两张 Excel / CSV 差异（仅 A / 仅 B / 字段变更），高亮展示并导出 CSV 或双 sheet xlsx。WPF 单文件 exe，不联网，数据存 `%APPDATA%\TableDiff\`（`settings.json` 原子写 + `.bak`、`app.log` 512 KB 轮转）。

## 功能与规则

- **导入规整**：支持 `.xlsx/.xlsm/.csv/.tsv`（不支持 `.xls`）、双文件拖放、多 sheet 选择；CSV 自动识别 BOM/UTF-8/GB18030 与分隔符（`,`/`\t`/`;`）；日期统一 `yyyy-MM-dd`，修正浮点尾差，无缓存公式降级显示公式原文。
- **比对与选项**：按主键（1–3 列复合键，重复键告警按首条匹配）/ 按行位置 / 按整行；支持列映射与忽略列（B 独有列置末）。默认开：忽略首尾空格、空=空串、忽略全空行；默认关：忽略大小写；数值容差默认 `0`。
- **结果与导出**：diff 语义色（变更黄底红字 `旧 → 新`、仅 A 红、仅 B 绿），支持只看差异、全列搜索与大文件后台取消。导出 UTF-8 BOM CSV（对 `=`/`@`/非数字 `+-` 开头加单引号防公式注入）或含「汇总/差异明细」高亮 xlsx。
- **快捷键**：`Ctrl+O` / `Ctrl+Shift+O` 选表 A/B ｜ `F5` 重比 ｜ `Ctrl+E` / `Ctrl+Shift+E` 导出 CSV/xlsx。

## 构建、测试与自检

```bash
dotnet build src/TableDiff/TableDiff.csproj -c Release
dotnet test  src/TableDiff/TableDiff.Tests/TableDiff.Tests.csproj
dotnet publish src/TableDiff/TableDiff.csproj -c Release -r win-x64 --self-contained true -p:PublishSingleFile=true -p:IncludeNativeLibrariesForSelfExtract=true
TableDiff.exe --maketestdata C:\Temp\td   # 200 vs 201 行样例，结果写 cli-result.txt
```

结构：`TableDiff.csproj`（WPF）+ `TableDiff.Core/`（纯逻辑）+ `TableDiff.Tests/`（xUnit）。
