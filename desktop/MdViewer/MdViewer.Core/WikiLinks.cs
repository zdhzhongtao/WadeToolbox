using System;
using System.Buffers;
using System.Collections.Generic;
using System.IO;
using System.Net;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;

namespace MdViewer.Core
{
    /// <summary>一条反向链接：哪篇文档引用了当前文档。</summary>
    public sealed class Backlink
    {
        public string Path { get; set; }
        public string Title { get; set; }
        public string RelativePath { get; set; }
        public string Snippet { get; set; }
    }

    /// <summary>
    /// Wiki 双链的文件解析与反向链接扫描。
    /// 内置基于 (LastWriteUtcTicks, FileLength) 的轻量内存索引缓存，并先做字节级 "[[" 预筛，
    /// 仅在文件发生变更且含双链字节时才解码并提取链接，保留完整功能的同时大幅降低磁盘与 CPU 开销。
    /// </summary>
    public static class WikiLinks
    {
        private static readonly Regex WikiPattern = new Regex(
            @"\[\[([^\[\]\r\n]+)\]\]", RegexOptions.Compiled);

        private static readonly HashSet<string> DocumentExtensions = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            ".md", ".markdown", ".mdown", ".txt"
        };

        private static readonly HashSet<string> SkipDirectories = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            ".git", ".svn", ".hg", "node_modules", "bin", "obj", ".vs", ".idea",
            "dist", "dist-release", "packages", "cache", "epub", "WebView2"
        };

        private const long MaxScanFileBytes = 1024 * 1024;
        private const int MaxScanDepth = 4;
        private const int MaxBacklinks = 50;
        private const int MaxCachedFiles = 1024;

        private sealed class CachedWikiRef
        {
            public string Target;
            public string TargetFileName;
            public string TargetStem;
            public string Snippet;
        }

        private sealed class CachedWikiFile
        {
            public long LastWriteUtcTicks;
            public long FileLength;
            public CachedWikiRef[] Refs;
        }

        private static readonly object CacheLock = new object();
        private static readonly Dictionary<string, CachedWikiFile> FileCache =
            new Dictionary<string, CachedWikiFile>(StringComparer.OrdinalIgnoreCase);

        /// <summary>清理反向链接文件索引缓存（传入路径时只失效单文件，留空清空全部）。</summary>
        public static void InvalidateCache(string path = null)
        {
            lock (CacheLock)
            {
                if (string.IsNullOrWhiteSpace(path))
                {
                    FileCache.Clear();
                    return;
                }
                try { FileCache.Remove(Path.GetFullPath(path)); }
                catch (Exception) { FileCache.Remove(path); }
            }
        }

        /// <summary>
        /// 把 [[目标]] 解析成实际文件。支持省略扩展名、相对子目录、#锚点。
        /// 找不到返回 null。
        /// </summary>
        public static string ResolveTarget(string baseDir, string target)
        {
            string candidate;
            if (!TryResolveSafeCandidate(baseDir, target, out candidate)) return null;

            if (File.Exists(candidate)) return candidate;
            if (string.IsNullOrEmpty(Path.GetExtension(candidate)))
            {
                foreach (string ext in DocumentExtensions)
                {
                    string withExt = candidate + ext;
                    if (ImagePathResolver.IsUnderRoot(withExt, baseDir) && File.Exists(withExt)) return withExt;
                }
            }
            return null;
        }

        /// <summary>
        /// 双链目标是否为越界/危险路径（绝对路径、UNC、.. 跳出 baseDir 或远程协议）。
        /// 此类目标不做任何 File.Exists 磁盘探测。
        /// </summary>
        public static bool IsUnsafeTarget(string baseDir, string target)
        {
            string ignored;
            return !TryResolveSafeCandidate(baseDir, target, out ignored);
        }

        private static bool TryResolveSafeCandidate(string baseDir, string target, out string candidate)
        {
            candidate = null;
            if (string.IsNullOrWhiteSpace(baseDir) || string.IsNullOrWhiteSpace(target)) return false;
            if (SafeLocalPath.LooksLikeUncOrDevice(baseDir)) return false;

            string cleaned = target.Trim();
            int pipe = cleaned.IndexOf('|');
            if (pipe >= 0) cleaned = cleaned.Substring(0, pipe).Trim();
            int hash = cleaned.IndexOf('#');
            if (hash >= 0) cleaned = cleaned.Substring(0, hash).Trim();
            if (cleaned.Length == 0) return false;

            // 显式拒绝绝对路径、UNC、远程协议与盘符相对路径（C:foo）
            if (Path.IsPathRooted(cleaned) || SafeLocalPath.LooksLikeUncOrDevice(cleaned)) return false;
            if (ImagePathResolver.IsRemote(cleaned)) return false;

            return SafeLocalPath.TryResolveUnderRoot(cleaned, baseDir, out candidate);
        }

        /// <summary>扫描目录找引用当前文档的 Markdown 文件（命中增量缓存时跳过磁盘读取与正则扫描）。</summary>
        public static IReadOnlyList<Backlink> FindBacklinks(
            string currentPath,
            string scanRoot,
            int maxFiles = 200,
            CancellationToken cancellationToken = default)
        {
            var result = new List<Backlink>();
            if (cancellationToken.IsCancellationRequested) return result;
            if (string.IsNullOrWhiteSpace(currentPath) || string.IsNullOrWhiteSpace(scanRoot)) return result;
            if (!File.Exists(currentPath) || !Directory.Exists(scanRoot)) return result;

            string currentFull;
            try { currentFull = Path.GetFullPath(currentPath); }
            catch (Exception) { return result; }

            string currentFileName = Path.GetFileName(currentFull);
            string currentStem = Path.GetFileNameWithoutExtension(currentFull);
            string root;
            try { root = Path.GetFullPath(scanRoot); }
            catch (Exception) { return result; }

            if (maxFiles < 1) maxFiles = 1;
            if (maxFiles > 2000) maxFiles = 2000;

            foreach (string file in EnumerateMarkdownFiles(root, maxFiles))
            {
                if (cancellationToken.IsCancellationRequested) return result;
                if (NoteStore.SamePath(file, currentFull)) continue;

                CachedWikiRef[] refs = GetOrScanFileRefs(file);
                if (refs == null || refs.Length == 0) continue;

                string fileDir = Path.GetDirectoryName(file) ?? root;
                for (int i = 0; i < refs.Length; i++)
                {
                    CachedWikiRef item = refs[i];
                    // 先做零 I/O 文件名/词干预筛，名称不可能匹配当前文档时跳过 ResolveTarget 的磁盘 File.Exists
                    bool nameMayMatch =
                        string.Equals(item.TargetStem, currentStem, StringComparison.OrdinalIgnoreCase)
                        || string.Equals(item.TargetFileName, currentFileName, StringComparison.OrdinalIgnoreCase)
                        || string.Equals(item.TargetFileName, currentStem, StringComparison.OrdinalIgnoreCase);
                    if (!nameMayMatch) continue;

                    string resolved = ResolveTarget(fileDir, item.Target);
                    bool referencesCurrent = resolved != null
                        ? NoteStore.SamePath(resolved, currentFull)
                        : string.Equals(item.TargetStem, currentStem, StringComparison.OrdinalIgnoreCase);

                    if (referencesCurrent)
                    {
                        result.Add(new Backlink
                        {
                            Path = Path.GetFullPath(file),
                            Title = Path.GetFileNameWithoutExtension(file),
                            RelativePath = Path.GetRelativePath(root, file).Replace('\\', '/'),
                            Snippet = item.Snippet
                        });
                        break;
                    }
                }
            }

            result.Sort((a, b) => string.Compare(a.RelativePath, b.RelativePath, StringComparison.OrdinalIgnoreCase));
            if (result.Count > MaxBacklinks) result.RemoveRange(MaxBacklinks, result.Count - MaxBacklinks);
            return result;
        }

        private static CachedWikiRef[] GetOrScanFileRefs(string file)
        {
            string fullPath;
            long ticks;
            long length;
            try
            {
                fullPath = Path.GetFullPath(file);
                var info = new FileInfo(fullPath);
                if (!info.Exists || info.Length <= 0 || info.Length > MaxScanFileBytes)
                    return Array.Empty<CachedWikiRef>();
                ticks = info.LastWriteTimeUtc.Ticks;
                length = info.Length;
            }
            catch (Exception)
            {
                return Array.Empty<CachedWikiRef>();
            }

            lock (CacheLock)
            {
                if (FileCache.TryGetValue(fullPath, out CachedWikiFile cached)
                    && cached.LastWriteUtcTicks == ticks
                    && cached.FileLength == length)
                {
                    return cached.Refs;
                }
            }

            CachedWikiRef[] scanned = ScanFileRefsFromDisk(fullPath, (int)length);

            lock (CacheLock)
            {
                if (FileCache.Count >= MaxCachedFiles && !FileCache.ContainsKey(fullPath))
                {
                    // 简单封顶清理：防止遍历超大目录时缓存无限增长
                    FileCache.Clear();
                }
                FileCache[fullPath] = new CachedWikiFile
                {
                    LastWriteUtcTicks = ticks,
                    FileLength = length,
                    Refs = scanned
                };
            }
            return scanned;
        }

        private static CachedWikiRef[] ScanFileRefsFromDisk(string fullPath, int expectedBytes)
        {
            if (expectedBytes < 4) return Array.Empty<CachedWikiRef>();

            byte[] rented = ArrayPool<byte>.Shared.Rent(expectedBytes);
            try
            {
                int total = 0;
                using (var stream = new FileStream(fullPath, FileMode.Open, FileAccess.Read,
                    FileShare.ReadWrite | FileShare.Delete))
                {
                    while (total < expectedBytes)
                    {
                        int read = stream.Read(rented, total, expectedBytes - total);
                        if (read == 0) break;
                        total += read;
                    }
                }

                if (total < 4) return Array.Empty<CachedWikiRef>();

                ReadOnlySpan<byte> span = rented.AsSpan(0, total);
                // 任意常见编码（UTF-8/GB18030/UTF-16/UTF-32）里 '[' 都包含 0x5B 字节；
                // 不含 0x5B 时零解码直接返回。
                if (span.IndexOf((byte)0x5B) < 0) return Array.Empty<CachedWikiRef>();

                // 非 UTF-16/UTF-32 编码下，"[[" 必然表现为相邻的 0x5B 0x5B；不命中时跳过字符串解码与正则
                if (!MayBeWideEncoding(span) && span.IndexOf("[["u8) < 0)
                    return Array.Empty<CachedWikiRef>();

                string text = TextLoader.Decode(span);
                if (text.IndexOf("[[", StringComparison.Ordinal) < 0)
                    return Array.Empty<CachedWikiRef>();

                List<CachedWikiRef> list = null;
                Match match = WikiPattern.Match(text);
                while (match.Success)
                {
                    string target = TargetFromMatch(match.Groups[1].Value);
                    if (target.Length > 0)
                    {
                        if (list == null) list = new List<CachedWikiRef>(4);
                        string normalizedTarget = target.Replace('/', '\\');
                        list.Add(new CachedWikiRef
                        {
                            Target = target,
                            TargetFileName = Path.GetFileName(normalizedTarget),
                            TargetStem = Path.GetFileNameWithoutExtension(normalizedTarget),
                            Snippet = SnippetAround(text, match.Index, match.Length)
                        });
                    }
                    match = match.NextMatch();
                }

                return list == null ? Array.Empty<CachedWikiRef>() : list.ToArray();
            }
            catch (Exception)
            {
                return Array.Empty<CachedWikiRef>();
            }
            finally
            {
                ArrayPool<byte>.Shared.Return(rented);
            }
        }

        private static bool MayBeWideEncoding(ReadOnlySpan<byte> bytes)
        {
            if (bytes.Length >= 2)
            {
                if ((bytes[0] == 0xFF && bytes[1] == 0xFE)
                    || (bytes[0] == 0xFE && bytes[1] == 0xFF)
                    || (bytes.Length >= 4 && bytes[0] == 0x00 && bytes[1] == 0x00 && bytes[2] == 0xFE && bytes[3] == 0xFF))
                    return true;
            }
            int sample = Math.Min(bytes.Length, 64);
            for (int i = 0; i < sample; i++)
            {
                if (bytes[i] == 0) return true;
            }
            return false;
        }

        public static string RenderBacklinksHtml(IReadOnlyList<Backlink> links)
        {
            if (links == null || links.Count == 0) return string.Empty;

            var sb = new StringBuilder(256);
            sb.Append("<section class=\"wiki-backlinks\" id=\"wiki-backlinks\">");
            sb.Append("<div class=\"wiki-backlinks-title\">反向链接 · ").Append(links.Count).Append("</div><ul>");
            foreach (var link in links)
            {
                sb.Append("<li><a class=\"wiki-backlink\" href=\"#\" data-path=\"")
                  .Append(WebUtility.HtmlEncode((link.Path ?? string.Empty).Replace('\\', '/')))
                  .Append("\">").Append(WebUtility.HtmlEncode(link.Title ?? string.Empty)).Append("</a>");
                if (!string.IsNullOrWhiteSpace(link.RelativePath))
                    sb.Append("<span class=\"wiki-backlink-path\">").Append(WebUtility.HtmlEncode(link.RelativePath)).Append("</span>");
                if (!string.IsNullOrWhiteSpace(link.Snippet))
                    sb.Append("<div class=\"wiki-backlink-snippet\">").Append(WebUtility.HtmlEncode(link.Snippet)).Append("</div>");
                sb.Append("</li>");
            }
            sb.Append("</ul></section>");
            return sb.ToString();
        }

        /// <summary>
        /// 把「新建目标」限制在当前目录（含子目录）内；拒绝 ..、绝对路径和 Windows 保留设备名。
        /// 返回完整 .md 路径，非法时返回 null。
        /// </summary>
        public static string SafeNewDocumentPath(string baseDir, string target)
        {
            if (string.IsNullOrWhiteSpace(baseDir) || string.IsNullOrWhiteSpace(target)) return null;

            string cleaned = target.Trim();
            int hash = cleaned.IndexOf('#');
            if (hash >= 0) cleaned = cleaned.Substring(0, hash).Trim();
            if (cleaned.Length == 0 || Path.IsPathRooted(cleaned)) return null;

            cleaned = cleaned.Replace('/', '\\');
            string[] rawParts = cleaned.Split(new[] { '\\' }, StringSplitOptions.RemoveEmptyEntries);
            if (rawParts.Length == 0) return null;

            var parts = new List<string>(rawParts.Length);
            var invalid = new HashSet<char>(Path.GetInvalidFileNameChars());
            for (int i = 0; i < rawParts.Length; i++)
            {
                string part = rawParts[i].Trim();
                if (part.Length == 0 || part == "." || part == "..") return null;

                if (i == rawParts.Length - 1 && string.IsNullOrEmpty(Path.GetExtension(part)))
                    part += ".md";

                var sb = new StringBuilder(part.Length);
                foreach (char ch in part)
                    sb.Append(invalid.Contains(ch) ? '_' : ch);
                part = sb.ToString().TrimEnd('.', ' ');
                if (part.Length == 0) return null;
                if (IsReservedName(part)) part = "_" + part;
                parts.Add(part);
            }

            string root;
            string full;
            try
            {
                root = Path.GetFullPath(baseDir).TrimEnd('\\') + "\\";
                full = Path.GetFullPath(Path.Combine(baseDir, string.Join("\\", parts.ToArray())));
            }
            catch (Exception) { return null; }

            if (!full.StartsWith(root, StringComparison.OrdinalIgnoreCase)) return null;
            if (string.IsNullOrEmpty(Path.GetFileName(full))) return null;
            return full;
        }

        private static string TargetFromMatch(string inner)
        {
            string target = (inner ?? string.Empty).Trim();
            int pipe = target.IndexOf('|');
            if (pipe >= 0) target = target.Substring(0, pipe).Trim();
            int hash = target.IndexOf('#');
            if (hash >= 0) target = target.Substring(0, hash).Trim();
            return target;
        }

        private static string SnippetAround(string text, int index, int length)
        {
            int start = text.LastIndexOf('\n', Math.Max(0, index - 1));
            start = start < 0 ? 0 : start + 1;
            int end = text.IndexOf('\n', Math.Min(text.Length, index + length));
            if (end < 0) end = text.Length;

            string line = text.Substring(start, Math.Max(0, end - start))
                .Replace('\t', ' ')
                .Trim();
            if (line.Length > 160) line = line.Substring(0, 159) + "…";
            return line;
        }

        private static bool IsReservedName(string name)
        {
            string stem = Path.GetFileNameWithoutExtension(name).ToUpperInvariant();
            switch (stem)
            {
                case "CON": case "PRN": case "AUX": case "NUL":
                    return true;
            }
            if (stem.Length == 4 && (stem.StartsWith("COM") || stem.StartsWith("LPT")))
            {
                char n = stem[3];
                return n >= '1' && n <= '9';
            }
            return false;
        }

        private static IEnumerable<string> EnumerateMarkdownFiles(string root, int maxFiles)
        {
            var stack = new Stack<KeyValuePair<string, int>>();
            stack.Push(new KeyValuePair<string, int>(root, 0));
            int found = 0;

            while (stack.Count > 0)
            {
                var current = stack.Pop();
                string dir = current.Key;
                int depth = current.Value;

                string[] files;
                try { files = Directory.GetFiles(dir); }
                catch (Exception) { continue; }

                foreach (string file in files)
                {
                    if (!DocumentExtensions.Contains(Path.GetExtension(file) ?? string.Empty)) continue;
                    yield return file;
                    if (++found >= maxFiles) yield break;
                }

                if (depth >= MaxScanDepth) continue;

                string[] dirs;
                try { dirs = Directory.GetDirectories(dir); }
                catch (Exception) { continue; }

                foreach (string child in dirs)
                {
                    string name = Path.GetFileName(child);
                    if (SkipDirectories.Contains(name)) continue;
                    try
                    {
                        var info = new DirectoryInfo(child);
                        if ((info.Attributes & FileAttributes.ReparsePoint) != 0) continue;
                    }
                    catch (Exception) { continue; }
                    stack.Push(new KeyValuePair<string, int>(child, depth + 1));
                }
            }
        }
    }
}
