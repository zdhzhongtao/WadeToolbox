using System;
using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Input;
using System.Windows.Interop;
using System.Windows.Media;
using System.Windows.Shell;

namespace MdViewer
{
    /// <summary>自绘标题栏：拖动交给 WindowChrome，这几个按钮只管系统命令。</summary>
    public partial class MainWindow
    {
        // ───────── 最大化时别盖住任务栏 ─────────
        // WindowStyle=None 的窗口默认会按整块屏幕最大化，任务栏和底部状态栏会叠在一起。
        // 在 WM_GETMINMAXINFO 里把最大化尺寸改成「当前显示器的工作区」，状态栏就始终可见。
        private const int WM_GETMINMAXINFO = 0x0024;
        private const uint MONITOR_DEFAULTTONEAREST = 0x00000002;

        [StructLayout(LayoutKind.Sequential)]
        private struct NativePoint
        {
            public int X;
            public int Y;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct NativeMinMaxInfo
        {
            public NativePoint Reserved;
            public NativePoint MaxSize;
            public NativePoint MaxPosition;
            public NativePoint MinTrackSize;
            public NativePoint MaxTrackSize;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct NativeRect
        {
            public int Left;
            public int Top;
            public int Right;
            public int Bottom;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct NativeMonitorInfo
        {
            public int Size;
            public NativeRect Monitor;
            public NativeRect Work;
            public uint Flags;
        }

        [DllImport("user32.dll")]
        private static extern IntPtr MonitorFromWindow(IntPtr hwnd, uint flags);

        [DllImport("user32.dll", CharSet = CharSet.Auto)]
        private static extern bool GetMonitorInfo(IntPtr monitor, ref NativeMonitorInfo info);

        private HwndSource _hwndSource;

        private void HookWindowMessages()
        {
            IntPtr handle = new WindowInteropHelper(this).Handle;
            if (handle == IntPtr.Zero) return;
            _hwndSource = HwndSource.FromHwnd(handle);
            _hwndSource?.AddHook(WindowProc);
            DwmHelper.ApplyWindowShadow(this);
            DwmHelper.ApplyWin11RoundedCorners(this);
            DwmHelper.ApplyDarkTitleBar(this, App.IsDarkTheme);
            DwmHelper.SyncThemeBorder(this, IsActive);
        }

        private void UnhookWindowMessages()
        {
            if (_hwndSource != null)
            {
                try { _hwndSource.RemoveHook(WindowProc); } catch (Exception) { }
                _hwndSource = null;
            }
        }

        private IntPtr WindowProc(IntPtr hwnd, int msg, IntPtr wParam, IntPtr lParam, ref bool handled)
        {
            if (msg == WM_GETMINMAXINFO)
            {
                var info = Marshal.PtrToStructure<NativeMinMaxInfo>(lParam);
                IntPtr monitor = MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST);
                if (monitor != IntPtr.Zero)
                {
                    var monitorInfo = new NativeMonitorInfo
                    {
                        Size = Marshal.SizeOf(typeof(NativeMonitorInfo))
                    };
                    if (GetMonitorInfo(monitor, ref monitorInfo))
                    {
                        NativeRect work = monitorInfo.Work;
                        NativeRect area = monitorInfo.Monitor;

                        // 位置是相对显示器的，尺寸是工作区像素；任务栏因此不会被盖住。
                        info.MaxPosition.X = work.Left - area.Left;
                        info.MaxPosition.Y = work.Top - area.Top;
                        info.MaxSize.X = work.Right - work.Left;
                        info.MaxSize.Y = work.Bottom - work.Top;
                        info.MaxTrackSize.X = Math.Max(info.MaxTrackSize.X, info.MaxSize.X);
                        info.MaxTrackSize.Y = Math.Max(info.MaxTrackSize.Y, info.MaxSize.Y);

                        // 同时按 DPI 补上最小宽高，否则 handled=true 会绕过 WPF 的 MinWidth/MinHeight
                        DpiScale dpi = VisualTreeHelper.GetDpi(this);
                        int minW = (int)Math.Ceiling(MinWidth * dpi.DpiScaleX);
                        int minH = (int)Math.Ceiling(MinHeight * dpi.DpiScaleY);
                        if (minW > 0) info.MinTrackSize.X = Math.Max(info.MinTrackSize.X, minW);
                        if (minH > 0) info.MinTrackSize.Y = Math.Max(info.MinTrackSize.Y, minH);

                        Marshal.StructureToPtr(info, lParam, false);
                    }
                }

                handled = true;
            }

            return IntPtr.Zero;
        }

        private System.Windows.Threading.DispatcherTimer _idleSuspendTimer;
        private System.Windows.Threading.DispatcherTimer _inactiveSuspendTimer;

        private void Window_StateChanged(object sender, EventArgs e)
        {
            RefreshMaxIcon();
            // 常规态保留 1px 外框与背景窗口区分，最大化时去掉外框
            if (WindowOuterBorder != null)
            {
                WindowOuterBorder.BorderThickness = WindowState == WindowState.Maximized
                    ? new Thickness(0)
                    : new Thickness(1);
            }

            if (WindowState == WindowState.Minimized)
            {
                if (_web != null && _web.IsReady) _web.SetMemoryUsageTargetLevel(true);
                ScheduleIdleSuspend();
            }
            else
            {
                CancelIdleSuspendAndResume();
            }
        }

        private void ScheduleIdleSuspend()
        {
            if (_web == null || !_web.IsReady) return;
            if (_idleSuspendTimer == null)
            {
                _idleSuspendTimer = new System.Windows.Threading.DispatcherTimer
                {
                    Interval = TimeSpan.FromSeconds(10)
                };
                _idleSuspendTimer.Tick += async (s, e) =>
                {
                    _idleSuspendTimer.Stop();
                    if (WindowState != WindowState.Minimized) return;
                    if (_busy || _editDirty || _speakState != "stopped") return;
                    if (_web != null && _web.IsReady)
                        await _web.TrySuspendAsync();
                };
            }
            _idleSuspendTimer.Stop();
            _idleSuspendTimer.Start();
        }

        private void CancelIdleSuspendAndResume()
        {
            if (_idleSuspendTimer != null) _idleSuspendTimer.Stop();
            if (_inactiveSuspendTimer != null) _inactiveSuspendTimer.Stop();
            if (_web != null && _web.IsReady) _web.Resume();
            if (_web != null && _web.IsReady) _web.SetMemoryUsageTargetLevel(false);
        }

        /// <summary>窗口非活动持续 3 分钟且无未保存编辑 / 朗读 / 放映 / 自动滚动 / 后台任务时挂起渲染进程。</summary>
        private void ScheduleInactiveSuspend()
        {
            if (_web == null || !_web.IsReady) return;
            if (_inactiveSuspendTimer == null)
            {
                _inactiveSuspendTimer = new System.Windows.Threading.DispatcherTimer
                {
                    Interval = TimeSpan.FromMinutes(3)
                };
                _inactiveSuspendTimer.Tick += async (s, e) =>
                {
                    _inactiveSuspendTimer.Stop();
                    if (IsActive || WindowState == WindowState.Minimized) return;
                    if (_busy || _editDirty || _speakState != "stopped") return;
                    if (_slideshowActive || _autoScrollSpeed > 0) return;
                    if (_web != null && _web.IsReady)
                        await _web.TrySuspendAsync();
                };
            }
            _inactiveSuspendTimer.Stop();
            _inactiveSuspendTimer.Start();
        }

        private void Window_Activated(object sender, EventArgs e)
        {
            CancelIdleSuspendAndResume();
            SyncWindowBorderVisual(true);
        }

        private void Window_Deactivated(object sender, EventArgs e)
        {
            _compactAltPending = false;
            if (_web != null && _web.IsReady) _web.SetMemoryUsageTargetLevel(true);
            ScheduleInactiveSuspend();
            SyncWindowBorderVisual(false);
        }

        private void SyncWindowBorderVisual(bool active)
        {
            if (WindowOuterBorder != null)
            {
                WindowOuterBorder.SetResourceReference(
                    System.Windows.Controls.Border.BorderBrushProperty,
                    active ? "ThemeInputBorder" : "ThemeCardBorder");
            }
            DwmHelper.SyncThemeBorder(this, active);
        }

        private void MinButton_Click(object sender, RoutedEventArgs e)
        {
            SystemCommands.MinimizeWindow(this);
        }

        private void MaxButton_Click(object sender, RoutedEventArgs e)
        {
            if (WindowState == WindowState.Maximized)
                SystemCommands.RestoreWindow(this);
            else
                SystemCommands.MaximizeWindow(this);
            RefreshMaxIcon();
        }

        private void CloseButton_Click(object sender, RoutedEventArgs e)
        {
            SystemCommands.CloseWindow(this);
        }

        private void TitleBar_MouseLeftButtonDown(object sender, MouseButtonEventArgs e)
        {
            if (e.ClickCount == 2) MaxButton_Click(sender, e);
        }

        private void RefreshMaxIcon()
        {
            if (MaxIcon == null || MaxButton == null) return;

            MaxIcon.Data = Geometry.Parse(WindowState == WindowState.Maximized
                ? "M2.5,5.5 H10.5 V13.5 H2.5 Z M5.5,2.5 H13.5 V10.5 H5.5 Z"
                : "M3.5,3.5 H12.5 V12.5 H3.5 Z");
            MaxButton.ToolTip = WindowState == WindowState.Maximized ? "还原" : "最大化";
        }
    }
}
