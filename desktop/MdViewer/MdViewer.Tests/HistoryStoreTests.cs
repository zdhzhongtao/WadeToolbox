using System;
using System.Collections.Generic;
using System.IO;
using MdViewer.Core;

namespace MdViewer.Tests
{
    /// <summary>0.5.6：历史从 settings.json 拆到 history.json。</summary>
    public class HistoryStoreTests
    {
        [Fact]
        public void 老配置里的历史能迁移过来()
        {
            using (var dir = new TempDir())
            {
                dir.File("settings.json",
                    "{\"Version\":4,\"Theme\":\"dark\","
                    + "\"RecentFiles\":[\"C:\\\\a.md\",\"C:\\\\b.md\"],"
                    + "\"LastDir\":\"C:\\\\docs\","
                    + "\"OpenTabs\":[\"C:\\\\a.md\"]}");

                HistoryData history = HistoryStore.Load(dir.Path);

                Assert.Equal(2, history.RecentEntries.Count);
                Assert.Equal(@"C:\a.md", history.RecentEntries[0].Path);
                Assert.Equal(@"C:\docs", history.LastDir);
                Assert.Single(history.OpenTabs);
                Assert.True(File.Exists(HistoryStore.PathIn(dir.Path)) == false);
            }
        }

        [Fact]
        public void 历史存读往返并收敛上限()
        {
            using (var dir = new TempDir())
            {
                var history = new HistoryData();
                for (int i = 0; i < 20; i++)
                {
                    history.RecentEntries.Add(new RecentEntry
                    {
                        Path = Path.Combine(dir.Path, "f" + i + ".md"),
                        OpenedAt = DateTimeOffset.Now.ToString("o")
                    });
                    history.ScrollPositions[Path.Combine(dir.Path, "f" + i + ".md")] = 0.5;
                }

                HistoryStore.Save(dir.Path, history);
                HistoryData loaded = HistoryStore.Load(dir.Path);

                Assert.Equal(RecentFiles.MaxCount, loaded.RecentEntries.Count);
                Assert.Equal(HistoryStore.MaxScrollPositions, loaded.ScrollPositions.Count);
            }
        }

        [Fact]
        public void 清空历史后只剩空文件()
        {
            using (var dir = new TempDir())
            {
                var history = new HistoryData { LastDocument = @"C:\a.md" };
                history.RecentEntries.Add(new RecentEntry { Path = @"C:\a.md" });
                HistoryStore.Save(dir.Path, history);

                HistoryStore.Clear(dir.Path);
                HistoryData loaded = HistoryStore.Load(dir.Path);

                Assert.Empty(loaded.RecentEntries);
                Assert.Empty(loaded.ScrollPositions);
                Assert.Empty(loaded.OpenTabs);
                Assert.Empty(loaded.PinnedTabs);
                Assert.Equal(string.Empty, loaded.LastDocument);
            }
        }

        [Fact]
        public void 固定标签只保留仍在打开列表里的路径()
        {
            using (var dir = new TempDir())
            {
                string a = Path.Combine(dir.Path, "a.md");
                string b = Path.Combine(dir.Path, "b.md");
                string closed = Path.Combine(dir.Path, "closed.md");

                var history = new HistoryData();
                history.OpenTabs.Add(a);
                history.OpenTabs.Add(b);
                history.PinnedTabs.Add(a);
                history.PinnedTabs.Add(a);
                history.PinnedTabs.Add(closed);

                HistoryStore.Save(dir.Path, history);
                HistoryData loaded = HistoryStore.Load(dir.Path);

                Assert.Equal(2, loaded.OpenTabs.Count);
                Assert.Single(loaded.PinnedTabs);
                Assert.Equal(Path.GetFullPath(a), loaded.PinnedTabs[0]);
            }
        }

        [Fact]
        public void 设置文件里不再写历史字段()
        {
            using (var dir = new TempDir())
            {
                var settings = new AppSettings();
                settings.RecentEntries.Add(new RecentEntry { Path = @"C:\a.md" });
                settings.OpenTabs.Add(@"C:\a.md");

                SettingsStore.Save(dir.Path, settings);

                string json = File.ReadAllText(SettingsStore.PathIn(dir.Path));
                Assert.DoesNotContain("RecentEntries", json);
                Assert.DoesNotContain("OpenTabs", json);
                Assert.DoesNotContain("ScrollPositions", json);
                Assert.DoesNotContain("TabModes", json);
            }
        }

        [Fact]
        public void 标签模式归一化并只保留打开且非阅读态的标签()
        {
            Assert.Equal("split", HistoryStore.NormalizeTabMode("SPLIT"));
            Assert.Equal("ir", HistoryStore.NormalizeTabMode(" ir "));
            Assert.Equal("read", HistoryStore.NormalizeTabMode("read"));
            Assert.Equal("read", HistoryStore.NormalizeTabMode("unknown"));
            Assert.Equal("read", HistoryStore.NormalizeTabMode(null));

            using (var dir = new TempDir())
            {
                string a = Path.Combine(dir.Path, "a.md");
                string b = Path.Combine(dir.Path, "b.md");
                string c = Path.Combine(dir.Path, "c.md");
                string closed = Path.Combine(dir.Path, "closed.md");

                var history = new HistoryData();
                history.OpenTabs.Add(a);
                history.OpenTabs.Add(b);
                history.OpenTabs.Add(c);
                history.TabModes[a] = "SPLIT";
                history.TabModes[b] = "ir";
                history.TabModes[c] = "read";
                history.TabModes[closed] = "split";

                HistoryStore.Save(dir.Path, history);
                HistoryData loaded = HistoryStore.Load(dir.Path);

                Assert.Equal(2, loaded.TabModes.Count);
                Assert.Equal("split", loaded.TabModes[Path.GetFullPath(a)]);
                Assert.Equal("ir", loaded.TabModes[Path.GetFullPath(b)]);
                Assert.False(loaded.TabModes.ContainsKey(Path.GetFullPath(c)));
                Assert.False(loaded.TabModes.ContainsKey(Path.GetFullPath(closed)));

                HistoryStore.Clear(dir.Path);
                Assert.Empty(HistoryStore.Load(dir.Path).TabModes);
            }
        }

        [Fact]
        public void 重置设置时保留标签模式()
        {
            var settings = new AppSettings();
            settings.OpenTabs.Add(@"C:\docs\a.md");
            settings.OpenTabs.Add(@"C:\docs\b.md");
            settings.TabModes[@"C:\docs\a.md"] = "split";
            settings.TabModes[@"C:\docs\b.md"] = "ir";

            AppSettings reset = SettingsStore.Reset(settings);

            Assert.Equal("split", reset.TabModes[@"c:\docs\a.md"]);
            Assert.Equal("ir", reset.TabModes[@"C:\DOCS\B.MD"]);
        }
    }
}
