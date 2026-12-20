using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using DuckLens.Core;
using DuckLens.Core.Engine;
using MiniExcelLibs;

namespace DuckLens.Tests
{
    public class EngineAndFormatsTests : IDisposable
    {
        private readonly string _workDir;

        static EngineAndFormatsTests()
        {
            Encoding.RegisterProvider(CodePagesEncodingProvider.Instance);
        }

        public EngineAndFormatsTests()
        {
            _workDir = Path.Combine(Path.GetTempPath(), "DuckLensTests_" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(_workDir);
        }

        public void Dispose()
        {
            try { if (Directory.Exists(_workDir)) Directory.Delete(_workDir, true); } catch { }
        }

        private string WriteTempFile(string name, byte[] bytes)
        {
            string p = Path.Combine(_workDir, name);
            File.WriteAllBytes(p, bytes);
            return p;
        }

        private static string ComputeSha256(string path)
        {
            using (var sha = SHA256.Create())
            using (var fs = File.OpenRead(path))
                return Convert.ToHexString(sha.ComputeHash(fs));
        }

        private string CreateMultiSheetXlsx(string name)
        {
            string path = Path.Combine(_workDir, name);
            var orders = new List<Dictionary<string, object>>
            {
                new Dictionary<string, object> { ["单号"] = "00012345", ["长编号"] = "123456789012345678", ["SKU"] = "SKU-A", ["金额"] = "100.50", ["BU"] = "华东" },
                new Dictionary<string, object> { ["单号"] = "00012346", ["长编号"] = "987654321098765432", ["SKU"] = "SKU-B", ["金额"] = "200.00", ["BU"] = "华南" },
                new Dictionary<string, object> { ["单号"] = "00012347", ["长编号"] = "111122223333444455", ["SKU"] = "SKU-MISSING", ["金额"] = "50.25", ["BU"] = "华东" }
            };
            var mapping = new List<Dictionary<string, object>>
            {
                new Dictionary<string, object> { ["SKU"] = "SKU-A", ["产品名"] = "纯生啤酒" },
                new Dictionary<string, object> { ["SKU"] = "SKU-B", ["产品名"] = "特醇啤酒" }
            };

            var sheets = new Dictionary<string, object>
            {
                ["订单明细"] = orders,
                ["SKU映射"] = mapping
            };
            MiniExcel.SaveAs(path, sheets, overwriteFile: true);
            return path;
        }

        [Fact]
        public void Session_DisablesAutoInstallAndAutoLoadExtensions()
        {
            using (var session = new DuckSession(Path.Combine(_workDir, "temp")))
            {
                var runner = new QueryRunner(session);
                var page = runner.ExecutePage("SELECT current_setting('autoinstall_known_extensions') AS ai, current_setting('autoload_known_extensions') AS al");
                Assert.Single(page.Rows);
                Assert.Equal("false", page.Rows[0][0]);
                Assert.Equal("false", page.Rows[0][1]);
            }
        }

        [Fact]
        public void AttachCsv_AllText_PreservesLeadingZerosAnd18DigitIds_SourceReadOnly()
        {
            string csv = "单号,长单号,金额\r\n00012345,123456789012345678,100.50\r\n00000007,999999999999999999,20.00\r\n";
            string path = WriteTempFile("orders_utf8.csv", new UTF8Encoding(true).GetBytes(csv));
            string hashBefore = ComputeSha256(path);
            DateTime mtimeBefore = File.GetLastWriteTimeUtc(path);

            using (var session = new DuckSession(Path.Combine(_workDir, "temp")))
            {
                var table = session.AttachFile(path, new AttachOptions { AllText = true });
                Assert.Equal("t1", table.Alias);
                Assert.Equal(2, table.RowCount);
                Assert.All(table.Columns, c => Assert.Equal("VARCHAR", c.DataType));

                var runner = new QueryRunner(session);
                var page = runner.ExecutePage("SELECT \"单号\", \"长单号\" FROM t1 ORDER BY \"单号\"");
                Assert.Equal("00000007", page.Rows[0][0]);
                Assert.Equal("999999999999999999", page.Rows[0][1]);
                Assert.Equal("00012345", page.Rows[1][0]);
                Assert.Equal("123456789012345678", page.Rows[1][1]);
            }

            Assert.Equal(hashBefore, ComputeSha256(path));
            Assert.Equal(mtimeBefore, File.GetLastWriteTimeUtc(path));
        }

        [Fact]
        public void AttachGbkCsv_DecodesChineseWithoutModifyingSource()
        {
            string content = "单号,客户名称,大区\r\n00088801,深圳经销商,华南\r\n00088802,上海商贸,华东\r\n";
            string path = WriteTempFile("sales_gbk.csv", Encoding.GetEncoding("GB18030").GetBytes(content));
            string hashBefore = ComputeSha256(path);

            using (var session = new DuckSession(Path.Combine(_workDir, "temp")))
            {
                var table = session.AttachFile(path, new AttachOptions { AllText = true });
                Assert.Equal("gb18030", table.EncodingName);
                Assert.Equal(2, table.RowCount);

                var runner = new QueryRunner(session);
                var page = runner.ExecutePage("SELECT \"客户名称\" FROM t1 WHERE \"大区\" = '华南'");
                Assert.Single(page.Rows);
                Assert.Equal("深圳经销商", page.Rows[0][0]);
            }

            Assert.Equal(hashBefore, ComputeSha256(path));
        }

        [Fact]
        public void AttachMultiSheetXlsx_AndCrossTableLeftJoinReconciliation()
        {
            string xlsxPath = CreateMultiSheetXlsx("TableEntityMetadata_Demo.xlsx");
            string hashBefore = ComputeSha256(xlsxPath);

            var sheets = ExcelBridge.ListSheets(xlsxPath);
            Assert.Equal(2, sheets.Count);
            Assert.Equal("订单明细", sheets[0].Name);
            Assert.Equal("SKU映射", sheets[1].Name);

            // 再造一个 GBK CSV 做跨文件 LEFT JOIN 对账
            string csvPath = WriteTempFile("master_gbk.csv",
                Encoding.GetEncoding("GB18030").GetBytes("SKU,渠道\r\nSKU-A,KA\r\nSKU-B,流通\r\n"));

            using (var session = new DuckSession(Path.Combine(_workDir, "temp")))
            {
                var t1 = session.AttachFile(xlsxPath, new AttachOptions { SheetName = "订单明细", AllText = true });
                var t2 = session.AttachFile(xlsxPath, new AttachOptions { SheetName = "SKU映射", AllText = true });
                var t3 = session.AttachFile(csvPath, new AttachOptions { AllText = true });

                Assert.Equal("t1", t1.Alias);
                Assert.Equal("t2", t2.Alias);
                Assert.Equal("t3", t3.Alias);
                Assert.Equal(3, t1.RowCount);
                Assert.Equal(2, t2.RowCount);

                var runner = new QueryRunner(session);
                var joinPage = runner.ExecutePage(@"
SELECT a.""单号"", a.""长编号"", a.SKU, b.""产品名"", c.""渠道""
FROM t1 a
LEFT JOIN t2 b ON a.SKU = b.SKU
LEFT JOIN t3 c ON a.SKU = c.SKU
ORDER BY a.""单号""");

                Assert.Equal(3, joinPage.TotalRows);
                Assert.Equal("00012345", joinPage.Rows[0][0]);
                Assert.Equal("123456789012345678", joinPage.Rows[0][1]);
                Assert.Equal("纯生啤酒", joinPage.Rows[0][3]);
                Assert.Equal("KA", joinPage.Rows[0][4]);
                Assert.Null(joinPage.Rows[2][3]); // SKU-MISSING 未映射
                Assert.Null(joinPage.Rows[2][4]);
            }

            Assert.Equal(hashBefore, ComputeSha256(xlsxPath));
        }

        [Fact]
        public void AttachTsvParquetJsonJsonl_AllWorkOffline()
        {
            string tsvPath = WriteTempFile("items.tsv", new UTF8Encoding(false).GetBytes("id\tname\n001\tAlpha\n002\tBeta\n"));
            string jsonPath = WriteTempFile("items.json", new UTF8Encoding(false).GetBytes("[{\"id\":\"001\",\"tag\":\"ok\"},{\"id\":\"002\",\"tag\":\"new\"}]"));
            string jsonlPath = WriteTempFile("items.jsonl", new UTF8Encoding(false).GetBytes("{\"id\":\"001\",\"score\":10}\n{\"id\":\"002\",\"score\":20}\n"));
            string parquetPath = Path.Combine(_workDir, "items.parquet");

            using (var session = new DuckSession(Path.Combine(_workDir, "temp")))
            {
                var tTsv = session.AttachFile(tsvPath, new AttachOptions { AllText = true });
                var tJson = session.AttachFile(jsonPath, new AttachOptions { AllText = true });
                var tJsonl = session.AttachFile(jsonlPath, new AttachOptions { AllText = true });

                var runner = new QueryRunner(session);
                runner.ExecutePage($"COPY (SELECT * FROM {tTsv.Alias}) TO {SqlIdentifier.QuoteFilePath(parquetPath)} (FORMAT PARQUET)");
                var tPq = session.AttachFile(parquetPath, new AttachOptions { AllText = true });

                Assert.Equal(2, tTsv.RowCount);
                Assert.Equal(2, tJson.RowCount);
                Assert.Equal(2, tJsonl.RowCount);
                Assert.Equal(2, tPq.RowCount);

                var res = runner.ExecutePage($"SELECT p.id, p.name, j.tag, l.score FROM {tPq.Alias} p JOIN {tJson.Alias} j ON p.id = j.id JOIN {tJsonl.Alias} l ON p.id = l.id ORDER BY p.id");
                Assert.Equal("001", res.Rows[0][0]);
                Assert.Equal("Alpha", res.Rows[0][1]);
                Assert.Equal("ok", res.Rows[0][2]);
                Assert.Equal("10", res.Rows[0][3]);
            }
        }

        [Fact]
        public void AttachLegacyXls_ThrowsFriendlyException()
        {
            string fakeXls = WriteTempFile("old.xls", new byte[] { 0xD0, 0xCF, 0x11, 0xE0 });
            using (var session = new DuckSession(Path.Combine(_workDir, "temp")))
            {
                var ex = Assert.Throws<FriendlyException>(() => session.AttachFile(fakeXls));
                Assert.Contains(".xlsx", ex.Message);
            }
        }

        [Fact]
        public void QueryRunner_PagingAndDuplicateColumnsAndFriendlyErrors()
        {
            using (var session = new DuckSession(Path.Combine(_workDir, "temp")))
            {
                var runner = new QueryRunner(session);
                var p0 = runner.ExecutePage("SELECT i AS id, 'row_' || i AS label FROM range(5500) t(i)", 0, 2000);
                Assert.Equal(5500, p0.TotalRows);
                Assert.Equal(3, p0.TotalPages);
                Assert.Equal(2000, p0.Rows.Count);
                Assert.True(p0.HasNextPage);
                Assert.False(p0.HasPrevPage);

                var p2 = runner.ExecutePage("SELECT i AS id, 'row_' || i AS label FROM range(5500) t(i)", 2, 2000);
                Assert.Equal(1500, p2.Rows.Count);
                Assert.Equal("4000", p2.Rows[0][0]);
                Assert.False(p2.HasNextPage);
                Assert.True(p2.HasPrevPage);

                var dupCols = runner.ExecutePage("SELECT 1 AS id, 2 AS id");
                Assert.Equal(new[] { "id", "id_1" }, dupCols.Columns.Select(c => c.Name).ToArray());

                var missingTable = Assert.Throws<FriendlyException>(() => runner.ExecutePage("SELECT * FROM no_such_table"));
                Assert.Contains("提示", missingTable.Message);
            }
        }

        [Fact]
        public void QueryRunner_CancelsSlowQueryPromptly()
        {
            using (var session = new DuckSession(Path.Combine(_workDir, "temp")))
            {
                var runner = new QueryRunner(session);
                using (var cts = new CancellationTokenSource(TimeSpan.FromMilliseconds(250)))
                {
                    var start = DateTime.UtcNow;
                    Assert.ThrowsAny<OperationCanceledException>(() =>
                        runner.ExecutePage("SELECT COUNT(*) FROM range(50000) a CROSS JOIN range(50000) b WHERE (a.range * 31 + b.range) % 7 = 0", 0, 2000, cts.Token));
                    Assert.True((DateTime.UtcNow - start).TotalSeconds < 5.0);
                }
            }
        }

        [Fact]
        public async Task Session_SerializesOperations_DetachWaitsForRunningQuery()
        {
            string path = WriteTempFile("serial.csv", new UTF8Encoding(false).GetBytes("a,b\n1,2\n3,4\n"));
            using (var session = new DuckSession(Path.Combine(_workDir, "temp")))
            {
                var t = session.AttachFile(path, new AttachOptions { AllText = true });
                var runner = new QueryRunner(session);
                using (var cts = new CancellationTokenSource(TimeSpan.FromMilliseconds(400)))
                {
                    var queryTask = Task.Run(() => runner.ExecutePage(
                        "SELECT COUNT(*) FROM range(30000) a CROSS JOIN range(30000) b WHERE (a.range * 31 + b.range) % 7 = 0", 0, 10, cts.Token));
                    await Task.Delay(80);
                    var detachTask = Task.Run(() => session.Detach(t.Alias));
                    await Task.Delay(100);
                    // 查询仍占用连接闸门时，移除挂接必须排队等待，不能并发操作同一连接
                    Assert.False(detachTask.IsCompleted);
                    await Assert.ThrowsAnyAsync<OperationCanceledException>(() => queryTask);
                    var finished = await Task.WhenAny(detachTask, Task.Delay(5000));
                    Assert.Same(detachTask, finished);
                    Assert.True(await detachTask);
                    Assert.Empty(session.Tables);
                }
            }
        }

        [Fact]
        public void Reattach_FailureRemovesGhostTable()
        {
            string csv = WriteTempFile("seed.csv", new UTF8Encoding(false).GetBytes("id\n1\n"));
            string parquet = Path.Combine(_workDir, "ghost.parquet");
            using (var session = new DuckSession(Path.Combine(_workDir, "temp")))
            {
                var runner = new QueryRunner(session);
                session.AttachFile(csv, new AttachOptions { AllText = true });
                runner.ExecutePage($"COPY (SELECT 1 AS id) TO {SqlIdentifier.QuoteFilePath(parquet)} (FORMAT PARQUET)");
                var tPq = session.AttachFile(parquet, new AttachOptions { AllText = true });
                Assert.Contains(session.Tables, x => x.Alias == tPq.Alias);

                // 破坏源文件：重挂时 FileLoader 会先 DROP 旧视图，再因无法读取 parquet 失败
                File.WriteAllBytes(parquet, new byte[] { 1, 2, 3, 4, 5, 6, 7, 8, 9, 10 });
                Assert.ThrowsAny<Exception>(() => session.Reattach(tPq.Alias, true));

                // 不得留下打不开的“幽灵表”
                Assert.DoesNotContain(
                    session.Tables,
                    x => string.Equals(x.Alias, tPq.Alias, StringComparison.OrdinalIgnoreCase));
                Assert.Throws<FriendlyException>(() => runner.ExecutePage($"SELECT * FROM {tPq.Alias}"));
            }
        }

        [Fact]
        public void Reattach_TogglesAllTextMode()
        {
            string path = WriteTempFile("reattach.csv", new UTF8Encoding(false).GetBytes("code,qty\n00123,10\n00456,20\n"));
            using (var session = new DuckSession(Path.Combine(_workDir, "temp")))
            {
                var t = session.AttachFile(path, new AttachOptions { AllText = true });
                Assert.Equal("VARCHAR", t.Columns[0].DataType);

                var re = session.Reattach(t.Alias, allText: false);
                Assert.False(re.AllText);
                Assert.NotEqual("VARCHAR", re.Columns[1].DataType);
            }
        }

        [Fact]
        public void QueryRunner_PreStatements_KnownTotalPaging_AndParenthesizedQuery()
        {
            using (var session = new DuckSession(Path.Combine(_workDir, "temp")))
            {
                var runner = new QueryRunner(session);
                string script = "CREATE TEMP TABLE tt AS SELECT range AS id FROM range(5); SELECT id FROM tt ORDER BY id;";
                var p = runner.ExecutePage(script, 0, 2);
                Assert.Equal(1, p.PreStatementCount);
                Assert.Equal(5, p.TotalRows);
                Assert.Equal(2, p.Rows.Count);
                Assert.True(p.HasNextPage);

                var p2 = runner.ExecutePage(script, 1, 2, default, p.TotalRows);
                Assert.Equal(0, p2.PreStatementCount); // 翻页复用首页已建好的临时表，不再重复执行前置语句
                Assert.Equal(5, p2.TotalRows);
                Assert.Equal("2", p2.Rows[0][0]);
                Assert.True(p2.HasNextPage);

                var paren = runner.ExecutePage("(SELECT 1 AS a) UNION ALL (SELECT 2 AS a)", 0, 10);
                Assert.True(paren.IsSelectLike);
                Assert.Equal(2, paren.TotalRows);

                var dollar = runner.ExecutePage("SELECT $$x;y$$ AS v");
                Assert.Equal("x;y", dollar.Rows[0][0]);
            }
        }
    }
}
