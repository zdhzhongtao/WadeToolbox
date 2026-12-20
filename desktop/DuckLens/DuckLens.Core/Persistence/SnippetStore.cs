using System;
using System.Collections.Generic;
using System.IO;
using System.Text.Encodings.Web;
using System.Text.Json;

namespace DuckLens.Core.Persistence
{
    public sealed class SqlSnippet
    {
        public string Id { get; set; } = Guid.NewGuid().ToString("N");
        public string Name { get; set; } = string.Empty;
        public string Category { get; set; } = "常用";
        public string Sql { get; set; } = string.Empty;
        public DateTime CreatedAt { get; set; } = DateTime.Now;
        public DateTime UpdatedAt { get; set; } = DateTime.Now;
    }

    /// <summary>用户收藏的 SQL 片段存储，原子落盘 snippets.json。</summary>
    public sealed class SnippetStore
    {
        private static readonly JsonSerializerOptions JsonOptions = new JsonSerializerOptions
        {
            WriteIndented = true,
            Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping
        };

        private readonly string _dataDir;
        private readonly List<SqlSnippet> _items = new List<SqlSnippet>();

        public SnippetStore(string dataDir)
        {
            _dataDir = dataDir ?? string.Empty;
            Reload();
        }

        public string FilePath => Path.Combine(_dataDir, "snippets.json");

        public IReadOnlyList<SqlSnippet> Items => _items;

        public void Reload()
        {
            _items.Clear();
            if (string.IsNullOrEmpty(_dataDir)) return;
            try
            {
                var loaded = AtomicFile.ReadJson<List<SqlSnippet>>(FilePath, JsonOptions);
                if (loaded != null)
                {
                    foreach (var s in loaded)
                    {
                        if (s != null && !string.IsNullOrWhiteSpace(s.Name))
                            _items.Add(s);
                    }
                }
            }
            catch { }
        }

        public SqlSnippet Add(string name, string sql, string category = "常用")
        {
            string cleanName = (name ?? string.Empty).Trim();
            if (cleanName.Length == 0) throw new FriendlyException("片段名称不能为空。");
            string cleanSql = (sql ?? string.Empty).Trim();
            if (cleanSql.Length == 0) throw new FriendlyException("SQL 内容不能为空。");

            var snippet = new SqlSnippet
            {
                Id = Guid.NewGuid().ToString("N"),
                Name = cleanName,
                Category = string.IsNullOrWhiteSpace(category) ? "常用" : category.Trim(),
                Sql = cleanSql,
                CreatedAt = DateTime.Now,
                UpdatedAt = DateTime.Now
            };
            _items.Insert(0, snippet);
            Save();
            return snippet;
        }

        public bool Update(string id, string name, string sql, string category)
        {
            var found = _items.Find(x => string.Equals(x.Id, id, StringComparison.Ordinal));
            if (found == null) return false;
            string cleanName = (name ?? string.Empty).Trim();
            if (cleanName.Length == 0) throw new FriendlyException("片段名称不能为空。");
            string cleanSql = (sql ?? string.Empty).Trim();
            if (cleanSql.Length == 0) throw new FriendlyException("SQL 内容不能为空。");

            found.Name = cleanName;
            found.Category = string.IsNullOrWhiteSpace(category) ? "常用" : category.Trim();
            found.Sql = cleanSql;
            found.UpdatedAt = DateTime.Now;
            Save();
            return true;
        }

        public bool Remove(string id)
        {
            int idx = _items.FindIndex(x => string.Equals(x.Id, id, StringComparison.Ordinal));
            if (idx < 0) return false;
            _items.RemoveAt(idx);
            Save();
            return true;
        }

        public void Save()
        {
            if (string.IsNullOrEmpty(_dataDir)) return;
            Directory.CreateDirectory(_dataDir);
            AtomicFile.WriteJson(FilePath, _items, JsonOptions);
        }
    }
}
