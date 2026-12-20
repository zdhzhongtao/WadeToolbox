using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using DocForge.Core.Config;
using DocForge.Core.Sanitizer;
using DocForge.Core.Scanning;

namespace DocForge.Tests
{
    public sealed class SanitizerAndMapperTests
    {
        [Fact]
        public void ConsistentMapperProducesStablePseudonymsAcrossMultipleFiles()
        {
            string root = Path.Combine(Path.GetTempPath(), "docforge-san-" + Guid.NewGuid().ToString("N"));
            string srcDir = Path.Combine(root, "src");
            string outDir = Path.Combine(root, "out");
            string mapsDir = Path.Combine(root, "maps");
            Directory.CreateDirectory(srcDir);

            try
            {
                string f1 = Path.Combine(srcDir, "report.md");
                string f2 = Path.Combine(srcDir, "payload.json");

                File.WriteAllText(f1,
                    "负责人: alice@corp-demo.cn 和 bob@corp-demo.cn\n" +
                    "再次提及: ALICE@corp-demo.cn\n" +
                    "环境: org-prod-01.crm.dynamics.cn，内网 10.10.1.5，路径 C:\\Users\\alice\\work\n" +
                    "连接串: Endpoint=sb://ns.servicebus.windows.net/;SharedAccessKey=AbCdEfGhIjKlMnOpQrStUvWxYz123456=;\n");

                File.WriteAllText(f2,
                    "{\n" +
                    "  \"owner\": \"alice@corp-demo.cn\",\n" +
                    "  \"host\": \"org-prod-01.crm.dynamics.cn\",\n" +
                    "  \"ip\": \"10.10.1.5\",\n" +
                    "  \"secret\": \"AbCdEfGhIjKlMnOpQrStUvWxYz123456=\"\n" +
                    "}\n");

                string h1 = Sha256(f1);
                string h2 = Sha256(f2);
                DateTime t1 = File.GetLastWriteTimeUtc(f1);
                DateTime t2 = File.GetLastWriteTimeUtc(f2);

                var sanitizer = new TextSanitizer();
                var result = sanitizer.SanitizeToDirectory(
                    srcDir,
                    outDir,
                    new ScanOptions(),
                    mapsDir,
                    encryptMapsWithDpapi: true,
                    mapRetentionDays: 7);

                string out1 = File.ReadAllText(Path.Combine(outDir, "report.md"));
                string out2 = File.ReadAllText(Path.Combine(outDir, "payload.json"));

                // 跨文件一致映射
                Assert.Contains("user_01@example.com", out1);
                Assert.Contains("user_02@example.com", out1);
                Assert.Contains("user_01@example.com", out2);
                Assert.DoesNotContain("alice@corp-demo.cn", out1, StringComparison.OrdinalIgnoreCase);
                Assert.DoesNotContain("alice@corp-demo.cn", out2, StringComparison.OrdinalIgnoreCase);

                // S-02 保留协议和键名结构
                Assert.Contains("Endpoint=sb://ns.servicebus.windows.net/;SharedAccessKey=<REDACTED_SECRET_#1>;", out1);
                Assert.Contains("\"secret\": \"<REDACTED_SECRET_#1>\"", out2);

                // S-04 环境与路径一致替换
                Assert.Contains("org-demo-01.crm.example", out1);
                Assert.Contains("org-demo-01.crm.example", out2);
                Assert.Contains("198.51.100.1", out1);
                Assert.Contains("198.51.100.1", out2);
                Assert.Contains("C:\\Work\\user01\\work", out1);

                // 映射表仅存 mapsDir，绝不写入 outDir
                Assert.True(File.Exists(result.MapFilePath));
                Assert.StartsWith(Path.GetFullPath(mapsDir), Path.GetFullPath(result.MapFilePath), StringComparison.OrdinalIgnoreCase);
                Assert.Empty(Directory.GetFiles(outDir, "map-*", SearchOption.AllDirectories));

                // DPAPI 解密往返验证（Windows）
                if (OperatingSystem.IsWindows())
                {
                    Assert.EndsWith(".dpapi", result.MapFilePath, StringComparison.OrdinalIgnoreCase);
                    var loaded = MapStore.Load(result.MapFilePath);
                    Assert.NotNull(loaded);
                    Assert.Contains(loaded.Entries, e => e.Replacement == "user_01@example.com" && e.Occurrences == 3);
                }

                // 源文件绝对只读未改动
                Assert.Equal(h1, Sha256(f1));
                Assert.Equal(h2, Sha256(f2));
                Assert.Equal(t1, File.GetLastWriteTimeUtc(f1));
                Assert.Equal(t2, File.GetLastWriteTimeUtc(f2));

                // DiffBuilder 不在脱敏前预览中泄漏明文密钥
                Assert.DoesNotContain(
                    result.Files.SelectMany(f => f.DiffLines),
                    d => d.OriginalPreview.Contains("AbCdEfGhIjKlMnOpQrStUvWxYz123456=", StringComparison.Ordinal));
            }
            finally
            {
                if (Directory.Exists(root)) Directory.Delete(root, true);
            }
        }

        [Fact]
        public void BlocksOutputOrMapDirectoryOverlap()
        {
            string root = Path.Combine(Path.GetTempPath(), "docforge-guard-" + Guid.NewGuid().ToString("N"));
            string srcDir = Path.Combine(root, "src");
            string nestedOut = Path.Combine(srcDir, "sub-out");
            string realOut = Path.Combine(root, "out");
            string nestedMaps = Path.Combine(realOut, "maps");
            Directory.CreateDirectory(srcDir);
            File.WriteAllText(Path.Combine(srcDir, "a.md"), "hello");

            try
            {
                var sanitizer = new TextSanitizer();
                Assert.Throws<InvalidOperationException>(() =>
                    sanitizer.SanitizeToDirectory(srcDir, nestedOut, new ScanOptions(), Path.Combine(root, "maps")));
                Assert.Throws<InvalidOperationException>(() =>
                    sanitizer.SanitizeToDirectory(srcDir, realOut, new ScanOptions(), nestedMaps));
            }
            finally
            {
                if (Directory.Exists(root)) Directory.Delete(root, true);
            }
        }

        [Fact]
        public void S05CrossCustomerHitsAreNotBlindlyReplacedAndRemainManualReviewBlocks()
        {
            string root = Path.Combine(Path.GetTempPath(), "docforge-s05-" + Guid.NewGuid().ToString("N"));
            string srcDir = Path.Combine(root, "src");
            string outDir = Path.Combine(root, "out");
            string mapsDir = Path.Combine(root, "maps");
            Directory.CreateDirectory(srcDir);

            try
            {
                File.WriteAllText(Path.Combine(srcDir, "doc.md"),
                    "交付给 AlphaCorp，但正文残留 BetaIndustries。\nclientSecret: \"RealSecretToken12345\"");

                var rules = new CustomRulesConfig
                {
                    CustomerProfiles = new List<CustomerProfile>
                    {
                        new CustomerProfile { Id = "alpha", Name = "AlphaCorp" },
                        new CustomerProfile { Id = "beta", Name = "BetaIndustries" }
                    }
                };

                var sanitizer = new TextSanitizer();
                var res = sanitizer.SanitizeToDirectory(
                    srcDir, outDir,
                    new ScanOptions { TargetCustomerProfile = "alpha", CustomRules = rules },
                    mapsDir,
                    encryptMapsWithDpapi: false);

                string outText = File.ReadAllText(Path.Combine(outDir, "doc.md"));
                Assert.Contains("<REDACTED_SECRET_#1>", outText);
                Assert.Contains("BetaIndustries", outText);
                Assert.Equal(1, res.UnresolvedManualReviewBlocks);
            }
            finally
            {
                if (Directory.Exists(root)) Directory.Delete(root, true);
            }
        }

        [Fact]
        public void MapStoreCleansExpiredFiles()
        {
            string mapsDir = Path.Combine(Path.GetTempPath(), "docforge-clean-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(mapsDir);
            try
            {
                string oldFile = Path.Combine(mapsDir, "map-20200101-000000-old.json");
                File.WriteAllText(oldFile, "{}");
                File.SetLastWriteTimeUtc(oldFile, DateTime.UtcNow.AddDays(-10));

                int removed = MapStore.CleanupExpired(mapsDir, retentionDays: 7);
                Assert.Equal(1, removed);
                Assert.False(File.Exists(oldFile));
            }
            finally
            {
                if (Directory.Exists(mapsDir)) Directory.Delete(mapsDir, true);
            }
        }

        [Fact]
        public void GbkSourceFileIsDecodedAndWrittenBackWithoutMojibake()
        {
            string root = Path.Combine(Path.GetTempPath(), "docforge-gbk-" + Guid.NewGuid().ToString("N"));
            string srcDir = Path.Combine(root, "src");
            string outDir = Path.Combine(root, "out");
            string mapsDir = Path.Combine(root, "maps");
            Directory.CreateDirectory(srcDir);

            try
            {
                Encoding.RegisterProvider(CodePagesEncodingProvider.Instance);
                Encoding gbk = Encoding.GetEncoding("GB18030");
                string srcFile = Path.Combine(srcDir, "项目说明.txt");
                File.WriteAllBytes(srcFile, gbk.GetBytes("项目名称：测试 联系人 bob@corp.com 备注：中文内容\r\n"));

                var sanitizer = new TextSanitizer();
                sanitizer.SanitizeToDirectory(srcDir, outDir, new ScanOptions(), mapsDir, encryptMapsWithDpapi: false);

                byte[] outBytes = File.ReadAllBytes(Path.Combine(outDir, "项目说明.txt"));
                string decoded = gbk.GetString(outBytes);
                Assert.Contains("项目名称：测试", decoded);
                Assert.Contains("备注：中文内容", decoded);
                Assert.DoesNotContain("\uFFFD", decoded);
                Assert.DoesNotContain("bob@corp.com", decoded);
                Assert.Contains("user_01@example.com", decoded);

                // 回写保持原 GB18030 编码：按严格 UTF-8 解码必然失败
                Assert.Throws<DecoderFallbackException>(
                    () => new UTF8Encoding(false, true).GetString(outBytes));
            }
            finally
            {
                if (Directory.Exists(root)) Directory.Delete(root, true);
            }
        }

        private static string Sha256(string path)
        {
            using (var fs = File.OpenRead(path))
                return Convert.ToHexString(SHA256.HashData(fs));
        }
        [Fact]
        public void PrivateIpAndUserPathPlaceholdersAvoidCollidingWithCommonOriginals()
        {
            var mapper = new ConsistentMapper("s-test");
            string ip = mapper.GetOrCreate(ReplacementKind.PrivateIp, "10.10.1.5");
            string path = mapper.GetOrCreate(ReplacementKind.LocalUserPath, @"C:\Users\alice");
            Assert.Equal("198.51.100.1", ip);
            Assert.StartsWith(@"C:\Work\user", path);
            Assert.DoesNotContain("10.10.1.5", ip);

            string otherIp = mapper.GetOrCreate(ReplacementKind.PrivateIp, "192.168.1.20");
            Assert.NotEqual(ip, otherIp);
            string otherPath = mapper.GetOrCreate(ReplacementKind.LocalUserPath, @"C:\Users\bob");
            Assert.NotEqual(path, otherPath);
        }

        [Fact]
        public void SanitizeReportsUncopiedBinaryFilesAsWarning()
        {
            string root = Path.Combine(Path.GetTempPath(), "docforge-uncopied-" + Guid.NewGuid().ToString("N"));
            string srcDir = Path.Combine(root, "src");
            string outDir = Path.Combine(root, "out");
            Directory.CreateDirectory(srcDir);
            try
            {
                File.WriteAllText(Path.Combine(srcDir, "note.md"), "联系人 alice@corp-demo.cn");
                File.WriteAllBytes(Path.Combine(srcDir, "spec.pdf"), new byte[] { 1, 2, 3, 4 });
                File.WriteAllBytes(Path.Combine(srcDir, "data.xlsx"), new byte[] { 5, 6, 7, 8 });

                var result = new TextSanitizer().SanitizeToDirectory(srcDir, outDir, new ScanOptions(), string.Empty);
                Assert.Equal(1, result.TotalFiles);
                Assert.Equal(2, result.UncopiedFiles.Count);
                Assert.Contains("spec.pdf", result.UncopiedFiles);
                Assert.Contains("data.xlsx", result.UncopiedFiles);
                Assert.Contains("未复制也未扫描", result.UncopiedReminder);
                Assert.Contains("2 个", result.UncopiedReminder);
                Assert.False(File.Exists(Path.Combine(outDir, "spec.pdf")));
            }
            finally
            {
                if (Directory.Exists(root)) Directory.Delete(root, true);
            }
        }

    }
}