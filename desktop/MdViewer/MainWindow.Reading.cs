using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Text.Json;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using MdViewer.Core;

namespace MdViewer
{
    /// <summary>
    /// 皮肤、字体、无干扰模式、第三方编辑、朗读、长图导出。
    ///
    /// 这些功能的共同点：都只影响「怎么看」，不改文档、不动渲染管线，
    /// 所以集中在一个文件里，出问题也容易回滚。
    /// </summary>
    public partial class MainWindow
    {
        // ───────────────────────── 自定义皮肤 ─────────────────────────

        private string _skinCacheKey;
        private string _skinCacheCss;

        /// <summary>内置皮肤：直接返回 null，表示「用内置主题」。</summary>
        private string CurrentSkinCss()
        {
            string file = App.Settings.SkinFile;
            if (string.IsNullOrWhiteSpace(file)) return null;

            string path = Path.Combine(App.ThemesDir, file);
            if (!File.Exists(path)) return null;

            try
            {
                var info = new FileInfo(path);
                string key = info.FullName + "|" + info.LastWriteTimeUtc.Ticks + "|" + info.Length;
                if (string.Equals(key, _skinCacheKey, StringComparison.Ordinal) && _skinCacheCss != null)
                    return _skinCacheCss;

                string css = File.ReadAllText(path);
                _skinCacheKey = key;
                _skinCacheCss = css;
                return css;
            }
            catch (Exception ex)
            {
                Log.Error("读取自定义皮肤失败：" + path, ex);
                return null;
            }
        }

        /// <summary>把设置里的字体推给页面（不用重渲染，滚动位置不动）。</summary>
        private void PostFontsToPage()
        {
            if (!_webReady) return;
            try
            {
                var payload = new FontPayload
                {
                    body = Stack(App.Settings.FontBody,
                        "'Microsoft YaHei UI', 'Microsoft YaHei', -apple-system, 'Segoe UI', sans-serif"),
                    code = Stack(App.Settings.FontCode,
                        "Consolas, 'Cascadia Mono', 'Cascadia Code', monospace"),
                    heading = Stack(App.Settings.FontHeading, null)
                };
                string json = JsonSerializer.Serialize(new FontMessage { kind = "fonts", payload = payload });
                _web.PostJson(json);
            }
            catch (Exception ex)
            {
                Log.Error("推送字体失败", ex);
            }
        }

        private static string Stack(string name, string fallback)
        {
            if (string.IsNullOrWhiteSpace(name)) return null;
            string value = "'" + name.Trim() + "'";
            // 标题字体不能再拼 "inherit" —— inherit 不是合法字体名，整条声明会失效
            return string.IsNullOrWhiteSpace(fallback) ? value : value + ", " + fallback;
        }

        private sealed class FontMessage
        {
            public string kind { get; set; }
            public FontPayload payload { get; set; }
        }

        private sealed class FontPayload
        {
            public string body { get; set; }
            public string code { get; set; }
            public string heading { get; set; }
        }

        // ───────────────────────── 无干扰模式 ─────────────────────────

        private WindowState _zenPrevState;
        private bool _zen;
        private bool _wideBeforeZen;
        private bool _tocBeforeZen;

        /// <summary>
        /// F11：藏掉工具栏、搜索条、状态栏，只留正文。长文阅读时工具栏那一条其实一直在分心。
        /// 再按一次 F11 或 Esc 恢复；全屏状态下退出时还原窗口状态。
        /// </summary>
        private void ToggleZenMode()
        {
            _zen = !_zen;

            if (_zen)
            {
                _zenPrevState = WindowState;
                _wideBeforeZen = App.Settings.WideMode;
                _tocBeforeZen = TocToggle.IsChecked == true;
                Toolbar.Visibility = Visibility.Collapsed;
                TabBar.Visibility = Visibility.Collapsed;
                StatusBar.Visibility = Visibility.Collapsed;
                if (FindBar != null && FindBar.Visibility == Visibility.Visible) HideFindBar();
                TocPanel.Visibility = Visibility.Collapsed;
                TocColumn.Width = new GridLength(0);
                TocColumn.MinWidth = 0;
                TocColumn.MaxWidth = 0;
                if (WindowState != WindowState.Maximized) WindowState = WindowState.Maximized;
                // 只向页面临时推送宽屏（不污染写入 settings.json）
                PostToPage("width", "0");
            }
            else
            {
                Toolbar.Visibility = Visibility.Visible;
                StatusBar.Visibility = Visibility.Visible;
                RefreshTabBar();
                if (_zenPrevState != WindowState.Maximized) WindowState = _zenPrevState;

                App.Settings.WideMode = _wideBeforeZen;
                TocToggle.IsChecked = _tocBeforeZen;
                UpdateChrome();
                ApplyTocVisibility();
                PostWidthToPage();
            }

            UpdateBreadcrumb();
            PostSidebarStateToPage();
            PostToPage("zen", _zen ? "1" : "0");
        }

        public bool IsZenMode
        {
            get { return _zen; }
        }

        // ───────────────────────── 用其他程序编辑 ─────────────────────────

        /// <summary>
        /// 阅读器不该假装能编辑，但「我想改一下」的需求真实存在。
        /// 优先用设置里指定的程序，其次自动找 VS Code / Typora，最后退回记事本。
        /// </summary>
        private void OpenInExternalEditor()
        {
            if (string.IsNullOrEmpty(_currentPath)) return;

            string editor = App.Settings.ExternalEditor;
            if (string.IsNullOrWhiteSpace(editor)) editor = FindEditor();

            if (string.IsNullOrWhiteSpace(editor))
            {
                AppDialog.Info(this, "没找到可用的编辑器。可以在「设置 → 阅读」里指定一个程序，\n" +
                                "或者在资源管理器里右键这个文件手动打开。", "用其他程序编辑");
                return;
            }

            try
            {
                var info = new ProcessStartInfo(editor) { UseShellExecute = true };
                info.ArgumentList.Add(_currentPath);
                Process.Start(info);
                StatusRight.Text = "已用 " + Path.GetFileNameWithoutExtension(editor) + " 打开";
            }
            catch (Exception ex)
            {
                Log.Error("用外部程序打开失败：" + editor, ex);
                AppDialog.Error(this, "打不开编辑器：" + editor + "\n\n" + ex.Message, "出错了");
            }
        }

        /// <summary>按常见安装位置找编辑器，找不到就用记事本兜底。</summary>
        public static string FindEditor()
        {
            var candidates = new List<string>();

            string localApp = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            string programFiles = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles);
            string programFilesX86 = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86);

            candidates.Add(Path.Combine(localApp, @"Programs\Microsoft VS Code\Code.exe"));
            candidates.Add(Path.Combine(programFiles, @"Microsoft VS Code\Code.exe"));
            candidates.Add(Path.Combine(programFilesX86, @"Microsoft VS Code\Code.exe"));
            candidates.Add(Path.Combine(localApp, @"Programs\Typora\Typora.exe"));
            candidates.Add(Path.Combine(programFiles, @"Typora\Typora.exe"));
            candidates.Add(Path.Combine(localApp, @"Programs\Notepad++\notepad++.exe"));
            candidates.Add(Path.Combine(programFiles, @"Notepad++\notepad++.exe"));
            candidates.Add(Path.Combine(programFiles, @"Sublime Text\sublime_text.exe"));

            foreach (string path in candidates)
            {
                try
                {
                    if (!string.IsNullOrWhiteSpace(path) && File.Exists(path)) return path;
                }
                catch (Exception)
                {
                    // 路径里有非法字符之类，跳过
                }
            }

            // 记事本一定在
            return "notepad.exe";
        }

        // ───────────────────────── 朗读 ─────────────────────────

        private string _speakState = "stopped";

        /// <summary>换文档、退出这种「顺带停一下」的场合，不往状态栏写「朗读结束」。</summary>
        private bool _stopSilent;

        /// <summary>播放 / 暂停 / 停止。状态由页面回报，按钮文案跟着走。</summary>
        private void ToggleSpeak()
        {
            if (!_webReady)
            {
                StatusRight.Text = "页面还没准备好，暂时不能朗读";
                return;
            }

            string action;
            if (_speakState == "playing") action = "pause";
            else if (_speakState == "paused") action = "resume";
            else action = "play";

            _stopSilent = false;
            PostSpeak(action);
            if (action == "play")
                StatusRight.Text = "开始朗读，语速 " + App.Settings.ReadRate.ToString("0.0") + "×";
        }

        /// <summary>
        /// 停朗读。quiet = true 用在换文档、退出这种「顺带停一下」的地方，
        /// 不然状态栏会莫名其妙跳一句「朗读结束」。
        /// </summary>
        private void StopSpeak(bool quiet = false)
        {
            bool wasActive = _speakState != "stopped";
            _speakState = "stopped";
            UpdateSpeakButton();

            // 本来就没在读：不发指令，也别留「静默」标记 —— 否则会吃掉下一次
            // 正常读完时那句「朗读结束」。
            if (!wasActive || !_webReady)
            {
                _stopSilent = false;
                return;
            }

            _stopSilent = quiet;
            PostSpeak("stop");
        }

        private void PostSpeak(string action)
        {
            if (!_webReady) return;
            try
            {
                var payload = new SpeakPayload
                {
                    action = action,
                    rate = App.Settings.ReadRate
                };
                string json = JsonSerializer.Serialize(new SpeakMessage { kind = "speak", payload = payload });
                _web.PostJson(json);
            }
            catch (Exception ex)
            {
                Log.Error("朗读指令发送失败", ex);
            }
        }

        private void UpdateSpeakButton()
        {
            // 朗读按钮已经收进「工具」菜单，状态栏只保留提示；菜单项本身跟着三态改文案。
            if (SpeakMenuItem != null)
            {
                switch (_speakState)
                {
                    case "playing":
                        SpeakMenuItem.Header = "暂停朗读";
                        SpeakMenuItem.ToolTip = "暂停当前朗读 (Ctrl+Shift+R)";
                        break;
                    case "paused":
                        SpeakMenuItem.Header = "继续朗读";
                        SpeakMenuItem.ToolTip = "从暂停处继续 (Ctrl+Shift+R)";
                        break;
                    default:
                        SpeakMenuItem.Header = "朗读";
                        SpeakMenuItem.ToolTip = "从当前位置朗读全文 (Ctrl+Shift+R)";
                        break;
                }
            }

            // 暂停得明确写「已暂停」。以前这里只有「● 朗读中」一种文案，
            // 暂停后状态栏还挂着这四个字，看起来就像没停下来。
            if (SpeakHint == null) return;

            switch (_speakState)
            {
                case "playing":
                    SpeakHint.Text = "● 朗读中";
                    SpeakHint.SetResourceReference(TextBlock.ForegroundProperty, "ThemeAccent");
                    SpeakHint.Visibility = Visibility.Visible;
                    break;
                case "paused":
                    SpeakHint.Text = "已暂停";
                    SpeakHint.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextMuted");
                    SpeakHint.Visibility = Visibility.Visible;
                    break;
                default:
                    SpeakHint.Visibility = Visibility.Collapsed;
                    break;
            }
        }

        private sealed class SpeakMessage
        {
            public string kind { get; set; }
            public SpeakPayload payload { get; set; }
        }

        private sealed class SpeakPayload
        {
            public string action { get; set; }
            public double rate { get; set; }
        }

        // ───────────────────────── 导出长图 ─────────────────────────

        private async void ExportPng_Click(object sender, RoutedEventArgs e)
        {
            if (!_webReady || _web.Core == null)
            {
                AppDialog.Warn(this, "页面还没准备好，暂时导不出长图。", "导出长图");
                return;
            }
            if (string.IsNullOrEmpty(_currentPath)) return;

            var layout = new PngExportDialog(this);
            if (layout.ShowDialog() != true) return;
            bool mobile = layout.Mobile;

            var dialog = new Microsoft.Win32.SaveFileDialog
            {
                Title = mobile ? "导出长图（手机版式）" : "导出长图（桌面版式）",
                Filter = "PNG 图片|*.png",
                FileName = Path.GetFileNameWithoutExtension(_currentPath) + (mobile ? "-手机长图" : string.Empty) + ".png",
                InitialDirectory = Directory.Exists(App.Settings.LastDir) ? App.Settings.LastDir : null
            };
            if (dialog.ShowDialog(this) != true) return;

            StatusRight.Text = mobile ? "正在生成手机版式长图…" : "正在生成长图…";
            bool ok = await ExportPngAsync(dialog.FileName, mobile, msg => StatusRight.Text = msg);
            if (ok)
            {
                StatusRight.Text = "已导出长图" + (mobile ? "（手机版式）" : string.Empty) + "：" + Path.GetFileName(dialog.FileName);
                ShowToast("已导出长图" + (mobile ? "（手机版式 · 2x）" : string.Empty), Path.GetFileName(dialog.FileName), dialog.FileName);
            }
            else
            {
                StatusRight.Text = string.Empty;
                AppDialog.Error(this, "生成失败，可能是页面还在加载或截图被中断。可以等页面稳定后再试一次。", "导出长图");
            }
        }

        /// <summary>
        /// 整页 PNG。WebView2 的 CapturePreviewAsync 只能截可视区域，
        /// 所以走 DevTools 协议的 Page.captureScreenshot + captureBeyondViewport。
        /// 超长文档按 PngExportPlan 分片截取后在 C# 侧拼接成一张高清长图；
        /// mobile = true 时临时挂 capturing-mobile 走 420px 窄栏 + 2x 高清。
        /// </summary>
        private async Task<bool> ExportPngAsync(string path, bool mobile = false, Action<string> progress = null)
        {
            if (!_webReady || _web.Core == null) return false;

            try
            {
                await EnsureDiagramsReadyAsync();
                await WaitForImagesAsync();
                // 记下当前滚动位置：切换 capturing / 手机版式会改变布局高度，导出结束后要还原阅读位置
                await _web.ExecuteScriptAsync("window.__mdviewerExportScrollY = window.scrollY || 0");
                if (mobile)
                    await _web.ExecuteScriptAsync("document.body.classList.add('capturing','capturing-mobile')");
                else
                    await _web.ExecuteScriptAsync("document.body.classList.add('capturing')");

                // 等两帧，确保 capturing / capturing-mobile 的布局与样式已经生效
                try
                {
                    await _web.ExecuteScriptAsync(
                        "new Promise(function (resolve) {"
                        + "if (typeof requestAnimationFrame !== 'function') { resolve('ok'); return; }"
                        + "requestAnimationFrame(function () { requestAnimationFrame(function () { resolve('ok'); }); });"
                        + "})");
                }
                catch (Exception) { }

                double width = 1200, height = 900, originX = 0;
                if (mobile)
                {
                    string rectRaw = await _web.ExecuteScriptAsync(
                        "(function () { var b = document.body; var r = b.getBoundingClientRect();"
                        + "return JSON.stringify({ x: Math.round(r.left + (window.scrollX || 0)),"
                        + "width: Math.ceil(r.width),"
                        + "height: Math.max(Math.ceil(b.scrollHeight), Math.ceil(r.height)) }); })()");
                    if (!string.IsNullOrEmpty(rectRaw) && rectRaw != "\"\"")
                    {
                        string inner = JsonSerializer.Deserialize<string>(rectRaw);
                        if (!string.IsNullOrWhiteSpace(inner))
                        {
                            using (JsonDocument rectDoc = JsonDocument.Parse(inner))
                            {
                                JsonElement rect = rectDoc.RootElement;
                                if (rect.TryGetProperty("x", out var rx)) originX = rx.GetDouble();
                                if (rect.TryGetProperty("width", out var rw)) width = rw.GetDouble();
                                if (rect.TryGetProperty("height", out var rh)) height = rh.GetDouble();
                            }
                        }
                    }
                }
                else
                {
                    string metricsJson = await _web.Core.CallDevToolsProtocolMethodAsync(
                        "Page.getLayoutMetrics", "{}");
                    using (JsonDocument doc = JsonDocument.Parse(metricsJson))
                    {
                        JsonElement root = doc.RootElement;
                        JsonElement size;
                        if (root.TryGetProperty("cssContentSize", out size) || root.TryGetProperty("contentSize", out size))
                        {
                            if (size.TryGetProperty("width", out var w)) width = w.GetDouble();
                            if (size.TryGetProperty("height", out var h)) height = h.GetDouble();
                        }
                    }
                }

                PngExportPlan plan = PngExportPlan.Compute(width, height, mobile);

                if (!plan.Sliced)
                {
                    byte[] bytes = await CapturePngSliceAsync(originX, 0, plan.Width, plan.Height, plan.Scale);
                    if (bytes == null) return false;
                    File.WriteAllBytes(path, bytes);
                    return true;
                }

                // 超长文档：按 Y 轴分片截图，逐片释放缓冲，再拼成一张完整长图
                var slices = new List<byte[]>(plan.Slices.Count);
                int total = plan.Slices.Count;
                for (int i = 0; i < total; i++)
                {
                    PngExportSlice slice = plan.Slices[i];
                    if (progress != null)
                    {
                        progress(string.Format(System.Globalization.CultureInfo.InvariantCulture,
                            "正在生成长图…（{0}/{1}）", i + 1, total));
                    }
                    byte[] bytes = await CapturePngSliceAsync(originX, slice.Y, plan.Width, slice.Height, plan.Scale);
                    if (bytes == null) return false;
                    slices.Add(bytes);
                    await Task.Yield();
                }

                byte[] stitched = StitchPngSlices(slices, plan);
                if (stitched == null) return false;
                File.WriteAllBytes(path, stitched);
                return true;
            }
            catch (Exception ex)
            {
                Log.Error("导出 PNG 失败", ex);
                return false;
            }
            finally
            {
                try
                {
                    if (_webReady)
                        await _web.ExecuteScriptAsync(
                            "document.body.classList.remove('capturing','capturing-mobile');"
                            + "if (typeof window.__mdviewerExportScrollY === 'number') {"
                            + "var __y = window.__mdviewerExportScrollY; window.__mdviewerExportScrollY = null;"
                            + "if (Math.abs((window.scrollY || 0) - __y) > 1) window.scrollTo(0, __y); }");
                }
                catch (Exception)
                {
                    // 收尾失败无所谓
                }
            }
        }

        /// <summary>截取单个区域（CSS 像素坐标）并返回 PNG 字节；失败返回 null。</summary>
        private async Task<byte[]> CapturePngSliceAsync(double x, double y, double width, double height, double scale)
        {
            string clip = string.Format(
                System.Globalization.CultureInfo.InvariantCulture,
                "{{\"x\":{0:0.##},\"y\":{1:0.##},\"width\":{2:0.##},\"height\":{3:0.##},\"scale\":{4:0.######}}}",
                x, y, width, height, scale);

            string args = "{\"format\":\"png\",\"captureBeyondViewport\":true,\"fromSurface\":true,\"clip\":" + clip + "}";
            string result = await _web.Core.CallDevToolsProtocolMethodAsync(
                "Page.captureScreenshot", args);

            string base64 = null;
            using (JsonDocument doc = JsonDocument.Parse(result))
            {
                JsonElement data;
                if (doc.RootElement.TryGetProperty("data", out data)) base64 = data.GetString();
            }
            if (string.IsNullOrEmpty(base64)) return null;
            return Convert.FromBase64String(base64);
        }

        /// <summary>把按 Y 轴分片截到的 PNG 拼成一张完整长图（WPF 解码 → DrawingVisual 绘制 → PNG 编码）。</summary>
        private static byte[] StitchPngSlices(IList<byte[]> slices, PngExportPlan plan)
        {
            if (slices == null || slices.Count == 0 || plan == null) return null;
            int pixelWidth = plan.PixelWidth;
            int pixelHeight = plan.PixelHeight;
            if (pixelWidth <= 0 || pixelHeight <= 0) return null;

            var images = new List<BitmapSource>(slices.Count);
            foreach (byte[] bytes in slices)
            {
                using (var stream = new MemoryStream(bytes))
                {
                    BitmapDecoder decoder = BitmapDecoder.Create(stream,
                        BitmapCreateOptions.PreservePixelFormat, BitmapCacheOption.OnLoad);
                    images.Add(decoder.Frames[0]);
                }
            }

            var visual = new DrawingVisual();
            using (DrawingContext dc = visual.RenderOpen())
            {
                for (int i = 0; i < images.Count && i < plan.Slices.Count; i++)
                {
                    PngExportSlice slice = plan.Slices[i];
                    int top = (int)Math.Round(slice.Y * plan.Scale);
                    int bottom = (int)Math.Round((slice.Y + slice.Height) * plan.Scale);
                    dc.DrawImage(images[i], new Rect(0, top, pixelWidth, Math.Max(1, bottom - top)));
                }
            }

            var bitmap = new RenderTargetBitmap(pixelWidth, pixelHeight, 96, 96, PixelFormats.Pbgra32);
            bitmap.Render(visual);
            var encoder = new PngBitmapEncoder();
            encoder.Frames.Add(BitmapFrame.Create(bitmap));
            using (var output = new MemoryStream())
            {
                encoder.Save(output);
                return output.ToArray();
            }
        }

        // ───────────────────────── 金句卡片 PNG ─────────────────────────

        /// <summary>阅读态划词后生成金句卡片 PNG（750px 宽卡片 · 2x 高清，沿用当前主题配色）。</summary>
        private async Task ExportQuoteCardAsync()
        {
            if (!_webReady || !_web.IsReady || !_session.HasDocument)
            {
                StatusRight.Text = "先打开一篇文档再生成金句卡片";
                return;
            }
            if (_currentMode != ModeRead)
            {
                StatusRight.Text = "切到阅读模式并选中一段文字后再生成金句卡片";
                return;
            }

            string selectedText = null;
            try
            {
                string raw = await _web.ExecuteScriptAsync(
                    "window.__mdviewer && window.__mdviewer.getSelectionContext ? window.__mdviewer.getSelectionContext() : ''");
                if (!string.IsNullOrEmpty(raw) && raw != "\"\"" && raw != "null")
                {
                    string inner = JsonSerializer.Deserialize<string>(raw);
                    if (!string.IsNullOrWhiteSpace(inner))
                    {
                        using (JsonDocument doc = JsonDocument.Parse(inner))
                        {
                            if (doc.RootElement.TryGetProperty("text", out var t)) selectedText = t.GetString();
                        }
                    }
                }
            }
            catch (Exception ex)
            {
                Log.Error("读取选区失败", ex);
            }

            if (string.IsNullOrWhiteSpace(selectedText))
            {
                AppDialog.Info(this, "请先在正文里选中一段文字，再生成金句卡片。", "生成金句卡片");
                return;
            }

            var dialog = new Microsoft.Win32.SaveFileDialog
            {
                Title = "生成金句卡片",
                Filter = "PNG 图片|*.png",
                FileName = (string.IsNullOrEmpty(_currentPath) ? "quote-card" : Path.GetFileNameWithoutExtension(_currentPath) + "-金句卡片") + ".png",
                InitialDirectory = Directory.Exists(App.Settings.LastDir) ? App.Settings.LastDir : null
            };
            if (dialog.ShowDialog(this) != true) return;

            string title = string.IsNullOrEmpty(_currentPath) ? string.Empty : Path.GetFileNameWithoutExtension(_currentPath);
            try
            {
                await _web.ExecuteScriptAsync("window.__mdviewerQuoteScrollY = window.scrollY || 0");
                string rectRaw = await _web.ExecuteScriptAsync(
                    "window.__mdviewer && window.__mdviewer.buildQuoteCard ? window.__mdviewer.buildQuoteCard("
                    + JsonSerializer.Serialize(selectedText) + ", " + JsonSerializer.Serialize(title) + ") : ''");
                string rectInner = null;
                if (!string.IsNullOrEmpty(rectRaw) && rectRaw != "\"\"" && rectRaw != "null")
                    rectInner = JsonSerializer.Deserialize<string>(rectRaw);
                if (string.IsNullOrWhiteSpace(rectInner))
                {
                    AppDialog.Error(this, "金句卡片生成失败：页面没有返回卡片区域。", "生成金句卡片");
                    return;
                }

                double x = 0, y = 0, w = 750, h = 400;
                using (JsonDocument rectDoc = JsonDocument.Parse(rectInner))
                {
                    JsonElement rect = rectDoc.RootElement;
                    if (rect.TryGetProperty("x", out var rx)) x = rx.GetDouble();
                    if (rect.TryGetProperty("y", out var ry)) y = ry.GetDouble();
                    if (rect.TryGetProperty("width", out var rw)) w = rw.GetDouble();
                    if (rect.TryGetProperty("height", out var rh)) h = rh.GetDouble();
                }

                byte[] bytes = await CapturePngSliceAsync(x, y, w, h, 2.0);
                if (bytes == null)
                {
                    AppDialog.Error(this, "金句卡片截图失败，请稍后再试。", "生成金句卡片");
                    return;
                }
                File.WriteAllBytes(dialog.FileName, bytes);
                StatusRight.Text = "已生成金句卡片：" + Path.GetFileName(dialog.FileName);
                ShowToast("已生成金句卡片（2x 高清）", Path.GetFileName(dialog.FileName), dialog.FileName);
            }
            catch (Exception ex)
            {
                Log.Error("生成金句卡片失败", ex);
                AppDialog.Error(this, "生成金句卡片失败：" + ex.Message, "出错了");
            }
            finally
            {
                try
                {
                    if (_webReady)
                        await _web.ExecuteScriptAsync(
                            "if (window.__mdviewer && window.__mdviewer.removeQuoteCard) window.__mdviewer.removeQuoteCard();"
                            + "if (typeof window.__mdviewerQuoteScrollY === 'number') {"
                            + "var __qy = window.__mdviewerQuoteScrollY; window.__mdviewerQuoteScrollY = null;"
                            + "if (Math.abs((window.scrollY || 0) - __qy) > 1) window.scrollTo(0, __qy); }");
                }
                catch (Exception) { }
            }
        }
    }
}
