using System;
using System.Globalization;
using System.Numerics;

namespace DuckLens.Core.Engine
{
    /// <summary>
    /// 单元格值格式化器：严格保留字符串前导零与长数字完整精度，避免整数科学计数法。
    /// </summary>
    public static class ValueFormatter
    {
        public static string FormatCell(object value)
        {
            if (value == null || value == DBNull.Value) return null;

            if (value is string s) return s;
            if (value is bool b) return b ? "true" : "false";
            if (value is DateTime dt)
            {
                if (dt.TimeOfDay == TimeSpan.Zero)
                    return dt.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture);
                if (dt.Millisecond == 0)
                    return dt.ToString("yyyy-MM-dd HH:mm:ss", CultureInfo.InvariantCulture);
                return dt.ToString("yyyy-MM-dd HH:mm:ss.fff", CultureInfo.InvariantCulture);
            }
            if (value is DateTimeOffset dto)
            {
                return dto.ToString("yyyy-MM-dd HH:mm:ss zzz", CultureInfo.InvariantCulture);
            }
            if (value is DateOnly dOnly)
            {
                return dOnly.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture);
            }
            if (value is TimeOnly tOnly)
            {
                return tOnly.Millisecond == 0
                    ? tOnly.ToString("HH:mm:ss", CultureInfo.InvariantCulture)
                    : tOnly.ToString("HH:mm:ss.fff", CultureInfo.InvariantCulture);
            }
            if (value is TimeSpan ts) return ts.ToString("c", CultureInfo.InvariantCulture);
            if (value is decimal dec) return dec.ToString("G29", CultureInfo.InvariantCulture);
            if (value is BigInteger bi) return bi.ToString(CultureInfo.InvariantCulture);
            if (value is Int128 i128) return i128.ToString(CultureInfo.InvariantCulture);
            if (value is UInt128 u128) return u128.ToString(CultureInfo.InvariantCulture);
            if (value is long l) return l.ToString(CultureInfo.InvariantCulture);
            if (value is ulong ul) return ul.ToString(CultureInfo.InvariantCulture);
            if (value is int i) return i.ToString(CultureInfo.InvariantCulture);
            if (value is uint ui) return ui.ToString(CultureInfo.InvariantCulture);
            if (value is short sh) return sh.ToString(CultureInfo.InvariantCulture);
            if (value is ushort ush) return ush.ToString(CultureInfo.InvariantCulture);
            if (value is byte by) return by.ToString(CultureInfo.InvariantCulture);
            if (value is sbyte sb) return sb.ToString(CultureInfo.InvariantCulture);
            if (value is double d) return FormatDouble(d);
            if (value is float f) return FormatDouble(f);
            if (value is byte[] bytes) return "0x" + Convert.ToHexString(bytes);
            // DuckDB LIST / STRUCT / MAP 等复合值：递归格式化为 JSON 风格文本，而不是 CLR 类型名
            if (value is System.Collections.IDictionary dict)
            {
                var sbDict = new System.Text.StringBuilder("{");
                bool first = true;
                foreach (System.Collections.DictionaryEntry entry in dict)
                {
                    if (!first) sbDict.Append(", ");
                    first = false;
                    sbDict.Append('"').Append(EscapeJsonString(Convert.ToString(entry.Key, CultureInfo.InvariantCulture) ?? "")).Append("\": ");
                    sbDict.Append(FormatNested(entry.Value));
                }
                sbDict.Append('}');
                return sbDict.ToString();
            }
            if (value is System.Collections.IEnumerable enumerable && !(value is string))
            {
                var sbList = new System.Text.StringBuilder("[");
                bool first = true;
                foreach (object item in enumerable)
                {
                    if (!first) sbList.Append(", ");
                    first = false;
                    sbList.Append(FormatNested(item));
                }
                sbList.Append(']');
                return sbList.ToString();
            }

            return Convert.ToString(value, CultureInfo.InvariantCulture) ?? string.Empty;
        }

        private static string FormatNested(object value)
        {
            if (value == null || value == DBNull.Value) return "null";
            if (value is string str) return "\"" + EscapeJsonString(str) + "\"";
            if (value is bool b) return b ? "true" : "false";
            if (value is System.Collections.IDictionary || (value is System.Collections.IEnumerable && !(value is byte[])))
                return FormatCell(value);
            return FormatCell(value);
        }

        private static string EscapeJsonString(string s) =>
            s.Replace("\\", "\\\\").Replace("\"", "\\\"").Replace("\r", "\\r").Replace("\n", "\\n").Replace("\t", "\\t");

        /// <summary>格式化浮点数字：常规范围尽量不输出科学计数法（如 123456789012 -> "123456789012"）。</summary>
        public static string FormatDouble(double d)
        {
            if (double.IsNaN(d)) return "NaN";
            if (double.IsInfinity(d)) return d > 0 ? "Infinity" : "-Infinity";
            if (d == 0) return "0";

            double abs = Math.Abs(d);
            if (abs >= 1e-4 && abs < 1e15)
            {
                if (Math.Floor(d) == d && abs <= 9007199254740992d)
                    return ((long)d).ToString(CultureInfo.InvariantCulture);
                return d.ToString("0.###############", CultureInfo.InvariantCulture);
            }
            return d.ToString("G17", CultureInfo.InvariantCulture);
        }

        /// <summary>检测字符串是否为带前导零的数字编码（如 "00012345"）或超 15 位长数字。</summary>
        public static bool IsProtectedIdentifierText(string text)
        {
            if (string.IsNullOrEmpty(text)) return false;
            bool allDigits = true;
            for (int i = 0; i < text.Length; i++)
            {
                if (text[i] < '0' || text[i] > '9')
                {
                    allDigits = false;
                    break;
                }
            }
            if (!allDigits) return false;
            if (text.Length > 1 && text[0] == '0') return true;
            if (text.Length > 15) return true;
            return false;
        }
    }
}
