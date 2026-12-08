using System;
using System.IO;
using System.Linq;
using MdViewer.Core;

namespace MdViewer.Tests
{
    /// <summary>编辑态图片落盘 / 草稿搬迁的规矩。</summary>
    public class ImageStoreTests
    {
        private static readonly byte[] PngBytes = new byte[] { 0x89, 0x50, 0x4E, 0x47, 1, 2, 3 };

        [Fact]
        public void 图片落在文档旁边的同名assets目录()
        {
            using (var dir = new TempDir())
            {
                string md = dir.File("笔记.md", "# 标题");
                string relative = ImageStore.SaveImage(PngBytes, ".PNG", md, ImageStore.NewDraftId());

                Assert.StartsWith("笔记.assets/", relative);
                Assert.EndsWith(".png", relative);
                Assert.Contains("paste-", relative);
                Assert.True(File.Exists(Path.Combine(dir.Path, relative.Replace('/', '\\'))));
            }
        }

        [Fact]
        public void 草稿图片先落在临时目录()
        {
            string draftId = ImageStore.NewDraftId();
            try
            {
                string relative = ImageStore.SaveImage(PngBytes, "png", null, draftId);

                Assert.StartsWith("assets/paste-", relative);
                string draftFile = Path.Combine(ImageStore.DraftRoot, draftId, "assets", relative.Substring("assets/".Length));
                Assert.True(File.Exists(draftFile));
                Assert.Equal(PngBytes.Length, new FileInfo(draftFile).Length);
            }
            finally { ImageStore.CleanupDraft(draftId); }
        }

        [Fact]
        public void 同一秒连续插两张不会重名()
        {
            string draftId = ImageStore.NewDraftId();
            try
            {
                string a = ImageStore.SaveImage(PngBytes, ".png", null, draftId);
                string b = ImageStore.SaveImage(PngBytes, ".png", null, draftId);
                string c = ImageStore.SaveImage(PngBytes, ".png", null, draftId);

                string[] names = { a, b, c };
                Assert.Equal(3, names.Distinct().Count());

                // 三次调用可能刚好跨秒：同一秒内用 001 / 002 区分，跨秒则各用各的时间戳。
                // 按时间戳分组校验，避免测试卡在秒边界上偶发失败。
                foreach (string name in names)
                    Assert.Matches(@"^assets/paste-\d{8}-\d{6}(-\d{3})?\.png$", name);

                foreach (var group in names.GroupBy(
                    n => System.Text.RegularExpressions.Regex.Match(n, @"paste-(\d{8}-\d{6})").Groups[1].Value))
                {
                    string[] tails = group.Select(
                        n => System.Text.RegularExpressions.Regex.Match(n, @"-(\d{3})\.png$").Groups[1].Value).ToArray();
                    Assert.Equal(tails.Length, tails.Distinct().Count());
                }
            }
            finally { ImageStore.CleanupDraft(draftId); }
        }

        [Fact]
        public void 草稿搬迁后返回新旧路径映射()
        {
            using (var dir = new TempDir())
            {
                string draftId = ImageStore.NewDraftId();
                string oldRelative;
                try
                {
                    oldRelative = ImageStore.SaveImage(PngBytes, ".jpg", null, draftId);
                    string target = Path.Combine(dir.Path, "另存的笔记.md");

                    var map = ImageStore.PromoteDraftAssets(draftId, target);

                    Assert.Single(map);
                    Assert.True(map.ContainsKey(oldRelative));
                    string newRelative = map[oldRelative];
                    Assert.StartsWith("另存的笔记.assets/", newRelative);
                    Assert.EndsWith(".jpg", newRelative);

                    string moved = Path.Combine(dir.Path, newRelative.Replace('/', '\\'));
                    Assert.True(File.Exists(moved));
                    Assert.Equal(PngBytes, File.ReadAllBytes(moved));

                    // 搬完草稿就该清掉，别让临时目录越堆越多
                    Assert.False(Directory.Exists(Path.Combine(ImageStore.DraftRoot, draftId)));
                }
                finally { ImageStore.CleanupDraft(draftId); }
            }
        }

        [Fact]
        public void svg和其他格式一律拒绝()
        {
            Assert.False(ImageStore.IsSafeImageExtension(".svg"));
            Assert.False(ImageStore.IsSafeImageExtension("svg"));
            Assert.False(ImageStore.IsSafeImageExtension(".exe"));
            Assert.False(ImageStore.IsSafeImageExtension(string.Empty));
            Assert.True(ImageStore.IsSafeImageExtension(".WEBP"));

            string draftId = ImageStore.NewDraftId();
            try
            {
                Assert.Throws<ArgumentException>(() =>
                    ImageStore.SaveImage(PngBytes, ".svg", null, draftId));
            }
            finally { ImageStore.CleanupDraft(draftId); }
        }

        [Fact]
        public void 跳出目录的图片路径一律不认()
        {
            using (var dir = new TempDir())
            {
                string md = dir.File("笔记.md", "# 标题");
                string draftId = ImageStore.NewDraftId();
                try
                {
                    Assert.Null(ImageStore.ResolveImagePath("../秘密.png", md, draftId));
                    Assert.Null(ImageStore.ResolveImagePath("..\\..\\秘密.png", md, draftId));
                    Assert.Null(ImageStore.ResolveImagePath("https://example.com/a.png", md, draftId));
                    Assert.Null(ImageStore.ResolveImagePath("/C:/Windows/a.png", md, draftId));
                    Assert.Throws<ArgumentException>(() =>
                        ImageStore.SaveImage(PngBytes, ".png", null, "..\\evil"));
                    Assert.Throws<ArgumentException>(() => ImageStore.CleanupDraft("../evil"));
                    ImageStore.CleanupDraft(null);   // 没编辑过的文档关窗不该报错
                }
                finally { ImageStore.CleanupDraft(draftId); }
            }
        }

        [Fact]
        public void 能按相对路径找回草稿和文档里的图()
        {
            using (var dir = new TempDir())
            {
                string md = dir.File("笔记.md", "# 标题");
                string draftId = ImageStore.NewDraftId();
                try
                {
                    string draftRelative = ImageStore.SaveImage(PngBytes, ".png", null, draftId);
                    string docRelative = ImageStore.SaveImage(PngBytes, ".png", md, draftId);

                    Assert.Equal(
                        Path.GetFullPath(Path.Combine(ImageStore.DraftRoot, draftId, draftRelative)),
                        ImageStore.ResolveImagePath(draftRelative, md, draftId));
                    Assert.Equal(
                        Path.GetFullPath(Path.Combine(dir.Path, docRelative)),
                        ImageStore.ResolveImagePath(docRelative, md, draftId));
                }
                finally { ImageStore.CleanupDraft(draftId); }
            }
        }

        [Fact]
        public void 草稿图片在预览前被内联成data_URI()
        {
            string draftId = ImageStore.NewDraftId();
            try
            {
                string relative = ImageStore.SaveImage(PngBytes, ".png", null, draftId);
                string html = "<p><img src=\"" + relative + "\" alt=\"图\"></p>";

                string result = ImageStore.InlineDraftImages(html, draftId);

                Assert.Contains("data:image/png;base64,", result);
                Assert.DoesNotContain("assets/", result);
                Assert.Contains("alt=\"图\"", result);
            }
            finally { ImageStore.CleanupDraft(draftId); }
        }

        [Fact]
        public void 过期草稿会被清掉但新草稿留着()
        {
            string oldId = ImageStore.NewDraftId();
            string newId = ImageStore.NewDraftId();
            string oldDir = Path.Combine(ImageStore.DraftRoot, oldId);
            string newDir = Path.Combine(ImageStore.DraftRoot, newId);
            Directory.CreateDirectory(oldDir);
            Directory.CreateDirectory(newDir);
            try
            {
                var now = DateTime.Now;
                Directory.SetLastWriteTime(oldDir, now.AddDays(-30));
                Directory.SetLastWriteTime(newDir, now);

                int removed = ImageStore.CleanupOldDrafts(7, 10, now);

                Assert.True(removed >= 1);
                Assert.False(Directory.Exists(oldDir));
                Assert.True(Directory.Exists(newDir));
            }
            finally
            {
                try { if (Directory.Exists(oldDir)) Directory.Delete(oldDir, true); } catch { }
                try { if (Directory.Exists(newDir)) Directory.Delete(newDir, true); } catch { }
            }
        }
    }
}
