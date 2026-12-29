using System.Collections.ObjectModel;
using System.Diagnostics;
using System.IO;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using NetPeek.Core;
using NetPeek.Core.Abstractions;
using NetPeek.Core.Models;

namespace NetPeek.App.ViewModels;

public enum ExplorerPaneMode
{
    Assemblies,
    Comparison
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

    private readonly List<AssemblyModel> _loadedAssemblies = new();
    private readonly Stack<CodeTabViewModel> _backStack = new();
    private readonly Stack<CodeTabViewModel> _forwardStack = new();
    private bool _suppressNavHistory;
    private CancellationTokenSource? _activeOperationCts;
    private CancellationTokenSource? _decompileCts;

    public event Action<bool>? ThemeChangedRequested;

    // Navigation & Explorer
    [ObservableProperty] private ExplorerPaneMode _explorerMode = ExplorerPaneMode.Assemblies;
    [ObservableProperty] private string _filterText = "";
    [ObservableProperty] private bool _isDarkTheme = true;
    [ObservableProperty] private bool _isDiagnosticsOpen;
    [ObservableProperty] private int _selectedDiagnosticsTabIndex;

    // Editor settings
    [ObservableProperty] private bool _wordWrap;
    [ObservableProperty] private double _editorFontSize = 13.0;
    [ObservableProperty] private bool _showNamespaces = true;
    [ObservableProperty] private bool _showCompilerGenerated;
    [ObservableProperty] private bool _decompileAsyncAwait = true;
    [ObservableProperty] private bool _decompileLambdas = true;

    // Active tab
    [ObservableProperty] private CodeTabViewModel? _activeTab;

    // Diff results state
    [ObservableProperty] private ComparisonReportModel? _currentReport;
    [ObservableProperty] private string _diffFilterCategory = "All";
    [ObservableProperty] private string _diffSearchText = "";
    [ObservableProperty] private AssemblyComparisonItem? _selectedComparisonAssembly;

    // Status bar & Progress
    [ObservableProperty] private string _statusText = "就绪 — 拖入 DLL / EXE / 文件夹，或点击「新建比对」";
    [ObservableProperty] private bool _isBusy;
    [ObservableProperty] private double _progressValue;
    [ObservableProperty] private string _progressLabel = "";
    [ObservableProperty] private string _memoryUsageText = "";
    [ObservableProperty] private string _cacheStatsText = "缓存: 就绪";
    [ObservableProperty] private int _loadedAssemblyCount;

    public ObservableCollection<AssemblyTreeNodeViewModel> TreeRoots { get; } = new();
    public ObservableCollection<CodeTabViewModel> OpenTabs { get; } = new();
    public ObservableCollection<AssemblyComparisonItem> FilteredComparisonAssemblies { get; } = new();
    public ObservableCollection<DifferenceModel> SelectedAssemblyDifferences { get; } = new();
    public ObservableCollection<DependencyResolutionResult> DependencyLogs { get; } = new();
    public ObservableCollection<ComparisonFailure> FailureLogs { get; } = new();

    public bool IsAssembliesMode => ExplorerMode == ExplorerPaneMode.Assemblies;
    public bool IsComparisonMode => ExplorerMode == ExplorerPaneMode.Comparison;
    public bool HasNoTabs => OpenTabs.Count == 0;
    public bool CanGoBack => _backStack.Count > 0;
    public bool CanGoForward => _forwardStack.Count > 0;
    public bool HasComparisonReport => CurrentReport is not null;

    public MainViewModel(
        IMetadataReaderService metadataReader,
        IAssemblyDependencyResolver dependencyResolver,
        IDecompilerService decompiler,
        IAssemblyComparisonEngine comparisonEngine,
        ITextDiffService textDiff,
        IComparisonReportExporter reportExporter,
        IAnalysisCacheStore cacheStore)
    {
        _metadataReader = metadataReader;
        _dependencyResolver = dependencyResolver;
        _decompiler = decompiler;
        _comparisonEngine = comparisonEngine;
        _textDiff = textDiff;
        _reportExporter = reportExporter;
        _cacheStore = cacheStore;

        OpenTabs.CollectionChanged += (_, _) => OnPropertyChanged(nameof(HasNoTabs));
        RefreshMemoryText();
    }

    public async Task InitializeAsync()
    {
        try
        {
            await _cacheStore.InitializeAsync();
            await RefreshCacheStatsAsync();
        }
        catch
        {
            CacheStatsText = "缓存: 不可用";
        }
    }

    partial void OnExplorerModeChanged(ExplorerPaneMode value)
    {
        OnPropertyChanged(nameof(IsAssembliesMode));
        OnPropertyChanged(nameof(IsComparisonMode));
    }

    partial void OnCurrentReportChanged(ComparisonReportModel? value)
    {
        OnPropertyChanged(nameof(HasComparisonReport));
        ApplyDiffFilters();
    }

    partial void OnFilterTextChanged(string value) => RebuildAssemblyTree();
    partial void OnShowCompilerGeneratedChanged(bool value) => RebuildAssemblyTree();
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
        ExplorerMode = string.Equals(mode, "Comparison", StringComparison.OrdinalIgnoreCase)
            ? ExplorerPaneMode.Comparison
            : ExplorerPaneMode.Assemblies;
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
    public void SetDiffFilter(string category) => DiffFilterCategory = category;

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
        {
            ActiveTab = OpenTabs.Count > 0 ? OpenTabs[Math.Clamp(idx - 1, 0, OpenTabs.Count - 1)] : null;
        }
    }

    [RelayCommand]
    public async Task SetViewModeAsync(string modeName)
    {
        if (ActiveTab is null || ActiveTab.IsDiffTab) return;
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
    public async Task ReloadActiveTabAsync()
    {
        if (ActiveTab is null || ActiveTab.IsDiffTab) return;
        ActiveTab.CSharpCode = "";
        ActiveTab.IlCode = "";
        await EnsureTabDecompiledAsync(ActiveTab);
    }

    [RelayCommand]
    public void ClearAssemblies()
    {
        _loadedAssemblies.Clear();
        TreeRoots.Clear();
        DependencyLogs.Clear();
        LoadedAssemblyCount = 0;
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
            await RefreshCacheStatsAsync();
            StatusText = "已清理本地 SQLite 缓存与内存反编译缓存";
        }
        catch (Exception ex)
        {
            StatusText = $"清理缓存失败: {ex.Message}";
        }
    }

    public async Task LoadPathsAsync(IEnumerable<string> paths)
    {
        var files = new List<string>();
        foreach (var p in paths)
        {
            if (Directory.Exists(p))
            {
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
        StatusText = $"正在静态读取 {files.Count} 个文件...";

        var sw = Stopwatch.StartNew();
        int loadedOk = 0, skipped = 0;

        try
        {
            var opts = new AssemblyReadOptions { ComputeNormalizedIL = false, ComputeResourceHashes = false };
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

                        // Resolve dependencies asynchronously for diagnostics panel
                        var depRes = await Task.Run(() => _dependencyResolver.ResolveAll(asm), ct);
                        foreach (var d in depRes.Where(r => !r.Resolved || r.VersionMismatch))
                            DependencyLogs.Add(d);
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
            sw.Stop();
            StatusText = skipped > 0
                ? $"已加载 {loadedOk} 个程序集（{skipped} 个非托管/损坏文件已隔离），耗时 {sw.Elapsed.TotalSeconds:F2}s"
                : $"已加载 {loadedOk} 个程序集，耗时 {sw.Elapsed.TotalSeconds:F2}s";
            if (skipped > 0)
            {
                IsDiagnosticsOpen = true;
                SelectedDiagnosticsTabIndex = 1;
            }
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

    public async Task OpenTreeNodeAsync(AssemblyTreeNodeViewModel? node)
    {
        if (node is null || !node.IsDecompilable) return;

        var key = $"{node.ModuleFilePath}|0x{node.MetadataToken:X8}|{node.IsAssemblyHeader}";
        var existing = OpenTabs.FirstOrDefault(t => t.TabKey == key);
        if (existing is not null)
        {
            ActiveTab = existing;
            await EnsureTabDecompiledAsync(existing);
            return;
        }

        var tab = new CodeTabViewModel(key, node.Title, node.Breadcrumb)
        {
            ModuleFilePath = node.ModuleFilePath,
            MetadataToken = node.MetadataToken,
            IsType = node.IsTypeNode,
            IsHeader = node.IsAssemblyHeader,
            ViewMode = ActiveTab is { IsDiffTab: false } prev ? prev.ViewMode : CodeViewMode.CSharp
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
        FailureLogs.Clear();

        try
        {
            var srcA = ComparisonSource.FromPath(pathA);
            var srcB = ComparisonSource.FromPath(pathB);
            var opts = new ComparisonOptions { UseCache = useCache };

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

            var report = await _comparisonEngine.CompareAsync(srcA, srcB, opts, progress, ct);
            CurrentReport = report;

            foreach (var f in report.Failures)
                FailureLogs.Add(f);

            var s = report.Summary;
            StatusText = $"比对完成 ({s.TotalDuration.TotalSeconds:F2}s) — 修改 {s.ModifiedAssemblies} / 新增 {s.AddedAssemblies} / 删除 {s.RemovedAssemblies} / 噪声 {s.CompilationNoiseAssemblies} / 未知 {s.UnknownAssemblies} (L1命中 {s.L1HashCacheHits}, L3命中 {s.L3IlCacheHits})";
            if (s.FailureCount > 0)
            {
                IsDiagnosticsOpen = true;
                SelectedDiagnosticsTabIndex = 1;
            }
            await RefreshCacheStatsAsync();
        }
        catch (OperationCanceledException)
        {
            StatusText = "程序集比对已取消";
        }
        catch (Exception ex)
        {
            StatusText = $"比对失败: {ex.Message}";
        }
        finally
        {
            IsBusy = false;
            ProgressLabel = "";
            RefreshMemoryText();
        }
    }

    public async Task OpenDifferenceSideBySideAsync(DifferenceModel? diff)
    {
        if (diff is null) return;
        var key = $"DIFF|{diff.Id}";
        var existing = OpenTabs.FirstOrDefault(t => t.TabKey == key);
        if (existing is not null)
        {
            ActiveTab = existing;
            return;
        }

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
            if (format == "html")
                await _reportExporter.ExportHtmlAsync(CurrentReport, outputPath);
            else
                await _reportExporter.ExportCsvAsync(CurrentReport, outputPath);
            StatusText = $"报告已导出至 {outputPath}";
        }
        catch (Exception ex)
        {
            StatusText = $"导出报告失败: {ex.Message}";
        }
    }

    private async Task EnsureTabDecompiledAsync(CodeTabViewModel tab)
    {
        if (string.IsNullOrEmpty(tab.ModuleFilePath)) return;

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
        catch (OperationCanceledException)
        {
            tab.StatusNote = "已取消";
        }
        finally
        {
            tab.IsLoading = false;
            RefreshMemoryText();
        }
    }

    private Task<DecompileResult> DecompileSingleAsync(CodeTabViewModel tab, DecompileLanguage lang, DecompilerOptions opts, CancellationToken ct)
    {
        if (tab.IsHeader)
            return _decompiler.DecompileAssemblyHeaderAsync(tab.ModuleFilePath!, lang, opts, ct);
        if (tab.IsType)
            return _decompiler.DecompileTypeAsync(tab.ModuleFilePath!, tab.MetadataToken, lang, opts, ct);
        return _decompiler.DecompileMemberAsync(tab.ModuleFilePath!, tab.MetadataToken, lang, opts, ct);
    }

    private async Task PopulateDiffTabAsync(CodeTabViewModel tab, DifferenceModel diff)
    {
        tab.IsLoading = true;
        try
        {
            var opts = BuildDecompilerOptions();
            string leftCode;
            string rightCode;

            if (!string.IsNullOrEmpty(diff.ModulePathA) && diff.TokenA is int tokA && tokA != 0)
            {
                var resA = await _decompiler.DecompileMemberAsync(diff.ModulePathA, tokA, tab.DiffLanguage, opts);
                leftCode = resA.Code;
            }
            else
            {
                leftCode = diff.OldValue ?? "// (Source A 中不存在或无代码体)";
            }

            if (!string.IsNullOrEmpty(diff.ModulePathB) && diff.TokenB is int tokB && tokB != 0)
            {
                var resB = await _decompiler.DecompileMemberAsync(diff.ModulePathB, tokB, tab.DiffLanguage, opts);
                rightCode = resB.Code;
            }
            else
            {
                rightCode = diff.NewValue ?? "// (Source B 中不存在或无代码体)";
            }

            var sideBySide = await Task.Run(() => _textDiff.ComputeSideBySide(
                $"Source A · {diff.RelativePathA ?? diff.AssemblyName}", leftCode,
                $"Source B · {diff.RelativePathB ?? diff.AssemblyName}", rightCode));

            tab.DiffModel = sideBySide;
            tab.StatusNote = $"{tab.DiffLanguage} Diff · +{sideBySide.AddedLines} / ~{sideBySide.ModifiedLines} / -{sideBySide.RemovedLines}";
        }
        catch (Exception ex)
        {
            tab.StatusNote = $"按需 Diff 失败: {ex.Message}";
        }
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

        // Filtered search view showing matching types directly under matching assemblies
        foreach (var asm in _loadedAssemblies)
        {
            var matchingTypes = FlattenAllTypes(asm.AllTypes)
                .Where(t => (ShowCompilerGenerated || !t.IsCompilerGenerated) &&
                            (t.FullName.Contains(query, StringComparison.OrdinalIgnoreCase) ||
                             t.Methods.Any(m => m.Name.Contains(query, StringComparison.OrdinalIgnoreCase))))
                .Take(200)
                .ToList();

            if (matchingTypes.Count == 0 && !asm.Name.Contains(query, StringComparison.OrdinalIgnoreCase))
                continue;

            var root = new AssemblyTreeNodeViewModel(
                asm.Name, Converters.TreeSymbolKind.Assembly, asm.FilePath, 0, false, true, asm.Name, null,
                $"匹配 {matchingTypes.Count}")
            {
                Assembly = asm,
                IsExpanded = true
            };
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
            foreach (var n in FlattenAllTypes(t.NestedTypes))
                yield return n;
        }
    }

    private async Task RefreshCacheStatsAsync()
    {
        var stats = await _cacheStore.GetStatsAsync();
        CacheStatsText = $"缓存: {stats.FileHashEntryCount} 哈希 / {stats.AssemblyCacheCount} 程序集 ({stats.DatabaseSizeBytes / (1024.0 * 1024):F1} MB)";
    }

    public void RefreshMemoryText()
    {
        using var proc = Process.GetCurrentProcess();
        MemoryUsageText = $"内存 {proc.WorkingSet64 / (1024.0 * 1024):F0} MB";
    }
}
