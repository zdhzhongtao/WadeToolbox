using CommunityToolkit.Mvvm.ComponentModel;
using NetPeek.Core.Models;

namespace NetPeek.App.ViewModels;

public enum CodeViewMode
{
    CSharp,
    IL,
    SplitCSharpAndIL
}

public sealed partial class CodeTabViewModel : ObservableObject
{
    public string TabKey { get; }
    public bool IsDiffTab { get; }
    public bool IsResourceTab { get; }

    [ObservableProperty] private bool _isActive;
    [ObservableProperty] private string _title;
    [ObservableProperty] private string _breadcrumb;
    [ObservableProperty] private string? _moduleFilePath;
    [ObservableProperty] private int _metadataToken;
    [ObservableProperty] private bool _isType;
    [ObservableProperty] private bool _isHeader;

    [ObservableProperty] private CodeViewMode _viewMode = CodeViewMode.CSharp;
    [ObservableProperty] private string _cSharpCode = "";
    [ObservableProperty] private IReadOnlyList<SymbolReferenceSpan> _cSharpSymbolSpans = Array.Empty<SymbolReferenceSpan>();
    [ObservableProperty] private int _highlightLineNumber;
    [ObservableProperty] private int _highlightRequestVersion;
    [ObservableProperty] private string _ilCode = "";
    [ObservableProperty] private bool _isLoading;
    [ObservableProperty] private string _statusNote = "";

    // Resource tab state (P7)
    [ObservableProperty] private ResourcePayload? _resourcePayload;

    // Dataverse context banner (P6 interactive inspection)
    [ObservableProperty] private string _dataverseContextSummary = "";
    [ObservableProperty] private string _dataverseStepDetail = "";

    public bool HasDataverseBanner => !string.IsNullOrEmpty(DataverseContextSummary) || !string.IsNullOrEmpty(DataverseStepDetail);

    partial void OnDataverseContextSummaryChanged(string value) => OnPropertyChanged(nameof(HasDataverseBanner));
    partial void OnDataverseStepDetailChanged(string value) => OnPropertyChanged(nameof(HasDataverseBanner));

    // Diff tab specific state
    [ObservableProperty] private SideBySideDiffModel? _diffModel;
    [ObservableProperty] private DifferenceType _diffType = DifferenceType.Modified;
    [ObservableProperty] private ChangeCategory _diffCategory = ChangeCategory.IL;
    [ObservableProperty] private AnalysisConfidence _diffConfidence = AnalysisConfidence.Normalized;
    [ObservableProperty] private string _diffDescription = "";
    [ObservableProperty] private bool _isHeuristicOrUnknown;
    [ObservableProperty] private DecompileLanguage _diffLanguage = DecompileLanguage.CSharp;

    public DifferenceModel? SourceDifference { get; init; }

    public bool IsCSharpOnly => !IsDiffTab && !IsResourceTab && ViewMode == CodeViewMode.CSharp;
    public bool IsIlOnly => !IsDiffTab && !IsResourceTab && ViewMode == CodeViewMode.IL;
    public bool IsSplitMode => !IsDiffTab && !IsResourceTab && ViewMode == CodeViewMode.SplitCSharpAndIL;
    public bool IsCodeTab => !IsDiffTab && !IsResourceTab;

    partial void OnViewModeChanged(CodeViewMode value)
    {
        OnPropertyChanged(nameof(IsCSharpOnly));
        OnPropertyChanged(nameof(IsIlOnly));
        OnPropertyChanged(nameof(IsSplitMode));
    }

    public CodeTabViewModel(
        string tabKey,
        string title,
        string breadcrumb,
        bool isDiffTab = false,
        bool isResourceTab = false)
    {
        TabKey = tabKey;
        _title = title;
        _breadcrumb = breadcrumb;
        IsDiffTab = isDiffTab;
        IsResourceTab = isResourceTab;
    }
}
