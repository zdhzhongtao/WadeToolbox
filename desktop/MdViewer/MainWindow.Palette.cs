using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Threading;
using MdViewer.Core;
using Microsoft.Web.WebView2.Core;

namespace MdViewer
{
    /// <summary>命令面板 / 工作区快切里的一条候选项。</summary>
    public sealed class PaletteItem
    {
        public string Kind { get; set; }        // file / command / theme / heading
        public string Title { get; set; }
        public string Subtitle { get; set; }
        public string Badge { get; set; }       // 快捷键或分类角标
        public Visibility BadgeVisibility => string.IsNullOrWhiteSpace(Badge) ? Visibility.Collapsed : Visibility.Visible;
        public string Payload { get; set; }     // 文件路径 / 主题 id / 标题锚点
        public Action Execute { get; set; }
        public int Score { get; set; }
    }

    /// <summary>
    /// v0.7.0 效率与阅读微交互：
    ///   · 统一命令面板 / 工作区文件快切（Ctrl+K / Ctrl+Shift+P / @ 大纲）
    ///   · 「Aa 阅读外观浮层」（字号 / 行高 / 段距 / 栏宽 / 中英留白 / 代码行号 / 20 套双列主题）
    ///   · 状态栏详细统计浮层、快捷键速查面板（Ctrl+/）、窗口置顶（Alt+P）
    ///   · 阅读态任务框勾选回写、定制 WebView2 右键菜单
    /// </summary>
    public partial class MainWindow
    {
        private readonly List<PaletteItem> _paletteAll = new List<PaletteItem>();
        private List<string> _workspaceFileCache = new List<string>();
        private List<string> _workspaceFileCacheRoots = new List<string>();
        private DateTime _workspaceCacheStamp = DateTime.MinValue;
        private bool _suppressAppearanceSync;
        private DispatcherTimer _appearanceSaveTimer;
        private bool _suppressSelfTaskWatch;

        // ───────────────────────── 命令面板与工作区快切 ─────────────────────────

        private void OpenPalette(string initialPrefix)
        {
            if (!EnsurePalettePopup()) return;

            HideAuxPopups(except: PalettePopup);

            PalettePopup.PlacementTarget = ContentGrid;
            PalettePopup.Placement = System.Windows.Controls.Primitives.PlacementMode.Relative;
            double hostW = ContentGrid != null && ContentGrid.ActualWidth > 0 ? ContentGrid.ActualWidth : ActualWidth;
            double popW = 620;
            PalettePopup.HorizontalOffset = Math.Max(12, (hostW - popW) / 2);
            PalettePopup.VerticalOffset = 14;

            if (PaletteScopeNotebook != null)
            {
                string curRoot = FolderRootForPath(_currentPath);
                PaletteScopeNotebook.IsEnabled = !string.IsNullOrWhiteSpace(curRoot) || !string.IsNullOrWhiteSpace(_currentPath);
                PaletteScopeNotebook.ToolTip = !string.IsNullOrWhiteSpace(curRoot)
                    ? "仅搜索当前笔记本：" + Path.GetFileName(curRoot.TrimEnd('\\', '/'))
                    : "仅搜索当前文档所在目录";
            }

            PaletteInput.Text = initialPrefix ?? string.Empty;
            PaletteInput.CaretIndex = PaletteInput.Text.Length;
            RefreshPaletteItems(PaletteInput.Text);

            PalettePopup.IsOpen = true;
            Dispatcher.BeginInvoke(new Action(() =>
            {
                PaletteInput.Focus();
                PaletteInput.CaretIndex = PaletteInput.Text.Length;
            }), DispatcherPriority.Input);

            // 若当前有书库文件夹，走增量索引（首次为空时触发后台刷新，支持全量文件不再硬限 500）
            List<string> roots = EffectiveFolderRoots().Where(Directory.Exists).ToList();
            if (roots.Count > 0)
            {
                bool sameRoots = roots.Count == _workspaceFileCacheRoots.Count;
                for (int i = 0; sameRoots && i < roots.Count; i++)
                {
                    if (!string.Equals(roots[i], _workspaceFileCacheRoots[i], StringComparison.OrdinalIgnoreCase))
                        sameRoots = false;
                }
                bool stale = !sameRoots || _workspaceIndex.DocumentCount == 0 || (DateTime.UtcNow - _workspaceCacheStamp).TotalSeconds > 20;
                if (stale) _ = RefreshWorkspaceFileCacheAsync(roots);
            }
        }

        private async Task RefreshWorkspaceFileCacheAsync(List<string> roots)
        {
            try
            {
                await _workspaceIndex.BuildOrRefreshAsync(roots);
                List<IndexedDocument> indexed = _workspaceIndex.ListFiles(null, 2000);
                var files = new List<string>(indexed.Count);
                foreach (var doc in indexed) files.Add(doc.Path);

                _workspaceFileCache = files;
                _workspaceFileCacheRoots = new List<string>(roots);
                _workspaceCacheStamp = DateTime.UtcNow;
                if (PalettePopup != null && PalettePopup.IsOpen && PaletteInput != null)
                {
                    string q = PaletteInput.Text ?? string.Empty;
                    if (!q.StartsWith(">") && !q.StartsWith("@"))
                        RefreshPaletteItems(q);
                }
            }
            catch (Exception ex)
            {
                Log.Error("刷新工作区文件索引失败", ex);
            }
        }

        private void PaletteInput_TextChanged(object sender, TextChangedEventArgs e)
        {
            RefreshPaletteItems(PaletteInput != null ? PaletteInput.Text : string.Empty);
        }

        private void PaletteOption_Changed(object sender, RoutedEventArgs e)
        {
            if (PaletteInput == null || PalettePopup == null || !PalettePopup.IsOpen) return;
            RefreshPaletteItems(PaletteInput.Text ?? string.Empty);
        }

        private SearchOptions CurrentPaletteSearchOptions()
        {
            return new SearchOptions
            {
                CaseSensitive = PaletteCaseToggle != null && PaletteCaseToggle.IsChecked == true,
                UseRegex = PaletteRegexToggle != null && PaletteRegexToggle.IsChecked == true,
                Fuzzy = PaletteFuzzyToggle == null || PaletteFuzzyToggle.IsChecked == true
            };
        }

        private string CurrentPaletteScopeRoot()
        {
            if (PaletteScopeNotebook == null || PaletteScopeNotebook.IsChecked != true)
                return null;
            string root = FolderRootForPath(_currentPath);
            if (!string.IsNullOrWhiteSpace(root)) return root;
            return !string.IsNullOrWhiteSpace(_currentPath) ? Path.GetDirectoryName(_currentPath) : null;
        }

        private void RefreshPaletteItems(string rawQuery)
        {
            if (PaletteList == null) return;
            string raw = rawQuery ?? string.Empty;
            string trimmed = raw.TrimStart();
            SearchOptions opts = CurrentPaletteSearchOptions();
            string scopeRoot = CurrentPaletteScopeRoot();
            bool contentToggle = PaletteContentToggle != null && PaletteContentToggle.IsChecked == true;

            if (opts.UseRegex)
            {
                string checkPattern = trimmed;
                if (checkPattern.StartsWith(">", StringComparison.Ordinal)
                    || checkPattern.StartsWith("@", StringComparison.Ordinal)
                    || checkPattern.StartsWith("#", StringComparison.Ordinal)
                    || checkPattern.StartsWith("!", StringComparison.Ordinal)
                    || checkPattern.StartsWith("?", StringComparison.Ordinal))
                    checkPattern = checkPattern.Substring(1).Trim();

                if (checkPattern.Length > 0 && !SearchMatcher.TryValidateRegex(checkPattern, opts.CaseSensitive, out _, out string rxErr))
                {
                    if (PaletteHint != null) PaletteHint.Text = rxErr;
                    _paletteAll.Clear();
                    PaletteList.ItemsSource = null;
                    if (PaletteEmpty != null) PaletteEmpty.Visibility = Visibility.Visible;
                    return;
                }
            }

            List<PaletteItem> candidates;
            string keyword;
            bool alreadyFilteredByIndex = false;

            if (trimmed.StartsWith(">", StringComparison.Ordinal))
            {
                keyword = trimmed.Substring(1).Trim();
                candidates = BuildCommandPaletteItems();
                if (PaletteHint != null) PaletteHint.Text = "命令模式 · 输入关键字筛选命令或主题";
            }
            else if (trimmed.StartsWith("@", StringComparison.Ordinal))
            {
                keyword = trimmed.Substring(1).Trim();
                candidates = BuildHeadingPaletteItems();
                if (PaletteHint != null) PaletteHint.Text = "大纲跳转 · 输入标题关键字直达章节";
            }
            else if (trimmed.StartsWith("#", StringComparison.Ordinal))
            {
                keyword = trimmed.Substring(1).Trim();
                candidates = BuildTagPaletteItems(keyword, scopeRoot);
                if (PaletteHint != null) PaletteHint.Text = "标签筛选 · 选择标签查看归类文档，或直接打开匹配文档";
            }
            else if (trimmed.StartsWith("!", StringComparison.Ordinal))
            {
                keyword = trimmed.Substring(1).Trim();
                if (keyword.StartsWith("todo", StringComparison.OrdinalIgnoreCase))
                    keyword = keyword.Substring(4).Trim();
                candidates = BuildTaskPaletteItems(scopeRoot);
                if (PaletteHint != null) PaletteHint.Text = "跨书库待办 · 回车打开原文档并跳至任务行";
            }
            else if (trimmed.StartsWith("?", StringComparison.Ordinal) || contentToggle)
            {
                keyword = trimmed.StartsWith("?", StringComparison.Ordinal) ? trimmed.Substring(1).Trim() : trimmed.Trim();
                candidates = BuildContentSearchPaletteItems(keyword, scopeRoot, opts);
                alreadyFilteredByIndex = true;
                string scopeLabel = scopeRoot != null ? "当前笔记本" : "全库";
                if (PaletteHint != null) PaletteHint.Text = "全文检索（" + scopeLabel + "）· 回车打开文档并定位命中词";
            }
            else
            {
                keyword = trimmed.Trim();
                candidates = BuildFilePaletteItems(scopeRoot);
                string scopeLabel = scopeRoot != null ? "当前笔记本" : "全库";
                if (PaletteHint != null) PaletteHint.Text = "文档快切（" + scopeLabel + "）· > 命令 · @ 大纲 · # 标签 · ! 待办 · ? 全文";
            }

            var filtered = new List<PaletteItem>();
            if (alreadyFilteredByIndex)
            {
                filtered.AddRange(candidates);
            }
            else
            {
                foreach (var item in candidates)
                {
                    int score = SearchMatcher.Score(item.Title, item.Subtitle, item.Badge, keyword, opts);
                    if (score < 0) continue;
                    item.Score = score;
                    filtered.Add(item);
                }

                if (keyword.Length > 0)
                {
                    filtered.Sort((a, b) =>
                    {
                        int cmp = b.Score.CompareTo(a.Score);
                        return cmp != 0 ? cmp : string.Compare(a.Title, b.Title, StringComparison.CurrentCultureIgnoreCase);
                    });
                }
            }

            if (filtered.Count > 50) filtered.RemoveRange(50, filtered.Count - 50);

            _paletteAll.Clear();
            _paletteAll.AddRange(filtered);
            PaletteList.ItemsSource = null;
            PaletteList.ItemsSource = _paletteAll;
            if (PaletteEmpty != null)
                PaletteEmpty.Visibility = _paletteAll.Count == 0 ? Visibility.Visible : Visibility.Collapsed;
            if (_paletteAll.Count > 0)
                PaletteList.SelectedIndex = 0;
        }

        private List<PaletteItem> BuildContentSearchPaletteItems(string keyword, string scopeRoot, SearchOptions opts)
        {
            var items = new List<PaletteItem>();
            if (string.IsNullOrWhiteSpace(keyword)) return items;

            var hits = _workspaceIndex.Search(keyword, new WorkspaceSearchOptions
            {
                RootPath = scopeRoot,
                UseRegex = opts.UseRegex,
                CaseSensitive = opts.CaseSensitive,
                Fuzzy = opts.Fuzzy,
                Limit = 50
            });
            foreach (var hit in hits)
            {
                string path = hit.Path;
                string q = keyword;
                items.Add(new PaletteItem
                {
                    Kind = "content",
                    Title = string.IsNullOrWhiteSpace(hit.Title) ? hit.FileName : hit.Title,
                    Subtitle = hit.Snippet,
                    Badge = hit.RelativePath,
                    Payload = path,
                    Score = hit.Score,
                    Execute = () => _ = OpenFolderSearchResultWithTermAsync(path, q, opts.CaseSensitive)
                });
            }
            return items;
        }

        private async Task OpenFolderSearchResultWithTermAsync(string path, string term, bool caseSensitive)
        {
            if (string.IsNullOrEmpty(path)) return;
            await OpenFileAsync(path, true);
            if (!string.IsNullOrEmpty(term) && _webReady)
            {
                await Task.Delay(240);
                if (EnsureFindBar())
                {
                    FindBar.Visibility = Visibility.Visible;
                    FindReplaceRow.Visibility = Visibility.Collapsed;
                    if (FindCaseToggle != null) FindCaseToggle.IsChecked = caseSensitive;
                    _suppressFind = true;
                    FindBox.Text = term;
                    _suppressFind = false;
                    StartFind();
                }
            }
        }

        private List<PaletteItem> BuildFilePaletteItems(string scopeRoot = null)
        {
            var items = new List<PaletteItem>();
            var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

            bool InScope(string p)
            {
                if (string.IsNullOrWhiteSpace(scopeRoot)) return true;
                return IsPathUnderDirectory(p, scopeRoot) || NoteStore.SamePath(p, scopeRoot);
            }

            // 1. 已打开标签优先
            foreach (var tab in _tabs)
            {
                if (string.IsNullOrWhiteSpace(tab.Path) || !InScope(tab.Path) || !seen.Add(tab.Path)) continue;
                string p = tab.Path;
                items.Add(new PaletteItem
                {
                    Kind = "file",
                    Title = Path.GetFileName(p),
                    Subtitle = Path.GetDirectoryName(p) ?? string.Empty,
                    Badge = NoteStore.SamePath(p, _currentPath) ? "当前标签" : "已打开",
                    Payload = p,
                    Execute = () => OpenFile(p, false)
                });
            }

            // 2. 最近打开
            foreach (var entry in App.Settings.RecentEntries)
            {
                if (entry == null || string.IsNullOrWhiteSpace(entry.Path) || !File.Exists(entry.Path)) continue;
                if (!InScope(entry.Path) || !seen.Add(entry.Path)) continue;
                string p = entry.Path;
                items.Add(new PaletteItem
                {
                    Kind = "file",
                    Title = Path.GetFileName(p),
                    Subtitle = Path.GetDirectoryName(p) ?? string.Empty,
                    Badge = "最近",
                    Payload = p,
                    Execute = () => OpenFile(p, true)
                });
            }

            // 3. 当前书库文件夹（直接读增量索引，支持数千级文档不再硬限 500）
            IReadOnlyList<IndexedDocument> indexedDocs = _workspaceIndex.DocumentCount > 0
                ? _workspaceIndex.ListFiles(null, 2000)
                : null;
            if (indexedDocs != null && indexedDocs.Count > 0)
            {
                foreach (var doc in indexedDocs)
                {
                    if (doc == null || string.IsNullOrWhiteSpace(doc.Path) || !InScope(doc.Path) || !seen.Add(doc.Path)) continue;
                    string p = doc.Path;
                    items.Add(new PaletteItem
                    {
                        Kind = "file",
                        Title = doc.FileName,
                        Subtitle = doc.RelativePath,
                        Badge = "书库",
                        Payload = p,
                        Execute = () => OpenFile(p, true)
                    });
                }
            }
            else
            {
                foreach (string file in _workspaceFileCache)
                {
                    if (string.IsNullOrWhiteSpace(file) || !InScope(file) || !seen.Add(file)) continue;
                    string p = file;
                    string rel = WorkspaceRelativePath(p);
                    items.Add(new PaletteItem
                    {
                        Kind = "file",
                        Title = Path.GetFileName(p),
                        Subtitle = rel,
                        Badge = "书库",
                        Payload = p,
                        Execute = () => OpenFile(p, true)
                    });
                }
            }

            return items;
        }

        private string WorkspaceRelativePath(string file)
        {
            foreach (string root in _workspaceFileCacheRoots)
            {
                string prefix = root.TrimEnd('\\', '/') + Path.DirectorySeparatorChar;
                if (file.StartsWith(prefix, StringComparison.OrdinalIgnoreCase))
                    return Path.GetRelativePath(root, file);
            }
            return Path.GetDirectoryName(file) ?? string.Empty;
        }

        private List<PaletteItem> BuildHeadingPaletteItems()
        {
            var items = new List<PaletteItem>();
            if (_doc == null || _doc.Toc == null) return items;
            foreach (var h in _doc.Toc)
            {
                string id = h.Id;
                items.Add(new PaletteItem
                {
                    Kind = "heading",
                    Title = h.Text,
                    Subtitle = "H" + h.Level,
                    Badge = "跳转",
                    Payload = id,
                    Execute = () => { if (_webReady && !string.IsNullOrEmpty(id)) PostToPage("scrollTo", id); }
                });
            }
            return items;
        }

        private List<PaletteItem> BuildTagPaletteItems(string keyword, string scopeRoot = null)
        {
            var items = new List<PaletteItem>();
            var tags = _workspaceIndex.GetAllTags();
            foreach (var t in tags)
            {
                string tagName = t.Tag;
                items.Add(new PaletteItem
                {
                    Kind = "tag",
                    Title = "#" + tagName,
                    Subtitle = "在侧栏标签视图中查看该标签下的全部文档",
                    Badge = t.Count + " 篇",
                    Payload = tagName,
                    Execute = () => FilterByTagFromPage(tagName)
                });
            }

            if (!string.IsNullOrWhiteSpace(keyword))
            {
                var exactDocs = _workspaceIndex.GetDocumentsByTag(keyword);
                foreach (var doc in exactDocs)
                {
                    if (!string.IsNullOrWhiteSpace(scopeRoot)
                        && !IsPathUnderDirectory(doc.Path, scopeRoot)
                        && !NoteStore.SamePath(doc.Path, scopeRoot))
                        continue;
                    string path = doc.Path;
                    items.Add(new PaletteItem
                    {
                        Kind = "file",
                        Title = string.IsNullOrWhiteSpace(doc.Title) ? doc.FileName : doc.Title,
                        Subtitle = "#" + keyword + " · " + doc.RelativePath,
                        Badge = "文档",
                        Payload = path,
                        Execute = () => OpenFile(path, true)
                    });
                }
            }
            return items;
        }

        private List<PaletteItem> BuildTaskPaletteItems(string scopeRoot = null)
        {
            var items = new List<PaletteItem>();
            var tasks = _workspaceIndex.GetAllTasks(new WorkspaceTaskFilter { Status = "open", RootPath = scopeRoot, Limit = 200 });
            foreach (var t in tasks)
            {
                string path = t.Path;
                int line = t.Line;
                items.Add(new PaletteItem
                {
                    Kind = "task",
                    Title = t.Text,
                    Subtitle = t.RelativePath + ":" + t.Line,
                    Badge = "待办",
                    Payload = path,
                    Execute = () => _ = OpenTaskLocationAsync(path, line)
                });
            }
            return items;
        }

        private List<PaletteItem> BuildCommandPaletteItems()
        {
            var list = new List<PaletteItem>
            {
                Cmd("新建空白 Markdown 文档", "文件", "Ctrl+N", () => _ = NewDocumentAsync()),
                Cmd("打开文件…", "文件", "Ctrl+O", () => Open_Click(null, new RoutedEventArgs())),
                Cmd("导入外部文档为 Markdown…", "文件", "", () => ImportDocument_Click(null, new RoutedEventArgs())),
                Cmd("批量导入文件夹为 Markdown…", "文件", "", () => BatchImportFolder_Click(null, new RoutedEventArgs())),
                Cmd("跳转到行…", "编辑", "Ctrl+G", () => HandleShortcut("gotoLine")),
                Cmd("插入静态目录", "编辑", "", InsertStaticToc),
                Cmd("打开文件夹（书库）…", "文件", "", () => PickFolder()),
                Cmd("最近打开的文件", "文件", "Ctrl+E", () => Recent_Click(null, new RoutedEventArgs())),
                Cmd("保存当前文档", "文件", "Ctrl+S", () => _ = SaveAsync(false)),
                Cmd("另存为…", "文件", "", () => _ = SaveAsync(true)),
                Cmd("历史版本（时光机）…", "文件", "", () => _ = ShowHistoryDialogAsync()),
                Cmd("工作区变更与快照 (Changes)…", "文件", "", () => OpenChangesDialog()),
                Cmd("拍摄全库快照", "文件", "", () => CaptureWorkspaceSnapshotNow()),
                Cmd("从剪贴板插入图片", "编辑", "", () => PasteClipboardImage()),
                Cmd("清理当前文档未引用附件图片…", "编辑", "", () => _ = CleanOrphanedAssetsAsync()),
                Cmd("重新打开刚关闭的标签", "标签", "Ctrl+Shift+T", () => _ = ReopenLastClosedTabAsync()),
                Cmd("关闭当前标签", "标签", "Ctrl+W", () => _ = CloseCurrentTabAsync()),

                Cmd("切换到「阅读」模式", "模式", "", () => SetModeFromMenu(ModeRead)),
                Cmd("切换到「分屏编辑」模式", "模式", "", () => SetModeFromMenu(ModeSplit)),
                Cmd("切换到「即时渲染」模式（Typora 式）", "模式", "", () => SetModeFromMenu(ModeIr)),

                Cmd("打开「Aa 阅读外观」面板（排版/主题/行高）", "视图", "", () => OpenAppearancePopup()),
                Cmd("显示 / 隐藏左侧栏", "视图", "Ctrl+T", () => HandleShortcut("toc")),
                Cmd("切换宽屏模式", "视图", "Ctrl+Shift+W", () => HandleShortcut("wide")),
                Cmd(App.Settings.CompactTitleBar ? "关闭紧凑一体顶栏" : "开启紧凑一体顶栏", "视图", "", ToggleCompactTitleBar),
                Cmd(App.Settings.MiniTocEnabled ? "关闭右侧悬浮迷你大纲" : "开启右侧悬浮迷你大纲", "视图", "", ToggleMiniToc),
                Cmd(App.Settings.ShowBreadcrumb ? "隐藏顶部路径面包屑" : "显示顶部路径面包屑", "视图", "", ToggleBreadcrumb),
                Cmd(App.Settings.QuietStatusBar ? "关闭静默状态栏降噪" : "开启静默状态栏降噪", "视图", "", ToggleQuietStatusBar),
                Cmd("切换无干扰全屏模式", "视图", "F11", () => HandleShortcut("zen")),
                Cmd("专注段落模式（淡化非当前段落）", "视图", "", ToggleFocusReading),
                Cmd("幻灯片演示", "视图", "Shift+F5", ToggleSlideshow),
                Cmd("自动滚动 1x（慢速）", "视图", "", () => SetAutoScrollSpeed(1)),
                Cmd("自动滚动 2x（中速）", "视图", "", () => SetAutoScrollSpeed(2)),
                Cmd("自动滚动 3x（快速）", "视图", "", () => SetAutoScrollSpeed(3)),
                Cmd("停止自动滚动", "视图", "", () => SetAutoScrollSpeed(0)),
                Cmd(Topmost ? "取消窗口置顶" : "窗口置顶（Always on Top）", "视图", "Alt+P", () => ToggleTopmost()),
                Cmd("浅色 / 深色主题快切", "外观", "Ctrl+Shift+D", () => HandleShortcut("theme")),
                Cmd("正文字号增大", "外观", "Ctrl++", () => ChangeFontSize(1)),
                Cmd("正文字号减小", "外观", "Ctrl+-", () => ChangeFontSize(-1)),
                Cmd("正文字号重置为 16px", "外观", "Ctrl+0", () => ChangeFontSize(16 - App.Settings.FontSize)),
                Cmd("切换中英混排自动留白（盘古之白）", "排版", "", () => ToggleCjkAutoSpace()),
                Cmd("切换代码块行号显示", "排版", "", () => ToggleCodeLineNumbers()),

                Cmd("页内查找", "搜索", "Ctrl+F", () => ShowFindBar(false)),
                Cmd("查找与替换", "搜索", "Ctrl+H", () => ShowFindBar(true)),
                Cmd("复制为富文本（贴 Word / 飞书 / 微信）", "编辑", "Ctrl+Shift+C", () => _ = CopyRichTextAsync()),
                Cmd("复制为公众号格式（内联样式，贴公众号 / 知乎 / 掘金）", "编辑", "", () => _ = CopyForWechatAsync()),
                Cmd("复制为 AI 上下文（带 Token 估算）", "编辑", "", () => _ = CopyForLlmAsync(selectionOnly: false)),
                Cmd("粘贴为纯文本（绕过富文本转换）", "编辑", "Ctrl+Shift+V", PastePlainText),
                Cmd("用外部程序编辑当前文件", "编辑", "Ctrl+Shift+E", () => OpenInExternalEditor()),
                Cmd("重新读取当前文件", "文件", "F5", () => _ = ReloadCurrentAsync(false)),

                Cmd("导出 PDF", "导出", "Ctrl+P", () => ExportPdf_Click(null, new RoutedEventArgs())),
                Cmd("导出长图（PNG）…", "导出", "Ctrl+Shift+S", () => ExportPng_Click(null, new RoutedEventArgs())),
                Cmd("生成金句卡片（PNG）…", "导出", "", () => _ = ExportQuoteCardAsync()),
                Cmd("导出 HTML", "导出", "", () => ExportHtml_Click(null, new RoutedEventArgs())),
                Cmd("导出 Word 文档（.docx）", "导出", "", () => ExportWord_Click(null, new RoutedEventArgs())),
                Cmd("导出笔记与批注为 Markdown", "导出", "", () => ExportNotesMarkdown()),

                Cmd("朗读 / 暂停 / 继续", "工具", "Ctrl+Shift+R", () => ToggleSpeak()),
                Cmd("添加书签", "工具", "Ctrl+Shift+B", () => AddBookmark()),
                Cmd("查看文档统计详情", "工具", "", () => OpenStatsPopup()),
                Cmd("打开 Web 工具箱", "工具", "", () => Toolbox_Click(null, new RoutedEventArgs())),
                Cmd("打开设置窗口", "设置", "Ctrl+,", () => Settings_Click(null, new RoutedEventArgs())),
                Cmd("查看快捷键速查表", "帮助", "Ctrl+/", () => OpenShortcutsPopup())
            };

            // 模板库：每个模板一条命令，和「文件 → 从模板新建」共用同一条新建链路
            foreach (var template in DocumentTemplates.All)
            {
                var t = template;
                list.Add(Cmd("从模板新建：" + t.Name, "文件", "", () => _ = NewDocumentFromTemplateAsync(t)));
            }

            // 把 20 套主题全部纳入命令面板，支持模糊直切
            foreach (var theme in MarkdownThemes.All)
            {
                string id = theme.Id;
                string modeLabel = theme.IsDark ? "深色主题" : "浅色主题";
                list.Add(new PaletteItem
                {
                    Kind = "theme",
                    Title = "切换主题：" + theme.Name,
                    Subtitle = theme.Note,
                    Badge = modeLabel,
                    Payload = id,
                    Execute = () => ApplyThemeChoice(id)
                });
            }
            return list;
        }

        private static PaletteItem Cmd(string title, string category, string shortcut, Action act)
        {
            return new PaletteItem
            {
                Kind = "command",
                Title = title,
                Subtitle = category,
                Badge = shortcut,
                Execute = act
            };
        }

        private void PaletteInput_KeyDown(object sender, KeyEventArgs e)
        {
            if (e.Key == Key.Escape)
            {
                PalettePopup.IsOpen = false;
                e.Handled = true;
            }
            else if (e.Key == Key.Down && PaletteList.Items.Count > 0)
            {
                int next = Math.Min(PaletteList.Items.Count - 1, PaletteList.SelectedIndex + 1);
                PaletteList.SelectedIndex = next;
                PaletteList.ScrollIntoView(PaletteList.SelectedItem);
                e.Handled = true;
            }
            else if (e.Key == Key.Up && PaletteList.Items.Count > 0)
            {
                int prev = Math.Max(0, PaletteList.SelectedIndex - 1);
                PaletteList.SelectedIndex = prev;
                PaletteList.ScrollIntoView(PaletteList.SelectedItem);
                e.Handled = true;
            }
            else if (e.Key == Key.Enter)
            {
                ExecuteSelectedPaletteItem();
                e.Handled = true;
            }
        }

        private void PaletteList_MouseLeftButtonUp(object sender, MouseButtonEventArgs e)
        {
            ExecuteSelectedPaletteItem();
        }

        private void ExecuteSelectedPaletteItem()
        {
            var item = PaletteList?.SelectedItem as PaletteItem;
            if (item == null) return;
            PalettePopup.IsOpen = false;
            try { item.Execute?.Invoke(); }
            catch (Exception ex) { Log.Error("执行命令面板动作失败", ex); }
        }

        // ───────────────────────── 「Aa 阅读外观浮层」与排版实时推送 ─────────────────────────

        private void AppearanceButton_Click(object sender, RoutedEventArgs e)
        {
            if (AppearancePopup != null && AppearancePopup.IsOpen)
            {
                AppearancePopup.IsOpen = false;
                return;
            }
            OpenAppearancePopup();
        }

        private void OpenAppearancePopup()
        {
            if (!EnsureAppearancePopup()) return;
            HideAuxPopups(except: AppearancePopup);
            SyncAppearanceControls();
            RefreshThemeMenu();
            AppearancePopup.IsOpen = true;
        }

        private void SyncAppearanceControls()
        {
            if (ApFontValue == null) return;
            _suppressAppearanceSync = true;
            try
            {
                ApFontValue.Text = App.Settings.FontSize + " px";
                ApLineHeightSlider.Value = App.Settings.LineHeight;
                ApLineHeightValue.Text = App.Settings.LineHeight.ToString("0.00", CultureInfo.InvariantCulture);
                ApParaSlider.Value = App.Settings.ParagraphSpacing;
                ApParaValue.Text = App.Settings.ParagraphSpacing.ToString("0.0", CultureInfo.InvariantCulture) + " em";
                ApWidthSlider.Value = App.Settings.MaxContentWidth;
                ApWidthValue.Text = App.Settings.WideMode ? "铺满窗口" : ((int)App.Settings.MaxContentWidth + " px");
                ApWideToggle.IsChecked = App.Settings.WideMode;
                ApCjkToggle.IsChecked = App.Settings.CjkAutoSpace;
                ApLineNumToggle.IsChecked = App.Settings.CodeLineNumbers;
            }
            finally
            {
                _suppressAppearanceSync = false;
            }
        }

        private void ScheduleAppearanceSave()
        {
            if (_appearanceSaveTimer == null)
            {
                _appearanceSaveTimer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(220) };
                _appearanceSaveTimer.Tick += (s, e) =>
                {
                    _appearanceSaveTimer.Stop();
                    App.SaveSettings();
                };
            }
            _appearanceSaveTimer.Stop();
            _appearanceSaveTimer.Start();
        }

        public void PostTypographyToPage()
        {
            if (!_webReady || _web == null) return;
            PostObjectToPage("typography", new
            {
                lineHeight = App.Settings.LineHeight,
                paraSpacing = App.Settings.ParagraphSpacing,
                cjkAutoSpace = App.Settings.CjkAutoSpace,
                codeLineNumbers = App.Settings.CodeLineNumbers
            });
        }

        private void ApFontDown_Click(object sender, RoutedEventArgs e)
        {
            ChangeFontSize(-1);
            SyncAppearanceControls();
        }

        private void ApFontUp_Click(object sender, RoutedEventArgs e)
        {
            ChangeFontSize(1);
            SyncAppearanceControls();
        }

        private void ApFontReset_Click(object sender, RoutedEventArgs e)
        {
            ChangeFontSize(16 - App.Settings.FontSize);
            SyncAppearanceControls();
        }

        private void ApLineHeight_ValueChanged(object sender, RoutedPropertyChangedEventArgs<double> e)
        {
            if (_suppressAppearanceSync || !IsLoaded) return;
            double v = Math.Round(e.NewValue, 2);
            App.Settings.LineHeight = v;
            if (ApLineHeightValue != null) ApLineHeightValue.Text = v.ToString("0.00", CultureInfo.InvariantCulture);
            PostTypographyToPage();
            ScheduleAppearanceSave();
        }

        private void ApPara_ValueChanged(object sender, RoutedPropertyChangedEventArgs<double> e)
        {
            if (_suppressAppearanceSync || !IsLoaded) return;
            double v = Math.Round(e.NewValue, 2);
            App.Settings.ParagraphSpacing = v;
            if (ApParaValue != null) ApParaValue.Text = v.ToString("0.0", CultureInfo.InvariantCulture) + " em";
            PostTypographyToPage();
            ScheduleAppearanceSave();
        }

        private void ApWidth_ValueChanged(object sender, RoutedPropertyChangedEventArgs<double> e)
        {
            if (_suppressAppearanceSync || !IsLoaded) return;
            double v = Math.Round(e.NewValue / 20.0) * 20.0;
            App.Settings.MaxContentWidth = Math.Max(640, Math.Min(1400, v));
            if (App.Settings.WideMode)
            {
                App.Settings.WideMode = false;
                if (WideToggle != null) WideToggle.IsChecked = false;
                if (ApWideToggle != null) ApWideToggle.IsChecked = false;
                UpdateChrome();
            }
            if (ApWidthValue != null) ApWidthValue.Text = ((int)App.Settings.MaxContentWidth) + " px";
            PostWidthToPage();
            ScheduleAppearanceSave();
        }

        private void ApWideToggle_Click(object sender, RoutedEventArgs e)
        {
            if (_suppressAppearanceSync) return;
            SetWideMode(ApWideToggle.IsChecked == true);
            SyncAppearanceControls();
        }

        private void ApCjkToggle_Click(object sender, RoutedEventArgs e)
        {
            if (_suppressAppearanceSync) return;
            App.Settings.CjkAutoSpace = ApCjkToggle.IsChecked == true;
            App.SaveSettings();
            PostTypographyToPage();
        }

        private void ApLineNumToggle_Click(object sender, RoutedEventArgs e)
        {
            if (_suppressAppearanceSync) return;
            App.Settings.CodeLineNumbers = ApLineNumToggle.IsChecked == true;
            App.SaveSettings();
            PostTypographyToPage();
        }

        private void ToggleCjkAutoSpace()
        {
            App.Settings.CjkAutoSpace = !App.Settings.CjkAutoSpace;
            App.SaveSettings();
            PostTypographyToPage();
            StatusRight.Text = App.Settings.CjkAutoSpace ? "已开启中英混排自动留白" : "已关闭中英混排自动留白";
        }

        private void ToggleCodeLineNumbers()
        {
            App.Settings.CodeLineNumbers = !App.Settings.CodeLineNumbers;
            App.SaveSettings();
            PostTypographyToPage();
            StatusRight.Text = App.Settings.CodeLineNumbers ? "已开启代码块行号" : "已关闭代码块行号";
        }

        private void ApOpenMoreSettings_Click(object sender, RoutedEventArgs e)
        {
            if (AppearancePopup != null) AppearancePopup.IsOpen = false;
            Settings_Click(sender, e);
        }

        // ───────────────────────── 文档统计浮层 / 快捷键速查 / 窗口置顶 ─────────────────────────

        private void StatusStatsButton_Click(object sender, RoutedEventArgs e)
        {
            if (StatsPopup != null && StatsPopup.IsOpen)
            {
                StatsPopup.IsOpen = false;
                return;
            }
            OpenStatsPopup();
        }

        private void OpenStatsPopup()
        {
            if (!_session.HasDocument || !EnsureStatsPopup()) return;
            HideAuxPopups(except: StatsPopup);

            var stats = (_doc != null && _doc.Stats != null) ? _doc.Stats : ReadingStats.Analyze(_currentText);
            int headings = _doc != null && _doc.Toc != null ? _doc.Toc.Count : 0;
            string fileSize = "未保存草稿";
            if (!string.IsNullOrEmpty(_currentPath) && File.Exists(_currentPath))
            {
                long bytes = new FileInfo(_currentPath).Length;
                fileSize = bytes < 1024 ? bytes + " B"
                    : bytes < 1024 * 1024 ? (bytes / 1024.0).ToString("0.1") + " KB"
                    : (bytes / (1024.0 * 1024.0)).ToString("0.2") + " MB";
            }

            StatWordsVal.Text = stats.Words.ToString("N0");
            StatCjkVal.Text = stats.CjkChars.ToString("N0") + " 字";
            StatLatinVal.Text = stats.LatinWords.ToString("N0") + " 词";
            StatCharsVal.Text = stats.Characters.ToString("N0");
            StatLinesVal.Text = stats.Lines.ToString("N0") + " 行 / " + stats.Paragraphs.ToString("N0") + " 段";
            StatHeadingsVal.Text = headings + " 个标题 · " + stats.CodeBlocks + " 个代码块";
            StatTimeVal.Text = stats.Minutes <= 1 ? "约 1 分钟" : "约 " + stats.Minutes + " 分钟";
            StatFileVal.Text = fileSize + " · 进度 " + Math.Round(_liveRatio * 100).ToString("0") + "%";

            StatsPopup.IsOpen = true;
        }

        private void StatusProgressButton_Click(object sender, RoutedEventArgs e)
        {
            if (_webReady) PostToPage("scrollTop", "1");
        }

        private void UpdateProgressIndicator(double ratio)
        {
            if (StatusProgressText == null || StatusProgressButton == null) return;
            if (!_session.HasDocument)
            {
                StatusProgressButton.Visibility = Visibility.Collapsed;
                return;
            }
            StatusProgressButton.Visibility = Visibility.Visible;
            int pct = (int)Math.Round(Math.Max(0, Math.Min(1, ratio)) * 100);
            StatusProgressText.Text = pct + "%";
        }

        private void OpenShortcutsPopup()
        {
            if (!EnsureShortcutsPopup()) return;
            HideAuxPopups(except: ShortcutsPopup);
            if (ShortcutsFilterBox != null) ShortcutsFilterBox.Text = string.Empty;
            if (ShortcutsPopupList != null) ShortcutsPopupList.ItemsSource = ShortcutRegistry.Search(string.Empty);
            ShortcutsPopup.PlacementTarget = ContentGrid;
            ShortcutsPopup.Placement = System.Windows.Controls.Primitives.PlacementMode.Relative;
            double hostW = ContentGrid != null && ContentGrid.ActualWidth > 0 ? ContentGrid.ActualWidth : ActualWidth;
            double hostH = ContentGrid != null && ContentGrid.ActualHeight > 0 ? ContentGrid.ActualHeight : ActualHeight;
            ShortcutsPopup.HorizontalOffset = Math.Max(12, (hostW - 620) / 2);
            ShortcutsPopup.VerticalOffset = Math.Max(12, Math.Min(48, (hostH - 460) / 2));
            ShortcutsPopup.IsOpen = true;
            Dispatcher.BeginInvoke(new Action(() => ShortcutsFilterBox?.Focus()), DispatcherPriority.Input);
        }

        private void ShortcutsFilterBox_TextChanged(object sender, TextChangedEventArgs e)
        {
            if (ShortcutsPopupList == null) return;
            string q = ShortcutsFilterBox != null ? ShortcutsFilterBox.Text : string.Empty;
            ShortcutsPopupList.ItemsSource = ShortcutRegistry.Search(q);
        }

        private void ShortcutsOpenSettings_Click(object sender, RoutedEventArgs e)
        {
            if (ShortcutsPopup != null) ShortcutsPopup.IsOpen = false;
            ShowSettings(SettingsWindow.SectionShortcuts);
        }

        private void ShortcutsClose_Click(object sender, RoutedEventArgs e)
        {
            if (ShortcutsPopup != null) ShortcutsPopup.IsOpen = false;
        }

        private void ToggleTopmost()
        {
            Topmost = !Topmost;
            if (PinMenuItem != null) PinMenuItem.IsChecked = Topmost;
            if (PinButton != null)
            {
                PinButton.SetResourceReference(Control.ForegroundProperty, Topmost ? "ThemeAccent" : "ThemeTextSecondary");
                PinButton.ToolTip = Topmost ? "已置顶窗口，点击取消 (Alt+P)" : "置顶窗口 (Alt+P)";
            }
            // 置顶状态标题栏图钉图标 + 菜单勾选已经表达清楚，状态栏再回显一遍就是冗余信息，
            // 让状态栏继续显示文档统计更有用。
        }

        private void PinButton_Click(object sender, RoutedEventArgs e) => ToggleTopmost();

        private void HideAuxPopups(System.Windows.Controls.Primitives.Popup except = null)
        {
            System.Windows.Controls.Primitives.Popup[] list =
            {
                PalettePopup, AppearancePopup, StatsPopup, ShortcutsPopup, RecentPopup
            };
            foreach (var p in list)
            {
                if (p != null && !ReferenceEquals(p, except) && p.IsOpen) p.IsOpen = false;
            }
        }

        private bool CloseOpenAuxPopups()
        {
            bool closed = false;
            System.Windows.Controls.Primitives.Popup[] list =
            {
                PalettePopup, AppearancePopup, StatsPopup, ShortcutsPopup, RecentPopup
            };
            foreach (var p in list)
            {
                if (p != null && p.IsOpen)
                {
                    p.IsOpen = false;
                    closed = true;
                }
            }
            return closed;
        }

        // ───────────────────────── 阅读态勾选任务列表回写 ─────────────────────────

        private async Task ToggleTaskInSourceAsync(int taskIndex)
        {
            if (_currentKind != KindMarkdown || _currentMode != ModeRead || _session.IsUntitled || string.IsNullOrEmpty(_currentPath))
                return;
            if (!File.Exists(_currentPath)) return;

            try
            {
                string disk = await Task.Run(() => TextLoader.ReadAllText(_currentPath));
                string updated = TaskListToggler.Toggle(disk, taskIndex, out bool changed, out bool newChecked);
                if (!changed) return;

                _suppressSelfTaskWatch = true;
                try
                {
                    await Task.Run(() => AtomicFile.WriteAllText(_currentPath, updated, keepBackup: false));
                    DocumentCache.Invalidate(_currentPath);
                    _currentText = updated;
                    UpsertWorkspaceIndexFile(_currentPath);
                }
                finally
                {
                    // 短暂放行自身写入引起的文件系统事件，避免整页重渲染闪烁
                    _ = Task.Delay(700).ContinueWith(_ => _suppressSelfTaskWatch = false);
                }
                StatusRight.Text = newChecked ? "已完成该项待办（已自动保存）" : "已取消勾选该项待办（已自动保存）";
            }
            catch (Exception ex)
            {
                Log.Error("回写任务列表状态失败", ex);
                StatusRight.Text = "保存勾选状态失败：" + ex.Message;
            }
        }

        // ───────────────────────── 定制 WebView2 正文右键菜单 ─────────────────────────

        private void Core_ContextMenuRequested(object sender, CoreWebView2ContextMenuRequestedEventArgs e)
        {
            try
            {
                var env = _web.Core.Environment;
                var items = e.MenuItems;
                var target = e.ContextMenuTarget;

                // 编辑态保留基本的剪贴板项（剪切/复制/粘贴/全选），移除浏览器无关项（返回/前进/查看源/检查/打印等）
                bool hasSelection = target.HasSelection;
                bool isEditable = target.IsEditable;
                bool hasLink = target.HasLinkUri;
                // 注意：实机运行时图片的 HasSourceUri 可能返回 false，但 SourceUri 已经有值，
                // 所以这里只认 Kind == Image + SourceUri 非空，别依赖 HasSourceUri。
                bool isImage = target.Kind == CoreWebView2ContextMenuTargetKind.Image
                    && !string.IsNullOrWhiteSpace(target.SourceUri);

                // 收集原生可复用的剪贴板命令
                CoreWebView2ContextMenuItem cutItem = null, copyItem = null, pasteItem = null, selectAllItem = null;
                foreach (var m in items)
                {
                    switch (m.Name)
                    {
                        case "cut": cutItem = m; break;
                        case "copy": copyItem = m; break;
                        case "paste": pasteItem = m; break;
                        case "selectAll": selectAllItem = m; break;
                    }
                }

                items.Clear();

                // 右键点在图片上：最上面给「复制图片」，粘贴到微信 / 飞书 / Word 直接用
                if (isImage)
                {
                    string imageSource = target.SourceUri;
                    items.Add(MakeWebMenuItem(env, "复制图片", () => _ = CopyImageFromPageAsync(imageSource)));
                    items.Add(env.CreateContextMenuItem(string.Empty, null, CoreWebView2ContextMenuItemKind.Separator));
                }

                if (isEditable && cutItem != null) items.Add(cutItem);
                if (hasSelection && copyItem != null) items.Add(copyItem);
                if (isEditable && pasteItem != null) items.Add(pasteItem);

                if (hasSelection && !isEditable)
                {
                    items.Add(MakeWebMenuItem(env, "复制为富文本", () => _ = CopyRichTextAsync()));
                    items.Add(MakeWebMenuItem(env, "复制为公众号格式", () => _ = CopyForWechatAsync()));
                    items.Add(MakeWebMenuItem(env, "生成金句卡片 (PNG)…", () => _ = ExportQuoteCardAsync()));
                    items.Add(MakeWebMenuItem(env, "复制选区给 AI", () => _ = CopyForLlmAsync(selectionOnly: true)));
                    items.Add(MakeWebMenuItem(env, "高亮选中文字", () =>
                        _ = _web.ExecuteScriptAsync("(function(){var b=document.querySelector('.bubble .swatch[data-color=\"yellow\"]');if(b)b.click();})()")));
                    items.Add(MakeWebMenuItem(env, "从此处朗读", () => ToggleSpeak()));
                    items.Add(env.CreateContextMenuItem(string.Empty, null, CoreWebView2ContextMenuItemKind.Separator));
                }
                else if (!isEditable && _session.HasDocument)
                {
                    items.Add(MakeWebMenuItem(env, "复制全文给 AI", () => _ = CopyForLlmAsync(selectionOnly: false)));
                    items.Add(MakeWebMenuItem(env, "复制全文为公众号格式", () => _ = CopyForWechatAsync()));
                    items.Add(env.CreateContextMenuItem(string.Empty, null, CoreWebView2ContextMenuItemKind.Separator));
                }

                if (hasLink && !string.IsNullOrWhiteSpace(target.LinkUri))
                {
                    string link = target.LinkUri;
                    items.Add(MakeWebMenuItem(env, "复制链接地址", () =>
                    {
                        try { Clipboard.SetText(link); StatusRight.Text = "已复制链接"; } catch (Exception) { }
                    }));
                    items.Add(env.CreateContextMenuItem(string.Empty, null, CoreWebView2ContextMenuItemKind.Separator));
                }

                if (selectAllItem != null) items.Add(selectAllItem);

                items.Add(env.CreateContextMenuItem(string.Empty, null, CoreWebView2ContextMenuItemKind.Separator));
                items.Add(MakeWebMenuItem(env, "页内查找 (Ctrl+F)", () => ShowFindBar()));
                items.Add(MakeWebMenuItem(env, "阅读外观 Aa…", () => OpenAppearancePopup()));
                items.Add(MakeWebMenuItem(env, "添加书签 (Ctrl+Shift+B)", () => AddBookmark()));

                if (_currentKind == KindMarkdown)
                {
                    items.Add(env.CreateContextMenuItem(string.Empty, null, CoreWebView2ContextMenuItemKind.Separator));
                    items.Add(MakeWebMenuItem(env, _currentMode == ModeRead ? "进入即时渲染编辑" : "回到阅读模式",
                        () => SetModeFromMenu(_currentMode == ModeRead ? ModeIr : ModeRead)));
                    items.Add(MakeWebMenuItem(env, "用外部程序编辑 (Ctrl+Shift+E)", () => OpenInExternalEditor()));
                }

                if (!string.IsNullOrEmpty(_currentPath) && File.Exists(_currentPath))
                {
                    items.Add(env.CreateContextMenuItem(string.Empty, null, CoreWebView2ContextMenuItemKind.Separator));
                    items.Add(MakeWebMenuItem(env, "在资源管理器中显示", () => RevealInExplorer(_currentPath)));
                    items.Add(MakeWebMenuItem(env, "导出 PDF (Ctrl+P)", () => ExportPdf_Click(null, new RoutedEventArgs())));
                }
            }
            catch (Exception ex)
            {
                Log.Error("构建自定义右键菜单失败", ex);
            }
        }

        private CoreWebView2ContextMenuItem MakeWebMenuItem(CoreWebView2Environment env, string label, Action action)
        {
            var item = env.CreateContextMenuItem(label, null, CoreWebView2ContextMenuItemKind.Command);
            item.CustomItemSelected += (s, args) =>
            {
                Dispatcher.BeginInvoke(new Action(() =>
                {
                    try { action(); }
                    catch (Exception ex) { Log.Error("执行右键菜单项失败：" + label, ex); }
                }));
            };
            return item;
        }
    }
}
