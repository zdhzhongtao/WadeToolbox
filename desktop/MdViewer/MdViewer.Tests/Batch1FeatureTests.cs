using System.Collections.Generic;
using System.Linq;
using MdViewer.Core;

namespace MdViewer.Tests
{
    /// <summary>v0.8 第一批：模板库、[TOC] 占位符、图片图注。</summary>
    public class Batch1FeatureTests
    {
        private static string Body(string markdown) => MarkdownRenderer.RenderBody(markdown);

        [Fact]
        public void 内置模板至少五个且ID唯一()
        {
            var templates = DocumentTemplates.All;
            Assert.True(templates.Count >= 5);
            Assert.Equal(templates.Count, templates.Select(t => t.Id).Distinct().Count());
            Assert.Contains(templates, t => t.Id == "meeting");
            Assert.Contains(templates, t => t.Id == "rfc");
            Assert.Contains(templates, t => t.Id == "reading");
            Assert.Contains(templates, t => t.Id == "weekly");
        }

        [Fact]
        public void 模板都有名称描述和可渲染内容()
        {
            foreach (var template in DocumentTemplates.All)
            {
                Assert.False(string.IsNullOrWhiteSpace(template.Name));
                Assert.False(string.IsNullOrWhiteSpace(template.Description));
                Assert.False(string.IsNullOrWhiteSpace(template.Content));
                Assert.StartsWith("# ", template.Content.TrimStart());
                Assert.False(string.IsNullOrWhiteSpace(MarkdownRenderer.RenderBody(template.Content)));
            }
            Assert.Null(DocumentTemplates.Find(null));
            Assert.Null(DocumentTemplates.Find("not-exist"));
            Assert.NotNull(DocumentTemplates.Find("meeting"));
        }

        [Fact]
        public void TOC占位符渲染成带链接的导航()
        {
            string html = Body("# 第一章\n\n[TOC]\n\n## 第一节\n\n正文");

            Assert.Contains("<nav class=\"md-toc\"", html);
            Assert.Contains("md-toc-level-1", html);
            Assert.Contains("md-toc-level-2", html);
            Assert.Contains(">第一章</a>", html);
            Assert.Contains(">第一节</a>", html);
            Assert.DoesNotContain("<p>[TOC]</p>", html);
        }

        [Fact]
        public void 小写toc占位符也能渲染()
        {
            string html = Body("# 标题\n\n[[toc]]");
            Assert.Contains("<nav class=\"md-toc\"", html);
            Assert.DoesNotContain("[[toc]]", html);
        }

        [Fact]
        public void 代码块里的TOC示例不会被替换()
        {
            string html = Body("```markdown\n[TOC]\n```");
            Assert.DoesNotContain("<nav class=\"md-toc\"", html);
            Assert.Contains("[TOC]", html);
        }

        [Fact]
        public void 没有标题时TOC给出空状态()
        {
            string html = Body("[TOC]");
            Assert.Contains("md-toc-empty", html);
            Assert.DoesNotContain("[TOC]", html);
        }

        [Fact]
        public void 描述性alt的图片包成figure和figcaption()
        {
            string html = Body("![系统架构图](arch.png)");
            Assert.Contains("<figure class=\"md-figure\">", html);
            Assert.Contains("<figcaption class=\"md-figcaption\">系统架构图</figcaption>", html);
        }

        [Fact]
        public void 链接包图也能补图注()
        {
            string html = Body("[![系统架构图](arch.png)](https://example.com)");
            Assert.Contains("<figure class=\"md-figure\">", html);
            Assert.Contains("<figcaption class=\"md-figcaption\">系统架构图</figcaption>", html);
            Assert.Contains("<a href=\"https://example.com\"", html);
        }

        [Fact]
        public void 文件名式alt和粘贴图不包figure()
        {
            string byFile = Body("![arch.png](arch.png)");
            string byPaste = Body("![paste-1.png](paste-1.png)");
            Assert.DoesNotContain("<figure", byFile);
            Assert.DoesNotContain("<figure", byPaste);
        }

        [Fact]
        public void 行内图片不包figure()
        {
            string html = Body("前文 ![示意](inline.png) 后文");
            Assert.DoesNotContain("<figure", html);
            Assert.Contains("<img", html);
        }

        [Fact]
        public void 分屏行号模式下图注与TOC仍然生效并保留行号()
        {
            var doc = MarkdownRenderer.Render("# 第一章\n\n[TOC]\n\n![系统架构图](arch.png)", includeSourceLines: true);

            Assert.Contains("<nav class=\"md-toc\"", doc.BodyHtml);
            Assert.Contains("<figure class=\"md-figure\"", doc.BodyHtml);
            Assert.Contains("data-source-line=", doc.BodyHtml);
            Assert.Contains("<figcaption class=\"md-figcaption\">系统架构图</figcaption>", doc.BodyHtml);
        }
    }
}
