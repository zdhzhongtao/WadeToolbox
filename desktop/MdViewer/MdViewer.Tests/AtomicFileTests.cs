using System;
using System.IO;
using MdViewer.Core;

namespace MdViewer.Tests
{
    public class AtomicFileTests
    {
        private static string NewDir()
        {
            string dir = Path.Combine(Path.GetTempPath(), "mdviewer-atomic-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(dir);
            return dir;
        }

        [Fact]
        public void 用户文档写入可以不生成点bak()
        {
            string dir = NewDir();
            try
            {
                string path = Path.Combine(dir, "note.md");
                File.WriteAllText(path, "旧内容");

                AtomicFile.WriteAllText(path, "新内容", false);

                Assert.Equal("新内容", File.ReadAllText(path));
                Assert.False(File.Exists(path + ".bak"), "用户文档旁不应该出现 .bak");
            }
            finally
            {
                try { Directory.Delete(dir, true); } catch { }
            }
        }

        [Fact]
        public void 配置和缓存默认仍然保留点bak()
        {
            string dir = NewDir();
            try
            {
                string path = Path.Combine(dir, "settings.json");
                File.WriteAllText(path, "old");

                AtomicFile.WriteAllText(path, "new");

                Assert.Equal("new", File.ReadAllText(path));
                Assert.True(File.Exists(path + ".bak"));
                Assert.Equal("old", File.ReadAllText(path + ".bak"));
            }
            finally
            {
                try { Directory.Delete(dir, true); } catch { }
            }
        }
    }
}
