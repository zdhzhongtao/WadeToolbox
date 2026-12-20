using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using WorkspaceLauncher.Core;
using WorkspaceLauncher.Core.Models;

namespace WorkspaceLauncher.Tests
{
    public class UrlMatcherAndUsageTests : IDisposable
    {
        private readonly string _tempDir;

        public UrlMatcherAndUsageTests()
        {
            _tempDir = Path.Combine(Path.GetTempPath(), "wl-usage-test-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(_tempDir);
        }

        public void Dispose()
        {
            try { if (Directory.Exists(_tempDir)) Directory.Delete(_tempDir, true); } catch { }
        }

        [Fact]
        public void UrlMatcher_FindsUniqueProjectAndEntry_FromEmbeddedText()
        {
            var projects = BuildSampleProjects();
            string clip = "帮我看下这个记录 https://ccp-test.example.invalid/main.aspx?appid=aaa-111&pagetype=entityrecord&etn=account。谢谢！";

            UrlMatchResult res = UrlMatcher.Match(clip, projects);

            Assert.Equal(UrlMatchKind.UniqueMatch, res.Kind);
            Assert.Single(res.Matches);
            Assert.Equal("ccp", res.Matches[0].Project.Id);
            Assert.Equal("ccp-app-a", res.Matches[0].Entry.Id);
            Assert.False(res.Matches[0].IsProduction);
        }

        [Fact]
        public void UrlMatcher_RespectsPathSegmentBoundary()
        {
            var projects = new List<ProjectConfig>
            {
                new ProjectConfig
                {
                    Id = "app",
                    Name = "App",
                    TestUrls = new List<UrlEntry>
                    {
                        new UrlEntry { Id = "u1", Label = "App", Url = "https://shared.example.invalid/app" }
                    }
                }
            };

            Assert.Equal(UrlMatchKind.UniqueMatch, UrlMatcher.Match("https://shared.example.invalid/app/orders", projects).Kind);
            Assert.Equal(UrlMatchKind.NoMatch, UrlMatcher.Match("https://shared.example.invalid/apple/orders", projects).Kind);
        }

        [Fact]
        public void UrlMatcher_ReturnsMultipleCandidates_WhenAmbiguous()
        {
            var projects = new List<ProjectConfig>
            {
                new ProjectConfig
                {
                    Id = "p1",
                    Name = "Proj 1",
                    TestUrls = new List<UrlEntry>
                    {
                        new UrlEntry { Id = "u1", Label = "Shared", Url = "https://shared.example.invalid/crm/" }
                    }
                },
                new ProjectConfig
                {
                    Id = "p2",
                    Name = "Proj 2",
                    TestUrls = new List<UrlEntry>
                    {
                        new UrlEntry { Id = "u2", Label = "Shared", Url = "https://shared.example.invalid/crm/" }
                    }
                }
            };

            UrlMatchResult res = UrlMatcher.Match("https://shared.example.invalid/crm/home", projects);

            Assert.Equal(UrlMatchKind.MultipleMatches, res.Kind);
            Assert.Equal(2, res.Matches.Count);
        }

        [Fact]
        public void UrlMatcher_HandlesNoUrlAndUnrelatedUrl()
        {
            var projects = BuildSampleProjects();

            Assert.Equal(UrlMatchKind.NoUrlInText, UrlMatcher.Match("今天天气不错", projects).Kind);
            Assert.Equal(UrlMatchKind.NoMatch, UrlMatcher.Match("https://unrelated.example.invalid/foo", projects).Kind);
        }

        [Fact]
        public void UsageStore_RecordsCountsAndSortsPinnedThenRecentThenDisabledLast()
        {
            var store = new UsageStore(_tempDir);
            var t1 = new DateTimeOffset(2026, 12, 19, 9, 0, 0, TimeSpan.FromHours(8));
            var t2 = t1.AddHours(2);

            store.RecordProjectLaunch("p2", t1);
            store.RecordProjectLaunch("p3", t2);
            store.RecordProjectLaunch("p3", t2.AddMinutes(5));

            UsageData data = store.LoadUsage();
            Assert.Equal(2, store.GetRecord(data, "p3").LaunchCount);

            var projects = new List<ProjectConfig>
            {
                new ProjectConfig { Id = "p1", Name = "Disabled", Disabled = true },
                new ProjectConfig { Id = "p2", Name = "Older" },
                new ProjectConfig { Id = "p3", Name = "Recent" },
                new ProjectConfig { Id = "p4", Name = "Pinned", Pinned = true }
            };

            IReadOnlyList<ProjectConfig> byRecent = store.SortProjects(projects, data, sortByRecent: true);
            Assert.Equal(new[] { "p4", "p3", "p2", "p1" }, byRecent.Select(p => p.Id).ToArray());

            IReadOnlyList<ProjectConfig> byOrder = store.SortProjects(projects, data, sortByRecent: false);
            Assert.Equal(new[] { "p4", "p2", "p3", "p1" }, byOrder.Select(p => p.Id).ToArray());
        }

        [Fact]
        public void UsageStore_RotatesLaunchLogToMax100_AndSanitizesDelimiters()
        {
            var store = new UsageStore(_tempDir);
            var entries = Enumerable.Range(1, 125).Select(i => new LaunchLogEntry
            {
                Timestamp = DateTimeOffset.Now.AddSeconds(i),
                BatchId = "b1",
                ProjectId = "ccp",
                ProjectName = "CCP",
                ActionType = "TestUrl",
                ActionLabel = $"Item {i} | x",
                Success = i % 2 == 0,
                Summary = $"line1\nline2 #{i}"
            }).ToList();

            store.AppendLogs(entries);

            IReadOnlyList<LaunchLogEntry> read = store.ReadRecentLogs();
            Assert.Equal(UsageStore.MaxLogEntries, read.Count);
            Assert.Contains("#125", read[0].Summary, StringComparison.Ordinal);
            Assert.Contains("#26", read[read.Count - 1].Summary, StringComparison.Ordinal);
            Assert.DoesNotContain("\n", read[0].Summary, StringComparison.Ordinal);
        }

        private static List<ProjectConfig> BuildSampleProjects() =>
            new List<ProjectConfig>
            {
                new ProjectConfig
                {
                    Id = "ccp",
                    Name = "CCP",
                    TestUrls = new List<UrlEntry>
                    {
                        new UrlEntry { Id = "ccp-app-a", Label = "App A", Url = "https://ccp-test.example.invalid/main.aspx?appid=aaa-111" },
                        new UrlEntry { Id = "ccp-app-b", Label = "App B", Url = "https://ccp-test.example.invalid/main.aspx?appid=bbb-222" }
                    },
                    ProdUrls = new List<UrlEntry>
                    {
                        new UrlEntry { Id = "ccp-prod", Label = "Prod", Url = "https://ccp-prod.example.invalid/main.aspx" }
                    }
                }
            };
        [Fact]
        public void UrlMatcher_ExtractsAllUrls_AndKeepsBalancedParentheses()
        {
            string clip = "(见 https://a.example.invalid/app(detail)) 以及 https://b.example.invalid/x?y=1。";
            IReadOnlyList<string> urls = UrlMatcher.ExtractAllUrls(clip);
            Assert.Equal(2, urls.Count);
            Assert.Equal("https://a.example.invalid/app(detail)", urls[0]);
            Assert.Equal("https://b.example.invalid/x?y=1", urls[1]);

            var projects = new List<ProjectConfig>
            {
                new ProjectConfig
                {
                    Id = "p1", Name = "P1",
                    TestUrls = new List<UrlEntry>
                    {
                        new UrlEntry { Id = "t1", Label = "B", Url = "https://b.example.invalid/x" }
                    }
                }
            };
            UrlMatchResult res = UrlMatcher.MatchUrl(urls[1], projects);
            Assert.Equal(UrlMatchKind.UniqueMatch, res.Kind);
            Assert.Equal("P1", res.Matches[0].Project.Name);
        }

    }
}