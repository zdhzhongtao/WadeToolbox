using System;
using System.Collections.Generic;
using System.IO;
using System.Text.Json;
using System.Text.RegularExpressions;
using MdViewer.Core;

namespace MdViewer.Tests
{
    /// <summary>
    /// CommonMark 0.31.2 / GFM 0.29 规范一致性回归基线（借鉴 Muya expected-failures.json 门禁）。
    /// 规则：
    ///   · 未列入 expected-failures.json 的用例必须通过（防止渲染回退）；
    ///   · 已列入 expected-failures.json 的用例一旦通过也报失败（督促收窄失败清单，合规率只升不降）。
    /// </summary>
    public class CommonMarkGfmSpecTests
    {
        private sealed class SpecCase
        {
            public string id { get; set; }
            public string section { get; set; }
            public string md { get; set; }
            public string html { get; set; }
        }

        private static readonly Regex HeadingIdAttr = new Regex(
            @"\s+id=""[^""]*""", RegexOptions.Compiled);

        private static readonly Regex SelfCloseSlash = new Regex(
            @"\s*/>", RegexOptions.Compiled);

        private static readonly Regex InterTagWhitespace = new Regex(
            @">\s+<", RegexOptions.Compiled);

        private static string FixturesDir()
        {
            string dir = Path.Combine(AppContext.BaseDirectory, "SpecFixtures");
            if (Directory.Exists(dir)) return dir;
            string probe = Path.GetFullPath(Path.Combine(AppContext.BaseDirectory, "..", "..", "..", "SpecFixtures"));
            if (Directory.Exists(probe)) return probe;
            throw new DirectoryNotFoundException("找不到 SpecFixtures 测试夹具目录：" + dir);
        }

        private static string NormalizeHtml(string html)
        {
            string s = (html ?? string.Empty).Replace("\r\n", "\n").Replace('\r', '\n');
            s = HeadingIdAttr.Replace(s, string.Empty);
            s = SelfCloseSlash.Replace(s, ">");
            s = InterTagWhitespace.Replace(s, ">\n<");
            s = s.Replace("<li><p>", "<li>\n<p>");
            return s.Trim();
        }

        [Fact]
        public void CommonMark与GFM规范一致性基线只升不降()
        {
            string dir = FixturesDir();
            var cases = JsonSerializer.Deserialize<List<SpecCase>>(
                File.ReadAllText(Path.Combine(dir, "commonmark-gfm-spec.json")));
            var expectedFailures = JsonSerializer.Deserialize<Dictionary<string, string>>(
                File.ReadAllText(Path.Combine(dir, "expected-failures.json")))
                ?? new Dictionary<string, string>();

            Assert.NotNull(cases);
            Assert.True(cases.Count >= 70, "规范基线用例数不应少于 70");

            var unexpectedFailures = new List<string>();
            var unexpectedPasses = new List<string>();

            foreach (var c in cases)
            {
                string actualRaw = MarkdownRenderer.Render(c.md).BodyHtml;
                string expected = NormalizeHtml(c.html);
                string actual = NormalizeHtml(actualRaw);
                bool passed = string.Equals(expected, actual, StringComparison.Ordinal);
                bool isKnownFailure = expectedFailures.ContainsKey(c.id);

                if (!passed && !isKnownFailure)
                {
                    unexpectedFailures.Add(
                        $"[{c.id} / {c.section}]\n  expected: {expected}\n  actual:   {actual}");
                }
                else if (passed && isKnownFailure)
                {
                    unexpectedPasses.Add($"[{c.id} / {c.section}] 已通过，请从 expected-failures.json 移除");
                }
            }

            if (unexpectedFailures.Count > 0 || unexpectedPasses.Count > 0)
            {
                string message = string.Empty;
                if (unexpectedFailures.Count > 0)
                    message += "新增规范失败：\n" + string.Join("\n", unexpectedFailures) + "\n";
                if (unexpectedPasses.Count > 0)
                    message += "预期失败已转绿（请更新基线清单）：\n" + string.Join("\n", unexpectedPasses);
                Assert.Fail(message);
            }
        }
    }
}
