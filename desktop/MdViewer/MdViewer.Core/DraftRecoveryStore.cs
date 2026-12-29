using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

namespace MdViewer.Core
{
    /// <summary>崩溃恢复用的未保存草稿条目（存 %APPDATA%\MdViewer\recovery\）。</summary>
    public sealed class DraftRecoveryEntry
    {
        public string Key { get; set; } = string.Empty;
        public string DocumentPath { get; set; } = string.Empty;
        public bool IsUntitled { get; set; }
        public string Title { get; set; } = string.Empty;
        public string Content { get; set; } = string.Empty;
        public string UpdatedAt { get; set; } = string.Empty;
        public string BaseSha256 { get; set; } = string.Empty;
    }

    /// <summary>
    /// 未保存草稿崩溃恢复存储（独立于 VersionSnapshotStore 的保存前时光机）。
    /// 编辑态有未保存改动时定时暂存；正常保存/放弃/确认不保存关闭后立即清除。
    /// </summary>
    public static class DraftRecoveryStore
    {
        private static readonly JsonSerializerOptions JsonOptions = new JsonSerializerOptions(HistoryStore.JsonOptions)
        {
            PropertyNameCaseInsensitive = true
        };

        private static readonly MdViewerJsonContext JsonCtx = new MdViewerJsonContext(JsonOptions);

        public static string RootDir(string dataDir) => Path.Combine(dataDir ?? string.Empty, "recovery");

        public static string KeyFor(string documentPath, string draftId)
        {
            string source = !string.IsNullOrWhiteSpace(documentPath)
                ? "doc:" + documentPath.Trim().ToLowerInvariant()
                : "untitled:" + (draftId ?? "default");
            byte[] hash = SHA256.HashData(Encoding.UTF8.GetBytes(source));
            return Convert.ToHexString(hash).Substring(0, 16).ToLowerInvariant();
        }

        public static void SaveDraft(string dataDir, string key, string documentPath, bool isUntitled,
            string title, string content, string baseContent = null)
        {
            if (string.IsNullOrEmpty(dataDir) || string.IsNullOrWhiteSpace(key)) return;
            try
            {
                string dir = RootDir(dataDir);
                Directory.CreateDirectory(dir);
                var entry = new DraftRecoveryEntry
                {
                    Key = key,
                    DocumentPath = documentPath ?? string.Empty,
                    IsUntitled = isUntitled,
                    Title = string.IsNullOrWhiteSpace(title) ? "未命名文档" : title,
                    Content = content ?? string.Empty,
                    UpdatedAt = DateTimeOffset.Now.ToString("o", CultureInfo.InvariantCulture),
                    BaseSha256 = baseContent == null
                        ? string.Empty
                        : Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(baseContent))).ToLowerInvariant()
                };
                AtomicFile.WriteJsonTyped(Path.Combine(dir, SafeKey(key) + ".json"), entry, JsonCtx.DraftRecoveryEntry);
            }
            catch (Exception)
            {
                // 崩溃草稿暂存失败不影响主流程
            }
        }

        public static void RemoveDraft(string dataDir, string key)
        {
            if (string.IsNullOrEmpty(dataDir) || string.IsNullOrWhiteSpace(key)) return;
            try
            {
                string file = Path.Combine(RootDir(dataDir), SafeKey(key) + ".json");
                if (File.Exists(file)) File.Delete(file);
                string bak = file + ".bak";
                if (File.Exists(bak)) File.Delete(bak);
            }
            catch (Exception) { }
        }

        public static List<DraftRecoveryEntry> ListPending(string dataDir)
        {
            var result = new List<DraftRecoveryEntry>();
            if (string.IsNullOrEmpty(dataDir)) return result;
            try
            {
                string dir = RootDir(dataDir);
                if (!Directory.Exists(dir)) return result;
                foreach (string file in Directory.GetFiles(dir, "*.json"))
                {
                    if (file.EndsWith(".bak.json", StringComparison.OrdinalIgnoreCase)) continue;
                    var entry = AtomicFile.ReadJsonTyped(file, JsonCtx.DraftRecoveryEntry);
                    if (entry != null && !string.IsNullOrEmpty(entry.Key))
                        result.Add(entry);
                }
                result.Sort((a, b) => string.Compare(b.UpdatedAt, a.UpdatedAt, StringComparison.Ordinal));
            }
            catch (Exception) { }
            return result;
        }

        public static int PruneExpired(string dataDir, int maxAgeDays = 14)
        {
            int removed = 0;
            if (string.IsNullOrEmpty(dataDir)) return 0;
            try
            {
                string dir = RootDir(dataDir);
                if (!Directory.Exists(dir)) return 0;
                DateTime cutoff = DateTime.UtcNow.AddDays(-Math.Max(1, maxAgeDays));
                foreach (string file in Directory.GetFiles(dir, "*.json"))
                {
                    if (File.GetLastWriteTimeUtc(file) < cutoff)
                    {
                        try { File.Delete(file); removed++; } catch (Exception) { }
                    }
                }
            }
            catch (Exception) { }
            return removed;
        }

        private static string SafeKey(string key)
        {
            var sb = new StringBuilder(key.Length);
            foreach (char ch in key)
            {
                if ((ch >= 'a' && ch <= 'z') || (ch >= 'A' && ch <= 'Z') || (ch >= '0' && ch <= '9') || ch == '-' || ch == '_')
                    sb.Append(ch);
            }
            return sb.Length > 0 ? sb.ToString() : "draft";
        }
    }
}
