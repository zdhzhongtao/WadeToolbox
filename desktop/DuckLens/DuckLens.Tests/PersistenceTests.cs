using System;
using System.IO;
using DuckLens.Core;
using DuckLens.Core.Persistence;

namespace DuckLens.Tests
{
    public class PersistenceTests : IDisposable
    {
        private readonly string _dir;

        public PersistenceTests()
        {
            _dir = Path.Combine(Path.GetTempPath(), "DuckLensPersistTests_" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(_dir);
        }

        public void Dispose()
        {
            try { if (Directory.Exists(_dir)) Directory.Delete(_dir, true); } catch { }
        }

        [Fact]
        public void SettingsStore_RoundTripAndDefaults()
        {
            var defaults = SettingsStore.Load(_dir);
            Assert.True(defaults.DefaultAllText);
            Assert.Equal(2000, defaults.DefaultPageSize);

            defaults.Theme = "dark";
            defaults.TableDiffPath = @"C:\Tools\TableDiff.exe";
            SettingsStore.Save(_dir, defaults);

            var reloaded = SettingsStore.Load(_dir);
            Assert.Equal("dark", reloaded.Theme);
            Assert.Equal(@"C:\Tools\TableDiff.exe", reloaded.TableDiffPath);
        }

        [Fact]
        public void AtomicFile_RecoversFromBackupWhenCorrupt()
        {
            string file = Path.Combine(_dir, "settings.json");
            SettingsStore.Save(_dir, new AppSettings { Theme = "dark" });
            SettingsStore.Save(_dir, new AppSettings { Theme = "light" }); // 产生 .bak = dark
            File.WriteAllText(file, "{not valid json!!!");

            var recovered = SettingsStore.Load(_dir);
            Assert.Equal("dark", recovered.Theme);
            Assert.NotEmpty(Directory.GetFiles(_dir, "settings.json.corrupt-*"));
        }

        [Fact]
        public void HistoryStore_KeepsLatest100AndPersists()
        {
            var store = new HistoryStore(_dir);
            for (int i = 1; i <= 120; i++)
                store.Record($"SELECT {i}", i, i, true);

            Assert.Equal(100, store.Entries.Count);
            Assert.Equal("SELECT 120", store.Entries[0].Sql);
            Assert.Equal("SELECT 21", store.Entries[99].Sql);

            // 连续重复 SQL 不重复堆叠
            store.Record("SELECT 120", 99, 1, true);
            Assert.Equal(100, store.Entries.Count);
            Assert.Equal(99, store.Entries[0].DurationMs);

            var reloaded = new HistoryStore(_dir);
            Assert.Equal(100, reloaded.Entries.Count);
            Assert.Equal("SELECT 120", reloaded.Entries[0].Sql);
        }

        [Fact]
        public void SnippetStore_CrudPersists()
        {
            var store = new SnippetStore(_dir);
            var added = store.Add("查重模板", "SELECT 1", "对账");
            Assert.Single(store.Items);

            Assert.True(store.Update(added.Id, "查重模板V2", "SELECT 2", "D365"));
            var reloaded = new SnippetStore(_dir);
            Assert.Single(reloaded.Items);
            Assert.Equal("查重模板V2", reloaded.Items[0].Name);
            Assert.Equal("SELECT 2", reloaded.Items[0].Sql);
            Assert.Equal("D365", reloaded.Items[0].Category);

            Assert.True(reloaded.Remove(added.Id));
            Assert.Empty(new SnippetStore(_dir).Items);
        }

        [Fact]
        public void TableDiffLauncher_HandlesMissingExeGracefully()
        {
            string csv = Path.Combine(_dir, "relay.csv");
            File.WriteAllText(csv, "a,b\n1,2\n");
            var res = TableDiffLauncher.Launch(csv, Path.Combine(_dir, "not_exist.exe"));
            Assert.False(res.Launched);
            Assert.Equal(csv, res.ExportedCsvPath);
        }

        [Fact]
        public void WorkspaceSession_CaptureSaveLoadRoundTrip()
        {
            var tables = new[]
            {
                new AttachedTable
                {
                    Alias = "t1", DisplayName = "销售 [Sheet1]", FilePath = @"D:\数据\销售.xlsx",
                    SheetName = "Sheet1", AllText = true, EncodingName = "xlsx"
                },
                new AttachedTable
                {
                    Alias = "t2", DisplayName = "编码.csv", FilePath = @"D:\数据\编码.csv",
                    EncodingName = "gb18030", AllText = false
                }
            };
            var tabs = new[]
            {
                new SessionSqlTab { Title = "覆盖检查", Sql = "SELECT * FROM t1;" },
                new SessionSqlTab { Title = "空标签", Sql = "" }
            };

            var captured = WorkspaceSession.Capture(tables, tabs, 1);
            Assert.Equal(2, captured.Files.Count);
            Assert.Equal(2, captured.Tabs.Count);
            Assert.Equal(1, captured.SelectedTabIndex);
            Assert.Equal(@"D:\数据\销售.xlsx", captured.Files[0].FilePath);
            Assert.Equal("Sheet1", captured.Files[0].SheetName);
            Assert.False(captured.Files[1].AllText);
            Assert.Equal("gb18030", captured.Files[1].EncodingName);
            Assert.Null(captured.Files[1].SheetName);

            string path = Path.Combine(_dir, "会话.ducklens.json");
            captured.Save(path);
            Assert.True(File.Exists(path));
            Assert.False(File.Exists(path + ".bak")); // 会话文件不额外生成 .bak

            var loaded = WorkspaceSession.Load(path);
            Assert.Equal(1, loaded.Version);
            Assert.Equal(2, loaded.Files.Count);
            Assert.Equal("t1", loaded.Files[0].Alias);
            Assert.True(loaded.Files[0].AllText);
            Assert.Equal("覆盖检查", loaded.Tabs[0].Title);
            Assert.Equal("SELECT * FROM t1;", loaded.Tabs[0].Sql);
            Assert.Equal(1, loaded.SelectedTabIndex);
            Assert.Contains("销售.xlsx", File.ReadAllText(path)); // 中文不转义，保持可读
        }

        [Fact]
        public void WorkspaceSession_LoadRejectsBadInputWithChineseErrors()
        {
            Assert.Throws<FriendlyException>(() => WorkspaceSession.Load(Path.Combine(_dir, "不存在.ducklens.json")));

            string invalid = Path.Combine(_dir, "bad.ducklens.json");
            File.WriteAllText(invalid, "{not json");
            Assert.Throws<FriendlyException>(() => WorkspaceSession.Load(invalid));

            string future = Path.Combine(_dir, "future.ducklens.json");
            File.WriteAllText(future, "{\"Version\":99,\"Files\":[],\"Tabs\":[]}");
            var exVersion = Assert.Throws<FriendlyException>(() => WorkspaceSession.Load(future));
            Assert.Contains("v99", exVersion.Message);

            string empty = Path.Combine(_dir, "empty.ducklens.json");
            File.WriteAllText(empty, "{\"Version\":1,\"Files\":[],\"Tabs\":[]}");
            var exEmpty = Assert.Throws<FriendlyException>(() => WorkspaceSession.Load(empty));
            Assert.Contains("没有可恢复", exEmpty.Message);
        }

        [Fact]
        public void TableDiffLauncher_OnlyAcceptsExactTableDiffExe()
        {
            string fake = Path.Combine(_dir, "TableDiff.Tests.exe");
            File.WriteAllText(fake, "not a launcher");
            string found = TableDiffLauncher.FindExecutable(fake);
            Assert.False(found != null && found.EndsWith("TableDiff.Tests.exe", StringComparison.OrdinalIgnoreCase));
        }
    }
}
