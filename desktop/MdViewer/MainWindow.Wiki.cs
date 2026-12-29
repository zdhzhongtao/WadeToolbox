using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using MdViewer.Core;

namespace MdViewer
{
    /// <summary>
    /// Wiki 双链与反向链接：[[目标]] 打开/新建 Markdown，文末列出引用当前文档的文件。
    /// </summary>
    public partial class MainWindow
    {
        private string _pendingWikiAnchor;
        private CancellationTokenSource _backlinksCts;
        private bool _backlinksEverCompleted;
        private bool _pageHasBacklinks;

        private void CancelBacklinks()
        {
            var cts = _backlinksCts;
            _backlinksCts = null;
            if (cts == null) return;
            try { cts.Cancel(); } catch (Exception) { }
            try { cts.Dispose(); } catch (Exception) { }
        }

        private string CurrentDocumentDirectory()
        {
            if (!string.IsNullOrWhiteSpace(_currentPath))
            {
                try
                {
                    string dir = Path.GetDirectoryName(_currentPath);
                    if (!string.IsNullOrWhiteSpace(dir)) return dir;
                }
                catch (Exception) { }
            }
            string root = FolderRootForPath(_currentPath);
            if (!string.IsNullOrWhiteSpace(root)) return root;
            if (!string.IsNullOrWhiteSpace(App.Settings.LastDir) && Directory.Exists(App.Settings.LastDir))
                return App.Settings.LastDir;
            return App.DataDir;
        }

        private void OpenWikiTarget(string target)
        {
            string raw = (target ?? string.Empty).Trim();
            if (raw.Length == 0) return;

            string fragment = null;
            int hash = raw.IndexOf('#');
            if (hash >= 0)
            {
                fragment = raw.Substring(hash + 1).Trim();
                raw = raw.Substring(0, hash).Trim();
            }
            if (raw.Length == 0) return;

            string baseDir = CurrentDocumentDirectory();
            string resolved = WikiLinks.ResolveTarget(baseDir, raw);
            if (resolved == null)
            {
                foreach (string root in EffectiveFolderRoots())
                {
                    if (!Directory.Exists(root)) continue;
                    resolved = WikiLinks.ResolveTarget(root, raw);
                    if (resolved != null) break;
                }
            }

            if (resolved != null)
            {
                string anchor = string.IsNullOrWhiteSpace(fragment) ? null : HeadingAnchors.Slug(fragment);
                if (NoteStore.SamePath(resolved, _currentPath))
                {
                    if (!string.IsNullOrEmpty(anchor)) PostToPage("scrollTo", anchor);
                    return;
                }
                _pendingWikiAnchor = anchor;
                OpenFile(resolved, true);
                return;
            }

            if (WikiLinks.IsUnsafeTarget(baseDir, raw))
            {
                StatusRight.Text = "已拦截越界或不安全的 Wiki 链接（仅限当前文档目录内）：" + raw;
                AppDialog.Warn(this, "这个 Wiki 链接指向当前目录之外或包含不安全的路径，已拒绝打开：\n" + raw, "链接已拦截");
                return;
            }

            string newPath = WikiLinks.SafeNewDocumentPath(baseDir, raw);
            if (newPath == null)
            {
                AppDialog.Warn(this, "这个 Wiki 链接的名称不合法或超出了当前目录：\n" + raw, "无法新建");
                return;
            }

            if (!AppDialog.Confirm(this,
                "目标文档不存在：\n" + raw + "\n\n是否在当前目录新建？\n" + newPath,
                "新建文档", "新建", "取消", AppDialogIcon.Question))
                return;

            try
            {
                string dir = Path.GetDirectoryName(newPath);
                if (!string.IsNullOrWhiteSpace(dir)) Directory.CreateDirectory(dir);
                if (!File.Exists(newPath))
                    File.WriteAllText(newPath, "# " + Path.GetFileNameWithoutExtension(newPath) + "\n\n",
                        new UTF8Encoding(false));

                WikiLinks.InvalidateCache(newPath);
                _pendingWikiAnchor = string.IsNullOrWhiteSpace(fragment) ? null : HeadingAnchors.Slug(fragment);
                OpenFile(newPath, true);
                StatusRight.Text = "已新建并打开：" + Path.GetFileName(newPath);
            }
            catch (Exception ex)
            {
                Log.Error("新建 Wiki 目标失败", ex);
                AppDialog.Error(this, "新建目标文档失败：" + ex.Message, "出错了");
            }
        }

        private void OpenBacklink(string path)
        {
            if (string.IsNullOrWhiteSpace(path)) return;
            string full;
            try { full = Path.GetFullPath(path.Replace('/', '\\')); }
            catch (Exception) { return; }

            if (!File.Exists(full))
            {
                StatusRight.Text = "反向链接指向的文件不存在：" + full;
                return;
            }

            if (IsReadableDocument(full)) OpenFile(full, true);
            else OpenLinkedFile(full);
        }

        private async Task RefreshBacklinksAsync()
        {
            CancelBacklinks();
            if (_currentMode != ModeRead || _currentKind != KindMarkdown || string.IsNullOrEmpty(_currentPath))
            {
                if (_pageHasBacklinks)
                {
                    _pageHasBacklinks = false;
                    PostToPage("backlinks", string.Empty);
                }
                return;
            }

            string path = _currentPath;
            string root = FolderRootForPath(path) ?? (Path.GetDirectoryName(path) ?? App.DataDir);

            var cts = new CancellationTokenSource();
            _backlinksCts = cts;
            CancellationToken token = cts.Token;

            IReadOnlyList<Backlink> links;
            try
            {
                // 首次冷启动给首屏更充裕的静默窗口（650ms），后续切页 260ms 防抖；
                // 当前文档属于已建索引书库时秒级读内存索引，不在书库内回退原有目录扫描。
                int delayMs = _backlinksEverCompleted ? 260 : 650;
                await Task.Delay(delayMs, token);
                if (token.IsCancellationRequested || !NoteStore.SamePath(path, _currentPath) || _currentMode != ModeRead)
                    return;
                links = await Task.Run<IReadOnlyList<Backlink>>(() =>
                {
                    if (_workspaceIndex.ContainsRootFor(path) && _workspaceIndex.DocumentCount > 0)
                        return _workspaceIndex.GetBacklinks(path);
                    return WikiLinks.FindBacklinks(path, root, 200, token);
                }, token);
            }
            catch (OperationCanceledException)
            {
                return;
            }
            catch (Exception ex)
            {
                Log.Error("扫描反向链接失败", ex);
                return;
            }

            if (token.IsCancellationRequested || !NoteStore.SamePath(path, _currentPath) || _currentMode != ModeRead) return;
            _backlinksEverCompleted = true;
            string html = WikiLinks.RenderBacklinksHtml(links);
            if (html.Length == 0 && !_pageHasBacklinks) return;
            _pageHasBacklinks = html.Length > 0;
            PostToPage("backlinks", html);
        }
    }
}
