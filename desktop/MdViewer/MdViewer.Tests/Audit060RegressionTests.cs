using System;
using System.IO;
using System.Text;
using MdViewer.Core;
using Xunit;

namespace MdViewer.Tests
{
    public class Audit060RegressionTests
    {
        [Theory]
        [InlineData(@"\\evil\share\pic.png")]
        [InlineData(@"//evil/share/pic.png")]
        [InlineData(@"%5C%5Cevil%5Cshare%5Cpic.png")]
        [InlineData(@"%2F%2Fevil/share/pic.png")]
        [InlineData(@"\/evil/share/pic.png")]
        [InlineData(@"/\evil\share\pic.png")]
        public void ImagePathResolver_拦截编码与混斜杠UNC路径(string raw)
        {
            string baseDir = Path.GetTempPath();
            string resolved = ImagePathResolver.Resolve(raw, baseDir);
            Assert.Null(resolved);
        }

        [Fact]
        public void HtmlSanitizer_保留引号内的onclick属性字面值()
        {
            string html = "<img src=\"a.png\" alt=\"onclick=alert(1)\" title=\"onload=x\">";
            string clean = HtmlSanitizer.Clean(html);
            Assert.Contains("alt=\"onclick=alert(1)\"", clean);
            Assert.Contains("title=\"onload=x\"", clean);
        }

        [Fact]
        public void HtmlSanitizer_孤立小于号不截断后续文本()
        {
            string html = "<p>1 < 2 且 x < y</p>";
            string clean = HtmlSanitizer.Clean(html);
            Assert.Contains("1 < 2 且 x < y", clean);
            Assert.Equal("1 < 2 且 x < y", HtmlSanitizer.ToPlainText(html).Trim());
        }

        [Fact]
        public void HtmlSanitizer_拦截无分号HTML5实体伪协议与SVG动画()
        {
            string link = "<a href=\"javascript&#58alert(1)\">click</a>";
            string cleanLink = HtmlSanitizer.Clean(link);
            Assert.DoesNotContain("javascript", cleanLink, StringComparison.OrdinalIgnoreCase);
            Assert.Contains("href=\"#\"", cleanLink, StringComparison.OrdinalIgnoreCase);

            string svg = "<svg><set attributeName=\"href\" to=\"javascript:alert(1)\"/><circle r=\"5\"/></svg>";
            string cleanSvg = HtmlSanitizer.Clean(svg);
            Assert.DoesNotContain("javascript", cleanSvg, StringComparison.OrdinalIgnoreCase);
            Assert.DoesNotContain("attributeName", cleanSvg, StringComparison.OrdinalIgnoreCase);
            Assert.Contains("<circle", cleanSvg, StringComparison.OrdinalIgnoreCase);
        }

        [Fact]
        public void AtomicFile_独占锁瞬态IO错误不会隔离健康配置文件()
        {
            string dir = Path.Combine(Path.GetTempPath(), "mdviewer-audit-atomic-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(dir);
            try
            {
                string file = Path.Combine(dir, "settings.json");
                File.WriteAllText(file, "{\"FontSize\":18}", Encoding.UTF8);

                using (var lockStream = new FileStream(file, FileMode.Open, FileAccess.ReadWrite, FileShare.None))
                {
                    var loaded = AtomicFile.ReadJson<AppSettings>(file, null);
                    Assert.Null(loaded);
                }

                Assert.True(File.Exists(file), "瞬态 IO 锁不应把健康文件改名隔离");
                Assert.Empty(Directory.GetFiles(dir, "*.bad-*"));
            }
            finally
            {
                try { Directory.Delete(dir, true); } catch { }
            }
        }

        [Fact]
        public void MarkdownRenderer_支持GFM提示块与分屏行号标注和阅读统计()
        {
            string md = "# 标题\n\n> [!WARNING]\n> 注意检查配置\n\n这里是一段测试文字，包含 English words。";
            var rendered = MarkdownRenderer.Render(md, includeSourceLines: true);

            Assert.Contains("md-alert-warning", rendered.BodyHtml);
            Assert.Contains("注意", rendered.BodyHtml);
            Assert.Contains("data-source-line=", rendered.BodyHtml);
            Assert.NotNull(rendered.Stats);
            Assert.True(rendered.Stats.Words > 10);
            Assert.Contains("分钟", rendered.Stats.Summary);
        }

        [Fact]
        public void NoteStore_正确归一化长路径UNC前缀()
        {
            Assert.True(NoteStore.SamePath(@"\\?\UNC\server\share\doc.md", @"\\server\share\doc.md"));
        }

        [Fact]
        public void TextLoader_含少量NUL的UTF8文本不会被误判为UTF16乱码()
        {
            var bytes = new byte[100];
            byte[] ascii = Encoding.UTF8.GetBytes("Hello Markdown World! This is valid UTF-8 text.");
            Array.Copy(ascii, bytes, ascii.Length);
            for (int i = ascii.Length; i < bytes.Length - 2; i++) bytes[i] = (byte)'a';
            bytes[97] = 0;
            bytes[99] = 0;

            string decoded = TextLoader.Decode(bytes);
            Assert.StartsWith("Hello Markdown World!", decoded);
        }

        [Fact]
        public void UpdateChecker_四段版本号比较与空白Tag校验()
        {
            Version v4;
            Assert.True(UpdateChecker.TryParseVersion("v0.6.0.1", out v4));
            Assert.Equal(new Version(0, 6, 0, 1), v4);
            Assert.True(UpdateChecker.ParseCurrent("0.6.0.1") > UpdateChecker.ParseCurrent("0.6.0"));
            Assert.Equal(UpdateChecker.ParseCurrent("0.3.0.0"), UpdateChecker.ParseCurrent("0.3.0"));
        }

        [Fact]
        public void VendorAssets_自动镜像Mermaid到Vditor路径()
        {
            string dir = Path.Combine(Path.GetTempPath(), "mdviewer-audit-vendor-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(dir);
            try
            {
                string vendorDir = VendorAssets.Ensure(dir);
                Assert.False(string.IsNullOrEmpty(vendorDir));
                string mirrored = Path.Combine(vendorDir, "vditor", "dist", "js", "mermaid", "mermaid.min.js");
                Assert.True(File.Exists(mirrored), "应自动镜像 mermaid.min.js 到 Vditor 默认目录");
                Assert.True(VendorAssets.IsUsable(vendorDir));
            }
            finally
            {
                try { Directory.Delete(dir, true); } catch { }
            }
        }
    }
}
