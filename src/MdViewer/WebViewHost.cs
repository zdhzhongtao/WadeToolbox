using System;
using System.Drawing;
using System.Threading.Tasks;
using Microsoft.Web.WebView2.Core;

namespace MdViewer
{
    /// <summary>
    /// WebView2 宿主：把虚拟域名、消息、导航与释放收在一个地方。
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

        public WebViewHost(WebViewSurface view)
        {
            View = view ?? throw new ArgumentNullException(nameof(view));
        }

        public WebViewSurface View { get; }

        public CoreWebView2 Core
        {
            get { return _disposed ? null : View.CoreWebView2; }
        }

        public bool IsReady
        {
            get { return !_disposed && View.CoreWebView2 != null; }
        }

        /// <summary>在窗口建树之前轻量预热 CoreWebView2Environment。</summary>
        public static async Task<CoreWebView2Environment> PrewarmEnvironmentAsync(
            string userDataFolder, string browserArgs)
        {
            var options = new CoreWebView2EnvironmentOptions(browserArgs);
            CoreWebView2Environment env = await CoreWebView2Environment.CreateAsync(
                null, userDataFolder, options);
            StartupPerf.Mark("EnvReady");
            return env;
        }

        /// <summary>
        /// 直接在主窗口真实宿主 HWND 上创建 CoreWebView2Controller：
        /// 配合 DWMWA_CLOAK 原子解隐，消除离屏重挂 HWND 导致的闪烁、重排与 Chromium 后台节流。
        /// </summary>
        public async Task<CoreWebView2> EnsureAsync(
            string userDataFolder,
            string browserArgs,
            Task<CoreWebView2Environment> prewarmedEnvTask = null,
            Color? fallbackBackground = null)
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

            if (env == null)
            {
                var options = new CoreWebView2EnvironmentOptions(browserArgs);
                env = await CoreWebView2Environment.CreateAsync(null, userDataFolder, options);
            }

            if (View.HostHwnd == IntPtr.Zero)
            {
                if (View.Visibility != System.Windows.Visibility.Visible)
                    View.Visibility = System.Windows.Visibility.Visible;
                View.UpdateLayout();
            }

            IntPtr targetHwnd = View.HostHwnd;
            if (targetHwnd == IntPtr.Zero)
                throw new InvalidOperationException("WebView2 宿主窗口句柄尚未就绪。");

            CoreWebView2Controller controller = null;
            try
            {
                // 若用户刚关闭旧实例后在 1 秒内再次双击文档，旧 msedgewebview2 进程可能仍在释放目录锁
                // 导致首次 CreateCoreWebView2ControllerAsync 抛 E_ABORT；短暂退避重试一次即可无缝恢复。
                for (int attempt = 0; attempt < 2; attempt++)
                {
                    try
                    {
                        controller = await env.CreateCoreWebView2ControllerAsync(targetHwnd);
                        break;
                    }
                    catch (System.Runtime.InteropServices.COMException) when (attempt == 0)
                    {
                        await Task.Delay(350);
                        if (_disposed) return null;
                    }
                }
                if (controller == null) return null;

                if (fallbackBackground.HasValue)
                {
                    try { controller.DefaultBackgroundColor = fallbackBackground.Value; }
                    catch (Exception) { }
                }
                StartupPerf.Mark("ControllerReady");
                View.AttachController(controller);
                return View.CoreWebView2;
            }
            catch
            {
                try { controller?.Close(); }
                catch (Exception) { }
                throw;
            }
        }

        public void SetBackground(Color color)
        {
            if (!_disposed) View.SetDefaultBackgroundColor(color);
        }

        public void Focus()
        {
            if (!_disposed) View.FocusWebView();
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
            Resume();
            View.CoreWebView2.PostWebMessageAsJson(json);
        }

        public void Navigate(string url)
        {
            if (!IsReady || string.IsNullOrEmpty(url)) return;
            Resume();
            View.CoreWebView2.Navigate(url);
        }

        public Task<string> ExecuteScriptAsync(string script)
        {
            if (!IsReady) return Task.FromResult("null");
            Resume();
            return View.CoreWebView2.ExecuteScriptAsync(script);
        }

        /// <summary>窗口最小化后台闲置时挂起 Chromium 渲染进程以降低内存与 CPU 占用。</summary>
        public async Task<bool> TrySuspendAsync()
        {
            if (!IsReady) return false;
            try
            {
                CoreWebView2 core = View.CoreWebView2;
                if (core == null || core.IsSuspended) return true;
                return await core.TrySuspendAsync();
            }
            catch (Exception)
            {
                return false;
            }
        }

        /// <summary>如果渲染进程已挂起，恢复其运行。</summary>
        public void Resume()
        {
            if (!IsReady) return;
            try
            {
                CoreWebView2 core = View.CoreWebView2;
                if (core != null && core.IsSuspended) core.Resume();
            }
            catch (Exception) { }
        }

        public void Dispose()
        {
            if (_disposed) return;
            _disposed = true;
            try
            {
                View.CloseController();
                View.Dispose();
            }
            catch (Exception ex) { Log.Error("释放 WebView2 失败", ex); }
        }
    }
}
