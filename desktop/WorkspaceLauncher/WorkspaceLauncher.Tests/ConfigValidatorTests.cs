using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using WorkspaceLauncher.Core;
using WorkspaceLauncher.Core.Models;

namespace WorkspaceLauncher.Tests
{
    public sealed class FakeFileSystemProbe : IFileSystemProbe
    {
        public HashSet<string> Files { get; } = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        public HashSet<string> Directories { get; } = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

        public bool FileExists(string path) => !string.IsNullOrEmpty(path) && Files.Contains(path);
        public bool DirectoryExists(string path) => !string.IsNullOrEmpty(path) && Directories.Contains(path);
    }

    public class ConfigValidatorTests
    {
        [Theory]
        [InlineData("https://contoso-prod.crm.dynamics.cn/main.aspx")]
        [InlineData("https://prod.example.com/app")]
        [InlineData("https://ops-prod01.example.invalid/home")]
        [InlineData("https://contoso-production.example.com/")]
        [InlineData("https://contoso-prd.crm.dynamics.cn/main.aspx")]
        [InlineData("https://contoso-live.crm.dynamics.cn/main.aspx")]
        [InlineData("https://example.com/prod/dashboard")]
        [InlineData("https://example.com/production/home")]
        [InlineData("https://example.com/prd/orders")]
        [InlineData("https://example.com/main.aspx?env=prod")]
        [InlineData("https://example.com/main.aspx?environment=production")]
        [InlineData("https://example.com/main.aspx?stage=live")]
        public void TestUrls_RejectsProductionUrls(string url)
        {
            var project = NewMinimalProject();
            project.TestUrls.Add(new UrlEntry { Label = "环境入口", Url = url });

            ValidationResult result = ConfigValidator.ValidateProject(project, fs: new FakeFileSystemProbe());

            Assert.True(result.HasErrors, $"预期拦截生产 URL：{url}");
            Assert.Contains(result.Errors, e => e.Field.StartsWith("testUrls[0].url", StringComparison.Ordinal));
        }

        [Fact]
        public void TestUrls_RejectsProductionLabel()
        {
            var project = NewMinimalProject();
            project.TestUrls.Add(new UrlEntry { Label = "生产后台", Url = "https://safe-example.invalid/home" });

            ValidationResult result = ConfigValidator.ValidateProject(project, fs: new FakeFileSystemProbe());

            Assert.True(result.HasErrors);
            Assert.Contains(result.Errors, e => e.Field == "testUrls[0].label");
        }

        [Theory]
        [InlineData("https://example-test.invalid/products/list")]
        [InlineData("https://example-uat.invalid/producer/index")]
        [InlineData("https://example-dev.invalid/reproduce/bug")]
        [InlineData("https://ccp-test.example.invalid/main.aspx?appid=12345")]
        public void TestUrls_AllowsSafeUrlsWithoutFalsePositives(string url)
        {
            var project = NewMinimalProject();
            project.Browser.ProfileDirectory = "Default";
            project.TestUrls.Add(new UrlEntry { Label = "测试环境", Url = url });

            ValidationResult result = ConfigValidator.ValidateProject(project, fs: new FakeFileSystemProbe());

            Assert.False(result.HasErrors, $"不应误拦合法测试 URL：{url}");
        }

        [Theory]
        [InlineData("https://user:pass@example.invalid/app")]
        [InlineData("https://example.invalid/app?token=abc123")]
        [InlineData("https://example.invalid/app?password=secret")]
        [InlineData("https://example.invalid/app?client_secret=xyz")]
        public void Urls_RejectsEmbeddedCredentials(string url)
        {
            var project = NewMinimalProject();
            project.TestUrls.Add(new UrlEntry { Label = "入口", Url = url });

            ValidationResult result = ConfigValidator.ValidateProject(project, fs: new FakeFileSystemProbe());

            Assert.True(result.HasErrors);
            Assert.Contains(result.Errors, e => e.Message.Contains("凭据", StringComparison.Ordinal));
        }

        [Fact]
        public void MissingFolderAndTool_AreWarningsNotErrors()
        {
            var project = NewMinimalProject();
            project.Browser.ProfileDirectory = "Default";
            project.Folders.Add(new FolderEntry { Label = "代码", Path = @"C:\NotExist\Code" });
            project.Tools.Add(new ToolEntry { Label = "工具", Exe = @"C:\NotExist\Tool.exe" });

            ValidationResult result = ConfigValidator.ValidateProject(project, fs: new FakeFileSystemProbe());

            Assert.False(result.HasErrors);
            Assert.Contains(result.Warnings, w => w.Field == "folders[0].path");
            Assert.Contains(result.Warnings, w => w.Field == "tools[0].exe");
        }

        [Fact]
        public void RelativePaths_AndBadProfileDirectory_AreErrors()
        {
            var project = NewMinimalProject();
            project.Browser.ProfileDirectory = @"..\Default";
            project.Folders.Add(new FolderEntry { Label = "代码", Path = @"relative\path" });
            project.Tools.Add(new ToolEntry { Label = "工具", Exe = @"tool.exe" });

            ValidationResult result = ConfigValidator.ValidateProject(project, fs: new FakeFileSystemProbe());

            Assert.True(result.HasErrors);
            Assert.Contains(result.Errors, e => e.Field == "browser.profileDirectory");
            Assert.Contains(result.Errors, e => e.Field == "folders[0].path");
            Assert.Contains(result.Errors, e => e.Field == "tools[0].exe");
        }

        [Fact]
        public void DuplicateAndInvalidProjectIds_AreRejected()
        {
            var config = new WorkspaceConfig
            {
                SchemaVersion = 1,
                Projects = new List<ProjectConfig>
                {
                    new ProjectConfig { Id = "CCP_BAD", Name = "坏ID" },
                    new ProjectConfig { Id = "ccp", Name = "一" },
                    new ProjectConfig { Id = "ccp", Name = "二" }
                }
            };

            ValidationResult result = ConfigValidator.Validate(config, new FakeFileSystemProbe());

            Assert.True(result.HasErrors);
            Assert.Contains(result.Errors, e => e.Field == "id" && e.ProjectId == "CCP_BAD");
            Assert.Contains(result.Errors, e => e.Field == "id" && e.Message.Contains("重复", StringComparison.Ordinal));
        }

        [Fact]
        public void ObsidianTraversal_IsRejected()
        {
            var project = NewMinimalProject();
            project.Note = new NoteConfig
            {
                Type = "obsidian",
                Vault = "MyVault",
                Path = "../../secret.md"
            };

            ValidationResult result = ConfigValidator.ValidateProject(project, fs: new FakeFileSystemProbe());

            Assert.True(result.HasErrors);
            Assert.Contains(result.Errors, e => e.Field == "note.path");
        }

        [Fact]
        public void SchemaVersionHigherThanCurrent_IsRejected()
        {
            var config = new WorkspaceConfig { SchemaVersion = 99 };
            ValidationResult result = ConfigValidator.Validate(config, new FakeFileSystemProbe());

            Assert.True(result.HasErrors);
            Assert.Contains(result.Errors, e => e.Field == "schemaVersion");
        }

        [Fact]
        public void RepositoryExampleConfig_HasThreeProjectsAndZeroErrors()
        {
            string examplePath = FindExampleConfigPath();
            string json = File.ReadAllText(examplePath);

            var tempDir = Path.Combine(Path.GetTempPath(), "wl-ex-test-" + Guid.NewGuid().ToString("N"));
            try
            {
                var store = new ConfigStore(tempDir);
                ConfigImportResult imported = store.ImportFromJson(json, examplePath, new FakeFileSystemProbe());

                Assert.True(imported.Success, imported.Message);
                Assert.False(imported.Validation.HasErrors);
                Assert.Equal(3, imported.Config.Projects.Count);
                Assert.All(imported.Config.Projects, p =>
                {
                    Assert.All(p.TestUrls, u => Assert.Contains(".example.invalid", u.Url));
                    Assert.All(p.ProdUrls, u => Assert.Contains(".example.invalid", u.Url));
                });
            }
            finally
            {
                if (Directory.Exists(tempDir)) Directory.Delete(tempDir, true);
            }
        }

        [Fact]
        public void CrossProjectProductionUrlInTestUrls_IsRejected()
        {
            var config = new WorkspaceConfig
            {
                SchemaVersion = 1,
                Projects = new List<ProjectConfig>
                {
                    new ProjectConfig
                    {
                        Id = "ccp", Name = "CCP",
                        ProdUrls = new List<UrlEntry>
                        {
                            new UrlEntry
                            {
                                Id = "p1", Label = "生产 CRM",
                                Url = "https://org8a.crm.dynamics.cn/main.aspx?appid=11111111-1111-1111-1111-111111111111"
                            }
                        }
                    },
                    new ProjectConfig
                    {
                        Id = "fcp", Name = "FCP",
                        Browser = new BrowserConfig { ProfileDirectory = "Default" },
                        TestUrls = new List<UrlEntry>
                        {
                            new UrlEntry
                            {
                                Id = "t1", Label = "UAT CRM",
                                Url = "https://org8a.crm.dynamics.cn/main.aspx?appid=11111111-1111-1111-1111-111111111111"
                            }
                        }
                    }
                }
            };

            ValidationResult result = ConfigValidator.Validate(config, new FakeFileSystemProbe());

            Assert.True(result.HasErrors);
            Assert.Contains(result.Errors, e => e.ProjectId == "fcp" && e.Field == "testUrls[0].url"
                && e.Message.Contains("生产", StringComparison.Ordinal));
        }

        [Fact]
        public void SameHostDifferentAppId_InTestUrls_IsAllowed()
        {
            var config = new WorkspaceConfig
            {
                SchemaVersion = 1,
                Projects = new List<ProjectConfig>
                {
                    new ProjectConfig
                    {
                        Id = "ccp", Name = "CCP",
                        ProdUrls = new List<UrlEntry>
                        {
                            new UrlEntry
                            {
                                Id = "p1", Label = "生产 CRM",
                                Url = "https://org8a.crm.dynamics.cn/main.aspx?appid=11111111-1111-1111-1111-111111111111"
                            }
                        }
                    },
                    new ProjectConfig
                    {
                        Id = "qcm", Name = "QCM",
                        Browser = new BrowserConfig { ProfileDirectory = "Default" },
                        TestUrls = new List<UrlEntry>
                        {
                            new UrlEntry
                            {
                                Id = "t1", Label = "UAT CRM",
                                Url = "https://org8a.crm.dynamics.cn/main.aspx?appid=22222222-2222-2222-2222-222222222222"
                            }
                        }
                    }
                }
            };

            ValidationResult result = ConfigValidator.Validate(config, new FakeFileSystemProbe());

            Assert.False(result.HasErrors, string.Join("; ", result.Errors.Select(e => e.Message)));
        }

        private static ProjectConfig NewMinimalProject() =>
            new ProjectConfig { Id = "demo", Name = "Demo Project" };

        private static string FindExampleConfigPath()
        {
            string dir = AppContext.BaseDirectory;
            for (int i = 0; i < 8 && dir != null; i++)
            {
                string candidate = Path.Combine(dir, "projects.example.json");
                if (File.Exists(candidate)) return candidate;
                string fromRoot = Path.Combine(dir, "desktop", "WorkspaceLauncher", "projects.example.json");
                if (File.Exists(fromRoot)) return fromRoot;
                dir = Directory.GetParent(dir)?.FullName;
            }
            throw new FileNotFoundException("未找到 desktop/WorkspaceLauncher/projects.example.json");
        }
        [Theory]
        [InlineData("pre-prod UAT")]
        [InlineData("pre-production 环境")]
        [InlineData("preprod")]
        [InlineData("non-prod 测试")]
        [InlineData("类生产 UAT")]
        [InlineData("非生产环境")]
        [InlineData("生产数据副本(测试)")]
        public void LooksLikeProductionLabel_AllowsExplicitNonProductionQualifiers(string label)
        {
            Assert.False(ConfigValidator.LooksLikeProductionLabel(label, out _), label + " 不应被判为生产标签");
        }

        [Theory]
        [InlineData("生产 CRM")]
        [InlineData("PROD")]
        [InlineData("CRM-PRD")]
        public void LooksLikeProductionLabel_StillBlocksRealProductionLabels(string label)
        {
            Assert.True(ConfigValidator.LooksLikeProductionLabel(label, out _), label + " 应被判为生产标签");
        }

        [Fact]
        public void ProductionHostList_BlocksMatchingOrWildcardHostInTestUrls()
        {
            var config = new WorkspaceConfig
            {
                SchemaVersion = 1,
                Projects = new List<ProjectConfig>
                {
                    new ProjectConfig
                    {
                        Id = "fcp", Name = "FCP",
                        Browser = new BrowserConfig { ProfileDirectory = "Default" },
                        TestUrls = new List<UrlEntry>
                        {
                            new UrlEntry { Id = "t1", Label = "UAT", Url = "https://real.crm.dynamics.cn/main.aspx" },
                            new UrlEntry { Id = "t2", Label = "DEV", Url = "https://dev.example.invalid/app" }
                        }
                    }
                }
            };

            var hosts = ConfigValidator.NormalizeProductionHosts(new[] { "https://REAL.crm.dynamics.cn/x", "*.crm.dynamics.cn" });
            Assert.Equal(new[] { "real.crm.dynamics.cn", "crm.dynamics.cn" }, hosts);

            ValidationResult result = ConfigValidator.Validate(config, new FakeFileSystemProbe(), new[] { "REAL.crm.dynamics.cn" });
            Assert.Contains(result.Errors, e => e.Field == "testUrls[0].url" && e.Message.Contains("生产主机名清单"));
            Assert.DoesNotContain(result.Errors, e => e.Field == "testUrls[1].url");
        }

        [Fact]
        public void UncPathsAndScriptTools_AreRejected()
        {
            var fs = new FakeFileSystemProbe();
            string unc = @"\\server\share\tool.exe";
            fs.Files.Add(unc);
            string cmd = @"C:\Tools\run.cmd";
            fs.Files.Add(cmd);
            string exe = @"C:\Tools\App.exe";
            fs.Files.Add(exe);

            var config = new WorkspaceConfig
            {
                SchemaVersion = 1,
                Projects = new List<ProjectConfig>
                {
                    new ProjectConfig
                    {
                        Id = "ccp", Name = "CCP",
                        Browser = new BrowserConfig { ProfileDirectory = "Default" },
                        Folders = new List<FolderEntry>
                        {
                            new FolderEntry { Id = "f1", Label = "共享目录", Path = @"\\server\share" }
                        },
                        Tools = new List<ToolEntry>
                        {
                            new ToolEntry { Id = "tool1", Label = "脚本包装", Exe = cmd },
                            new ToolEntry { Id = "tool2", Label = "正常程序", Exe = exe }
                        }
                    }
                }
            };

            ValidationResult result = ConfigValidator.Validate(config, fs);
            Assert.Contains(result.Errors, e => e.Field == "folders[0].path" && e.Message.Contains("UNC"));
            Assert.Contains(result.Errors, e => e.Field == "tools[0].exe" && e.Message.Contains(".bat / .cmd"));
            Assert.DoesNotContain(result.Errors, e => e.Field == "tools[1].exe");
            Assert.False(ConfigValidator.IsAbsoluteLocalPath(@"\\?\C:\Temp\a.txt"));
            Assert.False(ConfigValidator.IsAbsoluteLocalPath(@"\\server\share"));
        }

    }
}