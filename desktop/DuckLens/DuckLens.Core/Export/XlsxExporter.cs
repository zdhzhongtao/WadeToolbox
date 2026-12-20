using System;
using System.Data;
using System.Globalization;
using System.Numerics;
using System.Threading;
using DuckLens.Core.Engine;
using MiniExcelLibs;

namespace DuckLens.Core.Export
{
    /// <summary>
    /// 流式 .xlsx 导出器（基于 MiniExcel，直接消费 IDataReader，避免把整表加载进内存）。
    /// 对超 15 位长数字 / 前导零文本严格保持字符串写入，避免 Excel 截断精度。
    /// </summary>
    public static class XlsxExporter
    {
        public const int MaxExcelDataRows = 1_048_575;

        public static string ExportReader(
            IDataReader reader,
            string targetPath,
            bool ensureUnique = true,
            string sheetName = "查询结果",
            Action<long> onProgress = null,
            CancellationToken ct = default)
        {
            if (reader == null) throw new ArgumentNullException(nameof(reader));
            if (string.IsNullOrWhiteSpace(targetPath)) throw new FriendlyException("请选择要保存的文件路径。");

            string dir = System.IO.Path.GetDirectoryName(targetPath);
            if (!string.IsNullOrEmpty(dir)) System.IO.Directory.CreateDirectory(dir);

            string tmp = targetPath + "." + Guid.NewGuid().ToString("N") + ".tmp.xlsx";
            string safeSheet = SanitizeSheetName(sheetName);

            try
            {
                using (var adapter = new SafeExportDataReader(reader, onProgress, ct))
                {
                    MiniExcel.SaveAs(tmp, adapter, printHeader: true, sheetName: safeSheet, excelType: ExcelType.XLSX, overwriteFile: true);
                    onProgress?.Invoke(adapter.RowCount);
                }
                return FileNameHelper.MoveToUnique(tmp, targetPath, ensureUnique);
            }
            catch
            {
                try { if (System.IO.File.Exists(tmp)) System.IO.File.Delete(tmp); } catch { }
                throw;
            }
        }

        private static string SanitizeSheetName(string name)
        {
            string s = (name ?? string.Empty).Trim();
            char[] invalid = { '[', ']', ':', '*', '?', '/', '\\' };
            foreach (char ch in invalid) s = s.Replace(ch, '_');
            if (s.Length == 0) s = "Sheet1";
            if (s.Length > 31) s = s.Substring(0, 31);
            return s;
        }

        /// <summary>
        /// 包装 IDataReader：列名去重、取消检查、Excel 行上限检查、大整数转文本保真。
        /// </summary>
        private sealed class SafeExportDataReader : IDataReader
        {
            private readonly IDataReader _inner;
            private readonly string[] _headers;
            private readonly Action<long> _onProgress;
            private readonly CancellationToken _ct;
            private long _rowCount;

            public SafeExportDataReader(IDataReader inner, Action<long> onProgress, CancellationToken ct)
            {
                _inner = inner;
                _onProgress = onProgress;
                _ct = ct;

                var raw = new string[inner.FieldCount];
                for (int i = 0; i < raw.Length; i++) raw[i] = inner.GetName(i);
                _headers = SqlIdentifier.DeduplicateColumnNames(raw).ToArray();
            }

            public long RowCount => _rowCount;

            public bool Read()
            {
                if ((_rowCount & 0x3FF) == 0) _ct.ThrowIfCancellationRequested();
                bool ok = _inner.Read();
                if (!ok) return false;
                _rowCount++;
                if (_rowCount > MaxExcelDataRows)
                    throw new FriendlyException("结果集超过 Excel 单工作表上限（1,048,575 行），请改用流式 CSV 导出。");
                if ((_rowCount & 0xFFF) == 0) _onProgress?.Invoke(_rowCount);
                return true;
            }

            public int FieldCount => _headers.Length;
            public string GetName(int i) => _headers[i];

            public object GetValue(int i)
            {
                if (_inner.IsDBNull(i)) return null;
                object val = _inner.GetValue(i);
                if (val == null || val == DBNull.Value) return null;

                // 字符串原样保留（前导零、18 位单号绝不转换）
                if (val is string s) return s;
                // Excel double 仅保 15 位有效数字，超长整数/高精度 decimal 一律转字符串防静默截断
                if (val is Int128 i128) return i128.ToString(CultureInfo.InvariantCulture);
                if (val is UInt128 u128) return u128.ToString(CultureInfo.InvariantCulture);
                if (val is BigInteger bi) return bi.ToString(CultureInfo.InvariantCulture);
                if (val is long l && Math.Abs(l) > 999_999_999_999_999L)
                    return l.ToString(CultureInfo.InvariantCulture);
                if (val is ulong ul && ul > 999_999_999_999_999UL)
                    return ul.ToString(CultureInfo.InvariantCulture);
                if (val is decimal dec)
                {
                    string ds = dec.ToString("G29", CultureInfo.InvariantCulture);
                    if (CountDigits(ds) > 15) return ds;
                    return dec;
                }
                if (val is DateOnly dOnly) return dOnly.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture);
                if (val is TimeOnly tOnly) return tOnly.ToString("HH:mm:ss", CultureInfo.InvariantCulture);
                if (val is DateTimeOffset dto) return dto.ToString("yyyy-MM-dd HH:mm:ss zzz", CultureInfo.InvariantCulture);
                if (val is byte[] bytes) return "0x" + Convert.ToHexString(bytes);
                return val;
            }

            private static int CountDigits(string s)
            {
                int n = 0;
                foreach (char ch in s)
                    if (ch >= '0' && ch <= '9') n++;
                return n;
            }

            public object this[int i] => GetValue(i);
            public object this[string name] => GetValue(GetOrdinal(name));
            public int Depth => _inner.Depth;
            public bool IsClosed => _inner.IsClosed;
            public int RecordsAffected => _inner.RecordsAffected;
            public bool GetBoolean(int i) => _inner.GetBoolean(i);
            public byte GetByte(int i) => _inner.GetByte(i);
            public long GetBytes(int i, long fieldOffset, byte[] buffer, int bufferoffset, int length) => _inner.GetBytes(i, fieldOffset, buffer, bufferoffset, length);
            public char GetChar(int i) => _inner.GetChar(i);
            public long GetChars(int i, long fieldoffset, char[] buffer, int bufferoffset, int length) => _inner.GetChars(i, fieldoffset, buffer, bufferoffset, length);
            public IDataReader GetData(int i) => _inner.GetData(i);
            public string GetDataTypeName(int i) => _inner.GetDataTypeName(i);
            public DateTime GetDateTime(int i) => _inner.GetDateTime(i);
            public decimal GetDecimal(int i) => _inner.GetDecimal(i);
            public double GetDouble(int i) => _inner.GetDouble(i);
            public Type GetFieldType(int i) => _inner.GetFieldType(i);
            public float GetFloat(int i) => _inner.GetFloat(i);
            public Guid GetGuid(int i) => _inner.GetGuid(i);
            public short GetInt16(int i) => _inner.GetInt16(i);
            public int GetInt32(int i) => _inner.GetInt32(i);
            public long GetInt64(int i) => _inner.GetInt64(i);
            public int GetOrdinal(string name)
            {
                for (int i = 0; i < _headers.Length; i++)
                    if (string.Equals(_headers[i], name, StringComparison.OrdinalIgnoreCase)) return i;
                return -1;
            }
            public DataTable GetSchemaTable() => _inner.GetSchemaTable();
            public string GetString(int i) => ValueFormatter.FormatCell(GetValue(i)) ?? string.Empty;
            public int GetValues(object[] values)
            {
                int count = Math.Min(values.Length, _headers.Length);
                for (int i = 0; i < count; i++) values[i] = GetValue(i);
                return count;
            }
            public bool IsDBNull(int i) => _inner.IsDBNull(i);
            public bool NextResult() => _inner.NextResult();
            public void Close() { }
            public void Dispose() { }
        }
    }
}
