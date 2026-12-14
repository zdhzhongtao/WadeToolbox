using System;
using System.IO;
using System.Reflection;
using System.Threading;
using Xunit;

namespace MdViewer.UiTests
{
    public class ResourceDictionaryTests
    {
        [Fact]
        public void 主窗口与Styles资源能在STA线程加载()
        {
            Exception failure = null;
            bool loaded = false;
            bool hasPrimary = false;
            bool hasStatusIcon = false;
            bool hasThemedControls = false;

            var thread = new Thread(() =>
            {
                try
                {
                    // 只创建一个 App：WPF 一个进程只能有一个 Application。
                    var app = new MdViewer.App();
                    app.InitializeComponent();

                    hasPrimary = app.TryFindResource("PrimaryButton") != null
                        && app.TryFindResource("DangerButton") != null
                        && app.TryFindResource("DangerGhostButton") != null;
                    hasStatusIcon = app.TryFindResource("StatusIconToggle") != null
                        && app.TryFindResource("FlatIconButton") != null
                        && app.TryFindResource("SearchTextBox") != null
                        && app.TryFindResource("StatusLinkButton") != null;
                    hasThemedControls = app.TryFindResource(typeof(System.Windows.Controls.ComboBox)) != null
                        && app.TryFindResource(typeof(System.Windows.Controls.ComboBoxItem)) != null
                        && app.TryFindResource(typeof(System.Windows.Controls.CheckBox)) != null
                        && app.TryFindResource(typeof(System.Windows.Controls.RadioButton)) != null;

                    var window = new MdViewer.MainWindow(null);
                    loaded = window.FindName("StatusPath") != null
                        && window.FindName("TocToggle") != null
                        && window.FindName("SaveButton") != null
                        && window.FindName("DiscardButton") != null
                        && window.FindName("ModeStatusButton") != null
                        && window.FindName("FolderSearchBox") != null
                        && window.FindName("FolderSearchList") != null
                        && window.FindName("WindowOuterBorder") != null
                        && window.FindName("InsertTocMenuItem") != null
                        && window.FindName("FocusReadingMenuItem") != null
                        && window.FindName("ThemeQuickButton") != null
                        && window.FindName("SpeakStatusButton") != null
                        && window.FindName("TemplateMenu") is System.Windows.Controls.MenuItem templateMenu
                        && templateMenu.Items.Count >= 5;
                    window.Close();
                    app.Shutdown();
                }
                catch (Exception ex)
                {
                    failure = ex;
                }
            });

            thread.SetApartmentState(ApartmentState.STA);
            thread.Start();
            Assert.True(thread.Join(TimeSpan.FromSeconds(30)), "MainWindow XAML 实例化超时");
            if (failure != null) throw new Xunit.Sdk.XunitException("MainWindow XAML 加载失败：" + failure);
            Assert.True(hasPrimary, "缺少 PrimaryButton 样式");
            Assert.True(hasStatusIcon, "缺少 StatusIconToggle 样式");
            Assert.True(hasThemedControls, "缺少深色/浅色 ComboBox/CheckBox/RadioButton 样式");
            Assert.True(loaded, "MainWindow 缺少状态栏 / 目录 / 保存 / 全文检索控件");
        }

        [Fact]
        public void 主题资源键覆盖界面用到的壳色()
        {
            var theme = MdViewer.Core.MarkdownThemes.DefaultLight;
            var map = MdViewer.Core.Theme.ForMarkdownTheme(theme).ToResourceMap();

            Assert.Contains("ThemeWindowBg", map.Keys);
            Assert.Contains("ThemeTextPrimary", map.Keys);
            Assert.Contains("ThemeButtonAccent", map.Keys);
            Assert.Contains("ThemeButtonOn", map.Keys);
            Assert.Equal("#FFFFFF", map["ThemeButtonOn"]);
        }

        [Fact]
        public void 工具箱gzip资源能释放成完整HTML()
        {
            MethodInfo method = typeof(MdViewer.MainWindow).GetMethod(
                "EnsureToolboxFile", BindingFlags.NonPublic | BindingFlags.Static);
            Assert.NotNull(method);

            string path = (string)method.Invoke(null, null);
            Assert.False(string.IsNullOrEmpty(path));
            Assert.True(File.Exists(path), "工具箱没有释放到磁盘");
            string html = File.ReadAllText(path).TrimStart();
            Assert.True(html.StartsWith("<!doctype html", StringComparison.OrdinalIgnoreCase),
                "释放出来的工具箱不是完整 HTML");
        }
    }
}
