using System;
using System.Collections.Generic;
using System.IO;
using System.Text.RegularExpressions;

namespace MdViewer.Core
{
    /// <summary>
    /// 附件生命周期管理（借鉴 VNote 思路，原创实现）：
    /// 管理 &lt;文档名&gt;.assets\ 目录内的受管图片引用分析，保存删除链接时自动移入回收站，
    /// 严禁静默永久删除，且保护被同目录其他 Markdown 文档共同引用的图片。
    /// </summary>
    public static class AttachmentLifecycle
    {
        private static readonly Regex FenceLineRegex = new Regex(@"^\s{0,3}(?:>\s*)*(`{3,}|~{3,})(.*)$", RegexOptions.Compiled);
        private static readonly Regex InlineCodeRegex = new Regex(@"`[^`\r\n]*`", RegexOptions.Compiled);

        // 支持 ![alt](<path>) 与 ![alt](path "title")
        private static readonly Regex MdImageRegex = new Regex(
            @"!\[[^\]]*\]\(\s*(?:<([^>\r\n]+)>|([^)\s\r\n]+))(?:\s+""[^""]*"")?\s*\)",
            RegexOptions.Compiled);

        private static readonly Regex HtmlImgSrcRegex = new Regex(
            @"<img\b[^>]*\bsrc\s*=\s*(?:""([^""]*)""|'([^']*)')",
            RegexOptions.IgnoreCase | RegexOptions.Compiled);

        private static readonly string[] SiblingExtensions = { ".md", ".markdown", ".mdown" };

        /// <summary>返回指定文档对应的受管附件目录路径（&lt;文档名&gt;.assets）。</summary>
        public static string ManagedAssetsDirFor(string docPath)
        {
            if (string.IsNullOrWhiteSpace(docPath)) return null;
            string fullDoc;
            try { fullDoc = Path.GetFullPath(docPath); }
            catch (Exception) { return null; }

            string parent = Path.GetDirectoryName(fullDoc);
            if (string.IsNullOrEmpty(parent)) return null;

            string folder = ImageStore.FolderNameOf(fullDoc);
            return Path.GetFullPath(Path.Combine(parent, folder + ".assets"));
        }

        /// <summary>提取 Markdown 正文中指向当前文档受管附件目录的图片绝对路径集合（跳过代码块与行内代码）。</summary>
        public static HashSet<string> ExtractManagedAssetRefs(string markdown, string docPath)
        {
            var result = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            if (string.IsNullOrEmpty(markdown) || string.IsNullOrWhiteSpace(docPath)) return result;

            string fullDoc;
            string parentDir;
            string assetsDir;
            try
            {
                fullDoc = Path.GetFullPath(docPath);
                parentDir = Path.GetDirectoryName(fullDoc);
                assetsDir = ManagedAssetsDirFor(fullDoc);
            }
            catch (Exception)
            {
                return result;
            }
            if (string.IsNullOrEmpty(parentDir) || string.IsNullOrEmpty(assetsDir)) return result;

            foreach (string rawTarget in EnumerateImageTargets(markdown))
            {
                string resolved = ResolveUnderManagedDir(rawTarget, parentDir, assetsDir);
                if (resolved != null) result.Add(resolved);
            }
            return result;
        }

        /// <summary>找出在旧正文中引用、在新正文中被移除、磁盘存在且未被同目录其他文档引用的受管图片。</summary>
        public static List<string> FindRemovedAssets(
            string previousMarkdown,
            string currentMarkdown,
            string docPath,
            IEnumerable<string> siblingMarkdownPaths = null)
        {
            var removed = new List<string>();
            string assetsDir = ManagedAssetsDirFor(docPath);
            if (string.IsNullOrEmpty(assetsDir) || !Directory.Exists(assetsDir)) return removed;

            HashSet<string> prevRefs = ExtractManagedAssetRefs(previousMarkdown, docPath);
            if (prevRefs.Count == 0) return removed;

            HashSet<string> currRefs = ExtractManagedAssetRefs(currentMarkdown, docPath);
            HashSet<string> siblingRefs = null;

            foreach (string path in prevRefs)
            {
                if (currRefs.Contains(path)) continue;
                if (!File.Exists(path)) continue;
                if (!ImageStore.IsSafeImageExtension(Path.GetExtension(path))) continue;
                if (!ImagePathResolver.IsUnderRoot(path, assetsDir)) continue;

                if (siblingRefs == null)
                    siblingRefs = CollectSiblingRefs(docPath, assetsDir, siblingMarkdownPaths);

                if (!siblingRefs.Contains(path))
                    removed.Add(path);
            }

            removed.Sort(StringComparer.OrdinalIgnoreCase);
            return removed;
        }

        /// <summary>找出受管附件目录中未被当前文档及同目录其他文档引用的所有孤儿图片。</summary>
        public static List<string> FindOrphanedAssets(
            string currentMarkdown,
            string docPath,
            IEnumerable<string> siblingMarkdownPaths = null)
        {
            var orphans = new List<string>();
            string assetsDir = ManagedAssetsDirFor(docPath);
            if (string.IsNullOrEmpty(assetsDir) || !Directory.Exists(assetsDir)) return orphans;

            HashSet<string> currRefs = ExtractManagedAssetRefs(currentMarkdown, docPath);
            HashSet<string> siblingRefs = CollectSiblingRefs(docPath, assetsDir, siblingMarkdownPaths);

            try
            {
                foreach (string file in Directory.GetFiles(assetsDir))
                {
                    string full = Path.GetFullPath(file);
                    if (!ImagePathResolver.IsUnderRoot(full, assetsDir)) continue;
                    if (!ImageStore.IsSafeImageExtension(Path.GetExtension(full))) continue;
                    if (currRefs.Contains(full) || siblingRefs.Contains(full)) continue;
                    orphans.Add(full);
                }
            }
            catch (Exception) { }

            orphans.Sort(StringComparer.OrdinalIgnoreCase);
            return orphans;
        }

        /// <summary>判定整个受管附件目录是否仅被指定文档引用（删除文档时用于决定是否一并回收）。</summary>
        public static bool CanRecycleEntireAssetsDir(string docPath, IEnumerable<string> siblingMarkdownPaths = null)
        {
            string assetsDir = ManagedAssetsDirFor(docPath);
            if (string.IsNullOrEmpty(assetsDir) || !Directory.Exists(assetsDir)) return false;

            HashSet<string> siblingRefs = CollectSiblingRefs(docPath, assetsDir, siblingMarkdownPaths);
            return siblingRefs.Count == 0;
        }

        /// <summary>
        /// 严格校验路径位于受管附件目录内且为安全图片扩展名后，移入 Windows 回收站。
        /// 若回收后目录为空则移除空目录。
        /// </summary>
        public static void RecycleAssets(
            IEnumerable<string> assetPaths,
            string docPath,
            out List<string> recycled,
            out List<string> errors)
        {
            recycled = new List<string>();
            errors = new List<string>();

            string assetsDir = ManagedAssetsDirFor(docPath);
            if (string.IsNullOrEmpty(assetsDir) || assetPaths == null) return;

            foreach (string candidate in assetPaths)
            {
                if (string.IsNullOrWhiteSpace(candidate)) continue;
                string full;
                try { full = Path.GetFullPath(candidate); }
                catch (Exception ex)
                {
                    errors.Add(candidate + ": " + ex.Message);
                    continue;
                }

                if (!ImagePathResolver.IsUnderRoot(full, assetsDir))
                {
                    errors.Add(Path.GetFileName(full) + ": 不在受管附件目录内，已拒绝");
                    continue;
                }

                if (!ImageStore.IsSafeImageExtension(Path.GetExtension(full)))
                {
                    errors.Add(Path.GetFileName(full) + ": 非受管图片格式，已跳过");
                    continue;
                }

                if (!File.Exists(full)) continue;

                if (RecycleBin.MoveToRecycleBin(full, out string err))
                    recycled.Add(full);
                else
                    errors.Add(Path.GetFileName(full) + ": " + (err ?? "移入回收站失败"));
            }

            TryDeleteIfEmpty(assetsDir);
        }

        public static List<string> EnumerateSiblingMarkdownFiles(string docPath)
        {
            var siblings = new List<string>();
            if (string.IsNullOrWhiteSpace(docPath)) return siblings;
            try
            {
                string fullDoc = Path.GetFullPath(docPath);
                string parent = Path.GetDirectoryName(fullDoc);
                if (string.IsNullOrEmpty(parent) || !Directory.Exists(parent)) return siblings;

                foreach (string file in Directory.GetFiles(parent))
                {
                    string ext = Path.GetExtension(file);
                    if (Array.IndexOf(SiblingExtensions, ext?.ToLowerInvariant() ?? string.Empty) < 0)
                        continue;
                    if (NoteStore.SamePath(file, fullDoc)) continue;
                    siblings.Add(file);
                }
            }
            catch (Exception) { }
            return siblings;
        }

        private static HashSet<string> CollectSiblingRefs(
            string docPath,
            string assetsDir,
            IEnumerable<string> siblingMarkdownPaths)
        {
            var refs = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            string fullDoc;
            string parentDir;
            try
            {
                fullDoc = Path.GetFullPath(docPath);
                parentDir = Path.GetDirectoryName(fullDoc);
            }
            catch (Exception)
            {
                return refs;
            }
            if (string.IsNullOrEmpty(parentDir)) return refs;

            IEnumerable<string> list = siblingMarkdownPaths ?? EnumerateSiblingMarkdownFiles(fullDoc);
            foreach (string sibling in list)
            {
                if (string.IsNullOrWhiteSpace(sibling) || NoteStore.SamePath(sibling, fullDoc)) continue;
                try
                {
                    if (!File.Exists(sibling)) continue;
                    string siblingDir = Path.GetDirectoryName(Path.GetFullPath(sibling)) ?? parentDir;
                    string content = TextLoader.ReadAllText(sibling);
                    foreach (string rawTarget in EnumerateImageTargets(content))
                    {
                        string resolved = ResolveUnderManagedDir(rawTarget, siblingDir, assetsDir);
                        if (resolved != null) refs.Add(resolved);
                    }
                }
                catch (Exception) { }
            }
            return refs;
        }

        private static IEnumerable<string> EnumerateImageTargets(string markdown)
        {
            if (string.IsNullOrEmpty(markdown)) yield break;
            string normalized = markdown.Replace("\r\n", "\n").Replace('\r', '\n');
            string[] lines = normalized.Split('\n');
            char fenceChar = '\0';
            int fenceLen = 0;

            for (int i = 0; i < lines.Length; i++)
            {
                string line = lines[i];
                if (line.IndexOf('`') >= 0 || line.IndexOf('~') >= 0)
                {
                    Match fm = FenceLineRegex.Match(line);
                    if (fm.Success)
                    {
                        string marker = fm.Groups[1].Value;
                        string info = fm.Groups[2].Value;
                        if (fenceChar == '\0')
                        {
                            if (marker[0] != '`' || info.IndexOf('`') < 0)
                            {
                                fenceChar = marker[0];
                                fenceLen = marker.Length;
                                continue;
                            }
                        }
                        else if (marker[0] == fenceChar && marker.Length >= fenceLen && string.IsNullOrWhiteSpace(info))
                        {
                            fenceChar = '\0';
                            fenceLen = 0;
                            continue;
                        }
                    }
                }

                if (fenceChar != '\0') continue;

                string scrubbed = line.IndexOf('`') >= 0 ? InlineCodeRegex.Replace(line, " ") : line;

                if (scrubbed.IndexOf("![", StringComparison.Ordinal) >= 0)
                {
                    foreach (Match m in MdImageRegex.Matches(scrubbed))
                    {
                        string val = m.Groups[1].Success ? m.Groups[1].Value : m.Groups[2].Value;
                        if (!string.IsNullOrWhiteSpace(val)) yield return val;
                    }
                }

                if (scrubbed.IndexOf("<img", StringComparison.OrdinalIgnoreCase) >= 0)
                {
                    foreach (Match m in HtmlImgSrcRegex.Matches(scrubbed))
                    {
                        string val = m.Groups[1].Success ? m.Groups[1].Value : m.Groups[2].Value;
                        if (!string.IsNullOrWhiteSpace(val)) yield return val;
                    }
                }
            }
        }

        private static string ResolveUnderManagedDir(string rawTarget, string baseDir, string managedAssetsDir)
        {
            if (string.IsNullOrWhiteSpace(rawTarget)) return null;
            string text = rawTarget.Trim();
            int cut = text.IndexOfAny(new[] { '?', '#' });
            if (cut >= 0) text = text.Substring(0, cut);
            if (text.Length == 0) return null;
            if (ImagePathResolver.IsRemote(text) || text.StartsWith("/", StringComparison.Ordinal)) return null;

            if (text.IndexOf('%') >= 0)
            {
                try { text = Uri.UnescapeDataString(text); }
                catch (UriFormatException) { }
            }

            text = text.Replace('/', '\\');
            if (text.StartsWith(".\\", StringComparison.Ordinal)) text = text.Substring(2);
            if (Path.IsPathRooted(text) || SafeLocalPath.LooksLikeUncOrDevice(text)) return null;

            string full;
            try { full = Path.GetFullPath(Path.Combine(baseDir, text)); }
            catch (Exception) { return null; }

            return ImagePathResolver.IsUnderRoot(full, managedAssetsDir) ? full : null;
        }

        private static void TryDeleteIfEmpty(string dir)
        {
            try
            {
                if (!Directory.Exists(dir)) return;
                if (Directory.GetFileSystemEntries(dir).Length == 0)
                    Directory.Delete(dir, false);
            }
            catch (Exception) { }
        }
    }
}
