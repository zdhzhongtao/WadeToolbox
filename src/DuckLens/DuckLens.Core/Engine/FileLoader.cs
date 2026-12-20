using System;
using System.IO;
using System.Threading;
using DuckDB.NET.Data;
using DuckLens.Core.Analysis;

namespace DuckLens.Core.Engine
{
    /// <summary>
    /// 多格式文件挂接器：
    /// - CSV / TSV（UTF-8 原生零拷贝视图；GB18030 / UTF-16 流式转码临时 UTF-8 后挂只读视图）
    /// - XLSX / XLSM（纯离线 ExcelDataReader 流式写入 DuckDB 会话表）
    /// - Parquet（零拷贝只读视图）
    /// - JSON / JSONL（零拷贝只读视图）
    /// 绝不修改任何源文件。
    /// </summary>
    public static class FileLoader
    {
        public static bool IsSupportedExtension(string path)
        {
            string ext = (Path.GetExtension(path) ?? string.Empty).ToLowerInvariant();
            return ext == ".csv" || ext == ".tsv" || ext == ".xlsx" || ext == ".xlsm"
                   || ext == ".parquet" || ext == ".json" || ext == ".jsonl" || ext == ".ndjson";
        }

        public static SourceFormat DetectFormat(string path)
        {
            string ext = (Path.GetExtension(path) ?? string.Empty).ToLowerInvariant();
            switch (ext)
            {
                case ".csv": return SourceFormat.Csv;
                case ".tsv": return SourceFormat.Tsv;
                case ".xlsx":
                case ".xlsm": return SourceFormat.Excel;
                case ".parquet": return SourceFormat.Parquet;
                case ".json": return SourceFormat.Json;
                case ".jsonl":
                case ".ndjson": return SourceFormat.Jsonl;
                case ".xls":
                    throw new FriendlyException("暂不支持 Excel 97-2003 老格式 (.xls)，请在 Excel 中另存为 .xlsx 后再挂接。");
                default:
                    throw new FriendlyException("不支持的文件格式：" + ext + "（支持 .csv/.tsv/.xlsx/.xlsm/.parquet/.json/.jsonl）");
            }
        }

        public static AttachedTable Load(
            DuckDBConnection connection,
            string alias,
            string filePath,
            string tempDir,
            AttachOptions options,
            Action<string> onStatus = null,
            CancellationToken ct = default)
        {
            if (!File.Exists(filePath))
                throw new FriendlyException("找不到文件：" + filePath);

            SourceFormat format = DetectFormat(filePath);
            AttachOptions opt = options ?? new AttachOptions();
            string quotedAlias = SqlIdentifier.Quote(alias);

            var table = new AttachedTable
            {
                Alias = alias,
                DisplayName = AliasAllocator.BuildDisplayName(filePath, format == SourceFormat.Excel ? opt.SheetName : null),
                FilePath = filePath,
                SheetName = format == SourceFormat.Excel ? opt.SheetName : null,
                Format = format,
                AllText = opt.AllText,
                EncodingName = "n/a",
                AttachedAt = DateTime.Now
            };

            try
            {
            switch (format)
            {
                case SourceFormat.Csv:
                case SourceFormat.Tsv:
                    AttachCsvOrTsv(connection, quotedAlias, table, tempDir, opt, onStatus, ct);
                    break;
                case SourceFormat.Excel:
                    onStatus?.Invoke("正在离线流式读取 Excel：" + table.DisplayName);
                    table.IsMaterializedTable = true;
                    table.EncodingName = "xlsx";
                    table.RowCount = ExcelBridge.LoadSheetIntoTable(
                        connection,
                        alias,
                        filePath,
                        opt.SheetName,
                        opt.AllText,
                        rows => onStatus?.Invoke($"正在导入 {table.DisplayName}（已读 {rows:N0} 行）…"),
                        ct,
                        longNumericCells => table.Warning =
                            $"检测到 {longNumericCells:N0} 个数值格式的长整数单元格（>15 位）：Excel 以 double 存储数值，源表中可能已丢失末位精度。" +
                            "全文本读仅能保证文本格式单元格 100% 原样；如需逐位保真，请把源表该列设为文本格式后重新挂接。");
                    break;
                case SourceFormat.Parquet:
                    onStatus?.Invoke("正在挂接 Parquet 视图：" + table.FileName);
                    table.IsMaterializedTable = false;
                    DropExistingObject(connection, alias);
                    ExecNonQuery(connection,
                        $"CREATE VIEW {quotedAlias} AS SELECT * FROM read_parquet({SqlIdentifier.QuoteFilePath(filePath)});");
                    break;
                case SourceFormat.Json:
                    onStatus?.Invoke("正在挂接 JSON 视图：" + table.FileName);
                    table.IsMaterializedTable = false;
                    DropExistingObject(connection, alias);
                    ExecNonQuery(connection,
                        $"CREATE VIEW {quotedAlias} AS SELECT * FROM read_json_auto({SqlIdentifier.QuoteFilePath(filePath)});");
                    break;
                case SourceFormat.Jsonl:
                    onStatus?.Invoke("正在挂接 JSONL 视图：" + table.FileName);
                    table.IsMaterializedTable = false;
                    DropExistingObject(connection, alias);
                    ExecNonQuery(connection,
                        $"CREATE VIEW {quotedAlias} AS SELECT * FROM read_json_auto({SqlIdentifier.QuoteFilePath(filePath)}, format='newline_delimited');");
                    break;
            }

            ct.ThrowIfCancellationRequested();
            table.Columns = SchemaInspector.DescribeColumns(connection, alias);
            if (!table.IsMaterializedTable)
                table.RowCount = SchemaInspector.CountRows(connection, alias);

            return table;
            }
            catch
            {
                // 挂接中断/失败时清理半成品视图或会话表与转码临时文件，避免左侧出现幽灵表或残留临时文件
                try { DropExistingObject(connection, alias); } catch { }
                if (!string.IsNullOrEmpty(table.BackingTempFile)) TryDelete(table.BackingTempFile);
                throw;
            }
        }

        private static void AttachCsvOrTsv(
            DuckDBConnection connection,
            string quotedAlias,
            AttachedTable table,
            string tempDir,
            AttachOptions opt,
            Action<string> onStatus,
            CancellationToken ct)
        {
            var probe = EncodingDetector.ProbeFile(table.FilePath, opt.EncodingName, opt.Delimiter);
            table.EncodingName = probe.EncodingName;
            table.Delimiter = probe.Delimiter;
            table.IsMaterializedTable = false;

            string readPath = table.FilePath;
            if (!EncodingDetector.IsNativeDuckDbEncoding(probe.EncodingName))
            {
                onStatus?.Invoke($"检测到 {probe.EncodingName.ToUpperInvariant()} 编码，正在只读流式转码为临时 UTF-8…");
                string tempUtf8 = EncodingDetector.TranscodeToTempUtf8(table.FilePath, probe.EncodingName, tempDir, ct);
                table.BackingTempFile = tempUtf8;
                readPath = tempUtf8;
            }

            string delimLiteral = SqlIdentifier.QuoteLiteral(probe.Delimiter == '\t' ? "\t" : probe.Delimiter.ToString());
            string allVarcharSql = opt.AllText ? "true" : "false";
            string fileLit = SqlIdentifier.QuoteFilePath(readPath);

            DropExistingObject(connection, table.Alias);
            string createViewSql =
                $"CREATE VIEW {quotedAlias} AS SELECT * FROM read_csv({fileLit}, header=true, auto_detect=true, delim={delimLiteral}, all_varchar={allVarcharSql}, normalize_names=false);";

            try
            {
                ExecNonQuery(connection, createViewSql);
            }
            catch
            {
                if (!string.IsNullOrEmpty(table.BackingTempFile))
                {
                    TryDelete(table.BackingTempFile);
                    table.BackingTempFile = null;
                }
                throw;
            }
        }

        /// <summary>DuckDB 不允许用 DROP TABLE 删视图（反之亦然），先查类型再精准删除。</summary>
        public static void DropExistingObject(DuckDBConnection connection, string alias)
        {
            if (string.IsNullOrWhiteSpace(alias)) return;
            string objectType = null;
            using (var cmd = connection.CreateCommand())
            {
                cmd.CommandText = "SELECT table_type FROM information_schema.tables WHERE table_schema = 'main' AND table_name = "
                                  + SqlIdentifier.QuoteLiteral(alias) + " LIMIT 1";
                object scalar = cmd.ExecuteScalar();
                if (scalar != null && scalar != DBNull.Value)
                    objectType = Convert.ToString(scalar);
            }

            if (string.IsNullOrEmpty(objectType)) return;
            string quoted = SqlIdentifier.Quote(alias);
            string dropSql = objectType.IndexOf("VIEW", StringComparison.OrdinalIgnoreCase) >= 0
                ? $"DROP VIEW IF EXISTS {quoted};"
                : $"DROP TABLE IF EXISTS {quoted};";
            ExecNonQuery(connection, dropSql);
        }

        private static void ExecNonQuery(DuckDBConnection connection, string sql)
        {
            using (var cmd = connection.CreateCommand())
            {
                cmd.CommandText = sql;
                cmd.ExecuteNonQuery();
            }
        }

        private static void TryDelete(string path)
        {
            try { if (!string.IsNullOrEmpty(path) && File.Exists(path)) File.Delete(path); } catch { }
        }
    }
}
