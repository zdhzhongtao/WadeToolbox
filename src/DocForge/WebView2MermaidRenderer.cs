using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Interop;
using DocForge.Core.Config;
using DocForge.Core.Markdown;
using Microsoft.Web.WebView2.Core;

namespace DocForge
{
    /// <summary>
    /// 基于本机 Edge WebView2 + 内置 mermaid.min.js 的完全离线离屏 Mermaid → 高分辨率 PNG 渲染器。
    /// 零 Node 依赖、严禁任何外部网络请求；初始化或渲染失败时清晰返回失败原因，供调用方降级保留源码块。
    /// </summary>
    public sealed class WebView2MermaidRenderer : IMermaidRenderer, IDisposable
    {
        private const string VirtualHost = "docforge.local";
        private const string BrowserArgs =
            "--renderer-process-limit=1 "
            + "--disable-background-networking "
            + "--disable-component-update "
            + "--disable-sync "
            + "--disable-default-apps "
            + "--disable-extensions "
            + "--disable-breakpad "
            + "--disable-domain-reliability "
            + "--no-first-run "
            + "--no-default-browser-check";

        private readonly string _cacheDir;
        private readonly string _userDataDir;
        private HwndSource _hostWindow;
        private CoreWebView2Controller _controller;
        private CoreWebView2 _core;
        private TaskCompletionSource<string> _pendingMessageTcs;
        private string _pendingRequestId;
        private bool _pageReady;
        private bool _disposed;

        public WebView2MermaidRenderer(string cacheDir = null)
        {
            _cacheDir = string.IsNullOrWhiteSpace(cacheDir) ? DocForgePaths.CacheDir : cacheDir;
            _userDataDir = Path.Combine(_cacheDir, "webview2");
        }

        public async Task<MermaidRenderResult> RenderAsync(
            string mermaidCode,
            MermaidRenderOptions options,
            CancellationToken ct)
        {
            if (_disposed) return MermaidRenderResult.Fail("渲染器已释放");
            if (string.IsNullOrWhiteSpace(mermaidCode)) return MermaidRenderResult.Fail("Mermaid 源码为空");

            var opts = options ?? new MermaidRenderOptions();
            try
            {
                await EnsureInitializedAsync(ct);
            }
            catch (Exception ex)
            {
                return MermaidRenderResult.Fail("Edge WebView2 离屏环境初始化失败：" + ex.Message);
            }

            string codeJson = JsonSerializer.Serialize(mermaidCode);
            string bgJson = JsonSerializer.Serialize(string.IsNullOrWhiteSpace(opts.BackgroundHex) ? "#FFFFFF" : opts.BackgroundHex);
            string reqId = Guid.NewGuid().ToString("N");
            string reqIdJson = JsonSerializer.Serialize(reqId);
            int scale = Math.Max(1, Math.Min(3, opts.Scale));
            int maxWidth = Math.Max(400, opts.MaxWidthPx);

            var msgTcs = new TaskCompletionSource<string>(TaskCreationOptions.RunContinuationsAsynchronously);
            _pendingRequestId = reqId;
            _pendingMessageTcs = msgTcs;

            string script = $@"
(async () => {{
  const reqId = {reqIdJson};
  const send = (obj) => {{ obj.reqId = reqId; window.chrome.webview.postMessage(JSON.stringify(obj)); }};
  try {{
    if (typeof window.renderMermaidToPng !== 'function') {{
      send({{ ok: false, error: '宿主页未初始化 renderMermaidToPng（mermaid=' + (typeof window.mermaid) + ', initErr=' + (window.__docforgeInitError || 'none') + '）' }});
      return;
    }}
    const code = {codeJson};
    const scale = {scale};
    const bg = {bgJson};
    const maxW = {maxWidth};
    const out = await window.renderMermaidToPng(code, scale, bg, maxW);
    send(out);
  }} catch (e) {{
    send({{ ok: false, error: (e && e.message) ? e.message : String(e) }});
  }}
}})();";

            try
            {
                using (var timeoutCts = CancellationTokenSource.CreateLinkedTokenSource(ct))
                {
                    timeoutCts.CancelAfter(TimeSpan.FromSeconds(Math.Max(5, opts.TimeoutSeconds)));
                    await AwaitWithCancellationAsync(_core.ExecuteScriptAsync(script), timeoutCts.Token);
                    string innerJson = await AwaitWithCancellationAsync(msgTcs.Task, timeoutCts.Token);
                    if (string.IsNullOrWhiteSpace(innerJson))
                        return MermaidRenderResult.Fail("Mermaid 渲染脚本未返回数据");

                    using (var doc = JsonDocument.Parse(innerJson))
                    {
                        var root = doc.RootElement;
                        bool ok = root.TryGetProperty("ok", out var okProp) && okProp.GetBoolean();
                        if (!ok)
                        {
                            // 若 SVG 含 foreignObject 导致 canvas 污染，尝试直接截取 WebView2 视图
                            bool canCapture = root.TryGetProperty("fallbackCapture", out var fcProp) && fcProp.GetBoolean();
                            if (canCapture)
                            {
                                int w = root.TryGetProperty("width", out var wp) ? Math.Max(200, wp.GetInt32()) : 900;
                                int h = root.TryGetProperty("height", out var hp) ? Math.Max(120, hp.GetInt32()) : 500;
                                return await TryCapturePreviewAsync(w, h, timeoutCts.Token);
                            }

                            string err = root.TryGetProperty("error", out var ep) ? ep.GetString() : "未知渲染错误";
                            return MermaidRenderResult.Fail(err);
                        }

                        string dataUrl = root.TryGetProperty("dataUrl", out var dp) ? dp.GetString() : string.Empty;
                        int widthPx = root.TryGetProperty("width", out var widthProp) ? widthProp.GetInt32() : 0;
                        int heightPx = root.TryGetProperty("height", out var heightProp) ? heightProp.GetInt32() : 0;

                        const string prefix = "data:image/png;base64,";
                        if (string.IsNullOrEmpty(dataUrl) || !dataUrl.StartsWith(prefix, StringComparison.Ordinal))
                            return MermaidRenderResult.Fail("Mermaid 返回的图像数据格式无效");

                        byte[] pngBytes = Convert.FromBase64String(dataUrl.Substring(prefix.Length));
                        return MermaidRenderResult.Ok(pngBytes, widthPx, heightPx);
                    }
                }
            }
            catch (OperationCanceledException)
            {
                return MermaidRenderResult.Fail("Mermaid 离屏渲染超时");
            }
            catch (Exception ex)
            {
                return MermaidRenderResult.Fail("Mermaid 离屏渲染异常：" + ex.Message);
            }
            finally
            {
                if (ReferenceEquals(_pendingMessageTcs, msgTcs))
                {
                    _pendingMessageTcs = null;
                    _pendingRequestId = null;
                }
            }
        }

        private async Task<MermaidRenderResult> TryCapturePreviewAsync(int widthPx, int heightPx, CancellationToken ct)
        {
            int clampedW = Math.Min(1600, Math.Max(300, widthPx + 48));
            int clampedH = Math.Min(1400, Math.Max(200, heightPx + 48));
            if (_hostWindow != null && _hostWindow.Handle != IntPtr.Zero)
            {
                SetWindowPos(_hostWindow.Handle, IntPtr.Zero, -32000, -32000, clampedW, clampedH, 0x0010 | 0x0040); // SWP_NOACTIVATE | SWP_SHOWWINDOW
            }
            _controller.Bounds = new System.Drawing.Rectangle(0, 0, clampedW, clampedH);
            _controller.IsVisible = true;
            await Task.Delay(180, ct);

            using (var ms = new MemoryStream())
            {
                await AwaitWithCancellationAsync(
                    _core.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png, ms),
                    ct);
                byte[] bytes = ms.ToArray();
                if (bytes.Length == 0)
                    return MermaidRenderResult.Fail("WebView2 截图结果为空");
                return MermaidRenderResult.Ok(bytes, clampedW, clampedH);
            }
        }

        private async Task EnsureInitializedAsync(CancellationToken ct)
        {
            if (_pageReady && _core != null) return;

            string mermaidJsPath = EmbeddedAssets.EnsureMermaidScript(_cacheDir);
            if (string.IsNullOrWhiteSpace(mermaidJsPath) || !File.Exists(mermaidJsPath))
                throw new FileNotFoundException("未找到内置的 mermaid.min.js 资源。");

            string hostDir = Path.GetDirectoryName(mermaidJsPath);
            string htmlPath = Path.Combine(hostDir, "docforge-mermaid.html");
            File.WriteAllText(htmlPath, BuildHostHtml(), new UTF8Encoding(false));

            Directory.CreateDirectory(_userDataDir);

            // 使用屏幕外不可见 ToolWindow（无任务栏图标、不抢焦点），确保 CapturePreviewAsync 也有合成帧可用
            var parameters = new HwndSourceParameters("DocForgeMermaidHost")
            {
                Width = 1280,
                Height = 900,
                PositionX = -32000,
                PositionY = -32000,
                WindowStyle = unchecked((int)0x90000000), // WS_POPUP | WS_VISIBLE
                ExtendedWindowStyle = 0x08000080           // WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
            };
            _hostWindow = new HwndSource(parameters);

            var envOptions = new CoreWebView2EnvironmentOptions(BrowserArgs);
            var env = await AwaitWithCancellationAsync(
                CoreWebView2Environment.CreateAsync(null, _userDataDir, envOptions),
                ct);
            _controller = await AwaitWithCancellationAsync(
                env.CreateCoreWebView2ControllerAsync(_hostWindow.Handle),
                ct);
            _controller.Bounds = new System.Drawing.Rectangle(0, 0, 1280, 900);
            _controller.IsVisible = true;

            _core = _controller.CoreWebView2;
            _core.Settings.AreDefaultContextMenusEnabled = false;
            _core.Settings.AreDevToolsEnabled = false;
            _core.Settings.IsStatusBarEnabled = false;
            _core.Settings.IsZoomControlEnabled = false;

            // 严格离线：仅允许虚拟主机 https://docforge.local/ 及 data:/blob: 本地资源
            _core.AddWebResourceRequestedFilter("*", CoreWebView2WebResourceContext.All);
            _core.WebResourceRequested += (sender, args) =>
            {
                string uri = args.Request?.Uri ?? string.Empty;
                if (uri.StartsWith($"https://{VirtualHost}/", StringComparison.OrdinalIgnoreCase)
                    || uri.StartsWith("data:", StringComparison.OrdinalIgnoreCase)
                    || uri.StartsWith("blob:", StringComparison.OrdinalIgnoreCase))
                {
                    return;
                }
                args.Response = env.CreateWebResourceResponse(null, 403, "Offline Policy", "Content-Type: text/plain");
            };

            _core.SetVirtualHostNameToFolderMapping(
                VirtualHost,
                hostDir,
                CoreWebView2HostResourceAccessKind.Allow);

            _core.WebMessageReceived += (sender, args) =>
            {
                try
                {
                    string json = args.TryGetWebMessageAsString();
                    if (string.IsNullOrWhiteSpace(json)) return;
                    using (var doc = JsonDocument.Parse(json))
                    {
                        string rid = doc.RootElement.TryGetProperty("reqId", out var rp) ? rp.GetString() : null;
                        var pending = _pendingMessageTcs;
                        if (pending != null && string.Equals(rid, _pendingRequestId, StringComparison.Ordinal))
                        {
                            pending.TrySetResult(json);
                        }
                    }
                }
                catch (Exception ex)
                {
                    _pendingMessageTcs?.TrySetException(ex);
                }
            };

            var tcs = new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously);
            void OnCompleted(object s, CoreWebView2NavigationCompletedEventArgs e)
            {
                _core.NavigationCompleted -= OnCompleted;
                if (e.IsSuccess) tcs.TrySetResult(true);
                else tcs.TrySetException(new InvalidOperationException("加载离线 Mermaid 宿主页失败：" + e.WebErrorStatus));
            }
            _core.NavigationCompleted += OnCompleted;
            _core.Navigate($"https://{VirtualHost}/docforge-mermaid.html");

            await AwaitWithCancellationAsync(tcs.Task, ct);
            _pageReady = true;
        }

        private static async Task AwaitWithCancellationAsync(Task task, CancellationToken ct)
        {
            var cancelTcs = new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously);
            using (ct.Register(() => cancelTcs.TrySetResult(true)))
            {
                var completed = await Task.WhenAny(task, cancelTcs.Task);
                if (completed != task) throw new OperationCanceledException(ct);
                await task;
            }
        }

        private static async Task<T> AwaitWithCancellationAsync<T>(Task<T> task, CancellationToken ct)
        {
            var cancelTcs = new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously);
            using (ct.Register(() => cancelTcs.TrySetResult(true)))
            {
                var completed = await Task.WhenAny(task, cancelTcs.Task);
                if (completed != task) throw new OperationCanceledException(ct);
                return await task;
            }
        }

        private static string BuildHostHtml()
        {
            return @"<!DOCTYPE html>
<html lang=""zh-CN"">
<head>
<meta charset=""utf-8"">
<style>
  html, body { margin: 0; padding: 0; background: #ffffff; overflow: hidden; }
  #stage { display: inline-block; padding: 16px; background: #ffffff; }
</style>
<script>
window.__docforgeInitError = '';
window.addEventListener('error', (e) => { window.__docforgeInitError += (e.message || 'err') + '; '; });
</script>
<script src=""mermaid.min.js""></script>
</head>
<body>
<div id=""stage""></div>
<script>
if (typeof mermaid !== 'undefined') {
  mermaid.initialize({
    startOnLoad: false,
    securityLevel: 'strict',
    theme: 'neutral',
    htmlLabels: false,
    flowchart: { htmlLabels: false, useMaxWidth: false },
    sequence: { useMaxWidth: false }
  });
}

window.renderMermaidToPng = async function(code, scale, bg, maxW) {
  if (typeof mermaid === 'undefined') {
    return { ok: false, error: 'mermaid.min.js 未成功加载: ' + (window.__docforgeInitError || 'unknown') };
  }
  const stage = document.getElementById('stage');
  stage.innerHTML = '';
  const id = 'mmd_' + Date.now() + '_' + Math.floor(Math.random() * 10000);
  const rendered = await mermaid.render(id, code);
  stage.innerHTML = rendered.svg;
  const svg = stage.querySelector('svg');
  if (!svg) return { ok: false, error: 'Mermaid 未生成 SVG 节点' };

  let w = 0, h = 0;
  const vb = svg.getAttribute('viewBox');
  if (vb) {
    const parts = vb.trim().split(/[\s,]+/).map(Number);
    if (parts.length === 4 && parts[2] > 0 && parts[3] > 0) {
      w = Math.ceil(parts[2]);
      h = Math.ceil(parts[3]);
    }
  }
  if (!w || !h) {
    const rect = svg.getBoundingClientRect();
    w = Math.ceil(rect.width || 800);
    h = Math.ceil(rect.height || 400);
  }

  svg.setAttribute('xmlns', 'http://www.w3.org/2000/svg');
  svg.setAttribute('width', String(w));
  svg.setAttribute('height', String(h));

  if (svg.querySelector('foreignObject')) {
    return { ok: false, fallbackCapture: true, width: w, height: h };
  }

  const xml = new XMLSerializer().serializeToString(svg);
  const svgDataUrl = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(xml);
  const img = new Image();
  const loaded = await new Promise((resolve) => {
    const timer = setTimeout(() => resolve(false), 6000);
    img.onload = () => { clearTimeout(timer); resolve(true); };
    img.onerror = () => { clearTimeout(timer); resolve(false); };
    img.src = svgDataUrl;
  });
  if (!loaded) {
    return { ok: false, fallbackCapture: true, width: w, height: h };
  }

  const pad = 16;
  const logicalW = w + pad * 2;
  const logicalH = h + pad * 2;
  let effectiveScale = scale || 2;
  if (logicalW * effectiveScale > maxW * 2) {
    effectiveScale = Math.max(1, (maxW * 2) / logicalW);
  }

  const canvas = document.createElement('canvas');
  canvas.width = Math.max(1, Math.round(logicalW * effectiveScale));
  canvas.height = Math.max(1, Math.round(logicalH * effectiveScale));
  const ctx = canvas.getContext('2d');
  ctx.fillStyle = bg || '#ffffff';
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  ctx.scale(effectiveScale, effectiveScale);
  ctx.drawImage(img, pad, pad, w, h);

  try {
    const pngUrl = canvas.toDataURL('image/png');
    return { ok: true, dataUrl: pngUrl, width: canvas.width, height: canvas.height };
  } catch (err) {
    return { ok: false, fallbackCapture: true, width: w, height: h };
  }
};
</script>
</body>
</html>";
        }

        public void Dispose()
        {
            if (_disposed) return;
            _disposed = true;
            try { _controller?.Close(); } catch { }
            _controller = null;
            _core = null;
            try { _hostWindow?.Dispose(); } catch { }
            _hostWindow = null;
        }

        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool SetWindowPos(IntPtr hWnd, IntPtr hWndInsertAfter, int X, int Y, int cx, int cy, uint uFlags);
    }
}
