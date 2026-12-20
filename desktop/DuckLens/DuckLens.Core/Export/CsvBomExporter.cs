using System;
using System.Collections.Generic;
using System.Data;
using System.Globalization;
using System.IO;
using System.Text;
using System.Threading;
using DuckLens.Core.Engine;

namespace DuckLens.Core.Export
{
    /// <summary>
    /// 流式 UTF-8 BOM CSV 导出器（Excel 双击中文无乱码，重名自动加序号不覆盖）。
    /// </summary>
    public static class CsvBomExporter
    {
        public static string ExportReader(
            IDataReader reader,
            string targetPath,
            bool ensureUnique = true,
            bool shieldFormulas = true,
            Action<long> onProgress = null,
            CancellationToken ct = default)
        {
            if (reader == null) throw new ArgumentNullException(nameof(reader));
            if (string.IsNullOrWhiteSpace(targetPath)) throw new FriendlyException("请选择要保存的文件路径。");

            string dir = Path.GetDirectoryName(targetPath);
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);

            string tmp = targetPath + "." + Guid.NewGuid().ToString("N") + ".tmp";
            long rowCount = 0;

            try
            {
                int fieldCount = reader.FieldCount;
                var rawHeaders = new string[fieldCount];
                for (int i = 0; i < fieldCount; i++) rawHeaders[i] = reader.GetName(i);
                var headers = SqlIdentifier.DeduplicateColumnNames(rawHeaders);

                using (var fs = new FileStream(tmp, FileMode.Create, FileAccess.Write, FileShare.None, bufferSize: 65536))
                using (var writer = new StreamWriter(fs, new UTF8Encoding(true), bufferSize: 65536))
                {
                    for (int c = 0; c < headers.Count; c++)
                    {
                        if (c > 0) writer.Write(',');
                        writer.Write(Escape(headers[c], shieldFormulas));
                    }
                    writer.Write("\r\n");

                    while (reader.Read())
                    {
                        if ((rowCount & 0x3FF) == 0) ct.ThrowIfCancellationRequested();
                        for (int c = 0; c < fieldCount; c++)
                        {
                            if (c > 0) writer.Write(',');
                            string text = ValueFormatter.FormatCell(reader.IsDBNull(c) ? null : reader.GetValue(c));
                            writer.Write(Escape(text ?? string.Empty, shieldFormulas));
                        }
                        writer.Write("\r\n");
                        rowCount++;
                        if ((rowCount & 0xFFF) == 0) onProgress?.Invoke(rowCount);
                    }
                    writer.Flush();
                }

                onProgress?.Invoke(rowCount);
                return FileNameHelper.MoveToUnique(tmp, targetPath, ensureUnique);
            }
            catch
            {
                try { if (File.Exists(tmp)) File.Delete(tmp); } catch { }
                throw;
            }
        }

        public static string ExportPage(
            IList<string> headers,
            IEnumerable<string[]> rows,
            string targetPath,
            bool ensureUnique = true,
            bool shieldFormulas = true)
        {
            if (headers == null || headers.Count == 0) throw new FriendlyException("没有可导出的列。");
            string dir = Path.GetDirectoryName(targetPath);
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);

            string tmp = targetPath + "." + Guid.NewGuid().ToString("N") + ".tmp";
            try
            {
                using (var fs = new FileStream(tmp, FileMode.Create, FileAccess.Write, FileShare.None, bufferSize: 65536))
                using (var writer = new StreamWriter(fs, new UTF8Encoding(true), bufferSize: 65536))
                {
                    for (int c = 0; c < headers.Count; c++)
                    {
                        if (c > 0) writer.Write(',');
                        writer.Write(Escape(headers[c], shieldFormulas));
                    }
                    writer.Write("\r\n");

                    if (rows != null)
                    {
                        foreach (var row in rows)
                        {
                            for (int c = 0; c < headers.Count; c++)
                            {
                                if (c > 0) writer.Write(',');
                                string val = (row != null && c < row.Length) ? row[c] : null;
                                writer.Write(Escape(val ?? string.Empty, shieldFormulas));
                            }
                            writer.Write("\r\n");
                        }
                    }
                }

                return FileNameHelper.MoveToUnique(tmp, targetPath, ensureUnique);
            }
            catch
            {
                try { if (File.Exists(tmp)) File.Delete(tmp); } catch { }
                throw;
            }
        }

        public static string Escape(string value, bool shieldFormulas = true)
        {
            if (string.IsNullOrEmpty(value)) return string.Empty;
            string text = shieldFormulas ? Shield(value) : value;
            bool needQuote = text.IndexOf(',') >= 0
                             || text.IndexOf('"') >= 0
                             || text.IndexOf('\n') >= 0
                             || text.IndexOf('\r') >= 0;
            if (!needQuote) return text;
            return "\"" + text.Replace("\"", "\"\"") + "\"";
        }

        /// <summary>防 CSV 公式注入：仅对 = @ \t 及非纯数字 +/- 前置单引号。</summary>
        public static string Shield(string value)
        {
            if (string.IsNullOrEmpty(value)) return string.Empty;
            char first = value[0];
            if (first == '=' || first == '@' || first == '\t') return "'" + value;
            if ((first == '+' || first == '-') && !decimal.TryParse(value, NumberStyles.Float, CultureInfo.InvariantCulture, out _))
                return "'" + value;
            return value;
        }
    }
}
