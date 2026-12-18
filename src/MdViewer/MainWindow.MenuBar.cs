using System;
using System.Windows;
using System.Windows.Controls;

namespace MdViewer
{
    /// <summary>
    /// VS Code 式顶部菜单栏的入口。只做转发，业务逻辑仍留在各自的 partial 里。
    /// </summary>
    public partial class MainWindow
    {
        // 主菜单子项改为首帧后按需构建（顶层标题在 XAML 里，避免启动时 InstantiateComponent 构造 ~65 个 MenuItem）。
        private bool _mainMenuBuilt;
        private MenuItem TemplateMenu;
        private MenuItem SaveMenuItem;
        private MenuItem SaveAsMenuItem;
        private MenuItem BackMenuItem;
        private MenuItem ForwardMenuItem;
        private MenuItem InsertImageMenuItem;
        private MenuItem InsertTocMenuItem;
        private MenuItem DiscardMenuItem;
        private MenuItem TocMenuItem;
        private MenuItem WideMenuItem;
        private MenuItem FocusReadingMenuItem;
        private MenuItem AutoScrollOffMenuItem;
        private MenuItem AutoScroll1MenuItem;
        private MenuItem AutoScroll2MenuItem;
        private MenuItem AutoScroll3MenuItem;
        private MenuItem PinMenuItem;
        private MenuItem ReadModeMenuItem;
        private MenuItem SplitModeMenuItem;
        private MenuItem IrModeMenuItem;
        private MenuItem AssocMenuItem;
        private MenuItem SpeakMenuItem;

        private static MenuItem NewMenuLeaf(object header, string gesture, RoutedEventHandler click)
        {
            var item = new MenuItem { Header = header };
            if (!string.IsNullOrEmpty(gesture)) item.InputGestureText = gesture;
            if (click != null) item.Click += click;
            return item;
        }

        private static MenuItem NewMenuCheckable(object header, string gesture, RoutedEventHandler click)
        {
            var item = NewMenuLeaf(header, gesture, click);
            item.IsCheckable = true;
            return item;
        }

        private static MenuItem NewMenuGroup(object header, string gesture = null)
        {
            var item = new MenuItem { Header = header };
            if (!string.IsNullOrEmpty(gesture)) item.InputGestureText = gesture;
            return item;
        }

        /// <summary>首帧后构建主菜单的全部子项（幂等）。</summary>
        private void EnsureMainMenuBuilt()
        {
            if (_mainMenuBuilt || MainMenu == null) return;
            _mainMenuBuilt = true;
            try
            {
                if (FileMenu != null)
                {
                    var items = FileMenu.Items;
                    items.Add(NewMenuLeaf("新建文档", "Ctrl+N", MenuNewDoc_Click));
                    TemplateMenu = NewMenuGroup("从模板新建");
                    items.Add(TemplateMenu);
                    items.Add(NewMenuLeaf("打开…", "Ctrl+O", MenuOpen_Click));
                    items.Add(NewMenuLeaf("打开文件夹（书库）…", null, MenuOpenFolder_Click));
                    items.Add(NewMenuLeaf("快速切换文档…", "Ctrl+K", MenuQuickSwitch_Click));
                    items.Add(NewMenuLeaf("最近打开", "Ctrl+E", MenuRecent_Click));
                    items.Add(new Separator());
                    SaveMenuItem = NewMenuLeaf("保存", "Ctrl+S", MenuSave_Click);
                    items.Add(SaveMenuItem);
                    SaveAsMenuItem = NewMenuLeaf("另存为…", null, MenuSaveAs_Click);
                    items.Add(SaveAsMenuItem);
                    items.Add(new Separator());
                    BackMenuItem = NewMenuLeaf("上一份", "Alt+←", MenuBack_Click);
                    items.Add(BackMenuItem);
                    ForwardMenuItem = NewMenuLeaf("下一份", "Alt+→", MenuForward_Click);
                    items.Add(ForwardMenuItem);
                    items.Add(new Separator());
                    items.Add(NewMenuLeaf("重新打开关闭的标签", "Ctrl+Shift+T", MenuReopenTab_Click));
                    items.Add(NewMenuLeaf("关闭当前标签", "Ctrl+W", MenuCloseTab_Click));
                    items.Add(NewMenuLeaf("退出", "Alt+F4", MenuExit_Click));
                }

                if (EditMenu != null)
                {
                    var items = EditMenu.Items;
                    InsertImageMenuItem = NewMenuLeaf("插入图片", null, MenuInsertImage_Click);
                    items.Add(InsertImageMenuItem);
                    InsertTocMenuItem = NewMenuLeaf("插入静态目录", null, MenuInsertToc_Click);
                    InsertTocMenuItem.IsEnabled = false;
                    items.Add(InsertTocMenuItem);
                    items.Add(NewMenuLeaf("跳转到行…", "Ctrl+G", MenuGotoLine_Click));
                    DiscardMenuItem = NewMenuLeaf("放弃未保存改动", null, MenuDiscard_Click);
                    DiscardMenuItem.IsEnabled = false;
                    items.Add(DiscardMenuItem);
                    items.Add(new Separator());
                    var rich = NewMenuLeaf("复制为富文本", "Ctrl+Shift+C", MenuCopyRich_Click);
                    rich.ToolTip = "复制为富文本，可直接粘贴到 Word / 飞书 / 邮件";
                    items.Add(rich);
                    items.Add(NewMenuLeaf("用外部程序编辑", "Ctrl+Shift+E", MenuExternal_Click));
                    items.Add(NewMenuLeaf("查找", "Ctrl+F", MenuFind_Click));
                    items.Add(NewMenuLeaf("查找与替换…", "Ctrl+H", MenuFindReplace_Click));
                }

                if (ViewMenu != null)
                {
                    var items = ViewMenu.Items;
                    items.Add(NewMenuLeaf("阅读外观 Aa…", null, MenuAppearance_Click));
                    items.Add(new Separator());
                    TocMenuItem = NewMenuCheckable("侧栏", "Ctrl+T", MenuToc_Click);
                    items.Add(TocMenuItem);
                    WideMenuItem = NewMenuCheckable("宽屏", "Ctrl+Shift+W", MenuWide_Click);
                    items.Add(WideMenuItem);
                    items.Add(NewMenuLeaf("无干扰", "F11", MenuZen_Click));
                    FocusReadingMenuItem = NewMenuCheckable("专注段落", null, MenuFocusReading_Click);
                    items.Add(FocusReadingMenuItem);
                    items.Add(NewMenuLeaf("幻灯片演示", "Shift+F5", MenuSlideshow_Click));

                    var autoScroll = NewMenuGroup("自动滚动");
                    AutoScrollOffMenuItem = NewMenuCheckable("关闭", null, MenuAutoScroll_Click);
                    AutoScrollOffMenuItem.Tag = "0";
                    AutoScrollOffMenuItem.IsChecked = true;
                    autoScroll.Items.Add(AutoScrollOffMenuItem);
                    AutoScroll1MenuItem = NewMenuCheckable("1x 慢速", null, MenuAutoScroll_Click);
                    AutoScroll1MenuItem.Tag = "1";
                    autoScroll.Items.Add(AutoScroll1MenuItem);
                    AutoScroll2MenuItem = NewMenuCheckable("2x 中速", null, MenuAutoScroll_Click);
                    AutoScroll2MenuItem.Tag = "2";
                    autoScroll.Items.Add(AutoScroll2MenuItem);
                    AutoScroll3MenuItem = NewMenuCheckable("3x 快速", null, MenuAutoScroll_Click);
                    AutoScroll3MenuItem.Tag = "3";
                    autoScroll.Items.Add(AutoScroll3MenuItem);
                    items.Add(autoScroll);

                    PinMenuItem = NewMenuCheckable("窗口置顶", "Alt+P", MenuPin_Click);
                    items.Add(PinMenuItem);
                    items.Add(new Separator());
                    items.Add(NewMenuLeaf("字号增大", "Ctrl+加号", MenuFontUp_Click));
                    items.Add(NewMenuLeaf("字号减小", "Ctrl+减号", MenuFontDown_Click));
                    items.Add(NewMenuLeaf("字号重置", "Ctrl+0", MenuFontReset_Click));
                    items.Add(new Separator());
                    items.Add(NewMenuLeaf("重新读取", "F5", MenuReload_Click));
                }

                if (ModeMenuItem != null)
                {
                    ReadModeMenuItem = NewMenuCheckable("阅读", null, MenuModeRead_Click);
                    ModeMenuItem.Items.Add(ReadModeMenuItem);
                    SplitModeMenuItem = NewMenuCheckable("分屏", null, MenuModeSplit_Click);
                    ModeMenuItem.Items.Add(SplitModeMenuItem);
                    IrModeMenuItem = NewMenuCheckable("即时渲染", null, MenuModeIr_Click);
                    ModeMenuItem.Items.Add(IrModeMenuItem);
                }

                if (ExportMenu != null)
                {
                    var items = ExportMenu.Items;
                    items.Add(NewMenuLeaf("导出 PDF", "Ctrl+P", MenuExportPdf_Click));
                    items.Add(NewMenuLeaf("导出长图（PNG）", "Ctrl+Shift+S", MenuExportPng_Click));
                    items.Add(NewMenuLeaf("导出 HTML", null, MenuExportHtml_Click));
                    items.Add(NewMenuLeaf("导出 Word 文档（.docx）", null, MenuExportWord_Click));
                    items.Add(new Separator());
                    items.Add(NewMenuLeaf("导出笔记为 Markdown", null, MenuExportNotes_Click));
                }

                if (ToolsMenuItem != null)
                {
                    var items = ToolsMenuItem.Items;
                    items.Add(NewMenuLeaf("命令面板…", "Ctrl+Shift+P", MenuCommandPalette_Click));
                    items.Add(new Separator());
                    SpeakMenuItem = NewMenuLeaf("朗读", "Ctrl+Shift+R", MenuSpeak_Click);
                    items.Add(SpeakMenuItem);
                    items.Add(NewMenuLeaf("书签", "Ctrl+Shift+B", MenuBookmark_Click));
                    items.Add(new Separator());
                    items.Add(NewMenuLeaf("主题…", "Ctrl+Shift+D", MenuTheme_Click));
                    items.Add(NewMenuLeaf("打开 Web 工具箱", null, MenuToolbox_Click));
                    AssocMenuItem = NewMenuLeaf("关联 .md 文件", null, MenuAssoc_Click);
                    items.Add(AssocMenuItem);
                    items.Add(new Separator());
                    items.Add(NewMenuLeaf("设置…", "Ctrl+,", MenuSettings_Click));
                }

                if (HelpMenu != null)
                {
                    var items = HelpMenu.Items;
                    items.Add(NewMenuLeaf("快捷键速查", "Ctrl+/", MenuShortcuts_Click));
                    items.Add(NewMenuLeaf("使用文档（HTML）", null, MenuHelpDoc_Click));
                    items.Add(NewMenuLeaf("关于 Markdown 阅读器", null, MenuAbout_Click));
                }

                BuildTemplateMenu();
                // 同步此刻的勾选 / 可用状态（构建发生在首帧之后，可能已切过文档/主题）。
                if (TocMenuItem != null) TocMenuItem.IsChecked = TocToggle != null && TocToggle.IsChecked == true;
                if (WideMenuItem != null) WideMenuItem.IsChecked = App.Settings != null && App.Settings.WideMode;
                if (FocusReadingMenuItem != null) FocusReadingMenuItem.IsChecked = _focusReading;
                if (PinMenuItem != null) PinMenuItem.IsChecked = Topmost;
                UpdateAutoScrollMenu();
                UpdateModeMenuChecks();
                UpdateNavButtons();
                UpdateSpeakButton();
                UpdateEditChrome();
                StartupPerf.Mark("MenuBuilt");
            }
            catch (Exception ex)
            {
                Log.Error("按需构建主菜单失败", ex);
            }
        }

        private void MainMenu_SubmenuOpened(object sender, RoutedEventArgs e)
        {
            EnsureMainMenuBuilt();
        }

        // ── 文件 ──
        private void MenuNewDoc_Click(object sender, RoutedEventArgs e) => _ = NewDocumentAsync();
        private void MenuOpen_Click(object sender, RoutedEventArgs e) => Open_Click(sender, e);
        private void MenuOpenFolder_Click(object sender, RoutedEventArgs e) => PickFolder();
        private void MenuQuickSwitch_Click(object sender, RoutedEventArgs e) => OpenPalette(string.Empty);
        private void MenuRecent_Click(object sender, RoutedEventArgs e) => Recent_Click(sender, e);
        private void MenuReopenTab_Click(object sender, RoutedEventArgs e) => _ = ReopenLastClosedTabAsync();
        private void MenuSave_Click(object sender, RoutedEventArgs e) => _ = SaveAsync(false);
        private void MenuSaveAs_Click(object sender, RoutedEventArgs e) => _ = SaveAsync(true);
        private void MenuBack_Click(object sender, RoutedEventArgs e) => Back_Click(sender, e);
        private void MenuForward_Click(object sender, RoutedEventArgs e) => Forward_Click(sender, e);
        private void MenuCloseTab_Click(object sender, RoutedEventArgs e) => _ = CloseCurrentTabAsync();
        private void MenuExit_Click(object sender, RoutedEventArgs e) => Close();

        // ── 编辑 ──
        private void MenuInsertImage_Click(object sender, RoutedEventArgs e) => InsertImage_Click(sender, e);
        private void MenuInsertToc_Click(object sender, RoutedEventArgs e) => InsertStaticToc();
        private void MenuGotoLine_Click(object sender, RoutedEventArgs e) => HandleShortcut("gotoLine");
        private void MenuDiscard_Click(object sender, RoutedEventArgs e) => _ = DiscardCurrentChangesAsync();
        private void MenuCopyRich_Click(object sender, RoutedEventArgs e) => _ = CopyRichTextAsync();
        private void MenuExternal_Click(object sender, RoutedEventArgs e) => OpenInExternalEditor();
        private void MenuFind_Click(object sender, RoutedEventArgs e) => ShowFindBar();
        private void MenuFindReplace_Click(object sender, RoutedEventArgs e) => ShowFindBar(true);

        // ── 视图 ──
        private void MenuAppearance_Click(object sender, RoutedEventArgs e) => OpenAppearancePopup();
        private void MenuToc_Click(object sender, RoutedEventArgs e) => HandleShortcut("toc");
        private void MenuWide_Click(object sender, RoutedEventArgs e) => HandleShortcut("wide");
        private void MenuZen_Click(object sender, RoutedEventArgs e) => HandleShortcut("zen");
        private void MenuFocusReading_Click(object sender, RoutedEventArgs e) => ToggleFocusReading();
        private void MenuSlideshow_Click(object sender, RoutedEventArgs e) => ToggleSlideshow();
        private void MenuAutoScroll_Click(object sender, RoutedEventArgs e)
        {
            var item = sender as MenuItem;
            int speed = 0;
            if (item != null && item.Tag != null) int.TryParse(item.Tag.ToString(), out speed);
            SetAutoScrollSpeed(speed);
        }
        private void MenuPin_Click(object sender, RoutedEventArgs e) => ToggleTopmost();
        private void MenuFontUp_Click(object sender, RoutedEventArgs e) => HandleShortcut("fontUp");
        private void MenuFontDown_Click(object sender, RoutedEventArgs e) => HandleShortcut("fontDown");
        private void MenuFontReset_Click(object sender, RoutedEventArgs e) => HandleShortcut("fontReset");
        private void MenuReload_Click(object sender, RoutedEventArgs e) => _ = ReloadCurrentAsync(false);

        // ── 模式：和工具栏下拉菜单走同一条切换路径 ──
        private void MenuModeRead_Click(object sender, RoutedEventArgs e) => SetModeFromMenu(ModeRead);
        private void MenuModeSplit_Click(object sender, RoutedEventArgs e) => SetModeFromMenu(ModeSplit);
        private void MenuModeIr_Click(object sender, RoutedEventArgs e) => SetModeFromMenu(ModeIr);

        private async void SetModeFromMenu(string target)
        {
            if (!CanSwitchMode(out string reason))
            {
                StatusRight.Text = reason;
                UpdateModeMenuChecks();
                return;
            }

            await SwitchModeAsync(target);
            UpdateModeMenuChecks();
        }

        private void UpdateModeMenuChecks()
        {
            if (ReadModeMenuItem == null || SplitModeMenuItem == null || IrModeMenuItem == null) return;
            ReadModeMenuItem.IsChecked = _currentMode == ModeRead;
            SplitModeMenuItem.IsChecked = _currentMode == ModeSplit;
            IrModeMenuItem.IsChecked = _currentMode == ModeIr;
        }

        // ── 导出 ──
        private void MenuExportPdf_Click(object sender, RoutedEventArgs e) => ExportPdf_Click(null, e);
        private void MenuExportPng_Click(object sender, RoutedEventArgs e) => ExportPng_Click(null, e);
        private void MenuExportHtml_Click(object sender, RoutedEventArgs e) => ExportHtml_Click(null, e);
        private void MenuExportWord_Click(object sender, RoutedEventArgs e) => ExportWord_Click(null, e);
        private void MenuExportNotes_Click(object sender, RoutedEventArgs e) => ExportNotesMarkdown();

        // ── 工具 ──
        private void ToolsMenu_SubmenuOpened(object sender, RoutedEventArgs e)
        {
            EnsureMainMenuBuilt();
            RefreshAssocMenuItem();
        }
        private void MenuCommandPalette_Click(object sender, RoutedEventArgs e) => OpenPalette(">");
        private void MenuSpeak_Click(object sender, RoutedEventArgs e) => ToggleSpeak();
        private void MenuBookmark_Click(object sender, RoutedEventArgs e) => AddBookmark();
        private void MenuTheme_Click(object sender, RoutedEventArgs e) => OpenThemePopup();
        private void MenuToolbox_Click(object sender, RoutedEventArgs e) => Toolbox_Click(sender, e);
        private void MenuAssoc_Click(object sender, RoutedEventArgs e)
        {
            if (FileAssoc.IsAssociated(Environment.ProcessPath ?? string.Empty))
                Unassoc_Click(sender, e);
            else
                Assoc_Click(sender, e);
            RefreshAssocMenuItem();
        }
        private void MenuSettings_Click(object sender, RoutedEventArgs e) => Settings_Click(sender, e);

        // ── 帮助 ──
        private void MenuHelpDoc_Click(object sender, RoutedEventArgs e)
        {
            string path = EnsureHelpFile();
            if (string.IsNullOrEmpty(path))
            {
                AppDialog.Error(this, "使用文档没能释放出来，日志里有详细原因。", "出错了");
                return;
            }

            try
            {
                new HelpWindow(path) { Owner = this }.Show();
            }
            catch (Exception ex)
            {
                Log.Error("打开使用文档失败", ex);
                AppDialog.Error(this, "打不开使用文档：" + ex.Message, "出错了");
            }
        }

        private void MenuShortcuts_Click(object sender, RoutedEventArgs e) => OpenShortcutsPopup();
        private void MenuAbout_Click(object sender, RoutedEventArgs e) => ShowAbout();
    }
}
