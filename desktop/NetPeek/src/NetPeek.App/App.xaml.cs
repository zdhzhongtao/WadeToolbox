using System.Windows;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Logging;
using NetPeek.Analysis.Adapters.Dataverse;
using NetPeek.Analysis.Archives;
using NetPeek.Analysis.Decompiler;
using NetPeek.Analysis.Diff;
using NetPeek.Analysis.Export;
using NetPeek.Analysis.Metadata;
using NetPeek.Analysis.Resources;
using NetPeek.Analysis.Search;
using NetPeek.App.ViewModels;
using NetPeek.Core.Abstractions;
using NetPeek.Storage;

namespace NetPeek.App;

public partial class App : Application
{
    private ServiceProvider? _serviceProvider;

    protected override void OnStartup(StartupEventArgs e)
    {
        base.OnStartup(e);

        SafeArchiveExtractor.SweepOrphanedWorkspaces();

        var services = new ServiceCollection();
        services.AddLogging(b => b.SetMinimumLevel(LogLevel.Information));
        services.AddSingleton<IMetadataReaderService, StaticMetadataReaderService>();
        services.AddSingleton<IAssemblyDependencyResolver, AssemblyDependencyResolver>();
        services.AddSingleton<IDecompilerService, IcsDecompilerService>();
        services.AddSingleton<ISafeArchiveExtractor, SafeArchiveExtractor>();
        services.AddSingleton<ITextDiffService, MyersTextDiffService>();
        services.AddSingleton<SqliteAnalysisCacheStore>();
        services.AddSingleton<IAnalysisCacheStore>(sp => sp.GetRequiredService<SqliteAnalysisCacheStore>());
        services.AddSingleton<ISearchIndexStore>(sp => sp.GetRequiredService<SqliteAnalysisCacheStore>());
        services.AddSingleton<IStaticReferenceAnalyzer, StaticReferenceAnalyzer>();
        services.AddSingleton<IAssemblyComparisonEngine, AssemblyComparisonEngine>();
        services.AddSingleton<IDataverseAnalyzer, DataverseAnalyzer>();
        services.AddSingleton<ICodeExporterService, CodeExporterService>();
        services.AddSingleton<IResourceContentService, ResourceContentService>();
        services.AddSingleton<IComparisonReportExporter, ComparisonReportExporter>();
        services.AddSingleton<UserPreferencesStore>();
        services.AddSingleton<MainViewModel>();
        services.AddSingleton<MainWindow>();

        _serviceProvider = services.BuildServiceProvider();

        var vm = _serviceProvider.GetRequiredService<MainViewModel>();
        vm.ThemeChangedRequested += ApplyTheme;
        ApplyTheme(vm.IsDarkTheme);

        var mainWindow = _serviceProvider.GetRequiredService<MainWindow>();
        MainWindow = mainWindow;
        mainWindow.Show();

        if (e.Args.Length > 0)
            _ = vm.LoadPathsAsync(e.Args);
    }

    public void ApplyTheme(bool isDark)
    {
        var merged = Resources.MergedDictionaries;
        if (merged.Count == 0) return;
        var fileName = isDark ? "Tokens.Dark.xaml" : "Tokens.Light.xaml";
        var uri = new Uri($"pack://application:,,,/NetPeek;component/Themes/{fileName}", UriKind.Absolute);
        merged[0] = new ResourceDictionary { Source = uri };
    }

    protected override void OnExit(ExitEventArgs e)
    {
        _serviceProvider?.GetService<MainViewModel>()?.CleanupAllTemporaryWorkspaces();
        _serviceProvider?.Dispose();
        base.OnExit(e);
    }
}
