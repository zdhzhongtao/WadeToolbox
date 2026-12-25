using System.IO;
using MdViewer.Core;

namespace MdViewer.Tests
{
    public class SettingsV6MigrationTests
    {
        [Fact]
        public void V5配置平滑迁移到最新版本并赋予合理默认值()
        {
            using (var dir = new TempDir())
            {
                string v5Json = @"{
  ""Version"": 5,
  ""Theme"": ""dark"",
  ""FontSize"": 18,
  ""LineHeight"": 1.8,
  ""TocMaxLevel"": 4
}";
                File.WriteAllText(SettingsStore.PathIn(dir.Path), v5Json);

                AppSettings loaded = SettingsStore.Load(dir.Path);

                Assert.Equal(SettingsStore.CurrentVersion, loaded.Version);
                Assert.Equal("dark", loaded.Theme);
                Assert.Equal(18, loaded.FontSize);

                // Quiet UI 与导入相关默认值（面包屑默认关闭）
                Assert.False(loaded.CompactTitleBar);
                Assert.True(loaded.MiniTocEnabled);
                Assert.False(loaded.ShowBreadcrumb);
                Assert.True(loaded.QuietStatusBar);
                Assert.True(loaded.SmartHtmlPaste);
                Assert.Equal(string.Empty, loaded.MarkItDownPath);
            }
        }

        [Fact]
        public void V6旧配置迁入V7时默认关闭面包屑且V7手动开启后保持持久化()
        {
            using (var dir = new TempDir())
            {
                string v6Json = @"{
  ""Version"": 6,
  ""ShowBreadcrumb"": true
}";
                File.WriteAllText(SettingsStore.PathIn(dir.Path), v6Json);

                AppSettings migrated = SettingsStore.Load(dir.Path);
                Assert.Equal(7, migrated.Version);
                Assert.False(migrated.ShowBreadcrumb);

                // 用户在 v7 之后手动开启面包屑，必须保留
                migrated.ShowBreadcrumb = true;
                SettingsStore.Save(dir.Path, migrated);
                AppSettings reloaded = SettingsStore.Load(dir.Path);
                Assert.Equal(7, reloaded.Version);
                Assert.True(reloaded.ShowBreadcrumb);
            }
        }

        [Fact]
        public void Normalize清洗MarkItDownPath且Reset重置所有Quiet开关()
        {
            var dirty = new AppSettings
            {
                CompactTitleBar = true,
                MiniTocEnabled = false,
                ShowBreadcrumb = true,
                QuietStatusBar = false,
                SmartHtmlPaste = false,
                MarkItDownPath = "  \"C:\\Tools\\markitdown.exe\"\r\n "
            };

            SettingsStore.Normalize(dirty);
            Assert.Equal(@"C:\Tools\markitdown.exe", dirty.MarkItDownPath);

            AppSettings reset = SettingsStore.Reset(dirty);
            Assert.False(reset.CompactTitleBar);
            Assert.True(reset.MiniTocEnabled);
            Assert.False(reset.ShowBreadcrumb);
            Assert.True(reset.QuietStatusBar);
            Assert.True(reset.SmartHtmlPaste);
            Assert.Equal(string.Empty, reset.MarkItDownPath);
        }
    }
}
