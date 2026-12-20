using System;
using System.Diagnostics;
using System.Threading;
using DuckDB.NET.Data;
using DuckLens.Core.Engine;

namespace DuckLens.Core.Analysis
{
    /// <summary>单列数据画像分析：总行数 / 空值数 / 空字符串数 / 唯一值数 / 极值 / Top N 频次分布。</summary>
    public static class ColumnProfiler
    {
        private static string FormatDecimalText(object value)
        {
            string text = Convert.ToString(value, System.Globalization.CultureInfo.InvariantCulture) ?? string.Empty;
            if (text.Contains('.'))
                text = text.TrimEnd('0').TrimEnd('.');
            return text;
        }

        public static ColumnProfile Profile(
            DuckDBConnection connection,
            string tableAlias,
            string columnName,
            string dataType = "",
            int topN = 10,
            CancellationToken ct = default)
        {
            if (connection == null) throw new ArgumentNullException(nameof(connection));
            if (string.IsNullOrWhiteSpace(tableAlias)) throw new ArgumentException("tableAlias 不能为空", nameof(tableAlias));
            if (string.IsNullOrWhiteSpace(columnName)) throw new ArgumentException("columnName 不能为空", nameof(columnName));

            var sw = Stopwatch.StartNew();
            string qt = SqlIdentifier.Quote(tableAlias);
            string qc = SqlIdentifier.Quote(columnName);
            int limit = topN <= 0 ? 10 : topN;

            var profile = new ColumnProfile
            {
                TableAlias = tableAlias,
                ColumnName = columnName,
                DataType = dataType ?? string.Empty
            };

            ct.ThrowIfCancellationRequested();
            using (var cmd = connection.CreateCommand())
            using (ct.Register(() => { try { cmd.Cancel(); } catch { } }))
            {
                // 文本模式下数值列是 VARCHAR：直接用 MIN/MAX 会按字典序比较（"9" > "10"），
                // 因此同时计算数值化后的极值，数值化成功且与文本不同的场景优先展示数值极值
                cmd.CommandText = $@"
SELECT
    COUNT(*) AS total_rows,
    COUNT(*) FILTER (WHERE {qc} IS NULL) AS null_count,
    COUNT(*) FILTER (WHERE {qc} IS NOT NULL AND CAST({qc} AS VARCHAR) = '') AS empty_count,
    COUNT(DISTINCT {qc}) AS distinct_count,
    CAST(MIN({qc}) AS VARCHAR) AS min_val,
    CAST(MAX({qc}) AS VARCHAR) AS max_val,
    MIN(LENGTH(CAST({qc} AS VARCHAR))) FILTER (WHERE {qc} IS NOT NULL) AS min_len,
    MAX(LENGTH(CAST({qc} AS VARCHAR))) FILTER (WHERE {qc} IS NOT NULL) AS max_len,
    COUNT(TRY_CAST(CAST({qc} AS VARCHAR) AS DECIMAL(38,6))) AS numeric_count,
    COUNT(*) FILTER (WHERE {qc} IS NOT NULL) AS non_null_count,
    CAST(MIN(TRY_CAST(CAST({qc} AS VARCHAR) AS DECIMAL(38,6))) AS VARCHAR) AS num_min,
    CAST(MAX(TRY_CAST(CAST({qc} AS VARCHAR) AS DECIMAL(38,6))) AS VARCHAR) AS num_max,
    CAST(ARG_MIN({qc}, LENGTH(CAST({qc} AS VARCHAR))) AS VARCHAR) AS shortest_val,
    CAST(ARG_MAX({qc}, LENGTH(CAST({qc} AS VARCHAR))) AS VARCHAR) AS longest_val
FROM {qt}";

                using (var reader = cmd.ExecuteReader())
                {
                    if (reader.Read())
                    {
                        profile.TotalRows = reader.IsDBNull(0) ? 0 : Convert.ToInt64(reader.GetValue(0));
                        profile.NullCount = reader.IsDBNull(1) ? 0 : Convert.ToInt64(reader.GetValue(1));
                        profile.EmptyStringCount = reader.IsDBNull(2) ? 0 : Convert.ToInt64(reader.GetValue(2));
                        profile.DistinctCount = reader.IsDBNull(3) ? 0 : Convert.ToInt64(reader.GetValue(3));
                        profile.MinValue = reader.IsDBNull(4) ? null : ValueFormatter.FormatCell(reader.GetValue(4));
                        profile.MaxValue = reader.IsDBNull(5) ? null : ValueFormatter.FormatCell(reader.GetValue(5));
                        profile.MinLength = reader.IsDBNull(6) ? (int?)null : Convert.ToInt32(reader.GetValue(6));
                        profile.MaxLength = reader.IsDBNull(7) ? (int?)null : Convert.ToInt32(reader.GetValue(7));
                        // 若列中非空值全部可解析为数值，使用数值极值（避免文本字典序误判）
                        if (reader.FieldCount >= 14 && !reader.IsDBNull(8) && !reader.IsDBNull(9))
                        {
                            long numericCount = Convert.ToInt64(reader.GetValue(8));
                            long nonNullCount = Convert.ToInt64(reader.GetValue(9));
                            if (numericCount > 0 && numericCount == nonNullCount)
                            {
                                if (!reader.IsDBNull(10)) profile.MinValue = FormatDecimalText(reader.GetValue(10));
                                if (!reader.IsDBNull(11)) profile.MaxValue = FormatDecimalText(reader.GetValue(11));
                                profile.NumericExtremes = true;
                            }
                        }
                        if (reader.FieldCount >= 14)
                        {
                            if (!reader.IsDBNull(12)) profile.ShortestValue = ValueFormatter.FormatCell(reader.GetValue(12));
                            if (!reader.IsDBNull(13)) profile.LongestValue = ValueFormatter.FormatCell(reader.GetValue(13));
                        }
                    }
                }

                ct.ThrowIfCancellationRequested();

                cmd.CommandText = $@"
SELECT CAST({qc} AS VARCHAR) AS val, COUNT(*) AS cnt
FROM {qt}
GROUP BY CAST({qc} AS VARCHAR)
ORDER BY cnt DESC, val ASC NULLS LAST
LIMIT {limit}";

                using (var reader = cmd.ExecuteReader())
                {
                    while (reader.Read())
                    {
                        bool isNull = reader.IsDBNull(0);
                        string val = isNull ? string.Empty : (ValueFormatter.FormatCell(reader.GetValue(0)) ?? string.Empty);
                        long cnt = reader.IsDBNull(1) ? 0 : Convert.ToInt64(reader.GetValue(1));
                        double pct = profile.TotalRows <= 0 ? 0 : (double)cnt * 100.0 / profile.TotalRows;
                        profile.TopValues.Add(new ValueFrequency
                        {
                            Value = val,
                            IsNull = isNull,
                            Count = cnt,
                            Percent = pct
                        });
                    }
                }
            }

            sw.Stop();
            profile.Elapsed = sw.Elapsed;
            return profile;
        }
    }
}
