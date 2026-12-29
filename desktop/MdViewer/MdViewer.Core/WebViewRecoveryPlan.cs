using System.Collections.Generic;

namespace MdViewer.Core
{
    /// <summary>
    /// WebView2 子进程失败的类别（对应 WebView2 SDK 的 CoreWebView2ProcessFailedKind；
    /// Core 不引用 WebView2 包，所以单独建一份，由宿主层做映射）。
    /// </summary>
    public enum WebViewFailureKind
    {
        BrowserExited,
        RendererExited,
        RendererUnresponsive,
        FrameRendererExited,
        HelperExited,
        UnknownExited
    }

    /// <summary>WebView2 进程失败后的恢复动作。</summary>
    public enum WebViewRecoveryAction
    {
        /// <summary>只记日志不处理：子进程会自动重建，或失败只影响子框架。</summary>
        Ignore,
        /// <summary>浏览器进程退出：旧 WebView 已进入 Closed 状态，整只重建（新环境 + 新控制器）。</summary>
        RebuildBrowser,
        /// <summary>渲染进程退出/持续无响应：浏览器进程还在，重新渲染当前文档即可。</summary>
        ReRender
    }

    /// <summary>
    /// WebView2 进程失败后的自动恢复策略（纯逻辑，便于单测）：
    ///   · BrowserExited：官方文档要求应用重造 WebView，走完整重建；
    ///   · RendererExited：新渲染进程会落在错误页上，重新渲染当前文档；
    ///   · RendererUnresponsive：事件每几秒重报一次，连续到阈值才重渲染，避免长文档排版的偶发卡顿被误判；
    ///   · 子框架 / 工具 / GPU / 沙箱辅助进程：WebView2 自动重建或只影响子框架，忽略；
    ///   · WebViewRecoveryBudget：短时间窗口内恢复次数有上限，持续 OOM 时不无限重拉浏览器进程。
    /// </summary>
    public static class WebViewRecoveryPlan
    {
        /// <summary>渲染进程连续无响应达到这个次数才重渲染当前文档。</summary>
        public const int UnresponsiveThreshold = 3;
        /// <summary>恢复次数统计窗口（秒）。</summary>
        public const double BudgetWindowSeconds = 120;
        /// <summary>窗口期内的恢复次数上限。</summary>
        public const int MaxRecoveriesInWindow = 3;

        public static WebViewRecoveryAction Decide(WebViewFailureKind kind, int unresponsiveCount)
        {
            switch (kind)
            {
                case WebViewFailureKind.BrowserExited:
                    return WebViewRecoveryAction.RebuildBrowser;
                case WebViewFailureKind.RendererExited:
                    return WebViewRecoveryAction.ReRender;
                case WebViewFailureKind.RendererUnresponsive:
                    return unresponsiveCount >= UnresponsiveThreshold
                        ? WebViewRecoveryAction.ReRender
                        : WebViewRecoveryAction.Ignore;
                default:
                    return WebViewRecoveryAction.Ignore;
            }
        }
    }

    /// <summary>自动恢复预算：窗口期内最多尝试 MaxRecoveriesInWindow 次，超出就放弃自动恢复、降级纯文本。</summary>
    public sealed class WebViewRecoveryBudget
    {
        private readonly List<double> _attempts = new List<double>();

        /// <summary>当前窗口内已经尝试过几次恢复。</summary>
        public int CountInWindow(double nowSeconds)
        {
            Prune(nowSeconds);
            return _attempts.Count;
        }

        /// <summary>尝试占用一次恢复额度；窗口内次数已用完时返回 false。</summary>
        public bool TryConsume(double nowSeconds)
        {
            Prune(nowSeconds);
            if (_attempts.Count >= WebViewRecoveryPlan.MaxRecoveriesInWindow) return false;
            _attempts.Add(nowSeconds);
            return true;
        }

        private void Prune(double nowSeconds)
        {
            double cutoff = nowSeconds - WebViewRecoveryPlan.BudgetWindowSeconds;
            _attempts.RemoveAll(t => t <= cutoff);
        }
    }
}
