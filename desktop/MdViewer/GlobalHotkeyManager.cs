using System;
using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Interop;
using MdViewer.Core;

namespace MdViewer
{
    /// <summary>
    /// 标准 Win32 RegisterHotKey 全局热键管理器（默认关闭；绝不使用低级键盘钩子做全局抢键）。
    /// </summary>
    internal sealed class GlobalHotkeyManager : IDisposable
    {
        private const int WM_HOTKEY = 0x0312;
        private const int HOTKEY_ID = 0x4D56; // "MV"

        private const uint MOD_ALT = 0x0001;
        private const uint MOD_CONTROL = 0x0002;
        private const uint MOD_SHIFT = 0x0004;
        private const uint MOD_NOREPEAT = 0x4000;

        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool RegisterHotKey(IntPtr hWnd, int id, uint fsModifiers, uint vk);

        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool UnregisterHotKey(IntPtr hWnd, int id);

        private readonly Window _window;
        private readonly Action _onTriggered;
        private HwndSource _source;
        private IntPtr _hwnd;
        private bool _registered;

        public string ActiveGesture { get; private set; }
        public string LastError { get; private set; }

        public GlobalHotkeyManager(Window window, Action onTriggered)
        {
            _window = window;
            _onTriggered = onTriggered;
        }

        public bool Apply(bool enabled, string gesture, out string error)
        {
            error = null;
            LastError = null;
            Unregister();

            if (!enabled) return true;

            if (!ShortcutRegistry.TryParseHotkey(gesture, out HotkeySpec spec))
            {
                error = "全局快捷键格式无效（需包含 Ctrl 或 Alt，例如 Ctrl+Shift+Alt+M）。";
                LastError = error;
                return false;
            }

            EnsureHook();
            if (_hwnd == IntPtr.Zero)
            {
                error = "窗口句柄尚未就绪，稍后再试。";
                LastError = error;
                return false;
            }

            uint mods = MOD_NOREPEAT;
            if (spec.Ctrl) mods |= MOD_CONTROL;
            if (spec.Shift) mods |= MOD_SHIFT;
            if (spec.Alt) mods |= MOD_ALT;

            if (!RegisterHotKey(_hwnd, HOTKEY_ID, mods, (uint)spec.VkCode))
            {
                int err = Marshal.GetLastWin32Error();
                error = err == 1409
                    ? "全局快捷键 " + spec.Normalized + " 已被其他程序占用，请换一个组合。"
                    : "注册全局快捷键失败（错误码 " + err + "）。";
                LastError = error;
                Log.Info(error);
                return false;
            }

            _registered = true;
            ActiveGesture = spec.Normalized;
            Log.Info("已注册系统全局热键：" + ActiveGesture);
            return true;
        }

        private void EnsureHook()
        {
            if (_source != null) return;
            _hwnd = new WindowInteropHelper(_window).Handle;
            if (_hwnd == IntPtr.Zero) return;
            _source = HwndSource.FromHwnd(_hwnd);
            _source?.AddHook(WndProc);
        }

        private IntPtr WndProc(IntPtr hwnd, int msg, IntPtr wParam, IntPtr lParam, ref bool handled)
        {
            if (msg == WM_HOTKEY && wParam.ToInt32() == HOTKEY_ID)
            {
                handled = true;
                try { _onTriggered?.Invoke(); }
                catch (Exception ex) { Log.Error("全局热键回调失败", ex); }
            }
            return IntPtr.Zero;
        }

        public void Unregister()
        {
            if (_registered && _hwnd != IntPtr.Zero)
            {
                try { UnregisterHotKey(_hwnd, HOTKEY_ID); }
                catch (Exception) { }
            }
            _registered = false;
            ActiveGesture = null;
        }

        public void Dispose()
        {
            Unregister();
            if (_source != null)
            {
                try { _source.RemoveHook(WndProc); }
                catch (Exception) { }
                _source = null;
            }
        }
    }
}
