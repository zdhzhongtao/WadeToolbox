using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows;
using System.Windows.Media;
using WorkspaceLauncher.Core;

namespace WorkspaceLauncher
{
    public partial class App : Application
    {
        /// <summary>运行数据目录：%APPDATA%\WadeToolbox\WorkspaceLauncher\（程序目录保持只读）。</summary>
        public static readonly string DataDir = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData),
            "WadeToolbox",
            "WorkspaceLauncher");

        public static AppSettings Settings { get; private set; } = new AppSettings();
        public static ConfigStore ConfigStore { get; private set; }
        public static UsageStore UsageStore { get; private set; }

        private const string InstanceMutexName = @"Local\WadeToolbox-WorkspaceLauncher";
        private const string ShowEventName = @"Local\WadeToolbox-WorkspaceLauncher-Show";
        private Mutex _instanceMutex;
        private EventWaitHandle _showEvent;
        private RegisteredWaitHandle _showWait;

        [DllImport("user32.dll")]
        private static extern bool SetForegroundWindow(IntPtr hWnd);

        [DllImport("user32.dll")]
        private static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);

        protected override void OnStartup(StartupEventArgs e)
        {
            // 单实例保护：避免两个实例同时写 projects.json / usage.json / launch.log
            bool createdNew;
            _instanceMutex = new Mutex(true, InstanceMutexName, out createdNew);
            if (!createdNew)
            {
                _instanceMutex.Dispose();
                _instanceMutex = null;
                // 优先通过命名事件通知已运行的实例显示窗口（即使窗口已隐藏到托盘也能唤醒）
                try
                {
                    using (var ev = EventWaitHandle.OpenExisting(ShowEventName))
                        ev.Set();
                }
                catch { }
                ActivateExistingInstance();
                Shutdown(0);
                return;
            }

            try
            {
                Directory.CreateDirectory(DataDir);
            }
            catch (Exception ex)
            {
                MessageBox.Show("无法创建数据目录：" + DataDir + "\n" + ex.Message, "启动失败",
                    MessageBoxButton.OK, MessageBoxImage.Error);
                Shutdown(1);
                return;
            }

            Log.Init(DataDir);
            AtomicFile.ErrorHandler = (where, ex) => Log.Error(where, ex);

            ConfigStore = new ConfigStore(DataDir);
            UsageStore = new UsageStore(DataDir);

            Settings = SettingsStore.Load(DataDir);
            ConfigStore.ProductionHosts = Settings.ProductionHosts ?? new System.Collections.Generic.List<string>();
            ApplyTheme(Theme.Get(Settings.Theme));

            try
            {
                if (!File.Exists(SettingsStore.PathIn(DataDir)))
                    SettingsStore.Save(DataDir, Settings);
            }
            catch (Exception ex)
            {
                Log.Error("写入默认设置失败", ex);
            }

            DispatcherUnhandledException += (s, args) =>
            {
                Log.Error("未捕获的界面异常", args.Exception);
                MessageBox.Show("发生未预期错误：" + args.Exception.Message, "项目工作区启动台",
                    MessageBoxButton.OK, MessageBoxImage.Error);
                args.Handled = true;
            };

            base.OnStartup(e);

            var window = new MainWindow();
            MainWindow = window;
            window.Show();

            try
            {
                _showEvent = new EventWaitHandle(false, EventResetMode.AutoReset, ShowEventName);
                _showWait = ThreadPool.RegisterWaitForSingleObject(
                    _showEvent,
                    (state, timedOut) =>
                    {
                        Dispatcher.BeginInvoke(new Action(() =>
                        {
                            if (MainWindow is MainWindow mw)
                                mw.ShowFromTrayExternal();
                        }));
                    },
                    null,
                    Timeout.Infinite,
                    executeOnlyOnce: false);
            }
            catch (Exception ex)
            {
                Log.Error("注册单实例唤醒事件失败", ex);
            }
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

        public static bool SaveSettings()
        {
            try
            {
                SettingsStore.Save(DataDir, Settings);
                if (ConfigStore != null)
                    ConfigStore.ProductionHosts = Settings.ProductionHosts ?? new System.Collections.Generic.List<string>();
                return true;
            }
            catch (Exception ex)
            {
                Log.Error("保存设置失败", ex);
                return false;
            }
        }

        private static void ActivateExistingInstance()
        {
            try
            {
                string name = Process.GetCurrentProcess().ProcessName;
                foreach (Process p in Process.GetProcessesByName(name))
                {
                    if (p.Id == Process.GetCurrentProcess().Id) continue;
                    if (p.MainWindowHandle != IntPtr.Zero)
                    {
                        ShowWindow(p.MainWindowHandle, 9); // SW_RESTORE
                        SetForegroundWindow(p.MainWindowHandle);
                        break;
                    }
                }
            }
            catch { }
        }

        protected override void OnExit(ExitEventArgs e)
        {
            try { _showWait?.Unregister(null); } catch { }
            try { _showEvent?.Dispose(); } catch { }
            _showWait = null;
            _showEvent = null;
            if (_instanceMutex != null)
            {
                try { _instanceMutex.ReleaseMutex(); } catch { }
                _instanceMutex.Dispose();
                _instanceMutex = null;
            }
            base.OnExit(e);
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
