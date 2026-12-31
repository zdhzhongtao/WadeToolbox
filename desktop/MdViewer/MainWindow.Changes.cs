using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using System.Windows;
using MdViewer.Core;
using Microsoft.Win32;

namespace MdViewer
{
    /// <summary>
    /// 全库快照 / Changes 面板、Mermaid 源码跳转与矢量 PDF 导出、未引用附件清理入口。
    /// </summary>
    public partial class MainWindow
    {
        private int _pendingGotoLine;

        private void WorkspaceChanges_Click(object sender, RoutedEventArgs e)
        {
            OpenChangesDialog();
        }

        private void OpenChangesDialog()
        {
            string root = FolderRootForPath(_currentPath);
            if (string.IsNullOrWhiteSpace(root))
                root = EffectiveFolderRoots().FirstOrDefault(Directory.Exists);
            if (string.IsNullOrWhiteSpace(root) && !string.IsNullOrWhiteSpace(_currentPath))
                root = Path.GetDirectoryName(_currentPath);

            var dlg = new ChangesDialog(this, App.DataDir, root, changedPath =>
            {
                if (!string.IsNullOrEmpty(changedPath) && File.Exists(changedPath))
                {
                    DocumentCache.Invalidate(changedPath);
                    UpsertWorkspaceIndexFile(changedPath);
                }
                else
                {
                    ScheduleWorkspaceIndexRefresh();
                }

                if (!string.IsNullOrEmpty(_currentPath) && !_editDirty)
                {
                    if (string.IsNullOrEmpty(changedPath)
                        || NoteStore.SamePath(changedPath, _currentPath)
                        || IsPathUnderDirectory(_currentPath, changedPath))
                    {
                        _ = ReloadCurrentAsync(true);
                    }
                }
            });
            dlg.ShowDialog();
            ReloadFolderTree();
        }

        private void CaptureWorkspaceSnapshotNow()
        {
            string root = FolderRootForPath(_currentPath) ?? EffectiveFolderRoots().FirstOrDefault(Directory.Exists);
            if (string.IsNullOrWhiteSpace(root) && !string.IsNullOrWhiteSpace(_currentPath))
                root = Path.GetDirectoryName(_currentPath);

            if (string.IsNullOrWhiteSpace(root) || !Directory.Exists(root))
            {
                StatusRight.Text = "请先打开文件夹或文档后再拍摄快照";
                return;
            }

            string label = AppDialog.Prompt(this, "拍摄全库快照", "为本次快照输入备注标签（可选）：",
                initialValue: string.Empty, selectStemOnly: false, confirmText: "拍摄快照");
            if (label == null) return;

            var session = WorkspaceSnapshotStore.Capture(App.DataDir, root, WorkspaceSnapshotStore.ReasonManual, label);
            if (session == null)
            {
                AppDialog.Error(this, "拍摄全库快照失败，请检查目录权限。", "工作区快照");
                return;
            }

            StatusRight.Text = string.Format("已拍摄全库快照：{0}（{1} 个文件）", session.Id, session.FileCount);
            ShowToast("已拍摄全库快照", string.Format("{0} · {1} 个文件", Path.GetFileName(root), session.FileCount), root);
        }

        private async Task JumpToSourceLineFromDiagramAsync(int oneBasedLine)
        {
            if (oneBasedLine < 1) oneBasedLine = 1;
            if (!_session.HasDocument || _currentKind != KindMarkdown) return;

            if (_currentMode == ModeRead)
            {
                _pendingGotoLine = oneBasedLine;
                await SwitchModeAsync(ModeSplit);
                return;
            }

            if (_webReady)
            {
                int totalLines = string.IsNullOrEmpty(_currentText)
                    ? oneBasedLine
                    : _currentText.Replace("\r\n", "\n").Split('\n').Length;
                PostObjectToPage("gotoLine", new { totalLines = Math.Max(totalLines, oneBasedLine), line = oneBasedLine });
                StatusRight.Text = "已跳转到源码第 " + oneBasedLine + " 行";
            }
        }

        private async Task ExportDiagramPdfAsync(string svgXml, double widthPx, double heightPx)
        {
            if (!_webReady || _web.Core == null || string.IsNullOrWhiteSpace(svgXml)) return;

            var dialog = new SaveFileDialog
            {
                Title = "导出图表为矢量 PDF",
                Filter = "PDF 矢量图|*.pdf",
                FileName = (string.IsNullOrEmpty(_currentPath) ? "diagram" : Path.GetFileNameWithoutExtension(_currentPath) + "-diagram") + ".pdf",
                InitialDirectory = Directory.Exists(App.Settings.LastDir) ? App.Settings.LastDir : null
            };
            if (dialog.ShowDialog(this) != true) return;

            PdfResolvedSettings resolved = PdfExportPlan.ResolveDiagramPage(widthPx, heightPx);
            string svgJson = System.Text.Json.JsonSerializer.Serialize(svgXml, HostJsonContext.Default.String);
            string wStr = (widthPx > 0 ? widthPx : 800).ToString(System.Globalization.CultureInfo.InvariantCulture);
            string hStr = (heightPx > 0 ? heightPx : 600).ToString(System.Globalization.CultureInfo.InvariantCulture);

            try
            {
                await _web.ExecuteScriptAsync(
                    "window.__mdviewer && window.__mdviewer.mountDiagramPdfStage ? window.__mdviewer.mountDiagramPdfStage("
                    + svgJson + "," + wStr + "," + hStr + ") : false");

                var settings = _web.Core.Environment.CreatePrintSettings();
                settings.Orientation = resolved.Landscape
                    ? Microsoft.Web.WebView2.Core.CoreWebView2PrintOrientation.Landscape
                    : Microsoft.Web.WebView2.Core.CoreWebView2PrintOrientation.Portrait;
                settings.PageWidth = resolved.PageWidthInches;
                settings.PageHeight = resolved.PageHeightInches;
                settings.MarginTop = resolved.MarginInches;
                settings.MarginBottom = resolved.MarginInches;
                settings.MarginLeft = resolved.MarginInches;
                settings.MarginRight = resolved.MarginInches;
                settings.ShouldPrintBackgrounds = true;
                settings.ShouldPrintHeaderAndFooter = false;

                bool ok = await _web.Core.PrintToPdfAsync(dialog.FileName, settings);
                if (ok)
                {
                    StatusRight.Text = "已导出矢量图表 PDF：" + Path.GetFileName(dialog.FileName);
                    ShowToast("已导出矢量 PDF", Path.GetFileName(dialog.FileName), dialog.FileName);
                }
                else
                {
                    AppDialog.Error(this, "导出矢量 PDF 失败。", "导出图表 PDF");
                }
            }
            catch (Exception ex)
            {
                Log.Error("导出矢量图表 PDF 失败", ex);
                AppDialog.Error(this, "导出矢量 PDF 失败：" + ex.Message, "出错了");
            }
            finally
            {
                try
                {
                    await _web.ExecuteScriptAsync(
                        "window.__mdviewer && window.__mdviewer.unmountDiagramPdfStage ? window.__mdviewer.unmountDiagramPdfStage() : false");
                }
                catch (Exception) { }
            }
        }

        private async Task CleanOrphanedAssetsAsync()
        {
            if (string.IsNullOrEmpty(_currentPath) || !File.Exists(_currentPath) || _currentKind != KindMarkdown)
            {
                StatusRight.Text = "请先打开并保存一篇 Markdown 文档";
                return;
            }

            string text = _currentMode == ModeRead ? _currentText : (await ReadSourceTextAsync() ?? _currentText);
            string path = _currentPath;
            List<string> orphans = await Task.Run(() => AttachmentLifecycle.FindOrphanedAssets(text, path));
            if (orphans.Count == 0)
            {
                AppDialog.Info(this, "当前文档的附件目录中没有未引用的孤儿图片。", "清理未引用附件");
                return;
            }

            string preview = string.Join("\n· ", orphans.Take(8).Select(Path.GetFileName));
            if (orphans.Count > 8) preview += "\n… 等共 " + orphans.Count + " 个文件";

            if (!AppDialog.Confirm(this,
                "以下附件图片未被当前文档（及同目录其他 Markdown）引用，确定移入 Windows 回收站吗？\n\n· " + preview,
                "清理未引用附件", "移入回收站", "取消", AppDialogIcon.Warning))
                return;

            List<string> recycled = null;
            List<string> errors = null;
            await Task.Run(() => AttachmentLifecycle.RecycleAssets(orphans, path, out recycled, out errors));

            if (errors != null && errors.Count > 0)
                ShowToast("部分附件未回收", string.Format("已回收 {0} 个，失败 {1} 个", recycled?.Count ?? 0, errors.Count), null);
            else
                ShowToast("已清理未引用附件", string.Format("已将 {0} 张图片移入回收站", recycled?.Count ?? 0), null);
            StatusRight.Text = string.Format("已回收 {0} 张未引用附件图片", recycled?.Count ?? 0);
        }
    }
}
