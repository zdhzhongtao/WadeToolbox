using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Windows;
using System.Windows.Media;
using EdgeIconFusion.Core;

namespace EdgeIconFusion
{
    public partial class App : Application
    {
        [DllImport("kernel32.dll")]
        private static extern bool AttachConsole(int dwProcessId);

        [DllImport("dwmapi.dll")]
        private static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int attrValue, int attrSize);

        private const int AttachParentProcess = -1;
        private const int DwmwaUseImmersiveDarkMode = 20;
        private const int DwmwaUseImmersiveDarkModeBefore20H1 = 19;

        public static IconFusionSettings Settings { get; private set; } = new IconFusionSettings();
        public static CommandLineOptions StartupOptions { get; private set; } = new CommandLineOptions();

        protected override void OnStartup(StartupEventArgs e)
        {
            base.OnStartup(e);

            string dataDir = IconFusionPaths.ResolveDataDir();
            try
            {
                Directory.CreateDirectory(dataDir);
            }
            catch (Exception ex)
            {
                TriggerSafe(1, "无法创建数据目录：" + dataDir + "\n" + ex.Message);
                Shutdown(1);
                return;
            }

            IconFusionLog.Init(dataDir);
            Settings = IconFusionSettingsStore.Load(dataDir);
            ApplyTheme(Theme.Get(Settings.Theme));

            CommandLineOptions options = CommandLineOptions.Parse(e.Args);
            StartupOptions = options;

            if (options.Help)
            {
                WriteCliResult(0, CommandLineOptions.HelpText);
                Shutdown(0);
                return;
            }

            if (options.IsHeadless || options.ListProfiles)
            {
                CliRunResult result = CliRunner.Run(options);
                WriteCliResult(result.ExitCode, result.Message);
                IconFusionLog.Info($"CLI 退出码={result.ExitCode} {result.Message.Replace("\r", " ").Replace("\n", " | ")}");
                Shutdown(result.ExitCode);
                return;
            }

            try
            {
                if (!File.Exists(Path.Combine(dataDir, "settings.json")))
                    IconFusionSettingsStore.Save(Settings, dataDir);
            }
            catch (Exception ex)
            {
                IconFusionLog.Error("写入默认设置失败", ex);
            }

            DispatcherUnhandledException += (s, args) =>
            {
                IconFusionLog.Error("未捕获的界面异常", args.Exception);
                MessageBox.Show("发生未预期错误：" + args.Exception.Message, "Edge 图标融合",
                    MessageBoxButton.OK, MessageBoxImage.Error);
                args.Handled = true;
            };

            var window = new MainWindow();
            MainWindow = window;
            window.Show();
        }

        private static void WriteCliResult(int exitCode, string message)
        {
            string text = message ?? string.Empty;
            try
            {
                string dataDir = IconFusionPaths.ResolveDataDir();
                Directory.CreateDirectory(dataDir);
                File.WriteAllText(IconFusionPaths.CliResultPath,
                    "exitCode=" + exitCode + Environment.NewLine + text + Environment.NewLine,
                    new UTF8Encoding(true));
            }
            catch { }

            try
            {
                if (AttachConsole(AttachParentProcess))
                {
                    if (exitCode == 0 && !string.IsNullOrEmpty(text))
                    {
                        Console.Out.WriteLine(text);
                        Console.Out.Flush();
                    }
                    else if (exitCode != 0 && !string.IsNullOrEmpty(text))
                    {
                        Console.Error.WriteLine(text);
                        Console.Error.Flush();
                    }
                }
            }
            catch { }
        }

        public static void ApplyTheme(Theme theme)
        {
            if (theme == null) return;
            foreach (var kv in theme.ToResourceMap())
            {
                var brush = new SolidColorBrush(ParseColor(kv.Value));
                brush.Freeze();
                Current.Resources[kv.Key] = brush;
            }

            bool dark = string.Equals(theme.Name, "dark", StringComparison.OrdinalIgnoreCase);
            Current.Resources["ThemeCheckerBrush"] = CreateCheckerBrush(dark);

            foreach (Window w in Current.Windows)
            {
                ApplyWindowDarkTitleBar(w, dark);
            }
        }

        public static void ApplyWindowDarkTitleBar(Window window, bool dark)
        {
            if (window == null) return;
            try
            {
                var helper = new System.Windows.Interop.WindowInteropHelper(window);
                IntPtr hwnd = helper.Handle;
                if (hwnd == IntPtr.Zero) return;
                int value = dark ? 1 : 0;
                if (DwmSetWindowAttribute(hwnd, DwmwaUseImmersiveDarkMode, ref value, sizeof(int)) != 0)
                {
                    DwmSetWindowAttribute(hwnd, DwmwaUseImmersiveDarkModeBefore20H1, ref value, sizeof(int));
                }
            }
            catch { }
        }

        private static DrawingBrush CreateCheckerBrush(bool dark)
        {
            var c1 = dark ? Color.FromRgb(0x1E, 0x29, 0x3B) : Color.FromRgb(0xFF, 0xFF, 0xFF);
            var c2 = dark ? Color.FromRgb(0x28, 0x35, 0x4A) : Color.FromRgb(0xE8, 0xEE, 0xF5);
            var b1 = new SolidColorBrush(c1);
            var b2 = new SolidColorBrush(c2);
            b1.Freeze();
            b2.Freeze();

            var group = new DrawingGroup();
            group.Children.Add(new GeometryDrawing(b1, null, new RectangleGeometry(new Rect(0, 0, 16, 16))));
            var darkSquares = new GeometryGroup();
            darkSquares.Children.Add(new RectangleGeometry(new Rect(0, 0, 8, 8)));
            darkSquares.Children.Add(new RectangleGeometry(new Rect(8, 8, 8, 8)));
            darkSquares.Freeze();
            group.Children.Add(new GeometryDrawing(b2, null, darkSquares));
            group.Freeze();

            var brush = new DrawingBrush(group)
            {
                Viewport = new Rect(0, 0, 16, 16),
                ViewportUnits = BrushMappingMode.Absolute,
                TileMode = TileMode.Tile
            };
            brush.Freeze();
            return brush;
        }

        public static bool SaveSettings()
        {
            try
            {
                IconFusionSettingsStore.Save(Settings);
                return true;
            }
            catch (Exception ex)
            {
                IconFusionLog.Error("保存设置失败", ex);
                return false;
            }
        }

        private static Color ParseColor(string text)
        {
            try
            {
                object c = ColorConverter.ConvertFromString(text);
                if (c is Color color) return color;
            }
            catch { }
            return Colors.Transparent;
        }

        private static void TriggerSafe(int exitCode, string message)
        {
            try { MessageBox.Show(message, "Edge 图标融合", MessageBoxButton.OK, MessageBoxImage.Error); } catch { }
            try { Environment.ExitCode = exitCode; } catch { }
        }
    }
}
