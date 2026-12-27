using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace MdViewer.Core
{
    /// <summary>一份历史版本快照的元数据（index.json 里的一条）。</summary>
    public sealed class SnapshotEntry
    {
        /// <summary>快照编号，也是快照文件名去掉 .md 后的主体。</summary>
        public string Id { get; set; } = string.Empty;

        /// <summary>ISO 8601 时间戳（含本地偏移）。</summary>
        public string Timestamp { get; set; } = string.Empty;

        /// <summary>触发原因：save / conflict / adopt / manual / restore-backup。</summary>
        public string Reason { get; set; } = VersionSnapshotStore.ReasonSave;

        public long Bytes { get; set; }

        public int Lines { get; set; }

        public string Sha256 { get; set; } = string.Empty;

        /// <summary>快照正文文件名（与 index.json 同目录，纯文本 UTF-8）。</summary>
        public string FileName { get; set; } = string.Empty;

        [JsonIgnore]
        public DateTimeOffset When
        {
            get
            {
                DateTimeOffset parsed;
                return DateTimeOffset.TryParse(Timestamp, CultureInfo.InvariantCulture,
                    DateTimeStyles.RoundtripKind, out parsed)
                    ? parsed
                    : DateTimeOffset.MinValue;
            }
        }
    }

    /// <summary>单篇文档的快照索引：snapshots/&lt;pathHash&gt;/index.json。</summary>
    public sealed class SnapshotIndex
    {
        public int Version { get; set; } = 1;

        public string FilePath { get; set; } = string.Empty;

        public string FileName { get; set; } = string.Empty;

        public List<SnapshotEntry> Snapshots { get; set; } = new List<SnapshotEntry>();
    }

    /// <summary>
    /// 本地时光机：保存正文历史版本快照（纯文本 UTF-8，极端情况下可直接打开找回）。
    ///
    /// 存储布局：
    ///   %APPDATA%\MdViewer\snapshots\&lt;pathHash&gt;\index.json
    ///   %APPDATA%\MdViewer\snapshots\&lt;pathHash&gt;\&lt;yyyyMMdd-HHmmss-fff&gt;-&lt;reason&gt;.md
    ///
    /// 规则：
    ///   · 路径不区分大小写（Windows 语义），同一文档无论用哪种大小写打开都落在同一个目录；
    ///   · 与最新一条快照 SHA-256 相同时跳过，避免重复膨胀；
    ///   · 单文档最多保留 100 份，超出后按 FIFO 清理最老的 save 类快照，优先保留 conflict / manual；
    ///   · 全局软上限（文件总数 / 总字节数）超出时，清理最旧的非受保护快照；
    ///   · 索引走 AtomicFile 原子写，索引损坏时隔离坏文件后重建，不丢已有可读快照。
    /// </summary>
    public static class VersionSnapshotStore
    {
        public const int MaxPerDocument = 100;
        public const int MaxGlobalFiles = 2000;
        public const long MaxGlobalBytes = 200L * 1024 * 1024;

        public const string ReasonSave = "save";
        public const string ReasonConflict = "conflict";
        public const string ReasonAdopt = "adopt";
        public const string ReasonManual = "manual";
        public const string ReasonRestoreBackup = "restore-backup";

        private static readonly object Sync = new object();

        private static readonly JsonSerializerOptions JsonOptions = new JsonSerializerOptions(HistoryStore.JsonOptions)
        {
            PropertyNameCaseInsensitive = true
        };

        private static readonly MdViewerJsonContext JsonCtx = new MdViewerJsonContext(JsonOptions);

        private sealed class GlobalEntry
        {
            public string Dir;
            public string IndexPath;
            public SnapshotIndex Index;
            public SnapshotEntry Entry;
            public bool Removed;
        }

        public static string RootDir(string dataDir)
        {
            return Path.Combine(dataDir ?? string.Empty, "snapshots");
        }

        public static string DirFor(string dataDir, string documentPath)
        {
            return Path.Combine(RootDir(dataDir), HashPath(documentPath));
        }

        public static string IndexPath(string dataDir, string documentPath)
        {
            return Path.Combine(DirFor(dataDir, documentPath), "index.json");
        }

        /// <summary>文档路径 → 目录名：规范化 + 小写后取 SHA-256 前 16 位十六进制。</summary>
        public static string HashPath(string documentPath)
        {
            string normalized = NormalizePath(documentPath).ToLowerInvariant();
            byte[] hash = SHA256.HashData(Encoding.UTF8.GetBytes(normalized));
            var sb = new StringBuilder(16);
            for (int i = 0; i < 8; i++) sb.Append(hash[i].ToString("x2"));
            return sb.ToString();
        }

        public static string ReasonLabel(string reason)
        {
            switch ((reason ?? string.Empty).ToLowerInvariant())
            {
                case ReasonSave: return "保存前";
                case ReasonConflict: return "外部冲突";
                case ReasonAdopt: return "采纳磁盘前";
                case ReasonRestoreBackup: return "恢复前备份";
                case ReasonManual: return "手动快照";
                default:
                    return string.IsNullOrWhiteSpace(reason) ? "快照" : reason;
            }
        }

        /// <summary>
        /// 记录一份快照。与最新一条内容完全相同时跳过并返回 null；
        /// 写入失败（磁盘满 / 无权限等）也返回 null，绝不抛异常打断保存或冲突处理。
        /// </summary>
        public static SnapshotEntry Capture(string dataDir, string documentPath, string content, string reason, DateTimeOffset? now = null)
        {
            if (string.IsNullOrEmpty(dataDir) || string.IsNullOrWhiteSpace(documentPath)) return null;

            content = content ?? string.Empty;
            string normalizedReason = NormalizeReason(reason);
            string sha = Sha256Hex(content);

            lock (Sync)
            {
                try
                {
                    string dir = DirFor(dataDir, documentPath);
                    SnapshotIndex index = LoadIndex(dataDir, documentPath);

                    // 与最新一条快照哈希相同：跳过，避免无效膨胀
                    SnapshotEntry latest = null;
                    for (int i = index.Snapshots.Count - 1; i >= 0; i--)
                    {
                        if (index.Snapshots[i] != null)
                        {
                            latest = index.Snapshots[i];
                            break;
                        }
                    }
                    if (latest != null && string.Equals(latest.Sha256, sha, StringComparison.OrdinalIgnoreCase))
                        return null;

                    Directory.CreateDirectory(dir);
                    DateTimeOffset stamp = now ?? DateTimeOffset.Now;
                    string baseId = stamp.ToString("yyyyMMdd-HHmmss-fff", CultureInfo.InvariantCulture) + "-" + normalizedReason;
                    string id = baseId;
                    string fileName = id + ".md";
                    int seq = 2;
                    while (File.Exists(Path.Combine(dir, fileName))
                           || index.Snapshots.Exists(s => string.Equals(s.Id, id, StringComparison.OrdinalIgnoreCase)))
                    {
                        id = baseId + "-" + seq.ToString(CultureInfo.InvariantCulture);
                        fileName = id + ".md";
                        seq++;
                    }

                    AtomicFile.WriteAllText(Path.Combine(dir, fileName), content, keepBackup: false);

                    var entry = new SnapshotEntry
                    {
                        Id = id,
                        Timestamp = stamp.ToString("o", CultureInfo.InvariantCulture),
                        Reason = normalizedReason,
                        Bytes = Encoding.UTF8.GetByteCount(content),
                        Lines = CountLines(content),
                        Sha256 = sha,
                        FileName = fileName
                    };
                    index.Snapshots.Add(entry);

                    EnforcePerDocumentLimit(dir, index);
                    SaveIndex(dir, index);
                    CleanOrphans(dir, index);
                    EnforceGlobalLimit(dataDir, dir);
                    return entry;
                }
                catch (Exception ex)
                {
                    var handler = AtomicFile.ErrorHandler;
                    if (handler != null)
                    {
                        try { handler("写入版本快照失败：" + documentPath, ex); } catch (Exception) { }
                    }
                    return null;
                }
            }
        }

        /// <summary>列出某篇文档的快照（按时间倒序，最新在前）。损坏索引 / 丢失文件会被安全忽略。</summary>
        public static List<SnapshotEntry> List(string dataDir, string documentPath)
        {
            var result = new List<SnapshotEntry>();
            if (string.IsNullOrEmpty(dataDir) || string.IsNullOrWhiteSpace(documentPath)) return result;

            lock (Sync)
            {
                try
                {
                    SnapshotIndex index = LoadIndex(dataDir, documentPath);
                    foreach (SnapshotEntry entry in index.Snapshots)
                    {
                        if (entry != null) result.Add(entry);
                    }
                    result.Sort((a, b) => b.When.CompareTo(a.When));
                }
                catch (Exception)
                {
                    result.Clear();
                }
                return result;
            }
        }

        /// <summary>读取快照正文；文件已被清理或读取失败时返回 null。</summary>
        public static string ReadContent(string dataDir, string documentPath, SnapshotEntry entry)
        {
            if (entry == null || string.IsNullOrWhiteSpace(entry.FileName)) return null;
            if (string.IsNullOrEmpty(dataDir) || string.IsNullOrWhiteSpace(documentPath)) return null;

            lock (Sync)
            {
                try
                {
                    string file = Path.Combine(DirFor(dataDir, documentPath), Path.GetFileName(entry.FileName));
                    if (!File.Exists(file)) return null;
                    return TextLoader.ReadAllText(file);
                }
                catch (Exception)
                {
                    return null;
                }
            }
        }

        /// <summary>删除单条快照（索引与磁盘文件同步删除）。</summary>
        public static bool Delete(string dataDir, string documentPath, string id)
        {
            if (string.IsNullOrEmpty(dataDir) || string.IsNullOrWhiteSpace(documentPath)
                || string.IsNullOrWhiteSpace(id)) return false;

            lock (Sync)
            {
                try
                {
                    string dir = DirFor(dataDir, documentPath);
                    SnapshotIndex index = LoadIndex(dataDir, documentPath);
                    int at = index.Snapshots.FindIndex(s => s != null
                        && string.Equals(s.Id, id, StringComparison.OrdinalIgnoreCase));
                    if (at < 0) return false;
                    RemoveEntry(dir, index, at);
                    SaveIndex(dir, index);
                    return true;
                }
                catch (Exception)
                {
                    return false;
                }
            }
        }

        /// <summary>清空某篇文档的全部快照，返回删除的份数。</summary>
        public static int Clear(string dataDir, string documentPath)
        {
            if (string.IsNullOrEmpty(dataDir) || string.IsNullOrWhiteSpace(documentPath)) return 0;

            lock (Sync)
            {
                int removed = 0;
                try
                {
                    string dir = DirFor(dataDir, documentPath);
                    SnapshotIndex index = LoadIndex(dataDir, documentPath);
                    while (index.Snapshots.Count > 0)
                    {
                        RemoveEntry(dir, index, index.Snapshots.Count - 1);
                        removed++;
                    }
                    if (Directory.Exists(dir)) SaveIndex(dir, index);
                    CleanOrphans(dir, index);
                }
                catch (Exception)
                {
                    // 尽力而为
                }
                return removed;
            }
        }

        /// <summary>清空全部文档的历史快照，返回删除的份数。</summary>
        public static int ClearAll(string dataDir)
        {
            if (string.IsNullOrEmpty(dataDir)) return 0;
            lock (Sync)
            {
                int removed = 0;
                try
                {
                    string root = RootDir(dataDir);
                    if (!Directory.Exists(root)) return 0;
                    foreach (string dir in Directory.GetDirectories(root))
                    {
                        try
                        {
                            foreach (string file in Directory.GetFiles(dir))
                            {
                                string name = Path.GetFileName(file);
                                if (name.EndsWith(".md", StringComparison.OrdinalIgnoreCase)
                                    && !string.Equals(name, "index.json", StringComparison.OrdinalIgnoreCase))
                                    removed++;
                            }
                            Directory.Delete(dir, true);
                        }
                        catch (Exception) { }
                    }
                }
                catch (Exception) { }
                return removed;
            }
        }

        // ───────────────────────── 内部实现 ─────────────────────────

        private static string NormalizePath(string path)
        {
            if (string.IsNullOrWhiteSpace(path)) return string.Empty;
            string value = path.Trim();
            try { value = Path.GetFullPath(value); }
            catch (Exception) { }
            return value.Replace('/', '\\').TrimEnd('\\');
        }

        private static string NormalizeReason(string reason)
        {
            string value = (reason ?? string.Empty).Trim().ToLowerInvariant();
            switch (value)
            {
                case ReasonSave:
                case ReasonConflict:
                case ReasonAdopt:
                case ReasonManual:
                case ReasonRestoreBackup:
                    return value;
                default:
                    if (value.Length == 0) return ReasonManual;
                    var sb = new StringBuilder();
                    foreach (char ch in value)
                    {
                        if ((ch >= 'a' && ch <= 'z') || (ch >= '0' && ch <= '9') || ch == '-')
                            sb.Append(ch);
                        if (sb.Length >= 16) break;
                    }
                    return sb.Length == 0 ? ReasonManual : sb.ToString();
            }
        }

        private static bool IsProtectedReason(string reason)
        {
            return string.Equals(reason, ReasonConflict, StringComparison.OrdinalIgnoreCase)
                || string.Equals(reason, ReasonManual, StringComparison.OrdinalIgnoreCase);
        }

        private static string Sha256Hex(string content)
        {
            byte[] hash = SHA256.HashData(Encoding.UTF8.GetBytes(content ?? string.Empty));
            return Convert.ToHexString(hash).ToLowerInvariant();
        }

        private static int CountLines(string text)
        {
            if (string.IsNullOrEmpty(text)) return 0;
            int lines = 1;
            for (int i = 0; i < text.Length; i++)
            {
                if (text[i] == '\n') lines++;
            }
            if (text[text.Length - 1] == '\n') lines--;
            return Math.Max(0, lines);
        }

        private static SnapshotIndex LoadIndex(string dataDir, string documentPath)
        {
            string dir = DirFor(dataDir, documentPath);
            string indexPath = Path.Combine(dir, "index.json");
            bool indexExisted = File.Exists(indexPath);
            SnapshotIndex index = null;
            try
            {
                if (indexExisted)
                    index = AtomicFile.ReadJsonTyped(indexPath, JsonCtx.SnapshotIndex);
            }
            catch (Exception)
            {
                index = null;
            }

            if (index == null)
            {
                // 索引缺失或损坏（损坏文件已被 AtomicFile 隔离）：按目录里现存的快照文件重建索引，尽量不丢历史
                index = RebuildFromDisk(dir);
            }
            if (index.Snapshots == null) index.Snapshots = new List<SnapshotEntry>();

            string fullPath = NormalizePath(documentPath);
            index.FilePath = fullPath;
            index.FileName = Path.GetFileName(fullPath);

            // 只保留磁盘上真实存在的文件，索引与磁盘保持一致
            var kept = new List<SnapshotEntry>(index.Snapshots.Count);
            var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (SnapshotEntry entry in index.Snapshots)
            {
                if (entry == null || string.IsNullOrWhiteSpace(entry.FileName)) continue;
                string safeName = Path.GetFileName(entry.FileName);
                if (string.IsNullOrWhiteSpace(safeName)) continue;
                if (!seen.Add(safeName)) continue;
                if (!File.Exists(Path.Combine(dir, safeName))) continue;
                entry.FileName = safeName;
                if (string.IsNullOrWhiteSpace(entry.Id))
                    entry.Id = Path.GetFileNameWithoutExtension(safeName);
                if (string.IsNullOrWhiteSpace(entry.Reason))
                    entry.Reason = ReasonManual;
                kept.Add(entry);
            }
            index.Snapshots = kept;
            return index;
        }

        /// <summary>索引损坏后从目录里现存的 &lt;timestamp&gt;-&lt;reason&gt;.md 文件重建元数据。</summary>
        private static SnapshotIndex RebuildFromDisk(string dir)
        {
            var index = new SnapshotIndex();
            try
            {
                if (!Directory.Exists(dir)) return index;
                foreach (string file in Directory.GetFiles(dir, "*.md"))
                {
                    try
                    {
                        string name = Path.GetFileName(file);
                        string id = Path.GetFileNameWithoutExtension(name);
                        string text = TextLoader.ReadAllText(file);
                        var info = new FileInfo(file);
                        DateTimeOffset when = info.LastWriteTime;
                        string reason = ReasonManual;

                        // 文件名格式：yyyyMMdd-HHmmss-fff-<reason>[-seq]
                        string[] parts = id.Split('-');
                        if (parts.Length >= 4)
                        {
                            DateTime parsed;
                            if (DateTime.TryParseExact(parts[0] + "-" + parts[1] + "-" + parts[2],
                                    "yyyyMMdd-HHmmss-fff", CultureInfo.InvariantCulture, DateTimeStyles.None, out parsed))
                            {
                                when = new DateTimeOffset(DateTime.SpecifyKind(parsed, DateTimeKind.Local));
                            }
                            reason = parts[3];
                        }

                        index.Snapshots.Add(new SnapshotEntry
                        {
                            Id = id,
                            Timestamp = when.ToString("o", CultureInfo.InvariantCulture),
                            Reason = NormalizeReason(reason),
                            Bytes = Encoding.UTF8.GetByteCount(text),
                            Lines = CountLines(text),
                            Sha256 = Sha256Hex(text),
                            FileName = name
                        });
                    }
                    catch (Exception)
                    {
                        // 单个坏文件跳过
                    }
                }
                index.Snapshots.Sort((a, b) => a.When.CompareTo(b.When));
            }
            catch (Exception)
            {
                // 重建失败就按空索引继续
            }
            return index;
        }

        private static void SaveIndex(string dir, SnapshotIndex index)
        {
            Directory.CreateDirectory(dir);
            AtomicFile.WriteJsonTyped(Path.Combine(dir, "index.json"), index, JsonCtx.SnapshotIndex);
        }

        private static void EnforcePerDocumentLimit(string dir, SnapshotIndex index)
        {
            while (index.Snapshots.Count > MaxPerDocument)
            {
                int victim = FindEvictionIndex(index.Snapshots, 0, index.Snapshots.Count);
                if (victim < 0) break;
                RemoveEntry(dir, index, victim);
            }
        }

        /// <summary>找最旧的 save 类快照；全是受保护快照时退回最旧的一条。</summary>
        private static int FindEvictionIndex(List<SnapshotEntry> list, int start, int end)
        {
            int oldestAny = -1;
            int oldestEvictable = -1;
            DateTimeOffset anyTime = DateTimeOffset.MaxValue;
            DateTimeOffset evictTime = DateTimeOffset.MaxValue;

            for (int i = start; i < end; i++)
            {
                SnapshotEntry entry = list[i];
                if (entry == null)
                {
                    if (oldestAny < 0) oldestAny = i;
                    continue;
                }
                DateTimeOffset when = entry.When;
                if (oldestAny < 0 || when < anyTime)
                {
                    anyTime = when;
                    oldestAny = i;
                }
                if (!IsProtectedReason(entry.Reason) && (oldestEvictable < 0 || when < evictTime))
                {
                    evictTime = when;
                    oldestEvictable = i;
                }
            }
            return oldestEvictable >= 0 ? oldestEvictable : oldestAny;
        }

        private static void RemoveEntry(string dir, SnapshotIndex index, int at)
        {
            if (at < 0 || at >= index.Snapshots.Count) return;
            SnapshotEntry entry = index.Snapshots[at];
            index.Snapshots.RemoveAt(at);
            if (entry == null || string.IsNullOrWhiteSpace(entry.FileName)) return;
            try
            {
                string file = Path.Combine(dir, Path.GetFileName(entry.FileName));
                if (File.Exists(file)) File.Delete(file);
            }
            catch (Exception)
            {
                // 删除失败时下次加载索引会按文件是否存在再过滤一次
            }
        }

        /// <summary>删除目录里没有被索引引用的 .md 残留（索引损坏隔离后可能留下孤儿文件）。</summary>
        private static void CleanOrphans(string dir, SnapshotIndex index)
        {
            try
            {
                if (!Directory.Exists(dir)) return;
                var referenced = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                foreach (SnapshotEntry entry in index.Snapshots)
                {
                    if (entry != null && !string.IsNullOrWhiteSpace(entry.FileName))
                        referenced.Add(Path.GetFileName(entry.FileName));
                }
                foreach (string file in Directory.GetFiles(dir, "*.md"))
                {
                    if (!referenced.Contains(Path.GetFileName(file)))
                    {
                        try { File.Delete(file); } catch (Exception) { }
                    }
                }
            }
            catch (Exception)
            {
                // 清理失败不影响本次快照
            }
        }

        /// <summary>全局软上限：文件总数 / 总字节数超出时淘汰最旧的非受保护快照（不动当前文档）。</summary>
        private static void EnforceGlobalLimit(string dataDir, string currentDir)
        {
            try
            {
                string root = RootDir(dataDir);
                if (!Directory.Exists(root)) return;

                var all = new List<GlobalEntry>();
                long totalBytes = 0;
                foreach (string dir in Directory.GetDirectories(root))
                {
                    string indexPath = Path.Combine(dir, "index.json");
                    SnapshotIndex index = null;
                    try
                    {
                        if (File.Exists(indexPath))
                            index = AtomicFile.ReadJsonTyped(indexPath, JsonCtx.SnapshotIndex);
                    }
                    catch (Exception)
                    {
                        index = null;
                    }
                    if (index == null || index.Snapshots == null) continue;
                    foreach (SnapshotEntry entry in index.Snapshots)
                    {
                        if (entry == null) continue;
                        totalBytes += Math.Max(0, entry.Bytes);
                        all.Add(new GlobalEntry
                        {
                            Dir = dir,
                            IndexPath = indexPath,
                            Index = index,
                            Entry = entry
                        });
                    }
                }

                int totalFiles = all.Count;
                if (totalFiles <= MaxGlobalFiles && totalBytes <= MaxGlobalBytes) return;

                all.Sort((a, b) => a.Entry.When.CompareTo(b.Entry.When));
                var dirty = new Dictionary<string, GlobalEntry>(StringComparer.OrdinalIgnoreCase);

                for (int pass = 0; pass < 2 && (totalFiles > MaxGlobalFiles || totalBytes > MaxGlobalBytes); pass++)
                {
                    bool protectedPass = pass == 1;
                    foreach (GlobalEntry item in all)
                    {
                        if (totalFiles <= MaxGlobalFiles && totalBytes <= MaxGlobalBytes) break;
                        if (item.Removed) continue;
                        if (string.Equals(item.Dir, currentDir, StringComparison.OrdinalIgnoreCase)) continue;
                        bool isProtected = IsProtectedReason(item.Entry.Reason);
                        if (!protectedPass && isProtected) continue;
                        if (protectedPass && !isProtected) continue;

                        item.Removed = true;
                        totalFiles--;
                        totalBytes -= Math.Max(0, item.Entry.Bytes);
                        item.Index.Snapshots.Remove(item.Entry);
                        try
                        {
                            string file = Path.Combine(item.Dir, Path.GetFileName(item.Entry.FileName ?? string.Empty));
                            if (File.Exists(file)) File.Delete(file);
                        }
                        catch (Exception) { }
                        dirty[item.IndexPath] = item;
                    }
                }

                foreach (var pair in dirty)
                {
                    try
                    {
                        AtomicFile.WriteJsonTyped(pair.Key, pair.Value.Index, JsonCtx.SnapshotIndex);
                    }
                    catch (Exception) { }
                }
            }
            catch (Exception)
            {
                // 全局清理失败不影响本次快照
            }
        }
    }
}
