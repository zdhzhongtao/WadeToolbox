using System;
using System.Drawing;
using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Interop;
using Microsoft.Web.WebView2.Core;

namespace MdViewer
{
    /// <summary>
    /// 轻量原生 HwndHost 宿主：直接托管 CoreWebView2Controller，
    /// 拦截 WM_ERASEBKGND 用当前主题背景色自绘，消除 Win32 STATIC 灰白闪屏，
    /// 同时避免启动路径加载 Microsoft.Web.WebView2.Wpf.dll。
    /// </summary>
    public sealed class WebViewSurface : HwndHost
    {
        private const int WS_CHILD = 0x40000000;
        private const int WS_VISIBLE = 0x10000000;
        private const int WS_CLIPCHILDREN = 0x02000000;
        private const uint WS_POPUP = 0x80000000;
        private const uint WS_EX_TOOLWINDOW = 0x00000080;
        private const int WM_ERASEBKGND = 0x0014;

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

        [DllImport("user32.dll")]
        private static extern int FillRect(IntPtr hDC, ref NativeRect lprc, IntPtr hbr);

        [DllImport("gdi32.dll")]
        private static extern IntPtr CreateSolidBrush(uint crColor);

        [DllImport("gdi32.dll")]
        private static extern bool DeleteObject(IntPtr hObject);

        private IntPtr _hostHwnd;
        private IntPtr _parkingHwnd;
        private CoreWebView2Controller _controller;
        private Color _backgroundColor = Color.White;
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

        /// <summary>创建一个隐藏的离屏停靠窗口，供首屏原生预览期间提前启动并渲染 CoreWebView2Controller。</summary>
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
        /// 接管已创建的 CoreWebView2Controller。若宿主 HWND 尚未建好（首屏原生预览阶段），
        /// 先挂在隐藏停靠窗口上后台渲染；待 Surface 可见并触发 BuildWindowCore 时再挂到主窗口。
        /// </summary>
        internal void AttachController(CoreWebView2Controller controller, IntPtr parkingHwnd = default(IntPtr))
        {
            if (controller == null) throw new ArgumentNullException(nameof(controller));
            _controller = controller;
            _parkingHwnd = parkingHwnd;
            _controllerClosed = false;

            try { _controller.DefaultBackgroundColor = _backgroundColor; }
            catch (Exception) { }

            if (_hostHwnd != IntPtr.Zero)
            {
                ReparentToHost();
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

        /// <summary>
        /// 浏览器进程已退出（WebView2 的 ProcessFailed 恢复路径）：旧控制器连同它托管的子窗口都随进程失效，
        /// 这里只清本地引用、不再跨进程调用 Close，避免在已死的进程上等待卡住 UI 线程。
        /// 之后由 WebViewHost.EnsureAsync 重新创建控制器并 AttachController 挂回来。
        /// </summary>
        internal void AbandonController()
        {
            _controllerClosed = true;
            _controller = null;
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

        protected override IntPtr WndProc(IntPtr hwnd, int msg, IntPtr wParam, IntPtr lParam, ref bool handled)
        {
            if (msg == WM_ERASEBKGND && wParam != IntPtr.Zero && GetClientRect(hwnd, out NativeRect rect))
            {
                uint colorRef = (uint)(_backgroundColor.R | (_backgroundColor.G << 8) | (_backgroundColor.B << 16));
                IntPtr brush = CreateSolidBrush(colorRef);
                if (brush != IntPtr.Zero)
                {
                    try { FillRect(wParam, ref rect, brush); }
                    finally { DeleteObject(brush); }
                    handled = true;
                    return new IntPtr(1);
                }
            }
            return base.WndProc(hwnd, msg, wParam, lParam, ref handled);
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
            if (_controller == null || _controllerClosed || _hostHwnd == IntPtr.Zero) return;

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
