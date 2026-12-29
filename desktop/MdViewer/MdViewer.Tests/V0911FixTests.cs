using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.IO.Compression;
using System.Text;
using MdViewer.Core;
using MdViewer.Core.Importers;

namespace MdViewer.Tests
{
    /// <summary>v0.9.11 修复 Plan（A/B/C/D 组）回归测试。</summary>
    public class V0911FixTests
    {
        private static readonly byte[] TinyPng = { 0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A };

        // ── A #2 回收站卷策略 ──
        [Fact]
        public void 网络盘UNC与移动介质不支持回收站时拒绝删除()
        {
            Assert.False(RecycleBin.CheckVolumeRecyclePolicy(DriveType.Network, true, out string uncErr));
            Assert.Contains("拒绝删除", uncErr);

            Assert.False(RecycleBin.CheckVolumeRecyclePolicy(DriveType.Network, false, out string netErr));
            Assert.Contains("网络映射盘", netErr);

            Assert.False(RecycleBin.CheckVolumeRecyclePolicy(DriveType.Removable, false, out string usbErr));
            Assert.Contains("可移动介质", usbErr);
            Assert.False(string.IsNullOrWhiteSpace(usbErr));

            Assert.True(RecycleBin.CheckVolumeRecyclePolicy(DriveType.Fixed, false, out string okErr));
            Assert.Null(okErr);
        }

        [Fact]
        public void 本地卷文件移动回收站API仍能处理不存在路径()
        {
            using (var dir = new TempDir())
            {
                string missing = Path.Combine(dir.Path, "never-existed.md");
                Assert.False(RecycleBin.MoveToRecycleBin(missing, out string error));
                Assert.False(string.IsNullOrWhiteSpace(error));
            }
        }

        // ── A #4 导出图片内联边界 ──
        [Fact]
        public void 图片内联拒绝目录外UNC与实体编码穿越()
        {
            using (var dir = new TempDir())
            {
                string root = Path.Combine(dir.Path, "docs");
                Directory.CreateDirectory(root);
                // 目录外放一张真实存在的 PNG，证明是安全边界拦截而非文件不存在
                File.WriteAllBytes(Path.Combine(dir.Path, "secret.png"), TinyPng);

                Assert.Null(ExportMediaInliner.TryBuildDataUri("file:///C:/Windows/win.ini", root));
                Assert.Null(ExportMediaInliner.TryBuildDataUri(@"..\..\secret.png", root));
                Assert.Null(ExportMediaInliner.TryBuildDataUri("..\\secret.png", root));
                Assert.Null(ExportMediaInliner.TryBuildDataUri(@"\\host\share\x.png", root));
                Assert.Null(ExportMediaInliner.TryBuildDataUri("&#x2e;&#x2e;\\secret.png", root));
                Assert.Null(ExportMediaInliner.TryBuildDataUri("file://" + "evilhost/share/a.png", root));

                string html = "<img src=\"..\\secret.png\"><img src=\"&#x2e;&#x2e;\\secret.png\"><img src=\"file:///C:/Windows/win.ini\">";
                string result = ExportMediaInliner.InlineLocalImages(html, root);
                Assert.DoesNotContain("base64", result);
            }
        }

        [Fact]
        public void 图片内联支持非amp形式的HTML实体与正常目录内文件URI()
        {
            using (var dir = new TempDir())
            {
                dir.File("R&D.png", TinyPng);
                string dataUri = ExportMediaInliner.TryBuildDataUri("R&amp;D.png", dir.Path);
                Assert.NotNull(dataUri);

                string numericEntity = ExportMediaInliner.TryBuildDataUri("R&#38;D.png", dir.Path);
                Assert.Equal(dataUri, numericEntity);

                string fileUrl = new Uri(Path.Combine(dir.Path, "R&D.png")).AbsoluteUri;
                Assert.Equal(dataUri, ExportMediaInliner.TryBuildDataUri(fileUrl, dir.Path));
            }
        }

        // ── A #5 WikiLinks 越界 ──
        [Fact]
        public void Wiki双链拒绝绝对路径UNC与跳出目录且不触发探测()
        {
            using (var dir = new TempDir())
            {
                string root = Path.Combine(dir.Path, "docs");
                Directory.CreateDirectory(root);
                string outside = dir.File("outside.md", "# Outside");
                string inner = dir.File(Path.Combine("docs", "sub", "note.md"), "# Note");
                Assert.True(File.Exists(outside));

                Assert.Null(WikiLinks.ResolveTarget(root, @"..\outside.md"));
                Assert.Null(WikiLinks.ResolveTarget(root, outside));
                Assert.Null(WikiLinks.ResolveTarget(root, @"C:\Windows\win.ini"));
                Assert.Null(WikiLinks.ResolveTarget(root, @"\\host\share\x"));
                Assert.Null(WikiLinks.ResolveTarget(root, "//host/share/x"));
                Assert.True(WikiLinks.IsUnsafeTarget(root, @"..\..\a.md"));
                Assert.True(WikiLinks.IsUnsafeTarget(root, @"\\host\share\x"));

                // 目录内正常双链与省略扩展名不受影响
                Assert.Equal(inner, WikiLinks.ResolveTarget(root, "sub/note"));
            }
        }

        // ── A N2 虚拟域名链接路径校验 ──
        [Theory]
        [InlineData("..%2F..%2FWindows/win.ini", false)]
        [InlineData("%5C%5Chost%5Cshare", false)]
        [InlineData("%252e%252e%252fsecret.png", false)]
        [InlineData("C%3A%5CWindows%5Cwin.ini", false)]
        [InlineData("images/pic.png", true)]
        [InlineData("sub/other.md", true)]
        public void 虚拟域名相对链接安全解析(string relative, bool expectedOk)
        {
            using (var dir = new TempDir())
            {
                bool ok = SafeLocalPath.TryResolveUnderRoot(relative, dir.Path, out string full);
                Assert.Equal(expectedOk, ok);
                if (expectedOk) Assert.True(ImagePathResolver.IsUnderRoot(full, dir.Path));
            }
        }

        // ── A #3 HtmlSanitizer ──
        [Fact]
        public void SVG动画属性实体编码与分段values均被清洗()
        {
            string dirty = "<svg>"
                + "<animate attributeName=\"&#104;ref\" from=\"javascript:alert(1)\" to=\"#\" />"
                + "<animate attributeName=\"o&#110;click\" values=\"a\" />"
                + "<animate attributeName=\"x\" values=\"0;javascript:alert(1);1\" />"
                + "<animate attributeName=\"x\" values=\"0&#59;vbscript:msgbox(1)\" />"
                + "<animate attributeName=\"y\" by=\"java&#115;cript:alert(2)\" />"
                + "<animate attributeName=\"opacity\" values=\"0;0.5;1\" to=\"1\" from=\"0\" by=\"0.2\" />"
                + "</svg>";
            string clean = HtmlSanitizer.Clean(dirty);

            Assert.DoesNotContain("href", clean, StringComparison.OrdinalIgnoreCase);
            Assert.DoesNotContain("onclick", clean, StringComparison.OrdinalIgnoreCase);
            Assert.DoesNotContain("javascript", clean, StringComparison.OrdinalIgnoreCase);
            Assert.DoesNotContain("vbscript", clean, StringComparison.OrdinalIgnoreCase);
            Assert.Contains("values=\"0;0.5;1\"", clean);
            Assert.Contains("to=\"1\"", clean);
            Assert.Contains("from=\"0\"", clean);
            Assert.Contains("by=\"0.2\"", clean);
        }

        // ── B #6 OOXML 解压上限 ──
        [Fact]
        public void Docx解压后超大XML秒级拒绝且不OOM()
        {
            using (var dir = new TempDir())
            {
                string path = Path.Combine(dir.Path, "bomb.docx");
                WriteMinimalDocx(path, extraPaddingBytes: 40L * 1024 * 1024);

                var sw = Stopwatch.StartNew();
                ImportResult result = DocumentImporter.Convert(path);
                sw.Stop();

                Assert.False(result.Success);
                Assert.Contains("过大", result.Error);
                Assert.True(sw.Elapsed.TotalSeconds < 5, "超大条目应在秒级失败，实际耗时：" + sw.Elapsed);
            }
        }

        [Fact]
        public void XmlStreamHelper限流Stream与总预算均生效()
        {
            byte[] bigPayload = Encoding.UTF8.GetBytes("<root>" + new string('a', 2 * 1024 * 1024) + "</root>");
            Assert.Throws<FriendlyException>(() =>
                XmlStreamHelper.LoadSafe(new MemoryStream(bigPayload), maxBytes: 1024 * 1024));

            // 即使单个条目未超 32MB，多条目累计超过自定义预算也会拒绝
            var budget = new XmlSizeBudget(maxTotalBytes: 4096);
            byte[] docBytes = Encoding.UTF8.GetBytes("<root>" + new string('x', 3000) + "</root>");
            Assert.NotNull(XmlStreamHelper.LoadSafe(new MemoryStream(docBytes), budget: budget));
            Assert.Throws<FriendlyException>(() =>
                XmlStreamHelper.LoadSafe(new MemoryStream(docBytes), budget: budget));
        }

        [Fact]
        public void 正常Docx导入内容保持不变()
        {
            using (var dir = new TempDir())
            {
                string path = Path.Combine(dir.Path, "normal.docx");
                WriteMinimalDocx(path, extraPaddingBytes: 0);
                ImportResult result = DocumentImporter.Convert(path);
                Assert.True(result.Success, result.Error);
                Assert.Contains("正文测试Hello", result.Markdown);
            }
        }

        private static void WriteMinimalDocx(string path, long extraPaddingBytes)
        {
            using (var fs = new FileStream(path, FileMode.Create))
            using (var zip = new ZipArchive(fs, ZipArchiveMode.Create))
            {
                var entry = zip.CreateEntry("word/document.xml", CompressionLevel.Fastest);
                using (Stream s = entry.Open())
                {
                    byte[] head = Encoding.UTF8.GetBytes(
                        "<w:document xmlns:w=\"http://schemas.openxmlformats.org/wordprocessingml/2006/main\"><w:body><w:p><w:r><w:t>正文测试Hello</w:t></w:r></w:p>");
                    s.Write(head, 0, head.Length);

                    if (extraPaddingBytes > 0)
                    {
                        byte[] block = new byte[1024 * 1024];
                        for (int i = 0; i < block.Length; i++) block[i] = (byte)' ';
                        long left = extraPaddingBytes;
                        while (left > 0)
                        {
                            int chunk = (int)Math.Min(block.Length, left);
                            s.Write(block, 0, chunk);
                            left -= chunk;
                        }
                    }

                    byte[] tail = Encoding.UTF8.GetBytes("</w:body></w:document>");
                    s.Write(tail, 0, tail.Length);
                }
            }
        }

        // ── C #8 命令行绝对路径 ──
        [Fact]
        public void 命令行相对路径解析后立即转为绝对路径()
        {
            string rel = Path.Combine(".", "folder", "a b.md");
            var options = CommandLine.Parse(new[] { rel });
            Assert.True(Path.IsPathRooted(options.FilePath));
            Assert.Equal(Path.GetFullPath(rel), options.FilePath);
        }

        // ── C N9 阅读位置 LRU ──
        [Fact]
        public void 阅读位置LRU淘汰最久未访问且重启后仍保留最近20篇()
        {
            using (var dir = new TempDir())
            {
                var data = new HistoryData();
                for (int i = 0; i < 25; i++)
                    HistoryStore.RecordScroll(data, "C:\\docs\\f" + i + ".md", 0.1 * (i + 1));

                Assert.Equal(20, data.ScrollPositions.Count);
                for (int i = 0; i < 5; i++) Assert.False(data.ScrollPositions.ContainsKey("C:\\docs\\f" + i + ".md"));
                for (int i = 5; i < 25; i++) Assert.True(data.ScrollPositions.ContainsKey("C:\\docs\\f" + i + ".md"));

                // 回忆 f5 后 f5 成为最近访问，新插入 f25 应淘汰 f6 而不是 f5
                HistoryStore.TouchScroll(data, "C:\\docs\\f5.md");
                HistoryStore.RecordScroll(data, "C:\\docs\\f25.md", 0.5);
                Assert.Contains("C:\\docs\\f5.md", data.ScrollPositions.Keys);
                Assert.DoesNotContain("C:\\docs\\f6.md", data.ScrollPositions.Keys);

                // 落盘重读后顺序依然按 LRU 生效
                HistoryStore.Save(dir.Path, data);
                HistoryData loaded = HistoryStore.Load(dir.Path);
                Assert.Equal(20, loaded.ScrollPositions.Count);
                HistoryStore.RecordScroll(loaded, "C:\\docs\\f26.md", 0.5);
                Assert.Contains("C:\\docs\\f5.md", loaded.ScrollPositions.Keys);
                Assert.DoesNotContain("C:\\docs\\f7.md", loaded.ScrollPositions.Keys);
            }
        }

        // ── C #20 NavActiveFg 对比度 ──
        [Theory]
        [InlineData("#FFFF00", false)]  // 亮黄在浅底上
        [InlineData("#0000FF", false)]  // 纯蓝
        [InlineData("#00FFFF", false)]  // 青色在浅底上
        [InlineData("#1E3A8A", true)]   // 深蓝在深底上
        public void 高饱和强调色下NavActiveFg对比度不低于4_5(string accent, bool dark)
        {
            var md = new MarkdownTheme
            {
                Id = "synthetic",
                IsDark = dark,
                Bg = dark ? "#101418" : "#FFFFFF",
                Fg = dark ? "#F1F5F9" : "#111827",
                Accent = accent
            };
            Theme theme = Theme.ForMarkdownTheme(md);
            Assert.True(ContrastRatio(theme.NavActiveFg, theme.NavActiveBg) >= 4.5,
                $"NavActiveFg {theme.NavActiveFg} vs NavActiveBg {theme.NavActiveBg} 对比度不足");
            Assert.True(ContrastRatio(theme.NavActiveFg, theme.NavBg) >= 4.5,
                $"NavActiveFg {theme.NavActiveFg} vs NavBg {theme.NavBg} 对比度不足");
        }

        private static double ContrastRatio(string a, string b)
        {
            double la = Luminance(a);
            double lb = Luminance(b);
            return (Math.Max(la, lb) + 0.05) / (Math.Min(la, lb) + 0.05);
        }

        private static double Luminance(string hex)
        {
            int v = int.Parse(hex.TrimStart('#'), NumberStyles.HexNumber, CultureInfo.InvariantCulture);
            double Channel(int c)
            {
                double s = c / 255.0;
                return s <= 0.03928 ? s / 12.92 : Math.Pow((s + 0.055) / 1.055, 2.4);
            }
            return 0.2126 * Channel((v >> 16) & 0xFF) + 0.7152 * Channel((v >> 8) & 0xFF) + 0.0722 * Channel(v & 0xFF);
        }

        // ── D N15 newsprint 字体变量生效 ──
        [Fact]
        public void newsprint主题字体变量不被默认内联样式覆盖()
        {
            string page = MarkdownRenderer.BuildPage(
                MarkdownRenderer.Render("# 标题"),
                new PageOptions { ThemeId = "newsprint", FontBody = "", FontHeading = "" });

            int bodyStart = page.IndexOf("<body", StringComparison.Ordinal);
            int tagEnd = page.IndexOf("\">", bodyStart, StringComparison.Ordinal);
            string bodyTag = page.Substring(bodyStart, tagEnd - bodyStart);
            Assert.DoesNotContain("--font-body", bodyTag);
            Assert.DoesNotContain("--font-heading", bodyTag);
            Assert.Contains("Georgia", MarkdownThemes.Css);
        }
    }
}
