using System;
using System.IO;
using System.Text;
using System.Threading;
using MdViewer.Core;

namespace MdViewer.Tests
{
    /// <summary>
    /// 性能优化回归测试：覆盖 HtmlSanitizer 零分配路径、WikiLinks 增量缓存与字节预筛、
    /// TextLoader 池化读取与多编码解码、RenderedMarkdown 缓存标记及快路径等价性。
    /// </summary>
    public class PerformanceOptimizationTests
    {
        [Fact]
        public void HtmlSanitizer_SpanFastPaths_MatchExpectedSanitizationSemantics()
        {
            // 无属性开标签、自闭合标签、闭标签快路径
            string safe = "<p><strong>粗体</strong><br /><em>斜体</em></p>";
            Assert.Equal(safe, HtmlSanitizer.Clean(safe));
            Assert.Equal(safe, HtmlSanitizer.Clean("<p><strong>粗体</strong><br/><em>斜体</em></p>"));

            // 混合大小写的拦截标签（含无属性与自闭合）
            string blocked = "<p>前</p><IFRAME src=\"https://evil\"></IFRAME><FoRm action=\"/x\"><InPuT name=\"a\"/><AnImAtE attributeName=\"href\" to=\"javascript:1\"/></FoRm><p>后</p>";
            string cleanedBlocked = HtmlSanitizer.Clean(blocked);
            Assert.DoesNotContain("iframe", cleanedBlocked, StringComparison.OrdinalIgnoreCase);
            Assert.DoesNotContain("form", cleanedBlocked, StringComparison.OrdinalIgnoreCase);
            Assert.DoesNotContain("input", cleanedBlocked, StringComparison.OrdinalIgnoreCase);
            // SVG 动画标签本身保留（与原清洗语义一致），但危险属性必须剥掉
            Assert.DoesNotContain("attributeName", cleanedBlocked, StringComparison.OrdinalIgnoreCase);
            Assert.DoesNotContain("javascript", cleanedBlocked, StringComparison.OrdinalIgnoreCase);
            Assert.Contains("<AnImAtE />", cleanedBlocked);
            Assert.Contains("<p>前</p>", cleanedBlocked);
            Assert.Contains("<p>后</p>", cleanedBlocked);

            // 危险 URL：纯文本快路径与实体编码慢路径都必须拦截
            string plainJs = HtmlSanitizer.Clean("<a href=\"  JaVaScRiPt:alert(1)\">x</a>");
            Assert.Contains("href=\"#\"", plainJs);
            Assert.DoesNotContain("javascript", plainJs, StringComparison.OrdinalIgnoreCase);

            string entityJs = HtmlSanitizer.Clean("<a href=\"&#106;avascript:alert(1)\">x</a>");
            Assert.Contains("href=\"#\"", entityJs);

            string dataHtml = HtmlSanitizer.Clean("<a href=\"data:text/html,<script>1</script>\">x</a>");
            Assert.Contains("href=\"#\"", dataHtml);

            string safeImgData = HtmlSanitizer.Clean("<img src=\"data:image/png;base64,AAAA\" alt=\"ok\">");
            Assert.Contains("data:image/png;base64,AAAA", safeImgData);

            // 畸形未闭合标签与注释
            string malformed = "<p>正常<!-- 注释 --></p><div class=\"x\"";
            string cleanedMalformed = HtmlSanitizer.Clean(malformed);
            Assert.Contains("<p>正常</p>", cleanedMalformed);
            Assert.DoesNotContain("注释", cleanedMalformed);
        }

        [Fact]
        public void WikiLinks_CacheHit_IncrementalInvalidation_AndWideEncodingPrefilter()
        {
            string root = Path.Combine(Path.GetTempPath(), "MdViewerWikiCache_" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(root);
            try
            {
                string target = Path.Combine(root, "Target.md");
                string utf8Doc = Path.Combine(root, "Utf8.md");
                string utf16LeDoc = Path.Combine(root, "Utf16Le.md");
                string utf16BeDoc = Path.Combine(root, "Utf16Be.md");
                string plainDoc = Path.Combine(root, "Plain.md");

                File.WriteAllText(target, "# Target", new UTF8Encoding(false));
                File.WriteAllText(utf8Doc, "参考 [[Target]] 文档。", new UTF8Encoding(false));
                File.WriteAllText(utf16LeDoc, "宽字符引用 [[Target]] 测试。", Encoding.Unicode);
                File.WriteAllText(utf16BeDoc, "大端宽字符 [[Target]] 测试。", Encoding.BigEndianUnicode);
                File.WriteAllText(plainDoc, "完全没有双链语法的普通文档。", new UTF8Encoding(false));

                WikiLinks.InvalidateCache();

                // 首次扫描应同时识别 UTF-8、UTF-16LE、UTF-16BE
                var first = WikiLinks.FindBacklinks(target, root, 200, CancellationToken.None);
                Assert.Equal(3, first.Count);
                Assert.Contains(first, b => b.Title == "Utf8");
                Assert.Contains(first, b => b.Title == "Utf16Le");
                Assert.Contains(first, b => b.Title == "Utf16Be");

                // 二次命中缓存应返回完全一致结果
                var second = WikiLinks.FindBacklinks(target, root, 200, CancellationToken.None);
                Assert.Equal(3, second.Count);

                // 修改普通文档加入双链并更新时间戳 -> 增量刷新必须识别新增反链
                File.WriteAllText(plainDoc, "现在也引用 [[Target]] 了，内容长度改变。", new UTF8Encoding(false));
                File.SetLastWriteTimeUtc(plainDoc, DateTime.UtcNow.AddSeconds(5));

                var third = WikiLinks.FindBacklinks(target, root, 200, CancellationToken.None);
                Assert.Equal(4, third.Count);
                Assert.Contains(third, b => b.Title == "Plain");

                // 移除双链并显式失效 -> 反链应同步消失
                File.WriteAllText(utf8Doc, "不再引用目标。", new UTF8Encoding(false));
                WikiLinks.InvalidateCache(utf8Doc);

                var fourth = WikiLinks.FindBacklinks(target, root, 200, CancellationToken.None);
                Assert.Equal(3, fourth.Count);
                Assert.DoesNotContain(fourth, b => b.Title == "Utf8");
            }
            finally
            {
                WikiLinks.InvalidateCache();
                if (Directory.Exists(root)) Directory.Delete(root, recursive: true);
            }
        }

        [Fact]
        public void RenderedMarkdown_CachesContentFlagsAndInvalidatesWhenBodyChanges()
        {
            var doc = MarkdownRenderer.Render("# 标题\n\n纯正文，没有代码与公式。");
            Assert.False(doc.HasMath);
            Assert.False(doc.HasMermaid);
            Assert.False(doc.HasCodeBlock);
            Assert.False(doc.HasHighlightedCodeBlock);

            // 修改 BodyHtml 后缓存标记必须自动刷新
            doc.BodyHtml = "<p><span class=\"math\">E=mc^2</span></p><pre><code class=\"language-csharp\">var x = 1;</code></pre><pre><code class=\"language-mermaid\">graph TD;</code></pre>";
            Assert.True(doc.HasMath);
            Assert.True(doc.HasCodeBlock);
            Assert.True(doc.HasMermaid);
            Assert.True(doc.HasHighlightedCodeBlock);
        }

        [Fact]
        public void TextLoader_PooledReadAllTextAndSpanDecode_HandleMultipleEncodings()
        {
            string root = Path.Combine(Path.GetTempPath(), "MdViewerTextLoader_" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(root);
            try
            {
                const string sample = "# 中文标题\n\nHello World 1234567890!";

                string emptyPath = Path.Combine(root, "empty.md");
                File.WriteAllBytes(emptyPath, Array.Empty<byte>());
                Assert.Equal(string.Empty, TextLoader.ReadAllText(emptyPath));

                string utf8Path = Path.Combine(root, "utf8.md");
                File.WriteAllText(utf8Path, sample, new UTF8Encoding(false));
                Assert.Equal(sample, TextLoader.ReadAllText(utf8Path));

                string utf8BomPath = Path.Combine(root, "utf8bom.md");
                File.WriteAllText(utf8BomPath, sample, new UTF8Encoding(true));
                Assert.Equal(sample, TextLoader.ReadAllText(utf8BomPath));

                string utf16LePath = Path.Combine(root, "utf16le.md");
                File.WriteAllText(utf16LePath, sample, Encoding.Unicode);
                Assert.Equal(sample, TextLoader.ReadAllText(utf16LePath));

                string utf16BePath = Path.Combine(root, "utf16be.md");
                File.WriteAllText(utf16BePath, sample, Encoding.BigEndianUnicode);
                Assert.Equal(sample, TextLoader.ReadAllText(utf16BePath));

                // 无 BOM 的 UTF-16LE（ASCII 为主）
                string noBomLe = "Hello Markdown Without BOM";
                byte[] noBomLeBytes = Encoding.Unicode.GetBytes(noBomLe);
                Assert.Equal(noBomLe, TextLoader.Decode(noBomLeBytes.AsSpan()));

                // GB18030 中文
                Encoding.RegisterProvider(CodePagesEncodingProvider.Instance);
                Encoding gb = Encoding.GetEncoding("GB18030");
                string gbPath = Path.Combine(root, "gb18030.md");
                File.WriteAllBytes(gbPath, gb.GetBytes(sample));
                Assert.Equal(sample, TextLoader.ReadAllText(gbPath));
            }
            finally
            {
                if (Directory.Exists(root)) Directory.Delete(root, recursive: true);
            }
        }

        [Fact]
        public void FastPathHelpers_HeadingAnchors_ImageRewriter_AndThemesFlag()
        {
            Assert.True(MarkdownThemes.HasThemes);

            string noHeading = "<p>只有普通段落</p>";
            HeadingScan scan = HeadingAnchors.Process(noHeading);
            Assert.Same(noHeading, scan.Html);
            Assert.Empty(scan.Toc);

            string noImgOrLink = "<p>没有图片与链接</p>";
            Assert.Same(noImgOrLink, ImageRewriter.Rewrite(noImgOrLink, Path.GetTempPath(), "md.local"));
            Assert.Same(noImgOrLink, ImageRewriter.RewriteLinks(noImgOrLink, Path.GetTempPath(), "md.local"));
            Assert.Same(noImgOrLink, ImageRewriter.NormalizeRelative(noImgOrLink));
        }
    }
}
