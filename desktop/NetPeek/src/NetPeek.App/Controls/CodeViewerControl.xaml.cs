using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using ICSharpCode.AvalonEdit.Document;
using ICSharpCode.AvalonEdit.Folding;
using ICSharpCode.AvalonEdit.Rendering;
using NetPeek.App.Themes;
using NetPeek.Core.Models;

namespace NetPeek.App.Controls;

public sealed class SymbolNavigateEventArgs : RoutedEventArgs
{
    public SymbolReferenceSpan Span { get; }

    public SymbolNavigateEventArgs(RoutedEvent routedEvent, object source, SymbolReferenceSpan span)
        : base(routedEvent, source)
    {
        Span = span;
    }
}

public partial class CodeViewerControl : UserControl
{
    public static readonly RoutedEvent SymbolNavigateRequestedEvent =
        EventManager.RegisterRoutedEvent(
            nameof(SymbolNavigateRequested),
            RoutingStrategy.Bubble,
            typeof(EventHandler<SymbolNavigateEventArgs>),
            typeof(CodeViewerControl));

    public event EventHandler<SymbolNavigateEventArgs> SymbolNavigateRequested
    {
        add => AddHandler(SymbolNavigateRequestedEvent, value);
        remove => RemoveHandler(SymbolNavigateRequestedEvent, value);
    }

    public static readonly DependencyProperty CodeTextProperty =
        DependencyProperty.Register(nameof(CodeText), typeof(string), typeof(CodeViewerControl),
            new PropertyMetadata("", OnCodeTextChanged));

    public static readonly DependencyProperty LanguageModeProperty =
        DependencyProperty.Register(nameof(LanguageMode), typeof(string), typeof(CodeViewerControl),
            new PropertyMetadata("CSharp", OnThemeOrLangChanged));

    public static readonly DependencyProperty IsDarkThemeProperty =
        DependencyProperty.Register(nameof(IsDarkTheme), typeof(bool), typeof(CodeViewerControl),
            new PropertyMetadata(false, OnThemeOrLangChanged));

    public static readonly DependencyProperty WordWrapEnabledProperty =
        DependencyProperty.Register(nameof(WordWrapEnabled), typeof(bool), typeof(CodeViewerControl),
            new PropertyMetadata(false, (d, e) => ((CodeViewerControl)d).Editor.WordWrap = (bool)e.NewValue));

    public static readonly DependencyProperty CodeFontSizeProperty =
        DependencyProperty.Register(nameof(CodeFontSize), typeof(double), typeof(CodeViewerControl),
            new PropertyMetadata(13.0, (d, e) => ((CodeViewerControl)d).Editor.FontSize = Math.Clamp((double)e.NewValue, 10, 28)));

    public static readonly DependencyProperty SymbolSpansProperty =
        DependencyProperty.Register(nameof(SymbolSpans), typeof(IReadOnlyList<SymbolReferenceSpan>), typeof(CodeViewerControl),
            new PropertyMetadata(null, OnSymbolSpansChanged));

    public static readonly DependencyProperty HighlightLineNumberProperty =
        DependencyProperty.Register(nameof(HighlightLineNumber), typeof(int), typeof(CodeViewerControl),
            new PropertyMetadata(0));

    public static readonly DependencyProperty HighlightRequestVersionProperty =
        DependencyProperty.Register(nameof(HighlightRequestVersion), typeof(int), typeof(CodeViewerControl),
            new PropertyMetadata(0, OnHighlightRequestVersionChanged));

    private const int MaxFoldingTextLength = 400_000;
    private readonly FoldingManager _foldingManager;
    private readonly SymbolLinkColorizer _symbolLinkColorizer = new();
    private readonly List<int> _matchOffsets = new();
    private int _currentMatchIndex = -1;

    public string CodeText
    {
        get => (string)GetValue(CodeTextProperty);
        set => SetValue(CodeTextProperty, value);
    }

    public string LanguageMode
    {
        get => (string)GetValue(LanguageModeProperty);
        set => SetValue(LanguageModeProperty, value);
    }

    public bool IsDarkTheme
    {
        get => (bool)GetValue(IsDarkThemeProperty);
        set => SetValue(IsDarkThemeProperty, value);
    }

    public bool WordWrapEnabled
    {
        get => (bool)GetValue(WordWrapEnabledProperty);
        set => SetValue(WordWrapEnabledProperty, value);
    }

    public double CodeFontSize
    {
        get => (double)GetValue(CodeFontSizeProperty);
        set => SetValue(CodeFontSizeProperty, value);
    }

    public IReadOnlyList<SymbolReferenceSpan>? SymbolSpans
    {
        get => (IReadOnlyList<SymbolReferenceSpan>?)GetValue(SymbolSpansProperty);
        set => SetValue(SymbolSpansProperty, value);
    }

    public int HighlightLineNumber
    {
        get => (int)GetValue(HighlightLineNumberProperty);
        set => SetValue(HighlightLineNumberProperty, value);
    }

    public int HighlightRequestVersion
    {
        get => (int)GetValue(HighlightRequestVersionProperty);
        set => SetValue(HighlightRequestVersionProperty, value);
    }

    private bool IsIlMode => string.Equals(LanguageMode, "IL", StringComparison.OrdinalIgnoreCase);

    public CodeViewerControl()
    {
        InitializeComponent();
        Editor.Options.HighlightCurrentLine = true;
        Editor.Options.EnableHyperlinks = false;
        Editor.Options.EnableEmailHyperlinks = false;
        Editor.Options.ConvertTabsToSpaces = true;
        Editor.Options.IndentationSize = 4;

        _foldingManager = FoldingManager.Install(Editor.TextArea);
        Editor.TextArea.TextView.LineTransformers.Add(_symbolLinkColorizer);
        Editor.TextArea.PreviewKeyDown += TextArea_PreviewKeyDown;
        Editor.TextArea.TextView.MouseMove += TextView_MouseMove;
        Editor.TextArea.TextView.MouseLeave += TextView_MouseLeave;
        Editor.TextArea.TextView.PreviewMouseLeftButtonDown += TextView_PreviewMouseLeftButtonDown;
        PreviewKeyUp += Control_PreviewKeyUp;

        ApplyThemeAndHighlighting();
    }

    public void OpenFindBar()
    {
        FindBar.Visibility = Visibility.Visible;
        FindBox.Focus();
        FindBox.SelectAll();
    }

    private static void OnCodeTextChanged(DependencyObject d, DependencyPropertyChangedEventArgs e)
    {
        var ctrl = (CodeViewerControl)d;
        var text = e.NewValue as string ?? "";
        if (string.Equals(ctrl.Editor.Document.Text, text, StringComparison.Ordinal))
            return;
        ctrl.ClearHoveredSymbol();
        ctrl._foldingManager.Clear();
        ctrl.Editor.Document.Text = text;
        if (text.Length <= MaxFoldingTextLength)
            ctrl.UpdateBraceFoldings(text);
        if (ctrl.FindBar.Visibility == Visibility.Visible && !string.IsNullOrEmpty(ctrl.FindBox.Text))
            ctrl.RecomputeMatches();
    }

    private static void OnThemeOrLangChanged(DependencyObject d, DependencyPropertyChangedEventArgs e)
    {
        var ctrl = (CodeViewerControl)d;
        ctrl.ClearHoveredSymbol();
        ctrl.ApplyThemeAndHighlighting();
    }

    private static void OnSymbolSpansChanged(DependencyObject d, DependencyPropertyChangedEventArgs e)
    {
        ((CodeViewerControl)d).ClearHoveredSymbol();
    }

    private static void OnHighlightRequestVersionChanged(DependencyObject d, DependencyPropertyChangedEventArgs e)
    {
        var ctrl = (CodeViewerControl)d;
        ctrl.ScrollAndHighlightDefinitionLine(ctrl.HighlightLineNumber);
    }

    private void ScrollAndHighlightDefinitionLine(int lineNumber)
    {
        if (lineNumber <= 0 || Editor.Document.LineCount == 0)
            return;

        int clamped = Math.Clamp(lineNumber, 1, Editor.Document.LineCount);
        var line = Editor.Document.GetLineByNumber(clamped);
        var lineText = Editor.Document.GetText(line.Offset, line.Length);
        int leadingSpaces = 0;
        while (leadingSpaces < lineText.Length && char.IsWhiteSpace(lineText[leadingSpaces]))
            leadingSpaces++;

        int selOffset = line.Offset + leadingSpaces;
        int selLength = Math.Max(0, line.Length - leadingSpaces);
        Editor.Select(selOffset, selLength);
        Editor.CaretOffset = selOffset;
        Editor.ScrollToLine(clamped);
    }

    private void ApplyThemeAndHighlighting()
    {
        Editor.SyntaxHighlighting = IsIlMode
            ? SyntaxHighlightingProvider.GetIL(IsDarkTheme)
            : SyntaxHighlightingProvider.GetCSharp(IsDarkTheme);

        Editor.TextArea.TextView.CurrentLineBackground =
            TryFindResource("Brush.Editor.CurrentLine") as Brush
            ?? Application.Current?.TryFindResource("Brush.Editor.CurrentLine") as Brush
            ?? Brushes.Transparent;
        Editor.TextArea.TextView.CurrentLineBorder = new Pen(Brushes.Transparent, 0);

        _symbolLinkColorizer.LinkBrush =
            TryFindResource("Brush.Editor.SymbolLink") as Brush
            ?? Application.Current?.TryFindResource("Brush.Editor.SymbolLink") as Brush
            ?? TryFindResource("Brush.Accent") as Brush
            ?? Application.Current?.TryFindResource("Brush.Accent") as Brush
            ?? Brushes.Transparent;
        Editor.TextArea.TextView.Redraw();
    }

    private void TextArea_PreviewKeyDown(object sender, KeyEventArgs e)
    {
        if (IsIlMode || e.Key != Key.F12 || Keyboard.Modifiers != ModifierKeys.None)
            return;

        var span = SymbolSpanLookup.FindAtOffset(SymbolSpans, Editor.CaretOffset, allowEndBoundary: true);
        if (span is null)
            return;

        ClearHoveredSymbol();
        RaiseEvent(new SymbolNavigateEventArgs(SymbolNavigateRequestedEvent, this, span));
        e.Handled = true;
    }

    private void TextView_MouseMove(object sender, MouseEventArgs e)
    {
        if (IsIlMode || (Keyboard.Modifiers & ModifierKeys.Control) == 0)
        {
            ClearHoveredSymbol();
            return;
        }

        var span = HitTestSymbolSpan(e.GetPosition(Editor), allowEndBoundary: false);
        if (span is null)
        {
            ClearHoveredSymbol();
            return;
        }

        SetHoveredSymbol(span);
    }

    private void TextView_MouseLeave(object sender, MouseEventArgs e) => ClearHoveredSymbol();

    private void Control_PreviewKeyUp(object sender, KeyEventArgs e)
    {
        if (e.Key is Key.LeftCtrl or Key.RightCtrl)
            ClearHoveredSymbol();
    }

    private void TextView_PreviewMouseLeftButtonDown(object sender, MouseButtonEventArgs e)
    {
        if (IsIlMode || (Keyboard.Modifiers & ModifierKeys.Control) == 0)
            return;

        var span = HitTestSymbolSpan(e.GetPosition(Editor), allowEndBoundary: false);
        if (span is null)
            return;

        ClearHoveredSymbol();
        RaiseEvent(new SymbolNavigateEventArgs(SymbolNavigateRequestedEvent, this, span));
        e.Handled = true;
    }

    private SymbolReferenceSpan? HitTestSymbolSpan(Point editorPoint, bool allowEndBoundary)
    {
        var spans = SymbolSpans;
        if (spans is null || spans.Count == 0)
            return null;

        var pos = Editor.GetPositionFromPoint(editorPoint);
        if (pos is null)
            return null;

        int line = pos.Value.Line;
        int col = pos.Value.Column;
        if (line < 1 || line > Editor.Document.LineCount)
            return null;

        int offset = Editor.Document.GetOffset(line, col);
        return SymbolSpanLookup.FindAtOffset(spans, offset, allowEndBoundary);
    }

    private void SetHoveredSymbol(SymbolReferenceSpan span)
    {
        if (_symbolLinkColorizer.ActiveSpan == span)
            return;

        var prev = _symbolLinkColorizer.ActiveSpan;
        _symbolLinkColorizer.ActiveSpan = span;
        Editor.TextArea.TextView.Cursor = Cursors.Hand;
        RedrawSpan(prev);
        RedrawSpan(span);
    }

    private void ClearHoveredSymbol()
    {
        if (_symbolLinkColorizer.ActiveSpan is null)
            return;

        var prev = _symbolLinkColorizer.ActiveSpan;
        _symbolLinkColorizer.ActiveSpan = null;
        Editor.TextArea.TextView.ClearValue(CursorProperty);
        RedrawSpan(prev);
    }

    private void RedrawSpan(SymbolReferenceSpan? span)
    {
        if (span is null) return;
        int docLen = Editor.Document.TextLength;
        if (span.StartOffset < 0 || span.StartOffset >= docLen) return;
        int length = Math.Min(span.Length, docLen - span.StartOffset);
        if (length <= 0) return;
        Editor.TextArea.TextView.Redraw(span.StartOffset, length);
    }

    private sealed class SymbolLinkColorizer : DocumentColorizingTransformer
    {
        public SymbolReferenceSpan? ActiveSpan { get; set; }
        public Brush LinkBrush { get; set; } = Brushes.Transparent;

        protected override void ColorizeLine(DocumentLine line)
        {
            var span = ActiveSpan;
            if (span is null) return;

            int lineStart = line.Offset;
            int lineEnd = line.EndOffset;
            int start = Math.Max(lineStart, span.StartOffset);
            int end = Math.Min(lineEnd, span.EndOffset);
            if (start >= end) return;

            ChangeLinePart(start, end, element =>
            {
                if (LinkBrush != Brushes.Transparent)
                    element.TextRunProperties.SetForegroundBrush(LinkBrush);
                element.TextRunProperties.SetTextDecorations(TextDecorations.Underline);
            });
        }
    }

    private void UpdateBraceFoldings(string text)
    {
        var foldings = new List<NewFolding>();
        var stack = new Stack<int>();
        for (int i = 0; i < text.Length; i++)
        {
            if (text[i] == '{') stack.Push(i);
            else if (text[i] == '}' && stack.Count > 0)
            {
                int start = stack.Pop();
                if (i - start > 2 && text.AsSpan(start, i - start).IndexOf('\n') >= 0)
                    foldings.Add(new NewFolding(start, i + 1));
            }
        }
        foldings.Sort((a, b) => a.StartOffset.CompareTo(b.StartOffset));
        _foldingManager.UpdateFoldings(foldings, -1);
    }

    private void Editor_PreviewMouseWheel(object sender, MouseWheelEventArgs e)
    {
        if (Keyboard.Modifiers == ModifierKeys.Control)
        {
            CodeFontSize = Math.Clamp(CodeFontSize + (e.Delta > 0 ? 1 : -1), 10, 28);
            e.Handled = true;
        }
    }

    private void FindBox_TextChanged(object sender, TextChangedEventArgs e) => RecomputeMatches();

    private void FindBox_KeyDown(object sender, KeyEventArgs e)
    {
        if (e.Key == Key.Enter)
        {
            NavigateMatch(Keyboard.Modifiers == ModifierKeys.Shift ? -1 : 1);
            e.Handled = true;
        }
        else if (e.Key == Key.Escape)
        {
            FindBar.Visibility = Visibility.Collapsed;
            Editor.Focus();
            e.Handled = true;
        }
    }

    private void FindNext_Click(object sender, RoutedEventArgs e) => NavigateMatch(1);
    private void FindPrev_Click(object sender, RoutedEventArgs e) => NavigateMatch(-1);
    private void CloseFind_Click(object sender, RoutedEventArgs e)
    {
        FindBar.Visibility = Visibility.Collapsed;
        Editor.Focus();
    }

    private void RecomputeMatches()
    {
        _matchOffsets.Clear();
        _currentMatchIndex = -1;
        var q = FindBox.Text;
        var text = Editor.Text;
        if (string.IsNullOrEmpty(q) || string.IsNullOrEmpty(text))
        {
            FindCountText.Text = "";
            return;
        }

        int pos = 0;
        while ((pos = text.IndexOf(q, pos, StringComparison.OrdinalIgnoreCase)) >= 0)
        {
            _matchOffsets.Add(pos);
            pos += q.Length;
            if (_matchOffsets.Count >= 2000) break;
        }

        if (_matchOffsets.Count > 0)
        {
            _currentMatchIndex = 0;
            SelectCurrentMatch(q.Length);
        }
        else
        {
            FindCountText.Text = "0 匹配";
        }
    }

    private void NavigateMatch(int delta)
    {
        if (_matchOffsets.Count == 0) return;
        _currentMatchIndex = (_currentMatchIndex + delta + _matchOffsets.Count) % _matchOffsets.Count;
        SelectCurrentMatch(FindBox.Text.Length);
    }

    private void SelectCurrentMatch(int length)
    {
        int offset = _matchOffsets[_currentMatchIndex];
        Editor.Select(offset, length);
        var loc = Editor.Document.GetLocation(offset);
        Editor.ScrollTo(loc.Line, loc.Column);
        FindCountText.Text = $"{_currentMatchIndex + 1} / {_matchOffsets.Count}";
    }
}
