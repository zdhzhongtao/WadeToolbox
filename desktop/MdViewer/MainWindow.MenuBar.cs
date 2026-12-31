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
        private MenuItem CompactTitleBarMenuItem;
        private MenuItem MiniTocMenuItem;
        private MenuItem BreadcrumbMenuItem;
        private MenuItem QuietStatusBarMenuItem;
        private MenuItem FocusReadingMenuItem;
        private MenuItem TypewriterMenuItem;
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
                if (FileMenu != null) PopulateFileMenu(FileMenu.Items, bindFields: true);
                if (EditMenu != null) PopulateEditMenu(EditMenu.Items, bindFields: true);
                if (ViewMenu != null) PopulateViewMenu(ViewMenu.Items, bindFields: true);
                if (ModeMenuItem != null) PopulateModeMenu(ModeMenuItem.Items, bindFields: true);
                if (ExportMenu != null) PopulateExportMenu(ExportMenu.Items);
                if (ToolsMenuItem != null) PopulateToolsMenu(ToolsMenuItem.Items, bindFields: true);
                if (HelpMenu != null) PopulateHelpMenu(HelpMenu.Items);

                BuildTemplateMenu();
                SyncMenuStates();
                StartupPerf.Mark("MenuBuilt");
            }
            catch (Exception ex)
            {
                Log.Error("按需构建主菜单失败", ex);
            }
        }

        private void SyncMenuStates()
        {
            if (TocMenuItem != null) TocMenuItem.IsChecked = TocToggle != null && TocToggle.IsChecked == true;
            if (WideMenuItem != null) WideMenuItem.IsChecked = App.Settings != null && App.Settings.WideMode;
            if (CompactTitleBarMenuItem != null) CompactTitleBarMenuItem.IsChecked = App.Settings != null && App.Settings.CompactTitleBar;
            if (MiniTocMenuItem != null) MiniTocMenuItem.IsChecked = App.Settings == null || App.Settings.MiniTocEnabled;
            if (BreadcrumbMenuItem != null) BreadcrumbMenuItem.IsChecked = App.Settings != null && App.Settings.ShowBreadcrumb;
            if (QuietStatusBarMenuItem != null) QuietStatusBarMenuItem.IsChecked = App.Settings == null || App.Settings.QuietStatusBar;
            if (FocusReadingMenuItem != null) FocusReadingMenuItem.IsChecked = _focusReading;
            if (TypewriterMenuItem != null) TypewriterMenuItem.IsChecked = App.Settings != null && App.Settings.TypewriterMode;
            if (PinMenuItem != null) PinMenuItem.IsChecked = Topmost;
            UpdateAutoScrollMenu();
            UpdateModeMenuChecks();
            UpdateNavButtons();
            UpdateSpeakButton();
            UpdateEditChrome();
        }

        private void PopulateFileMenu(ItemCollection items, bool bindFields)
        {
            items.Add(NewMenuLeaf("新建文档", "Ctrl+N", MenuNewDoc_Click));
            var tpl = NewMenuGroup("从模板新建");
            foreach (var template in MdViewer.Core.DocumentTemplates.All)
            {
                var tItem = new MenuItem { Header = template.Name, ToolTip = template.Description, Tag = template };
                tItem.Click += TemplateMenuItem_Click;
                tpl.Items.Add(tItem);
            }
            if (bindFields) TemplateMenu = tpl;
            items.Add(tpl);
            items.Add(NewMenuLeaf("打开…", "Ctrl+O", MenuOpen_Click));
            items.Add(NewMenuLeaf("导入外部文档为 Markdown…", null, ImportDocument_Click));
            items.Add(NewMenuLeaf("批量导入文件夹为 Markdown…", null, BatchImportFolder_Click));
            items.Add(NewMenuLeaf("打开文件夹（书库）…", null, MenuOpenFolder_Click));
            items.Add(NewMenuLeaf("快速切换文档…", "Ctrl+K", MenuQuickSwitch_Click));
            items.Add(NewMenuLeaf("最近打开", "Ctrl+E", MenuRecent_Click));
            items.Add(new Separator());
            bool open = _session.HasDocument && _currentKind != KindEpub;
            bool canSave = open && (_editDirty || _session.IsUntitled);
            var save = NewMenuLeaf("保存", "Ctrl+S", MenuSave_Click);
            save.IsEnabled = canSave;
            if (bindFields) SaveMenuItem = save;
            items.Add(save);
            var saveAs = NewMenuLeaf("另存为…", null, MenuSaveAs_Click);
            saveAs.IsEnabled = open;
            if (bindFields) SaveAsMenuItem = saveAs;
            items.Add(saveAs);
            items.Add(NewMenuLeaf("历史版本（时光机）…", null, MenuHistory_Click));
            items.Add(NewMenuLeaf("工作区变更与快照 (Changes)…", null, WorkspaceChanges_Click));
            items.Add(NewMenuLeaf("拍摄全库快照", null, (s, e) => CaptureWorkspaceSnapshotNow()));
            items.Add(new Separator());
            var back = NewMenuLeaf("上一份", "Alt+←", MenuBack_Click);
            back.IsEnabled = _historyIndex > 0;
            if (bindFields) BackMenuItem = back;
            items.Add(back);
            var fwd = NewMenuLeaf("下一份", "Alt+→", MenuForward_Click);
            fwd.IsEnabled = _historyIndex >= 0 && _historyIndex < _history.Count - 1;
            if (bindFields) ForwardMenuItem = fwd;
            items.Add(fwd);
            items.Add(new Separator());
            items.Add(NewMenuLeaf("重新打开关闭的标签", "Ctrl+Shift+T", MenuReopenTab_Click));
            items.Add(NewMenuLeaf("关闭当前标签", "Ctrl+W", MenuCloseTab_Click));
            items.Add(NewMenuLeaf("退出", "Alt+F4", MenuExit_Click));
        }

        private void PopulateEditMenu(ItemCollection items, bool bindFields)
        {
            bool editing = _currentMode == ModeSplit || _currentMode == ModeIr;
            bool open = _session.HasDocument && _currentKind != KindEpub;
            bool canDiscard = open && (_editDirty || _session.IsUntitled);

            var insImg = NewMenuLeaf("插入图片", null, MenuInsertImage_Click);
            insImg.IsEnabled = editing && open;
            if (bindFields) InsertImageMenuItem = insImg;
            items.Add(insImg);
            items.Add(NewMenuLeaf("从剪贴板插入图片", null, (s, e) => PasteClipboardImage()));
            items.Add(NewMenuLeaf("清理当前文档未引用附件…", null, (s, e) => _ = CleanOrphanedAssetsAsync()));

            var insToc = NewMenuLeaf("插入静态目录", null, MenuInsertToc_Click);
            insToc.IsEnabled = editing && open;
            if (bindFields) InsertTocMenuItem = insToc;
            items.Add(insToc);

            items.Add(NewMenuLeaf("跳转到行…", "Ctrl+G", MenuGotoLine_Click));

            var discard = NewMenuLeaf(_session.IsUntitled ? "放弃并关闭草稿" : "放弃未保存改动", null, MenuDiscard_Click);
            discard.IsEnabled = canDiscard;
            if (bindFields) DiscardMenuItem = discard;
            items.Add(discard);

            items.Add(new Separator());
            var rich = NewMenuLeaf("复制为富文本", "Ctrl+Shift+C", MenuCopyRich_Click);
            rich.ToolTip = "复制为富文本，可直接粘贴到 Word / 飞书 / 邮件";
            items.Add(rich);
            var wechat = NewMenuLeaf("复制为公众号格式（内联样式）", null, MenuCopyWechat_Click);
            wechat.ToolTip = "标题、引用、代码块与表格样式内联，可直接粘贴到公众号 / 知乎 / 掘金编辑器";
            items.Add(wechat);
            var llmCopy = NewMenuLeaf("复制为 AI 上下文", null, MenuCopyLlm_Click);
            llmCopy.ToolTip = "格式化 Markdown 并附带路径元信息与 Token 估算，方便贴给大模型";
            items.Add(llmCopy);
            items.Add(NewMenuLeaf("粘贴为纯文本", "Ctrl+Shift+V", MenuPastePlain_Click));
            items.Add(NewMenuLeaf("用外部程序编辑", "Ctrl+Shift+E", MenuExternal_Click));
            items.Add(NewMenuLeaf("查找", "Ctrl+F", MenuFind_Click));
            items.Add(NewMenuLeaf("查找与替换…", "Ctrl+H", MenuFindReplace_Click));
        }

        private void PopulateViewMenu(ItemCollection items, bool bindFields)
        {
            items.Add(NewMenuLeaf("阅读外观 Aa…", null, MenuAppearance_Click));
            items.Add(new Separator());

            var toc = NewMenuCheckable("侧栏", "Ctrl+T", MenuToc_Click);
            toc.IsChecked = TocToggle != null && TocToggle.IsChecked == true;
            if (bindFields) TocMenuItem = toc;
            items.Add(toc);

            var wide = NewMenuCheckable("宽屏", "Ctrl+Shift+W", MenuWide_Click);
            wide.IsChecked = App.Settings != null && App.Settings.WideMode;
            if (bindFields) WideMenuItem = wide;
            items.Add(wide);

            var compact = NewMenuCheckable("紧凑一体顶栏", null, MenuCompactTitleBar_Click);
            compact.IsChecked = App.Settings != null && App.Settings.CompactTitleBar;
            if (bindFields) CompactTitleBarMenuItem = compact;
            items.Add(compact);

            var miniToc = NewMenuCheckable("右侧悬浮迷你大纲", null, MenuMiniToc_Click);
            miniToc.IsChecked = App.Settings == null || App.Settings.MiniTocEnabled;
            if (bindFields) MiniTocMenuItem = miniToc;
            items.Add(miniToc);

            var crumb = NewMenuCheckable("顶部路径面包屑", null, MenuBreadcrumb_Click);
            crumb.IsChecked = App.Settings != null && App.Settings.ShowBreadcrumb;
            if (bindFields) BreadcrumbMenuItem = crumb;
            items.Add(crumb);

            var quietBar = NewMenuCheckable("静默状态栏图标", null, MenuQuietStatusBar_Click);
            quietBar.IsChecked = App.Settings == null || App.Settings.QuietStatusBar;
            if (bindFields) QuietStatusBarMenuItem = quietBar;
            items.Add(quietBar);

            items.Add(new Separator());
            items.Add(NewMenuLeaf("无干扰", "F11", MenuZen_Click));
            var focus = NewMenuCheckable("专注段落", null, MenuFocusReading_Click);
            focus.IsChecked = _focusReading;
            if (bindFields) FocusReadingMenuItem = focus;
            items.Add(focus);
            var typewriter = NewMenuCheckable("打字机模式（光标居中）", null, MenuTypewriter_Click);
            typewriter.IsChecked = App.Settings != null && App.Settings.TypewriterMode;
            if (bindFields) TypewriterMenuItem = typewriter;
            items.Add(typewriter);
            items.Add(NewMenuLeaf("幻灯片演示", "Shift+F5", MenuSlideshow_Click));

            var autoScroll = NewMenuGroup("自动滚动");
            var as0 = NewMenuCheckable("关闭", null, MenuAutoScroll_Click);
            as0.Tag = "0"; as0.IsChecked = _autoScrollSpeed == 0;
            if (bindFields) AutoScrollOffMenuItem = as0;
            autoScroll.Items.Add(as0);
            var as1 = NewMenuCheckable("1x 慢速", null, MenuAutoScroll_Click);
            as1.Tag = "1"; as1.IsChecked = _autoScrollSpeed == 1;
            if (bindFields) AutoScroll1MenuItem = as1;
            autoScroll.Items.Add(as1);
            var as2 = NewMenuCheckable("2x 中速", null, MenuAutoScroll_Click);
            as2.Tag = "2"; as2.IsChecked = _autoScrollSpeed == 2;
            if (bindFields) AutoScroll2MenuItem = as2;
            autoScroll.Items.Add(as2);
            var as3 = NewMenuCheckable("3x 快速", null, MenuAutoScroll_Click);
            as3.Tag = "3"; as3.IsChecked = _autoScrollSpeed == 3;
            if (bindFields) AutoScroll3MenuItem = as3;
            autoScroll.Items.Add(as3);
            items.Add(autoScroll);

            var pin = NewMenuCheckable("窗口置顶", "Alt+P", MenuPin_Click);
            pin.IsChecked = Topmost;
            if (bindFields) PinMenuItem = pin;
            items.Add(pin);
            items.Add(new Separator());
            items.Add(NewMenuLeaf("字号增大", "Ctrl+加号", MenuFontUp_Click));
            items.Add(NewMenuLeaf("字号减小", "Ctrl+减号", MenuFontDown_Click));
            items.Add(NewMenuLeaf("字号重置", "Ctrl+0", MenuFontReset_Click));
            items.Add(new Separator());
            items.Add(NewMenuLeaf("重新读取", "F5", MenuReload_Click));
        }

        private void PopulateModeMenu(ItemCollection items, bool bindFields)
        {
            var r = NewMenuCheckable("阅读", null, MenuModeRead_Click);
            r.IsChecked = _currentMode == ModeRead;
            if (bindFields) ReadModeMenuItem = r;
            items.Add(r);

            var s = NewMenuCheckable("分屏", null, MenuModeSplit_Click);
            s.IsChecked = _currentMode == ModeSplit;
            if (bindFields) SplitModeMenuItem = s;
            items.Add(s);

            var ir = NewMenuCheckable("即时渲染", null, MenuModeIr_Click);
            ir.IsChecked = _currentMode == ModeIr;
            if (bindFields) IrModeMenuItem = ir;
            items.Add(ir);
        }

        private void PopulateExportMenu(ItemCollection items)
        {
            items.Add(NewMenuLeaf("导出 PDF", "Ctrl+P", MenuExportPdf_Click));
            items.Add(NewMenuLeaf("导出长图（PNG）…", "Ctrl+Shift+S", MenuExportPng_Click));
            items.Add(NewMenuLeaf("生成金句卡片（PNG）…", null, MenuExportQuoteCard_Click));
            items.Add(NewMenuLeaf("导出 HTML", null, MenuExportHtml_Click));
            items.Add(NewMenuLeaf("导出 Word 文档（.docx）", null, MenuExportWord_Click));
            items.Add(new Separator());
            items.Add(NewMenuLeaf("导出笔记为 Markdown", null, MenuExportNotes_Click));
        }

        private void PopulateToolsMenu(ItemCollection items, bool bindFields)
        {
            items.Add(NewMenuLeaf("命令面板…", "Ctrl+Shift+P", MenuCommandPalette_Click));
            items.Add(new Separator());
            string speakHeader = _speakState == "playing" ? "暂停朗读"
                : _speakState == "paused" ? "继续朗读" : "朗读";
            var speak = NewMenuLeaf(speakHeader, "Ctrl+Shift+R", MenuSpeak_Click);
            if (bindFields) SpeakMenuItem = speak;
            items.Add(speak);
            items.Add(NewMenuLeaf("书签", "Ctrl+Shift+B", MenuBookmark_Click));
            items.Add(new Separator());
            items.Add(NewMenuLeaf("打开 Web 工具箱", null, MenuToolbox_Click));
            var assoc = NewMenuLeaf(
                !bindFields && FileAssoc.IsAssociated(Environment.ProcessPath ?? string.Empty) ? "取消关联 .md" : "关联 .md 文件",
                null, MenuAssoc_Click);
            if (bindFields) AssocMenuItem = assoc;
            items.Add(assoc);
            items.Add(new Separator());
            items.Add(NewMenuLeaf("设置…", "Ctrl+,", MenuSettings_Click));
        }

        private void PopulateHelpMenu(ItemCollection items)
        {
            items.Add(NewMenuLeaf("快捷键速查", "Ctrl+/", MenuShortcuts_Click));
            items.Add(NewMenuLeaf("快捷键设置…", null, (s, e) => ShowSettings(SettingsWindow.SectionShortcuts)));
            items.Add(NewMenuLeaf("使用文档（HTML）", null, MenuHelpDoc_Click));
            items.Add(NewMenuLeaf("关于 Markdown 阅读器", null, MenuAbout_Click));
        }

        private void CompactMenuButton_Click(object sender, RoutedEventArgs e)
        {
            OpenCompactMenu();
        }

        private void OpenCompactMenu()
        {
            if (CompactMenuButton == null) return;
            EnsureMainMenuBuilt();

            var menu = new ContextMenu
            {
                PlacementTarget = CompactMenuButton,
                Placement = System.Windows.Controls.Primitives.PlacementMode.Bottom
            };

            var file = NewMenuGroup("文件"); PopulateFileMenu(file.Items, bindFields: false); menu.Items.Add(file);
            var edit = NewMenuGroup("编辑"); PopulateEditMenu(edit.Items, bindFields: false); menu.Items.Add(edit);
            var view = NewMenuGroup("视图"); PopulateViewMenu(view.Items, bindFields: false); menu.Items.Add(view);
            var mode = NewMenuGroup("模式"); PopulateModeMenu(mode.Items, bindFields: false); menu.Items.Add(mode);
            var exp = NewMenuGroup("导出"); PopulateExportMenu(exp.Items); menu.Items.Add(exp);
            var tools = NewMenuGroup("工具"); PopulateToolsMenu(tools.Items, bindFields: false); menu.Items.Add(tools);
            var help = NewMenuGroup("帮助"); PopulateHelpMenu(help.Items); menu.Items.Add(help);

            CompactMenuButton.ContextMenu = menu;
            menu.IsOpen = true;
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
        private void MenuCopyWechat_Click(object sender, RoutedEventArgs e) => _ = CopyForWechatAsync();
        private void MenuCopyLlm_Click(object sender, RoutedEventArgs e) => _ = CopyForLlmAsync(selectionOnly: false);
        private void MenuPastePlain_Click(object sender, RoutedEventArgs e) => PastePlainText();
        private void MenuExternal_Click(object sender, RoutedEventArgs e) => OpenInExternalEditor();
        private void MenuFind_Click(object sender, RoutedEventArgs e) => ShowFindBar();
        private void MenuFindReplace_Click(object sender, RoutedEventArgs e) => ShowFindBar(true);

        // ── 视图 ──
        private void MenuAppearance_Click(object sender, RoutedEventArgs e) => OpenAppearancePopup();
        private void MenuToc_Click(object sender, RoutedEventArgs e) => HandleShortcut("toc");
        private void MenuWide_Click(object sender, RoutedEventArgs e) => HandleShortcut("wide");
        private void MenuCompactTitleBar_Click(object sender, RoutedEventArgs e) => ToggleCompactTitleBar();
        private void MenuMiniToc_Click(object sender, RoutedEventArgs e) => ToggleMiniToc();
        private void MenuBreadcrumb_Click(object sender, RoutedEventArgs e) => ToggleBreadcrumb();
        private void MenuQuietStatusBar_Click(object sender, RoutedEventArgs e) => ToggleQuietStatusBar();
        private void MenuZen_Click(object sender, RoutedEventArgs e) => HandleShortcut("zen");
        private void MenuFocusReading_Click(object sender, RoutedEventArgs e) => ToggleFocusReading();
        private void MenuTypewriter_Click(object sender, RoutedEventArgs e) => ToggleTypewriterMode();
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
        private void MenuExportQuoteCard_Click(object sender, RoutedEventArgs e) => _ = ExportQuoteCardAsync();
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
