using System;
using System.IO;
using System.Linq;
using System.Text.Json;
using MdViewer.Cli;
using MdViewer.Core;
using Xunit;

namespace MdViewer.Tests
{
    public sealed class V0914BorrowingFeaturesTests
    {
        // ───────────────────────── TextDiff.MapLine / RevertHunk ─────────────────────────

        [Fact]
        public void TextDiff_MapLine_前插删除与边界映射准确()
        {
            string oldText = "L0\nL1\nL2\nL3\nL4";
            string insertedAbove = "NEW1\nNEW2\nL0\nL1\nL2\nL3\nL4";
            Assert.Equal(4, TextDiff.MapLine(oldText, insertedAbove, 2));
            Assert.Equal(0, TextDiff.MapLine(oldText, insertedAbove, -3));

            string deletedAbove = "L0\nL3\nL4";
            Assert.Equal(1, TextDiff.MapLine(oldText, deletedAbove, 3));
            Assert.Equal(2, TextDiff.MapLine(oldText, deletedAbove, 99));
        }

        [Fact]
        public void TextDiff_RevertHunk_按块精准恢复并保留其他改动与换行风格()
        {
            string snap = "line1\nline2\nline3\nline4\nline5";
            string cur = "line1-MOD\nline2\nline3\nline4\nline5-MOD";

            // 只恢复第 0 块（line1），保留第 1 块（line5-MOD）
            string afterFirst = TextDiff.RevertHunk(snap, cur, 0);
            Assert.Equal("line1\nline2\nline3\nline4\nline5-MOD", afterFirst);

            // 只恢复第 1 块（line5），保留第 0 块（line1-MOD）
            string afterSecond = TextDiff.RevertHunk(snap, cur, 1);
            Assert.Equal("line1-MOD\nline2\nline3\nline4\nline5", afterSecond);

            // 保留 CRLF 风格
            string snapCrlf = "a\r\nb\r\nc";
            string curCrlf = "a1\r\nb\r\nc1";
            string reverted = TextDiff.RevertHunk(snapCrlf, curCrlf, 0);
            Assert.Equal("a\r\nb\r\nc1", reverted);
        }

        // ───────────────────────── WorkspaceSnapshotStore (CoW) ─────────────────────────

        [Fact]
        public void WorkspaceSnapshotStore_CoW去重与Diff以及按块按文件按会话恢复()
        {
            using (var dir = new TempDir())
            {
                string dataDir = Path.Combine(dir.Path, "data");
                string vault = Path.Combine(dir.Path, "vault");
                Directory.CreateDirectory(vault);

                string a = Path.Combine(vault, "a.md");
                string b = Path.Combine(vault, "b.md");
                File.WriteAllText(a, "# A\nline1\nline2\nline3\nline4");
                File.WriteAllText(b, "same-content");

                var s1 = WorkspaceSnapshotStore.Capture(dataDir, vault, WorkspaceSnapshotStore.ReasonAgent, "before-edit");
                Assert.NotNull(s1);
                Assert.Equal(2, s1.FileCount);

                // 再次拍照（内容未变），对象库 blob 数量不应翻倍（CoW 去重）
                int blobCount1 = Directory.GetFiles(WorkspaceSnapshotStore.ObjectsDir(dataDir), "*.blob", SearchOption.AllDirectories).Length;
                var s2 = WorkspaceSnapshotStore.Capture(dataDir, vault, WorkspaceSnapshotStore.ReasonManual, "dup");
                int blobCount2 = Directory.GetFiles(WorkspaceSnapshotStore.ObjectsDir(dataDir), "*.blob", SearchOption.AllDirectories).Length;
                Assert.Equal(blobCount1, blobCount2);
                Assert.NotNull(s2);

                // 修改 a.md（两处变更）、删除 b.md、新增 c.md
                File.WriteAllText(a, "# A-CHANGED\nline1\nline2\nline3\nline4-CHANGED");
                File.Delete(b);
                string c = Path.Combine(vault, "c.md");
                File.WriteAllText(c, "# C");

                var changes = WorkspaceSnapshotStore.ComputeDiff(dataDir, s1);
                Assert.Equal(3, changes.Count);
                Assert.Contains(changes, x => x.RelativePath == "a.md" && x.Kind == "modified");
                Assert.Contains(changes, x => x.RelativePath == "b.md" && x.Kind == "deleted");
                Assert.Contains(changes, x => x.RelativePath == "c.md" && x.Kind == "added");

                // 按块恢复 a.md 的第 0 块（保留第 1 块）
                Assert.True(WorkspaceSnapshotStore.RestoreHunk(dataDir, s1, "a.md", 0, out string hErr), hErr);
                string aAfterHunk = File.ReadAllText(a);
                Assert.StartsWith("# A\n", aAfterHunk);
                Assert.EndsWith("line4-CHANGED", aAfterHunk);

                // 路径穿越必须拒绝
                Assert.False(WorkspaceSnapshotStore.RestoreFile(dataDir, s1, "../escape.md", out _));

                // 按文件恢复 b.md
                Assert.True(WorkspaceSnapshotStore.RestoreFile(dataDir, s1, "b.md", out string fErr), fErr);
                Assert.True(File.Exists(b));
                Assert.Equal("same-content", File.ReadAllText(b));
            }
        }

        // ───────────────────────── SearchMatcher / WorkspaceIndex ─────────────────────────

        [Fact]
        public void SearchMatcher与WorkspaceIndex支持大小写正则模糊与范围隔离()
        {
            Assert.True(SearchMatcher.TryValidateRegex("foo\\d+", false, out _, out _));
            Assert.False(SearchMatcher.TryValidateRegex("[unclosed", false, out _, out string rxErr));
            Assert.NotNull(rxErr);

            Assert.True(SearchMatcher.Score("HelloWorld.md", "", "", "HW", new SearchOptions { CaseSensitive = true, Fuzzy = true }) > 0);
            Assert.True(SearchMatcher.Score("HelloWorld.md", "", "", "hw", new SearchOptions { CaseSensitive = true, Fuzzy = false }) < 0);

            using (var dir = new TempDir())
            {
                string rootA = Path.Combine(dir.Path, "vaultA");
                string rootB = Path.Combine(dir.Path, "vaultB");
                Directory.CreateDirectory(rootA);
                Directory.CreateDirectory(rootB);

                File.WriteAllText(Path.Combine(rootA, "alpha.md"), "# Alpha\nTicket-1234 CaseWord");
                File.WriteAllText(Path.Combine(rootB, "beta.md"), "# Beta\nTicket-9999 caseword");

                using (var idx = new WorkspaceIndex())
                {
                    idx.BuildOrRefresh(new[] { rootA, rootB });

                    // 范围隔离
                    var scopedHits = idx.Search("Ticket", new WorkspaceSearchOptions { RootPath = rootA });
                    Assert.Single(scopedHits);
                    Assert.Equal("alpha.md", scopedHits[0].FileName);

                    // 正则
                    var rxHits = idx.Search(@"Ticket-12\d{2}", new WorkspaceSearchOptions { UseRegex = true });
                    Assert.Single(rxHits);
                    Assert.Equal("alpha.md", rxHits[0].FileName);

                    // 非法正则安全返回空
                    var badRx = idx.Search("[broken", new WorkspaceSearchOptions { UseRegex = true });
                    Assert.Empty(badRx);

                    // 大小写区分
                    var csHits = idx.Search("CaseWord", new WorkspaceSearchOptions { CaseSensitive = true });
                    Assert.Single(csHits);
                    Assert.Equal("alpha.md", csHits[0].FileName);

                    // 模糊匹配
                    var fuzzyHits = idx.Search("Tkt1234", new WorkspaceSearchOptions { Fuzzy = true });
                    Assert.Contains(fuzzyHits, h => h.FileName == "alpha.md");
                }
            }
        }

        // ───────────────────────── AttachmentLifecycle ─────────────────────────

        [Fact]
        public void AttachmentLifecycle识别移除与孤儿图片且保护共享图片与跳过代码块()
        {
            using (var dir = new TempDir())
            {
                string doc = Path.Combine(dir.Path, "note.md");
                string sibling = Path.Combine(dir.Path, "other.md");
                string assetsDir = Path.Combine(dir.Path, "note.assets");
                Directory.CreateDirectory(assetsDir);

                string keepImg = Path.Combine(assetsDir, "keep.png");
                string dropImg = Path.Combine(assetsDir, "drop.png");
                string sharedImg = Path.Combine(assetsDir, "shared.png");
                string orphanImg = Path.Combine(assetsDir, "orphan.png");
                File.WriteAllBytes(keepImg, new byte[] { 1 });
                File.WriteAllBytes(dropImg, new byte[] { 2 });
                File.WriteAllBytes(sharedImg, new byte[] { 3 });
                File.WriteAllBytes(orphanImg, new byte[] { 4 });

                string oldMd =
                    "![](<note.assets/keep.png>)\n" +
                    "![d](note.assets/drop.png)\n" +
                    "<img src=\"note.assets/shared.png\" />\n" +
                    "```md\n![](note.assets/orphan.png)\n```\n";
                string newMd = "![](<note.assets/keep.png>)\n";

                File.WriteAllText(doc, newMd);
                File.WriteAllText(sibling, "![](note.assets/shared.png)");

                var removed = AttachmentLifecycle.FindRemovedAssets(oldMd, newMd, doc);
                Assert.Single(removed);
                Assert.Equal(Path.GetFullPath(dropImg), removed[0]);

                var orphans = AttachmentLifecycle.FindOrphanedAssets(newMd, doc);
                Assert.Equal(2, orphans.Count);
                Assert.Contains(Path.GetFullPath(dropImg), orphans);
                Assert.Contains(Path.GetFullPath(orphanImg), orphans);
                Assert.DoesNotContain(Path.GetFullPath(sharedImg), orphans);

                Assert.False(AttachmentLifecycle.CanRecycleEntireAssetsDir(doc));
            }
        }

        // ───────────────────────── PdfExportPlan.ResolveDiagramPage ─────────────────────────

        [Fact]
        public void PdfExportPlan_ResolveDiagramPage计算与钳制准确()
        {
            var wide = PdfExportPlan.ResolveDiagramPage(1920, 480);
            Assert.True(wide.Landscape);
            Assert.InRange(wide.PageWidthInches, 4.0, 42.0);
            Assert.InRange(wide.PageHeightInches, 4.0, 42.0);
            Assert.False(wide.ShouldPrintHeaderAndFooter);
            Assert.True(wide.KeepTheme);

            var tiny = PdfExportPlan.ResolveDiagramPage(10, 10);
            Assert.Equal(4.0, tiny.PageWidthInches);
            Assert.Equal(4.0, tiny.PageHeightInches);

            var huge = PdfExportPlan.ResolveDiagramPage(99999, 50000);
            Assert.Equal(42.0, huge.PageWidthInches);
            Assert.Equal(42.0, huge.PageHeightInches);
        }

        // ───────────────────────── CLI 新子命令 & MCP 端到端 ─────────────────────────

        [Fact]
        public void CliRunner新增links_tags_files_snapshot与regex搜索()
        {
            using (var dir = new TempDir())
            {
                string dataDir = Path.Combine(dir.Path, "data");
                string vault = Path.Combine(dir.Path, "vault");
                Directory.CreateDirectory(dataDir);
                Directory.CreateDirectory(vault);

                string a = Path.Combine(vault, "a.md");
                string b = Path.Combine(vault, "b.md");
                File.WriteAllText(a, "---\ntitle: 文档A\ntags: [alpha, demo]\n---\n\n# A\n关联 [[b]] 与 [[missing-note]]。\nID-42");
                File.WriteAllText(b, "---\ntitle: 文档B\ntags: [demo]\n---\n\n# B\n引用 [[a]]。");

                (int Code, string Out, string Err) Run(params string[] args)
                {
                    var outW = new StringWriter();
                    var errW = new StringWriter();
                    return (CliRunner.Run(args, outW, errW, dataDir), outW.ToString(), errW.ToString());
                }

                // links
                var linksRes = Run("links", a, "--root", vault, "--json");
                Assert.Equal(CliRunner.ExitOk, linksRes.Code);
                using (var doc = JsonDocument.Parse(linksRes.Out))
                {
                    Assert.Equal(2, doc.RootElement.GetProperty("outgoing").GetArrayLength());
                    Assert.Equal(1, doc.RootElement.GetProperty("backlinks").GetArrayLength());
                }

                // tags
                var tagsRes = Run("tags", "--root", vault, "--json");
                Assert.Equal(CliRunner.ExitOk, tagsRes.Code);
                using (var doc = JsonDocument.Parse(tagsRes.Out))
                {
                    Assert.True(doc.RootElement.GetProperty("count").GetInt32() >= 2);
                }

                // files
                var filesRes = Run("files", "--root", vault, "--json");
                Assert.Equal(CliRunner.ExitOk, filesRes.Code);
                using (var doc = JsonDocument.Parse(filesRes.Out))
                {
                    Assert.Equal(2, doc.RootElement.GetProperty("count").GetInt32());
                }

                // regex search
                var rxRes = Run("search", @"ID-\d{2}", "--root", vault, "--regex", "--json");
                Assert.Equal(CliRunner.ExitOk, rxRes.Code);
                using (var doc = JsonDocument.Parse(rxRes.Out))
                {
                    Assert.Equal(1, doc.RootElement.GetProperty("count").GetInt32());
                }

                // snapshot create -> list -> modify -> diff -> restore
                var capRes = Run("snapshot", "create", "--root", vault, "--label", "test", "--json");
                Assert.Equal(CliRunner.ExitOk, capRes.Code);
                string sid;
                using (var doc = JsonDocument.Parse(capRes.Out))
                    sid = doc.RootElement.GetProperty("id").GetString();

                var listRes = Run("snapshot", "list", "--root", vault, "--json");
                Assert.Equal(CliRunner.ExitOk, listRes.Code);

                File.WriteAllText(a, "# A Modified\nID-99");
                var diffRes = Run("snapshot", "diff", sid, "--json");
                Assert.Equal(CliRunner.ExitOk, diffRes.Code);

                var restRes = Run("snapshot", "restore", sid, "--file", "a.md", "--json");
                Assert.Equal(CliRunner.ExitOk, restRes.Code);
                Assert.Contains("ID-42", File.ReadAllText(a));
            }
        }

        [Fact]
        public void McpServer端到端JsonRpc工具列表检索与越界拦截()
        {
            using (var dir = new TempDir())
            {
                string dataDir = Path.Combine(dir.Path, "data");
                string vault = Path.Combine(dir.Path, "vault");
                string outside = Path.Combine(dir.Path, "secret.md");
                Directory.CreateDirectory(dataDir);
                Directory.CreateDirectory(vault);

                string note = Path.Combine(vault, "guide.md");
                File.WriteAllText(note, "---\ntags: [mcp]\n---\n\n# MCP 指南\n支持离线只读查询。\n");
                File.WriteAllText(outside, "top-secret");

                string reqs = string.Join("\n", new[]
                {
                    "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"initialize\",\"params\":{}}",
                    "{\"jsonrpc\":\"2.0\",\"method\":\"notifications/initialized\"}",
                    "{\"jsonrpc\":\"2.0\",\"id\":2,\"method\":\"tools/list\"}",
                    JsonSerializer.Serialize(new { jsonrpc = "2.0", id = 3, method = "tools/call", @params = new { name = "search_notes", arguments = new { query = "离线只读" } } }),
                    JsonSerializer.Serialize(new { jsonrpc = "2.0", id = 4, method = "tools/call", @params = new { name = "read_note", arguments = new { path = outside } } }),
                    JsonSerializer.Serialize(new { jsonrpc = "2.0", id = 5, method = "tools/call", @params = new { name = "create_workspace_snapshot", arguments = new { label = "agent-check" } } })
                }) + "\n";

                var output = new StringWriter();
                int code = McpServer.Run(new StringReader(reqs), output, new[] { vault }, dataDir);
                Assert.Equal(CliRunner.ExitOk, code);

                string[] lines = output.ToString()
                    .Split(new[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries);
                Assert.Equal(5, lines.Length);

                using (var d1 = JsonDocument.Parse(lines[0]))
                    Assert.Equal("mdviewer-mcp", d1.RootElement.GetProperty("result").GetProperty("serverInfo").GetProperty("name").GetString());

                using (var d2 = JsonDocument.Parse(lines[1]))
                    Assert.Equal(8, d2.RootElement.GetProperty("result").GetProperty("tools").GetArrayLength());

                using (var d3 = JsonDocument.Parse(lines[2]))
                {
                    Assert.False(d3.RootElement.GetProperty("result").GetProperty("isError").GetBoolean());
                    string txt = d3.RootElement.GetProperty("result").GetProperty("content")[0].GetProperty("text").GetString();
                    Assert.Contains("guide.md", txt);
                }

                // 越界读取必须返回 isError = true
                using (var d4 = JsonDocument.Parse(lines[3]))
                    Assert.True(d4.RootElement.GetProperty("result").GetProperty("isError").GetBoolean());

                using (var d5 = JsonDocument.Parse(lines[4]))
                {
                    Assert.False(d5.RootElement.GetProperty("result").GetProperty("isError").GetBoolean());
                    string txt = d5.RootElement.GetProperty("result").GetProperty("content")[0].GetProperty("text").GetString();
                    Assert.Contains("agent-check", txt);
                }
            }
        }
    }
}
