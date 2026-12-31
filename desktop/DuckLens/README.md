# DuckLens（本地大数据表 SQL 快查器）

基于嵌入式 DuckDB 的只读桌面 SQL 快查器：拖入 CSV / TSV / Parquet / Excel / JSON 即可用标准 SQL 查询、联动与导出，全程不修改源文件、不联网。

## 核心特性与约束
- **只读与全文本读**：默认保留 CSV/TSV 列与 Excel 文本单元格前导零及 18 位长单号；Excel 数值型长整数提示精度损失风险。
- **防 OOM 与可取消**：网格分页（默认 2,000 行/页），首页探测 `LIMIT pageSize+1`；流式导出（CSV 强制 UTF-8 BOM、重名不覆盖；`.xlsx` 上限 1,048,575 行）；单实例 `Local\WadeToolbox-DuckLens`。
- **会话与批跑**：读写 `.ducklens.json`（`schemaVersion: 1`，原子替换）；传 `--sql`/`--input`/`--out`/`--help` 自动走无窗口批跑（退出码 `0/1/2`，不占互斥量），支持 `--input [别名=文件]`、`--out <.csv|.xlsx>`、`--sheet`、`--encoding`、`--infer-types`、`--all-text`。

## 数据路径
- `%APPDATA%\WadeToolbox\DuckLens\{settings.json, history.json, snippets.json, app.log}`
- 临时溢出：`%LOCALAPPDATA%\WadeToolbox\DuckLens\temp\`

## 结构与命令
`DuckLens.csproj` + `DuckLens.Core/` + `DuckLens.Tests/`。
```powershell
dotnet test desktop/DuckLens/DuckLens.Tests/DuckLens.Tests.csproj -c Release
dotnet build desktop/DuckLens/DuckLens.csproj -c Release
pwsh -File build-to-desktop.ps1 -Tool DuckLens
```
