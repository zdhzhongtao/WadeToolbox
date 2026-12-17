using System;
using System.Drawing;
using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Interop;
using Microsoft.Web.WebView2.Core;

namespace MdViewer
{
    /// <summary>
    /// 轻量原生 HwndHost 宿主：直接托管 CoreWebView2Controller，支持在主窗口创建前
    /// 于隐藏停靠窗口上提前启动 Chromium（msedgewebview2.exe），窗口就绪或首帧绘制后
    /// 通过 ParentWindow 零拷贝无缝挂载到主窗口，同时避免启动路径加载 WebView2.Wpf 程序集。
    /// </summary>
    public sealed class WebViewSurface : HwndHost
    {
        private const int WS_CHILD = 0x40000000;
        private const int WS_VISIBLE = 0x10000000;
        private const int WS_CLIPCHILDREN = 0x02000000;
        private const uint WS_POPUP = 0x80000000;
        private const uint WS_EX_TOOLWINDOW = 0x00000080;

        [StructLayout(LayoutKind.Sequential)]
        private struct NativeRect
        {
            public int Left;
            public int Top;
            public int Right;
            public int Bottom;
        }

        [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern IntPtr CreateWindowExW(
            uint dwExStyle,
            string lpClassName,
            string lpWindowName,
            uint dwStyle,
            int x,
            int y,
            int nWidth,
            int nHeight,
            IntPtr hWndParent,
            IntPtr hMenu,
            IntPtr hInstance,
            IntPtr lpParam);

        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool DestroyWindow(IntPtr hWnd);

        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool GetClientRect(IntPtr hWnd, out NativeRect lpRect);

        private IntPtr _hostHwnd;
        private IntPtr _parkingHwnd;
        private CoreWebView2Controller _controller;
        private Color? _backgroundColor;
        private Window _parentWindow;
        private bool _controllerClosed;

        public WebViewSurface()
        {
            Focusable = true;
            IsVisibleChanged += OnIsVisibleChanged;
            SizeChanged += OnSizeChanged;
            Loaded += OnLoaded;
            Unloaded += OnUnloaded;
        }

        public IntPtr HostHwnd => _hostHwnd;

        public CoreWebView2Controller Controller => _controller;

        public CoreWebView2 CoreWebView2 => _controllerClosed ? null : _controller?.CoreWebView2;

        /// <summary>创建一个隐藏的离屏停靠窗口，供启动早期预热 CoreWebView2Controller。</summary>
        internal static IntPtr CreateParkingWindow(int width = 1000, int height = 700)
        {
            int w = Math.Max(320, width);
            int h = Math.Max(240, height);
            return CreateWindowExW(
                WS_EX_TOOLWINDOW,
                "STATIC",
                string.Empty,
                WS_POPUP | WS_CLIPCHILDREN,
                -32000,
                -32000,
                w,
                h,
                IntPtr.Zero,
                IntPtr.Zero,
                IntPtr.Zero,
                IntPtr.Zero);
        }

        internal static void DestroyParkingWindow(IntPtr hwnd)
        {
            if (hwnd == IntPtr.Zero) return;
            try { DestroyWindow(hwnd); }
            catch (Exception) { }
        }

        /// <summary>
        /// 接管已创建的 CoreWebView2Controller。若当前宿主 HWND 尚未建好（例如处于隐藏态展示首屏原生预览），
        /// 则暂留停靠窗口继续后台渲染；待 Surface 可见并触发 BuildWindowCore 时立即原子重挂父窗口。
        /// </summary>
        internal void AttachController(CoreWebView2Controller controller, IntPtr parkingHwnd)
        {
            if (controller == null) throw new ArgumentNullException(nameof(controller));
            _controller = controller;
            _parkingHwnd = parkingHwnd;
            _controllerClosed = false;

            if (_backgroundColor.HasValue)
            {
                try { _controller.DefaultBackgroundColor = _backgroundColor.Value; }
                catch (Exception) { }
            }

            if (_hostHwnd != IntPtr.Zero)
            {
                ReparentToHost();
            }
        }

        public void SetDefaultBackgroundColor(Color color)
        {
            _backgroundColor = color;
            if (_controller != null && !_controllerClosed)
            {
                try { _controller.DefaultBackgroundColor = color; }
                catch (Exception) { }
            }
        }

        public void FocusWebView()
        {
            if (_controller == null || _controllerClosed) return;
            try
            {
                if (_hostHwnd != IntPtr.Zero && IsVisible)
                    _controller.MoveFocus(CoreWebView2MoveFocusReason.Programmatic);
            }
            catch (Exception) { }
        }

        public void CloseController()
        {
            if (_controller != null && !_controllerClosed)
            {
                _controllerClosed = true;
                try { _controller.Close(); }
                catch (Exception ex) { Log.Error("释放 WebView2 控制器失败", ex); }
                _controller = null;
            }
            if (_parkingHwnd != IntPtr.Zero)
            {
                DestroyParkingWindow(_parkingHwnd);
                _parkingHwnd = IntPtr.Zero;
            }
        }

        protected override HandleRef BuildWindowCore(HandleRef hwndParent)
        {
            int w = Math.Max(1, (int)Math.Round(ActualWidth));
            int h = Math.Max(1, (int)Math.Round(ActualHeight));
            _hostHwnd = CreateWindowExW(
                0,
                "STATIC",
                string.Empty,
                unchecked((uint)(WS_CHILD | WS_VISIBLE | WS_CLIPCHILDREN)),
                0,
                0,
                w,
                h,
                hwndParent.Handle,
                IntPtr.Zero,
                IntPtr.Zero,
                IntPtr.Zero);

            if (_controller != null && !_controllerClosed)
            {
                ReparentToHost();
            }

            return new HandleRef(this, _hostHwnd);
        }

        protected override void DestroyWindowCore(HandleRef hwnd)
        {
            DetachParentWindowEvents();
            CloseController();
            if (hwnd.Handle != IntPtr.Zero)
            {
                try { DestroyWindow(hwnd.Handle); }
                catch (Exception) { }
            }
            _hostHwnd = IntPtr.Zero;
        }

        protected override void OnWindowPositionChanged(Rect rcBoundingBox)
        {
            base.OnWindowPositionChanged(rcBoundingBox);
            SyncControllerBounds();
        }

        protected override void OnGotKeyboardFocus(System.Windows.Input.KeyboardFocusChangedEventArgs e)
        {
            base.OnGotKeyboardFocus(e);
            FocusWebView();
        }

        private void OnLoaded(object sender, RoutedEventArgs e)
        {
            AttachParentWindowEvents();
            SyncControllerBounds();
        }

        private void OnUnloaded(object sender, RoutedEventArgs e)
        {
            DetachParentWindowEvents();
        }

        private void OnSizeChanged(object sender, SizeChangedEventArgs e)
        {
            SyncControllerBounds();
        }

        private void OnIsVisibleChanged(object sender, DependencyPropertyChangedEventArgs e)
        {
            if (_controller == null || _controllerClosed) return;
            if (_hostHwnd == IntPtr.Zero) return;

            bool visible = IsVisible;
            try
            {
                _controller.IsVisible = visible;
                if (visible) SyncControllerBounds();
            }
            catch (Exception) { }
        }

        private void OnParentLocationChanged(object sender, EventArgs e)
        {
            if (_controller == null || _controllerClosed || _hostHwnd == IntPtr.Zero) return;
            try { _controller.NotifyParentWindowPositionChanged(); }
            catch (Exception) { }
        }

        private void AttachParentWindowEvents()
        {
            Window win = Window.GetWindow(this);
            if (ReferenceEquals(win, _parentWindow)) return;
            DetachParentWindowEvents();
            _parentWindow = win;
            if (_parentWindow != null) _parentWindow.LocationChanged += OnParentLocationChanged;
        }

        private void DetachParentWindowEvents()
        {
            if (_parentWindow != null)
            {
                _parentWindow.LocationChanged -= OnParentLocationChanged;
                _parentWindow = null;
            }
        }

        private void ReparentToHost()
        {
            if (_controller == null || _controllerClosed || _hostHwnd == IntPtr.Zero) return;
            try
            {
                _controller.ParentWindow = _hostHwnd;
                if (_parkingHwnd != IntPtr.Zero)
                {
                    DestroyParkingWindow(_parkingHwnd);
                    _parkingHwnd = IntPtr.Zero;
                }
                _controller.IsVisible = IsVisible;
                SyncControllerBounds();
            }
            catch (Exception ex)
            {
                Log.Error("挂载 WebView2 控制器到主窗口失败", ex);
            }
        }

        private void SyncControllerBounds()
        {
            if (_controller == null || _controllerClosed || _hostHwnd == IntPtr.Zero) return;
            try
            {
                if (GetClientRect(_hostHwnd, out NativeRect rect))
                {
                    int w = Math.Max(1, rect.Right - rect.Left);
                    int h = Math.Max(1, rect.Bottom - rect.Top);
                    _controller.Bounds = new Rectangle(0, 0, w, h);
                }
                _controller.NotifyParentWindowPositionChanged();
            }
            catch (Exception) { }
        }
    }
}
