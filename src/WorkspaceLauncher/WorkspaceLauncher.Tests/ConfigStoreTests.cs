using System;
using System.Collections.Generic;
using System.IO;
using WorkspaceLauncher.Core;
using WorkspaceLauncher.Core.Models;

namespace WorkspaceLauncher.Tests
{
    public class ConfigStoreTests : IDisposable
    {
        private readonly string _tempDir;
        private readonly ConfigStore _store;

        public ConfigStoreTests()
        {
            _tempDir = Path.Combine(Path.GetTempPath(), "wl-store-test-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(_tempDir);
            _store = new ConfigStore(_tempDir);
        }

        public void Dispose()
        {
            try { if (Directory.Exists(_tempDir)) Directory.Delete(_tempDir, true); } catch { }
        }

        [Fact]
        public void ConsecutiveThreeSaves_CreatesAtLeastTwoBackups_AndNoDotBak()
        {
            var cfg = MakeSampleConfig("First");
            _store.Save(cfg, new FakeFileSystemProbe());
            Assert.False(File.Exists(_store.ProjectsPath + ".tmp"));

            cfg.Projects[0].Name = "Second";
            _store.Save(cfg, new FakeFileSystemProbe());

            cfg.Projects[0].Name = "Third";
            _store.Save(cfg, new FakeFileSystemProbe());

            IReadOnlyList<string> backups = _store.ListBackups();
            Assert.True(backups.Count >= 2, $"预期至少 2 份备份，实际 {backups.Count}");
            // B-8：只保留 backups\ 一套轮转备份，不再额外生成 .bak
            Assert.False(File.Exists(_store.ProjectsPath + ".bak"));
            Assert.False(File.Exists(_store.ProjectsPath + ".tmp"));
        }

        [Fact]
        public void MoreThanTenSaves_PrunesBackupsToTen()
        {
            var cfg = MakeSampleConfig("v0");
            for (int i = 1; i <= 13; i++)
            {
                cfg.Projects[0].Name = "v" + i;
                _store.Save(cfg, new FakeFileSystemProbe());
            }

            IReadOnlyList<string> backups = _store.ListBackups();
            Assert.Equal(ConfigStore.MaxBackups, backups.Count);
        }

        [Fact]
        public void ExportThenImportIntoEmptyStore_PreservesOrderFieldsAndP1ReservedFields()
        {
            var fs = new FakeFileSystemProbe();
            var original = new WorkspaceConfig
            {
                SchemaVersion = 1,
                Projects = new List<ProjectConfig>
                {
                    new ProjectConfig
                    {
                        Id = "alpha",
                        Name = "Alpha 项目",
                        Group = "Carlsberg",
                        Aliases = new List<string> { "a1", "a2" },
                        Pinned = true,
                        Browser = new BrowserConfig { ProfileDirectory = "Profile 1" },
                        TestUrls = new List<UrlEntry>
                        {
                            new UrlEntry { Id = "t1", Label = "测试 1", Url = "https://a-test.example.invalid/one" },
                            new UrlEntry { Id = "t2", Label = "测试 2", Url = "https://a-test.example.invalid/two" }
                        },
                        ProdUrls = new List<UrlEntry>
                        {
                            new UrlEntry { Id = "p1", Label = "生产 1", Url = "https://a-prod.example.invalid/main" }
                        },
                        Folders = new List<FolderEntry>
                        {
                            new FolderEntry { Id = "f1", Label = "代码", Path = @"C:\Demo\Code" },
                            new FolderEntry { Id = "f2", Label = "发布", Path = @"C:\Demo\Release" }
                        },
                        Tools = new List<ToolEntry>
                        {
                            new ToolEntry
                            {
                                Id = "tool1",
                                Label = "调试器",
                                Exe = @"C:\Demo\Tool.exe",
                                Args = new List<string> { "--dir", @"C:\My Folder" }
                            }
                        },
                        Note = new NoteConfig { Id = "n1", Label = "笔记", Type = "obsidian", Vault = "VaultA", Path = "Alpha/Index.md" },
                        VpnHint = "需要 CATO VPN",
                        WorkIndexProject = "alpha",
                        CrScaffold = new CrScaffoldConfig
                        {
                            WorkRoot = @"C:\Demo\CR",
                            Prefix = "CR",
                            SubDirs = new List<string> { "Code", "Document" }
                        },
                        Scenes = new List<SceneConfig>
                        {
                            new SceneConfig { Id = "dev", Name = "开发", ActionIds = new List<string> { "t1", "f1" } }
                        }
                    },
                    new ProjectConfig { Id = "beta", Name = "Beta 项目" }
                }
            };

            string exportPath = Path.Combine(_tempDir, "exported.json");
            _store.ExportTo(exportPath, original, fs);

            string emptyDir = Path.Combine(_tempDir, "empty-store");
            var emptyStore = new ConfigStore(emptyDir);
            ConfigImportResult imported = emptyStore.ImportFromFile(exportPath, fs);

            Assert.True(imported.Success, imported.Message);
            emptyStore.Save(imported.Config, fs);

            ConfigLoadResult reloaded = emptyStore.Load(fs);
            Assert.Equal(ConfigLoadStatus.Loaded, reloaded.Status);
            Assert.Equal(2, reloaded.Config.Projects.Count);

            ProjectConfig p0 = reloaded.Config.Projects[0];
            Assert.Equal("alpha", p0.Id);
            Assert.Equal("beta", reloaded.Config.Projects[1].Id);
            Assert.True(p0.Pinned);
            Assert.Equal(new[] { "t1", "t2" }, new[] { p0.TestUrls[0].Id, p0.TestUrls[1].Id });
            Assert.Equal("https://a-prod.example.invalid/main", p0.ProdUrls[0].Url);
            Assert.Equal(new[] { "--dir", @"C:\My Folder" }, p0.Tools[0].Args);
            Assert.Equal("obsidian", p0.Note.Type);
            Assert.Equal("需要 CATO VPN", p0.VpnHint);
            Assert.Equal("alpha", p0.WorkIndexProject);
            Assert.Equal("CR", p0.CrScaffold.Prefix);
            Assert.Single(p0.Scenes);
        }

        [Fact]
        public void CorruptConfig_PreservesOriginalFileUntouched()
        {
            const string badContent = "{ not valid json !!!";
            File.WriteAllText(_store.ProjectsPath, badContent);

            ConfigLoadResult loaded = _store.Load();

            Assert.Equal(ConfigLoadStatus.Corrupt, loaded.Status);
            Assert.Equal(badContent, File.ReadAllText(_store.ProjectsPath));
        }

        [Fact]
        public void HigherSchemaVersion_RefusesLoadAndPreservesOriginalFile()
        {
            const string futureJson = "{ \"schemaVersion\": 2, \"projects\": [] }";
            File.WriteAllText(_store.ProjectsPath, futureJson);

            ConfigLoadResult loaded = _store.Load();

            Assert.Equal(ConfigLoadStatus.UnsupportedVersion, loaded.Status);
            Assert.Equal(futureJson, File.ReadAllText(_store.ProjectsPath));
        }

        [Fact]
        public void ImportWithProdUrlInTestUrls_FailsWithoutOverwritingCurrentConfig()
        {
            var fs = new FakeFileSystemProbe();
            _store.Save(MakeSampleConfig("Original"), fs);

            string badImport = @"{
              ""schemaVersion"": 1,
              ""projects"": [{
                ""id"": ""bad"",
                ""name"": ""Bad"",
                ""testUrls"": [{ ""label"": ""oops"", ""url"": ""https://my-prod.example.invalid/main"" }]
              }]
            }";
            ConfigImportResult imported = _store.ImportFromJson(badImport, "bad.json", fs);

            Assert.False(imported.Success);
            Assert.Equal("Original", _store.Load(fs).Config.Projects[0].Name);
        }

        [Fact]
        public void RestoreFromBackup_RestoresPreviousVersion()
        {
            var fs = new FakeFileSystemProbe();
            _store.Save(MakeSampleConfig("V1"), fs);
            _store.Save(MakeSampleConfig("V2"), fs);

            IReadOnlyList<string> backups = _store.ListBackups();
            Assert.Single(backups);

            ConfigImportResult restored = _store.RestoreFromBackup(backups[0], fs);
            Assert.True(restored.Success);
            Assert.Equal("V1", _store.Load(fs).Config.Projects[0].Name);
        }

        private static WorkspaceConfig MakeSampleConfig(string projectName) =>
            new WorkspaceConfig
            {
                SchemaVersion = 1,
                Projects = new List<ProjectConfig>
                {
                    new ProjectConfig
                    {
                        Id = "demo",
                        Name = projectName,
                        TestUrls = new List<UrlEntry>
                        {
                            new UrlEntry { Label = "测试", Url = "https://demo-test.example.invalid/" }
                        }
                    }
                }
            };
        [Fact]
        public void Save_WithScopedProjectIds_AllowsSavingWhenOtherProjectHasLegacyError()
        {
            var fs = new FakeFileSystemProbe();
            var cfg = MakeSampleConfig("Alpha");
            cfg.Projects.Add(new ProjectConfig
            {
                Id = "beta",
                Name = "Beta",
                Browser = new BrowserConfig { ProfileDirectory = "Default" }
            });
            _store.Save(cfg, fs);

            // 模拟旧项目里遗留的非法值（未经过编辑框校验）
            cfg.Projects[0].Name = string.Empty;
            cfg.Projects[1].Name = "Beta Renamed";

            // 仅保存本次修改的 beta 不应被 alpha 的旧错误阻断
            _store.Save(cfg, fs, onlyProjectIds: new[] { "beta" });
            Assert.Throws<ConfigValidationException>(() => _store.Save(cfg, fs));
        }

        [Fact]
        public void Save_RejectsTestUrlOnProductionHostList()
        {
            var fs = new FakeFileSystemProbe();
            _store.ProductionHosts = ConfigValidator.NormalizeProductionHosts(new[] { "https://ORG8A.CRM.DYNAMICS.CN/main.aspx" });
            var cfg = MakeSampleConfig("Alpha");
            cfg.Projects[0].TestUrls.Add(new UrlEntry
            {
                Id = "t-new",
                Label = "UAT",
                Url = "https://org8a.crm.dynamics.cn/main.aspx?appid=abc"
            });

            ConfigValidationException ex = Assert.Throws<ConfigValidationException>(() => _store.Save(cfg, fs));
            Assert.Contains(ex.Validation.Errors, e => e.Message.Contains("生产主机名清单"));
        }

    }
}