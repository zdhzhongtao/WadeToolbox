using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using DuckLens.Core;
using DuckLens.Core.Engine;
using DuckLens.Core.Export;
using DuckLens.Core.Persistence;

namespace DuckLens.Tests
{
    public sealed class ReviewFixTests : IDisposable
    {
        private readonly string _dir;
        private readonly string _temp;

        public ReviewFixTests()
        {
            _dir = Path.Combine(Path.GetTempPath(), "DuckLensReview_" + Guid.NewGuid().ToString("N"));
            _temp = Path.Combine(_dir, "temp");
            Directory.CreateDirectory(_dir);
        }

        public void Dispose()
        {
            try { if (Directory.Exists(_dir)) Directory.Delete(_dir, true); } catch { }
        }

        [Fact]
        public void ExportAfterPageZeroDoesNotReexecuteCreateTempTable()
        {
            string csv = Path.Combine(_dir, "a.csv");
            File.WriteAllText(csv, "id,amt\n1,10\n2,20\n", new UTF8Encoding(false));
            string output = Path.Combine(_dir, "out.csv");
            string script = "CREATE TEMP TABLE tt AS SELECT id, amt FROM t1; SELECT * FROM tt ORDER BY id;";

            using (var session = new DuckSession(_temp))
            {
                session.AttachFile(csv);
                var runner = new QueryRunner(session);
                // 首页执行会创建 TEMP TABLE
                var page = runner.ExecutePage(script, 0, 2000);
                Assert.Equal(2, page.TotalRows);
                // 导出再执行同一脚本：不应因 CREATE TEMP TABLE 已存在而失败
                string exported = runner.ExportToCsv(script, output, ensureUnique: false);
                Assert.True(File.Exists(exported));
                Assert.Contains("1,10", File.ReadAllText(exported));
            }
        }

        [Fact]
        public void ExportRejectsNonResultStatement()
        {
            string csv = Path.Combine(_dir, "a.csv");
            File.WriteAllText(csv, "id\n1\n", new UTF8Encoding(false));
            using (var session = new DuckSession(_temp))
            {
                session.AttachFile(csv);
                var runner = new QueryRunner(session);
                var ex = Assert.Throws<FriendlyException>(() =>
                    runner.ExportToCsv("CREATE TEMP TABLE x AS SELECT 1;", Path.Combine(_dir, "o.csv"), ensureUnique: false));
                Assert.Contains("不返回结果集", ex.Message);
            }
        }

        [Fact]
        public void BatchExplicitAliasNotStolenByEarlierAutoAlias()
        {
            string a = Path.Combine(_dir, "a.csv");
            string b = Path.Combine(_dir, "b.csv");
            string sql = Path.Combine(_dir, "q.sql");
            string outCsv = Path.Combine(_dir, "o.csv");
            File.WriteAllText(a, "v\nAAA\n", new UTF8Encoding(false));
            File.WriteAllText(b, "v\nBBB\n", new UTF8Encoding(false));
            File.WriteAllText(sql, "SELECT v FROM t1;", new UTF8Encoding(false));

            var opt = BatchRunner.ParseArgs(new[]
            {
                "--sql", sql,
                "--input", a,
                "--input", "t1=" + b,
                "--out", outCsv
            });
            var result = BatchRunner.Run(opt, _temp);
            // 显式 t1 必须绑定 b.csv，而不是被前面无别名输入抢占
            string text = File.ReadAllText(outCsv);
            Assert.Contains("BBB", text);
            Assert.DoesNotContain("AAA", text);
            Assert.Contains("t1", result.Aliases);
        }

        [Fact]
        public async Task DisposeIsSafeWhileQueryRunning()
        {
            var session = new DuckSession(_temp);
            try
            {
                var runner = new QueryRunner(session);
                Task<QueryResultPage> slow = Task.Run(() =>
                    runner.ExecutePage("SELECT COUNT(*) FROM range(50000000) a, range(10) b", 0, 100));
                await Task.Delay(50);
                // Dispose 不应在查询进行中释放原生连接导致崩溃；最多等待闸门
                session.Dispose();
                try { await slow.WaitAsync(TimeSpan.FromSeconds(15)); } catch (Exception) { }
            }
            finally
            {
                session.Dispose();
            }
        }

        [Fact]
        public void ValueFormatterFormatsNestedCollections()
        {
            string list = ValueFormatter.FormatCell(new List<object> { 1, "x", null });
            Assert.Equal("[1, \"x\", null]", list);
            var dict = new Dictionary<string, object> { ["k"] = 2 };
            Assert.Equal("{\"k\": 2}", ValueFormatter.FormatCell(dict));
        }

        [Fact]
        public void IsResultSetQueryHandlesWithWritesAndReturning()
        {
            Assert.True(SqlScriptHelper.IsResultSetQuery("WITH x AS (SELECT 1) SELECT * FROM x"));
            Assert.False(SqlScriptHelper.IsResultSetQuery("WITH x AS (SELECT 1) INSERT INTO y SELECT * FROM x"));
            Assert.True(SqlScriptHelper.IsResultSetQuery("WITH x AS (SELECT 1) DELETE FROM y WHERE id IN (SELECT * FROM x) RETURNING id"));
            Assert.True(SqlScriptHelper.IsResultSetQuery("INSERT INTO y VALUES (1) RETURNING id"));
            Assert.False(SqlScriptHelper.IsResultSetQuery("INSERT INTO y VALUES (1)"));
        }

        [Fact]
        public void EncodingDetectorDetectsBomlessUtf16()
        {
            byte[] bytes = Encoding.Unicode.GetBytes("hello,world\n1,2\n");
            string text = EncodingDetector.DecodeSampleAuto(bytes, truncated: false, out string enc);
            Assert.Equal("utf-16le", enc);
            Assert.StartsWith("hello,world", text);
        }

        [Fact]
        public void WorkspaceSessionDoesNotSerializeFileExists()
        {
            string path = Path.Combine(_dir, "s.ducklens.json");
            var session = new WorkspaceSession
            {
                Files = new List<SessionFileEntry> { new SessionFileEntry { FilePath = "C:\\data\\a.csv", Alias = "t1" } }
            };
            session.Save(path);
            string json = File.ReadAllText(path);
            Assert.DoesNotContain("fileExists", json, StringComparison.OrdinalIgnoreCase);
        }

        [Fact]
        public void ColumnProfilerUsesNumericExtremesInAllTextMode()
        {
            string csv = Path.Combine(_dir, "nums.csv");
            File.WriteAllText(csv, "amt\n9\n10\n100\n", new UTF8Encoding(false));
            using (var session = new DuckSession(_temp))
            {
                var t = session.AttachFile(csv, new AttachOptions { AllText = true });
                var profile = new QueryRunner(session).ProfileColumn(t.Alias, "amt", "VARCHAR", 10);
                Assert.True(profile.NumericExtremes);
                Assert.Equal("9", profile.MinValue);
                Assert.Equal("100", profile.MaxValue);
                Assert.Equal("9", profile.ShortestValue);
                Assert.Equal("100", profile.LongestValue);
            }
        }
    }
}
