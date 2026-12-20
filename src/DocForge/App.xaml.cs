using System;
using System.IO;
using System.Windows;
using System.Windows.Media;
using DocForge.Core.Config;

namespace DocForge
{
    public partial class App : Application
    {
        private readonly string _initialPath;

        public App() : this(null)
        {
        }

        public App(string initialPath)
        {
            _initialPath = initialPath;
        }

        public static AppSettings Settings { get; private set; } = new AppSettings();
        public static CustomRulesConfig CustomRules { get; set; } = new CustomRulesConfig();

        protected override void OnStartup(StartupEventArgs e)
        {
            try
            {
                DocForgePaths.EnsureRuntimeDirectories();
            }
            catch (Exception ex)
            {
                MessageBox.Show("无法创建运行数据目录：" + DocForgePaths.AppDataDir + "\n" + ex.Message,
                    "DocForge 启动失败", MessageBoxButton.OK, MessageBoxImage.Error);
                Shutdown(1);
                return;
            }

            AuditLog.Init(DocForgePaths.AppDataDir);
            AtomicFile.ErrorHandler = (where, ex) => AuditLog.Error(where, ex);

            Settings = SettingsStore.Load(DocForgePaths.AppDataDir);
            if (string.IsNullOrWhiteSpace(Settings.DefaultOutputDir))
                Settings.DefaultOutputDir = DocForgePaths.DefaultOutputDir;

            CustomRules = ProfileStore.Load(DocForgePaths.AppDataDir);
            ApplyTheme(Theme.Get(Settings.Theme));

            try
            {
                if (!File.Exists(SettingsStore.PathIn(DocForgePaths.AppDataDir)))
                    SettingsStore.Save(DocForgePaths.AppDataDir, Settings);
            }
            catch (Exception ex)
            {
                AuditLog.Error("写入默认设置失败", ex);
            }

            DispatcherUnhandledException += (s, args) =>
            {
                AuditLog.Error("未捕获的界面异常", args.Exception);
                MessageBox.Show("发生未预期错误：" + args.Exception.Message, "DocForge",
                    MessageBoxButton.OK, MessageBoxImage.Error);
                args.Handled = true;
            };

            base.OnStartup(e);

            var window = new MainWindow(_initialPath);
            MainWindow = window;
            window.Show();
        }

        public static void ApplyTheme(Theme theme)
        {
            if (theme == null || Current == null) return;
            foreach (var kv in theme.ToResourceMap())
            {
                var brush = new SolidColorBrush(ParseColor(kv.Value));
                brush.Freeze();
                Current.Resources[kv.Key] = brush;
            }
        }

        public static void SaveSettings()
        {
            try
            {
                SettingsStore.Save(DocForgePaths.AppDataDir, Settings);
            }
            catch (Exception ex)
            {
                AuditLog.Error("保存设置失败", ex);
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
    }
}
