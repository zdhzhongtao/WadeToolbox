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

        internal void AttachController(CoreWebView2Controller controller)
        {
            if (controller == null) throw new ArgumentNullException(nameof(controller));
            _controller = controller;
            _controllerClosed = false;

            try { _controller.DefaultBackgroundColor = _backgroundColor; }
            catch (Exception) { }

            if (_hostHwnd != IntPtr.Zero)
            {
                try
                {
                    _controller.IsVisible = IsVisible;
                    SyncControllerBounds();
                }
                catch (Exception ex)
                {
                    Log.Error("同步 WebView2 控制器尺寸失败", ex);
                }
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
