using System;
using System.IO;
using System.Threading;
using MdViewer.Core;

namespace MdViewer.Tests
{
    /// <summary>
    /// 启动与首屏渲染优化（P0 + P1）回归测试：
    /// 外部可缓存静态资源、CSP 去重、导出回退内联、defer 脚本、按需代码高亮检测、无 .bak 热写。
    /// </summary>
    public class StartupOptimizationTests
    {
        [Fact]
        public void EnsureExternal_WritesAssetsOnceAndReusesWhenVersionMatches()
        {
            string root = Path.Combine(Path.GetTempPath(), "MdViewerAssetsTest_" + Guid.NewGuid().ToString("N"));
            try
            {
                string dir1 = Assets.EnsureExternal(root);
                Assert.True(Assets.IsExternalUsable(dir1));

                string stylePath = Path.Combine(dir1, "style.css");
                string themesPath = Path.Combine(dir1, "themes.css");
                string appJsPath = Path.Combine(dir1, "app.js");
                string versionPath = Path.Combine(dir1, "version.txt");

                Assert.Equal(Assets.StyleCss, File.ReadAllText(stylePath));
                Assert.Equal(MarkdownThemes.Css, File.ReadAllText(themesPath));
                Assert.Equal(Assets.AppJs, File.ReadAllText(appJsPath));
                Assert.Equal(Assets.AssetsVersion, File.ReadAllText(versionPath).Trim());

                // 不应产生 .bak 备份文件
                Assert.False(File.Exists(stylePath + ".bak"));
                Assert.False(File.Exists(appJsPath + ".bak"));

                // 把时间戳拨早 10 分钟，二次调用应直接命中版本跳过重写
                DateTime oldTime = DateTime.UtcNow.AddMinutes(-10);
                File.SetLastWriteTimeUtc(stylePath, oldTime);
                File.SetLastWriteTimeUtc(appJsPath, oldTime);

                string dir2 = Assets.EnsureExternal(root);
                Assert.Equal(dir1, dir2);
                Assert.Equal(oldTime, File.GetLastWriteTimeUtc(stylePath));
                Assert.Equal(oldTime, File.GetLastWriteTimeUtc(appJsPath));
            }
            finally
            {
                if (Directory.Exists(root)) Directory.Delete(root, recursive: true);
            }
        }

        [Fact]
        public void BuildPage_WithAssetsBase_ExternalizesCssAndJsAndShrinksHtml()
        {
            var doc = MarkdownRenderer.Render("# 标题\n\n一段正文。");
            var inlineOptions = new PageOptions
            {
                Title = "内联对照",
                ThemeId = "github-light",
                ContentOrigin = "https://md1.local",
                VendorBase = "https://mdviewer.tmp/vendor/"
            };
            var externalOptions = new PageOptions
            {
                Title = "外链模式",
                ThemeId = "github-light",
                ContentOrigin = "https://md1.local",
                VendorBase = "https://mdviewer.tmp/vendor/",
                AssetsBase = "https://mdviewer.tmp/assets/",
                AssetsVersion = Assets.AssetsVersion
            };

            string inlineHtml = MarkdownRenderer.BuildPage(doc, inlineOptions);
            string extHtml = MarkdownRenderer.BuildPage(doc, externalOptions);

            // 外链模式应显著缩小单次写入的 HTML 体积
            Assert.True(extHtml.Length < 15000, $"外链 HTML 体积应 < 15KB，实际 {extHtml.Length}");
            Assert.True(inlineHtml.Length > extHtml.Length * 5, "外链 HTML 应远小于内联 HTML");

            string v = Uri.EscapeDataString(Assets.AssetsVersion);
            Assert.Contains($"<link rel=\"stylesheet\" href=\"https://mdviewer.tmp/assets/style.css?v={v}\">", extHtml);
            Assert.Contains($"<link rel=\"stylesheet\" href=\"https://mdviewer.tmp/assets/themes.css?v={v}\">", extHtml);
            Assert.Contains($"<script defer src=\"https://mdviewer.tmp/assets/app.js?v={v}\"></script>", extHtml);

            // 同源 vendor + assets 在 CSP style-src 中不应重复出现
            int styleSrcStart = extHtml.IndexOf("style-src ", StringComparison.Ordinal);
            Assert.True(styleSrcStart >= 0);
            int styleSrcEnd = extHtml.IndexOf(';', styleSrcStart);
            string styleSrc = extHtml.Substring(styleSrcStart, styleSrcEnd - styleSrcStart);
            Assert.Contains("https://mdviewer.tmp", styleSrc);
            Assert.Equal(
                styleSrc.IndexOf("https://mdviewer.tmp", StringComparison.Ordinal),
                styleSrc.LastIndexOf("https://mdviewer.tmp", StringComparison.Ordinal));
        }

        [Fact]
        public void BuildPage_ForExport_AlwaysInlinesEvenWhenAssetsBaseProvided()
        {
            var doc = MarkdownRenderer.Render("# 导出测试\n\n内容");
            var options = new PageOptions
            {
                Title = "导出",
                ThemeId = "github-light",
                AssetsBase = "https://mdviewer.tmp/assets/",
                AssetsVersion = Assets.AssetsVersion,
                ForExport = true
            };

            string html = MarkdownRenderer.BuildPage(doc, options);
            Assert.DoesNotContain("assets/style.css", html);
            Assert.DoesNotContain("assets/app.js", html);
            Assert.Contains("<style>", html);
            Assert.Contains(".markdown-body", html);
            Assert.Contains("<script nonce=\"", html);
        }

        [Fact]
        public void HasHighlightedCodeBlock_ExcludesPlainTextAndMermaidWhilePreservingHasCodeBlock()
        {
            var plain = MarkdownRenderer.Render("```\nplain text\n```");
            Assert.True(plain.HasCodeBlock);
            Assert.False(plain.HasHighlightedCodeBlock);

            var txt = MarkdownRenderer.Render("```text\nhello\n```");
            Assert.True(txt.HasCodeBlock);
            Assert.False(txt.HasHighlightedCodeBlock);

            var mermaid = MarkdownRenderer.Render("```mermaid\ngraph TD;\nA-->B;\n```");
            Assert.True(mermaid.HasCodeBlock);
            Assert.True(mermaid.HasMermaid);
            Assert.False(mermaid.HasHighlightedCodeBlock);

            var csharp = MarkdownRenderer.Render("```csharp\nvar x = 1;\n```");
            Assert.True(csharp.HasCodeBlock);
            Assert.True(csharp.HasHighlightedCodeBlock);

            var mixed = MarkdownRenderer.Render("```mermaid\ngraph TD;\nA-->B;\n```\n\n```js\nconst a = 1;\n```");
            Assert.True(mixed.HasMermaid);
            Assert.True(mixed.HasHighlightedCodeBlock);
        }

        [Fact]
        public void BuildPage_VendorScriptsUseDefer()
        {
            var doc = MarkdownRenderer.Render("# 综合\n\n$E=mc^2$\n\n```mermaid\ngraph TD;\nA-->B;\n```\n\n```js\nconst x = 1;\n```");
            var options = new PageOptions
            {
                Title = "综合",
                ThemeId = "github-light",
                ContentOrigin = "https://md1.local",
                VendorBase = "https://mdviewer.tmp/vendor/",
                IncludeMath = doc.HasMath,
                IncludeMermaid = doc.HasMermaid,
                IncludeCodeHighlight = doc.HasHighlightedCodeBlock
            };

            string html = MarkdownRenderer.BuildPage(doc, options);
            Assert.Contains("<script defer src=\"https://mdviewer.tmp/vendor/vditor/dist/js/katex/katex.min.js\"></script>", html);
            Assert.Contains("<script defer src=\"https://mdviewer.tmp/vendor/mermaid/mermaid.min.js\"></script>", html);
            Assert.Contains("<script defer src=\"https://mdviewer.tmp/vendor/vditor/dist/js/highlight.js/highlight.min.js\"></script>", html);
        }

        [Fact]
        public void AtomicFile_WriteWithoutBackup_DoesNotCreateBakFile()
        {
            string root = Path.Combine(Path.GetTempPath(), "MdViewerAtomicTest_" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(root);
            try
            {
                string file = Path.Combine(root, "doc.html");
                AtomicFile.WriteAllText(file, "v1", keepBackup: false);
                AtomicFile.WriteAllText(file, "v2", keepBackup: false);

                Assert.Equal("v2", File.ReadAllText(file));
                Assert.False(File.Exists(file + ".bak"));
            }
            finally
            {
                if (Directory.Exists(root)) Directory.Delete(root, recursive: true);
            }
        }

        [Fact]
        public void BuildPage_ReadModeEmitsVendorBaseForShellHotSwap_ExportOmitsIt()
        {
            var doc = MarkdownRenderer.Render("# 纯文本首屏");
            var readOptions = new PageOptions
            {
                Title = "阅读壳",
                ThemeId = "github-light",
                ContentOrigin = "https://md-doc.local",
                VendorBase = "https://mdviewer.tmp/vendor/",
                AssetsBase = "https://mdviewer.tmp/assets/",
                AssetsVersion = Assets.AssetsVersion
            };
            string readHtml = MarkdownRenderer.BuildPage(doc, readOptions);
            Assert.Contains("data-vendor-base=\"https://mdviewer.tmp/vendor/\"", readHtml);
            Assert.Contains("img-src https://md-doc.local data:", readHtml);

            readOptions.ForExport = true;
            string exportHtml = MarkdownRenderer.BuildPage(doc, readOptions);
            Assert.DoesNotContain("data-vendor-base=", exportHtml);
        }

        [Fact]
        public void ImageRewriter_WithCacheBustToken_AppendsQueryParamOnlyWhenRequested()
        {
            string root = Path.Combine(Path.GetTempPath(), "MdViewerImgBust_" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(root);
            try
            {
                string imgPath = Path.Combine(root, "pic.png");
                File.WriteAllBytes(imgPath, new byte[] { 1, 2, 3, 4 });

                string html = "<p><img src=\"pic.png\" alt=\"图\"></p>";
                string plain = ImageRewriter.Rewrite(html, root, "md-doc.local");
                string busted = ImageRewriter.Rewrite(html, root, "md-doc.local", "42");

                Assert.Contains("https://md-doc.local/pic.png\"", plain);
                Assert.DoesNotContain("_mdv=", plain);
                Assert.Contains("https://md-doc.local/pic.png?_mdv=42\"", busted);
            }
            finally
            {
                if (Directory.Exists(root)) Directory.Delete(root, recursive: true);
            }
        }

        [Fact]
        public void DocumentCache_HitsWhenUnchanged_InvalidatesOnFileChangeAndEvictsLru()
        {
            DocumentCache.Clear();
            string root = Path.Combine(Path.GetTempPath(), "MdViewerDocCache_" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(root);
            try
            {
                string docPath = Path.Combine(root, "a.md");
                File.WriteAllText(docPath, "# V1\n\nhello");
                var r1 = MarkdownRenderer.Render("# V1\n\nhello", false, 3);
                DocumentCache.Put(docPath, false, 3, "# V1\n\nhello", r1);

                Assert.True(DocumentCache.TryGet(docPath, false, 3, out var hit));
                Assert.Same(r1, hit.Rendered);

                // 不同参数不应误命中
                Assert.False(DocumentCache.TryGet(docPath, true, 3, out _));
                Assert.False(DocumentCache.TryGet(docPath, false, 2, out _));

                // 磁盘内容变化（字节长度不同）后必须自动失效
                File.WriteAllText(docPath, "# V2\n\nhello world changed");
                Assert.False(DocumentCache.TryGet(docPath, false, 3, out _));

                // 显式 Invalidate
                var r2 = MarkdownRenderer.Render("# V2", false, 3);
                DocumentCache.Put(docPath, false, 3, "# V2", r2);
                DocumentCache.Invalidate(docPath);
                Assert.False(DocumentCache.TryGet(docPath, false, 3, out _));

                // LRU 上限（8 篇）：写入 10 篇后最早的应被淘汰
                for (int i = 0; i < 10; i++)
                {
                    string p = Path.Combine(root, "doc" + i + ".md");
                    string content = "# Doc " + i;
                    File.WriteAllText(p, content);
                    DocumentCache.Put(p, false, 3, content, MarkdownRenderer.Render(content, false, 3));
                }
                Assert.False(DocumentCache.TryGet(Path.Combine(root, "doc0.md"), false, 3, out _));
                Assert.True(DocumentCache.TryGet(Path.Combine(root, "doc9.md"), false, 3, out _));
            }
            finally
            {
                DocumentCache.Clear();
                if (Directory.Exists(root)) Directory.Delete(root, recursive: true);
            }
        }

        [Fact]
        public void HtmlSanitizer_BulkCopyFastPath_PreservesPlainTextAndStripsDangerousMarkup()
        {
            string plain = "这是一段没有任何 HTML 标签的纯文本 1234567890";
            Assert.Equal(plain, HtmlSanitizer.Clean(plain));
            Assert.Equal(plain, HtmlSanitizer.ToPlainText(plain));

            string mixed = "<p>安全文本 &amp; <strong>加粗</strong></p><script>alert(1)</script><a href=\"javascript:evil()\" onclick=\"x()\">点我</a>";
            string cleaned = HtmlSanitizer.Clean(mixed);
            Assert.Contains("安全文本 &amp; <strong>加粗</strong>", cleaned);
            Assert.DoesNotContain("<script", cleaned);
            Assert.DoesNotContain("javascript:", cleaned);
            Assert.DoesNotContain("onclick", cleaned);

            string unclosed = "前缀 <未闭合标签";
            Assert.Equal("前缀", HtmlSanitizer.ToPlainText(unclosed));
        }

        [Fact]
        public void WikiLinks_FindBacklinks_RespectsCancellationAndFastPath()
        {
            string root = Path.Combine(Path.GetTempPath(), "MdViewerWikiCancel_" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(root);
            try
            {
                string target = Path.Combine(root, "Target.md");
                string plainDoc = Path.Combine(root, "Plain.md");
                string refDoc = Path.Combine(root, "Ref.md");
                File.WriteAllText(target, "# Target");
                File.WriteAllText(plainDoc, "# Plain\n\n没有任何双链。");
                File.WriteAllText(refDoc, "# Ref\n\n参考 [[Target]] 说明。");

                var found = WikiLinks.FindBacklinks(target, root, 200, CancellationToken.None);
                Assert.Single(found);
                Assert.Equal("Ref", found[0].Title);

                using (var cts = new CancellationTokenSource())
                {
                    cts.Cancel();
                    var canceled = WikiLinks.FindBacklinks(target, root, 200, cts.Token);
                    Assert.Empty(canceled);
                }
            }
            finally
            {
                if (Directory.Exists(root)) Directory.Delete(root, recursive: true);
            }
        }

        [Fact]
        public void BuildPage_LazyVendorScripts_DefersHeavyScriptsToDataAttributesAndEmitsInitialScroll()
        {
            var doc = MarkdownRenderer.Render("# 综合\n\n$E=mc^2$\n\n```mermaid\ngraph TD;\nA-->B;\n```\n\n```js\nconst x = 1;\n```");
            var options = new PageOptions
            {
                Title = "懒加载",
                ThemeId = "github-light",
                ContentOrigin = "https://md-doc.local",
                VendorBase = "https://mdviewer.tmp/vendor/",
                AssetsBase = "https://mdviewer.tmp/assets/",
                AssetsVersion = Assets.AssetsVersion,
                IncludeMath = doc.HasMath,
                IncludeMermaid = doc.HasMermaid,
                IncludeCodeHighlight = doc.HasHighlightedCodeBlock,
                LazyVendorScripts = true,
                InitialScrollRatio = 0.425
            };

            string html = MarkdownRenderer.BuildPage(doc, options);
            Assert.Contains("data-need-math=\"1\"", html);
            Assert.Contains("data-need-mermaid=\"1\"", html);
            Assert.Contains("data-need-hljs=\"1\"", html);
            Assert.Contains("data-initial-scroll=\"0.425\"", html);
            Assert.DoesNotContain("katex.min.js\"></script>", html);
            Assert.DoesNotContain("mermaid.min.js\"></script>", html);
            Assert.DoesNotContain("highlight.min.js\"></script>", html);
            // 数学样式表仍应保留，避免渲染公式时闪样式
            Assert.Contains("katex.min.css", html);

            // 导出模式必须忽略 LazyVendorScripts 与 InitialScrollRatio
            options.ForExport = true;
            string exportHtml = MarkdownRenderer.BuildPage(doc, options);
            Assert.DoesNotContain("data-need-hljs=", exportHtml);
            Assert.DoesNotContain("data-initial-scroll=", exportHtml);
        }

        [Fact]
        public void SourceGenJsonStores_RoundTripSettingsHistoryAndNotesWithChineseText()
        {
            string root = Path.Combine(Path.GetTempPath(), "MdViewerJsonGen_" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(root);
            try
            {
                var settings = new AppSettings { FontSize = 18, LightThemeId = "github-light", FolderRoot = @"C:\文档\测试" };
                SettingsStore.Save(root, settings);
                string rawSettings = File.ReadAllText(SettingsStore.PathIn(root));
                Assert.Contains("文档", rawSettings);
                var loadedSettings = SettingsStore.Load(root);
                Assert.Equal(18, loadedSettings.FontSize);
                Assert.Equal(@"C:\文档\测试", loadedSettings.FolderRoot);

                var history = new HistoryData { LastDocument = @"C:\文档\笔记.md" };
                history.OpenTabs.Add(@"C:\文档\笔记.md");
                HistoryStore.Save(root, history);
                var loadedHistory = HistoryStore.Load(root);
                Assert.Equal(@"C:\文档\笔记.md", loadedHistory.LastDocument);
                Assert.Single(loadedHistory.OpenTabs);

                var book = new NoteBook();
                book.Bookmarks.Add(new Bookmark { Path = @"C:\文档\笔记.md", Label = "第一章", ScrollRatio = 0.25 });
                NoteStore.Save(root, book);
                var loadedBook = NoteStore.Load(root);
                Assert.Single(loadedBook.Bookmarks);
                Assert.Equal("第一章", loadedBook.Bookmarks[0].Label);
            }
            finally
            {
                if (Directory.Exists(root)) Directory.Delete(root, recursive: true);
            }
        }
    }
}
