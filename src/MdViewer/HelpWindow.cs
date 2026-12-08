using System;
using System.Diagnostics;
using System.IO;
using System.Windows;
using System.Windows.Media;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.Wpf;

namespace MdViewer
{
    /// <summary>
    /// 软件内帮助窗口：用 WebView2 渲染随程序发布的 help.html，不跳外部浏览器。
    /// 和主窗口共用 WebView2 运行时，但用独立用户数据目录，避免争抢锁。
    /// </summary>
    public sealed class HelpWindow : Window
    {
        private readonly string _htmlPath;
        private readonly WebView2 _view;

        public HelpWindow(string htmlPath)
        {
            _htmlPath = htmlPath;

            Title = "Markdown 阅读器 · 使用文档";
            Width = 980;
            Height = 720;
            MinWidth = 640;
            MinHeight = 420;
            WindowStartupLocation = WindowStartupLocation.CenterOwner;
            ShowInTaskbar = false;
            SetResourceReference(BackgroundProperty, "ThemeWindowBg");

            _view = new WebView2
            {
                HorizontalAlignment = HorizontalAlignment.Stretch,
                VerticalAlignment = VerticalAlignment.Stretch
            };
            Content = _view;

            SourceInitialized += (s, e) => DwmHelper.ApplyDarkTitleBar(this, App.IsDarkTheme);
            Loaded += HelpWindow_Loaded;
            Closed += (s, e) =>
            {
                try { _view.Dispose(); } catch (Exception) { }
            };
        }

        private async void HelpWindow_Loaded(object sender, RoutedEventArgs e)
        {
            try
            {
                string dataDir = Path.Combine(App.WebViewDataDir, "help");
                Directory.CreateDirectory(dataDir);
                CoreWebView2Environment environment =
                    await CoreWebView2Environment.CreateAsync(null, dataDir);
                await _view.EnsureCoreWebView2Async(environment);

                CoreWebView2 core = _view.CoreWebView2;
                if (core == null) return;

                core.Settings.AreDevToolsEnabled = false;
                core.Settings.AreDefaultContextMenusEnabled = false;
                core.Settings.IsStatusBarEnabled = false;
                core.Settings.AreBrowserAcceleratorKeysEnabled = true;
                try
                {
                    core.Profile.PreferredColorScheme = App.IsDarkTheme
                        ? CoreWebView2PreferredColorScheme.Dark
                        : CoreWebView2PreferredColorScheme.Light;
                }
                catch (Exception) { /* 旧运行时没有这个属性 */ }

                core.NavigationCompleted += async (s, args) =>
                {
                    try
                    {
                        string mode = App.IsDarkTheme ? "dark" : "light";
                        await core.ExecuteScriptAsync("document.documentElement.setAttribute('data-mode','" + mode + "');");
                    }
                    catch (Exception) { }
                };

                // 帮助页只允许本地文件；外链交给默认浏览器，别在帮助窗口里导航走。
                core.NavigationStarting += (s, args) =>
                {
                    if (args.Uri == null) return;
                    if (args.Uri.StartsWith("about:", StringComparison.OrdinalIgnoreCase)) return;
                    if (!args.Uri.StartsWith("file:", StringComparison.OrdinalIgnoreCase))
                    {
                        args.Cancel = true;
                        try
                        {
                            Process.Start(new ProcessStartInfo(args.Uri) { UseShellExecute = true });
                        }
                        catch (Exception ex) { Log.Error("打开帮助外链失败", ex); }
                    }
                };

                core.Navigate(new Uri(_htmlPath).AbsoluteUri);
            }
            catch (Exception ex)
            {
                Log.Error("帮助窗口 WebView2 初始化失败", ex);
                MessageBox.Show(this,
                    "帮助页加载失败：" + ex.Message + "\n\n可以先用浏览器打开：\n" + _htmlPath,
                    "使用文档");
                try
                {
                    Process.Start(new ProcessStartInfo(_htmlPath) { UseShellExecute = true });
                }
                catch (Exception) { }
                Close();
            }
        }
    }
}
