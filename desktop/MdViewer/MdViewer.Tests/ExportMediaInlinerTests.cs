using System;
using System.IO;
using System.IO.Compression;
using System.Text;
using MdViewer.Core;

namespace MdViewer.Tests
{
    public class ExportMediaInlinerTests
    {
        private static readonly byte[] TinyPng = { 0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A };

        [Fact]
        public void 相对路径本地图片内联为Base64DataUri()
        {
            using (var dir = new TempDir())
            {
                dir.File(Path.Combine("images", "a.png"), TinyPng);
                string html = "<p><img src=\"images/a.png\" alt=\"图\"></p>";

                string result = ExportMediaInliner.InlineLocalImages(html, dir.Path);

                string expected = "data:image/png;base64," + Convert.ToBase64String(TinyPng);
                Assert.Contains("src=\"" + expected + "\"", result);
                Assert.DoesNotContain("images/a.png", result);
            }
        }

        [Fact]
        public void 远程地址DataUri缺失文件和SVG保持原样()
        {
            using (var dir = new TempDir())
            {
                dir.File(Path.Combine("images", "b.jpg"), TinyPng);
                dir.File(Path.Combine("images", "c.svg"), "<svg></svg>");
                string html =
                    "<img src=\"https://example.com/a.png\">"
                    + "<img src=\"data:image/png;base64,AAAA\">"
                    + "<img src=\"images/missing.png\">"
                    + "<img src=\"images/c.svg\">";

                string result = ExportMediaInliner.InlineLocalImages(html, dir.Path);

                Assert.Contains("https://example.com/a.png", result);
                Assert.Contains("data:image/png;base64,AAAA", result);
                Assert.Contains("images/missing.png", result);
                Assert.Contains("images/c.svg", result);
            }
        }

        [Fact]
        public void 本地file绝对路径也能内联()
        {
            using (var dir = new TempDir())
            {
                string file = dir.File(Path.Combine("images", "c.gif"), TinyPng);
                string url = new Uri(file).AbsoluteUri;
                string html = "<img src=\"" + url + "\">";

                // 目录内的 file:/// 仍可内联；未提供 baseDir 时按收紧后的安全策略拒绝内联
                string result = ExportMediaInliner.InlineLocalImages(html, dir.Path);
                Assert.Contains("data:image/gif;base64," + Convert.ToBase64String(TinyPng), result);

                string noRoot = ExportMediaInliner.InlineLocalImages(html, null);
                Assert.Contains(url, noRoot);
                Assert.DoesNotContain("base64,", noRoot);
            }
        }

        [Fact]
        public void 内联后的页面打进docx的afchunk包含DataUri()
        {
            using (var dir = new TempDir())
            {
                dir.File(Path.Combine("images", "a.png"), TinyPng);
                string page = "<!DOCTYPE html><html><head><meta charset=\"utf-8\"></head>"
                    + "<body><p><img src=\"images/a.png\"></p><p><img src=\"data:image/png;base64,MERMAIDPNG\"></p></body></html>";
                page = ExportMediaInliner.InlineLocalImages(page, dir.Path);

                byte[] docx = DocxExport.Build(page, "导出");

                using (var memory = new MemoryStream(docx))
                using (var zip = new ZipArchive(memory, ZipArchiveMode.Read))
                using (var reader = new StreamReader(zip.GetEntry("word/afchunk.html").Open(), Encoding.UTF8))
                {
                    string chunk = reader.ReadToEnd();
                    Assert.Contains("data:image/png;base64," + Convert.ToBase64String(TinyPng), chunk);
                    Assert.Contains("data:image/png;base64,MERMAIDPNG", chunk);
                }
            }
        }
    }
}
