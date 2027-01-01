using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;

namespace MdViewer.Core
{
    /// <summary>
    /// 兼容「在资源管理器 / 压缩包管理器里直接双击 md」的情况：
    /// 这类操作通常只把被点开的那一个文件解压到 %TEMP% 的临时目录，同目录的图片、别的 md 都不在，
    /// 相对路径全部失效。这里负责识别这种临时解压路径、找回原压缩包，并把整包解压到应用自己的缓存目录，
    /// 让调用方把打开路径重定向到缓存副本 —— 图片和相对链接就能照常加载。
    /// </summary>
    public static class ArchiveTempSource
    {
        /// <summary>整包解压的体积上限。超过就放弃缓存解压，回退到原来的临时文件行为。</summary>
        public const long MaxExtractBytes = 1024L * 1024 * 1024;

        /// <summary>整包解压的条目数上限，防畸形压缩包。</summary>
        public const int MaxEntries = 20000;

        private const string MarkerFileName = ".mdviewer-extracted";
        private const string MarkerFormat = "mdviewer-zip-v2";
        private const int MaxSearchDepth = 8;

        private static readonly object ExtractGate = new object();

        // Windows 11（24H2 之后）资源管理器：%TEMP%\<guid>_<压缩包名>.zip.<随机后缀>\
        private static readonly Regex ExplorerGuidFolder = new Regex(
            @"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}_(?<name>.+?\.zip)(?:\.[0-9a-zA-Z]{1,8})?$",
            RegexOptions.Compiled | RegexOptions.CultureInvariant);

        // 旧版 Windows 资源管理器：%TEMP%\Temp1_<压缩包名>.zip\
        private static readonly Regex ExplorerLegacyFolder = new Regex(
            @"^Temp\d+_(?<name>.+?\.zip)(?: \(\d+\))?$",
            RegexOptions.Compiled | RegexOptions.CultureInvariant | RegexOptions.IgnoreCase);

        // 7-Zip：%TEMP%\7zO<随机串>；WinRAR：%TEMP%\Rar$DIa0.123
        private static readonly Regex SevenZipFolder = new Regex(
            @"^7z[0-9A-Za-z]{4,16}(?:\.tmp)?$", RegexOptions.Compiled | RegexOptions.CultureInvariant);

        private static readonly Regex WinRarFolder = new Regex(
            @"^Rar\$[A-Za-z0-9]+\.\d+$", RegexOptions.Compiled | RegexOptions.CultureInvariant | RegexOptions.IgnoreCase);

        private static readonly HashSet<string> SkippedSearchDirs = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "$RECYCLE.BIN", "System Volume Information", "AppData", "node_modules", ".git", ".svn", ".hg",
            ".vs", "Windows", "Program Files", "Program Files (x86)", "ProgramData", "obj", "bin", "package", "packages"
        };

        /// <summary>一次识别结果：文档原本在临时目录的位置，以及在压缩包内的相对路径。</summary>
        public sealed class Origin
        {
            /// <summary>资源管理器等解压出来的临时文件完整路径（%TEMP%\...\doc.md）。</summary>
            public string TempFile { get; set; }

            /// <summary>临时解压根目录（%TEMP%\<临时文件夹>）。</summary>
            public string ExtractRoot { get; set; }

            /// <summary>文档在压缩包内的相对路径，正斜杠分隔，例如 docs/guide.md。</summary>
            public string RelativePath { get; set; }

            /// <summary>压缩包文件名（如 pack.zip）；7-Zip / WinRAR 的临时目录名不含原文件名时为 null。</summary>
            public string ArchiveName { get; set; }

            /// <summary>识别来源：explorer / explorer-legacy / 7zip / winrar。</summary>
            public string Source { get; set; }
        }

        /// <summary>
        /// 判断路径是否位于「压缩包临时解压目录」里。不是则返回 null。
        /// tempRoot 默认取系统临时目录，测试可显式传入。
        /// </summary>
        public static Origin Detect(string filePath, string tempRoot = null)
        {
            if (string.IsNullOrWhiteSpace(filePath)) return null;

            string full;
            string temp;
            try
            {
                full = Path.GetFullPath(filePath);
                temp = Path.GetFullPath(string.IsNullOrWhiteSpace(tempRoot) ? Path.GetTempPath() : tempRoot).TrimEnd('\\', '/');
            }
            catch (Exception ex) when (ex is ArgumentException || ex is NotSupportedException || ex is PathTooLongException || ex is System.Security.SecurityException)
            {
                return null;
            }

            if (full.Length <= temp.Length + 1) return null;
            if (!full.StartsWith(temp + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase)) return null;

            string rest = full.Substring(temp.Length + 1);
            int sep = rest.IndexOf(Path.DirectorySeparatorChar);
            if (sep <= 0 || sep >= rest.Length - 1) return null;

            string folder = rest.Substring(0, sep);
            string relative = rest.Substring(sep + 1).Replace('\\', '/').Trim('/');
            if (relative.Length == 0) return null;

            Origin origin = null;
            Match match = ExplorerGuidFolder.Match(folder);
            if (match.Success)
            {
                origin = new Origin { ArchiveName = match.Groups["name"].Value, Source = "explorer" };
            }
            else if ((match = ExplorerLegacyFolder.Match(folder)).Success)
            {
                origin = new Origin { ArchiveName = match.Groups["name"].Value, Source = "explorer-legacy" };
            }
            else if (SevenZipFolder.IsMatch(folder))
            {
                origin = new Origin { ArchiveName = null, Source = "7zip" };
            }
            else if (WinRarFolder.IsMatch(folder))
            {
                origin = new Origin { ArchiveName = null, Source = "winrar" };
            }
            if (origin == null) return null;

            origin.TempFile = full;
            origin.ExtractRoot = Path.Combine(temp, folder);
            origin.RelativePath = relative;
            return origin;
        }

        /// <summary>
        /// 在压缩包里找与临时文档内容完全一致的条目，返回条目在压缩包内的路径（如 docs/guide.md）。
        /// 优先按相对路径匹配；allowFileFallback 为 true 时（用户手动选包）再按同名文件兜底。
        /// 找不到或内容不一致返回 null。
        /// </summary>
        public static string FindVerifiedEntry(string archivePath, Origin origin, bool allowFileFallback)
        {
            if (string.IsNullOrWhiteSpace(archivePath) || origin == null) return null;
            if (string.IsNullOrWhiteSpace(origin.TempFile) || !File.Exists(origin.TempFile)) return null;
            if (!File.Exists(archivePath)) return null;

            try
            {
                using (var zipFile = File.Open(archivePath, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
                using (var zip = new ZipArchive(zipFile, ZipArchiveMode.Read))
                {
                    string wanted = origin.RelativePath ?? string.Empty;
                    foreach (ZipArchiveEntry entry in zip.Entries)
                    {
                        if (string.IsNullOrEmpty(entry.Name)) continue;
                        if (!string.Equals(NormalizeEntryName(entry.FullName), wanted, StringComparison.OrdinalIgnoreCase)) continue;
                        if (EntryContentEquals(entry, origin.TempFile)) return NormalizeEntryName(entry.FullName);
                    }

                    if (allowFileFallback)
                    {
                        string fileName = Path.GetFileName(origin.TempFile);
                        if (!string.IsNullOrEmpty(fileName))
                        {
                            foreach (ZipArchiveEntry entry in zip.Entries)
                            {
                                if (string.IsNullOrEmpty(entry.Name)) continue;
                                if (!string.Equals(entry.Name, fileName, StringComparison.OrdinalIgnoreCase)) continue;
                                if (EntryContentEquals(entry, origin.TempFile)) return NormalizeEntryName(entry.FullName);
                            }
                        }
                    }
                }
            }
            catch (Exception ex) when (ex is IOException || ex is UnauthorizedAccessException || ex is InvalidDataException
                || ex is NotSupportedException || ex is ArgumentException)
            {
                return null;
            }
            return null;
        }

        /// <summary>
        /// 找到原压缩包并整包解压到缓存目录，返回缓存副本中文档的完整路径；失败返回 null 并给出 error。
        /// 候选路径（记住的压缩包/所在目录）优先，其次最近访问过的 zip 快捷方式，最后按搜索目录逐个找。
        /// </summary>
        public static string LocateAndMaterialize(
            Origin origin,
            string cacheRoot,
            IEnumerable<string> candidatePaths,
            IEnumerable<string> searchRoots,
            TimeSpan budget,
            out string archivePath,
            out string error)
        {
            archivePath = LocateArchive(origin, candidatePaths, searchRoots, budget);
            error = null;
            if (string.IsNullOrEmpty(archivePath))
            {
                error = "未找到原压缩包";
                return null;
            }
            return Materialize(archivePath, origin, cacheRoot, false, out error);
        }

        /// <summary>按压缩包文件名在候选路径 / 最近快捷方式 / 搜索目录里找回内容匹配的原压缩包。</summary>
        public static string LocateArchive(
            Origin origin,
            IEnumerable<string> candidatePaths,
            IEnumerable<string> searchRoots,
            TimeSpan budget)
        {
            if (origin == null || string.IsNullOrWhiteSpace(origin.ArchiveName)) return null;
            string archiveName = origin.ArchiveName;
            var watch = Stopwatch.StartNew();
            var roots = new List<string>();

            if (candidatePaths != null)
            {
                foreach (string raw in candidatePaths)
                {
                    if (string.IsNullOrWhiteSpace(raw)) continue;
                    if (watch.Elapsed >= budget) return null;
                    try
                    {
                        if (File.Exists(raw))
                        {
                            if (FindVerifiedEntry(raw, origin, false) != null) return raw;
                        }
                        else if (Directory.Exists(raw))
                        {
                            roots.Add(raw);
                        }
                    }
                    catch (Exception ex) when (ex is IOException || ex is UnauthorizedAccessException || ex is ArgumentException)
                    {
                    }
                }
            }

            string recentHit = TryFindInRecentShortcuts(origin, archiveName, watch, budget);
            if (recentHit != null) return recentHit;

            if (searchRoots != null)
            {
                foreach (string raw in searchRoots)
                {
                    if (!string.IsNullOrWhiteSpace(raw)) roots.Add(raw);
                }
            }

            // 广度优先遍历所有搜索目录：先看完每个目录的顶层文件，再往下钻，
            // 避免 Downloads 这种大目录把整个时间预算吃光，导致后面的桌面/文档永远轮不到。
            var queue = new Queue<KeyValuePair<string, int>>();
            var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (string rootRaw in roots)
            {
                string root;
                try { root = Path.GetFullPath(rootRaw); }
                catch (Exception ex) when (ex is ArgumentException || ex is NotSupportedException || ex is PathTooLongException)
                {
                    continue;
                }
                if (!seen.Add(root) || !Directory.Exists(root)) continue;
                queue.Enqueue(new KeyValuePair<string, int>(root, 0));
            }

            while (queue.Count > 0)
            {
                if (watch.Elapsed >= budget) return null;
                KeyValuePair<string, int> current = queue.Dequeue();

                string[] files;
                try { files = Directory.GetFiles(current.Key); }
                catch (Exception ex) when (ex is IOException || ex is UnauthorizedAccessException || ex is ArgumentException)
                {
                    files = null;
                }
                if (files != null)
                {
                    foreach (string file in files)
                    {
                        if (watch.Elapsed >= budget) return null;
                        if (!string.Equals(Path.GetFileName(file), archiveName, StringComparison.OrdinalIgnoreCase)) continue;
                        if (FindVerifiedEntry(file, origin, false) != null) return file;
                    }
                }

                if (current.Value >= MaxSearchDepth) continue;
                string[] subDirs;
                try { subDirs = Directory.GetDirectories(current.Key); }
                catch (Exception ex) when (ex is IOException || ex is UnauthorizedAccessException || ex is ArgumentException)
                {
                    continue;
                }
                foreach (string sub in subDirs)
                {
                    if (IsSkippedDirectory(sub)) continue;
                    if (!seen.Add(sub)) continue;
                    queue.Enqueue(new KeyValuePair<string, int>(sub, current.Value + 1));
                }
            }
            return null;
        }

        /// <summary>
        /// 校验压缩包与临时文档，并把整包解压到缓存目录，返回缓存副本中文档路径。
        /// </summary>
        public static string Materialize(string archivePath, Origin origin, string cacheRoot, bool allowFileFallback, out string error)
        {
            error = null;
            string entryName = FindVerifiedEntry(archivePath, origin, allowFileFallback);
            if (string.IsNullOrEmpty(entryName))
            {
                error = "压缩包与当前文档不匹配";
                return null;
            }

            string dir = ExtractToCache(archivePath, cacheRoot, false, out error);
            if (dir == null) return null;

            string mapped = Path.Combine(dir, entryName.Replace('/', Path.DirectorySeparatorChar));
            if (File.Exists(mapped)) return mapped;

            // 缓存目录被清理过或文件丢了：强制重解一次
            dir = ExtractToCache(archivePath, cacheRoot, true, out error);
            if (dir == null) return null;
            mapped = Path.Combine(dir, entryName.Replace('/', Path.DirectorySeparatorChar));
            if (File.Exists(mapped)) return mapped;
            error = "压缩包内缺少目标文档";
            return null;
        }

        /// <summary>
        /// 把整包解压到 <paramref name="cacheRoot"/>/<档案指纹>/ 下，返回解压根目录；失败返回 null 并给出 error。
        /// 同一压缩包（路径 + 大小 + 修改时间）已解压过则直接复用。
        /// </summary>
        public static string ExtractToCache(string archivePath, string cacheRoot, bool forceReextract, out string error)
        {
            error = null;
            if (string.IsNullOrWhiteSpace(archivePath) || !File.Exists(archivePath))
            {
                error = "压缩包不存在";
                return null;
            }
            if (string.IsNullOrWhiteSpace(cacheRoot))
            {
                error = "缓存目录无效";
                return null;
            }

            string key;
            try
            {
                key = CacheKey(new FileInfo(archivePath));
            }
            catch (Exception ex) when (ex is IOException || ex is UnauthorizedAccessException || ex is ArgumentException)
            {
                error = ex.Message;
                return null;
            }

            string zipRoot = cacheRoot;
            string target = Path.Combine(zipRoot, key);
            string marker = Path.Combine(target, MarkerFileName);

            lock (ExtractGate)
            {
                if (!forceReextract && File.Exists(marker) && IsCacheComplete(target, marker, key))
                {
                    TryTouchDirectory(target);
                    return target;
                }
                if (Directory.Exists(target)) TryDeleteDirectory(target);

                string staging = Path.Combine(zipRoot, key + ".tmp-" + Guid.NewGuid().ToString("N"));
                bool ok = false;
                try
                {
                    Directory.CreateDirectory(staging);
                    var manifest = new List<string> { MarkerFormat, key };
                    using (var zipFile = File.Open(archivePath, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
                    using (var zip = new ZipArchive(zipFile, ZipArchiveMode.Read))
                    {
                        long total = 0;
                        int entryCount = 0;
                        var buffer = new byte[81920];
                        foreach (ZipArchiveEntry entry in zip.Entries)
                        {
                            if (++entryCount > MaxEntries)
                            {
                                error = "压缩包内文件过多（超过 " + MaxEntries + " 个）";
                                return null;
                            }
                            if (string.IsNullOrEmpty(entry.Name)) continue;

                            string relative = SanitizeEntryPath(entry.FullName);
                            if (relative == null) continue;   // 越界或非法文件名：跳过，绝不写到缓存目录外面

                            string dest = Path.GetFullPath(Path.Combine(staging, relative));
                            if (!IsUnderRoot(dest, staging)) continue;
                            if (entry.Length > MaxExtractBytes - total)
                            {
                                error = "压缩包解压后超过体积上限（1 GB）";
                                return null;
                            }

                            string parent = Path.GetDirectoryName(dest);
                            if (!string.IsNullOrEmpty(parent)) Directory.CreateDirectory(parent);

                            using (Stream src = entry.Open())
                            using (var dst = new FileStream(dest, FileMode.Create, FileAccess.Write, FileShare.None))
                            {
                                int read;
                                while ((read = src.Read(buffer, 0, buffer.Length)) > 0)
                                {
                                    total += read;
                                    if (total > MaxExtractBytes)
                                    {
                                        error = "压缩包解压后超过体积上限（1 GB）";
                                        return null;
                                    }
                                    dst.Write(buffer, 0, read);
                                }
                            }
                            manifest.Add(relative);
                        }
                    }

                    // 标记文件同时记录解出的文件清单：以后复用前逐个确认还在，
                    // 被外部误删/隔离掉某张图片时自动重解，不会再出现「图片少一张」的半残缓存。
                    File.WriteAllLines(Path.Combine(staging, MarkerFileName), manifest, new UTF8Encoding(false));
                    try
                    {
                        Directory.Move(staging, target);
                    }
                    catch (IOException)
                    {
                        // 别的线程/进程抢先把同一压缩包解好了：用现成的
                        if (File.Exists(marker) && IsCacheComplete(target, marker, key))
                        {
                            TryDeleteDirectory(staging);
                            return target;
                        }
                        throw;
                    }
                    ok = true;
                    return target;
                }
                catch (Exception ex) when (ex is IOException || ex is UnauthorizedAccessException || ex is InvalidDataException
                    || ex is NotSupportedException || ex is ArgumentException)
                {
                    error = ex.Message;
                    return null;
                }
                finally
                {
                    if (!ok && Directory.Exists(staging)) TryDeleteDirectory(staging);
                }
            }
        }

        /// <summary>
        /// 清理压缩包解压缓存：只保留最近 keep 个 / maxAgeDays 天内的，另外清掉过期残留的临时解压目录。
        /// 返回删掉的目录数。
        /// </summary>
        public static int TrimCache(string zipCacheRoot, int keep = 20, int maxAgeDays = 30, DateTime? now = null)
        {
            if (string.IsNullOrWhiteSpace(zipCacheRoot)) return 0;
            string zipRoot = zipCacheRoot;
            DirectoryInfo[] dirs;
            try
            {
                if (!Directory.Exists(zipRoot)) return 0;
                dirs = new DirectoryInfo(zipRoot).GetDirectories();
            }
            catch (Exception ex) when (ex is IOException || ex is UnauthorizedAccessException || ex is ArgumentException)
            {
                return 0;
            }
            if (dirs.Length == 0) return 0;

            Array.Sort(dirs, (a, b) => b.LastWriteTimeUtc.CompareTo(a.LastWriteTimeUtc));
            DateTime today = now.HasValue ? now.Value.ToUniversalTime() : DateTime.UtcNow;
            int removed = 0;
            int normalIndex = 0;
            for (int i = 0; i < dirs.Length; i++)
            {
                DirectoryInfo dir = dirs[i];
                bool leftover = dir.Name.IndexOf(".tmp-", StringComparison.Ordinal) >= 0;
                double ageDays = (today - dir.LastWriteTimeUtc).TotalDays;
                bool remove;
                if (leftover)
                {
                    remove = ageDays > 1;
                }
                else
                {
                    bool tooMany = normalIndex >= keep;
                    bool tooOld = ageDays > maxAgeDays;
                    if (normalIndex >= 3 && tooOld) tooMany = true;   // 最新的几个无论如何留着
                    remove = tooMany;
                    normalIndex++;
                }
                if (!remove) continue;
                try
                {
                    dir.Delete(true);
                    removed++;
                }
                catch (Exception ex) when (ex is IOException || ex is UnauthorizedAccessException)
                {
                    // 正被占用就下次再说
                }
            }
            return removed;
        }

        private static bool IsSkippedDirectory(string path)
        {
            try
            {
                string name = Path.GetFileName(path);
                if (SkippedSearchDirs.Contains(name)) return true;
                FileAttributes attributes = File.GetAttributes(path);
                if ((attributes & (FileAttributes.Hidden | FileAttributes.System | FileAttributes.ReparsePoint)) != 0) return true;
            }
            catch (Exception ex) when (ex is IOException || ex is UnauthorizedAccessException || ex is ArgumentException)
            {
                return true;
            }
            return false;
        }

        private static string TryFindInRecentShortcuts(Origin origin, string archiveName, Stopwatch watch, TimeSpan budget)
        {
            if (!OperatingSystem.IsWindows()) return null;
            try
            {
                string recentDir = Environment.GetFolderPath(Environment.SpecialFolder.Recent);
                if (string.IsNullOrEmpty(recentDir) || !Directory.Exists(recentDir)) return null;

                string expected = archiveName + ".lnk";
                string[] links;
                try { links = Directory.GetFiles(recentDir, "*.zip.lnk"); }
                catch (Exception ex) when (ex is IOException || ex is UnauthorizedAccessException || ex is ArgumentException)
                {
                    return null;
                }
                // 最近访问过的在前
                Array.Sort(links, (a, b) => File.GetLastWriteTimeUtc(b).CompareTo(File.GetLastWriteTimeUtc(a)));
                int checkedCount = 0;
                foreach (string link in links)
                {
                    if (watch.Elapsed >= budget) return null;
                    if (++checkedCount > 100) break;
                    if (!string.Equals(Path.GetFileName(link), expected, StringComparison.OrdinalIgnoreCase)) continue;
                    string target = ResolveShortcutTarget(link);
                    if (string.IsNullOrWhiteSpace(target) || !File.Exists(target)) continue;
                    if (FindVerifiedEntry(target, origin, false) != null) return target;
                }
            }
            catch (Exception ex) when (ex is IOException || ex is UnauthorizedAccessException || ex is ArgumentException)
            {
            }
            return null;
        }

        private static string ResolveShortcutTarget(string lnkPath)
        {
            if (!OperatingSystem.IsWindows()) return null;
            try
            {
                Type shellType = Type.GetTypeFromProgID("WScript.Shell");
                if (shellType == null) return null;
                object shell = Activator.CreateInstance(shellType);
                if (shell == null) return null;
                object shortcut = shellType.InvokeMember("CreateShortcut", BindingFlags.InvokeMethod, null, shell, new object[] { lnkPath });
                if (shortcut == null) return null;
                object target = shortcut.GetType().InvokeMember("TargetPath", BindingFlags.GetProperty, null, shortcut, null);
                return target as string;
            }
            catch (Exception)
            {
                return null;
            }
        }

        private static bool EntryContentEquals(ZipArchiveEntry entry, string filePath)
        {
            try
            {
                var info = new FileInfo(filePath);
                if (!info.Exists || entry.Length != info.Length) return false;
                using (Stream entryStream = entry.Open())
                using (var fileStream = new FileStream(filePath, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
                {
                    var a = new byte[8192];
                    var b = new byte[8192];
                    while (true)
                    {
                        int na = ReadFull(entryStream, a);
                        int nb = ReadFull(fileStream, b);
                        if (na != nb) return false;
                        if (na == 0) return true;
                        for (int i = 0; i < na; i++)
                        {
                            if (a[i] != b[i]) return false;
                        }
                    }
                }
            }
            catch (Exception ex) when (ex is IOException || ex is UnauthorizedAccessException || ex is InvalidDataException
                || ex is NotSupportedException || ex is ArgumentException)
            {
                return false;
            }
        }

        private static int ReadFull(Stream stream, byte[] buffer)
        {
            int total = 0;
            while (total < buffer.Length)
            {
                int read = stream.Read(buffer, total, buffer.Length - total);
                if (read <= 0) break;
                total += read;
            }
            return total;
        }

        private static string NormalizeEntryName(string name)
        {
            return (name ?? string.Empty).Replace('\\', '/').TrimStart('/');
        }

        private static string SanitizeEntryPath(string entryName)
        {
            if (string.IsNullOrWhiteSpace(entryName)) return null;
            string name = entryName.Replace('\\', '/');
            if (name.StartsWith("/", StringComparison.Ordinal)) return null;
            if (name.IndexOf(':') >= 0) return null;

            char[] invalid = Path.GetInvalidFileNameChars();
            var parts = new List<string>();
            foreach (string piece in name.Split('/'))
            {
                if (piece.Length == 0 || piece == ".") continue;
                if (piece == "..") return null;
                if (piece.EndsWith(".", StringComparison.Ordinal) || piece.EndsWith(" ", StringComparison.Ordinal)) return null;
                bool bad = false;
                for (int i = 0; i < piece.Length; i++)
                {
                    char ch = piece[i];
                    if (ch < 32 || Array.IndexOf(invalid, ch) >= 0) { bad = true; break; }
                }
                if (bad) return null;
                if (IsReservedDeviceName(piece)) return null;
                parts.Add(piece);
            }
            if (parts.Count == 0) return null;
            return string.Join(Path.DirectorySeparatorChar.ToString(), parts);
        }

        private static bool IsReservedDeviceName(string segment)
        {
            int dot = segment.IndexOf('.');
            string stem = (dot >= 0 ? segment.Substring(0, dot) : segment).Trim();
            if (stem.Length == 0) return false;
            if (string.Equals(stem, "CON", StringComparison.OrdinalIgnoreCase)
                || string.Equals(stem, "PRN", StringComparison.OrdinalIgnoreCase)
                || string.Equals(stem, "AUX", StringComparison.OrdinalIgnoreCase)
                || string.Equals(stem, "NUL", StringComparison.OrdinalIgnoreCase))
                return true;
            if (stem.Length == 4 &&
                (stem.StartsWith("COM", StringComparison.OrdinalIgnoreCase) || stem.StartsWith("LPT", StringComparison.OrdinalIgnoreCase)) &&
                stem[3] >= '1' && stem[3] <= '9')
                return true;
            return false;
        }

        /// <summary>缓存是否完整：标记格式/指纹对得上，且清单里的每个解压文件都还在。</summary>
        private static bool IsCacheComplete(string targetDir, string markerPath, string key)
        {
            try
            {
                string[] lines = File.ReadAllLines(markerPath, Encoding.UTF8);
                if (lines.Length < 2) return false;
                if (!string.Equals(lines[0], MarkerFormat, StringComparison.Ordinal)) return false;
                if (!string.Equals(lines[1], key, StringComparison.Ordinal)) return false;
                for (int i = 2; i < lines.Length; i++)
                {
                    string relative = lines[i];
                    if (string.IsNullOrWhiteSpace(relative)) return false;
                    string full = Path.GetFullPath(Path.Combine(targetDir, relative));
                    if (!IsUnderRoot(full, targetDir)) return false;
                    if (!File.Exists(full)) return false;
                }
                return true;
            }
            catch (Exception ex) when (ex is IOException || ex is UnauthorizedAccessException
                || ex is ArgumentException || ex is NotSupportedException || ex is PathTooLongException)
            {
                return false;
            }
        }

        private static bool IsUnderRoot(string fullPath, string rootDir)
        {
            try
            {
                string root = Path.GetFullPath(rootDir).TrimEnd('\\', '/');
                string file = Path.GetFullPath(fullPath);
                return file.StartsWith(root + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase);
            }
            catch (Exception ex) when (ex is ArgumentException || ex is NotSupportedException || ex is PathTooLongException)
            {
                return false;
            }
        }

        private static string CacheKey(FileInfo info)
        {
            string raw = info.FullName.ToLowerInvariant()
                + "|" + info.Length.ToString(CultureInfo.InvariantCulture)
                + "|" + info.LastWriteTimeUtc.Ticks.ToString(CultureInfo.InvariantCulture);
            using (SHA256 sha = SHA256.Create())
            {
                byte[] hash = sha.ComputeHash(Encoding.UTF8.GetBytes(raw));
                var sb = new StringBuilder(16);
                for (int i = 0; i < 8; i++) sb.Append(hash[i].ToString("x2"));
                return sb.ToString();
            }
        }

        private static void TryTouchDirectory(string path)
        {
            try { Directory.SetLastWriteTimeUtc(path, DateTime.UtcNow); }
            catch (Exception ex) when (ex is IOException || ex is UnauthorizedAccessException || ex is ArgumentException) { }
        }

        private static void TryDeleteDirectory(string path)
        {
            try { Directory.Delete(path, true); }
            catch (Exception ex) when (ex is IOException || ex is UnauthorizedAccessException || ex is ArgumentException) { }
        }
    }
}
