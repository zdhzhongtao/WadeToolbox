using System;
using System.Windows;
using System.Windows.Input;

namespace MdViewer
{
    /// <summary>
    /// 快捷键的唯一入口。
    ///
    /// 有两个来源：
    ///   1) WPF 自己的 PreviewKeyDown（焦点在工具栏 / 侧栏时）；
    ///   2) 页面通过 postMessage 转发过来的按键（焦点在正文时）。
    ///
    /// 为什么需要第 2 条：WebView2 是原生子窗口，键盘消息不会冒泡到 WPF 的
    /// Window.PreviewKeyDown。0.5.x 里只要在正文点一下，Ctrl+F / F5 / F11 就全失效。
    /// </summary>
    public partial class MainWindow
    {
        /// <summary>执行一个快捷键动作；返回 false 表示这次不处理（例如 Esc 时没东西可关）。</summary>
        private bool HandleShortcut(string action)
        {
            switch (action)
            {
                case "newDoc":
                    _ = NewDocumentAsync();
                    return true;
                case "quickSwitch":
                    OpenPalette(string.Empty);
                    return true;
                case "commandPalette":
                    OpenPalette(">");
                    return true;
                case "reopenTab":
                    _ = ReopenLastClosedTabAsync();
                    return true;
                case "shortcutsHelp":
                    OpenShortcutsPopup();
                    return true;
                case "pinWindow":
                    ToggleTopmost();
                    return true;
                case "closeTab":
                    _ = CloseCurrentTabAsync();
                    return true;
                case "nextTab":
                    _ = SwitchRelativeTabAsync(1);
                    return true;
                case "prevTab":
                    _ = SwitchRelativeTabAsync(-1);
                    return true;
                case "copyRich":
                    _ = CopyRichTextAsync();
                    return true;
                case "pastePlain":
                    PastePlainText();
                    return true;
                case "open":
                    Open_Click(null, new RoutedEventArgs());
                    return true;
                case "recent":
                    Recent_Click(null, new RoutedEventArgs());
                    return true;
                case "find":
                    ShowFindBar(false);
                    return true;
                case "findReplace":
                    ShowFindBar(true);
                    return true;
                case "gotoLine":
                    if (!_session.HasDocument)
                    {
                        StatusRight.Text = "还没有打开文档";
                        return true;
                    }
                    int totalLines = 1;
                    if (!string.IsNullOrEmpty(_currentText))
                    {
                        foreach (char ch in _currentText)
                            if (ch == '\n') totalLines++;
                    }
                    PostObjectToPage("gotoLine", new { totalLines = totalLines });
                    return true;
                case "exportPdf":
                    ExportPdf_Click(null, new RoutedEventArgs());
                    return true;
                case "exportPng":
                    ExportPng_Click(null, new RoutedEventArgs());
                    return true;
                case "settings":
                    Settings_Click(null, new RoutedEventArgs());
                    return true;
                case "toc":
                    TocToggle.IsChecked = TocToggle.IsChecked != true;
                    UpdateChrome();
                    return true;
                case "theme":
                    Theme_Click(null, new RoutedEventArgs());
                    return true;
                case "wide":
                    SetWideMode(!App.Settings.WideMode);
                    return true;
                case "speak":
                    ToggleSpeak();
                    return true;
                case "bookmark":
                    AddBookmark();
                    return true;
                case "editor":
                    OpenInExternalEditor();
                    return true;
                case "fontUp":
                    ChangeFontSize(1);
                    return true;
                case "fontDown":
                    ChangeFontSize(-1);
                    return true;
                case "fontReset":
                    ChangeFontSize(16 - App.Settings.FontSize);
                    return true;
                case "zen":
                    ToggleZenMode();
                    return true;
                case "slideshow":
                    ToggleSlideshow();
                    return true;
                case "back":
                    Back_Click(null, new RoutedEventArgs());
                    return true;
                case "forward":
                    Forward_Click(null, new RoutedEventArgs());
                    return true;
                case "reload":
                    if (string.IsNullOrEmpty(_currentPath)) return false;
                    _ = ReloadCurrentAsync(false);
                    return true;
                case "mode":
                    OpenModeMenu();
                    return true;
                case "save":
                    _ = SaveAsync(false);
                    return true;
                case "escape":
                    if (CloseOpenAuxPopups()) return true;
                    if (FindBar != null && FindBar.Visibility == Visibility.Visible)
                    {
                        HideFindBar();
                        return true;
                    }
                    if (IsZenMode)
                    {
                        ToggleZenMode();
                        return true;
                    }
                    return false;
                default:
                    if (action != null && action.StartsWith("tab:", StringComparison.Ordinal))
                    {
                        int idx;
                        if (int.TryParse(action.Substring(4), out idx))
                        {
                            _ = SwitchTabByIndexAsync(idx);
                            return true;
                        }
                    }
                    return false;
            }
        }

        /// <summary>把 WPF 键盘事件翻译成动作名；必须检查 !alt 避免劫持国际键盘 AltGr。</summary>
        private static string ShortcutActionFor(KeyEventArgs e)
        {
            bool ctrl = (Keyboard.Modifiers & ModifierKeys.Control) == ModifierKeys.Control;
            bool shift = (Keyboard.Modifiers & ModifierKeys.Shift) == ModifierKeys.Shift;
            bool alt = (Keyboard.Modifiers & ModifierKeys.Alt) == ModifierKeys.Alt;
            Key key = e.Key == Key.System ? e.SystemKey : e.Key;

            if (ctrl && !alt && shift)
            {
                switch (key)
                {
                    case Key.P: return "commandPalette";
                    case Key.T: return "reopenTab";
                    case Key.E: return "editor";
                    case Key.D: return "theme";
                    case Key.W: return "wide";
                    case Key.R: return "speak";
                    case Key.B: return "bookmark";
                    case Key.S: return "exportPng";
                    case Key.M: return "mode";
                    case Key.C: return "copyRich";
                    case Key.V: return "pastePlain";
                    case Key.Tab: return "prevTab";
                }
                return null;
            }

            if (ctrl && !alt)
            {
                switch (key)
                {
                    case Key.N: return "newDoc";
                    case Key.K: return "quickSwitch";
                    case Key.OemQuestion: return "shortcutsHelp";
                    case Key.W: return "closeTab";
                    case Key.Tab: return "nextTab";
                    case Key.O: return "open";
                    case Key.F: return "find";
                    case Key.H: return "findReplace";
                    case Key.G: return "gotoLine";
                    case Key.P: return "exportPdf";
                    case Key.S: return "save";
                    case Key.E: return "recent";
                    case Key.OemComma: return "settings";
                    case Key.T: return "toc";
                    case Key.OemPlus:
                    case Key.Add: return "fontUp";
                    case Key.OemMinus:
                    case Key.Subtract: return "fontDown";
                    case Key.D0:
                    case Key.NumPad0: return "fontReset";
                    case Key.D1: return "tab:0";
                    case Key.D2: return "tab:1";
                    case Key.D3: return "tab:2";
                    case Key.D4: return "tab:3";
                    case Key.D5: return "tab:4";
                    case Key.D6: return "tab:5";
                    case Key.D7: return "tab:6";
                    case Key.D8: return "tab:7";
                    case Key.D9: return "tab:8";
                }
                return null;
            }

            if (shift && !ctrl && !alt && key == Key.F5) return "slideshow";
            if (key == Key.F11) return "zen";
            if (key == Key.F5) return "reload";
            if (key == Key.Escape) return "escape";
            if (alt && !ctrl && !shift)
            {
                if (key == Key.P) return "pinWindow";
                if (key == Key.Left) return "back";
                if (key == Key.Right) return "forward";
                if (key >= Key.D1 && key <= Key.D9) return "tab:" + (key - Key.D1);
            }
            return null;
        }

        /// <summary>页面转发过来的快捷键。</summary>
        private void HandlePageShortcut(string action)
        {
            if (string.IsNullOrEmpty(action)) return;
            if (action == "insertImageDialog")
            {
                InsertImage_Click(null, new RoutedEventArgs());
                return;
            }
            if (!HandleShortcut(action))
            {
                // Esc 在页面上还有自己的用途（关灯泡/气泡），这里不处理就什么都不做
            }
        }
    }
}
