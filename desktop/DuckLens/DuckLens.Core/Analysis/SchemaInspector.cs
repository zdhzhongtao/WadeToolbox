using System;
using System.Collections.Generic;
using DuckDB.NET.Data;
using DuckLens.Core.Engine;

namespace DuckLens.Core.Analysis
{
    /// <summary>读取 DuckDB 表/视图的列元数据与总行数。</summary>
    public static class SchemaInspector
    {
        public static List<ColumnInfo> DescribeColumns(DuckDBConnection connection, string tableAlias)
        {
            var cols = new List<ColumnInfo>();
            string quoted = SqlIdentifier.Quote(tableAlias);

            using (var cmd = connection.CreateCommand())
            {
                cmd.CommandText = $"DESCRIBE {quoted}";
                using (var reader = cmd.ExecuteReader())
                {
                    while (reader.Read())
                    {
                        string name = reader.IsDBNull(0) ? string.Empty : Convert.ToString(reader.GetValue(0));
                        string type = reader.FieldCount > 1 && !reader.IsDBNull(1)
                            ? Convert.ToString(reader.GetValue(1))
                            : "VARCHAR";
                        string nullFlag = reader.FieldCount > 2 && !reader.IsDBNull(2)
                            ? Convert.ToString(reader.GetValue(2))
                            : "YES";

                        cols.Add(new ColumnInfo
                        {
                            Name = name ?? string.Empty,
                            DataType = type ?? "VARCHAR",
                            Nullable = !string.Equals(nullFlag, "NO", StringComparison.OrdinalIgnoreCase)
                        });
                    }
                }
            }

            return cols;
        }

        public static long CountRows(DuckDBConnection connection, string tableAlias)
        {
            string quoted = SqlIdentifier.Quote(tableAlias);
            using (var cmd = connection.CreateCommand())
            {
                cmd.CommandText = $"SELECT COUNT(*) FROM {quoted}";
                object scalar = cmd.ExecuteScalar();
                return scalar == null || scalar == DBNull.Value ? 0L : Convert.ToInt64(scalar);
            }
        }
    }
}
