using MdViewer.Core;

namespace MdViewer.Tests
{
    /// <summary>WebView2 进程失败自动恢复策略单测。</summary>
    public class WebViewRecoveryTests
    {
        [Theory]
        [InlineData(WebViewFailureKind.BrowserExited, 0, WebViewRecoveryAction.RebuildBrowser)]
        [InlineData(WebViewFailureKind.BrowserExited, 5, WebViewRecoveryAction.RebuildBrowser)]
        [InlineData(WebViewFailureKind.RendererExited, 0, WebViewRecoveryAction.ReRender)]
        [InlineData(WebViewFailureKind.RendererUnresponsive, 1, WebViewRecoveryAction.Ignore)]
        [InlineData(WebViewFailureKind.RendererUnresponsive, 2, WebViewRecoveryAction.Ignore)]
        [InlineData(WebViewFailureKind.RendererUnresponsive, 3, WebViewRecoveryAction.ReRender)]
        [InlineData(WebViewFailureKind.RendererUnresponsive, 4, WebViewRecoveryAction.ReRender)]
        [InlineData(WebViewFailureKind.FrameRendererExited, 0, WebViewRecoveryAction.Ignore)]
        [InlineData(WebViewFailureKind.HelperExited, 0, WebViewRecoveryAction.Ignore)]
        [InlineData(WebViewFailureKind.UnknownExited, 0, WebViewRecoveryAction.Ignore)]
        public void 按失败类别与无响应次数决定恢复动作(
            WebViewFailureKind kind, int unresponsiveCount, WebViewRecoveryAction expected)
        {
            Assert.Equal(expected, WebViewRecoveryPlan.Decide(kind, unresponsiveCount));
        }

        [Fact]
        public void 恢复预算窗口内最多三次()
        {
            var budget = new WebViewRecoveryBudget();
            Assert.True(budget.TryConsume(100.0));
            Assert.True(budget.TryConsume(101.0));
            Assert.True(budget.TryConsume(102.0));
            Assert.False(budget.TryConsume(103.0));
            Assert.Equal(3, budget.CountInWindow(103.0));
        }

        [Fact]
        public void 恢复预算随窗口滚动释放额度()
        {
            var budget = new WebViewRecoveryBudget();
            Assert.True(budget.TryConsume(100.0));
            Assert.True(budget.TryConsume(101.0));
            Assert.True(budget.TryConsume(102.0));
            Assert.False(budget.TryConsume(150.0));
            // 到了 221 秒，100 / 101 两次已滑出 120 秒窗口，只剩 102 那次还占着额度
            Assert.Equal(1, budget.CountInWindow(221.0));
            Assert.True(budget.TryConsume(221.0));
            Assert.True(budget.TryConsume(221.0));
            Assert.False(budget.TryConsume(221.0));
        }
    }
}
