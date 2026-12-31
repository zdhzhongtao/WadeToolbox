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

        public bool IsDisposed
        {
            get { return _disposed; }
        }

        /// <summary>
        /// 浏览器进程异常退出后丢弃已失效的控制器，供下一次 EnsureAsync 重建。
        /// 不调用控制器的 Close：进程已经没了，跨进程释放只会干等。
        /// </summary>
        public void AbandonController()
        {
            if (_disposed) return;
            View.AbandonController();
        }

        /// <summary>在窗口建树之前轻量预热 CoreWebView2Environment。</summary>
        public static async Task<CoreWebView2Environment> PrewarmEnvironmentAsync(
            string userDataFolder, string browserArgs)
        {
            StartupPerf.Mark("EnvRequest");
            var options = new CoreWebView2EnvironmentOptions(browserArgs);
            CoreWebView2Environment env = await CoreWebView2Environment.CreateAsync(
                null, userDataFolder, options);
            StartupPerf.Mark("EnvReady");
            return env;
        }

        /// <summary>
        /// 第一次需要渲染时创建 CoreWebView2Controller：
        /// 若 Surface 当前处于隐藏态（首屏原生预览期间），先在隐藏停靠窗口上后台启动并完成首帧渲染，
        /// 待 firstPaint 后切显 Surface 时把控制器挂到主窗口宿主 HWND。
        /// </summary>
        public async Task<CoreWebView2> EnsureAsync(
            string userDataFolder,
            string browserArgs,
            Task<CoreWebView2Environment> prewarmedEnvTask = null,
            Color? fallbackBackground = null,
            int initialWidth = 1000,
            int initialHeight = 700)
        {
            if (_disposed) return null;
            if (IsReady) return View.CoreWebView2;
            StartupPerf.Mark("EnsureStart");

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
                StartupPerf.Mark("EnvFallback");
                var options = new CoreWebView2EnvironmentOptions(browserArgs);
                env = await CoreWebView2Environment.CreateAsync(null, userDataFolder, options);
            }
            StartupPerf.Mark("EnvObtained");

            IntPtr targetHwnd = View.HostHwnd;
            IntPtr parkingHwnd = IntPtr.Zero;
            if (targetHwnd == IntPtr.Zero)
            {
                if (View.Visibility == System.Windows.Visibility.Visible)
                {
                    View.UpdateLayout();
                    targetHwnd = View.HostHwnd;
                }
                if (targetHwnd == IntPtr.Zero)
                {
                    parkingHwnd = WebViewSurface.CreateParkingWindow(initialWidth, initialHeight);
                    if (parkingHwnd == IntPtr.Zero)
                        throw new InvalidOperationException("无法创建 WebView2 停靠窗口。");
                    targetHwnd = parkingHwnd;
                }
            }

            CoreWebView2Controller controller = null;
            try
            {
                StartupPerf.Mark("CtlCreateStart");
                // 若用户刚关闭旧实例后在 1 秒内再次双击文档，或系统资源紧张，旧 msedgewebview2 进程可能仍在释放目录锁
                // 导致 CreateCoreWebView2ControllerAsync 抛 0x800700AA / E_ABORT；指数退避重试 3 次（250/500/1000ms）无缝恢复。
                const int maxControllerAttempts = 4;
                for (int attempt = 0; attempt < maxControllerAttempts; attempt++)
                {
                    try
                    {
                        controller = await env.CreateCoreWebView2ControllerAsync(targetHwnd);
                        break;
                    }
                    catch (System.Runtime.InteropServices.COMException ex) when (attempt < maxControllerAttempts - 1 && IsTransientControllerError(ex.HResult))
                    {
                        StartupPerf.Mark("CtlRetry");
                        await Task.Delay(250 << attempt);
                        if (_disposed) return null;
                    }
                }
                if (controller == null)
                {
                    if (parkingHwnd != IntPtr.Zero) WebViewSurface.DestroyParkingWindow(parkingHwnd);
                    return null;
                }

                if (fallbackBackground.HasValue)
                {
                    try { controller.DefaultBackgroundColor = fallbackBackground.Value; }
                    catch (Exception) { }
                }
                if (parkingHwnd != IntPtr.Zero)
                {
                    try
                    {
                        controller.Bounds = new Rectangle(0, 0, Math.Max(320, initialWidth), Math.Max(240, initialHeight));
                        // 停靠窗口本身未加 WS_VISIBLE，IsVisible=true 不会露到屏幕上，
                        // 同时避免 Chromium 把渲染器当成不可见标签页节流。
                        controller.IsVisible = true;
                    }
                    catch (Exception) { }
                }
                StartupPerf.Mark("ControllerReady");
                View.AttachController(controller, parkingHwnd);
                return View.CoreWebView2;
            }
            catch
            {
                try { controller?.Close(); }
                catch (Exception) { }
                if (parkingHwnd != IntPtr.Zero) WebViewSurface.DestroyParkingWindow(parkingHwnd);
                throw;
            }
        }

        /// <summary>资源忙 / 中止类瞬时错误：仅这些错误值得退避重试，权限等其他 COM 错误直接上抛。</summary>
        private static bool IsTransientControllerError(int hresult)
        {
            const int ERROR_BUSY = unchecked((int)0x800700AA);
            const int E_ABORT = unchecked((int)0x80004004);
            return hresult == ERROR_BUSY || hresult == E_ABORT;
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

        /// <summary>
        /// 失活 / 最小化时把 WebView 内存目标降到 Low（脚本仍可继续，不阻塞交互恢复），
        /// 重新激活时恢复 Normal。
        /// </summary>
        public void SetMemoryUsageTargetLevel(bool low)
        {
            if (!IsReady) return;
            try
            {
                CoreWebView2 core = View.CoreWebView2;
                if (core == null) return;
                core.MemoryUsageTargetLevel = low
                    ? CoreWebView2MemoryUsageTargetLevel.Low
                    : CoreWebView2MemoryUsageTargetLevel.Normal;
            }
            catch (Exception) { }
        }

        /// <summary>窗口最小化后台闲置时挂起 Chromium 渲染进程以降低内存与 CPU 占用。</summary>
        public async Task<bool> TrySuspendAsync()
        {
            if (!IsReady) return false;
            try
            {
                CoreWebView2 core = View.CoreWebView2;
                if (core == null || core.IsSuspended) return true;
                bool ok = await core.TrySuspendAsync();
                try { core.MemoryUsageTargetLevel = CoreWebView2MemoryUsageTargetLevel.Low; } catch (Exception) { }
                return ok;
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
                if (core != null)
                {
                    try { core.MemoryUsageTargetLevel = CoreWebView2MemoryUsageTargetLevel.Normal; } catch (Exception) { }
                }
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
