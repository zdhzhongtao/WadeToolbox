using System;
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
    /// 只做本地路径匹配，不建索引库；扫描范围默认是当前目录或用户设置的书库根目录。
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

        /// <summary>
        /// 把 [[目标]] 解析成实际文件。支持省略扩展名、相对子目录、#锚点。
        /// 找不到返回 null。
        /// </summary>
        public static string ResolveTarget(string baseDir, string target)
        {
            if (string.IsNullOrWhiteSpace(baseDir) || string.IsNullOrWhiteSpace(target)) return null;

            string cleaned = target.Trim();
            int hash = cleaned.IndexOf('#');
            if (hash >= 0) cleaned = cleaned.Substring(0, hash).Trim();
            if (cleaned.Length == 0) return null;

            cleaned = cleaned.Replace('/', '\\');
            string candidate;
            try { candidate = Path.GetFullPath(Path.Combine(baseDir, cleaned)); }
            catch (Exception) { return null; }

            if (File.Exists(candidate)) return candidate;
            if (string.IsNullOrEmpty(Path.GetExtension(candidate)))
            {
                foreach (string ext in DocumentExtensions)
                {
                    string withExt = candidate + ext;
                    if (File.Exists(withExt)) return withExt;
                }
            }
            return null;
        }

        /// <summary>扫描目录找引用当前文档的 Markdown 文件。</summary>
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

                string text;
                try
                {
                    var info = new FileInfo(file);
                    if (info.Length > MaxScanFileBytes) continue;
                    text = TextLoader.ReadAllText(file);
                }
                catch (Exception) { continue; }

                // 绝大多数普通 Markdown 不含 [[双链]]，先用 IndexOf 短路跳过正则匹配
                if (text.IndexOf("[[", StringComparison.Ordinal) < 0) continue;

                Match match = WikiPattern.Match(text);
                while (match.Success)
                {
                    string target = TargetFromMatch(match.Groups[1].Value);
                    if (target.Length > 0)
                    {
                        string resolved = ResolveTarget(Path.GetDirectoryName(file) ?? root, target);
                        bool referencesCurrent = resolved != null
                            ? NoteStore.SamePath(resolved, currentFull)
                            : string.Equals(Path.GetFileNameWithoutExtension(target), currentStem,
                                StringComparison.OrdinalIgnoreCase);

                        if (referencesCurrent)
                        {
                            result.Add(new Backlink
                            {
                                Path = Path.GetFullPath(file),
                                Title = Path.GetFileNameWithoutExtension(file),
                                RelativePath = Path.GetRelativePath(root, file).Replace('\\', '/'),
                                Snippet = SnippetAround(text, match.Index, match.Length)
                            });
                            break;
                        }
                    }
                    match = match.NextMatch();
                }
            }

            result.Sort((a, b) => string.Compare(a.RelativePath, b.RelativePath, StringComparison.OrdinalIgnoreCase));
            if (result.Count > MaxBacklinks) result.RemoveRange(MaxBacklinks, result.Count - MaxBacklinks);
            return result;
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
