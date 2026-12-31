using System.Collections.ObjectModel;
using System.Diagnostics;
using System.IO;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using NetPeek.Core;
using NetPeek.Core.Abstractions;
using NetPeek.Core.Models;
using NetPeek.Storage;

namespace NetPeek.App.ViewModels;

public enum ExplorerPaneMode
{
    Assemblies,
    Search,
    Comparison,
    Dataverse
}

public sealed class RecentOpenItemViewModel
{
    public string Path { get; }
    public string DisplayName { get; }
    public RecentOpenKind Kind { get; }
    public string KindLabel { get; }
    public DateTimeOffset LastOpenedUtc { get; }
    public bool Exists { get; }
    public string TooltipText { get; }

    public RecentOpenItemViewModel(RecentOpenEntry entry)
    {
        Path = entry.Path;
        Kind = entry.Kind;
        LastOpenedUtc = entry.LastOpenedUtc;

        bool exists = entry.Kind == RecentOpenKind.Folder
            ? Directory.Exists(entry.Path)
            : File.Exists(entry.Path);
        Exists = exists;

        var name = System.IO.Path.GetFileName(entry.Path);
        DisplayName = string.IsNullOrEmpty(name) ? entry.Path : name;

        KindLabel = entry.Kind switch
        {
            RecentOpenKind.Folder => "DIR",
            RecentOpenKind.SolutionZip => "ZIP",
            _ => "FILE"
        };

        var statusSuffix = exists ? "" : "（路径已失效）";
        TooltipText = $"[{KindLabel}] {entry.Path}{statusSuffix}";
    }
}

public sealed partial class MainViewModel : ObservableObject
{
    private readonly IMetadataReaderService _metadataReader;
    private readonly IAssemblyDependencyResolver _dependencyResolver;
    private readonly IDecompilerService _decompiler;
    private readonly IAssemblyComparisonEngine _comparisonEngine;
    private readonly ITextDiffService _textDiff;
    private readonly IComparisonReportExporter _reportExporter;
    private readonly IAnalysisCacheStore _cacheStore;
    private readonly ISearchIndexStore _searchStore;
    private readonly IStaticReferenceAnalyzer _referenceAnalyzer;
    private readonly IDataverseAnalyzer _dataverseAnalyzer;
    private readonly ICodeExporterService _codeExporter;
    private readonly IResourceContentService _resourceService;
    private readonly UserPreferencesStore _preferencesStore;

    private readonly List<AssemblyModel> _loadedAssemblies = new();
    private readonly List<string> _retainedTempDirs = new();
    private readonly Stack<CodeTabViewModel> _backStack = new();
    private readonly Stack<CodeTabViewModel> _forwardStack = new();
    private UserPreferences _preferences = new();
    private bool _suppressNavHistory;
    private bool _suppressOptionReactions;
    private CancellationTokenSource? _activeOperationCts;
    private CancellationTokenSource? _decompileCts;
    private CancellationTokenSource? _diffCts;
    private CancellationTokenSource? _filterDebounceCts;
    private CancellationTokenSource? _diffFilterDebounceCts;

    public event Action<bool>? ThemeChangedRequested;

    // Navigation & Explorer
    [ObservableProperty] private ExplorerPaneMode _explorerMode = ExplorerPaneMode.Assemblies;
    [ObservableProperty] private string _filterText = "";
    [ObservableProperty] private bool _isDarkTheme; // Default FALSE = Light (day) theme!
    [ObservableProperty] private bool _isDiagnosticsOpen;
    [ObservableProperty] private int _selectedDiagnosticsTabIndex;

    // Editor settings
    [ObservableProperty] private bool _wordWrap;
    [ObservableProperty] private double _editorFontSize = 13.0;
    [ObservableProperty] private bool _showNamespaces = true;
    [ObservableProperty] private bool _showCompilerGenerated;
    [ObservableProperty] private bool _decompileAttributes = true;
    [ObservableProperty] private bool _decompileAsyncAwait = true;
    [ObservableProperty] private bool _decompileLambdas = true;
    [ObservableProperty] private bool _decompilePropertiesAndEvents = true;

    // Active tab & selection
    [ObservableProperty] private CodeTabViewModel? _activeTab;
    [ObservableProperty] private AssemblyTreeNodeViewModel? _selectedTreeNode;

    // P4 Search state
    [ObservableProperty] private string _searchQueryText = "";
    [ObservableProperty] private SearchEntityKind _searchFilterKind = SearchEntityKind.All;
    [ObservableProperty] private string _searchStatusText = "加载程序集后自动构建 FTS5 全文索引";
    [ObservableProperty] private string _referenceTargetLabel = "";

    // P2/P3 Diff results state
    [ObservableProperty] private ComparisonReportModel? _currentReport;
    [ObservableProperty] private string _diffFilterCategory = "All";
    [ObservableProperty] private string _diffSearchText = "";
    [ObservableProperty] private AssemblyComparisonItem? _selectedComparisonAssembly;

    // P6 Dataverse state
    [ObservableProperty] private DataverseSolutionModel? _currentDataverseSolution;
    [ObservableProperty] private DataverseSolutionComparisonReport? _currentDataverseComparison;
    [ObservableProperty] private string _dataverseSummaryText = "点击顶部「Dataverse」加载 Solution ZIP 或插件 DLL";

    // Status bar & Progress
    [ObservableProperty] private string _statusText = "就绪 — 拖入 DLL / EXE / 文件夹，或打开 Dataverse 方案 / 新建比对";
    [ObservableProperty] private bool _isBusy;
    [ObservableProperty] private double _progressValue;
    [ObservableProperty] private string _progressLabel = "";
    [ObservableProperty] private string _memoryUsageText = "";
    [ObservableProperty] private string _cacheStatsText = "缓存: 就绪";
    [ObservableProperty] private int _cacheMaxSizeMb = UserPreferencesStore.DefaultCacheMaxSizeMb;
    [ObservableProperty] private int _loadedAssemblyCount;

    public ObservableCollection<AssemblyTreeNodeViewModel> TreeRoots { get; } = new();
    public ObservableCollection<CodeTabViewModel> OpenTabs { get; } = new();
    public ObservableCollection<RecentOpenItemViewModel> RecentOpenItems { get; } = new();
    public ObservableCollection<SearchHit> SearchResults { get; } = new();
    public ObservableCollection<SymbolReferenceHit> ReferenceHits { get; } = new();
    public ObservableCollection<AssemblyComparisonItem> FilteredComparisonAssemblies { get; } = new();
    public ObservableCollection<DifferenceModel> SelectedAssemblyDifferences { get; } = new();
    public ObservableCollection<DataverseStepDiffItem> DataverseStepDifferences { get; } = new();
    public ObservableCollection<DataversePluginTypeInfo> DataversePluginTypes { get; } = new();
    public ObservableCollection<DataversePluginStepInfo> DataverseSteps { get; } = new();
    public ObservableCollection<ComparisonSessionSummary> HistorySessions { get; } = new();
    public ObservableCollection<DependencyResolutionResult> DependencyLogs { get; } = new();
    public ObservableCollection<ComparisonFailure> FailureLogs { get; } = new();
    public ObservableCollection<string> AdditionalSearchPaths { get; } = new();

    public bool IsAssembliesMode => ExplorerMode == ExplorerPaneMode.Assemblies;
    public bool IsSearchMode => ExplorerMode == ExplorerPaneMode.Search;
    public bool IsComparisonMode => ExplorerMode == ExplorerPaneMode.Comparison;
    public bool IsDataverseMode => ExplorerMode == ExplorerPaneMode.Dataverse;
    public bool HasNoTabs => OpenTabs.Count == 0;
    public bool HasRecentOpenItems => RecentOpenItems.Count > 0;
    public bool CanGoBack => _backStack.Count > 0;
    public bool CanGoForward => _forwardStack.Count > 0;
    public bool HasComparisonReport => CurrentReport is not null;
    public bool HasDataverseSolution => CurrentDataverseSolution is not null;
    public bool HasDataverseStepDiffs => DataverseStepDifferences.Count > 0;
    public bool HasSelectedAssembly => SelectedTreeNode?.Assembly is not null || _loadedAssemblies.Count > 0;

    public bool IsDiagDeps => SelectedDiagnosticsTabIndex == 0;
    public bool IsDiagRefs => SelectedDiagnosticsTabIndex == 1;
    public bool IsDiagHistory => SelectedDiagnosticsTabIndex == 2;
    public bool IsDiagFailures => SelectedDiagnosticsTabIndex == 3;

    public bool IsSearchKindAll => SearchFilterKind == SearchEntityKind.All;
    public bool IsSearchKindType => SearchFilterKind == SearchEntityKind.Type;
    public bool IsSearchKindMember => SearchFilterKind == SearchEntityKind.Member;
    public bool IsSearchKindString => SearchFilterKind == SearchEntityKind.StringLiteral;
    public bool IsSearchKindCode => SearchFilterKind == SearchEntityKind.DecompiledCode;

    public bool IsDiffFilterAll => string.Equals(DiffFilterCategory, "All", StringComparison.OrdinalIgnoreCase);
    public bool IsDiffFilterModified => string.Equals(DiffFilterCategory, "Modified", StringComparison.OrdinalIgnoreCase);
    public bool IsDiffFilterAdded => string.Equals(DiffFilterCategory, "Added", StringComparison.OrdinalIgnoreCase);
    public bool IsDiffFilterRemoved => string.Equals(DiffFilterCategory, "Removed", StringComparison.OrdinalIgnoreCase);
    public bool IsDiffFilterNoise => string.Equals(DiffFilterCategory, "Noise", StringComparison.OrdinalIgnoreCase);
    public bool IsDiffFilterUnknown => string.Equals(DiffFilterCategory, "Unknown", StringComparison.OrdinalIgnoreCase);

    public MainViewModel(
        IMetadataReaderService metadataReader,
        IAssemblyDependencyResolver dependencyResolver,
        IDecompilerService decompiler,
        IAssemblyComparisonEngine comparisonEngine,
        ITextDiffService textDiff,
        IComparisonReportExporter reportExporter,
        IAnalysisCacheStore cacheStore,
        ISearchIndexStore searchStore,
        IStaticReferenceAnalyzer referenceAnalyzer,
        IDataverseAnalyzer dataverseAnalyzer,
        ICodeExporterService codeExporter,
        IResourceContentService resourceService,
        UserPreferencesStore preferencesStore)
    {
        _metadataReader = metadataReader;
        _dependencyResolver = dependencyResolver;
        _decompiler = decompiler;
        _comparisonEngine = comparisonEngine;
        _textDiff = textDiff;
        _reportExporter = reportExporter;
        _cacheStore = cacheStore;
        _searchStore = searchStore;
        _referenceAnalyzer = referenceAnalyzer;
        _dataverseAnalyzer = dataverseAnalyzer;
        _codeExporter = codeExporter;
        _resourceService = resourceService;
        _preferencesStore = preferencesStore;

        _preferences = _preferencesStore.Load();
        _isDarkTheme = _preferences.IsDarkTheme;
        _wordWrap = _preferences.WordWrap;
        _editorFontSize = Math.Clamp(_preferences.EditorFontSize, 10, 28);
        _showNamespaces = _preferences.ShowNamespaces;
        _showCompilerGenerated = _preferences.ShowCompilerGenerated;
        _decompileAttributes = _preferences.DecompileAttributes;
        _decompileAsyncAwait = _preferences.DecompileAsyncAwait;
        _decompileLambdas = _preferences.DecompileLambdas;
        _decompilePropertiesAndEvents = _preferences.DecompilePropertiesAndEvents;
        foreach (var path in _preferences.AdditionalSearchPaths.Where(p => !string.IsNullOrWhiteSpace(p)).Distinct(StringComparer.OrdinalIgnoreCase))
            AdditionalSearchPaths.Add(path.Trim());
        _cacheMaxSizeMb = Math.Clamp(_preferences.CacheMaxSizeMb, UserPreferencesStore.MinCacheMaxSizeMb, UserPreferencesStore.MaxCacheMaxSizeMb);
        _cacheStore.CacheMaxSizeMb = _cacheMaxSizeMb;

        OpenTabs.CollectionChanged += (_, _) => OnPropertyChanged(nameof(HasNoTabs));
        RecentOpenItems.CollectionChanged += (_, _) => OnPropertyChanged(nameof(HasRecentOpenItems));
        DataverseStepDifferences.CollectionChanged += (_, _) => OnPropertyChanged(nameof(HasDataverseStepDiffs));
        RefreshRecentOpenItems();
        RefreshMemoryText();
    }

    public async Task InitializeAsync()
    {
        // Sync loaded preference theme right away
        ThemeChangedRequested?.Invoke(IsDarkTheme);
        try
        {
            await _cacheStore.InitializeAsync();
            await _cacheStore.EnforceQuotaAsync();
            await RefreshCacheStatsAsync();
            await RefreshHistorySessionsAsync();
        }
        catch
        {
            CacheStatsText = "缓存: 不可用";
        }
    }

    partial void OnExplorerModeChanged(ExplorerPaneMode value)
    {
        OnPropertyChanged(nameof(IsAssembliesMode));
        OnPropertyChanged(nameof(IsSearchMode));
        OnPropertyChanged(nameof(IsComparisonMode));
        OnPropertyChanged(nameof(IsDataverseMode));
    }

    partial void OnSelectedDiagnosticsTabIndexChanged(int value)
    {
        OnPropertyChanged(nameof(IsDiagDeps));
        OnPropertyChanged(nameof(IsDiagRefs));
        OnPropertyChanged(nameof(IsDiagHistory));
        OnPropertyChanged(nameof(IsDiagFailures));
    }

    partial void OnIsDarkThemeChanged(bool value) => PersistPreferences();
    partial void OnWordWrapChanged(bool value) => PersistPreferences();
    partial void OnEditorFontSizeChanged(double value) => PersistPreferences();
    partial void OnShowNamespacesChanged(bool value) => HandleDecompilerOptionChanged();
    partial void OnShowCompilerGeneratedChanged(bool value)
    {
        if (_suppressOptionReactions) return;
        RebuildAssemblyTree();
        HandleDecompilerOptionChanged();
    }
    partial void OnDecompileAttributesChanged(bool value) => HandleDecompilerOptionChanged();
    partial void OnDecompileAsyncAwaitChanged(bool value) => HandleDecompilerOptionChanged();
    partial void OnDecompileLambdasChanged(bool value) => HandleDecompilerOptionChanged();
    partial void OnDecompilePropertiesAndEventsChanged(bool value) => HandleDecompilerOptionChanged();

    private void HandleDecompilerOptionChanged()
    {
        if (_suppressOptionReactions) return;
        PersistPreferences();
        _ = RefreshOpenTabsForDecompilerOptionsAsync();
    }

    public async Task ApplyDecompilerAndSearchSettingsAsync(
        bool showNamespaces,
        bool showCompilerGenerated,
        bool decompileAttributes,
        bool decompileAsyncAwait,
        bool decompileLambdas,
        bool decompilePropertiesAndEvents,
        IReadOnlyList<string> additionalSearchPaths,
        int cacheMaxSizeMb)
    {
        var normalizedPaths = additionalSearchPaths
            .Where(p => !string.IsNullOrWhiteSpace(p))
            .Select(p => p.Trim())
            .Distinct(StringComparer.OrdinalIgnoreCase)
            .ToList();

        var clampedQuota = Math.Clamp(cacheMaxSizeMb, UserPreferencesStore.MinCacheMaxSizeMb, UserPreferencesStore.MaxCacheMaxSizeMb);
        bool treeChanged = ShowCompilerGenerated != showCompilerGenerated;
        bool pathsChanged = !AdditionalSearchPaths.SequenceEqual(normalizedPaths, StringComparer.OrdinalIgnoreCase);
        bool quotaChanged = CacheMaxSizeMb != clampedQuota;
        bool anyDecompileChanged =
            ShowNamespaces != showNamespaces ||
            ShowCompilerGenerated != showCompilerGenerated ||
            DecompileAttributes != decompileAttributes ||
            DecompileAsyncAwait != decompileAsyncAwait ||
            DecompileLambdas != decompileLambdas ||
            DecompilePropertiesAndEvents != decompilePropertiesAndEvents ||
            pathsChanged;

        _suppressOptionReactions = true;
        try
        {
            ShowNamespaces = showNamespaces;
            ShowCompilerGenerated = showCompilerGenerated;
            DecompileAttributes = decompileAttributes;
            DecompileAsyncAwait = decompileAsyncAwait;
            DecompileLambdas = decompileLambdas;
            DecompilePropertiesAndEvents = decompilePropertiesAndEvents;
            CacheMaxSizeMb = clampedQuota;
            _cacheStore.CacheMaxSizeMb = clampedQuota;

            AdditionalSearchPaths.Clear();
            foreach (var p in normalizedPaths)
                AdditionalSearchPaths.Add(p);
        }
        finally
        {
            _suppressOptionReactions = false;
        }

        if (treeChanged) RebuildAssemblyTree();
        if (pathsChanged) _decompiler.ClearMemoryCache();
        PersistPreferences();

        if (quotaChanged)
        {
            try
            {
                await _cacheStore.EnforceQuotaAsync();
                await RefreshCacheStatsAsync();
            }
            catch (Exception ex)
            {
                StatusText = $"应用缓存配额失败: {ex.Message}";
            }
        }

        if (anyDecompileChanged)
        {
            await RefreshOpenTabsForDecompilerOptionsAsync();
            StatusText = pathsChanged
                ? $"已应用反编译与依赖目录设置（{normalizedPaths.Count} 个自定义目录，缓存上限 {clampedQuota} MB），已刷新当前标签"
                : $"已应用反编译与缓存设置（上限 {clampedQuota} MB）并刷新当前标签";
        }
        else if (quotaChanged)
        {
            StatusText = $"已更新 SQLite 缓存配额上限为 {clampedQuota} MB";
        }
    }

    public Task<CacheStats> GetCacheStatsAsync() => _cacheStore.GetStatsAsync();

    public async Task<CacheStats> ClearCacheAndReturnStatsAsync()
    {
        await ClearCacheAsync();
        return await _cacheStore.GetStatsAsync();
    }

    private async Task RefreshOpenTabsForDecompilerOptionsAsync()
    {
        foreach (var tab in OpenTabs)
        {
            if (tab.IsCodeTab)
            {
                tab.CSharpCode = "";
                tab.CSharpSymbolSpans = Array.Empty<SymbolReferenceSpan>();
            }
        }

        var active = ActiveTab;
        if (active is null) return;

        if (active.IsCodeTab && active.ViewMode is CodeViewMode.CSharp or CodeViewMode.SplitCSharpAndIL)
            await EnsureTabDecompiledAsync(active);
        else if (active.IsDiffTab && active.SourceDifference is not null && active.DiffLanguage == DecompileLanguage.CSharp)
            await PopulateDiffTabAsync(active, active.SourceDifference);
    }

    partial void OnCurrentReportChanged(ComparisonReportModel? value)
    {
        OnPropertyChanged(nameof(HasComparisonReport));
        ApplyDiffFilters();
    }

    partial void OnCurrentDataverseSolutionChanged(DataverseSolutionModel? value)
    {
        OnPropertyChanged(nameof(HasDataverseSolution));
    }

    partial void OnFilterTextChanged(string value) => DebounceFilterRebuild();
    partial void OnDiffFilterCategoryChanged(string value)
    {
        OnPropertyChanged(nameof(IsDiffFilterAll));
        OnPropertyChanged(nameof(IsDiffFilterModified));
        OnPropertyChanged(nameof(IsDiffFilterAdded));
        OnPropertyChanged(nameof(IsDiffFilterRemoved));
        OnPropertyChanged(nameof(IsDiffFilterNoise));
        OnPropertyChanged(nameof(IsDiffFilterUnknown));
        ApplyDiffFilters();
    }
    partial void OnDiffSearchTextChanged(string value) => DebounceDiffFilter();

    partial void OnSearchFilterKindChanged(SearchEntityKind value)
    {
        OnPropertyChanged(nameof(IsSearchKindAll));
        OnPropertyChanged(nameof(IsSearchKindType));
        OnPropertyChanged(nameof(IsSearchKindMember));
        OnPropertyChanged(nameof(IsSearchKindString));
        OnPropertyChanged(nameof(IsSearchKindCode));
    }

    private void DebounceFilterRebuild()
    {
        var prev = _filterDebounceCts;
        _filterDebounceCts = new CancellationTokenSource();
        prev?.Cancel();
        prev?.Dispose();
        var ct = _filterDebounceCts.Token;
        _ = RunDebouncedAsync(150, RebuildAssemblyTree, ct);
    }

    private void DebounceDiffFilter()
    {
        var prev = _diffFilterDebounceCts;
        _diffFilterDebounceCts = new CancellationTokenSource();
        prev?.Cancel();
        prev?.Dispose();
        var ct = _diffFilterDebounceCts.Token;
        _ = RunDebouncedAsync(150, ApplyDiffFilters, ct);
    }

    private static async Task RunDebouncedAsync(int delayMs, Action action, CancellationToken ct)
    {
        try
        {
            await Task.Delay(delayMs, ct);
            if (!ct.IsCancellationRequested) action();
        }
        catch (OperationCanceledException) { }
    }

    partial void OnSelectedComparisonAssemblyChanged(AssemblyComparisonItem? value)
    {
        SelectedAssemblyDifferences.Clear();
        if (value is null) return;
        foreach (var d in value.Differences)
            SelectedAssemblyDifferences.Add(d);
    }

    partial void OnActiveTabChanged(CodeTabViewModel? oldValue, CodeTabViewModel? newValue)
    {
        if (oldValue is not null) oldValue.IsActive = false;
        if (newValue is not null) newValue.IsActive = true;

        if (!_suppressNavHistory && oldValue is not null && newValue is not null && oldValue != newValue)
        {
            _backStack.Push(oldValue);
            _forwardStack.Clear();
            OnPropertyChanged(nameof(CanGoBack));
            OnPropertyChanged(nameof(CanGoForward));
        }
    }

    [RelayCommand]
    public void SwitchExplorerMode(string mode)
    {
        ExplorerMode = mode switch
        {
            "Search" => ExplorerPaneMode.Search,
            "Comparison" => ExplorerPaneMode.Comparison,
            "Dataverse" => ExplorerPaneMode.Dataverse,
            _ => ExplorerPaneMode.Assemblies
        };
    }

    [RelayCommand]
    public void ToggleTheme()
    {
        IsDarkTheme = !IsDarkTheme;
        ThemeChangedRequested?.Invoke(IsDarkTheme);
    }

    [RelayCommand]
    public void ToggleDiagnostics() => IsDiagnosticsOpen = !IsDiagnosticsOpen;

    [RelayCommand]
    public void ShowHistory()
    {
        IsDiagnosticsOpen = true;
        SelectedDiagnosticsTabIndex = 2;
        _ = RefreshHistorySessionsAsync();
    }

    [RelayCommand]
    public void SetDiffFilter(string category) => DiffFilterCategory = category;

    [RelayCommand]
    public void SetSearchKind(string kindName)
    {
        if (Enum.TryParse<SearchEntityKind>(kindName, true, out var k))
            SearchFilterKind = k;
        _ = ExecuteSearchAsync();
    }

    [RelayCommand]
    public void CancelCurrentOperation()
    {
        _activeOperationCts?.Cancel();
        _decompileCts?.Cancel();
        _diffCts?.Cancel();
        StatusText = "已请求取消当前操作";
    }

    [RelayCommand]
    public void GoBack()
    {
        if (_backStack.Count == 0) return;
        var target = _backStack.Pop();
        if (ActiveTab is not null) _forwardStack.Push(ActiveTab);
        if (!OpenTabs.Contains(target)) OpenTabs.Add(target);
        _suppressNavHistory = true;
        ActiveTab = target;
        _suppressNavHistory = false;
        OnPropertyChanged(nameof(CanGoBack));
        OnPropertyChanged(nameof(CanGoForward));
    }

    [RelayCommand]
    public void GoForward()
    {
        if (_forwardStack.Count == 0) return;
        var target = _forwardStack.Pop();
        if (ActiveTab is not null) _backStack.Push(ActiveTab);
        if (!OpenTabs.Contains(target)) OpenTabs.Add(target);
        _suppressNavHistory = true;
        ActiveTab = target;
        _suppressNavHistory = false;
        OnPropertyChanged(nameof(CanGoBack));
        OnPropertyChanged(nameof(CanGoForward));
    }

    [RelayCommand]
    public void CloseTab(CodeTabViewModel? tab)
    {
        if (tab is null) return;
        int idx = OpenTabs.IndexOf(tab);
        if (idx < 0) return;
        OpenTabs.RemoveAt(idx);
        PruneTabFromHistory(_backStack, tab);
        PruneTabFromHistory(_forwardStack, tab);
        OnPropertyChanged(nameof(CanGoBack));
        OnPropertyChanged(nameof(CanGoForward));
        if (ActiveTab == tab)
            ActiveTab = OpenTabs.Count > 0 ? OpenTabs[Math.Clamp(idx - 1, 0, OpenTabs.Count - 1)] : null;
    }

    private static void PruneTabFromHistory(Stack<CodeTabViewModel> stack, CodeTabViewModel removed)
    {
        if (stack.Count == 0 || !stack.Contains(removed)) return;
        var kept = stack.Where(t => !ReferenceEquals(t, removed)).Reverse().ToList();
        stack.Clear();
        foreach (var item in kept) stack.Push(item);
    }

    [RelayCommand]
    public async Task SetViewModeAsync(string modeName)
    {
        if (ActiveTab is null || !ActiveTab.IsCodeTab) return;
        var mode = modeName switch
        {
            "IL" => CodeViewMode.IL,
            "Split" => CodeViewMode.SplitCSharpAndIL,
            _ => CodeViewMode.CSharp
        };
        ActiveTab.ViewMode = mode;
        await EnsureTabDecompiledAsync(ActiveTab);
    }

    [RelayCommand]
    public async Task ToggleDiffLanguageAsync()
    {
        if (ActiveTab is null || !ActiveTab.IsDiffTab || ActiveTab.SourceDifference is null) return;
        ActiveTab.DiffLanguage = ActiveTab.DiffLanguage == DecompileLanguage.CSharp
            ? DecompileLanguage.IL
            : DecompileLanguage.CSharp;
        await PopulateDiffTabAsync(ActiveTab, ActiveTab.SourceDifference);
    }

    [RelayCommand]
    public void ClearAssemblies()
    {
        _loadedAssemblies.Clear();
        TreeRoots.Clear();
        DependencyLogs.Clear();
        LoadedAssemblyCount = 0;
        OnPropertyChanged(nameof(HasSelectedAssembly));
        _decompiler.ClearMemoryCache();
        StatusText = "已清空当前工作区程序集";
        RefreshMemoryText();
    }

    [RelayCommand]
    public async Task ClearCacheAsync()
    {
        try
        {
            await _cacheStore.ClearAllAsync();
            _decompiler.ClearMemoryCache();
            SearchResults.Clear();
            await RefreshCacheStatsAsync();
            await RefreshHistorySessionsAsync();
            StatusText = "已清理本地 SQLite 缓存、FTS5 索引与内存反编译缓存";
        }
        catch (Exception ex) { StatusText = $"清理缓存失败: {ex.Message}"; }
    }

    [RelayCommand]
    public async Task ExecuteSearchAsync()
    {
        var q = SearchQueryText.Trim();
        SearchResults.Clear();
        if (string.IsNullOrEmpty(q))
        {
            SearchStatusText = "输入类型、成员、字符串常量或代码关键词";
            return;
        }

        try
        {
            var hits = await _searchStore.SearchAsync(new SearchQuery(q, SearchFilterKind, Limit: 250));
            foreach (var h in hits) SearchResults.Add(h);
            SearchStatusText = $"匹配 {hits.Count} 条结果（FTS5 索引）";
        }
        catch (Exception ex)
        {
            SearchStatusText = $"搜索异常: {ex.Message}";
        }
    }

    [RelayCommand]
    public async Task FindReferencesForSelectionAsync()
    {
        var node = SelectedTreeNode;
        string? target = null;
        if (node?.TypeModel is not null) target = node.TypeModel.FullName;
        else if (node is not null && !string.IsNullOrEmpty(node.Title))
        {
            var paren = node.Title.IndexOf('(');
            target = paren > 0 ? node.Title[..paren] : node.Title;
        }
        if (string.IsNullOrWhiteSpace(target)) return;

        await FindReferencesAsync(target);
    }

    public async Task FindReferencesAsync(string targetKey)
    {
        ReferenceTargetLabel = targetKey;
        ReferenceHits.Clear();
        IsDiagnosticsOpen = true;
        SelectedDiagnosticsTabIndex = 1;

        try
        {
            var res = await _searchStore.FindReferencesAsync(targetKey);
            foreach (var h in res.IncomingReferences) ReferenceHits.Add(h);
            foreach (var h in res.ImplementationsOrOverrides) ReferenceHits.Add(h);
            foreach (var h in res.OutgoingReferences) ReferenceHits.Add(h);
            StatusText = $"引用分析 '{targetKey}': 入站 {res.IncomingReferences.Count} / 实现重写 {res.ImplementationsOrOverrides.Count} / 出站 {res.OutgoingReferences.Count}";
        }
        catch (Exception ex)
        {
            StatusText = $"引用分析失败: {ex.Message}";
        }
    }

    public async Task LoadPathsAsync(IEnumerable<string> paths)
    {
        var inputList = paths.Where(p => !string.IsNullOrWhiteSpace(p)).ToList();
        var files = new List<string>();
        var openedRoots = new List<(string Path, RecentOpenKind Kind)>();
        foreach (var p in inputList)
        {
            var ext = Path.GetExtension(p).ToLowerInvariant();
            if (File.Exists(p) && ext == ".zip")
            {
                await InspectDataverseSolutionAsync(p);
                return;
            }
            if (Directory.Exists(p))
            {
                if (File.Exists(Path.Combine(p, "customizations.xml")))
                {
                    await InspectDataverseSolutionAsync(p);
                    return;
                }
                openedRoots.Add((p, RecentOpenKind.Folder));
                files.AddRange(Directory.EnumerateFiles(p, "*.*", SearchOption.AllDirectories)
                    .Where(f => Path.GetExtension(f).ToLowerInvariant() is ".dll" or ".exe" or ".netmodule"));
            }
            else if (File.Exists(p))
            {
                openedRoots.Add((p, RecentOpenKind.File));
                files.Add(p);
            }
        }
        if (files.Count == 0) return;

        ExplorerMode = ExplorerPaneMode.Assemblies;
        ReplaceCts(ref _activeOperationCts);
        var ct = _activeOperationCts!.Token;

        IsBusy = true;
        ProgressValue = 0;
        ProgressLabel = $"0 / {files.Count}";
        StatusText = $"正在静态读取并增量索引 {files.Count} 个文件...";

        var sw = Stopwatch.StartNew();
        int loadedOk = 0, skipped = 0, newlyIndexed = 0;
        bool recentChanged = false;

        try
        {
            var opts = new AssemblyReadOptions { ComputeNormalizedIL = false, ComputeResourceHashes = true };
            for (int i = 0; i < files.Count; i++)
            {
                ct.ThrowIfCancellationRequested();
                var f = files[i];
                var asm = await _metadataReader.ReadAssemblyAsync(f, opts, ct);

                if (asm.LoadStatus == AssemblyLoadStatus.Succeeded || asm.LoadStatus == AssemblyLoadStatus.MissingModules)
                {
                    if (!_loadedAssemblies.Any(a => string.Equals(a.FilePath, asm.FilePath, StringComparison.OrdinalIgnoreCase)))
                    {
                        _loadedAssemblies.Add(asm);
                        TreeRoots.Add(AssemblyTreeNodeViewModel.FromAssembly(asm, ShowCompilerGenerated));

                        // Background dependency resolution + incremental FTS5 search & reference indexing
                        var extraPaths = AdditionalSearchPaths.ToList();
                        var depRes = await Task.Run(() => _dependencyResolver.ResolveAll(asm, extraPaths), ct);
                        foreach (var d in depRes.Where(r => !r.Resolved || r.VersionMismatch))
                            DependencyLogs.Add(d);

                        if (!string.IsNullOrEmpty(asm.FileHash) &&
                            !await _searchStore.IsIndexedAsync(asm.FileHash, VersionInfo.SearchIndexVersion, ct))
                        {
                            var idxDoc = await _referenceAnalyzer.AnalyzeAssemblyAsync(asm, ct);
                            await _searchStore.IndexAssemblyAsync(idxDoc, VersionInfo.SearchIndexVersion, ct);
                            newlyIndexed++;
                        }
                    }
                    loadedOk++;
                }
                else
                {
                    skipped++;
                    FailureLogs.Add(new ComparisonFailure("Workspace", Path.GetFileName(f), f, asm.LoadStatus.ToString(), asm.DiagnosticMessage ?? "Unsupported binary", false));
                }

                ProgressValue = (double)(i + 1) / files.Count * 100.0;
                ProgressLabel = $"{i + 1} / {files.Count}";
            }

            if (loadedOk > 0)
            {
                foreach (var (rootPath, rootKind) in openedRoots)
                {
                    if (RecordRecentOpen(rootPath, rootKind, persist: false))
                        recentChanged = true;
                }
            }

            LoadedAssemblyCount = _loadedAssemblies.Count;
            OnPropertyChanged(nameof(HasSelectedAssembly));
            sw.Stop();
            SearchStatusText = $"已索引 {_loadedAssemblies.Count} 个程序集（本次新增 {newlyIndexed}）";
            StatusText = skipped > 0
                ? $"已加载 {loadedOk} 个程序集（{skipped} 个非托管/损坏文件已隔离），耗时 {sw.Elapsed.TotalSeconds:F2}s"
                : $"已加载 {loadedOk} 个程序集（新增索引 {newlyIndexed}），耗时 {sw.Elapsed.TotalSeconds:F2}s";
            if (skipped > 0)
            {
                IsDiagnosticsOpen = true;
                SelectedDiagnosticsTabIndex = 3;
            }
            await RefreshCacheStatsAsync();
        }
        catch (OperationCanceledException)
        {
            StatusText = $"加载已取消（已完成 {loadedOk} 个程序集）";
        }
        finally
        {
            if (recentChanged)
            {
                PersistPreferences();
                RefreshRecentOpenItems();
            }
            IsBusy = false;
            ProgressLabel = "";
            RefreshMemoryText();
        }
    }

    public async Task InspectDataverseSolutionAsync(string path)
    {
        ExplorerMode = ExplorerPaneMode.Dataverse;
        IsBusy = true;
        ProgressLabel = "解析 Dataverse...";
        StatusText = $"正在解析 Dataverse 方案/插件: {Path.GetFileName(path)}...";
        DataversePluginTypes.Clear();
        DataverseSteps.Clear();
        FailureLogs.Clear();

        try
        {
            if (File.Exists(path) && Path.GetExtension(path).Equals(".dll", StringComparison.OrdinalIgnoreCase))
            {
                var types = await _dataverseAnalyzer.AnalyzePluginAssemblyAsync(path);
                foreach (var t in types) DataversePluginTypes.Add(t);
                RecordRecentOpen(path, RecentOpenKind.File);
                DataverseSummaryText = $"插件 DLL: {Path.GetFileName(path)} · 识别 {types.Count} 个相关类型";
                StatusText = DataverseSummaryText;
                return;
            }

            var sol = await _dataverseAnalyzer.AnalyzeSolutionAsync(path, archiveOptions: null, keepExtractedFiles: true);
            CurrentDataverseSolution = sol;
            RegisterRetainedTempDir(sol.ExtractedWorkspaceDirectory);
            CleanupUnusedRetainedTempDirs();
            foreach (var pt in sol.AnalyzedPluginTypes) DataversePluginTypes.Add(pt);
            foreach (var st in sol.Steps) DataverseSteps.Add(st);
            foreach (var d in sol.Diagnostics) FailureLogs.Add(d);

            var openKind = Directory.Exists(path) ? RecentOpenKind.Folder : RecentOpenKind.SolutionZip;
            RecordRecentOpen(path, openKind);

            int iPluginCnt = sol.AnalyzedPluginTypes.Count(t => t.Role == DataversePluginRole.IPlugin);
            int actCnt = sol.AnalyzedPluginTypes.Count(t => t.Role == DataversePluginRole.CodeActivity);
            int imgCnt = sol.Steps.Sum(s => s.Images.Count);
            DataverseSummaryText = $"{sol.UniqueName} v{sol.Version} · {sol.PluginAssemblies.Count} DLL · {iPluginCnt} IPlugin / {actCnt} Activity · {sol.Steps.Count} Steps · {imgCnt} Images";
            StatusText = $"Dataverse 方案解析完成：{DataverseSummaryText}（点击左侧插件或步骤即可直接反编译 C# 代码）";
            if (sol.Diagnostics.Count > 0)
            {
                IsDiagnosticsOpen = true;
                SelectedDiagnosticsTabIndex = 3;
            }
        }
        catch (Exception ex)
        {
            StatusText = $"Dataverse 解析失败: {ex.Message}";
        }
        finally
        {
            IsBusy = false;
            ProgressLabel = "";
            RefreshMemoryText();
        }
    }

    [RelayCommand]
    public async Task LoadDataverseAssembliesToTreeAsync()
    {
        var sol = CurrentDataverseSolution;
        if (sol is null)
        {
            StatusText = "请先打开一个 Dataverse Solution ZIP 或解包目录";
            return;
        }

        var dllPaths = sol.PluginAssemblies
            .Select(a => a.ExtractedFilePath)
            .Where(p => !string.IsNullOrEmpty(p) && File.Exists(p))
            .Cast<string>()
            .Distinct(StringComparer.OrdinalIgnoreCase)
            .ToList();

        if (dllPaths.Count == 0 && !string.IsNullOrEmpty(sol.ExtractedWorkspaceDirectory) && Directory.Exists(sol.ExtractedWorkspaceDirectory))
        {
            dllPaths = Directory.EnumerateFiles(sol.ExtractedWorkspaceDirectory, "*.dll", SearchOption.AllDirectories)
                .Distinct(StringComparer.OrdinalIgnoreCase)
                .ToList();
        }

        if (dllPaths.Count == 0 && Directory.Exists(sol.SourcePath))
        {
            dllPaths = Directory.EnumerateFiles(sol.SourcePath, "*.dll", SearchOption.AllDirectories)
                .Distinct(StringComparer.OrdinalIgnoreCase)
                .ToList();
        }

        if (dllPaths.Count == 0)
        {
            StatusText = "当前 Dataverse 方案中未找到可用的插件 DLL（请先点击「提取 DLL」或确认压缩包包含程序集）";
            return;
        }

        await LoadPathsAsync(dllPaths);
    }

    public async Task ExtractDataverseArtifactsAsync(string outputDir)
    {
        var sol = CurrentDataverseSolution;
        if (sol is null)
        {
            StatusText = "请先打开一个 Dataverse 解决方案再提取 DLL";
            return;
        }

        IsBusy = true;
        ProgressLabel = "正在提取...";
        StatusText = $"正在提取 {Path.GetFileName(sol.SourcePath)} 的 DLL 与 XML 到 {outputDir}...";
        try
        {
            var res = await _dataverseAnalyzer.ExtractSolutionArtifactsAsync(sol.SourcePath, outputDir);
            foreach (var d in res.Diagnostics) FailureLogs.Add(d);
            StatusText = res.Diagnostics.Count > 0
                ? $"已提取 {res.ExtractedDllCount} 个 DLL 与 XML 至 {res.OutputDirectory}（{res.Diagnostics.Count} 条诊断，详见「诊断 → 失败与安全」）"
                : $"已提取 {res.ExtractedDllCount} 个 DLL 与 XML 至 {res.OutputDirectory}";
            if (res.Diagnostics.Count > 0)
            {
                IsDiagnosticsOpen = true;
                SelectedDiagnosticsTabIndex = 3;
            }
        }
        catch (Exception ex)
        {
            StatusText = $"提取 Dataverse DLL 失败: {ex.Message}";
        }
        finally
        {
            IsBusy = false;
            ProgressLabel = "";
        }
    }

    public async Task OpenDataversePluginTypeAsync(DataversePluginTypeInfo? plugin)
    {
        if (plugin is null) return;
        if (!File.Exists(plugin.ModulePath))
        {
            StatusText = $"无法反编译 {plugin.FullName}：临时 DLL 已不在磁盘（{plugin.ModulePath}），请重新打开方案 ZIP。";
            return;
        }

        var shortName = plugin.FullName.Contains('.')
            ? plugin.FullName[(plugin.FullName.LastIndexOf('.') + 1)..]
            : plugin.FullName;

        await OpenSymbolByTokenAsync(
            plugin.ModulePath,
            plugin.MetadataToken,
            shortName,
            $"Dataverse › {plugin.AssemblyName} › {plugin.FullName}",
            isType: true);

        if (ActiveTab is { IsCodeTab: true } tab)
            tab.DataverseContextSummary = BuildPluginContextSummary(plugin);
    }

    public async Task OpenDataverseStepAsync(DataversePluginStepInfo? step)
    {
        if (step is null) return;

        var stepDetail = BuildStepDetailSummary(step);
        var className = step.PluginTypeName.Split(',', 2)[0].Trim();

        var matched = CurrentDataverseSolution?.AnalyzedPluginTypes
            .FirstOrDefault(t => string.Equals(t.FullName, className, StringComparison.OrdinalIgnoreCase))
            ?? CurrentDataverseSolution?.AnalyzedPluginTypes
                .FirstOrDefault(t => t.FullName.EndsWith("." + className, StringComparison.OrdinalIgnoreCase));

        if (matched is not null && File.Exists(matched.ModulePath))
        {
            await OpenDataversePluginTypeAsync(matched);
            if (ActiveTab is { IsCodeTab: true } tab)
                tab.DataverseStepDetail = stepDetail;
            StatusText = $"已定位步骤「{step.Name}」→ {matched.FullName}";
            return;
        }

        // Plugin class is not inside bundled DLLs: open a clean summary tab so click always gives clear feedback
        var key = $"DVSTEP|{step.StepId}|{step.Name}";
        var existing = OpenTabs.FirstOrDefault(t => t.TabKey == key);
        if (existing is not null)
        {
            ActiveTab = existing;
            return;
        }

        var infoTab = new CodeTabViewModel(key, $"Step: {step.MessageName}", $"Dataverse Step › {step.PrimaryEntity} › {step.Name}")
        {
            DataverseStepDetail = stepDetail,
            CSharpCode = BuildMissingPluginComment(step, className),
            StatusNote = "仅步骤元数据（插件类未包含在包内）"
        };
        OpenTabs.Add(infoTab);
        ActiveTab = infoTab;
        StatusText = $"步骤「{step.Name}」对应的插件类 {className} 未在当前方案包 DLL 中找到";
    }

    public async Task OpenTreeNodeAsync(AssemblyTreeNodeViewModel? node)
    {
        SelectedTreeNode = node;
        if (node is null || !node.IsDecompilable) return;

        // P7: Embedded resource preview tab
        if (node.IsResourceNode && !string.IsNullOrEmpty(node.ResourceName) && !string.IsNullOrEmpty(node.ModuleFilePath))
        {
            var rKey = $"RES|{node.ModuleFilePath}|{node.ResourceName}";
            var existRes = OpenTabs.FirstOrDefault(t => t.TabKey == rKey);
            if (existRes is not null) { ActiveTab = existRes; return; }

            try
            {
                var payload = await _resourceService.ReadEmbeddedResourceAsync(node.ModuleFilePath, node.ResourceName);
                var rTab = new CodeTabViewModel(rKey, node.ResourceName, node.Breadcrumb, isResourceTab: true)
                {
                    ResourcePayload = payload,
                    StatusNote = $"{payload.Kind} · {payload.Length:N0} B"
                };
                OpenTabs.Add(rTab);
                ActiveTab = rTab;
            }
            catch (Exception ex)
            {
                StatusText = $"读取嵌入资源失败: {ex.Message}";
            }
            return;
        }

        await OpenSymbolByTokenAsync(node.ModuleFilePath!, node.MetadataToken, node.Title, node.Breadcrumb, node.IsTypeNode, node.IsAssemblyHeader);
    }

    public async Task OpenSymbolByTokenAsync(string modulePath, int token, string title, string breadcrumb, bool isType, bool isHeader = false)
    {
        var key = $"{modulePath}|0x{token:X8}|{isHeader}";
        var existing = OpenTabs.FirstOrDefault(t => t.TabKey == key);
        if (existing is not null)
        {
            ActiveTab = existing;
            await EnsureTabDecompiledAsync(existing);
            return;
        }

        var tab = new CodeTabViewModel(key, title, breadcrumb)
        {
            ModuleFilePath = modulePath,
            MetadataToken = token,
            IsType = isType,
            IsHeader = isHeader,
            ViewMode = ActiveTab is { IsCodeTab: true } prev ? prev.ViewMode : CodeViewMode.CSharp
        };
        OpenTabs.Add(tab);
        ActiveTab = tab;
        await EnsureTabDecompiledAsync(tab);
    }

    public async Task NavigateToSymbolAsync(SymbolReferenceSpan span)
    {
        if (span.TargetMetadataToken == 0)
        {
            StatusText = $"无法跳转：符号 {span.FullName} 缺少有效 MetadataToken";
            return;
        }

        // 1. Prefer already-loaded assemblies in the workspace tree
        var resolved = FindSymbolInLoadedAssemblies(span);

        // 2. Try 6-tier AssemblyDependencyResolver read-only load if not yet loaded
        if (resolved is null)
        {
            var requestingPath = ActiveTab?.ModuleFilePath;
            if (!string.IsNullOrEmpty(requestingPath) && File.Exists(requestingPath))
            {
                var requestingAsm = _loadedAssemblies.FirstOrDefault(a =>
                    a.Modules.Any(m => string.Equals(m.FilePath, requestingPath, StringComparison.OrdinalIgnoreCase)));
                var asmRef = requestingAsm?.AssemblyReferences.FirstOrDefault(r =>
                                 string.Equals(r.Name, span.TargetAssemblyName, StringComparison.OrdinalIgnoreCase))
                             ?? new AssemblyReferenceModel(span.TargetAssemblyName, "0.0.0.0", "neutral", "null", span.TargetAssemblyName);

                var depRes = await Task.Run(() => _dependencyResolver.Resolve(asmRef, requestingPath, AdditionalSearchPaths.ToList()));
                if (!depRes.Resolved || string.IsNullOrEmpty(depRes.ResolvedPath) || !File.Exists(depRes.ResolvedPath))
                {
                    StatusText = $"无法跳转：未在已加载程序集或依赖目录中找到 {span.TargetAssemblyName} 中的 {span.FullName}（可在「设置」中添加自定义依赖目录）";
                    return;
                }

                if (depRes.ResolutionSource is "DotNetRuntime" or "NetFrameworkReference")
                {
                    StatusText = $"无法跳转：{span.FullName} 位于外部系统库 {span.TargetAssemblyName}（可手动打开该程序集后跳转）";
                    return;
                }

                var loadedDep = await _metadataReader.ReadAssemblyAsync(
                    depRes.ResolvedPath,
                    new AssemblyReadOptions { ComputeNormalizedIL = false, ComputeResourceHashes = false });

                if (loadedDep.LoadStatus is AssemblyLoadStatus.Succeeded or AssemblyLoadStatus.MissingModules)
                {
                    if (!_loadedAssemblies.Any(a => string.Equals(a.FilePath, loadedDep.FilePath, StringComparison.OrdinalIgnoreCase)))
                    {
                        _loadedAssemblies.Add(loadedDep);
                        TreeRoots.Add(AssemblyTreeNodeViewModel.FromAssembly(loadedDep, ShowCompilerGenerated));
                        LoadedAssemblyCount = _loadedAssemblies.Count;
                        OnPropertyChanged(nameof(HasSelectedAssembly));
                    }
                    resolved = FindSymbolInAssembly(loadedDep, span);
                }
            }
        }

        if (resolved is null)
        {
            StatusText = $"无法跳转：未找到符号定义 {span.FullName} ({span.TargetAssemblyName})";
            return;
        }

        var (modulePath, token, title, breadcrumb, isType, shortName) = resolved.Value;
        await OpenSymbolByTokenAsync(modulePath, token, title, breadcrumb, isType);

        if (ActiveTab is { IsCodeTab: true } targetTab)
        {
            int line = FindDefinitionLineNumber(targetTab.CSharpCode, shortName, isType);
            if (line > 0)
            {
                targetTab.HighlightLineNumber = line;
                targetTab.HighlightRequestVersion++;
            }
        }

        StatusText = $"已跳转至 {span.FullName}";
    }

    private (string ModulePath, int Token, string Title, string Breadcrumb, bool IsType, string ShortName)? FindSymbolInLoadedAssemblies(SymbolReferenceSpan span)
    {
        // Exact module path match first
        if (!string.IsNullOrWhiteSpace(span.TargetModulePath))
        {
            foreach (var asm in _loadedAssemblies)
            {
                if (asm.Modules.Any(m => string.Equals(m.FilePath, span.TargetModulePath, StringComparison.OrdinalIgnoreCase)))
                {
                    var match = FindSymbolInAssembly(asm, span);
                    if (match is not null) return match;
                }
            }
        }

        // Assembly name match second
        if (!string.IsNullOrWhiteSpace(span.TargetAssemblyName))
        {
            foreach (var asm in _loadedAssemblies.Where(a => string.Equals(a.Name, span.TargetAssemblyName, StringComparison.OrdinalIgnoreCase)))
            {
                var match = FindSymbolInAssembly(asm, span);
                if (match is not null) return match;
            }
        }

        return null;
    }

    private static (string ModulePath, int Token, string Title, string Breadcrumb, bool IsType, string ShortName)? FindSymbolInAssembly(
        AssemblyModel asm,
        SymbolReferenceSpan span)
    {
        foreach (var type in FlattenAllTypes(asm.AllTypes))
        {
            var typeCrumb = string.IsNullOrEmpty(type.Namespace)
                ? $"{asm.Name} › {type.Name}"
                : $"{asm.Name} › {type.Namespace} › {type.Name}";

            if (span.Kind == SymbolKind.Type &&
                (type.MetadataToken == span.TargetMetadataToken ||
                 string.Equals(type.FullName, span.FullName, StringComparison.Ordinal)))
            {
                return (type.ModuleFilePath, type.MetadataToken, type.Name, typeCrumb, true, type.Name);
            }

            if (span.Kind == SymbolKind.Method)
            {
                var method = type.Methods.FirstOrDefault(m => m.MetadataToken == span.TargetMetadataToken)
                             ?? type.Methods.FirstOrDefault(m => string.Equals($"{type.FullName}.{m.Name}", span.FullName, StringComparison.Ordinal));
                if (method is not null)
                    return (type.ModuleFilePath, method.MetadataToken, $"{type.Name}.{method.Name}", $"{typeCrumb} › {method.Name}", false, method.Name);
            }
            else if (span.Kind == SymbolKind.Property)
            {
                var prop = type.Properties.FirstOrDefault(p => p.MetadataToken == span.TargetMetadataToken)
                           ?? type.Properties.FirstOrDefault(p => string.Equals($"{type.FullName}.{p.Name}", span.FullName, StringComparison.Ordinal));
                if (prop is not null)
                    return (type.ModuleFilePath, prop.MetadataToken, $"{type.Name}.{prop.Name}", $"{typeCrumb} › {prop.Name}", false, prop.Name);
            }
            else if (span.Kind == SymbolKind.Field)
            {
                var field = type.Fields.FirstOrDefault(f => f.MetadataToken == span.TargetMetadataToken)
                            ?? type.Fields.FirstOrDefault(f => string.Equals($"{type.FullName}.{f.Name}", span.FullName, StringComparison.Ordinal));
                if (field is not null)
                    return (type.ModuleFilePath, field.MetadataToken, $"{type.Name}.{field.Name}", $"{typeCrumb} › {field.Name}", false, field.Name);
            }
            else if (span.Kind == SymbolKind.Event)
            {
                var ev = type.Events.FirstOrDefault(e => e.MetadataToken == span.TargetMetadataToken)
                         ?? type.Events.FirstOrDefault(e => string.Equals($"{type.FullName}.{e.Name}", span.FullName, StringComparison.Ordinal));
                if (ev is not null)
                    return (type.ModuleFilePath, ev.MetadataToken, $"{type.Name}.{ev.Name}", $"{typeCrumb} › {ev.Name}", false, ev.Name);
            }
        }

        return null;
    }

    private static int FindDefinitionLineNumber(string code, string shortName, bool isType)
    {
        if (string.IsNullOrEmpty(code) || string.IsNullOrEmpty(shortName))
            return 0;

        var lines = code.Replace("\r\n", "\n").Split('\n');
        var typeKeywords = new[] { "class ", "interface ", "struct ", "enum ", "delegate ", "record " };

        for (int i = 0; i < lines.Length; i++)
        {
            var trimmed = lines[i].TrimStart();
            if (trimmed.StartsWith("//", StringComparison.Ordinal) || trimmed.StartsWith("using ", StringComparison.Ordinal))
                continue;

            int idx = trimmed.IndexOf(shortName, StringComparison.Ordinal);
            if (idx < 0) continue;

            bool leftBoundary = idx == 0 || !IsIdentifierChar(trimmed[idx - 1]);
            int after = idx + shortName.Length;
            bool rightBoundary = after >= trimmed.Length || !IsIdentifierChar(trimmed[after]);
            if (!leftBoundary || !rightBoundary) continue;

            if (!isType) return i + 1;

            foreach (var kw in typeKeywords)
            {
                if (trimmed.Contains(kw, StringComparison.Ordinal))
                    return i + 1;
            }
        }

        return 1;
    }

    private static bool IsIdentifierChar(char ch) => char.IsLetterOrDigit(ch) || ch == '_';

    public async Task RunComparisonAsync(string pathA, string pathB, bool useCache)
    {
        ExplorerMode = ExplorerPaneMode.Comparison;
        ReplaceCts(ref _activeOperationCts);
        var ct = _activeOperationCts!.Token;

        IsBusy = true;
        ProgressValue = 0;
        ProgressLabel = "正在配对...";
        StatusText = $"正在比对 {Path.GetFileName(pathA)} ↔ {Path.GetFileName(pathB)}...";
        FilteredComparisonAssemblies.Clear();
        SelectedAssemblyDifferences.Clear();
        DataverseStepDifferences.Clear();
        FailureLogs.Clear();

        try
        {
            bool bothZip = pathA.EndsWith(".zip", StringComparison.OrdinalIgnoreCase) &&
                           pathB.EndsWith(".zip", StringComparison.OrdinalIgnoreCase);

            var cmpOptions = new ComparisonOptions
            {
                UseCache = useCache,
                KeepExtractedArchives = true,
                AdditionalSearchPaths = AdditionalSearchPaths.ToList()
            };
            ComparisonReportModel report;
            if (bothZip && _dataverseAnalyzer is IPlatformAdapter adapter && adapter.CanHandle(pathA, _loadedAssemblies))
            {
                var dvRep = await _dataverseAnalyzer.CompareSolutionsAsync(pathA, pathB, cmpOptions, ct);
                CurrentDataverseComparison = dvRep;
                foreach (var sd in dvRep.StepDifferences) DataverseStepDifferences.Add(sd);
                report = dvRep.AssemblyCodeReport;
            }
            else
            {
                var progress = new Progress<ComparisonProgress>(p =>
                {
                    if (p.Total > 0)
                    {
                        ProgressValue = (double)p.Completed / p.Total * 100.0;
                        ProgressLabel = $"{p.Completed} / {p.Total}";
                    }
                    if (p.CurrentItem is not null)
                        StatusText = $"比对中: {p.CurrentItem}";
                });
                report = await _comparisonEngine.CompareAsync(
                    ComparisonSource.FromPath(pathA), ComparisonSource.FromPath(pathB),
                    cmpOptions, progress, ct);
            }

            CurrentReport = report;
            if (report.RetainedTempDirectories is not null)
            {
                foreach (var dir in report.RetainedTempDirectories)
                    RegisterRetainedTempDir(dir);
            }
            CleanupUnusedRetainedTempDirs();
            foreach (var f in report.Failures) FailureLogs.Add(f);

            var s = report.Summary;
            var stepNote = DataverseStepDifferences.Count > 0 ? $" · DV步骤差异 {DataverseStepDifferences.Count}" : "";
            StatusText = $"比对完成 ({s.TotalDuration.TotalSeconds:F2}s) — 修改 {s.ModifiedAssemblies} / 新增 {s.AddedAssemblies} / 删除 {s.RemovedAssemblies} / 噪声 {s.CompilationNoiseAssemblies} / 未知 {s.UnknownAssemblies}{stepNote}";
            if (s.FailureCount > 0)
            {
                IsDiagnosticsOpen = true;
                SelectedDiagnosticsTabIndex = 3;
            }

            RecordRecentComparison(pathA, pathB);
            await RefreshCacheStatsAsync();
            await RefreshHistorySessionsAsync();
        }
        catch (OperationCanceledException) { StatusText = "程序集比对已取消"; }
        catch (Exception ex) { StatusText = $"比对失败: {ex.Message}"; }
        finally
        {
            IsBusy = false;
            ProgressLabel = "";
            RefreshMemoryText();
        }
    }

    public async Task ReopenHistorySessionAsync(ComparisonSessionSummary? session)
    {
        if (session is null) return;
        try
        {
            var (loaded, diffs) = await _cacheStore.LoadComparisonSessionResultsAsync(session.SessionId);
            if (loaded is null) return;

            var grouped = diffs.GroupBy(d => d.AssemblyName, StringComparer.OrdinalIgnoreCase)
                .Select(g =>
                {
                    var first = g.First();
                    var asmDiff = g.Any(d => d.DifferenceType == DifferenceType.Unknown) ? DifferenceType.Unknown
                        : g.Any(d => d.DifferenceType == DifferenceType.Modified) ? DifferenceType.Modified
                        : g.Any(d => d.DifferenceType == DifferenceType.Added) ? DifferenceType.Added
                        : DifferenceType.Removed;
                    var asmStatus = g.Any(d => d.AnalysisStatus == AnalysisStatus.Failed) ? AnalysisStatus.Failed
                        : g.Any(d => d.AnalysisStatus == AnalysisStatus.Unknown) ? AnalysisStatus.Unknown
                        : AnalysisStatus.Completed;
                    return new AssemblyComparisonItem(
                        g.Key,
                        g.Select(d => d.RelativePathA).FirstOrDefault(p => !string.IsNullOrEmpty(p)),
                        g.Select(d => d.RelativePathB).FirstOrDefault(p => !string.IsNullOrEmpty(p)),
                        g.Select(d => d.ModulePathA).FirstOrDefault(p => !string.IsNullOrEmpty(p)),
                        g.Select(d => d.ModulePathB).FirstOrDefault(p => !string.IsNullOrEmpty(p)),
                        asmDiff,
                        first.ChangeCategory, first.Confidence, asmStatus, null,
                        g.Count(d => d.DifferenceType == DifferenceType.Added),
                        g.Count(d => d.DifferenceType == DifferenceType.Removed),
                        g.Count(d => d.DifferenceType == DifferenceType.Modified && d.ChangeCategory != ChangeCategory.CompilationNoise),
                        g.Count(d => d.ChangeCategory == ChangeCategory.CompilationNoise),
                        g.Count(d => d.DifferenceType == DifferenceType.Unknown),
                        g.ToList());
                })
                .ToList();

            CurrentReport = new ComparisonReportModel(
                loaded.SessionId,
                ComparisonSource.FromPath(loaded.SourceAPath),
                ComparisonSource.FromPath(loaded.SourceBPath),
                loaded.EngineVersion, loaded.AnalysisVersion, loaded.CreatedAtUtc,
                new ComparisonOptions(), loaded.Summary, loaded.ExitCode, grouped, Array.Empty<ComparisonFailure>());
            ExplorerMode = ExplorerPaneMode.Comparison;
            StatusText = $"已回放历史比对会话 {loaded.SessionId}（{loaded.CreatedAtUtc:MM-dd HH:mm}）";
        }
        catch (Exception ex) { StatusText = $"打开历史会话失败: {ex.Message}"; }
    }

    public async Task ExportSelectedAssemblyCodeAsync(string outputDir)
    {
        var asm = SelectedTreeNode?.Assembly ?? _loadedAssemblies.FirstOrDefault();
        if (asm is null)
        {
            StatusText = "请先打开一个程序集再执行代码导出";
            return;
        }

        IsBusy = true;
        ProgressLabel = "正在导出...";
        StatusText = $"正在导出 {asm.Name} 到 {outputDir}...";
        try
        {
            var res = await _codeExporter.ExportAsync(
                asm,
                new CodeExportOptions(outputDir, CodeExportScope.Assembly, GenerateProjectAndSolution: true, DecompilerOptions: BuildDecompilerOptions()),
                new Progress<(int Done, int Total, string Cur)>(p =>
                {
                    if (p.Total > 0)
                    {
                        ProgressValue = (double)p.Done / p.Total * 100.0;
                        ProgressLabel = $"{p.Done} / {p.Total}";
                    }
                }));

            StatusText = res.Failures.Count > 0
                ? $"导出完成: {res.ExportedFileCount} 个文件（{res.Failures.Count} 个类型失败，详见 EXPORT-FAILURES.txt）"
                : $"导出完成: {res.ExportedFileCount} 个 .cs + .csproj + .sln → {res.OutputDirectory}";
        }
        catch (Exception ex) { StatusText = $"导出代码失败: {ex.Message}"; }
        finally
        {
            IsBusy = false;
            ProgressLabel = "";
        }
    }

    public async Task OpenDifferenceSideBySideAsync(DifferenceModel? diff)
    {
        if (diff is null) return;
        var key = $"DIFF|{diff.Id}";
        var existing = OpenTabs.FirstOrDefault(t => t.TabKey == key);
        if (existing is not null) { ActiveTab = existing; return; }

        var label = diff.MemberName ?? diff.TypeFullName ?? diff.AssemblyName;
        var tab = new CodeTabViewModel(key, $"Diff: {label}", $"{diff.AssemblyName} › {diff.TypeFullName ?? "(Assembly)"} › {diff.MemberName ?? diff.ChangeCategory.ToString()}", isDiffTab: true)
        {
            SourceDifference = diff,
            DiffType = diff.DifferenceType,
            DiffCategory = diff.ChangeCategory,
            DiffConfidence = diff.Confidence,
            DiffDescription = diff.ChangeDescription,
            IsHeuristicOrUnknown = diff.Confidence is AnalysisConfidence.Heuristic or AnalysisConfidence.Unknown
        };
        OpenTabs.Add(tab);
        ActiveTab = tab;
        await PopulateDiffTabAsync(tab, diff);
    }

    public async Task ExportReportAsync(string format, string outputPath)
    {
        if (CurrentReport is null) return;
        try
        {
            if (format == "html") await _reportExporter.ExportHtmlAsync(CurrentReport, outputPath);
            else await _reportExporter.ExportCsvAsync(CurrentReport, outputPath);
            StatusText = $"报告已导出至 {outputPath}";
        }
        catch (Exception ex) { StatusText = $"导出报告失败: {ex.Message}"; }
    }

    private async Task EnsureTabDecompiledAsync(CodeTabViewModel tab)
    {
        if (!tab.IsCodeTab || string.IsNullOrEmpty(tab.ModuleFilePath)) return;

        bool needCs = tab.ViewMode is CodeViewMode.CSharp or CodeViewMode.SplitCSharpAndIL && string.IsNullOrEmpty(tab.CSharpCode);
        bool needIl = tab.ViewMode is CodeViewMode.IL or CodeViewMode.SplitCSharpAndIL && string.IsNullOrEmpty(tab.IlCode);
        if (!needCs && !needIl) return;

        ReplaceCts(ref _decompileCts);
        var ct = _decompileCts!.Token;

        tab.IsLoading = true;
        tab.StatusNote = "正在后台反编译...";

        try
        {
            var opts = BuildDecompilerOptions();
            if (needCs)
            {
                var res = await DecompileSingleAsync(tab, DecompileLanguage.CSharp, opts, ct);
                tab.CSharpCode = res.Code;
                tab.CSharpSymbolSpans = res.SymbolSpans;
                tab.StatusNote = res.FromCache
                    ? $"C# 缓存命中 ({res.Elapsed.TotalMilliseconds:F0} ms)"
                    : $"C# 反编译完成 ({res.Elapsed.TotalMilliseconds:F0} ms)";
            }
            if (needIl)
            {
                var res = await DecompileSingleAsync(tab, DecompileLanguage.IL, opts, ct);
                tab.IlCode = res.Code;
                tab.StatusNote = $"IL 准备完成 ({res.Elapsed.TotalMilliseconds:F0} ms)";
            }
        }
        catch (OperationCanceledException) { tab.StatusNote = "已取消"; }
        finally
        {
            tab.IsLoading = false;
            RefreshMemoryText();
        }
    }

    private Task<DecompileResult> DecompileSingleAsync(CodeTabViewModel tab, DecompileLanguage lang, DecompilerOptions opts, CancellationToken ct)
    {
        if (tab.IsHeader) return _decompiler.DecompileAssemblyHeaderAsync(tab.ModuleFilePath!, lang, opts, ct);
        if (tab.IsType) return _decompiler.DecompileTypeAsync(tab.ModuleFilePath!, tab.MetadataToken, lang, opts, ct);
        return _decompiler.DecompileMemberAsync(tab.ModuleFilePath!, tab.MetadataToken, lang, opts, ct);
    }

    private async Task PopulateDiffTabAsync(CodeTabViewModel tab, DifferenceModel diff)
    {
        ReplaceCts(ref _diffCts);
        var ct = _diffCts!.Token;
        tab.IsLoading = true;
        try
        {
            var opts = BuildDecompilerOptions();
            async Task<string> DecompileSideAsync(string? modulePath, int? token, string? fallback, string sideLabel)
            {
                ct.ThrowIfCancellationRequested();
                if (!string.IsNullOrEmpty(modulePath) && token is int tok && tok != 0)
                {
                    if (!File.Exists(modulePath))
                        return $"// {sideLabel} 文件已不在磁盘（若是历史会话回放，请重新执行比对以查看源码 Diff）\n// 路径: {modulePath}";

                    bool isTypeTok = (tok & unchecked((int)0xFF000000)) == 0x02000000;
                    var res = isTypeTok
                        ? await _decompiler.DecompileTypeAsync(modulePath, tok, tab.DiffLanguage, opts, ct)
                        : await _decompiler.DecompileMemberAsync(modulePath, tok, tab.DiffLanguage, opts, ct);
                    return res.Code;
                }
                return fallback ?? $"// ({sideLabel} 中不存在或无代码体)";
            }

            var leftTask = DecompileSideAsync(diff.ModulePathA, diff.TokenA, diff.OldValue, "Source A");
            var rightTask = DecompileSideAsync(diff.ModulePathB, diff.TokenB, diff.NewValue, "Source B");
            await Task.WhenAll(leftTask, rightTask);
            ct.ThrowIfCancellationRequested();

            var leftCode = leftTask.Result;
            var rightCode = rightTask.Result;

            var sideBySide = await Task.Run(() => _textDiff.ComputeSideBySide(
                $"Source A · {diff.RelativePathA ?? diff.AssemblyName}", leftCode,
                $"Source B · {diff.RelativePathB ?? diff.AssemblyName}", rightCode), ct);

            tab.DiffModel = sideBySide;
            tab.StatusNote = $"{tab.DiffLanguage} Diff · +{sideBySide.AddedLines} / ~{sideBySide.ModifiedLines} / -{sideBySide.RemovedLines}";
        }
        catch (OperationCanceledException) { tab.StatusNote = "已取消"; }
        catch (Exception ex) { tab.StatusNote = $"按需 Diff 失败: {ex.Message}"; }
        finally
        {
            tab.IsLoading = false;
            RefreshMemoryText();
        }
    }

    private static void ReplaceCts(ref CancellationTokenSource? field)
    {
        var prev = field;
        field = new CancellationTokenSource();
        prev?.Cancel();
        prev?.Dispose();
    }

    private DecompilerOptions BuildDecompilerOptions() => new()
    {
        ShowNamespaces = ShowNamespaces,
        ShowCompilerGenerated = ShowCompilerGenerated,
        DecompileAttributes = DecompileAttributes,
        DecompileAsyncAwait = DecompileAsyncAwait,
        DecompileLambdas = DecompileLambdas,
        DecompilePropertiesAndEvents = DecompilePropertiesAndEvents,
        AdditionalSearchPaths = AdditionalSearchPaths.ToList()
    };

    private void RebuildAssemblyTree()
    {
        TreeRoots.Clear();
        var query = FilterText.Trim();
        if (string.IsNullOrEmpty(query))
        {
            foreach (var asm in _loadedAssemblies)
                TreeRoots.Add(AssemblyTreeNodeViewModel.FromAssembly(asm, ShowCompilerGenerated));
            return;
        }

        foreach (var asm in _loadedAssemblies)
        {
            var matchingTypes = FlattenAllTypes(asm.AllTypes)
                .Where(t => (ShowCompilerGenerated || !t.IsCompilerGenerated) &&
                            (t.FullName.Contains(query, StringComparison.OrdinalIgnoreCase) ||
                             t.Methods.Any(m => m.Name.Contains(query, StringComparison.OrdinalIgnoreCase))))
                .Take(200)
                .ToList();

            if (matchingTypes.Count == 0 && !asm.Name.Contains(query, StringComparison.OrdinalIgnoreCase)) continue;
            var root = new AssemblyTreeNodeViewModel(
                asm.Name, Converters.TreeSymbolKind.Assembly, asm.FilePath, 0, false, true, asm.Name, null,
                $"匹配 {matchingTypes.Count}")
            { Assembly = asm, IsExpanded = true };
            foreach (var t in matchingTypes)
                root.Children.Add(AssemblyTreeNodeViewModel.FromType(asm.Name, t, ShowCompilerGenerated));
            TreeRoots.Add(root);
        }
    }

    private void ApplyDiffFilters()
    {
        FilteredComparisonAssemblies.Clear();
        if (CurrentReport is null) return;

        var q = DiffSearchText.Trim();
        foreach (var item in CurrentReport.Assemblies)
        {
            bool catOk = DiffFilterCategory switch
            {
                "Modified" => item.OverallDifference == DifferenceType.Modified && item.PrimaryCategory != ChangeCategory.CompilationNoise,
                "Added" => item.OverallDifference == DifferenceType.Added,
                "Removed" => item.OverallDifference == DifferenceType.Removed,
                "Noise" => item.PrimaryCategory == ChangeCategory.CompilationNoise,
                "Unknown" => item.OverallDifference == DifferenceType.Unknown || item.UnknownCount > 0,
                "Unchanged" => item.OverallDifference == DifferenceType.Unchanged,
                _ => true
            };
            if (!catOk) continue;

            if (!string.IsNullOrEmpty(q))
            {
                bool match = item.AssemblyName.Contains(q, StringComparison.OrdinalIgnoreCase) ||
                             item.Differences.Any(d =>
                                 (d.TypeFullName?.Contains(q, StringComparison.OrdinalIgnoreCase) ?? false) ||
                                 (d.MemberName?.Contains(q, StringComparison.OrdinalIgnoreCase) ?? false));
                if (!match) continue;
            }
            FilteredComparisonAssemblies.Add(item);
        }

        if (SelectedComparisonAssembly is null || !FilteredComparisonAssemblies.Contains(SelectedComparisonAssembly))
            SelectedComparisonAssembly = FilteredComparisonAssemblies.FirstOrDefault();
    }

    private static IEnumerable<TypeModel> FlattenAllTypes(IEnumerable<TypeModel> types)
    {
        foreach (var t in types)
        {
            yield return t;
            foreach (var n in FlattenAllTypes(t.NestedTypes)) yield return n;
        }
    }

    private async Task RefreshCacheStatsAsync()
    {
        var stats = await _cacheStore.GetStatsAsync();
        CacheStatsText = $"缓存: {stats.FileHashEntryCount} 哈希 / {stats.AssemblyCacheCount} 程序集 ({stats.DatabaseSizeBytes / (1024.0 * 1024):F1} MB)";
    }

    private async Task RefreshHistorySessionsAsync()
    {
        HistorySessions.Clear();
        var sessions = await _cacheStore.GetRecentComparisonSessionsAsync(30);
        foreach (var s in sessions) HistorySessions.Add(s);
    }

    public void RefreshRecentOpenItems()
    {
        RecentOpenItems.Clear();
        foreach (var entry in _preferences.RecentOpenEntries)
            RecentOpenItems.Add(new RecentOpenItemViewModel(entry));
        OnPropertyChanged(nameof(HasRecentOpenItems));
    }

    public async Task OpenRecentEntryAsync(RecentOpenItemViewModel? item)
    {
        if (item is null) return;
        if (!item.Exists)
        {
            RefreshRecentOpenItems();
            StatusText = $"路径已失效，无法打开：{item.Path}";
            return;
        }

        if (item.Kind == RecentOpenKind.SolutionZip)
            await InspectDataverseSolutionAsync(item.Path);
        else
            await LoadPathsAsync([item.Path]);
    }

    public void RemoveRecentEntry(RecentOpenItemViewModel? item)
    {
        if (item is null) return;
        if (UserPreferencesStore.RemoveRecentOpen(_preferences, item.Path))
        {
            PersistPreferences();
            RefreshRecentOpenItems();
        }
    }

    public void ClearRecentEntries()
    {
        UserPreferencesStore.ClearRecentOpen(_preferences);
        PersistPreferences();
        RefreshRecentOpenItems();
        StatusText = "已清空最近打开历史";
    }

    private bool RecordRecentOpen(string path, RecentOpenKind kind, bool persist = true)
    {
        if (!UserPreferencesStore.RecordRecentOpen(_preferences, path, kind))
            return false;

        if (persist)
        {
            PersistPreferences();
            RefreshRecentOpenItems();
        }
        return true;
    }

    private void RecordRecentComparison(string a, string b)
    {
        _preferences.RecentComparisons.RemoveAll(c =>
            string.Equals(c.SourceAPath, a, StringComparison.OrdinalIgnoreCase) &&
            string.Equals(c.SourceBPath, b, StringComparison.OrdinalIgnoreCase));
        _preferences.RecentComparisons.Insert(0, new RecentComparisonEntry(a, b, DateTimeOffset.UtcNow));
        if (_preferences.RecentComparisons.Count > 15) _preferences.RecentComparisons.RemoveRange(15, _preferences.RecentComparisons.Count - 15);
        PersistPreferences();
    }

    private void PersistPreferences()
    {
        _preferences.IsDarkTheme = IsDarkTheme;
        _preferences.WordWrap = WordWrap;
        _preferences.EditorFontSize = EditorFontSize;
        _preferences.ShowNamespaces = ShowNamespaces;
        _preferences.ShowCompilerGenerated = ShowCompilerGenerated;
        _preferences.DecompileAttributes = DecompileAttributes;
        _preferences.DecompileAsyncAwait = DecompileAsyncAwait;
        _preferences.DecompileLambdas = DecompileLambdas;
        _preferences.DecompilePropertiesAndEvents = DecompilePropertiesAndEvents;
        _preferences.AdditionalSearchPaths = AdditionalSearchPaths.ToList();
        _preferences.CacheMaxSizeMb = Math.Clamp(CacheMaxSizeMb, UserPreferencesStore.MinCacheMaxSizeMb, UserPreferencesStore.MaxCacheMaxSizeMb);
        _preferencesStore.Save(_preferences);
    }

    public void RefreshMemoryText()
    {
        using var proc = Process.GetCurrentProcess();
        MemoryUsageText = $"内存 {proc.WorkingSet64 / (1024.0 * 1024):F0} MB";
    }

    public void CleanupAllTemporaryWorkspaces()
    {
        _filterDebounceCts?.Cancel();
        _filterDebounceCts?.Dispose();
        _diffFilterDebounceCts?.Cancel();
        _diffFilterDebounceCts?.Dispose();
        _activeOperationCts?.Cancel();
        _activeOperationCts?.Dispose();
        _decompileCts?.Cancel();
        _decompileCts?.Dispose();
        _diffCts?.Cancel();
        _diffCts?.Dispose();
        foreach (var dir in _retainedTempDirs.ToList())
        {
            TryDeleteTempDir(dir);
        }
        _retainedTempDirs.Clear();
    }

    private void RegisterRetainedTempDir(string? dir)
    {
        if (string.IsNullOrWhiteSpace(dir)) return;
        var full = Path.GetFullPath(dir);
        if (!_retainedTempDirs.Contains(full, StringComparer.OrdinalIgnoreCase))
            _retainedTempDirs.Add(full);
    }

    private void CleanupUnusedRetainedTempDirs()
    {
        var activePrefixes = new List<string>();
        if (CurrentDataverseSolution?.ExtractedWorkspaceDirectory is { Length: > 0 } dvDir)
            activePrefixes.Add(Path.GetFullPath(dvDir));
        if (CurrentReport?.RetainedTempDirectories is { } repDirs)
            activePrefixes.AddRange(repDirs.Select(Path.GetFullPath));

        bool IsDirStillInUse(string dir)
        {
            if (activePrefixes.Any(a => string.Equals(a, dir, StringComparison.OrdinalIgnoreCase)))
                return true;

            var prefix = dir.EndsWith(Path.DirectorySeparatorChar) ? dir : dir + Path.DirectorySeparatorChar;
            if (_loadedAssemblies.Any(a => a.FilePath.StartsWith(prefix, StringComparison.OrdinalIgnoreCase)))
                return true;
            if (OpenTabs.Any(t =>
                    (t.ModuleFilePath?.StartsWith(prefix, StringComparison.OrdinalIgnoreCase) ?? false) ||
                    (t.SourceDifference?.ModulePathA?.StartsWith(prefix, StringComparison.OrdinalIgnoreCase) ?? false) ||
                    (t.SourceDifference?.ModulePathB?.StartsWith(prefix, StringComparison.OrdinalIgnoreCase) ?? false)))
                return true;
            return false;
        }

        for (int i = _retainedTempDirs.Count - 1; i >= 0; i--)
        {
            var dir = _retainedTempDirs[i];
            if (!IsDirStillInUse(dir))
            {
                TryDeleteTempDir(dir);
                _retainedTempDirs.RemoveAt(i);
            }
        }
    }

    private static void TryDeleteTempDir(string dir)
    {
        try
        {
            if (Directory.Exists(dir))
                Directory.Delete(dir, recursive: true);
        }
        catch
        {
            // Best-effort cleanup; startup sweep removes orphaned dirs older than 24h.
        }
    }

    private static string BuildPluginContextSummary(DataversePluginTypeInfo plugin)
    {
        var parts = new List<string> { $"角色: {plugin.Role}" };
        var groups = plugin.StaticUsages
            .GroupBy(u => u.Kind, StringComparer.OrdinalIgnoreCase)
            .ToDictionary(g => g.Key, g => g.Select(x => x.Value).Distinct(StringComparer.OrdinalIgnoreCase).ToList(), StringComparer.OrdinalIgnoreCase);

        if (groups.TryGetValue("EntityLogicalName", out var entities) && entities.Count > 0)
            parts.Add($"实体: {string.Join(", ", entities.Take(6))}{(entities.Count > 6 ? $" 等 {entities.Count} 项" : "")}");
        if (groups.TryGetValue("FieldLogicalName", out var fields) && fields.Count > 0)
            parts.Add($"字段: {fields.Count} 项 ({string.Join(", ", fields.Take(5))}{(fields.Count > 5 ? "..." : "")})");
        if (groups.TryGetValue("QueryExpression", out var queries) && queries.Count > 0)
            parts.Add($"QueryExpression: {string.Join(", ", queries.Take(4))}");
        if (groups.TryGetValue("FetchXml", out var fetches) && fetches.Count > 0)
            parts.Add($"FetchXML: {fetches.Count} 条");
        if (groups.TryGetValue("OrganizationServiceCall", out var calls) && calls.Count > 0)
            parts.Add($"OrgService: {string.Join(", ", calls)}");
        if (groups.TryGetValue("MessageName", out var msgNames) && msgNames.Count > 0)
            parts.Add($"消息常量: {string.Join(", ", msgNames.Take(6))}{(msgNames.Count > 6 ? $" 等 {msgNames.Count} 项" : "")}");
        if (groups.TryGetValue("ExecutionContextCall", out var ctxCalls) && ctxCalls.Count > 0)
            parts.Add($"Context: {string.Join(", ", ctxCalls.Take(5))}");

        return string.Join(" · ", parts);
    }

    private static string BuildStepDetailSummary(DataversePluginStepInfo step)
    {
        var parts = new List<string>
        {
            $"步骤: {step.Name}",
            $"消息: {step.MessageName}",
            $"实体: {step.PrimaryEntity}",
            $"阶段: {step.StageName} ({step.StageCode?.ToString() ?? "?"})",
            $"模式: {step.ModeName}",
            $"Rank: {step.Rank?.ToString() ?? "?"}",
            $"状态: {step.EnabledState}"
        };

        if (step.FilteringAttributes.Count > 0)
            parts.Add($"过滤字段: {string.Join(", ", step.FilteringAttributes)}");
        if (step.Images.Count > 0)
        {
            var imgs = string.Join("; ", step.Images.Select(i =>
                $"{i.ImageTypeName}:{i.EntityAlias}[{(i.Attributes.Count > 0 ? string.Join(",", i.Attributes) : "ALL")}]"));
            parts.Add($"Images: {imgs}");
        }
        if (step.HasUnsecureConfig) parts.Add($"UnsecCfg: {step.MaskedUnsecureConfig}");
        if (step.HasSecureConfig) parts.Add($"SecCfg: {step.MaskedSecureConfig}");

        return string.Join(" · ", parts);
    }

    private static string BuildMissingPluginComment(DataversePluginStepInfo step, string className)
    {
        var sb = new System.Text.StringBuilder();
        sb.AppendLine($"// 步骤「{step.Name}」引用的插件类未包含在当前方案包的 DLL 中。");
        sb.AppendLine($"// PluginTypeName : {step.PluginTypeName}");
        sb.AppendLine($"// Resolved Class : {className}");
        sb.AppendLine($"// Message        : {step.MessageName}");
        sb.AppendLine($"// PrimaryEntity  : {step.PrimaryEntity}");
        sb.AppendLine($"// Stage / Mode   : {step.StageName} ({step.StageCode}) / {step.ModeName}");
        sb.AppendLine($"// Rank / State   : {step.Rank} / {step.EnabledState}");
        sb.AppendLine($"// FilteringAttrs : {(step.FilteringAttributes.Count > 0 ? string.Join(", ", step.FilteringAttributes) : "<none>")}");
        sb.AppendLine($"// UnsecureConfig : {step.MaskedUnsecureConfig}");
        sb.AppendLine($"// SecureConfig   : {step.MaskedSecureConfig}");
        if (step.Images.Count > 0)
        {
            sb.AppendLine("// Images:");
            foreach (var img in step.Images)
                sb.AppendLine($"//   - {img.ImageTypeName} alias={img.EntityAlias} prop={img.MessagePropertyName} attrs=[{string.Join(", ", img.Attributes)}]");
        }
        return sb.ToString();
    }
}
