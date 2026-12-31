using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace MdViewer.Core
{
    public sealed class WorkspaceSnapshotFile
    {
        public string RelativePath { get; set; } = string.Empty;
        public string Sha256 { get; set; } = string.Empty;
        public long Bytes { get; set; }
        public long LastWriteUtcTicks { get; set; }
    }

    public sealed class WorkspaceSnapshotSession
    {
        public string Id { get; set; } = string.Empty;
        public string Timestamp { get; set; } = string.Empty;
        public string RootPath { get; set; } = string.Empty;
        public string Reason { get; set; } = WorkspaceSnapshotStore.ReasonManual;
        public string Label { get; set; } = string.Empty;
        public int FileCount { get; set; }
        public long TotalBytes { get; set; }
        public List<WorkspaceSnapshotFile> Files { get; set; } = new List<WorkspaceSnapshotFile>();

        [JsonIgnore]
        public DateTimeOffset When
        {
            get
            {
                return DateTimeOffset.TryParse(Timestamp, CultureInfo.InvariantCulture,
                    DateTimeStyles.RoundtripKind, out DateTimeOffset parsed)
                    ? parsed
                    : DateTimeOffset.MinValue;
            }
        }
    }

    public sealed class WorkspaceFileChange
    {
        public string RelativePath { get; set; } = string.Empty;
        public string FullPath { get; set; } = string.Empty;

        /// <summary>"modified" / "added" / "deleted"</summary>
        public string Kind { get; set; } = "modified";
        public string OldText { get; set; } = string.Empty;
        public string NewText { get; set; } = string.Empty;
        public TextDiffSummary Diff { get; set; } = new TextDiffSummary();
        public int AddedLines { get; set; }
        public int RemovedLines { get; set; }
    }

    public sealed class WorkspaceRestoreResult
    {
        public int RestoredFiles { get; set; }
        public int RecycledFiles { get; set; }
        public string BackupSessionId { get; set; }
        public List<string> Errors { get; set; } = new List<string>();
    }

    /// <summary>
    /// 全库 Copy-on-Write 快照存储（借鉴 Hortus 思路，原创实现）：
    ///   %APPDATA%\MdViewer\workspace-snapshots\objects\&lt;前2位&gt;\&lt;sha256&gt;.blob
    ///   %APPDATA%\MdViewer\workspace-snapshots\sessions\&lt;sessionId&gt;.json
    /// 按 SHA-256 内容寻址去重，支持行级 diff、按块恢复、按文件恢复与整会话回滚（回滚前自动拍 restore-backup）。
    /// </summary>
    public static class WorkspaceSnapshotStore
    {
        public const string ReasonManual = "manual";
        public const string ReasonBatchImport = "batch-import";
        public const string ReasonAgent = "agent";
        public const string ReasonRestoreBackup = "restore-backup";

        public const int MaxSessionsPerRoot = 50;
        public const long MaxSnapshotFileBytes = 4L * 1024 * 1024;

        private static readonly HashSet<string> SnapshotExtensions = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            ".md", ".markdown", ".mdown", ".txt"
        };

        private static readonly HashSet<string> SkipDirectories = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            ".git", ".svn", ".hg", "node_modules", "bin", "obj", ".vs", ".idea", "packages"
        };

        private static readonly object Sync = new object();

        private static readonly JsonSerializerOptions JsonOptions = new JsonSerializerOptions(HistoryStore.JsonOptions)
        {
            PropertyNameCaseInsensitive = true
        };

        private static readonly MdViewerJsonContext JsonCtx = new MdViewerJsonContext(JsonOptions);

        public static string BaseDir(string dataDir) => Path.Combine(dataDir ?? string.Empty, "workspace-snapshots");
        public static string ObjectsDir(string dataDir) => Path.Combine(BaseDir(dataDir), "objects");
        public static string SessionsDir(string dataDir) => Path.Combine(BaseDir(dataDir), "sessions");

        public static string ReasonLabel(string reason)
        {
            switch ((reason ?? string.Empty).ToLowerInvariant())
            {
                case ReasonManual: return "手动快照";
                case ReasonBatchImport: return "批量导入前";
                case ReasonAgent: return "Agent 编辑前";
                case ReasonRestoreBackup: return "恢复前备份";
                default: return string.IsNullOrWhiteSpace(reason) ? "快照" : reason;
            }
        }

        private static string BlobPath(string dataDir, string sha256)
        {
            string clean = (sha256 ?? string.Empty).Trim().ToLowerInvariant();
            if (clean.Length < 4) return null;
            return Path.Combine(ObjectsDir(dataDir), clean.Substring(0, 2), clean + ".blob");
        }

        private static string SessionPath(string dataDir, string sessionId)
        {
            string safe = Path.GetFileName(sessionId ?? string.Empty);
            if (string.IsNullOrWhiteSpace(safe)) return null;
            return Path.Combine(SessionsDir(dataDir), safe.EndsWith(".json", StringComparison.OrdinalIgnoreCase) ? safe : safe + ".json");
        }

        /// <summary>拍摄指定文件夹的 Copy-on-Write 全量快照。</summary>
        public static WorkspaceSnapshotSession Capture(
            string dataDir,
            string rootPath,
            string reason = ReasonManual,
            string label = null,
            DateTimeOffset? now = null)
        {
            if (string.IsNullOrWhiteSpace(dataDir) || string.IsNullOrWhiteSpace(rootPath)) return null;
            string fullRoot;
            try { fullRoot = Path.GetFullPath(rootPath).TrimEnd('\\', '/'); }
            catch (Exception) { return null; }
            if (!Directory.Exists(fullRoot)) return null;

            string normReason = NormalizeReason(reason);
            DateTimeOffset stamp = now ?? DateTimeOffset.Now;

            lock (Sync)
            {
                try
                {
                    Directory.CreateDirectory(ObjectsDir(dataDir));
                    Directory.CreateDirectory(SessionsDir(dataDir));

                    string baseId = stamp.ToString("yyyyMMdd-HHmmss-fff", CultureInfo.InvariantCulture) + "-" + normReason;
                    string id = baseId;
                    int seq = 2;
                    while (File.Exists(SessionPath(dataDir, id)))
                    {
                        id = baseId + "-" + seq.ToString(CultureInfo.InvariantCulture);
                        seq++;
                    }

                    var files = new List<WorkspaceSnapshotFile>();
                    long totalBytes = 0;

                    foreach (string fullFile in EnumerateTextFiles(fullRoot))
                    {
                        try
                        {
                            var info = new FileInfo(fullFile);
                            if (!info.Exists || info.Length > MaxSnapshotFileBytes) continue;

                            byte[] bytes = File.ReadAllBytes(fullFile);
                            string sha = Convert.ToHexString(SHA256.HashData(bytes)).ToLowerInvariant();
                            string blob = BlobPath(dataDir, sha);
                            if (blob != null && !File.Exists(blob))
                            {
                                Directory.CreateDirectory(Path.GetDirectoryName(blob));
                                AtomicFile.WriteAllBytes(blob, bytes, keepBackup: false);
                            }

                            string rel = Path.GetRelativePath(fullRoot, fullFile).Replace('\\', '/');
                            files.Add(new WorkspaceSnapshotFile
                            {
                                RelativePath = rel,
                                Sha256 = sha,
                                Bytes = bytes.LongLength,
                                LastWriteUtcTicks = info.LastWriteTimeUtc.Ticks
                            });
                            totalBytes += bytes.LongLength;
                        }
                        catch (Exception)
                        {
                            // 跳过被独占锁住的单个文件，不影响整次快照
                        }
                    }

                    files.Sort((a, b) => string.Compare(a.RelativePath, b.RelativePath, StringComparison.OrdinalIgnoreCase));

                    var session = new WorkspaceSnapshotSession
                    {
                        Id = id,
                        Timestamp = stamp.ToString("o", CultureInfo.InvariantCulture),
                        RootPath = fullRoot,
                        Reason = normReason,
                        Label = (label ?? string.Empty).Trim(),
                        FileCount = files.Count,
                        TotalBytes = totalBytes,
                        Files = files
                    };

                    AtomicFile.WriteJsonTyped(SessionPath(dataDir, id), session, JsonCtx.WorkspaceSnapshotSession);
                    EnforcePerRootLimitLocked(dataDir, fullRoot);
                    return session;
                }
                catch (Exception ex)
                {
                    AtomicFile.ErrorHandler?.Invoke("拍摄全库快照失败：" + rootPath, ex);
                    return null;
                }
            }
        }

        public static List<WorkspaceSnapshotSession> ListSessions(string dataDir, string rootPath = null)
        {
            var list = new List<WorkspaceSnapshotSession>();
            if (string.IsNullOrWhiteSpace(dataDir)) return list;
            string normRoot = null;
            if (!string.IsNullOrWhiteSpace(rootPath))
            {
                try { normRoot = Path.GetFullPath(rootPath).TrimEnd('\\', '/'); }
                catch (Exception) { normRoot = rootPath.TrimEnd('\\', '/'); }
            }

            lock (Sync)
            {
                string dir = SessionsDir(dataDir);
                if (!Directory.Exists(dir)) return list;

                foreach (string file in Directory.GetFiles(dir, "*.json"))
                {
                    try
                    {
                        var session = AtomicFile.ReadJsonTyped(file, JsonCtx.WorkspaceSnapshotSession);
                        if (session == null || string.IsNullOrWhiteSpace(session.Id)) continue;
                        if (session.Files == null) session.Files = new List<WorkspaceSnapshotFile>();
                        if (normRoot != null && !string.Equals(
                                (session.RootPath ?? string.Empty).TrimEnd('\\', '/'),
                                normRoot,
                                StringComparison.OrdinalIgnoreCase))
                            continue;
                        list.Add(session);
                    }
                    catch (Exception) { }
                }
            }

            list.Sort((a, b) => b.When.CompareTo(a.When));
            return list;
        }

        public static WorkspaceSnapshotSession GetSession(string dataDir, string sessionId)
        {
            if (string.IsNullOrWhiteSpace(dataDir) || string.IsNullOrWhiteSpace(sessionId)) return null;
            lock (Sync)
            {
                string path = SessionPath(dataDir, sessionId);
                if (path == null || !File.Exists(path)) return null;
                try
                {
                    var session = AtomicFile.ReadJsonTyped(path, JsonCtx.WorkspaceSnapshotSession);
                    if (session != null && session.Files == null) session.Files = new List<WorkspaceSnapshotFile>();
                    return session;
                }
                catch (Exception) { return null; }
            }
        }

        public static string ReadFileContent(string dataDir, WorkspaceSnapshotFile file)
        {
            if (string.IsNullOrWhiteSpace(dataDir) || file == null || string.IsNullOrWhiteSpace(file.Sha256))
                return null;
            string blob = BlobPath(dataDir, file.Sha256);
            if (blob == null || !File.Exists(blob)) return null;
            try
            {
                byte[] bytes = File.ReadAllBytes(blob);
                return TextLoader.Decode(bytes);
            }
            catch (Exception) { return null; }
        }

        /// <summary>对比快照会话与当前磁盘目录，产出所有 modified / added / deleted 文件及其行级 diff。</summary>
        public static List<WorkspaceFileChange> ComputeDiff(string dataDir, WorkspaceSnapshotSession session)
        {
            var changes = new List<WorkspaceFileChange>();
            if (string.IsNullOrWhiteSpace(dataDir) || session == null || string.IsNullOrWhiteSpace(session.RootPath))
                return changes;

            string root;
            try { root = Path.GetFullPath(session.RootPath).TrimEnd('\\', '/'); }
            catch (Exception) { return changes; }

            var snapMap = new Dictionary<string, WorkspaceSnapshotFile>(StringComparer.OrdinalIgnoreCase);
            foreach (var f in session.Files ?? new List<WorkspaceSnapshotFile>())
            {
                if (f == null || string.IsNullOrWhiteSpace(f.RelativePath)) continue;
                snapMap[NormalizeRel(f.RelativePath)] = f;
            }

            var diskSet = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            if (Directory.Exists(root))
            {
                foreach (string fullFile in EnumerateTextFiles(root))
                {
                    string rel = NormalizeRel(Path.GetRelativePath(root, fullFile));
                    diskSet.Add(rel);

                    if (!snapMap.TryGetValue(rel, out WorkspaceSnapshotFile snapFile))
                    {
                        string newText = SafeReadText(fullFile);
                        var diff = TextDiff.Compute(string.Empty, newText, contextLines: 3);
                        changes.Add(new WorkspaceFileChange
                        {
                            RelativePath = rel,
                            FullPath = fullFile,
                            Kind = "added",
                            OldText = string.Empty,
                            NewText = newText,
                            Diff = diff,
                            AddedLines = diff.AddedLines,
                            RemovedLines = diff.RemovedLines
                        });
                    }
                    else
                    {
                        try
                        {
                            var info = new FileInfo(fullFile);
                            if (info.Length > MaxSnapshotFileBytes) continue;
                            byte[] diskBytes = File.ReadAllBytes(fullFile);
                            string diskSha = Convert.ToHexString(SHA256.HashData(diskBytes)).ToLowerInvariant();
                            if (string.Equals(diskSha, snapFile.Sha256, StringComparison.OrdinalIgnoreCase))
                                continue;

                            string oldText = ReadFileContent(dataDir, snapFile) ?? string.Empty;
                            string newText = TextLoader.Decode(diskBytes);
                            var diff = TextDiff.Compute(oldText, newText, contextLines: 3);
                            if (!diff.HasChanges) continue;

                            changes.Add(new WorkspaceFileChange
                            {
                                RelativePath = rel,
                                FullPath = fullFile,
                                Kind = "modified",
                                OldText = oldText,
                                NewText = newText,
                                Diff = diff,
                                AddedLines = diff.AddedLines,
                                RemovedLines = diff.RemovedLines
                            });
                        }
                        catch (Exception) { }
                    }
                }
            }

            foreach (var kv in snapMap)
            {
                if (diskSet.Contains(kv.Key)) continue;
                string oldText = ReadFileContent(dataDir, kv.Value) ?? string.Empty;
                string full = SafeCombineUnderRoot(root, kv.Key);
                if (full == null) continue;
                var diff = TextDiff.Compute(oldText, string.Empty, contextLines: 3);
                changes.Add(new WorkspaceFileChange
                {
                    RelativePath = kv.Key,
                    FullPath = full,
                    Kind = "deleted",
                    OldText = oldText,
                    NewText = string.Empty,
                    Diff = diff,
                    AddedLines = diff.AddedLines,
                    RemovedLines = diff.RemovedLines
                });
            }

            changes.Sort((a, b) => string.Compare(a.RelativePath, b.RelativePath, StringComparison.OrdinalIgnoreCase));
            return changes;
        }

        /// <summary>按文件恢复：修改/删除的文件写回快照内容；快照中不存在的新增文件移入回收站。</summary>
        public static bool RestoreFile(
            string dataDir,
            WorkspaceSnapshotSession session,
            string relativePath,
            out string error)
        {
            error = null;
            if (string.IsNullOrWhiteSpace(dataDir) || session == null || string.IsNullOrWhiteSpace(relativePath))
            {
                error = "参数无效";
                return false;
            }

            string root;
            try { root = Path.GetFullPath(session.RootPath).TrimEnd('\\', '/'); }
            catch (Exception) { error = "快照根目录无效"; return false; }

            string normRel = NormalizeRel(relativePath);
            string target = SafeCombineUnderRoot(root, normRel);
            if (target == null)
            {
                error = "目标路径越出了快照根目录，已拒绝恢复";
                return false;
            }

            var snapFile = (session.Files ?? new List<WorkspaceSnapshotFile>())
                .FirstOrDefault(f => string.Equals(NormalizeRel(f.RelativePath), normRel, StringComparison.OrdinalIgnoreCase));

            if (snapFile == null)
            {
                // 快照后新增的文件：安全移入回收站
                if (!File.Exists(target)) return true;
                return RecycleBin.MoveToRecycleBin(target, out error);
            }

            string oldText = ReadFileContent(dataDir, snapFile);
            if (oldText == null)
            {
                error = "快照对象文件已缺失或损坏";
                return false;
            }

            try
            {
                string dir = Path.GetDirectoryName(target);
                if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
                AtomicFile.WriteAllText(target, oldText, keepBackup: false);
                return true;
            }
            catch (Exception ex)
            {
                error = ex.Message;
                return false;
            }
        }

        /// <summary>按块恢复：将指定文件中第 hunkIndex 个差异块还原为快照版本。</summary>
        public static bool RestoreHunk(
            string dataDir,
            WorkspaceSnapshotSession session,
            string relativePath,
            int hunkIndex,
            out string error)
        {
            error = null;
            if (string.IsNullOrWhiteSpace(dataDir) || session == null || string.IsNullOrWhiteSpace(relativePath))
            {
                error = "参数无效";
                return false;
            }

            string root;
            try { root = Path.GetFullPath(session.RootPath).TrimEnd('\\', '/'); }
            catch (Exception) { error = "快照根目录无效"; return false; }

            string normRel = NormalizeRel(relativePath);
            string target = SafeCombineUnderRoot(root, normRel);
            if (target == null)
            {
                error = "目标路径越出了快照根目录，已拒绝恢复";
                return false;
            }

            var snapFile = (session.Files ?? new List<WorkspaceSnapshotFile>())
                .FirstOrDefault(f => string.Equals(NormalizeRel(f.RelativePath), normRel, StringComparison.OrdinalIgnoreCase));

            string snapText = snapFile != null ? (ReadFileContent(dataDir, snapFile) ?? string.Empty) : string.Empty;
            string curText = File.Exists(target) ? SafeReadText(target) : string.Empty;

            string updated = TextDiff.RevertHunk(snapText, curText, hunkIndex);
            try
            {
                string dir = Path.GetDirectoryName(target);
                if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
                AtomicFile.WriteAllText(target, updated, keepBackup: false);
                return true;
            }
            catch (Exception ex)
            {
                error = ex.Message;
                return false;
            }
        }

        /// <summary>按会话整体回滚：回滚前自动拍摄一份 restore-backup 快照。</summary>
        public static WorkspaceRestoreResult RestoreSession(
            string dataDir,
            WorkspaceSnapshotSession session)
        {
            var result = new WorkspaceRestoreResult();
            if (string.IsNullOrWhiteSpace(dataDir) || session == null)
            {
                result.Errors.Add("会话无效");
                return result;
            }

            // 整体回滚前先做一份保护性备份
            var backup = Capture(dataDir, session.RootPath, ReasonRestoreBackup, "回滚前自动备份");
            result.BackupSessionId = backup?.Id;

            var changes = ComputeDiff(dataDir, session);
            foreach (var ch in changes)
            {
                if (ch.Kind == "added")
                {
                    if (RestoreFile(dataDir, session, ch.RelativePath, out string err))
                        result.RecycledFiles++;
                    else
                        result.Errors.Add(ch.RelativePath + ": " + (err ?? "回收失败"));
                }
                else
                {
                    if (RestoreFile(dataDir, session, ch.RelativePath, out string err))
                        result.RestoredFiles++;
                    else
                        result.Errors.Add(ch.RelativePath + ": " + (err ?? "恢复失败"));
                }
            }
            return result;
        }

        public static bool DeleteSession(string dataDir, string sessionId)
        {
            if (string.IsNullOrWhiteSpace(dataDir) || string.IsNullOrWhiteSpace(sessionId)) return false;
            lock (Sync)
            {
                string path = SessionPath(dataDir, sessionId);
                if (path == null || !File.Exists(path)) return false;
                try
                {
                    File.Delete(path);
                    PruneUnusedObjectsLocked(dataDir);
                    return true;
                }
                catch (Exception) { return false; }
            }
        }

        public static int PruneUnusedObjects(string dataDir)
        {
            if (string.IsNullOrWhiteSpace(dataDir)) return 0;
            lock (Sync) { return PruneUnusedObjectsLocked(dataDir); }
        }

        private static int PruneUnusedObjectsLocked(string dataDir)
        {
            int removed = 0;
            try
            {
                string objDir = ObjectsDir(dataDir);
                string sessDir = SessionsDir(dataDir);
                if (!Directory.Exists(objDir)) return 0;

                var referenced = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                if (Directory.Exists(sessDir))
                {
                    foreach (string file in Directory.GetFiles(sessDir, "*.json"))
                    {
                        try
                        {
                            var s = AtomicFile.ReadJsonTyped(file, JsonCtx.WorkspaceSnapshotSession);
                            if (s?.Files == null) continue;
                            foreach (var f in s.Files)
                            {
                                if (!string.IsNullOrWhiteSpace(f?.Sha256))
                                    referenced.Add(f.Sha256.ToLowerInvariant());
                            }
                        }
                        catch (Exception) { }
                    }
                }

                foreach (string bucket in Directory.GetDirectories(objDir))
                {
                    foreach (string blob in Directory.GetFiles(bucket, "*.blob"))
                    {
                        string hash = Path.GetFileNameWithoutExtension(blob).ToLowerInvariant();
                        if (!referenced.Contains(hash))
                        {
                            try { File.Delete(blob); removed++; } catch (Exception) { }
                        }
                    }
                    try
                    {
                        if (Directory.GetFileSystemEntries(bucket).Length == 0)
                            Directory.Delete(bucket, false);
                    }
                    catch (Exception) { }
                }
            }
            catch (Exception) { }
            return removed;
        }

        private static void EnforcePerRootLimitLocked(string dataDir, string fullRoot)
        {
            try
            {
                string sessDir = SessionsDir(dataDir);
                if (!Directory.Exists(sessDir)) return;

                var sameRoot = new List<WorkspaceSnapshotSession>();
                foreach (string file in Directory.GetFiles(sessDir, "*.json"))
                {
                    try
                    {
                        var s = AtomicFile.ReadJsonTyped(file, JsonCtx.WorkspaceSnapshotSession);
                        if (s == null) continue;
                        if (string.Equals((s.RootPath ?? string.Empty).TrimEnd('\\', '/'), fullRoot, StringComparison.OrdinalIgnoreCase))
                            sameRoot.Add(s);
                    }
                    catch (Exception) { }
                }

                if (sameRoot.Count <= MaxSessionsPerRoot) return;
                sameRoot.Sort((a, b) => a.When.CompareTo(b.When)); // 最旧在前

                int excess = sameRoot.Count - MaxSessionsPerRoot;
                int deleted = 0;
                // 优先淘汰非手动快照
                foreach (var s in sameRoot)
                {
                    if (deleted >= excess) break;
                    if (string.Equals(s.Reason, ReasonManual, StringComparison.OrdinalIgnoreCase)) continue;
                    string p = SessionPath(dataDir, s.Id);
                    if (p != null && File.Exists(p))
                    {
                        try { File.Delete(p); deleted++; } catch (Exception) { }
                    }
                }
                if (deleted < excess)
                {
                    foreach (var s in sameRoot)
                    {
                        if (deleted >= excess) break;
                        string p = SessionPath(dataDir, s.Id);
                        if (p != null && File.Exists(p))
                        {
                            try { File.Delete(p); deleted++; } catch (Exception) { }
                        }
                    }
                }
                if (deleted > 0) PruneUnusedObjectsLocked(dataDir);
            }
            catch (Exception) { }
        }

        private static IEnumerable<string> EnumerateTextFiles(string root)
        {
            var stack = new Stack<DirectoryInfo>();
            stack.Push(new DirectoryInfo(root));

            while (stack.Count > 0)
            {
                DirectoryInfo dir = stack.Pop();
                DirectoryInfo[] subs = null;
                try { subs = dir.GetDirectories(); } catch (Exception) { }
                if (subs != null)
                {
                    foreach (var sub in subs)
                    {
                        if (string.IsNullOrEmpty(sub.Name) || sub.Name[0] == '.') continue;
                        if (SkipDirectories.Contains(sub.Name)) continue;
                        if ((sub.Attributes & FileAttributes.ReparsePoint) != 0) continue;
                        stack.Push(sub);
                    }
                }

                FileInfo[] files = null;
                try { files = dir.GetFiles(); } catch (Exception) { }
                if (files != null)
                {
                    foreach (var f in files)
                    {
                        if (string.IsNullOrEmpty(f.Extension) || !SnapshotExtensions.Contains(f.Extension)) continue;
                        if ((f.Attributes & FileAttributes.ReparsePoint) != 0) continue;
                        yield return f.FullName;
                    }
                }
            }
        }

        private static string NormalizeRel(string rel)
        {
            return (rel ?? string.Empty).Replace('\\', '/').TrimStart('/');
        }

        private static string NormalizeReason(string reason)
        {
            string value = (reason ?? string.Empty).Trim().ToLowerInvariant();
            switch (value)
            {
                case ReasonManual:
                case ReasonBatchImport:
                case ReasonAgent:
                case ReasonRestoreBackup:
                    return value;
                default:
                    return ReasonManual;
            }
        }

        private static string SafeCombineUnderRoot(string root, string relativePath)
        {
            if (string.IsNullOrWhiteSpace(root) || string.IsNullOrWhiteSpace(relativePath)) return null;
            string clean = relativePath.Replace('/', '\\').TrimStart('\\');
            if (Path.IsPathRooted(clean) || SafeLocalPath.LooksLikeUncOrDevice(clean)) return null;
            try
            {
                string full = Path.GetFullPath(Path.Combine(root, clean));
                return ImagePathResolver.IsUnderRoot(full, root) ? full : null;
            }
            catch (Exception) { return null; }
        }

        private static string SafeReadText(string path)
        {
            try { return TextLoader.ReadAllText(path); }
            catch (Exception) { return string.Empty; }
        }
    }
}
