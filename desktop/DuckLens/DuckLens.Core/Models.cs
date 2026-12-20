using System;
using System.Collections.Generic;
using System.IO;

namespace DuckLens.Core
{
    /// <summary>支持的本地数据文件格式。</summary>
    public enum SourceFormat
    {
        Csv,
        Tsv,
        Excel,
        Parquet,
        Json,
        Jsonl
    }

    /// <summary>字段元数据。</summary>
    public sealed class ColumnInfo
    {
        public string Name { get; set; } = string.Empty;
        public string DataType { get; set; } = "VARCHAR";
        public bool Nullable { get; set; } = true;

        public override string ToString() => Name + " (" + DataType + ")";
    }

    /// <summary>Excel 工作表信息。</summary>
    public sealed class SheetInfo
    {
        public int Index { get; set; }
        public string Name { get; set; } = string.Empty;
        public int EstimatedRows { get; set; }
    }

    /// <summary>已挂接到 DuckDB 会话的数据表或只读视图。</summary>
    public sealed class AttachedTable
    {
        public string Alias { get; set; } = string.Empty;
        public string DisplayName { get; set; } = string.Empty;
        public string FilePath { get; set; } = string.Empty;
        public string SheetName { get; set; }
        public SourceFormat Format { get; set; }
        public string EncodingName { get; set; } = "auto";
        public char Delimiter { get; set; }
        public bool AllText { get; set; } = true;
        public long RowCount { get; set; }
        public bool IsMaterializedTable { get; set; }
        public string BackingTempFile { get; set; }
        /// <summary>挂接过程中的非阻断性警告（如 xlsx 数值单元格精度可能丢失）。</summary>
        public string Warning { get; set; }
        public DateTime AttachedAt { get; set; } = DateTime.Now;
        public List<ColumnInfo> Columns { get; set; } = new List<ColumnInfo>();

        public string FileName => string.IsNullOrEmpty(FilePath) ? DisplayName : Path.GetFileName(FilePath);

        public string FormatLabel
        {
            get
            {
                switch (Format)
                {
                    case SourceFormat.Csv: return "CSV";
                    case SourceFormat.Tsv: return "TSV";
                    case SourceFormat.Excel: return "Excel";
                    case SourceFormat.Parquet: return "Parquet";
                    case SourceFormat.Json: return "JSON";
                    case SourceFormat.Jsonl: return "JSONL";
                    default: return Format.ToString();
                }
            }
        }
    }

    /// <summary>分页查询结果。</summary>
    public sealed class QueryResultPage
    {
        public string Sql { get; set; } = string.Empty;
        public bool IsSelectLike { get; set; }
        public List<ColumnInfo> Columns { get; set; } = new List<ColumnInfo>();
        /// <summary>当前页行数据；SQL NULL 存为 null，空字符串存为 ""。</summary>
        public List<string[]> Rows { get; set; } = new List<string[]>();
        public long TotalRows { get; set; }
        public int PageIndex { get; set; }
        public int PageSize { get; set; } = 2000;
        public long AffectedRows { get; set; }
        /// <summary>本次执行在最终查询之前已执行的预处理语句条数（如 CREATE TEMP VIEW / SET）。</summary>
        public int PreStatementCount { get; set; }
        public TimeSpan Elapsed { get; set; }
        public string Message { get; set; } = string.Empty;

        public int TotalPages
        {
            get
            {
                if (!IsSelectLike || PageSize <= 0 || TotalRows <= 0) return 1;
                return (int)((TotalRows + PageSize - 1) / PageSize);
            }
        }

        public bool HasPrevPage => IsSelectLike && PageIndex > 0;
        public bool HasNextPage => IsSelectLike && (PageIndex + 1) < TotalPages;
    }

    /// <summary>单列值频次项。</summary>
    public sealed class ValueFrequency
    {
        public string Value { get; set; } = string.Empty;
        public bool IsNull { get; set; }
        public long Count { get; set; }
        public double Percent { get; set; }
    }

    /// <summary>单列数据画像结果。</summary>
    public sealed class ColumnProfile
    {
        public string TableAlias { get; set; } = string.Empty;
        public string ColumnName { get; set; } = string.Empty;
        public string DataType { get; set; } = string.Empty;
        public long TotalRows { get; set; }
        public long NullCount { get; set; }
        public long EmptyStringCount { get; set; }
        public long DistinctCount { get; set; }
        public string MinValue { get; set; }
        public string MaxValue { get; set; }
        public int? MinLength { get; set; }
        public int? MaxLength { get; set; }
        public bool NumericExtremes { get; set; }
        public string ShortestValue { get; set; }
        public string LongestValue { get; set; }
        public TimeSpan Elapsed { get; set; }
        public List<ValueFrequency> TopValues { get; set; } = new List<ValueFrequency>();

        public double NullPercent => TotalRows <= 0 ? 0 : (double)NullCount * 100.0 / TotalRows;
        public double DistinctPercent => TotalRows <= 0 ? 0 : (double)DistinctCount * 100.0 / TotalRows;
    }

    /// <summary>文件挂接选项。</summary>
    public sealed class AttachOptions
    {
        public bool AllText { get; set; } = true;
        public string EncodingName { get; set; } = "auto";
        public char Delimiter { get; set; }
        public string SheetName { get; set; }
        public string PreferredAlias { get; set; }
    }
}
