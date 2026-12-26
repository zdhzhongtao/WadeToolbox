using System;
using System.Collections.Generic;
using System.IO;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using MdViewer.Core;

namespace MdViewer
{
    /// <summary>侧栏「笔记」页签里的一行。</summary>
    public sealed class NoteRow
    {
        public string Id { get; set; }
        public string DocPath { get; set; }
        public string Title { get; set; }
        public string Detail { get; set; }

        /// <summary>bookmark / highlight / note。</summary>
        public string Kind { get; set; }

        public string Color { get; set; } = "yellow";
        public System.Windows.Media.Brush ColorBrush { get; set; }
        public Visibility ColorVisibility { get; set; } = Visibility.Collapsed;
        public Visibility EditVisibility { get; set; } = Visibility.Collapsed;

        public string Anchor { get; set; }
        public double Ratio { get; set; }
        public int Start { get; set; }
    }

    /// <summary>
    /// 标注与书签：数据在 notes.json，位置在渲染后的正文偏移。
    ///
    /// 取舍：偏移会随文档修改而漂移，所以每条都存了原文（Quote），
    /// 对不上时用原文在全文里搜一次 —— 大部分「改了两个字」的情况都能救回来，
    /// 真找不到就跳过那一条，不破坏排版。
    /// </summary>
    public partial class MainWindow
    {
        private NoteBook _notes;
        private bool _notesScopeAll;
        private bool _notesPanelDirty;
        private bool _pageHasAnnotations;

        private NoteBook Notes
        {
            get
            {
                if (_notes == null)
                {
                    try { App.NotesInitTask?.GetAwaiter().GetResult(); } catch (Exception) { }
                    _notes = App.PreloadedNotes ?? NoteStore.Load(App.DataDir);
                }
                return _notes;
            }
        }

        private void EnsureNotesPanelFilled()
        {
            if (!_notesPanelDirty) return;
            FillNotesPanel();
        }

        private void SaveNotes()
        {
            try
            {
                NoteStore.Save(App.DataDir, Notes);
            }
            catch (Exception ex)
            {
                Log.Error("保存标注失败", ex);
                ShowToast("保存标注失败", ex.Message);
                UpdateStatus();
            }
        }

        /// <summary>页面里选中文字后点了「高亮 / 批注」。</summary>
        private void HandleAnnotateRequest(string payloadJson)
        {
            if (string.IsNullOrEmpty(_currentPath) || string.IsNullOrWhiteSpace(payloadJson)) return;

            try
            {
                using (JsonDocument doc = JsonDocument.Parse(payloadJson))
                {
                    JsonElement root = doc.RootElement;
                    string act = Text(root, "act");
                    string color = NoteStore.NormalizeColor(Text(root, "color"));
                    string quote = Text(root, "text");
                    int start = Int(root, "start");
                    int end = Int(root, "end");
                    if (end <= start || string.IsNullOrEmpty(quote)) return;

                    string note = string.Empty;
                    string kind = "highlight";

                    if (act == "note")
                    {
                        var dialog = new NoteDialog(quote) { Owner = this };
                        if (dialog.ShowDialog() != true) return;
                        note = dialog.NoteText;
                        if (string.IsNullOrWhiteSpace(note)) return;
                        kind = "note";
                    }

                    var item = new Annotation
                    {
                        Path = _currentPath,
                        Start = start,
                        End = end,
                        Quote = quote,
                        Kind = kind,
                        Note = note ?? string.Empty,
                        Color = color
                    };

                    Notes.Annotations.Add(item);
                    SaveNotes();
                    PostAnnotationsToPage();
                    FillNotesPanel();

                    // 标注改由左侧「笔记」页签展示，状态栏右侧始终保留字数 / 阅读时长
                    UpdateStatus();
                }
            }
            catch (Exception ex)
            {
                Log.Error("添加标注失败", ex);
            }
        }

        private static string Text(JsonElement root, string name)
        {
            JsonElement value;
            return root.TryGetProperty(name, out value) && value.ValueKind == JsonValueKind.String
                ? value.GetString()
                : string.Empty;
        }

        private static int Int(JsonElement root, string name)
        {
            JsonElement value;
            if (!root.TryGetProperty(name, out value)) return 0;
            if (value.ValueKind == JsonValueKind.Number) return value.GetInt32();
            int parsed;
            return int.TryParse(value.ToString(), out parsed) ? parsed : 0;
        }

        private static string Shorten(string text, int max)
        {
            if (string.IsNullOrEmpty(text)) return string.Empty;
            string flat = text.Replace("\r", " ").Replace("\n", " ").Trim();
            return flat.Length <= max ? flat : flat.Substring(0, max) + "…";
        }

        /// <summary>页面排序表格后重新量出来的标注位置，按 Id 写回 notes.json。</summary>
        private void HandleAnnotationsMoved(string json)
        {
            if (string.IsNullOrEmpty(json) || Notes == null) return;

            try
            {
                var moved = JsonSerializer.Deserialize(json, HostJsonContext.Default.ListMovedAnnotation);
                if (moved == null || moved.Count == 0) return;

                bool changed = false;
                foreach (var item in moved)
                {
                    if (item == null || string.IsNullOrEmpty(item.id)) continue;
                    foreach (var note in Notes.Annotations)
                    {
                        if (note == null || !string.Equals(note.Id, item.id, StringComparison.Ordinal)) continue;
                        if (note.Start == item.start && note.End == item.end &&
                            string.Equals(note.Quote, item.quote, StringComparison.Ordinal)) continue;

                        note.Start = item.start;
                        note.End = item.end;
                        if (!string.IsNullOrEmpty(item.quote)) note.Quote = item.quote;
                        changed = true;
                        break;
                    }
                }

                if (changed) SaveNotes();
            }
            catch (Exception ex)
            {
                Log.Error("更新标注位置失败", ex);
            }
        }

        /// <summary>把当前文档的标注推给页面重画。</summary>
        private void PostAnnotationsToPage(bool skipIfEmpty = false)
        {
            if (!_webReady || string.IsNullOrEmpty(_currentPath)) return;
            try
            {
                var items = NoteStore.AnnotationsFor(Notes, _currentPath);
                if (skipIfEmpty && items.Count == 0)
                {
                    _pageHasAnnotations = false;
                    return;
                }
                _pageHasAnnotations = items.Count > 0;
                string json = NoteStore.ToPageJson(items);

                // payload 是数组，不能走 PostToPage（那个只发字符串）
                string message = "{\"kind\":\"annotations\",\"payload\":" + json + "}";
                _web.PostJson(message);
            }
            catch (Exception ex)
            {
                Log.Error("推送标注失败", ex);
            }
        }

        /// <summary>把当前位置加成书签（记锚点 + 比例，标题当名字）。</summary>
        private async void AddBookmark()
        {
            if (string.IsNullOrEmpty(_currentPath) || !_webReady)
            {
                StatusRight.Text = "先打开一篇文档再打书签";
                return;
            }

            string docPath = _currentPath;
            int seq = _openSeq;
            try
            {
                string raw = await _web.ExecuteScriptAsync(
                    "window.__mdviewer ? window.__mdviewer.getScroll() : ''");
                if (seq != _openSeq || !NoteStore.SamePath(docPath, _currentPath)) return;
                if (string.IsNullOrEmpty(raw) || raw == "\"\"") return;

                string inner = JsonSerializer.Deserialize(raw, HostJsonContext.Default.String);
                if (string.IsNullOrWhiteSpace(inner)) return;

                string anchor = string.Empty;
                double ratio = 0;
                using (JsonDocument doc = JsonDocument.Parse(inner))
                {
                    JsonElement el;
                    if (doc.RootElement.TryGetProperty("ratio", out el)) ratio = el.GetDouble();
                    if (doc.RootElement.TryGetProperty("anchor", out el) && el.ValueKind == JsonValueKind.String)
                        anchor = el.GetString();
                }

                string label = string.IsNullOrEmpty(anchor) ? string.Empty : FindHeadingText(anchor);
                if (string.IsNullOrWhiteSpace(label))
                    label = string.Format("第 {0:0}% 处", Math.Round(ratio * 100));

                var item = new Bookmark
                {
                    Path = _currentPath,
                    Anchor = anchor ?? string.Empty,
                    ScrollRatio = Math.Round(ratio, 4),
                    Label = label
                };

                Notes.Bookmarks.Add(item);
                SaveNotes();
                FillNotesPanel();
                UpdateStatus();
            }
            catch (Exception ex)
            {
                Log.Error("添加书签失败", ex);
            }
        }

        /// <summary>从目录里找锚点对应的标题文字。</summary>
        private string FindHeadingText(string anchor)
        {
            if (string.IsNullOrEmpty(anchor) || _doc == null || _doc.Toc == null) return string.Empty;
            foreach (var item in _doc.Toc)
            {
                if (string.Equals(item.Id, anchor, StringComparison.Ordinal)) return item.Text;
            }
            return string.Empty;
        }

        /// <summary>页面里点击已有高亮浮卡的「换色 / 编辑批注 / 删除」。</summary>
        private void HandleEditAnnotRequest(string payloadJson)
        {
            if (string.IsNullOrWhiteSpace(payloadJson)) return;
            try
            {
                using (JsonDocument doc = JsonDocument.Parse(payloadJson))
                {
                    JsonElement root = doc.RootElement;
                    string act = Text(root, "act");
                    string id = Text(root, "id");
                    if (string.IsNullOrEmpty(id)) return;

                    if (act == "delete")
                    {
                        if (NoteStore.RemoveAnnotation(Notes, id))
                        {
                            SaveNotes();
                            FillNotesPanel();
                            PostAnnotationsToPage();
                            UpdateStatus();
                        }
                        return;
                    }

                    if (act == "color")
                    {
                        string color = NoteStore.NormalizeColor(Text(root, "color"));
                        if (NoteStore.UpdateAnnotation(Notes, id, null, color))
                        {
                            SaveNotes();
                            FillNotesPanel();
                            PostAnnotationsToPage();
                        }
                        return;
                    }

                    if (act == "edit")
                    {
                        EditAnnotationById(id);
                    }
                }
            }
            catch (Exception ex)
            {
                Log.Error("编辑标注失败", ex);
            }
        }

        private void EditAnnotationById(string id)
        {
            if (string.IsNullOrEmpty(id) || Notes == null || Notes.Annotations == null) return;
            Annotation target = null;
            foreach (var item in Notes.Annotations)
            {
                if (item != null && string.Equals(item.Id, id, StringComparison.Ordinal))
                {
                    target = item;
                    break;
                }
            }
            if (target == null) return;

            var dialog = new NoteDialog(target.Quote, target.Note, string.IsNullOrWhiteSpace(target.Note) ? "添加批注" : "编辑批注")
            {
                Owner = this
            };
            if (dialog.ShowDialog() != true) return;
            if (NoteStore.UpdateAnnotation(Notes, id, dialog.NoteText))
            {
                SaveNotes();
                FillNotesPanel();
                PostAnnotationsToPage();
                UpdateStatus();
            }
        }

        private void NoteRowEdit_Click(object sender, RoutedEventArgs e)
        {
            e.Handled = true;
            var btn = sender as FrameworkElement;
            var row = btn == null ? null : btn.DataContext as NoteRow;
            if (row == null || row.Kind == "bookmark") return;
            EditAnnotationById(row.Id);
        }

        private void NoteScope_Changed(object sender, RoutedEventArgs e)
        {
            if (NoteScopeAll == null) return;
            _notesScopeAll = NoteScopeAll.IsChecked == true;
            FillNotesPanel();
        }

        private void ExportNotes_Click(object sender, RoutedEventArgs e)
        {
            ExportNotesMarkdown();
        }

        private void ExportNotesMarkdown()
        {
            string scopePath = _notesScopeAll ? null : _currentPath;
            string md = NoteStore.ExportToMarkdown(Notes, scopePath);
            if (string.IsNullOrWhiteSpace(md))
            {
                StatusRight.Text = _notesScopeAll ? "还没有任何可导出的笔记或书签" : "当前文档还没有笔记或书签";
                return;
            }

            string baseName = _notesScopeAll || string.IsNullOrEmpty(_currentPath)
                ? "阅读笔记汇总"
                : Path.GetFileNameWithoutExtension(_currentPath) + "-笔记";

            var dialog = new Microsoft.Win32.SaveFileDialog
            {
                Title = "导出笔记为 Markdown",
                Filter = "Markdown 文件|*.md",
                FileName = baseName + ".md",
                InitialDirectory = Directory.Exists(App.Settings.LastDir) ? App.Settings.LastDir : null
            };
            if (dialog.ShowDialog(this) != true) return;

            try
            {
                AtomicFile.WriteAllText(dialog.FileName, md, keepBackup: false);
                StatusRight.Text = "已导出笔记：" + Path.GetFileName(dialog.FileName);
                ShowToast("已导出笔记为 Markdown", Path.GetFileName(dialog.FileName), dialog.FileName);
            }
            catch (Exception ex)
            {
                Log.Error("导出笔记失败", ex);
                AppDialog.Error(this, "导出笔记失败：" + ex.Message, "出错了");
            }
        }

        private static System.Windows.Media.Brush AnnotColorBrush(string color)
        {
            switch (NoteStore.NormalizeColor(color))
            {
                // 与 style.css 的 --annot-* 色板保持同值，侧栏色条与正文高亮一致。
                case "green": return Swatch("#4ADE80");
                case "blue": return Swatch("#60A5FA");
                case "pink": return Swatch("#F472B6");
                case "underline": return Swatch("#8B5CF6");
                default: return Swatch("#FACC15");
            }
        }

        /// <summary>重建侧栏「笔记」页签的内容（支持当前文档 / 跨文档全部聚合）。</summary>
        private void FillNotesPanel()
        {
            if (BookmarkList == null) return;
            _notesPanelDirty = false;

            var bookmarks = new List<NoteRow>();
            var annotations = new List<NoteRow>();

            if (_notesScopeAll)
            {
                foreach (string docPath in NoteStore.PathsIn(Notes))
                {
                    string docName = Path.GetFileName(docPath);
                    foreach (var item in NoteStore.BookmarksFor(Notes, docPath))
                    {
                        bookmarks.Add(new NoteRow
                        {
                            Id = item.Id,
                            DocPath = docPath,
                            Kind = "bookmark",
                            Title = item.Label,
                            Detail = docName,
                            Anchor = item.Anchor,
                            Ratio = item.ScrollRatio
                        });
                    }
                    foreach (var item in NoteStore.AnnotationsFor(Notes, docPath))
                    {
                        string detail = item.Kind == "note"
                            ? docName + " · " + Shorten(item.Note, 48)
                            : docName;
                        annotations.Add(new NoteRow
                        {
                            Id = item.Id,
                            DocPath = docPath,
                            Kind = item.Kind == "note" ? "note" : "highlight",
                            Color = NoteStore.NormalizeColor(item.Color),
                            ColorBrush = AnnotColorBrush(item.Color),
                            ColorVisibility = Visibility.Visible,
                            EditVisibility = Visibility.Visible,
                            Title = Shorten(item.Quote, 40),
                            Detail = detail,
                            Start = item.Start
                        });
                    }
                }
            }
            else if (!string.IsNullOrEmpty(_currentPath))
            {
                foreach (var item in NoteStore.BookmarksFor(Notes, _currentPath))
                {
                    bookmarks.Add(new NoteRow
                    {
                        Id = item.Id,
                        DocPath = _currentPath,
                        Kind = "bookmark",
                        Title = item.Label,
                        Detail = item.Anchor,
                        Anchor = item.Anchor,
                        Ratio = item.ScrollRatio
                    });
                }

                foreach (var item in NoteStore.AnnotationsFor(Notes, _currentPath))
                {
                    annotations.Add(new NoteRow
                    {
                        Id = item.Id,
                        DocPath = _currentPath,
                        Kind = item.Kind == "note" ? "note" : "highlight",
                        Color = NoteStore.NormalizeColor(item.Color),
                        ColorBrush = AnnotColorBrush(item.Color),
                        ColorVisibility = Visibility.Visible,
                        EditVisibility = Visibility.Visible,
                        Title = Shorten(item.Quote, 40),
                        Detail = item.Kind == "note" ? Shorten(item.Note, 60) : "高亮",
                        Start = item.Start
                    });
                }
            }

            BookmarkList.ItemsSource = bookmarks;
            AnnotationList.ItemsSource = annotations;
            BookmarkEmpty.Visibility = bookmarks.Count == 0 ? Visibility.Visible : Visibility.Collapsed;
            AnnotationEmpty.Visibility = annotations.Count == 0 ? Visibility.Visible : Visibility.Collapsed;
            int totalNotes = bookmarks.Count + annotations.Count;
            NoteCount.Text = totalNotes == 0 ? string.Empty : totalNotes.ToString();
            NoteCount.Visibility = totalNotes == 0 ? Visibility.Collapsed : Visibility.Visible;
            if (TabNotes != null && TabNotes.IsChecked == true)
                UpdateSidebarContextLabel("notes");
        }

        private async void BookmarkList_MouseDoubleClick(object sender, System.Windows.Input.MouseButtonEventArgs e)
        {
            var row = BookmarkList.SelectedItem as NoteRow;
            if (row == null) return;

            if (!string.IsNullOrEmpty(row.DocPath) && !NoteStore.SamePath(row.DocPath, _currentPath))
            {
                if (!File.Exists(row.DocPath))
                {
                    AppDialog.Warn(this, "该书签对应的文档已不存在：\n" + row.DocPath, "找不到文档");
                    return;
                }
                await OpenFileAsync(row.DocPath, false);
            }
            if (!_webReady) return;

            if (!string.IsNullOrEmpty(row.Anchor) && FindHeadingText(row.Anchor).Length > 0)
            {
                PostToPage("scrollTo", row.Anchor);
            }
            else
            {
                try
                {
                    string json = JsonSerializer.Serialize(
                        new RestoreMessage
                        {
                            kind = "restore",
                            payload = new ScrollPayload { y = 0, ratio = row.Ratio }
                        },
                        HostJsonContext.Default.RestoreMessage);
                    _web.PostJson(json);
                }
                catch (Exception ex)
                {
                    Log.Error("按比例跳转书签失败", ex);
                }
            }
        }

        private async void AnnotationList_MouseDoubleClick(object sender, System.Windows.Input.MouseButtonEventArgs e)
        {
            var row = AnnotationList.SelectedItem as NoteRow;
            if (row == null) return;

            if (!string.IsNullOrEmpty(row.DocPath) && !NoteStore.SamePath(row.DocPath, _currentPath))
            {
                if (!File.Exists(row.DocPath))
                {
                    AppDialog.Warn(this, "该标注对应的文档已不存在：\n" + row.DocPath, "找不到文档");
                    return;
                }
                await OpenFileAsync(row.DocPath, false);
            }
            if (!_webReady) return;

            try
            {
                string id = JsonSerializer.Serialize(row.Id ?? string.Empty, HostJsonContext.Default.String);
                string script = "(function(){var id=" + id + ";var all=document.querySelectorAll('mark.annot');"
                    + "for(var i=0;i<all.length;i++){if(all[i].getAttribute('data-annot')===id){all[i].scrollIntoView({block:'center',behavior:'smooth'});break;}}})()";
                await _web.ExecuteScriptAsync(script);
            }
            catch (Exception ex)
            {
                Log.Error("跳转标注失败", ex);
            }
        }

        private void NoteRowDelete_Click(object sender, RoutedEventArgs e)
        {
            e.Handled = true;
            var btn = sender as FrameworkElement;
            var row = btn == null ? null : btn.DataContext as NoteRow;
            if (row == null) return;
            RemoveNoteRow(row);
        }

        private void RemoveNoteRow(NoteRow row)
        {
            if (row == null) return;
            bool removed = row.Kind == "bookmark"
                ? NoteStore.RemoveBookmark(Notes, row.Id)
                : NoteStore.RemoveAnnotation(Notes, row.Id);
            if (!removed) return;
            SaveNotes();
            FillNotesPanel();
            PostAnnotationsToPage();
            UpdateStatus();
        }

        private void DeleteSelectedNote(ListBox list)
        {
            if (list == null) return;
            RemoveNoteRow(list.SelectedItem as NoteRow);
        }

        /// <summary>书签/标注列表上按 Delete 只删当前聚焦的那一个列表里的选中项。</summary>
        private void NoteList_KeyDown(object sender, System.Windows.Input.KeyEventArgs e)
        {
            if (e.Key != System.Windows.Input.Key.Delete) return;
            e.Handled = true;
            DeleteSelectedNote(sender as ListBox);
        }

        private void UpdateNoteCountBadge()
        {
            if (NoteCount == null) return;
            int totalNotes = 0;
            if (_notesScopeAll)
            {
                totalNotes = (Notes.Bookmarks == null ? 0 : Notes.Bookmarks.Count)
                    + (Notes.Annotations == null ? 0 : Notes.Annotations.Count);
            }
            else if (!string.IsNullOrEmpty(_currentPath))
            {
                if (Notes.Bookmarks != null)
                {
                    foreach (var item in Notes.Bookmarks)
                    {
                        if (item != null && NoteStore.SamePath(item.Path, _currentPath)) totalNotes++;
                    }
                }
                if (Notes.Annotations != null)
                {
                    foreach (var item in Notes.Annotations)
                    {
                        if (item != null && NoteStore.SamePath(item.Path, _currentPath)) totalNotes++;
                    }
                }
            }
            NoteCount.Text = totalNotes == 0 ? string.Empty : totalNotes.ToString();
            NoteCount.Visibility = totalNotes == 0 ? Visibility.Collapsed : Visibility.Visible;
        }

        /// <summary>换文档时刷新笔记面板；面板未展开时只更新徽章计数，切过去时再按需构建列表。</summary>
        private void RefreshNotesForDocument()
        {
            if (NotesPanel != null && NotesPanel.Visibility == Visibility.Visible)
            {
                FillNotesPanel();
            }
            else
            {
                _notesPanelDirty = true;
                UpdateNoteCountBadge();
            }
        }
    }
}
