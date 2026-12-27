using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using MdViewer.Core;

namespace MdViewer.Tests
{
    public class VersionSnapshotStoreTests
    {
        private static string DocPath(TempDir dir)
        {
            return Path.Combine(dir.Path, "docs", "article.md");
        }

        [Fact]
        public void 相同内容连续写入会去重且能读回原文()
        {
            using (var dir = new TempDir())
            {
                string doc = DocPath(dir);
                string text = "# 标题\n\n第一版正文\n";

                var first = VersionSnapshotStore.Capture(dir.Path, doc, text, VersionSnapshotStore.ReasonSave);
                var duplicate = VersionSnapshotStore.Capture(dir.Path, doc, text, VersionSnapshotStore.ReasonConflict);

                Assert.NotNull(first);
                Assert.Null(duplicate);
                Assert.Equal(3, first.Lines);
                Assert.Equal("save", first.Reason);

                var list = VersionSnapshotStore.List(dir.Path, doc);
                Assert.Single(list);
                Assert.Equal(text, VersionSnapshotStore.ReadContent(dir.Path, doc, list[0]));
                Assert.True(File.Exists(Path.Combine(VersionSnapshotStore.DirFor(dir.Path, doc), first.FileName)));
            }
        }

        [Fact]
        public void 超过上限淘汰最旧的save快照并优先保留conflict与manual()
        {
            using (var dir = new TempDir())
            {
                string doc = DocPath(dir);
                var start = new DateTimeOffset(2026, 12, 27, 10, 0, 0, TimeSpan.FromHours(8));

                // 先写两条受保护快照，再写 103 条 save 快照
                var conflict = VersionSnapshotStore.Capture(dir.Path, doc, "conflict-content", VersionSnapshotStore.ReasonConflict, start);
                var manual = VersionSnapshotStore.Capture(dir.Path, doc, "manual-content", VersionSnapshotStore.ReasonManual, start.AddSeconds(1));
                Assert.NotNull(conflict);
                Assert.NotNull(manual);

                for (int i = 0; i < VersionSnapshotStore.MaxPerDocument + 3; i++)
                {
                    var entry = VersionSnapshotStore.Capture(dir.Path, doc, "save-content-" + i,
                        VersionSnapshotStore.ReasonSave, start.AddSeconds(10 + i));
                    Assert.NotNull(entry);
                }

                var list = VersionSnapshotStore.List(dir.Path, doc);
                Assert.Equal(VersionSnapshotStore.MaxPerDocument, list.Count);
                Assert.Contains(list, e => e.Id == conflict.Id);
                Assert.Contains(list, e => e.Id == manual.Id);
                Assert.DoesNotContain(list, e => e.Sha256 == conflict.Sha256 && e.Reason == "save");

                // 最老的 save 快照（save-content-0）应已被淘汰，最新的保留
                Assert.DoesNotContain(list, e => e.Sha256 == Hash("save-content-0"));
                Assert.Contains(list, e => e.Sha256 == Hash("save-content-" + (VersionSnapshotStore.MaxPerDocument + 2)));

                // 索引与磁盘文件保持一致
                string snapDir = VersionSnapshotStore.DirFor(dir.Path, doc);
                string[] mdFiles = Directory.GetFiles(snapDir, "*.md");
                Assert.Equal(list.Count, mdFiles.Length);
                foreach (var entry in list)
                    Assert.True(File.Exists(Path.Combine(snapDir, entry.FileName)));
            }
        }

        [Fact]
        public void 索引损坏时能隔离坏文件并从现存快照重建()
        {
            using (var dir = new TempDir())
            {
                string doc = DocPath(dir);
                var saved = VersionSnapshotStore.Capture(dir.Path, doc, "重要正文", VersionSnapshotStore.ReasonSave);
                Assert.NotNull(saved);

                string indexPath = VersionSnapshotStore.IndexPath(dir.Path, doc);
                File.WriteAllText(indexPath, "{ this is not valid json !!!");

                var list = VersionSnapshotStore.List(dir.Path, doc);
                Assert.Single(list);
                Assert.Equal("重要正文", VersionSnapshotStore.ReadContent(dir.Path, doc, list[0]));
                Assert.True(Directory.GetFiles(Path.GetDirectoryName(indexPath), "index.json.corrupt-*").Length >= 1);

                // 损坏后继续写入新快照也正常
                var next = VersionSnapshotStore.Capture(dir.Path, doc, "新的正文", VersionSnapshotStore.ReasonSave);
                Assert.NotNull(next);
                Assert.Equal(2, VersionSnapshotStore.List(dir.Path, doc).Count);
            }
        }

        [Fact]
        public void 同一文档不同大小写路径落在同一个快照目录()
        {
            using (var dir = new TempDir())
            {
                string lower = Path.Combine(dir.Path, "docs", "article.md");
                string upper = Path.Combine(dir.Path, "DOCS", "ARTICLE.MD");

                Assert.Equal(VersionSnapshotStore.HashPath(lower), VersionSnapshotStore.HashPath(upper));

                var a = VersionSnapshotStore.Capture(dir.Path, lower, "第一版", VersionSnapshotStore.ReasonSave);
                var b = VersionSnapshotStore.Capture(dir.Path, upper, "第二版", VersionSnapshotStore.ReasonSave);

                Assert.NotNull(a);
                Assert.NotNull(b);
                Assert.Equal(VersionSnapshotStore.DirFor(dir.Path, lower), VersionSnapshotStore.DirFor(dir.Path, upper));
                Assert.Equal(2, VersionSnapshotStore.List(dir.Path, lower).Count);
                Assert.Equal(2, VersionSnapshotStore.List(dir.Path, upper).Count);
            }
        }

        [Fact]
        public void 索引里记录的快照文件丢失时自动过滤()
        {
            using (var dir = new TempDir())
            {
                string doc = DocPath(dir);
                var a = VersionSnapshotStore.Capture(dir.Path, doc, "A", VersionSnapshotStore.ReasonSave);
                var b = VersionSnapshotStore.Capture(dir.Path, doc, "B", VersionSnapshotStore.ReasonSave);
                Assert.NotNull(a);
                Assert.NotNull(b);

                File.Delete(Path.Combine(VersionSnapshotStore.DirFor(dir.Path, doc), a.FileName));

                var list = VersionSnapshotStore.List(dir.Path, doc);
                Assert.Single(list);
                Assert.Equal(b.Id, list[0].Id);
            }
        }

        [Fact]
        public void 删除单条与清空文档快照同步删除磁盘文件()
        {
            using (var dir = new TempDir())
            {
                string doc = DocPath(dir);
                var a = VersionSnapshotStore.Capture(dir.Path, doc, "A", VersionSnapshotStore.ReasonSave);
                var b = VersionSnapshotStore.Capture(dir.Path, doc, "B", VersionSnapshotStore.ReasonConflict);
                Assert.NotNull(a);
                Assert.NotNull(b);

                Assert.True(VersionSnapshotStore.Delete(dir.Path, doc, a.Id));
                Assert.Single(VersionSnapshotStore.List(dir.Path, doc));
                Assert.False(File.Exists(Path.Combine(VersionSnapshotStore.DirFor(dir.Path, doc), a.FileName)));

                Assert.Equal(1, VersionSnapshotStore.Clear(dir.Path, doc));
                Assert.Empty(VersionSnapshotStore.List(dir.Path, doc));
                Assert.Empty(Directory.GetFiles(VersionSnapshotStore.DirFor(dir.Path, doc), "*.md"));
            }
        }

        private static string Hash(string content)
        {
            byte[] hash = System.Security.Cryptography.SHA256.HashData(System.Text.Encoding.UTF8.GetBytes(content));
            return Convert.ToHexString(hash).ToLowerInvariant();
        }
    }
}
