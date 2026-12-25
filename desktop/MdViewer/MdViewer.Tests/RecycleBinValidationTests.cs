using System;
using System.IO;
using MdViewer.Core;

namespace MdViewer.Tests
{
    public class RecycleBinValidationTests
    {
        [Theory]
        [InlineData("")]
        [InlineData("   ")]
        [InlineData(".")]
        [InlineData("..")]
        [InlineData("a/b.md")]
        [InlineData("a\\b.md")]
        [InlineData("bad:name.md")]
        [InlineData("bad*name.md")]
        [InlineData("bad?name.md")]
        [InlineData("bad\"name.md")]
        [InlineData("bad<name.md")]
        [InlineData("bad>name.md")]
        [InlineData("bad|name.md")]
        [InlineData("trailing.")]
        [InlineData("trailing ")]
        [InlineData("CON")]
        [InlineData("con.md")]
        [InlineData("PRN.txt")]
        [InlineData("AUX")]
        [InlineData("NUL.md")]
        [InlineData("COM1")]
        [InlineData("LPT9.md")]
        public void 非法文件名和Windows保留字全部拦截(string name)
        {
            bool ok = RecycleBin.ValidateRelativeName(name, out string err);
            Assert.False(ok);
            Assert.False(string.IsNullOrWhiteSpace(err));
        }

        [Theory]
        [InlineData("笔记.md")]
        [InlineData("2026-12-25_周报.md")]
        [InlineData("sub-folder")]
        [InlineData("README")]
        public void 合法文件名通过校验(string name)
        {
            bool ok = RecycleBin.ValidateRelativeName(name, out string err);
            Assert.True(ok, err);
            Assert.Null(err);
        }

        [Fact]
        public void 路径穿越和书库外路径被严格拦截()
        {
            using (var dir = new TempDir())
            {
                string root = Path.Combine(dir.Path, "vault");
                string outside = Path.Combine(dir.Path, "outside.md");
                Directory.CreateDirectory(root);
                File.WriteAllText(outside, "x");

                var roots = new[] { root };

                // 书库根目录本身禁止删除/重命名
                Assert.False(RecycleBin.EnsureWithinRoot(root, roots, allowRootItself: false, out string rootErr));
                Assert.Contains("根目录", rootErr);

                // 但允许在书库根目录下新建子项
                Assert.True(RecycleBin.EnsureWithinRoot(root, roots, allowRootItself: true, out _));

                // 越界路径（.. 穿越）
                string traversal = Path.Combine(root, "..", "outside.md");
                Assert.False(RecycleBin.EnsureWithinRoot(traversal, roots, allowRootItself: false, out _));
                Assert.False(RecycleBin.EnsureWithinRoot(outside, roots, allowRootItself: false, out _));

                // TryCombineSafeChild 拒绝 ..
                Assert.False(RecycleBin.TryCombineSafeChild(root, "..", roots, out _, out _));

                // 合法子路径通过
                Assert.True(RecycleBin.TryCombineSafeChild(root, "note.md", roots, out string child, out string err), err);
                Assert.Equal(Path.Combine(root, "note.md"), child);
            }
        }
    }
}
