using System;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Interop;

namespace MdViewer
{
    /// <summary>
    /// 快捷键的「第二入口」：键盘焦点在 WebView2 正文里时，WPF 的 Window.PreviewKeyDown
    /// 收不到键（WebView2 是原生子窗口），而 `AreBrowserAcceleratorKeysEnabled=false`
    /// 又让 Chromium 不处理这些组合键。这里装一个本进程的 WH_KEYBOARD_LL 低级键盘钩子：
    /// 只在**本程序是前台**时生效，认出自己的快捷键就执行并吞掉，其余原样放行。
    ///
    /// 为什么不用 SetWindowSubclass：WebView2 的渲染窗口属于 msedgewebview2.exe，
    /// 跨进程无法子类化（实测 SetWindowSubclass 直接返回 false）。
    /// </summary>
    internal static class WebViewKeyboardHook
    {
        private const int WH_KEYBOARD_LL = 13;
        private const uint WM_KEYDOWN = 0x0100;
        private const uint WM_SYSKEYDOWN = 0x0104;

        private const int VK_SHIFT = 0x10;
        private const int VK_CONTROL = 0x11;
        private const int VK_MENU = 0x12;

        private delegate IntPtr LowLevelKeyboardProc(int nCode, IntPtr wParam, IntPtr lParam);

        [StructLayout(LayoutKind.Sequential)]
        private struct KBDLLHOOKSTRUCT
        {
            public int vkCode;
            public int scanCode;
            public int flags;
            public int time;
            public IntPtr dwExtraInfo;
        }

        [DllImport("user32.dll", SetLastError = true)]
        private static extern IntPtr SetWindowsHookEx(int idHook, LowLevelKeyboardProc callback,
            IntPtr module, uint threadId);

        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool UnhookWindowsHookEx(IntPtr hook);

        [DllImport("user32.dll")]
        private static extern IntPtr CallNextHookEx(IntPtr hook, int nCode, IntPtr wParam, IntPtr lParam);

        [DllImport("user32.dll")]
        private static extern short GetAsyncKeyState(int nVirtKey);

        [DllImport("user32.dll")]
        private static extern IntPtr GetForegroundWindow();

        [DllImport("user32.dll")]
        private static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint processId);

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
        private static extern IntPtr GetModuleHandle(string moduleName);

        private const uint GA_ROOT = 2;

        [DllImport("user32.dll")]
        private static extern IntPtr GetAncestor(IntPtr hWnd, uint gaFlags);

        private static IntPtr _hook;
        private static LowLevelKeyboardProc _proc;
        private static Window _window;
        private static IntPtr _mainHwnd;
        private static Action<string> _onAction;
        private static Func<bool> _isIrEditing;
        private static Func<bool> _isAnyEditing;
        private static Func<bool> _editCtrlKInsertsLink;

        /// <summary>在主窗口 Loaded 之后调用一次。</summary>
        public static void Install(
            Window window,
            Action<string> onAction,
            Func<bool> isIrEditing = null,
            Func<bool> isAnyEditing = null,
            Func<bool> editCtrlKInsertsLink = null)
        {
            if (_hook != IntPtr.Zero || window == null || onAction == null) return;

            _window = window;
            _mainHwnd = new WindowInteropHelper(window).Handle;
            _onAction = onAction;
            _isIrEditing = isIrEditing;
            _isAnyEditing = isAnyEditing;
            _editCtrlKInsertsLink = editCtrlKInsertsLink;
            _proc = Callback;

            try
            {
                _hook = SetWindowsHookEx(WH_KEYBOARD_LL, _proc, GetModuleHandle(null), 0);
                if (_hook == IntPtr.Zero)
                    Log.Error("安装键盘钩子失败，error=" + Marshal.GetLastWin32Error(), null);
                else
                    Log.Info("已安装低级键盘钩子（正文焦点下快捷键可用）");
            }
            catch (Exception ex)
            {
                Log.Error("安装键盘钩子异常", ex);
            }
        }

        public static void Uninstall()
        {
            if (_hook != IntPtr.Zero)
            {
                try { UnhookWindowsHookEx(_hook); }
                catch (Exception) { }
                _hook = IntPtr.Zero;
            }
            _window = null;
            _mainHwnd = IntPtr.Zero;
            _onAction = null;
            _isIrEditing = null;
            _isAnyEditing = null;
            _editCtrlKInsertsLink = null;
            _proc = null;
        }

        private static IntPtr Callback(int nCode, IntPtr wParam, IntPtr lParam)
        {
            try
            {
                uint message = (uint)wParam.ToInt64();
                if (nCode >= 0 && (message == WM_KEYDOWN || message == WM_SYSKEYDOWN) && IsMainWindowForeground())
                {
                    KBDLLHOOKSTRUCT data = (KBDLLHOOKSTRUCT)Marshal.PtrToStructure(lParam, typeof(KBDLLHOOKSTRUCT));
                    bool ctrl = (GetAsyncKeyState(VK_CONTROL) & 0x8000) != 0;
                    bool shift = (GetAsyncKeyState(VK_SHIFT) & 0x8000) != 0;
                    bool alt = (GetAsyncKeyState(VK_MENU) & 0x8000) != 0;
                    bool inIr = _isIrEditing != null && _isIrEditing();
                    bool isEditing = _isAnyEditing != null ? _isAnyEditing() : inIr;
                    bool ctrlKLink = _editCtrlKInsertsLink == null || _editCtrlKInsertsLink();

                    string action = MapKey(data.vkCode, ctrl, shift, alt, isEditing, inIr, ctrlKLink);
                    if (action != null)
                    {
                        Post(action);
                        return (IntPtr)1;
                    }
                }
            }
            catch (Exception ex)
            {
                Log.Error("键盘钩子处理失败", ex);
            }

            return CallNextHookEx(_hook, nCode, wParam, lParam);
        }

        /// <summary>只有主窗口本身是前台（不含设置窗 / 帮助窗 / 批注窗 / 文件对话框）时才抢键。</summary>
        private static bool IsMainWindowForeground()
        {
            IntPtr main = _mainHwnd;
            if (main == IntPtr.Zero) return false;
            IntPtr foreground = GetForegroundWindow();
            if (foreground == IntPtr.Zero) return false;
            if (foreground == main) return true;
            return GetAncestor(foreground, GA_ROOT) == main;
        }

        private static void Post(string action)
        {
            Window window = _window;
            Action<string> handler = _onAction;
            if (window == null || handler == null) return;

            _ = window.Dispatcher.BeginInvoke(new Action(() =>
            {
                try { handler(action); }
                catch (Exception ex) { Log.Error("执行快捷键失败：" + action, ex); }
            }));
        }

        private static string MapKey(int vk, bool ctrl, bool shift, bool alt, bool isEditing, bool inIr, bool editCtrlKInsertsLink)
        {
            // 统一交由 Core 的 ShortcutRegistry 匹配，确保与设置页、速查表及编辑态让位策略 100% 一致
            return MdViewer.Core.ShortcutRegistry.TryMatchApp(vk, ctrl, shift, alt, isEditing, inIr, editCtrlKInsertsLink);
        }
    }
}
