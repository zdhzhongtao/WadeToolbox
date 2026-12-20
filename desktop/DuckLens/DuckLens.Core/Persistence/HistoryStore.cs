using System;
using System.Collections.Generic;
using System.IO;
using System.Text.Encodings.Web;
using System.Text.Json;

namespace DuckLens.Core.Persistence
{
    public sealed class SqlHistoryEntry
    {
        public DateTime ExecutedAt { get; set; } = DateTime.Now;
        public string Sql { get; set; } = string.Empty;
        public long DurationMs { get; set; }
        public long RowCount { get; set; }
        public bool Succeeded { get; set; } = true;
        public string ErrorMessage { get; set; } = string.Empty;
    }

    /// <summary>保留最近 100 条 SQL 执行历史，原子落盘 history.json。</summary>
    public sealed class HistoryStore
    {
        public const int MaxEntries = 100;

        private static readonly JsonSerializerOptions JsonOptions = new JsonSerializerOptions
        {
            WriteIndented = true,
            Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping
        };

        private readonly string _dataDir;
        private readonly List<SqlHistoryEntry> _entries = new List<SqlHistoryEntry>();

        public HistoryStore(string dataDir)
        {
            _dataDir = dataDir ?? string.Empty;
            Reload();
        }

        public string FilePath => Path.Combine(_dataDir, "history.json");

        public IReadOnlyList<SqlHistoryEntry> Entries => _entries;

        public void Reload()
        {
            _entries.Clear();
            if (string.IsNullOrEmpty(_dataDir)) return;
            try
            {
                var loaded = AtomicFile.ReadJson<List<SqlHistoryEntry>>(FilePath, JsonOptions);
                if (loaded != null)
                {
                    foreach (var item in loaded)
                    {
                        if (item != null && !string.IsNullOrWhiteSpace(item.Sql))
                            _entries.Add(item);
                    }
                    if (_entries.Count > MaxEntries)
                        _entries.RemoveRange(MaxEntries, _entries.Count - MaxEntries);
                }
            }
            catch { }
        }

        public void Record(string sql, long durationMs, long rowCount, bool succeeded, string errorMessage = null)
        {
            string trimmed = (sql ?? string.Empty).Trim();
            if (trimmed.Length == 0) return;

            // 若与最新一条完全相同，刷新时间与统计而不是重复堆叠
            if (_entries.Count > 0 && string.Equals(_entries[0].Sql, trimmed, StringComparison.Ordinal))
            {
                _entries[0].ExecutedAt = DateTime.Now;
                _entries[0].DurationMs = durationMs;
                _entries[0].RowCount = rowCount;
                _entries[0].Succeeded = succeeded;
                _entries[0].ErrorMessage = errorMessage ?? string.Empty;
            }
            else
            {
                _entries.Insert(0, new SqlHistoryEntry
                {
                    ExecutedAt = DateTime.Now,
                    Sql = trimmed,
                    DurationMs = durationMs,
                    RowCount = rowCount,
                    Succeeded = succeeded,
                    ErrorMessage = errorMessage ?? string.Empty
                });
            }

            if (_entries.Count > MaxEntries)
                _entries.RemoveRange(MaxEntries, _entries.Count - MaxEntries);

            Save();
        }

        public void Clear()
        {
            _entries.Clear();
            Save();
        }

        public void Save()
        {
            if (string.IsNullOrEmpty(_dataDir)) return;
            Directory.CreateDirectory(_dataDir);
            AtomicFile.WriteJson(FilePath, _entries, JsonOptions);
        }
    }
}
