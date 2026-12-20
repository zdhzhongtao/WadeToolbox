using System;
using System.Collections.Generic;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using DocForge.Core.Packager;
using DocForge.Core.Pdf;
using DocForge.Core.Scanning;

namespace DocForge.Tests
{
    public class PackagerAndPdfTests : IDisposable
    {
        private readonly string _dir;

        public PackagerAndPdfTests()
        {
            _dir = Path.Combine(Path.GetTempPath(), "DocForgePackTests_" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(_dir);
        }

        public void Dispose()
        {
            try { if (Directory.Exists(_dir)) Directory.Delete(_dir, true); } catch { }
        }

        private static string Sha256Hex(byte[] data)
        {
            using (var sha = SHA256.Create())
                return string.Concat(sha.ComputeHash(data).Select(b => b.ToString("x2")));
        }

        private static void WriteFile(string root, string rel, string content)
        {
            string path = Path.Combine(root, rel.Replace('/', Path.DirectorySeparatorChar));
            Directory.CreateDirectory(Path.GetDirectoryName(path));
            File.WriteAllText(path, content, new UTF8Encoding(false));
        }

        [Fact]
        public void Packager_BaselineDiffZipsFilesChecksumsManifestAndChecklist()
        {
            string baseline = Path.Combine(_dir, "base");
            string current = Path.Combine(_dir, "current");
            Directory.CreateDirectory(baseline);
            Directory.CreateDirectory(current);
            WriteFile(baseline, "same.txt", "same");
            WriteFile(baseline, "sub/changed.txt", "old");
            WriteFile(baseline, "removed.txt", "removed");
            WriteFile(current, "same.txt", "same");
            WriteFile(current, "sub/changed.txt", "new");
            WriteFile(current, "added.txt", "新建文件");

            string zipPath = Path.Combine(_dir, "out", "Release-Demo-20261220.zip");
            var result = PackagerService.Pack(new PackRequest
            {
                CurrentDir = current,
                BaselineDir = baseline,
                OutputZipPath = zipPath,
                ReleaseName = "Demo 2026Q4"
            });

            Assert.Equal(zipPath, result.OutputZipPath);
            Assert.Equal("Demo 2026Q4", result.ReleaseName);
            Assert.Equal(1, result.AddedCount);
            Assert.Equal(1, result.ModifiedCount);
            Assert.Equal(1, result.DeletedCount);
            Assert.Equal(1, result.UnchangedCount);
            var kinds = result.Manifest.Items.ToDictionary(i => i.RelativePath, i => i.ChangeKind);
            Assert.Equal("Added", kinds["added.txt"]);
            Assert.Equal("Modified", kinds["sub/changed.txt"]);
            Assert.Equal("Deleted", kinds["removed.txt"]);
            Assert.False(kinds.ContainsKey("same.txt"));

            string newHash = Sha256Hex(Encoding.UTF8.GetBytes("new"));
            string oldHash = Sha256Hex(Encoding.UTF8.GetBytes("old"));
            var changed = result.Manifest.Items.Single(i => i.RelativePath == "sub/changed.txt");
            Assert.Equal(oldHash, changed.OldSha256);
            Assert.Equal(newHash, changed.NewSha256);
            Assert.Equal(3, changed.SizeBytes);

            Assert.True(File.Exists(zipPath));
            using (var zip = ZipFile.OpenRead(zipPath))
            {
                var names = zip.Entries.Select(e => e.FullName).ToList();
                Assert.Contains("files/same.txt", names);
                Assert.Contains("files/sub/changed.txt", names);
                Assert.Contains("files/added.txt", names);
                Assert.Contains("SHA256SUMS.txt", names);
                Assert.Contains("manifest.json", names);
                Assert.Contains("DEPLOY-CHECKLIST.md", names);
                Assert.DoesNotContain(names, n => n.StartsWith("files/removed.txt", StringComparison.Ordinal));

                string ReadEntry(string name)
                {
                    using (var sr = new StreamReader(zip.GetEntry(name).Open(), Encoding.UTF8))
                        return sr.ReadToEnd();
                }

                string sums = ReadEntry("SHA256SUMS.txt");
                Assert.Contains(newHash + "  files/sub/changed.txt", sums);
                Assert.Contains(Sha256Hex(Encoding.UTF8.GetBytes("新建文件")) + "  files/added.txt", sums);
                Assert.Contains(Sha256Hex(Encoding.UTF8.GetBytes("same")) + "  files/same.txt", sums);

                string manifestJson = ReadEntry("manifest.json");
                Assert.Contains("\"releaseName\": \"Demo 2026Q4\"", manifestJson);
                Assert.Contains("\"changeKind\": \"Modified\"", manifestJson);
                // 清单/签收单不得泄露本机绝对路径
                Assert.DoesNotContain(_dir, manifestJson);

                string checklist = ReadEntry("DEPLOY-CHECKLIST.md");
                Assert.Contains("发布名称：Demo 2026Q4", checklist);
                Assert.Contains("新增 1 / 修改 1 / 删除 1", checklist);
                Assert.Contains("`sub/changed.txt`", checklist);
                Assert.Contains("部署步骤", checklist);
                Assert.Contains("回滚步骤", checklist);
                Assert.Contains("客户签收", checklist);
                Assert.DoesNotContain(_dir, checklist);
            }
        }

        [Fact]
        public void Packager_WithoutBaselineMarksAllAddedAndDefaultZipNameIsSafe()
        {
            string current = Path.Combine(_dir, "release", "My App");
            Directory.CreateDirectory(Path.Combine(current, "sub"));
            File.WriteAllText(Path.Combine(current, "a.txt"), "a", new UTF8Encoding(false));
            File.WriteAllText(Path.Combine(current, "sub", "b.txt"), "b", new UTF8Encoding(false));

            var result = PackagerService.Pack(new PackRequest
            {
                CurrentDir = current,
                BaselineDir = "",
                OutputZipPath = "",
                ReleaseName = "My:App*2026"
            });

            Assert.Equal(2, result.AddedCount);
            Assert.Equal(0, result.ModifiedCount);
            Assert.Equal(0, result.DeletedCount);
            Assert.True(File.Exists(result.OutputZipPath));
            // 输出到发布目录的上级目录，文件名已清洗非法字符
            Assert.Equal(Path.GetDirectoryName(current), Path.GetDirectoryName(result.OutputZipPath));
            string zipName = Path.GetFileName(result.OutputZipPath);
            Assert.StartsWith("Release-My-App-2026-", zipName);
            Assert.EndsWith(".zip", zipName);
            Assert.DoesNotContain(":", zipName);
            Assert.DoesNotContain("*", zipName);
        }

        [Fact]
        public void Packager_RejectsMissingDirsAndZipInsideCurrentDir()
        {
            string current = Path.Combine(_dir, "cur");
            Directory.CreateDirectory(current);
            WriteFile(current, "a.txt", "a");

            Assert.Throws<DirectoryNotFoundException>(() => PackagerService.Pack(new PackRequest
            {
                CurrentDir = Path.Combine(_dir, "nope"),
                OutputZipPath = Path.Combine(_dir, "o.zip")
            }));

            Assert.Throws<DirectoryNotFoundException>(() => PackagerService.Pack(new PackRequest
            {
                CurrentDir = current,
                BaselineDir = Path.Combine(_dir, "nope-base"),
                OutputZipPath = Path.Combine(_dir, "o.zip")
            }));

            Assert.Throws<ArgumentException>(() => PackagerService.Pack(new PackRequest
            {
                CurrentDir = current,
                OutputZipPath = Path.Combine(current, "inside.zip")
            }));
        }

        private static string BuildOoxmlZip(string path, params (string Name, string Xml)[] entries)
        {
            using (var zip = ZipFile.Open(path, ZipArchiveMode.Create))
            {
                foreach (var e in entries)
                {
                    var entry = zip.CreateEntry(e.Name, CompressionLevel.Optimal);
                    using (var sw = new StreamWriter(entry.Open(), new UTF8Encoding(false)))
                        sw.Write(e.Xml);
                }
            }
            return path;
        }

        [Fact]
        public void OoxmlReverseScanner_ExtractsWordAndExcelTextParts()
        {
            string docx = BuildOoxmlZip(Path.Combine(_dir, "report.docx"),
                ("word/document.xml",
                    "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>" +
                    "<w:document xmlns:w=\"http://schemas.openxmlformats.org/wordprocessingml/2006/main\"><w:body>" +
                    "<w:p><w:r><w:t>技术交付报告</w:t></w:r></w:p>" +
                    "<w:p><w:r><w:t>client_secret = \"AbCd1234567890\"</w:t></w:r></w:p>" +
                    "<w:p><w:r><w:t>联系：zhangsan@carlsberg.com</w:t></w:r></w:p>" +
                    "</w:body></w:document>"),
                ("word/header1.xml",
                    "<w:hdr xmlns:w=\"http://schemas.openxmlformats.org/wordprocessingml/2006/main\"><w:p><w:r><w:t>页眉备注</w:t></w:r></w:p></w:hdr>"),
                ("word/styles.xml", "<w:styles xmlns:w=\"http://schemas.openxmlformats.org/wordprocessingml/2006/main\"/>"),
                ("docProps/core.xml", "<cp:coreProperties xmlns:cp=\"http://schemas.openxmlformats.org/package/2006/metadata/core-properties\"><dc:creator xmlns:dc=\"http://purl.org/dc/elements/1.1/\">zhangsan</dc:creator></cp:coreProperties>"));

            var docxParts = OoxmlReverseScanner.ExtractFile(docx);
            Assert.False(docxParts.Truncated);
            var docPart = docxParts.Parts.Single(p => p.PartName == "word/document.xml");
            Assert.Contains("技术交付报告", docPart.Text);
            Assert.Contains("client_secret = \"AbCd1234567890\"", docPart.Text);
            Assert.Contains("word/header1.xml", docxParts.Parts.Select(p => p.PartName));
            Assert.DoesNotContain("word/styles.xml", docxParts.Parts.Select(p => p.PartName));
            Assert.Contains("zhangsan", docxParts.Parts.Single(p => p.PartName == "docProps/core.xml").Text);

            string xlsx = BuildOoxmlZip(Path.Combine(_dir, "book.xlsx"),
                ("xl/sharedStrings.xml",
                    "<sst xmlns=\"http://schemas.openxmlformats.org/spreadsheetml/2006/main\">" +
                    "<si><t>客户名称</t></si><si><t>password = \"Secret123456\"</t></si></sst>"),
                ("xl/worksheets/sheet1.xml",
                    "<worksheet xmlns=\"http://schemas.openxmlformats.org/spreadsheetml/2006/main\"><sheetData>" +
                    "<row r=\"1\"><c r=\"A1\" t=\"s\"><v>0</v></c><c r=\"B1\"><is><t>inline泄露标记</t></is></c></row>" +
                    "</sheetData></worksheet>"),
                ("xl/workbook.xml", "<workbook xmlns=\"http://schemas.openxmlformats.org/spreadsheetml/2006/main\"><sheets><sheet name=\"交付清单\" sheetId=\"1\"/></sheets></workbook>"));

            var xlsxParts = OoxmlReverseScanner.ExtractFile(xlsx);
            Assert.Contains(xlsxParts.Parts, p => p.PartName == "xl/sharedStrings.xml" && p.Text.Contains("Secret123456"));
            Assert.Contains(xlsxParts.Parts, p => p.PartName == "xl/worksheets/sheet1.xml" && p.Text.Contains("inline泄露标记"));
            Assert.Contains(xlsxParts.Parts, p => p.PartName == "xl/workbook.xml" && p.Text.Contains("交付清单"));
        }

        [Fact]
        public void RuleEngine_ScansDocxAndXlsxInsideAndReportsPartLocations()
        {
            string docx = BuildOoxmlZip(Path.Combine(_dir, "交付报告.docx"),
                ("word/document.xml",
                    "<w:document xmlns:w=\"http://schemas.openxmlformats.org/wordprocessingml/2006/main\"><w:body>" +
                    "<w:p><w:r><w:t>客户交付说明</w:t></w:r></w:p>" +
                    "<w:p><w:r><w:t>client_secret = \"AbCd1234567890\"</w:t></w:r></w:p>" +
                    "<w:p><w:r><w:t>zhangsan@carlsberg.com</w:t></w:r></w:p>" +
                    "</w:body></w:document>"));
            string xlsx = BuildOoxmlZip(Path.Combine(_dir, "清单.xlsx"),
                ("xl/sharedStrings.xml",
                    "<sst xmlns=\"http://schemas.openxmlformats.org/spreadsheetml/2006/main\">" +
                    "<si><t>password = \"Secret123456\"</t></si></sst>"));

            var engine = new RuleEngine(new ScanOptions());

            var docxResult = engine.ScanPath(docx);
            Assert.Equal(1, docxResult.ScannedFileCount);
            Assert.DoesNotContain(docxResult.SkippedFiles, f => f.EndsWith(".docx", StringComparison.OrdinalIgnoreCase));
            var secretFinding = docxResult.Findings.FirstOrDefault(f => f.RuleId == "S-01-LABELED-SECRET");
            Assert.NotNull(secretFinding);
            Assert.Equal(ScanSeverity.Block, secretFinding.Severity);
            Assert.Equal("交付报告.docx!word/document.xml", secretFinding.RelativePath);
            Assert.DoesNotContain("AbCd1234567890", secretFinding.MaskedPreview ?? string.Empty);
            Assert.Contains(docxResult.Findings, f => f.RuleId == "S-03-EMAIL" && f.RelativePath == "交付报告.docx!word/document.xml");

            var xlsxResult = engine.ScanPath(xlsx);
            Assert.Equal(1, xlsxResult.ScannedFileCount);
            var xlsxSecret = xlsxResult.Findings.FirstOrDefault(f => f.RuleId == "S-01-LABELED-SECRET");
            Assert.NotNull(xlsxSecret);
            Assert.Equal("清单.xlsx!xl/sharedStrings.xml", xlsxSecret.RelativePath);
        }

        [Fact]
        public void RuleEngine_DirectoryScanHandlesBrokenOoxmlAsWarningNotCrash()
        {
            string dir = Path.Combine(_dir, "folder");
            Directory.CreateDirectory(dir);
            File.WriteAllText(Path.Combine(dir, "note.txt"), "普通文本无敏感信息", new UTF8Encoding(false));
            string broken = Path.Combine(dir, "broken.docx");
            File.WriteAllText(broken, "this is not a zip", new UTF8Encoding(false));

            var result = new RuleEngine(new ScanOptions()).ScanPath(dir);
            Assert.Equal(1, result.ScannedFileCount); // note.txt
            Assert.Contains("broken.docx", result.SkippedFiles);
            var warning = result.Findings.FirstOrDefault(f => f.RuleId == "S-00-OOXML-UNREADABLE");
            Assert.NotNull(warning);
            Assert.Equal(ScanSeverity.Warning, warning.Severity);
            Assert.Equal("broken.docx", warning.RelativePath);
        }

        [Fact]
        public void PdfExporter_FailsGracefullyForMissingInputAndUnsupportedTypes()
        {
            var missing = PdfExporter.Export(Path.Combine(_dir, "missing.docx"), Path.Combine(_dir, "out.pdf"));
            Assert.False(missing.Success);
            Assert.Contains("找不到", missing.Message);
            Assert.False(File.Exists(Path.Combine(_dir, "out.pdf")));

            string txt = Path.Combine(_dir, "a.txt");
            File.WriteAllText(txt, "plain", new UTF8Encoding(false));
            var unsupported = PdfExporter.Export(txt, Path.Combine(_dir, "out2.pdf"));
            Assert.False(unsupported.Success);
            Assert.Contains(".docx", unsupported.Message);

            string html = Path.Combine(_dir, "a.html");
            File.WriteAllText(html, "<html><body>x</body></html>", new UTF8Encoding(false));
            var badExt = PdfExporter.Export(html, Path.Combine(_dir, "out3.txt"));
            Assert.False(badExt.Success);
            Assert.Contains(".pdf", badExt.Message);

            // 输出已有文件时失败不得破坏原文件
            string existing = Path.Combine(_dir, "keep.pdf");
            File.WriteAllText(existing, "old-pdf", new UTF8Encoding(false));
            var wordOnlyOnHtml = PdfExporter.Export(html, existing, new PdfExportOptions { Method = PdfExportMethod.WordCom });
            Assert.False(wordOnlyOnHtml.Success);
            Assert.Equal("old-pdf", File.ReadAllText(existing));
        }

        [Fact]
        public void PdfExporter_EdgeHeadlessConvertsHtmlToPdfWhenEdgeAvailable()
        {
            string edge = PdfExporter.FindEdgeExecutable();
            if (string.IsNullOrEmpty(edge)) return; // 本机无 Edge 时跳过（生产环境由 Word COM 或提示兜底）

            string html = Path.Combine(_dir, "deliver.html");
            File.WriteAllText(html,
                "<!DOCTYPE html><html><head><meta charset=\"utf-8\"><title>PDF 测试</title></head><body><h1>交付文档 PDF 测试</h1><p>中文内容 12345</p></body></html>",
                new UTF8Encoding(false));
            string pdf = Path.Combine(_dir, "deliver.pdf");

            var result = PdfExporter.Export(html, pdf, new PdfExportOptions { Method = PdfExportMethod.EdgeHeadless, TimeoutSeconds = 60 });
            Assert.True(result.Success, result.Message + " | " + string.Join(" ; ", result.Warnings));
            Assert.Equal("edge", result.Method);
            Assert.True(new FileInfo(pdf).Length > 500);
            byte[] head = File.ReadAllBytes(pdf).Take(5).ToArray();
            Assert.Equal("%PDF-", Encoding.ASCII.GetString(head));
        }
    }
}
