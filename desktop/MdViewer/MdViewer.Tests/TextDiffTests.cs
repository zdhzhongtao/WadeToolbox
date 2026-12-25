using System.Text;
using MdViewer.Core;

namespace MdViewer.Tests
{
    public class TextDiffTests
    {
        [Fact]
        public void 行级Diff准确定位新增修改和删除并生成UnifiedHunk()
        {
            string oldText = "第一行\n第二行\n第三行\n第四行\n第五行";
            string newText = "第一行\n第二行（AI 已改）\n新增插入行\n第三行\n第五行";

            var summary = TextDiff.Compute(oldText, newText, contextLines: 1);

            Assert.True(summary.HasChanges);
            Assert.Equal(2, summary.AddedLines);
            Assert.Equal(2, summary.RemovedLines);
            Assert.Single(summary.ChangedNewRanges);
            Assert.Equal(1, summary.ChangedNewRanges[0].StartLine);
            Assert.Equal(2, summary.ChangedNewRanges[0].EndLine);
            Assert.NotEmpty(summary.Hunks);
        }

        [Fact]
        public void 空文本与完全相同文本边界正常()
        {
            var same = TextDiff.Compute("a\nb", "a\nb");
            Assert.False(same.HasChanges);
            Assert.Empty(same.ChangedNewRanges);
            Assert.Empty(same.Hunks);

            var fromEmpty = TextDiff.Compute("", "line1\nline2");
            Assert.Equal(2, fromEmpty.AddedLines);
            Assert.Equal(0, fromEmpty.RemovedLines);
            Assert.Single(fromEmpty.ChangedNewRanges);
            Assert.Equal(0, fromEmpty.ChangedNewRanges[0].StartLine);
            Assert.Equal(1, fromEmpty.ChangedNewRanges[0].EndLine);
        }

        [Fact]
        public void 超过一万五行自动安全降级且不卡死()
        {
            var sbOld = new StringBuilder();
            var sbNew = new StringBuilder();
            for (int i = 0; i < 8000; i++)
            {
                sbOld.Append("line-").Append(i).Append('\n');
                sbNew.Append(i == 4000 ? "line-4000-modified" : "line-" + i).Append('\n');
            }

            var summary = TextDiff.Compute(sbOld.ToString(), sbNew.ToString());
            Assert.True(summary.HasChanges);
            Assert.Contains(summary.ChangedNewRanges, r => r.StartLine <= 4000 && r.EndLine >= 4000);
        }
    }
}
