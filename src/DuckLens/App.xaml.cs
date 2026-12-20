using System;
using System.IO;
using System.Threading;
using System.Windows;
using System.Windows.Media;
using DuckLens.Core;
using DuckLens.Core.Engine;
using DuckLens.Core.Persistence;

namespace DuckLens
{
    public partial class App : Application
    {
        public static readonly string DataDir = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData),
            "WadeToolbox", "DuckLens");

        public static readonly string TempDir = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            "WadeToolbox", "DuckLens", "temp");

        public static AppSettings Settings { get; private set; } = new AppSettings();
        public static HistoryStore History { get; private set; }
        public static SnippetStore Snippets { get; private set; }

        private Mutex _instanceMutex;
        private bool _ownsInstanceMutex;

        protected override void OnStartup(StartupEventArgs e)
        {
            // 命令行批跑模式（--sql/--input/--out/--help）不创建窗口、不占 GUI 单实例互斥体；
            // 使用独立临时子目录，避免与 GUI 实例的转码/溢出文件互相清理
            if (BatchRunner.IsBatchInvocation(e.Args))
            {
                string batchTemp = Path.Combine(TempDir, "batch-" + Environment.ProcessId);
                int code;
                try
                {
                    code = BatchCli.Run(e.Args, batchTemp, DataDir);
                }
                finally
                {
                    try { if (Directory.Exists(batchTemp)) Directory.Delete(batchTemp, true); } catch { }
                }
                base.OnStartup(e);
                Shutdown(code);
                return;
            }

            // 单实例保护：两个实例会争用同一 TempDir 的转码/溢出/导出临时文件，且会话互不可见
            try
            {
                _instanceMutex = new Mutex(true, "Local\\WadeToolbox-DuckLens", out bool createdNew);
                if (!createdNew)
                {
                    _instanceMutex.Dispose();
                    _instanceMutex = null;
                    MessageBox.Show("DuckLens 已在运行，请切换到已打开的窗口。", "DuckLens", MessageBoxButton.OK, MessageBoxImage.Information);
                    Shutdown(0);
                    return;
                }
                _ownsInstanceMutex = true;
            }
            catch (Exception ex)
            {
                Log.Error("创建单实例互斥体失败", ex);
            }

            try
            {
                Directory.CreateDirectory(DataDir);
                Directory.CreateDirectory(TempDir);
                DuckSession.CleanTempDirectory(TempDir, includeStaleRelays: true);
            }
            catch (Exception ex)
            {
                MessageBox.Show("无法初始化数据目录：" + DataDir + "\n" + ex.Message, "启动失败");
                Shutdown(1);
                return;
            }

            Log.Init(DataDir);
            AtomicFile.ErrorHandler = (where, ex) => Log.Error(where, ex);

            Settings = SettingsStore.Load(DataDir);
            History = new HistoryStore(DataDir);
            Snippets = new SnippetStore(DataDir);
            ApplyTheme(Theme.Get(Settings.Theme));

            try
            {
                if (!File.Exists(SettingsStore.PathIn(DataDir)))
                    SettingsStore.Save(DataDir, Settings);
            }
            catch (Exception ex) { Log.Error("写入默认设置失败", ex); }

            AppDomain.CurrentDomain.UnhandledException += (s, args) =>
            {
                Log.Error("未处理异常", args.ExceptionObject as Exception);
            };
            DispatcherUnhandledException += (s, args) =>
            {
                Log.Error("UI 线程未处理异常", args.Exception);
                MessageBox.Show("发生意外错误：" + args.Exception.Message, "DuckLens", MessageBoxButton.OK, MessageBoxImage.Error);
                args.Handled = true;
            };

            base.OnStartup(e);

            var window = new MainWindow(e.Args);
            MainWindow = window;
            window.Show();
        }

        protected override void OnExit(ExitEventArgs e)
        {
            // 仅拥有单实例互斥体的 GUI 实例才做全局临时目录清理，避免第二实例/批跑误删其它实例的临时文件
            if (_ownsInstanceMutex)
            {
                try { DuckSession.CleanTempDirectory(TempDir, includeStaleRelays: true); } catch { }
            }
            try
            {
                if (_instanceMutex != null)
                {
                    if (_ownsInstanceMutex) _instanceMutex.ReleaseMutex();
                    _instanceMutex.Dispose();
                    _instanceMutex = null;
                    _ownsInstanceMutex = false;
                }
            }
            catch { }
            base.OnExit(e);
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
        }

        public static void SaveSettings()
        {
            try { SettingsStore.Save(DataDir, Settings); }
            catch (Exception ex) { Log.Error("保存设置失败", ex); }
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
