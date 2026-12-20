using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.IO.Compression;
using System.Text;
using System.Text.RegularExpressions;
using System.Xml;
using System.Xml.Linq;

namespace MdViewer.Core
{
    /// <summary>一本已解析完的 EPUB：正文已经拼成一段 html，目录也整理好了。</summary>
    public sealed class EpubDocument
    {
        public string Title { get; set; } = string.Empty;
        public string Author { get; set; } = string.Empty;
        public string Language { get; set; } = string.Empty;
        public string Publisher { get; set; } = string.Empty;
        public string Date { get; set; } = string.Empty;
        public string Description { get; set; } = string.Empty;

        /// <summary>封面图的可加载地址（由 contentOrigin 虚拟域名拼出；没有封面就是空串）。</summary>
        public string CoverUrl { get; set; } = string.Empty;

        /// <summary>整本书的正文 html（每章一个 &lt;section id="cN"&gt;）。</summary>
        public string BodyHtml { get; set; } = string.Empty;

        public List<TocItem> Toc { get; set; } = new List<TocItem>();

        /// <summary>解压出来的资源目录，图片从这里加载。</summary>
        public string RootDir { get; set; } = string.Empty;

        public int ChapterCount { get; set; }

        /// <summary>解析失败被跳过的章节数（格式有问题的书会有）。</summary>
        public int SkippedChapters { get; set; }
    }

    /// <summary>
    /// 极简 EPUB 2/3 阅读支持：解压 → 读 OPF → 按 spine 顺序把每章 body 抠出来 → 拼成一整页。
    ///
    /// 为什么不保留书里的 CSS：绝大多数 epub 是给 6 寸电子墨水屏做的，字体、行高、缩进
    /// 全是死值，套到桌面窗口里往往更难读。统一用本站的排版规则，观感和 md 保持一致。
    /// 代价是出版社的花哨版式会丢，这是有意的取舍。
    /// </summary>
    public static class EpubReader
    {
        static EpubReader()
        {
            Encoding.RegisterProvider(CodePagesEncodingProvider.Instance);
        }

        /// <summary>单个条目上限，防止一个塞满料的 zip 把内存吃穿。</summary>
        private const long MaxEntryBytes = 96L * 1024 * 1024;

        /// <summary>解压后的总量上限。</summary>
        private const long MaxTotalBytes = 512L * 1024 * 1024;

        private const string CompleteMarker = ".epub-complete";

        private static readonly Regex BodyBlock = new Regex(
            @"<body\b[^>]*>(.*)</body\s*>",
            RegexOptions.IgnoreCase | RegexOptions.Singleline | RegexOptions.Compiled);

        private static readonly Regex HeadBlock = new Regex(
            @"<head\b[^>]*>.*?</head\s*>",
            RegexOptions.IgnoreCase | RegexOptions.Singleline | RegexOptions.Compiled);

        private static readonly Regex StyleBlock = new Regex(
            @"<(style|title)\b[^>]*>.*?</\1\s*>",
            RegexOptions.IgnoreCase | RegexOptions.Singleline | RegexOptions.Compiled);

        private static readonly Regex StyleOpenOnly = new Regex(
            @"</?(style|title)\b[^>]*>",
            RegexOptions.IgnoreCase | RegexOptions.Compiled);

        private static readonly Regex HeadVoid = new Regex(
            @"<(link|base|meta)\b[^>]*/?>",
            RegexOptions.IgnoreCase | RegexOptions.Compiled);

        private static readonly Regex AnyTag = new Regex(
            @"<[a-zA-Z][^>""']*(?:""[^""]*""|'[^']*'|[^""'>])*>",
            RegexOptions.Compiled);

        private static readonly Regex UrlAttribute = new Regex(
            @"(?<![\w:-])(src|href|xlink:href|poster)\s*=\s*(?:""([^""]*)""|'([^']*)')",
            RegexOptions.IgnoreCase | RegexOptions.Compiled);

        private static readonly Regex IdAttribute = new Regex(
            @"(?<![\w:-])id\s*=\s*(?:""([^""]*)""|'([^']*)')",
            RegexOptions.IgnoreCase | RegexOptions.Compiled);

        private static readonly Regex NameAttribute = new Regex(
            @"(?<![\w:-])name\s*=\s*(?:""([^""]*)""|'([^']*)')",
            RegexOptions.IgnoreCase | RegexOptions.Compiled);

        private static readonly Regex SniffEncodingRegex = new Regex(
            @"(?:encoding|charset)\s*=\s*[""']?([A-Za-z0-9._-]+)",
            RegexOptions.IgnoreCase | RegexOptions.Compiled);

        private static readonly Regex HasHeading = new Regex(
            @"<h[1-3]\b", RegexOptions.IgnoreCase | RegexOptions.Compiled);

        private sealed class ManifestItem
        {
            public string Id { get; set; }
            public string Href { get; set; }
            public string MediaType { get; set; }
            public string Properties { get; set; }

            /// <summary>相对 zip 根的路径（已规范化）。</summary>
            public string ZipPath { get; set; }
        }

        private sealed class TocLink
        {
            public string Text { get; set; }
            public string Href { get; set; }
            public int Level { get; set; }
        }

        public static bool IsEpubFile(string path)
        {
            if (string.IsNullOrWhiteSpace(path)) return false;
            string ext = Path.GetExtension(path) ?? string.Empty;
            return ext.Equals(".epub", StringComparison.OrdinalIgnoreCase);
        }

        /// <summary>
        /// 解析一本 epub。资源解压到 <paramref name="extractDir"/>，
        /// 正文里的图片写成 <paramref name="contentOrigin"/> 开头的绝对地址
        /// （主程序会给这个域名做本地目录映射）。
        ///
        /// <paramref name="reuseExtracted"/> 为 true 且目录里已经有东西时跳过解压，
        /// 用于同一本书反复打开（切主题、刷新）不重复解压。
        /// </summary>
        public static EpubDocument Open(string epubPath, string extractDir, string contentOrigin,
            bool reuseExtracted = false)
        {
            if (!File.Exists(epubPath))
                throw new FriendlyException("找不到这个 EPUB：" + epubPath);

            string root = Path.GetFullPath(extractDir);
            Directory.CreateDirectory(root);

            bool alreadyThere = reuseExtracted && HasContent(root);
            if (!alreadyThere)
            {
                ClearDirectory(root);
            }

            using (var stream = new FileStream(epubPath, FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
            using (var zip = new ZipArchive(stream, ZipArchiveMode.Read))
            {
                var entries = IndexEntries(zip);
                if (!alreadyThere) ExtractAll(entries, root);

                string opfPath = FindPackagePath(entries);
                if (opfPath == null)
                    throw new FriendlyException("这个 EPUB 结构不完整：找不到 container.xml 或 .opf 文件。");

                XDocument opf = LoadXml(ReadEntry(entries, opfPath));
                string opfDir = DirOf(opfPath);

                var document = new EpubDocument { RootDir = root };
                ReadMetadata(opf, document);

                var manifest = ReadManifest(opf, opfDir);
                document.CoverUrl = FindCoverUrl(opf, manifest, contentOrigin);
                var spine = ReadSpine(opf, manifest);
                if (spine.Count == 0)
                    throw new FriendlyException("这个 EPUB 没有可读的章节（spine 是空的）。");

                var chapterOfFile = new Dictionary<string, int>(StringComparer.OrdinalIgnoreCase);
                for (int i = 0; i < spine.Count; i++) chapterOfFile[spine[i].ZipPath] = i + 1;

                var links = ReadToc(opf, opfDir, entries, manifest, opfPath);

                // O(1) 章节标题查找，替代每章线性遍历整个目录
                var titleMap = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
                foreach (var link in links)
                {
                    if (string.IsNullOrWhiteSpace(link.Text)) continue;
                    string file = link.Href ?? string.Empty;
                    int hash = file.IndexOf('#');
                    if (hash >= 0) file = file.Substring(0, hash);
                    if (file.Length > 0 && !titleMap.ContainsKey(file)) titleMap[file] = link.Text;
                }

                var renderedChapters = new List<KeyValuePair<int, string>>(spine.Count);
                var chapterBodies = new List<string>(spine.Count);
                var activeChapterOfFile = new Dictionary<string, int>(StringComparer.OrdinalIgnoreCase);
                var titleByNumber = new Dictionary<int, string>();

                for (int i = 0; i < spine.Count; i++)
                {
                    ManifestItem item = spine[i];
                    int number = i + 1;
                    string title;
                    if (!titleMap.TryGetValue(item.ZipPath, out title)) title = "第 " + number + " 章";

                    string html;
                    try
                    {
                        html = ChapterHtml(entries, item.ZipPath, number, chapterOfFile, contentOrigin);
                    }
                    catch (Exception)
                    {
                        document.SkippedChapters++;
                        continue;
                    }

                    if (string.IsNullOrWhiteSpace(html)) continue;

                    chapterBodies.Add(html);
                    renderedChapters.Add(new KeyValuePair<int, string>(number, title));
                    activeChapterOfFile[item.ZipPath] = number;
                    titleByNumber[number] = title;
                }

                // 章节正文先收集齐再拼：这样每章底部才能知道「上一章 / 下一章」的真实编号
                // （中间有坏章被跳过时也不会链到不存在的锚点）。
                var body = new StringBuilder(64 * 1024);
                for (int i = 0; i < renderedChapters.Count; i++)
                {
                    int number = renderedChapters[i].Key;
                    string title = renderedChapters[i].Value;
                    string html = chapterBodies[i];

                    body.Append("<section class=\"epub-chapter\" id=\"c").Append(number).Append("\">\r\n");
                    if (!HasHeading.IsMatch(html))
                        body.Append("<h2 class=\"epub-chapter-title\">").Append(WebUtilityEncode(title)).Append("</h2>\r\n");
                    body.Append(html).Append("\r\n");

                    body.Append("<nav class=\"epub-chapter-nav\" aria-label=\"章节导航\">");
                    if (i > 0)
                        body.Append("<a class=\"epub-nav-prev\" href=\"#c").Append(renderedChapters[i - 1].Key).Append("\">← 上一章</a>");
                    else
                        body.Append("<span class=\"epub-nav-disabled\">← 上一章</span>");
                    if (i < renderedChapters.Count - 1)
                        body.Append("<a class=\"epub-nav-next\" href=\"#c").Append(renderedChapters[i + 1].Key).Append("\">下一章 →</a>");
                    else
                        body.Append("<span class=\"epub-nav-disabled\">下一章 →</span>");
                    body.Append("</nav>\r\n</section>\r\n");
                }

                document.BodyHtml = body.ToString();
                document.ChapterCount = renderedChapters.Count;
                document.Toc = BuildToc(links, activeChapterOfFile, renderedChapters, titleByNumber);

                if (document.ChapterCount == 0)
                    throw new FriendlyException("这个 EPUB 的章节都读不出内容，可能用了不支持的排版格式。");

                return document;
            }
        }

        /// <summary>EPUB 扉页：封面 + 书名 / 作者 / 出版信息。纯静态 HTML，由调用方拼到正文最前面。</summary>
        public static string BuildHero(EpubDocument doc)
        {
            if (doc == null) return string.Empty;

            var sb = new StringBuilder(256);
            sb.Append("<header class=\"epub-hero\">");
            if (!string.IsNullOrWhiteSpace(doc.CoverUrl))
            {
                sb.Append("<img class=\"epub-cover\" src=\"").Append(WebUtilityEncode(doc.CoverUrl))
                  .Append("\" alt=\"").Append(WebUtilityEncode(doc.Title + " 封面")).Append("\" loading=\"lazy\" />");
            }

            sb.Append("<div class=\"epub-hero-text\">");
            sb.Append("<div class=\"epub-hero-title\">")
              .Append(WebUtilityEncode(string.IsNullOrWhiteSpace(doc.Title) ? "未命名书籍" : doc.Title))
              .Append("</div>");

            if (!string.IsNullOrWhiteSpace(doc.Author))
                sb.Append("<div class=\"epub-hero-author\">").Append(WebUtilityEncode(doc.Author)).Append("</div>");

            var meta = new List<string>();
            if (!string.IsNullOrWhiteSpace(doc.Publisher)) meta.Add(doc.Publisher);
            if (!string.IsNullOrWhiteSpace(doc.Date)) meta.Add(doc.Date);
            if (!string.IsNullOrWhiteSpace(doc.Language)) meta.Add(doc.Language);
            if (doc.ChapterCount > 0) meta.Add(doc.ChapterCount + " 章");
            if (meta.Count > 0)
                sb.Append("<div class=\"epub-hero-meta\">").Append(WebUtilityEncode(string.Join(" · ", meta.ToArray()))).Append("</div>");

            if (!string.IsNullOrWhiteSpace(doc.Description))
                sb.Append("<div class=\"epub-hero-desc\">").Append(WebUtilityEncode(doc.Description)).Append("</div>");

            sb.Append("</div></header>");
            return sb.ToString();
        }

        // ───────────────────────── zip ─────────────────────────

        private static Dictionary<string, ZipArchiveEntry> IndexEntries(ZipArchive zip)
        {
            var map = new Dictionary<string, ZipArchiveEntry>(StringComparer.OrdinalIgnoreCase);
            foreach (var entry in zip.Entries)
            {
                string raw = (entry.FullName ?? string.Empty).Replace('\\', '/').TrimStart('/');
                if (raw.Length == 0 || raw.EndsWith("/", StringComparison.Ordinal)) continue;
                string name = NormalizeZipPath(raw);
                if (name.Length == 0) continue;
                if (!map.ContainsKey(name)) map[name] = entry;
            }
            return map;
        }

        private static bool NeedsDiskExtraction(string zipPath)
        {
            string ext = Path.GetExtension(zipPath) ?? string.Empty;
            switch (ext.ToLowerInvariant())
            {
                case ".xhtml":
                case ".html":
                case ".htm":
                case ".opf":
                case ".ncx":
                case ".xml":
                    return false;
                default:
                    return true;
            }
        }

        private static void ExtractAll(Dictionary<string, ZipArchiveEntry> entries, string root)
        {
            long total = 0;
            string prefix = root.EndsWith(Path.DirectorySeparatorChar.ToString(), StringComparison.Ordinal)
                ? root
                : root + Path.DirectorySeparatorChar;
            var buffer = new byte[64 * 1024];

            foreach (var pair in entries)
            {
                // 章节与清单直接从 ZIP 流读，只把图片/字体/媒体等资源落盘供虚拟域名访问
                if (!NeedsDiskExtraction(pair.Key)) continue;

                var entry = pair.Value;
                if (entry.Length > MaxEntryBytes) continue;

                string target;
                try { target = Path.GetFullPath(Path.Combine(root, pair.Key.Replace('/', Path.DirectorySeparatorChar))); }
                catch (Exception) { continue; }

                // 防止 ../../ 把文件写到缓存目录外面
                if (!target.StartsWith(prefix, StringComparison.OrdinalIgnoreCase)) continue;
                if (total >= MaxTotalBytes) break;

                string dir = Path.GetDirectoryName(target);
                if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);

                bool exceeded = false;
                try
                {
                    using (var input = entry.Open())
                    using (var output = new FileStream(target, FileMode.Create, FileAccess.Write, FileShare.None))
                    {
                        long written = 0;
                        int read;
                        while ((read = input.Read(buffer, 0, buffer.Length)) > 0)
                        {
                            written += read;
                            total += read;
                            if (written > MaxEntryBytes || total > MaxTotalBytes)
                            {
                                exceeded = true;
                                break;
                            }
                            output.Write(buffer, 0, read);
                        }
                    }
                    if (exceeded)
                    {
                        try { File.Delete(target); } catch (Exception) { }
                        if (total > MaxTotalBytes) break;
                    }
                }
                catch (Exception)
                {
                    try { if (File.Exists(target)) File.Delete(target); } catch (Exception) { }
                }
            }

            try { File.WriteAllText(Path.Combine(root, CompleteMarker), "1"); }
            catch (Exception) { }
        }

        private static void ClearDirectory(string dir)
        {
            try
            {
                foreach (var file in Directory.GetFiles(dir)) File.Delete(file);
                foreach (var sub in Directory.GetDirectories(dir)) Directory.Delete(sub, true);
            }
            catch (Exception)
            {
                // 清不掉就算了，文件会被同名覆盖
            }
        }

        private static bool HasContent(string dir)
        {
            try
            {
                return File.Exists(Path.Combine(dir, CompleteMarker));
            }
            catch (Exception)
            {
                return false;
            }
        }

        private static string FindPackagePath(Dictionary<string, ZipArchiveEntry> entries)
        {
            ZipArchiveEntry container;
            if (entries.TryGetValue("META-INF/container.xml", out container))
            {
                try
                {
                    XDocument doc = LoadXml(ReadEntryBytes(container));
                    foreach (var element in doc.Descendants())
                    {
                        if (!string.Equals(element.Name.LocalName, "rootfile", StringComparison.OrdinalIgnoreCase)) continue;
                        var attribute = element.Attribute("full-path");
                        if (attribute != null && !string.IsNullOrWhiteSpace(attribute.Value))
                            return NormalizeZipPath(attribute.Value);
                    }
                }
                catch (Exception)
                {
                    // 落到下面的兜底逻辑
                }
            }

            foreach (var pair in entries)
            {
                if (pair.Key.EndsWith(".opf", StringComparison.OrdinalIgnoreCase)) return pair.Key;
            }
            return null;
        }

        private static byte[] ReadEntryBytes(ZipArchiveEntry entry)
        {
            // 流式边解压边计数：伪造 ZIP 头声称只有几 KB 的 Zip 炸弹也能在越过上限的瞬间立刻终止。
            if (entry.Length > MaxEntryBytes)
                throw new FriendlyException("EPUB 里有单个文件过大（" + (entry.Length / 1024 / 1024) + "MB），已跳过。");

            int initialCap = entry.Length > 0 && entry.Length < 4 * 1024 * 1024 ? (int)entry.Length : 16 * 1024;
            using (var input = entry.Open())
            using (var memory = new MemoryStream(initialCap))
            {
                var buffer = new byte[64 * 1024];
                long total = 0;
                int read;
                while ((read = input.Read(buffer, 0, buffer.Length)) > 0)
                {
                    total += read;
                    if (total > MaxEntryBytes)
                        throw new FriendlyException("EPUB 里有单个文件过大，已跳过。");
                    memory.Write(buffer, 0, read);
                }
                return memory.ToArray();
            }
        }

        private static byte[] ReadEntry(Dictionary<string, ZipArchiveEntry> entries, string path)
        {
            ZipArchiveEntry entry;
            if (!entries.TryGetValue(path, out entry))
                throw new FriendlyException("EPUB 里缺少文件：" + path);
            return ReadEntryBytes(entry);
        }

        private static XDocument LoadXml(byte[] bytes)
        {
            var settings = new XmlReaderSettings
            {
                DtdProcessing = DtdProcessing.Ignore,
                XmlResolver = null,
                IgnoreWhitespace = false,
                CheckCharacters = false
            };
            using (var memory = new MemoryStream(bytes))
            using (var reader = XmlReader.Create(memory, settings))
                return XDocument.Load(reader, LoadOptions.None);
        }

        // ───────────────────────── OPF ─────────────────────────

        private static void ReadMetadata(XDocument opf, EpubDocument document)
        {
            foreach (var element in opf.Descendants())
            {
                string name = element.Name.LocalName;
                if (string.Equals(name, "title", StringComparison.OrdinalIgnoreCase) && document.Title.Length == 0)
                    document.Title = (element.Value ?? string.Empty).Trim();
                else if (string.Equals(name, "creator", StringComparison.OrdinalIgnoreCase) && document.Author.Length == 0)
                    document.Author = (element.Value ?? string.Empty).Trim();
                else if (string.Equals(name, "language", StringComparison.OrdinalIgnoreCase) && document.Language.Length == 0)
                    document.Language = (element.Value ?? string.Empty).Trim();
                else if (string.Equals(name, "publisher", StringComparison.OrdinalIgnoreCase) && document.Publisher.Length == 0)
                    document.Publisher = (element.Value ?? string.Empty).Trim();
                else if (string.Equals(name, "date", StringComparison.OrdinalIgnoreCase) && document.Date.Length == 0)
                    document.Date = (element.Value ?? string.Empty).Trim();
                else if (string.Equals(name, "description", StringComparison.OrdinalIgnoreCase) && document.Description.Length == 0)
                    document.Description = (element.Value ?? string.Empty).Trim();
            }
        }

        /// <summary>EPUB3 的 properties="cover-image" 与 EPUB2 的 &lt;meta name="cover"&gt; 都支持。</summary>
        private static string FindCoverUrl(XDocument opf, Dictionary<string, ManifestItem> manifest, string contentOrigin)
        {
            if (manifest == null || string.IsNullOrWhiteSpace(contentOrigin)) return string.Empty;

            string coverId = null;
            foreach (var element in opf.Descendants())
            {
                if (!string.Equals(element.Name.LocalName, "meta", StringComparison.OrdinalIgnoreCase)) continue;
                string name = Attribute(element, "name");
                if (string.Equals(name, "cover", StringComparison.OrdinalIgnoreCase))
                {
                    coverId = Attribute(element, "content");
                    if (!string.IsNullOrWhiteSpace(coverId)) break;
                }
            }

            ManifestItem cover;
            if (!string.IsNullOrWhiteSpace(coverId) && manifest.TryGetValue(coverId, out cover) && IsImage(cover))
                return contentOrigin.TrimEnd('/') + "/" + EscapePath(cover.ZipPath);

            foreach (var item in manifest.Values)
            {
                if ((item.Properties ?? string.Empty).IndexOf("cover-image", StringComparison.OrdinalIgnoreCase) >= 0
                    && IsImage(item))
                    return contentOrigin.TrimEnd('/') + "/" + EscapePath(item.ZipPath);
            }
            return string.Empty;
        }

        private static bool IsImage(ManifestItem item)
        {
            if (item == null) return false;
            if ((item.MediaType ?? string.Empty).StartsWith("image/", StringComparison.OrdinalIgnoreCase)) return true;
            string ext = Path.GetExtension(item.ZipPath ?? string.Empty);
            switch ((ext ?? string.Empty).ToLowerInvariant())
            {
                case ".png": case ".jpg": case ".jpeg": case ".gif":
                case ".webp": case ".bmp": case ".svg":
                    return true;
                default:
                    return false;
            }
        }

        private static Dictionary<string, ManifestItem> ReadManifest(XDocument opf, string opfDir)
        {
            var map = new Dictionary<string, ManifestItem>(StringComparer.OrdinalIgnoreCase);
            foreach (var element in opf.Descendants())
            {
                if (!string.Equals(element.Name.LocalName, "item", StringComparison.OrdinalIgnoreCase)) continue;

                string id = Attribute(element, "id");
                string href = Attribute(element, "href");
                if (string.IsNullOrWhiteSpace(id) || string.IsNullOrWhiteSpace(href)) continue;

                string zipPath = NormalizeZipPath(Combine(opfDir, Unescape(href)));
                map[id] = new ManifestItem
                {
                    Id = id,
                    Href = href,
                    MediaType = Attribute(element, "media-type") ?? string.Empty,
                    Properties = Attribute(element, "properties") ?? string.Empty,
                    ZipPath = zipPath
                };
            }
            return map;
        }

        private static List<ManifestItem> ReadSpine(XDocument opf, Dictionary<string, ManifestItem> manifest)
        {
            var list = new List<ManifestItem>();
            foreach (var element in opf.Descendants())
            {
                if (!string.Equals(element.Name.LocalName, "itemref", StringComparison.OrdinalIgnoreCase)) continue;
                string idref = Attribute(element, "idref");
                if (string.IsNullOrWhiteSpace(idref)) continue;

                ManifestItem item;
                if (!manifest.TryGetValue(idref, out item)) continue;
                if (!IsDocument(item)) continue;
                list.Add(item);
            }
            return list;
        }

        private static bool IsDocument(ManifestItem item)
        {
            string type = item.MediaType ?? string.Empty;
            if (type.IndexOf("xhtml", StringComparison.OrdinalIgnoreCase) >= 0) return true;
            if (type.IndexOf("html", StringComparison.OrdinalIgnoreCase) >= 0) return true;
            string path = item.ZipPath ?? string.Empty;
            return path.EndsWith(".xhtml", StringComparison.OrdinalIgnoreCase)
                || path.EndsWith(".html", StringComparison.OrdinalIgnoreCase)
                || path.EndsWith(".htm", StringComparison.OrdinalIgnoreCase);
        }

        // ───────────────────────── 目录 ─────────────────────────

        private static List<TocLink> ReadToc(XDocument opf, string opfDir,
            Dictionary<string, ZipArchiveEntry> entries, Dictionary<string, ManifestItem> manifest, string opfPath)
        {
            // EPUB3：manifest 里 properties 含 nav 的 xhtml
            foreach (var item in manifest.Values)
            {
                if ((item.Properties ?? string.Empty).IndexOf("nav", StringComparison.OrdinalIgnoreCase) < 0) continue;
                var links = ReadNavDocument(entries, item.ZipPath);
                if (links.Count > 0) return links;
            }

            // EPUB2：toc 属性指向 ncx
            string ncxId = Attribute(FindElement(opf, "spine"), "toc");
            ManifestItem ncx = null;
            if (!string.IsNullOrWhiteSpace(ncxId)) manifest.TryGetValue(ncxId, out ncx);
            if (ncx == null)
            {
                foreach (var item in manifest.Values)
                {
                    if ((item.MediaType ?? string.Empty).IndexOf("dtbncx", StringComparison.OrdinalIgnoreCase) >= 0)
                    {
                        ncx = item;
                        break;
                    }
                }
            }
            if (ncx != null)
            {
                var links = ReadNcx(entries, ncx.ZipPath);
                if (links.Count > 0) return links;
            }

            return new List<TocLink>();
        }

        private static List<TocLink> ReadNavDocument(Dictionary<string, ZipArchiveEntry> entries, string path)
        {
            var links = new List<TocLink>();
            if (string.IsNullOrEmpty(path) || !entries.ContainsKey(path)) return links;

            XDocument doc;
            try { doc = LoadXml(ReadEntry(entries, path)); }
            catch (Exception) { return links; }

            XElement nav = null;
            foreach (var element in doc.Descendants())
            {
                if (!string.Equals(element.Name.LocalName, "nav", StringComparison.OrdinalIgnoreCase)) continue;
                string type = Attribute(element, "type") ?? string.Empty;
                if (type.IndexOf("toc", StringComparison.OrdinalIgnoreCase) >= 0) { nav = element; break; }
                if (nav == null) nav = element;
            }
            if (nav == null) return links;

            string baseDir = DirOf(path);
            foreach (var anchor in nav.Descendants())
            {
                if (!string.Equals(anchor.Name.LocalName, "a", StringComparison.OrdinalIgnoreCase)) continue;
                string href = Attribute(anchor, "href");
                if (string.IsNullOrWhiteSpace(href)) continue;

                links.Add(new TocLink
                {
                    Text = Collapse(anchor.Value),
                    Href = ResolveHref(baseDir, href),
                    Level = Math.Max(1, DepthOf(anchor, "ol"))
                });
            }
            return links;
        }

        private static List<TocLink> ReadNcx(Dictionary<string, ZipArchiveEntry> entries, string path)
        {
            var links = new List<TocLink>();
            if (string.IsNullOrEmpty(path) || !entries.ContainsKey(path)) return links;

            XDocument doc;
            try { doc = LoadXml(ReadEntry(entries, path)); }
            catch (Exception) { return links; }

            string baseDir = DirOf(path);
            WalkNavPoints(doc.Root, 1, baseDir, links);
            return links;
        }

        private static void WalkNavPoints(XElement element, int level, string baseDir, List<TocLink> links)
        {
            if (element == null || links.Count > 2000) return;
            foreach (var child in element.Elements())
            {
                if (string.Equals(child.Name.LocalName, "navPoint", StringComparison.OrdinalIgnoreCase))
                {
                    string text = string.Empty;
                    string src = string.Empty;
                    foreach (var node in child.Elements())
                    {
                        string name = node.Name.LocalName;
                        if (string.Equals(name, "navLabel", StringComparison.OrdinalIgnoreCase) && text.Length == 0)
                        {
                            foreach (var labelChild in node.Elements())
                            {
                                if (string.Equals(labelChild.Name.LocalName, "text", StringComparison.OrdinalIgnoreCase))
                                {
                                    text = Collapse(labelChild.Value);
                                    break;
                                }
                            }
                        }
                        else if (string.Equals(name, "content", StringComparison.OrdinalIgnoreCase) && src.Length == 0)
                        {
                            src = Attribute(node, "src") ?? string.Empty;
                        }
                    }

                    if (!string.IsNullOrWhiteSpace(src))
                    {
                        links.Add(new TocLink
                        {
                            Text = text,
                            Href = ResolveHref(baseDir, src),
                            Level = level
                        });
                    }
                    WalkNavPoints(child, level + 1, baseDir, links);
                }
                else
                {
                    WalkNavPoints(child, level, baseDir, links);
                }
            }
        }

        private static List<TocItem> BuildToc(List<TocLink> links, Dictionary<string, int> chapterOfFile,
            List<KeyValuePair<int, string>> renderedChapters, Dictionary<int, string> titleByNumber)
        {
            var toc = new List<TocItem>();
            var seen = new HashSet<string>(StringComparer.Ordinal);
            int firstChapter = renderedChapters.Count > 0 ? renderedChapters[0].Key : 0;

            foreach (var link in links)
            {
                if (string.IsNullOrWhiteSpace(link.Href)) continue;
                string file = link.Href;
                string fragment = string.Empty;
                int hash = file.IndexOf('#');
                if (hash >= 0)
                {
                    fragment = file.Substring(hash + 1);
                    file = file.Substring(0, hash);
                }

                int number;
                if (!chapterOfFile.TryGetValue(file, out number))
                {
                    if (string.IsNullOrEmpty(file)) number = firstChapter;
                    else continue;
                }
                if (number <= 0) continue;

                string id = "c" + number.ToString(CultureInfo.InvariantCulture);
                if (!string.IsNullOrEmpty(fragment)) id += "-" + fragment;
                if (!seen.Add(id)) continue;

                string text = link.Text;
                if (string.IsNullOrWhiteSpace(text)) titleByNumber.TryGetValue(number, out text);

                toc.Add(new TocItem
                {
                    Level = Math.Max(1, link.Level),
                    Text = string.IsNullOrWhiteSpace(text) ? "第 " + number + " 章" : text,
                    Id = id
                });
            }

            if (toc.Count > 0) return toc;

            // 书里没提供目录：按实际渲染出来的章节编号生成（跳过空章不会错位）
            for (int i = 0; i < renderedChapters.Count; i++)
            {
                int number = renderedChapters[i].Key;
                string title = renderedChapters[i].Value;
                toc.Add(new TocItem
                {
                    Level = 1,
                    Text = string.IsNullOrWhiteSpace(title) ? "第 " + number + " 章" : title,
                    Id = "c" + number.ToString(CultureInfo.InvariantCulture)
                });
            }
            return toc;
        }

        // ───────────────────────── 章节正文 ─────────────────────────

        private static string ChapterHtml(Dictionary<string, ZipArchiveEntry> entries, string zipPath,
            int number, Dictionary<string, int> chapterOfFile, string contentOrigin)
        {
            ZipArchiveEntry entry;
            if (!entries.TryGetValue(zipPath, out entry)) return null;

            string raw = DecodeHtml(ReadEntryBytes(entry));
            if (string.IsNullOrWhiteSpace(raw)) return null;

            string body = raw;
            var match = BodyBlock.Match(raw);
            if (match.Success) body = match.Groups[1].Value;
            else body = HeadBlock.Replace(raw, string.Empty);

            // 书里的样式表和 <style> 一律丢掉，统一用本站的排版
            body = StripHeadTags(body);
            body = HtmlSanitizer.Clean(body);

            string prefix = "c" + number.ToString(CultureInfo.InvariantCulture) + "-";
            string chapterDir = DirOf(zipPath);

            // 逐标签改写 id / <a name> / URL，绝不误伤正文与 <code> 里的示例文本
            body = AnyTag.Replace(body, tagMatch =>
            {
                string tag = tagMatch.Value;
                bool isAnchor = tag.Length >= 3
                    && (tag[1] == 'a' || tag[1] == 'A')
                    && (char.IsWhiteSpace(tag[2]) || tag[2] == '>');

                // 1) 已有 id 加章号前缀
                bool hasId = false;
                tag = IdAttribute.Replace(tag, m =>
                {
                    hasId = true;
                    string rawVal = m.Groups[1].Success ? m.Groups[1].Value : m.Groups[2].Value;
                    string value = System.Net.WebUtility.HtmlDecode(rawVal);
                    if (string.IsNullOrEmpty(value)) return m.Value;
                    if (value.StartsWith(prefix, StringComparison.Ordinal)) return m.Value;
                    return "id=\"" + WebUtilityEncode(prefix + value) + "\"";
                });

                // 2) 旧式 <a name="x"> 改成 id（已有 id 时直接去 name，避免重复 id）
                if (isAnchor)
                {
                    tag = NameAttribute.Replace(tag, m =>
                    {
                        string rawVal = m.Groups[1].Success ? m.Groups[1].Value : m.Groups[2].Value;
                        string value = System.Net.WebUtility.HtmlDecode(rawVal);
                        if (hasId || string.IsNullOrEmpty(value)) return string.Empty;
                        hasId = true;
                        return "id=\"" + WebUtilityEncode(prefix + value) + "\"";
                    });
                }

                // 3) 重写 src / href / xlink:href / poster（先 HtmlDecode 避免 &amp;amp; 双重编码）
                tag = UrlAttribute.Replace(tag, m =>
                {
                    string name = m.Groups[1].Value;
                    string rawVal = m.Groups[2].Success ? m.Groups[2].Value : m.Groups[3].Value;
                    string value = System.Net.WebUtility.HtmlDecode(rawVal);
                    string rewritten = RewriteUrl(name, value, chapterDir, prefix, chapterOfFile, contentOrigin);
                    return name + "=\"" + WebUtilityEncode(rewritten) + "\"";
                });

                return tag;
            });

            // 兜底再洗一次，确保重写后的属性安全
            body = HtmlSanitizer.Clean(body);
            return body.Trim();
        }

        /// <summary>把书里的相对地址换算成本机能取到的地址。</summary>
        private static string RewriteUrl(string name, string value, string chapterDir, string idPrefix,
            Dictionary<string, int> chapterOfFile, string contentOrigin)
        {
            if (string.IsNullOrWhiteSpace(value)) return value;
            string trimmed = value.Trim();

            if (trimmed.StartsWith("#", StringComparison.Ordinal))
                return "#" + idPrefix + trimmed.Substring(1);

            if (trimmed.StartsWith("//", StringComparison.Ordinal)) return value;
            if (trimmed.IndexOf(':') >= 0 && trimmed.IndexOf(':') < 8)
            {
                string scheme = trimmed.Substring(0, trimmed.IndexOf(':')).ToLowerInvariant();
                if (scheme == "http" || scheme == "https" || scheme == "data" ||
                    scheme == "mailto" || scheme == "tel" || scheme == "ftp") return value;
            }

            string path = trimmed;
            string fragment = string.Empty;
            int hash = path.IndexOf('#');
            if (hash >= 0)
            {
                fragment = path.Substring(hash);
                path = path.Substring(0, hash);
            }
            int query = path.IndexOf('?');
            if (query >= 0) path = path.Substring(0, query);

            if (path.Length == 0) return "#" + idPrefix + fragment.TrimStart('#');

            string target = NormalizeZipPath(Combine(chapterDir, Unescape(path)));

            // 指向另一章：转成页内锚点，整本已经拼在一页里了
            int number;
            if (chapterOfFile.TryGetValue(target, out number))
            {
                string anchor = "#c" + number.ToString(CultureInfo.InvariantCulture);
                if (fragment.Length > 1) anchor += "-" + fragment.Substring(1);
                return anchor;
            }

            bool isLink = string.Equals(name, "href", StringComparison.OrdinalIgnoreCase);
            if (isLink && !LooksLikeResource(target)) return value;

            if (string.IsNullOrEmpty(contentOrigin)) return value;
            return contentOrigin.TrimEnd('/') + "/" + EscapePath(target);
        }

        private static bool LooksLikeResource(string path)
        {
            string ext = Path.GetExtension(path) ?? string.Empty;
            switch (ext.ToLowerInvariant())
            {
                case ".png": case ".jpg": case ".jpeg": case ".gif": case ".webp":
                case ".bmp": case ".svg": case ".css": case ".ttf": case ".otf":
                case ".woff": case ".woff2": case ".mp3": case ".mp4": case ".m4a":
                    return true;
                default:
                    return false;
            }
        }

        private static string EscapePath(string zipPath)
        {
            var sb = new StringBuilder(zipPath.Length + 8);
            string[] parts = zipPath.Split('/');
            for (int i = 0; i < parts.Length; i++)
            {
                if (i > 0) sb.Append('/');
                sb.Append(Uri.EscapeDataString(parts[i]));
            }
            return sb.ToString();
        }

        // ───────────────────────── 小工具 ─────────────────────────

        /// <summary>只删成对的 style/title；没闭合的开标签单独删，避免正则一路吞到下一个闭合标签。</summary>
        private static string StripHeadTags(string body)
        {
            if (string.IsNullOrEmpty(body)) return body;
            string text = StyleBlock.Replace(body, string.Empty);
            text = StyleOpenOnly.Replace(text, string.Empty);
            return HeadVoid.Replace(text, string.Empty);
        }

        /// <summary>按 HTML 的 encoding 声明解码（GBK 章节在中文 epub 里并不少见）。</summary>
        private static string DecodeHtml(byte[] bytes)
        {
            if (bytes == null || bytes.Length == 0) return string.Empty;
            if (bytes.Length >= 3 && bytes[0] == 0xEF && bytes[1] == 0xBB && bytes[2] == 0xBF)
                return Encoding.UTF8.GetString(bytes, 3, bytes.Length - 3);
            if (bytes.Length >= 2 && bytes[0] == 0xFF && bytes[1] == 0xFE)
                return Encoding.Unicode.GetString(bytes, 2, bytes.Length - 2);
            if (bytes.Length >= 2 && bytes[0] == 0xFE && bytes[1] == 0xFF)
                return Encoding.BigEndianUnicode.GetString(bytes, 2, bytes.Length - 2);

            string declared = SniffEncoding(bytes);
            if (declared != null)
            {
                try
                {
                    var encoding = Encoding.GetEncoding(declared);
                    return encoding.GetString(bytes);
                }
                catch (Exception)
                {
                    // 声明不认识就按 UTF-8 走
                }
            }
            return Encoding.UTF8.GetString(bytes);
        }

        /// <summary>从文件头部找 encoding="gbk" / charset=gb2312 这类声明。</summary>
        private static string SniffEncoding(byte[] bytes)
        {
            int count = Math.Min(bytes.Length, 2048);
            var sb = new StringBuilder(count);
            for (int i = 0; i < count; i++)
            {
                byte b = bytes[i];
                sb.Append(b >= 0x20 && b < 0x7F ? (char)b : ' ');
            }
            string head = sb.ToString();
            Match match = SniffEncodingRegex.Match(head);
            if (!match.Success) return null;

            string name = match.Groups[1].Value.ToLowerInvariant();
            if (name == "gb2312" || name == "gbk" || name == "gb18030" || name == "cp936")
                return "gb18030";
            if (name == "big5" || name == "utf-8" || name == "utf8" || name == "iso-8859-1")
                return name == "utf8" ? "utf-8" : name;
            return null;
        }

        private static XElement FindElement(XDocument doc, string localName)
        {
            if (doc == null) return null;
            foreach (var element in doc.Descendants())
            {
                if (string.Equals(element.Name.LocalName, localName, StringComparison.OrdinalIgnoreCase)) return element;
            }
            return null;
        }

        private static string Attribute(XElement element, string localName)
        {
            if (element == null) return null;
            foreach (var attribute in element.Attributes())
            {
                if (string.Equals(attribute.Name.LocalName, localName, StringComparison.OrdinalIgnoreCase))
                    return attribute.Value;
            }
            return null;
        }

        private static int DepthOf(XElement element, string ancestorName)
        {
            int depth = 0;
            for (var parent = element.Parent; parent != null; parent = parent.Parent)
            {
                if (string.Equals(parent.Name.LocalName, ancestorName, StringComparison.OrdinalIgnoreCase)) depth++;
            }
            return depth;
        }

        private static string ResolveHref(string baseDir, string href)
        {
            string value = (href ?? string.Empty).Trim();
            if (value.Length == 0) return string.Empty;
            if (value.IndexOf(':') >= 0 && value.IndexOf(':') < 8) return value;

            string fragment = string.Empty;
            int hash = value.IndexOf('#');
            if (hash >= 0)
            {
                fragment = value.Substring(hash);
                value = value.Substring(0, hash);
            }
            if (value.Length == 0) return fragment;

            return NormalizeZipPath(Combine(baseDir, Unescape(value))) + fragment;
        }

        private static string Combine(string dir, string relative)
        {
            if (string.IsNullOrEmpty(dir)) return relative;
            return dir.TrimEnd('/') + "/" + relative.TrimStart('/');
        }

        private static string DirOf(string path)
        {
            if (string.IsNullOrEmpty(path)) return string.Empty;
            int slash = path.LastIndexOf('/');
            return slash <= 0 ? string.Empty : path.Substring(0, slash);
        }

        private static string Unescape(string value)
        {
            try { return Uri.UnescapeDataString(value ?? string.Empty); }
            catch (Exception) { return value ?? string.Empty; }
        }

        /// <summary>把 a/./b/../c 收敛成 a/c，并去掉开头的斜杠。</summary>
        private static string NormalizeZipPath(string path)
        {
            if (string.IsNullOrEmpty(path)) return string.Empty;
            string text = path.Replace('\\', '/');
            var parts = new List<string>();
            foreach (var segment in text.Split('/'))
            {
                if (segment.Length == 0 || segment == ".") continue;
                if (segment == "..")
                {
                    if (parts.Count > 0) parts.RemoveAt(parts.Count - 1);
                    continue;
                }
                parts.Add(segment);
            }
            return string.Join("/", parts.ToArray());
        }

        private static string Collapse(string text)
        {
            if (string.IsNullOrEmpty(text)) return string.Empty;
            return Regex.Replace(text, @"\s+", " ").Trim();
        }

        private static string WebUtilityEncode(string text)
        {
            return System.Net.WebUtility.HtmlEncode(text ?? string.Empty);
        }
    }
}
