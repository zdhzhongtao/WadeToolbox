# DuckLens（本地大数据表 SQL 快查器）

WPF 桌面工具，与 `TableDiff`、`SheetSplitter` 组成 WadeToolbox「本地表格三剑客」：拖入 `.csv/.tsv/.xlsx/.xlsm/.parquet/.json/.jsonl` 即自动注册短表名（`t1/t2...`），内嵌 `DuckDB.NET` 零导入秒级查询、列数据画像、跨表 SQL 对账与流式导出，并支持通过临时文件松耦合接力 `TableDiff`。

- **纯离线零联网**：启动显式禁用 DuckDB 扩展自动安装/加载；`.xlsx/.xlsm` 由 `ExcelDataReader`（MIT）离线流式灌入会话表，断网环境 100% 可用。
- **源文件只读与保真**：绝不修改任何拖入文件；默认开启「全文本读」：CSV / TSV 列与 Excel **文本格式单元格** 100% 保留 `00012345` 前导零与 18 位长单号。Excel 数值格式单元格受 IEEE double 精度限制（>15 位整数会丢精度，物理上不可逆），挂接时检测到数值型长整数单元格会在树节点与提示中给出 `⚠ 精度提示`，建议源表将该列设为文本。
- **防 OOM 与可取消**：结果网格强制分页按需拉取（默认 2,000 行/页）；首页探测 `LIMIT pageSize+1` 确定是否存在下一页，无下一页时省去 COUNT；已知总行数时翻页复用缓存总数，且翻页跳过前置语句（避免重复执行 `CREATE TEMP TABLE` 等）。导出走流式写出（CSV 强制 UTF-8 BOM、重名自动追加序号不覆盖、临时名带 GUID 且原子唯一落位）；查询支持随时中断取消；导出 `.xlsx` 上限 1,048,575 行（超出提示改用 CSV）。
- **单实例与界面**：`Local\WadeToolbox-DuckLens` 互斥量单实例；关窗会先取消并等待后台查询/挂接/导出（至多 5 秒）再释放连接；深色主题同步设置暗色标题栏。
- **数据目录**：`%APPDATA%\WadeToolbox\DuckLens\`（`settings.json`、`history.json`、`snippets.json`、`app.log`），临时溢出与接力文件在 `%LOCALAPPDATA%\WadeToolbox\DuckLens\temp\`。
- **结构**：`DuckLens.csproj` + `DuckLens.Core/` + `DuckLens.Tests/`。
- **会话与批跑（F-09/F-10，已实现）**：工具栏「保存会话 / 打开会话」读写 `.ducklens.json`（schemaVersion 1，拒绝更高版本与空会话，原子替换）；启动参数直接传 `.ducklens.json` 即打开。WinExe 检测到 `--sql/--input/--out` 等批跑参数时前置进入无窗口批跑分支（`--help` 输出中文用法），不占用单实例互斥量；`--input [别名=文件]` 可挂多表，`--out` 支持 `.csv/.xlsx` 且可指定 `--sheet/--encoding/--infer-types/--all-text`，退出码 `0/1/2` 便于脚本编排。
- **命令**：`dotnet test desktop/DuckLens/DuckLens.Tests/DuckLens.Tests.csproj -c Release` ｜ `dotnet build desktop/DuckLens/DuckLens.csproj -c Release` ｜ `pwsh -File build-to-desktop.ps1 -Tool DuckLens`（当前 49 项单元测试通过）。
