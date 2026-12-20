using System;
using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Interop;
using System.Windows.Media;

namespace MdViewer
{
    /// <summary>
    /// Windows 10/11 原生窗口外观辅助：
    ///   - DWMWA_USE_IMMERSIVE_DARK_MODE：让设置窗 / 帮助窗 / 批注窗 / 对话框在深色主题下拥有深色标题栏
    ///   - DWMWA_WINDOW_CORNER_PREFERENCE：让自绘 WindowChrome 窗口在 Win11 上获得原生圆角
    ///   - DWMWA_NCRENDERING_POLICY + DwmExtendFrameIntoClientArea：让 WindowStyle=None 的自绘窗口拥有原生 DWM 投影，清晰区分窗体边界
    ///   - DWMWA_BORDER_COLOR：在 Win11 上按主题同步窗口外边框颜色，避免浅色窗口和背景页面融为一体
    /// 低版本 Windows 上 Dwm API 返回非 0 即静默忽略，绝不抛异常。
    /// </summary>
    internal static class DwmHelper
    {
        private const int DWMWA_NCRENDERING_POLICY = 2;
        private const int DWMNCRP_ENABLED = 2;
        private const int DWMWA_CLOAK = 13;
        private const int DWMWA_USE_IMMERSIVE_DARK_MODE_BEFORE_20H1 = 19;
        private const int DWMWA_USE_IMMERSIVE_DARK_MODE = 20;
        private const int DWMWA_WINDOW_CORNER_PREFERENCE = 33;
        private const int DWMWCP_ROUND = 2;
        private const int DWMWA_BORDER_COLOR = 34;

        [StructLayout(LayoutKind.Sequential)]
        private struct MARGINS
        {
            public int Left;
            public int Right;
            public int Top;
            public int Bottom;
        }

        [DllImport("dwmapi.dll", PreserveSig = true)]
        private static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int attrValue, int attrSize);

        [DllImport("dwmapi.dll", PreserveSig = true)]
        private static extern int DwmExtendFrameIntoClientArea(IntPtr hwnd, ref MARGINS pMarInset);

        /// <summary>
        /// Windows 10/11 DWM 原子隐显（DWMWA_CLOAK）：
        /// 启动期间保持窗口处于正常前台尺寸与渲染优先级（Chromium 不被节流、不需离屏重挂 HWND），
        /// 仅在 DWM 合成层暂不呈现；待 WebView2 首帧真正提交后一次解隐，彻底杜绝白屏、闪烁与二次重绘。
        /// </summary>
        public static bool SetCloaked(Window window, bool cloaked)
        {
            if (window == null) return false;
            IntPtr hwnd = new WindowInteropHelper(window).Handle;
            if (hwnd == IntPtr.Zero) return false;

            int value = cloaked ? 1 : 0;
            try
            {
                return DwmSetWindowAttribute(hwnd, DWMWA_CLOAK, ref value, sizeof(int)) == 0;
            }
            catch (Exception)
            {
                return false;
            }
        }

        public static void ApplyDarkTitleBar(Window window, bool dark)
        {
            if (window == null) return;
            IntPtr hwnd = new WindowInteropHelper(window).Handle;
            if (hwnd == IntPtr.Zero) return;

            int value = dark ? 1 : 0;
            try
            {
                if (DwmSetWindowAttribute(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, ref value, sizeof(int)) != 0)
                    DwmSetWindowAttribute(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE_BEFORE_20H1, ref value, sizeof(int));
            }
            catch (Exception) { }
        }

        public static void ApplyWin11RoundedCorners(Window window)
        {
            if (window == null) return;
            IntPtr hwnd = new WindowInteropHelper(window).Handle;
            if (hwnd == IntPtr.Zero) return;

            int pref = DWMWCP_ROUND;
            try
            {
                DwmSetWindowAttribute(hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, ref pref, sizeof(int));
            }
            catch (Exception) { }
        }

        /// <summary>
        /// 为 WindowStyle=None + WindowChrome 的无边框窗口开启原生 DWM 投影。
        /// 只向底边延展 1px 玻璃帧，既能触发四周完整投影，又不会在顶部出现白线；
        /// 与 WebView2（HwndHost）完全兼容（绝不使用 AllowsTransparency）。
        /// </summary>
        public static void ApplyWindowShadow(Window window)
        {
            if (window == null) return;
            IntPtr hwnd = new WindowInteropHelper(window).Handle;
            if (hwnd == IntPtr.Zero) return;

            try
            {
                int policy = DWMNCRP_ENABLED;
                DwmSetWindowAttribute(hwnd, DWMWA_NCRENDERING_POLICY, ref policy, sizeof(int));

                var margins = new MARGINS { Left = 0, Right = 0, Top = 0, Bottom = 1 };
                DwmExtendFrameIntoClientArea(hwnd, ref margins);
            }
            catch (Exception) { }
        }

        /// <summary>
        /// Win11 原生窗口外描边颜色（COLORREF 0x00BBGGRR）。
        /// 配合投影使用，浅色主题下即使叠在纯白网页上也能清晰看出窗体边界。
        /// </summary>
        public static void ApplyWindowBorderColor(Window window, Color color)
        {
            if (window == null) return;
            IntPtr hwnd = new WindowInteropHelper(window).Handle;
            if (hwnd == IntPtr.Zero) return;

            try
            {
                int colorRef = color.R | (color.G << 8) | (color.B << 16);
                DwmSetWindowAttribute(hwnd, DWMWA_BORDER_COLOR, ref colorRef, sizeof(int));
            }
            catch (Exception) { }
        }

        /// <summary>从当前应用主题资源读取边框色并同步给 Win11 DWM。</summary>
        public static void SyncThemeBorder(Window window, bool active)
        {
            if (window == null) return;
            string key = active ? "ThemeInputBorder" : "ThemeCardBorder";
            if (Application.Current?.TryFindResource(key) is SolidColorBrush brush)
            {
                ApplyWindowBorderColor(window, brush.Color);
            }
        }
    }
}
