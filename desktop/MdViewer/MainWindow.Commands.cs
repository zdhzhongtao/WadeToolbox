using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using MdViewer.Core;
using Microsoft.Web.WebView2.Core;
using Microsoft.Win32;

namespace MdViewer
{
    public partial class MainWindow
    {
        // ───────────────────────── 工具栏：打开 / 样例 ─────────────────────────

        private void Open_Click(object sender, RoutedEventArgs e)
        {
            var dialog = new OpenFileDialog
            {
                Title = "打开或导入文档",
                Filter = "所有支持文档|*.md;*.markdown;*.mdown;*.epub;*.txt;*.docx;*.xlsx;*.pptx;*.html;*.htm;*.csv;*.tsv;*.json;*.xml;*.pdf|"
                         + "Markdown 文件|*.md;*.markdown;*.mdown|"
                         + "EPUB 电子书|*.epub|"
                         + "可转 Markdown 的外部文档|*.docx;*.xlsx;*.pptx;*.html;*.htm;*.csv;*.tsv;*.json;*.xml;*.pdf|"
                         + "文本文件|*.txt|所有文件|*.*",
                CheckFileExists = true,
                Multiselect = false
            };
            if (!string.IsNullOrWhiteSpace(App.Settings.LastDir) && Directory.Exists(App.Settings.LastDir))
                dialog.InitialDirectory = App.Settings.LastDir;

            if (dialog.ShowDialog(this) != true) return;
            if (!IsReadableDocument(dialog.FileName) && MdViewer.Core.Importers.DocumentImporter.IsSupported(dialog.FileName))
                _ = ImportExternalDocumentAsync(dialog.FileName);
            else
                OpenFile(dialog.FileName, true);
        }

        private void Demo_Click(object sender, RoutedEventArgs e)
        {
            try
            {
                OpenFile(DemoDoc.Ensure(App.DataDir), true);
            }
            catch (Exception ex)
            {
                Log.Error("生成样例失败", ex);
                AppDialog.Error(this, "生成样例失败：" + ex.Message, "出错了");
            }
        }

        // ───────────────────────── 目录 / 字号 / 主题 ─────────────────────────

        private void TocToggle_Click(object sender, RoutedEventArgs e)
        {
            UpdateChrome();
        }

        /// <summary>
        /// 宽屏开关：正文栏放弃宽度上限，铺满整个窗口。
        /// 只往页面推一条消息，不重渲染整页 —— 阅读位置不会跳，切来切去是瞬时的。
        /// 顺手把目录收起（退出时还原）：宽屏本来就是为了「一屏看下宽表格」，
        /// 左边还占 240px 就没意义了。
        /// </summary>
        private void WideToggle_Click(object sender, RoutedEventArgs e)
        {
            SetWideMode(WideToggle.IsChecked == true);
        }

        private void SetWideMode(bool on)
        {
            if (on)
            {
                if (TocToggle.IsChecked == true)
                {
                    _tocBeforeWide = true;
                    TocToggle.IsChecked = false;
                }
            }
            else if (_tocBeforeWide)
            {
                TocToggle.IsChecked = true;
                _tocBeforeWide = false;
            }

            App.Settings.WideMode = on;
            App.SaveSettings();
            UpdateChrome();
            PostWidthToPage();

            if (string.IsNullOrEmpty(_currentPath)) return;
            StatusRight.Text = on
                ? "宽屏：正文铺满窗口、目录已收起，宽表格改成左右滚动"
                : "正文宽度回到 " + ((int)App.Settings.MaxContentWidth).ToString() + " px";
        }

        private void ChangeFontSize(int delta)
        {
            // Ctrl+0 传的是 16 - 当前字号：本来就是 16 时 delta 为 0，
            // 那是「恢复默认」，不是「撞到边界」，别弹权限提示。
            if (delta == 0) return;

            int size = App.Settings.FontSize + delta;
            if (size < 12) size = 12;
            if (size > 32) size = 32;
            if (size == App.Settings.FontSize)
            {
                StatusRight.Text = "字号已经在边界上（12~32）";
                return;
            }

            App.Settings.FontSize = size;
            App.SaveSettings();
            PostToPage("fontSize", size.ToString());
        }

        private void Theme_Click(object sender, RoutedEventArgs e)
        {
            // Ctrl+Shift+D：在同一套主题的浅 / 深版本之间切（github-light ↔ github-dark）
            bool wantDark = !IsDark;
            ApplyThemeChoice(MarkdownThemes.FamilyFallback(App.EffectiveMarkdownTheme.Id, wantDark));
        }

        /// <summary>状态栏的日 / 夜快切按钮，和 Ctrl+Shift+D 走同一条路径。</summary>
        private void ThemeQuickToggle_Click(object sender, RoutedEventArgs e) => Theme_Click(sender, e);

        /// <summary>状态栏的朗读按钮，和 Ctrl+Shift+R 走同一条路径。</summary>
        private void SpeakStatus_Click(object sender, RoutedEventArgs e) => ToggleSpeak();

        private bool _focusReading;

        /// <summary>专注段落：阅读态保留悬停段清晰，分屏/IR 编辑态保留当前光标所在块清晰，其余淡化。</summary>
        private void ToggleFocusReading()
        {
            if (!_session.HasDocument)
            {
                StatusRight.Text = "还没有打开文档";
                if (FocusReadingMenuItem != null) FocusReadingMenuItem.IsChecked = _focusReading;
                return;
            }

            _focusReading = !_focusReading;
            if (FocusReadingMenuItem != null) FocusReadingMenuItem.IsChecked = _focusReading;
            PostToPage("focusReading", _focusReading ? "1" : "0");
            StatusRight.Text = !_focusReading
                ? "专注段落：已关闭"
                : _currentMode == ModeRead
                    ? "专注段落：已开启，鼠标悬停的段落保持清晰"
                    : "专注段落：已开启，当前编辑块保持清晰";
        }

        private void ToggleTypewriterMode()
        {
            App.Settings.TypewriterMode = !App.Settings.TypewriterMode;
            App.SaveSettings();
            if (TypewriterMenuItem != null) TypewriterMenuItem.IsChecked = App.Settings.TypewriterMode;
            if (_webReady) PostToPage("typewriterMode", App.Settings.TypewriterMode ? "1" : "0");
            StatusRight.Text = App.Settings.TypewriterMode
                ? "打字机模式：已开启（编辑时光标行自动居中）"
                : "打字机模式：已关闭";
        }

        private void ThemeRow_Click(object sender, MouseButtonEventArgs e)
        {
            var element = sender as FrameworkElement;
            var row = element == null ? null : element.DataContext as ThemeRow;
            if (row == null) return;

            ApplyThemeChoice(row.Id);
            SyncAppearanceControls();
        }

        /// <summary>
        /// 换主题：写配置 → 刷界面 → 推给页面（只换 CSS 变量，不重渲染）。
        ///
        /// 「跟随系统」的处理：只有明暗真的变了才改成固定浅 / 深；同一明暗下换风格，
        /// 仍然占用它那一组的槽位，跟随系统照旧生效。
        /// </summary>
        private void ApplyThemeChoice(string themeId)
        {
            MarkdownTheme theme = MarkdownThemes.Resolve(themeId);
            if (theme == null) return;

            if (theme.IsDark) App.Settings.DarkThemeId = theme.Id;
            else App.Settings.LightThemeId = theme.Id;

            if (theme.IsDark != App.IsDarkTheme)
                App.Settings.Theme = theme.IsDark ? "dark" : "light";

            // 用户手动点选主题时清除定时护眼的临时深色覆盖，防止壳与正文配色错乱
            App.DarkOverride = null;
            App.ApplyTheme(Theme.ForMarkdownTheme(theme));
            DwmHelper.ApplyDarkTitleBar(this, theme.IsDark);
            DwmHelper.SyncThemeBorder(this, IsActive);
            App.SaveSettings();
            UpdateChrome();
            ApplyViewBackground();
            RefreshTabBar();
            RefreshWelcomeRecent();

            if (_webReady) PostThemeToPage();
            else if (!string.IsNullOrEmpty(_currentPath)) Render();
        }

        // ───────────────────────── 搜索 ─────────────────────────

        private void ShowFindBar(bool replace = false)
        {
            if (!EnsureFindBar()) return;
            FindBar.Visibility = Visibility.Visible;
            FindReplaceRow.Visibility = replace ? Visibility.Visible : Visibility.Collapsed;
            _replaceCursor = 0;
            if (_webReady) PostToPage("findActive", "1");
            if (replace && !string.IsNullOrEmpty(FindBox.Text))
            {
                ReplaceBox.Focus();
                ReplaceBox.SelectAll();
            }
            else
            {
                FindBox.Focus();
                FindBox.SelectAll();
            }
        }

        private void HideFindBar()
        {
            if (FindBar == null) return;
            FindBar.Visibility = Visibility.Collapsed;
            FindReplaceRow.Visibility = Visibility.Collapsed;
            _findTimer.Stop();
            CancelFind();
            _suppressFind = true;          // 清空输入框会触发 TextChanged，这里不要再搜一遍
            FindBox.Text = string.Empty;
            ReplaceBox.Text = string.Empty;
            _suppressFind = false;
            _replaceCursor = 0;
            if (_webReady) PostToPage("findActive", "0");
            _web.Focus();
        }

        /// <summary>停掉查找并把计数清零。</summary>
        private void CancelFind()
        {
            if (!_webReady || !_web.IsReady) return;
            try { _web.Core.Find.Stop(); } catch (Exception ex) { Log.Error("结束查找失败", ex); }
            if (FindLabel != null) FindLabel.Text = "0/0";
        }

        private void FindBox_TextChanged(object sender, TextChangedEventArgs e)
        {
            _replaceCursor = 0;
            if (_suppressFind) return;

            // 每敲一个字就 StartAsync，中文输入法打拼音的过程会把页面重排十几次。
            // 停手 160ms 再搜，观感和原来一样，CPU 省一半。
            _findTimer.Stop();
            if (string.IsNullOrEmpty(FindBox.Text))
            {
                CancelFind();
                return;
            }
            _findTimer.Start();
        }

        /// <summary>搜索框里回车 = 下一个，Shift+回车 = 上一个，Esc = 关掉搜索条。</summary>
        private void FindBox_KeyDown(object sender, KeyEventArgs e)
        {
            if (e.Key == Key.Enter)
            {
                e.Handled = true;
                if ((Keyboard.Modifiers & ModifierKeys.Shift) == ModifierKeys.Shift) FindPrev_Click(sender, new RoutedEventArgs());
                else FindNext_Click(sender, new RoutedEventArgs());
            }
            else if (e.Key == Key.Escape)
            {
                e.Handled = true;
                HideFindBar();
            }
        }

        private async void StartFind()
        {
            if (!_webReady || !_web.IsReady || FindBox == null) return;

            string term = FindBox.Text ?? string.Empty;
            var find = _web.Core.Find;

            if (term.Length == 0)
            {
                CancelFind();
                return;
            }

            try
            {
                var options = _web.Core.Environment.CreateFindOptions();
                options.FindTerm = term;
                options.ShouldHighlightAllMatches = true;
                options.IsCaseSensitive = FindCaseToggle != null && FindCaseToggle.IsChecked == true;
                options.SuppressDefaultFindDialog = true;
                await find.StartAsync(options);
            }
            catch (Exception ex)
            {
                Log.Error("查找失败", ex);
            }
            UpdateFindLabel();
        }

        private void UpdateFindLabel()
        {
            if (!_webReady || !_web.IsReady || FindLabel == null) return;
            try
            {
                var find = _web.Core.Find;
                int total = find.MatchCount;
                int index = find.ActiveMatchIndex;
                if (total <= 0) FindLabel.Text = "0/0";
                else
                {
                    // ActiveMatchIndex 是 0 基，显示给用户要 +1；还没定位到第一个就先显示 0
                    int human = index < 0 ? 0 : index + 1;
                    FindLabel.Text = human + "/" + total;
                }
            }
            catch (Exception ex)
            {
                Log.Error("读取查找计数失败", ex);
            }
        }

        private void FindNext_Click(object sender, RoutedEventArgs e)
        {
            if (!_webReady || !_web.IsReady) return;
            try { _web.Core.Find.FindNext(); UpdateFindLabel(); }
            catch (Exception ex) { Log.Error("下一个失败", ex); }
        }

        private void FindPrev_Click(object sender, RoutedEventArgs e)
        {
            if (!_webReady || !_web.IsReady) return;
            try { _web.Core.Find.FindPrevious(); UpdateFindLabel(); }
            catch (Exception ex) { Log.Error("上一个失败", ex); }
        }

        private void FindCaseToggle_Click(object sender, RoutedEventArgs e)
        {
            if (!string.IsNullOrEmpty(FindBox.Text)) StartFind();
        }

        private void FindClose_Click(object sender, RoutedEventArgs e)
        {
            HideFindBar();
        }

        // ───────────────────────── 导出 ─────────────────────────

        private async void ExportPdf_Click(object sender, RoutedEventArgs e)
        {
            if (!_webReady)
            {
                AppDialog.Warn(this, "页面还没准备好（或者 WebView2 运行时缺失），暂时导不出 PDF。", "导出 PDF");
                return;
            }
            if (string.IsNullOrEmpty(_currentPath)) return;

            var pdfDialog = new PdfExportDialog(this, App.Settings.WideMode);
            if (pdfDialog.ShowDialog() != true) return;
            PdfResolvedSettings resolved = PdfExportPlan.Resolve(pdfDialog.Options, App.Settings.WideMode);

            var dialog = new SaveFileDialog
            {
                Title = "导出 PDF",
                Filter = "PDF 文件|*.pdf",
                FileName = Path.GetFileNameWithoutExtension(_currentPath) + ".pdf",
                InitialDirectory = Directory.Exists(App.Settings.LastDir) ? App.Settings.LastDir : null
            };
            if (dialog.ShowDialog(this) != true) return;

            bool setKeepTheme = resolved.KeepTheme;
            try
            {
                // 先强制渲染全部离屏懒加载图表，再等图片，避免打印出现未渲染占位
                await EnsureDiagramsReadyAsync();
                // PrintToPdfAsync 不会等 <img>：长文档 / 大图直接打会缺图
                await WaitForImagesAsync();
                if (setKeepTheme)
                    await _web.ExecuteScriptAsync("document.documentElement.setAttribute('data-pdf-keep-theme','1')");

                var settings = _web.Core.Environment.CreatePrintSettings();
                settings.Orientation = resolved.Landscape
                    ? CoreWebView2PrintOrientation.Landscape
                    : CoreWebView2PrintOrientation.Portrait;
                settings.PageWidth = resolved.PageWidthInches;
                settings.PageHeight = resolved.PageHeightInches;
                settings.MarginTop = resolved.MarginInches;
                settings.MarginBottom = resolved.MarginInches;
                settings.MarginLeft = resolved.MarginInches;
                settings.MarginRight = resolved.MarginInches;
                settings.ShouldPrintBackgrounds = true;
                settings.ShouldPrintHeaderAndFooter = resolved.ShouldPrintHeaderAndFooter;

                bool ok = await _web.Core.PrintToPdfAsync(dialog.FileName, settings);
                if (ok)
                {
                    string tag = resolved.Landscape ? "（横向）" : string.Empty;
                    StatusRight.Text = "已导出 PDF" + tag + "：" + Path.GetFileName(dialog.FileName);
                    ShowToast("已导出 PDF" + tag, Path.GetFileName(dialog.FileName), dialog.FileName);
                }
                else
                {
                    AppDialog.Error(this, "导出 PDF 没成功，打印机/环境可能有限制。", "导出 PDF");
                }
            }
            catch (Exception ex)
            {
                Log.Error("导出 PDF 失败", ex);
                AppDialog.Error(this, "导出 PDF 失败：" + ex.Message, "出错了");
            }
            finally
            {
                if (setKeepTheme)
                {
                    try { await _web.ExecuteScriptAsync("document.documentElement.removeAttribute('data-pdf-keep-theme')"); }
                    catch (Exception) { }
                }
            }
        }

        /// <summary>导出 / 打印 / 复制前强制渲染全部离屏懒加载图表（最多等 8 秒）。</summary>
        private async Task EnsureDiagramsReadyAsync()
        {
            if (!_webReady || _web == null || !_web.IsReady) return;
            try
            {
                await _web.ExecuteScriptAsync(
                    "(function(){try{var p=window.__mdviewer&&window.__mdviewer.ensureAllMermaidRendered?window.__mdviewer.ensureAllMermaidRendered():null;"
                    + "if(!p||typeof p.then!=='function')return 'ok';"
                    + "var timeout=new Promise(function(r){setTimeout(function(){r('timeout');},8000);});"
                    + "return Promise.race([p.then(function(){return 'ok';}),timeout]);}catch(e){return 'err';}})()");
            }
            catch (Exception ex)
            {
                Log.Error("等待图表渲染失败", ex);
            }
        }

        /// <summary>
        /// 等页面里的图片加载完（最多 4 秒）。导出 PDF 前调用 —— 浏览器打印不会替我们等，
        /// 图还没下来的位置会被打成空白。
        /// </summary>
        private async Task WaitForImagesAsync()
        {
            if (!_webReady) return;
            try
            {
                await _web.ExecuteScriptAsync(
                    "(function () {"
                    + "var pending = [].slice.call(document.images).filter(function (i) { return !i.complete; });"
                    + "if (pending.length === 0) return Promise.resolve('ok');"
                    + "var loaded = Promise.all(pending.map(function (i) {"
                    + "  return new Promise(function (resolve) {"
                    + "    i.addEventListener('load', resolve);"
                    + "    i.addEventListener('error', resolve);"
                    + "  });"
                    + "}));"
                    + "var timeout = new Promise(function (resolve) { setTimeout(function () { resolve('timeout'); }, 4000); });"
                    + "return Promise.race([loaded.then(function () { return 'ok'; }), timeout]);"
                    + "})()");
            }
            catch (Exception ex)
            {
                Log.Error("等待图片加载失败", ex);
            }
        }

        private async void ExportHtml_Click(object sender, RoutedEventArgs e)
        {
            if (string.IsNullOrEmpty(_currentPath)) return;

            var dialog = new SaveFileDialog
            {
                Title = "导出 HTML",
                Filter = "HTML 文件|*.html",
                FileName = Path.GetFileNameWithoutExtension(_currentPath) + ".html",
                InitialDirectory = Directory.Exists(App.Settings.LastDir) ? App.Settings.LastDir : null
            };
            if (dialog.ShowDialog(this) != true) return;

            try
            {
                string page = await BuildExportPageAsync();
                if (string.IsNullOrEmpty(page))
                {
                    AppDialog.Error(this, "导出页生成失败：页面还没准备好。", "导出 HTML");
                    return;
                }

                File.WriteAllText(dialog.FileName, page, new UTF8Encoding(true));
                string note = _currentKind == KindEpub
                    ? "EPUB 里的图片指向本机缓存目录，只在这台机器上能看。"
                    : "图片仍是相对路径，记得把 images 之类的一起拷走。";
                StatusRight.Text = "已导出 HTML：" + Path.GetFileName(dialog.FileName);
                ShowToast("已导出 HTML",
                    (App.Settings.WideMode ? "宽屏模式：正文铺满浏览器窗口。" : string.Empty) + note,
                    dialog.FileName);
            }
            catch (Exception ex)
            {
                Log.Error("导出 HTML 失败", ex);
                AppDialog.Error(this, "导出 HTML 失败：" + ex.Message, "出错了");
            }
        }

        private async void ExportWord_Click(object sender, RoutedEventArgs e)
        {
            if (string.IsNullOrEmpty(_currentPath)) return;

            var dialog = new SaveFileDialog
            {
                Title = "导出 Word 文档",
                Filter = "Word 文档|*.docx",
                FileName = Path.GetFileNameWithoutExtension(_currentPath) + ".docx",
                InitialDirectory = Directory.Exists(App.Settings.LastDir) ? App.Settings.LastDir : null
            };
            if (dialog.ShowDialog(this) != true) return;

            try
            {
                string page = await BuildExportPageAsync(forWord: true);
                if (string.IsNullOrEmpty(page))
                {
                    AppDialog.Error(this, "导出页生成失败：页面还没准备好。", "导出 Word");
                    return;
                }

                byte[] docx = DocxExport.Build(page, Path.GetFileNameWithoutExtension(_currentPath));
                File.WriteAllBytes(dialog.FileName, docx);
                StatusRight.Text = "已导出 Word 文档：" + Path.GetFileName(dialog.FileName);
                ShowToast("已导出 Word 文档（.docx）", "Word 打开时会导入正文；本地图片与 Mermaid 图表已内联，离线发送不丢图。", dialog.FileName);
            }
            catch (Exception ex)
            {
                Log.Error("导出 Word 失败", ex);
                AppDialog.Error(this, "导出 Word 失败：" + ex.Message, "出错了");
            }
        }

        /// <summary>
        /// 生成导出用的完整 HTML 快照；HTML / Word 两个入口共用。
        /// forWord = true 时额外做媒体内联预处理：Mermaid SVG 栅格化为 PNG、本地相对路径图片转 Base64 data URI。
        /// </summary>
        private async Task<string> BuildExportPageAsync(bool forWord = false)
        {
            string page = null;

            // 直接快照已经渲染好的页面：公式是 KaTeX 节点、图表是内联 SVG、
            // 代码是 hljs 着色后的 span，导出后不依赖任何外部脚本。
            if (_webReady && _web.Core != null)
            {
                string epubRoot = null;
                if (_currentKind == KindEpub && _epub != null && !string.IsNullOrWhiteSpace(_epub.RootDir))
                    epubRoot = "file:///" + _epub.RootDir.Replace('\\', '/').TrimEnd('/') + "/";

                await EnsureDiagramsReadyAsync();
                string argument = epubRoot == null ? "null" : JsonSerializer.Serialize(epubRoot);
                string exportFn = forWord ? "exportHtmlForWord" : "exportHtml";
                string raw = await _web.ExecuteScriptAsync(
                    "window.__mdviewer && window.__mdviewer." + exportFn
                    + " ? window.__mdviewer." + exportFn + "(" + argument + ") : ''");

                if (!string.IsNullOrEmpty(raw) && raw != "\"\"")
                    page = JsonSerializer.Deserialize<string>(raw);
            }

            // 没有 WebView2 时退回旧的纯 Markdown 渲染（公式/图表会降级）
            if (string.IsNullOrEmpty(page))
            {
                RenderedMarkdown doc;
                if (_currentKind == KindEpub && _epub != null)
                {
                    string body = EpubReader.BuildHero(_epub) + _epub.BodyHtml;
                    if (!string.IsNullOrEmpty(_epubHost))
                    {
                        string origin = "https://" + _epubHost + "/";
                        string local = "file:///" + (_epub.RootDir ?? string.Empty).Replace('\\', '/').TrimEnd('/') + "/";
                        body = body.Replace(origin, local);
                    }
                    doc = new RenderedMarkdown { BodyHtml = body, Toc = _epub.Toc };
                }
                else
                {
                    doc = MarkdownRenderer.Render(_currentText);
                    doc.BodyHtml = ImageRewriter.NormalizeRelative(doc.BodyHtml);
                }

                page = MarkdownRenderer.BuildPage(
                    doc,
                    new PageOptions
                    {
                        Title = Path.GetFileNameWithoutExtension(_currentPath),
                        ThemeId = App.EffectiveMarkdownTheme.Id,
                        FontSize = App.Settings.FontSize,
                        ContentWidth = ContentWidthForHost,
                        ContentOrigin = null,
                        BodyClass = App.Settings.WideMode ? "wide" : null,
                        ForExport = true
                    });
            }

            // 实时阅读页走外链静态资源时，exportHtml() 会剥离 <link rel="stylesheet">，
            // 导出成独立 HTML / Word 前把内置基础样式与主题变量补回 <head>（排在自定义皮肤之前）。
            page = EnsureExportBaseCss(page);

            // 导出页里公式是 KaTeX 的 DOM，必须把 KaTeX 的样式（含字体的 data URI）一起带上
            if (HasMathInCurrentDocument())
                page = InjectKatexCss(page);

            // Word（altChunk）离线打开时相对路径图片会丢：把本地图片读成 Base64 data URI 内联
            if (forWord && !string.IsNullOrEmpty(page))
            {
                string baseDir = null;
                if (_currentKind == KindEpub && _epub != null && !string.IsNullOrWhiteSpace(_epub.RootDir))
                    baseDir = _epub.RootDir;
                else if (!string.IsNullOrEmpty(_currentPath))
                    baseDir = Path.GetDirectoryName(_currentPath);

                if (!string.IsNullOrEmpty(baseDir))
                {
                    try { page = ExportMediaInliner.InlineLocalImages(page, baseDir); }
                    catch (Exception ex) { Log.Error("内联 Word 导出图片失败", ex); }
                }
            }

            return page;
        }

        private static string EnsureExportBaseCss(string html)
        {
            if (string.IsNullOrEmpty(html)) return html;

            int headEnd = html.IndexOf("</head>", StringComparison.OrdinalIgnoreCase);
            if (headEnd < 0) return html;

            string headSection = html.Substring(0, headEnd);
            bool hasCoreCss = headSection.IndexOf(".markdown-body", StringComparison.Ordinal) >= 0;
            bool hasThemesCss = string.IsNullOrEmpty(MarkdownThemes.Css)
                || headSection.IndexOf("data-theme=\"github-light\"", StringComparison.Ordinal) >= 0;

            if (hasCoreCss && hasThemesCss) return html;

            var inject = new System.Text.StringBuilder(
                (hasCoreCss ? 0 : (Assets.StyleCss != null ? Assets.StyleCss.Length : 0) + 24)
                + (hasThemesCss ? 0 : (MarkdownThemes.Css != null ? MarkdownThemes.Css.Length : 0) + 24));

            if (!hasCoreCss)
                inject.Append("<style>\n").Append(Assets.StyleCss).Append("\n</style>\n");
            if (!hasThemesCss)
                inject.Append("<style>\n").Append(MarkdownThemes.Css).Append("\n</style>\n");

            int firstStyle = headSection.IndexOf("<style", StringComparison.OrdinalIgnoreCase);
            int insertAt = firstStyle >= 0 ? firstStyle : headEnd;
            return html.Substring(0, insertAt) + inject.ToString() + html.Substring(insertAt);
        }

        private bool HasMathInCurrentDocument()
        {
            if (_currentKind == KindEpub && _epub != null)
                return !string.IsNullOrEmpty(_epub.BodyHtml) && _epub.BodyHtml.Contains("class=\"math\"");
            return _doc != null && _doc.HasMath;
        }

        /// <summary>把 KaTeX 的 CSS 内联进导出页，只内联 woff2 字体转成 data URI，保证单文件清晰且轻巧。</summary>
        private static string InjectKatexCss(string html)
        {
            if (string.IsNullOrEmpty(html) || string.IsNullOrEmpty(App.VendorDir)) return html;

            // 0.5.8 起 KaTeX 与 Vditor 共用同一份目录（vditor/dist/js/katex）
            string cssPath = Path.Combine(App.VendorDir, "vditor", "dist", "js", "katex", "katex.min.css");
            if (!File.Exists(cssPath)) cssPath = Path.Combine(App.VendorDir, "katex", "katex.min.css");
            if (!File.Exists(cssPath)) return html;

            string fontDir = Path.Combine(Path.GetDirectoryName(cssPath) ?? App.VendorDir, "fonts");
            string css = File.ReadAllText(cssPath);

            css = Regex.Replace(css, @"url\(\s*['""]?fonts/([^)'""]+)['""]?\s*\)", match =>
            {
                string name = match.Groups[1].Value;
                if (!name.EndsWith(".woff2", StringComparison.OrdinalIgnoreCase)) return match.Value;
                string file = Path.Combine(fontDir, name);
                if (!File.Exists(file)) return match.Value;
                try
                {
                    byte[] bytes = File.ReadAllBytes(file);
                    return "url(data:font/woff2;base64," + Convert.ToBase64String(bytes) + ")";
                }
                catch (Exception)
                {
                    return match.Value;
                }
            });

            int head = html.IndexOf("</head>", StringComparison.OrdinalIgnoreCase);
            if (head < 0) return html;
            return html.Substring(0, head) + "<style>\n" + css + "\n</style>\n" + html.Substring(head);
        }

        /// <summary>复制当前渲染结果为富文本（CF_HTML + 纯文本），可直接粘贴到 Word / 飞书 / 邮件 / 公众号。</summary>
        private async Task CopyRichTextAsync()
        {
            if (!_webReady || !_web.IsReady || !_session.HasDocument)
            {
                StatusRight.Text = "先打开一篇文档再复制富文本";
                return;
            }
            try
            {
                await EnsureDiagramsReadyAsync();
                string raw = await _web.ExecuteScriptAsync(
                    "window.__mdviewer && window.__mdviewer.copyRichHtml ? window.__mdviewer.copyRichHtml() : ''");
                if (string.IsNullOrEmpty(raw) || raw == "\"\"" || raw == "null") return;
                string fragment = JsonSerializer.Deserialize<string>(raw);
                if (string.IsNullOrWhiteSpace(fragment)) return;
                fragment = InlineLocalImagesForCurrentDocument(fragment);

                string cfHtml = BuildCfHtml(fragment);
                string plain = HtmlSanitizer.ToPlainText(fragment);

                var data = new DataObject();
                data.SetData(DataFormats.Html, cfHtml);
                data.SetData(DataFormats.UnicodeText, plain);
                data.SetData(DataFormats.Text, plain);
                Clipboard.SetDataObject(data, true);

                StatusRight.Text = "已复制富文本，可直接粘贴到 Word / 飞书 / 邮件";
                ShowToast("已复制为富文本", "可直接 Ctrl+V 粘贴到 Word、飞书、邮件或公众号编辑器", null);
            }
            catch (Exception ex)
            {
                Log.Error("复制富文本失败", ex);
                StatusRight.Text = "复制富文本失败：" + ex.Message;
            }
        }

        /// <summary>复制为微信公众号 / 知乎 / 掘金兼容的内联样式 HTML（无 &lt;style&gt;、无 CSS 变量，外链整理为文末脚注）。</summary>
        private async Task CopyForWechatAsync()
        {
            if (!_webReady || !_web.IsReady || !_session.HasDocument)
            {
                StatusRight.Text = "先打开一篇文档再复制公众号格式";
                return;
            }
            try
            {
                await EnsureDiagramsReadyAsync();
                string raw = await _web.ExecuteScriptAsync(
                    "window.__mdviewer && window.__mdviewer.exportInlineHtmlForWechat ? window.__mdviewer.exportInlineHtmlForWechat() : ''");
                if (string.IsNullOrEmpty(raw) || raw == "\"\"" || raw == "null") return;
                string fragment = JsonSerializer.Deserialize<string>(raw);
                if (string.IsNullOrWhiteSpace(fragment)) return;
                fragment = InlineLocalImagesForCurrentDocument(fragment);

                string cfHtml = BuildCfHtml(fragment);
                string plain = HtmlSanitizer.ToPlainText(fragment);

                var data = new DataObject();
                data.SetData(DataFormats.Html, cfHtml);
                data.SetData(DataFormats.UnicodeText, plain);
                data.SetData(DataFormats.Text, plain);
                Clipboard.SetDataObject(data, true);

                StatusRight.Text = "已复制公众号内联样式，可直接粘贴到公众号 / 知乎 / 掘金";
                ShowToast("已复制为公众号格式", "标题、引用、代码块与表格样式已内联，外链整理为文末脚注", null);
            }
            catch (Exception ex)
            {
                Log.Error("复制公众号格式失败", ex);
                StatusRight.Text = "复制公众号格式失败：" + ex.Message;
            }
        }

        /// <summary>复制富文本 / 公众号格式前，把相对路径的本地图片读成 Base64 data URI，粘贴到外部编辑器才看得见图。</summary>
        private string InlineLocalImagesForCurrentDocument(string fragment)
        {
            if (string.IsNullOrEmpty(fragment)) return fragment;
            string baseDir = null;
            if (_currentKind == KindEpub && _epub != null && !string.IsNullOrWhiteSpace(_epub.RootDir))
                baseDir = _epub.RootDir;
            else if (!string.IsNullOrEmpty(_currentPath))
                baseDir = Path.GetDirectoryName(_currentPath);
            if (string.IsNullOrEmpty(baseDir)) return fragment;
            try
            {
                return ExportMediaInliner.InlineLocalImages(fragment, baseDir);
            }
            catch (Exception ex)
            {
                Log.Error("内联复制内容里的本地图片失败", ex);
                return fragment;
            }
        }

        private static string BuildCfHtml(string fragment)
        {
            const string header =
                "Version:0.9\r\n" +
                "StartHTML:{0:0000000000}\r\n" +
                "EndHTML:{1:0000000000}\r\n" +
                "StartFragment:{2:0000000000}\r\n" +
                "EndFragment:{3:0000000000}\r\n";
            const string pre = "<html><body><!--StartFragment-->";
            const string post = "<!--EndFragment--></body></html>";

            int headerLen = Encoding.UTF8.GetByteCount(string.Format(header, 0, 0, 0, 0));
            int startHtml = headerLen;
            int startFragment = startHtml + Encoding.UTF8.GetByteCount(pre);
            int endFragment = startFragment + Encoding.UTF8.GetByteCount(fragment);
            int endHtml = endFragment + Encoding.UTF8.GetByteCount(post);

            return string.Format(header, startHtml, endHtml, startFragment, endFragment) + pre + fragment + post;
        }

        /// <summary>Mermaid 灯箱点击「保存 SVG」时写出矢量文件。</summary>
        private void ExportSvg(string svgXml)
        {
            if (string.IsNullOrWhiteSpace(svgXml)) return;
            var dialog = new SaveFileDialog
            {
                Title = "保存 Mermaid 图表 (SVG)",
                Filter = "SVG 矢量图|*.svg",
                FileName = (string.IsNullOrEmpty(_currentPath) ? "diagram" : Path.GetFileNameWithoutExtension(_currentPath) + "-diagram") + ".svg",
                InitialDirectory = Directory.Exists(App.Settings.LastDir) ? App.Settings.LastDir : null
            };
            if (dialog.ShowDialog(this) != true) return;

            try
            {
                AtomicFile.WriteAllText(dialog.FileName, svgXml, false);
                StatusRight.Text = "已保存 SVG：" + Path.GetFileName(dialog.FileName);
                ShowToast("已保存 SVG 图表", Path.GetFileName(dialog.FileName), dialog.FileName);
            }
            catch (Exception ex)
            {
                Log.Error("保存 SVG 失败", ex);
                AppDialog.Error(this, "保存 SVG 失败：" + ex.Message, "出错了");
            }
        }
        /// <summary>Mermaid 灯箱点击「保存 PNG」时写出 2x 位图。</summary>
        private void ExportDiagramPng(string base64)
        {
            if (string.IsNullOrWhiteSpace(base64)) return;
            byte[] bytes;
            try
            {
                bytes = Convert.FromBase64String(base64);
            }
            catch (FormatException)
            {
                return;
            }

            var dialog = new SaveFileDialog
            {
                Title = "保存 Mermaid 图表 (PNG)",
                Filter = "PNG 图片|*.png",
                FileName = (string.IsNullOrEmpty(_currentPath) ? "diagram" : Path.GetFileNameWithoutExtension(_currentPath) + "-diagram") + ".png",
                InitialDirectory = Directory.Exists(App.Settings.LastDir) ? App.Settings.LastDir : null
            };
            if (dialog.ShowDialog(this) != true) return;

            try
            {
                AtomicFile.WriteAllBytes(dialog.FileName, bytes, false);
                StatusRight.Text = "已保存 PNG：" + Path.GetFileName(dialog.FileName);
                ShowToast("已保存 PNG 图表", Path.GetFileName(dialog.FileName), dialog.FileName);
            }
            catch (Exception ex)
            {
                Log.Error("保存 PNG 失败", ex);
                AppDialog.Error(this, "保存 PNG 失败：" + ex.Message, "出错了");
            }
        }

        // ───────────────────────── 文件关联 ─────────────────────────

        private void Assoc_Click(object sender, RoutedEventArgs e)
        {
            string exe = Environment.ProcessPath;
            if (string.IsNullOrWhiteSpace(exe))
            {
                AppDialog.Error(this, "拿不到本程序路径，关联失败。", "关联 .md 文件");
                return;
            }

            try
            {
                var plan = FileAssoc.Register(exe);
                App.Settings.AssocHinted = true;
                App.SaveSettings();
                UpdateChrome();

                string extra = string.Empty;
                if (plan.SkippedDefaults.Count > 0)
                {
                    extra = "\n\n注意：下面这些扩展名目前被别的程序占着，我没有去抢，只登记成「可选用本程序打开」：\n· "
                        + string.Join("\n· ", plan.SkippedDefaults);
                }

                AppDialog.Info(this, "已注册到当前用户（HKCU），不需要管理员。\n\n" + FileAssociation.UserHint + extra,
                    "关联 .md 文件");
            }
            catch (Exception ex)
            {
                Log.Error("写注册表失败", ex);
                AppDialog.Error(this, "关联失败：" + ex.Message, "出错了");
            }
        }

        private void Unassoc_Click(object sender, RoutedEventArgs e)
        {
            if (!AppDialog.Confirm(this,
                "只删除本程序自己写的注册表键（MdViewer.md 与三个扩展名指向），不动其他程序的 ProgId。确定继续吗？",
                "取消关联", "取消关联", "保留", AppDialogIcon.Question))
                return;

            try
            {
                FileAssoc.Unregister();
                UpdateChrome();
                AppDialog.Info(this, "已经取消关联。下次双击 .md 会回到系统默认程序。", "取消关联");
            }
            catch (Exception ex)
            {
                Log.Error("取消关联失败", ex);
                AppDialog.Error(this, "取消关联失败：" + ex.Message, "出错了");
            }
        }

        // ───────────────────────── 拖放 / 快捷键 / 外部打开 ─────────────────────────

        private void Window_DragOver(object sender, DragEventArgs e)
        {
            e.Effects = e.Data.GetDataPresent(DataFormats.FileDrop) ? DragDropEffects.Copy : DragDropEffects.None;
            e.Handled = true;
        }

        private void Window_Drop(object sender, DragEventArgs e)
        {
            if (!e.Data.GetDataPresent(DataFormats.FileDrop)) return;
            var files = e.Data.GetData(DataFormats.FileDrop) as string[];
            if (files == null || files.Length == 0) return;

            // 多文件：第一个打开，其余挂成标签；拖一个文件夹则把它设为侧栏根目录
            OpenMany(files);
        }

        private bool _compactAltPending;

        private void Window_PreviewKeyDown(object sender, KeyEventArgs e)
        {
            if (App.Settings != null && App.Settings.CompactTitleBar)
            {
                bool isBareAlt = e.Key == Key.System
                    && (e.SystemKey == Key.LeftAlt || e.SystemKey == Key.RightAlt)
                    && Keyboard.Modifiers == ModifierKeys.Alt;
                if (isBareAlt)
                {
                    // 仅记下“单独按下 Alt”，等松开且中途没有按其他键时再开菜单，避免劫持 Alt+← / Alt+→ / Alt+P / Alt+F4
                    if (!e.IsRepeat) _compactAltPending = true;
                    return;
                }
                _compactAltPending = false;
            }
            else
            {
                _compactAltPending = false;
            }

            string action = ShortcutActionFor(e);
            if (action == null) return;
            if (HandleShortcut(action)) e.Handled = true;
        }

        private void Window_PreviewKeyUp(object sender, KeyEventArgs e)
        {
            if (!_compactAltPending) return;
            bool isAltRelease = e.Key == Key.LeftAlt || e.Key == Key.RightAlt
                || (e.Key == Key.System && (e.SystemKey == Key.LeftAlt || e.SystemKey == Key.RightAlt));
            _compactAltPending = false;
            if (isAltRelease && App.Settings != null && App.Settings.CompactTitleBar)
            {
                OpenCompactMenu();
                e.Handled = true;
            }
        }

        private void Window_PreviewMouseDown(object sender, MouseButtonEventArgs e)
        {
            _compactAltPending = false;
        }
        private void DownloadWebView_Click(object sender, RoutedEventArgs e)
        {
            // 用户主动点了这个按钮才联网
            OpenExternal("https://developer.microsoft.com/microsoft-edge/webview2/");
        }

        /// <summary>在资源管理器中定位文件：程序名与参数必须分开传，不能拼成一整串当文件名。</summary>
        private void RevealInExplorer(string path)
        {
            if (string.IsNullOrWhiteSpace(path)) return;
            try
            {
                Process.Start(new ProcessStartInfo("explorer.exe", "/select,\"" + path + "\"")
                {
                    UseShellExecute = true
                });
            }
            catch (Exception ex)
            {
                Log.Error("打开资源管理器失败：" + path, ex);
                AppDialog.Error(this, "打不开所在文件夹：" + path + "\n\n" + ex.Message, "出错了");
            }
        }

        /// <summary>用 shell 打开文件或网址（不拼命令行）。</summary>
        private void OpenExternal(string target)
        {
            if (string.IsNullOrWhiteSpace(target)) return;
            try
            {
                Process.Start(new ProcessStartInfo(target) { UseShellExecute = true });
            }
            catch (Exception ex)
            {
                Log.Error("打开失败：" + target, ex);
                AppDialog.Error(this, "打不开：" + target + "\n\n" + ex.Message, "出错了");
            }
        }
    }
}
