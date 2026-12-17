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
        /// <summary>
        /// 传给 WebView2 的启动参数：只保留"渲染静态 HTML"需要的东西，把联网、后台更新、
        /// 崩溃上报、智能提示这类常驻组件全关掉，少开进程、少占内存。
        /// 没有加 --disable-gpu：那会退化成软件渲染，滚动发涩，省内存不值。
        /// </summary>
        public const string DefaultBrowserArgs =
            "--renderer-process-limit=1 "
            + "--disable-background-networking "
            + "--disable-component-update "
            + "--disable-sync "
            + "--disable-default-apps "
            + "--disable-extensions "
            + "--disable-breakpad "
            + "--disable-domain-reliability "
            + "--disable-client-side-phishing-detection "
            + "--no-first-run "
            + "--no-default-browser-check "
            + "--disable-features=TranslateUI,OptimizationHints,MediaRouter "
            + "--js-flags=--max-old-space-size=128";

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

        /// <summary>
        /// 提前在窗口创建之前预热 WebView2 环境（CoreWebView2Environment 不依赖 HWND），
        /// 让 Chromium 浏览器进程启动与 WPF 窗口建树、Markdown 读取解析并行执行。
        /// </summary>
        public static async Task<CoreWebView2Environment> PrewarmEnvironmentAsync(
            string userDataFolder, string browserArgs)
        {
            var options = new CoreWebView2EnvironmentOptions(browserArgs);
            CoreWebView2Environment env = await CoreWebView2Environment.CreateAsync(
                null, userDataFolder, options);
            StartupPerf.Mark("EnvReady");
            return env;
        }

        /// <summary>第一次需要渲染时才创建 Chromium；优先复用预热好的 CoreWebView2Environment。</summary>
        public async Task<CoreWebView2> EnsureAsync(
            string userDataFolder,
            string browserArgs,
            Task<CoreWebView2Environment> prewarmedEnvTask = null)
        {
            if (IsReady) return View.CoreWebView2;

            CoreWebView2Environment env = null;
            if (prewarmedEnvTask != null)
            {
                try { env = await prewarmedEnvTask; }
                catch (Exception ex)
                {
                    Log.Error("预热 WebView2 环境失败，回退常规初始化", ex);
                    env = null;
                }
            }

            if (env != null)
            {
                await View.EnsureCoreWebView2Async(env);
            }
            else
            {
                View.CreationProperties = new CoreWebView2CreationProperties
                {
                    UserDataFolder = userDataFolder,
                    AdditionalBrowserArguments = browserArgs
                };
                await View.EnsureCoreWebView2Async();
            }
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
