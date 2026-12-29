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
    private readonly Stack<CodeTabViewModel> _backStack = new();
    private readonly Stack<CodeTabViewModel> _forwardStack = new();
    private UserPreferences _preferences = new();
    private bool _suppressNavHistory;
    private CancellationTokenSource? _activeOperationCts;
    private CancellationTokenSource? _decompileCts;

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
    [ObservableProperty] private bool _decompileAsyncAwait = true;
    [ObservableProperty] private bool _decompileLambdas = true;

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
    [ObservableProperty] private int _loadedAssemblyCount;

    public ObservableCollection<AssemblyTreeNodeViewModel> TreeRoots { get; } = new();
    public ObservableCollection<CodeTabViewModel> OpenTabs { get; } = new();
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

    public bool IsAssembliesMode => ExplorerMode == ExplorerPaneMode.Assemblies;
    public bool IsSearchMode => ExplorerMode == ExplorerPaneMode.Search;
    public bool IsComparisonMode => ExplorerMode == ExplorerPaneMode.Comparison;
    public bool IsDataverseMode => ExplorerMode == ExplorerPaneMode.Dataverse;
    public bool HasNoTabs => OpenTabs.Count == 0;
    public bool CanGoBack => _backStack.Count > 0;
    public bool CanGoForward => _forwardStack.Count > 0;
    public bool HasComparisonReport => CurrentReport is not null;
    public bool HasDataverseStepDiffs => DataverseStepDifferences.Count > 0;
    public bool HasSelectedAssembly => SelectedTreeNode?.Assembly is not null || _loadedAssemblies.Count > 0;

    public bool IsDiagDeps => SelectedDiagnosticsTabIndex == 0;
    public bool IsDiagRefs => SelectedDiagnosticsTabIndex == 1;
    public bool IsDiagHistory => SelectedDiagnosticsTabIndex == 2;
    public bool IsDiagFailures => SelectedDiagnosticsTabIndex == 3;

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
        _decompileAsyncAwait = _preferences.DecompileAsyncAwait;
        _decompileLambdas = _preferences.DecompileLambdas;

        OpenTabs.CollectionChanged += (_, _) => OnPropertyChanged(nameof(HasNoTabs));
        DataverseStepDifferences.CollectionChanged += (_, _) => OnPropertyChanged(nameof(HasDataverseStepDiffs));
        RefreshMemoryText();
    }

    public async Task InitializeAsync()
    {
        // Sync loaded preference theme right away
        ThemeChangedRequested?.Invoke(IsDarkTheme);
        try
        {
            await _cacheStore.InitializeAsync();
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
    partial void OnShowCompilerGeneratedChanged(bool value)
    {
        RebuildAssemblyTree();
        PersistPreferences();
    }

    partial void OnCurrentReportChanged(ComparisonReportModel? value)
    {
        OnPropertyChanged(nameof(HasComparisonReport));
        ApplyDiffFilters();
    }

    partial void OnFilterTextChanged(string value) => RebuildAssemblyTree();
    partial void OnDiffFilterCategoryChanged(string value) => ApplyDiffFilters();
    partial void OnDiffSearchTextChanged(string value) => ApplyDiffFilters();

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
        if (ActiveTab == tab)
            ActiveTab = OpenTabs.Count > 0 ? OpenTabs[Math.Clamp(idx - 1, 0, OpenTabs.Count - 1)] : null;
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
        var files = new List<string>();
        foreach (var p in paths)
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
                files.AddRange(Directory.EnumerateFiles(p, "*.*", SearchOption.AllDirectories)
                    .Where(f => Path.GetExtension(f).ToLowerInvariant() is ".dll" or ".exe" or ".netmodule"));
            }
            else if (File.Exists(p))
            {
                files.Add(p);
            }
        }
        if (files.Count == 0) return;

        ExplorerMode = ExplorerPaneMode.Assemblies;
        _activeOperationCts?.Cancel();
        _activeOperationCts = new CancellationTokenSource();
        var ct = _activeOperationCts.Token;

        IsBusy = true;
        ProgressValue = 0;
        ProgressLabel = $"0 / {files.Count}";
        StatusText = $"正在静态读取并增量索引 {files.Count} 个文件...";

        var sw = Stopwatch.StartNew();
        int loadedOk = 0, skipped = 0, newlyIndexed = 0;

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

                        RecordRecentFile(asm.FilePath);

                        // Background dependency resolution + incremental FTS5 search & reference indexing
                        var depRes = await Task.Run(() => _dependencyResolver.ResolveAll(asm), ct);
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
                DataverseSummaryText = $"插件 DLL: {Path.GetFileName(path)} · 识别 {types.Count} 个相关类型";
                StatusText = DataverseSummaryText;
                return;
            }

            var sol = await _dataverseAnalyzer.AnalyzeSolutionAsync(path);
            CurrentDataverseSolution = sol;
            foreach (var pt in sol.AnalyzedPluginTypes) DataversePluginTypes.Add(pt);
            foreach (var st in sol.Steps) DataverseSteps.Add(st);
            foreach (var d in sol.Diagnostics) FailureLogs.Add(d);

            int iPluginCnt = sol.AnalyzedPluginTypes.Count(t => t.Role == DataversePluginRole.IPlugin);
            int actCnt = sol.AnalyzedPluginTypes.Count(t => t.Role == DataversePluginRole.CodeActivity);
            int imgCnt = sol.Steps.Sum(s => s.Images.Count);
            DataverseSummaryText = $"{sol.UniqueName} v{sol.Version} · {sol.PluginAssemblies.Count} DLL · {iPluginCnt} IPlugin / {actCnt} Activity · {sol.Steps.Count} Steps · {imgCnt} Images";
            StatusText = $"Dataverse 方案解析完成：{DataverseSummaryText}";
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

            var payload = await _resourceService.ReadEmbeddedResourceAsync(node.ModuleFilePath, node.ResourceName);
            var rTab = new CodeTabViewModel(rKey, node.ResourceName, node.Breadcrumb, isResourceTab: true)
            {
                ResourcePayload = payload,
                StatusNote = $"{payload.Kind} · {payload.Length:N0} B"
            };
            OpenTabs.Add(rTab);
            ActiveTab = rTab;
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

    public async Task RunComparisonAsync(string pathA, string pathB, bool useCache)
    {
        ExplorerMode = ExplorerPaneMode.Comparison;
        _activeOperationCts?.Cancel();
        _activeOperationCts = new CancellationTokenSource();
        var ct = _activeOperationCts.Token;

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

            ComparisonReportModel report;
            if (bothZip && _dataverseAnalyzer is IPlatformAdapter adapter && adapter.CanHandle(pathA, _loadedAssemblies))
            {
                var dvRep = await _dataverseAnalyzer.CompareSolutionsAsync(pathA, pathB, new ComparisonOptions { UseCache = useCache }, ct);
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
                    new ComparisonOptions { UseCache = useCache }, progress, ct);
            }

            CurrentReport = report;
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
                .Select(g => new AssemblyComparisonItem(
                    g.Key, null, null, null, null,
                    g.Any(d => d.DifferenceType == DifferenceType.Unknown) ? DifferenceType.Unknown
                        : g.Any(d => d.DifferenceType == DifferenceType.Modified) ? DifferenceType.Modified
                        : g.Any(d => d.DifferenceType == DifferenceType.Added) ? DifferenceType.Added
                        : DifferenceType.Removed,
                    g.First().ChangeCategory, g.First().Confidence, AnalysisStatus.Completed, null,
                    g.Count(d => d.DifferenceType == DifferenceType.Added),
                    g.Count(d => d.DifferenceType == DifferenceType.Removed),
                    g.Count(d => d.DifferenceType == DifferenceType.Modified && d.ChangeCategory != ChangeCategory.CompilationNoise),
                    g.Count(d => d.ChangeCategory == ChangeCategory.CompilationNoise),
                    g.Count(d => d.DifferenceType == DifferenceType.Unknown),
                    g.ToList()))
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

        _decompileCts?.Cancel();
        _decompileCts = new CancellationTokenSource();
        var ct = _decompileCts.Token;

        tab.IsLoading = true;
        tab.StatusNote = "正在后台反编译...";

        try
        {
            var opts = BuildDecompilerOptions();
            if (needCs)
            {
                var res = await DecompileSingleAsync(tab, DecompileLanguage.CSharp, opts, ct);
                tab.CSharpCode = res.Code;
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
        tab.IsLoading = true;
        try
        {
            var opts = BuildDecompilerOptions();
            string leftCode = !string.IsNullOrEmpty(diff.ModulePathA) && diff.TokenA is int tokA && tokA != 0
                ? (await _decompiler.DecompileMemberAsync(diff.ModulePathA, tokA, tab.DiffLanguage, opts)).Code
                : (diff.OldValue ?? "// (Source A 中不存在或无代码体)");
            string rightCode = !string.IsNullOrEmpty(diff.ModulePathB) && diff.TokenB is int tokB && tokB != 0
                ? (await _decompiler.DecompileMemberAsync(diff.ModulePathB, tokB, tab.DiffLanguage, opts)).Code
                : (diff.NewValue ?? "// (Source B 中不存在或无代码体)");

            var sideBySide = await Task.Run(() => _textDiff.ComputeSideBySide(
                $"Source A · {diff.RelativePathA ?? diff.AssemblyName}", leftCode,
                $"Source B · {diff.RelativePathB ?? diff.AssemblyName}", rightCode));

            tab.DiffModel = sideBySide;
            tab.StatusNote = $"{tab.DiffLanguage} Diff · +{sideBySide.AddedLines} / ~{sideBySide.ModifiedLines} / -{sideBySide.RemovedLines}";
        }
        catch (Exception ex) { tab.StatusNote = $"按需 Diff 失败: {ex.Message}"; }
        finally
        {
            tab.IsLoading = false;
            RefreshMemoryText();
        }
    }

    private DecompilerOptions BuildDecompilerOptions() => new()
    {
        ShowNamespaces = ShowNamespaces,
        ShowCompilerGenerated = ShowCompilerGenerated,
        DecompileAsyncAwait = DecompileAsyncAwait,
        DecompileLambdas = DecompileLambdas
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

        if (FilteredComparisonAssemblies.Count > 0 && SelectedComparisonAssembly is null)
            SelectedComparisonAssembly = FilteredComparisonAssemblies[0];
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

    private void RecordRecentFile(string path)
    {
        _preferences.RecentFiles.RemoveAll(p => string.Equals(p, path, StringComparison.OrdinalIgnoreCase));
        _preferences.RecentFiles.Insert(0, path);
        if (_preferences.RecentFiles.Count > 15) _preferences.RecentFiles.RemoveRange(15, _preferences.RecentFiles.Count - 15);
        PersistPreferences();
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
        _preferences.DecompileAsyncAwait = DecompileAsyncAwait;
        _preferences.DecompileLambdas = DecompileLambdas;
        _preferencesStore.Save(_preferences);
    }

    public void RefreshMemoryText()
    {
        using var proc = Process.GetCurrentProcess();
        MemoryUsageText = $"内存 {proc.WorkingSet64 / (1024.0 * 1024):F0} MB";
    }
}
