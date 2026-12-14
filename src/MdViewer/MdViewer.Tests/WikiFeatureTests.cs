using System.Collections.Generic;
using System.IO;
using MdViewer.Core;

namespace MdViewer.Tests
{
    public class WikiFeatureTests
    {
        private static string Body(string markdown) => MarkdownRenderer.RenderBody(markdown);

        [Fact]
        public void Wiki链接渲染成带data属性的锚点()
        {
            string html = Body("看 [[目标文档]] 和 [[另一篇|显示名]]。");

            Assert.Contains("class=\"wiki-link\"", html);
            Assert.Contains("data-wiki=\"目标文档\"", html);
            Assert.Contains(">目标文档</a>", html);
            Assert.Contains("data-wiki=\"另一篇\"", html);
            Assert.Contains(">显示名</a>", html);
        }

        [Fact]
        public void 带锚点的Wiki链接默认显示成目标与标题()
        {
            string html = Body("[[target#第二节]]");
            Assert.Contains("data-wiki=\"target#第二节\"", html);
            Assert.Contains(">target › 第二节</a>", html);
        }

        [Fact]
        public void 代码块与行内代码里的Wiki语法不转换()
        {
            string fenced = Body("```markdown\n[[目标]]\n```");
            Assert.Contains("[[目标]]", fenced);
            Assert.DoesNotContain("wiki-link", fenced);

            string inline = Body("示例 `[[目标]]` 保持原样");
            Assert.Contains("[[目标]]", inline);
            Assert.DoesNotContain("wiki-link", inline);
        }

        [Fact]
        public void 目标解析支持省略扩展名与锚点()
        {
            using (var dir = new TempDir())
            {
                string note = dir.File("note.md", "# Note");
                dir.File("sub/other.md", "# Other");

                Assert.Equal(note, WikiLinks.ResolveTarget(dir.Path, "note"));
                Assert.Equal(note, WikiLinks.ResolveTarget(dir.Path, "note#section"));
                Assert.Equal(Path.Combine(dir.Path, "sub", "other.md"),
                    WikiLinks.ResolveTarget(dir.Path, "sub/other"));
                Assert.Null(WikiLinks.ResolveTarget(dir.Path, "missing"));
            }
        }

        [Fact]
        public void 反链扫描覆盖别名和锚点并排除无关文件()
        {
            using (var dir = new TempDir())
            {
                string target = dir.File("target.md", "# Target");
                dir.File("a.md", "看 [[target]] 这篇");
                dir.File("b.md", "别名 [[target|目标]]");
                dir.File("c.md", "锚点 [[target#part]]");
                dir.File("d.md", "无关 [[other]]");
                dir.File("nested/e.md", "嵌套 [[target]]");

                var links = WikiLinks.FindBacklinks(target, dir.Path, 200);

                var titles = new List<string>();
                foreach (var link in links) titles.Add(link.Title);
                Assert.Contains("a", titles);
                Assert.Contains("b", titles);
                Assert.Contains("c", titles);
                Assert.Contains("e", titles);
                Assert.DoesNotContain("d", titles);
                Assert.DoesNotContain("target", titles);
                Assert.All(links, l => Assert.False(string.IsNullOrWhiteSpace(l.Snippet)));
            }
        }

        [Fact]
        public void 反链HTML带可点击路径与安全编码()
        {
            var links = new List<Backlink>
            {
                new Backlink
                {
                    Path = @"C:\docs\a.md",
                    Title = "A & B",
                    RelativePath = "a.md",
                    Snippet = "看 [[target]]"
                }
            };

            string html = WikiLinks.RenderBacklinksHtml(links);

            Assert.Contains("id=\"wiki-backlinks\"", html);
            Assert.Contains("data-path=\"C:/docs/a.md\"", html);
            Assert.Contains("A &amp; B", html);
            Assert.Contains("看 [[target]]", html);
        }

        [Fact]
        public void 新建Wiki目标限制在当前目录内()
        {
            using (var dir = new TempDir())
            {
                string plain = WikiLinks.SafeNewDocumentPath(dir.Path, "新文档");
                Assert.EndsWith("新文档.md", plain);

                string nested = WikiLinks.SafeNewDocumentPath(dir.Path, "sub/Note");
                Assert.EndsWith(Path.Combine("sub", "Note.md"), nested);

                Assert.Null(WikiLinks.SafeNewDocumentPath(dir.Path, @"..\evil"));
                Assert.Null(WikiLinks.SafeNewDocumentPath(dir.Path, @"C:\evil"));

                string reserved = WikiLinks.SafeNewDocumentPath(dir.Path, "CON");
                Assert.Equal("_CON.md", Path.GetFileName(reserved));
            }
        }

        [Fact]
        public void 模板和普通文档里的Wiki链接不破坏TOC与图注()
        {
            string html = Body("# [[标题]]\n\n[TOC]\n\n![架构图](arch.png)");
            Assert.Contains("class=\"wiki-link\"", html);
            Assert.Contains("class=\"md-toc\"", html);
            Assert.Contains("class=\"md-figure\"", html);
        }
    }
}
