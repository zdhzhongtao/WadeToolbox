using System;
using System.Threading.Tasks;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.Wpf;

namespace MdViewer
{
    /// <summary>
    /// WebView2 宿主：把虚拟域名、消息、导航和释放收在一个地方。
    /// MainWindow 仍然负责页面 HTML 的业务内容，但不再直接碰 CoreWebView2 的生命周期。
    /// </summary>
    public sealed class WebViewHost : IDisposable
    {
        private bool _disposed;

        public WebViewHost(WebView2 view)
        {
            View = view ?? throw new ArgumentNullException(nameof(view));
        }

        public WebView2 View { get; }

        public CoreWebView2 Core
        {
            get { return View.CoreWebView2; }
        }

        public bool IsReady
        {
            get { return !_disposed && View.CoreWebView2 != null; }
        }

        /// <summary>第一次需要渲染时才创建 Chromium；创建参数（用户数据目录 / 离线参数）也收在这里。</summary>
        public async Task<CoreWebView2> EnsureAsync(string userDataFolder, string browserArgs)
        {
            if (IsReady) return View.CoreWebView2;
            View.CreationProperties = new CoreWebView2CreationProperties
            {
                UserDataFolder = userDataFolder,
                AdditionalBrowserArguments = browserArgs
            };
            await View.EnsureCoreWebView2Async();
            return View.CoreWebView2;
        }

        public void SetBackground(System.Drawing.Color color)
        {
            if (!_disposed) View.DefaultBackgroundColor = color;
        }

        public void Map(string hostName, string folder)
        {
            if (!IsReady || string.IsNullOrWhiteSpace(hostName) || string.IsNullOrEmpty(folder)) return;
            View.CoreWebView2.SetVirtualHostNameToFolderMapping(
                hostName, folder, CoreWebView2HostResourceAccessKind.DenyCors);
        }

        public void Unmap(string hostName)
        {
            if (!IsReady || string.IsNullOrWhiteSpace(hostName)) return;
            try { View.CoreWebView2.ClearVirtualHostNameToFolderMapping(hostName); }
            catch (Exception) { /* 没映射过时 Clear 会抛，忽略 */ }
        }

        public void PostJson(string json)
        {
            if (!IsReady || string.IsNullOrEmpty(json)) return;
            View.CoreWebView2.PostWebMessageAsJson(json);
        }

        public void Navigate(string url)
        {
            if (!IsReady || string.IsNullOrEmpty(url)) return;
            View.CoreWebView2.Navigate(url);
        }

        public Task<string> ExecuteScriptAsync(string script)
        {
            if (!IsReady) return Task.FromResult("null");
            return View.CoreWebView2.ExecuteScriptAsync(script);
        }

        public void Dispose()
        {
            if (_disposed) return;
            _disposed = true;
            try { View.Dispose(); }
            catch (Exception ex) { Log.Error("释放 WebView2 失败", ex); }
        }
    }
}
