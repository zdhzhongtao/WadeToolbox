using System;
using System.Collections.Generic;
using System.IO;
using System.IO.Compression;
using System.Text;
using MdViewer.Core;

namespace MdViewer.Tests
{
    public class ArchiveTempSourceTests
    {
        private const string ExplorerGuid = "219f10d1-96ed-4cff-96e6-5b08cd800ae5";

        private static void WriteZip(string zipPath, params KeyValuePair<string, byte[]>[] entries)
        {
            string dir = Path.GetDirectoryName(zipPath);
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
            using (var fs = new FileStream(zipPath, FileMode.Create, FileAccess.Write))
            using (var zip = new ZipArchive(fs, ZipArchiveMode.Create))
            {
                foreach (var pair in entries)
                {
                    ZipArchiveEntry entry = zip.CreateEntry(pair.Key);
                    using (Stream s = entry.Open())
                    {
                        s.Write(pair.Value, 0, pair.Value.Length);
                    }
                }
            }
        }

        private static KeyValuePair<string, byte[]> Entry(string name, string text)
        {
            return new KeyValuePair<string, byte[]>(name, Encoding.UTF8.GetBytes(text));
        }

        private static KeyValuePair<string, byte[]> Entry(string name, byte[] bytes)
        {
            return new KeyValuePair<string, byte[]>(name, bytes);
        }

        /// <summary>模拟资源管理器双击压缩包内 md：临时目录里只有被点开的那一个文件。</summary>
        private static ArchiveTempSource.Origin SimulateExplorerOpen(
            TempDir dir, string tempRoot, string archivePath, string entryName, string content, out string tempDoc)
        {
            string archiveFileName = Path.GetFileName(archivePath);
            string extractRoot = Path.Combine(tempRoot, ExplorerGuid + "_" + archiveFileName + ".ae5");
            tempDoc = Path.Combine(extractRoot, entryName.Replace('/', Path.DirectorySeparatorChar));
            string parent = Path.GetDirectoryName(tempDoc);
            if (!string.IsNullOrEmpty(parent)) Directory.CreateDirectory(parent);
            File.WriteAllText(tempDoc, content, new UTF8Encoding(false));
            return ArchiveTempSource.Detect(tempDoc, tempRoot);
        }

        [Fact]
        public void 识别Win11资源管理器临时解压目录()
        {
            string temp = @"C:\Users\u\AppData\Local\Temp";
            string file = Path.Combine(temp, ExplorerGuid + "_md-pack.zip.ae5", "docs", "guide.md");
            ArchiveTempSource.Origin origin = ArchiveTempSource.Detect(file, temp);

            Assert.NotNull(origin);
            Assert.Equal("md-pack.zip", origin.ArchiveName);
            Assert.Equal("docs/guide.md", origin.RelativePath);
            Assert.Equal("explorer", origin.Source);
            Assert.Equal(Path.Combine(temp, ExplorerGuid + "_md-pack.zip.ae5"), origin.ExtractRoot);
        }

        [Fact]
        public void 识别旧版Temp目录与压缩包管理器临时目录()
        {
            string temp = @"C:\Temp";
            ArchiveTempSource.Origin legacy = ArchiveTempSource.Detect(Path.Combine(temp, "Temp1_pack.zip", "guide.md"), temp);
            Assert.NotNull(legacy);
            Assert.Equal("pack.zip", legacy.ArchiveName);
            Assert.Equal("guide.md", legacy.RelativePath);
            Assert.Equal("explorer-legacy", legacy.Source);

            ArchiveTempSource.Origin sevenZip = ArchiveTempSource.Detect(Path.Combine(temp, "7zO1A2B3C4D", "a.md"), temp);
            Assert.NotNull(sevenZip);
            Assert.Null(sevenZip.ArchiveName);
            Assert.Equal("7zip", sevenZip.Source);

            ArchiveTempSource.Origin winrar = ArchiveTempSource.Detect(Path.Combine(temp, "Rar$DIa0.123", "docs", "a.md"), temp);
            Assert.NotNull(winrar);
            Assert.Null(winrar.ArchiveName);
            Assert.Equal("winrar", winrar.Source);
        }

        [Fact]
        public void 普通临时文件与普通目录不误判()
        {
            string temp = @"C:\Temp";
            Assert.Null(ArchiveTempSource.Detect(Path.Combine(temp, "a.md"), temp));
            Assert.Null(ArchiveTempSource.Detect(Path.Combine(temp, "randomfolder", "a.md"), temp));
            Assert.Null(ArchiveTempSource.Detect(Path.Combine(temp, ExplorerGuid + "_randomfolder", "a.md"), temp));
            Assert.Null(ArchiveTempSource.Detect(@"C:\Docs\guide.md", temp));
        }

        [Fact]
        public void 压缩包条目内容与临时文档一致才算匹配()
        {
            using (var dir = new TempDir())
            {
                string tempRoot = Path.Combine(dir.Path, "Temp");
                string archivePath = Path.Combine(dir.Path, "pack.zip");
                WriteZip(archivePath,
                    Entry("docs/guide.md", "# Guide\n"),
                    Entry("docs/img/a.png", new byte[] { 1, 2, 3 }));

                string tempDoc;
                ArchiveTempSource.Origin origin = SimulateExplorerOpen(dir, tempRoot, archivePath, "docs/guide.md", "# Guide\n", out tempDoc);

                Assert.Equal("docs/guide.md", ArchiveTempSource.FindVerifiedEntry(archivePath, origin, false));

                File.WriteAllText(tempDoc, "# Changed\n");
                Assert.Null(ArchiveTempSource.FindVerifiedEntry(archivePath, origin, false));
            }
        }

        [Fact]
        public void 手动选包时允许按同名文件兜底匹配()
        {
            using (var dir = new TempDir())
            {
                string tempRoot = Path.Combine(dir.Path, "Temp");
                string archivePath = Path.Combine(dir.Path, "other-pack.zip");
                WriteZip(archivePath,
                    Entry("nested/guide.md", "# Guide\n"),
                    Entry("nested/img/a.png", new byte[] { 1, 2, 3 }));

                string tempDoc;
                ArchiveTempSource.Origin origin = SimulateExplorerOpen(dir, tempRoot, archivePath, "docs/guide.md", "# Guide\n", out tempDoc);

                Assert.Null(ArchiveTempSource.FindVerifiedEntry(archivePath, origin, false));
                Assert.Equal("nested/guide.md", ArchiveTempSource.FindVerifiedEntry(archivePath, origin, true));
            }
        }

        [Fact]
        public void 解压缓存后图片与文档同目录可用()
        {
            using (var dir = new TempDir())
            {
                string tempRoot = Path.Combine(dir.Path, "Temp");
                string cacheRoot = Path.Combine(dir.Path, "zipcache");
                string archivePath = Path.Combine(dir.Path, "pack.zip");
                string markdown = "# Guide\n\n![p](img/a.png)\n";
                WriteZip(archivePath,
                    Entry("docs/guide.md", markdown),
                    Entry("docs/img/a.png", new byte[] { 0x89, 0x50, 0x4E, 0x47 }));

                string tempDoc;
                ArchiveTempSource.Origin origin = SimulateExplorerOpen(dir, tempRoot, archivePath, "docs/guide.md", markdown, out tempDoc);
                Assert.NotNull(origin);

                string error;
                string mapped = ArchiveTempSource.Materialize(archivePath, origin, cacheRoot, false, out error);

                Assert.Null(error);
                Assert.NotNull(mapped);
                Assert.True(File.Exists(mapped));
                Assert.StartsWith(cacheRoot, mapped, StringComparison.OrdinalIgnoreCase);
                Assert.True(File.Exists(Path.Combine(Path.GetDirectoryName(mapped), "img", "a.png")));

                string html = ImageRewriter.Rewrite("<p><img src=\"img/a.png\"></p>",
                    Path.GetDirectoryName(mapped), "mdv.local");
                Assert.Contains("https://mdv.local/img/a.png", html);
            }
        }

        [Fact]
        public void 同一压缩包复用缓存_压缩包改动后重新解压()
        {
            using (var dir = new TempDir())
            {
                string tempRoot = Path.Combine(dir.Path, "Temp");
                string cacheRoot = Path.Combine(dir.Path, "zipcache");
                string archivePath = Path.Combine(dir.Path, "pack.zip");
                string markdownV1 = "# v1\n";
                WriteZip(archivePath, Entry("guide.md", markdownV1), Entry("a.png", new byte[] { 1, 2 }));

                string tempDoc;
                ArchiveTempSource.Origin origin = SimulateExplorerOpen(dir, tempRoot, archivePath, "guide.md", markdownV1, out tempDoc);
                string error;
                string first = ArchiveTempSource.Materialize(archivePath, origin, cacheRoot, false, out error);
                string second = ArchiveTempSource.Materialize(archivePath, origin, cacheRoot, false, out error);
                Assert.Equal(first, second);

                string markdownV2 = "# version two\n";
                WriteZip(archivePath, Entry("guide.md", markdownV2), Entry("a.png", new byte[] { 1, 2, 3 }));
                DateTime bumped = DateTime.UtcNow.AddSeconds(5);
                File.SetLastWriteTimeUtc(archivePath, bumped);
                File.WriteAllText(tempDoc, markdownV2);

                string third = ArchiveTempSource.Materialize(archivePath, origin, cacheRoot, false, out error);
                Assert.NotNull(third);
                Assert.NotEqual(first, third);
                Assert.Equal(markdownV2, File.ReadAllText(third));
            }
        }

        [Fact]
        public void 缓存缺文件或旧标记时自动重解_用户改过的正文保留()
        {
            using (var dir = new TempDir())
            {
                string tempRoot = Path.Combine(dir.Path, "Temp");
                string cacheRoot = Path.Combine(dir.Path, "zipcache");
                string archivePath = Path.Combine(dir.Path, "pack.zip");
                string markdown = "# Guide\n\n![p](img/a.png)\n";
                WriteZip(archivePath,
                    Entry("docs/guide.md", markdown),
                    Entry("docs/img/a.png", new byte[] { 0x89, 0x50, 0x4E, 0x47 }));

                string tempDoc;
                ArchiveTempSource.Origin origin = SimulateExplorerOpen(dir, tempRoot, archivePath, "docs/guide.md", markdown, out tempDoc);
                string error;
                string mapped = ArchiveTempSource.Materialize(archivePath, origin, cacheRoot, false, out error);
                Assert.NotNull(mapped);
                string extractDir = Path.GetDirectoryName(Path.GetDirectoryName(mapped));
                string imagePath = Path.Combine(Path.GetDirectoryName(mapped), "img", "a.png");
                Assert.True(File.Exists(imagePath));

                // 缓存里少了一张图片（例如被外部清理/隔离）：下次打开自动重解补回
                File.Delete(imagePath);
                string again = ArchiveTempSource.Materialize(archivePath, origin, cacheRoot, false, out error);
                Assert.Equal(mapped, again);
                Assert.True(File.Exists(imagePath));

                // 旧版标记（只写了一行指纹）不认，触发重解
                File.WriteAllText(Path.Combine(extractDir, ".mdviewer-extracted"), "legacy-marker");
                File.Delete(imagePath);
                again = ArchiveTempSource.Materialize(archivePath, origin, cacheRoot, false, out error);
                Assert.True(File.Exists(imagePath));

                // 用户直接编辑缓存里的 md：文件还在就不重解，编辑内容保留
                string edited = "# 我改过的正文\n";
                File.WriteAllText(mapped, edited);
                again = ArchiveTempSource.Materialize(archivePath, origin, cacheRoot, false, out error);
                Assert.Equal(mapped, again);
                Assert.Equal(edited, File.ReadAllText(mapped));
            }
        }

        [Fact]
        public void 压缩包越界条目不会写到缓存目录外()
        {
            using (var dir = new TempDir())
            {
                string tempRoot = Path.Combine(dir.Path, "Temp");
                string cacheRoot = Path.Combine(dir.Path, "zipcache");
                string archivePath = Path.Combine(dir.Path, "evil.zip");
                string markdown = "# Guide\n";
                WriteZip(archivePath,
                    Entry("../evil.txt", "evil"),
                    Entry("C:/absolute.txt", "evil"),
                    Entry("docs/guide.md", markdown),
                    Entry("docs/img/a.png", new byte[] { 9, 9 }));

                string tempDoc;
                ArchiveTempSource.Origin origin = SimulateExplorerOpen(dir, tempRoot, archivePath, "docs/guide.md", markdown, out tempDoc);
                string error;
                string mapped = ArchiveTempSource.Materialize(archivePath, origin, cacheRoot, false, out error);

                Assert.NotNull(mapped);
                Assert.True(File.Exists(mapped));
                Assert.True(File.Exists(Path.Combine(Path.GetDirectoryName(mapped), "img", "a.png")));
                Assert.False(File.Exists(Path.Combine(cacheRoot, "evil.txt")));
                Assert.False(File.Exists(Path.Combine(dir.Path, "evil.txt")));
                Assert.False(File.Exists(Path.Combine(dir.Path, "absolute.txt")));
            }
        }

        [Fact]
        public void 搜索目录能找回内容匹配的原压缩包()
        {
            using (var dir = new TempDir())
            {
                string tempRoot = Path.Combine(dir.Path, "Temp");
                string searchRoot = Path.Combine(dir.Path, "Downloads");
                string archiveName = "pack-" + Guid.NewGuid().ToString("N").Substring(0, 8) + ".zip";
                string markdown = "# Guide\n";

                // 同名但内容不同的假压缩包要先被跳过
                WriteZip(Path.Combine(searchRoot, archiveName), Entry("docs/guide.md", "# Other\n"));
                string realArchive = Path.Combine(searchRoot, "nested", "deeper", archiveName);
                WriteZip(realArchive, Entry("docs/guide.md", markdown), Entry("docs/img/a.png", new byte[] { 1, 2 }));

                string tempDoc;
                ArchiveTempSource.Origin origin = SimulateExplorerOpen(dir, tempRoot, realArchive, "docs/guide.md", markdown, out tempDoc);
                Assert.Equal(archiveName, origin.ArchiveName);

                string found = ArchiveTempSource.LocateArchive(origin, null, new[] { searchRoot }, TimeSpan.FromSeconds(3));
                Assert.Equal(realArchive, found);

                string archiveOut;
                string error;
                string mapped = ArchiveTempSource.LocateAndMaterialize(
                    origin, Path.Combine(dir.Path, "zipcache"), null, new[] { searchRoot }, TimeSpan.FromSeconds(3), out archiveOut, out error);
                Assert.Equal(realArchive, archiveOut);
                Assert.NotNull(mapped);
                Assert.Null(error);
            }
        }

        [Fact]
        public void 候选路径优先且不用重新搜索()
        {
            using (var dir = new TempDir())
            {
                string tempRoot = Path.Combine(dir.Path, "Temp");
                string archivePath = Path.Combine(dir.Path, "remembered.zip");
                string markdown = "# Guide\n";
                WriteZip(archivePath, Entry("docs/guide.md", markdown), Entry("docs/img/a.png", new byte[] { 1 }));

                string tempDoc;
                ArchiveTempSource.Origin origin = SimulateExplorerOpen(dir, tempRoot, archivePath, "docs/guide.md", markdown, out tempDoc);

                string found = ArchiveTempSource.LocateArchive(origin, new[] { archivePath }, null, TimeSpan.FromSeconds(1));
                Assert.Equal(archivePath, found);
            }
        }

        [Fact]
        public void 清理缓存保留最近的目录并删掉过旧目录()
        {
            using (var dir = new TempDir())
            {
                string cacheRoot = Path.Combine(dir.Path, "zipcache");
                Directory.CreateDirectory(cacheRoot);
                DateTime now = new DateTime(2027, 1, 1, 0, 0, 0, DateTimeKind.Utc);
                for (int i = 0; i < 4; i++)
                {
                    string sub = Path.Combine(cacheRoot, "dir" + i);
                    Directory.CreateDirectory(sub);
                    Directory.SetLastWriteTimeUtc(sub, now.AddDays(-40 - i));
                }
                // 最新的一个保持新鲜，排序后依次是 dir3、dir0、dir1、dir2
                Directory.SetLastWriteTimeUtc(Path.Combine(cacheRoot, "dir3"), now.AddMinutes(-1));
                string leftover = Path.Combine(cacheRoot, "abc.tmp-deadbeef");
                Directory.CreateDirectory(leftover);
                Directory.SetLastWriteTimeUtc(leftover, now.AddDays(-3));

                int removed = ArchiveTempSource.TrimCache(cacheRoot, keep: 20, maxAgeDays: 30, now: now);

                // dir3 最新、dir0/dir1 属于「最新 3 个无论如何留着」；dir2 和残留临时目录被清掉
                Assert.Equal(2, removed);
                Assert.True(Directory.Exists(Path.Combine(cacheRoot, "dir3")));
                Assert.False(Directory.Exists(Path.Combine(cacheRoot, "dir2")));
                Assert.False(Directory.Exists(leftover));
            }
        }

        [Fact]
        public void 压缩包路径记忆可随设置保存和读取()
        {
            using (var dir = new TempDir())
            {
                var settings = new AppSettings();
                settings.ZipArchivePaths["pack.zip"] = @"D:\Downloads\pack.zip";
                SettingsStore.Save(dir.Path, settings);

                AppSettings loaded = SettingsStore.Load(dir.Path);
                Assert.True(loaded.ZipArchivePaths.ContainsKey("pack.zip"));
                Assert.Equal(@"D:\Downloads\pack.zip", loaded.ZipArchivePaths["pack.zip"]);
            }
        }
    }
}
