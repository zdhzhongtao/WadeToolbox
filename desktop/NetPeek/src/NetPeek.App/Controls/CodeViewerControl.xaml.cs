using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using ICSharpCode.AvalonEdit.Folding;
using ICSharpCode.AvalonEdit.Search;
using NetPeek.App.Themes;

namespace NetPeek.App.Controls;

public partial class CodeViewerControl : UserControl
{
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

    private readonly FoldingManager _foldingManager;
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

    public CodeViewerControl()
    {
        InitializeComponent();
        Editor.Options.HighlightCurrentLine = true;
        Editor.Options.EnableHyperlinks = false;
        Editor.Options.EnableEmailHyperlinks = false;
        Editor.Options.ConvertTabsToSpaces = true;
        Editor.Options.IndentationSize = 4;

        _foldingManager = FoldingManager.Install(Editor.TextArea);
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
        ctrl._foldingManager.Clear();
        ctrl.Editor.Document.Text = text;
        ctrl.UpdateBraceFoldings(text);
        if (ctrl.FindBar.Visibility == Visibility.Visible && !string.IsNullOrEmpty(ctrl.FindBox.Text))
            ctrl.RecomputeMatches();
    }

    private static void OnThemeOrLangChanged(DependencyObject d, DependencyPropertyChangedEventArgs e)
    {
        ((CodeViewerControl)d).ApplyThemeAndHighlighting();
    }

    private void ApplyThemeAndHighlighting()
    {
        bool isIl = string.Equals(LanguageMode, "IL", StringComparison.OrdinalIgnoreCase);
        Editor.SyntaxHighlighting = isIl
            ? SyntaxHighlightingProvider.GetIL(IsDarkTheme)
            : SyntaxHighlightingProvider.GetCSharp(IsDarkTheme);

        Editor.TextArea.TextView.CurrentLineBackground = IsDarkTheme
            ? new SolidColorBrush(Color.FromArgb(0x18, 0xE8, 0xED, 0xF2))
            : new SolidColorBrush(Color.FromArgb(0x12, 0x15, 0x19, 0x1E));
        Editor.TextArea.TextView.CurrentLineBorder = new Pen(Brushes.Transparent, 0);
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
