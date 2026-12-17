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
        private void ToolsMenu_SubmenuOpened(object sender, RoutedEventArgs e) => RefreshAssocMenuItem();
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
