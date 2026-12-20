using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;
using System.Threading;
using DuckDB.NET.Data;
using ExcelDataReader;

namespace DuckLens.Core.Engine
{
    /// <summary>
    /// 纯离线 Excel (.xlsx / .xlsm) 流式桥接器：
    /// 使用 ExcelDataReader（MIT）逐行读取并通过 DuckDB Appender 灌入会话表，
    /// 彻底规避运行期联网下载 DuckDB excel 扩展，确保断网环境下 100% 可用。
    /// </summary>
    public static class ExcelBridge
    {
        private const int InferSampleLimit = 1000;
        private const int BatchCheckInterval = 2000;

        static ExcelBridge()
        {
            try { Encoding.RegisterProvider(CodePagesEncodingProvider.Instance); } catch { }
        }

        public static List<SheetInfo> ListSheets(string path)
        {
            EnsureSupportedExtension(path);
            var list = new List<SheetInfo>();

            using (var fs = OpenReadOnly(path))
            using (var reader = CreateReader(fs, path))
            {
                int idx = 0;
                do
                {
                    list.Add(new SheetInfo
                    {
                        Index = idx++,
                        Name = reader.Name ?? ("Sheet" + idx),
                        EstimatedRows = reader.RowCount > 0 ? Math.Max(0, reader.RowCount - 1) : 0
                    });
                } while (reader.NextResult());
            }

            return list;
        }

        public static long LoadSheetIntoTable(
            DuckDBConnection connection,
            string tableAlias,
            string filePath,
            string sheetName,
            bool allText,
            Action<long> onProgress = null,
            CancellationToken ct = default,
            Action<int> onLongNumericCells = null)
        {
            EnsureSupportedExtension(filePath);
            if (!SqlIdentifier.IsSafeAlias(tableAlias))
                throw new ArgumentException("非法表别名：" + tableAlias, nameof(tableAlias));

            // 最多两遍：若自动类型推断在采样行之后遇到异构值，自动把冲突列放宽为 VARCHAR 重导一次，确保零丢数据
            HashSet<int> forcedTextColumns = new HashSet<int>();
            while (true)
            {
                bool needRetry = false;
                long loaded = LoadPass(connection, tableAlias, filePath, sheetName, allText, forcedTextColumns, out int conflictCol, onProgress, ct, onLongNumericCells);
                if (conflictCol >= 0 && !allText && forcedTextColumns.Add(conflictCol))
                {
                    needRetry = true;
                }
                if (!needRetry) return loaded;
            }
        }

        private static long LoadPass(
            DuckDBConnection connection,
            string tableAlias,
            string filePath,
            string sheetName,
            bool allText,
            HashSet<int> forcedTextColumns,
            out int conflictColumn,
            Action<long> onProgress,
            CancellationToken ct,
            Action<int> onLongNumericCells = null)
        {
            conflictColumn = -1;
            string quotedTable = SqlIdentifier.Quote(tableAlias);

            using (var fs = OpenReadOnly(filePath))
            using (var reader = CreateReader(fs, filePath))
            {
                bool found = SeekSheet(reader, sheetName);
                if (!found)
                    throw new FriendlyException("在 Excel 文件中找不到工作表：" + (sheetName ?? "(首个工作表)"));

                if (!reader.Read())
                {
                    // 空工作表：创建带占位列的空表
                    FileLoader.DropExistingObject(connection, tableAlias);
                    ExecNonQuery(connection, $"CREATE TABLE {quotedTable} (\"空表\" VARCHAR);");
                    return 0;
                }

                int fieldCount = Math.Max(1, reader.FieldCount);
                var rawHeaders = new string[fieldCount];
                for (int c = 0; c < fieldCount; c++)
                    rawHeaders[c] = FormatHeaderValue(reader.GetValue(c));
                var headers = SqlIdentifier.DeduplicateColumnNames(rawHeaders, "列");

                if (allText)
                {
                    CreateTable(connection, tableAlias, headers, CreateUniformTypes(headers.Count, "VARCHAR"));
                    return StreamRowsAsText(connection, tableAlias, reader, headers.Count, onProgress, ct, onLongNumericCells);
                }

                // 自动推断模式：采样前 InferSampleLimit 行
                var sampleRows = new List<object[]>(Math.Min(InferSampleLimit, 256));
                while (sampleRows.Count < InferSampleLimit && reader.Read())
                {
                    ct.ThrowIfCancellationRequested();
                    sampleRows.Add(SnapshotRow(reader, headers.Count));
                }

                var colTypes = InferColumnTypes(sampleRows, headers.Count, forcedTextColumns);
                CreateTable(connection, tableAlias, headers, colTypes);

                long count = 0;
                using (var tx = connection.BeginTransaction())
                {
                    try
                    {
                        using (var appender = connection.CreateAppender(tableAlias))
                        {
                            foreach (var rowValues in sampleRows)
                            {
                                AppendTypedRow(appender, rowValues, colTypes, out int badCol);
                                if (badCol >= 0)
                                {
                                    conflictColumn = badCol;
                                    break;
                                }
                                count++;
                            }

                            if (conflictColumn < 0)
                            {
                                while (reader.Read())
                                {
                                    if ((count & 0x3FF) == 0) ct.ThrowIfCancellationRequested();
                                    var rowValues = SnapshotRow(reader, headers.Count);
                                    AppendTypedRow(appender, rowValues, colTypes, out int badCol);
                                    if (badCol >= 0)
                                    {
                                        conflictColumn = badCol;
                                        break;
                                    }
                                    count++;
                                    if (count % BatchCheckInterval == 0) onProgress?.Invoke(count);
                                }
                            }
                        }

                        if (conflictColumn >= 0)
                        {
                            tx.Rollback();
                            ExecNonQuery(connection, $"DROP TABLE IF EXISTS {quotedTable};");
                            return 0;
                        }

                        tx.Commit();
                        onProgress?.Invoke(count);
                        return count;
                    }
                    catch
                    {
                        try { tx.Rollback(); } catch { }
                        try { ExecNonQuery(connection, $"DROP TABLE IF EXISTS {quotedTable};"); } catch { }
                        throw;
                    }
                }
            }
        }

        private static long StreamRowsAsText(
            DuckDBConnection connection,
            string tableAlias,
            IExcelDataReader reader,
            int columnCount,
            Action<long> onProgress,
            CancellationToken ct,
            Action<int> onLongNumericCells = null)
        {
            string quotedTable = SqlIdentifier.Quote(tableAlias);
            long count = 0;
            int longNumericCells = 0;

            using (var tx = connection.BeginTransaction())
            {
                try
                {
                    using (var appender = connection.CreateAppender(tableAlias))
                    {
                        while (reader.Read())
                        {
                            if ((count & 0x3FF) == 0) ct.ThrowIfCancellationRequested();

                            var row = appender.CreateRow();
                            int maxCols = Math.Min(columnCount, reader.FieldCount);
                            for (int c = 0; c < columnCount; c++)
                            {
                                if (c >= maxCols || reader.IsDBNull(c))
                                {
                                    row.AppendNullValue();
                                    continue;
                                }

                                object val = reader.GetValue(c);
                                // Excel 数值格式单元格由 ExcelDataReader 返回 double：>15 位整数在源表里就已被 double 截断精度
                                if (val is double dv && !double.IsNaN(dv) && !double.IsInfinity(dv)
                                    && Math.Floor(dv) == dv && Math.Abs(dv) >= 1e15)
                                    longNumericCells++;
                                string text = ValueFormatter.FormatCell(val);
                                if (text == null) row.AppendNullValue();
                                else row.AppendValue(text);
                            }
                            row.EndRow();
                            count++;
                            if (count % BatchCheckInterval == 0) onProgress?.Invoke(count);
                        }
                    }

                    tx.Commit();
                    onProgress?.Invoke(count);
                    if (longNumericCells > 0) onLongNumericCells?.Invoke(longNumericCells);
                    return count;
                }
                catch
                {
                    try { tx.Rollback(); } catch { }
                    try { ExecNonQuery(connection, $"DROP TABLE IF EXISTS {quotedTable};"); } catch { }
                    throw;
                }
            }
        }

        private static string[] CreateUniformTypes(int count, string typeName)
        {
            var types = new string[count];
            for (int i = 0; i < count; i++) types[i] = typeName;
            return types;
        }

        private static void CreateTable(DuckDBConnection connection, string tableAlias, IList<string> headers, IList<string> colTypes)
        {
            FileLoader.DropExistingObject(connection, tableAlias);
            string quotedTable = SqlIdentifier.Quote(tableAlias);
            var sb = new StringBuilder();
            sb.Append("CREATE TABLE ").Append(quotedTable).Append(" (");
            for (int c = 0; c < headers.Count; c++)
            {
                if (c > 0) sb.Append(", ");
                sb.Append(SqlIdentifier.Quote(headers[c])).Append(' ').Append(colTypes[c]);
            }
            sb.Append(");");
            ExecNonQuery(connection, sb.ToString());
        }

        private static object[] SnapshotRow(IExcelDataReader reader, int columnCount)
        {
            var row = new object[columnCount];
            int maxCols = Math.Min(columnCount, reader.FieldCount);
            for (int c = 0; c < maxCols; c++)
                row[c] = reader.IsDBNull(c) ? null : reader.GetValue(c);
            return row;
        }

        private static string[] InferColumnTypes(List<object[]> sampleRows, int columnCount, HashSet<int> forcedTextColumns)
        {
            var types = new string[columnCount];
            for (int c = 0; c < columnCount; c++)
            {
                if (forcedTextColumns != null && forcedTextColumns.Contains(c))
                {
                    types[c] = "VARCHAR";
                    continue;
                }

                bool hasValue = false;
                bool allInt = true;
                bool allDouble = true;
                bool allBool = true;
                bool allDate = true;
                bool forceText = false;

                for (int r = 0; r < sampleRows.Count; r++)
                {
                    object v = sampleRows[r][c];
                    if (v == null || v == DBNull.Value) continue;
                    hasValue = true;

                    if (v is string s)
                    {
                        if (s.Length == 0) continue;
                        forceText = true;
                        break;
                    }
                    if (v is bool)
                    {
                        allInt = false;
                        allDouble = false;
                        allDate = false;
                    }
                    else if (v is DateTime)
                    {
                        allInt = false;
                        allDouble = false;
                        allBool = false;
                    }
                    else if (v is double d)
                    {
                        allBool = false;
                        allDate = false;
                        if (double.IsNaN(d) || double.IsInfinity(d) || Math.Floor(d) != d || Math.Abs(d) > 9007199254740992d)
                            allInt = false;
                    }
                    else if (v is int || v is long || v is short || v is byte)
                    {
                        allBool = false;
                        allDate = false;
                    }
                    else
                    {
                        forceText = true;
                        break;
                    }
                }

                if (!hasValue || forceText) types[c] = "VARCHAR";
                else if (allBool) types[c] = "BOOLEAN";
                else if (allDate) types[c] = "TIMESTAMP";
                else if (allInt) types[c] = "BIGINT";
                else if (allDouble) types[c] = "DOUBLE";
                else types[c] = "VARCHAR";
            }
            return types;
        }

        private static void AppendTypedRow(DuckDBAppender appender, object[] values, string[] colTypes, out int conflictColumn)
        {
            conflictColumn = -1;
            var row = appender.CreateRow();
            for (int c = 0; c < colTypes.Length; c++)
            {
                object v = c < values.Length ? values[c] : null;
                if (v == null || v == DBNull.Value)
                {
                    row.AppendNullValue();
                    continue;
                }

                string type = colTypes[c];
                switch (type)
                {
                    case "VARCHAR":
                        row.AppendValue(ValueFormatter.FormatCell(v) ?? string.Empty);
                        break;
                    case "BOOLEAN":
                        if (v is bool b) row.AppendValue(b);
                        else { conflictColumn = c; row.AppendNullValue(); }
                        break;
                    case "TIMESTAMP":
                        if (v is DateTime dt) row.AppendValue(dt);
                        else { conflictColumn = c; row.AppendNullValue(); }
                        break;
                    case "BIGINT":
                        if (v is long l) row.AppendValue(l);
                        else if (v is int i) row.AppendValue((long)i);
                        else if (v is double d && !double.IsNaN(d) && !double.IsInfinity(d) && Math.Floor(d) == d && Math.Abs(d) <= 9007199254740992d)
                            row.AppendValue((long)d);
                        else { conflictColumn = c; row.AppendNullValue(); }
                        break;
                    case "DOUBLE":
                        if (v is double dd) row.AppendValue(dd);
                        else if (v is float ff) row.AppendValue((double)ff);
                        else if (v is int ii) row.AppendValue((double)ii);
                        else if (v is long ll) row.AppendValue((double)ll);
                        else { conflictColumn = c; row.AppendNullValue(); }
                        break;
                    default:
                        row.AppendValue(ValueFormatter.FormatCell(v) ?? string.Empty);
                        break;
                }
            }
            row.EndRow();
        }

        private static string FormatHeaderValue(object val)
        {
            if (val == null || val == DBNull.Value) return string.Empty;
            return ValueFormatter.FormatCell(val) ?? string.Empty;
        }

        private static bool SeekSheet(IExcelDataReader reader, string sheetName)
        {
            if (string.IsNullOrWhiteSpace(sheetName)) return true;
            do
            {
                if (string.Equals(reader.Name, sheetName, StringComparison.OrdinalIgnoreCase))
                    return true;
            } while (reader.NextResult());
            return false;
        }

        private static FileStream OpenReadOnly(string path)
        {
            if (!File.Exists(path))
                throw new FriendlyException("找不到文件：" + path);
            try
            {
                return new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete);
            }
            catch (IOException ex)
            {
                throw new FriendlyException("文件被其他程序占用且无法共享读取：" + Path.GetFileName(path), ex);
            }
            catch (UnauthorizedAccessException ex)
            {
                throw new FriendlyException("没有权限读取文件：" + path, ex);
            }
        }

        private static IExcelDataReader CreateReader(FileStream stream, string path)
        {
            try
            {
                return ExcelReaderFactory.CreateOpenXmlReader(stream);
            }
            catch (Exception ex)
            {
                throw new FriendlyException("无法解析 Excel 文件（" + Path.GetFileName(path) + "），请确认是有效的 .xlsx / .xlsm 文件。", ex);
            }
        }

        private static void EnsureSupportedExtension(string path)
        {
            string ext = (Path.GetExtension(path) ?? string.Empty).ToLowerInvariant();
            if (ext == ".xls")
                throw new FriendlyException("暂不支持 Excel 97-2003 老格式 (.xls)，请在 Excel 中另存为 .xlsx 后再挂接。");
            if (ext != ".xlsx" && ext != ".xlsm")
                throw new FriendlyException("不支持的 Excel 扩展名：" + ext);
        }

        private static void ExecNonQuery(DuckDBConnection connection, string sql)
        {
            using (var cmd = connection.CreateCommand())
            {
                cmd.CommandText = sql;
                cmd.ExecuteNonQuery();
            }
        }
    }
}
