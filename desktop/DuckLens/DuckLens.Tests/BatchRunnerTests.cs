using System;
using System.IO;
using System.Linq;
using System.Text;
using DuckLens.Core;
using DuckLens.Core.Engine;

namespace DuckLens.Tests
{
    public class BatchRunnerTests : IDisposable
    {
        private readonly string _dir;

        public BatchRunnerTests()
        {
            _dir = Path.Combine(Path.GetTempPath(), "DuckLensBatchTests_" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(_dir);
        }

        public void Dispose()
        {
            try { if (Directory.Exists(_dir)) Directory.Delete(_dir, true); } catch { }
        }

        [Fact]
        public void IsBatchInvocation_DetectsBatchFlagsOnly()
        {
            Assert.True(BatchRunner.IsBatchInvocation(new[] { "--sql", "q.sql" }));
            Assert.True(BatchRunner.IsBatchInvocation(new[] { "--sql=q.sql" }));
            Assert.True(BatchRunner.IsBatchInvocation(new[] { "--help" }));
            Assert.False(BatchRunner.IsBatchInvocation(Array.Empty<string>()));
            Assert.False(BatchRunner.IsBatchInvocation(new[] { @"C:\data\a.xlsx" }));
            Assert.False(BatchRunner.IsBatchInvocation(new[] { @"C:\data\s.ducklens.json" }));
        }

        [Fact]
        public void ParseArgs_ParsesInputsAliasesAndOptions()
        {
            string sql = Path.Combine(_dir, "q.sql");
            string a = Path.Combine(_dir, "a.csv");
            string b = Path.Combine(_dir, "b.xlsx");
            File.WriteAllText(sql, "SELECT 1");
            File.WriteAllText(a, "x\n1\n");
            File.WriteAllText(b, "fake");

            var opt = BatchRunner.ParseArgs(new[]
            {
                "--sql", sql,
                "--input", a,
                "--input=t1=" + b,
                "--out", Path.Combine(_dir, "o.csv"),
                "--sheet=Sheet2",
                "--encoding", "gb18030",
                "--infer-types"
            });

            Assert.Equal(sql, opt.SqlPath);
            Assert.Equal(2, opt.Inputs.Count);
            Assert.Null(opt.Inputs[0].Alias);
            Assert.Equal(a, opt.Inputs[0].Path);
            Assert.Equal("t1", opt.Inputs[1].Alias);
            Assert.Equal(b, opt.Inputs[1].Path);
            Assert.Equal("Sheet2", opt.SheetName);
            Assert.Equal("gb18030", opt.EncodingName);
            Assert.False(opt.AllText);
        }

        [Fact]
        public void ParseArgs_RejectsMissingOrInvalidArguments()
        {
            string sql = Path.Combine(_dir, "q.sql");
            File.WriteAllText(sql, "SELECT 1");

            var exNoSql = Assert.Throws<FriendlyException>(() =>
                BatchRunner.ParseArgs(new[] { "--out", Path.Combine(_dir, "o.csv") }));
            Assert.Contains("--sql", exNoSql.Message);

            Assert.Throws<FriendlyException>(() =>
                BatchRunner.ParseArgs(new[] { "--sql", sql }));

            var exExt = Assert.Throws<FriendlyException>(() =>
                BatchRunner.ParseArgs(new[] { "--sql", sql, "--out", Path.Combine(_dir, "o.txt") }));
            Assert.Contains(".csv", exExt.Message);

            Assert.Throws<FriendlyException>(() =>
                BatchRunner.ParseArgs(new[] { "--sql", sql, "--out", Path.Combine(_dir, "o.csv"), "--unknown", "x" }));

            string csv = Path.Combine(_dir, "a.csv");
            File.WriteAllText(csv, "x\n1\n");
            var exDup = Assert.Throws<FriendlyException>(() =>
                BatchRunner.ParseArgs(new[]
                {
                    "--sql", sql, "--out", Path.Combine(_dir, "o.csv"),
                    "--input", "t1=" + csv, "--input", "t1=" + csv
                }));
            Assert.Contains("重复", exDup.Message);

            var exMissing = Assert.Throws<FriendlyException>(() =>
                BatchRunner.ParseArgs(new[]
                {
                    "--sql", sql, "--out", Path.Combine(_dir, "o.csv"),
                    "--input", Path.Combine(_dir, "missing.csv")
                }));
            Assert.Contains("不存在", exMissing.Message);
        }

        [Fact]
        public void Run_AttachesCsvExportsUtf8BomCsvAndKeepsLeadingZeros()
        {
            string a = Path.Combine(_dir, "a.csv");
            string b = Path.Combine(_dir, "b.csv");
            string sql = Path.Combine(_dir, "q.sql");
            string outCsv = Path.Combine(_dir, "out.csv");
            File.WriteAllText(a, "id,code\n001,00012345\n002,00067890\n", new UTF8Encoding(false));
            File.WriteAllText(b, "id,name\n001,华东\n002,华南\n", new UTF8Encoding(false));
            File.WriteAllText(sql,
                "SELECT a.id, a.code, b.name\nFROM t1 a JOIN t2 b ON a.id = b.id\nORDER BY a.id;",
                new UTF8Encoding(false));

            var opt = BatchRunner.ParseArgs(new[] { "--sql", sql, "--input", a, "--input", b, "--out", outCsv });
            var result = BatchRunner.Run(opt, Path.Combine(_dir, "temp"));

            Assert.Equal(outCsv, result.OutputPath);
            Assert.Equal(2, result.Rows);
            Assert.Equal(new[] { "t1", "t2" }, result.Aliases.ToArray());
            Assert.True(File.Exists(outCsv));

            byte[] bytes = File.ReadAllBytes(outCsv);
            Assert.True(bytes.Length > 3 && bytes[0] == 0xEF && bytes[1] == 0xBB && bytes[2] == 0xBF);
            string text = Encoding.UTF8.GetString(bytes, 3, bytes.Length - 3);
            string[] lines = text.Split(new[] { "\r\n" }, StringSplitOptions.RemoveEmptyEntries);
            Assert.Equal(3, lines.Length);
            Assert.Equal("id,code,name", lines[0]);
            Assert.Equal("001,00012345,华东", lines[1]);
            Assert.Equal("002,00067890,华南", lines[2]);
        }

        [Fact]
        public void Run_SupportsAliasInputXlsxOutputAndOverwrites()
        {
            string a = Path.Combine(_dir, "sales.csv");
            string sql = Path.Combine(_dir, "q.sql");
            string outXlsx = Path.Combine(_dir, "out.xlsx");
            File.WriteAllText(a, "bu,amt\n华东,10\n华东,20\n华南,5\n", new UTF8Encoding(false));
            File.WriteAllText(sql, "SELECT bu, SUM(CAST(amt AS BIGINT)) AS total FROM s GROUP BY bu ORDER BY bu;", new UTF8Encoding(false));

            var opt = BatchRunner.ParseArgs(new[]
            {
                "--sql", sql, "--input", "s=" + a, "--out", outXlsx
            });
            var result = BatchRunner.Run(opt, Path.Combine(_dir, "temp"));
            Assert.Equal(new[] { "s" }, result.Aliases.ToArray());
            Assert.Equal(2, result.Rows);
            Assert.True(File.Exists(outXlsx));
            Assert.True(new FileInfo(outXlsx).Length > 100);

            // 第二次导到同一路径应覆盖而不是追加序号
            var again = BatchRunner.Run(opt, Path.Combine(_dir, "temp"));
            Assert.Equal(outXlsx, again.OutputPath);
            Assert.False(File.Exists(Path.Combine(_dir, "out (2).xlsx")));
        }

        [Fact]
        public void Run_InvalidSqlThrowsFriendlyExceptionAndLeavesNoOutput()
        {
            string a = Path.Combine(_dir, "a.csv");
            string sql = Path.Combine(_dir, "bad.sql");
            string outCsv = Path.Combine(_dir, "bad.csv");
            File.WriteAllText(a, "x\n1\n", new UTF8Encoding(false));
            File.WriteAllText(sql, "SELECT * FROM no_such_table;", new UTF8Encoding(false));

            var opt = BatchRunner.ParseArgs(new[] { "--sql", sql, "--input", a, "--out", outCsv });
            var ex = Assert.Throws<FriendlyException>(() => BatchRunner.Run(opt, Path.Combine(_dir, "temp")));
            Assert.Contains("no_such_table", ex.Message);
            Assert.False(File.Exists(outCsv));
        }
    }
}
