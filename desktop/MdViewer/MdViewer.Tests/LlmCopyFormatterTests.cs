using MdViewer.Core;

namespace MdViewer.Tests
{
    public class LlmCopyFormatterTests
    {
        [Fact]
        public void 全文格式化剥离FrontMatter和注释并估算Token()
        {
            string md = "---\ntitle: 测试\ntags: [ai]\n---\n\n<!-- 内部注释 -->\n# 架构设计\n\n\n\n这里有中英文 mixed content。\n";
            var res = LlmCopyFormatter.Format(md, new LlmCopyOptions
            {
                RelativeOrFileName = "docs/arch.md",
                StripFrontMatter = true
            });

            Assert.False(res.IsSelection);
            Assert.Contains("<!-- Source: docs/arch.md -->", res.Text);
            Assert.DoesNotContain("tags: [ai]", res.Text);
            Assert.DoesNotContain("内部注释", res.Text);
            Assert.DoesNotContain("\n\n\n", res.Text);
            Assert.True(res.EstimatedTokens > 5);
        }

        [Fact]
        public void 选区格式化附带所属章节标题()
        {
            var res = LlmCopyFormatter.Format("# 全文\n\n正文", new LlmCopyOptions
            {
                RelativeOrFileName = "guide.md",
                SelectedText = "只需要把这段发给模型。",
                SectionHeading = "关键约束"
            });

            Assert.True(res.IsSelection);
            Assert.Contains("Section: 关键约束", res.Text);
            Assert.Contains("## 关键约束", res.Text);
            Assert.Contains("只需要把这段发给模型。", res.Text);
            Assert.DoesNotContain("# 全文", res.Text);
        }
    }
}
