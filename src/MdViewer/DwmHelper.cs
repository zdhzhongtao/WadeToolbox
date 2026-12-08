using System;
using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Interop;

namespace MdViewer
{
    /// <summary>
    /// Windows 10/11 原生窗口外观辅助：
    ///   - DWMWA_USE_IMMERSIVE_DARK_MODE：让设置窗 / 帮助窗 / 批注窗在深色主题下拥有深色标题栏，告别刺眼纯白
    ///   - DWMWA_WINDOW_CORNER_PREFERENCE：让自绘 WindowChrome 主窗口在 Win11 上获得原生圆角与投影
    /// 低版本 Windows 上 DwmSetWindowAttribute 返回非 0 即静默忽略，绝不抛异常。
    /// </summary>
    internal static class DwmHelper
    {
        private const int DWMWA_USE_IMMERSIVE_DARK_MODE_BEFORE_20H1 = 19;
        private const int DWMWA_USE_IMMERSIVE_DARK_MODE = 20;
        private const int DWMWA_WINDOW_CORNER_PREFERENCE = 33;
        private const int DWMWCP_ROUND = 2;

        [DllImport("dwmapi.dll", PreserveSig = true)]
        private static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int attrValue, int attrSize);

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
    }
}
