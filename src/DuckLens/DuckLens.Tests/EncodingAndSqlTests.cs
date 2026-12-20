using System.Text;
using DuckLens.Core.Engine;

namespace DuckLens.Tests
{
    public class EncodingAndSqlTests
    {
        static EncodingAndSqlTests()
        {
            Encoding.RegisterProvider(CodePagesEncodingProvider.Instance);
        }

        [Fact]
        public void EncodingDetector_DetectsUtf8BomAndGb18030()
        {
            byte[] preamble = new UTF8Encoding(true).GetPreamble();
            byte[] body = new UTF8Encoding(false).GetBytes("单号,名称\r\n00012345,青岛啤酒\r\n");
            byte[] bomBytes = new byte[preamble.Length + body.Length];
            System.Array.Copy(preamble, 0, bomBytes, 0, preamble.Length);
            System.Array.Copy(body, 0, bomBytes, preamble.Length, body.Length);
            string bomText = EncodingDetector.DecodeSampleAuto(bomBytes, false, out string bomEnc);
            Assert.Equal("utf-8-bom", bomEnc);
            Assert.Contains("青岛啤酒", bomText);

            byte[] utf8Bytes = new UTF8Encoding(false).GetBytes("单号,名称\r\n00012345,嘉士伯\r\n");
            string utf8Text = EncodingDetector.DecodeSampleAuto(utf8Bytes, false, out string utf8Enc);
            Assert.Equal("utf-8", utf8Enc);
            Assert.Contains("嘉士伯", utf8Text);

            byte[] gbkBytes = Encoding.GetEncoding("GB18030").GetBytes("单号,客户名称\r\n00012345,华东经销商\r\n");
            string gbkText = EncodingDetector.DecodeSampleAuto(gbkBytes, false, out string gbkEnc);
            Assert.Equal("gb18030", gbkEnc);
            Assert.Contains("华东经销商", gbkText);
        }

        [Fact]
        public void EncodingDetector_DoesNotMisclassifyTruncatedUtf8AsGb18030()
        {
            // 故意截断末尾 3 字节中文字符的最后 1 字节
            byte[] full = new UTF8Encoding(false).GetBytes("列A,列B\n测试数据中文内容");
            byte[] truncated = new byte[full.Length - 1];
            System.Array.Copy(full, truncated, truncated.Length);

            string decoded = EncodingDetector.DecodeSampleAuto(truncated, true, out string enc);
            Assert.Equal("utf-8", enc);
            Assert.Contains("测试数据中文", decoded);
        }

        [Fact]
        public void EncodingDetector_DetectsDelimitersIgnoringQuotedContent()
        {
            Assert.Equal('\t', EncodingDetector.DetectDelimiter("a\tb\tc\n1\t\"x,y,z,w\"\t2\n", "data.tsv"));
            Assert.Equal(';', EncodingDetector.DetectDelimiter("a;b;c\n1;\"x,y\";2\n", "data.csv"));
            Assert.Equal('|', EncodingDetector.DetectDelimiter("a|b|c\n1|2|3\n", "data.txt"));
            Assert.Equal(',', EncodingDetector.DetectDelimiter("a,b,c\n1,2,3\n", "data.csv"));
        }

        [Fact]
        public void SqlIdentifier_DeduplicatesAndEscapes()
        {
            var dedup = SqlIdentifier.DeduplicateColumnNames(new[] { "ID", "ID", " id ", "", "单号\n编码" });
            Assert.Equal(new[] { "ID", "ID_1", "id_2", "列4", "单号 编码" }, dedup);

            Assert.Equal("\"a\"\"b\"", SqlIdentifier.Quote("a\"b"));
            Assert.Equal("'C:/tmp/测试.csv'", SqlIdentifier.QuoteFilePath(@"C:\tmp\测试.csv"));
            Assert.Equal("t3", AliasAllocator.AllocateNext(new[] { "t1", "t2" }));
        }

        [Fact]
        public void SqlScriptHelper_SplitsRespectingStringsAndComments()
        {
            string script = @"
-- 注释里带分号;
CREATE TEMP VIEW v AS SELECT 'a;b' AS x /* 块注释; */;
SELECT x FROM v WHERE x <> 'c;d';
";
            var stmts = SqlScriptHelper.SplitStatements(script);
            Assert.Equal(2, stmts.Count);
            Assert.False(SqlScriptHelper.IsResultSetQuery(stmts[0]));
            Assert.True(SqlScriptHelper.IsResultSetQuery(stmts[1]));
            Assert.True(SqlScriptHelper.CanWrapAsSubquery(stmts[1]));
            Assert.False(SqlScriptHelper.CanWrapAsSubquery("SUMMARIZE SELECT * FROM t1"));
        }

        [Fact]
        public void ValueFormatter_PreservesLeadingZerosAndLongNumbers()
        {
            Assert.Equal("00012345", ValueFormatter.FormatCell("00012345"));
            Assert.Equal("123456789012345678", ValueFormatter.FormatCell("123456789012345678"));
            Assert.Equal("123456789012", ValueFormatter.FormatDouble(123456789012d));
            Assert.True(ValueFormatter.IsProtectedIdentifierText("00012345"));
            Assert.True(ValueFormatter.IsProtectedIdentifierText("123456789012345678"));
            Assert.False(ValueFormatter.IsProtectedIdentifierText("12345"));
        }

        [Fact]
        public void SqlScriptHelper_HandlesDollarQuotesNestedCommentsAndParenStart()
        {
            string script = @"
CREATE TEMP VIEW v AS SELECT $$a;b$$ AS x /* 外层 /* 内层; */ 仍在注释中; */;
SELECT $tag$hello;world$tag$ AS y, (SELECT 1) AS z;
(SELECT 1 AS a) UNION ALL (SELECT 2 AS a)
";
            var stmts = SqlScriptHelper.SplitStatements(script);
            Assert.Equal(3, stmts.Count);
            Assert.False(SqlScriptHelper.IsResultSetQuery(stmts[0]));
            Assert.True(SqlScriptHelper.IsResultSetQuery(stmts[1]));
            Assert.True(SqlScriptHelper.CanWrapAsSubquery(stmts[1]));
            Assert.Contains("$$a;b$$", stmts[0]);
            Assert.Contains("$tag$hello;world$tag$", stmts[1]);
            Assert.True(SqlScriptHelper.IsResultSetQuery(stmts[2]));
            Assert.True(SqlScriptHelper.CanWrapAsSubquery(stmts[2]));
            Assert.False(SqlScriptHelper.IsResultSetQuery("CREATE TABLE x (a INT)"));
        }
    }
}
