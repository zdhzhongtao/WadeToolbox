using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using DocForge.Core.Config;
using DocForge.Core.Scanning;

namespace DocForge.Tests
{
    public sealed class RuleEngineTests
    {
        [Fact]
        public void DetectsAllS01SecretPatterns()
        {
            string fakeJwt = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIiwibmFtZSI6IlRlc3RVc2VyIn0.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c";
            string fakeAdoPat = "ab23cd45ef67gh23ij45kl67mn23op45qr67st23uv45wx67yz23"; // 52 base32 lowercase
            string fakeStorageKey = "K8vR2nP9qT4wX7yZ1aB3cD5eF6gH8jK0mN2pQ4rS6tU8vW0xY2zA4bC6dE8fG0hJ2kL4mN6pQ8rS0tU2vW4xYZ=="; // 88 chars base64
            string sample = string.Join("\n", new[]
            {
                "-----BEGIN RSA PRIVATE KEY-----",
                "Authorization: Bearer " + fakeJwt,
                "token_only: " + fakeJwt,
                "ANTHROPIC_AUTH_TOKEN = \"sk-ant-api03-TESTFAKE998877665544332211\"",
                "openai: sk-proj1234567890abcdefghijklmnop",
                "gh: ghp_1234567890abcdefghijklmnopqrstuvwxyz12",
                "aws: AKIAIOSFODNN7EXAMPLE",
                "clientSecret: \"AbCdEf123456!@#$ZyXw\"",
                "ado_pat = " + fakeAdoPat,
                "key = " + fakeStorageKey,
                "custom_secret = \"Q7m!pL9@zX2#kV5$nR8%tW4&\""
            });

            var engine = new RuleEngine();
            var findings = engine.ScanText(sample, "secrets.md");

            Assert.All(findings, f => Assert.Equal(ScanSeverity.Block, f.Severity));
            Assert.Contains(findings, f => f.RuleId == "S-01-PRIVATE-KEY" && f.Line == 1);
            Assert.Contains(findings, f => f.RuleId == "S-01-BEARER-JWT" && f.Line == 2);
            Assert.Contains(findings, f => f.RuleId == "S-01-JWT" && f.Line == 3);
            Assert.Contains(findings, f => f.RuleId == "S-01-API-PREFIX" && f.Line == 4);
            Assert.Contains(findings, f => f.RuleId == "S-01-API-PREFIX" && f.Line == 5);
            Assert.Contains(findings, f => f.RuleId == "S-01-API-PREFIX" && f.Line == 6);
            Assert.Contains(findings, f => f.RuleId == "S-01-API-PREFIX" && f.Line == 7);
            Assert.Contains(findings, f => f.RuleId == "S-01-LABELED-SECRET" && f.Line == 8);
            Assert.Contains(findings, f => f.RuleId == "S-01-ADO-PAT" && f.Line == 9);
            Assert.Contains(findings, f => f.RuleId == "S-01-AZURE-STORAGE-KEY" && f.Line == 10);
            Assert.Contains(findings, f => f.Line == 11 && f.RuleGroup == "S-01");
        }

        [Fact]
        public void AvoidsFalsePositivesOnPlaceholdersGuidsAndIgnoredLines()
        {
            string sample = string.Join("\n", new[]
            {
                "id: 550e8400-e29b-41d4-a716-446655440000",
                "clientSecret: \"<REDACTED_SECRET_#1>\"",
                "api_key = \"YOUR_API_KEY_HERE\"",
                "password: 需由客户管理员现场配置",
                "token: \"example_placeholder_value\"",
                "clientSecret: \"AbCdEf1234567890RealLike\" <!-- docforge-ignore -->",
                "<!-- docforge-ignore -->",
                "api_key = \"ZyXwVu9876543210RealLike\"",
                "email: user_01@example.com",
                "phone: 138****0001",
                "version: v10.0.1.2",
                "order_no: 202612191234567890"
            });

            var engine = new RuleEngine();
            var findings = engine.ScanText(sample, "clean.md");
            var active = findings.Where(f => !f.IsIgnored).ToList();

            Assert.Empty(active);
            Assert.Equal(2, findings.Count(f => f.IsIgnored));
        }

        [Fact]
        public void DetectsS02ConnectionStringsAndCapturesOnlyCredentialSegment()
        {
            string sb = "Endpoint=sb://demo-ns.servicebus.windows.net/;SharedAccessKeyName=Send;SharedAccessKey=AbCdEfGhIjKlMnOpQrStUvWxYz123456=;EntityPath=queue1";
            string st = "DefaultEndpointsProtocol=https;AccountName=demoacct;AccountKey=1234567890abcdef1234567890abcdef==;EndpointSuffix=core.windows.net";
            string db = "Server=tcp:demo.database.windows.net,1433;Initial Catalog=appdb;User ID=svc;Password=SuperPass#2026;Encrypt=True;";
            string url = "https://admin:SecretPass99@internal.vendor.example/v1/orders";

            var engine = new RuleEngine();
            var findings = engine.ScanText(string.Join("\n", sb, st, db, url), "appsettings.json");

            Assert.Equal(4, findings.Count);
            Assert.All(findings, f =>
            {
                Assert.Equal("S-02", f.RuleGroup);
                Assert.Equal(ScanSeverity.Block, f.Severity);
                Assert.Equal(ReplacementKind.ConnectionStringSecret, f.Replacement);
            });
            Assert.Equal("AbCdEfGhIjKlMnOpQrStUvWxYz123456=", findings[0].MatchedValue);
            Assert.Equal("1234567890abcdef1234567890abcdef==", findings[1].MatchedValue);
            Assert.Equal("SuperPass#2026", findings[2].MatchedValue);
            Assert.Equal("admin:SecretPass99", findings[3].MatchedValue);
        }

        [Fact]
        public void DetectsS03PiiAndValidatesIdCardChecksum()
        {
            // 合法 ISO 7064 Mod 11-2 校验位身份证号（模拟测试数据）
            string validId = "11010519491231002X";
            string invalidId = "110105194912310029";
            string text = $"联系邮箱: alice.zhang@corp-demo.cn\n手机: 13812345678\n身份证: {validId}\n非身份证单号: {invalidId}";

            var warnEngine = new RuleEngine(new ScanOptions { EscalatePiiToBlock = false });
            var warnHits = warnEngine.ScanText(text);
            Assert.Equal(3, warnHits.Count);
            Assert.All(warnHits, h => Assert.Equal(ScanSeverity.Warning, h.Severity));
            Assert.DoesNotContain(warnHits, h => h.MatchedValue == invalidId);

            var blockEngine = new RuleEngine(new ScanOptions { EscalatePiiToBlock = true });
            var blockHits = blockEngine.ScanText(text);
            Assert.Equal(3, blockHits.Count);
            Assert.All(blockHits, h => Assert.Equal(ScanSeverity.Block, h.Severity));
        }

        [Fact]
        public void DetectsS04EnvironmentAndLocalPaths()
        {
            string text = string.Join("\n", new[]
            {
                "org: https://demo-org-002.crm.dynamics.cn/api/data/v9.2/",
                "ip1: 10.20.30.40, ip2: 192.168.1.100, ip3: 172.16.5.9, public: 8.8.8.8",
                "path1: C:\\Users\\sampleuser\\docs\\report.md",
                "path2: \"C:\\\\Users\\\\sampleuser\\\\repo\\\\a.json\""
            });

            var engine = new RuleEngine();
            var hits = engine.ScanText(text);

            Assert.Contains(hits, h => h.RuleId == "S-04-DYNAMICS-DOMAIN" && h.MatchedValue == "demo-org-002.crm.dynamics.cn");
            Assert.Contains(hits, h => h.RuleId == "S-04-PRIVATE-IP" && h.MatchedValue == "10.20.30.40");
            Assert.Contains(hits, h => h.RuleId == "S-04-PRIVATE-IP" && h.MatchedValue == "192.168.1.100");
            Assert.Contains(hits, h => h.RuleId == "S-04-PRIVATE-IP" && h.MatchedValue == "172.16.5.9");
            Assert.DoesNotContain(hits, h => h.MatchedValue == "8.8.8.8");
            Assert.Equal(2, hits.Count(h => h.RuleId == "S-04-LOCAL-USER-PATH"));
        }

        [Fact]
        public void DetectsS05CrossCustomerTermsAndRespectsActiveCustomerAndAllowlist()
        {
            var customRules = new CustomRulesConfig
            {
                CustomerProfiles = new List<CustomerProfile>
                {
                    new CustomerProfile
                    {
                        Id = "alpha",
                        Name = "AlphaCorp",
                        Aliases = new List<string> { "Alpha项目" },
                        Domains = new List<string> { "alpha-group.example" }
                    },
                    new CustomerProfile
                    {
                        Id = "beta",
                        Name = "BetaIndustries",
                        Aliases = new List<string> { "Beta客户" },
                        Domains = new List<string> { "beta-ind.example" }
                    }
                },
                BlockedTerms = new List<string> { "内部底价" },
                AllowlistValues = new List<string> { "public-demo@corp-demo.cn" }
            };

            string doc = "交付对象 AlphaCorp。\n意外残留 BetaIndustries 和 beta-ind.example 以及内部底价。\n白名单邮箱：public-demo@corp-demo.cn";
            var engine = new RuleEngine(new ScanOptions
            {
                TargetCustomerProfile = "alpha",
                CustomRules = customRules
            });

            var hits = engine.ScanText(doc);
            Assert.DoesNotContain(hits, h => h.MatchedValue.Equals("AlphaCorp", StringComparison.OrdinalIgnoreCase));
            Assert.DoesNotContain(hits, h => h.MatchedValue.Equals("public-demo@corp-demo.cn", StringComparison.OrdinalIgnoreCase));
            Assert.Contains(hits, h => h.RuleGroup == "S-05" && h.Severity == ScanSeverity.Block && h.MatchedValue == "BetaIndustries" && h.ManualReviewRequired);
            Assert.Contains(hits, h => h.RuleGroup == "S-05" && h.Severity == ScanSeverity.Block && h.MatchedValue == "beta-ind.example");
            Assert.Contains(hits, h => h.RuleGroup == "S-05" && h.Severity == ScanSeverity.Block && h.MatchedValue == "内部底价");
        }

        [Fact]
        public void ScanDirectoryReportsImageReminderAndKeepsSourceUntouched()
        {
            string tempDir = Path.Combine(Path.GetTempPath(), "docforge-scan-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(tempDir);
            try
            {
                string mdFile = Path.Combine(tempDir, "guide.md");
                string imgFile = Path.Combine(tempDir, "shot.png");
                File.WriteAllText(mdFile, "# Title\n\n![screenshot](shot.png)\n\nclientSecret: \"RealLookingSecret12345\"\n");
                File.WriteAllBytes(imgFile, TestAssets.CreateTinyPng(2, 2));

                string hashBefore = Sha256(mdFile);
                DateTime mtimeBefore = File.GetLastWriteTimeUtc(mdFile);

                var engine = new RuleEngine();
                var result = engine.ScanPath(tempDir);

                Assert.Equal(1, result.ScannedFileCount);
                Assert.Equal(1, result.ImageCount);
                Assert.Contains("1 张图片", result.ImageReminder);
                Assert.True(result.HasBlockingFindings);

                Assert.Equal(hashBefore, Sha256(mdFile));
                Assert.Equal(mtimeBefore, File.GetLastWriteTimeUtc(mdFile));
            }
            finally
            {
                if (Directory.Exists(tempDir)) Directory.Delete(tempDir, true);
            }
        }

        private static string Sha256(string path)
        {
            using (var fs = File.OpenRead(path))
                return Convert.ToHexString(SHA256.HashData(fs));
        }
        [Fact]
        public void LargeTextFileIsTruncatedWithWarningInsteadOfLoadingWholeFile()
        {
            string root = Path.Combine(Path.GetTempPath(), "docforge-big-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(root);
            try
            {
                string big = Path.Combine(root, "big.log");
                string line = "normal log line without secrets 0123456789\n";
                byte[] chunk = System.Text.Encoding.UTF8.GetBytes(line);
                using (var fs = new FileStream(big, FileMode.Create, FileAccess.Write))
                {
                    long total = 0;
                    while (total < RuleEngine.MaxScanFileBytes + 64 * 1024)
                    {
                        fs.Write(chunk, 0, chunk.Length);
                        total += chunk.Length;
                    }
                }

                var result = new RuleEngine().ScanPath(big);
                Assert.Equal(1, result.ScannedFileCount);
                var truncated = Assert.Single(result.Findings, f => f.RuleId == "S-00-FILE-TRUNCATED");
                // 截断意味着未扫描尾部，存在漏检风险，按阻断级处理
                Assert.Equal(ScanSeverity.Block, truncated.Severity);
                Assert.True(truncated.ManualReviewRequired);
                Assert.Contains("扫描上限", truncated.Message);
            }
            finally
            {
                if (Directory.Exists(root)) Directory.Delete(root, true);
            }
        }

        [Fact]
        public void CustomCatastrophicRegexTimesOutWithWarningInsteadOfHanging()
        {
            var options = new ScanOptions
            {
                CustomRules = new CustomRulesConfig
                {
                    ExtraRegexRules = new List<CustomRegexRule>
                    {
                        new CustomRegexRule { Id = "S-05-EVIL", Name = "evil", Pattern = "(a+)+$", Severity = "Block" }
                    }
                }
            };
            string text = new string('a', 40) + "!";
            var findings = new RuleEngine(options).ScanText(text, "evil.txt");
            Assert.Contains(findings, f => f.RuleId == "S-00-REGEX-TIMEOUT" && f.Severity == ScanSeverity.Warning);
        }

    }
}