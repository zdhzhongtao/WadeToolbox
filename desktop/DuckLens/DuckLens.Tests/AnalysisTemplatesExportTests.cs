using System;
using System.IO;
using System.Linq;
using System.Text;
using DuckLens.Core;
using DuckLens.Core.Engine;
using DuckLens.Core.Export;
using DuckLens.Core.Templates;
using ExcelDataReader;

namespace DuckLens.Tests
{
    public class AnalysisTemplatesExportTests : IDisposable
    {
        private readonly string _workDir;

        static AnalysisTemplatesExportTests()
        {
            Encoding.RegisterProvider(CodePagesEncodingProvider.Instance);
        }

        public AnalysisTemplatesExportTests()
        {
            _workDir = Path.Combine(Path.GetTempPath(), "DuckLensExpTests_" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(_workDir);
        }

        public void Dispose()
        {
            try { if (Directory.Exists(_workDir)) Directory.Delete(_workDir, true); } catch { }
        }

        [Fact]
        public void ColumnProfiler_ComputesCountsNullsDistinctAndTop10()
        {
            string csv = "code,amt\nA,10\nA,20\nB,30\n,40\nA,50\n";
            string path = Path.Combine(_workDir, "prof.csv");
            File.WriteAllText(path, csv, new UTF8Encoding(false));

            using (var session = new DuckSession(Path.Combine(_workDir, "temp")))
            {
                var t = session.AttachFile(path, new AttachOptions { AllText = true });
                var runner = new QueryRunner(session);
                var profile = runner.ProfileColumn(t.Alias, "code", "VARCHAR", 10);

                Assert.Equal(5, profile.TotalRows);
                Assert.Equal(1, profile.NullCount);
                Assert.Equal(2, profile.DistinctCount);
                Assert.Equal("A", profile.TopValues[0].Value);
                Assert.Equal(3, profile.TopValues[0].Count);
                Assert.Contains(profile.TopValues, v => v.IsNull && v.Count == 1);
            }
        }

        [Fact]
        public void ReconcileTemplates_ExecuteAccuratelyOnRealData()
        {
            string csvA = Path.Combine(_workDir, "a.csv");
            string csvB = Path.Combine(_workDir, "b.csv");
            File.WriteAllText(csvA, "id,bu,amount,EntityName\n001,华东,100,SalesOrder\n001,华东,50,SalesOrder\n002,华南,200,PurchTable\n", new UTF8Encoding(false));
            File.WriteAllText(csvB, "id,bu,amount,EntityName\n001,华东,120,SalesOrder\n003,华北,300,CustTable\n", new UTF8Encoding(false));

            using (var session = new DuckSession(Path.Combine(_workDir, "temp")))
            {
                var a = session.AttachFile(csvA, new AttachOptions { AllText = true });
                var b = session.AttachFile(csvB, new AttachOptions { AllText = true });
                var runner = new QueryRunner(session);

                var dup = runner.ExecutePage(ReconcileTemplateBuilder.DuplicateKeys(a, new[] { "id" }));
                Assert.Single(dup.Rows);
                Assert.Equal("001", dup.Rows[0][0]);
                Assert.Equal("2", dup.Rows[0][1]);

                var diffOnlyA = runner.ExecutePage(ReconcileTemplateBuilder.KeyDiff(a, b, new[] { "id" }, null, "onlyA"));
                Assert.Single(diffOnlyA.Rows);
                Assert.Equal("002", diffOnlyA.Rows[0][0]);

                var diffBoth = runner.ExecutePage(ReconcileTemplateBuilder.KeyDiff(a, b, new[] { "id" }, null, "both"));
                Assert.Equal(2, diffBoth.TotalRows);

                var gsum = runner.ExecutePage(ReconcileTemplateBuilder.GroupSumDiff(a, b, new[] { "bu" }, "amount"));
                Assert.Equal(3, gsum.TotalRows);

                var meta = runner.ExecutePage(ReconcileTemplateBuilder.D365MetadataSearch(a, "purch"));
                Assert.Single(meta.Rows);
                Assert.Equal("002", meta.Rows[0][0]);

                var leftJoin = runner.ExecutePage(ReconcileTemplateBuilder.LeftJoinSkeleton(a, b));
                Assert.Equal(3, leftJoin.TotalRows);

                var nullAudit = runner.ExecutePage(ReconcileTemplateBuilder.NullRateAudit(a));
                Assert.Equal(4, nullAudit.TotalRows);

                var summarize = runner.ExecutePage(ReconcileTemplateBuilder.SummarizeTable(a));
                Assert.Equal(4, summarize.TotalRows);
            }
        }

        [Fact]
        public void CsvBomExporter_WritesUtf8Bom_ShieldsFormulas_AutoNumbersDuplicates()
        {
            string target = Path.Combine(_workDir, "out.csv");
            File.WriteAllText(target, "existing", Encoding.UTF8);

            using (var session = new DuckSession(Path.Combine(_workDir, "temp")))
            {
                var runner = new QueryRunner(session);
                string saved = runner.ExportToCsv(
                    "SELECT '00012345' AS id, '123456789012345678' AS long_id, '青岛' AS city, '=CMD()' AS formula, '-100' AS neg",
                    target,
                    ensureUnique: true,
                    shieldFormulas: true);

                Assert.EndsWith("out (1).csv", saved);
                Assert.Equal("existing", File.ReadAllText(target));

                byte[] bytes = File.ReadAllBytes(saved);
                Assert.True(bytes.Length >= 3 && bytes[0] == 0xEF && bytes[1] == 0xBB && bytes[2] == 0xBF);

                string content = new UTF8Encoding(false).GetString(bytes, 3, bytes.Length - 3);
                Assert.Contains("00012345", content);
                Assert.Contains("123456789012345678", content);
                Assert.Contains("青岛", content);
                Assert.Contains("'=CMD()", content);
                Assert.Contains(",-100", content);
            }
        }

        [Fact]
        public void XlsxExporter_StreamsAndPreservesLeadingZerosAndLongNumbers()
        {
            string target = Path.Combine(_workDir, "export.xlsx");
            File.WriteAllText(target, "existing");

            using (var session = new DuckSession(Path.Combine(_workDir, "temp")))
            {
                var runner = new QueryRunner(session);
                string saved = runner.ExportToXlsx(
                    "SELECT '00012345' AS 单号, '123456789012345678' AS 长编号, '中文内容' AS 备注, 1 AS id, 2 AS id",
                    target,
                    ensureUnique: true);

                Assert.EndsWith("export (1).xlsx", saved);
                Assert.True(File.Exists(saved));

                using (var fs = File.OpenRead(saved))
                using (var reader = ExcelReaderFactory.CreateOpenXmlReader(fs))
                {
                    Assert.True(reader.Read());
                    Assert.Equal("单号", reader.GetString(0));
                    Assert.Equal("id_1", reader.GetString(4));

                    Assert.True(reader.Read());
                    Assert.Equal("00012345", Convert.ToString(reader.GetValue(0)));
                    Assert.Equal("123456789012345678", Convert.ToString(reader.GetValue(1)));
                    Assert.Equal("中文内容", Convert.ToString(reader.GetValue(2)));
                }
            }
        }

        [Fact]
        public void Formatters_Markdown_SqlIn_Json()
        {
            var headers = new[] { "单号", "名称" };
            var rows = new[]
            {
                new[] { "0001", "A|B" },
                new[] { "0002", "青岛'啤酒" }
            };

            string md = MarkdownTableFormatter.Format(headers, rows);
            Assert.Contains("| 单号 | 名称 |", md);
            Assert.Contains("A\\|B", md);

            string inSql = SqlInFormatter.Format(new[] { "0001", "0001", null, "", "O'Neil" });
            Assert.Equal("('0001', 'O''Neil')", inSql);

            string json = JsonResultFormatter.Format(headers, rows);
            Assert.Contains("\"单号\": \"0001\"", json);
            Assert.Contains("青岛'啤酒", json);
        }

        [Fact]
        public void Templates_EscapeIlikeWildcards_RejectMismatchedKeys_AndSumWithDecimal()
        {
            string csvA = Path.Combine(_workDir, "wa.csv");
            string csvB = Path.Combine(_workDir, "wb.csv");
            string csvC = Path.Combine(_workDir, "wc.csv");
            File.WriteAllText(csvA, "id,bu,amount,EntityName\n1,g,0.1,100% done\n2,g,0.2,a_b\n3,h,0.1,axb\n", new UTF8Encoding(false));
            File.WriteAllText(csvB, "id,bu,amount,EntityName\n1,g,0.1,100% done\n4,g,0.2,a_b\n2,h,0.2,axb\n", new UTF8Encoding(false));
            File.WriteAllText(csvC, "code,bu,amount\n1,g,0.1\n", new UTF8Encoding(false));

            using (var session = new DuckSession(Path.Combine(_workDir, "temp")))
            {
                var a = session.AttachFile(csvA, new AttachOptions { AllText = true });
                var b = session.AttachFile(csvB, new AttachOptions { AllText = true });
                var c = session.AttachFile(csvC, new AttachOptions { AllText = true });
                var runner = new QueryRunner(session);

                var pct = runner.ExecutePage(ReconcileTemplateBuilder.D365MetadataSearch(a, "%"));
                Assert.Single(pct.Rows);
                Assert.Equal("1", pct.Rows[0][0]);

                var under = runner.ExecutePage(ReconcileTemplateBuilder.D365MetadataSearch(a, "a_b"));
                Assert.Single(under.Rows);
                Assert.Equal("2", under.Rows[0][0]);

                // 0.1 + 0.2 与 0.3 经 DECIMAL 汇总应完全相等，只保留 h 组的真实差异
                var g = runner.ExecutePage(ReconcileTemplateBuilder.GroupSumDiff(a, b, new[] { "bu" }, "amount"));
                Assert.Single(g.Rows);
                Assert.Equal("h", g.Rows[0][0]);

                // B 表没有同名键列时不静默退到首列，而是明确报错
                var ex = Assert.Throws<InvalidOperationException>(() =>
                    ReconcileTemplateBuilder.KeyDiff(a, c, new[] { "id" }, null, "onany"));
                Assert.Contains("id", ex.Message);
            }
        }

        [Fact]
        public void FileNameHelper_MoveToUniqueNeverOverwritesExistingFiles()
        {
            string target = Path.Combine(_workDir, "x.csv");
            File.WriteAllText(target, "old");
            string t1 = Path.Combine(_workDir, "t1.tmp");
            string t2 = Path.Combine(_workDir, "t2.tmp");
            File.WriteAllText(t1, "new1");
            File.WriteAllText(t2, "new2");

            string r1 = FileNameHelper.MoveToUnique(t1, target, true);
            string r2 = FileNameHelper.MoveToUnique(t2, target, true);
            Assert.EndsWith("x (1).csv", r1);
            Assert.EndsWith("x (2).csv", r2);
            Assert.Equal("old", File.ReadAllText(target));
            Assert.Equal("new1", File.ReadAllText(r1));
            Assert.Equal("new2", File.ReadAllText(r2));
        }
    }
}
