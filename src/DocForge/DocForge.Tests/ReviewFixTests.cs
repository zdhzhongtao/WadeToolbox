using System;
using System.Collections.Generic;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Text;
using DocForge.Core.Config;
using DocForge.Core.Docx;
using DocForge.Core.Packager;
using DocForge.Core.Pipeline;
using DocForge.Core.Sanitizer;
using DocForge.Core.Scanning;

namespace DocForge.Tests
{
    public sealed class ReviewFixTests
    {
        private static string NewTempDir(string prefix)
        {
            string dir = Path.Combine(Path.GetTempPath(), prefix + "-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(dir);
            return dir;
        }

        private static string BuildDocx(string path, string text)
        {
            using (var fs = new FileStream(path, FileMode.Create, FileAccess.Write))
            using (var zip = new ZipArchive(fs, ZipArchiveMode.Create))
            {
                var entry = zip.CreateEntry("word/document.xml");
                using (var sw = new StreamWriter(entry.Open(), new UTF8Encoding(false)))
                {
                    sw.Write("<w:document xmlns:w=\"http://schemas.openxmlformats.org/wordprocessingml/2006/main\"><w:body><w:p><w:r><w:t>" + text + "</w:t></w:r></w:p></w:body></w:document>");
                }
            }
            return path;
        }

        [Fact]
        public void SanitizeDoesNotCorruptOoxmlCopies()
        {
            string root = NewTempDir("docforge-ooxml");
            string srcDir = Path.Combine(root, "src");
            string outDir = Path.Combine(root, "out");
            string mapsDir = Path.Combine(root, "maps");
            Directory.CreateDirectory(srcDir);
            try
            {
                File.WriteAllText(Path.Combine(srcDir, "note.md"), "联系人 alice@corp-demo.cn\n", new UTF8Encoding(false));
                string docx = BuildDocx(Path.Combine(srcDir, "report.docx"), "password = \"AbCd1234567890\"");
                byte[] originalBytes = File.ReadAllBytes(docx);

                var result = new TextSanitizer().SanitizeToDirectory(srcDir, outDir, new ScanOptions(), mapsDir, encryptMapsWithDpapi: false);

                // 含敏感命中的 Office 文件不生成脱敏副本，并明确标记需人工处理
                Assert.Contains("report.docx", result.UnsanitizedOoxmlFiles);
                Assert.Contains("Office 文档含敏感命中", result.UnsanitizedOoxmlReminder);
                Assert.False(File.Exists(Path.Combine(outDir, "report.docx")));
                Assert.Equal(originalBytes, File.ReadAllBytes(docx)); // 源文件只读未改

                // 文本仍正常脱敏
                string outMd = File.ReadAllText(Path.Combine(outDir, "note.md"));
                Assert.Contains("user_01@example.com", outMd);
            }
            finally
            {
                if (Directory.Exists(root)) Directory.Delete(root, true);
            }
        }

        [Fact]
        public void SanitizeCopiesCleanOoxmlByteIdentical()
        {
            string root = NewTempDir("docforge-ooxml-clean");
            string srcDir = Path.Combine(root, "src");
            string outDir = Path.Combine(root, "out");
            Directory.CreateDirectory(srcDir);
            try
            {
                string docx = BuildDocx(Path.Combine(srcDir, "clean.docx"), "普通交付说明");
                byte[] originalBytes = File.ReadAllBytes(docx);
                var result = new TextSanitizer().SanitizeToDirectory(srcDir, outDir, new ScanOptions(), string.Empty);
                Assert.Empty(result.UnsanitizedOoxmlFiles);
                Assert.Equal(originalBytes, File.ReadAllBytes(Path.Combine(outDir, "clean.docx")));
            }
            finally
            {
                if (Directory.Exists(root)) Directory.Delete(root, true);
            }
        }

        [Fact]
        public void ScanForBuildIncludesReferencedSvgFindings()
        {
            string root = NewTempDir("docforge-scanforbuild");
            try
            {
                string svg = Path.Combine(root, "secret.svg");
                File.WriteAllText(svg, "<svg><text>password = \"AbCd1234567890\"</text></svg>", new UTF8Encoding(false));
                string md = Path.Combine(root, "doc.md");
                File.WriteAllText(md, "# 标题\n\n![图](secret.svg)\n", new UTF8Encoding(false));

                var pipeline = new DeliveryPipeline();
                var gateScan = pipeline.ScanForBuild(md, new ScanOptions());
                Assert.Contains(gateScan.Findings, f => f.RuleId == "S-01-LABELED-SECRET");
                Assert.True(gateScan.HasBlockingFindings);
            }
            finally
            {
                if (Directory.Exists(root)) Directory.Delete(root, true);
            }
        }

        [Fact]
        public void CleanXmlTextPreservesEmojiSurrogatePairs()
        {
            string cleaned = StyleApplier.CleanXmlText("标题😀结束\u0001控制符");
            Assert.Contains("😀", cleaned);
            Assert.Equal("标题😀结束控制符", cleaned);
        }

        [Fact]
        public void OoxmlExtractFlagsTruncationAtActualCap()
        {
            string path = Path.Combine(NewTempDir("docforge-trunc"), "big.docx");
            try
            {
                BuildDocx(path, new string('a', 5000));
                var res = OoxmlReverseScanner.ExtractFile(path, maxPartChars: 1500);
                Assert.True(res.Truncated);
                Assert.Contains(res.Warnings, w => w.Contains("截断"));
            }
            finally
            {
                string dir = Path.GetDirectoryName(path);
                if (Directory.Exists(dir)) Directory.Delete(dir, true);
            }
        }

        [Fact]
        public void MapStoreGeneratesDistinctNamesWithinSameSecond()
        {
            string dir = NewTempDir("docforge-mapstore");
            try
            {
                var table = new MappingTable { SessionId = "same-session", Entries = new List<MappingEntry>() };
                string p1 = MapStore.Save(table, dir, null, encryptWithDpapi: false, retentionDays: 7);
                string p2 = MapStore.Save(table, dir, null, encryptWithDpapi: false, retentionDays: 7);
                Assert.NotEqual(p1, p2);
                Assert.True(File.Exists(p1));
                Assert.True(File.Exists(p2));
            }
            finally
            {
                if (Directory.Exists(dir)) Directory.Delete(dir, true);
            }
        }

        [Fact]
        public void IsSameOrSubPathHandlesDriveRoot()
        {
            Assert.True(DocForgePaths.IsSameOrSubPath(@"C:\Temp\a", @"C:\"));
            Assert.True(DocForgePaths.IsSameOrSubPath(@"C:\", @"C:\"));
            Assert.False(DocForgePaths.IsSameOrSubPath(@"D:\Temp", @"C:\"));
        }
    }
}
