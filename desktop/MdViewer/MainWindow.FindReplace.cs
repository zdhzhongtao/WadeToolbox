using System;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Input;
using MdViewer.Core;

namespace MdViewer
{
    /// <summary>
    /// 查找与替换（Ctrl+H）。
    ///
    /// 查找仍沿用 WebView2 的 Find API（高亮/计数稳定）；替换必须落到源码：
    ///   · 分屏 / 即时渲染：把整篇新源码推回页面，由 sourceChanged 走 400ms 预览防抖；
    ///   · 阅读态：直接改内存里的 _currentText 并重渲染，Ctrl+S 才落盘。
    /// </summary>
    public partial class MainWindow
    {
        private int _replaceCursor;

        private void ReplaceBox_KeyDown(object sender, KeyEventArgs e)
        {
            if (e.Key == Key.Enter)
            {
                e.Handled = true;
                bool all = (Keyboard.Modifiers & ModifierKeys.Shift) == ModifierKeys.Shift;
                _ = ReplaceCurrentAsync(all);
            }
            else if (e.Key == Key.Escape)
            {
                e.Handled = true;
                HideFindBar();
            }
        }

        private void FindReplaceOne_Click(object sender, RoutedEventArgs e) => _ = ReplaceCurrentAsync(false);

        private void FindReplaceAll_Click(object sender, RoutedEventArgs e) => _ = ReplaceCurrentAsync(true);

        private async Task ReplaceCurrentAsync(bool all)
        {
            if (!_session.HasDocument)
            {
                StatusRight.Text = "还没有打开文档";
                return;
            }
            if (_currentKind == KindEpub)
            {
                StatusRight.Text = "EPUB 只读，不能替换";
                return;
            }

            string find = FindBox.Text ?? string.Empty;
            if (find.Length == 0)
            {
                FindBox.Focus();
                return;
            }
            string replacement = ReplaceBox.Text ?? string.Empty;
            bool matchCase = FindCaseToggle != null && FindCaseToggle.IsChecked == true;

            if (_currentMode == ModeRead)
            {
                int count;
                if (all) _replaceCursor = 0;
                string next = all
                    ? TextReplace.ReplaceAll(_currentText ?? string.Empty, find, replacement, matchCase, out count)
                    : ReplaceFirstWithCursor(_currentText ?? string.Empty, find, replacement, matchCase, out count);

                if (count == 0)
                {
                    StatusRight.Text = "没有找到要替换的内容";
                    return;
                }

                _currentText = next;
                _editDirty = true;
                Render();
                UpdateEditChrome();
                StatusRight.Text = "已替换 " + count + " 处" + (all ? "（全部）" : string.Empty) + "（Ctrl+S 保存）";
                return;
            }

            string source = await ReadSourceTextAsync();
            if (source == null)
            {
                StatusRight.Text = "读不到当前源码，替换取消了";
                return;
            }

            int replaced;
            if (all) _replaceCursor = 0;
            string result = all
                ? TextReplace.ReplaceAll(source, find, replacement, matchCase, out replaced)
                : ReplaceFirstWithCursor(source, find, replacement, matchCase, out replaced);

            if (replaced == 0)
            {
                StatusRight.Text = "没有找到要替换的内容";
                return;
            }

            PostToPage("setSourceText", result);
            _editDirty = true;
            UpdateEditChrome();
            SyncWatchForEdit();
            StatusRight.Text = "已替换 " + replaced + " 处" + (all ? "（全部）" : string.Empty);

            // 等 400ms 预览防抖把新 DOM 渲染出来，再让 WebView2 Find 重新计数/高亮。
            await Task.Delay(650);
            if (FindBar != null && FindBar.Visibility == Visibility.Visible && FindBox != null && !string.IsNullOrEmpty(FindBox.Text))
                StartFind();
        }

        /// <summary>逐个替换：从上次替换位置继续；到末尾后回到开头再找一次。</summary>
        private string ReplaceFirstWithCursor(string text, string find, string replacement, bool matchCase, out int count)
        {
            int found;
            string result = TextReplace.ReplaceFirst(text, find, replacement, matchCase, _replaceCursor, out found);
            if (found < 0 && _replaceCursor > 0)
            {
                _replaceCursor = 0;
                result = TextReplace.ReplaceFirst(text, find, replacement, matchCase, 0, out found);
            }

            if (found < 0)
            {
                count = 0;
                return text;
            }

            _replaceCursor = found + (replacement ?? string.Empty).Length;
            count = 1;
            return result;
        }
    }
}
